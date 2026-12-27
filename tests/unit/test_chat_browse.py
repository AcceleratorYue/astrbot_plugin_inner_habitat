"""Offline tests for autonomous passive chat browsing (zero LLM, zero external network)."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core import autonomous_loop as al_mod  # type: ignore
from astrbot_plugin_inner_habitat.core.autonomous_loop import AUTONOMOUS_SOURCE_ID, AutonomousController  # type: ignore
from astrbot_plugin_inner_habitat.core.chat_browse import ChatBrowseService, META_CURSORS_KEY  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.quiet_resolver import QuietHoursResolver  # type: ignore


class _FakeQuiet:
    def __init__(self, silent_umos: dict[str, str] | None = None):
        self.silent_umos = silent_umos or {}

    def resolve_target(self, target_umo: str, now: float | None = None, **_kw):
        if target_umo in self.silent_umos:
            return SimpleNamespace(active_for_target=True, admin_exempt=False, next_open_str=self.silent_umos[target_umo])
        return SimpleNamespace(active_for_target=False, admin_exempt=True, next_open_str="")

    async def resolve_target_async(self, target_umo: str, now: float | None = None, **_kw):
        return self.resolve_target(target_umo, now=now, **_kw)


class TestChatBrowse(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ihh_chat_browse_test_")
        base = Path(self.td.name)
        pdir = base / "plugin_data"
        inner_dir = pdir / "astrbot_plugin_inner_habitat"
        arc_dir = pdir / "astrbot_plugin_livingarchive"
        inner_dir.mkdir(parents=True)
        arc_dir.mkdir(parents=True)
        self.db_path = inner_dir / "habitat.db"
        self.arc_db = arc_dir / "archive.db"

        # Build realistic minimal LivingArchive archive.db schema used by our SQL
        conn = sqlite3.connect(str(self.arc_db))
        conn.executescript(
            """
            CREATE TABLE archive_sessions (
                session_id TEXT PRIMARY KEY, session_type TEXT, group_id TEXT,
                first_ts REAL, last_ts REAL, message_count INTEGER
            );
            CREATE TABLE archive_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT, session_id TEXT, session_type TEXT, group_id TEXT,
                message_id TEXT, turn_id TEXT, role TEXT, sender_id TEXT, sender_name TEXT,
                content TEXT, content_type TEXT, media_json TEXT DEFAULT '', timestamp REAL
            );
            """
        )
        conn.commit()
        conn.close()

        self.store = MemoryFieldStore(self.db_path)
        self.now = time.time()
        self.cfg: dict = {
            "autonomous_chat_browse_enabled": True,
            "chat_browse_source": "auto",
            "bot_names": ["星澜", "澜澜"],
            "admin_qq": "2394211873",
            "admin_umo": "napcat:FriendMessage:2394211873",
            "session_blacklist": ["napcat:GroupMessage:735668721"],
        }

    def tearDown(self):
        self.store.close()
        self.td.cleanup()

    def _insert_group(self, session_id: str, msgs: list[tuple], group_id: str = ""):
        gid = group_id or session_id.split(":")[-1]
        conn = sqlite3.connect(str(self.arc_db))
        last_ts = max((m[0] for m in msgs), default=self.now)
        conn.execute(
            "INSERT OR REPLACE INTO archive_sessions (session_id, session_type, group_id, first_ts, last_ts, message_count) VALUES (?, 'group', ?, ?, ?, ?)",
            (session_id, gid, last_ts - 3600, last_ts, len(msgs)),
        )
        for ts, role, sid, sname, text in msgs:
            mj = ""
            tag0 = "[图片: "
            p0 = text.find(tag0)
            if p0 >= 0:
                p1 = text.find("]", p0)
                if p1 > p0:
                    fp = text[p0 + len(tag0):p1].strip()
                    mj = json.dumps([{"kind": "image", "path": fp}], ensure_ascii=False)
            conn.execute(
                "INSERT INTO archive_messages (platform, session_id, session_type, group_id, role, sender_id, sender_name, content, content_type, media_json, timestamp) VALUES ('aiocqhttp', ?, 'group', ?, ?, ?, ?, ?, 'text', ?, ?)",
                (session_id, gid, role, sid, sname, text, mj, ts),
            )
        conn.commit()
        conn.close()

    def _insert_private(self, session_id: str, msgs: list[tuple]):
        last_ts = max((m[0] for m in msgs), default=self.now)
        conn = sqlite3.connect(str(self.arc_db))
        conn.execute(
            "INSERT OR REPLACE INTO archive_sessions (session_id, session_type, group_id, first_ts, last_ts, message_count) VALUES (?, 'private', '', ?, ?, ?)",
            (session_id, last_ts - 3600, last_ts, len(msgs)),
        )
        for ts, role, sid, sname, text in msgs:
            conn.execute(
                "INSERT INTO archive_messages (platform, session_id, session_type, group_id, role, sender_id, sender_name, content, content_type, timestamp) VALUES ('aiocqhttp', ?, 'private', '', ?, ?, ?, ?, 'text', ?)",
                (session_id, role, sid, sname, text, ts),
            )
        conn.commit()
        conn.close()

    def _append_msgs(self, session_id: str, msgs: list[tuple]):
        conn = sqlite3.connect(str(self.arc_db))
        last_ts = max(m[0] for m in msgs)
        conn.execute("UPDATE archive_sessions SET last_ts = ?, message_count = message_count + ? WHERE session_id = ?", (last_ts, len(msgs), session_id))
        gid = session_id.split(":")[-1]
        for ts, role, sid, sname, text in msgs:
            conn.execute(
                "INSERT INTO archive_messages (platform, session_id, session_type, group_id, role, sender_id, sender_name, content, content_type, timestamp) VALUES ('aiocqhttp', ?, 'group', ?, ?, ?, ?, ?, 'text', ?)",
                (session_id, gid, role, sid, sname, text, ts),
            )
        conn.commit()
        conn.close()

    def _svc(self, quiet: _FakeQuiet | None = None, **kw) -> ChatBrowseService:
        return ChatBrowseService(self.store, self.cfg, quiet_resolver=quiet or _FakeQuiet(), archive_db_path=self.arc_db, **kw)

    # ------------------------------------------------------------------

    def test_01_sees_pure_chat_groups_missed_by_peer_context_and_excludes_blacklist_and_stale(self):
        # Group A: pure banter, never in InnerHabitat's session_peer_context
        self._insert_group("napcat:GroupMessage:751966140", [
            (self.now - 300, "user", "u1", "七七", "今天晚饭吃啥"),
            (self.now - 120, "user", "u2", "鲸仔", "火锅走起"),
        ])
        # Blacklisted group 735668721: must NEVER be read into prompt
        self._insert_group("napcat:GroupMessage:735668721", [
            (self.now - 60, "user", "u9", "某群友", "黑名单群的秘密话题"),
        ])
        # Stale group (>90min inactive): excluded by freshness window
        self._insert_group("napcat:GroupMessage:999999999", [
            (self.now - 4 * 3600, "user", "u8", "老人", "凌晨四小时的旧话题"),
        ])
        self.store.record_peer_context if hasattr(self.store, "record_peer_context") else None
        # Verify group A indeed NOT in InnerHabitat's peer context sessions
        self.assertNotIn("751966140", json.dumps(self.store.get_recent_active_sessions(limit=10)))

        svc = self._svc()
        self.assertEqual(svc.active_source(), "archive")
        block, next_c, stats = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("火锅走起", block)
        self.assertIn("napcat:GroupMessage:751966140", block)
        self.assertNotIn("黑名单群的秘密话题", block)
        self.assertNotIn("凌晨四小时的旧话题", block)
        self.assertEqual(stats["groups_included"], 1)
        self.assertTrue(next_c.get("napcat:GroupMessage:751966140", 0) > 0)

    def test_02_cursor_incremental_commit_and_monotonic_merge(self):
        self._insert_group("napcat:GroupMessage:111", [
            (self.now - 600, "user", "u1", "甲", "第一条老消息"),
        ])
        svc = self._svc()
        b1, c1, _ = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("第一条老消息", b1)
        # commit=False (or wake commit not yet called) does NOT persist
        self.assertEqual(svc.read_cursors(), {})

        svc.commit_cursors(c1, now=self.now)
        saved = svc.read_cursors()
        self.assertEqual(saved.get("napcat:GroupMessage:111"), c1["napcat:GroupMessage:111"])

        # Monotonic: older cursor merge never regresses
        svc.commit_cursors({"napcat:GroupMessage:111": 1}, now=self.now)
        self.assertEqual(svc.read_cursors().get("napcat:GroupMessage:111"), c1["napcat:GroupMessage:111"])

        # Nothing new -> no new group block (not repeating old message)
        b2, _c2, st2 = svc.collect_preview(now=self.now, commit=False)
        self.assertNotIn("第一条老消息", b2)
        self.assertEqual(st2["groups_included"], 0)

        # New message arrives -> incremental picks ONLY new one
        self._append_msgs("napcat:GroupMessage:111", [
            (self.now - 10, "user", "u2", "乙", "刚刚才发的新消息"),
        ])
        b3, _c3, _ = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("刚刚才发的新消息", b3)
        self.assertIn("自你上次看后有 1 条新消息", b3)
        self.assertIn("· 前情背景", b3)
        self.assertIn("· 上次看后的新消息", b3)
        self.assertLess(b3.index("· 前情背景"), b3.index("第一条老消息"))
        self.assertLess(b3.index("第一条老消息"), b3.index("刚刚才发的新消息"))

    def test_03_mention_tag_priority_and_own_assistant_messages_marked(self):
        # 2 non-mention groups with more messages vs 1 mention group -> mention group ranks first
        self._insert_group("napcat:GroupMessage:222", [(self.now - 50 - i, "user", "u2", "路人", f"闲聊{i}") for i in range(8)])
        self._insert_group("napcat:GroupMessage:333", [
            (self.now - 90, "user", "u3", "维C", "@星澜 已经回复过的奶茶问题"),
            (self.now - 80, "assistant", "3909610392", "Bot", "我在研究厨房呢"),
            (self.now - 15, "user", "u3", "维C", "@星澜 晚上喝奶茶吗"),
        ], group_id="333")
        # Group 444: only an already-answered mention -> must NOT be included as new unread group
        self._insert_group("napcat:GroupMessage:444", [
            (self.now - 60, "user", "u4", "旁人", "@星澜 已答过的旧点名"),
            (self.now - 55, "assistant", "3909610392", "Bot", "已答过的内容"),
        ], group_id="444")
        svc = self._svc()
        block, _c, stats = svc.collect_preview(now=self.now, commit=False)
        block_second, _c2, _s2 = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("⚑ 提到你/@你", block_second)
        self.assertIn("⚑ 提到你/@你", block)
        self.assertIn("[你刚才在群里说的]", block)
        self.assertNotIn("@星澜 已经回复过的奶茶问题（⚑", block)
        new_sec = block.split("· 上次看后的新消息：", 1)[1]
        self.assertNotIn("已经回复过的奶茶问题", new_sec, "Already-answered mention must not appear in new messages section")
        self.assertNotIn("napcat:GroupMessage:444", block, "Group with only already-answered mention must not be pushed as unread")
        self.assertLess(block.index("群 333"), block.index("群 222"), "Mention group should be ordered ahead of ordinary chatter groups")

    def test_04_private_unread_separate_grace_period_and_answered_exclusion(self):
        self._insert_group("napcat:GroupMessage:444", [(self.now - 200, "user", "u4", "群友甲", "群里的正常话题")])
        # Private 1: unanswered from 2h ago -> appears in private section
        self._insert_private("napcat:FriendMessage:111111", [(self.now - 7200, "user", "111111", "寄", "上次说的那个梗我想起来了")])
        # Private 2: answered by assistant afterwards -> NOT unread
        self._insert_private("napcat:FriendMessage:222222", [
            (self.now - 500, "user", "222222", "好友乙", "在吗"),
            (self.now - 480, "assistant", "3909610392", "Bot", "在的，刚看到"),
        ])
        # Private 3: arrived 20s ago (<180s grace period) -> NOT flagged yet
        self._insert_private("napcat:FriendMessage:333333", [(self.now - 20, "user", "333333", "好友丙", "刚发的热乎消息")])
        # Private 4: blacklisted private session -> excluded
        self.cfg["session_blacklist"] = ["napcat:FriendMessage:444444"]
        self._insert_private("napcat:FriendMessage:444444", [(self.now - 600, "user", "444444", "黑名单好友", "黑名单私聊内容")])

        svc = self._svc()
        block, _c, stats = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("[群里最近动态", block)
        self.assertIn("[私聊未读待办]", block)
        self.assertIn("上次说的那个梗我想起来了", block)
        self.assertIn("napcat:FriendMessage:111111", block)
        self.assertNotIn("好友乙", block.split("[私聊未读待办]")[1], "Already-answered DM must not be listed as unread")
        self.assertNotIn("刚发的热乎消息", block)
        self.assertNotIn("黑名单私聊内容", block)
        # Private content must NOT appear inside group browse section
        group_section = block.split("[私聊未读待办]")[0]
        self.assertNotIn("上次说的那个梗我想起来了", group_section)
        self.assertEqual(stats["private_unread_count"], 1)

    def test_05_quiet_label_and_cross_session_safety_prompt(self):
        self._insert_group("napcat:GroupMessage:555", [(self.now - 60, "user", "u5", "夜猫", "深夜消息")])
        q = _FakeQuiet({"napcat:GroupMessage:555": "07:00"})
        svc = self._svc(quiet=q)
        block, _c, _ = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("只可看不宜主动发话", block)
        self.assertIn("绝不要把 A 群、私聊或你小屋里的隐私串台到别的群", block)
        self.assertIn("send_message_to_user(session=对应的UMO", block)

    def test_06_strict_char_budget_and_overflow_lines_never_partial(self):
        msgs = [(self.now - 1000 + i * 10, "user", f"u{i%5}", f"刷屏{i%5}", f"第{i}条" + "长文本" * 35) for i in range(60)]
        self._insert_group("napcat:GroupMessage:666", msgs)
        self.cfg["chat_browse_total_char_budget"] = 1800
        self.cfg["chat_browse_max_messages_per_session"] = 50
        svc = self._svc()
        block, _c, stats = svc.collect_preview(now=self.now, commit=False)
        self.assertLessEqual(len(block), 1800, f"Block length {len(block)} must respect hard char_budget=1800")
        self.assertTrue("已略过" in block or "略）" in block, "Overflow marker expected when messages trimmed")

    def test_07_browse_impulse_triggers_on_new_chat_and_quiet_when_read(self):
        self._insert_group("napcat:GroupMessage:777", [(self.now - 30, "user", "u7", "群友", "新话题分享") for _ in range(6)])
        svc = self._svc()
        imp1 = svc.compute_browse_impulse(now=self.now)
        self.assertIsNotNone(imp1, "New group chatter should produce a browse wake impulse")
        block, nc, _ = svc.collect_preview(now=self.now, commit=True)
        self.assertTrue(nc)
        imp2 = svc.compute_browse_impulse(now=self.now)
        self.assertIsNone(imp2, "After cursors committed and no new messages, no repeated new-chat impulse")
        self.assertIsNotNone(block)

    def test_08_builtin_fallback_records_passive_events_and_ring_trims(self):
        # Point archive_db_path to non-existent file with source="builtin"
        self.cfg["chat_browse_source"] = "builtin"
        svc = ChatBrowseService(self.store, self.cfg, archive_db_path=Path(self.td.name) / "missing_archive.db", passive_ring_limit=60)
        self.assertEqual(svc.active_source(), "builtin")
        self.assertTrue(svc.should_capture_passive())

        for i in range(70):
            ev = SimpleNamespace(
                event_kind="message",
                unified_msg_origin="napcat:GroupMessage:888",
                message_str=f"被动消息第{i}号",
                get_message_str=lambda s=f"被动消息第{i}号": s,
                get_sender_id=lambda: "user88",
                get_sender_name=lambda: "路人88",
                get_self_id=lambda: "3909610392",
                get_message_type=lambda: "GROUP_MESSAGE",
            )
            self.assertTrue(svc.record_passive_event(ev))
        # Ring trimmed to 60 rows
        cnt = self.store._connect().execute("SELECT COUNT(*) FROM passive_chat_log").fetchone()[0]
        self.assertLessEqual(cnt, 60)

        block, _c, stats = svc.collect_preview(now=time.time(), commit=False)
        self.assertEqual(stats["source"], "builtin")
        self.assertIn("被动消息第69号", block)
        self.assertNotIn("被动消息第0号", block, "Old trimmed ring entries must not appear")

    def test_09_autonomous_wake_attaches_block_and_commits_cursor_only_on_completion(self):
        self._insert_group("napcat:GroupMessage:919", [(self.now - 60, "user", "u919", "茶友", "今天试了新款白茶")])
        svc = self._svc()

        class _FakeQueue:
            def __init__(self):
                self.items = []

            async def put(self, ev):
                self.items.append(ev)

        fq = _FakeQueue()

        class _FakeConvStore:
            async def get_metadata(self, cid):
                return SimpleNamespace(umo="napcat:FriendMessage:2394211873")

        class _FakeDB:
            conversation_store = _FakeConvStore()

            async def create_conversation(self, user_id, platform_id, title):
                return SimpleNamespace(conversation_id="cid_auto_browse_1")

        ctx = SimpleNamespace(
            get_platform_inst=lambda pid: SimpleNamespace(meta=lambda: SimpleNamespace(id=pid, name="aiocqhttp")),
            get_db=lambda: _FakeDB(),
            get_event_queue=lambda: fq,
        )
        space_gm = SimpleNamespace(root=Path(self.td.name) / "space", glance_file=Path(self.td.name) / "NO_GLANCE.md")
        ctl = AutonomousController(
            context=ctx,
            config={"admin_umo": "napcat:FriendMessage:2394211873", "autonomous_chat_browse_enabled": True},
            store=self.store,
            space_gm=space_gm,  # type: ignore[arg-type]
            quiet_resolver=QuietHoursResolver(context=None),  # type: ignore[arg-type]
            chat_browse=svc,
        )
        with patch.object(al_mod, "require_service", new=AsyncMock(return_value=None)):
            ok, msg = asyncio.run(ctl.wake_once(reason="unit_test", force=True))
        self.assertTrue(ok, msg)
        self.assertEqual(len(fq.items), 1)
        ev = fq.items[0]
        self.assertEqual(getattr(ev, "source_id", ""), AUTONOMOUS_SOURCE_ID)
        prompt_text = str(getattr(ev, "message_str", "") or getattr(ev, "prompt", "") or "")
        self.assertIn("今天试了新款白茶", prompt_text)
        self.assertIn("[群里最近动态", prompt_text)
        # Not committed until turn completes
        self.assertEqual(svc.read_cursors(), {})
        self.assertIsNotNone(ctl._pending_browse_cursors)
        # Interrupted -> not committed
        ctl.commit_browse_cursors_if_done(completed=False)
        self.assertEqual(svc.read_cursors(), {})

        # Simulate another wake -> interrupted cleanup then completed commit
        with patch.object(al_mod, "require_service", new=AsyncMock(return_value=None)):
            asyncio.run(ctl.wake_once(reason="unit_test_2", force=True))
        ctl.commit_browse_cursors_if_done(completed=True)
        self.assertIn("napcat:GroupMessage:919", svc.read_cursors())

    def test_10_cmd_browse_preview_does_not_advance_cursors_and_formats_summary(self):
        self._insert_group("napcat:GroupMessage:321", [(self.now - 60, "user", "u321", "同好", "抽到隐藏款了")])
        svc = self._svc()
        fake_self = SimpleNamespace(_ensure_ready=lambda: None, _chat_browse=svc)
        ev = SimpleNamespace(plain_result=lambda txt: txt)
        out = asyncio.run(_collect_async_gen(ih_main.InnerHabitatPlugin.cmd_browse(fake_self, ev, "")))
        self.assertEqual(len(out), 1)
        self.assertIn("自主刷群预览", out[0])
        self.assertIn("抽到隐藏款了", out[0])
        self.assertIn("0 LLM", out[0])
        self.assertEqual(svc.read_cursors(), {}, "Preview command must never consume unread cursors")


    def test_11_images_inline_cursor_jumps_past_spam_and_no_path_leak(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow required for image indexing unit check')
            return

        media_dir = self.arc_db.parent / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        base_msgs = []
        for i in range(80):
            if i % 4 == 0:
                fp = media_dir / ("pic_" + str(i) + ".png")
                if not fp.exists():
                    Image.new("RGB", (32, 24), (i % 255, 50, 100)).save(fp)
                base_msgs.append((self.now - 900 + i, "user", "u9", "发图侠", "[图片: " + fp.as_posix() + "]"))
            else:
                base_msgs.append((self.now - 900 + i, "user", "u9", "话痨", "第" + str(i) + "号真话题"))
        self._insert_group("napcat:GroupMessage:91919", base_msgs)
        self.cfg["chat_browse_max_messages_per_session"] = 12
        self.cfg["chat_browse_total_char_budget"] = 4000
        svc = self._svc()
        b1, c1, st1 = svc.collect_preview(now=self.now + 50, commit=False)
        self.assertIn("初次浏览参考", b1)
        self.assertIn("[图片 #P", b1)
        self.assertNotIn("pic_", b1)
        self.assertGreater(st1["image_count"], 0)
        self.assertTrue(st1["auto_image_ids"])
        self.assertTrue(set(st1["auto_image_ids"]).issubset(set(svc.last_preview_image_map().keys())))

        svc.commit_cursors(c1)
        b2, _c2, st2 = svc.collect_preview(now=self.now + 50, commit=False)
        self.assertEqual(st2["groups_included"], 0, "Immediately after commit there should be zero unread groups: " + str(st2))
        self.assertIsNone(svc.compute_browse_impulse(now=self.now + 50))


async def _collect_async_gen(agen):
    return [item async for item in agen]


if __name__ == "__main__":
    unittest.main()

"""Regression tests for anti-repeat & anti-stale autonomous chat-browse filtering (v0.28 maintenance).

Pure stdlib unit tests (run under tests.unit AstrBot stubs; zero real LLM, zero network).
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from astrbot_plugin_inner_habitat.core.chat_browse import ChatBrowseService, META_CURSORS_KEY  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore


class TestBrowseDedupAndFreshness(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ih_cb_dedup_")
        base = Path(self.td.name)
        pdir = base / "plugin_data"
        inner_dir = pdir / "astrbot_plugin_inner_habitat"
        arc_dir = pdir / "astrbot_plugin_livingarchive"
        inner_dir.mkdir(parents=True)
        arc_dir.mkdir(parents=True)
        self.store = MemoryFieldStore(inner_dir / "habitat.db")
        self.arc_db = arc_dir / "archive.db"
        self.now = time.time()
        conn = sqlite3.connect(str(self.arc_db))
        try:
            conn.executescript(
                """
                CREATE TABLE archive_sessions (session_id TEXT PRIMARY KEY, session_type TEXT, group_id TEXT, first_ts REAL, last_ts REAL, message_count INTEGER);
                CREATE TABLE archive_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, session_id TEXT, session_type TEXT, group_id TEXT,
                    message_id TEXT, turn_id TEXT, role TEXT, sender_id TEXT, sender_name TEXT,
                    content TEXT, content_type TEXT, reply_to TEXT, timestamp REAL, media_json TEXT DEFAULT ''
                );
                """
            )
            conn.commit()
        finally:
            conn.close()
        self.cfg = {
            "autonomous_chat_browse_enabled": True,
            "chat_browse_source": "archive",
            "bot_names": ["星澜"],
            "session_blacklist": [],
        }

    def tearDown(self):
        try:
            self.store.close()
        finally:
            self.td.cleanup()

    def _svc(self, **kw) -> ChatBrowseService:
        return ChatBrowseService(self.store, self.cfg, archive_db_path=self.arc_db, **kw)

    def _insert(self, sid: str, rows: list[tuple]) -> list[int]:
        """rows: list of (ts_offset_from_now, role, sender_id, content, [reply_to])"""
        conn = sqlite3.connect(str(self.arc_db))
        ids = []
        try:
            gid = sid.split(":")[-1]
            max_ts = self.now
            for row in rows:
                off, role, sender, txt = row[:4]
                reply_to = row[4] if len(row) > 4 else ""
                ts = self.now + float(off)
                max_ts = max(max_ts, ts)
                cur = conn.execute(
                    "INSERT INTO archive_messages (platform, session_id, session_type, group_id, message_id, role, sender_id, sender_name, content, content_type, reply_to, timestamp) VALUES ('aiocqhttp', ?, 'group', ?, ?, ?, ?, ?, ?, 'text', ?, ?)",
                    (sid, gid, f"mid_{int(ts)}_{len(ids)}", role, sender, "Bot" if role == "assistant" else "群友", txt, reply_to, ts),
                )
                ids.append(int(cur.lastrowid))
            conn.execute(
                "INSERT OR REPLACE INTO archive_sessions (session_id, session_type, group_id, first_ts, last_ts, message_count) VALUES (?, 'group', ?, ?, ?, (SELECT COUNT(*) FROM archive_messages WHERE session_id=?))",
                (sid, gid, self.now - 7200, max_ts, sid),
            )
            conn.commit()
        finally:
            conn.close()
        return ids

    @staticmethod
    def _new_section(block: str) -> str:
        if "· 上次看后的新消息：" in block:
            return block.split("· 上次看后的新消息：", 1)[1]
        return ""

    def test_01_interactive_reply_between_browses_never_resurfaces_in_new_section(self):
        sid = "napcat:GroupMessage:900001"
        # First browse at now-1800 (cursor committed)
        self._insert(sid, [(-1900, "user", "u1", "第一轮早饭话题")])
        svc = self._svc()
        _b0, nc0, _ = svc.collect_preview(now=self.now - 1800, commit=True)
        self.assertTrue(nc0.get(sid, 0) > 0)

        # Between browse 1 and browse 2: users chat, then she ALREADY replies interactively at now-1500
        ids_mid = self._insert(sid, [
            (-1700, "user", "u2", "刚回过的话题A-奶茶"),
            (-1690, "user", "u3", "@星澜 刚回过的话题A-奶茶对吧"),
            (-1600, "assistant", "3909610392", "奶茶刚喝过啦"),
        ])
        # Then a genuinely new message AFTER her latest speech at now-900
        self._insert(sid, [(-900, "user", "u4", "刚出锅的新话题B-晚霞")])

        block, nc, st = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("群 900001", block)
        new_sec = self._new_section(block)
        self.assertIn("刚出锅的新话题B-晚霞", new_sec)
        self.assertNotIn("刚回过的话题A-奶茶", new_sec, "Messages she already replied to interactively must NOT reappear as new")
        # Also mention @星澜 that she already answered must NOT appear with ⚑ tag anywhere
        self.assertNotIn("⚑ 提到你/@你", block)
        # Old answered msgs appear at most in background context (unbadged)
        bg_part = block.split("· 前情背景", 1)[1].split("· 上次看后的新消息：", 1)[0] if "· 前情背景" in block else ""
        self.assertNotIn("⚑", bg_part)

    def test_02_mention_rescue_and_reply_to_exclusion(self):
        sid = "napcat:GroupMessage:900002"
        # Group with unanswered @ BEFORE her last speech (5 non-bot rows follow, then bot replies to something else far later)
        # Use ids of messages to link explicit reply_to via quote on another group
        rows = [
            (-800, "user", "u1", "@星澜 之前那个文件怎么导出？"),
            (-795, "user", "u2", "闲聊插话1"), (-790, "user", "u3", "闲聊插话2"), (-785, "user", "u4", "闲聊插话3"),
            (-780, "user", "u5", "闲聊插话4"), (-775, "user", "u6", "闲聊插话5"),
            (-700, "assistant", "3909610392", "刚才那句话我回一下别人"),
            (-300, "user", "u7", "新的一句普通接话"),
        ]
        ids = self._insert(sid, rows)
        svc = self._svc()
        import contextlib
        with contextlib.closing(svc._open_archive_ro()) as _conn_ro:
            _ctx, new_rows, _om, _nc = svc._fetch_new_and_context(
                _conn_ro, "archive", sid, 0, self.now - 90*60, 24, now_ts=self.now, reply_window_min=15,
            )
        texts = [str(r["content"]) for r in new_rows]
        self.assertIn("新的一句普通接话", texts)
        # The unanswered @ at -800 is older than 15min reply window (800s < 900s ok within 15m) AND 5 non-bot rows after -> rescued!
        self.assertIn("@星澜 之前那个文件怎么导出？", texts)

        # Now add an explicit reply_to pointing at that message's message_id -> must be filtered out immediately
        conn = sqlite3.connect(str(self.arc_db))
        try:
            mid_row = conn.execute("SELECT message_id FROM archive_messages WHERE id=?", (ids[0],)).fetchone()
            mid_val = mid_row[0]
            conn.execute(
                "INSERT INTO archive_messages (platform, session_id, session_type, group_id, message_id, role, sender_id, sender_name, content, content_type, reply_to, timestamp) VALUES ('aiocqhttp', ?, 'group', ?, ?, 'assistant', '3909610392', 'Bot', ?, 'text', ?, ?)",
                (sid, "900002", "bot_quote_msg_1", "这个文件这样导出", mid_val, self.now - 30),
            )
            conn.commit()
        finally:
            conn.close()
        with contextlib.closing(svc._open_archive_ro()) as _conn_ro2:
            _ctx2, new_rows2, _o, _n = svc._fetch_new_and_context(
                _conn_ro2, "archive", sid, 0, self.now - 90*60, 24, now_ts=self.now, reply_window_min=15,
            )
        texts2 = [str(r["content"]) for r in new_rows2]
        # Bot quote was newest message; its ts (-30s) sets last_bot_id AFTER all earlier msgs, and reply_to explicitly marks it answered
        self.assertNotIn("@星澜 之前那个文件怎么导出？", texts2)

    def test_03_stale_topics_older_than_reply_window_not_served_as_new(self):
        sid = "napcat:GroupMessage:900003"
        # Her last speech 40 min ago; user discussed "雷霆大思考" 20 min ago (after her last speech, but older than 15m reply window)
        self._insert(sid, [
            (-2400, "assistant", "3909610392", "四十分钟前我说过一句话"),
            (-1200, "user", "u1", "二十分钟前的旧话题雷霆大思考"),
            (-960, "user", "u2", "十六分钟前的另一条旧分支"),
        ])
        svc = self._svc()
        block, _nc, st = svc.collect_preview(now=self.now, commit=False)
        self.assertEqual(st["groups_included"], 0, f"20-minute-old unreplied tangents must not surface as fresh new topics: {block}")

        # Now a genuinely fresh 3-minute-old message arrives -> group becomes visible again
        self._insert(sid, [(-180, "user", "u3", "三分钟前刚出的新鲜事")])
        block2, _nc2, st2 = svc.collect_preview(now=self.now, commit=False)
        self.assertEqual(st2["groups_included"], 1)
        self.assertIn("三分钟前刚出的新鲜事", block2)
        self.assertNotIn("二十分钟前的旧话题雷霆大思考", self._new_section(block2))

        # Config override widens reply window to 25 minutes -> 20-minute topic surfaces
        self.cfg["chat_browse_reply_window_minutes"] = 25
        svc2 = self._svc()
        block3, _n3, _st3 = svc2.collect_preview(now=self.now, commit=False)
        self.assertIn("二十分钟前的旧话题雷霆大思考", block3)

    def test_04_impulse_never_counts_already_answered_mentions_or_bot_own_words(self):
        sid = "napcat:GroupMessage:900004"
        # Seed baseline and commit cursor first
        self._insert(sid, [(-3000, "user", "u1", "初始消息")])
        svc = self._svc()
        _b, nc, _ = svc.collect_preview(now=self.now - 2500, commit=True)
        self.store.set_runtime_meta(META_CURSORS_KEY, json.dumps(nc, ensure_ascii=False))

        # After cursor: user @星澜 asks a question, then she replies 30s later; later her own bot message mentions 星澜
        self._insert(sid, [
            (-1000, "user", "u2", "@星澜 这个作业怎么做"),
            (-970, "assistant", "3909610392", "作业这样写就行啦星澜"),
        ])
        imp = svc.compute_browse_impulse(now=self.now)
        self.assertIsNone(imp, f"Already-answered mentions must NOT trigger a 'mentioned you' browse impulse: {imp!r}")

        # Add genuine new unreplied chatter (>=5 fresh user lines after her last speech) -> impulse triggers normally
        fresh_rows = [(-100 + i * 5, "user", f"u{i}", f"刚刚热乎的新聊天{i}") for i in range(6)]
        self._insert(sid, fresh_rows)
        imp2 = svc.compute_browse_impulse(now=self.now)
        self.assertIsNotNone(imp2, "Fresh unreplied chatter after her last speech SHOULD still trigger browse impulse")

    def test_05_now_upper_bound_and_cursor_preserved_for_unshown_groups(self):
        # Future rows relative to `now` param must never leak into block or advance cursor past now
        sid = "napcat:GroupMessage:900005"
        self._insert(sid, [(-100, "user", "u1", "当前真实消息")])
        self._insert(sid, [(300, "user", "u2", "未来五分钟后的消息不应出现")])
        svc = self._svc()
        block, nc, st = svc.collect_preview(now=self.now, commit=False)
        self.assertIn("当前真实消息", block)
        self.assertNotIn("未来五分钟后的消息不应出现", block)
        conn = sqlite3.connect(str(self.arc_db))
        try:
            cur_row = conn.execute("SELECT MAX(id) FROM archive_messages WHERE session_id=? AND timestamp<=?", (sid, self.now)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(nc.get(sid), cur_row)

        # Groups dropped by tight char budget must NOT have cursor advanced past unseen messages
        for g in ("900010", "900011", "900012"):
            self._insert(f"napcat:GroupMessage:{g}", [(-120 + i, "user", "u", f"群{g}的第{i}条长消息" + "很长" * 60) for i in range(20)])
        self.cfg["chat_browse_total_char_budget"] = 1000  # only first block fits
        self.cfg["chat_browse_max_sessions"] = 6
        svc2 = self._svc()
        _b, nc2, st2 = svc2.collect_preview(now=self.now, commit=False)
        # At least one group with new messages was excluded from kept_blocks -> its cursor must remain at old value
        unadvanced = [k for k in nc2 if k not in nc or nc2[k] == nc.get(k, 0)]
        self.assertTrue(any(k != sid for k in unadvanced), f"Unshown groups must keep old cursor rather than silently skipping messages: {nc2}")

    def test_06_builtin_passive_source_also_filters_answered_rounds(self):
        self.cfg["chat_browse_source"] = "builtin"
        svc = self._svc()
        svc.ensure_passive_table()
        sid = "napcat:GroupMessage:900020"
        with self.store._lock:
            conn = self.store._connect()
            rows = [
                (sid, "group", "u1", "甲", "user", "刷群游标后她已回过的旧话", self.now - 800),
                (sid, "group", "u2", "乙", "user", "@星澜 旧点名她已回过", self.now - 790),
                (sid, "group", "bot", "Bot", "assistant", "她在群里已回过这句", self.now - 780),
                (sid, "group", "u3", "丙", "user", "她发言之后新到的未接新话", self.now - 300),
            ]
            for r in rows:
                conn.execute("INSERT INTO passive_chat_log (session_id, session_type, sender_id, sender_name, role, content, ts) VALUES (?,?,?,?,?,?,?)", r)
        block, _nc, st = svc.collect_preview(now=self.now, commit=False)
        self.assertEqual(st["source"], "builtin")
        self.assertIn("她发言之后新到的未接新话", block)
        self.assertNotIn("刷群游标后她已回过的旧话", self._new_section(block))
        self.assertNotIn("⚑ 提到你/@你", block)


if __name__ == "__main__":
    unittest.main()

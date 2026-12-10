from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot  # noqa: E402
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
    detect_poke_to_self,
    extract_clean_body_and_targets,
    extract_platform_identity,
    handle_mail_item_json,
    handle_percent_command,
    l1_prescreen,
    record_parsed_interaction,
    validate_l2_nl_json,
)
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class _FakeComp:
    def __init__(self, ctype: str, text: str = "", qq: str = "") -> None:
        self.type = ctype
        self.text = text
        self.qq = qq


class Reply(_FakeComp):
    def __init__(self, text: str = "") -> None:
        super().__init__("Reply", text=text)


class At(_FakeComp):
    def __init__(self, qq: str) -> None:
        super().__init__("At", qq=qq)


class Plain(_FakeComp):
    def __init__(self, text: str) -> None:
        super().__init__("Plain", text=text)


class _FakeEvent:
    def __init__(
        self,
        *,
        sender_id: str,
        sender_name: str,
        umo: str,
        group_id: str = "",
        is_group: bool = True,
        is_admin_flag: bool = False,
        msg_id: str = "m1",
        self_id: str = "bot_1",
        comps=None,
        message_str: str = "",
        raw_message=None,
    ) -> None:
        self._sender_id = sender_id
        self._sender_name = sender_name
        self.unified_msg_origin = umo
        self._group_id = group_id
        self._is_group = is_group
        self._is_admin_flag = is_admin_flag
        self._self_id = self_id
        self._comps = comps
        self.message_str = message_str
        self.message_obj = type("MsgObj", (), {"message_id": msg_id, "raw_message": raw_message})()

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_sender_name(self) -> str:
        return self._sender_name

    def get_group_id(self) -> str:
        return self._group_id

    def is_private_chat(self) -> bool:
        return not self._is_group

    def is_admin(self) -> bool:
        return self._is_admin_flag

    def get_self_id(self) -> str:
        return self._self_id

    def get_messages(self):
        return self._comps


class TestM2NLAndTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "Space"
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.space_root, self.store)
        self.lm_db = self.root / "livingmemory.db"
        self._init_fake_livingmemory_db(self.lm_db)
        self.tools = SpaceToolsService(self.store, self.gm, livingmemory_db_path=self.lm_db)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    @staticmethod
    def _init_fake_livingmemory_db(path: Path) -> None:
        con = sqlite3.connect(str(path))
        con.execute(
            "CREATE TABLE documents (id INTEGER PRIMARY KEY, doc_id TEXT, text TEXT, metadata TEXT, created_at REAL, updated_at REAL)"
        )
        now = time.time()
        con.execute(
            "INSERT INTO documents VALUES (1, 'd1', '访客A昨天在群里请大家吃夜宵', ?, ?, ?)",
            (json.dumps({"source_session_id": "napcat:GroupMessage:1001", "interaction_type": "group_chat"}), now, now),
        )
        con.execute(
            "INSERT INTO documents VALUES (2, 'd2', '访客A私聊悄悄说自己加班很累', ?, ?, ?)",
            (json.dumps({"source_session_id": "napcat:FriendMessage:10002", "interaction_type": "private_chat"}), now, now),
        )
        con.commit()
        con.close()

    def test_01_m1_1_per_peer_stance_scoping(self) -> None:
        now = time.time()
        snap = CommittedSnapshot(
            state_version=1,
            last_committed_turn_seq=2,
            mood_summary_text="心里微微有点憋闷",
            updated_at=now,
        )
        self.store.commit_affect_cas(
            run_id="r2",
            umo="napcat:GroupMessage:2002",
            turn_seq=2,
            base_state_version=0,
            evidence_mode="overt_appraisal",
            new_snapshot=snap,
            audit_payload={},
        )
        self.store.upsert_peer_context(
            umo="napcat:GroupMessage:2002",
            actor_id="3001",
            other_intent_tom="追问离谱报价",
            stance_hint="顺着吐槽但别编背景",
            last_expectation="她会补充报价来源",
            updated_at=now,
        )

        proj = Projector(self.store, max_chars=380)
        txt_same, _ = proj.build_context_text(
            actor_id="3001",
            actor_name="群友甲",
            is_group=True,
            current_umo="napcat:GroupMessage:2002",
            now=now + 10,
        )
        self.assertIn("顺着吐槽但别编背景", txt_same)

        txt_other, _ = proj.build_context_text(
            actor_id="3002",
            actor_name="群友乙",
            is_group=True,
            current_umo="napcat:GroupMessage:3003",
            now=now + 15,
        )
        self.assertIn("心里微微有点憋闷", txt_other)
        self.assertNotIn("顺着吐槽但别编背景", txt_other)
        self.assertNotIn("追问离谱报价", txt_other)

    def test_02_identity_anchoring_reply_strip_and_l1_l2(self) -> None:
        ev_reply = _FakeEvent(
            sender_id="1001",
            sender_name="路人甲",
            umo="napcat:GroupMessage:751",
            group_id="751",
            comps=[Reply("昨天我端来一碗热白饭喂星澜"), Plain("哈哈真的吗")],
        )
        txt, at_bot, foreign = extract_clean_body_and_targets(ev_reply)
        self.assertEqual(txt, "哈哈真的吗")
        self.assertFalse(l1_prescreen(txt, is_group=True, bot_names=["星澜"], at_bot=at_bot, has_foreign_at=foreign))

        ev_foreign = _FakeEvent(
            sender_id="1001",
            sender_name="路人甲",
            umo="napcat:GroupMessage:751",
            group_id="751",
            comps=[At("888888"), Plain("给你带了一杯奶茶")],
        )
        txt2, at_bot2, foreign2 = extract_clean_body_and_targets(ev_foreign)
        self.assertTrue(foreign2)
        self.assertFalse(l1_prescreen(txt2, is_group=True, bot_names=["星澜"], at_bot=at_bot2, has_foreign_at=foreign2))

        ev_direct = _FakeEvent(
            sender_id="10002",
            sender_name="访客A",
            umo="napcat:GroupMessage:751",
            group_id="751",
            comps=[At("bot_1"), Plain("给你端来一碗刚盛好的热白饭")],
        )
        txt3, at_bot3, foreign3 = extract_clean_body_and_targets(ev_direct)
        self.assertTrue(at_bot3)
        self.assertFalse(foreign3)
        self.assertTrue(l1_prescreen(txt3, is_group=True, bot_names=[], at_bot=at_bot3, has_foreign_at=foreign3))

        self.assertFalse(
            validate_l2_nl_json(
                json.dumps(
                    {
                        "is_spatial_act": True,
                        "is_addressed_to_bot_or_space": True,
                        "is_hearsay_or_third_person_quote": True,
                        "is_roleplay_impersonation": False,
                        "confidence": 0.95,
                        "act_kind": "feed",
                        "item_or_action": "白饭",
                    }
                )
            ).accepted
        )
        self.assertFalse(
            validate_l2_nl_json(
                json.dumps(
                    {
                        "is_spatial_act": True,
                        "is_addressed_to_bot_or_space": True,
                        "is_hearsay_or_third_person_quote": False,
                        "is_roleplay_impersonation": False,
                        "confidence": 0.65,
                        "act_kind": "feed",
                        "item_or_action": "白饭",
                    }
                )
            ).accepted
        )

    def test_03_gm_actor_separation_and_percent_commands(self) -> None:
        limiter = InteractionRateLimiter(cooldown_sec=60, group_hourly_limit=30)
        member_id = PlatformIdentity(
            actor_id="10002",
            actor_name="访客A",
            group_id="751",
            source_umo="napcat:GroupMessage:751",
            message_id="m_1",
            is_group=True,
            is_admin=False,
            trust_tier="member",
        )
        self.assertIsNone(
            handle_percent_command("%mail_item_by_id foo", identity=member_id, space_gm=self.gm, limiter=limiter)
        )
        ok_perm, msg_perm = handle_percent_command(
            '%寄 {"name":"hack"}', identity=member_id, space_gm=self.gm, limiter=limiter
        )
        self.assertFalse(ok_perm)
        self.assertIn("权限不足", msg_perm)

        before_stomach = self.store.get_physiology().stomach_load
        ok_feed, _ = handle_percent_command(
            "%喂 热腾腾白米饭", identity=member_id, space_gm=self.gm, limiter=limiter
        )
        self.assertTrue(ok_feed)
        self.assertAlmostEqual(self.store.get_physiology().stomach_load, before_stomach, places=4)

        ok_cd, msg_cd = handle_percent_command(
            "%喂 甜饼干",
            identity=PlatformIdentity(
                actor_id="10002",
                actor_name="访客A",
                group_id="751",
                source_umo="napcat:GroupMessage:751",
                message_id="m_2",
                is_group=True,
                is_admin=False,
                trust_tier="member",
            ),
            space_gm=self.gm,
            limiter=limiter,
        )
        self.assertFalse(ok_cd)
        self.assertIn("等", msg_cd)

        admin_id = PlatformIdentity(
            actor_id="10001",
            actor_name="管理员",
            group_id="",
            source_umo="napcat:FriendMessage:10001",
            message_id="m_admin_1",
            is_group=False,
            is_admin=True,
            trust_tier="admin",
        )
        ok_mail, _ = handle_mail_item_json(
            json.dumps(
                {
                    "id": "steamed_rice",
                    "name": "特级香喷喷白饭",
                    "description": "一碗冒着热气的白米饭",
                    "use_effect": {"buff": {"description": "心情极度愉快"}},
                },
                ensure_ascii=False,
            ),
            identity=admin_id,
            space_gm=self.gm,
        )
        self.assertTrue(ok_mail)
        self.assertNotIn("极度愉快", self.gm.desk_file.read_text(encoding="utf-8"))

    def test_04_tools_action_awareness_scars_thoughts_and_privacy(self) -> None:
        ident = extract_platform_identity(
            _FakeEvent(
                sender_id="10002",
                sender_name="访客A",
                umo="napcat:GroupMessage:1001",
                group_id="1001",
                msg_id="m_tool_1",
            )
        )
        created, eid = record_parsed_interaction(
            self.gm,
            identity=ident,
            act_kind="feed",
            display_name="草莓大福",
            item_key="daifuku",
            raw_text="给你带了草莓大福",
        )
        self.assertTrue(created)

        before_stomach = self.store.get_physiology().stomach_load
        inspect_msg = self.tools.space_interact(action="inspect", target_event_id=eid)
        self.assertIn("草莓大福", inspect_msg)

        eat_msg = self.tools.space_interact(action="eat", target_event_id=eid, note="甜甜的")
        self.assertIn("吃掉了", eat_msg)
        self.assertGreater(self.store.get_physiology().stomach_load, before_stomach)
        self.assertEqual(self.store.get_stats()["items_active"], 0)

        eat_again = self.tools.space_interact(action="eat", target_event_id=eid)
        self.assertIn("没有找到", eat_again)

        bad_scar = self.tools.space_write_trace(content="随便记一句", trace_type="scar", source_ref="")
        self.assertIn("必须指明来源", bad_scar)
        ok_scar = self.tools.space_write_trace(
            content="访客A带过草莓大福", trace_type="scar", source_ref="napcat:1001:m_tool_1", scope_tag="#群:1001"
        )
        self.assertIn("刻痕", ok_scar)
        self.assertIn("访客A带过草莓大福", self.gm.scars_file.read_text(encoding="utf-8"))

        add_th = self.tools.inner_thought_manage(op="add", content="回头画一张雪山图", urge_reason="刚才翻到旧草稿")
        self.assertIn("念头池", add_th)
        self.assertIn("雪山图", self.gm.thoughts_file.read_text(encoding="utf-8"))

        group_recall = self.tools.recall_peer_context(
            target_query="访客A",
            current_umo="napcat:GroupMessage:1001",
            is_group=True,
            is_admin_private=False,
        )
        self.assertIn("请大家吃夜宵", group_recall)
        self.assertNotIn("私聊悄悄说自己加班很累", group_recall)

        admin_recall = self.tools.recall_peer_context(
            target_query="访客A",
            current_umo="napcat:FriendMessage:10001",
            is_group=False,
            is_admin_private=True,
        )
        self.assertIn("私聊悄悄说自己加班很累", admin_recall)

    def test_05_p0_host_is_admin_and_cross_platform_poke(self) -> None:
        # When admin_qq="" (default), stranger QQ is NOT admin, even 2394211873!
        stranger = extract_platform_identity(
            _FakeEvent(
                sender_id="2394211873",
                sender_name="Stranger",
                umo="napcat:FriendMessage:2394211873",
                is_group=False,
                is_admin_flag=False,
            )
        )
        self.assertFalse(stranger.is_admin)

        # Host event.is_admin() == True is trusted seamlessly
        host_admin = extract_platform_identity(
            _FakeEvent(
                sender_id="custom_admin_uid",
                sender_name="Owner",
                umo="telegram:private:custom_admin_uid",
                is_group=False,
                is_admin_flag=True,
            )
        )
        self.assertTrue(host_admin.is_admin)

        # Cross-platform event without raw_message never crashes detect_poke_to_self
        ev_tg = _FakeEvent(
            sender_id="u1",
            sender_name="tg",
            umo="telegram:private:u1",
            is_group=False,
            raw_message=None,
        )
        self.assertFalse(detect_poke_to_self(ev_tg))

        ev_poke = _FakeEvent(
            sender_id="u1",
            sender_name="qq",
            umo="napcat:GroupMessage:1001",
            self_id="bot_1",
            raw_message={"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "target_id": "bot_1"},
        )
        self.assertTrue(detect_poke_to_self(ev_poke))

    def test_06_colloquial_nl_l1_and_act_not_clogging_mailbox(self) -> None:
        # 1. Colloquial private feeding passes L1: "先给你一杯可乐～"
        self.assertTrue(
            l1_prescreen("先给你一杯可乐～", is_group=False, bot_names=[], at_bot=False, has_foreign_at=False)
        )
        # 2. Short @bot group feeding passes L1: "喝牛奶" / "喝热牛奶~"
        self.assertTrue(
            l1_prescreen("喝牛奶", is_group=True, bot_names=[], at_bot=True, has_foreign_at=False)
        )
        self.assertTrue(
            l1_prescreen("喝热牛奶~", is_group=True, bot_names=[], at_bot=True, has_foreign_at=False)
        )
        # 3. Gaming banter "吃井退坑" must NOT pass L1
        self.assertFalse(
            l1_prescreen("吃井退坑", is_group=True, bot_names=[], at_bot=True, has_foreign_at=False)
        )

        # 4. Instant 'act' (hug/head_pat) is immediately settled as 'consumed', NOT left in unseen mailbox!
        ident = extract_platform_identity(
            _FakeEvent(sender_id="10002", sender_name="访客A", umo="napcat:FriendMessage:10002", is_group=False, msg_id="m_hug")
        )
        created, eid = record_parsed_interaction(
            self.gm,
            identity=ident,
            act_kind="act",
            display_name="抱抱",
            item_key="hug",
            raw_text="抱抱睡~",
            physiology_hint="head_pat",
        )
        self.assertTrue(created)
        self.assertEqual(len(self.store.get_unconsumed_events()), 0)
        self.assertEqual(len(list(self.gm.mailbox_dir.glob("*.md"))), 0)
        self.assertIn("抱抱", self.store.get_physiology().touch_trace)


if __name__ == "__main__":
    unittest.main(verbosity=2)

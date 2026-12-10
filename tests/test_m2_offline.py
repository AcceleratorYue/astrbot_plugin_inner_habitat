from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot  # noqa: E402
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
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
        msg_id: str = "m1",
        self_id: str = "3909610392",
        comps=None,
        message_str: str = "",
    ) -> None:
        self._sender_id = sender_id
        self._sender_name = sender_name
        self.unified_msg_origin = umo
        self._group_id = group_id
        self._is_group = is_group
        self._self_id = self_id
        self._comps = comps
        self.message_str = message_str
        self.message_obj = type("MsgObj", (), {"message_id": msg_id})()

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_sender_name(self) -> str:
        return self._sender_name

    def get_group_id(self) -> str:
        return self._group_id

    def is_private_chat(self) -> bool:
        return not self._is_group

    def get_self_id(self) -> str:
        return self._self_id

    def get_messages(self):
        return self._comps


class TestM2Offline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "XingLan_Space"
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
            "INSERT INTO documents VALUES (1, 'd1', '大肥鱼昨天在751群里请大家吃夜宵', ?, ?, ?)",
            (json.dumps({"source_session_id": "napcat:GroupMessage:751966140", "interaction_type": "group_chat"}), now, now),
        )
        con.execute(
            "INSERT INTO documents VALUES (2, 'd2', '大肥鱼私聊悄悄说自己加班很累', ?, ?, ?)",
            (json.dumps({"source_session_id": "napcat:FriendMessage:2725677369", "interaction_type": "private_chat"}), now, now),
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
            umo="napcat:GroupMessage:957302634",
            turn_seq=2,
            base_state_version=0,
            evidence_mode="overt_appraisal",
            new_snapshot=snap,
            audit_payload={},
        )
        self.store.upsert_peer_context(
            umo="napcat:GroupMessage:957302634",
            actor_id="2311732264",
            other_intent_tom="追问离谱报价",
            stance_hint="顺着吐槽但别编背景",
            last_expectation="她会补充报价来源",
            updated_at=now,
        )

        proj = Projector(self.store, max_chars=380)
        # Same peer in same group sees stance hint
        txt_same, _ = proj.build_context_text(
            actor_id="2311732264",
            actor_name="Miss.桃",
            is_group=True,
            current_umo="napcat:GroupMessage:957302634",
            now=now + 10,
        )
        self.assertIn("顺着吐槽但别编背景", txt_same)

        # Different group & actor sees global mood ONLY, NEVER Group A's stance_hint!
        txt_other, _ = proj.build_context_text(
            actor_id="3301475049",
            actor_name="炸票",
            is_group=True,
            current_umo="napcat:GroupMessage:910170207",
            now=now + 15,
        )
        self.assertIn("心里微微有点憋闷", txt_other)
        self.assertNotIn("顺着吐槽但别编背景", txt_other)
        self.assertNotIn("追问离谱报价", txt_other)

    def test_02_identity_anchoring_reply_strip_and_l1_l2(self) -> None:
        # 1. Reply quote containing feed text must be ignored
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

        # 2. @other member in group must be rejected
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

        # 3. Direct @bot feeding passes L1
        ev_direct = _FakeEvent(
            sender_id="2725677369",
            sender_name="大肥鱼",
            umo="napcat:GroupMessage:751",
            group_id="751",
            comps=[At("3909610392"), Plain("给你端来一碗刚盛好的热白饭")],
        )
        txt3, at_bot3, foreign3 = extract_clean_body_and_targets(ev_direct)
        self.assertTrue(at_bot3)
        self.assertFalse(foreign3)
        self.assertTrue(l1_prescreen(txt3, is_group=True, bot_names=["星澜"], at_bot=at_bot3, has_foreign_at=foreign3))

        # 4. L2 veto checks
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
            actor_id="2725677369",
            actor_name="大肥鱼",
            group_id="751",
            source_umo="napcat:GroupMessage:751",
            message_id="m_1",
            is_group=True,
            is_admin=False,
            trust_tier="member",
        )
        # Unrelated % command must return None
        self.assertIsNone(
            handle_percent_command("%mail_item_by_id foo", identity=member_id, space_gm=self.gm, limiter=limiter)
        )
        # Non-admin %寄 must fail permission
        ok_perm, msg_perm = handle_percent_command(
            '%寄 {"name":"hack"}', identity=member_id, space_gm=self.gm, limiter=limiter
        )
        self.assertFalse(ok_perm)
        self.assertIn("权限不足", msg_perm)

        # Feeding arrival does NOT prematurely raise stomach_load!
        before_stomach = self.store.get_physiology().stomach_load
        ok_feed, _ = handle_percent_command(
            "%喂 热腾腾白米饭", identity=member_id, space_gm=self.gm, limiter=limiter
        )
        self.assertTrue(ok_feed)
        self.assertAlmostEqual(self.store.get_physiology().stomach_load, before_stomach, places=4)

        # Second feed within 60s hits cooldown
        ok_cd, msg_cd = handle_percent_command(
            "%喂 甜饼干",
            identity=PlatformIdentity(
                actor_id="2725677369",
                actor_name="大肥鱼",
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
        self.assertIn("冷却" if "冷却" in msg_cd else "等", msg_cd)

        # Admin /mail_item succeeds and strips forced emotion scripts
        admin_id = PlatformIdentity(
            actor_id="2394211873",
            actor_name="维C",
            group_id="",
            source_umo="napcat:FriendMessage:2394211873",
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
                sender_id="2725677369",
                sender_name="大肥鱼",
                umo="napcat:GroupMessage:751966140",
                group_id="751966140",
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

        # Actor eats it -> stomach_load rises ONLY now, item leaves active desk, second eat fails cleanly
        eat_msg = self.tools.space_interact(action="eat", target_event_id=eid, note="甜甜的")
        self.assertIn("吃掉了", eat_msg)
        self.assertGreater(self.store.get_physiology().stomach_load, before_stomach)
        self.assertEqual(self.store.get_stats()["items_active"], 0)

        eat_again = self.tools.space_interact(action="eat", target_event_id=eid)
        self.assertIn("没有找到", eat_again)

        # Scar provenance enforcement
        bad_scar = self.tools.space_write_trace(content="随便记一句", trace_type="scar", source_ref="")
        self.assertIn("必须指明来源", bad_scar)
        ok_scar = self.tools.space_write_trace(
            content="大肥鱼带过草莓大福", trace_type="scar", source_ref="napcat:751966140:m_tool_1", scope_tag="#群:751966140"
        )
        self.assertIn("刻痕", ok_scar)
        self.assertIn("大肥鱼带过草莓大福", self.gm.scars_file.read_text(encoding="utf-8"))

        # Thought pool management
        add_th = self.tools.inner_thought_manage(op="add", content="回头给维C画一张雪山图", urge_reason="刚才翻到旧草稿")
        self.assertIn("念头池", add_th)
        self.assertIn("雪山图", self.gm.thoughts_file.read_text(encoding="utf-8"))

        # Privacy-scoped LivingMemory bridge: group chat MUST NOT leak private memory!
        group_recall = self.tools.recall_peer_context(
            target_query="大肥鱼",
            current_umo="napcat:GroupMessage:751966140",
            is_group=True,
            is_admin_private=False,
        )
        self.assertIn("请大家吃夜宵", group_recall)
        self.assertNotIn("私聊悄悄说自己加班很累", group_recall)

        # Admin private chat CAN inspect cross-session context
        admin_recall = self.tools.recall_peer_context(
            target_query="大肥鱼",
            current_umo="napcat:FriendMessage:2394211873",
            is_group=False,
            is_admin_private=True,
        )
        self.assertIn("私聊悄悄说自己加班很累", admin_recall)

    def test_05_plugin_import_and_llm_tool_docstrings_valid(self) -> None:
        import importlib
        import os

        prev = os.getcwd()
        cw = self.root / "import_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            # Verify main.py compiles & AstrBot registers all @filter.llm_tool docstrings cleanly
            if str(PLUGIN_ROOT.parent) not in sys.path:
                sys.path.insert(0, str(PLUGIN_ROOT.parent))
            mod = importlib.import_module("astrbot_plugin_inner_habitat.main")
            self.assertEqual(mod.VERSION, "0.6.0")
        finally:
            os.chdir(prev)


if __name__ == "__main__":
    unittest.main(verbosity=2)

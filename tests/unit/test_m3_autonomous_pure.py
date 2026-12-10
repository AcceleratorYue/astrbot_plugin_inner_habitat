from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import (  # noqa: E402
    AutonomousController,
    AutonomousSessionManager,
    OutboundFloodGuard,
    build_autonomous_prompt,
    detect_endogenous_impulses,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class _MockConvMeta:
    def __init__(self, cid: str, umo: str) -> None:
        self.conversation_id = cid
        self.umo = umo


class _MockConvStore:
    def __init__(self) -> None:
        self.rows: dict[str, _MockConvMeta] = {}

    async def get_metadata(self, cid: str):
        return self.rows.get(cid)


class _MockDB:
    def __init__(self) -> None:
        self.conversation_store = _MockConvStore()
        self.seq = 0
        self.created_calls = 0

    async def create_conversation(self, *, user_id: str, platform_id: str, title: str = "", **kwargs):
        self.created_calls += 1
        self.seq += 1
        cid = f"auto_cid_{self.seq}"
        meta = _MockConvMeta(cid, user_id)
        self.conversation_store.rows[cid] = meta
        return meta


class _MockConvManager:
    def __init__(self) -> None:
        self.db = _MockDB()
        self.new_conversation_called = False
        self.sel_conv_id = "admin_active_private_cid_999"

    async def new_conversation(self, *args, **kwargs):
        self.new_conversation_called = True
        raise AssertionError("new_conversation() must NEVER be called for autonomous sessions!")


class _MockContext:
    def __init__(self) -> None:
        self.conversation_manager = _MockConvManager()


class TestM3AutonomousPure(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "Space"
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.space_root, self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.gm.rebuild_projections()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_isolated_cid_creation_and_rotation_without_hijack(self) -> None:
        async def run():
            ctx = _MockContext()
            mgr = AutonomousSessionManager(
                self.store, admin_umo="napcat:FriendMessage:10001", max_turns=5
            )
            cid1 = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid1, "auto_cid_1")
            self.assertFalse(ctx.conversation_manager.new_conversation_called)
            self.assertEqual(ctx.conversation_manager.sel_conv_id, "admin_active_private_cid_999")

            for _ in range(4):
                mgr.bump_turn()
            cid_same = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid_same, "auto_cid_1")

            mgr.bump_turn()
            cid2 = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid2, "auto_cid_2")
            self.assertEqual(ctx.conversation_manager.db.created_calls, 2)

        asyncio.run(run())

    def test_02_outbound_flood_guard_technical_only(self) -> None:
        fg = OutboundFloodGuard(min_interval_per_session_sec=30.0, dedup_window_sec=600.0)
        t0 = 1_000_000.0
        msg1 = [{"type": "plain", "text": "夜深了，早点睡呀"}]
        ok1, _ = fg.allow_send("napcat:GroupMessage:1001", msg1, now=t0)
        self.assertTrue(ok1)

        ok2, reason2 = fg.allow_send(
            "napcat:GroupMessage:1001", [{"type": "plain", "text": "另一句话"}], now=t0 + 10
        )
        self.assertFalse(ok2)
        self.assertIn("防洪", reason2)

        ok_diff, _ = fg.allow_send("napcat:FriendMessage:10001", msg1, now=t0 + 12)
        self.assertTrue(ok_diff)

        ok3, reason3 = fg.allow_send("napcat:GroupMessage:1001", msg1, now=t0 + 60)
        self.assertFalse(ok3)
        self.assertIn("重复", reason3)

        ok4, _ = fg.allow_send(
            "napcat:GroupMessage:1001", [{"type": "plain", "text": "刚画完雪山图给你看看"}], now=t0 + 65
        )
        self.assertTrue(ok4)

    def test_03_impulses_and_non_numeric_autonomous_prompt(self) -> None:
        now = time.time()
        self.gm.record_external_event(
            SpaceEvent(
                event_id="evt_auto_1",
                ts=now,
                kind="feed",
                actor_id="10002",
                actor_name="访客A",
                source_umo="napcat:GroupMessage:1001",
                trust_tier="member",
                item_key="tea",
                display_name="热乌龙茶",
                payload={"raw_text": "留了一杯热茶"},
                idempotency_key="auto_k1",
            ),
            create_item={"item_id": "item_tea", "physical_props": {"temp": "hot"}},
        )
        self.store.commit_affect_cas(
            run_id="ra",
            umo="napcat:GroupMessage:1001",
            turn_seq=1,
            base_state_version=0,
            evidence_mode="cot",
            new_snapshot=CommittedSnapshot(
                allostatic_drive="想自己待在空间里喝口热茶吹吹风",
                mood_summary_text="微微有点倦",
                updated_at=now,
            ),
            audit_payload={},
        )
        self.store.add_thought(
            thought_id="th_1",
            content="想把前几天画的星空脚本整理成技能",
            urge_reason="每次都要重新写一遍太麻烦",
            now=now,
        )
        self.gm.rebuild_projections(now=now)

        impulses = detect_endogenous_impulses(self.store, last_wake_at=now - 3600 * 3, now=now)
        self.assertGreaterEqual(len(impulses), 3)

        prompt = build_autonomous_prompt(self.store, self.gm, impulses=impulses, now=now)
        self.assertIn("热乌龙茶", prompt)
        self.assertIn("InnerHabitat Space GLANCE", prompt)
        self.assertIn("space_interact", prompt)
        self.assertIn("send_message_to_user", prompt)
        self.assertNotIn("0.", prompt)

    def test_04_empty_admin_umo_skips_safely(self) -> None:
        ctrl = AutonomousController(
            context=_MockContext(),
            config={"admin_umo": ""},
            store=self.store,
            space_gm=self.gm,
        )
        ok, msg = asyncio.run(ctrl.wake_once(reason="test", force=True))
        self.assertFalse(ok)
        self.assertIn("admin_umo", msg)

    def test_05_diary_cooldown_hint_and_idle_gap(self) -> None:
        now = time.time()
        # 2.5h idle is NOT enough to trigger idle-only wakeup anymore (requires >=3.5h)
        imp_25 = detect_endogenous_impulses(self.store, last_wake_at=now - 2.5 * 3600.0, now=now)
        self.assertEqual(imp_25, [])
        imp_40 = detect_endogenous_impulses(self.store, last_wake_at=now - 4.0 * 3600.0, now=now)
        self.assertEqual(len(imp_40), 1)

        # Within 3h of writing diary -> prompt advises against repetitive hourly logbook
        self.store.set_runtime_meta("last_diary_write_ts", str(now - 20 * 60))
        prompt = build_autonomous_prompt(self.store, self.gm, impulses=imp_40, now=now)
        self.assertIn("勿每轮重复按钟点报时", prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import (  # noqa: E402
    AUTONOMOUS_SOURCE_ID,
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


class _MockPlatform:
    def __init__(self, pid: str) -> None:
        from astrbot.core.platform.platform_metadata import PlatformMetadata

        self._meta = PlatformMetadata(name="aiocqhttp", description="mock", id=pid)

    def meta(self):
        return self._meta


class _MockQueue:
    def __init__(self) -> None:
        self.items = []

    async def put(self, item) -> None:
        self.items.append(item)


class _MockContext:
    def __init__(self) -> None:
        self.conversation_manager = _MockConvManager()
        self._queue = _MockQueue()
        self._platforms = {"napcat": _MockPlatform("napcat")}

    def get_platform_inst(self, pid: str):
        return self._platforms.get(pid)

    def get_event_queue(self):
        return self._queue


class TestM3Offline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "XingLan_Space"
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
                self.store, admin_umo="napcat:FriendMessage:2394211873", max_turns=5
            )
            cid1 = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid1, "auto_cid_1")
            self.assertFalse(ctx.conversation_manager.new_conversation_called)
            self.assertEqual(ctx.conversation_manager.sel_conv_id, "admin_active_private_cid_999")

            # Reuses cid1 before max_turns (4 < 5)
            for _ in range(4):
                mgr.bump_turn()
            cid_same = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid_same, "auto_cid_1")

            # Reaches max_turns (5 >= 5) -> rotates cleanly to auto_cid_2
            mgr.bump_turn()
            cid2 = await mgr.get_or_create_cid(ctx)
            self.assertEqual(cid2, "auto_cid_2")
            self.assertEqual(ctx.conversation_manager.db.created_calls, 2)

        asyncio.run(run())

    def test_02_real_agent_wakeup_event_and_admin_preemption(self) -> None:
        prev = os.getcwd()
        cw = self.root / "astrbot_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            async def run():
                ctx = _MockContext()
                ctrl = AutonomousController(
                    context=ctx,
                    config={
                        "admin_umo": "napcat:FriendMessage:2394211873",
                        "autonomous_idle_guard_seconds": 60,
                    },
                    store=self.store,
                    space_gm=self.gm,
                )
                # Non-forced wake blocked when admin spoke recently
                ctrl.notify_admin_activity(now=time.time())
                ok_defer, msg_defer = await ctrl.wake_once(reason="clock", force=False)
                self.assertFalse(ok_defer)
                self.assertIn("刚发言不久", msg_defer)

                # Forced wake queues real AgentWakeupEvent with full isolation extras
                ok_wake, _ = await ctrl.wake_once(reason="manual", force=True)
                self.assertTrue(ok_wake)
                self.assertEqual(len(ctx._queue.items), 1)
                ev = ctx._queue.items[0]
                self.assertEqual(ev.source, "background_task")
                self.assertEqual(ev.source_id, AUTONOMOUS_SOURCE_ID)
                self.assertEqual(ev.role, "admin")
                self.assertIsNotNone(ev.agent_session)
                self.assertEqual(ev.agent_session.session_id, "auto_cid_1")
                self.assertFalse(ev.get_extra("enable_streaming"))
                self.assertTrue(ev.get_extra("_send_gate_internal"))
                sig = ev.get_extra("_background_stop_signal")
                self.assertIsInstance(sig, asyncio.Event)
                self.assertFalse(sig.is_set())

                # Admin activity immediately trips stop_signal to yield lock
                ctrl.notify_admin_activity()
                self.assertTrue(sig.is_set())

            asyncio.run(run())
        finally:
            os.chdir(prev)

    def test_03_outbound_flood_guard_technical_only(self) -> None:
        fg = OutboundFloodGuard(min_interval_per_session_sec=30.0, dedup_window_sec=600.0)
        t0 = 1_000_000.0
        msg1 = [{"type": "plain", "text": "夜深了，早点睡呀"}]
        ok1, _ = fg.allow_send("napcat:GroupMessage:751", msg1, now=t0)
        self.assertTrue(ok1)

        # Same target < 30s -> blocked
        ok2, reason2 = fg.allow_send(
            "napcat:GroupMessage:751", [{"type": "plain", "text": "另一句话"}], now=t0 + 10
        )
        self.assertFalse(ok2)
        self.assertIn("防洪", reason2)

        # Different target -> ALLOWED immediately (no global daily cap!)
        ok_diff, _ = fg.allow_send("napcat:FriendMessage:2394211873", msg1, now=t0 + 12)
        self.assertTrue(ok_diff)

        # Exact duplicate text to same target even after 60s -> blocked
        ok3, reason3 = fg.allow_send("napcat:GroupMessage:751", msg1, now=t0 + 60)
        self.assertFalse(ok3)
        self.assertIn("重复", reason3)

        # New distinct text after interval -> allowed
        ok4, _ = fg.allow_send(
            "napcat:GroupMessage:751", [{"type": "plain", "text": "刚画完雪山图给你看看"}], now=t0 + 65
        )
        self.assertTrue(ok4)

    def test_04_impulses_and_non_numeric_autonomous_prompt(self) -> None:
        now = time.time()
        self.gm.record_external_event(
            SpaceEvent(
                event_id="evt_auto_1",
                ts=now,
                kind="feed",
                actor_id="2725677369",
                actor_name="大肥鱼",
                source_umo="napcat:GroupMessage:751966140",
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
            umo="napcat:GroupMessage:751966140",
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
        self.assertIn("XingLan Space GLANCE", prompt)
        self.assertIn("space_interact", prompt)
        self.assertIn("send_message_to_user", prompt)
        self.assertNotIn("0.", prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)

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

from core.autonomous_loop import build_autonomous_prompt, detect_endogenous_impulses  # noqa: E402
from core.continuity_monitor import ContinuityMonitor  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV14Continuity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.gm.rebuild_projections()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_napcat_ws_disconnect_debounce_and_inbound_recovery(self) -> None:
        now = time.time()
        mon = ContinuityMonitor(boot_ts=now - 120.0)

        fake_bot = type(
            "CQBot",
            (),
            {"_wsr_api_clients": {}, "_wsr_event_clients": set()},
        )()
        fake_inst = type(
            "Inst",
            (),
            {"meta": lambda _s: type("M", (), {"id": "napcat", "name": "aiocqhttp"})(), "bot": fake_bot},
        )()
        fake_ctx = type(
            "Ctx",
            (),
            {"platform_manager": type("PM", (), {"get_insts": lambda _s: [fake_inst]})()},
        )()

        probe1 = asyncio.run(mon.probe_napcat_platform(fake_ctx, now=now))
        self.assertEqual(probe1.status, "ws_disconnected")
        # 1st fail only debounces
        t1, w1 = mon.step_protocol_state(self.store, probe1, now=now)
        self.assertEqual(t1, "pending_fail")
        self.assertIsNone(w1)

        # 2nd fail confirms offline
        t2, w2 = mon.step_protocol_state(self.store, probe1, now=now + 30.0)
        self.assertEqual(t2, "entered_offline")
        self.assertIsNotNone(w2)
        assert w2 is not None
        self.assertIsNone(w2.ended_at)

        # Projector & Autonomous prompt surface objective blackout boundary & suppress QQ sends
        proj = Projector(self.store, max_chars=420)
        ctx_txt, _ = proj.build_context_text(
            actor_id="admin", actor_name="主人", is_group=False, protocol_snap=mon.protocol_snap, now=now + 120.0
        )
        self.assertIn("外部通信盲区", ctx_txt)
        self.assertIn("严禁凭空编造", ctx_txt)

        imps = detect_endogenous_impulses(self.store, last_wake_at=now, now=now + 120.0)
        self.assertTrue(any("协议端已断开" in i for i in imps))
        auto_p = build_autonomous_prompt(
            self.store, self.gm, impulses=imps, protocol_snap=mon.protocol_snap, now=now + 120.0
        )
        self.assertIn("请勿尝试调用 `send_message_to_user`", auto_p)

        # Inbound message proves NapCat came back -> closes outage window cleanly
        closed = mon.notify_inbound_napcat_message(self.store, now=now + 600.0)
        self.assertIsNotNone(closed)
        assert closed is not None
        self.assertAlmostEqual(closed.duration_sec, 600.0, delta=2.0)
        self.gm.rebuild_projections(now=now + 600.0)
        blk_md = self.gm.blackout_file.read_text(encoding="utf-8")
        self.assertIn("协议端离线", blk_md)

    def test_02_qq_offline_while_ws_connected(self) -> None:
        now = time.time()
        mon = ContinuityMonitor(boot_ts=now - 120.0)

        async def _fake_get_status(**_kw):
            return {"online": False, "good": False}

        fake_bot = type(
            "CQBot",
            (),
            {"_wsr_api_clients": {"12345": object()}, "_wsr_event_clients": {object()}, "get_status": _fake_get_status},
        )()
        fake_inst = type(
            "Inst",
            (),
            {"meta": lambda _s: type("M", (), {"id": "napcat", "name": "aiocqhttp"})(), "bot": fake_bot},
        )()
        fake_ctx = type(
            "Ctx",
            (),
            {"platform_manager": type("PM", (), {"get_insts": lambda _s: [fake_inst]})()},
        )()

        probe = asyncio.run(mon.probe_napcat_platform(fake_ctx, now=now))
        self.assertEqual(probe.status, "qq_offline")
        self.assertTrue(probe.ws_connected)
        self.assertFalse(probe.qq_online)

    def test_03_hibernation_dual_anchor_and_reload_filter(self) -> None:
        t0 = 1_765_000_000.0
        # 1. Short reload (45s < 180s) -> ignored, NOT recorded as hibernation!
        ContinuityMonitor.record_alive_pulse(self.store, now=t0)
        ContinuityMonitor.record_clean_shutdown(self.store, now=t0 + 10.0)
        short_hib = ContinuityMonitor.reconcile_startup_hibernation(
            self.store, now=t0 + 55.0, min_gap_sec=180.0
        )
        self.assertIsNone(short_hib)

        # 2. Long graceful shutdown (14h) -> recorded as hibernation(graceful_stop)
        ContinuityMonitor.record_clean_shutdown(self.store, now=t0)
        long_hib = ContinuityMonitor.reconcile_startup_hibernation(
            self.store, now=t0 + 14 * 3600.0, min_gap_sec=180.0
        )
        self.assertIsNotNone(long_hib)
        assert long_hib is not None
        self.assertEqual(long_hib.kind, "hibernation")
        self.assertEqual(long_hib.sub_reason, "graceful_stop")
        self.assertIn("14小时", long_hib.to_dict()["duration_zh"])

        # 3. Unexpected power loss / crash (clean_shutdown_at cleared, only last_alive_at exists)
        t1 = t0 + 20 * 3600.0
        ContinuityMonitor.record_alive_pulse(self.store, now=t1)
        crash_hib = ContinuityMonitor.reconcile_startup_hibernation(
            self.store, now=t1 + 3600.0, min_gap_sec=180.0
        )
        self.assertIsNotNone(crash_hib)
        assert crash_hib is not None
        self.assertEqual(crash_hib.sub_reason, "unexpected_halt")

    def test_04_epistemic_surface_turns_and_seven_day_retrospective_recall(self) -> None:
        now = time.time()
        hib = ContinuityMonitor.reconcile_startup_hibernation(
            self.store,
            now=now,
            force_simulated_gap_sec=4 * 3600.0,
            surface_hours=2.0,
        )
        assert hib is not None
        proj = Projector(self.store, max_chars=420)

        # First 3 turns surface active hibernation window and increment turns_surfaced
        req = type("Req", (), {"extra_user_content_parts": []})()
        for _ in range(3):
            proj.inject_into_request(
                req, actor_id="10001", actor_name="主人", is_group=False, now=now + 60.0
            )
        rows = self.store.list_blackout_windows(limit=5)
        self.assertEqual(rows[0].turns_surfaced, 3)

        # Even 1 day later (past surface_until & >= 3 turns), asking about absence triggers 7-day recall!
        future = now + 26 * 3600.0
        txt_late, _ = proj.build_context_text(
            actor_id="10001",
            actor_name="主人",
            is_group=False,
            user_text="昨天你是不是掉线了，那会儿群里发啥了？",
            now=future,
        )
        self.assertIn("近期离线留档", txt_late)
        self.assertIn("严禁凭空编造", txt_late)


if __name__ == "__main__":
    unittest.main(verbosity=2)

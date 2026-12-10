from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.biorhythm import (  # noqa: E402
    BiorhythmEngine,
    BiorhythmParams,
    BiorhythmState,
    compute_circadian_wave,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import PhysiologyState  # noqa: E402
from core.projector import Projector  # noqa: E402


class TestV09Biorhythm(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_two_process_sleep_wake_and_wake_inertia(self) -> None:
        params = BiorhythmParams(sleep_start_hour=1.0, sleep_end_hour=7.0)
        t_morning = datetime(2026, 12, 10, 7, 30).timestamp()
        bio = BiorhythmState(
            sleep_pressure=0.14,
            social_energy=0.90,
            is_sleeping=False,
            last_wake_at=t_morning,
            last_chat_at=t_morning,
            updated_at=t_morning,
        )

        # Wakefulness builds Process S across 16 hours to midnight
        for step in range(1, 33):  # +16h => 23:30
            now = t_morning + step * 1800.0
            bio = BiorhythmEngine.advance(bio, now=now, params=params)
        self.assertGreater(bio.sleep_pressure, 0.55)
        self.assertEqual(bio.phase, "wind_down")

        # Advance into 02:30 sleep window -> enters deep_sleep with sharply reduced reply_desire
        t_night = datetime(2026, 12, 11, 2, 30).timestamp()
        bio_sleep = BiorhythmEngine.advance(bio, now=t_night, curfew_active=True, params=params)
        self.assertTrue(bio_sleep.is_sleeping)
        self.assertEqual(bio_sleep.phase, "deep_sleep")
        self.assertLess(bio_sleep.reply_desire, 0.25)
        self.assertLess(bio_sleep.budget_scale, 0.5)
        self.assertGreaterEqual(bio_sleep.attention_threshold_offset, 1.3)

        # Repeated nocturnal pings raise woken_turns_during_sleep & drop desire even lower,
        # forcing strong silence tendency; urgent task wakes cleanly without blocking!
        bio_woken1 = BiorhythmEngine.advance(
            bio_sleep, now=t_night + 120, curfew_active=True, params=params, chat_turn_occurred=True
        )
        self.assertEqual(bio_woken1.woken_turns_during_sleep, 1)
        self.assertEqual(bio_woken1.silence_tendency, "strong")

        # At 07:15 outside sleep window -> wakes up with Process W sleep_inertia > 0.3
        t_wake = datetime(2026, 12, 11, 7, 15).timestamp()
        bio_wake = BiorhythmEngine.advance(bio_sleep, now=t_wake, curfew_active=False, params=params)
        self.assertFalse(bio_wake.is_sleeping)
        self.assertEqual(bio_wake.phase, "wake_inertia")
        self.assertGreater(bio_wake.sleep_inertia, 0.30)

        # +60 min later sleep_inertia has faded into morning_clear
        bio_clear = BiorhythmEngine.advance(bio_wake, now=t_wake + 3600.0, params=params)
        self.assertEqual(bio_clear.phase, "morning_clear")
        self.assertLess(bio_clear.sleep_inertia, 0.14)

    def test_02_social_burst_triggers_mira_dark_phase_and_somatic_modulation(self) -> None:
        params = BiorhythmParams(sleep_start_hour=1.0, sleep_end_hour=7.0)
        t0 = datetime(2026, 12, 10, 19, 30).timestamp()
        bio = BiorhythmState(
            sleep_pressure=0.40,
            social_energy=0.85,
            is_sleeping=False,
            last_wake_at=t0 - 12 * 3600,
            last_chat_at=t0,
            updated_at=t0,
        )
        # Normal evening -> evening_bright
        bio_ev = BiorhythmEngine.advance(bio, now=t0 + 60, params=params)
        self.assertEqual(bio_ev.phase, "evening_bright")
        self.assertGreater(bio_ev.budget_scale, 1.0)
        self.assertLess(bio_ev.attention_threshold_offset, 0.0)

        # Heavy rapid high-strain chat burst drains social_energy into Mira dark_phase_rest!
        cur = bio_ev
        for i in range(18):
            cur = BiorhythmEngine.advance(
                cur,
                now=t0 + 120 + i * 90.0,
                allostatic_load=0.80,
                params=params,
                chat_turn_occurred=True,
                turn_intensity=1.2,
            )
        self.assertEqual(cur.phase, "dark_phase_rest")
        self.assertLess(cur.social_energy, 0.28)
        self.assertEqual(cur.silence_tendency, "mild")
        self.assertGreaterEqual(cur.attention_threshold_offset, 0.50)

        # Postprandial food coma lowers budget_scale & desire compared to pre-meal
        t_noon = datetime(2026, 12, 10, 13, 20).timestamp()
        phys_full = PhysiologyState(stomach_load=0.88, hydration=0.75, last_feed_at=t_noon - 600, updated_at=t_noon)
        phys_norm = PhysiologyState(stomach_load=0.45, hydration=0.75, last_feed_at=t_noon - 7200, updated_at=t_noon)
        b_base = BiorhythmState(sleep_pressure=0.35, social_energy=0.85, updated_at=t_noon - 60)
        b_full = BiorhythmEngine.advance(b_base, now=t_noon, phys=phys_full, params=params)
        b_norm = BiorhythmEngine.advance(b_base, now=t_noon, phys=phys_norm, params=params)
        self.assertLess(b_full.reply_desire, b_norm.reply_desire)
        self.assertLess(b_full.budget_scale, b_norm.budget_scale)

    def test_03_non_numeric_projector_rendering_and_persistence(self) -> None:
        t_night = datetime(2026, 12, 11, 2, 30).timestamp()
        bio = self.store.advance_biorhythm(
            now=t_night,
            curfew_active=True,
            params=BiorhythmParams(sleep_start_hour=0.0, sleep_end_hour=6.0),
        )
        self.assertTrue(bio.is_sleeping)
        loaded = self.store.get_biorhythm_state()
        self.assertEqual(loaded.phase, "deep_sleep")

        proj = Projector(self.store, max_chars=420)
        txt, _ = proj.build_context_text(
            actor_id="10001",
            actor_name="Owner",
            is_group=False,
            current_umo="napcat:FriendMessage:10001",
            biorhythm=loaded,
            now=t_night,
        )
        self.assertIn("身体节律", txt)
        self.assertIn("说话节奏", txt)
        self.assertIn("keep_silent", txt)
        self.assertNotIn("0.", txt)  # Zero raw floats exposed to main LLM!
        self.assertLessEqual(len(txt), 420)

    def test_04_circadian_wave_diurnal_shape(self) -> None:
        params = BiorhythmParams(sleep_start_hour=1.0, sleep_end_hour=7.0)
        c_04 = compute_circadian_wave(4.0, params)
        c_10 = compute_circadian_wave(10.0, params)
        c_15 = compute_circadian_wave(15.0, params)
        c_20 = compute_circadian_wave(20.0, params)
        # Nocturnal trough < morning/evening peaks; evening peak > post-lunch afternoon level
        self.assertLess(c_04, -0.8)
        self.assertGreater(c_10, 0.2)
        self.assertGreater(c_20, c_15)


if __name__ == "__main__":
    unittest.main(verbosity=2)

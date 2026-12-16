from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.item_catalog import SubstanceMetabolismEngine  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV218PKBugfixes(unittest.TestCase):
    def test_01_zero_order_alcohol_mec_cutoffs_and_no_36h_tail(self) -> None:
        # 1. Alcohol zero-order linear ADH clearance (8.5 ml/h): 14ml clears completely in ~1.8h (no 15h tail!)
        self.assertEqual(SubstanceMetabolismEngine.decay_loads({"alcohol": 14.0}, 1.8), {})
        # 2. Caffeine 65mg clears below 12mg MEC within 12h instead of lingering for 36h
        self.assertEqual(SubstanceMetabolismEngine.decay_loads({"caffeine": 65.0}, 12.0), {})
        # 3. Warm comfort / spice / cold_shock clear cleanly within 2.5h instead of 7h+
        self.assertEqual(
            SubstanceMetabolismEngine.decay_loads({"warm_comfort": 1.8, "spice": 1.4, "cold_shock": 1.2}, 2.5),
            {},
        )

    def test_02_pre_ingest_decay_and_lazy_get_physiology_projection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                st.record_space_event(
                    SpaceEvent(
                        event_id="ev_t1", ts=now - 10 * 3600, kind="feed",
                        actor_id="1", actor_name="主人", source_umo="u1", trust_tier="admin",
                        item_key="tea", display_name="热乌龙茶", idempotency_key="t1",
                    ),
                    create_item={"physical_props": {"servings_total": 3, "servings_remaining": 3}},
                )
                ok, _ = gm.consume_item_via_actor(action="drink", target_event_id="ev_t1", portions=1, now=now - 8 * 3600)
                self.assertTrue(ok)
                # Lazy read projection at `now` cleanly zeroes out expired 8h-old tea without calling advance_time()
                self.assertEqual(st.get_physiology(now=now).substance_load, {})
                # Pre-ingest decay bug fix: consuming another cup at `now` does NOT stack onto un-decayed old tea
                ok2, _ = gm.consume_item_via_actor(action="drink", target_event_id="ev_t1", portions=1, now=now)
                self.assertTrue(ok2)
                self.assertLess(st.get_physiology(now=now).substance_load.get("caffeine", 0.0), 45.0)
            finally:
                st.close()

    def test_03_partly_cloudy_vs_cloudy_separation(self) -> None:
        from core.weather_engine import infer_weather_kind

        self.assertEqual(infer_weather_kind("晴朗", False, wmo_code=0), "clear")
        self.assertEqual(infer_weather_kind("多云", False, wmo_code=2), "partly_cloudy")
        self.assertEqual(infer_weather_kind("微风多云", False), "partly_cloudy")
        self.assertEqual(infer_weather_kind("阴云微沉", False, wmo_code=3), "cloudy")
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")
        html = (PLUGIN_ROOT / "views" / "habitatConsole" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-weather="partly_cloudy"', css)
        self.assertIn('data-set-weather="partly_cloudy"', html)


if __name__ == "__main__":
    unittest.main(verbosity=2)

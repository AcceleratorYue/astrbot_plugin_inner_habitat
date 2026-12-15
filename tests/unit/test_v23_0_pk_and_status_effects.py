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

from core.item_catalog import SubstanceMetabolismEngine  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class TestV230PKAndStatusEffects(unittest.TestCase):
    def test_01_differentiated_pk_zero_order_alcohol_mec_cutoff_and_no_long_tail(self) -> None:
        # 1. Alcohol uses zero-order linear ADH clearance (8.5 ml/h): 14ml clears cleanly to 0 in ~1.8h (not 15h!)
        p1, d1, _ = SubstanceMetabolismEngine.step_pk_and_effects(
            {"alcohol": 11.0}, {"alcohol": 3.0}, [], dt_hours=2.0, now=10000.0
        )
        self.assertNotIn("alcohol", p1)
        self.assertNotIn("alcohol", d1)

        # 2. Caffeine 65mg clears below MEC (12mg) in 12h instead of lingering for 36h!
        p_caf, d_caf, _ = SubstanceMetabolismEngine.step_pk_and_effects(
            {"caffeine": 65.0}, {}, [], dt_hours=12.0, now=10000.0
        )
        self.assertNotIn("caffeine", p_caf)
        self.assertNotIn("caffeine", d_caf)

        # 3. Warm comfort & spice TRP sensory signals clear within 2h instead of 7h+
        p_trp, d_trp, _ = SubstanceMetabolismEngine.step_pk_and_effects(
            {"warm_comfort": 1.8, "spice": 1.4, "cold_shock": 1.2}, {}, [], dt_hours=2.5, now=10000.0
        )
        self.assertEqual(p_trp, {})
        self.assertEqual(d_trp, {})

    def test_02_mc_status_effects_upgrade_biphasic_followup_and_antidotes(self) -> None:
        now = 1797328800.0  # 2026-12-15 18:00? Actually let's use noon explicitly
        from datetime import datetime
        noon = datetime(2026, 12, 15, 12, 0).timestamp()

        # 1. Heavy sweets (40g sugar) -> sugar_rush II -> expires -> spawns sugar_crash -> black coffee cures sugar_crash!
        p, d, effs, _ = SubstanceMetabolismEngine.ingest_with_effects(
            {}, {}, [], {"sugar": 42.0}, item_name="焦糖千层蛋糕", category="food", now=noon
        )
        sr = next((e for e in effs if e.effect_id == "sugar_rush"), None)
        self.assertIsNotNone(sr)
        self.assertEqual(sr.amplifier, 1)  # II

        # Step +3.5h -> sugar clears -> biphasic sugar_crash spawns automatically!
        p2, d2, effs2 = SubstanceMetabolismEngine.step_pk_and_effects(p, d, effs, dt_hours=3.5, now=noon + 3.5 * 3600.0)
        self.assertTrue(any(e.effect_id == "sugar_crash" for e in effs2))

        # Drink daytime black coffee -> cures sugar_crash immediately!
        p3, d3, effs3, notes3 = SubstanceMetabolismEngine.ingest_with_effects(
            p2, d2, effs2, {"caffeine": 95.0}, item_name="冰美式咖啡", category="drink", now=noon + 3.6 * 3600.0
        )
        self.assertFalse(any(e.effect_id == "sugar_crash" for e in effs3))
        self.assertTrue(any(e.effect_id == "caffeinated" for e in effs3))
        self.assertTrue(any("糖晕" in n for n in notes3))

        # 2. Caffeine overdose (caffeine_jitter II) -> tea (L-theanine) softens/downgrades it!
        pj, dj, ej, _ = SubstanceMetabolismEngine.ingest_with_effects(
            {}, {}, [], {"caffeine": 300.0}, item_name="浓缩咖啡", category="drink", now=noon
        )
        cj = next(e for e in ej if e.effect_id == "caffeine_jitter")
        self.assertEqual(cj.amplifier, 1)
        pj2, dj2, ej2, notes_tea = SubstanceMetabolismEngine.ingest_with_effects(
            pj, dj, ej, {"theanine": 35.0, "warm_comfort": 0.6}, item_name="热乌龙茶", category="drink", now=noon + 60
        )
        cj_after = next(e for e in ej2 if e.effect_id == "caffeine_jitter")
        self.assertEqual(cj_after.amplifier, 0)  # downgraded II -> I
        self.assertTrue(any("茶氨酸" in n for n in notes_tea))

        # 3. Drunk (38ml alcohol) clears -> spawns hangover -> warm water halves hangover AND cures frost_chill!
        pa, da, ea, _ = SubstanceMetabolismEngine.ingest_with_effects(
            {}, {}, [], {"alcohol": 38.0, "cold_shock": 1.2}, item_name="冰威士忌", category="drink", now=noon
        )
        self.assertTrue(any(e.effect_id == "drunk" for e in ea))
        self.assertTrue(any(e.effect_id == "frost_chill" for e in ea))
        # Step 5h -> alcohol linearly cleared to 0 -> hangover spawns
        pa2, da2, ea2 = SubstanceMetabolismEngine.step_pk_and_effects(pa, da, ea, dt_hours=5.0, now=noon + 5 * 3600.0)
        self.assertEqual(pa2.get("alcohol", 0.0), 0.0)
        ho = next((e for e in ea2 if e.effect_id == "hangover"), None)
        self.assertIsNotNone(ho)
        rem_before = ho.expires_at - (noon + 5 * 3600.0)
        # Also inject frost_chill + drink warm water -> cures frost_chill & halves hangover!
        ea2.append(SubstanceMetabolismEngine._make_effect("frost_chill", now=noon + 5 * 3600.0))
        _, _, ea3, notes_w = SubstanceMetabolismEngine.ingest_with_effects(
            pa2, da2, ea2, {"hydration": 0.3, "warm_comfort": 0.8}, item_name="蜂蜜温水", category="drink", now=noon + 5 * 3600.0 + 60
        )
        self.assertFalse(any(e.effect_id == "frost_chill" for e in ea3))
        ho_after = next(e for e in ea3 if e.effect_id == "hangover")
        self.assertLess(ho_after.expires_at - (noon + 5 * 3600.0 + 60), rem_before * 0.65)
        self.assertTrue(any("宿醉" in n for n in notes_w))

    def test_03_pre_ingest_decay_lazy_get_physiology_and_webui_payload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                st.record_space_event(
                    SpaceEvent(
                        event_id="ev_tea1", ts=now - 10 * 3600, kind="feed",
                        actor_id="1", actor_name="主人", source_umo="u1", trust_tier="admin",
                        item_key="tea", display_name="热乌龙茶", idempotency_key="it1",
                    ),
                    create_item={"physical_props": {"servings_total": 3, "servings_remaining": 3}},
                )
                ok, _ = gm.consume_item_via_actor(action="drink", target_event_id="ev_tea1", portions=1, now=now - 8 * 3600)
                self.assertTrue(ok)
                # Lazy read at `now` (+8h later) cleanly decays & removes expired effects without waiting for advance_time!
                phys_lazy = st.get_physiology(now=now)
                self.assertEqual(phys_lazy.substance_load, {})
                self.assertEqual([e for e in phys_lazy.active_effects if e.expires_at > now], [])

                # Pre-ingest decay bug check: eating another portion at `now` does NOT sum un-decayed +8h-ago tea!
                ok2, _ = gm.consume_item_via_actor(action="drink", target_event_id="ev_tea1", portions=1, now=now)
                self.assertTrue(ok2)
                phys_now = st.get_physiology(now=now)
                self.assertLess(phys_now.substance_load.get("caffeine", 0.0), 45.0)
                self.assertGreater(len(phys_now.active_effects), 0)

                # WebUI physiology JSON serialization includes active_effects & gut_depot & pk_meta
                from tests.unit.test_webui_api_and_assets import _MockPlugin

                plg = _MockPlugin(root / "webui_root")
                old_store = plg._store
                plg._store = st
                plg._space_gm = gm
                try:
                    api = HabitatWebApi(plg)
                    ov = api.build_overview_payload()
                    self.assertEqual(ov["version"], "0.23.0-alpha")
                    self.assertIn("active_effects", ov["physiology"])
                    self.assertIn("gut_depot", ov["physiology"])
                    self.assertTrue(any(e["effect_id"] == "zen_tea" for e in ov["physiology"]["active_effects"]))
                finally:
                    old_store.close()
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

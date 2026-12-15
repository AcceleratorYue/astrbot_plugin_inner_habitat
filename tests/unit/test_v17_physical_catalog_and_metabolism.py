from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.biorhythm import BiorhythmEngine, BiorhythmParams  # noqa: E402
from core.item_catalog import (  # noqa: E402
    SubstanceMetabolismEngine,
    check_forbidden_contraband,
    infer_item_profile_via_gm,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import ExtractorHealth, SpaceEvent  # noqa: E402
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
    handle_percent_command,
    l1_prescreen,
    validate_l2_nl_json,
)
from core.space_gm import SpaceGM  # noqa: E402


class TestV17PhysicalCatalogAndMetabolism(unittest.TestCase):
    def test_01_contraband_ban_alcohol_allowance_and_whimsical_inedible(self) -> None:
        # 1. Hard contraband check rejects drugs, betel nut, cigarettes
        for bad in ("香烟", "给你一根电子烟", "槟榔", "大麻"):
            is_bad, _ = check_forbidden_contraband(bad)
            self.assertTrue(is_bad, bad)

        # Alcohol is explicitly NOT contraband!
        self.assertFalse(check_forbidden_contraband("青梅酒")[0])
        self.assertFalse(check_forbidden_contraband("冰啤酒")[0])

        # 2. L2 NL rejects contraband even if LLM tried to accept
        l2_bad = validate_l2_nl_json(
            json.dumps(
                {
                    "is_spatial_act": True,
                    "is_addressed_to_bot_or_space": True,
                    "is_forbidden_contraband": False,
                    "confidence": 0.95,
                    "act_kind": "feed",
                    "item_or_action": "一包香烟",
                }
            )
        )
        self.assertFalse(l2_bad.accepted)
        self.assertIn("forbidden_contraband", l2_bad.reason)

        # 3. Relaxed L1 catches whimsical abstract gift & drink offers
        self.assertTrue(
            l1_prescreen("给你一坨代码", is_group=False, bot_names=["星澜"], at_bot=False, has_foreign_at=False)
        )
        self.assertTrue(
            l1_prescreen("来一杯青梅酒", is_group=False, bot_names=["星澜"], at_bot=False, has_foreign_at=False)
        )

        # 4. %喂 rejects contraband cleanly before touching DB
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "h.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            try:
                ident = PlatformIdentity("1001", "Tester", "", "u1", "m1", False, False, "member")
                lim = InteractionRateLimiter(cooldown_sec=0)
                ok_c, msg_c = handle_percent_command("%喂 一颗槟榔", identity=ident, space_gm=gm, limiter=lim)
                self.assertFalse(ok_c)
                self.assertIn("禁止", msg_c)

                # Whimsical inedible item can be placed/inspected, but NOT eaten!
                ok_w, _ = handle_percent_command("%喂 一坨代码", identity=ident, space_gm=gm, limiter=lim)
                self.assertTrue(ok_w)
                ok_eat, msg_eat = gm.consume_item_via_actor(action="eat")
                self.assertFalse(ok_eat)
                self.assertIn("不是能吃喝的", msg_eat)
            finally:
                st.close()

    def test_02_differentiated_caffeine_overdose_alcohol_tipsy_and_pk_decay(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "h.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                # A. 1 cup black coffee -> light alertness; 3 cups -> caffeine overdose!
                st.record_space_event(
                    SpaceEvent(
                        event_id="ev_cof",
                        ts=now,
                        kind="feed",
                        actor_id="1",
                        actor_name="主人",
                        source_umo="u1",
                        trust_tier="admin",
                        item_key="black_coffee",
                        display_name="热美式",
                        idempotency_key="kc1",
                    ),
                    create_item={"physical_props": {"servings_total": 4, "servings_remaining": 4}},
                )
                ok1, msg1 = gm.consume_item_via_actor(action="drink", target_event_id="ev_cof", portions=1, now=now + 10)
                self.assertTrue(ok1)
                self.assertIn("专注", msg1)
                phys1 = st.get_physiology()
                self.assertAlmostEqual(
                    phys1.substance_load["caffeine"] + phys1.gut_depot.get("caffeine", 0.0),
                    95.0,
                    places=1,
                )

                # Drink 2 more -> 285mg caffeine overdose -> palpitations & fragmented sleep!
                ok2, msg2 = gm.consume_item_via_actor(action="drink", target_event_id="ev_cof", portions=2, now=now + 20)
                self.assertTrue(ok2)
                self.assertIn("过量", msg2)
                phys2 = st.get_physiology()
                eff2 = SubstanceMetabolismEngine.evaluate_effects(phys2.substance_load)
                self.assertTrue(eff2["caffeine_overdose"])
                self.assertGreater(eff2["frag_bump"], 0.0)
                self.assertLess(eff2["sleep_drive_offset"], -0.15)

                # Verify BiorhythmEngine picks up caffeine sleep suppression & frag bump
                bio = BiorhythmEngine.advance(
                    st.get_biorhythm_state(),
                    now=now + 1800,
                    curfew_active=True,
                    params=BiorhythmParams(),
                    phys=phys2,
                )
                self.assertGreater(bio.sleep_fragmentation, 0.0)

                # Verify 4.5h two-compartment PK decays ~285mg caffeine down cleanly (~142.5mg +/- 10mg)
                st.advance_time(now=now + 20 + 4.5 * 3600.0)
                phys_5h = st.get_physiology()
                self.assertAlmostEqual(phys_5h.substance_load["caffeine"], 142.5, delta=12.0)

                # B. Alcohol special effects (微醺 tipsy -> loosens guard, nudges approach)
                st.record_space_event(
                    SpaceEvent(
                        event_id="ev_wine",
                        ts=now + 20000,
                        kind="feed",
                        actor_id="1",
                        actor_name="主人",
                        source_umo="u1",
                        trust_tier="admin",
                        item_key="plum_wine",
                        display_name="青梅酒",
                        idempotency_key="kw1",
                    ),
                    create_item={"physical_props": {"servings_total": 4, "servings_remaining": 4}},
                )
                ok_w, msg_w = gm.consume_item_via_actor(action="drink", target_event_id="ev_wine", portions=1, now=now + 20010)
                self.assertTrue(ok_w)
                self.assertIn("微醺", msg_w)
                snap = st.get_committed_snapshot()
                self.assertIn("approach", snap.fast_tensions)
            finally:
                st.close()

    def test_03_gm_inference_caches_novel_item_and_admin_edits_persist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = MemoryFieldStore(Path(td) / "h.db")
            try:
                mock_json = json.dumps(
                    {
                        "item_key": "osmanthus_latte",
                        "category": "drink",
                        "culinary_values": {"tea_coffee": 0.7, "dairy": 0.6, "sweetener": 0.5},
                        "phys_effects": {"caffeine": 60.0, "sugar": 14.0, "hydration": 0.18, "warm_comfort": 0.6, "thermal": "warm"},
                        "mood_effects": {"comfort": 0.35, "focus_boost": 0.2, "approach_delta": 0.04},
                        "craft_role": "finished",
                        "shelf_life_hours": 6.0,
                        "inedible": False,
                        "forbidden": False,
                        "gm_reasoning": "桂花香气伴随拿铁温和咖啡因与奶香",
                    },
                    ensure_ascii=False,
                )

                class _Ctx:
                    async def llm_generate_with_fallback(self, **kw):
                        return type("R", (), {"completion_text": mock_json})()

                prof = asyncio.run(
                    infer_item_profile_via_gm(
                        _Ctx(),
                        ExtractorHealth(available=True, source="test", provider_id="gm"),
                        "桂花厚乳拿铁",
                    )
                )
                self.assertEqual(prof.item_key, "osmanthus_latte")
                st.upsert_item_profile(prof)
                hit = st.lookup_item_profile("一杯桂花厚乳拿铁")
                self.assertEqual(hit.item_key, "osmanthus_latte")
                self.assertAlmostEqual(hit.phys_effects["caffeine"], 60.0)
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

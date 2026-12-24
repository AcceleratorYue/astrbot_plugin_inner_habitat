from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.crafting import default_recipes  # noqa: E402
from core.home_space import HomeSpaceEngine  # noqa: E402
from core.item_catalog import SubstanceMetabolismEngine, resolve_incoming_item  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import HomeState, SpaceEvent  # noqa: E402
from core.nl_interaction import InteractionRateLimiter, PlatformIdentity, handle_percent_command  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.storage_engine import StorageEngine  # noqa: E402
from core.weather_engine import WeatherSnapshot  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
from tests.unit.test_v21_6_beta_generic import _MockPlugin  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV230BetaGenericSyncAnd3D(unittest.TestCase):
    def test_01_microclimate_hvac_window_wetness_and_thermal_food(self) -> None:
        now = time.time()
        ws_storm = WeatherSnapshot(
            source="open_meteo",
            city_label="测试海城",
            season_zh="冬",
            temp_c=1.0,
            apparent_temp_c=-2.0,
            weather_label="大雨倾盆",
            weather_kind="rain",
            is_rain_or_snow=True,
            precip_mm=3.5,
            wind_kmh=28.0,
            humidity_pct=92.0,
        )
        h0 = HomeState(indoor_temp_c=21.0, indoor_humidity=48.0, hvac_mode="off", window_state="open", climate_updated_at=now - 1800)
        h1 = HomeSpaceEngine.step_indoor_climate(h0, now=now, weather_snap=ws_storm, outfit_clo=0.50)
        self.assertLess(h1.indoor_temp_c, 16.0)
        self.assertGreater(h1.wetness, 20.0)
        self.assertTrue(bool(h1.draft_alert))
        self.assertIn(h1.climate_comfort, {"freezing", "chilly"})

        h2 = HomeSpaceEngine.set_window(h1, "closed", now=now)
        h2 = HomeSpaceEngine.set_hvac(h2, "heat", 24.0, now=now)
        h3 = HomeSpaceEngine.step_indoor_climate(h2, now=now + 3600, weather_snap=ws_storm, outfit_clo=0.88)
        self.assertGreater(h3.indoor_temp_c, h1.indoor_temp_c)
        self.assertLess(h3.wetness, h1.wetness)
        h4 = HomeSpaceEngine.apply_thermal_food_effect(h3, "hot", now=now + 3600)
        self.assertGreater(h4.body_temp_offset, h3.body_temp_offset)

    def test_02_unified_item_resolver_containers_stacking_codex_and_salvage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", st, persona_name="小橘", world_name="橘子小屋")
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                cat = st.list_item_catalog()
                # Contraband + self recursion guards
                self.assertTrue(resolve_incoming_item("手榴弹", catalog=cat).rejected)
                self.assertTrue(resolve_incoming_item("小橘", catalog=cat, persona_name="小橘").rejected)

                # Curio auto-routed to dimension_vault & inedible
                spec_curio = resolve_incoming_item("一坨赛博代码", catalog=cat)
                self.assertTrue(spec_curio.is_curio)
                self.assertEqual(spec_curio.default_container, "dimension_vault")
                ok_c, eid_c, _, _ = StorageEngine.deposit_resolved_item(
                    st, spec=spec_curio, actor_id="u1", actor_name="访客", source_umo="u1", trust_tier="member", raw_text="送代码", now=now
                )
                self.assertTrue(ok_c)
                ok_eat, _ = gm.consume_item_via_actor(action="eat", target_event_id=eid_c, now=now)
                self.assertFalse(ok_eat)

                # Homogeneous stack merging
                spec_tea = resolve_incoming_item("乌龙茶", catalog=cat, servings=2)
                ok1, eid1, _, m1 = StorageEngine.deposit_resolved_item(
                    st, spec=spec_tea, actor_id="u1", actor_name="访客", source_umo="u1", trust_tier="member", raw_text="茶", servings=2, now=now
                )
                ok2, eid2, _, m2 = StorageEngine.deposit_resolved_item(
                    st, spec=spec_tea, actor_id="u2", actor_name="朋友", source_umo="u2", trust_tier="member", raw_text="茶", servings=3, now=now + 10
                )
                self.assertTrue(ok1 and ok2)
                self.assertEqual(eid1, eid2)
                self.assertTrue(m2["merged"])

                # Trash undo & purge
                ok_tr, _ = StorageEngine.trash_item(st, eid_c, reason="test", now=now)
                self.assertTrue(ok_tr)
                ok_rs, _ = st.restore_item_from_trash(eid_c, now=now + 5)
                self.assertTrue(ok_rs)

                # % commands (%仓库 / %图鉴 / %空调)
                ident = PlatformIdentity(actor_id="admin", actor_name="管理员", source_umo="webchat:FriendMessage:admin", group_id="", message_id="m1", is_group=False, is_admin=True, trust_tier="admin")
                lim = InteractionRateLimiter()
                ok_cmd, msg_cmd = handle_percent_command("%仓库", identity=ident, space_gm=gm, limiter=lim)
                self.assertTrue(ok_cmd)
                self.assertIn("次元仓库", msg_cmd)
                ok_hvac, msg_hvac = handle_percent_command("%空调 制热 24", identity=ident, space_gm=gm, limiter=lim)
                self.assertTrue(ok_hvac)
                self.assertIn("24.0", msg_hvac)

                # Permanent codex retains discovered entries
                self.assertGreaterEqual(len(st.list_item_codex()), 2)
                # Star sand night lamp recipe exists
                self.assertTrue(any(r.recipe_id == "star_sand_night_lamp" for r in default_recipes()))
            finally:
                st.close()

    def test_03_two_comp_pk_mc_status_effects_antidotes_and_webgl_3d_ui(self) -> None:
        noon = datetime(2026, 12, 22, 12, 0).timestamp()
        p, d, effs, _ = SubstanceMetabolismEngine.ingest_with_effects(
            {}, {}, [], {"sugar": 42.0}, item_name="焦糖蛋糕", category="food", now=noon
        )
        self.assertTrue(any(e.effect_id == "sugar_rush" and e.amplifier == 1 for e in effs))
        p2, d2, effs2 = SubstanceMetabolismEngine.step_pk_and_effects(p, d, effs, dt_hours=3.5, now=noon + 3.5 * 3600)
        self.assertTrue(any(e.effect_id == "sugar_crash" for e in effs2))
        _, _, effs3, notes3 = SubstanceMetabolismEngine.ingest_with_effects(
            p2, d2, effs2, {"caffeine": 95.0}, item_name="黑美式", category="drink", now=noon + 3.6 * 3600
        )
        self.assertFalse(any(e.effect_id == "sugar_crash" for e in effs3))
        self.assertTrue(any("糖晕" in n for n in notes3))

        # Verify WebGL 3D sandbox v3.2 (sky dome w/ analytical sun/moon, streetscape, outdoor-only weather, soft volumetric clouds)
        html = (PLUGIN_ROOT / "views" / "habitatConsole" / "index.html").read_text(encoding="utf-8")
        s3d = (PLUGIN_ROOT / "views" / "habitatConsole" / "scene3d.js").read_text(encoding="utf-8")
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("scene3d-canvas", html)
        self.assertIn("InnerHabitat3D", s3d)
        self.assertIn("SKY_FS", s3d)
        self.assertIn("ROOM_EXCLUSION_XZ", s3d)
        self.assertIn("isBlockedZone", s3d)
        self.assertIn("_drawStreetscapeOpaque", s3d)
        self.assertIn("_drawClouds3D", s3d)
        self.assertIn("uSoftMode", s3d)
        self.assertIn("cloudCoveragePct", s3d)
        self.assertIn('html[data-renderer="webgl3d"] #weather-canvas', css)
        self.assertFalse((PLUGIN_ROOT / "views" / "habitatConsole" / "themes" / "neutral" / "assets" / "rooms" / "day.svg").exists())

        # Verify WebUI set_climate + storage_cleanup + overview active_effects API routes
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                api = HabitatWebApi(plg)
                ok_cl, _, cl_d = asyncio.run(api.execute_action({"action": "set_climate", "hvac_mode": "heat", "hvac_target_c": 24.5, "window_state": "closed"}))
                self.assertTrue(ok_cl)
                self.assertEqual(cl_d["hvac_mode"], "heat")
                ov = api.build_overview_payload()
                self.assertEqual(ov["version"], "0.24.0-beta.1")
                self.assertIn("active_effects", ov["physiology"])
                self.assertIn("gut_depot", ov["physiology"])
                hm = api.build_home_payload()
                self.assertIn("storage", hm)
                self.assertIn("climate_summary", hm)
            finally:
                plg._store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

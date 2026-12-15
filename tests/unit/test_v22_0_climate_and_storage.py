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
from core.home_space import HomeSpaceEngine  # noqa: E402
from core.item_catalog import resolve_incoming_item  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import HomeState, SpaceEvent  # noqa: E402
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
    handle_percent_command,
)
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.storage_engine import StorageEngine  # noqa: E402
from core.wardrobe import WardrobeEngine  # noqa: E402
from core.weather_engine import WeatherSnapshot  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path) -> None:
        self._version = "0.23.0-alpha"
        self._config = {
            "enable": True,
            "inject_enabled": True,
            "autonomous_enabled": False,
            "weather_mode": "auto",
            "weather_city": "",
            "game_default_gomoku_difficulty": "hard",
        }
        self._store = MemoryFieldStore(root / "plugin_data" / "habitat.db")
        self._space_gm = SpaceGM(root / "space", self._store)
        self._space_gm.ensure_dirs_and_agent_files()
        self._tools_svc = SpaceToolsService(self._store, self._space_gm)
        self._extractor_health = None
        self._game_health = None
        self._gm_health = None
        self._breaker = None
        self._autonomous = None
        self._continuity = None
        self.context = None

    def _ensure_ready(self) -> None:
        return None

    def _is_inject_enabled(self) -> bool:
        return True

    def _is_auto_enabled(self) -> bool:
        return False

    def _gm_obs_md_path(self) -> Path:
        return self._store.db_path.parent / "GM运行观察.md"

    def _gm_log_path(self) -> Path:
        return self._store.db_path.parent / "gm.log"


class TestV220ClimateAndStorage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plg = _MockPlugin(self.root)
        self.store = self.plg._store
        self.gm = self.plg._space_gm
        self.tools = self.plg._tools_svc
        self.api = HabitatWebApi(self.plg, "astrbot_plugin_inner_habitat")

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _ident(self, name: str = "朋友", aid: str = "u_1", idx: int = 1, *, is_group: bool = True, is_admin: bool = False) -> PlatformIdentity:
        return PlatformIdentity(
            actor_id=aid,
            actor_name=name,
            group_id="g100" if is_group else "",
            source_umo="napcat:GroupMessage:g100" if is_group else f"napcat:FriendMessage:{aid}",
            message_id=f"msg_{idx}_{aid}",
            is_group=is_group,
            is_admin=is_admin,
            trust_tier="admin" if is_admin else "member",
        )

    def test_01_phase_a_microclimate_wetness_acclimation_and_wardrobe(self) -> None:
        now = 1760000000.0
        rainy_cold = WeatherSnapshot(
            source="open_meteo",
            city_label="哈尔滨",
            season_zh="冬",
            temp_c=-6.0,
            apparent_temp_c=-11.0,
            weather_label="冻雨冷风",
            weather_kind="rain",
            is_rain_or_snow=True,
            precip_mm=3.5,
            wind_kmh=26.0,
            humidity_pct=92.0,
            updated_at=now,
        )
        # Open window in freezing rain -> indoor drops & Don't Starve wetness climbs + draft_alert fires
        h0 = HomeState(indoor_temp_c=21.0, hvac_mode="off", window_state="open", climate_updated_at=now)
        h1 = HomeSpaceEngine.step_indoor_climate(h0, now=now + 1800, weather_snap=rainy_cold, outfit_clo=0.35)
        self.assertLess(h1.indoor_temp_c, 10.0)
        self.assertGreater(h1.wetness, 25.0)
        self.assertIn("雨雪", h1.draft_alert)
        self.assertIn(h1.climate_comfort, {"freezing", "chilly"})

        # Close window & turn on heat -> warms back up and dries wetness!
        h2 = HomeSpaceEngine.set_window(h1, "closed", now=now + 1800)
        h2 = HomeSpaceEngine.set_hvac(h2, "heat", 24.0, now=now + 1800)
        h3 = HomeSpaceEngine.step_indoor_climate(h2, now=now + 5400, weather_snap=rainy_cold, outfit_clo=0.88)
        self.assertGreater(h3.indoor_temp_c, h1.indoor_temp_c + 8.0)
        self.assertLess(h3.wetness, h1.wetness)

        # Hot food & cold room spoilage coupling
        h_hot = HomeSpaceEngine.apply_thermal_food_effect(h1, "hot", now=now + 1900)
        self.assertGreater(h_hot.body_temp_offset, h1.body_temp_offset)
        self.assertEqual(HomeSpaceEngine.spoilage_rate_multiplier(h1, "dimension_vault"), 0.05)
        self.assertEqual(HomeSpaceEngine.spoilage_rate_multiplier(h1, "pantry"), 0.25)
        self.assertEqual(HomeSpaceEngine.spoilage_rate_multiplier(HomeState(indoor_temp_c=29.0), "desk"), 1.35)
        self.assertEqual(HomeSpaceEngine.spoilage_rate_multiplier(HomeState(indoor_temp_c=8.0), "desk"), 0.75)

        # Thin dress in freezing room triggers WardrobeEngine auto-switch to warmer clothes
        self.store.save_home_state(h1)
        self.store.save_weather_cache(rainy_cold)
        w0 = self.store.get_wardrobe_state()
        w0.current_outfit_id = "summer_shell_dress"
        w0.last_changed_at = 0.0
        self.store.save_wardrobe_state(w0)
        bio = self.store.get_biorhythm_state()
        bio.phase = "evening_bright"
        self.store.save_biorhythm_state(bio)
        w1 = WardrobeEngine.advance(w0, now=now + 2000, bio=bio, weather_snap=rainy_cold, home=h1)
        self.assertGreaterEqual(w1.current_outfit().thermal_clo, 0.75)

        # Test home_action & %空调/%关窗 commands
        res_hvac = self.tools.home_action(action="set_hvac", hvac_mode="heat", hvac_target_c=25.0)
        self.assertIn("制热", res_hvac)
        ok_w, msg_w = handle_percent_command("%开窗", identity=self._ident(is_admin=True), space_gm=self.gm, limiter=InteractionRateLimiter()) or (False, "")
        self.assertTrue(ok_w, msg_w)
        self.assertEqual(self.store.get_home_state().window_state, "open")

    def test_02_phase_b_noon_flood_protection_curio_isolation_and_stacking(self) -> None:
        lim = InteractionRateLimiter(cooldown_sec=0, group_burst_limit=6, group_burst_window_sec=180)
        # 1. Dangerous / self items rejected outright
        ok_nuke, msg_nuke = handle_percent_command("%喂 核弹", identity=self._ident("坏心眼", "u1", 1), space_gm=self.gm, limiter=lim) or (True, "")
        self.assertFalse(ok_nuke)
        self.assertIn("禁止", msg_nuke)
        ok_self, msg_self = handle_percent_command("%喂 星澜", identity=self._ident("坏心眼", "u2", 2), space_gm=self.gm, limiter=lim) or (True, "")
        self.assertFalse(ok_self)
        self.assertIn("自己", msg_self)

        # Self-home reference rejected cleanly
        ok_hm, msg_hm = handle_percent_command("%喂 星澜的家", identity=self._ident("坏心眼", "u3", 3), space_gm=self.gm, limiter=lim) or (True, "")
        self.assertFalse(ok_hm)
        self.assertIn("自己", msg_hm)

        # 2. Abstract/gag items routed cleanly to curio:* inside dimension_vault & CANNOT be eaten
        for idx, gag in enumerate(["维C的手机权限", "量子之海", "泰伯利亚矿", "碧蓝档案"], start=1):
            ok_g, msg_g = handle_percent_command(f"%喂 {gag}", identity=self._ident(f"友{idx}", f"ug{idx}", idx), space_gm=self.gm, limiter=lim) or (False, "")
            self.assertTrue(ok_g, msg_g)
        # 6th burst feed from group member hits Burst Guard!
        ok_b, msg_b = handle_percent_command("%喂 白米饭", identity=self._ident("友9", "ug9", 99), space_gm=self.gm, limiter=lim) or (True, "")
        self.assertFalse(ok_b)
        self.assertIn("太满", msg_b)

        # Verify zero curios leaked onto desk & eating a curio fails cleanly
        snap = StorageEngine.build_inventory_snapshot(self.store)
        self.assertEqual(snap["summary"]["desk_count"], 0)
        self.assertEqual(snap["summary"]["curio_count"], 4)
        proj_txt, _ = Projector(self.store).build_context_text(actor_id="ug1", actor_name="友1", is_group=True)
        self.assertNotIn("量子之海", proj_txt)
        eat_res = self.tools.space_interact(action="eat", target_event_id="量子之海")
        self.assertIn("不是能吃喝", eat_res)

        # 3. Homogeneous stacking in ingredient_box / dimension_vault
        lim2 = InteractionRateLimiter(cooldown_sec=0, group_burst_limit=20)
        handle_percent_command("%囤原料 4 漂流贝壳", identity=self._ident("主人", "adm", 10, is_admin=True), space_gm=self.gm, limiter=lim2)
        handle_percent_command("%囤原料 3 漂流贝壳", identity=self._ident("主人", "adm", 11, is_admin=True), space_gm=self.gm, limiter=lim2)
        shells = [it for it in self.store.get_ingredient_items() if "贝壳" in it.display_name]
        self.assertEqual(len(shells), 1)
        self.assertEqual(shells[0].servings_remaining, 7)

        # 4. Trash + Undo Restore + Codex Permanent Retention + Decor Salvage
        vault_items = snap["containers"]["dimension_vault"]["items"]
        target_eid = vault_items[0]["event_id"]
        tr_msg = self.tools.space_interact(action="trash", target_event_id=target_eid, note="奇物占地方")
        self.assertIn("垃圾桶", tr_msg)
        self.assertEqual(len(self.store.list_trash_bin()), 1)
        ok_rest, _ = self.store.restore_item_from_trash(target_eid)
        self.assertTrue(ok_rest)
        self.assertEqual(len(self.store.list_trash_bin()), 0)

        # Bulk cleanup clears all curios, yet Codex remembers them permanently!
        cleaned, _ = StorageEngine.bulk_cleanup(self.store, mode="curio_only")
        self.assertEqual(cleaned, 4)
        self.store.purge_trash_bin()
        codex = self.store.list_item_codex()
        self.assertTrue(any(c["display_name"] == "量子之海" for c in codex))

        # Place & Salvage a crafted decor ornament back into base ingredients
        spec_d = resolve_incoming_item("星海贝壳风铃", catalog=self.store.list_item_catalog(), physical_props={"category": "decor"})
        ok_d, eid_d, _, _ = StorageEngine.deposit_resolved_item(
            self.store, spec=spec_d, actor_id="self", actor_name="星澜", source_umo="space:craft", trust_tier="self", raw_text="craft"
        )
        self.assertTrue(ok_d)
        self.tools.space_interact(action="place", target_event_id=eid_d, target_surface="windowsill")
        salv_msg = self.tools.space_interact(action="salvage", target_event_id=eid_d)
        self.assertIn("拆解回收", salv_msg)

    def test_03_webui_v22_actions_and_storage_vault_asset(self) -> None:
        self.assertTrue((PLUGIN_ROOT / "views" / "habitatConsole" / "assets" / "storage_vault.png").is_file())
        hm = self.api.build_home_payload()
        self.assertIn("storage", hm)
        self.assertIn("climate_summary", hm)

        async def run():
            ok_cl, _, cl_d = await self.api.execute_action({"action": "set_climate", "hvac_mode": "heat", "hvac_target_c": 24.5, "window_state": "closed"})
            self.assertTrue(ok_cl)
            self.assertEqual(cl_d["hvac_mode"], "heat")
            ok_f, _, fd = await self.api.execute_action({"action": "send_test_feed", "item_name": "蜂蜜", "category": "ingredient", "servings": 2})
            self.assertTrue(ok_f)
            eid = fd["event_id"]
            ok_mv, _ = (await self.api.execute_action({"action": "storage_move", "event_id": eid, "to_container": "dimension_vault"}))[:2]
            self.assertTrue(ok_mv)
            ok_tr, _ = (await self.api.execute_action({"action": "storage_trash", "event_id": eid}))[:2]
            self.assertTrue(ok_tr)
            ok_rs, _ = (await self.api.execute_action({"action": "storage_restore", "event_id": eid}))[:2]
            self.assertTrue(ok_rs)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)

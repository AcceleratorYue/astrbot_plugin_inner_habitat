from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import unittest
try:
    from PIL import Image as _PILImg
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import AutonomousController  # noqa: E402
from core.config_utils import resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path) -> None:
        self._version = "0.23.0-alpha"
        self._config = {
            "enable": True,
            "inject_enabled": True,
            "nl_interaction_enabled": True,
            "autonomous_enabled": False,
            "admin_qq": "",
            "admin_umo": "",
        }
        self._store = MemoryFieldStore(root / "plugin_data" / "habitat.db")
        self._space_gm = SpaceGM(root / "Space", self._store)
        self._space_gm.ensure_dirs_and_agent_files()
        self._space_gm.rebuild_projections()
        self._tools_svc = SpaceToolsService(self._store, self._space_gm)
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(None, {})
        self.context = type(
            "Ctx",
            (),
            {
                "registered_web_apis": [],
                "register_web_api": lambda _self, r, h, m, d: _self.registered_web_apis.append((r, h, m, d)),
            },
        )()
        self._autonomous = AutonomousController(
            context=self.context, config=self._config, store=self._store, space_gm=self._space_gm
        )
        self._inject_override = None
        self._auto_override = None

    def _ensure_ready(self) -> None:
        return None

    def _is_inject_enabled(self) -> bool:
        if self._inject_override is not None:
            return self._inject_override
        return bool(self._config["inject_enabled"])

    def _set_inject_enabled(self, v: bool) -> None:
        self._inject_override = v
        self._config["inject_enabled"] = v

    def _is_auto_enabled(self) -> bool:
        if self._auto_override is not None:
            return self._auto_override
        return bool(self._config["autonomous_enabled"])

    def _set_auto_enabled(self, v: bool) -> None:
        self._auto_override = v
        self._config["autonomous_enabled"] = v

    def _save_cfg_flag(self, k: str, v: bool) -> None:
        self._config[k] = v


class TestWebUIApiAndAssets(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plugin = _MockPlugin(self.root)
        self.api = HabitatWebApi(self.plugin, "astrbot_plugin_inner_habitat")

    def tearDown(self) -> None:
        self.plugin._store.close()
        self._tmp.cleanup()

    def test_01_views_assets_and_bridge_script_order(self) -> None:
        view_dir = PLUGIN_ROOT / "views" / "habitatConsole"
        entry = view_dir / "index.html"
        self.assertTrue(entry.is_file())
        self.assertTrue((view_dir / "styles.css").is_file())
        self.assertTrue((view_dir / "app.js").is_file())
        html = entry.read_text(encoding="utf-8")
        bridge_pos = html.find("/api/plugin/page/bridge-sdk.js")
        app_pos = html.find("./app.js")
        self.assertGreaterEqual(bridge_pos, 0)
        self.assertLess(bridge_pos, app_pos)
        self.assertIn('type="module"', html)

    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_02_web_api_register_unregister_and_payloads(self) -> None:
        self.api.register()
        # In pure Python without astrbot.api.web, register() safely skips without error
        async def run():
            ok, msg, data = await self.api.execute_action(
                {"action": "send_test_feed", "item_name": "蓝莓蛋糕", "temp": "warm"}
            )
            self.assertTrue(ok)
            self.assertIn("蓝莓蛋糕", msg)
            eid = data["event_id"]

            ov = self.api.build_overview_payload()
            self.assertEqual(ov["version"], "0.23.0-alpha")
            self.assertIn("weather", ov)
            self.assertIn("charts", ov)
            hm_p = self.api.build_home_payload()
            self.assertIn("weather", hm_p)
            self.assertIn("item_catalog", hm_p)
            self.assertGreaterEqual(len(hm_p["item_catalog"]), 20)
            gm_p = self.api.build_gm_payload()
            self.assertIn("telemetry", gm_p)
            self.assertIn("gm_model", gm_p)
            self.assertIn("biorhythm", ov["circadian"])
            self.assertIn("presence", ov)
            self.assertIn("session_blacklist", ov)
            ok_ba, _, res_ba = await self.api.execute_action({"action": "blacklist_add", "entry": "napcat:GroupMessage:999000"})
            self.assertTrue(ok_ba)
            self.assertIn("napcat:GroupMessage:999000", res_ba["session_blacklist"])
            ok_br, _, res_br = await self.api.execute_action({"action": "blacklist_remove", "entry": "napcat:GroupMessage:999000"})
            self.assertTrue(ok_br)
            self.assertNotIn("napcat:GroupMessage:999000", res_br["session_blacklist"])
            self.assertEqual(ov["stats"]["items_active"], 1)
            self.assertIn("circadian", ov)
            self.assertIn("quiet_sessions", ov)

            ok_sim, _, sim_d = await self.api.execute_action({"action": "presence_sim_sleep", "minutes": 90})
            self.assertTrue(ok_sim)
            self.assertEqual(sim_d["kind"], "hibernation")
            ok_ack, _, _ = await self.api.execute_action({"action": "presence_ack", "window_id": sim_d["window_id"]})
            self.assertTrue(ok_ack)

            hm = self.api.build_home_payload()
            self.assertEqual(len(hm["corners"]), 5)
            self.assertEqual(len(hm["desk_items"]), 1)
            self.assertIn("wardrobe", hm)
            self.assertIn("recipes", hm)
            self.assertIn("ingredient_catalog", hm)
            self.assertIn("game_corner", hm)
            # Test wardrobe photo delete + scheduled ingredient supply creation
            self.plugin._store.record_wardrobe_photo({"path": "dummy.png", "outfit_name": "星海常服", "ts": 100.0})
            ok_ph_del, _, _ = await self.api.execute_action({"action": "wardrobe_photo_delete", "path": "dummy.png"})
            self.assertTrue(ok_ph_del)
            ok_sup_ing, _, sup_ing = await self.api.execute_action(
                {"action": "supply_add", "title": "每日茶叶", "display_name": "一罐红茶", "location": "ingredient_box", "servings": 4}
            )
            self.assertTrue(ok_sup_ing)
            self.assertEqual(sup_ing["location"], "ingredient_box")
            ok_gm_set, _, _ = await self.api.execute_action(
                {"action": "set_game_model", "game_use_light_model": True, "game_provider_id": "", "game_default_gomoku_difficulty": "master"}
            )
            self.assertTrue(ok_gm_set)
            ok_gp, _, data_gp = await self.api.execute_action(
                {"action": "game_play", "game_action": "start_or_move", "game_type": "gomoku", "move": "H8", "difficulty": "master"}
            )
            self.assertTrue(ok_gp)
            self.assertTrue(Path(data_gp["image_path"]).is_file())
            ok_ing, _, _ = await self.api.execute_action(
                {"action": "send_test_feed", "item_name": "一罐茶叶", "category": "ingredient", "servings": 3}
            )
            self.assertTrue(ok_ing)
            ok_milk, _, _ = await self.api.execute_action(
                {"action": "send_test_feed", "item_name": "鲜牛奶", "category": "ingredient", "servings": 2}
            )
            self.assertTrue(ok_milk)
            ok_cr, msg_cr, _ = await self.api.execute_action(
                {"action": "craft_execute", "recipe_id": "hot_milk_tea", "render_image": False}
            )
            self.assertTrue(ok_cr, msg_cr)
            self.assertIn("星澜现煮暖香奶茶", msg_cr)
            ok_wc, _, _ = await self.api.execute_action({"action": "wardrobe_change", "outfit_id": "cozy_sea_salt_pajamas"})
            self.assertTrue(ok_wc)
            self.assertEqual(self.api.build_home_payload()["wardrobe"]["current_outfit_id"], "cozy_sea_salt_pajamas")

            # Test smart inference for multi-portion dry/bottled goods ("一提矿泉水")
            ok_w, msg_w, data_w = await self.api.execute_action(
                {"action": "send_test_feed", "item_name": "一提矿泉水", "category": "auto", "temp": "auto"}
            )
            self.assertTrue(ok_w)
            self.assertIn("茶水角", msg_w)
            self.assertEqual(data_w["spec"]["servings"], 6)
            self.assertEqual(data_w["spec"]["temp"], "none")
            self.assertTrue(data_w["spec"]["storable"])
            self.assertEqual(len(self.api.build_home_payload()["pantry_items"]), 1)

            ok_sup, _, _ = await self.api.execute_action({"action": "supply_preset"})
            self.assertTrue(ok_sup)
            self.assertEqual(len(self.api.build_home_payload()["supply_rules"]), 5)

            sp = self.api.build_space_payload(item_page=1, item_size=6)
            self.assertEqual(len(sp["items"]), 2)
            names_on_desk = [it["display_name"] for it in sp["items"]]
            self.assertIn("蓝莓蛋糕", names_on_desk)
            self.assertIn("星澜现煮暖香奶茶", names_on_desk)
            self.assertIn("pagination", sp)
            self.assertEqual(sp["pagination"]["items"]["total"], 2)

            # Seed 3 judge digests to test backend pagination & mode filtering
            for i in range(1, 4):
                self.plugin._space_gm.append_judge_digest(
                    {"turn_seq": i, "evidence_mode": "cot" if i != 2 else "overt_appraisal", "ts": 1000.0 + i}
                )
            ev_p1 = self.api.build_evaluations_payload(digest_page=1, digest_size=2, digest_mode="all")
            self.assertEqual(len(ev_p1["digests"]), 2)
            self.assertEqual(ev_p1["pagination"]["digests"]["pages"], 2)
            ev_cot = self.api.build_evaluations_payload(digest_page=1, digest_size=5, digest_mode="cot")
            self.assertEqual(ev_cot["pagination"]["digests"]["total"], 2)

            self.plugin._store.touch_relation_on_chat(actor_id="10001", actor_name="维C", ts=1000.0)
            rel = self.api.build_relations_payload(query="维C", page=1, page_size=5)
            self.assertEqual(rel["pagination"]["total"], 1)
            ok_cal, _, cal_d = await self.api.execute_action(
                {
                    "action": "relation_calibrate",
                    "actor_id": "10001",
                    "pinned_min_stage": "偏爱",
                    "relationship_label": "偏爱主人",
                    "note": "非常照顾星澜",
                }
            )
            self.assertTrue(ok_cal, cal_d)
            self.assertEqual(cal_d["stage"], "偏爱")
            self.assertEqual(cal_d["relationship_label"], "偏爱主人")
            rel_empty = self.api.build_relations_payload(query="NOT_EXIST", page=1, page_size=5)
            self.assertEqual(rel_empty["pagination"]["total"], 0)
            # WebUI feed provenance shows 主人（维C） instead of WebUI控制台
            self.assertTrue(any("主人（维C）" in it["provenance"] for it in self.api.build_home_payload()["desk_items"]))

            ok2, _, _ = await self.api.execute_action(
                {"action": "consume_item", "event_id": eid, "consume_action": "eat"}
            )
            self.assertTrue(ok2)
            # Crafted hot milk tea remains on desk after blueberry cake is eaten
            self.assertEqual(len(self.api.build_space_payload()["items"]), 1)

            ok3, _, _ = await self.api.execute_action(
                {"action": "toggle_switch", "key": "autonomous_enabled", "value": True}
            )
            self.assertTrue(ok3)
            self.assertTrue(self.plugin._is_auto_enabled())

        asyncio.run(run())

    def test_03_frontend_js_syntax_check(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not found in PATH")
        for fname in ("charts.js", "app.js"):
            js_file = PLUGIN_ROOT / "views" / "habitatConsole" / fname
            self.assertTrue(js_file.is_file(), f"Missing {fname}")
            res = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, msg=res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import asyncio
import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.affect_engine import AffectEngine  # noqa: E402
from core.autonomous_loop import AutonomousController  # noqa: E402
from core.config_utils import resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path) -> None:
        self._version = "0.6.0"
        self._config = {
            "enable": True,
            "inject_enabled": True,
            "nl_interaction_enabled": True,
            "autonomous_enabled": False,
            "admin_qq": "2394211873",
            "admin_umo": "napcat:FriendMessage:2394211873",
        }
        self._store = MemoryFieldStore(root / "plugin_data" / "habitat.db")
        self._space_gm = SpaceGM(root / "XingLan_Space", self._store)
        self._space_gm.ensure_dirs_and_agent_files()
        self._space_gm.rebuild_projections()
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


class TestWebUIOffline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plugin = _MockPlugin(self.root)
        self.api = HabitatWebApi(self.plugin, "astrbot_plugin_inner_habitat")

    def tearDown(self) -> None:
        self.plugin._store.close()
        self._tmp.cleanup()

    def test_01_metadata_viewspec_and_views_layout(self) -> None:
        prev = os.getcwd()
        cw = self.root / "astr_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            from astrbot.core.message.interactive_ui import ViewSpec

            meta = yaml.safe_load((PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
            self.assertEqual(meta["version"], "0.6.0")
            raw_views = meta.get("views", [])
            self.assertEqual(len(raw_views), 1)
            spec = ViewSpec.model_validate(raw_views[0])
            self.assertEqual(spec.target, "plugin_page")
            entry = PLUGIN_ROOT / spec.entry
            self.assertTrue(entry.is_file(), f"Missing 4.30+ view entry: {entry}")
            self.assertTrue((entry.parent / "styles.css").is_file())
            self.assertTrue((entry.parent / "app.js").is_file())
            html = entry.read_text(encoding="utf-8")
            bridge_pos = html.find("/api/plugin/page/bridge-sdk.js")
            app_pos = html.find("./app.js")
            self.assertGreaterEqual(bridge_pos, 0)
            self.assertLess(bridge_pos, app_pos, "bridge-sdk.js MUST load before app.js")
            self.assertIn('type="module"', html)
        finally:
            os.chdir(prev)

    def test_02_web_api_register_unregister_and_payloads(self) -> None:
        self.api.register()
        self.assertEqual(len(self.plugin.context.registered_web_apis), 5)
        routes = {r[0] for r in self.plugin.context.registered_web_apis}
        self.assertIn("/astrbot_plugin_inner_habitat/overview", routes)
        self.assertIn("/astrbot_plugin_inner_habitat/space", routes)
        self.assertIn("/astrbot_plugin_inner_habitat/evaluations", routes)
        self.assertIn("/astrbot_plugin_inner_habitat/relations", routes)
        self.assertIn("/astrbot_plugin_inner_habitat/action", routes)

        async def run():
            ok, msg, data = await self.api.execute_action(
                {"action": "send_test_feed", "item_name": "蓝莓蛋糕", "temp": "warm"}
            )
            self.assertTrue(ok)
            self.assertIn("蓝莓蛋糕", msg)
            eid = data["event_id"]

            ov = self.api.build_overview_payload()
            self.assertEqual(ov["version"], "0.6.0")
            self.assertEqual(ov["stats"]["items_active"], 1)

            sp = self.api.build_space_payload()
            self.assertEqual(len(sp["items"]), 1)
            self.assertEqual(sp["items"][0]["display_name"], "蓝莓蛋糕")

            ev = self.api.build_evaluations_payload()
            self.assertIn("digests", ev)
            rel = self.api.build_relations_payload()
            self.assertEqual(len(rel["relations"]), 1)

            ok2, _, _ = await self.api.execute_action(
                {"action": "consume_item", "event_id": eid, "consume_action": "eat"}
            )
            self.assertTrue(ok2)
            self.assertEqual(self.api.build_overview_payload()["stats"]["items_active"], 0)

            ok3, _, _ = await self.api.execute_action(
                {"action": "toggle_switch", "key": "autonomous_enabled", "value": True}
            )
            self.assertTrue(ok3)
            self.assertTrue(self.plugin._is_auto_enabled())

        asyncio.run(run())
        self.api.unregister()
        self.assertEqual(len(self.plugin.context.registered_web_apis), 0)

    def test_03_frontend_js_syntax_check(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not found in PATH")
        app_js = PLUGIN_ROOT / "views" / "habitatConsole" / "app.js"
        res = subprocess.run([node, "--check", str(app_js)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, msg=res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

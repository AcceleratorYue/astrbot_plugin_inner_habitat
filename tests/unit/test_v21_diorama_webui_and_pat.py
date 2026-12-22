from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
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
        self._version = "0.21.0"
        self._config = {"enable": True, "admin_qq": "2394211873", "admin_umo": "napcat:FriendMessage:2394211873"}
        self._store = MemoryFieldStore(root / "plugin_data" / "habitat.db")
        self._space_gm = SpaceGM(root / "Space", self._store)
        self._space_gm.ensure_dirs_and_agent_files()
        self._space_gm.rebuild_projections()
        self._tools_svc = SpaceToolsService(self._store, self._space_gm)
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(None, {})
        self.context = type("Ctx", (), {})()
        self._autonomous = AutonomousController(
            context=self.context, config=self._config, store=self._store, space_gm=self._space_gm
        )

    def _ensure_ready(self) -> None:
        return None

    def _is_inject_enabled(self) -> bool:
        return True

    def _is_auto_enabled(self) -> bool:
        return False


class TestV21DioramaWebUIAndHeadPat(unittest.TestCase):
    def test_01_neutral_theme_pack_and_logo_exist(self) -> None:
        view_dir = PLUGIN_ROOT / "views" / "habitatConsole"
        logo = view_dir / "assets" / "logo.png"
        self.assertTrue(logo.is_file(), "Missing logo.png")
        self.assertGreater(logo.stat().st_size, 5_000)

        neutral_dir = view_dir / "themes" / "neutral"
        required = (
            "theme.json",
            "assets/rooms/dawn.svg",
            "assets/rooms/day.svg",
            "assets/rooms/dusk.svg",
            "assets/rooms/night.svg",
            "assets/char/idle.svg",
            "assets/char/pat.svg",
            "assets/gm_terminal.svg",
        )
        import json

        # Builtin neutral theme now uses native WebGL 3D sandbox diorama (scene3d.js), zero SVG room/char files!
        manifest = json.loads((neutral_dir / "theme.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("renderer"), "webgl3d")
        self.assertTrue((PLUGIN_ROOT / "views" / "habitatConsole" / "scene3d.js").is_file())
        self.assertFalse((neutral_dir / "assets" / "rooms" / "dawn.svg").exists())
        self.assertFalse((neutral_dir / "assets" / "char" / "idle.svg").exists())

    def test_02_webui_head_pat_records_touch_trace_and_enforces_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            api = HabitatWebApi(plg)
            try:
                async def run():
                    ok1, msg1, d1 = await api.execute_action({"action": "webui_head_pat", "cooldown_sec": 60})
                    self.assertTrue(ok1, msg1)
                    self.assertGreater(d1["cooldown_until"], 0)
                    phys = plg._store.get_physiology()
                    self.assertIn("摸了摸你的头", phys.touch_trace)

                    # Second immediate head pat hits persistent cooldown cleanly!
                    ok2, msg2, d2 = await api.execute_action({"action": "webui_head_pat", "cooldown_sec": 60})
                    self.assertFalse(ok2)
                    self.assertIn("等", msg2)
                    self.assertGreater(d2["cooldown_remaining_sec"], 0)

                    ov = api.build_overview_payload()
                    self.assertIn("tod_node", ov)
                    self.assertIn(ov["tod_node"], {"dawn", "day", "dusk", "night"})
                    self.assertGreater(ov["head_pat"]["cooldown_remaining_sec"], 0)
                    self.assertIn("gm_patrol_enabled", ov["switches"])

                asyncio.run(run())
            finally:
                plg._store.close()

    def test_03_frontend_has_100_percent_backend_action_parity(self) -> None:
        import re

        web_py = (PLUGIN_ROOT / "plugin_api" / "web_api.py").read_text(encoding="utf-8")
        app_js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        backend_actions = set(re.findall(r'if action == "([^"]+)"', web_py))
        frontend_actions = set(re.findall(r'action:\s*"([^"]+)"', app_js))
        missing = sorted(backend_actions - frontend_actions)
        self.assertEqual(missing, [], f"Backend actions missing from frontend app.js: {missing}")

    def test_04_frontend_payload_keys_match_backend_schemas(self) -> None:
        app_js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        for expected in ("hm.ingredient_items", "hm.corners", "ev.digests", "ev.peer_contexts", "ev.audits", "o.ts_str", "overt_appraisal"):
            self.assertIn(expected, app_js, f"Expected payload key missing: {expected}")
        for stale in ("hm.ingredients", "hm.placed_items", "ev.peers", "o.date_str"):
            self.assertNotIn(stale, app_js, f"Stale mismatched payload key still present: {stale}")


if __name__ == "__main__":
    unittest.main(verbosity=2)

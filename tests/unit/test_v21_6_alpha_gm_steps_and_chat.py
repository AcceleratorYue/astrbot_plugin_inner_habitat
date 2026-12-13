from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import DEFAULTS, resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path) -> None:
        self._version = "0.21.6-alpha"
        self.context = None
        self._config = {"enable": True}
        self._data_dir = root / "pdata"
        self._store = MemoryFieldStore(root / "habitat.db")
        self._space_gm = SpaceGM(root / "space", self._store)
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(None, {})
        self._gm_health = None

    def _ensure_ready(self) -> None:
        return None

    def _save_cfg_value(self, key: str, val) -> None:
        self._config[key] = val


class TestV216AlphaGMStepsAndChatUX(unittest.TestCase):
    def test_01_gm_max_steps_and_timeout_in_defaults_and_schema(self) -> None:
        self.assertEqual(DEFAULTS["gm_max_steps"], 16)
        self.assertEqual(DEFAULTS["gm_tool_call_timeout"], 30)
        schema = json.loads((PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["gm_max_steps"]["default"], 16)
        self.assertEqual(schema["gm_tool_call_timeout"]["default"], 30)

    def test_02_gm_model_set_updates_max_steps_and_exposes_in_payload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                api = HabitatWebApi(plg, "astrbot_plugin_inner_habitat")

                async def run():
                    ok, msg, data = await api.execute_action(
                        {"action": "gm_model_set", "max_steps": 28, "tool_call_timeout": 45}
                    )
                    self.assertTrue(ok, msg)
                    self.assertEqual(data["max_steps"], 28)
                    gm_pay = api.build_gm_payload()
                    self.assertEqual(gm_pay["gm_model"]["max_steps"], 28)
                    self.assertEqual(gm_pay["gm_model"]["tool_call_timeout"], 45)

                asyncio.run(run())
            finally:
                plg._store.close()

    def test_03_frontend_has_agent_chat_turn_rail_bottom_jump_and_step_selector(self) -> None:
        js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        for token in (
            "gm-steps-sel",
            "gm-turn-jump",
            "gm-turn-rail",
            "btn-gm-bottom",
            "btn-gm-float-bottom",
            "gmChatPinBottom",
            "groupGmTurns",
        ):
            self.assertIn(token, js, f"Missing GM Agent chat control: {token}")


if __name__ == "__main__":
    unittest.main(verbosity=2)

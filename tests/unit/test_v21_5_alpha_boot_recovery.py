from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class _BootingContext:
    """Simulates AstrBot boot order: provider_manager.inst_map starts empty then populates later."""

    def __init__(self, *, delayed_pid: str) -> None:
        self.provider_manager = SimpleNamespace(inst_map={})
        self._delayed_pid = delayed_pid
        self.get_by_id_calls = 0

    def finish_provider_boot(self) -> None:
        self.provider_manager.inst_map[self._delayed_pid] = object()

    def get_config(self):
        return {
            "provider_settings": {"functional_provider_id": self._delayed_pid},
            "provider": [{"id": self._delayed_pid, "type": "openai_chat_completion", "enable": True}],
        }

    def get_provider_by_id(self, pid: str):
        self.get_by_id_calls += 1
        return self.provider_manager.inst_map.get(pid)


class _RecoveryPlugin:
    def __init__(self, root: Path, ctx: _BootingContext) -> None:
        self._version = "0.21.5-alpha"
        self.context = ctx
        self._config = {"enable": True}
        self._data_dir = root / "pdata"
        self._store = MemoryFieldStore(root / "habitat.db")
        self._space_gm = SpaceGM(root / "space", self._store)
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(ctx, self._config)

    def _ensure_ready(self) -> None:
        return None

    def _is_inject_enabled(self) -> bool:
        return True

    def _is_auto_enabled(self) -> bool:
        return False

    def _refresh_extractor_health(self, *, force: bool = False):
        if force or not self._extractor_health.available:
            self._extractor_health = resolve_extractor_provider(self.context, self._config)
        return self._extractor_health


class TestV215AlphaBootRecoveryAndStatus(unittest.TestCase):
    def test_01_cold_boot_empty_inst_map_does_not_spam_warnings_and_recovers_on_overview(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = _BootingContext(delayed_pid="starryapi_glm/glm-5.3-flash")
            plg = _RecoveryPlugin(Path(td), ctx)
            try:
                # During cold boot inst_map is checked directly without calling noisy get_provider_by_id
                self.assertEqual(ctx.get_by_id_calls, 0)
                self.assertFalse(plg._extractor_health.available)

                # AstrBot finishes loading providers after startup
                ctx.finish_provider_boot()
                api = HabitatWebApi(plg, "astrbot_plugin_inner_habitat")
                ov = api.build_overview_payload()
                self.assertTrue(ov["extractor"]["available"])
                self.assertEqual(ov["extractor"]["provider_id"], "starryapi_glm/glm-5.3-flash")
                self.assertEqual(ov["extractor"]["source"], "host_functional_provider")
            finally:
                plg._store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Protocol
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
PLUGINS_DIR = ROOT.parent
if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))

from astrbot.core.star.plugin_service import PluginServiceRegistry
from astrbot.core.star.star import StarMetadata
from astrbot.core.utils.plugin_scope import plugin_scope

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.service_compat import service_contract  # type: ignore


@service_contract("quiet-status")
class _FakeQuietProto(Protocol):
    async def is_quiet_for_target(self, target_umo: str, caller_actor_id: str = "") -> dict[str, Any]: ...
    async def summary(self) -> dict[str, Any]: ...


class _FakeQuietImpl:
    async def is_quiet_for_target(self, target_umo: str, caller_actor_id: str = "") -> dict[str, Any]:
        return {
            "target_umo": target_umo,
            "target_id": "12345",
            "is_group": True,
            "active_for_target": True,
            "admin_exempt": False,
            "is_group_exempt": False,
            "is_temp_silence": False,
            "is_nocturnal_curfew": True,
            "matched_schemes": ["夜间宵禁"],
            "next_open_str": "07:00",
            "reason": "命中静默方案：夜间宵禁",
        }

    async def summary(self) -> dict[str, Any]:
        return {"enabled": True}


class InnerHabitatServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_provide_habitat_state_and_consume_quiet_status(self) -> None:
        reg = PluginServiceRegistry()
        ih_meta = StarMetadata(author="AcceleratorYue", name="astrbot_plugin_inner_habitat", version=ih_main.VERSION)
        qh_meta = StarMetadata(author="AcceleratorYue", name="astrbot_plugin_quiet_hours", version="1.5.2")

        class FakeCtx:
            service = reg
            def get_config(self, umo=None): return {}
            def register_web_api(self, *a, **k): pass
            def unregister_web_api(self, *a, **k): pass
            def get_all_stars(self): return []
            def get_all_providers(self): return []

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ih_main.StarTools, "get_data_dir", return_value=Path(tmp)):
                plugin = ih_main.InnerHabitatPlugin(FakeCtx(), {"enable_autonomous_loop": False, "presence_monitor_enabled": False})
                try:
                    with plugin_scope(ih_meta.plugin_id), reg._lifecycle(ih_meta):
                        await plugin.initialize()
                    h = await reg.require("acceleratoryue/astrbot_plugin_inner_habitat", "habitat-state", timeout=0)
                    st = await h.status()
                    self.assertEqual(st["version"], ih_main.VERSION)
                    mod = await h.modulations(is_group=True)
                    self.assertIn("threshold_offset", mod)

                    with plugin_scope(qh_meta.plugin_id), reg._lifecycle(qh_meta):
                        reg.provide((_FakeQuietProto, _FakeQuietImpl()))
                    qs = await plugin._quiet_resolver.resolve_target_async(target_umo="napcat:GroupMessage:12345")
                    self.assertTrue(qs.active_for_target)
                    self.assertTrue(qs.is_nocturnal_curfew)
                    self.assertEqual(qs.matched_schemes, ["夜间宵禁"])
                finally:
                    await plugin.terminate()


if __name__ == "__main__":
    unittest.main()

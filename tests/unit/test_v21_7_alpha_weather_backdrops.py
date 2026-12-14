from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.weather_engine import WeatherSnapshot, infer_weather_kind  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path) -> None:
        self._version = "0.21.7-alpha"
        self.context = None
        self._config = {"enable": True, "weather_mode": "pure_sim"}
        self._data_dir = root / "pdata"
        self._store = MemoryFieldStore(root / "habitat.db")
        self._space_gm = SpaceGM(root / "space", self._store)
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(None, {})

    def _ensure_ready(self) -> None:
        return None


class TestV217AlphaWeatherBackdropsAndFX(unittest.TestCase):
    def test_01_all_16_seasonal_diurnal_webp_backdrops_present(self) -> None:
        assets = PLUGIN_ROOT / "views" / "habitatConsole" / "assets"
        for s in ("spring", "summer", "autumn", "winter"):
            for t in ("dawn", "day", "dusk", "night"):
                p = assets / f"bg_{s}_{t}.webp"
                self.assertTrue(p.is_file(), f"Missing backdrop: {p}")
                hdr = p.read_bytes()[:12]
                self.assertEqual(hdr[:4], b"RIFF")
                self.assertEqual(hdr[8:12], b"WEBP")
                self.assertGreater(p.stat().st_size, 50_000)

    def test_02_weather_kind_inference_and_snapshot_roundtrip(self) -> None:
        self.assertEqual(infer_weather_kind("晴朗", False, wmo_code=0), "clear")
        self.assertEqual(infer_weather_kind("阴云微沉", False, wmo_code=3), "cloudy")
        self.assertEqual(infer_weather_kind("中雨沙沙", True, wmo_code=63), "rain")
        self.assertEqual(infer_weather_kind("雷阵雨伴微风", True, wmo_code=95), "thunder")
        self.assertEqual(infer_weather_kind("飞雪纷扬", True, wmo_code=73), "snow")

        ws = WeatherSnapshot.from_dict({"weather_label": "雷阵雨", "is_rain_or_snow": True})
        self.assertEqual(ws.weather_kind, "thunder")
        self.assertEqual(ws.to_dict()["weather_kind"], "thunder")

    def test_03_weather_sync_action_and_fx_layers_exist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                api = HabitatWebApi(plg, "astrbot_plugin_inner_habitat")

                async def run():
                    ok, msg, data = await api.execute_action({"action": "weather_sync"})
                    self.assertTrue(ok, msg)
                    self.assertIn(data["weather_kind"], {"clear", "cloudy", "rain", "thunder", "snow"})

                asyncio.run(run())
            finally:
                plg._store.close()

        html = (PLUGIN_ROOT / "views" / "habitatConsole" / "index.html").read_text(encoding="utf-8")
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")
        js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        for tok in ("fx-sunbeams", "fx-moonbeams", "fx-cloudy-veil", "fx-lightning-flash", "data-set-weather"):
            self.assertIn(tok, html + css)
        for tok in ("triggerLightningStrike", "updateSceneBackdrop", "weather_sync"):
            self.assertIn(tok, js)


if __name__ == "__main__":
    unittest.main(verbosity=2)

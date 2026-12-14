from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.biorhythm import BiorhythmState  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import HomeState  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.wardrobe import WardrobeEngine, WardrobeState  # noqa: E402
from core.weather_engine import (  # noqa: E402
    WeatherSnapshot,
    fetch_open_meteo_weather,
    simulate_seasonal_weather,
)


class TestV19WeatherEngine(unittest.TestCase):
    def test_01_seasonal_and_diurnal_temperature_curves(self) -> None:
        # Winter pre-dawn vs Winter afternoon
        t_win_night = datetime(2026, 1, 15, 4, 0).timestamp()
        t_win_aft = datetime(2026, 1, 15, 15, 0).timestamp()
        # Summer afternoon
        t_sum_aft = datetime(2026, 7, 15, 15, 0).timestamp()

        w_wn = simulate_seasonal_weather(t_win_night)
        w_wa = simulate_seasonal_weather(t_win_aft)
        w_sa = simulate_seasonal_weather(t_sum_aft)

        self.assertEqual(w_wn.season_zh, "冬")
        self.assertEqual(w_sa.season_zh, "夏")
        self.assertLess(w_wn.temp_c, w_wa.temp_c)
        self.assertLess(w_wa.temp_c, w_sa.temp_c)
        self.assertFalse(w_wn.is_day)
        self.assertTrue(w_sa.is_day)

    def test_02_open_meteo_mock_parsing_and_offline_fallback(self) -> None:
        async def _fake_http(url: str, timeout: float = 6.0):
            if "geocoding-api" in url:
                return {"results": [{"latitude": 39.9042, "longitude": 116.4074, "name": "北京"}]}
            return {
                "current": {
                    "temperature_2m": -2.5,
                    "apparent_temperature": -6.0,
                    "precipitation": 0.4,
                    "weather_code": 71,
                    "wind_speed_10m": 12.0,
                    "is_day": 1,
                },
                "daily": {
                    "sunrise": ["2026-12-13T07:25"],
                    "sunset": ["2026-12-13T16:50"],
                },
            }

        with patch("core.weather_engine._async_http_json", side_effect=_fake_http):
            snap, geo, msg = asyncio.run(fetch_open_meteo_weather(city="北京"))
            assert snap is not None
            self.assertEqual(snap.source, "open_meteo")
            self.assertEqual(snap.city_label, "北京")
            self.assertEqual(snap.temp_c, -2.5)
            self.assertEqual(snap.weather_label, "微雪轻飘")
            self.assertTrue(snap.is_rain_or_snow)
            self.assertIn("北京", geo)

        # Offline error returns (None, ..., fallback_msg) cleanly without raising
        with patch("core.weather_engine._async_http_json", side_effect=OSError("offline")):
            snap_err, _, msg_err = asyncio.run(fetch_open_meteo_weather(city="北京", geo_cache=geo))
            self.assertIsNone(snap_err)
            self.assertIn("回退", msg_err)

    def test_03_wardrobe_temperature_awareness_and_non_numeric_projector(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = MemoryFieldStore(Path(td) / "habitat.db")
            try:
                # Default config with empty weather_city runs pure_seasonal_sim cleanly
                ws_def = st.get_effective_weather({"weather_city": "", "weather_mode": "auto"})
                self.assertEqual(ws_def.source, "pure_seasonal_sim")

                # Freezing winter day prevents auto-picking thin summer_shell_dress!
                cold_ws = WeatherSnapshot(
                    source="open_meteo",
                    city_label="哈尔滨",
                    season_zh="冬",
                    temp_c=-8.0,
                    weather_label="飞雪纷扬",
                    lighting_label="柔灰窗光",
                    is_day=True,
                )
                bio_day = BiorhythmState(phase="daytime_steady", is_sleeping=False)
                ward = WardrobeState(current_outfit_id="summer_shell_dress", auto_switch_by_rhythm=True)
                ward_next = WardrobeEngine.advance(ward, now=time.time(), bio=bio_day, weather_snap=cold_ws)
                self.assertNotEqual(ward_next.current_outfit_id, "summer_shell_dress")

                # Projector includes season + non-numeric temperature band without raw degrees C!
                home = st.advance_home_state(weather_snap=cold_ws)
                proj = Projector(st, max_chars=550)
                txt, _ = proj.build_context_text(
                    actor_id="1",
                    actor_name="主人",
                    is_group=False,
                    home=home,
                    wardrobe=ward_next,
                    weather_snap=cold_ws,
                )
                self.assertIn("冬季·严寒刺骨", txt)
                self.assertIn("飞雪纷扬", txt)
                self.assertNotIn("-8.0", txt)
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

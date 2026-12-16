from __future__ import annotations

import json
import math
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

# Standard WMO Weather interpretation codes (Open-Meteo) -> natural Chinese weather labels
WMO_CODE_ZH: dict[int, tuple[str, bool]] = {
    0: ("晴朗", False),
    1: ("晴间少云", False),
    2: ("多云", False),
    3: ("阴云微沉", False),
    45: ("薄雾朦胧", False),
    48: ("冻雾微寒", False),
    51: ("细雨飘洒", True),
    53: ("绵绵细雨", True),
    55: ("细雨连绵", True),
    61: ("小雨淅沥", True),
    63: ("中雨沙沙", True),
    65: ("大雨倾盆", True),
    71: ("微雪轻飘", True),
    73: ("飞雪纷扬", True),
    75: ("大雪纷飞", True),
    77: ("霰雪零星", True),
    80: ("阵雨微凉", True),
    81: ("阵雨明显", True),
    82: ("急雨骤来", True),
    85: ("阵雪清冷", True),
    86: ("强阵雪", True),
    95: ("雷阵雨伴微风", True),
    96: ("雷雨微雹", True),
    99: ("强雷雨", True),
}

WMO_WEATHER_KIND: dict[int, str] = {
    0: "clear",
    1: "partly_cloudy",
    2: "partly_cloudy",
    3: "cloudy",
    45: "cloudy",
    48: "cloudy",
    51: "rain",
    53: "rain",
    55: "rain",
    61: "rain",
    63: "rain",
    65: "rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    80: "rain",
    81: "rain",
    82: "rain",
    85: "snow",
    86: "snow",
    95: "thunder",
    96: "thunder",
    99: "thunder",
}


def infer_weather_kind(weather_label: str = "", is_rain_or_snow: bool = False, *, wmo_code: int | None = None) -> str:
    if wmo_code is not None and wmo_code in WMO_WEATHER_KIND:
        return WMO_WEATHER_KIND[wmo_code]
    lbl = str(weather_label or "")
    if any(k in lbl for k in ("雷", "电", "雹")):
        return "thunder"
    if any(k in lbl for k in ("雪", "霰", "霜")):
        return "snow"
    if any(k in lbl for k in ("雨",)):
        return "rain"
    if any(k in lbl for k in ("阴", "雾")):
        return "cloudy"
    if any(k in lbl for k in ("多云", "少云", "薄云", "云", "蒸暑")):
        return "partly_cloudy"
    if is_rain_or_snow:
        return "rain"
    return "clear"


@dataclass(slots=True)
class WeatherSnapshot:
    source: str = "pure_seasonal_sim"  # pure_seasonal_sim | open_meteo
    city_label: str = "星海湾四季模拟"
    season_zh: str = "冬"  # 春 | 夏 | 秋 | 冬
    temp_c: float = 12.0
    apparent_temp_c: float = 11.0
    weather_label: str = "晴朗微风"
    weather_kind: str = "clear"  # clear | partly_cloudy | cloudy | rain | thunder | snow
    lighting_label: str = "晴朗日光"
    is_rain_or_snow: bool = False
    is_day: bool = True
    precip_mm: float = 0.0
    wind_kmh: float = 8.0
    humidity_pct: float = 55.0
    cloud_cover_pct: float = 25.0
    sunrise_hour: float = 6.8
    sunset_hour: float = 17.5
    updated_at: float = 0.0

    def temp_band_zh(self) -> str:
        t = self.temp_c
        if t <= 2.0:
            return "严寒刺骨"
        if t <= 10.0:
            return "微寒清冷"
        if t <= 18.0:
            return "清凉舒适"
        if t <= 26.0:
            return "暖和宜人"
        if t <= 32.0:
            return "闷热偏暖"
        return "酷暑炎热"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "city_label": self.city_label,
            "season_zh": self.season_zh,
            "temp_c": round(float(self.temp_c), 1),
            "apparent_temp_c": round(float(self.apparent_temp_c), 1),
            "temp_band_zh": self.temp_band_zh(),
            "weather_label": self.weather_label,
            "weather_kind": self.weather_kind or infer_weather_kind(self.weather_label, self.is_rain_or_snow),
            "lighting_label": self.lighting_label,
            "is_rain_or_snow": bool(self.is_rain_or_snow),
            "is_day": bool(self.is_day),
            "precip_mm": round(float(self.precip_mm), 1),
            "wind_kmh": round(float(self.wind_kmh), 1),
            "humidity_pct": round(float(self.humidity_pct), 0),
            "cloud_cover_pct": round(float(self.cloud_cover_pct), 0),
            "sunrise_hour": round(float(self.sunrise_hour), 2),
            "sunset_hour": round(float(self.sunset_hour), 2),
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WeatherSnapshot":
        w_lbl = str(data.get("weather_label") or "晴朗微风")
        rain_snow = bool(data.get("is_rain_or_snow", False))
        w_kind = str(data.get("weather_kind") or "").strip().lower()
        if w_kind not in {"clear", "partly_cloudy", "cloudy", "rain", "thunder", "snow"}:
            w_kind = infer_weather_kind(w_lbl, rain_snow)
        return cls(
            source=str(data.get("source") or "pure_seasonal_sim"),
            city_label=str(data.get("city_label") or "星海湾四季模拟"),
            season_zh=str(data.get("season_zh") or "冬"),
            temp_c=float(data.get("temp_c", 12.0)),
            apparent_temp_c=float(data.get("apparent_temp_c", data.get("temp_c", 12.0))),
            weather_label=w_lbl,
            weather_kind=w_kind,
            lighting_label=str(data.get("lighting_label") or "晴朗日光"),
            is_rain_or_snow=rain_snow,
            is_day=bool(data.get("is_day", True)),
            precip_mm=float(data.get("precip_mm", 0.0)),
            wind_kmh=float(data.get("wind_kmh", 8.0)),
            humidity_pct=float(data.get("humidity_pct", 84.0 if rain_snow else (72.0 if w_kind == "cloudy" else (58.0 if w_kind == "partly_cloudy" else 48.0)))),
            cloud_cover_pct=float(data.get("cloud_cover_pct", 88.0 if rain_snow else (82.0 if w_kind == "cloudy" else (42.0 if w_kind == "partly_cloudy" else 18.0)))),
            sunrise_hour=float(data.get("sunrise_hour", 6.8)),
            sunset_hour=float(data.get("sunset_hour", 17.5)),
            updated_at=float(data.get("updated_at", 0.0)),
        )


def season_from_month(month: int) -> str:
    if month in (3, 4, 5):
        return "春"
    if month in (6, 7, 8):
        return "夏"
    if month in (9, 10, 11):
        return "秋"
    return "冬"


def _compute_lighting(hour_f: float, sunrise_h: float, sunset_h: float, weather_label: str, is_rain_or_snow: bool) -> tuple[str, bool]:
    is_day = sunrise_h <= hour_f < sunset_h
    if not is_day:
        if "雪" in weather_label:
            return "雪夜微亮", False
        if is_rain_or_snow:
            return "雨夜微光", False
        return "星光夜色", False
    if abs(hour_f - sunrise_h) <= 1.0:
        return "清晨微曦", True
    if abs(hour_f - sunset_h) <= 1.1:
        return "暖橙黄昏" if not is_rain_or_snow else "阴雨暮色", True
    if is_rain_or_snow or "阴" in weather_label:
        return "柔灰窗光", True
    return "晴朗日光", True


def simulate_seasonal_weather(now: float | None = None, *, city_label: str = "星海湾四季模拟") -> WeatherSnapshot:
    """
    Pure mathematical seasonal + diurnal climate model (zero network dependency).
    - Seasonal baseline temperature peaks mid-July (~27C) & troughs mid-January (~1C)
    - Diurnal oscillation: coldest near 04:00, warmest near 15:00 (amplitude ~5.5C, reduced on rainy/cloudy days)
    - Deterministic 4-hour Markov-like seasonal weather buckets.
    """
    now_ts = float(now if now is not None else time.time())
    dt = datetime.fromtimestamp(now_ts)
    doy = dt.timetuple().tm_yday
    hour_f = dt.hour + dt.minute / 60.0
    season = season_from_month(dt.month)

    # Smooth seasonal sunrise / sunset (northern mid-latitude ~36-40N)
    day_offset = 1.35 * math.cos(2.0 * math.pi * (doy - 172) / 365.0)
    sunrise_h = 6.2 - 0.5 * day_offset
    sunset_h = 18.2 + 0.8 * day_offset

    # 4-hour block deterministic hash -> realistic seasonal weather state
    block = int(now_ts // (4 * 3600))
    seed = (block * 2654435761) & 0xFFFFFFFF
    roll = (seed % 1000) / 1000.0

    if season == "冬":
        if roll < 0.42:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "冬日晴冷", "clear", False, 1.05, 0.0
        elif roll < 0.72:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "多云微寒", "partly_cloudy", False, 0.85, -0.5
        elif roll < 0.88:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "阴冷北风", "cloudy", False, 0.65, -1.8
        else:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "小雪轻飘", "snow", True, 0.50, -2.5
    elif season == "春":
        if roll < 0.45:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "春和晴朗", "clear", False, 1.05, 0.8
        elif roll < 0.75:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "微风多云", "partly_cloudy", False, 0.90, 0.0
        else:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "绵绵春雨", "rain", True, 0.55, -1.5
    elif season == "夏":
        if roll < 0.46:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "晴热微风", "clear", False, 1.05, 1.2
        elif roll < 0.74:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "夏云蒸暑", "partly_cloudy", False, 0.88, 0.5
        elif roll < 0.88:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "夏雨阵阵", "rain", True, 0.60, -2.5
        else:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "夏末雷阵雨", "thunder", True, 0.50, -3.0
    else:  # 秋
        if roll < 0.52:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "秋高气爽", "clear", False, 1.10, 0.4
        elif roll < 0.82:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "薄云微凉", "partly_cloudy", False, 0.90, -0.4
        else:
            w_lbl, w_kind, rain_snow, amp_mul, t_bias = "秋雨清寒", "rain", True, 0.60, -2.0

    # Seasonal mean + diurnal curve (minimum at 03:30, maximum at 15:30)
    annual_mean = 14.2 - 12.8 * math.cos(2.0 * math.pi * (doy - 20) / 365.0)
    diurnal = 5.4 * amp_mul * math.sin(2.0 * math.pi * (hour_f - 9.5) / 24.0)
    temp_c = annual_mean + diurnal + t_bias
    wind_kmh = 16.0 if ("风" in w_lbl or rain_snow) else 7.5
    apparent = temp_c - (0.12 * wind_kmh if temp_c < 18.0 else 0.0)
    lighting, is_day = _compute_lighting(hour_f, sunrise_h, sunset_h, w_lbl, rain_snow)
    sim_hum = 88.0 if rain_snow else (72.0 if w_kind == "cloudy" else (58.0 if w_kind == "partly_cloudy" else (42.0 if season == "冬" else 52.0)))
    sim_cloud = 85.0 if rain_snow else (82.0 if w_kind == "cloudy" else (42.0 if w_kind == "partly_cloudy" else 16.0))

    return WeatherSnapshot(
        source="pure_seasonal_sim",
        city_label=city_label,
        season_zh=season,
        temp_c=round(temp_c, 1),
        apparent_temp_c=round(apparent, 1),
        weather_label=w_lbl,
        weather_kind=w_kind,
        lighting_label=lighting,
        is_rain_or_snow=rain_snow,
        is_day=is_day,
        precip_mm=1.6 if rain_snow else 0.0,
        wind_kmh=wind_kmh,
        humidity_pct=sim_hum,
        cloud_cover_pct=sim_cloud,
        sunrise_hour=sunrise_h,
        sunset_hour=sunset_h,
        updated_at=now_ts,
    )


async def _async_http_json(url: str, timeout: float = 6.0) -> dict[str, Any]:
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=client_timeout, headers={"User-Agent": "InnerHabitat/0.21"}) as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)
            return data if isinstance(data, dict) else {}


async def fetch_open_meteo_weather(
    *,
    city: str = "",
    lat: float = 0.0,
    lon: float = 0.0,
    geo_cache: dict[str, Any] | None = None,
    now: float | None = None,
) -> tuple[WeatherSnapshot | None, dict[str, Any] | None, str]:
    """
    Fetch real-world current meteorology from Open-Meteo (free, zero API key required).
    Returns `(WeatherSnapshot | None, updated_geo_cache | None, status_msg)`.
    """
    now_ts = float(now if now is not None else time.time())
    c_name = (city or "").strip()
    eff_lat = float(lat or 0.0)
    eff_lon = float(lon or 0.0)
    eff_label = c_name
    new_geo: dict[str, Any] | None = None

    try:
        if (eff_lat == 0.0 and eff_lon == 0.0) and c_name:
            cached = (geo_cache or {}).get(c_name)
            if isinstance(cached, dict) and cached.get("lat") and cached.get("lon"):
                eff_lat = float(cached["lat"])
                eff_lon = float(cached["lon"])
                eff_label = str(cached.get("name") or c_name)
            else:
                q_url = (
                    "https://geocoding-api.open-meteo.com/v1/search?name="
                    + urllib.parse.quote(c_name)
                    + "&count=1&language=zh&format=json"
                )
                g_res = await _async_http_json(q_url, 6.0)
                results = g_res.get("results") or []
                if not results:
                    return None, None, f"Open-Meteo 未能解析城市 `{c_name}`"
                top = results[0]
                eff_lat = float(top["latitude"])
                eff_lon = float(top["longitude"])
                eff_label = str(top.get("name") or c_name)
                new_geo = {**(geo_cache or {}), c_name: {"lat": eff_lat, "lon": eff_lon, "name": eff_label}}

        if eff_lat == 0.0 and eff_lon == 0.0:
            return None, new_geo, "未设置城市或经纬度"

        f_url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={eff_lat:.4f}&longitude={eff_lon:.4f}"
            "&current=temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,is_day,relative_humidity_2m,cloud_cover"
            "&daily=sunrise,sunset&timezone=auto&forecast_days=1"
        )
        data = await _async_http_json(f_url, 6.0)
        cur = data.get("current") or {}
        if not cur:
            return None, new_geo, "Open-Meteo 返回缺少 current 字段"

        temp_c = float(cur.get("temperature_2m", 15.0))
        app_c = float(cur.get("apparent_temperature", temp_c))
        precip = float(cur.get("precipitation", 0.0) or 0.0)
        wind = float(cur.get("wind_speed_10m", 6.0) or 6.0)
        wmo = int(cur.get("weather_code", 0) or 0)
        is_day_api = bool(int(cur.get("is_day", 1) or 0))
        w_lbl, rain_snow = WMO_CODE_ZH.get(wmo, ("微风多云", precip > 0.1))
        w_kind = infer_weather_kind(w_lbl, rain_snow, wmo_code=wmo)
        hum_pct = float(cur.get("relative_humidity_2m", 85.0 if rain_snow else 55.0) or 55.0)
        cloud_pct = float(cur.get("cloud_cover", 85.0 if rain_snow else 25.0) or 25.0)

        dt = datetime.fromtimestamp(now_ts)
        hour_f = dt.hour + dt.minute / 60.0
        sunrise_h, sunset_h = 6.5, 18.0
        daily = data.get("daily") or {}
        try:
            sr_str = str((daily.get("sunrise") or [""])[0])
            ss_str = str((daily.get("sunset") or [""])[0])
            if "T" in sr_str:
                t_p = sr_str.split("T", 1)[1]
                sunrise_h = int(t_p[:2]) + int(t_p[3:5]) / 60.0
            if "T" in ss_str:
                t_p = ss_str.split("T", 1)[1]
                sunset_h = int(t_p[:2]) + int(t_p[3:5]) / 60.0
        except Exception:
            pass

        lighting, _ = _compute_lighting(hour_f, sunrise_h, sunset_h, w_lbl, rain_snow)
        if not is_day_api and "夜" not in lighting and "微光" not in lighting:
            lighting = "星光夜色"

        snap = WeatherSnapshot(
            source="open_meteo",
            city_label=eff_label or f"{eff_lat:.2f},{eff_lon:.2f}",
            season_zh=season_from_month(dt.month),
            temp_c=round(temp_c, 1),
            apparent_temp_c=round(app_c, 1),
            weather_label=w_lbl,
            weather_kind=w_kind,
            lighting_label=lighting,
            is_rain_or_snow=rain_snow,
            is_day=is_day_api,
            precip_mm=round(precip, 1),
            wind_kmh=round(wind, 1),
            humidity_pct=round(max(5.0, min(100.0, hum_pct)), 0),
            cloud_cover_pct=round(max(0.0, min(100.0, cloud_pct)), 0),
            sunrise_hour=round(sunrise_h, 2),
            sunset_hour=round(sunset_h, 2),
            updated_at=now_ts,
        )
        return snap, new_geo, f"Open-Meteo 已同步：{snap.city_label} {snap.temp_c}°C {snap.weather_label}"
    except Exception as exc:
        return None, new_geo, f"Open-Meteo 获取失败（自动回退纯函数气候模拟）：{type(exc).__name__}"

from __future__ import annotations

import hashlib
import math
import time
from datetime import datetime
from typing import Any

from .biorhythm import BiorhythmState
from .models import HomeState, ItemState, PhysiologyState

HOME_CORNERS: dict[str, dict[str, Any]] = {
    "windowsill": {
        "name": "海天窗台",
        "short": "窗台",
        "desc": "靠着海天交界一面，能听见潮水与风声，适合放小贝壳、玻璃珠、风铃和小盆栽。",
        "default_activities": [
            "靠在海天窗台边听风看云",
            "伸手拨弄窗台上的亮晶晶小摆件",
            "看外面的潮水跟天光慢悠悠晃",
        ],
    },
    "tea_corner": {
        "name": "茶水角与小茶几",
        "short": "茶水角",
        "desc": "摆着温水壶、小茶杯与茶水角小冰箱（pantry），随手热茶垫肚子最顺手。",
        "default_activities": [
            "在茶水角慢悠悠倒温水喝",
            "守着热茶等它晾到刚刚好入口的温度",
            "翻翻茶水角小冰箱看还有什么零食",
        ],
    },
    "desk": {
        "name": "画案与手账桌",
        "short": "画案",
        "desc": "摊着日记手账、星海小图章与平时琢磨写下的笔记，来信字条也多半压在这里。",
        "default_activities": [
            "趴在画案边随手涂几笔小图样",
            "翻看手账桌上的便条与记录",
            "坐在画案前把新记下的零碎念头理顺",
        ],
    },
    "shelf": {
        "name": "陈列书架与小木匣",
        "short": "书架",
        "desc": "收着朋友们送的发卡、明信片、纪念小物与星海手工作品，每件都记着是谁送的。",
        "default_activities": [
            "蹲在陈列书架前把小礼物重新排了排",
            "顺手擦擦木匣子和架上的旧摆件",
        ],
    },
    "bed_nook": {
        "name": "软垫小窝",
        "short": "软垫窝",
        "desc": "铺着软绵抱枕与小毯子、床头放着暖黄小夜灯，最适合犯困时卷起尾巴窝着。",
        "default_activities": [
            "缩在软垫小窝里抱着毯子发呆",
            "点着床头暖黄小台灯半眯着歇息",
            "卷起鲸尾安安静静睡着了",
        ],
    },
}

PLACEABLE_SURFACES = {"windowsill", "shelf", "desk", "tea_corner", "bed_nook"}

COMFORT_ZH_MAP: dict[str, str] = {
    "freezing": "冷得瑟缩发抖",
    "chilly": "有点微凉",
    "comfortable": "舒爽正好",
    "warm": "偏热微闷",
    "muggy": "燥热冒汗",
}

HVAC_MODE_ZH: dict[str, str] = {
    "auto": "恒温自动",
    "heat": "暖气制热",
    "cool": "冷气制冷",
    "off": "已关闭",
}

WINDOW_STATE_ZH: dict[str, str] = {
    "closed": "关窗保暖",
    "cracked_vent": "留缝透气",
    "open": "大开窗通风",
}

WEATHER_STATES = [
    "微风晴朗",
    "薄雾柔云",
    "细雨敲窗",
    "潮水微涨",
    "澄澈星夜",
]


def _pick_weather(now_ts: float, prev_weather: str, hour: int) -> str:
    # Deterministic gentle weather drift every 4 hours (no external API needed)
    bucket = int(now_ts // (4 * 3600))
    seed = hashlib.sha1(f"home_weather:{bucket}".encode("utf-8")).digest()
    idx = seed[0]
    if 21 <= hour or hour <= 5:
        choices = ["澄澈星夜", "细雨敲窗", "薄雾柔云", "微风晴朗"]
        return choices[idx % len(choices)]
    choices = ["微风晴朗", "薄雾柔云", "细雨敲窗", "潮水微涨"]
    return choices[idx % len(choices)]


def _pick_lighting(hour: int, bio: BiorhythmState | None, weather: str) -> str:
    if bio is not None and bio.is_sleeping:
        return "只留窗外星光的熄灯夜色" if "星夜" in weather else "暗灯微凉的夜雨静谧"
    if bio is not None and bio.phase == "wind_down":
        return "软垫边亮着一盏暖黄小台灯"
    if 6 <= hour < 9:
        return "清透微凉的清晨海光"
    if 9 <= hour < 17:
        return "窗外雨雾漫进来的柔灰天光" if "雨" in weather or "雾" in weather else "柔和清亮的日光"
    if 17 <= hour < 20:
        return "橘紫色落日余晖漫过窗台"
    return "室内暖黄小灯和窗外夜色相映"


def _compute_tidiness(clutter: list[str]) -> str:
    n = len(clutter)
    if n == 0:
        return "整洁清爽"
    if n == 1:
        return "还算整齐（只多了一点小零碎）"
    if n == 2:
        return "桌面微微有些乱了"
    return "好几样空杯杂物堆着，该顺手收拾一下"


class HomeSpaceEngine:
    """Manages XingLan's 5-corner lived-in home topology, indoor microclimate (HVAC/window/wetness), clutter, and keepsakes."""

    @staticmethod
    def _clone_with(prev: HomeState, **updates: Any) -> HomeState:
        d = prev.to_dict()
        d.update(updates)
        return HomeState.from_json(d)

    @staticmethod
    def compute_thermal_comfort(
        home: HomeState,
        *,
        outfit_clo: float = 0.65,
        weather_snap: Any = None,
    ) -> tuple[str, str]:
        """Compute ASHRAE-inspired & Don't Starve / Cold Sweat felt thermal band & description."""
        out_app = float(getattr(weather_snap, "apparent_temp_c", home.indoor_temp_c) if weather_snap is not None else home.indoor_temp_c)
        # Window draft / standing by windowsill blends outdoor breeze
        out_mix = 0.35 if home.window_state == "open" else (0.14 if (home.window_state == "cracked_vent" and home.current_corner == "windowsill") else 0.0)
        eff_ambient = home.indoor_temp_c * (1.0 - out_mix) + out_app * out_mix
        wet_chill = -0.06 * float(home.wetness or 0.0)
        eff_felt = eff_ambient + wet_chill + float(home.body_temp_offset or 0.0)
        ideal_temp = 25.5 - 5.2 * max(0.2, min(1.5, float(outfit_clo))) + float(home.acclimation_bias_c or 0.0)
        diff = eff_felt - ideal_temp
        if diff < -4.5:
            band = "freezing"
        elif diff < -1.8:
            band = "chilly"
        elif diff <= 2.2:
            band = "comfortable"
        elif diff <= 4.8:
            band = "warm"
        else:
            band = "muggy"
        return band, COMFORT_ZH_MAP[band]

    @staticmethod
    def step_indoor_climate(
        prev: HomeState,
        *,
        now: float,
        weather_snap: Any = None,
        outfit_clo: float = 0.65,
        outfit_waterproof: bool = False,
    ) -> HomeState:
        """Advance indoor temp/humidity, Don't Starve wetness & Cold Sweat acclimation via 1st-order RC physics."""
        last_ts = prev.climate_updated_at or prev.updated_at or now
        dt = max(0.0, min(6.0 * 3600.0, now - last_ts))
        dt_min = dt / 60.0

        out_t = float(getattr(weather_snap, "temp_c", 16.0) if weather_snap is not None else 16.0)
        out_h = float(getattr(weather_snap, "humidity_pct", 55.0) if weather_snap is not None else 55.0)
        rain_snow = bool(getattr(weather_snap, "is_rain_or_snow", False) if weather_snap is not None else False)
        precip = float(getattr(weather_snap, "precip_mm", 0.0) if weather_snap is not None else 0.0)
        wind = float(getattr(weather_snap, "wind_kmh", 6.0) if weather_snap is not None else 6.0)

        t_in = float(prev.indoor_temp_c)
        h_in = float(prev.indoor_humidity)
        wet = float(prev.wetness)
        body_off = float(prev.body_temp_offset)
        accl = float(prev.acclimation_bias_c)
        win = prev.window_state
        hvac = prev.hvac_mode
        target_t = float(prev.hvac_target_c)

        if prev.climate_updated_at <= 0.0:
            # First-run warm initialization toward realistic cozy indoor baseline
            if hvac == "off":
                t_in = max(14.0, min(26.0, out_t * 0.45 + 13.0))
            else:
                t_in = target_t
            dt = 0.0
            dt_min = 0.0

        # 1. Window + wall passive thermal & moisture transfer
        tau_win = {"open": 1500.0, "cracked_vent": 5400.0, "closed": 21600.0}.get(win, 21600.0)
        alpha_win = 1.0 - math.exp(-dt / tau_win) if dt > 0 else 0.0
        t_in += (out_t - t_in) * alpha_win
        h_in += (out_h - h_in) * (alpha_win * 0.85)

        # 2. HVAC active control & dehumidification / drying
        hvac_active = False
        hvac_target_hum = 45.0
        if hvac == "heat" and t_in < target_t:
            hvac_active = True
            hvac_target_hum = 40.0
        elif hvac == "cool" and t_in > target_t:
            hvac_active = True
            hvac_target_hum = 44.0
        elif hvac == "auto" and win != "open":
            if t_in < (target_t - 1.6) or t_in > (target_t + 1.6):
                hvac_active = True
                hvac_target_hum = 45.0

        if hvac_active and dt > 0:
            tau_hvac = 1200.0 if win != "open" else 3200.0
            alpha_h = 1.0 - math.exp(-dt / tau_hvac)
            t_in += (target_t - t_in) * alpha_h
            h_in += (hvac_target_hum - h_in) * (alpha_h * 0.45)

        # 3. Don't Starve Wetness accumulation / drying & Draft Alert
        draft_alert = ""
        if win == "open" and (rain_snow or wind >= 22.0):
            wp_mul = 0.35 if outfit_waterproof else 1.0
            if rain_snow:
                wet = min(100.0, wet + (precip * 4.5 + 3.2) * wp_mul * min(45.0, dt_min))
                draft_alert = "外头正下着雨雪还大开着窗，冷风和湿气直往屋里扑"
            else:
                draft_alert = "窗外北风劲吹，开着大窗屋里透风发凉"
        else:
            # Drying rate scales up when HVAC heating/auto is active or indoor air is dry
            dry_rate = 1.8 if (hvac == "heat" or (hvac == "auto" and t_in >= 20.0)) else (0.9 if hvac == "cool" else 0.45)
            if h_in > 75.0:
                dry_rate *= 0.4
            wet = max(0.0, wet - dry_rate * dt_min)

        # 4. Thermal food offset decay (tau = 45 min) & Cold Sweat acclimation (tau = 72h)
        if dt > 0:
            body_off *= math.exp(-dt / 2700.0)
            if abs(body_off) < 0.05:
                body_off = 0.0
            acc_target = max(-3.0, min(3.0, (out_t - 20.0) * 0.16))
            accl += (acc_target - accl) * (1.0 - math.exp(-dt / (72.0 * 3600.0)))

        t_in = max(-5.0, min(42.0, t_in))
        h_in = max(15.0, min(98.0, h_in))
        tmp = HomeSpaceEngine._clone_with(
            prev,
            indoor_temp_c=t_in,
            indoor_humidity=h_in,
            wetness=wet,
            body_temp_offset=body_off,
            acclimation_bias_c=accl,
            draft_alert=draft_alert,
            climate_updated_at=now,
        )
        band, _ = HomeSpaceEngine.compute_thermal_comfort(tmp, outfit_clo=outfit_clo, weather_snap=weather_snap)
        return HomeSpaceEngine._clone_with(tmp, climate_comfort=band)

    @staticmethod
    def set_hvac(prev: HomeState, mode: str, target_c: float | None = None, *, now: float) -> HomeState:
        m = (mode or "auto").strip().lower()
        if m not in {"off", "cool", "heat", "auto"}:
            m = "auto"
        tgt = prev.hvac_target_c if target_c is None else max(16.0, min(30.0, float(target_c)))
        return HomeSpaceEngine._clone_with(prev, hvac_mode=m, hvac_target_c=tgt, updated_at=now)

    @staticmethod
    def set_window(prev: HomeState, window_state: str, *, now: float) -> HomeState:
        w = (window_state or "closed").strip().lower()
        if w not in {"closed", "cracked_vent", "open"}:
            w = "closed"
        return HomeSpaceEngine._clone_with(prev, window_state=w, updated_at=now)

    @staticmethod
    def apply_thermal_food_effect(prev: HomeState, thermal: str, *, now: float) -> HomeState:
        th = (thermal or "none").strip().lower()
        delta = 2.6 if th == "hot" else (1.4 if th == "warm" else (-2.6 if th == "cold" else 0.0))
        new_off = max(-10.0, min(10.0, float(prev.body_temp_offset) + delta))
        new_wet = max(0.0, float(prev.wetness) - (6.0 if th == "hot" else (3.0 if th == "warm" else 0.0)))
        return HomeSpaceEngine._clone_with(prev, body_temp_offset=new_off, wetness=new_wet, updated_at=now)

    @staticmethod
    def spoilage_rate_multiplier(home: HomeState, container: str = "desk") -> float:
        """Don't Starve inspired seasonal/room food decay rate coupled with container storage."""
        c = (container or "desk").strip().lower()
        if c == "dimension_vault":
            return 0.05
        if c in {"fridge", "pantry"}:
            return 0.25
        t = float(home.indoor_temp_c)
        if t >= 26.5:
            return 1.35
        if t <= 11.0:
            return 0.75
        return 1.0

    @staticmethod
    def advance(
        prev: HomeState,
        *,
        now: float,
        bio: BiorhythmState | None = None,
        phys: PhysiologyState | None = None,
        weather_snap: Any = None,
        outfit_clo: float = 0.65,
        outfit_waterproof: bool = False,
    ) -> HomeState:
        dt = datetime.fromtimestamp(now)
        hour = dt.hour

        if weather_snap is not None:
            weather = str(getattr(weather_snap, "weather_label", prev.weather) or prev.weather)
            lighting = str(getattr(weather_snap, "lighting_label", "") or _pick_lighting(hour, bio, weather))
            atmo_ts = float(getattr(weather_snap, "updated_at", now) or now)
        else:
            weather = prev.weather
            atmo_ts = prev.atmosphere_updated_at
            if atmo_ts <= 0 or (now - atmo_ts) >= 4 * 3600:
                weather = _pick_weather(now, prev.weather, hour)
                atmo_ts = now
            lighting = _pick_lighting(hour, bio, weather)
        corner = prev.current_corner if prev.current_corner in HOME_CORNERS else "windowsill"
        activity = prev.activity
        corner_ts = prev.corner_entered_at or now

        # Natural drift between corners every >= 45 minutes or immediately on sleep/wake shift
        should_drift = prev.updated_at <= 0 or (now - corner_ts) >= 2700.0
        if bio is not None and bio.is_sleeping and corner != "bed_nook":
            corner = "bed_nook"
            activity = "缩在软垫小窝里卷起尾巴安安静静睡着了"
            corner_ts = now
        elif bio is not None and not bio.is_sleeping and corner == "bed_nook" and bio.phase not in {"wind_down", "wake_inertia"}:
            should_drift = True

        if should_drift and (bio is None or not bio.is_sleeping):
            if phys is not None and (phys.hydration <= 0.30 or phys.stomach_load <= 0.20):
                corner = "tea_corner"
                activity = "晃到茶水角看看还有没有喝的和垫肚子的"
            elif bio is not None and bio.phase in {"wake_inertia", "morning_clear"}:
                corner = "windowsill"
                activity = "在海天窗台边听雨吹风醒神" if "雨" in weather else "靠在海天窗台边吹风醒神"
            elif bio is not None and bio.phase in {"afternoon_dip", "dark_phase_rest"}:
                corner = "bed_nook" if bio.phase == "dark_phase_rest" else "tea_corner"
                activity = (
                    "退回软垫小窝里安静歇着喘口气"
                    if corner == "bed_nook"
                    else "午后懒洋洋守在茶水角慢慢喝水"
                )
            elif bio is not None and bio.phase == "wind_down":
                corner = "bed_nook"
                activity = "点亮暖黄小台灯窝进软垫里准备睡觉"
            else:
                corner = "desk" if (int(now // 3600) % 2 == 0) else "windowsill"
                acts = HOME_CORNERS[corner]["default_activities"]
                activity = acts[int(now // 1800) % len(acts)]
            corner_ts = now

        stepped = HomeSpaceEngine.step_indoor_climate(
            prev,
            now=now,
            weather_snap=weather_snap,
            outfit_clo=outfit_clo,
            outfit_waterproof=outfit_waterproof,
        )
        return HomeSpaceEngine._clone_with(
            stepped,
            current_corner=corner,
            activity=activity,
            lighting=lighting,
            weather=weather,
            clutter_items=list(prev.clutter_items),
            tidiness=_compute_tidiness(prev.clutter_items),
            atmosphere_updated_at=atmo_ts,
            corner_entered_at=corner_ts,
            updated_at=now,
        )

    @staticmethod
    def move_corner(prev: HomeState, corner: str, *, activity: str = "", now: float) -> HomeState:
        c = corner if corner in HOME_CORNERS else "windowsill"
        act = activity.strip() or HOME_CORNERS[c]["default_activities"][0]
        return HomeSpaceEngine._clone_with(
            prev,
            current_corner=c,
            activity=act,
            corner_entered_at=now,
            updated_at=now,
        )

    @staticmethod
    def add_clutter(prev: HomeState, label: str, *, now: float) -> HomeState:
        clean = str(label or "").strip()[:32]
        items = list(prev.clutter_items)
        if clean:
            items.append(clean)
            items = items[-6:]
        return HomeSpaceEngine._clone_with(
            prev,
            clutter_items=items,
            tidiness=_compute_tidiness(items),
            updated_at=now,
        )

    @staticmethod
    def tidy(prev: HomeState, *, now: float) -> tuple[HomeState, list[str]]:
        cleared = list(prev.clutter_items)
        nxt = HomeSpaceEngine._clone_with(
            prev,
            activity="顺手把屋子收拾得整整齐齐的",
            clutter_items=[],
            tidiness="整洁清爽",
            corner_entered_at=now,
            updated_at=now,
        )
        return nxt, cleared

    @staticmethod
    def render_projector_lines(
        home: HomeState,
        *,
        placed_items: list[ItemState],
        pantry_items: list[ItemState],
        phys: PhysiologyState | None,
        outfit_name: str = "",
        weather_snap: Any = None,
        now: float,
    ) -> list[str]:
        """Build ultra-concise, zero-float home + microclimate context lines for Projector."""
        c_info = HOME_CORNERS.get(home.current_corner, HOME_CORNERS["windowsill"])
        wear_txt = f"穿着{outfit_name}" if outfit_name else ""
        season_band = ""
        if weather_snap is not None:
            s_zh = str(getattr(weather_snap, "season_zh", "") or "")
            tb_zh = weather_snap.temp_band_zh() if callable(getattr(weather_snap, "temp_band_zh", None)) else ""
            if s_zh and tb_zh:
                season_band = f"{s_zh}季·{tb_zh}·"

        win_txt = "开窗透风" if home.window_state == "open" else ("窗留透气缝" if home.window_state == "cracked_vent" else "关窗")
        if home.hvac_mode == "heat":
            hvac_txt = "暖气"
        elif home.hvac_mode == "cool":
            hvac_txt = "空调"
        elif home.hvac_mode == "auto" and home.window_state != "open":
            hvac_txt = "恒温"
        else:
            hvac_txt = "未开空调"
        sensation = COMFORT_ZH_MAP.get(home.climate_comfort, "")
        wet_txt = "，袖口带湿" if home.wetness >= 30.0 else ""
        climate_tail = f"{win_txt}{hvac_txt}体感{sensation}{wet_txt}" if sensation else ""
        if home.draft_alert:
            climate_tail = f"{home.draft_alert}{wet_txt}"

        # Strip redundant corner prefix inside activity (e.g. "靠在海天窗台边..." -> "靠在窗边...")
        act_short = (home.activity or "").replace(c_info["name"], "").strip("在边 ") or home.activity
        inner_bits = "，".join(b for b in (wear_txt, act_short, climate_tail) if b)
        lines = [
            f"· 此刻空间：{season_band}{home.weather}·{home.lighting}，{c_info['name']}（{inner_bits}）"
        ]
        # Pantry items ONLY appear when thirsty/hungry so they never bloat normal prompts
        if pantry_items and phys is not None and (phys.hydration <= 0.30 or phys.stomach_load <= 0.20):
            p_desc = "、".join(
                f"{it.display_name}(剩{it.servings_remaining}份)" for it in pantry_items[:3]
            )
            lines.append(f"· 茶水角备着：{p_desc}")
        # Clutter gentle nudge when >= 2 mess traces accumulated
        if len(home.clutter_items) >= 2:
            lines.append(f"· 屋里杂物：留着{'、'.join(home.clutter_items[-2:])}未收")
        # Low-frequency single ambient keepsake spark from current corner (deterministic ~2h rotation)
        here_placed = [it for it in placed_items if it.location == home.current_corner]
        if here_placed:
            slot = int(now // 7200) % len(here_placed)
            spark = here_placed[slot]
            prov_raw = str(spark.provenance or "").strip()
            if "亲手合成" in prov_raw:
                prov_short = prov_raw.split("（", 1)[0].replace("由", "")
            elif prov_raw.startswith("来自 "):
                prov_short = prov_raw[3:].split(" · ", 1)[0].strip()[:14] + "赠"
            else:
                prov_short = prov_raw[:18]
            lines.append(f"· 角落瞥见：{c_info['short']}摆着「{spark.display_name}」" + (f"（{prov_short}）" if prov_short else ""))
        return lines

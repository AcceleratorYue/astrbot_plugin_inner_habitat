from __future__ import annotations

import hashlib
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
        "desc": "摊着日记手账、小图章与平时琢磨写下的笔记，来信字条也多半压在这里。",
        "default_activities": [
            "趴在画案边随手涂几笔小图样",
            "翻看手账桌上的便条与记录",
            "坐在画案前把新记下的零碎念头理顺",
        ],
    },
    "shelf": {
        "name": "陈列书架与小木匣",
        "short": "书架",
        "desc": "收着朋友们送的发卡、明信片、纪念小物与手工作品，每件都记着是谁送的。",
        "default_activities": [
            "蹲在陈列书架前把小礼物重新排了排",
            "顺手擦擦木匣子和架上的旧摆件",
        ],
    },
    "bed_nook": {
        "name": "软垫小窝",
        "short": "软垫窝",
        "desc": "铺着软绵抱枕与小毯子、床头放着暖黄小夜灯，最适合犯困时惬意窝着歇息。",
        "default_activities": [
            "缩在软垫小窝里抱着毯子发呆",
            "点着床头暖黄小台灯半眯着歇息",
            "裹紧小毯子安安静静睡着了",
        ],
    },
}

PLACEABLE_SURFACES = {"windowsill", "shelf", "desk", "bed_nook"}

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
    """Manages XingLan's 5-corner lived-in home topology, atmosphere, clutter, and keepsakes."""

    @staticmethod
    def advance(
        prev: HomeState,
        *,
        now: float,
        bio: BiorhythmState | None = None,
        phys: PhysiologyState | None = None,
        weather_snap: Any = None,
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

        return HomeState(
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
        return HomeState(
            current_corner=c,
            activity=act,
            lighting=prev.lighting,
            weather=prev.weather,
            clutter_items=list(prev.clutter_items),
            tidiness=prev.tidiness,
            atmosphere_updated_at=prev.atmosphere_updated_at,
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
        return HomeState(
            current_corner=prev.current_corner,
            activity=prev.activity,
            lighting=prev.lighting,
            weather=prev.weather,
            clutter_items=items,
            tidiness=_compute_tidiness(items),
            atmosphere_updated_at=prev.atmosphere_updated_at,
            corner_entered_at=prev.corner_entered_at,
            updated_at=now,
        )

    @staticmethod
    def tidy(prev: HomeState, *, now: float) -> tuple[HomeState, list[str]]:
        cleared = list(prev.clutter_items)
        nxt = HomeState(
            current_corner=prev.current_corner,
            activity="顺手把屋子收拾得整整齐齐的",
            lighting=prev.lighting,
            weather=prev.weather,
            clutter_items=[],
            tidiness="整洁清爽",
            atmosphere_updated_at=prev.atmosphere_updated_at,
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
        """Build ultra-concise, zero-float home context lines for Projector."""
        c_info = HOME_CORNERS.get(home.current_corner, HOME_CORNERS["windowsill"])
        wear_txt = f"穿着{outfit_name}" if outfit_name else ""
        season_band = ""
        if weather_snap is not None:
            s_zh = str(getattr(weather_snap, "season_zh", "") or "")
            tb_zh = weather_snap.temp_band_zh() if callable(getattr(weather_snap, "temp_band_zh", None)) else ""
            if s_zh and tb_zh:
                season_band = f"{s_zh}季·{tb_zh}·"
        act_short = (home.activity or "").replace(c_info["name"], "").strip("在边 ") or home.activity
        inner_bits = "，".join(b for b in (wear_txt, act_short) if b)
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

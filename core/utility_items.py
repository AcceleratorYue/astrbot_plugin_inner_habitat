"""Utility items (`utility` fourth category): catalog, classification and non-gastric `use` settlement.

Boundaries:
- food/drink -> `eat`/`drink` via dual-compartment PK (stomach depot -> plasma half-life);
- wearable -> `equip`/`unequip`; display aura -> `display`/`place`;
- **utility items** are neither eaten nor passive-only: they are actively **used** via `use` with durability/uses,
  applying direct body/environment cues and timed `util_*` status cards WITHOUT touching stomach PK or taste traces.
"""
from __future__ import annotations

import copy
import json
import math
import time
from pathlib import Path
from typing import Any

UTILITY_KINDS: frozenset[str] = frozenset({
    "rain_shield", "warm_pack", "light", "vacuum_flask", "watering_can", "garden_trowel",
    "fishing_rod", "picnic_mat", "outdoor_view", "cleaning", "ointment", "sun_guard",
    "reading", "general_utility",
})

UTILITY_AFFORDANCES: list[str] = ["use", "inspect", "place", "store", "trash"]


def _up(
    kind: str,
    uses_total: int,
    consumable_type: str,
    cooldown_sec: float,
    scene_tags: list[str],
    outdoor_only: bool,
    fit_trace: str,
    miss_trace: str,
    *,
    card_suffix: str = "",
    card_name: str = "",
    card_icon: str = "✨",
    card_cue: str = "",
    card_duration: float = 3600.0,
    wetness_delta: float = 0.0,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "uses_total": int(uses_total),
        "consumable_type": consumable_type,  # durability | count | none
        "durability_cost": 1,
        "cooldown_sec": float(cooldown_sec),
        "scene_tags": list(scene_tags),
        "outdoor_only": bool(outdoor_only),
        "effects_on_fit": {
            "trace_text": fit_trace,
            "wetness_delta": float(wetness_delta),
            "status_card": (
                {
                    "effect_id_suffix": card_suffix or kind,
                    "name": card_name or "使用小物的余感",
                    "icon": card_icon,
                    "category": "positive",
                    "duration_sec": float(card_duration),
                    "cue_text": card_cue or fit_trace,
                }
                if (card_name or card_cue)
                else None
            ),
        },
        "effects_on_miss": {"trace_text": miss_trace},
    }


def _cat(
    item_key: str,
    name: str,
    aliases: list[str],
    price: int,
    default_shop: str,
    uprof: dict[str, Any],
    lore: str,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "display_name": name,
        "aliases": list(aliases),
        "price": int(price),
        "default_shop": default_shop,
        "utility_profile": uprof,
        "lore": lore,
    }


UTILITY_ITEM_CATALOG: list[dict[str, Any]] = [
    _cat(
        "umbrella", "折叠雨伞", ["雨伞", "折叠伞", "太阳伞", "晴雨伞", "伞"], 45, "shop_daily",
        _up(
            "rain_shield", 20, "durability", 120.0, ["rain", "snow", "heat"], True,
            "你撑开伞面举过头顶，细密的伞布把外界的雨雪和风都稳稳挡在外面，身上干爽踏实。",
            "你在屋里撑开伞转了一圈，抬头看看天花板——屋里又没下雨，随即好笑着把伞收了起来。",
            card_suffix="dry_umbrella", card_name="干爽避雨", card_icon="☂️",
            card_cue="伞面把雨点挡在外面，身上干干爽爽的很自在", card_duration=2700.0, wetness_delta=-30.0,
        ),
        "一把轻便的折叠伞，下雨天撑开最安心，晴天也能遮阳。",
    ),
    _cat(
        "thermos_cup", "保温杯", ["保温水杯", "保温杯", "保温壶"], 55, "shop_daily",
        {
            **_up(
                "vacuum_flask", 5, "durability", 60.0, ["cold", "leisure"], False,
                "你拧开保温杯盖吹了吹热气，喝下一口温热的茶水，暖意顺着喉咙慢慢淌到胃里，整个人松快起来。",
                "你捧起保温杯抿了一小口温水，杯身温温的很贴心。",
                card_suffix="thermos_warmth", card_name="暖茶入喉", card_icon="🍵",
                card_cue="刚喝过保温杯里温热的水，胃里暖融融的", card_duration=3600.0,
            ),
            "drink_charges_total": 5,
        },
        "保温效果很好的水杯，出门前装满温水，出门在外随时能喝上一口热的。",
    ),
    _cat(
        "hand_warmer", "暖手宝", ["暖手宝", "暖宝宝", "暖手袋"], 28, "shop_daily",
        _up(
            "warm_pack", 5, "durability", 300.0, ["cold"], False,
            "你把暖手宝拢在手心里，隔着布套也能感觉到热乎气一点点透进来，冰凉的指尖慢慢舒展开了。",
            "这会儿手倒不算冷，暖手宝捂在手里热烘烘的，抱了一会儿就放到一边散热。",
            card_suffix="warm_hands", card_name="手心暖融融", card_icon="🔥",
            card_cue="手心被暖手宝烘得热乎乎的，指尖一点也不僵", card_duration=5400.0,
        ),
        "小巧的随身暖手宝，天气冷的时候握在手里很管用。",
    ),
    _cat(
        "steam_eye_mask", "蒸汽眼罩", ["蒸汽眼罩", "热敷眼罩", "眼罩"], 12, "shop_daily",
        _up(
            "warm_pack", 1, "count", 600.0, ["tired", "leisure"], False,
            "你拆开蒸汽眼罩轻轻敷在眼睛上，温温热热的蒸汽慢慢熨着眼皮，酸胀和紧绷感一点点散开，安静得想小憩一会儿。",
            "你试着把蒸汽眼罩戴了一会儿，温热感敷得眼皮放松了不少。",
            card_suffix="eye_relax", card_name="眼部热敷放松", card_icon="🌙",
            card_cue="刚敷过蒸汽眼罩，眼周松松软软的有些犯困意", card_duration=3600.0,
        ),
        "一次性热敷蒸汽眼罩，累了敷一片特别解压。",
    ),
    _cat(
        "flashlight", "手电筒", ["手电筒", "手电", "强光手电"], 50, "shop_daily",
        _up(
            "light", 30, "durability", 90.0, ["dark"], False,
            "你按下开关，一束明亮的光柱切开黑暗，照得前方的路和小径清清楚楚，心里一下子有底了。",
            "你按亮手电筒晃了晃光柱，大白天下光束显得淡淡的。",
            card_suffix="lit_path", card_name="手电照明中", card_icon="🔦",
            card_cue="手电筒的光束照亮了前方，连暗处的角落都能看清", card_duration=1800.0,
        ),
        "亮度不错的便携小手电，走夜路和钻暗树林离不开它。",
    ),
    _cat(
        "watering_can", "园艺水壶", ["园艺水壶", "浇水壶", "洒水壶"], 30, "shop_seed",
        _up(
            "watering_can", 50, "durability", 30.0, ["garden"], False,
            "你提着园艺水壶细细浇了一圈水，泥土很快变得湿润松软，叶片上也挂起了亮晶晶的小水珠。",
            "你掂了掂水壶试了试水线，水珠在地上溅出一小片深色。",
            card_suffix="", card_duration=0.0,
        ),
        "长嘴园艺浇水壶，种花种菜浇水很均匀。",
    ),
    _cat(
        "garden_trowel", "园艺铲", ["园艺铲", "小铲子", "种花铲"], 25, "shop_seed",
        _up(
            "garden_trowel", 60, "durability", 30.0, ["garden"], False,
            "你用园艺铲轻轻翻了翻松软的泥土，把菜畦边的小杂草一并清掉了。",
            "你拿园艺铲在空地轻轻比划了一下，还不急着翻土。",
            card_suffix="", card_duration=0.0,
        ),
        "结实的小园艺铲，播种翻土清杂草都用得上。",
    ),
    _cat(
        "fishing_rod", "鱼竿", ["钓鱼竿", "鱼竿", "钓竿"], 75, "shop_daily",
        _up(
            "fishing_rod", 40, "durability", 60.0, ["fishing"], True,
            "你甩竿试了试手感，鱼线在空中划出一道利落的弧线，就等着去水边抛竿了（在海边或渔港用 fish 正式垂钓）。",
            "你在屋里拿着鱼竿比划了一下，竿梢差点扫到花瓶，还是去海边再甩吧。",
            card_suffix="", card_duration=0.0,
        ),
        "一根趁手的碳素鱼竿，带鱼去海边或渔港才能好好钓鱼。",
    ),
    _cat(
        "picnic_mat", "野餐垫", ["野餐垫", "防潮垫"], 40, "shop_daily",
        _up(
            "picnic_mat", 50, "durability", 60.0, ["leisure"], True,
            "你在干净的草地上铺开野餐垫，压好四个角，坐下来风从耳边吹过，特别想把包里的点心拿出来摆一桌。",
            "你在地板上铺了铺野餐垫坐了坐，还是铺在大自然的草地上更有野餐味道。",
            card_suffix="picnic_mode", card_name="野餐小憩", card_icon="🧺",
            card_cue="坐在野餐垫上晒着风，周围的一切都慢悠悠的", card_duration=5400.0,
        ),
        "防水防潮的野餐垫，铺在草坪或沙滩上就能舒舒服服野餐。",
    ),
    _cat(
        "binoculars", "望远镜", ["望远镜", "双筒望远镜"], 95, "shop_curio",
        _up(
            "outdoor_view", 30, "durability", 120.0, ["leisure"], True,
            "你举起望远镜贴到眼前，远处的海鸥、浪尖和天际线一下子被拉到眼前，连飞羽的纹路都看得清清楚楚，心胸也跟着开阔起来。",
            "你隔着窗举起望远镜往远处望了望，还是走出去看得更辽阔。",
            card_suffix="far_view", card_name="远眺开阔", card_icon="🔭",
            card_cue="刚才用望远镜看到了很远很清楚的风景，心里开阔了不少", card_duration=2400.0,
        ),
        "光学很清楚的望远镜，在海边、山顶和高处看远景特别棒。",
    ),
    _cat(
        "cooling_balm", "外用清凉油", ["清凉油", "风油精", "薄荷膏"], 16, "shop_daily",
        _up(
            "ointment", 15, "durability", 180.0, ["heat", "tired", "garden"], False,
            "你蘸了一点清凉油抹在太阳穴上，凉丝丝的薄荷气息散开，昏沉的脑袋一下子清醒了不少（这是外用的，不能吃哦）。",
            "你抹了一点清凉油在手腕上闻了闻，清清凉凉的味道直冲鼻尖。",
            card_suffix="cool_mint_calm", card_name="清凉醒神", card_icon="🌿",
            card_cue="太阳穴抹了清凉油，凉丝丝的特别清醒", card_duration=2700.0,
        ),
        "外用的清凉油，抹一点在太阳穴或手腕上提神清凉（不可食用）。",
    ),
    _cat(
        "cleaning_cloth", "清洁抹布", ["清洁抹布", "抹布", "清洁喷雾"], 10, "shop_daily",
        _up(
            "cleaning", 20, "durability", 60.0, ["clutter"], False,
            "你打湿抹布擦过桌面和边角，灰尘和碎屑都被擦得干干净净，眼前一下子清爽了。",
            "你拿抹布擦了擦桌面，顺手把小角落也抹了一遍。",
            card_suffix="", card_duration=0.0, wetness_delta=0.0,
        ),
        "吸水性好的清洁布，屋里落灰或有碎屑时擦一擦就干净。",
    ),
    _cat(
        "sunscreen", "防晒霜", ["防晒霜", "防晒乳"], 25, "shop_daily",
        _up(
            "sun_guard", 20, "durability", 180.0, ["heat", "sun_exposure"], False,
            "你挤了一点防晒霜仔细涂匀在脸颊和手臂上，形成一层轻薄的保护膜，再出门晒太阳也不怕晒得脸烫了。",
            "你涂了一点防晒霜，润润的很快就吸收了。",
            card_suffix="uv_shield", card_name="防晒呵护", card_icon="🧴",
            card_cue="涂好了防晒霜，皮肤润润的不怕大太阳晒了", card_duration=10800.0,
        ),
        "清爽不油腻的防晒霜，晴天出门去海边前先涂好。",
    ),
    _cat(
        "story_book", "一本闲书", ["一本闲书", "闲书", "小说", "画册", "故事书", "书"], 32, "shop_curio",
        _up(
            "reading", 100, "none", 600.0, ["leisure", "tired"], False,
            "你窝在舒服的位置翻开书读了几页，纸页沙沙作响，一下子跟着故事走进了另一个世界，连时间都慢了下来。",
            "你随手翻开书读了一小段，字里行间有些意思。",
            card_suffix="reading_immersed", card_name="书香沉浸", card_icon="📖",
            card_cue="刚读了几页有趣的书，思绪还留在故事里意犹未尽", card_duration=5400.0,
        ),
        "一本装帧舒服的闲书，随时可以翻几页消磨时光。",
    ),
]

_BY_ITEM_KEY: dict[str, dict[str, Any]] = {c["item_key"]: c for c in UTILITY_ITEM_CATALOG}

# Safe multi-character / unambiguous root keywords for heuristic fallback (never bare "水"/"油"/"鱼" that hit food!)
_UTILITY_ROOT_KEYWORDS: tuple[str, ...] = (
    "雨伞", "折叠伞", "太阳伞", "晴雨伞", "遮阳伞", "手电筒", "手电", "暖手宝", "暖宝宝", "暖手袋",
    "蒸汽眼罩", "眼罩", "耳塞", "保温杯", "保温壶", "水壶", "浇水壶", "园艺水壶", "园艺铲", "小铲子",
    "铁锹", "鱼竿", "钓竿", "望远镜", "野餐垫", "防潮垫", "充电宝", "充电器", "小风扇", "电风扇",
    "加湿器", "创可贴", "急救包", "清凉油", "风油精", "薄荷膏", "防晒霜", "防晒乳", "抹布", "扫帚",
    "拖把", "吸尘器", "清洁喷雾", "画册", "闲书", "小说", "故事书", "指甲剪", "小剪刀", "手电筒",
)


def get_utility_catalog_entry(item_key: str) -> dict[str, Any] | None:
    k = str(item_key or "").strip()
    if k.startswith("util:"):
        k = k.split(":", 1)[1]
    e = _BY_ITEM_KEY.get(k)
    return copy.deepcopy(e) if e is not None else None


def match_utility_catalog(item_name: str) -> dict[str, Any] | None:
    """Match common practical item names to built-in utility catalog (exact aliases incl 1-char, tight substring)."""
    import re as _re

    raw = str(item_name or "").strip()
    if not raw:
        return None
    q = _re.sub(r"^(?:一|两|二|几|\d+)(?:把|个|只|杯|碗|盘|碟|份|块|罐|条|颗|串|对|双|提|壶|瓶|本|册|支|件|盒|副|台|盏)+", "", raw).strip()
    ql = q.lower()
    raw_l = raw.lower()
    # Exact first (allows 1-char exact aliases like "伞" or "书")
    for c in UTILITY_ITEM_CATALOG:
        names = [c["display_name"], *c["aliases"]]
        if any(nm.lower() in {ql, raw_l} for nm in names):
            return copy.deepcopy(c)
    if len(q) < 2:
        return None
    cands: list[tuple[int, int, dict[str, Any]]] = []
    for c in UTILITY_ITEM_CATALOG:
        for nm in [c["display_name"], *c["aliases"]]:
            nl = nm.lower()
            if len(nl) < 2:
                continue
            if ql in nl or nl in ql:
                dlen = abs(len(nl) - len(ql))
                min_l = min(len(nl), len(ql))
                if dlen <= 2 or min_l / max(len(nl), len(ql)) >= 0.6:
                    cands.append((dlen, -min_l, c))
                    break
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1]))
    return copy.deepcopy(cands[0][2])


def looks_like_utility_root(item_name: str) -> bool:
    txt = str(item_name or "").strip()
    if not txt:
        return False
    return any(k in txt for k in _UTILITY_ROOT_KEYWORDS)


def build_utility_item_profile(item_key: str, display_name: str, aliases: list[str] | None = None) -> Any:
    from .item_catalog import ItemProfile

    return ItemProfile(
        item_key=str(item_key),
        display_aliases=list(dict.fromkeys([display_name, *(aliases or [])])),
        category="utility",
        culinary_values={},
        phys_effects={},  # Never gastric satiety/hydration!
        mood_effects={"comfort": 0.06},
        craft_role="finished",
        shelf_life_hours=87600.0,
        inedible=True,
        forbidden=False,
        source="builtin",
        gm_reasoning="实用物品（主动 use 使用，非食用非奇物）",
        updated_at=0.0,
    )


def utility_profile_from_component(comp: dict[str, Any]) -> dict[str, Any]:
    u = copy.deepcopy(comp or {})
    u.setdefault("kind", "general_utility")
    u.setdefault("uses_total", 20)
    u.setdefault("consumable_type", "durability")
    u.setdefault("durability_cost", 1)
    u.setdefault("cooldown_sec", 60.0)
    u.setdefault("scene_tags", [])
    u.setdefault("outdoor_only", False)
    u.setdefault("effects_on_fit", {"trace_text": f"你用了一下它，用起来挺顺手，带来了实实在在的作用。"})
    u.setdefault("effects_on_miss", {"trace_text": "你摆弄了一下它，这个时机用它的效果平平。"})
    return u


def resolve_item_utility_profile(item_name: str, item_key: str, props: dict[str, Any] | None = None, prof_category: str = "") -> dict[str, Any] | None:
    """Resolve utility_profile from physical_props override, MC component, or built-in utility catalog."""
    p = props or {}
    if isinstance(p.get("utility_profile"), dict) and p["utility_profile"]:
        return copy.deepcopy(p["utility_profile"])
    if prof_category == "utility" or str(item_key or "").startswith("util:"):
        ent = get_utility_catalog_entry(str(item_key or ""))
        if ent is not None:
            return ent["utility_profile"]
    ent = get_utility_catalog_entry(str(item_key or ""))
    if ent is not None:
        return ent["utility_profile"]
    m = match_utility_catalog(item_name)
    if m is not None and (prof_category == "utility" or p.get("namespace_id", "").startswith("util:") or prof_category in {"", "utility"}):
        # Avoid hijacking legacy food rows that happen to share a token; require utility evidence unless exact catalog name
        if prof_category in ("utility", "") or str(p.get("namespace_id", "")).startswith("util:") or (m["display_name"] == str(item_name).strip() or str(item_name).strip() in m["aliases"]):
            return m["utility_profile"]
    # Component items with ihh:utility in embedded stack_json
    sj = p.get("stack_json")
    try:
        from .item_components import get_shared_datapack_registry

        iid = str(p.get("item_def_id") or "")
        if iid and get_shared_datapack_registry().get(iid) is not None:
            comp = get_shared_datapack_registry().get(iid).default_components.get("ihh:utility")
            if isinstance(comp, dict):
                return utility_profile_from_component(comp)
    except Exception:
        pass
    _ = sj
    if prof_category == "utility" or str(item_key or "").startswith("util") or str(p.get("category") or "") == "utility":
        return {
            "kind": "general_utility",
            "uses_total": 10,
            "consumable_type": "durability",
            "durability_cost": 1,
            "cooldown_sec": 60.0,
            "scene_tags": ["leisure"],
            "outdoor_only": False,
            "effects_on_fit": {"trace_text": f"你顺手用了用「{item_name}」，感觉还挺趁手的。"},
            "effects_on_miss": {"trace_text": f"你摆弄了一下「{item_name}」，眼下没太用上它。"},
        }
    return None


def is_utility_item_row(item_name: str, item_key: str, props: dict[str, Any], namespace_id: str = "", prof_category: str = "") -> bool:
    if str(namespace_id or props.get("namespace_id") or "").startswith("util:"):
        return True
    if isinstance(props.get("utility_profile"), dict) and props["utility_profile"]:
        return True
    return prof_category == "utility"


def build_utility_scene_context(store: Any, now: float | None = None) -> dict[str, Any]:
    """Build physical environment snapshot for scene-fit judgment (reads current layer from world_state)."""
    now_ts = float(now if now is not None else time.time())
    layer = "home"
    loc_name = "海畔阁楼"
    try:
        with store._lock:
            r = store._connect().execute("SELECT layer, location_name FROM world_state WHERE id=1").fetchone()
            if r:
                layer = str(r[0] or "home")
                loc_name = str(r[1] or "海畔阁楼")
    except Exception:
        pass
    is_outdoor = layer in {"village", "portal_real", "outdoor"}

    from datetime import datetime

    dt = datetime.fromtimestamp(now_ts)
    hour_f = dt.hour + dt.minute / 60.0
    temp_c = 22.0
    weather_kind = "clear"
    weather_label = ""
    climate = "mild"
    wetness = 0.0
    clutter_count = 0
    lighting = "柔和日光"
    try:
        home = store.get_home_state()
        temp_c = float(getattr(home, "indoor_temp_c", 22.0) or 22.0)
        climate = str(getattr(home, "climate_comfort", "mild") or "mild")
        wetness = float(getattr(home, "wetness", 0.0) or 0.0)
        clutter_count = len(getattr(home, "clutter_items", []) or [])
        lighting = str(getattr(home, "lighting", "") or "")
    except Exception:
        pass

    if is_outdoor:
        if layer == "portal_real":
            # Portal real-world scene: read ONLY destination weather in world_state.weather_json,
            # never store.get_effective_weather (home weather stays completely isolated).
            temp_c = 20.0
            weather_kind = "clear"
            climate = "mild"
            try:
                with store._lock:
                    wr = store._connect().execute("SELECT weather_json FROM world_state WHERE id=1").fetchone()
                wj = json.loads(str(wr[0] or "{}")) if wr else {}
                if not isinstance(wj, dict):
                    wj = {}
                raw_t = wj.get("temp_c", 20.0)
                temp_c = float(raw_t if raw_t is not None else 20.0)
                k_raw = str(wj.get("kind") or wj.get("weather_kind") or "clear").strip().lower()
                lbl = str(wj.get("weather_label") or "").strip()
                weather_label = lbl
                if k_raw == "snow" or "雪" in lbl:
                    weather_kind = "snow"
                elif k_raw in {"rain", "thunder"} or "雨" in lbl:
                    weather_kind = "thunder" if k_raw == "thunder" else "rain"
                elif k_raw in {"cloudy", "partly_cloudy"} or "阴" in lbl or "云" in lbl:
                    weather_kind = k_raw
                else:
                    weather_kind = "clear"
                if weather_kind == "cloudy":
                    lighting = "云层柔光"
                elif weather_kind == "snow":
                    lighting = "雪天柔光"
            except Exception:
                pass
        else:
            try:
                w = store.get_effective_weather(getattr(store, "guard_config", {}) or {}, now=now_ts)
                temp_c = float(getattr(w, "temp_c", temp_c) or temp_c)
                weather_kind = str(getattr(w, "kind", getattr(w, "weather_kind", "clear")) or "clear")
                weather_label = str(getattr(w, "weather_label", "") or "")
                lighting = str(getattr(w, "lighting", lighting) or lighting)
            except Exception:
                pass

    w_lower = weather_kind.lower()
    is_dark = (hour_f < 6.5 or hour_f >= 18.8) or ("dark" in lighting) or ("夜" in lighting) or ("暗" in lighting)
    active_tags: set[str] = {"leisure"}
    if "rain" in w_lower or "雨" in weather_kind or "雨" in weather_label:
        active_tags.add("rain")
    if "snow" in w_lower or "雪" in weather_kind or "雪" in weather_label:
        active_tags.add("snow")
    if temp_c <= 10.0 or climate in {"chilly", "freezing"} or "cold" in w_lower:
        active_tags.add("cold")
    if temp_c >= 27.0 or climate == "muggy" or "heat" in w_lower or "sun_exposure" in w_lower:
        active_tags.add("heat")
        active_tags.add("sun_exposure")
    elif weather_kind in {"clear", "sunny"} or "晴" in weather_kind:
        if is_outdoor and 11.0 <= hour_f <= 15.5:
            active_tags.add("sun_exposure")
    if is_dark:
        active_tags.add("dark")
    if clutter_count >= 2:
        active_tags.add("clutter")

    try:
        with store._lock:
            lr = store._connect().execute("SELECT location_id FROM world_state WHERE id=1").fetchone()
            lid = str(lr[0]) if lr else ""
        extra_map = {
            "vil:farm": ["garden"], "vil:beach": ["fishing", "leisure"], "vil:pier": ["fishing"],
            "vil:woods": ["leisure"], "vil:park": ["leisure"],
        }
        for t in extra_map.get(lid, []):
            active_tags.add(t)
    except Exception:
        pass

    return {
        "layer": layer,
        "location_name": loc_name,
        "is_outdoor": is_outdoor,
        "weather_kind": weather_kind,
        "temp_c": round(temp_c, 1),
        "is_dark": is_dark,
        "active_tags": sorted(active_tags),
        "wetness": wetness,
        "clutter_count": clutter_count,
    }


def execute_utility_use_tx(
    conn: Any,
    store: Any,
    bridge: Any,
    row: Any,
    uprof: dict[str, Any],
    scene: dict[str, Any],
    *,
    note: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Execute one `use` inside an ALREADY-OPEN transaction on `conn`. Returns result dict (no commit here).

    Non-gastric guarantees: never adds stomach_load, gut_depot or plasma substance loads, never writes taste_trace.
    """
    from .item_catalog import SubstanceMetabolismEngine

    now_ts = float(now if now is not None else time.time())
    props = json.loads(row["physical_props_json"] or "{}") if row["physical_props_json"] else {}
    name = str(row["display_name"] or "实用物品")
    kind = str(uprof.get("kind") or "general_utility")
    ctype = str(uprof.get("consumable_type") or "durability")
    scene_tags = set(str(t) for t in (uprof.get("scene_tags") or []))
    active_tags = set(scene.get("active_tags") or [])
    is_outdoor = bool(scene.get("is_outdoor"))

    # 1. Compute remaining uses/durability before deciding
    st = bridge.stack_from_row(row)
    st_new = st
    unit_uses = max(1, int(uprof.get("uses_total") or 1))
    if ctype == "durability":
        max_d = int(st.get("ihh:max_damage") or unit_uses or 20)
        dmg = int(st.get("ihh:damage") or 0)
        uses_left = max(0, max_d - dmg)
    else:
        total_uses_prop = props.get("utility_uses_remaining")
        if total_uses_prop is not None:
            uses_left = max(0, int(total_uses_prop))
        else:
            serv_rem = max(1, int(props.get("servings_remaining", 1) or 1))
            uses_left = serv_rem * unit_uses

    if uses_left <= 0:
        return {
            "ok": False, "used_up": False, "no_state_change": True,
            "text": f"「{name}」已经用完啦（耐久或次数已经见底），不能再用了。",
        }

    next_use_ts = float(props.get("utility_next_use_ts", 0.0) or 0.0)
    if now_ts < next_use_ts:
        return {
            "ok": False, "used_up": False, "no_state_change": True,
            "text": f"「{name}」刚用过一小会儿，先等它缓一缓、散散热气再接着用吧。",
        }

    # 2. Scene fit
    if bool(uprof.get("outdoor_only")) and not is_outdoor:
        fit = False
    elif scene_tags and not (scene_tags & active_tags) and kind not in {"vacuum_flask", "reading"}:
        fit = False
    else:
        fit = True

    eff_cfg = (uprof.get("effects_on_fit") if fit else uprof.get("effects_on_miss")) or {}
    trace = str(eff_cfg.get("trace_text") or f"你用了用「{name}」，带来了一些顺手的变化。")

    # 3. Deduct durability or uses: durable items do NOT wear on off-scene miss; consumables always spend
    should_spend = True if ctype != "durability" else fit
    used_up = False
    uses_left_new = uses_left
    serv_new = max(1, int(props.get("servings_remaining", 1) or 1))
    prov_qty_remove = 0

    if should_spend:
        if ctype == "durability":
            max_d = int(st.get("ihh:max_damage") or unit_uses or 20)
            dmg_new = min(max_d, int(st.get("ihh:damage") or 0) + max(1, int(uprof.get("durability_cost", 1) or 1)))
            st_new = st.with_component("ihh:max_damage", max_d).with_component("ihh:damage", dmg_new)
            uses_left_new = max(0, max_d - dmg_new)
            if uses_left_new <= 0:
                used_up = True
        elif ctype == "count":
            unit_n = max(1, int(uprof.get("uses_total") or 1))
            uses_left_new = max(0, uses_left - 1)
            old_serv = max(0, int(props.get("servings_remaining", 1) or 1))
            serv_calc = int(math.ceil(uses_left_new / float(unit_n))) if uses_left_new > 0 else 0
            serv_new = max(0, min(old_serv, serv_calc))
            prov_qty_remove = max(0, old_serv - serv_new)
            if uses_left_new <= 0 or serv_new <= 0:
                used_up = True
        else:  # none: non-depleting
            uses_left_new = uses_left
    else:
        # Off-scene durable miss: still set small cooldown so repeated spam needs pacing
        pass

    # 4. Status card via native direct_apply engine (expires via existing expires_at pipeline; util_ prefix survives aura reconcile)
    card = (eff_cfg.get("status_card") if isinstance(eff_cfg, dict) else None) or None
    if fit and isinstance(card, dict) and card.get("cue_text"):
        prow = conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        cur_effs_raw = []
        try:
            cur_effs_raw = json.loads(prow[0] or "[]") if prow else []
        except Exception:
            cur_effs_raw = []
        suffix = str(card.get("effect_id_suffix") or kind or "general").strip().lower()
        spec = {
            "effect_id": f"util_{suffix}",
            "duration_sec": max(60.0, float(card.get("duration_sec") or 3600.0)),
            "name": str(card.get("name") or "使用小物的余感")[:24],
            "icon": str(card.get("icon") or "✨")[:4],
            "category": str(card.get("category") or "positive"),
            "cue_text": str(card.get("cue_text") or trace)[:80],
            "sources": [name],
        }
        new_effs = SubstanceMetabolismEngine.apply_direct_effects(cur_effs_raw, [spec], now=now_ts, item_name=name)
        conn.execute(
            "UPDATE state_physiology SET active_effects_json=?, updated_at=? WHERE id=1",
            (json.dumps([ef.to_dict(now=now_ts) for ef in new_effs], ensure_ascii=False), now_ts),
        )

    # 5. Non-gastric body trace: touch_trace only (never taste_trace!)
    conn.execute(
        "UPDATE state_physiology SET touch_trace=?, touch_expires_at=?, updated_at=? WHERE id=1",
        (trace[:120], now_ts + 900.0, now_ts),
    )

    # 6. Home wetness reduction (rain umbrella drys off outdoor moisture trace on clothes)
    wd = float(eff_cfg.get("wetness_delta") or 0.0) if fit and isinstance(eff_cfg, dict) else 0.0
    if wd != 0.0:
        try:
            home = store.get_home_state()
            nw = max(0.0, min(100.0, float(getattr(home, "wetness", 0.0) or 0.0) + wd))
            home.wetness = nw
            conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('home_state_json', ?)", (home.to_json(),))
        except Exception:
            pass

    # 7. Update item row props & stack/provenance
    props["utility_uses_remaining"] = uses_left_new
    props["utility_next_use_ts"] = now_ts + float(uprof.get("cooldown_sec") or 0.0)
    props["last_used_at"] = now_ts
    props["last_use_scene"] = str(scene.get("location_name") or scene.get("layer") or "")

    if ctype == "count" and not used_up:
        props["servings_remaining"] = serv_new
        st_new = st_new.with_count(max(1, serv_new))

    st_json = json.dumps(st_new.to_dict(), ensure_ascii=False)
    st_hash = st_new.stack_hash()
    new_status = "consumed" if used_up else row["status"]
    new_loc = str(row["location"] or "desk")
    conn.execute(
        "UPDATE items_state SET physical_props_json=?, stack_json=?, stack_hash=?, status=?, updated_at=? WHERE item_id=?",
        (json.dumps(props, ensure_ascii=False), st_json, st_hash, new_status, now_ts, str(row["item_id"])),
    )
    if prov_qty_remove > 0:
        bridge.settle_provenance_quantity_conn(conn, str(row["item_id"]), prov_qty_remove, now_ts)
    if used_up:
        conn.execute(
            "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='used_up' WHERE event_id=?",
            (now_ts, str(row["event_id"])),
        )

    left_desc = ""
    if used_up:
        left_desc = "用完这一次，这件东西也就寿终正寝啦。"
    elif ctype == "durability":
        max_d = int(st_new.get("ihh:max_damage") or unit_uses or 20)
        ratio = uses_left_new / max(1, max_d)
        left_desc = "（还很耐用，能接着用很久。）" if ratio > 0.66 else ("（用了些时日，但还挺顺手。）" if ratio > 0.3 else "（边角有些磨损了，快到大修或换新的时侯了。）")
    elif ctype == "count":
        left_desc = f"（余量还够用 {max(1, uses_left_new)} 次。）" if uses_left_new > 1 else "（这是最后一次的量啦。）"

    return {
        "ok": True,
        "used_up": used_up,
        "fit": fit,
        "uses_left": uses_left_new,
        "event_id": str(row["event_id"]),
        "item_name": name,
        "text": f"{trace}{left_desc}",
    }

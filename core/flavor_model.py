"""风味 / 面点 / 酿酒 / 调酒纯计算模型（纯 Python，零网络、零 LLM、零外部依赖）。

风味/面点/酿酒模型灵感与部分静态数值参考自 agy-kitchen / agy-wheat / agy-dionysus
（原作者：洛烟晚和他的猫猫 Gemini），已重写为 Python 原生组件化实现。

公开契约（供 core/item_recipes.py 与数据包生成器调用，返回键名保持稳定）：
- 常量：`SIX_FLAVORS`、`COOK_METHODS`（15 技法）、`HEAT_LEVELS`、`SEASONINGS`（含全部 33 种核心参考调料）、
  `INGREDIENT_LOOKUP`（参考食材补全表）、`CLASSIC_COCKTAILS` 等目录常量。
- `weber_fechner_six(raw)`：Michaelis-Menten / Weber-Fechner 饱和非线性压缩到 0..100。
- `score_dish(...)`：中餐六维风味 + 鲜味协同 + 糖盐酸甜平衡 + 清水稀释 + 去腥 + 美拉德/焦糊/火候曲线。
- `brew_drink_profile(...)`：发酵截停残糖/ABV、酵母衰减、桶陈材质与年份陈酿柔化、微醺酒精 mL 校准。
- `mix_cocktail(...)` / `preset_cocktail_by_name(name)`：基酒+辅料+技法的稀释度数、泡沫、气泡与药理折算。
- `evaluate_baked_item(...)`：面粉×面团×酵母×醒发×馅料×造型×熟成工艺的六维口感与药理情绪。
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import Any


def _load_source_data():
    """Load embedded static source tables without depending on caller sys.path layout."""
    try:
        from ..tools import food_pack_source_data as m  # type: ignore
        return m
    except Exception:
        pass
    try:
        from tools import food_pack_source_data as m  # type: ignore
        return m
    except Exception:
        pass
    p = Path(__file__).resolve().parent.parent / "tools" / "food_pack_source_data.py"
    spec = importlib.util.spec_from_file_location("_ihh_food_pack_source_data", str(p))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load embedded food pack source data from {p}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_SD = _load_source_data()

SIX_FLAVORS: tuple[str, ...] = ("sour", "sweet", "bitter", "spicy", "salty", "umami")
FLAVOR_LABELS: dict[str, str] = {
    "sour": "酸", "sweet": "甜", "bitter": "苦", "spicy": "辣", "salty": "咸", "umami": "鲜",
}
SIX_TEXTURES: tuple[str, ...] = ("chew", "fluff", "juicy", "umami", "wheat_aroma", "crisp")
TEXTURE_LABELS: dict[str, str] = {
    "chew": "筋道", "fluff": "蓬松", "juicy": "爆汁", "umami": "鲜香", "wheat_aroma": "麦香", "crisp": "酥脆",
}

_HALF_SAT = {"sour": 46.0, "sweet": 48.0, "bitter": 44.0, "spicy": 42.0, "salty": 44.0, "umami": 58.0}

# ---------------------------------------------------------------------------
# Catalog constants (public)
# ---------------------------------------------------------------------------

COOK_METHODS: dict[str, dict[str, Any]] = {}
for _mid, _m in _SD.REF_METHODS.items():
    COOK_METHODS[_mid] = {
        "id": _mid,
        "name": _m["name"],
        "verb": _m.get("verb") or _m["name"],
        "ideal_sec": float(_m.get("idealSec") or 120),
        "base_temp_c": float(_m.get("baseTemp") or 75),
        "heat_intensity": float(_m.get("heatIntensity") or 1.0),
        "maillard": float(_m.get("maillard") or 0.0),
        "moisture_delta": float(_m.get("moistureDelta") or 0),
        "aroma_boost": float(_m.get("aromaBoost") or 0),
        "umami_mult": float(_m.get("umamiMult") or 1.0),
        "texture": _m.get("texture") or "口感适中",
        "de_fishy_bonus": float(_m.get("deFishyBonus") or 0),
        "allow_raw": bool(_m.get("allowRaw", False)),
    }

HEAT_LEVELS: dict[str, dict[str, Any]] = {}
for _hid, _h in _SD.REF_HEAT_LEVELS.items():
    HEAT_LEVELS[_hid] = {
        "id": _hid,
        "label": _h["label"],
        "mult": float(_h.get("mult") or 1.0),
        "temp_delta": float(_h.get("tempDelta") or 0),
    }

# Include all reference seasonings (40 entries: the 33 core seasonings plus 7 aromatic fresh add-ins).
SEASONINGS: dict[str, dict[str, Any]] = {}
for _sid, _s in _SD.REF_SEASONINGS.items():
    _gram_per_spoon = _s.get("gramPerSpoon") or (5 if _s.get("standardGram", 5) <= 4 else 15)
    SEASONINGS[_sid] = {
        "id": _sid,
        "name": _s["name"],
        "unit": _s.get("unit") or "g",
        "standardGram": float(_s.get("standardGram") or 5),
        "standard_gram": float(_s.get("standardGram") or 5),
        "gramPerSpoon": float(_gram_per_spoon),
        "maxSafeRatio": float(_s.get("maxSafeRatio") or 2.0),
        "flavor": {k: float((_s.get("flavor") or {}).get(k, 0) or 0) for k in SIX_FLAVORS},
        "aroma": float(_s.get("aroma") or 0),
        "fat": float(_s.get("fat") or 0),
        "sodium": float(_s.get("sodium") or 0),
        "deFishy": float(_s.get("deFishy") or 0),
        "sauceTitle": _s.get("sauceTitle") or "",
        "tags": list(_s.get("tags") or []),
    }

AMOUNT_LEVELS: dict[str, float] = {
    "trace": 0.45, "very_light": 0.5, "light": 0.75, "normal": 1.0, "standard": 1.0,
    "generous": 1.55, "heavy": 2.35, "extreme": 3.2, "extra": 2.0,
}

INGREDIENT_LOOKUP: dict[str, dict[str, Any]] = {}
for _iid, _ing in _SD.REF_INGREDIENTS.items():
    INGREDIENT_LOOKUP[_iid] = {
        "name": _ing["name"],
        "flavor": {k: float((_ing.get("flavor") or {}).get(k, 0) or 0) for k in SIX_FLAVORS},
        "tags": list(_ing.get("tags") or []),
        "fat": float(_ing.get("fat") or 0),
        "moisture": float(_ing.get("moisture") or 0),
        "fishiness": float(_ing.get("fishiness") or 0),
        "texture": _ing.get("texture") or "口感适中",
        "category": _ing.get("category") or "vegetable",
        "cookFactor": float(_ing.get("cookFactor") or 1.0),
        "rarity": _ing.get("rarity") or "common",
    }

FLOURS: dict[str, dict[str, Any]] = _SD.REF_FLOURS
DOUGH_TYPES: dict[str, dict[str, Any]] = _SD.REF_DOUGH_TYPES
DOUGH_COLORS: dict[str, dict[str, Any]] = _SD.REF_DOUGH_COLORS
BAKERY_YEASTS: dict[str, dict[str, Any]] = {**_SD.REF_BASE_YEASTS, **_SD.REF_CELLAR_YEASTS}
FILLINGS: dict[str, dict[str, Any]] = _SD.REF_FILLINGS
SHAPES: dict[str, dict[str, Any]] = _SD.REF_SHAPES
BAKERY_COOK_METHODS: dict[str, dict[str, Any]] = _SD.REF_WHEAT_COOK_METHODS
DIPS: dict[str, dict[str, Any]] = _SD.REF_DIPS

BREW_STYLES: dict[str, dict[str, Any]] = _SD.REF_BREW_STYLES
BREW_MATERIALS: dict[str, dict[str, Any]] = _SD.REF_BREW_MATERIALS
BREW_YEASTS: dict[str, dict[str, Any]] = _SD.REF_BREW_YEASTS
VESSELS: dict[str, dict[str, Any]] = _SD.REF_VESSELS
HOPS: dict[str, dict[str, Any]] = _SD.REF_HOPS

BASE_SPIRITS: dict[str, dict[str, Any]] = _SD.REF_BASE_SPIRITS
MIXERS: dict[str, dict[str, Any]] = _SD.REF_MIXERS
COCKTAIL_TECHNIQUES: dict[str, dict[str, Any]] = _SD.REF_COCKTAIL_TECHNIQUES

_SYNERGIES: list[dict[str, Any]] = list(_SD.REF_SYNERGIES)
_KITCHEN_PRESET_RECIPES: list[dict[str, Any]] = list(_SD.REF_KITCHEN_RECIPES)
_WHEAT_PRESET_NAMES: list[dict[str, Any]] = list(_SD.REF_WHEAT_PRESETS)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or isinstance(v, bool):
            return float(default)
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _clamp100(x: float) -> float:
    return round(_clamp(x, 0.0, 100.0), 1)


def _norm_mood(approach: float, care: float, calm: float, comfort: float) -> dict[str, float]:
    return {
        "approach_delta": round(_clamp(approach, 0.0, 0.12), 4),
        "care_delta": round(_clamp(care, 0.0, 0.12), 4),
        "calm": round(_clamp(calm, 0.0, 0.5), 4),
        "comfort": round(_clamp(comfort, 0.0, 0.5), 4),
    }


def weber_fechner_six(raw: dict[str, float]) -> dict[str, float]:
    """Weber-Fechner / Michaelis-Menten saturation curve mapping raw intensity to [0, 100).

    Each flavor dimension is strictly monotonically non-decreasing in its positive raw input,
    concave with diminishing returns, and asymptotically bounded strictly below 100.
    """
    out: dict[str, float] = {}
    raw = raw or {}
    for k in SIX_FLAVORS:
        r = max(0.0, _f(raw.get(k, 0.0), 0.0))
        if r <= 0.0:
            out[k] = 0.0
        else:
            k_half = _HALF_SAT.get(k, 50.0)
            val = (100.0 * r) / (r + k_half)
            out[k] = min(99.999999, max(0.0, val))
    return out


def _seasoning_grams(s_def: dict[str, Any], entry: dict[str, Any]) -> float:
    g = _f(entry.get("grams"), -1.0)
    if g > 0:
        return g
    spoons = _f(entry.get("spoons"), -1.0)
    if spoons > 0:
        return spoons * float(s_def.get("gramPerSpoon") or 8.0)
    lvl = str(entry.get("level") or entry.get("amount") or "normal").strip().lower()
    ratio = AMOUNT_LEVELS.get(lvl, 1.0)
    return float(s_def["standardGram"]) * ratio


def _normalize_seasonings(seasonings: Any) -> list[dict[str, Any]]:
    """Merge repeated seasoning ids and resolve grams from grams / spoons / level."""
    merged: dict[str, float] = {}
    order: list[str] = []

    def _add(sid: str, grams: float) -> None:
        if sid not in SEASONINGS or grams <= 0:
            return
        if sid not in merged:
            merged[sid] = 0.0
            order.append(sid)
        merged[sid] += grams

    if isinstance(seasonings, dict):
        # Accept {"salt": 3, "sugar": "light"} mapping form too.
        for sid, val in seasonings.items():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                if sid in SEASONINGS and float(val) > 0:
                    _add(str(sid), float(val))
            elif isinstance(val, str):
                if sid in SEASONINGS:
                    _add(str(sid), _seasoning_grams(SEASONINGS[sid], {"level": val}))
            elif isinstance(val, dict) and sid in SEASONINGS:
                _add(str(sid), _seasoning_grams(SEASONINGS[sid], val))
        return [{"id": k, "grams": round(merged[k], 2)} for k in order]

    for item in seasonings or []:
        if isinstance(item, str):
            sid = item
            if sid in SEASONINGS:
                _add(sid, float(SEASONINGS[sid]["standardGram"]))
        elif isinstance(item, dict):
            sid = str(item.get("id") or "").strip()
            if sid in SEASONINGS:
                _add(sid, _seasoning_grams(SEASONINGS[sid], item))
    return [{"id": k, "grams": round(merged[k], 2)} for k in order]


def _normalize_ingredient(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        item = {"id": item}
    elif not isinstance(item, dict):
        item = {"id": str(item)}
    iid = str(item.get("id") or item.get("item_id") or "").strip()
    ref = INGREDIENT_LOOKUP.get(iid) or {}

    name = str(item.get("name") or ref.get("name") or iid or "神秘食材")
    raw_flavor = item.get("flavor")
    if not raw_flavor or not isinstance(raw_flavor, dict):
        # Auto-complete from embedded reference lookup table by id.
        flavor = dict(ref.get("flavor") or {k: 0.0 for k in SIX_FLAVORS})
    else:
        flavor = {k: _f(raw_flavor.get(k), 0.0) for k in SIX_FLAVORS}

    ref_tags = list(ref.get("tags") or [])
    tags = list(dict.fromkeys(ref_tags + [str(t) for t in (item.get("tags") or []) if str(t)]))

    return {
        "id": iid or name,
        "name": name,
        "flavor": flavor,
        "tags": tags,
        "category": str(item.get("category") or ref.get("category") or ""),
        "fat": _f(item.get("fat"), ref.get("fat", 30) if ref else 30),
        "moisture": _f(item.get("moisture"), ref.get("moisture", 50) if ref else 50),
        "fishiness": _f(item.get("fishiness"), ref.get("fishiness", 0) if ref else 0),
        "cook_factor": max(0.25, _f(item.get("cookFactor") or item.get("cook_factor"), ref.get("cookFactor", 1.0) if ref else 1.0)),
        "texture": str(item.get("texture") or ref.get("texture") or "口感适中"),
    }


def _has_tag_or_id(ings: list[dict[str, Any]], key: str) -> bool:
    return any(ing["id"] == key or key in ing["tags"] for ing in ings)


def _thermal_from_temp(temp_c: float) -> str:
    if temp_c >= 65.0:
        return "hot"
    if temp_c >= 40.0:
        return "warm"
    if temp_c <= 20.0:
        return "cold"
    return "none"


def _preset_dish_match(ids: list[str], method_id: str) -> dict[str, Any] | None:
    id_set = set(ids)
    candidates = sorted(_KITCHEN_PRESET_RECIPES, key=lambda r: len(r.get("requires") or []), reverse=True)
    for r in candidates:
        methods = r.get("methods") or []
        req = r.get("requires") or []
        if (not methods or method_id in methods) and req and all(x in id_set for x in req):
            return r
    return None


# ---------------------------------------------------------------------------
# 1. Dish scoring
# ---------------------------------------------------------------------------


def score_dish(
    ingredient_profiles: list[dict],
    *,
    method: str = "stir_fry",
    seasonings: list[dict] | None = None,
    heat: str = "medium",
    duration_sec: float | None = None,
    custom_name: str = "",
) -> dict:
    m_id = method if method in COOK_METHODS else "stir_fry"
    m = COOK_METHODS[m_id]
    h_id = heat if heat in HEAT_LEVELS else "medium"
    h = HEAT_LEVELS[h_id]
    is_fallback = not ingredient_profiles
    if is_fallback:
        # Gentle plain rice congee / clear broth fallback — never crashes on empty input.
        ingredient_profiles = [{
            "id": "plain_rice_congee", "name": "温润白米粥",
            "flavor": {"sour": 0, "sweet": 5, "bitter": 0, "spicy": 0, "salty": 3, "umami": 10},
            "tags": ["grain"], "category": "staple", "fat": 2, "moisture": 86,
            "fishiness": 0, "texture": "绵滑软糯", "cookFactor": 1.0,
        }]
        if m_id in ("stir_fry", "dry_pot", "deep_fry", "roast"):
            m_id = "soup"
            m = COOK_METHODS[m_id]

    ings = [_normalize_ingredient(x) for x in ingredient_profiles]
    avg_cf = sum(i["cook_factor"] for i in ings) / max(1, len(ings))
    dur = _f(duration_sec, 0.0)
    if dur <= 0:
        # Default cooking time lands in the tender window for the given ingredient's heat tolerance.
        dur = max(20.0, m["ideal_sec"] * (avg_cf ** 0.72))
    norm_sea = _normalize_seasonings(seasonings)
    sea_details: list[dict[str, Any]] = []

    main_ings = [i for i in ings if i["category"] != "aromatic"]
    core_list = main_ings or ings
    n_ing = max(1, len(ings))

    raw_flavor = {k: 0.0 for k in SIX_FLAVORS}
    total_fat = 0.0
    total_moisture = 0.0
    fishiness_list: list[float] = []
    total_de_fishy = m["de_fishy_bonus"]
    total_aroma = m["aroma_boost"]
    sodium_load = 0.0

    core_weight_sum = sum(1.0 / (len(core_list) ** 0.35) for _ in core_list)
    for ing in ings:
        is_aromatic = ing["category"] == "aromatic"
        weight = 0.55 if is_aromatic else (1.0 / (len(core_list) ** 0.35))
        for k in SIX_FLAVORS:
            raw_flavor[k] += ing["flavor"][k] * weight
        total_fat += ing["fat"] * weight * 0.55
        total_moisture += ing["moisture"] * weight
        if ing["fishiness"] > 0:
            fishiness_list.append(ing["fishiness"] * (0.6 if m["allow_raw"] and "sashimi_ok" in ing["tags"] else 1.0))
        if "de_fishy" in ing["tags"] or ing["id"] in ("ginger", "scallion"):
            total_de_fishy += 16.0
        if is_aromatic:
            total_aroma += 14.0
        if "salty_base" in ing["tags"]:
            sodium_load += 18.0

    water_grams = 0.0
    for entry in norm_sea:
        s_def = SEASONINGS[entry["id"]]
        if s_def["id"] == "water":
            water_grams += entry["grams"]
    water_dilute = 1.0 / (1.0 + water_grams / 220.0) if water_grams > 0 else 1.0

    portion_scale = 0.84 + min(len(core_list), 5) * 0.18
    sugar_grams = 0.0
    salt_equiv_grams = 0.0
    has_salt_seasoning = False
    has_sugar_seasoning = False
    overdose_count = 0
    starch_ratio = 0.0

    for entry in norm_sea:
        s_def = SEASONINGS[entry["id"]]
        grams = entry["grams"]
        dose_ratio = grams / max(0.1, float(s_def["standardGram"]))
        eff_ratio = dose_ratio / portion_scale
        eff_factor = (eff_ratio ** 0.85) if eff_ratio <= 1.0 else (1.0 + (eff_ratio - 1.0) * 0.9)

        for k in SIX_FLAVORS:
            contrib = float(s_def["flavor"].get(k, 0.0)) * eff_factor
            if k == "salty":
                contrib *= water_dilute
            elif water_dilute < 1.0:
                contrib *= (0.45 + 0.55 * water_dilute)
            raw_flavor[k] += contrib

        total_aroma += s_def["aroma"] * min(dose_ratio, 1.8)
        total_fat += s_def["fat"] * min(dose_ratio, 2.0) * 0.45
        total_de_fishy += s_def["deFishy"] * min(dose_ratio, 1.6)
        sodium_load += (s_def["sodium"] * eff_ratio) * water_dilute

        if s_def["sodium"] >= 16:
            has_salt_seasoning = True
            salt_equiv_grams += ((grams * s_def["sodium"]) / 38.0) * water_dilute
        if "sweet_core" in s_def["tags"]:
            has_sugar_seasoning = True
            sugar_grams += grams
        if "thickener" in s_def["tags"]:
            starch_ratio = max(starch_ratio, dose_ratio)
        if eff_ratio * water_dilute > s_def["maxSafeRatio"]:
            overdose_count += 1
        sea_details.append({"id": s_def["id"], "name": s_def["name"], "tags": s_def["tags"], "dose_ratio": dose_ratio})

    def _sea_has(key: str) -> bool:
        return any(sd["id"] == key or key in sd["tags"] for sd in sea_details)

    aromatics = {
        "garlic": _has_tag_or_id(ings, "garlic") or _sea_has("garlic"),
        "scallion": _has_tag_or_id(ings, "scallion") or _sea_has("scallion"),
        "ginger": _has_tag_or_id(ings, "ginger") or _sea_has("ginger"),
        "cilantro": _has_tag_or_id(ings, "cilantro") or _sea_has("cilantro"),
        "peppercorn": _has_tag_or_id(ings, "peppercorn") or _sea_has("peppercorn"),
        "catnip": _has_tag_or_id(ings, "catnip"),
        "osmanthus": _has_tag_or_id(ings, "osmanthus") or _sea_has("osmanthus_honey"),
        "aged_peel": _has_tag_or_id(ings, "aged_peel"),
        "tonic_herb": _has_tag_or_id(ings, "tonic_herb"),
        "herb": _has_tag_or_id(ings, "herb") or _has_tag_or_id(ings, "tonic_herb"),
        "spice_braise": _has_tag_or_id(ings, "spice_braise") or _sea_has("spice_braise"),
    }

    # Doneness, thermal curve, Maillard reaction and burn penalties
    avg_cook_factor = sum(i["cook_factor"] for i in core_list) / max(1, len(core_list))
    has_egg = _has_tag_or_id(ings, "egg")
    temp_c = m["base_temp_c"] + h["temp_delta"]
    notes: list[str] = []

    # Maillard browning intensity curve (peaks in golden window, drops if carbonized)
    time_ratio = dur / max(1.0, m["ideal_sec"])
    maillard_intensity = m["maillard"] * h["mult"] * _clamp(time_ratio, 0.0, 2.0)
    if maillard_intensity > 0.25 and not m["allow_raw"]:
        browning_bonus = min(22.0, maillard_intensity * 13.0)
        total_aroma += browning_bonus

    if m["allow_raw"]:
        unsafe_raw = any(
            i["category"] in ("meat", "egg_dairy", "seafood")
            and not (set(i["tags"]) & {"sashimi_ok", "crispy", "dairy", "soy", "raw_ok"})
            and i["id"] not in ("salted_egg", "ham")
            for i in core_list
        )
        if unsafe_raw:
            doneness = "raw_unsafe"
            tenderness = 30.0
            notes.append("生肉未经安全熟成处理直接凉拌，带明显生腥气")
        else:
            doneness = "raw_fresh"
            tenderness = 92.0
            notes.append("低温锁鲜，入口冰凉爽滑，食材本味清透")
        temp_c = 15.0
    else:
        heat_load = (dur / max(1.0, m["ideal_sec"])) * h["mult"] / (avg_cook_factor ** 0.72)
        # Easy-to-overcook ingredients (egg / tender greens / fish) tighten faster past golden window.
        has_delicate = any(i["id"] in ("egg", "shrimp", "tofu_soft") or "tender_quick" in i["tags"] for i in core_list)
        if heat_load < 0.52:
            doneness = "undercooked"
            tenderness = 45.0
            temp_c -= 14.0
            raw_flavor["umami"] *= 0.72
            notes.append("火候与时间不足，内里略显夹生、香气未舒展")
        elif heat_load > 2.05:
            doneness = "burnt"
            tenderness = 18.0
            temp_c += 13.0
            raw_flavor["bitter"] += 72.0
            raw_flavor["umami"] *= 0.38
            total_aroma = max(8.0, total_aroma - 22.0)
            notes.append("严重过火碳化，焦糊苦味盖过了食材本味")
        elif heat_load > 1.58:
            doneness = "charred"
            tenderness = 44.0
            temp_c += 7.0
            raw_flavor["bitter"] += 28.0
            raw_flavor["umami"] *= 0.76
            notes.append("火侯偏老边缘焦黑发苦，幸存的油脂香仍有一缕")
        elif heat_load > 1.24:
            doneness = "slightly_over"
            tenderness = 64.0 if has_delicate else 68.0
            temp_c += 3.0
            notes.append("加热稍久，口感比巅峰时刻略紧实了一点")
        else:
            doneness = "tender_perfect"
            tenderness = _clamp(92.0 - abs(heat_load - 0.96) * 24.0, 76.0, 98.0)
            if m["maillard"] >= 0.65 and h_id != "low":
                raw_flavor["umami"] *= (1.0 + 0.08 * m["maillard"])
                notes.append("美拉德反应恰到好处，表层金黄焦香与内芯汁水同时迸发")
            elif m["maillard"] < 0.3:
                notes.append("温和热力慢慢引出食材原鲜，口感柔嫩")

    # Umami synergy: glutamate (tomato/mushroom/soy) x inosinate (meat/fish)
    has_glutamate = _has_tag_or_id(ings, "glutamate") or _sea_has("glutamate")
    has_inosinate = _has_tag_or_id(ings, "glutamate_partner") or any(i["category"] in ("meat", "seafood") for i in core_list)
    if has_glutamate and has_inosinate:
        raw_flavor["umami"] *= 1.26
        notes.append("谷氨酸与肌苷酸叠加触发鲜味协同倍增，鲜得人眉毛一颤")

    raw_flavor["umami"] *= m["umami_mult"]
    if m_id == "deep_fry":
        total_fat += 18.0
    if total_fat >= 30.0 and total_aroma >= 20.0:
        total_aroma += min(16.0, total_fat * 0.2)

    # De-fishy chemistry
    fishiness_list.sort(reverse=True)
    total_fishiness = (fishiness_list[0] + sum(v * 0.25 for v in fishiness_list[1:])) if fishiness_list else 0.0
    residual_fishy = max(0.0, total_fishiness - total_de_fishy)
    if residual_fishy >= 14.0:
        raw_flavor["umami"] *= 0.88
        notes.append("腥味没有完全压住，舌尖留有一丝水腥气（下次加姜或料酒）")
    elif total_fishiness >= 18.0 and total_de_fishy >= total_fishiness:
        notes.append("去腥干净利落，只留清甜本鲜")

    # Nonlinear perception to six flavors
    six = {k: round(v, 2) for k, v in weber_fechner_six(raw_flavor).items()}

    # Starch thickening / coating physics
    starch_bonus = 0.0
    has_water = any(sd["id"] == "water" for sd in sea_details)
    if starch_ratio > 0:
        if m_id in ("deep_fry", "pan_fry"):
            tenderness += 5.0
            starch_bonus += 4.0
            notes.append("薄浆挂糊锁住肉汁，外壳酥香内里滑嫩")
        elif not m["allow_raw"]:
            if starch_ratio > 2.2 and not has_water:
                starch_bonus -= 6.0
                notes.append("芡粉下多了又没化开，汤汁稍有些糊嘴")
            else:
                tenderness += 5.0
                starch_bonus += 5.0
                notes.append("水淀粉薄芡收得亮泽挂壁，酱汁紧紧裹住食材")

    # Style, balance, sweet-soup and tonic-soup detection
    oversalted = sodium_load > 78.0 or six["salty"] >= 76.0
    all_dessert_like = all(
        i["category"] == "fruit" or "dairy" in i["tags"] or "dessert_ok" in i["tags"] for i in core_list
    )
    is_sweet_soup = (
        not has_salt_seasoning and sodium_load < 22.0
        and (six["sweet"] >= 38.0 or _has_tag_or_id(ings, "sweet_soup"))
        and (_has_tag_or_id(ings, "sweet_soup") or all_dessert_like)
    )
    is_tonic_soup = (
        not is_sweet_soup and aromatics["tonic_herb"]
        and m_id in ("double_boil", "soup", "stew", "braise")
    )
    is_fruit_or_dessert = is_sweet_soup or all_dessert_like
    bland = (
        not is_fallback
        and not is_fruit_or_dessert and not is_tonic_soup and not has_salt_seasoning
        and sodium_load < 14.0 and six["spicy"] < 24.0 and sugar_grams < 8.0
    )

    balance_bonus = 0.0
    sweet_sour_style = ""
    has_acid_core = six["sour"] >= 18.0 or _has_tag_or_id(ings, "tomato") or _has_tag_or_id(ings, "acidic")
    if is_sweet_soup:
        balance_bonus += 8.0
        notes.append("清甜温润不齁嗓，糖水下肚整个人都被安抚了")
    elif is_tonic_soup:
        balance_bonus += 7.0
        notes.append("草本药膳与汤底文火交融，微苦回甘温润滋补")

    if has_acid_core and not bland:
        if sugar_grams >= 7.0 and salt_equiv_grams <= 3.5 and six["sweet"] >= six["salty"] + 3:
            sweet_sour_style = "shanghai_sweet" if _has_tag_or_id(ings, "tomato") else "glazed_sweet_tangy"
            balance_bonus += 7.0
            notes.append("糖酸比例明快讨喜，酸得开胃、甜得柔和")
        elif has_salt_seasoning and not oversalted and (
            six["salty"] >= six["sweet"] or (salt_equiv_grams >= 1.8 and sugar_grams <= 4.0)
        ):
            sweet_sour_style = "savory_home"
            balance_bonus += 6.0
            notes.append("咸鲜打底、酸甜点晴，是非常下饭的家常味")
        elif six["sweet"] >= 24.0 and six["sour"] >= 20.0 and (has_sugar_seasoning or _has_tag_or_id(ings, "sweet_fruit")):
            ratio_diff = abs(six["sweet"] - six["sour"] * 1.1) / (six["sweet"] + six["sour"] + 10.0)
            if ratio_diff < 0.3:
                sweet_sour_style = "balanced_sweet_sour"
                balance_bonus += 8.0
                notes.append("糖盐酸甜彼此平衡，既解腻又生津")

    # Pairing synergies & clashes
    syn_bonus = 0.0
    syn_notes: list[str] = []
    for syn in _SYNERGIES:
        if _has_tag_or_id(ings, str(syn.get("a"))) and _has_tag_or_id(ings, str(syn.get("b"))):
            syn_bonus += _f(syn.get("bonus"), 0.0)
            if syn.get("note"):
                syn_notes.append(str(syn["note"]))
    if is_fallback:
        notes.append("未指定食材，自动以温润白粥清汤温和兜底")

    has_heavy_chinese = _sea_has("heavy_chinese")
    clash_penalty = 0.0
    if _has_tag_or_id(ings, "sweet_fruit") and has_heavy_chinese:
        clash_penalty += 18.0
        notes.append("甜水果撞上重口豆瓣咸辣，风味有些打架")
    if _has_tag_or_id(ings, "mystery"):
        clash_penalty += 28.0
        notes.append("不明紫蘑菇泛起诡异的苦涩尾调，让人心里发毛")
    if six["sweet"] >= 55 and six["salty"] >= 55 and six["spicy"] >= 50 and six["sour"] >= 40:
        clash_penalty += 22.0
        notes.append("酸甜咸辣同时过载，味蕾被轰得有点茫然")

    # Objective culinary score (0..100)
    score = 54.0
    score += (six["umami"] - 28.0) * 0.30
    score += min(12.0, total_aroma * 0.17)
    score += min(12.0, syn_bonus)
    score += balance_bonus + starch_bonus
    score += (tenderness - 70.0) * 0.24
    if doneness in ("tender_perfect", "raw_fresh"):
        score += 5.0
    elif doneness == "undercooked":
        score -= 20.0
    elif doneness == "charred":
        score -= 18.0
    elif doneness == "burnt":
        score -= 48.0
    elif doneness == "raw_unsafe":
        score -= 52.0
    if oversalted:
        score -= _clamp((sodium_load - 72.0) * 0.65, 14.0, 34.0)
    if bland:
        score -= 18.0
    if residual_fishy >= 14.0:
        score -= _clamp(residual_fishy * 0.75, 8.0, 24.0)
    score -= overdose_count * 6.0
    score -= clash_penalty
    score = round(_clamp(score, 0.0, 100.0), 1)

    is_dark = doneness in ("burnt", "raw_unsafe") or score < 35.0 or clash_penalty >= 26.0 or _has_tag_or_id(ings, "mystery")

    # Subtitle (e.g. "鲜甜平衡·镬气焦香")
    aroma_prefix = []
    if aromatics["garlic"]:
        aroma_prefix.append("蒜香")
    if aromatics["scallion"]:
        aroma_prefix.append("葱香")
    if aromatics["ginger"] and not aromatics["garlic"]:
        aroma_prefix.append("姜香")
    if aromatics["osmanthus"]:
        aroma_prefix.append("桂花")
    if aromatics["aged_peel"]:
        aroma_prefix.append("陈皮")
    if aromatics["peppercorn"]:
        aroma_prefix.append("椒麻")
    if aromatics["catnip"]:
        aroma_prefix.append("猫薄荷")

    if is_dark:
        style_note = "焦糊苦重翻车" if doneness == "burnt" else "暗黑料理警告"
    elif oversalted:
        style_note = "咸鲜偏重齁咸"
    elif bland:
        style_note = "清寡本味淡口"
    elif is_sweet_soup:
        style_note = "温润甘甜糖水"
    elif is_tonic_soup:
        style_note = "药香回甘温补" if six["bitter"] >= 18 else "清甜药膳滋补"
    elif aromatics["spice_braise"]:
        style_note = "醇厚五香卤香"
    elif six["spicy"] >= 58:
        style_note = "重辣鲜香过瘾"
    elif sweet_sour_style in ("shanghai_sweet", "glazed_sweet_tangy", "balanced_sweet_sour"):
        style_note = "酸甜平衡开胃" if sweet_sour_style != "shanghai_sweet" else "沪式酸甜平衡"
    elif sweet_sour_style == "savory_home":
        style_note = "咸鲜下饭家常"
    elif six["sweet"] >= 42 and six["salty"] >= 25:
        style_note = "咸甜交融浓香"
    elif six["umami"] >= 65:
        style_note = "极鲜醇厚回甘"
    elif six["sweet"] >= 45:
        style_note = "清甜鲜润"
    else:
        style_note = "清鲜自然"

    texture_tail = ""
    if doneness == "tender_perfect":
        if m_id in ("stir_fry", "light_fry") and m["maillard"] >= 0.7:
            texture_tail = "镬气焦香" if six["sweet"] >= 30 or six["umami"] >= 55 else "镬气滑嫩"
        elif m_id == "stir_fry":
            texture_tail = "镬气十足"
        elif m_id in ("soup", "double_boil", "stew"):
            texture_tail = "汤润肉烂"
        elif m_id in ("braise", "master_braise"):
            texture_tail = "酥烂入味"
        elif m_id in ("pan_fry", "deep_fry", "roast"):
            texture_tail = "外酥里嫩"
        elif m["allow_raw"]:
            texture_tail = "冰凉爽脆"
        else:
            texture_tail = "鲜嫩多汁"
    elif doneness == "burnt":
        texture_tail = "焦黑干硬"
    elif doneness in ("charred", "slightly_over"):
        texture_tail = "口感偏老"
    elif doneness == "undercooked":
        texture_tail = "略夹生"

    prefix_str = "".join(aroma_prefix[:2])
    part1 = (prefix_str + style_note) if prefix_str else style_note
    part2 = texture_tail
    subtitle = f"{part1}·{part2}" if part1 and part2 else (part1 or part2 or "清鲜适口")

    # Dominant flavor & texture summary
    dom = sorted(SIX_FLAVORS, key=lambda k: six[k], reverse=True)
    dom_strong = [f"{FLAVOR_LABELS[k]}味突出({six[k]:.0f})" for k in dom if six[k] >= 25][:3]
    dom_text = "、".join(dom_strong) if dom_strong else "六味清淡均衡"

    moisture_pct = _clamp(total_moisture / n_ing + m["moisture_delta"], 5.0, 100.0)
    texture = m["texture"]
    if doneness == "burnt":
        texture = "焦黑炭化干硬"
    elif doneness == "charred":
        texture = texture + "（边缘微焦）"
    elif starch_ratio > 0 and starch_bonus > 0:
        texture = texture + "、芡汁亮泽"
    elif moisture_pct >= 65 and m_id in ("soup", "stew", "double_boil"):
        texture = texture + "、汤汁丰润"

    temp_c = round(_clamp(temp_c, 4.0, 98.0), 1)
    thermal = _thermal_from_temp(temp_c)

    # Aftertaste description
    if is_tonic_soup:
        aftertaste = "尾韵带着淡淡草本甘香与暖意，回味绵长不口干"
    elif is_sweet_soup:
        aftertaste = "余味甘甜清润，花香与果香在口腔里缓缓散开"
    elif six["spicy"] >= 45:
        aftertaste = "余味麻辣鲜香久久不散，舌尖微跳只想再扒一口饭"
    elif six["umami"] >= 55:
        aftertaste = "鲜味在舌根层层回涌，鲜而不腻、唇齿留香"
    elif six["sour"] >= 35:
        aftertaste = "酸香余韵清爽生津，把味蕾洗得干干净净"
    else:
        aftertaste = "余味干净清淡，暖胃又安心"

    temp_phrase = {
        "hot": f"入口温度约 {temp_c:.0f}°C，热气腾腾略带烫口需吹一吹",
        "warm": f"温度约 {temp_c:.0f}°C，温热适口不烫舌",
        "cold": f"温度约 {temp_c:.0f}°C，冰凉爽口沁人心脾",
        "none": f"温度约 {temp_c:.0f}°C，常温温润",
    }[thermal]
    sensory_prompt = (
        f"【品尝感官提示 · {custom_name or '手工料理'}（{m['name']}·{h['label']}）】"
        f"端上桌便能闻到{('、'.join([n for n, c in [('蒜香', aromatics['garlic']), ('葱油香', aromatics['scallion']), ('姜辣暖香', aromatics['ginger']), ('桂花甜香', aromatics['osmanthus']), ('陈皮柑橘幽香', aromatics['aged_peel']), ('椒麻辛香', aromatics['peppercorn']), ('猫薄荷清冽草木香', aromatics['catnip']), ('美拉德焦香', maillard_intensity >= 0.4)] if c]) or '干净的食物原香')}。"
        f"{temp_phrase}；口感{texture}（嫩度{tenderness:.0f}，汁水度{moisture_pct:.0f}）。"
        f"主导味觉：{dom_text}；{subtitle}。"
        f"品尝细节：{'；'.join(notes[:4]) if notes else '风味协调平顺，咸淡恰到好处'}。"
        f"余味表现：{aftertaste}。综合料理分 {score:.1f}/100。"
    )

    # PK load calibration (consistent with core/item_catalog BAND_SPECS)
    satiety = _clamp(0.05 + len(core_list) * 0.042 + total_fat * 0.0009, 0.05, 0.4)
    sugar_pk = _clamp(sugar_grams * 1.2 + six["sweet"] * 0.22, 0.0, 90.0)
    spice_pk = _clamp(six["spicy"] / 20.0, 0.0, 4.5)
    hydration = _clamp((0.06 if m_id in ("soup", "double_boil", "stew", "congee") or is_sweet_soup or is_tonic_soup else 0.025) + total_moisture / 1000.0, 0.0, 0.3)
    if thermal == "hot":
        warm_base = 0.56 if m_id in ("soup", "double_boil", "stew", "braise") or is_tonic_soup or is_sweet_soup else 0.36
        warm_comfort = _clamp(warm_base + (0.12 if is_tonic_soup else 0.0), 0.0, 0.8)
    elif thermal == "warm":
        warm_comfort = _clamp(0.24 + (0.1 if is_tonic_soup else 0.0), 0.0, 0.8)
    else:
        warm_comfort = 0.0

    caffeine_pk = 0.0
    theanine_pk = 0.0
    if any("tea" in t for i in ings for t in i["tags"]) or any(i["id"] in ("matcha_powder", "tea_leaves") for i in ings):
        theanine_pk = 24.0
        caffeine_pk = 18.0

    pk: dict[str, Any] = {
        "satiety": round(satiety, 4),
        "sugar": round(sugar_pk, 2),
        "hydration": round(hydration, 4),
        "spice": round(spice_pk, 2),
        "warm_comfort": round(warm_comfort, 3),
        "thermal": thermal,
        "caffeine": round(caffeine_pk, 1),
        "theanine": round(theanine_pk, 1),
    }
    if thermal == "cold":
        pk["cold_shock"] = 0.35

    # Pet emotion
    if is_dark:
        pet_emotion = "disgusted"
    elif six["spicy"] >= 58.0:
        pet_emotion = "spicy_cry"
    elif temp_c >= 70.0:
        pet_emotion = "burn_tongue"
    elif score >= 84.0:
        pet_emotion = "ecstatic"
    elif score >= 66.0:
        pet_emotion = "happy"
    elif score < 48.0:
        pet_emotion = "sad_meh"
    else:
        pet_emotion = "neutral"

    warmth_norm = warm_comfort / 0.8
    catnip_bonus = 0.03 if aromatics["catnip"] else 0.0
    mood_effects = _norm_mood(
        approach=0.025 + max(0.0, score - 50.0) * 0.0016 + catnip_bonus,
        care=0.02 + warmth_norm * 0.06 + max(0.0, score - 60.0) * 0.001,
        calm=0.08 + warmth_norm * 0.24 + (0.08 if is_tonic_soup or is_sweet_soup else 0.0) - (0.08 if pet_emotion in ("spicy_cry", "disgusted") else 0.0),
        comfort=0.12 + warmth_norm * 0.26 + max(0.0, score - 55.0) * 0.004 + catnip_bonus,
    )

    return {
        "six_flavor": six,
        "score": score,
        "subtitle": subtitle,
        "sensory_prompt": sensory_prompt,
        "temperature_c": temp_c,
        "texture": texture,
        "method": m_id,
        "method_name": m["name"],
        "pet_emotion": pet_emotion,
        "pk": pk,
        "mood_effects": mood_effects,
    }


# ---------------------------------------------------------------------------
# 2. Fermented / brewed drinks
# ---------------------------------------------------------------------------


def _resolve_brew_material(m: Any) -> dict[str, Any]:
    if isinstance(m, str):
        ref = BREW_MATERIALS.get(m) or INGREDIENT_LOOKUP.get(m) or {}
        return {
            "name": str(ref.get("name") or m),
            "sugar_brix": _f(ref.get("sugarBrix") or ref.get("sugar_brix"), 18.0),
            "acid": _f(ref.get("acid"), 20.0),
            "bitter": _f(ref.get("bitter"), 8.0),
            "body": _f(ref.get("body"), 48.0),
            "aroma_note": str(ref.get("aromaNote") or ref.get("aroma_note") or ref.get("texture") or "清新果香"),
            "tags": list(ref.get("tags") or []),
        }
    m = m or {}
    mid = str(m.get("id") or "")
    ref = BREW_MATERIALS.get(mid) or {}
    note = m.get("aroma_note") if m.get("aroma_note") is not None else m.get("aromaNote")
    if note is None:
        note = ref.get("aromaNote") or "自然发酵果麦香"
    brix = m.get("sugar_brix") if m.get("sugar_brix") is not None else m.get("sugarBrix")
    if brix is None:
        brix = ref.get("sugarBrix", 18.0)
    return {
        "name": str(m.get("name") or ref.get("name") or mid or "发酵原料"),
        "sugar_brix": _f(brix, 18.0),
        "acid": _f(m.get("acid"), ref.get("acid", 22.0)),
        "bitter": _f(m.get("bitter"), ref.get("bitter", 8.0)),
        "body": _f(m.get("body"), ref.get("body", 50.0)),
        "aroma_note": str(note or "自然发酵果香"),
        "tags": list(m.get("tags") or ref.get("tags") or []),
    }


def _resolve_brew_yeast(yeast: str, style: str) -> dict[str, Any]:
    aliases = {"ale_yeast": "ale_us05", "wine": "wine_yeast", "lager": "lager_pils"}
    yid = aliases.get(yeast, yeast)
    if yid in BREW_YEASTS:
        return BREW_YEASTS[yid]
    defaults = {"fruit_wine": "wine_yeast", "craft_beer": "ale_us05", "chinese_brew": "huangjiu_qu", "spirits": "distiller_yeast"}
    return BREW_YEASTS[defaults.get(style, "wine_yeast")]


def brew_drink_profile(
    materials: list[dict],
    *,
    style: str = "fruit_wine",
    yeast: str = "wine_yeast",
    vessel: str = "steel_tank",
    duration_ratio: float = 1.0,
    aged_hours: float = 0.0,
    custom_name: str = "",
) -> dict:
    if style not in BREW_STYLES:
        style = "fruit_wine"
    style_def = BREW_STYLES[style]
    mats = [_resolve_brew_material(m) for m in (materials or [])]
    if not mats:
        mats = [_resolve_brew_material("cabernet" if style == "fruit_wine" else ("pale_malt_grain" if style == "craft_beer" else "glutinous_rice_brew"))]

    y = _resolve_brew_yeast(yeast, style)
    v = VESSELS.get(vessel) or VESSELS["steel_tank"]

    ratio = _clamp(_f(duration_ratio, 1.0), 0.2, 1.6)
    aged_h = max(0.0, _f(aged_hours, 0.0))
    # Aging softens sharpness and integrates esters over months/years of real-time-equivalent hours.
    age_factor = min(1.0, aged_h / 720.0) if aged_h > 0 else 0.0

    avg_brix = sum(m["sugar_brix"] for m in mats) / len(mats)
    avg_acid = sum(m["acid"] for m in mats) / len(mats)
    avg_bitter = sum(m["bitter"] for m in mats) / len(mats)
    avg_body = sum(m["body"] for m in mats) / len(mats)

    atten = float(y.get("attenuation") or 0.8)
    if style == "spirits":
        # Distillation concentrates ethanol into the 40..56% ABV spirit band.
        target_full_abv = _clamp(avg_brix * 1.85 + 10.0, 40.0, min(56.0, float(y.get("maxAbv") or 56.0)))
        ferment_progress = _clamp(ratio ** 0.35, 0.45, 1.0)
        abv = target_full_abv * ferment_progress
    else:
        # Full fermentation consumes sugar according to yeast attenuation; stopping early at
        # duration_ratio 0.60-0.75 leaves more residual sugar and lower ABV.
        style_full_cap = {"fruit_wine": 15.0, "craft_beer": 10.0, "chinese_brew": 19.0}.get(style, 15.0)
        base_potential = avg_brix * 0.60 * (atten / 0.85) * 1.16
        if style == "craft_beer":
            base_potential = _clamp(base_potential, 4.2, 9.8)
        elif style == "chinese_brew":
            base_potential = _clamp(base_potential, 12.0, 18.5)
        else:
            base_potential = _clamp(base_potential, 8.5, 14.8)
        target_full_abv = min(style_full_cap, float(y.get("maxAbv") or style_full_cap), base_potential)
        # Non-linear fermentation progress: 0.65 ratio -> ~0.53 fermented (much sweeter, lower ABV).
        ferment_progress = min(1.0, ratio ** 1.55)
        abv = max(0.6, target_full_abv * ferment_progress)

    consumed_fraction = min(1.0, min(1.0, ratio ** 1.55) * atten)
    residual_sweet_base = avg_brix * 3.0 * (1.0 - consumed_fraction * 0.88)
    qu_sweet_bonus = 22.0 if y["id"] == "sweet_qu" else (6.0 if y["id"] in ("neipa_london", "hefe_wb06") else 0.0)
    sweetness = _clamp(residual_sweet_base + qu_sweet_bonus - age_factor * 4.0, 2.0, 96.0)

    over_ferment_sour = max(0.0, ratio - 1.35) * 45.0
    acid = _clamp(avg_acid + over_ferment_sour + (18.0 if y["id"] == "wild_brett" else 0.0) - age_factor * 10.0, 3.0, 95.0)
    bitter = _clamp(avg_bitter + float(v.get("bitterDelta") or 0) - age_factor * 6.0, 1.0, 96.0)
    body = _clamp(
        avg_body + float(v.get("bodyDelta") or 0)
        + (14.0 if abv >= 35.0 else 0.0)
        + (8.0 if y["id"] in ("hefe_wb06", "neipa_london", "belgian_abbey") else (-6.0 if y["id"] in ("lager_pils", "saison_farm") else 0.0))
        + age_factor * 6.0,
        12.0, 98.0,
    )

    abv = round(_clamp(abv, 0.0, 60.0), 1)
    sweetness = round(sweetness, 1)
    acid = round(acid, 1)
    bitter = round(bitter, 1)
    body = round(body, 1)

    if sweetness <= 16:
        dryness = "干爽型"
    elif sweetness <= 32:
        dryness = "半干型"
    elif sweetness <= 54:
        dryness = "半甜型"
    else:
        dryness = "甜润微醺型"

    aroma_notes: list[str] = []
    for m in mats:
        n = m["aroma_note"]
        if n and n not in aroma_notes:
            aroma_notes.append(n)
    y_aroma = str(y.get("aroma") or "")
    if y_aroma and y_aroma not in aroma_notes:
        aroma_notes.append(y_aroma)
    wood_note = v.get("woodNote")
    if wood_note:
        aroma_notes.append(str(wood_note))
    if age_factor >= 0.3:
        aroma_notes.append("岁月陈化带来的柔和坚果与蜜蜡陈香")
    elif style == "fruit_wine" and aged_h >= 48:
        aroma_notes.append("瓶陈带来的圆润果酱气息")
    if not aroma_notes:
        aroma_notes = ["清雅发酵果香"]

    # PK alcohol: serving-calibrated pure ethanol mL on the ~6..26 tipsy / >=26 drunk scale.
    # 100 mL glass baseline scaled per typical pour so wines/dessert brews sit ~12-16,
    # craft beers ~12-15 (larger glass of lower-ABV beer), spirits ~25-32.
    if style == "spirits":
        alcohol_ml = _clamp(abv * 0.65, 25.0, 32.0)
        hydration = 0.05
        warm_comfort = 0.5
        thermal = "warm"
        cold_shock = 0.0
    elif style == "craft_beer":
        alcohol_ml = _clamp(abv * 2.2, 11.0, 15.0)
        hydration = 0.16
        warm_comfort = 0.0
        thermal = "cold"
        cold_shock = 0.35
    elif style == "chinese_brew":
        alcohol_ml = _clamp(abv * 1.0, 9.0, 16.0)
        hydration = 0.1
        warm_comfort = 0.38 if abv < 16 else 0.45
        thermal = "warm" if warm_comfort >= 0.35 else "none"
        cold_shock = 0.0
    else:  # fruit_wine
        alcohol_ml = _clamp(abv * 1.1, 6.0, 16.0)
        hydration = 0.11
        warm_comfort = 0.18 if abv >= 9.0 else 0.12
        thermal = "none"
        cold_shock = 0.0

    if sweetness > 55 and style == "fruit_wine" and duration_ratio < 0.8:
        sugar_pk = round(sweetness * 0.38, 1)
    else:
        sugar_pk = round(sweetness * 0.32, 1)
    satiety = round(_clamp(0.025 + body * 0.0004, 0.02, 0.06), 4)
    warm_comfort = round(_clamp(warm_comfort + (0.12 if age_factor > 0.5 and style != "craft_beer" else 0.0), 0.0, 0.8), 3)
    if thermal == "warm" and warm_comfort < 0.3:
        thermal = "none"

    pk: dict[str, Any] = {
        "alcohol": round(alcohol_ml, 2),
        "sugar": sugar_pk,
        "hydration": round(hydration, 4),
        "satiety": satiety,
        "warm_comfort": warm_comfort,
        "thermal": thermal,
        "cold_shock": cold_shock,
    }

    vessel_cn = str(v.get("name") or vessel)
    stage_note = ""
    if ratio < 0.8:
        stage_note = "发酵中途温柔截停，大量自然果糖被保留下来，酒度轻盈微甜、极易入口"
    elif ratio > 1.3:
        stage_note = "在发酵罐中停留略久，收口更干但果酸略显尖锐"
    else:
        stage_note = "糖分充分发酵转化，收口干净爽利、酵母风味完整绽放"
    if v.get("id") in ("french_oak", "american_oak", "sherry_cask"):
        stage_note += f"；经{vessel_cn}熟成，单宁与木香交融，酒体更显醇厚圆润"
    elif v.get("id") == "clay_jar":
        stage_note += "；中式泥封陶坛微氧呼吸柔化了酒液刺激感，入口绵柔温润"
    if aged_h > 0:
        if age_factor >= 0.3:
            stage_note += f"（已陈酿 {aged_h:.0f} 小时，酒精棱角尽褪，余韵如丝缎般滑过喉咙）"
        else:
            stage_note += f"（静置熟成 {aged_h:.0f} 小时，青涩刺激感有所收敛）"

    sensory_prompt = (
        f"【自酿品鉴 · {custom_name or '手酿佳酿'}】容器：{vessel_cn}；风格：{style_def['name']}（{dryness}），"
        f"酒精度 ABV {abv:.1f}%。色泽随原料自然晕染，举杯轻晃可见{'绵密酒腿挂杯' if body >= 60 else '清亮酒液流转'}。"
        f"闻香层次：{' → '.join(aroma_notes[:3])}。"
        f"入口甜感 {sweetness:.0f}、酸度 {acid:.0f}、苦韵 {bitter:.0f}、酒体饱满度 {body:.0f}。"
        f"发酵与陈化：{stage_note}。"
        f"尾韵：{'温暖的酒精热浪在胸腔缓缓化开，带着绵长木桶香' if style == 'spirits' else ('清爽麦芽与气泡在舌尖轻跳后利落收尾' if style == 'craft_beer' else '果香与微醺暖意萦绕舌尖，余味悠长')}。"
    )

    alcohol_intensity = min(1.0, alcohol_ml / 32.0)
    approach = 0.05 + alcohol_intensity * 0.05 + (0.015 if sweetness >= 40 else 0.0)
    care = 0.035 + (0.025 if warm_comfort >= 0.35 else 0.01)
    calm = 0.14 + alcohol_intensity * 0.2 + (0.08 if style != "spirits" else 0.0)
    comfort = 0.18 + warmth_norm_factor(warm_comfort) * 0.15 + alcohol_intensity * 0.12

    if custom_name.strip():
        name = custom_name.strip()[:40]
    else:
        clean_mat_names = [m["name"].split("（")[0][:4] for m in mats[:2]]
        suffix = {"fruit_wine": "果酒", "craft_beer": "精酿", "chinese_brew": "米酒", "spirits": "烈酒"}[style]
        name = f"{''.join(clean_mat_names)}{'甜型' if ratio < 0.8 else ''}{suffix}"

    return {
        "name": name,
        "abv": abv,
        "style": style,
        "sweetness": sweetness,
        "body": body,
        "acid": acid,
        "bitter": bitter,
        "aroma_notes": aroma_notes[:6],
        "vessel": vessel,
        "sensory_prompt": sensory_prompt,
        "pk": pk,
        "mood_effects": _norm_mood(approach, care, calm, comfort),
    }


def warmth_norm_factor(w: float) -> float:
    return _clamp(w / 0.8, 0.0, 1.0)


# ---------------------------------------------------------------------------
# 3. Cocktails & mocktails
# ---------------------------------------------------------------------------

_TECHNIQUE_ALIAS = {"shake": "shake", "stir": "stir", "build": "build", "layer": "layer"}


def _resolve_base_spirit(b: Any) -> dict[str, Any]:
    if isinstance(b, str):
        ref = BASE_SPIRITS.get(b) or {}
        return _base_from_dict({**ref, "id": b})
    return _base_from_dict(b or {})


def _base_from_dict(d: dict[str, Any]) -> dict[str, Any]:
    bid = str(d.get("id") or "")
    ref = BASE_SPIRITS.get(bid) or {}
    sweet = d.get("sweet") if d.get("sweet") is not None else d.get("sweetness", ref.get("sweet", 12))
    return {
        "id": bid or str(ref.get("id") or ""),
        "name": str(d.get("name") or ref.get("name") or "特调基酒"),
        "abv": _f(d.get("abv"), ref.get("abv", 40.0)),
        "sweet": _f(sweet, 12.0),
        "acid": _f(d.get("acid"), ref.get("acid", 8.0)),
        "bitter": _f(d.get("bitter"), ref.get("bitter", 10.0)),
        "body": _f(d.get("body"), ref.get("body", 50.0)),
        "note": str(d.get("note") or ref.get("note") or "醇厚基酒香气"),
    }


def _resolve_mixer(m: Any) -> dict[str, Any]:
    if isinstance(m, str):
        ref = MIXERS.get(m) or {}
        d = {**ref, "id": m}
    else:
        d = dict(m or {})
        mid = str(d.get("id") or "")
        ref = MIXERS.get(mid) or {}
    return {
        "id": str(d.get("id") or ref.get("id") or ""),
        "name": str(d.get("name") or ref.get("name") or "特调辅料"),
        "sweet": _f(d.get("sweet"), ref.get("sweet", 0)),
        "acid": _f(d.get("acid"), ref.get("acid", 0)),
        "bitter": _f(d.get("bitter"), ref.get("bitter", 0)),
        "fizz": _f(d.get("fizz"), ref.get("fizz", 0)),
        "body": _f(d.get("body"), ref.get("body", 0)),
        "dilute": _f(d.get("dilute"), ref.get("dilute", 0.15)),
        "note": str(d.get("note") or ref.get("note") or "清新风味"),
        "foam": bool(d.get("foam") if "foam" in d else ref.get("foam", False)),
    }


def mix_cocktail(
    base: dict,
    mixers: list[dict],
    *,
    technique: str = "shake",
    custom_name: str = "",
) -> dict:
    b = _resolve_base_spirit(base)
    ms = [_resolve_mixer(m) for m in (mixers or [])]
    t_id = _TECHNIQUE_ALIAS.get(technique, "shake") if technique in COCKTAIL_TECHNIQUES or technique in _TECHNIQUE_ALIAS else "build"
    tech = COCKTAIL_TECHNIQUES.get(t_id) or {"name": "杯中直调", "foamBonus": 8, "tempC": 5, "diluteExtra": 0.08}

    total_dilute = _f(tech.get("diluteExtra"), 0.1)
    sweet = b["sweet"]
    acid = b["acid"]
    bitter = b["bitter"]
    body = b["body"]
    fizz = 0.0
    has_foam = False
    notes: list[str] = [b["note"]] if b["note"] else []
    tasting: list[str] = []

    has_egg_white = False
    has_cola = False
    has_espresso = False
    espresso_count = 0
    has_mint = False

    for m in ms:
        total_dilute += max(0.0, m["dilute"])
        sweet += m["sweet"] * 0.72
        acid += m["acid"] * 0.72
        bitter += m["bitter"] * 0.7
        body += m["body"] * 0.6
        fizz = max(fizz, m["fizz"])
        if m["foam"]:
            has_foam = True
        if m["note"] and m["note"] not in notes:
            notes.append(m["note"])
        mid = m["id"].lower()
        nm = m["name"]
        if mid == "egg_white" or "鸡蛋清" in nm:
            has_egg_white = True
        if mid == "cola" or "可乐" in nm:
            has_cola = True
        if mid == "espresso" or "espresso" in mid or "浓缩咖啡" in nm or "espresso" in nm.lower():
            has_espresso = True
            espresso_count += 1
        if "薄荷" in nm or mid == "mint_leaf":
            has_mint = True

    base_abv = max(0.0, b["abv"])
    if base_abv <= 0.05:
        abv = 0.0
    else:
        abv = round(max(0.0, base_abv / (1.0 + total_dilute * 1.45)), 1)

    sweet = _clamp100(sweet)
    acid = _clamp100(acid)
    bitter = _clamp100(bitter)
    body = _clamp(body + (14.0 if has_egg_white and t_id == "shake" else 0.0), 0.0, 100.0)
    body = round(body, 1)

    foam = bool(has_foam or (has_egg_white and t_id == "shake"))
    fizz_val = fizz
    if has_egg_white and t_id == "shake":
        fizz_val = max(fizz_val, 52.0)
        notes.append("绵云蛋清泡沫")
        tasting.append("大力摇和打出云朵般细腻的绵密泡沫，柔化了酒精的辛辣冲击")
    if has_cola and t_id == "shake":
        fizz_val = max(8.0, fizz_val - 40.0)
        tasting.append("碳酸在摇壶中跑掉不少，气泡感变得柔和")
    elif has_cola and t_id == "build":
        tasting.append("杯中直调完整锁住了冰爽欢腾的气泡")
    fizz_val = _clamp(fizz_val + (_f(tech.get("foamBonus"), 0) if foam else 0.0), 0.0, 100.0)
    fizz_val = round(fizz_val, 1)

    score = 78.0
    if sweet >= 30 and acid >= 28 and abs(sweet - acid) <= 24:
        score += 8.0
        tasting.append("酸甜比例恰到好处，入口明亮清爽生津")
    if bitter >= 45 and base_abv < 1:
        score -= 4.0

    if custom_name.strip():
        name = custom_name.strip()[:40]
    else:
        mx_short = [m["name"].replace("冰镇", "").replace("鲜榨", "").split("(")[0][:4] for m in ms[:2]]
        name = f"{''.join(mx_short)}{b['name'][:4]}特调" if mx_short else f"{b['name']}纯饮"

    aroma_notes = [n for n in notes if n][:5]
    temp_c = _f(tech.get("tempC"), 4.0)
    is_mulled = ("热红酒" in name or "热红酒" in b["name"] or "mulled" in name.lower())
    thermal = "warm" if is_mulled else "cold"
    warm_comfort = 0.4 if is_mulled else 0.0

    alcohol_ml = round(_clamp(abv * 1.05, 0.0, 30.0), 2) if abv > 0.0 else 0.0
    sugar_pk = round(_clamp(sweet * 0.3, 0.0, 40.0), 1)
    caffeine_pk = float(min(35.0, 26.0 + 4.0 * (espresso_count - 1))) if has_espresso else 0.0
    hydration = round(_clamp(0.13 + fizz_val * 0.0008 - (0.03 if alcohol_ml > 22 else 0.0), 0.02, 0.28), 4)
    satiety = round(_clamp(0.03 + body * 0.0004, 0.02, 0.08), 4)

    pk: dict[str, Any] = {
        "alcohol": alcohol_ml,
        "sugar": sugar_pk,
        "caffeine": round(caffeine_pk, 1),
        "hydration": hydration,
        "satiety": satiety,
        "warm_comfort": warm_comfort,
        "thermal": thermal,
    }
    if thermal == "cold":
        pk["cold_shock"] = 0.3

    sensory_prompt = (
        f"【调酒品鉴 · {name}】技法：{tech.get('name', t_id)}；酒精度 ABV {abv:.1f}%"
        f"{'（无酒精莫克泰 Mocktail，零负担畅饮）' if abv == 0.0 else ''}。"
        f"入口温度约 {temp_c:.0f}°C，{'顶部覆着一层细腻绵密的泡沫，' if foam else ''}"
        f"{'气泡在舌尖密集跳跃，' if fizz_val >= 50 else '酒液丝滑贴舌，'}"
        f"前调「{aroma_notes[0] if aroma_notes else '清新果香'}」、中调「{aroma_notes[1] if len(aroma_notes) > 1 else b['note']}」、尾韵「{aroma_notes[-1]}」。"
        f"甜 {sweet:.0f} / 酸 {acid:.0f} / 苦 {bitter:.0f} / 酒体 {body:.0f} / 气泡感 {fizz_val:.0f}。"
        f"细节：{'；'.join(tasting) if tasting else '酒体融合顺滑，冰爽好入口'}。"
        + ("咖啡的烘焙焦香与咖啡因带来清醒微醺交织的奇妙平衡。" if has_espresso else "")
        + ("新鲜薄荷的清凉气息直冲鼻腔，夏日感拉满。" if has_mint else "")
    )

    alc_factor = min(1.0, alcohol_ml / 28.0)
    mood_effects = _norm_mood(
        approach=0.05 + alc_factor * 0.05 + (0.01 if abv == 0 else 0.0),
        care=0.03 + (0.03 if abv == 0 or caffeine_pk > 0 else 0.015),
        calm=0.12 + alc_factor * 0.18 + (0.06 if has_mint else 0.0) - (0.04 if caffeine_pk > 0 else 0.0),
        comfort=0.2 + alc_factor * 0.1 + (0.05 if sweet >= 40 else 0.0),
    )

    return {
        "name": name,
        "abv": abv,
        "sweet": sweet,
        "acid": acid,
        "bitter": bitter,
        "fizz": fizz_val,
        "body": body,
        "foam": foam,
        "aroma_notes": aroma_notes,
        "sensory_prompt": sensory_prompt,
        "pk": pk,
        "mood_effects": mood_effects,
    }


def _clean_cocktail_short_name(full_name: str) -> str:
    cn = full_name.split("(")[0].strip()
    return cn


def _build_classic_cocktails() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (public CLASSIC_COCKTAILS catalog, internal lookup entries with short names & aliases)."""
    entries: list[dict[str, Any]] = []
    internal: list[dict[str, Any]] = []

    for c in _SD.REF_CLASSIC_COCKTAILS:
        bid = c["base"]
        b_ref = BASE_SPIRITS.get(bid) or BASE_SPIRITS["whisky"]
        b_prof = _base_from_dict({**b_ref, "id": bid})
        m_ids = list(c.get("requires") or [])
        m_profs = [_resolve_mixer(mid) for mid in m_ids if mid in MIXERS]
        tech = "build" if any(x in m_ids for x in ("cola", "soda_water", "tonic_water")) and "egg_white" not in m_ids else "shake"
        if c["id"] in ("old_fashioned", "negroni"):
            tech = "stir"
        short = _clean_cocktail_short_name(c["name"])
        pub = {
            "id": c["id"],
            "name": c["name"],
            "short_name": short,
            "base_id": bid,
            "base": b_prof,
            "requires": m_ids,
            "mixers": m_profs,
            "mixer_profiles": m_profs,
            "technique": tech,
            "glass": c.get("glass") or "rocks",
        }
        entries.append(pub)
        internal.append({"pub": pub, "aliases": [short, c["name"], c["id"]]})

    # Extra classics requested by contract but not all present in reference catalog
    extras = [
        {
            "id": "long_island_iced_tea",
            "name": "长岛冰茶 (Long Island Iced Tea)",
            "short_name": "长岛冰茶",
            "base_id": "vodka",
            "base": {"id": "long_island_mix", "name": "伏特加金酒混合基酒", "abv": 40.0, "sweet": 6.0, "acid": 6.0, "bitter": 14.0, "body": 52.0, "note": "复合烈酒辛香底蕴"},
            "requires": ["lemon_juice_mix", "simple_syrup", "cola"],
            "mixers": [_resolve_mixer(x) for x in ("lemon_juice_mix", "simple_syrup", "cola")],
            "technique": "build",
            "glass": "highball",
        },
        {
            "id": "strawberry_sparkling_mocktail",
            "name": "草莓气泡莫克泰 (Strawberry Sparkling Mocktail)",
            "short_name": "草莓气泡莫克泰",
            "base_id": "non_alc",
            "base": {"id": "non_alc", "name": "零酒精特调底(莫克泰)", "abv": 0.0, "sweet": 14.0, "acid": 10.0, "bitter": 2.0, "body": 30.0, "note": "清新零负担气泡底"},
            "requires": ["soda_water", "lime_juice_mix", "grenadine"],
            "mixers": [
                _resolve_mixer("soda_water"),
                _resolve_mixer("lime_juice_mix"),
                {"id": "strawberry_puree_mix", "name": "新鲜草莓果茸", "sweet": 36.0, "acid": 22.0, "bitter": 0.0, "fizz": 0.0, "body": 14.0, "dilute": 0.12, "note": "鲜甜草莓果香", "foam": False},
            ],
            "technique": "build",
            "glass": "hurricane",
        },
    ]
    for e in extras:
        e = dict(e)
        e["mixer_profiles"] = e["mixers"]
        entries.append(e)
        internal.append({"pub": e, "aliases": [e["short_name"], e["name"], e["id"], e["name"].split("(")[0].strip()]})

    return entries, internal


CLASSIC_COCKTAILS, _COCKTAIL_INTERNAL = _build_classic_cocktails()


def preset_cocktail_by_name(name: str) -> dict | None:
    """Find a classic cocktail/mocktail preset by Chinese name, English name or id and mix it."""
    q = str(name or "").strip()
    if not q:
        return None
    ql = q.lower()

    # 1. Exact / substring match on curated internal entries
    for entry in _COCKTAIL_INTERNAL:
        pub = entry["pub"]
        aliases = entry["aliases"]
        if any(ql == str(a).lower() for a in aliases if a):
            return mix_cocktail(pub["base"], pub["mixers"], technique=pub["technique"], custom_name=pub["short_name"])
    for entry in _COCKTAIL_INTERNAL:
        pub = entry["pub"]
        aliases = [str(a) for a in entry["aliases"] if a]
        if any(ql in a.lower() or a.lower() in ql for a in aliases):
            return mix_cocktail(pub["base"], pub["mixers"], technique=pub["technique"], custom_name=pub["short_name"])

    # 2. Fallback: also match reference BASE_SPIRITS or a custom base profile by name?
    return None


# ---------------------------------------------------------------------------
# 4. Pastry / dough / bakery evaluation
# ---------------------------------------------------------------------------

_FILLING_PREFIX_RE_WORDS = (
    "三肥七瘦黑", "纯瘦", "鲜切", "冬至鲜", "鲜剥弹牙大", "流油", "冰鲜马粪", "胶东鲜",
    "滑嫩", "熬制高汤", "蜜汁", "霜打", "头刀鲜", "章丘甜", "嫩绿小", "东北老坛", "清甜",
    "泡发花菇", "东北脆", "鲜嫩", "紫皮甜", "绵密陈皮", "流心", "咸蛋黄", "古法", "冬至幸运",
    "浓香", "金丝酥脆", "法芙娜", "蒜香", "炼乳", "阿华田", "烟熏",
)


def _short_filling_name(name: str) -> str:
    s = str(name or "")
    for w in _FILLING_PREFIX_RE_WORDS:
        if s.startswith(w):
            s = s[len(w):]
            break
    for suf in ("（彩蛋）", "馅", "碎", "丁", "泥", "块"):
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
            break
    return s or str(name or "鲜馅")


def _resolve_filling(fid: Any) -> dict[str, Any]:
    fid_s = str(fid or "").strip()
    if fid_s in FILLINGS:
        f = FILLINGS[fid_s]
        return {
            "id": fid_s,
            "name": f["name"],
            "umami": _f(f.get("umami"), 50),
            "juicy": _f(f.get("juicy"), 50),
            "sweet": _f(f.get("sweet"), 10),
            "watery": bool(f.get("watery")),
            "fatty": bool(f.get("fatty")),
            "group": str(f.get("group") or "protein"),
            "aroma_note": str(f.get("aromaNote") or "鲜香馅料"),
            "tags": list(f.get("tags") or []),
        }
    # Also resolve kitchen ingredient ids (e.g. pork_belly, shrimp) so callers can pass fridge items.
    k_ref = INGREDIENT_LOOKUP.get(fid_s) or {}
    if k_ref:
        fl = k_ref["flavor"]
        cat = k_ref.get("category", "vegetable")
        return {
            "id": fid_s,
            "name": k_ref["name"],
            "umami": _clamp(fl.get("umami", 50) * 1.5 + 15, 20, 95),
            "juicy": _clamp(k_ref.get("moisture", 50) * 1.1, 30, 95),
            "sweet": _clamp(fl.get("sweet", 10) * 1.5, 0, 85),
            "watery": cat in ("vegetable", "fruit"),
            "fatty": k_ref.get("fat", 20) >= 45,
            "group": "sweet" if ("sweet_soup" in k_ref["tags"] or cat == "fruit") else ("veg" if cat == "vegetable" else "protein"),
            "aroma_note": k_ref.get("texture") or "食材本味",
            "tags": list(k_ref.get("tags") or []),
        }
    return {
        "id": fid_s or "mystery_fill",
        "name": fid_s or "秘制馅料",
        "umami": 62.0,
        "juicy": 58.0,
        "sweet": 16.0,
        "watery": False,
        "fatty": False,
        "group": "protein",
        "aroma_note": "鲜香内馅",
        "tags": [],
    }


def _soft_texture_axis(x: float) -> float:
    """Linear up to 72, then smooth asymptotic saturation strictly below 100 so axes stay discriminating."""
    x = max(0.0, float(x))
    if x <= 72.0:
        return round(x, 1)
    val = 72.0 + 27.5 * (1.0 - math.exp(-(x - 72.0) / 27.5))
    return round(min(99.5, val), 1)


def evaluate_baked_item(
    dough_type: str,
    shape: str,
    filling_ids: list[str],
    *,
    flour: str = "mid_gluten",
    yeast: str = "dry_yeast",
    dough_color: str = "plain",
    proof_ratio: float = 1.0,
    cook_method: str = "steam",
    custom_name: str = "",
) -> dict:
    flour_id = flour if flour in FLOURS else "mid_gluten"
    fl = FLOURS[flour_id]
    dt_id = dough_type if dough_type in DOUGH_TYPES else "unleavened"
    d_type = DOUGH_TYPES[dt_id]
    color_id = dough_color if dough_color in DOUGH_COLORS else "plain"
    color = DOUGH_COLORS[color_id]
    shape_id = shape if shape in SHAPES else "crescent_dumpling"
    sh = SHAPES[shape_id]
    cook_id = cook_method if cook_method in BAKERY_COOK_METHODS else "steam"
    cook = BAKERY_COOK_METHODS[cook_id]
    yeast_id = yeast if yeast in BAKERY_YEASTS else "dry_yeast"
    ys = BAKERY_YEASTS[yeast_id]

    # Normalize proof ratio: accept both 100 (percent) and 1.0 (fraction) scales.
    pr = _f(proof_ratio, 1.0)
    if pr > 3.0:
        pr = pr / 100.0
    pr = _clamp(pr, 0.1, 3.0)

    needs_proof = bool(d_type.get("needsProof"))
    yeast_eff = ys if needs_proof else None

    # Match preset names by shape and fillings subset
    fill_ids_norm = list(dict.fromkeys(str(x) for x in (filling_ids or [])))
    fills = [_resolve_filling(fid) for fid in fill_ids_norm]

    # 6D pastry texture axes
    chew = _f(fl["chew"]) + _f(d_type["chewDelta"]) + _f(cook["chewDelta"])
    fluff = _f(fl["fluff"]) + _f(d_type["fluffDelta"]) + _f(cook["fluffDelta"]) + (_f(yeast_eff["fluffBonus"]) if yeast_eff else 0.0)
    wheat_aroma = _f(fl["wheatAroma"]) + (_f(yeast_eff["aromaBonus"]) if yeast_eff else 0.0)
    crisp = 10.0 + _f(d_type["crispDelta"]) + _f(cook["crispDelta"])
    umami = sum(f["umami"] for f in fills) / len(fills) if fills else 46.0
    juicy = sum(f["juicy"] for f in fills) / len(fills) if fills else 38.0
    juicy += _f(cook["juicyDelta"])
    sweet_level = sum(f["sweet"] for f in fills) / len(fills) if fills else 8.0

    # Brioche dough signature: rich golden egg-butter aroma and tender crumb
    is_brioche = dt_id == "brioche_dough"
    brioche_sugar_bonus = 0.0
    if is_brioche:
        wheat_aroma += 7.0
        fluff += 5.0
        brioche_sugar_bonus = 5.0

    notes: list[str] = []
    score = 76.0

    # Dough x shape craft affinity
    best_doughs = list(sh.get("bestDoughs") or [])
    if dt_id in best_doughs:
        score += 8.0
        notes.append(f"{d_type['name'].split('（')[0]}与{sh['name']}工艺绝配，皮馅服帖、成型漂亮")
    elif dt_id == "leavened" and shape_id in ("crescent_dumpling", "goldfish_wonton"):
        score -= 10.0
        chew -= 18.0
        notes.append(f"用发面包{sh['name']}面皮偏厚胀，不如死面滑爽")
    elif dt_id == "unleavened" and shape_id in ("mantou", "pleated_bun"):
        score -= 14.0
        fluff -= 24.0
        notes.append(f"未发面直接蒸{sh['name']}，咬起来死硬扎实")
    else:
        score += 2.0
        notes.append(f"{d_type['name'].split('（')[0]}制作{sh['name']}，别有一番口感层次")

    # Proofing physics: 85%-125% (0.85..1.25) is the peak honeycomb window.
    over_proofed = False
    proof_note = ""
    if needs_proof:
        if 0.85 <= pr <= 1.25:
            score += 8.0
            fluff += 12.0
            proof_note = f"醒发比例 {pr * 100:.0f}% 恰至巅峰蜂窝（酵母：{ys['name']}，{ys['aromaNote']}）"
            notes.append(proof_note)
        elif pr < 0.85:
            if pr >= 0.45 and shape_id in ("shengjian", "xiaolongbao"):
                score += 6.0
                proof_note = "半发面皮既有微松麦香又兜得住滚烫鲜汤"
                notes.append(proof_note)
            else:
                fluff -= 18.0 if pr < 0.45 else 8.0
                score -= 10.0 if pr < 0.45 else 4.0
                proof_note = "醒发不足面团气孔偏少，组织稍紧需要多嚼两下"
                notes.append(proof_note)
        else:
            over_proofed = True
            score -= 10.0
            fluff -= 14.0  # gluten network relaxes/collapses after peak
            chew += 4.0
            proof_note = f"醒发过头（{pr * 100:.0f}%），面筋松弛带出明显微酸，下次可揉少许小苏打中和"
            notes.append(proof_note)
    else:
        proof_note = "无需醒发的面坯，现揉现做保留纯粹麦香" if dt_id == "unleavened" else "沸水烫面糊化淀粉，面皮柔软润泽放凉也不硬"
        notes.append(proof_note)
        if dt_id == "scalded":
            score += 3.0

    # Filling physics
    has_meat = any("meat" in f["tags"] or f["group"] == "protein" for f in fills)
    has_fatty = any(f["fatty"] for f in fills)
    has_watery = any(f["watery"] for f in fills)
    has_aspic = "aspic_fill" in fill_ids_norm
    has_lucky_date = "lucky_date_fill" in fill_ids_norm

    if sh.get("needsFilling") and not fills:
        score -= 14.0
        notes.append(f"{sh['name']}包成了空心面疙瘩，少了一份咬开馅料的惊喜")
    elif fills:
        if has_meat and has_fatty:
            juicy += 10.0
            notes.append("肥瘦相间的肉馅油脂丰润，咬开满口鲜香汁水")
        if has_watery and dt_id in ("unleavened", "scalded"):
            # Home-style quick oil-seal reduces sogginess penalty for thin wrappers
            chew -= 4.0
            notes.append("鲜蔬汁水充盈，薄皮蒸透后带着清甜水汽")
        if has_aspic:
            score += 6.0
            juicy += 20.0
            notes.append("高汤皮冻遇热化作滚烫鲜汤，吸溜一口爆汁惊艳")
        if has_lucky_date:
            score += 4.0
            notes.append("咬到藏在面皮里的幸运红枣彩蛋，一整年甜甜蜜蜜顺顺利利")

    # Color dough aroma & visual note
    if color.get("aromaNote"):
        wheat_aroma += 5.0
        notes.append(f"揉入{color['name']}，面皮色泽诱人还带着{aroma_note_clean(color['aromaNote'])}")

    # Bakery oven Maillard & specific signature items
    is_bread = sh.get("kind") == "bread"
    is_lava_toast = shape_id == "lava_toast"
    if is_bread and cook_id in ("bake", "steam_bake", "pan_sear"):
        score += 5.0
        wheat_aroma += 10.0
        notes.append("烘烤美拉德反应让表皮金黄酥脆、麦香扑鼻而来")
        if is_lava_toast and "condensed_milk_fill" in fill_ids_norm:
            score += 6.0
            juicy += 18.0
            notes.append("一刀切下炼乳淡奶如瀑布般倾泻，裹满麦芽可可甜香")
        if shape_id == "sourdough" and yeast_eff and yeast_id == "wild_brett":
            score += 5.0
            wheat_aroma += 4.0
            notes.append("野生天然酸种与蒸汽炉配合，烤出漂亮爆口裂耳与复杂果酸麦香")
        if is_brioche and shape_id in ("burger_bun", "toast_loaf", "croissant", "pineapple_bun", "lava_toast", "club_sandwich", "cheese_lava_toast"):
            score += 4.0
            notes.append("布里欧修黄油面团烤后金黄油润，撕开内芯如云朵拉丝、奶香四溢")
    elif is_bread and cook_id not in ("bake", "steam_bake"):
        score -= 8.0
        notes.append(f"用{cook['name']}加热{sh['name']}少了些焦香脆壳，但软韧依旧")

    # Sweetness & sourness nuance in texture axes & PK
    if over_proofed and not needs_proof is False:
        # Slight sourness sharpens perception; mild effect on umami balance
        umami -= 2.0
    if yeast_eff and _f(ys.get("sweetnessDelta"), 0) > 8:
        sweet_level += _f(ys["sweetnessDelta"]) * 0.8
        notes.append(f"面团自带酵母带来的清甜回甜（回甜度 +{ys['sweetnessDelta']:.0f}），越嚼越甜润")

    six_texture = {
        "chew": _soft_texture_axis(chew),
        "fluff": _soft_texture_axis(fluff),
        "juicy": _soft_texture_axis(juicy),
        "umami": _soft_texture_axis(umami),
        "wheat_aroma": _soft_texture_axis(wheat_aroma),
        "crisp": _soft_texture_axis(crisp),
    }
    score = round(_clamp(score, 0.0, 100.0), 1)

    # Name resolution
    matched_preset = None
    for p in _WHEAT_PRESET_NAMES:
        req = p.get("requires") or []
        if req and all(r in fill_ids_norm for r in req) and (p.get("shape") == shape_id or (shape_id in ("crescent_dumpling", "ingot_dumpling") and p.get("shape") in ("crescent_dumpling", "ingot_dumpling"))):
            matched_preset = p
            break
    color_prefix = color["name"][:2] if color_id != "plain" else ""
    yeast_prefix = "酒酿" if (yeast_eff and yeast_id == "sweet_qu") else ("老面" if (yeast_eff and yeast_id == "old_starter") else "")
    fill_short = "".join(_short_filling_name(f["name"]) for f in fills[:2])
    auto_name = f"{color_prefix}{matched_preset['name']}" if matched_preset else f"{color_prefix}{yeast_prefix}{fill_short}{sh['name']}"
    name = custom_name.strip()[:36] if custom_name.strip() else auto_name

    temp_c = _f(cook.get("tempC"), 85.0)
    thermal = "hot" if temp_c >= 80.0 else "warm"
    warm_comfort = round(_clamp(0.32 + (0.14 if thermal == "hot" else 0.06) + (0.06 if sweet_level >= 40 else 0.0), 0.0, 0.8), 3)
    satiety = round(_clamp(0.16 + (0.05 if is_bread else 0.04) + sum(1 for f in fills if f["fatty"]) * 0.012 + (0.02 if is_brioche else 0.0), 0.1, 0.42), 4)
    sugar_pk = round(_clamp(sweet_level * 0.32 + _f(ys.get("sweetnessDelta"), 0) * (0.55 if needs_proof else 0.0) + brioche_sugar_bonus, 0.0, 42.0), 1)
    hydration = round(_clamp(0.05 + juicy * 0.0009 - (0.03 if crisp > 60 else 0.0), 0.03, 0.18), 4)

    pk: dict[str, Any] = {
        "satiety": satiety,
        "sugar": sugar_pk,
        "hydration": hydration,
        "warm_comfort": warm_comfort,
        "thermal": thermal,
    }

    tex_summary = " / ".join(f"{TEXTURE_LABELS[k]}{six_texture[k]:.0f}" for k in SIX_TEXTURES)
    fill_desc = "、".join(f["name"] for f in fills) if fills else "纯麦原香（无馅）"
    flavor_kind = "甜口面点" if sweet_level >= 35 else ("咸鲜面点" if has_meat or umami >= 55 else "清鲜面点")
    aftertaste = (
        "余味带着淡淡酒酿花蜜回甜与麦香，香甜不腻" if (yeast_eff and yeast_id == "sweet_qu")
        else ("尾韵有一丝天然酸种发酵的乳酸清香，越嚼越有味" if (yeast_eff and yeast_id in ("wild_brett",)) or over_proofed
              else ("奶香与黄油醇香在唇齿间久久停留" if is_brioche else "麦香温润回甘，胃里暖融融的"))
    )
    yeast_label = f"（{ys['name']}）" if yeast_eff else ""
    sensory_prompt = (
        f"【面点品尝报告 · {name}】{d_type['name']} + {fl['name']}"
        f"{yeast_label}，造型：{sh['name']}，工艺：{cook['name']}，入口温度约 {temp_c:.0f}°C（{cook.get('desc') or ''}）。"
        f"内馅：{fill_desc}（{flavor_kind}）。"
        f"六维口感：{tex_summary}。"
        f"工艺细节：{'；'.join(notes[:6])}。"
        f"风味余韵：{aftertaste}。综合工艺分 {score:.1f}/100。"
    )

    mood_effects = _norm_mood(
        approach=0.04 + max(0.0, score - 60.0) * 0.0014 + (0.01 if sweet_level >= 35 else 0.0) + (0.02 if has_lucky_date else 0.0),
        care=0.04 + warmth_norm_factor(warm_comfort) * 0.04,
        calm=0.14 + warmth_norm_factor(warm_comfort) * 0.2 + (0.05 if sweet_level >= 35 else 0.0),
        comfort=0.2 + warmth_norm_factor(warm_comfort) * 0.2 + max(0.0, score - 70.0) * 0.002,
    )

    return {
        "name": name,
        "six_texture": six_texture,
        "score": score,
        "sensory_prompt": sensory_prompt,
        "pk": pk,
        "mood_effects": mood_effects,
        "dough_info": {
            "dough_type": dt_id,
            "flour": flour_id,
            "yeast": yeast_id,
            "dough_color": color_id,
            "proof_ratio": round(pr, 4),
            "shape": shape_id,
            "cook_method": cook_id,
        },
    }


def aroma_note_clean(s: str) -> str:
    return str(s or "清香").replace("鲜蔬叶香", "蔬菜清香")


__all__ = [
    "SIX_FLAVORS", "FLAVOR_LABELS", "SIX_TEXTURES", "TEXTURE_LABELS",
    "COOK_METHODS", "HEAT_LEVELS", "SEASONINGS", "AMOUNT_LEVELS", "INGREDIENT_LOOKUP",
    "FLOURS", "DOUGH_TYPES", "DOUGH_COLORS", "BAKERY_YEASTS", "FILLINGS", "SHAPES",
    "BAKERY_COOK_METHODS", "DIPS", "BREW_STYLES", "BREW_MATERIALS", "BREW_YEASTS",
    "VESSELS", "HOPS", "BASE_SPIRITS", "MIXERS", "COCKTAIL_TECHNIQUES", "CLASSIC_COCKTAILS",
    "weber_fechner_six", "score_dish", "brew_drink_profile", "mix_cocktail",
    "preset_cocktail_by_name", "evaluate_baked_item",
]

"""确定性、幂等的 MC Data Components 食物/药膳/面点/酿酒/调酒与陈设工具数据包生成器。

运行方式（插件仓库根目录）：
    python tools/build_food_component_pack.py

风味/面点/酿酒模型灵感与部分静态数值参考自 agy-kitchen / agy-wheat / agy-dionysus
（原作者：洛烟晚和他的猫猫 Gemini），已重写为 Python 原生组件化实现。

严格约束：
- 运行时只读 `tools/food_pack_source_data.py`（离线内嵌静态表）与 `core/` 下代码；
  绝不读取 Temp 目录、绝不运行 Node/MCP/sidecar、绝不发起网络请求。
- 只写 `data/item_components/definitions/*.json`、`tags/*.json`、`recipes/*.json`，
  绝不触碰 `data/item_components/curios/`。
- 所有组件键均为 `ihh:*`，且不含送礼者/时间溯源保留字段（通过 `ItemDefinition` 原生校验器验证）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core import flavor_model as fm  # noqa: E402
from core.item_components import ItemDefinition, ItemComponentRegistry  # noqa: E402
from tools import food_pack_source_data as sd  # noqa: E402

CREDIT = (
    "风味/面点/酿酒模型灵感与部分静态数值参考自 agy-kitchen / agy-wheat / agy-dionysus"
    "（原作者：洛烟晚和他的猫猫 Gemini），已重写为 Python 原生组件化实现；数据包为离线确定性生成。"
)

_DEF_FILES = {
    "ingredients": "food_01_ingredients_and_tonics.json",
    "seasonings": "food_02_seasonings.json",
    "dishes": "food_03_dishes_and_tonic_soups.json",
    "bakery": "food_04_bakery_and_pastry.json",
    "brews": "food_05_brews_wines_spirits.json",
    "cocktails": "food_06_cocktails_and_mixers.json",
    "lifestyle": "food_07_curios_wardrobe_auras.json",
    "tools": "food_08_kitchen_tools_and_materials.json",
}
_TAG_FILE = "food_pack_tags.json"
_RECIPE_FILES = {
    "shapeless": "food_shapeless.json",
    "special": "food_special.json",
    "smithing": "food_smithing_transform.json",
}


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _dedup_list(items: list[str]) -> list[str]:
    out: list[str] = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out


def _dedup_ingredients(entries: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for e in entries:
        key = json.dumps(e, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            out.append(dict(e))
    return out


def _effects(keys: list[str] | None) -> list[dict]:
    return [json.loads(json.dumps(sd.DIRECT_EFFECT_PRESETS[k], ensure_ascii=False)) for k in (keys or []) if k in sd.DIRECT_EFFECT_PRESETS]


def _food(nutrition: float, *, drink: bool = False, can_always: bool = True) -> dict[str, Any]:
    n = round(_clamp(float(nutrition), 0.02, 0.45), 4)
    return {
        "nutrition": n,
        "saturation": round(_clamp(n * 1.4, 0.03, 0.6), 4),
        "eat_seconds": 2.0 if drink else 2.8,
        "can_always_eat": bool(can_always),
    }


def _consumable(*, drink: bool = False) -> dict[str, Any]:
    return {
        "consume_seconds": 2.0 if drink else 2.8,
        "animation": "drink" if drink else "eat",
        "consume_effects": [],
    }


def _flavor_profile(
    flavor: dict[str, float],
    *,
    scale: float = 1.6,
    subtitle: str = "本味自然",
    score: float = 70.0,
    temperature_c: float = 22.0,
    texture: str = "口感适中",
    extra: dict | None = None,
) -> dict[str, Any]:
    raw = {k: max(0.0, float((flavor or {}).get(k, 0.0) or 0.0)) * scale for k in fm.SIX_FLAVORS}
    six = fm.weber_fechner_six(raw)
    fp: dict[str, Any] = {k: round(float(six[k]), 2) for k in fm.SIX_FLAVORS}
    fp.update({
        "subtitle": str(subtitle or "本味自然"),
        "score": round(_clamp(float(score), 0.0, 100.0), 1),
        "temperature_c": round(float(temperature_c), 1),
        "texture": str(texture or "口感适中"),
    })
    if extra:
        fp.update(extra)
    return fp


def _pack_def(item_id: str, comps: dict[str, Any]) -> dict[str, Any]:
    """Validate via ItemDefinition and return serializable definition dict."""
    full_id = item_id if item_id.startswith("ihh:") else f"ihh:{item_id}"
    for k in comps:
        assert str(k).startswith("ihh:"), f"Non-ihh component key {k} on {full_id}"
    d = ItemDefinition(item_id=full_id, default_components=comps)
    return d.to_dict()


# ---------------------------------------------------------------------------
# Raw ingredients, seasonings, mixers
# ---------------------------------------------------------------------------


def build_raw_items() -> tuple[list[dict], dict[str, dict]]:
    defs: list[dict] = []
    # Registry of raw item info for recipe ingredient mapping: item_id -> {"category":..., "tags":..., "ref_id":...}
    raw_index: dict[str, dict] = {}

    explicit_map = {r[0]: (r[1], r[2]) for r in sd.RAW_REF_ITEMS}
    all_ref_ids = sorted(set(explicit_map.keys()) | {iid for d in sd.DISH_SPECS for iid in d.get("ing_ids", [])})

    for ref_id in all_ref_ids:
        ref = sd.REF_INGREDIENTS[ref_id]
        cat = ref["category"]
        extra_tags, effect_key = explicit_map.get(ref_id, ([], None))
        tags = list(sd.CATEGORY_DEFAULT_ITEM_TAGS.get(cat, [])) + list(extra_tags)
        # Also inherit any explicit food:sweet/food:grain flags stored in extra_tags only once
        if cat == "fruit":
            tags.append("food:fruit")
            if "sweet_fruit" in ref["tags"] and ref_id not in ("lemon_fruit", "lime"):
                tags.append("food:sweet")
        if cat == "staple" and ref_id in ("rice", "glutinous_rice", "millet", "red_bean", "mung_bean"):
            tags.append("food:grain")
        if cat == "herb_tonic":
            tags.extend(["food:tonic", "food:herb"])
        tags = _dedup_list(tags)

        fl = ref["flavor"]
        fat = float(ref.get("fat") or 10)
        moist = float(ref.get("moisture") or 50)
        nutrition = _clamp(0.045 + fat * 0.0012 + float(fl.get("umami", 0)) * 0.0005, 0.03, 0.26)
        if ref_id in ("osmanthus", "ginger", "scallion", "garlic", "cilantro", "mint", "catnip", "rosemary", "basil"):
            nutrition = 0.03
        is_raw_meat = cat == "meat"
        food = _food(nutrition, can_always=not is_raw_meat)

        pk: dict[str, Any] = {
            "satiety": food["nutrition"],
            "sugar": round(_clamp(float(fl.get("sweet", 0)) * 0.32, 0.0, 35.0), 1),
            "spice": round(_clamp(float(fl.get("spicy", 0)) / 24.0, 0.0, 4.0), 2),
            "hydration": round(_clamp(moist * 0.0022, 0.0, 0.2), 4),
            "warm_comfort": 0.22 if (effect_key in ("qi_blood_warm", "stomach_settle") and ref_id == "ginger") or ref_id in ("ginger", "aged_peel") else 0.0,
            "thermal": "warm" if ref_id in ("ginger", "aged_peel") else "none",
        }
        if effect_key in ("qi_blood_warm", "stomach_settle"):
            pk["warm_comfort"] = max(pk["warm_comfort"], 0.2)
            pk["thermal"] = "warm"

        item_id = f"ihh:{ref_id}"
        subtitle = (
            "草本甘香温润" if cat == "herb_tonic"
            else ("清甜多汁" if cat == "fruit" else ("肥美脂香" if fat >= 55 else "食材本味"))
        )
        dom = sorted(fm.SIX_FLAVORS, key=lambda k: fl.get(k, 0), reverse=True)[0]
        if cat != "herb_tonic" and fl.get(dom, 0) >= 20:
            subtitle = f"{fm.FLAVOR_LABELS[dom]}韵清甜·本味自然" if dom == "sweet" else f"{fm.FLAVOR_LABELS[dom]}味鲜明·本味自然"

        comps: dict[str, Any] = {
            "ihh:item_name": ref["name"],
            "ihh:max_stack_size": 32 if cat in ("staple", "herb_tonic") else 16,
            "ihh:tags": tags,
            "ihh:flavor_profile": _flavor_profile(fl, scale=1.8, subtitle=subtitle, score=70.0, temperature_c=20.0, texture=ref.get("texture") or "口感适中"),
            "ihh:food": food,
            "ihh:pharma": {"pk": pk, "direct_effects": _effects([effect_key] if effect_key else []), "antidote": []},
            "ihh:mood_effects": {"approach_delta": 0.02, "care_delta": 0.02, "calm": 0.1, "comfort": 0.1},
            "ihh:lore": [f"{sd.REF_CATEGORY_LABELS.get(cat, '食材')}：{ref['name']}，{ref.get('texture') or '口感自然'}。"],
            "ihh:interaction_cue": {
                "sensory_prompt": f"{ref['name']}（{sd.REF_CATEGORY_LABELS.get(cat, '食材')}）：{ref.get('texture') or '口感自然'}，带有{fl.get('umami', 0) >= 30 and '明显鲜味' or '食材清香'}。",
                "on_eat_say": f"尝尝这{ref['name']}本身的味道！",
            },
        }
        if cat in ("meat", "seafood", "egg_dairy", "vegetable") and ref_id not in ("soybean", "peanut", "walnut"):
            comps["ihh:perishable"] = {"shelf_life_hours": 72.0, "fridge_mult": 3.0, "spoils_to": None}
        defs.append(_pack_def(item_id, comps))
        raw_index[item_id] = {"category": cat, "tags": tags, "ref_id": ref_id}

    for ex in sd.EXTRA_RAW_ITEMS:
        item_id = f"ihh:{ex['id']}"
        tags = list(ex["tags"])
        lore = list(ex["lore"])
        if ex.get("non_food"):
            comps = {
                "ihh:item_name": ex["name"],
                "ihh:max_stack_size": int(ex.get("max_stack", 64)),
                "ihh:tags": tags,
                "ihh:lore": lore,
            }
            defs.append(_pack_def(item_id, comps))
            raw_index[item_id] = {"category": "material", "tags": tags, "ref_id": ex["id"]}
            continue

        fl = ex["flavor"]
        food = _food(ex["nutrition"])
        pk = {
            "satiety": food["nutrition"],
            "sugar": round(float(fl.get("sweet", 0)) * 0.2, 1) if "food:flour" not in tags else 0.5,
            "hydration": 0.02,
            "spice": 0.0,
            "warm_comfort": 0.0,
            "thermal": "none",
        }
        pk.update(ex.get("pk_extra") or {})
        effects = _effects([ex["effect_key"]] if ex.get("effect_key") else [])
        comps = {
            "ihh:item_name": ex["name"],
            "ihh:max_stack_size": 32,
            "ihh:tags": tags,
            "ihh:flavor_profile": _flavor_profile(fl, scale=1.8, subtitle="原料本香", score=72.0, temperature_c=22.0, texture=ex["texture"]),
            "ihh:food": food,
            "ihh:pharma": {"pk": pk, "direct_effects": effects, "antidote": []},
            "ihh:mood_effects": {"approach_delta": 0.02, "care_delta": 0.02, "calm": 0.08, "comfort": 0.1},
            "ihh:lore": lore,
            "ihh:interaction_cue": {"sensory_prompt": f"{ex['name']}：{ex['texture']}，{lore[0]}", "on_eat_say": f"{ex['name']}是做饭的好帮手！"},
        }
        defs.append(_pack_def(item_id, comps))
        raw_index[item_id] = {"category": "staple", "tags": tags, "ref_id": ex["id"]}

    return defs, raw_index


def build_seasoning_items() -> list[dict]:
    defs: list[dict] = []
    for sid in sd.CORE_SEASONING_IDS:
        s = fm.SEASONINGS[sid]
        tags = ["food:seasoning"]
        if "sweet_core" in s["tags"]:
            tags.append("food:sweet")
        if "spicy_core" in s["tags"] or "chili" in s["tags"] or s["flavor"]["spicy"] >= 15:
            tags.append("food:spicy")
        if "acidic" in s["tags"]:
            tags.append("food:sour")
        if "dairy" in s["tags"]:
            tags.append("food:dairy")
        if sid == "water":
            tags.append("drink:water")

        is_drink_water = sid == "water"
        nutrition = 0.05 if "sweet_core" in s["tags"] or s["fat"] >= 40 else 0.02
        food = _food(nutrition, drink=is_drink_water)
        pk: dict[str, Any] = {
            "satiety": food["nutrition"],
            "sugar": 20.0 if sid in ("sugar", "rock_sugar", "honey", "osmanthus_honey") else round(s["flavor"]["sweet"] * 0.2, 1),
            "spice": round(_clamp(s["flavor"]["spicy"] / 18.0, 0.0, 3.5), 2),
            "hydration": 0.26 if sid == "water" else 0.0,
            "warm_comfort": 0.12 if sid in ("cooking_wine", "huangjiu", "mirin") else 0.0,
            "thermal": "none",
        }
        fl = s["flavor"]
        if s["flavor"]["spicy"] >= 20:
            sub = "辛香热辣开胃"
        elif "sweet_core" in s["tags"]:
            sub = "甜蜜润泽回甘"
        elif "acidic" in s["tags"]:
            sub = "酸香清冽解腻"
        elif s["sodium"] >= 16:
            sub = "咸鲜提味底味"
        else:
            sub = "醇香调和本味"

        comps = {
            "ihh:item_name": s["name"],
            "ihh:max_stack_size": 32 if s["unit"] == "g" else 16,
            "ihh:tags": _dedup_list(tags),
            "ihh:flavor_profile": _flavor_profile(fl, scale=2.4, subtitle=sub, score=72.0, temperature_c=22.0, texture="调味佐料"),
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=is_drink_water),
            "ihh:pharma": {"pk": pk, "direct_effects": [], "antidote": []},
            "ihh:lore": [f"标准用量约 {s['standardGram']:.0f}g。{sub}，厨房调味的基础一环。"],
        }
        if s["tags"]:
            comps["ihh:flavor_profile"]["texture"] = "粉状/颗粒调料" if sid in ("salt", "sugar", "rock_sugar", "black_pepper", "cumin", "five_spice", "thirteen_spice") else ("膏状酱料" if sid in ("doubanjiang", "sesame_paste", "fermented_tofu", "yellow_bean_paste", "sweet_bean_sauce") else "液态调味料")
        defs.append(_pack_def(f"ihh:seas_{sid}", comps))
    return defs


def build_mixer_items() -> tuple[list[dict], dict[str, str]]:
    """Return (mixer item definitions, mixer_id -> item_id map)."""
    defs: list[dict] = []
    mixer_item_map: dict[str, str] = {}
    for mid, m in fm.MIXERS.items():
        iid = f"ihh:mix_{mid}"
        mixer_item_map[mid] = iid
        tags = ["drink:mixer"]
        if mid in ("orange_juice", "pineapple_juice", "lemon_juice_mix", "lime_juice_mix"):
            tags.append("food:fruit")
        if mid == "heavy_cream_mix":
            tags.append("food:dairy")
        if mid == "egg_white":
            tags.append("food:egg")
        if mid in ("simple_syrup", "grenadine", "osmanthus_syrup", "cola"):
            tags.append("food:sweet")

        food = _food(0.04 if m["sweet"] >= 30 else 0.03, drink=True)
        pk = {
            "alcohol": 0.0,
            "satiety": food["nutrition"],
            "sugar": round(_clamp(float(m["sweet"]) * 0.35, 0.0, 30.0), 1),
            "hydration": 0.18,
            "warm_comfort": 0.0,
            "thermal": "cold",
            "cold_shock": 0.2,
            "caffeine": 30.0 if mid == "espresso" else 0.0,
        }
        fl = {"sour": m["acid"], "sweet": m["sweet"], "bitter": m["bitter"], "spicy": 0, "salty": 4 if mid == "salt_rim" else 0, "umami": 0}
        comps = {
            "ihh:item_name": m["name"],
            "ihh:max_stack_size": 16,
            "ihh:tags": _dedup_list(tags),
            "ihh:flavor_profile": _flavor_profile(fl, scale=1.2, subtitle="清爽调饮辅料", score=75.0, temperature_c=6.0, texture="冰凉爽口液体"),
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=True),
            "ihh:pharma": {"pk": pk, "direct_effects": [], "antidote": []},
            "ihh:brew": {
                "abv": 0.0, "style": "mixer", "sweetness": float(m["sweet"]), "body": max(0.0, float(m["body"])),
                "aroma_notes": [m["note"]], "vessel": "bottle", "bottle": "glass", "aged_hours": 0.0,
            },
            "ihh:lore": [f"{m['name']}：{m['note']}，是调酒台与气泡水的好搭档。"],
            "ihh:interaction_cue": {"sensory_prompt": f"{m['name']}入口冰爽，{m['note']}，气泡感 {m['fizz']}。", "on_eat_say": f"{m['note']}，单喝也很清爽！"},
        }
        defs.append(_pack_def(iid, comps))
    return defs, mixer_item_map


# ---------------------------------------------------------------------------
# Dishes & tonic soups
# ---------------------------------------------------------------------------


def _primary_food_tag(cat: str, ref_tags: list[str]) -> str:
    if "food:tonic" in ref_tags or cat == "herb_tonic":
        return "food:tonic"
    if cat == "meat":
        return "food:meat"
    if cat == "seafood":
        return "food:seafood"
    if "egg" in ref_tags or cat == "egg_dairy":
        return "food:egg" if "egg" in ref_tags else "food:dairy"
    if cat in ("vegetable", "mushroom"):
        return "food:veg"
    if cat == "fruit":
        return "food:fruit"
    if cat == "staple":
        return "food:grain"
    return "food:veg"


def build_dish_items(raw_index: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    defs: list[dict] = []
    kc_recipes: list[dict] = []
    shapeless_recipes: list[dict] = []

    for spec in sd.DISH_SPECS:
        ing_ids = list(spec.get("ing_ids", []))
        profiles: list[dict] = list(spec.get("custom_profiles") or [])
        if not profiles:
            profiles = [{"id": iid} for iid in ing_ids]
        seasonings = list(spec.get("seasonings") or [])
        heat = spec.get("heat", "medium")
        dur = spec.get("duration_sec")
        res = fm.score_dish(
            profiles,
            method=spec["method"],
            seasonings=seasonings,
            heat=heat,
            duration_sec=dur,
            custom_name=spec["name"],
        )
        is_drink = spec.get("category") == "drink" or spec.get("category") == "drink"
        pk = dict(res["pk"])
        effects = _effects(spec.get("effect_keys"))
        effect_keys = spec.get("effect_keys") or []
        is_tonic_soup = ("food:tonic_soup" in spec["extra_tags"]) or any(k in effect_keys for k in ("herbal_tonic", "qi_blood_warm", "spleen_care", "throat_soothe"))
        if is_tonic_soup and pk.get("thermal") in ("hot", "warm"):
            pk["warm_comfort"] = max(float(pk.get("warm_comfort", 0.0)), 0.45)
        if pk.get("thermal") == "hot" and pk.get("warm_comfort", 0) < 0.4 and ("food:soup" in spec["extra_tags"] or "food:tonic_soup" in spec["extra_tags"]):
            pk["warm_comfort"] = 0.45

        food = _food(pk.get("satiety", 0.15), drink=is_drink)
        pk["satiety"] = food["nutrition"]

        tags = list(spec["extra_tags"])
        if is_drink:
            tags.extend(["drink:beverage"])
        if res["six_flavor"]["sweet"] >= 50 and ("food:soup" in tags or "food:fruit" in tags or is_drink) and "food:sweet" not in tags:
            tags.append("food:sweet")
        tags = _dedup_list(tags)

        six = res["six_flavor"]
        fp = {k: six[k] for k in fm.SIX_FLAVORS}
        fp.update({
            "subtitle": res["subtitle"],
            "score": float(res["score"]),
            "temperature_c": float(res["temperature_c"]),
            "texture": res["texture"],
        })

        lore = list(spec["lore"]) + [f"{res['method_name']} · {res['subtitle']}"]
        item_id = f"ihh:{spec['item_id']}"
        comps = {
            "ihh:item_name": spec["name"],
            "ihh:max_stack_size": 8 if is_drink else 16,
            "ihh:tags": tags,
            "ihh:flavor_profile": fp,
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=is_drink),
            "ihh:pharma": {"pk": pk, "direct_effects": effects, "antidote": []},
            "ihh:mood_effects": res["mood_effects"],
            "ihh:interaction_cue": {"sensory_prompt": res["sensory_prompt"], "on_eat_say": spec["on_eat_say"]},
            "ihh:lore": lore,
            "ihh:perishable": {"shelf_life_hours": 24.0 if spec["method"] == "cold_toss" else 48.0, "fridge_mult": 3.0, "spoils_to": None},
        }
        defs.append(_pack_def(item_id, comps))

        recipe_category = "drink" if is_drink else "food"
        if spec["recipe_type"] == "special":
            # kitchen_cook: tags for main categories + concrete signature item(s), no duplicate dicts
            ing_entries: list[dict] = []
            added_tags: set[str] = set()
            for idx, iid in enumerate(ing_ids):
                full = f"ihh:{iid}"
                info = raw_index.get(full) or {}
                cat = info.get("category") or (sd.REF_INGREDIENTS.get(iid) or {}).get("category", "vegetable")
                ref_tags = (sd.REF_INGREDIENTS.get(iid) or {}).get("tags", [])
                ptag = _primary_food_tag(cat, ref_tags)
                if idx < 2 and ptag not in added_tags:
                    ing_entries.append({"tag": ptag, "count": 1})
                    added_tags.add(ptag)
                else:
                    ing_entries.append({"item": full, "count": 1})
            if not ing_entries:
                ing_entries = [{"tag": "food:veg", "count": 1}]
            # Ensure tonic soups match food:tonic tag as well
            if "food:tonic_soup" in tags and all(e.get("tag") != "food:tonic" for e in ing_entries):
                ing_entries.insert(1 if len(ing_entries) > 1 else len(ing_entries), {"tag": "food:tonic", "count": 1})
            ing_entries = _dedup_ingredients(ing_entries)

            params: dict[str, Any] = {
                "method": spec["method"],
                "dish_name": spec["name"],
                "ingredient_ids": ing_ids,
                "seasonings": seasonings,
                "heat": heat,
                "direct_effects": effects,
            }
            if dur is not None:
                params["duration_sec"] = dur
            kc_recipes.append({
                "recipe_id": f"ihh:cook_{spec['item_id']}",
                "type": "ihh:special",
                "special_kind": "kitchen_cook",
                "name": f"烹制{spec['name']}",
                "category": recipe_category,
                "ingredients": ing_entries,
                "result": {"item_id": item_id, "count": 1},
                "params": params,
            })
        else:
            # shapeless: specific item ingredients (all defined raw items)
            if spec["item_id"] == "longjing_green_tea_drink":
                sl_ings = [{"item": "ihh:tea_leaves", "count": 1}, {"item": "ihh:seas_water", "count": 1}]
            else:
                sl_ings = [{"item": f"ihh:{iid}", "count": 1} for iid in ing_ids]
                if spec["item_id"] == "strawberry_jam_jar":
                    sl_ings = [{"item": "ihh:strawberry", "count": 2}, {"item": "ihh:seas_rock_sugar", "count": 1}]
            shapeless_recipes.append({
                "recipe_id": f"ihh:mix_{spec['item_id']}",
                "type": "ihh:shapeless",
                "name": spec["name"],
                "category": recipe_category,
                "ingredients": _dedup_ingredients(sl_ings),
                "result": {"item_id": item_id, "count": 1},
            })

    return defs, kc_recipes + shapeless_recipes


# ---------------------------------------------------------------------------
# Bakery
# ---------------------------------------------------------------------------


def build_bakery_items() -> tuple[list[dict], list[dict]]:
    defs: list[dict] = []
    recipes: list[dict] = []
    for spec in sd.BAKERY_SPECS:
        res = fm.evaluate_baked_item(
            spec["dough_type"],
            spec["shape"],
            list(spec["filling_ids"]),
            flour=spec.get("flour", "mid_gluten"),
            yeast=spec.get("yeast", "dry_yeast"),
            dough_color=spec.get("dough_color", "plain"),
            proof_ratio=spec.get("proof_ratio", 1.0),
            cook_method=spec.get("cook_method", "steam"),
            custom_name=spec["name"],
        )
        pk = dict(res["pk"])
        food = _food(pk["satiety"])
        pk["satiety"] = food["nutrition"]
        tx = res["six_texture"]

        sweet_fill = any((sd.REF_FILLINGS.get(fid) or {}).get("group") == "sweet" for fid in spec["filling_ids"]) or spec["item_id"] in ("hk_lava_toast", "sweet_qu_mantou")
        sour_est = 16.0 if spec.get("yeast") == "wild_brett" else 3.0
        fl = {
            "sour": sour_est, "sweet": round(_clamp(15.0 + pk["sugar"] * 1.3, 10.0, 85.0), 1),
            "bitter": 2.0, "spicy": 0.0, "salty": 6.0 if sweet_fill else 22.0, "umami": tx["umami"],
        }
        dom_axis = max(fm.SIX_TEXTURES, key=lambda k: tx[k])
        axis_word = {"chew": "筋道耐嚼", "fluff": "蓬松暄软", "juicy": "爆汁多汁", "umami": "鲜香味浓", "wheat_aroma": "麦香浓郁", "crisp": "酥脆掉渣"}[dom_axis]
        d_short = sd.REF_DOUGH_TYPES[spec["dough_type"]]["name"].split("（")[0]
        subtitle = f"{d_short}·{axis_word}"
        temp_c = float(sd.REF_WHEAT_COOK_METHODS[spec["cook_method"]]["tempC"])
        texture_desc = f"外皮{('酥脆' if tx['crisp'] >= 45 else '柔软')}、内里{('蓬松暄软' if tx['fluff'] >= 65 else '柔韧有嚼劲')}，{'汁水充盈' if tx['juicy'] >= 60 else '麦香扎实'}"

        tags = ["food:bakery", "food:grain"]
        if sweet_fill:
            tags.append("food:sweet")
        if spec["dough_type"] == "brioche_dough" or spec["item_id"] in ("hk_lava_toast", "custard_lava_bun"):
            tags.append("food:dairy")

        comps = {
            "ihh:item_name": spec["name"],
            "ihh:max_stack_size": 16,
            "ihh:tags": _dedup_list(tags),
            "ihh:dough": {
                "dough_type": res["dough_info"]["dough_type"],
                "flour": res["dough_info"]["flour"],
                "yeast": res["dough_info"]["yeast"],
                "dough_color": res["dough_info"]["dough_color"],
                "proof_ratio": res["dough_info"]["proof_ratio"],
                "shape": res["dough_info"]["shape"],
            },
            "ihh:flavor_profile": _flavor_profile(
                {k: v for k, v in fl.items()}, scale=1.0, subtitle=subtitle, score=float(res["score"]),
                temperature_c=temp_c, texture=texture_desc, extra={"texture_axes": tx},
            ),
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=False),
            "ihh:pharma": {"pk": pk, "direct_effects": [], "antidote": []},
            "ihh:mood_effects": res["mood_effects"],
            "ihh:interaction_cue": {"sensory_prompt": res["sensory_prompt"], "on_eat_say": spec["on_eat_say"]},
            "ihh:lore": list(spec["lore"]) + [f"{spec['name']} · {axis_word}（工艺 {res['score']:.0f}）"],
            "ihh:perishable": {"shelf_life_hours": 72.0 if sd.REF_SHAPES[spec["shape"]].get("kind") == "bread" else 36.0, "fridge_mult": 3.0, "spoils_to": None},
        }
        defs.append(_pack_def(f"ihh:{spec['item_id']}", comps))

        # Recipe ingredients: food:flour + food:yeast + up to 2 specific filling items
        ing_entries: list[dict] = [{"tag": "food:flour", "count": 1}, {"tag": "food:yeast", "count": 1}]
        seen_items: set[str] = set()
        for fid in spec["filling_ids"]:
            mapped = sd.BAKERY_EXTRA_ING_ITEMS.get(fid)
            if mapped and mapped not in seen_items:
                ing_entries.append({"item": mapped, "count": 1})
                seen_items.add(mapped)
            if len(ing_entries) >= 4:
                break
        # Also ensure explicit custom ingredient hints when not already represented
        for hint in spec.get("ing_ingredients") or []:
            if len(ing_entries) >= 4:
                break
            if "item" in hint and hint["item"] not in seen_items:
                ing_entries.append({"item": hint["item"], "count": 1})
                seen_items.add(hint["item"])

        params = {
            "dough_type": spec["dough_type"],
            "shape": spec["shape"],
            "flour": spec.get("flour", "mid_gluten"),
            "yeast": spec.get("yeast", "dry_yeast"),
            "dough_color": spec.get("dough_color", "plain"),
            "proof_ratio": spec.get("proof_ratio", 1.0),
            "cook_method": spec.get("cook_method", "steam"),
            "filling_ids": list(spec["filling_ids"]),
            "custom_name": spec["name"],
        }
        recipes.append({
            "recipe_id": f"ihh:bake_{spec['item_id']}",
            "type": "ihh:special",
            "special_kind": "bakery",
            "name": f"面点·{spec['name']}",
            "category": "food",
            "ingredients": ing_entries,
            "result": {"item_id": f"ihh:{spec['item_id']}", "count": 1},
            "params": params,
        })
    return defs, recipes


# ---------------------------------------------------------------------------
# Brews, spirits, cocktails
# ---------------------------------------------------------------------------


def _brew_material_profiles(mat_ids: list[str]) -> list[dict]:
    out: list[dict] = []
    for mid in mat_ids:
        m = sd.REF_BREW_MATERIALS[mid]
        out.append({
            "name": m["name"], "sugar_brix": float(m["sugarBrix"]), "acid": float(m["acid"]),
            "bitter": float(m["bitter"]), "body": float(m["body"]),
            "aroma_note": m["aromaNote"], "tags": list(m.get("tags") or []),
        })
    return out


def _brew_ingredient_tags(spec: dict) -> list[dict]:
    style = spec["style"]
    tags: list[dict] = []
    if style == "craft_beer":
        tags = [{"tag": "food:grain", "count": 1}, {"tag": "food:yeast", "count": 1}]
    elif style == "chinese_brew":
        tags = [{"tag": "food:grain", "count": 1}, {"tag": "food:yeast", "count": 1}]
        if spec["item_id"] == "chenpi_herbal_liqueur":
            tags.append({"tag": "food:tonic", "count": 1})
    elif style == "spirits":
        first = "food:fruit" if any(m in ("cabernet", "riesling", "blue_agave") for m in spec["mat_ids"]) else "food:grain"
        tags = [{"tag": first, "count": 1}, {"tag": "food:yeast", "count": 1}]
    else:
        tags = [{"tag": "food:fruit", "count": 1}, {"tag": "food:yeast", "count": 1}]
        if spec["item_id"] in ("osmanthus_mead", "sweet_green_plum_wine"):
            tags.append({"tag": "food:sweet", "count": 1})
    return tags


def build_brew_and_spirit_items() -> tuple[list[dict], list[dict]]:
    defs: list[dict] = []
    recipes: list[dict] = []
    for spec in sd.BREW_SPECS + sd.SPIRIT_SPECS:
        res = fm.brew_drink_profile(
            _brew_material_profiles(spec["mat_ids"]),
            style=spec["style"],
            yeast=spec["yeast"],
            vessel=spec["vessel"],
            duration_ratio=spec["duration_ratio"],
            aged_hours=spec["aged_hours"],
            custom_name=spec["name"],
        )
        pk = dict(res["pk"])
        food = _food(pk["satiety"], drink=True)
        pk["satiety"] = food["nutrition"]

        tags = list(spec.get("tags") or [])
        if spec["style"] == "spirits":
            tags.append("drink:spirit")
            tags.append("drink:liquor")
        if float(res["abv"]) > 0.0:
            tags.append("drink:alcoholic")
        tags = _dedup_list(tags)

        fp = {
            "sour": float(res["acid"]), "sweet": float(res["sweetness"]), "bitter": float(res["bitter"]),
            "spicy": round(min(36.0, float(res["abv"]) * 0.55), 1) if spec["style"] == "spirits" else 0.0,
            "salty": 0.0, "umami": round(min(30.0, float(res["body"]) * 0.25), 1),
            "subtitle": res["aroma_notes"][0] if res["aroma_notes"] else "醇厚酒体",
            "score": 88.0 if spec["style"] == "spirits" else 85.0,
            "temperature_c": 18.0 if spec["style"] == "spirits" else 8.0,
            "texture": "酒体醇厚圆润，入喉温热绵长" if spec["style"] == "spirits" else "酒体顺滑，果香与气泡在舌尖轻盈跳跃",
        }
        effects = _effects(spec.get("effect_keys"))
        item_id = f"ihh:{spec['item_id']}"
        comps = {
            "ihh:item_name": spec["name"],
            "ihh:max_stack_size": 8,
            "ihh:tags": tags,
            "ihh:brew": {
                "abv": float(res["abv"]), "style": res["style"], "sweetness": float(res["sweetness"]),
                "body": float(res["body"]), "aroma_notes": list(res["aroma_notes"]),
                "vessel": res["vessel"], "bottle": spec["bottle"], "aged_hours": float(spec["aged_hours"]),
            },
            "ihh:flavor_profile": fp,
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=True),
            "ihh:pharma": {"pk": pk, "direct_effects": effects, "antidote": []},
            "ihh:mood_effects": res["mood_effects"],
            "ihh:interaction_cue": {"sensory_prompt": res["sensory_prompt"], "on_eat_say": spec["on_eat_say"]},
            "ihh:lore": list(spec["lore"]),
        }
        defs.append(_pack_def(item_id, comps))

        params = {
            "style": spec["style"],
            "yeast": spec["yeast"],
            "vessel": spec["vessel"],
            "duration_ratio": spec["duration_ratio"],
            "aged_hours": spec["aged_hours"],
            "materials": _brew_material_profiles(spec["mat_ids"]),
            "custom_name": spec["name"],
        }
        recipes.append({
            "recipe_id": f"ihh:brew_{spec['item_id']}",
            "type": "ihh:special",
            "special_kind": "brew_ferment",
            "name": f"酿造{spec['name']}",
            "category": "drink",
            "ingredients": _brew_ingredient_tags(spec),
            "result": {"item_id": item_id, "count": 1},
            "params": params,
        })
    return defs, recipes


def build_cocktail_items(mixer_item_map: dict[str, str]) -> tuple[list[dict], list[dict]]:
    defs: list[dict] = []
    recipes: list[dict] = []
    for spec in sd.COCKTAIL_SPECS:
        base_profile = dict(spec["custom_base"]) if spec.get("custom_base") else dict(fm.BASE_SPIRITS[spec["base_ref"]])
        if spec.get("custom_mixers"):
            mixers = [dict(m) for m in spec["custom_mixers"]]
        else:
            mixers = [dict(fm.MIXERS[mid]) for mid in spec["mixer_ids"]]

        res = fm.mix_cocktail(base_profile, mixers, technique=spec["technique"], custom_name=spec["name"])
        pk = dict(res["pk"])
        food = _food(pk.get("satiety", 0.03), drink=True)
        pk["satiety"] = food["nutrition"]

        abv = float(res["abv"])
        tags = ["drink:cocktail"] if abv > 0.0 else ["drink:mocktail", "food:sweet"]
        if abv > 0.0:
            tags.append("drink:alcoholic")
        tags.append("drink:beverage")

        subtitle = "冰爽气泡·酸甜平衡" if abv == 0.0 else ("绵密泡沫·酸甜微醺" if res["foam"] else "冰冽气泡·醇厚微醺")
        fp = {
            "sour": float(res["acid"]), "sweet": float(res["sweet"]), "bitter": float(res["bitter"]),
            "spicy": 0.0, "salty": 0.0, "umami": 0.0,
            "subtitle": subtitle, "score": 86.0, "temperature_c": 4.0,
            "texture": "顶部绵密泡沫，酒液冰爽顺滑" if res["foam"] else ("气泡细密跳跃，清冽爽口" if res["fizz"] >= 40 else "酒液丝滑清冽"),
        }
        item_id = f"ihh:{spec['item_id']}"
        comps = {
            "ihh:item_name": spec["name"],
            "ihh:max_stack_size": 8,
            "ihh:tags": _dedup_list(tags),
            "ihh:brew": {
                "abv": abv, "style": "cocktail" if abv > 0.0 else "mocktail",
                "sweetness": float(res["sweet"]), "body": float(res["body"]),
                "aroma_notes": list(res["aroma_notes"]),
                "vessel": "highball" if res["fizz"] >= 40 else "rocks", "bottle": "glass", "aged_hours": 0.0,
            },
            "ihh:flavor_profile": fp,
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=True),
            "ihh:pharma": {"pk": pk, "direct_effects": [], "antidote": []},
            "ihh:mood_effects": res["mood_effects"],
            "ihh:interaction_cue": {"sensory_prompt": res["sensory_prompt"], "on_eat_say": spec["on_eat_say"]},
            "ihh:lore": list(spec["lore"]),
        }
        defs.append(_pack_def(item_id, comps))

        # Recipe ingredients: 1 base slot + len(mixers) distinct mixer slots (each count=1), matching params lengths.
        first_ing: dict = {"item": spec["base_item"], "count": 1} if spec.get("base_item") else {"tag": "food:fruit", "count": 1}
        if spec["item_id"] == "gin_tonic_cocktail":
            first_ing = {"tag": "drink:spirit", "count": 1}
        ing_entries: list[dict] = [first_ing]
        if spec.get("mixer_items"):
            for mi in spec["mixer_items"]:
                ing_entries.append({"item": mi, "count": 1})
        else:
            # Use specific mixer items so every slot maps 1:1 to a mixer_profile and dicts never repeat.
            # For gin_tonic keep the single 'drink:mixer' tag slot (count matches 1 mixer profile).
            if spec["item_id"] == "gin_tonic_cocktail":
                ing_entries.append({"tag": "drink:mixer", "count": 1})
            else:
                for mid in spec["mixer_ids"]:
                    ing_entries.append({"item": mixer_item_map[mid], "count": 1})
        assert len(ing_entries) == 1 + len(mixers), f"cocktail ingredient/profile length mismatch on {item_id}"

        params = {
            "base_profile": {k: v for k, v in base_profile.items() if k != "id"},
            "mixer_profiles": mixers,
            "technique": spec["technique"],
            "custom_name": spec["name"],
        }
        recipes.append({
            "recipe_id": f"ihh:shake_{spec['item_id']}",
            "type": "ihh:special",
            "special_kind": "cocktail_mix",
            "name": f"调制{spec['name']}",
            "category": "drink",
            "ingredients": ing_entries,
            "result": {"item_id": item_id, "count": 1},
            "params": params,
        })
    return defs, recipes


# ---------------------------------------------------------------------------
# Curios, wardrobe, aura, tools & mints, remaining shapeless recipes
# ---------------------------------------------------------------------------


def build_curios_wardrobe_aura() -> list[dict]:
    defs: list[dict] = []
    for cid, name, slot, charm, calm_v, lore in sd.CURIOS_SPECS:
        mods = [
            {"attribute": "charm", "operation": "add", "amount": float(charm), "slot": slot},
            {"attribute": "calm", "operation": "add", "amount": float(calm_v), "slot": slot},
        ]
        comps = {
            "ihh:item_name": name,
            "ihh:max_stack_size": 1,
            "ihh:equippable": {"slot": slot},
            "ihh:attribute_modifiers": mods,
            "ihh:curios": {"cosmetic_allowed": True},
            "ihh:tags": ["curio:accessory", f"curio:{slot}"],
            "ihh:lore": [lore],
            "ihh:rarity": "uncommon" if charm >= 0.09 else "common",
        }
        defs.append(_pack_def(f"ihh:{cid}", comps))

    for wid, name, slot, layer, group, excl, clo, waterproof, windproof, lore in sd.WARDROBE_SPECS:
        comps = {
            "ihh:item_name": name,
            "ihh:max_stack_size": 1,
            "ihh:equippable": {"slot": slot},
            "ihh:wardrobe_layer": {"layer": int(layer), "group": group, "exclusive_group": excl},
            "ihh:thermal_insulation": {"clo": float(clo), "waterproof": float(waterproof), "windproof": float(windproof)},
            "ihh:tags": ["wardrobe:clothing", slot],
            "ihh:lore": [lore],
        }
        defs.append(_pack_def(f"ihh:{wid}", comps))

    for spec in sd.AURA_SPECS:
        comps = {
            "ihh:item_name": spec["name"],
            "ihh:max_stack_size": 16,
            "ihh:placed_slot": "",
            "ihh:mood_aura": {
                "group": spec["group"],
                "effect_id": spec["effect_id"],
                "name": spec["name"],
                "icon": spec["icon"],
                "category": "positive",
                "cue": spec["cue"],
                "strength": float(spec["strength"]),
                "duration_sec": float(spec["duration_sec"]),
                "modifiers": dict(spec["modifiers"]),
            },
            "ihh:tags": ["furniture:decor", "furniture:aura"],
            "ihh:lore": [spec["lore"]],
        }
        # Aura ornaments are NOT food and MUST NOT carry ihh:food / ihh:pharma.
        assert "ihh:food" not in comps and "ihh:pharma" not in comps
        defs.append(_pack_def(f"ihh:{spec['item_id']}", comps))
    return defs


def build_tools_and_mints() -> tuple[list[dict], list[dict]]:
    defs: list[dict] = []
    recipes: list[dict] = []

    for t in sd.TOOLS_SPECS:
        item_id = f"ihh:{t['item_id']}"
        comps = {
            "ihh:item_name": t["name"],
            "ihh:max_stack_size": 1,
            "ihh:max_damage": int(t["max_damage"]),
            "ihh:damage": 0,
            "ihh:tool": {
                "default_mining_speed": 1.0, "rules": [], "durability_cost": int(t["durability_cost"]), "tool_kind": "kitchen",
            },
            "ihh:repairable": {"materials": [dict(m) for m in t["repair_materials"]]},
            "ihh:tags": ["tool:kitchen"],
            "ihh:lore": list(t["lore"]),
        }
        defs.append(_pack_def(item_id, comps))

    for m in sd.MINT_SPECS:
        item_id = f"ihh:{m['item_id']}"
        food = _food(0.02)
        pk = {
            "satiety": food["nutrition"], "sugar": 7.5, "hydration": 0.02,
            "spice": 0.0, "warm_comfort": 0.0, "thermal": "none", "cold_shock": 0.25,
        }
        pk.update(m["pk_extra"])
        pk["satiety"] = food["nutrition"]
        fl = m["flavor"]
        comps = {
            "ihh:item_name": m["name"],
            "ihh:max_stack_size": 32,
            "ihh:tags": ["food:sweet", "food:mint"],
            "ihh:flavor_profile": _flavor_profile(fl, scale=1.6, subtitle="清清凉凉·薄荷回甘", score=80.0, temperature_c=22.0, texture="圆润硬糖在舌尖慢慢化开"),
            "ihh:food": food,
            "ihh:consumable": _consumable(drink=False),
            "ihh:pharma": {"pk": pk, "direct_effects": _effects([m["effect_key"]]), "antidote": []},
            "ihh:use_cooldown": {"seconds": float(m["cooldown"]), "cooldown_group": None},
            "ihh:mood_effects": {"approach_delta": 0.02, "care_delta": 0.01, "calm": 0.12, "comfort": 0.1},
            "ihh:interaction_cue": {"sensory_prompt": f"{m['name']}入口清冽，{fl['sweet']}甜润在舌尖化开，余味是通透的薄荷凉气。", "on_eat_say": m["on_eat_say"]},
            "ihh:lore": list(m["lore"]),
        }
        defs.append(_pack_def(item_id, comps))
        recipes.append({
            "recipe_id": f"ihh:mix_{m['item_id']}",
            "type": "ihh:shapeless",
            "name": m["name"],
            "category": "food",
            "ingredients": [{"item": "ihh:mint", "count": 1}, {"item": "ihh:seas_sugar", "count": 1}] if m["item_id"] == "mint_candy_cool" else [{"item": "ihh:mint", "count": 1}, {"item": "ihh:peach", "count": 1}],
            "result": {"item_id": item_id, "count": 1},
        })

    # Wooden tool assembly shapeless recipes (inputs never duplicate the same dict)
    wooden_sl = [
        ("wooden_spatula_craft", "原木锅铲", "ihh:wooden_spatula", [{"item": "ihh:bamboo_stick", "count": 2}]),
        ("wooden_ladle_craft", "木汤勺", "ihh:wooden_ladle", [{"item": "ihh:bamboo_stick", "count": 1}, {"item": "ihh:wooden_plank", "count": 1}]),
        ("wooden_knife_craft", "硬木刀坯", "ihh:wooden_knife", [{"item": "ihh:wooden_plank", "count": 2}]),
        ("simple_syrup_craft", "手工冰糖浆", "ihh:mix_simple_syrup", [{"item": "ihh:seas_sugar", "count": 2}, {"item": "ihh:seas_water", "count": 1}]),
        ("osmanthus_syrup_craft", "金桂花蜜调酱", "ihh:mix_osmanthus_syrup", [{"item": "ihh:osmanthus", "count": 1}, {"item": "ihh:seas_honey", "count": 1}]),
        ("stockpot_craft", "不锈钢汤锅简易组装", "ihh:iron_stockpot", [{"tag": "material:metal", "count": 2}]),
    ]
    for rid_suffix, cname, res_id, ings in wooden_sl:
        recipes.append({
            "recipe_id": f"ihh:{rid_suffix}",
            "type": "ihh:shapeless",
            "name": cname,
            "category": "tool" if "tool" not in comps and res_id in ("ihh:wooden_spatula", "ihh:wooden_ladle", "ihh:wooden_knife", "ihh:iron_stockpot") else "drink",
            "ingredients": ings,
            "result": {"item_id": res_id, "count": 1},
        })

    # Repair recipes: 2 identical-item tool slots each count=1, matched against distinct stack refs.
    for tool_id in ("chef_knife", "carbon_steel_wok"):
        recipes.append({
            "recipe_id": f"ihh:repair_{tool_id}",
            "type": "ihh:special",
            "special_kind": "repair",
            "name": f"修复厨具（两件合并保养）·{tool_id}",
            "category": "tool",
            "ingredients": [{"item": f"ihh:{tool_id}", "count": 1}, {"item": f"ihh:{tool_id}", "count": 1}],
            "result": {"item_id": f"ihh:{tool_id}", "count": 1},
            "params": {"repair_target": f"ihh:{tool_id}", "repair_mode": "pair"},
        })

    # smithing_transform recipes (base + addition tag material:metal, optional template omitted)
    smithing_recipes = [
        {"recipe_id": "ihh:smith_carbon_steel_wok", "type": "ihh:smithing_transform", "name": "锻造碳钢铁锅", "category": "tool",
         "base": {"item": "ihh:wooden_spatula"}, "addition": {"tag": "material:metal"},
         "result": {"item_id": "ihh:carbon_steel_wok", "count": 1}},
        {"recipe_id": "ihh:smith_chef_knife", "type": "ihh:smithing_transform", "name": "锻造主厨菜刀", "category": "tool",
         "base": {"item": "ihh:wooden_knife"}, "addition": {"tag": "material:metal"},
         "result": {"item_id": "ihh:chef_knife", "count": 1}},
        {"recipe_id": "ihh:smith_cast_iron_skillet", "type": "ihh:smithing_transform", "name": "锻造铸铁煎锅", "category": "tool",
         "base": {"item": "ihh:wooden_ladle"}, "addition": {"tag": "material:metal"},
         "result": {"item_id": "ihh:cast_iron_skillet", "count": 1}},
    ]
    return defs, recipes, smithing_recipes


# ---------------------------------------------------------------------------
# Main pack assembly, self-checks, and deterministic file output
# ---------------------------------------------------------------------------


def build_all() -> tuple[dict[str, list[dict]], list[dict], dict[str, list[dict]], dict[str, Any]]:
    raw_defs, raw_index = build_raw_items()
    sea_defs = build_seasoning_items()
    mix_defs, mixer_item_map = build_mixer_items()
    dish_defs, dish_recipes = build_dish_items(raw_index)
    bakery_defs, bakery_recipes = build_bakery_items()
    brew_defs, brew_recipes = build_brew_and_spirit_items()
    cocktail_defs, cocktail_recipes = build_cocktail_items(mixer_item_map)
    lifestyle_defs = build_curios_wardrobe_aura()
    tool_defs, tool_misc_recipes, smithing_recipes = build_tools_and_mints()

    groups: dict[str, list[dict]] = {
        "ingredients": raw_defs,
        "seasonings": sea_defs,
        "dishes": dish_defs,
        "bakery": bakery_defs,
        "brews": brew_defs,
        "cocktails": cocktail_defs + mix_defs,
        "lifestyle": lifestyle_defs,
        "tools": tool_defs,
    }

    all_defs = [d for g in groups.values() for d in g]
    ids = [d["item_id"] for d in all_defs]
    assert len(ids) == len(set(ids)), f"Duplicate item_ids detected: {[x for x in set(ids) if ids.count(x) > 1]}"

    registry = ItemComponentRegistry()
    for d in all_defs:
        registry.register(ItemDefinition.from_dict(d))

    # Tags derived from ihh:tags (auto-indexed by register()) plus tag JSON entries
    tag_map: dict[str, set[str]] = {}
    for d in all_defs:
        for tg in d["default_components"].get("ihh:tags") or []:
            tag_map.setdefault(tg, set()).add(d["item_id"])

    # Verify required tag pools and counts
    assert len(tag_map.get("food:sweet", set())) >= 20, "food:sweet must cover >= 20 items"
    required_nonempty_tags = [
        "food:meat", "food:veg", "food:vegetable", "food:egg", "food:dairy", "food:fruit", "food:grain",
        "food:flour", "food:yeast", "food:tonic", "food:herb", "food:seafood", "food:tea", "food:seasoning",
        "material:metal", "material:wood", "drink:spirit", "drink:mixer", "drink:brew_fruit", "drink:brew_grain",
        "tool:kitchen",
    ]
    for tg in required_nonempty_tags:
        assert tag_map.get(tg), f"Required tag {tg} is empty"

    # Tag JSON: one entry per tag with explicit sorted values, plus a composite tag demonstrating '#' tag refs
    # (placed after base tags so load_directory's # expansion sees populated buckets).
    tag_entries = [{"tag": tg, "values": sorted(tag_map[tg])} for tg in sorted(tag_map.keys())]
    tag_entries.append({
        "tag": "food:sweet_or_fruity",
        "values": ["#food:sweet", "#drink:mixer"],
    })
    tag_doc = {"tags": tag_entries}

    # Recipe pools
    kc_recipes = [r for r in dish_recipes if r.get("type") == "ihh:special"]
    sl_from_dishes = [r for r in dish_recipes if r.get("type") == "ihh:shapeless"]
    extra_sl = [r for r in tool_misc_recipes if r.get("type") == "ihh:shapeless"]
    repair_recipes = [r for r in tool_misc_recipes if r.get("type") == "ihh:special"]
    all_shapeless = sl_from_dishes + extra_sl
    all_special = kc_recipes + bakery_recipes + brew_recipes + cocktail_recipes + repair_recipes
    all_smithing = smithing_recipes
    all_recipes = all_shapeless + all_special + all_smithing

    recipe_ids = [r["recipe_id"] for r in all_recipes]
    assert len(recipe_ids) == len(set(recipe_ids)), "Duplicate recipe_id detected"

    # Category & kind scale assertions
    assert len(all_defs) >= 170, f"Expected >=170 definitions, got {len(all_defs)}"
    assert len(all_recipes) >= 58, f"Expected >=58 recipes, got {len(all_recipes)}"
    assert len(all_shapeless) >= 22, f"Expected >=22 shapeless recipes, got {len(all_shapeless)}"
    assert len(all_special) >= 32, f"Expected >=32 special recipes, got {len(all_special)}"
    by_kind: dict[str, int] = {}
    for r in all_special:
        by_kind[r["special_kind"]] = by_kind.get(r["special_kind"], 0) + 1
    assert by_kind.get("kitchen_cook", 0) >= 14
    assert by_kind.get("bakery", 0) >= 6
    assert by_kind.get("brew_ferment", 0) >= 5
    assert by_kind.get("cocktail_mix", 0) >= 4
    assert by_kind.get("repair", 0) == 2
    assert len(all_smithing) >= 3

    # Every result.item_id in registry, and every referenced tag non-empty in registry.
    id_set = set(ids)
    for r in all_recipes:
        assert r["result"]["item_id"] in id_set, f"Recipe {r['recipe_id']} result not in registry: {r['result']['item_id']}"
        refs_to_check = list(r.get("ingredients") or [])
        for sk in ("base", "addition", "template"):
            if isinstance(r.get(sk), dict):
                refs_to_check.append(r[sk])
        seen_local: set[str] = set()
        for spec in refs_to_check:
            if "item" in spec:
                assert spec["item"] in id_set, f"Recipe {r['recipe_id']} ingredient item {spec['item']} not defined"
            if "tag" in spec:
                tg = spec["tag"]
                found = registry.items_in_tag(tg)
                assert found and all(x in id_set for x in found), f"Recipe {r['recipe_id']} tag {tg} resolves to empty/undefined items"

    # Curios / wardrobe / aura / tool checks
    curio_defs = [d for d in all_defs if (d["default_components"].get("ihh:equippable") or {}).get("slot") and not str(d["default_components"]["ihh:equippable"]["slot"]).startswith("wardrobe:")]
    slots = {d["default_components"]["ihh:equippable"]["slot"] for d in curio_defs}
    expected_slots = {"hairpin", "necklace", "earring", "ring", "bracelet", "thigh_ring", "anklet", "whale_tail", "brooch", "headband"}
    assert len(curio_defs) >= 12 and slots == expected_slots
    assert sum(1 for s in slots if s == "hairpin") >= 0
    assert sum(1 for d in curio_defs if d["default_components"]["ihh:equippable"]["slot"] == "hairpin") >= 2
    assert sum(1 for d in curio_defs if d["default_components"]["ihh:equippable"]["slot"] == "ring") >= 2

    ward_defs = [d for d in all_defs if str((d["default_components"].get("ihh:equippable") or {}).get("slot", "")).startswith("wardrobe:")]
    outer_excl = [d for d in ward_defs if d["default_components"]["ihh:equippable"]["slot"] == "wardrobe:outer" and (d["default_components"].get("ihh:wardrobe_layer") or {}).get("exclusive_group") == "outer"]
    assert len(ward_defs) >= 6 and len(outer_excl) >= 2
    assert any((d["default_components"].get("ihh:thermal_insulation") or {}).get("waterproof", 0) >= 0.9 for d in ward_defs)

    aura_defs = [d for d in all_defs if "ihh:mood_aura" in d["default_components"]]
    assert len(aura_defs) >= 6
    groups_seen = {d["default_components"]["ihh:mood_aura"]["group"] for d in aura_defs}
    assert len(groups_seen) >= 5
    sleep_auras = [d for d in aura_defs if d["default_components"]["ihh:mood_aura"]["group"] == "sleep_calm"]
    assert len({d["default_components"]["ihh:mood_aura"]["strength"] for d in sleep_auras}) >= 2
    assert all("ihh:food" not in d["default_components"] for d in aura_defs)

    tool_defs_list = [d for d in all_defs if "ihh:tool" in d["default_components"]]
    assert len(tool_defs_list) >= 4
    for td in tool_defs_list:
        comps = td["default_components"]
        assert "ihh:max_damage" in comps and "ihh:damage" in comps and "ihh:repairable" in comps
    assert "ihh:iron_ingot" in tag_map["material:metal"]
    assert len([d for d in all_defs if "ihh:use_cooldown" in d["default_components"]]) >= 1

    # Provenance scan across every component map (ItemDefinition already validated, double check recursively)
    forbidden = {"sender_id", "sender_name", "sender", "provenance", "received_at", "gift_time", "gifted_at", "from", "date", "time"}

    def _scan_keys(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                assert str(k).lower() not in forbidden, f"Forbidden provenance key {k} found"
                _scan_keys(v)
        elif isinstance(obj, list):
            for v in obj:
                _scan_keys(v)

    for d in all_defs:
        _scan_keys(d["default_components"])
        for k in d["default_components"]:
            assert k.startswith("ihh:")

    # Category breakdown for reporting
    tonic_soup_count = sum(1 for d in dish_defs if "food:tonic_soup" in (d["default_components"].get("ihh:tags") or []))
    stats = {
        "total_definitions": len(all_defs),
        "raw_ingredient_and_extra_items": len(raw_defs),
        "seasoning_items": len(sea_defs),
        "mixer_items": len(mix_defs),
        "cooked_and_shapeless_dish_items": len(dish_defs),
        "tonic_soup_and_dessert_items": tonic_soup_count,
        "bakery_items": len(bakery_defs),
        "brew_and_spirit_items": len(brew_defs),
        "cocktail_and_mocktail_items": len(cocktail_defs),
        "curios_items": len(curio_defs),
        "wardrobe_items": len(ward_defs),
        "aura_items": len(aura_defs),
        "tool_and_mint_items": len(tool_defs),
        "tags_count": len(tag_entries),
        "recipes_total": len(all_recipes),
        "shapeless": len(all_shapeless),
        "special": len(all_special),
        "special_by_kind": by_kind,
        "smithing_transform": len(all_smithing),
    }

    recipes_map = {
        "shapeless": all_shapeless,
        "special": all_special,
        "smithing_transform": all_smithing,
    }
    return groups, tag_entries, recipes_map, stats


def write_pack(out_root: Path | None = None) -> dict[str, Any]:
    out = Path(out_root) if out_root is not None else (_REPO_ROOT / "data" / "item_components")
    def_dir = out / "definitions"
    tag_dir = out / "tags"
    recipe_dir = out / "recipes"
    for d in (def_dir, tag_dir, recipe_dir):
        d.mkdir(parents=True, exist_ok=True)
    # Never create, modify or delete anything in data/item_components/curios/

    groups, tag_entries, recipes_map, stats = build_all()

    for key, filename in _DEF_FILES.items():
        payload = {"_credit": CREDIT, "definitions": groups[key]}
        (def_dir / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    tag_payload = {"tags": tag_entries}
    (tag_dir / _TAG_FILE).write_text(json.dumps(tag_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    file_key_map = {"shapeless": "shapeless", "special": "special", "smithing_transform": "smithing"}
    for key, filename in _RECIPE_FILES.items():
        src_key = next(k for k, v in file_key_map.items() if v == key)
        payload = {"recipes": recipes_map[src_key]}
        (recipe_dir / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return stats


def main() -> None:
    stats = write_pack()
    print("Food component datapack written successfully:")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

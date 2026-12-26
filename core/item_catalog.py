from __future__ import annotations

import copy
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .config_utils import call_llm_with_safe_fallback

# Hard contraband safety filter: strictly prohibit drugs, betel nut, cigarettes/tobacco, and violent weapons/explosives.
# Alcohol is EXPLICITLY permitted (with distinct tipsy / drunk / hangover physiological modeling).
_CONTRABAND_RE = re.compile(
    r"(?:"
    r"冰毒|海洛因|可卡因|大麻|鸦片|摇头丸|K粉|氯胺酮|麻古|芬太尼|致幻剂|LSD|毒品|违禁品|"
    r"槟榔|"
    r"香烟|香煙|抽烟|点烟|烟草|烤烟|雪茄|电子烟|烟弹|烟油|尼古丁|中华烟|芙蓉王|万宝路|"
    r"核弹|原子弹|氢弹|手榴弹|炸弹|炸药|TNT|C4|毒药|砒霜|氰化物"
    r")",
    re.I,
)

# Harmless whimsical/abstract objects allowed as inedible curiosities isolated in dimension_vault
_WHIMSICAL_INEDIBLE_RE = re.compile(
    r"(?:一坨代码|代码|bug|空气|赛博|电子|段子|表情包|摸鱼|回忆|梦境|星光|月光|愿望|"
    r"权限|之海|之树|元宇宙|泰伯利亚|矿石|矿脉|虚数|量子|碧蓝档案|索拉里斯|"
    r"星轨|蓝图|凭证|卡券|黑洞|宇宙|手机|电脑|键盘|鼠标|服务器|数据库|内存|的家)",
    re.I,
)

# Calibrated 4-class Pharmacokinetic specs (two-compartment oral absorption + zero/first-order + MEC cutoff)
PK_SPECS: dict[str, dict[str, Any]] = {
    "caffeine": {
        "model": "first_order",
        "half_life_h": 4.5,
        "mec": 12.0,       # <12mg below sensory awareness -> cleared cleanly
        "tmax_min": 28.0,
        "cap": 500.0,
    },
    "theanine": {
        "model": "first_order",
        "half_life_h": 2.5,
        "mec": 6.0,
        "tmax_min": 24.0,
        "cap": 400.0,
    },
    "alcohol": {
        "model": "zero_order",
        "rate_per_h": 8.5,  # Michaelis-Menten hepatic ADH linear clearance (ml pure ethanol/h)
        "mec": 1.5,
        "tmax_min": 20.0,
        "cap": 120.0,
    },
    "sugar": {
        "model": "glycemic_pulse",
        "half_life_h": 0.75,
        "mec": 4.0,
        "tmax_min": 20.0,
        "cap": 300.0,
    },
    "spice": {
        "model": "trp_transient",
        "half_life_h": 0.50,
        "mec": 0.20,
        "tmax_min": 8.0,
        "cap": 15.0,
    },
    "warm_comfort": {
        "model": "trp_transient",
        "half_life_h": 0.55,
        "mec": 0.20,
        "tmax_min": 10.0,
        "cap": 12.0,
    },
    "cold_shock": {
        "model": "trp_transient",
        "half_life_h": 0.45,
        "mec": 0.20,
        "tmax_min": 8.0,
        "cap": 12.0,
    },
}

# Backwards-compatible summary dict
SUBSTANCE_HALF_LIFE_HOURS: dict[str, float] = {
    k: float(sp.get("half_life_h") or 2.5) for k, sp in PK_SPECS.items()
}


def check_forbidden_contraband(text: str) -> tuple[bool, str]:
    """Return (is_forbidden, matched_term) for prohibited drugs/betel-nut/tobacco/explosives."""
    m = _CONTRABAND_RE.search(text or "")
    if m:
        return True, m.group(0)
    return False, ""


def _infer_namespace_and_tags(
    *,
    item_key: str,
    category: str,
    inedible: bool,
    phys_effects: dict[str, Any] | None = None,
    culinary_values: dict[str, float] | None = None,
    shelf_life_hours: float = 48.0,
    extra_tags: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Derive canonical Minecraft-style `namespace:id` & capability `#tags`."""
    cat = (category or "food").strip().lower()
    if cat in {"keepsake"}:
        ns_prefix = "curio"
    elif cat == "decor":
        ns_prefix = "decor"
    elif cat == "ingredient":
        ns_prefix = "ingredient"
    elif cat == "outfit":
        ns_prefix = "outfit"
    elif cat == "utility":
        ns_prefix = "util"
    else:
        ns_prefix = "food"
    ns_id = f"{ns_prefix}:{item_key}"

    tags: list[str] = []
    for t in extra_tags or []:
        s = str(t).strip().lower()
        if s and s not in tags:
            tags.append(s)

    if not inedible and cat in {"food", "drink", "ingredient"}:
        if cat == "drink" and "#drinkable" not in tags and "drinkable" not in tags:
            tags.append("#drinkable")
        elif cat == "food" and "#edible" not in tags and "edible" not in tags:
            tags.append("#edible")
        elif cat == "ingredient":
            # Raw dairy/honey/fruits can also be consumed directly; raw flour/salt require crafting
            if item_key not in {"flour", "sea_salt", "shell", "ribbon", "star_sand"}:
                tags.append("#drinkable" if float((phys_effects or {}).get("hydration", 0.0) or 0.0) >= 0.12 else "#edible")

    if cat in {"decor", "keepsake"} or inedible:
        tags.append("#placable")
        tags.append("#trashable")
    if cat == "decor":
        tags.append("#salvageable")
    if ns_prefix == "curio":
        tags.append("#curio")

    if shelf_life_hours <= 360.0 and cat in {"food", "drink", "ingredient"}:
        tags.append("#perishable")

    thermal = str((phys_effects or {}).get("thermal") or "none").strip().lower()
    if thermal in {"hot", "warm", "cold"}:
        tags.append(f"#thermal:{thermal}")

    for ck, cv in (culinary_values or {}).items():
        if float(cv or 0.0) > 0 and ck not in {"inedible"}:
            tags.append(f"#ingredient:{ck}")

    if cat == "ingredient":
        tags.append("#ingredient")

    if cat == "utility":
        for _ut in ("#utility", "#usable", "#inedible"):
            if _ut not in tags:
                tags.append(_ut)

    # Preserve deterministic order & uniqueness
    dedup: list[str] = []
    for t in tags:
        if t not in dedup:
            dedup.append(t)
    return ns_id, dedup


@dataclass(slots=True)
class ResolvedItemSpec:
    """Result of unified ItemResolver pipeline across all % commands, NL, multimodal & supply."""

    namespace_id: str
    item_key: str
    display_name: str
    tags: list[str]
    category: str
    default_container: str  # desk | pantry | dimension_vault | mailbox
    affordances: list[str]
    physical_props: dict[str, Any]
    physiology_hint: str
    profile: "ItemProfile"
    rejected: bool = False
    reject_reason: str = ""
    is_curio: bool = False
    stackable: bool = True
    max_stack: int = 16


def resolve_incoming_item(
    raw_name: str,
    *,
    catalog: list["ItemProfile"] | None = None,
    act_kind: str = "feed",
    preferred_container: str = "",
    servings: int = 1,
    physical_props: dict[str, Any] | None = None,
    bot_names: list[str] | None = None,
    persona_name: str = "星澜",
) -> ResolvedItemSpec:
    """Single canonical sandbox ItemResolver (MC namespace+Tags + unified routing, zero bypasses)."""
    clean_name = re.sub(r"\s+", " ", (raw_name or "").strip())[:32]
    props = dict(physical_props or {})
    cat_pool = catalog if catalog is not None else BUILTIN_ITEM_CATALOG

    # 1. Mail shortcut
    if act_kind == "mail":
        prof = ItemProfile(
            item_key="letter",
            display_aliases=[clean_name],
            category="mail",
            inedible=True,
            shelf_life_hours=87600.0,
            source="builtin",
            gm_reasoning="来信与便条",
        )
        ns_id = f"mail:{abs(hash(clean_name)) % 100000}"
        return ResolvedItemSpec(
            namespace_id=ns_id,
            item_key="letter",
            display_name=clean_name,
            tags=["#readable", "#trashable"],
            category="mail",
            default_container=preferred_container or "mailbox",
            affordances=["read", "place", "store", "discard"],
            physical_props={**props, "namespace_id": ns_id, "tags": ["#readable", "#trashable"], "servings_total": 1, "servings_remaining": 1},
            physiology_hint="none",
            profile=prof,
            stackable=False,
            max_stack=1,
        )

    # 2. Contraband & explosive weapons gate
    is_bad, bad_term = check_forbidden_contraband(clean_name)
    if is_bad:
        bad_prof = ItemProfile(
            item_key="forbidden_item",
            display_aliases=[clean_name],
            category="keepsake",
            inedible=True,
            forbidden=True,
            source="builtin",
            gm_reasoning=f"命中禁用物品拦截（{bad_term}）",
        )
        return ResolvedItemSpec(
            namespace_id="forbidden:contraband",
            item_key="forbidden_item",
            display_name=clean_name,
            tags=[],
            category="forbidden",
            default_container="trash",
            affordances=[],
            physical_props=props,
            physiology_hint="none",
            profile=bad_prof,
            rejected=True,
            reject_reason=f"「{clean_name}」包含违禁或危险物品（{bad_term}），小屋拒绝收下哦。",
        )

    # 3. Self / persona name recursion protection (e.g. "%喂 星澜" / "%喂 星澜的家")
    low = clean_name.lower()
    self_names = {str(n).strip().lower() for n in ([persona_name] + list(bot_names or [])) if str(n).strip()}
    if low in self_names or any(low == f"{sn}的家" for sn in self_names):
        self_prof = ItemProfile(item_key="self_ref", display_aliases=[clean_name], category="keepsake", inedible=True)
        return ResolvedItemSpec(
            namespace_id="curio:self_meta",
            item_key="self_ref",
            display_name=clean_name,
            tags=["#curio"],
            category="curio",
            default_container="dimension_vault",
            affordances=["inspect", "discard"],
            physical_props=props,
            physiology_hint="none",
            profile=self_prof,
            rejected=True,
            reject_reason=f"哪有把「{clean_name}」塞进投喂口的呀，才不吃自己呢！",
        )

    # 4. Lookup canonical profile (explicit ingredient override -> utility catalog -> legacy catalog -> component datapack -> heuristic)
    is_explicit_ing = (preferred_container == "ingredient_box") or str(props.get("category") or "") == "ingredient"
    is_utility_item = False
    from .utility_items import match_utility_catalog, build_utility_item_profile, utility_profile_from_component

    if (not is_explicit_ing) and isinstance(props.get("utility_profile"), dict) and props.get("utility_profile"):
        _u_ik = str(props.get("item_key") or f"custom_util_{abs(hash(clean_name)) % 100000}")
        prof = build_utility_item_profile(_u_ik, clean_name)
        props["utility_profile"] = utility_profile_from_component(props["utility_profile"])
        is_utility_item = True
    else:
        prof = match_catalog_profile(clean_name, cat_pool)
    if prof is not None and str(prof.category or "").lower() == "utility":
        is_utility_item = True
        if not isinstance(props.get("utility_profile"), dict):
            _ue0 = match_utility_catalog(clean_name)
            if _ue0 is not None:
                props["utility_profile"] = _ue0["utility_profile"]
    if (not is_explicit_ing) and prof is None:
        _u_ent = match_utility_catalog(clean_name)
        if _u_ent is not None:
            prof = build_utility_item_profile(_u_ent["item_key"], _u_ent["display_name"], _u_ent["aliases"])
            props["utility_profile"] = _u_ent["utility_profile"]
            is_utility_item = True
    if is_utility_item and isinstance(props.get("utility_profile"), dict):
        _up_u = props["utility_profile"]
        _unit_u = max(1, int(_up_u.get("uses_total", 1) or 1))
        props["utility_uses_remaining"] = _unit_u * max(1, int(servings or 1))
    dp_item_def_id = ""
    if prof is None and not is_explicit_ing and not props.get("item_profile"):
        try:
            from .item_components import find_datapack_item_by_name, get_shared_datapack_registry
            from .item_bridge import component_profile_dict

            _reg_dp = get_shared_datapack_registry()
            _d_dp = find_datapack_item_by_name(clean_name, _reg_dp)
            if _d_dp is not None:
                _pd_dp = component_profile_dict(_reg_dp.create_stack(_d_dp.item_id, count=1), _reg_dp)
                if _pd_dp is not None and str(_pd_dp.get("category")) != "decor":
                    prof = ItemProfile(
                        item_key=str(_pd_dp["item_key"]),
                        display_aliases=list(dict.fromkeys([clean_name, *list(_pd_dp.get("display_aliases") or [])])),
                        category=str(_pd_dp.get("category") or "food"),
                        culinary_values={},
                        phys_effects=dict(_pd_dp.get("phys_effects") or {}),
                        mood_effects=dict(_pd_dp.get("mood_effects") or {}),
                        craft_role=str(_pd_dp.get("craft_role") or "finished"),
                        shelf_life_hours=float(_pd_dp.get("shelf_life_hours") or 48.0),
                        inedible=bool(_pd_dp.get("inedible", False)),
                        forbidden=False,
                        source="component_pack",
                        gm_reasoning=str(_pd_dp.get("gm_reasoning") or "组件数据包物性卡"),
                        updated_at=0.0,
                    )
                    dp_item_def_id = str(_d_dp.item_id)
                    if str(_pd_dp.get("category")) == "utility":
                        is_utility_item = True
                        if isinstance(_pd_dp.get("utility_profile"), dict):
                            props["utility_profile"] = _pd_dp["utility_profile"]
                            props["utility_uses_remaining"] = int(_pd_dp["utility_profile"].get("uses_total", 20) or 20) * max(1, int(servings or 1))
        except Exception:
            dp_item_def_id = ""
    if prof is None:
        prof = heuristic_fallback_profile(clean_name, act_kind=act_kind, physical_props=props)
        if str(prof.category or "") == "utility":
            is_utility_item = True
        if is_explicit_ing:
            prof.category = "ingredient"
            prof.craft_role = "base"
            prof.shelf_life_hours = max(prof.shelf_life_hours, 720.0)

    # Whimsical / abstract non-food entities -> curio:* isolated in dimension_vault!
    is_curio = (
        prof.category == "keepsake" and prof.item_key != "star_sand"
    ) or (
        prof.inedible and prof.category not in {"ingredient", "decor", "outfit", "keepsake", "utility"}
    )
    if (
        not is_explicit_ing
        and prof.source == "builtin"
        and prof.item_key.startswith("auto_")
        and _WHIMSICAL_INEDIBLE_RE.search(clean_name)
    ):
        is_curio = True
        prof.category = "keepsake"
        prof.inedible = True

    if is_utility_item:
        is_curio = False
    cat = "utility" if is_utility_item else ("curio" if is_curio else ("ingredient" if is_explicit_ing else prof.category))
    ns_id, tags = _infer_namespace_and_tags(
        item_key=prof.item_key,
        category=cat if not is_curio else "keepsake",
        inedible=bool(prof.inedible or is_curio),
        phys_effects=prof.phys_effects,
        culinary_values=prof.culinary_values,
        shelf_life_hours=prof.shelf_life_hours,
        extra_tags=[str(x) for x in (props.get("tags") or [])],
    )

    # Determine canonical container & safe affordances
    if preferred_container in {"desk", "pantry", "fridge", "ingredient_box", "dimension_vault", "windowsill", "shelf", "bed_nook", "tea_corner"}:
        container = "pantry" if preferred_container == "fridge" else preferred_container
    elif is_utility_item:
        container = preferred_container if preferred_container in {"desk", "bag"} else "desk"
    elif is_curio or cat == "decor":
        container = "dimension_vault" if is_curio else "desk"
    elif cat == "ingredient":
        container = "ingredient_box"
    elif int(servings) > 1 or prof.shelf_life_hours >= 720.0:
        container = "pantry"
    else:
        container = "desk"

    if is_utility_item:
        from .utility_items import UTILITY_AFFORDANCES

        affordances = list(UTILITY_AFFORDANCES)
        phys_hint = "utility"
        _up_ct = str((props.get("utility_profile") or {}).get("consumable_type") or "durability")
        stackable, max_stack = (False, 1) if _up_ct == "durability" else (True, 16)
    elif is_curio:
        affordances = ["inspect", "place", "store", "discard"]
        phys_hint = "none"
        stackable, max_stack = False, 1
    elif cat == "decor":
        affordances = ["place", "inspect", "salvage", "store", "discard"]
        phys_hint = "none"
        stackable, max_stack = False, 1
    elif cat == "ingredient" or container == "ingredient_box":
        affordances = ["craft", "inspect", "discard"]
        phys_hint = "none"
        stackable, max_stack = True, 99
    elif "#drinkable" in tags or cat == "drink":
        affordances = ["drink", "store_pantry", "leave_on_desk", "discard"]
        phys_hint = "hydration"
        stackable, max_stack = True, 16
    else:
        affordances = ["eat", "store_pantry", "leave_on_desk", "discard"]
        phys_hint = "warm_food"
        stackable, max_stack = True, 16

    therm = str((prof.phys_effects or {}).get("thermal") or props.get("temp") or "none").lower()
    merged_props = {
        **props,
        "namespace_id": ns_id,
        "category": "keepsake" if is_curio else cat,
        "curio": is_curio,
        "temp": therm if therm in {"hot", "warm", "cold"} else props.get("temp", "none"),
        "tags": tags,
        "servings_total": max(1, int(servings)),
        "servings_remaining": max(1, int(servings)),
        "storable": bool(props.get("storable", container in {"pantry", "ingredient_box", "dimension_vault"} or int(servings) > 1)),
        "freshness_half_life_sec": float(props.get("freshness_half_life_sec") or max(3600.0, prof.shelf_life_hours * 3600.0 / 6.0)),
    }

    if is_utility_item:
        merged_props["category"] = "utility"
        merged_props["curio"] = False
        if isinstance(props.get("utility_profile"), dict):
            merged_props["utility_profile"] = props["utility_profile"]
        merged_props["utility_uses_remaining"] = int(props.get("utility_uses_remaining") or max(1, int(servings or 1)))
        merged_props["item_profile"] = prof.to_dict()
        merged_props["storable"] = True
    if dp_item_def_id:
        merged_props["item_def_id"] = dp_item_def_id
        merged_props["item_profile"] = prof.to_dict()
    return ResolvedItemSpec(
        namespace_id=ns_id,
        item_key=prof.item_key,
        display_name=clean_name,
        tags=tags,
        category=cat,
        default_container=container,
        affordances=affordances,
        physical_props=merged_props,
        physiology_hint=phys_hint,
        profile=prof,
        is_curio=is_curio,
        stackable=stackable,
        max_stack=max_stack,
    )


@dataclass(slots=True)
class ItemProfile:
    item_key: str
    display_aliases: list[str]
    category: str = "food"  # ingredient | food | drink | decor | keepsake | outfit
    culinary_values: dict[str, float] = field(default_factory=dict)
    phys_effects: dict[str, Any] = field(default_factory=dict)
    mood_effects: dict[str, float] = field(default_factory=dict)
    craft_role: str = "finished"  # base | flavor | sweetener | binder | craft_material | finished
    shelf_life_hours: float = 48.0
    inedible: bool = False
    forbidden: bool = False
    source: str = "builtin"  # builtin | gm_inferred | admin_edited
    gm_reasoning: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_key": self.item_key,
            "display_aliases": list(self.display_aliases),
            "category": self.category,
            "culinary_values": dict(self.culinary_values),
            "phys_effects": dict(self.phys_effects),
            "mood_effects": dict(self.mood_effects),
            "craft_role": self.craft_role,
            "shelf_life_hours": round(float(self.shelf_life_hours), 2),
            "inedible": bool(self.inedible),
            "forbidden": bool(self.forbidden),
            "source": self.source,
            "gm_reasoning": self.gm_reasoning,
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_row(cls, row: Any) -> "ItemProfile":
        return cls(
            item_key=str(row["item_key"]),
            display_aliases=json.loads(row["display_aliases_json"] or "[]"),
            category=str(row["category"] or "food"),
            culinary_values=json.loads(row["culinary_values_json"] or "{}"),
            phys_effects=json.loads(row["phys_effects_json"] or "{}"),
            mood_effects=json.loads(row["mood_effects_json"] or "{}"),
            craft_role=str(row["craft_role"] or "finished"),
            shelf_life_hours=float(row["shelf_life_hours"] or 48.0),
            inedible=bool(row["inedible"]),
            forbidden=bool(row["forbidden"]),
            source=str(row["source"] or "builtin"),
            gm_reasoning=str(row["gm_reasoning"] or ""),
            updated_at=float(row["updated_at"] or 0.0),
        )


def _builtin_profiles() -> list[ItemProfile]:
    """Curated 32+ real-world items with realistic physical, chemical & emotional profiles."""
    raw: list[dict[str, Any]] = [
        # --- Coffee & Caffeinated ---
        {
            "item_key": "black_coffee",
            "display_aliases": ["美式咖啡", "黑咖啡", "冰美式", "热美式", "浓缩咖啡", "咖啡", "coffee", "americano", "espresso"],
            "category": "drink",
            "culinary_values": {"tea_coffee": 1.0, "bitter": 0.9},
            "phys_effects": {"caffeine": 95.0, "hydration": 0.12, "satiety": 0.02, "thermal": "hot"},
            "mood_effects": {"focus_boost": 0.35, "comfort": 0.05},
            "craft_role": "base",
            "shelf_life_hours": 6.0,
            "gm_reasoning": "黑咖啡含高浓度咖啡因，几乎无糖无奶，显著提神，过量易心悸失眠。",
        },
        {
            "item_key": "latte_coffee",
            "display_aliases": ["拿铁", "生椰拿铁", "卡布奇诺", "摩卡", "咖啡拿铁", "latte", "mocha"],
            "category": "drink",
            "culinary_values": {"tea_coffee": 0.8, "dairy": 0.7, "sweetener": 0.3},
            "phys_effects": {"caffeine": 65.0, "sugar": 10.0, "hydration": 0.16, "satiety": 0.10, "warm_comfort": 0.5, "thermal": "warm"},
            "mood_effects": {"focus_boost": 0.25, "comfort": 0.25, "approach_delta": 0.03},
            "craft_role": "finished",
            "shelf_life_hours": 6.0,
            "gm_reasoning": "牛奶柔化了咖啡因刺激，中等提神且自带暖胃醇厚感。",
        },
        # --- Tea Family (Theanine balances mild caffeine) ---
        {
            "item_key": "oolong_tea",
            "display_aliases": ["乌龙茶", "一壶乌龙茶", "茶叶", "一罐茶叶", "红茶", "绿茶", "花茶", "一罐红茶", "tea"],
            "category": "drink",
            "culinary_values": {"tea": 1.0, "tea_coffee": 0.6},
            "phys_effects": {"caffeine": 28.0, "theanine": 32.0, "hydration": 0.22, "warm_comfort": 0.7, "thermal": "hot"},
            "mood_effects": {"calm": 0.35, "focus_boost": 0.15, "comfort": 0.25},
            "craft_role": "base",
            "shelf_life_hours": 720.0,
            "gm_reasoning": "茶氨酸与温和茶碱协同，提神而不躁，最宜平复烦躁。",
        },
        {
            "item_key": "herbal_tea",
            "display_aliases": ["洋甘菊茶", "大麦茶", "薄荷茶", "花果茶", "安神茶", "chamomile"],
            "category": "drink",
            "culinary_values": {"tea": 0.8, "fruit": 0.2},
            "phys_effects": {"caffeine": 0.0, "theanine": 40.0, "hydration": 0.24, "warm_comfort": 0.8, "thermal": "warm"},
            "mood_effects": {"calm": 0.45, "comfort": 0.35, "care_delta": 0.03},
            "craft_role": "finished",
            "shelf_life_hours": 24.0,
            "gm_reasoning": "无咖啡因花草茶，纯茶氨酸舒缓神经，适合夜间或微烦时饮用。",
        },
        {
            "item_key": "milk_tea",
            "display_aliases": ["奶茶", "珍珠奶茶", "现煮暖香奶茶", "星澜现煮暖香奶茶", "milk_tea"],
            "category": "drink",
            "culinary_values": {"tea": 0.7, "dairy": 0.8, "sweetener": 0.7},
            "phys_effects": {"caffeine": 35.0, "theanine": 20.0, "sugar": 26.0, "hydration": 0.18, "satiety": 0.18, "warm_comfort": 0.7, "thermal": "warm"},
            "mood_effects": {"comfort": 0.45, "approach_delta": 0.05, "calm": 0.2},
            "craft_role": "finished",
            "shelf_life_hours": 8.0,
            "gm_reasoning": "茶香、牛乳与甜度兼备，幸福感强，多喝略易甜腻饱腹。",
        },
        # --- Alcohol Family (Explicitly allowed with Tipsy / Drunk / Hangover) ---
        {
            "item_key": "plum_wine",
            "display_aliases": ["梅酒", "果酒", "青梅酒", "甜酒", "米酒", "桂花酒", "wine"],
            "category": "drink",
            "culinary_values": {"alcohol": 1.0, "fruit": 0.6, "sweetener": 0.5},
            "phys_effects": {"alcohol": 14.0, "sugar": 14.0, "hydration": 0.05, "warm_comfort": 0.4, "thermal": "none"},
            "mood_effects": {"calm": 0.3, "approach_delta": 0.07, "care_delta": 0.03},
            "craft_role": "finished",
            "shelf_life_hours": 2160.0,
            "gm_reasoning": "低度清甜果酒，少量易让人脸颊微热微醺、卸下防备更爱撒娇，过量亦会醉酒头晕。",
        },
        {
            "item_key": "beer",
            "display_aliases": ["啤酒", "精酿啤酒", "冰啤酒", "小麦啤酒", "beer"],
            "category": "drink",
            "culinary_values": {"alcohol": 1.0},
            "phys_effects": {"alcohol": 15.0, "hydration": 0.06, "cold_shock": 0.5, "thermal": "cold"},
            "mood_effects": {"calm": 0.25, "approach_delta": 0.05},
            "craft_role": "finished",
            "shelf_life_hours": 720.0,
            "gm_reasoning": "麦芽气泡微醺，冰爽解压，连续喝多易胀肚醉倦。",
        },
        {
            "item_key": "strong_liquor",
            "display_aliases": ["白酒", "威士忌", "伏特加", "清酒", "红酒", "洋酒", "whisky", "sake"],
            "category": "drink",
            "culinary_values": {"alcohol": 2.0},
            "phys_effects": {"alcohol": 32.0, "hydration": -0.06, "warm_comfort": 0.3, "thermal": "none"},
            "mood_effects": {"approach_delta": 0.06},
            "craft_role": "finished",
            "shelf_life_hours": 8760.0,
            "gm_reasoning": "中高烈度酒品，小酌暖身但极易跨入醉意甚至宿醉断片。",
        },
        # --- Hydration & Cold Shock ---
        {
            "item_key": "mineral_water",
            "display_aliases": ["矿泉水", "一提矿泉水", "温水", "白开水", "纯净水", "气泡水", "苏打水", "water"],
            "category": "drink",
            "culinary_values": {"water": 1.0},
            "phys_effects": {"hydration": 0.32, "satiety": 0.02, "thermal": "none"},
            "mood_effects": {"calm": 0.08},
            "craft_role": "base",
            "shelf_life_hours": 4320.0,
            "gm_reasoning": "纯粹补水，零负担解渴润喉。",
        },
        {
            "item_key": "iced_soda_or_icecream",
            "display_aliases": ["可乐", "冰可乐", "雪碧", "冰淇淋", "雪糕", "刨冰", "冰沙", "冰镇", "ice_cream", "cola"],
            "category": "drink",
            "culinary_values": {"sweetener": 0.8, "frozen": 1.0},
            "phys_effects": {"caffeine": 18.0, "sugar": 28.0, "hydration": 0.14, "cold_shock": 1.2, "thermal": "cold"},
            "mood_effects": {"comfort": 0.25, "approach_delta": 0.03},
            "craft_role": "finished",
            "shelf_life_hours": 12.0,
            "gm_reasoning": "高糖冰饮瞬间降温提神，冬日或连吃多份易让肠胃发凉。",
        },
        # --- Dairy, Sweeteners & Baking Ingredients ---
        {
            "item_key": "milk",
            "display_aliases": ["牛奶", "鲜牛奶", "纯牛奶", "热牛奶", "酸奶", "milk"],
            "category": "ingredient",
            "culinary_values": {"dairy": 1.0},
            "phys_effects": {"hydration": 0.20, "satiety": 0.16, "warm_comfort": 0.6, "thermal": "warm"},
            "mood_effects": {"calm": 0.22, "comfort": 0.28},
            "craft_role": "base",
            "shelf_life_hours": 120.0,
            "gm_reasoning": "温和乳品补水充饥，温热牛奶自带助眠安稳体感。",
        },
        {
            "item_key": "honey_sugar",
            "display_aliases": ["蜂蜜", "方糖", "白糖", "冰糖", "枫糖", "honey", "sugar"],
            "category": "ingredient",
            "culinary_values": {"sweetener": 1.0, "sweet": 1.0},
            "phys_effects": {"sugar": 22.0, "satiety": 0.06, "warm_comfort": 0.25},
            "mood_effects": {"comfort": 0.20},
            "craft_role": "sweetener",
            "shelf_life_hours": 4320.0,
            "gm_reasoning": "天然甜味剂，适度点亮心情，单吃过甜易腻。",
        },
        {
            "item_key": "chocolate_cocoa",
            "display_aliases": ["巧克力", "热可可", "黑巧克力", "可可粉", "松露巧克力", "chocolate"],
            "category": "food",
            "culinary_values": {"sweetener": 0.8, "dairy": 0.3, "tea_coffee": 0.3},
            "phys_effects": {"caffeine": 20.0, "sugar": 24.0, "satiety": 0.18, "warm_comfort": 0.5},
            "mood_effects": {"comfort": 0.40, "approach_delta": 0.05},
            "craft_role": "flavor",
            "shelf_life_hours": 720.0,
            "gm_reasoning": "可可碱与甜味刺激内啡肽愉悦感，适合哄人。",
        },
        {
            "item_key": "flour",
            "display_aliases": ["面粉", "低筋面粉", "高筋面粉", "小麦粉", "flour"],
            "category": "ingredient",
            "culinary_values": {"flour": 1.0, "grain": 1.0},
            "phys_effects": {"satiety": 0.15},
            "craft_role": "base",
            "shelf_life_hours": 2160.0,
            "inedible": True,
            "gm_reasoning": "生面粉需经烘焙或烹饪化为曲奇、蛋糕与面点。",
        },
        {
            "item_key": "butter",
            "display_aliases": ["黄油", "奶油", "动物奶油", "牛油", "butter"],
            "category": "ingredient",
            "culinary_values": {"butter": 1.0, "dairy": 0.5},
            "phys_effects": {"satiety": 0.18},
            "craft_role": "binder",
            "shelf_life_hours": 720.0,
            "gm_reasoning": "烘焙油脂香气来源，赋予点心酥松奶香。",
        },
        {
            "item_key": "sea_salt",
            "display_aliases": ["海盐", "细盐", "盐", "salt"],
            "category": "ingredient",
            "culinary_values": {"salt": 1.0, "spice": 0.4},
            "phys_effects": {"hydration": -0.05},
            "craft_role": "flavor",
            "shelf_life_hours": 8760.0,
            "inedible": True,
            "gm_reasoning": "海盐调味剂，少量提鲜平衡甜腻。",
        },
        # --- Fruits ---
        {
            "item_key": "fresh_fruit",
            "display_aliases": ["苹果", "一箱苹果", "草莓", "新鲜草莓", "水果", "蓝莓", "桃子", "橙子", "柠檬", "芒果", "葡萄", "西瓜", "香蕉", "fruit"],
            "category": "food",
            "culinary_values": {"fruit": 1.0, "sweetener": 0.3},
            "phys_effects": {"sugar": 10.0, "hydration": 0.18, "satiety": 0.15, "thermal": "none"},
            "mood_effects": {"comfort": 0.22, "approach_delta": 0.03},
            "craft_role": "flavor",
            "shelf_life_hours": 168.0,
            "gm_reasoning": "鲜果清爽补水带轻果糖愉悦，负担极低。",
        },
        # --- Desserts & Baked ---
        {
            "item_key": "cake_pastry",
            "display_aliases": ["蛋糕", "蓝莓蛋糕", "草莓大福", "蛋挞", "甜点", "小面包", "曲奇", "海盐小饼干", "一箱海盐小饼干", "一罐海盐星星曲奇", "cake", "cookie"],
            "category": "food",
            "culinary_values": {"flour": 0.6, "sweetener": 0.8, "butter": 0.5},
            "phys_effects": {"sugar": 28.0, "satiety": 0.32, "hydration": -0.03, "warm_comfort": 0.3},
            "mood_effects": {"comfort": 0.42, "approach_delta": 0.05, "care_delta": 0.03},
            "craft_role": "finished",
            "shelf_life_hours": 120.0,
            "gm_reasoning": "甜蜜烘焙点心饱腹且治愈心情，连续吃多会略发腻犯困。",
        },
        # --- Warm Comfort & Meals ---
        {
            "item_key": "warm_rice_meal",
            "display_aliases": ["白米饭", "热白饭", "热腾腾的白米饭", "手撕鸡", "便当", "盖浇饭", "排骨", "饺子", "包子", "rice"],
            "category": "food",
            "culinary_values": {"grain": 1.0, "savory": 0.8},
            "phys_effects": {"satiety": 0.48, "warm_comfort": 1.0, "thermal": "hot"},
            "mood_effects": {"comfort": 0.38, "calm": 0.20, "care_delta": 0.04},
            "craft_role": "finished",
            "shelf_life_hours": 8.0,
            "gm_reasoning": "扎实热饭主食，显著充饥并带来踏实的碳水温暖满足感。",
        },
        {
            "item_key": "warm_soup_porridge",
            "display_aliases": ["热粥", "皮蛋瘦肉粥", "白粥", "鸡汤", "排骨汤", "热汤", "番茄蛋汤", "关东煮", "soup", "porridge"],
            "category": "food",
            "culinary_values": {"grain": 0.5, "water": 0.6, "savory": 0.7},
            "phys_effects": {"satiety": 0.36, "hydration": 0.22, "warm_comfort": 1.3, "thermal": "hot"},
            "mood_effects": {"comfort": 0.48, "calm": 0.35, "care_delta": 0.05},
            "craft_role": "finished",
            "shelf_life_hours": 8.0,
            "gm_reasoning": "暖胃汤粥温和好消化，最能消解寒凉、饥渴与委屈疲劳。",
        },
        # --- Spicy Food ---
        {
            "item_key": "spicy_food",
            "display_aliases": ["火鸡面", "麻辣烫", "辣条", "麻辣香锅", "辣子鸡", "火锅", "变态辣", "spicy"],
            "category": "food",
            "culinary_values": {"spice": 1.0, "savory": 0.9},
            "phys_effects": {"satiety": 0.42, "hydration": -0.14, "spice": 1.4, "warm_comfort": 0.4, "thermal": "hot"},
            "mood_effects": {"focus_boost": 0.15, "comfort": 0.2},
            "craft_role": "finished",
            "shelf_life_hours": 10.0,
            "gm_reasoning": "辛辣刺激，少量出汗过瘾驱寒，连吃多份易喉咙发干、胃火辣。",
        },
        # --- Crafts, Materials & Keepsakes ---
        {
            "item_key": "shell",
            "display_aliases": ["贝壳", "漂流贝壳", "海螺", "珍珠", "海星", "shell"],
            "category": "ingredient",
            "culinary_values": {"shell": 1.0, "craft_material": 1.0, "inedible": 1.0},
            "mood_effects": {"comfort": 0.15, "care_delta": 0.02},
            "craft_role": "craft_material",
            "shelf_life_hours": 87600.0,
            "inedible": True,
            "gm_reasoning": "不可食用的大海纪念素材，可摆设或合成风铃与饰品。",
        },
        {
            "item_key": "ribbon",
            "display_aliases": ["丝带", "银丝带", "蓝丝带", "绸带", "蕾丝", "发圈", "ribbon"],
            "category": "ingredient",
            "culinary_values": {"ribbon": 1.0, "craft_material": 1.0, "inedible": 1.0},
            "mood_effects": {"comfort": 0.15, "approach_delta": 0.02},
            "craft_role": "craft_material",
            "shelf_life_hours": 87600.0,
            "inedible": True,
            "gm_reasoning": "不可食用织物辅料，用于编织发饰与礼盒捆扎。",
        },
        {
            "item_key": "star_sand",
            "display_aliases": ["星砂玻璃瓶", "星砂", "夜光石", "小水晶", "许愿瓶", "星砂瓶", "star_sand"],
            "category": "ingredient",
            "culinary_values": {"star_sand": 1.0, "craft_material": 1.0, "inedible": 1.0},
            "mood_effects": {"comfort": 0.30, "care_delta": 0.05, "approach_delta": 0.04},
            "craft_role": "craft_material",
            "shelf_life_hours": 87600.0,
            "inedible": True,
            "gm_reasoning": "寄托浪漫微光的星砂素材，可用于合成夜灯与星砂瓶摆件。",
        },
        {
            "item_key": "crafted_keepsake_decor",
            "display_aliases": ["贝壳风铃", "星海贝壳风铃", "贝壳丝带发饰", "心愿星砂瓶", "手作"],
            "category": "decor",
            "culinary_values": {"craft_material": 1.0, "inedible": 1.0},
            "mood_effects": {"comfort": 0.45, "calm": 0.30, "care_delta": 0.06, "approach_delta": 0.05},
            "craft_role": "finished",
            "shelf_life_hours": 87600.0,
            "inedible": True,
            "gm_reasoning": "凝结手作心意的空间摆件，拥有持久的安抚与亲近情绪加护。",
        },
    ]
    now = time.time()
    return [ItemProfile(updated_at=now, **r) for r in raw]


BUILTIN_ITEM_CATALOG: list[ItemProfile] = _builtin_profiles()


GM_ITEM_PROFILE_SYSTEM_PROMPT = """你是 InnerHabitat 世界物理与物性辞典管理员（GM）。
现在有一个新物品进入星澜的生活空间，请依据真实世界的物理、饮食、营养与生活常识，推断它的数据卡片。

【安全与趣味规则】
1. **违禁有害物（毒品、槟榔、香烟/电子烟/烟草）**：设 `forbidden: true`，其余效应全部清零。
2. **酒品特例**：啤酒/红酒/梅酒/白酒等完全合法，设 `forbidden: false, inedible: false, category: "drink"`，给出合理 `alcohol` 纯酒精当量（毫升，约 8~40）。
3. **无害抽象恶搞物品**（例如“一坨代码”“赛博空气”“摸鱼券”）：设 `forbidden: false, inedible: true, category: "keepsake"`，作为不可食用趣味摆件入库。
4. **数值尺度约束**：
   - `caffeine`: mg（黑咖啡~95，奶茶~35，纯水/果汁=0）
   - `theanine`: mg（茶类~25-40，非茶类=0）
   - `alcohol`: ml 纯酒精当量（果酒~14，烈酒~32，非酒=0）
   - `sugar`: g（蛋糕/甜饮~20-30，无糖=0）
   - `spice`: 辣度档位（微辣0.6，中辣1.2，爆辣2.0，不辣=0）
   - `warm_comfort`: 暖胃安心度（热汤热粥~1.2，普通热食~0.7，冷食=0）
   - `cold_shock`: 冰凉冲击度（冰淇淋/冰饮~1.0-1.4，常温=0）
   - `satiety`: 单份饱腹增量 0.0 ~ 0.6；`hydration`: 单份补水增量 -0.2 ~ 0.35。

【唯一输出格式：严格 JSON】
{
  "item_key": "snake_case_ascii_key",
  "category": "ingredient | food | drink | decor | keepsake | outfit",
  "culinary_values": {"fruit": 0.0, "dairy": 0.0, "sweetener": 0.0, "tea_coffee": 0.0, "alcohol": 0.0, "spice": 0.0, "grain": 0.0},
  "phys_effects": {"caffeine": 0.0, "theanine": 0.0, "alcohol": 0.0, "sugar": 0.0, "spice": 0.0, "warm_comfort": 0.0, "cold_shock": 0.0, "satiety": 0.15, "hydration": 0.1, "thermal": "hot | warm | cold | none"},
  "mood_effects": {"comfort": 0.2, "focus_boost": 0.0, "calm": 0.0, "approach_delta": 0.02, "care_delta": 0.01},
  "craft_role": "base | flavor | sweetener | binder | craft_material | finished",
  "shelf_life_hours": 48.0,
  "inedible": false,
  "forbidden": false,
  "gm_reasoning": "<=60字物理推理依据"
}"""


def match_catalog_profile(name: str, catalog: list[ItemProfile]) -> ItemProfile | None:
    """Fast deterministic alias/key lookup (zero API cost)."""
    txt = (name or "").strip().lower()
    if not txt:
        return None
    # 1. Exact key or alias match
    for p in catalog:
        if txt == p.item_key.lower() or any(txt == al.lower() for al in p.display_aliases):
            return p
    # 2. Longest alias substring match (e.g. '一杯冰美式咖啡' matches '冰美式' / '美式咖啡')
    best_p: ItemProfile | None = None
    best_len = 0
    for p in catalog:
        for al in p.display_aliases:
            al_l = al.lower()
            if len(al_l) >= 2 and al_l in txt and len(al_l) > best_len:
                best_p = p
                best_len = len(al_l)
    return best_p


def heuristic_fallback_profile(name: str, *, act_kind: str = "feed", physical_props: dict[str, Any] | None = None) -> ItemProfile:
    """Zero-LLM physical fallback profile when GM inference is unavailable."""
    raw_txt = (name or "").strip()
    is_bad, bad_term = check_forbidden_contraband(raw_txt)
    if is_bad:
        return ItemProfile(
            item_key="forbidden_item",
            display_aliases=[raw_txt],
            category="keepsake",
            inedible=True,
            forbidden=True,
            source="builtin",
            gm_reasoning=f"命中禁用物品拦截（{bad_term}）",
        )
    if _WHIMSICAL_INEDIBLE_RE.search(raw_txt):
        return ItemProfile(
            item_key=f"curio_{abs(hash(raw_txt)) % 10000}",
            display_aliases=[raw_txt],
            category="keepsake",
            culinary_values={"inedible": 1.0},
            mood_effects={"comfort": 0.12},
            craft_role="craft_material",
            shelf_life_hours=87600.0,
            inedible=True,
            source="builtin",
            gm_reasoning="无害抽象/趣味奇物，归入 curio:* 次元仓库收容，硬隔离不可食用",
        )
    # Catch abstract non-food nouns (e.g. XX的家 / XX的什么 / 某个虚幻名词) that don't have any food/drink cue
    has_food_cue = any(
        k in raw_txt.lower()
        for k in (
            "茶", "水", "奶", "咖啡", "酒", "饮", "汁", "汤", "粥", "饭", "面", "饼",
            "糕", "糖", "巧克力", "肉", "鸡", "鸭", "牛", "羊", "猪", "鱼", "虾", "蟹",
            "蛋", "排", "果", "草莓", "苹果", "桃", "橘", "橙", "瓜", "梨", "菜", "粉",
            "盐", "油", "蜜", "肠", "丸", "包", "饺", "串", "烤", "炸", "炒", "炖", "煮",
            "烧", "冰", "雪糕", "可乐", "雪碧", "薯", "汉堡", "披萨", "酥", "派", "挞",
            "丁", "冻", "可颂", "吐司", "三明治", "寿司", "豆腐", "鲜", "甜", "辣",
        )
    )
    is_physical_gift = any(k in raw_txt for k in ("花", "铃", "瓶", "画", "灯", "偶", "垫", "镜", "明信片", "发卡", "盒", "挂件", "玩偶", "钥匙扣", "围巾", "伞"))
    if is_physical_gift and not has_food_cue:
        return ItemProfile(
            item_key=f"decor_{abs(hash(raw_txt)) % 10000}",
            display_aliases=[raw_txt],
            category="decor",
            culinary_values={"inedible": 1.0},
            mood_effects={"comfort": 0.14},
            craft_role="craft_material",
            shelf_life_hours=87600.0,
            inedible=True,
            source="builtin",
            gm_reasoning="实体纪念赠礼/摆件，可摆放角落不可食用",
        )
    if act_kind == "feed" and not has_food_cue and "的" in raw_txt:
        return ItemProfile(
            item_key=f"curio_{abs(hash(raw_txt)) % 10000}",
            display_aliases=[raw_txt],
            category="keepsake",
            culinary_values={"inedible": 1.0},
            mood_effects={"comfort": 0.12},
            craft_role="craft_material",
            shelf_life_hours=87600.0,
            inedible=True,
            source="builtin",
            gm_reasoning="非食物类抽象赠礼，归入 curio:* 次元仓库收容，禁止混入饮食队列",
        )
    props = physical_props or {}
    temp = str(props.get("temp") or "none")
    low = raw_txt.lower()
    phys: dict[str, Any] = {"satiety": 0.18 if act_kind == "feed" else 0.0, "hydration": 0.06, "thermal": temp}
    mood: dict[str, float] = {"comfort": 0.15}
    cat = "drink" if any(k in low for k in ("茶", "水", "汁", "奶", "饮", "酒", "啡", "汤")) else "food"
    if cat == "drink":
        phys["hydration"] = 0.20
        phys["satiety"] = 0.05
    if temp in {"hot", "warm"}:
        phys["warm_comfort"] = 0.55
    elif temp == "cold":
        phys["cold_shock"] = 0.60
    if any(k in low for k in ("酒", "酿", "醇", "啤", "茅台", "伏特加")):
        phys["alcohol"] = 14.0
    elif any(k in low for k in ("咖啡", "拿铁", "美式", "浓缩")):
        phys["caffeine"] = 75.0
    elif any(k in low for k in ("辣", "麻", "椒")):
        phys["spice"] = 1.0
    elif any(k in low for k in ("糖", "甜", "糕", "饼", "蜜", "雪糕")):
        phys["sugar"] = 18.0
    from .utility_items import looks_like_utility_root

    if looks_like_utility_root(raw_txt):
        return ItemProfile(
            item_key=f"util_auto_{abs(hash(raw_txt)) % 100000}",
            display_aliases=[raw_txt],
            category="utility",
            phys_effects={},
            mood_effects={"comfort": 0.08},
            craft_role="finished",
            shelf_life_hours=87600.0,
            inedible=True,
            source="builtin",
            gm_reasoning="本地实用物词根判定为实用物品（不可食用，可 use）",
        )
    return ItemProfile(
        item_key=f"auto_{abs(hash(raw_txt)) % 100000}",
        display_aliases=[raw_txt],
        category=cat,
        phys_effects=phys,
        mood_effects=mood,
        craft_role="finished",
        shelf_life_hours=48.0,
        source="builtin",
        gm_reasoning="本地物理规则默认推定",
    )


async def infer_item_profile_via_gm(
    context: Any,
    gm_health: Any,
    name: str,
    *,
    act_kind: str = "feed",
    physical_props: dict[str, Any] | None = None,
) -> ItemProfile:
    """Invoke GM LLM once to deduce real-world item profile for unknown items."""
    is_bad, _ = check_forbidden_contraband(name)
    if is_bad:
        return heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)
    if _WHIMSICAL_INEDIBLE_RE.search(name or ""):
        return heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)

    if context is None or gm_health is None or not getattr(gm_health, "available", False) or not getattr(gm_health, "provider_id", ""):
        fb_un = heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)
        fb_un.gm_reasoning = "GM 推理跳过/失败: provider 不可用"
        return fb_un

    try:
        resp = await call_llm_with_safe_fallback(
            context,
            chat_provider_id=gm_health.provider_id,
            prompt=f"请推断以下新入库物品的真实物理、饮食/手作属性卡片：\n物品名称：{name}\n动作类型：{act_kind}\n附带线索：{json.dumps(physical_props or {}, ensure_ascii=False)}",
            system_prompt=GM_ITEM_PROFILE_SYSTEM_PROMPT,
            fallback_provider_ids=[],
            max_provider_attempts=1,
            forbid_host_default_fallback=True,
        )
        raw_txt = str(getattr(resp, "completion_text", "") or "").strip()
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw_txt, re.S)
        js = m.group(1) if m else raw_txt[raw_txt.find("{") : raw_txt.rfind("}") + 1]
        data = json.loads(js)
        if not isinstance(data, dict):
            fb_nd = heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)
            fb_nd.gm_reasoning = "GM 推理失败: 返回 JSON 非对象"
            return fb_nd
        key = re.sub(r"[^a-z0-9_]", "_", str(data.get("item_key") or "").lower()).strip("_")
        if not key:
            key = f"gm_{abs(hash(name)) % 100000}"
        return ItemProfile(
            item_key=key[:48],
            display_aliases=[name],
            category=str(data.get("category") or "food"),
            culinary_values={str(k): float(v) for k, v in (data.get("culinary_values") or {}).items() if isinstance(v, (int, float))},
            phys_effects=dict(data.get("phys_effects") or {}),
            mood_effects={str(k): float(v) for k, v in (data.get("mood_effects") or {}).items() if isinstance(v, (int, float))},
            craft_role=str(data.get("craft_role") or "finished"),
            shelf_life_hours=max(1.0, float(data.get("shelf_life_hours") or 48.0)),
            inedible=bool(data.get("inedible", False)),
            forbidden=bool(data.get("forbidden", False)),
            source="gm_inferred",
            gm_reasoning=str(data.get("gm_reasoning") or "GM 物性推理")[:80],
            updated_at=time.time(),
        )
    except Exception as _gm_exc:
        fb_ex = heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)
        fb_ex.gm_reasoning = f"GM 推理失败: {type(_gm_exc).__name__}: {str(_gm_exc)[:90]}"
        return fb_ex


_STATUS_EFFECT_META: dict[str, dict[str, Any]] = {
    "caffeinated": {
        "name": "清醒提神", "icon": "⚡", "category": "positive",
        "cue_0": "刚带了点咖啡因，思绪比刚才清亮了些",
        "cue_1": "提神劲头正合适，脑子转得轻快专注",
    },
    "caffeine_jitter": {
        "name": "咖啡因心悸", "icon": "💓", "category": "negative",
        "cue_0": "今天咖啡因摄入偏多，心跳偏快、指尖微颤，夜里容易睡不踏实",
        "cue_1": "咖啡因过量让神经绷得很紧，心口咚咚跳得有点发慌",
    },
    "zen_tea": {
        "name": "茶香宁神", "icon": "🍵", "category": "positive",
        "cue_0": "茶香的安神感还在，心里沉静温顺",
        "cue_1": "温润茶氨酸慢慢化开，连浮躁的念头都柔顺下来",
    },
    "tipsy": {
        "name": "微醺飘然", "icon": "🍷", "category": "mixed",
        "cue_0": "带着一点微醺热意，脸颊微烫、说话更直白柔软，平时端着的防备松了不少",
        "cue_1": "酒意顺着耳根泛上微红，眼神轻飘飘的格外爱撒娇粘人",
    },
    "drunk": {
        "name": "醉意醺沉", "icon": "🥂", "category": "negative",
        "cue_0": "酒劲上来了，脑袋晕乎乎的反应慢半拍，话音也跟着软下来",
        "cue_1": "喝得太醉有点迷糊犯困，随时想趴回软垫里歇着",
    },
    "hangover": {
        "name": "宿醉微恙", "icon": "😵", "category": "negative",
        "cue_0": "酒散后脑门还有点发沉发干，特别想喝点温水热汤缓缓",
    },
    "sugar_rush": {
        "name": "甜蜜轻快", "icon": "🍬", "category": "positive",
        "cue_0": "甜味化在嘴里，连带着心情轻快发甜",
        "cue_1": "满满甜意把心口填得软绵绵的，整个人亮晶晶有干劲",
    },
    "sugar_crash": {
        "name": "糖晕犯困", "icon": "🥱", "category": "negative",
        "cue_0": "高糖回落之后犯起一阵懒洋洋的困倦，只想慢悠悠歇会儿",
    },
    "cozy_warmth": {
        "name": "暖胃安抚", "icon": "🍲", "category": "positive",
        "cue_0": "热食/热汤把胃里熨得暖烘烘的，整个人安稳舒展",
        "cue_1": "全身被温柔暖意裹住，连冷风寒气都散开不少",
    },
    "spicy_kick": {
        "name": "辣意发汗", "icon": "🌶️", "category": "mixed",
        "cue_0": "辣味在胃里暖烘烘地散开，身上微微发汗舒畅",
        "cue_1": "嘴唇和喉咙火辣辣发干，急需喝口水顺一顺",
    },
    "frost_chill": {
        "name": "冰爽激灵", "icon": "❄️", "category": "mixed",
        "cue_0": "嘴里还留着沁凉冰爽的清爽感",
        "cue_1": "凉饮喝得有点多，肚子隐约泛起一点微凉不适",
    },
    "well_fed": {
        "name": "满足饱腹", "icon": "🍚", "category": "positive",
        "cue_0": "肚子里踏实暖和，被好好喂饱了很有安全感",
    },
}


PK_BAND_ORDER: tuple[str, ...] = (
    "caffeinated", "caffeine_jitter", "zen_tea", "tipsy", "drunk",
    "sugar_rush", "cozy_warmth", "spicy_kick", "frost_chill",
)
_PK_BAND_ID_SET: frozenset[str] = frozenset(PK_BAND_ORDER)

# Single source of truth for PK concentration-driven status effect bands.
# Shared by ingest_with_effects, step_pk_and_effects and evaluate_effects so that
# card tiers, card renewal/removal and raw-load effect evaluation never diverge.
BAND_SPECS: dict[str, dict[str, Any]] = {
    "caffeinated": {
        "substance": "caffeine", "min_load": 20.0, "amp1_load": 80.0,
        "base_duration_sec": 3600.0, "max_duration_sec": 21600.0,
    },
    "caffeine_jitter": {
        "substance": "caffeine", "min_load": 190.0, "min_eff_jit": 165.0, "amp1_load": 280.0,
        "base_duration_sec": 5400.0, "max_duration_sec": 5400.0,
    },
    "zen_tea": {
        "substance": "theanine", "min_load": 18.0, "amp1_load": 55.0,
        "base_duration_sec": 7200.0, "max_duration_sec": 7200.0,
    },
    "tipsy": {
        "substance": "alcohol", "min_load": 6.0, "max_load_exclusive": 26.0, "amp1_load": 16.0,
        "base_duration_sec": 3600.0, "max_duration_sec": 21600.0,
    },
    "drunk": {
        "substance": "alcohol", "min_load": 26.0, "amp1_load": 42.0,
        "base_duration_sec": 3600.0, "max_duration_sec": 21600.0,
    },
    "sugar_rush": {
        "substance": "sugar", "min_load": 12.0, "amp1_load": 35.0,
        "base_duration_sec": 2700.0, "max_duration_sec": 2700.0,
    },
    "cozy_warmth": {
        "substance": "warm_comfort", "min_load": 0.70, "amp1_load": 1.35,
        "base_duration_sec": 3600.0, "max_duration_sec": 3600.0,
    },
    "spicy_kick": {
        "substance": "spice", "min_load": 0.8, "amp1_load": 2.0,
        "base_duration_sec": 2700.0, "max_duration_sec": 2700.0,
    },
    "frost_chill": {
        "substance": "cold_shock", "min_load": 0.75, "amp1_load": 1.5, "late_night_amp1": True,
        "base_duration_sec": 2400.0, "max_duration_sec": 2400.0,
    },
}


def _effect_managed_by(ef: Any) -> str:
    """Resolve managed_by for StatusEffectInstance / dict, falling back to model rules."""
    if isinstance(ef, dict):
        mb = str(ef.get("managed_by") or "")
        eid = str(ef.get("effect_id") or "")
    else:
        mb = str(getattr(ef, "managed_by", "") or "")
        eid = str(getattr(ef, "effect_id", "") or "")
    if mb:
        return mb
    return "pk_concentration" if eid in _PK_BAND_ID_SET else "direct_apply"


def _effect_modifiers_and_cue(effect_id: str, amplifier: int) -> tuple[dict[str, float], str]:
    amp = max(0, min(2, int(amplifier)))
    meta = _STATUS_EFFECT_META.get(effect_id, {})
    cue = str(meta.get(f"cue_{amp}") or meta.get("cue_0") or "")
    mods: dict[str, float] = {}
    if effect_id == "caffeinated":
        mods = {"sleep_drive_offset": -0.14 if amp == 0 else -0.24, "desire_offset": 0.05 if amp == 0 else 0.08}
    elif effect_id == "caffeine_jitter":
        mods = {"sleep_drive_offset": -0.32, "frag_bump": 0.09 if amp == 0 else 0.14, "desire_offset": -0.05, "extra_hydration_drain": 0.04}
    elif effect_id == "zen_tea":
        mods = {"desire_offset": 0.03, "social_regen_bonus": 0.04 if amp == 0 else 0.07}
    elif effect_id == "tipsy":
        mods = {"desire_offset": 0.08, "approach_boost": 0.06}
    elif effect_id == "drunk":
        mods = {"sleep_drive_offset": 0.14, "desire_offset": 0.02, "extra_hydration_drain": 0.06, "frag_bump": 0.08}
    elif effect_id == "hangover":
        mods = {"desire_offset": -0.14, "extra_hydration_drain": 0.08, "frag_bump": 0.08}
    elif effect_id == "sugar_rush":
        mods = {"desire_offset": 0.04 if amp == 0 else 0.06}
    elif effect_id == "sugar_crash":
        mods = {"sleep_drive_offset": 0.09, "desire_offset": -0.05}
    elif effect_id == "cozy_warmth":
        mods = {"thermal_body_offset": 1.1 if amp == 0 else 1.8, "desire_offset": 0.02}
    elif effect_id == "spicy_kick":
        mods = {"thermal_body_offset": 0.8 if amp == 0 else 1.3, "extra_hydration_drain": 0.02 if amp == 0 else 0.08}
    elif effect_id == "frost_chill":
        mods = {"thermal_body_offset": -0.9 if amp == 0 else -1.6, "desire_offset": -0.03 if amp >= 1 else 0.0}
    elif effect_id == "well_fed":
        mods = {"social_regen_bonus": 0.03}
    return mods, cue


def _evaluate_pk_bands(
    plasma: dict[str, Any] | None,
    depot: dict[str, Any] | None = None,
    hour_f: float = 12.0,
    *,
    now: float | None = None,
    peak_tracker: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any] | None]:
    """Evaluate all 9 concentration-driven bands from plasma+depot total loads.

    Returns a dict keyed by PK effect_id (all 9 keys present); value is None when
    total load is below that band's threshold (or mutually-exclusive higher band),
    otherwise {"effect_id", "substance", "amplifier", "duration_sec",
    "max_duration_sec", "nominal_duration_sec", "suppressed"}.
    Antagonist suppression windows persisted in peak_tracker cap amplifier while active.
    """
    p = plasma or {}
    d = depot or {}
    tot = {
        k: max(0.0, float(p.get(k, 0.0) or 0.0)) + max(0.0, float(d.get(k, 0.0) or 0.0))
        for k in PK_SPECS
    }
    tot_caf = tot["caffeine"]
    tot_thea = tot["theanine"]
    tot_alc = tot["alcohol"]
    tot_sug = tot["sugar"]
    tot_spi = tot["spice"]
    tot_warm = tot["warm_comfort"]
    tot_cold = tot["cold_shock"]
    eff_jit = max(0.0, tot_caf - 0.65 * tot_thea)
    is_late = float(hour_f) >= 21.0 or float(hour_f) < 7.0
    now_ts = float(now if now is not None else time.time())
    tr = peak_tracker if isinstance(peak_tracker, dict) else {}

    out: dict[str, dict[str, Any] | None] = {eid: None for eid in PK_BAND_ORDER}

    def _put(eid: str, amp: int, dur: float) -> None:
        nominal = float(dur)
        dur_use = max(60.0, float(dur))
        out[eid] = {
            "effect_id": eid,
            "substance": str(BAND_SPECS[eid]["substance"]),
            "amplifier": max(0, min(2, int(amp))),
            "duration_sec": dur_use,
            "max_duration_sec": dur_use,
            "nominal_duration_sec": nominal,
            "suppressed": False,
        }

    # Caffeine: 20.. -> caffeinated (amp1 >=80); >=190 & eff_jit>=165 -> caffeine_jitter (amp1 >=280)
    if tot_caf >= 20.0:
        if tot_caf >= 190.0 and eff_jit >= 165.0:
            _put("caffeine_jitter", 1 if tot_caf >= 280.0 else 0, BAND_SPECS["caffeine_jitter"]["base_duration_sec"])
        else:
            dur = min(6 * 3600.0, 3600.0 * 4.5 * max(0.6, math.log2(max(2.0, tot_caf / 12.0))))
            _put("caffeinated", 1 if tot_caf >= 80.0 else 0, dur)

    # Theanine / L-theanine calm
    if tot_thea >= 18.0:
        _put("zen_tea", 1 if tot_thea >= 55.0 else 0, BAND_SPECS["zen_tea"]["base_duration_sec"])

    # Alcohol: 6..25 tipsy (amp1 >=16); >=26 drunk (amp1 >=42)
    if tot_alc >= 6.0:
        alc_clear_sec = max(1800.0, (tot_alc / 8.5) * 3600.0)
        if tot_alc >= 26.0:
            _put("drunk", 1 if tot_alc >= 42.0 else 0, alc_clear_sec)
        else:
            _put("tipsy", 1 if tot_alc >= 16.0 else 0, alc_clear_sec)

    if tot_sug >= 12.0:
        _put("sugar_rush", 1 if tot_sug >= 35.0 else 0, BAND_SPECS["sugar_rush"]["base_duration_sec"])
    if tot_spi >= 0.8:
        _put("spicy_kick", 1 if tot_spi >= 2.0 else 0, BAND_SPECS["spicy_kick"]["base_duration_sec"])
    if tot_warm >= 0.70:
        _put("cozy_warmth", 1 if tot_warm >= 1.35 else 0, BAND_SPECS["cozy_warmth"]["base_duration_sec"])
    if tot_cold >= 0.75:
        _put("frost_chill", 1 if (tot_cold >= 1.5 or is_late) else 0, BAND_SPECS["frost_chill"]["base_duration_sec"])

    # Persistent antagonist suppression windows (anti-bounce-back after tea / cold drink)
    jit_until = float(tr.get("_suppress_caffeine_jitter_until", 0.0) or 0.0)
    if out["caffeine_jitter"] is not None and now_ts < jit_until:
        cap_amp = max(0, int(tr.get("_suppress_caffeine_jitter_amp", 0) or 0))
        out["caffeine_jitter"]["amplifier"] = min(out["caffeine_jitter"]["amplifier"], cap_amp)
        out["caffeine_jitter"]["suppressed"] = True

    spi_until = float(tr.get("_suppress_spicy_kick_until", 0.0) or 0.0)
    if out["spicy_kick"] is not None and now_ts < spi_until:
        cap_amp = max(0, int(tr.get("_suppress_spicy_kick_amp", 0) or 0))
        out["spicy_kick"]["amplifier"] = min(out["spicy_kick"]["amplifier"], cap_amp)
        out["spicy_kick"]["suppressed"] = True

    return out


class SubstanceMetabolismEngine:
    """
    Two-compartment oral Pharmacokinetics (PK) + Minecraft-style StatusEffectInstance Pharmacodynamics (PD).
    - Alcohol: Zero-order linear Michaelis-Menten hepatic ADH clearance (8.5 ml/h -> 0.0)
    - Caffeine/Theanine: First-order clearance with Minimum Effective Concentration (MEC) clean cutoff
    - Sugar: Fast glycemic pulse + optional post-peak sugar_crash
    - Spice / Warmth / Cold: Transient TRP sensory & thermal effects (~30 min half-life)
    """

    @staticmethod
    def _step_one_slice(
        plasma: dict[str, float],
        depot: dict[str, float],
        dt_h: float,
        *,
        stomach_load: float = 0.25,
    ) -> dict[str, Any]:
        meta_flags = {"alcohol_cleared_high": False}
        alc_before = float(plasma.get("alcohol", 0.0) or 0.0)
        for k, spec in PK_SPECS.items():
            p_val = max(0.0, float(plasma.get(k, 0.0) or 0.0))
            d_val = max(0.0, float(depot.get(k, 0.0) or 0.0))
            if p_val <= 0.0 and d_val <= 0.0:
                plasma.pop(k, None)
                depot.pop(k, None)
                continue

            # 1. Oral absorption depot -> plasma
            if d_val > 0.0 and dt_h > 0.0:
                tmax_h = max(0.08, float(spec.get("tmax_min", 25.0)) / 60.0)
                ka = math.log(2.0) / (tmax_h * 0.45)
                if k == "alcohol":
                    ka *= 0.72 if stomach_load >= 0.45 else 1.20
                absorbed = d_val * (1.0 - math.exp(-ka * dt_h))
                d_val = max(0.0, d_val - absorbed)
                p_val = min(float(spec.get("cap", 500.0)), p_val + absorbed)
                if d_val < (0.5 if k in {"caffeine", "theanine", "sugar"} else 0.08):
                    p_val = min(float(spec.get("cap", 500.0)), p_val + d_val)
                    d_val = 0.0

            # 2. Elimination (zero-order linear for alcohol; first-order / transient for others)
            if p_val > 0.0 and dt_h > 0.0:
                if spec.get("model") == "zero_order":
                    rate = float(spec.get("rate_per_h", 8.5))
                    p_val = max(0.0, p_val - rate * dt_h)
                else:
                    hl = max(0.25, float(spec.get("half_life_h", 2.0)))
                    p_val = p_val * math.pow(0.5, dt_h / hl)

            # 3. MEC cutoff once depot is empty (no 36h tail of 1mg!)
            mec = float(spec.get("mec", 0.20))
            if d_val <= 0.0 and p_val < mec:
                if k == "alcohol" and alc_before >= 28.0:
                    meta_flags["alcohol_cleared_high"] = True
                p_val = 0.0

            if p_val > 0.0:
                plasma[k] = round(p_val, 4)
            else:
                plasma.pop(k, None)
            if d_val > 0.0:
                depot[k] = round(d_val, 4)
            else:
                depot.pop(k, None)
        return meta_flags

    @staticmethod
    def step_pk_and_effects(
        plasma_loads: dict[str, Any],
        gut_depot: dict[str, Any],
        active_effects: list[Any],
        *,
        dt_hours: float,
        now: float,
        stomach_load: float = 0.25,
        hour_f: float = 12.0,
        peak_tracker: dict[str, Any] | None = None,
    ) -> tuple[dict[str, float], dict[str, float], list[Any]]:
        """Advance two-compartment PK over dt_hours and reconcile status effects.

        Pure copy-on-write for plasma_loads / gut_depot / active_effects (never mutates
        caller objects). Optional peak_tracker dict is updated in place and may be
        persisted as JSON (runtime_meta 'pk_peak_tracker_json').
        Returns (plasma, depot, next_effects) — 3-tuple unchanged.
        """
        from .models import StatusEffectInstance  # noqa: F401

        plasma = {k: round(float(v), 4) for k, v in (plasma_loads or {}).items() if k in PK_SPECS and float(v or 0) > 0.0}
        depot = {k: round(float(v), 4) for k, v in (gut_depot or {}).items() if k in PK_SPECS and float(v or 0) > 0.0}
        now_ts = float(now)
        dt_h_total = max(0.0, float(dt_hours or 0.0))
        start_ts = now_ts - dt_h_total * 3600.0
        effs = [
            SubstanceMetabolismEngine._clone_effect(ef)
            for ef in (active_effects or [])
            if ef is not None
        ]

        tracker: dict[str, Any] = peak_tracker if isinstance(peak_tracker, dict) else {}

        def _tot(k: str) -> float:
            return max(0.0, float(plasma.get(k, 0.0) or 0.0)) + max(0.0, float(depot.get(k, 0.0) or 0.0))

        cyc_peak: dict[str, float] = {}
        hist_peak: dict[str, float] = {}
        for k in PK_SPECS:
            cur_tot = _tot(k)
            cyc_peak[k] = max(0.0, float(tracker.get(f"_cycle_peak_{k}", 0.0) or 0.0), cur_tot)
            hist_peak[k] = max(0.0, float(tracker.get(f"peak_{k}", 0.0) or 0.0), cur_tot)

        init_alc = _tot("alcohol")
        init_sug = _tot("sugar")
        had_drunk_flag = (
            bool(tracker.get("_had_drunk", False))
            or cyc_peak["alcohol"] >= 28.0
            or init_alc >= 26.0
            or any(
                e.effect_id == "drunk" and _effect_managed_by(e) == "pk_concentration" and e.expires_at > start_ts
                for e in effs
            )
        )
        # Legacy restore fallback when only historical peak_<substance> was persisted
        if (
            "_had_drunk" not in tracker
            and "_cycle_peak_alcohol" not in tracker
            and float(tracker.get("peak_alcohol", 0.0) or 0.0) >= 28.0
            and init_alc >= 20.0
        ):
            had_drunk_flag = True
        had_sugar2_flag = (
            bool(tracker.get("_had_sugar2", False))
            or cyc_peak["sugar"] >= 35.0
            or init_sug >= 35.0
            or any(
                e.effect_id == "sugar_rush" and e.amplifier >= 1
                and _effect_managed_by(e) == "pk_concentration" and e.expires_at > start_ts
                for e in effs
            )
        )
        if (
            "_had_sugar2" not in tracker
            and "_cycle_peak_sugar" not in tracker
            and float(tracker.get("peak_sugar", 0.0) or 0.0) >= 35.0
            and init_sug >= 30.0
        ):
            had_sugar2_flag = True

        alc_mec = float(PK_SPECS["alcohol"].get("mec", 1.5))
        sug_mec = float(PK_SPECS["sugar"].get("mec", 4.0))
        last_alc_cross: float | None = None
        last_sugar_cross: float | None = None
        rem_h = dt_h_total
        elapsed_h = 0.0
        while rem_h > 1e-6:
            sl = min(0.15, rem_h)
            SubstanceMetabolismEngine._step_one_slice(plasma, depot, sl, stomach_load=stomach_load)
            elapsed_h += sl
            rem_h -= sl
            if rem_h < 0.0:
                rem_h = 0.0
            slice_end_ts = min(now_ts, start_ts + elapsed_h * 3600.0)

            for k in PK_SPECS:
                cur_tot = _tot(k)
                if cur_tot > cyc_peak[k]:
                    cyc_peak[k] = cur_tot
                if cur_tot > hist_peak[k]:
                    hist_peak[k] = cur_tot
                # Reset finished cycle peaks once substance is fully cleared from body
                if cur_tot <= 0.0 and k not in {"alcohol", "sugar"}:
                    cyc_peak[k] = 0.0

            tot_alc_now = _tot("alcohol")
            if tot_alc_now >= 26.0:
                had_drunk_flag = True
            if had_drunk_flag and tot_alc_now < alc_mec:
                last_alc_cross = slice_end_ts
                had_drunk_flag = False
                cyc_peak["alcohol"] = tot_alc_now
            elif tot_alc_now <= 0.0:
                cyc_peak["alcohol"] = 0.0

            tot_sug_now = _tot("sugar")
            if tot_sug_now >= 35.0:
                had_sugar2_flag = True
            if had_sugar2_flag and tot_sug_now < sug_mec:
                last_sugar_cross = slice_end_ts
                had_sugar2_flag = False
                cyc_peak["sugar"] = tot_sug_now
            elif tot_sug_now <= 0.0:
                cyc_peak["sugar"] = 0.0

        # Persist tracker keys in place (all JSON-native types)
        for k in PK_SPECS:
            tracker[f"peak_{k}"] = round(max(hist_peak[k], float(tracker.get(f"peak_{k}", 0.0) or 0.0)), 4)
            tracker[f"_cycle_peak_{k}"] = round(max(0.0, cyc_peak[k]), 4)
        tracker["_had_drunk"] = bool(had_drunk_flag)
        tracker["_had_sugar2"] = bool(had_sugar2_flag)
        if last_alc_cross is not None:
            tracker["_last_alc_cross_ts"] = float(last_alc_cross)
        else:
            tracker.setdefault("_last_alc_cross_ts", float(tracker.get("_last_alc_cross_ts", 0.0) or 0.0))
        if last_sugar_cross is not None:
            tracker["_last_sugar_cross_ts"] = float(last_sugar_cross)
        else:
            tracker.setdefault("_last_sugar_cross_ts", float(tracker.get("_last_sugar_cross_ts", 0.0) or 0.0))

        # Direct-apply / other non-PK cards survive strictly by their own expires_at;
        # pk_concentration cards are reconciled against current concentration bands.
        effs_live = [e for e in effs if float(e.expires_at) > now_ts]
        next_effs = SubstanceMetabolismEngine._sync_pk_bands(
            effs_live, plasma, depot, now_ts=now_ts, hour_f=hour_f, tracker=tracker
        )

        # Biphasic follow-ups anchored to exact threshold-crossing time t_cross (not wake-up `now`).
        # Cards whose window (t_cross + duration) already elapsed before `now` are NOT spawned.
        if last_alc_cross is not None and last_alc_cross + 7200.0 > now_ts:
            ho = SubstanceMetabolismEngine._make_effect(
                "hangover", amplifier=0, duration_sec=7200.0,
                now=last_alc_cross, sources=["醒酒后劲"], ambient=True, managed_by="direct_apply",
            )
            ho.expires_at = last_alc_cross + 7200.0
            next_effs = SubstanceMetabolismEngine._upsert_effect(next_effs, ho, now=now_ts)
        if last_sugar_cross is not None and last_sugar_cross + 3600.0 > now_ts:
            sc = SubstanceMetabolismEngine._make_effect(
                "sugar_crash", amplifier=0, duration_sec=3600.0,
                now=last_sugar_cross, sources=["甜食血糖回落"], ambient=True, managed_by="direct_apply",
            )
            sc.expires_at = last_sugar_cross + 3600.0
            next_effs = SubstanceMetabolismEngine._upsert_effect(next_effs, sc, now=now_ts)

        next_effs = [e for e in next_effs if float(e.expires_at) > now_ts]
        return plasma, depot, next_effs

    @staticmethod
    def _clone_effect(ef: Any) -> Any:
        from .models import StatusEffectInstance

        if isinstance(ef, StatusEffectInstance):
            return copy.deepcopy(ef)
        if isinstance(ef, dict):
            return StatusEffectInstance.from_dict(copy.deepcopy(ef))
        return copy.deepcopy(ef)

    @staticmethod
    def _make_effect(
        effect_id: str,
        *,
        amplifier: int = 0,
        duration_sec: float = 3600.0,
        now: float = 0.0,
        sources: list[str] | None = None,
        ambient: bool = False,
        managed_by: str = "",
    ) -> Any:
        from .models import StatusEffectInstance

        meta = _STATUS_EFFECT_META.get(effect_id, {})
        amp = max(0, min(2, int(amplifier)))
        mods, cue = _effect_modifiers_and_cue(effect_id, amp)

        now_ts = float(now or time.time())
        dur = max(60.0, float(duration_sec))
        clean_sources: list[str] = []
        for s in sources or []:
            s_str = str(s).strip()
            if s_str and s_str not in clean_sources:
                clean_sources.append(s_str)
        return StatusEffectInstance(
            effect_id=str(effect_id),
            name=str(meta.get("name") or effect_id),
            icon=str(meta.get("icon") or "✨"),
            category=str(meta.get("category") or "positive"),
            amplifier=amp,
            max_duration_sec=dur,
            expires_at=now_ts + dur,
            source_items=clean_sources[:4],
            ambient=bool(ambient),
            cue_text=cue,
            modifiers=mods,
            managed_by=str(managed_by or ""),
        )

    @staticmethod
    def _upsert_effect(
        effs: list[Any],
        new_ef: Any,
        *,
        same_key_only: bool | None = None,
        now: float | None = None,
    ) -> list[Any]:
        """Copy-on-write MC-style status effect merge.

        Identity is (effect_id, managed_by) by default (same_key_only is None or True),
        so a direct_apply buff and a pk_concentration buff of the same effect_id coexist
        without overwriting each other. Pass same_key_only=False to match by effect_id only.
        - Higher amplifier overrides level & duration (returns new object, source_items <=4).
        - Equal amplifier keeps max(expires_at) and monotonic max_duration_sec.
        - Lower amplifier keeps original high-tier card's expires_at & max_duration_sec
          completely unchanged (never extends a higher-tier buff!).
        Never mutates effs, old items, or new_ef.
        """
        out = [SubstanceMetabolismEngine._clone_effect(e) for e in (effs or []) if e is not None]
        new_c = SubstanceMetabolismEngine._clone_effect(new_ef)
        new_mgr = _effect_managed_by(new_c)
        new_c.managed_by = new_mgr
        new_srcs = [str(s) for s in (new_c.source_items or []) if str(s).strip()]

        for i, old in enumerate(out):
            same_id = str(old.effect_id) == str(new_c.effect_id)
            if same_key_only is False:
                matched = same_id
            else:
                matched = same_id and _effect_managed_by(old) == new_mgr
            if not matched:
                continue

            old_sources = [str(s) for s in (old.source_items or []) if str(s).strip()]
            merged_sources = list(dict.fromkeys(old_sources + new_srcs))[:4]
            if new_c.amplifier > old.amplifier:
                merged = SubstanceMetabolismEngine._clone_effect(new_c)
                merged.managed_by = new_mgr
                merged.amplifier = int(new_c.amplifier)
                merged.max_duration_sec = max(60.0, float(new_c.max_duration_sec))
                merged.expires_at = float(new_c.expires_at)
                merged.source_items = merged_sources
                out[i] = merged
            elif new_c.amplifier == old.amplifier:
                merged_exp = max(float(old.expires_at), float(new_c.expires_at))
                merged_max = max(float(old.max_duration_sec), float(new_c.max_duration_sec))
                if now is not None:
                    merged_max = max(merged_max, merged_exp - float(now))
                old.amplifier = int(old.amplifier)
                old.expires_at = merged_exp
                old.max_duration_sec = max(60.0, merged_max)
                old.source_items = merged_sources
                if not (old.modifiers or {}) and (new_c.modifiers or {}):
                    old.modifiers = dict(new_c.modifiers)
                if not old.cue_text and new_c.cue_text:
                    old.cue_text = new_c.cue_text
            else:
                # Lower amplifier: keep higher-tier expires_at and max_duration_sec untouched.
                old.source_items = merged_sources
            return out

        appended = SubstanceMetabolismEngine._clone_effect(new_c)
        appended.managed_by = new_mgr
        appended.source_items = new_srcs[:4]
        out.append(appended)
        return out

    @staticmethod
    def _sync_pk_bands(
        effs: list[Any],
        plasma: dict[str, Any],
        depot: dict[str, Any],
        *,
        now_ts: float,
        hour_f: float,
        tracker: dict[str, Any] | None = None,
        added: dict[str, float] | None = None,
        item_name: str = "",
    ) -> list[Any]:
        """Reconcile managed_by == 'pk_concentration' cards against _evaluate_pk_bands.

        - Cards with managed_by == 'direct_apply' (even with the same effect_id) are never
          removed, downgraded or overwritten here.
        - Active bands continuously renew expires_at and authoritatively track band tier
          (both upgrade and downgrade as concentration changes).
        - Bands whose concentration drops below threshold have their PK card removed.
        """
        bands = _evaluate_pk_bands(plasma, depot, hour_f, now=now_ts, peak_tracker=tracker)
        existing_pk: dict[str, Any] = {}
        for ef in effs:
            eid = str(getattr(ef, "effect_id", "") or "")
            if _effect_managed_by(ef) == "pk_concentration" and eid in _PK_BAND_ID_SET and eid not in existing_pk:
                existing_pk[eid] = ef

        pk_cards: dict[str, Any] = {}
        for eid in PK_BAND_ORDER:
            b = bands.get(eid)
            if b is None:
                continue
            old = existing_pk.get(eid)
            srcs = list(old.source_items or []) if old is not None else []
            sub_k = str(b["substance"])
            if item_name and added and float(added.get(sub_k, 0.0) or 0.0) > 0.0:
                srcs = srcs + [item_name]
            srcs = list(dict.fromkeys(str(s) for s in srcs if str(s).strip()))[:4]
            card = SubstanceMetabolismEngine._make_effect(
                eid,
                amplifier=int(b["amplifier"]),
                duration_sec=float(b["duration_sec"]),
                now=now_ts,
                sources=srcs,
                ambient=bool(old.ambient) if old is not None else False,
                managed_by="pk_concentration",
            )
            if b.get("suppressed") and old is not None and int(old.amplifier) == int(b["amplifier"]):
                # During antagonist suppression window do not stretch shortened duration back up
                card.expires_at = min(card.expires_at, max(now_ts + 60.0, float(old.expires_at)))
            pk_cards[eid] = card

        result: list[Any] = []
        emitted_pk: set[str] = set()
        for ef in effs:
            if float(ef.expires_at) <= now_ts:
                continue
            eid = str(getattr(ef, "effect_id", "") or "")
            if _effect_managed_by(ef) == "pk_concentration" and eid in _PK_BAND_ID_SET:
                if eid in pk_cards and eid not in emitted_pk:
                    result.append(pk_cards[eid])
                    emitted_pk.add(eid)
            else:
                result.append(ef)
        for eid in PK_BAND_ORDER:
            if eid in pk_cards and eid not in emitted_pk:
                result.append(pk_cards[eid])
                emitted_pk.add(eid)
        return result

    @staticmethod
    def apply_direct_effects(
        active_effects: list[Any],
        direct_effects: list[dict],
        *,
        now: float | None = None,
        item_name: str = "食物",
    ) -> list[Any]:
        """Apply direct timed StatusEffects (managed_by='direct_apply') copy-on-write.

        Each item in direct_effects is a dict like:
          {"effect_id": "caffeine_jitter", "amplifier": 0, "duration_sec": 1800}
        Optional keys: sources (list[str]), ambient (bool), modifiers (dict),
        name, icon, category, cue_text/cue, max_duration_sec, expires_at.
        Unknown effect_id falls back to safe name/icon defaults. Even PK-named effect_ids
        become managed_by="direct_apply" cards here, merging only with other direct_apply
        cards of the same effect_id.
        """
        now_ts = float(now if now is not None else time.time())
        out: list[Any] = []
        for ef in active_effects or []:
            if ef is None:
                continue
            cloned = SubstanceMetabolismEngine._clone_effect(ef)
            if float(cloned.expires_at) > now_ts:
                cloned.managed_by = _effect_managed_by(cloned)
                out.append(cloned)

        for spec in direct_effects or []:
            if not isinstance(spec, dict):
                continue
            eid = str(spec.get("effect_id") or "").strip()
            if not eid:
                continue
            raw_dur = spec.get("duration_sec")
            if raw_dur is None:
                raw_dur = spec.get("duration", 3600.0)
            try:
                dur = float(raw_dur or 3600.0)
            except (TypeError, ValueError):
                dur = 3600.0
            try:
                amp = int(spec.get("amplifier", 0) or 0)
            except (TypeError, ValueError):
                amp = 0
            srcs_raw = spec.get("sources")
            srcs = [str(s) for s in srcs_raw if str(s).strip()] if isinstance(srcs_raw, list) else [item_name]
            card = SubstanceMetabolismEngine._make_effect(
                eid,
                amplifier=amp,
                duration_sec=dur,
                now=now_ts,
                sources=srcs,
                ambient=bool(spec.get("ambient", False)),
                managed_by="direct_apply",
            )
            card.managed_by = "direct_apply"
            if spec.get("name"):
                card.name = str(spec["name"])
            if spec.get("icon"):
                card.icon = str(spec["icon"])
            if spec.get("category"):
                card.category = str(spec["category"])
            if spec.get("cue_text") or spec.get("cue"):
                card.cue_text = str(spec.get("cue_text") or spec.get("cue"))
            if isinstance(spec.get("modifiers"), dict):
                merged_mods = dict(card.modifiers or {})
                for mk, mv in spec["modifiers"].items():
                    if isinstance(mv, (int, float)):
                        merged_mods[str(mk)] = float(mv)
                card.modifiers = merged_mods
            if spec.get("max_duration_sec") is not None:
                card.max_duration_sec = max(60.0, float(spec["max_duration_sec"]))
            if spec.get("expires_at") is not None:
                card.expires_at = float(spec["expires_at"])
                if card.expires_at <= now_ts:
                    continue
            out = SubstanceMetabolismEngine._upsert_effect(out, card, now=now_ts)
        return out

    @staticmethod
    def decay_loads(loads: dict[str, Any], dt_hours: float) -> dict[str, float]:
        plasma, _, _ = SubstanceMetabolismEngine.step_pk_and_effects(
            loads, {}, [], dt_hours=dt_hours, now=time.time()
        )
        return plasma

    @staticmethod
    def ingest(loads: dict[str, Any], phys_effects: dict[str, Any], *, portions: int = 1) -> dict[str, float]:
        out = {k: float((loads or {}).get(k, 0.0) or 0.0) for k in PK_SPECS}
        mult = max(1, int(portions))
        for k, spec in PK_SPECS.items():
            delta = float((phys_effects or {}).get(k, 0.0) or 0.0) * mult
            if delta > 0:
                out[k] = round(min(out[k] + delta, float(spec.get("cap", 500.0))), 4)
        return {k: v for k, v in out.items() if v > 0.01}

    @staticmethod
    def ingest_with_effects(
        plasma_loads: dict[str, Any],
        gut_depot: dict[str, Any],
        active_effects: list[Any],
        phys_effects: dict[str, Any],
        *,
        item_name: str,
        category: str = "food",
        portions: int = 1,
        stomach_load: float = 0.25,
        now: float | None = None,
        peak_tracker: dict[str, Any] | None = None,
    ) -> tuple[dict[str, float], dict[str, float], list[Any], list[str]]:
        """
        Two-compartment ingestion + MC StatusEffect creation/upgrade + pharmacological antidote resolution.
        Returns (new_plasma, new_depot, new_effects, interaction_notes).

        Pure copy-on-write: plasma_loads, gut_depot and active_effects (and contained
        StatusEffectInstance objects / dicts) are never mutated. Optional peak_tracker
        dict is updated in place with historical peaks, cycle peaks and antagonist windows.
        """
        from datetime import datetime

        now_ts = float(now if now is not None else time.time())
        hour_f = datetime.fromtimestamp(now_ts).hour + datetime.fromtimestamp(now_ts).minute / 60.0
        plasma = {k: float((plasma_loads or {}).get(k, 0.0) or 0.0) for k in PK_SPECS}
        depot = {k: float((gut_depot or {}).get(k, 0.0) or 0.0) for k in PK_SPECS}
        effs = [
            SubstanceMetabolismEngine._clone_effect(ef)
            for ef in (active_effects or [])
            if ef is not None
            and float(ef.expires_at if hasattr(ef, "expires_at") else (ef or {}).get("expires_at", 0.0) or 0.0) > now_ts
        ]
        for e in effs:
            e.managed_by = _effect_managed_by(e)

        tracker: dict[str, Any] = peak_tracker if isinstance(peak_tracker, dict) else {}

        mult = max(1, int(portions))
        fast_frac = 0.78 if category == "drink" else 0.65
        added: dict[str, float] = {}
        for k, spec in PK_SPECS.items():
            delta = float((phys_effects or {}).get(k, 0.0) or 0.0) * mult
            if delta > 0:
                added[k] = delta
                imm = delta * fast_frac
                dep = delta * (1.0 - fast_frac)
                cap = float(spec.get("cap", 500.0))
                plasma[k] = round(min(cap, plasma[k] + imm), 4)
                depot[k] = round(min(cap, depot[k] + dep), 4)

        notes: list[str] = []
        hyd_delta = float((phys_effects or {}).get("hydration", 0.0) or 0.0) * mult
        sat_delta = float((phys_effects or {}).get("satiety", 0.0) or 0.0) * mult
        thermal = str((phys_effects or {}).get("thermal") or "none").lower()

        # --- Pharmacological Antidotes / Counter-Effects (MC Milk/Remedy mechanics) ---
        # Explicit antidotes run ONLY on our private deep-cloned effs list.
        # 1. Warm water / soup / honey hydration cures frost_chill (explicit remedy antidote,
        #    including direct_apply frost_chill) and halves hangover remaining duration.
        if added.get("warm_comfort", 0.0) >= 0.40 or (hyd_delta >= 0.12 and thermal != "cold"):
            had_chill = any(e.effect_id == "frost_chill" for e in effs)
            if had_chill:
                effs = [e for e in effs if e.effect_id != "frost_chill"]
                plasma.pop("cold_shock", None)
                depot.pop("cold_shock", None)
                notes.append("温热驱散了胃里的寒意")
            hangover_halved = False
            for e in effs:
                if e.effect_id == "hangover":
                    rem = max(60.0, (e.expires_at - now_ts) * 0.5)
                    e.expires_at = now_ts + rem
                    hangover_halved = True
            if hangover_halved:
                notes.append("温水舒缓了宿醉头痛与口渴")

        # 2. Tea (L-theanine) buffers caffeine_jitter and writes a persistent suppression window
        #    so unabsorbed gut depot rebound cannot immediately restore the downgraded tier.
        tea_dose = added.get("theanine", 0.0) >= 15.0
        j_cap_amp: int | None = None
        jitter_note = False
        if tea_dose:
            for e in effs:
                if e.effect_id == "caffeine_jitter":
                    if e.amplifier > 0:
                        new_amp = max(0, int(e.amplifier) - 1)
                        mods, cue = _effect_modifiers_and_cue("caffeine_jitter", new_amp)
                        e.amplifier = new_amp
                        e.modifiers = mods
                        e.cue_text = cue
                    else:
                        e.expires_at = now_ts + max(60.0, (e.expires_at - now_ts) * 0.5)
                        new_amp = 0
                    j_cap_amp = new_amp if j_cap_amp is None else min(j_cap_amp, new_amp)
                    jitter_note = True

        # 3. Cold drink cools excessive spicy_kick + persistent short suppression window
        cold_spice_antidote = added.get("cold_shock", 0.0) >= 0.70 or thermal == "cold"
        s_cap_amp: int | None = None
        spice_note = False
        if cold_spice_antidote:
            for e in effs:
                if e.effect_id == "spicy_kick":
                    new_amp = max(0, int(e.amplifier) - 1)
                    mods, cue = _effect_modifiers_and_cue("spicy_kick", new_amp)
                    e.amplifier = new_amp
                    e.modifiers = mods
                    e.cue_text = cue
                    e.expires_at = now_ts + max(60.0, (e.expires_at - now_ts) * 0.45)
                    s_cap_amp = new_amp if s_cap_amp is None else min(s_cap_amp, new_amp)
                    spice_note = True

        # 4. Daytime black coffee clears sugar_crash
        if added.get("caffeine", 0.0) >= 40.0 and (7.0 <= hour_f <= 18.0):
            if any(e.effect_id == "sugar_crash" for e in effs):
                effs = [e for e in effs if e.effect_id != "sugar_crash"]
                notes.append("咖啡因拉回了糖晕犯困的精神")

        # Persist antagonist suppression windows & peak loads into peak_tracker
        tot_caf = plasma.get("caffeine", 0.0) + depot.get("caffeine", 0.0)
        tot_thea = plasma.get("theanine", 0.0) + depot.get("theanine", 0.0)
        tot_alc = plasma.get("alcohol", 0.0) + depot.get("alcohol", 0.0)
        tot_sug = plasma.get("sugar", 0.0) + depot.get("sugar", 0.0)
        tot_spi = plasma.get("spice", 0.0) + depot.get("spice", 0.0)
        tot_warm = plasma.get("warm_comfort", 0.0) + depot.get("warm_comfort", 0.0)
        tot_cold = plasma.get("cold_shock", 0.0) + depot.get("cold_shock", 0.0)

        eff_jit = max(0.0, tot_caf - 0.65 * tot_thea)
        if tea_dose and (jitter_note or (tot_caf >= 190.0 and eff_jit >= 165.0)):
            if j_cap_amp is None:
                raw_j_amp = 1 if tot_caf >= 280.0 else 0
                j_cap_amp = max(0, raw_j_amp - 1)
            old_until = float(tracker.get("_suppress_caffeine_jitter_until", 0.0) or 0.0)
            old_cap = max(0, int(tracker.get("_suppress_caffeine_jitter_amp", 0) or 0))
            if now_ts < old_until:
                j_cap_amp = min(old_cap, j_cap_amp)
            tracker["_suppress_caffeine_jitter_until"] = now_ts + 1800.0
            tracker["_suppress_caffeine_jitter_amp"] = int(j_cap_amp)
            if jitter_note and "茶氨酸缓和了咖啡因带来的心悸焦躁" not in notes:
                notes.append("茶氨酸缓和了咖啡因带来的心悸焦躁")

        if cold_spice_antidote and (spice_note or tot_spi >= 0.8):
            if s_cap_amp is None:
                raw_s_amp = 1 if tot_spi >= 2.0 else 0
                s_cap_amp = max(0, raw_s_amp - 1)
            old_until_s = float(tracker.get("_suppress_spicy_kick_until", 0.0) or 0.0)
            old_cap_s = max(0, int(tracker.get("_suppress_spicy_kick_amp", 0) or 0))
            if now_ts < old_until_s:
                s_cap_amp = min(old_cap_s, s_cap_amp)
            tracker["_suppress_spicy_kick_until"] = now_ts + 900.0
            tracker["_suppress_spicy_kick_amp"] = int(s_cap_amp)
            if spice_note:
                notes.append("冰凉顺住了喉咙里的辣意")

        for k in PK_SPECS:
            cur_tot = max(0.0, plasma.get(k, 0.0) + depot.get(k, 0.0))
            tracker[f"peak_{k}"] = round(max(float(tracker.get(f"peak_{k}", 0.0) or 0.0), cur_tot), 4)
            tracker[f"_cycle_peak_{k}"] = round(max(float(tracker.get(f"_cycle_peak_{k}", 0.0) or 0.0), cur_tot), 4)
        if tot_alc >= 26.0:
            tracker["_had_drunk"] = True
        else:
            tracker.setdefault("_had_drunk", False)
        if tot_sug >= 35.0:
            tracker["_had_sugar2"] = True
        else:
            tracker.setdefault("_had_sugar2", False)

        # --- Band-driven spawn / renewal (shares _evaluate_pk_bands thresholds) ---
        effs = SubstanceMetabolismEngine._sync_pk_bands(
            effs, plasma, depot, now_ts=now_ts, hour_f=hour_f, tracker=tracker, added=added, item_name=item_name
        )

        if stomach_load + sat_delta >= 0.72 and sat_delta >= 0.18:
            effs = SubstanceMetabolismEngine._upsert_effect(
                effs,
                SubstanceMetabolismEngine._make_effect(
                    "well_fed", amplifier=0, duration_sec=3600.0, now=now_ts,
                    sources=[item_name], managed_by="direct_apply",
                ),
                now=now_ts,
            )

        clean_p = {k: round(v, 4) for k, v in plasma.items() if v > 0.01}
        clean_d = {k: round(v, 4) for k, v in depot.items() if v > 0.01}
        effs = [e for e in effs if float(e.expires_at) > now_ts]
        return clean_p, clean_d, effs, notes

    @staticmethod
    def evaluate_effects(
        loads: dict[str, Any],
        *,
        active_effects: list[Any] | None = None,
        hour_f: float = 12.0,
        now: float | None = None,
        gut_depot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Aggregate modifiers/cues from live direct_apply cards + PK concentration cards/bands.

        Unlike legacy all-or-nothing `if live_effs`, direct timed cards and PK concentration
        sources are evaluated independently and combined:
        - Live direct_apply cards always contribute their modifiers/cues.
        - Live pk_concentration cards contribute their card modifiers/cues.
        - Any concentration band currently above threshold (from _evaluate_pk_bands, sharing
          ingest_with_effects thresholds) whose effect_id is not already represented by a
          live pk_concentration card is added once from band data.
        alcohol_state is 'drunk' for any live drunk tier (never 'hangover_risk'); grade-II
        hangover risk is exposed via boolean 'hangover_risk'.
        """
        from .models import StatusEffectInstance

        now_ts = float(now if now is not None else time.time())
        bands = _evaluate_pk_bands(loads, gut_depot or {}, hour_f, now=now_ts)

        live_effs: list[Any] = []
        for raw in active_effects or []:
            if raw is None:
                continue
            ef = raw if isinstance(raw, StatusEffectInstance) else StatusEffectInstance.from_dict(raw)
            if float(ef.expires_at) > now_ts:
                live_effs.append(ef)

        cues: list[str] = []
        totals = {
            "sleep_drive_offset": 0.0,
            "frag_bump": 0.0,
            "desire_offset": 0.0,
            "extra_hydration_drain": 0.0,
            "social_regen_bonus": 0.0,
            "thermal_body_offset": 0.0,
        }
        has_drunk = False
        has_tipsy = False
        has_hangover = False
        hangover_risk = False
        caffeine_overdose = False

        def _accum(effect_id: str, amplifier: int, cue_text: str, modifiers: dict[str, Any]) -> None:
            nonlocal has_drunk, has_tipsy, has_hangover, hangover_risk, caffeine_overdose
            if cue_text and cue_text not in cues:
                cues.append(cue_text)
            m = modifiers or {}
            for key in totals:
                totals[key] += float(m.get(key, 0.0) or 0.0)
            if effect_id == "drunk":
                has_drunk = True
                if int(amplifier or 0) >= 1:
                    hangover_risk = True
            elif effect_id == "tipsy":
                has_tipsy = True
            elif effect_id == "hangover":
                has_hangover = True
            elif effect_id == "caffeine_jitter":
                caffeine_overdose = True

        # 1. Live direct_apply cards (independent timed buffs)
        for ef in live_effs:
            if _effect_managed_by(ef) != "pk_concentration":
                _accum(str(ef.effect_id), int(ef.amplifier or 0), str(ef.cue_text or ""), ef.modifiers or {})

        # 2. Live pk_concentration cards
        present_pk_ids: set[str] = set()
        for ef in live_effs:
            if _effect_managed_by(ef) == "pk_concentration":
                eid = str(ef.effect_id)
                present_pk_ids.add(eid)
                _accum(eid, int(ef.amplifier or 0), str(ef.cue_text or ""), ef.modifiers or {})

        # 3. Supplement missing concentration bands that have no live PK card yet
        #    (prevents premature drop after fixed timer expiry and avoids duplicate counting).
        for eid in PK_BAND_ORDER:
            b = bands.get(eid)
            if b is None or eid in present_pk_ids:
                continue
            # Do not stack mutually-exclusive PK sibling bands if sibling PK card is live
            if (eid == "drunk" and "tipsy" in present_pk_ids) or (eid == "tipsy" and "drunk" in present_pk_ids):
                continue
            if (eid == "caffeine_jitter" and "caffeinated" in present_pk_ids) or (
                eid == "caffeinated" and "caffeine_jitter" in present_pk_ids
            ):
                continue
            tmp = SubstanceMetabolismEngine._make_effect(
                eid,
                amplifier=int(b["amplifier"]),
                duration_sec=float(b["duration_sec"]),
                now=now_ts,
            )
            _accum(eid, tmp.amplifier, tmp.cue_text, tmp.modifiers)

        # Acute caffeine overdose threshold double-check (concentration-based)
        caf_tot = max(0.0, float((loads or {}).get("caffeine", 0.0) or 0.0)) + max(
            0.0, float((gut_depot or {}).get("caffeine", 0.0) or 0.0)
        )
        thea_tot = max(0.0, float((loads or {}).get("theanine", 0.0) or 0.0)) + max(
            0.0, float((gut_depot or {}).get("theanine", 0.0) or 0.0)
        )
        if caf_tot >= 190.0 and max(0.0, caf_tot - 0.65 * thea_tot) >= 165.0:
            caffeine_overdose = True

        if has_drunk:
            alcohol_state = "drunk"
        elif has_tipsy:
            alcohol_state = "tipsy"
        elif has_hangover:
            alcohol_state = "hangover"
        else:
            alcohol_state = "sober"

        return {
            "cues": cues[:3],
            "sleep_drive_offset": round(totals["sleep_drive_offset"], 4),
            "frag_bump": round(totals["frag_bump"], 4),
            "desire_offset": round(totals["desire_offset"], 4),
            "extra_hydration_drain": round(totals["extra_hydration_drain"], 4),
            "social_regen_bonus": round(totals["social_regen_bonus"], 4),
            "thermal_body_offset": round(totals["thermal_body_offset"], 2),
            "alcohol_state": alcohol_state,
            "caffeine_overdose": caffeine_overdose,
            "hangover_risk": hangover_risk,
        }


def drank_over_check(drunk_just_ended: bool, plasma: dict[str, float], depot: dict[str, float], alc_peak: float) -> bool:
    return bool(drunk_just_ended or (alc_peak >= 32.0 and "alcohol" not in plasma and "alcohol" not in depot))

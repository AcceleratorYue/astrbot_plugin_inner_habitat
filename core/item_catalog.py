from __future__ import annotations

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

# Differentiated half-lives (hours) per physiological substance dimension
SUBSTANCE_HALF_LIFE_HOURS: dict[str, float] = {
    "caffeine": 5.0,      # mg (alertness / jitter / sleep interference)
    "theanine": 3.0,      # mg (calm / anxiety relief / balances caffeine)
    "alcohol": 2.5,       # ml pure ethanol eq (tipsy -> drunk -> hangover)
    "sugar": 1.5,         # g (quick energy lift -> sugar crash/cloying)
    "spice": 2.0,         # scoville tier units (warmth -> throat dryness/burn)
    "warm_comfort": 2.0,  # comfort warmth units (stomach/emotional soothing)
    "cold_shock": 1.0,    # iced drink/dessert units (cooling -> tummy chill)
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

    # 4. Lookup canonical profile (explicit ingredient override -> catalog -> heuristic)
    prof = match_catalog_profile(clean_name, cat_pool)
    is_explicit_ing = (preferred_container == "ingredient_box") or str(props.get("category") or "") == "ingredient"
    if prof is None:
        prof = heuristic_fallback_profile(clean_name, act_kind=act_kind, physical_props=props)
        if is_explicit_ing:
            prof.category = "ingredient"
            prof.craft_role = "base"
            prof.shelf_life_hours = max(prof.shelf_life_hours, 720.0)

    # Whimsical / abstract non-food entities -> curio:* isolated in dimension_vault!
    is_curio = (
        prof.category == "keepsake" and prof.item_key != "star_sand"
    ) or (
        prof.inedible and prof.category not in {"ingredient", "decor", "outfit", "keepsake"}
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

    cat = "curio" if is_curio else ("ingredient" if is_explicit_ing else prof.category)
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
    elif is_curio or cat == "decor":
        container = "dimension_vault" if is_curio else "desk"
    elif cat == "ingredient":
        container = "ingredient_box"
    elif int(servings) > 1 or prof.shelf_life_hours >= 720.0:
        container = "pantry"
    else:
        container = "desk"

    if is_curio:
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
        return heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)

    try:
        resp = await call_llm_with_safe_fallback(
            context,
            chat_provider_id=gm_health.provider_id,
            prompt=f"请推断以下新入库物品的真实物理、饮食/手作属性卡片：\n物品名称：{name}\n动作类型：{act_kind}\n附带线索：{json.dumps(physical_props or {}, ensure_ascii=False)}",
            system_prompt=GM_ITEM_PROFILE_SYSTEM_PROMPT,
            fallback_provider_ids=getattr(gm_health, "fallback_ids", None) or None,
        )
        raw_txt = str(getattr(resp, "completion_text", "") or "").strip()
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw_txt, re.S)
        js = m.group(1) if m else raw_txt[raw_txt.find("{") : raw_txt.rfind("}") + 1]
        data = json.loads(js)
        if not isinstance(data, dict):
            return heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)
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
    except Exception:
        return heuristic_fallback_profile(name, act_kind=act_kind, physical_props=physical_props)


class SubstanceMetabolismEngine:
    """
    Per-substance pharmacokinetic decay & differentiated inverted-U physiological/affective projection.
    NO generic one-size-fits-all template! Each compound drives distinct sensations & circadian/affect hooks.
    """

    @staticmethod
    def decay_loads(loads: dict[str, Any], dt_hours: float) -> dict[str, float]:
        if dt_hours <= 0:
            return {k: round(float(v), 4) for k, v in (loads or {}).items() if k in SUBSTANCE_HALF_LIFE_HOURS and float(v or 0) > 0.01}
        out: dict[str, float] = {}
        for k, hl in SUBSTANCE_HALF_LIFE_HOURS.items():
            val = float((loads or {}).get(k, 0.0) or 0.0)
            if val <= 0:
                continue
            nv = val * math.pow(0.5, dt_hours / hl)
            if nv >= (1.0 if k in {"caffeine", "theanine", "sugar"} else 0.15):
                out[k] = round(nv, 4)
        return out

    @staticmethod
    def ingest(loads: dict[str, Any], phys_effects: dict[str, Any], *, portions: int = 1) -> dict[str, float]:
        out = {k: float((loads or {}).get(k, 0.0) or 0.0) for k in SUBSTANCE_HALF_LIFE_HOURS}
        mult = max(1, int(portions))
        for k in SUBSTANCE_HALF_LIFE_HOURS:
            delta = float((phys_effects or {}).get(k, 0.0) or 0.0) * mult
            if delta > 0:
                out[k] = round(min(out[k] + delta, 600.0 if k in {"caffeine", "theanine", "sugar"} else 120.0), 4)
        return {k: v for k, v in out.items() if v > 0.01}

    @staticmethod
    def evaluate_effects(loads: dict[str, Any], *, hour_f: float = 12.0) -> dict[str, Any]:
        """
        Compute differentiated per-substance physiological effects:
        Returns non-numeric somatic cues + circadian modifiers + alcohol/mood modulators.
        """
        caf = float((loads or {}).get("caffeine", 0.0) or 0.0)
        thea = float((loads or {}).get("theanine", 0.0) or 0.0)
        alc = float((loads or {}).get("alcohol", 0.0) or 0.0)
        sug = float((loads or {}).get("sugar", 0.0) or 0.0)
        spi = float((loads or {}).get("spice", 0.0) or 0.0)
        warm = float((loads or {}).get("warm_comfort", 0.0) or 0.0)
        cold = float((loads or {}).get("cold_shock", 0.0) or 0.0)

        cues: list[str] = []
        sleep_drive_offset = 0.0
        frag_bump = 0.0
        desire_offset = 0.0
        extra_hydration_drain = 0.0
        alcohol_state = "sober"  # sober | tipsy | drunk | hangover_risk

        # 1. Caffeine (inverted-U, balanced partly by L-theanine)
        effective_jitter = max(0.0, caf - 0.65 * thea)
        if 20.0 <= caf < 80.0:
            sleep_drive_offset -= 0.06
            desire_offset += 0.03
            cues.append("刚带了点咖啡因，思绪比刚才清亮了些")
        elif 80.0 <= caf < 190.0:
            sleep_drive_offset -= 0.14
            desire_offset += 0.07
            cues.append("提神劲头正合适，脑子转得轻快专注")
        elif caf >= 190.0:
            sleep_drive_offset -= 0.24
            if effective_jitter >= 165.0:
                frag_bump += 0.08
                desire_offset -= 0.05
                cues.append("今天咖啡因摄入有点过量，心跳偏快、指尖微颤，夜里容易睡不踏实")
            else:
                cues.append("精神绷得很清醒，但带着点过度亢奋")

        # 2. Theanine (calmness & smoothing)
        if thea >= 18.0 and caf < 190.0:
            desire_offset += 0.02
            cues.append("茶香的安神感还在，心里沉静温顺")

        # 3. Alcohol (explicitly supported special states: 微醺 -> 醉意 -> 断片/宿醉)
        if 6.0 <= alc < 20.0:
            alcohol_state = "tipsy"
            desire_offset += 0.08
            cues.append("带着一点微醺热意，脸颊微烫、说话更直白柔软，平时端着的防备松了不少")
        elif 20.0 <= alc < 40.0:
            alcohol_state = "drunk"
            sleep_drive_offset += 0.10
            desire_offset += 0.02
            cues.append("酒劲上来了，眼神有点迷蒙发软，反应慢半拍却格外爱粘人唠叨")
        elif alc >= 40.0:
            alcohol_state = "hangover_risk"
            sleep_drive_offset += 0.22
            frag_bump += 0.12
            desire_offset -= 0.18
            cues.append("喝过头了，脑袋晕沉沉的随时快断片，急需躺下喝水醒酒")

        # 4. Sugar (short uplift -> cloying/crash)
        if 12.0 <= sug < 45.0:
            desire_offset += 0.04
            cues.append("甜味化在嘴里，连带着心情轻快发甜")
        elif sug >= 45.0:
            sleep_drive_offset += 0.08
            desire_offset -= 0.04
            cues.append("吃太甜略微有些发腻，血糖上去后犯起一阵懒洋洋的倦意")

        # 5. Spice (warming circulation vs excessive throat dryness)
        if 0.8 <= spi < 2.2:
            cues.append("辣味在胃里暖烘烘地散开，身上微微发汗舒畅")
        elif spi >= 2.2:
            extra_hydration_drain += 0.08
            cues.append("吃太辣了喉咙火辣辣发干，急需喝水顺一顺")

        # 6. Warm comfort vs Cold shock
        if warm >= 0.75:
            cues.append("热食/热汤把胃里熨得暖烘烘的，整个人安稳舒展")
        if cold >= 1.6 or (cold >= 0.8 and (hour_f >= 21.0 or hour_f < 7.0)):
            cues.append("凉饮喝得有点多，肚子隐约泛起一点微凉感")
        elif 0.8 <= cold < 1.6:
            cues.append("嘴里还留着沁凉冰爽的清爽感")

        return {
            "cues": cues[:3],
            "sleep_drive_offset": round(sleep_drive_offset, 4),
            "frag_bump": round(frag_bump, 4),
            "desire_offset": round(desire_offset, 4),
            "extra_hydration_drain": round(extra_hydration_drain, 4),
            "alcohol_state": alcohol_state,
            "caffeine_overdose": caf >= 190.0 and effective_jitter >= 165.0,
        }

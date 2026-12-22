from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .item_catalog import ItemProfile, match_catalog_profile
from .models import ItemState, make_id

from astrbot.api import logger


# Deterministic semantic ingredient tag inference (extensible via physical_props["tags"])
INGREDIENT_TAG_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("tea", ("茶", "乌龙", "红茶", "绿茶", "抹茶", "花茶", "tea")),
    ("dairy", ("奶", "牛乳", "鲜奶", "炼乳", "酸奶", "milk", "cream")),
    ("flour", ("面粉", "低筋粉", "高筋粉", "麦粉", "flour")),
    ("butter", ("黄油", "奶油", "牛油", "butter")),
    ("salt", ("海盐", "盐", "salt")),
    ("sweet", ("糖", "蜂蜜", "枫糖", "巧克力", "可可", "sugar", "honey")),
    ("fruit", ("苹果", "草莓", "柠檬", "桃", "橙", "葡萄", "蓝莓", "芒果", "果")),
    ("shell", ("贝壳", "海螺", "珍珠", "海星", "shell")),
    ("ribbon", ("丝带", "绸带", "蕾丝", "缎带", "发圈", "ribbon")),
    ("star_sand", ("星砂", "玻璃瓶", "夜光石", "水晶", "珠子", "sand")),
]

INGREDIENT_CATALOG_GUIDE: list[dict[str, str]] = [
    {"tag": "tea", "zh": "茶类", "examples": "一罐茶叶、红茶、乌龙茶、绿茶、抹茶、花茶", "quick_item": "一罐红茶"},
    {"tag": "dairy", "zh": "乳品", "examples": "鲜牛奶、纯牛奶、炼乳、酸奶、淡奶油", "quick_item": "鲜牛奶"},
    {"tag": "flour", "zh": "谷粉", "examples": "低筋面粉、高筋粉、小麦粉", "quick_item": "低筋面粉"},
    {"tag": "butter", "zh": "油脂", "examples": "黄油、动物奶油、牛油", "quick_item": "黄油"},
    {"tag": "salt", "zh": "海盐", "examples": "海盐、细盐", "quick_item": "海盐"},
    {"tag": "sweet", "zh": "甜味", "examples": "方糖、蜂蜜、枫糖、巧克力、可可粉", "quick_item": "蜂蜜"},
    {"tag": "fruit", "zh": "鲜果", "examples": "草莓、苹果、柠檬、白桃、橙子、蓝莓、芒果", "quick_item": "新鲜草莓"},
    {"tag": "shell", "zh": "海贝", "examples": "漂流贝壳、海螺、珍珠、海星", "quick_item": "漂流贝壳"},
    {"tag": "ribbon", "zh": "缎带", "examples": "银丝带、蓝丝带、绸带、蕾丝、发圈", "quick_item": "银丝带"},
    {"tag": "star_sand", "zh": "星砂瓶", "examples": "星砂玻璃瓶、星砂、夜光石、小水晶", "quick_item": "星砂玻璃瓶"},
]


def infer_ingredient_tags(name: str, extra_tags: list[str] | None = None) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for t in extra_tags or []:
        clean = str(t).strip().lower()
        if clean and clean not in seen:
            tags.append(clean)
            seen.add(clean)
    low = (name or "").lower()
    for tag, kws in INGREDIENT_TAG_RULES:
        if any(k in low for k in kws) and tag not in seen:
            tags.append(tag)
            seen.add(tag)
    if not tags:
        tags.append("misc_material")
    return tags


@dataclass(slots=True)
class CraftRecipe:
    recipe_id: str
    name: str
    description_zh: str
    craft_kind: str  # food | drink | decor | outfit
    required_tags: dict[str, int]  # e.g. {"tea": 1, "dairy": 1}
    output_item_name: str
    output_servings: int = 2
    output_storable: bool = False
    output_location: str = "desk"  # desk | pantry | windowsill | shelf | bed_nook
    image_prompt_en: str = ""
    unlock_outfit_prompt: str = ""
    enabled: bool = True
    is_custom: bool = False
    priority: int = 10
    min_values: dict[str, float] = field(default_factory=dict)
    forbidden_values: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CraftRecipe":
        req = {}
        raw_req = data.get("required_tags") or {}
        if isinstance(raw_req, dict):
            for k, v in raw_req.items():
                key = str(k).strip().lower()
                if key:
                    req[key] = max(1, int(v or 1))
        return cls(
            recipe_id=str(data.get("recipe_id") or make_id("rec")),
            name=str(data.get("name") or "手作配方"),
            description_zh=str(data.get("description_zh") or ""),
            craft_kind=str(data.get("craft_kind") or "food"),
            required_tags=req,
            output_item_name=str(data.get("output_item_name") or data.get("name") or "手作品"),
            output_servings=max(1, int(data.get("output_servings", 1) or 1)),
            output_storable=bool(data.get("output_storable", False)),
            output_location=str(data.get("output_location") or "desk"),
            image_prompt_en=str(data.get("image_prompt_en") or ""),
            unlock_outfit_prompt=str(data.get("unlock_outfit_prompt") or ""),
            enabled=bool(data.get("enabled", True)),
            is_custom=bool(data.get("is_custom", False)),
            priority=int(data.get("priority", 10) or 10),
            min_values={str(k): float(v) for k, v in (data.get("min_values") or {}).items()},
            forbidden_values=[str(x) for x in (data.get("forbidden_values") or [])],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "name": self.name,
            "description_zh": self.description_zh,
            "craft_kind": self.craft_kind,
            "required_tags": dict(self.required_tags),
            "output_item_name": self.output_item_name,
            "output_servings": self.output_servings,
            "output_storable": self.output_storable,
            "output_location": self.output_location,
            "image_prompt_en": self.image_prompt_en,
            "unlock_outfit_prompt": self.unlock_outfit_prompt,
            "enabled": self.enabled,
            "is_custom": self.is_custom,
            "priority": self.priority,
            "min_values": dict(self.min_values),
            "forbidden_values": list(self.forbidden_values),
        }


def default_recipes() -> list[CraftRecipe]:
    return [
        CraftRecipe(
            recipe_id="hot_milk_tea",
            name="现煮暖香奶茶",
            description_zh="茶叶与鲜奶慢煮出来的暖香热奶茶（2份，微温舒缓）。",
            craft_kind="drink",
            required_tags={"tea": 1, "dairy": 1},
            output_item_name="现煮暖香奶茶",
            output_servings=2,
            output_storable=False,
            output_location="desk",
            image_prompt_en="2D anime cozy still-life illustration, a steaming ceramic mug of warm creamy milk tea with delicate foam and tiny star-shaped sugar sprinkles resting on a coastal wooden table, soft warm window light, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="sea_salt_cookies",
            name="海盐星星小曲奇",
            description_zh="面粉、黄油与海盐烤成的松脆咸甜星形曲奇（6份，自动存进茶水角）。",
            craft_kind="food",
            required_tags={"flour": 1, "butter": 1, "salt": 1},
            output_item_name="一罐海盐星星曲奇",
            output_servings=6,
            output_storable=True,
            output_location="pantry",
            image_prompt_en="2D anime cozy still-life illustration, a cute glass jar filled with golden star-shaped sea-salt butter cookies tied with a tiny blue ribbon on a wooden tea table, soft sunny atmosphere, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="fruit_tea_pot",
            name="手调果香冰爽茶",
            description_zh="新鲜水果搭配茶叶浸出的清甜果茶壶（4份，可长期存茶水角）。",
            craft_kind="drink",
            required_tags={"tea": 1, "fruit": 1},
            output_item_name="一壶手调鲜果茶",
            output_servings=4,
            output_storable=True,
            output_location="pantry",
            image_prompt_en="2D anime cozy still-life illustration, a clear glass teapot filled with amber fruit tea, fresh fruit slices and ice sparkling in sunlight beside a seaside window, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="shell_windchime",
            name="贝壳丝带风铃",
            description_zh="用两枚漂流贝壳和丝带亲手串起的叮当风铃，自动挂在晴风窗台。",
            craft_kind="decor",
            required_tags={"shell": 2, "ribbon": 1},
            output_item_name="贝壳丝带风铃",
            output_servings=1,
            output_storable=True,
            output_location="windowsill",
            image_prompt_en="2D anime cozy still-life illustration, a delicate handmade wind chime crafted from shimmering blue-violet seashells, tiny star charms and pastel blue silk ribbons hanging by an ocean-view window at sunset, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="star_sand_bottle",
            name="星砂许愿玻璃瓶",
            description_zh="星砂与贝壳封进小玻璃瓶里，微光晃动时像一小片海夜，摆上陈列书架。",
            craft_kind="decor",
            required_tags={"star_sand": 1, "shell": 1},
            output_item_name="星砂许愿瓶",
            output_servings=1,
            output_storable=True,
            output_location="shelf",
            image_prompt_en="2D anime cozy still-life illustration, a tiny corked glass wish bottle filled with glowing blue-violet star sand and a miniature pearl seashell sitting on a wooden bookshelf, dreamy sparkle, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="star_sand_night_lamp",
            name="星砂柔光小夜灯",
            description_zh="把发光星砂封入玻璃瓶并系上丝带，夜里摆在软垫小窝床头柔和助眠。",
            craft_kind="decor",
            required_tags={"star_sand": 1, "ribbon": 1},
            output_item_name="星砂柔光小夜灯",
            output_servings=1,
            output_storable=True,
            output_location="bed_nook",
            image_prompt_en="2D anime cozy still-life illustration, a glowing starry glass night lamp tied with pastel ribbon resting beside soft pillows on a bedside table, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="shell_ribbon_hairwear",
            name="手作星贝丝带礼服",
            description_zh="用丝带和亮贝壳亲手改缝出一套新发饰与轻便裙装，解锁衣柜新穿搭。",
            craft_kind="outfit",
            required_tags={"ribbon": 1, "shell": 1},
            output_item_name="星贝丝带轻装",
            output_servings=1,
            output_storable=True,
            output_location="shelf",
            unlock_outfit_prompt="delicate sky-blue and white handmade seaside blouse with pale blue silk ribbons and tiny pearl seashell brooch accessories, pleated navy skirt",
            image_prompt_en="2D anime cozy illustration, a neatly folded handmade sky-blue dress decorated with pale blue silk ribbons and a tiny seashell brooch laid on a cushion beside a glowing lamp, clean crisp lineart, no text",
        ),
        CraftRecipe(
            recipe_id="honey_warm_milk",
            name="安神蜂蜜热牛奶",
            description_zh="温热鲜奶调入蜂蜜，不含咖啡因，微甜暖胃助安眠（2份）。",
            craft_kind="drink",
            required_tags={"dairy": 1, "sweet": 1},
            output_item_name="安神蜂蜜热牛奶",
            output_servings=2,
            output_storable=False,
            output_location="desk",
            priority=15,
            min_values={"dairy": 0.8, "sweetener": 0.5},
            forbidden_values=["inedible", "tea_coffee"],
            image_prompt_en="2D anime cozy still-life illustration, a warm ceramic mug of steamed honey milk with golden drizzle beside a soft bedside lamp, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="fruit_plum_fizz",
            name="果香微醺蜜桃酒饮",
            description_zh="低度果酒融入鲜果果肉，清甜微醺易惹脸颊发烫（2份）。",
            craft_kind="drink",
            required_tags={},
            output_item_name="果香微醺蜜桃饮",
            output_servings=2,
            output_storable=False,
            output_location="desk",
            priority=22,
            min_values={"alcohol": 0.8, "fruit": 0.5},
            forbidden_values=["inedible"],
            image_prompt_en="2D anime cozy still-life illustration, a crystal glass of sparkling peach plum wine with fruit slices and starry ice cubes, clean crisp lineart, no text, no people",
        ),
        CraftRecipe(
            recipe_id="honey_milk_latte",
            name="手冲蜂蜜暖拿铁",
            description_zh="咖啡遇上鲜奶与蜂蜜，温和提神又带奶甜醇香（2份）。",
            craft_kind="drink",
            required_tags={},
            output_item_name="手冲蜂蜜暖拿铁",
            output_servings=2,
            output_storable=False,
            output_location="desk",
            priority=25,
            min_values={"tea_coffee": 0.7, "dairy": 0.5, "sweetener": 0.4},
            forbidden_values=["inedible"],
            image_prompt_en="2D anime cozy still-life illustration, a latte art ceramic cup with honey drizzle on a cozy seaside desk, clean crisp lineart, no text, no people",
        ),
    ]


class CraftingEngine:
    """Sandbox Crafting 2.0: named tags + Don't Starve culinary attribute vectors + physical inheritance."""

    @staticmethod
    def _effective_tags(it: ItemState, catalog: list[ItemProfile] | None = None) -> tuple[list[str], dict[str, float]]:
        tags = infer_ingredient_tags(it.display_name, (it.physical_props or {}).get("tags"))
        c_vals: dict[str, float] = {}
        if catalog:
            prof = match_catalog_profile(it.display_name, catalog)
            if prof is not None:
                c_vals = dict(prof.culinary_values or {})
                if prof.inedible and "inedible" not in c_vals:
                    c_vals["inedible"] = 1.0
                for tk in c_vals:
                    if tk not in tags:
                        tags.append(tk)
        return tags, c_vals

    @staticmethod
    def match_ingredients_for_recipe(
        recipe: CraftRecipe,
        available: list[ItemState],
        catalog: list[ItemProfile] | None = None,
    ) -> tuple[bool, list[tuple[ItemState, int]]]:
        """Match either tag quantities (required_tags) or attribute value thresholds (min_values)."""
        remaining_map = {it.event_id: it.servings_remaining for it in available if it.servings_remaining > 0}
        item_by_id = {it.event_id: it for it in available}
        meta_cache = {it.event_id: CraftingEngine._effective_tags(it, catalog) for it in available}
        allocations: dict[str, int] = {}

        if recipe.required_tags:
            for req_tag, req_qty in recipe.required_tags.items():
                need = max(1, int(req_qty))
                for it in available:
                    eid = it.event_id
                    if need <= 0:
                        break
                    if remaining_map.get(eid, 0) <= 0:
                        continue
                    tags, c_vals = meta_cache[eid]
                    if recipe.forbidden_values and any(c_vals.get(fv, 0.0) > 0 for fv in recipe.forbidden_values):
                        continue
                    if req_tag in tags:
                        take = min(need, remaining_map[eid])
                        remaining_map[eid] -= take
                        allocations[eid] = allocations.get(eid, 0) + take
                        need -= take
                if need > 0:
                    return False, []
            return True, [(item_by_id[eid], qty) for eid, qty in allocations.items()]

        if recipe.min_values:
            accum: dict[str, float] = {}
            for req_attr, req_min in recipe.min_values.items():
                while accum.get(req_attr, 0.0) < req_min - 1e-6:
                    picked = None
                    for it in available:
                        eid = it.event_id
                        if remaining_map.get(eid, 0) <= 0:
                            continue
                        _, c_vals = meta_cache[eid]
                        if recipe.forbidden_values and any(c_vals.get(fv, 0.0) > 0 for fv in recipe.forbidden_values):
                            continue
                        if float(c_vals.get(req_attr, 0.0) or 0.0) > 0:
                            picked = (it, c_vals)
                            break
                    if picked is None:
                        return False, []
                    p_it, p_vals = picked
                    remaining_map[p_it.event_id] -= 1
                    allocations[p_it.event_id] = allocations.get(p_it.event_id, 0) + 1
                    for ak, av in p_vals.items():
                        accum[ak] = accum.get(ak, 0.0) + float(av or 0.0)
            return True, [(item_by_id[eid], qty) for eid, qty in allocations.items()]

        return False, []

    @staticmethod
    def salvage_decor(item: ItemState) -> list[tuple[str, str, list[str]]]:
        """Salvage a decor/crafted ornament back into basic crafting materials stored in dimension_vault."""
        name = (item.display_name or "").lower()
        tags = infer_ingredient_tags(name, (item.physical_props or {}).get("tags"))
        recovered: list[tuple[str, str, list[str]]] = []
        if "shell" in tags or "贝" in name:
            recovered.append(("shell", "漂流贝壳", ["shell"]))
        if "ribbon" in tags or "丝带" in name or "发" in name:
            recovered.append(("ribbon", "银丝带", ["ribbon"]))
        if "star_sand" in tags or "星砂" in name or "灯" in name or "瓶" in name:
            recovered.append(("star_sand", "星砂玻璃瓶", ["star_sand"]))
        if not recovered:
            recovered.append(("star_sand", "拆解手作微光碎片", ["star_sand"]))
        return recovered

    @staticmethod
    def find_craftable_recipes(
        recipes: list[CraftRecipe],
        available: list[ItemState],
        catalog: list[ItemProfile] | None = None,
    ) -> list[tuple[CraftRecipe, list[tuple[ItemState, int]]]]:
        out: list[tuple[CraftRecipe, list[tuple[ItemState, int]]]] = []
        for r in sorted(recipes, key=lambda x: -x.priority):
            if not r.enabled:
                continue
            ok, alloc = CraftingEngine.match_ingredients_for_recipe(r, available, catalog=catalog)
            if ok:
                out.append((r, alloc))
        return out

    @staticmethod
    def compute_inherited_profile(
        recipe: CraftRecipe,
        allocations: list[tuple[ItemState, int]],
        catalog: list[ItemProfile],
    ) -> ItemProfile:
        """
        Compute real physical/chemical & affective properties inherited by the crafted output
        from its input ingredients (e.g. coffee + milk + honey inherits caffeine, sugar, warmth + craft care).
        """
        serv = max(1, int(recipe.output_servings))
        sum_phys: dict[str, float] = {}
        sum_cvals: dict[str, float] = {}
        has_hot = recipe.craft_kind == "drink"
        for it, qty in allocations:
            prof = match_catalog_profile(it.display_name, catalog)
            if prof is None:
                continue
            for k, v in (prof.phys_effects or {}).items():
                if isinstance(v, (int, float)):
                    sum_phys[k] = sum_phys.get(k, 0.0) + float(v) * qty
                elif k == "thermal" and str(v) == "hot":
                    has_hot = True
            for ck, cv in (prof.culinary_values or {}).items():
                if isinstance(cv, (int, float)):
                    sum_cvals[ck] = sum_cvals.get(ck, 0.0) + float(cv) * qty

        # Per-serving chemical inheritance (85% retention across cooking/mixing)
        per_phys: dict[str, Any] = {}
        for k in ("caffeine", "theanine", "alcohol", "sugar", "spice", "warm_comfort", "cold_shock"):
            val = (sum_phys.get(k, 0.0) * 0.85) / serv
            if val > 0.05:
                per_phys[k] = round(val, 2)
        if recipe.craft_kind in {"food", "drink"}:
            per_phys["satiety"] = round(max(0.18 if recipe.craft_kind == "food" else 0.08, sum_phys.get("satiety", 0.25) / serv), 3)
            per_phys["hydration"] = round(max(0.22 if recipe.craft_kind == "drink" else 0.02, sum_phys.get("hydration", 0.15) / serv), 3)
            if has_hot:
                per_phys["warm_comfort"] = round(max(0.60, float(per_phys.get("warm_comfort", 0.0) or 0.0)), 2)
                per_phys["thermal"] = "hot"

        is_inedible = recipe.craft_kind in {"decor", "outfit"}
        mood_eff = {
            "comfort": 0.45 if is_inedible else 0.35,
            "calm": 0.25,
            "approach_delta": 0.05,
            "care_delta": 0.04,
        }
        return ItemProfile(
            item_key=f"craft_{recipe.recipe_id}",
            display_aliases=[recipe.output_item_name, recipe.name],
            category=recipe.craft_kind if recipe.craft_kind in {"food", "drink", "decor", "outfit"} else "food",
            culinary_values=sum_cvals,
            phys_effects=per_phys,
            mood_effects=mood_eff,
            craft_role="finished",
            shelf_life_hours=87600.0 if is_inedible else (168.0 if recipe.output_storable else 12.0),
            inedible=is_inedible,
            source="builtin",
            gm_reasoning=f"继承原料属性（{'、'.join(it.display_name for it, _ in allocations)}）并附带手作暖意",
        )

    @staticmethod
    def craft_from_slot_items(
        slot_allocs: list[tuple[ItemState, int]],
        recipes: list[CraftRecipe],
        catalog: list[ItemProfile],
    ) -> tuple[CraftRecipe, ItemProfile, bool]:
        """
        Don't Starve Crock-Pot style explicit 2~4 slot synthesis:
        1) Check high-priority recipes matching summed culinary values;
        2) If inedible mixed with edible -> humorous experimental mishap (黑暗料理);
        3) Otherwise synthesize a custom blended treat inheriting all physical properties!
        Returns `(recipe, inherited_profile, is_mishap)`.
        """
        total_vals: dict[str, float] = {}
        has_inedible = False
        has_edible = False
        for it, qty in slot_allocs:
            _, c_vals = CraftingEngine._effective_tags(it, catalog)
            if c_vals.get("inedible", 0.0) > 0:
                has_inedible = True
            else:
                has_edible = True
            for k, v in c_vals.items():
                total_vals[k] = total_vals.get(k, 0.0) + float(v) * qty

        # Try matching named priority recipes on summed slot values
        for r in sorted(recipes, key=lambda x: -x.priority):
            if not r.enabled or not r.min_values:
                continue
            if r.forbidden_values and any(total_vals.get(fv, 0.0) > 0 for fv in r.forbidden_values):
                continue
            if all(total_vals.get(ak, 0.0) >= amin - 1e-6 for ak, amin in r.min_values.items()):
                prof = CraftingEngine.compute_inherited_profile(r, slot_allocs, catalog)
                return r, prof, False

        names_short = "".join(
            re.sub(r"^(?:一[袋盒罐瓶提箱份颗把]|新鲜|优质)", "", it.display_name)[:4]
            for it, _ in slot_allocs[:2]
        )
        if has_inedible and has_edible:
            mishap_rec = CraftRecipe(
                recipe_id=f"mishap_{int(time.time())}",
                name=f"奇妙实验混搭·{names_short}",
                description_zh="不可食材料混进了食物里，煮出了一锅冒着诡异微光的实验产物……",
                craft_kind="food",
                required_tags={},
                output_item_name=f"微妙实验糊糊({names_short})",
                output_servings=1,
                output_storable=False,
                output_location="desk",
            )
            mishap_prof = ItemProfile(
                item_key=mishap_rec.recipe_id,
                display_aliases=[mishap_rec.output_item_name],
                category="keepsake",
                phys_effects={"satiety": 0.05},
                mood_effects={"comfort": 0.05},
                inedible=True,
                source="builtin",
                gm_reasoning="非食物与食材混合导致的趣味实验翻车产物（建议摆着看或丢掉）",
            )
            return mishap_rec, mishap_prof, True

        is_drink = bool(total_vals.get("tea_coffee", 0) > 0 or total_vals.get("dairy", 0) > 0 or total_vals.get("alcohol", 0) > 0 or total_vals.get("water", 0) > 0)
        dyn = CraftRecipe(
            recipe_id="slot_blend_dynamic",
            name=f"手调特饮·{names_short}" if is_drink else f"手作特制·{names_short}",
            description_zh="自由组合手边材料诞生的专属特调。",
            craft_kind="drink" if is_drink else "food",
            required_tags={},
            output_item_name=f"手调特饮·{names_short}" if is_drink else f"手作特制·{names_short}",
            output_servings=2,
            output_storable=False,
            output_location="desk",
        )
        prof = CraftingEngine.compute_inherited_profile(dyn, slot_allocs, catalog)
        return dyn, prof, False

    @staticmethod
    def try_tag_free_craft(
        available: list[ItemState],
    ) -> tuple[CraftRecipe, list[tuple[ItemState, int]]] | None:
        """
        Tag-based fallback crafting when no exact named recipe matches:
        combines >= 2 distinct edible ingredients (e.g. fruit + dairy -> 手调水果奶昔).
        """
        edibles: list[tuple[ItemState, list[str]]] = []
        edible_tags = {"tea", "dairy", "flour", "butter", "salt", "sweet", "fruit"}
        for it in available:
            if it.servings_remaining <= 0:
                continue
            tags = infer_ingredient_tags(it.display_name, (it.physical_props or {}).get("tags"))
            if any(t in edible_tags for t in tags):
                edibles.append((it, tags))
        if len(edibles) < 2:
            return None

        a, tags_a = edibles[0]
        b, tags_b = edibles[1]
        all_t = set(tags_a) | set(tags_b)
        is_drink = bool(all_t & {"tea", "dairy"})
        clean_a = re.sub(r"^(?:一[袋盒罐瓶提箱份颗把]|新鲜|优质)", "", a.display_name)[:6]
        clean_b = re.sub(r"^(?:一[袋盒罐瓶提箱份颗把]|新鲜|优质)", "", b.display_name)[:6]
        name = f"手调{clean_a}{clean_b}特饮" if is_drink else f"手作{clean_a}{clean_b}小点"
        syn = CraftRecipe(
            recipe_id="tag_mix_dynamic",
            name=name,
            description_zh=f"利用手头现有的 {a.display_name} 与 {b.display_name} 自由搭配制作。",
            craft_kind="drink" if is_drink else "food",
            required_tags={},
            output_item_name=name,
            output_servings=2,
            output_storable=False,
            output_location="desk",
            image_prompt_en=(
                f"2D anime cozy still-life illustration, handmade {'drink in a pretty glass' if is_drink else 'small dessert plate'} "
                "crafted on a warm wooden coastal table, sunlight sparkle, clean crisp lineart, no text, no people"
            ),
        )
        return syn, [(a, 1), (b, 1)]

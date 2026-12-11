from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .models import ItemState, make_id

try:
    from astrbot.api import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("inner_habitat.crafting")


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
        }


def default_recipes() -> list[CraftRecipe]:
    return [
        CraftRecipe(
            recipe_id="hot_milk_tea",
            name="现煮暖香奶茶",
            description_zh="茶叶与鲜奶慢煮出来的暖香热奶茶（2份，微温舒缓）。",
            craft_kind="drink",
            required_tags={"tea": 1, "dairy": 1},
            output_item_name="星澜现煮暖香奶茶",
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
            name="星海贝壳风铃",
            description_zh="用两枚漂流贝壳和丝带亲手串起的叮当风铃，自动挂在海天窗台。",
            craft_kind="decor",
            required_tags={"shell": 2, "ribbon": 1},
            output_item_name="星海贝壳风铃",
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
    ]


class CraftingEngine:
    """Two-layer crafting engine: exact named recipes + tag-based flexible crafting."""

    @staticmethod
    def match_ingredients_for_recipe(
        recipe: CraftRecipe,
        available: list[ItemState],
    ) -> tuple[bool, list[tuple[ItemState, int]]]:
        """Greedy allocation of ingredient servings matching recipe.required_tags."""
        if not recipe.required_tags:
            return False, []
        remaining_map = {it.event_id: it.servings_remaining for it in available if it.servings_remaining > 0}
        item_by_id = {it.event_id: it for it in available}
        tag_cache = {
            it.event_id: infer_ingredient_tags(it.display_name, (it.physical_props or {}).get("tags"))
            for it in available
        }
        allocations: dict[str, int] = {}

        for req_tag, req_qty in recipe.required_tags.items():
            need = max(1, int(req_qty))
            for it in available:
                eid = it.event_id
                if need <= 0:
                    break
                if remaining_map.get(eid, 0) <= 0:
                    continue
                if req_tag in tag_cache[eid]:
                    take = min(need, remaining_map[eid])
                    remaining_map[eid] -= take
                    allocations[eid] = allocations.get(eid, 0) + take
                    need -= take
            if need > 0:
                return False, []

        return True, [(item_by_id[eid], qty) for eid, qty in allocations.items()]

    @staticmethod
    def find_craftable_recipes(
        recipes: list[CraftRecipe],
        available: list[ItemState],
    ) -> list[tuple[CraftRecipe, list[tuple[ItemState, int]]]]:
        out: list[tuple[CraftRecipe, list[tuple[ItemState, int]]]] = []
        for r in recipes:
            if not r.enabled:
                continue
            ok, alloc = CraftingEngine.match_ingredients_for_recipe(r, available)
            if ok:
                out.append((r, alloc))
        return out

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

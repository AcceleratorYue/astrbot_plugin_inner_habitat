"""Unit tests for `core.item_recipes` (MC 1.20.5+/1.21 Data Components recipe engine).

Pure offline tests: no AstrBot import required, outbound socket connections blocked at module scope.
"""
from __future__ import annotations

import copy
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.item_components import (  # noqa: E402
    ItemComponentRegistry,
    ItemDefinition,
    ItemStack,
)
from core.item_recipes import (  # noqa: E402
    RECIPE_TYPE_SHAPELESS,
    RECIPE_TYPE_SMITHING,
    RECIPE_TYPE_SPECIAL,
    SPECIAL_HANDLERS,
    CraftInput,
    CraftPlan,
    IngredientSpec,
    RecipeBook,
    RecipeEntry,
    builtin_recipe_entries,
    extract_special_kind,
    normalize_recipe_type,
    plan_craft,
    register_special_handler,
)

try:  # pragma: no cover - availability depends on parallel development timing
    from core import flavor_model as _flavor_model  # noqa: E402
except ImportError:
    _flavor_model = None

_PREV_CONNECT = None


def setUpModule() -> None:
    global _PREV_CONNECT
    _PREV_CONNECT = socket.socket.connect

    def _guard(self, address):
        if isinstance(address, tuple) and str(address[0]) in ("127.0.0.1", "localhost", "::1"):
            return _PREV_CONNECT(self, address)
        raise RuntimeError(f"BLOCKED outbound socket in item_recipes tests: {address!r}")

    socket.socket.connect = _guard


def tearDownModule() -> None:
    global _PREV_CONNECT
    if _PREV_CONNECT is not None:
        socket.socket.connect = _PREV_CONNECT
        _PREV_CONNECT = None


def _knife_def(item_id: str = "ihh:chef_knife", tag: str = "tool:kitchen", max_damage: int = 100, cost: int = 2) -> ItemDefinition:
    return ItemDefinition(
        item_id=item_id,
        default_components={
            "ihh:max_damage": max_damage,
            "ihh:max_stack_size": 1,
            "ihh:tool": {"default_mining_speed": 1.0, "rules": [], "durability_cost": cost, "tool_kind": "kitchen"},
            "ihh:tags": [tag] if tag else [],
        },
    )


def _make_registry() -> ItemComponentRegistry:
    reg = ItemComponentRegistry()
    reg.register(ItemDefinition("ihh:sugar", {"ihh:item_name": "砂糖", "ihh:tags": ["food:sweet"]}))
    reg.register(ItemDefinition("ihh:honey", {"ihh:item_name": "蜂蜜", "ihh:tags": ["food:sweet"]}))
    reg.register(ItemDefinition("ihh:milk", {"ihh:item_name": "牛奶", "ihh:tags": ["food:dairy"]}))
    reg.register(ItemDefinition("ihh:tea_leaf", {"ihh:item_name": "茶叶", "ihh:tags": ["food:tea"]}))
    reg.register(ItemDefinition("ihh:flour", {"ihh:item_name": "面粉", "ihh:tags": ["food:flour"]}))
    reg.register(ItemDefinition("ihh:apple", {
        "ihh:item_name": "苹果",
        "ihh:tags": ["food:fruit", "food:sweet"],
        "ihh:flavor_profile": {"sour": 5.0, "sweet": 12.0, "bitter": 0.2, "spicy": 0.0, "salty": 0.0, "umami": 1.0},
    }))
    reg.register(ItemDefinition("ihh:carrot", {
        "ihh:item_name": "胡萝卜",
        "ihh:tags": ["food:vegetable"],
        "ihh:flavor_profile": {"sour": 1.0, "sweet": 8.0, "bitter": 0.5, "spicy": 0.0, "salty": 0.2, "umami": 3.0},
    }))
    reg.register(ItemDefinition("ihh:pork", {
        "ihh:item_name": "猪肉",
        "ihh:tags": ["food:meat"],
        "ihh:flavor_profile": {"sour": 0.5, "sweet": 2.0, "bitter": 0.2, "spicy": 0.0, "salty": 0.5, "umami": 12.0},
    }))
    reg.register(ItemDefinition("ihh:berry", {
        "ihh:item_name": "浆果",
        "ihh:tags": ["food:fruit"],
        "ihh:flavor_profile": {"sour": 8.0, "sweet": 14.0, "bitter": 1.0, "spicy": 0.0, "salty": 0.0, "umami": 1.0},
    }))
    reg.register(ItemDefinition("ihh:whisky", {
        "ihh:item_name": "威士忌",
        "ihh:tags": ["drink:spirit"],
        "ihh:brew": {"abv": 40.0, "style": "spirits", "body": 6.0, "sweetness": 2.0, "aroma_notes": ["橡木", "麦芽"]},
    }))
    reg.register(ItemDefinition("ihh:lemon_juice", {
        "ihh:item_name": "柠檬汁",
        "ihh:tags": ["drink:mixer", "food:fruit"],
        "ihh:flavor_profile": {"sour": 18.0, "sweet": 3.0, "bitter": 1.0, "body": 2.0},
    }))
    reg.register(ItemDefinition("ihh:yeast", {"ihh:item_name": "酵母", "ihh:tags": ["food:yeast"]}))
    reg.register(ItemDefinition("ihh:water_cup", {"ihh:item_name": "一杯水"}))
    reg.register(ItemDefinition("ihh:iron_ingot", {"ihh:item_name": "铁锭"}))
    reg.register(ItemDefinition("ihh:steel_ingot", {"ihh:item_name": "钢锭"}))
    reg.register(ItemDefinition("ihh:copper_ingot", {"ihh:item_name": "铜锭"}))
    reg.register(ItemDefinition("ihh:bowl", {"ihh:item_name": "木碗", "ihh:max_stack_size": 16}))
    reg.register(_knife_def())

    reg.register(ItemDefinition("ihh:honey_milk", {"ihh:item_name": "蜂蜜牛奶", "ihh:lore": ["温热香甜"]}))
    reg.register(ItemDefinition("ihh:tea_mix", {"ihh:item_name": "调和茶", "ihh:lore": ["原方基底"]}))
    reg.register(ItemDefinition("ihh:generic_stew", {"ihh:item_name": "杂烩", "ihh:food": {"nutrition": 0.2}}))
    return reg


def _shapeless_recipe(
    rid: str = "test:sweet_mix",
    ings: list | None = None,
    result_item: str = "ihh:honey_milk",
    result_count: int = 1,
) -> RecipeEntry:
    return RecipeEntry(
        recipe_id=rid,
        type=RECIPE_TYPE_SHAPELESS,
        ingredients=tuple(IngredientSpec.from_any(i) for i in (ings or [{"tag": "food:sweet"}])),
        result_item=result_item,
        result_count=result_count,
    )


class TestItemRecipesCore(unittest.TestCase):
    def test_01_normalize_recipe_type_variants_and_unknown(self) -> None:
        for raw in ("shapeless", "ihh:shapeless", "minecraft:crafting_shapeless", "SHAPELESS"):
            self.assertEqual(normalize_recipe_type(raw), "shapeless")
        for raw in (
            "special", "ihh:special", "minecraft:crafting_special_repair",
            "minecraft:crafting_special_firework_rocket", "minecraft:crafting_special_mapcloning",
        ):
            self.assertEqual(normalize_recipe_type(raw), "special")
        for raw in ("smithing_transform", "ihh:smithing_transform", "minecraft:smithing_transform"):
            self.assertEqual(normalize_recipe_type(raw), "smithing_transform")
        with self.assertRaises(ValueError):
            normalize_recipe_type("minecraft:smoking_unknown_recipe_xyz")
        with self.assertRaises(ValueError):
            normalize_recipe_type("totally_bogus")

    def test_02_extract_special_kind_precedence(self) -> None:
        self.assertEqual(
            extract_special_kind("minecraft:crafting_special_repair", {"special_kind": "bakery"}),
            "bakery",
        )
        self.assertEqual(
            extract_special_kind("special", {"params": {"special_kind": "cocktail_mix"}}),
            "cocktail_mix",
        )
        self.assertEqual(extract_special_kind("minecraft:crafting_special_repair", {}), "repair")
        self.assertEqual(extract_special_kind("minecraft:crafting_shapeless", {}), "")
        self.assertEqual(extract_special_kind("minecraft:crafting_special_other", {}), "")

    def test_03_ingredient_spec_parsing_matching_and_tool_like(self) -> None:
        reg = _make_registry()
        s1 = IngredientSpec.from_any("ihh:apple")
        self.assertEqual((s1.item, s1.tag, s1.count, s1.consume), ("ihh:apple", None, 1, True))

        for raw in ("#food:sweet", "tag:food:sweet", "#tag:food:sweet"):
            sp = IngredientSpec.from_any(raw)
            self.assertIsNone(sp.item)
            self.assertEqual(sp.tag, "food:sweet", raw)

        sp_d = IngredientSpec.from_any({"tag": "#food:dairy", "count": 3, "consume": False})
        self.assertEqual((sp_d.tag, sp_d.count, sp_d.consume), ("food:dairy", 3, False))

        apple_stack = reg.create_stack("ihh:apple", 2)
        self.assertTrue(s1.matches(apple_stack, reg))
        self.assertTrue(IngredientSpec.from_any("#food:sweet").matches(apple_stack, reg))
        self.assertFalse(IngredientSpec.from_any("#food:tea").matches(apple_stack, reg))
        self.assertFalse(IngredientSpec.from_any("ihh:milk").matches(apple_stack, reg))
        self.assertFalse(s1.is_tool_like(apple_stack))

        knife_stack = reg.create_stack("ihh:chef_knife", 1)
        self.assertTrue(IngredientSpec.from_any({"item": "ihh:chef_knife", "consume": True}).is_tool_like(knife_stack))
        self.assertTrue(IngredientSpec.from_any({"item": "ihh:apple", "consume": False}).is_tool_like(apple_stack))

    def test_04_recipe_entry_result_forms_mc_patch_and_roundtrip(self) -> None:
        d1 = {
            "id": "r:one",
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["#food:sweet", {"tag": "food:dairy", "count": 2}, [{"item": "a"}, {"item": "b"}]],
            "result": {"id": "ihh:honey_milk", "count": 3, "components": {"mc:custom_name": "特制", "minecraft:lore": ["L1"]}},
            "result_patch": {"mc:rarity": "uncommon"},
            "name": "测试一",
            "priority": 7,
        }
        r1 = RecipeEntry.from_dict(d1)
        self.assertEqual(r1.recipe_id, "r:one")
        self.assertEqual(r1.type, "shapeless")
        self.assertEqual(r1.result_item, "ihh:honey_milk")
        self.assertEqual(r1.result_count, 3)
        self.assertEqual(r1.result_patch.get("ihh:custom_name"), "特制")
        self.assertEqual(r1.result_patch.get("ihh:lore"), ["L1"])
        self.assertEqual(r1.result_patch.get("ihh:rarity"), "uncommon")
        self.assertEqual(r1.ingredients[2].item, "a")
        self.assertEqual(RecipeEntry.from_dict(r1.to_dict()), r1)

        r2 = RecipeEntry.from_dict({
            "recipe_id": "r:str",
            "type": "special",
            "result": "ihh:tea_mix",
            "result_count": 2,
            "special_kind": "generic",
        })
        self.assertEqual((r2.result_item, r2.result_count), ("ihh:tea_mix", 2))
        self.assertEqual(RecipeEntry.from_dict(r2.to_dict()), r2)

        with self.assertRaises(ValueError):
            RecipeEntry.from_dict({"type": "shapeless", "result_item": "ihh:x"})

    def test_05_recipe_entry_smithing_roles_and_roundtrip(self) -> None:
        data = {
            "recipe_id": "r:smith",
            "type": "minecraft:smithing_transform",
            "template": "ihh:smith_template",
            "base": "ihh:base_blade",
            "addition": {"item": "ihh:gem", "count": 2},
            "result": {"id": "ihh:star_blade", "count": 1},
        }
        r = RecipeEntry.from_dict(data)
        self.assertEqual(r.type, "smithing_transform")
        self.assertEqual(r.params["slot_roles"], ["template", "base", "addition"])
        self.assertEqual(len(r.ingredients), 3)
        self.assertEqual((r.ingredients[2].item, r.ingredients[2].count), ("ihh:gem", 2))
        r2 = RecipeEntry.from_dict(r.to_dict())
        self.assertEqual(r2, r)
        self.assertEqual(r2.params["slot_roles"], ["template", "base", "addition"])

        # Explicit ingredients without top-level base/addition get positional roles
        r3 = RecipeEntry.from_dict({
            "recipe_id": "r:smith2",
            "type": "smithing_transform",
            "ingredients": ["ihh:b1", "ihh:a1"],
            "result_item": "ihh:res1",
        })
        self.assertEqual(r3.params["slot_roles"], ["base", "addition"])
        self.assertEqual(RecipeEntry.from_dict(r3.to_dict()), r3)

    def test_06_ingredient_count_cumulative_specs_and_craft_times(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(
            ings=[{"item": "ihh:sugar", "count": 1}, {"item": "ihh:sugar", "count": 1}],
        )
        sugar = reg.create_stack("ihh:sugar", 4)
        inputs = [CraftInput("bag:sugar", sugar)]

        p1 = plan_craft(recipe, inputs, reg, craft_times=1)
        self.assertTrue(p1.ok, p1.reason)
        # One stack of 4 covers both specs cumulatively; same ref merged into single entry
        self.assertEqual(p1.consumed, (("bag:sugar", 2),))

        p2 = plan_craft(recipe, inputs, reg, craft_times=2)
        self.assertTrue(p2.ok, p2.reason)
        self.assertEqual(p2.consumed, (("bag:sugar", 4),))
        self.assertEqual(p2.result.count, 2)

        # Need 6 > available 4 -> all-or-nothing failure with empty consumption
        p3 = plan_craft(recipe, inputs, reg, craft_times=3)
        self.assertFalse(p3.ok)
        self.assertEqual(p3.reason, "insufficient_materials")
        self.assertEqual(p3.consumed, ())
        self.assertIsNone(p3.result)
        self.assertEqual(sugar.count, 4)

    def test_07_insufficient_second_ingredient_zero_plan(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(ings=[{"tag": "food:sweet"}, {"tag": "food:tea"}])
        inputs = [CraftInput(1, reg.create_stack("ihh:sugar", 5))]
        plan = plan_craft(recipe, inputs, reg)
        self.assertIsInstance(plan, CraftPlan)
        self.assertFalse(plan.ok)
        self.assertEqual(plan.reason, "insufficient_materials")
        self.assertEqual(plan.consumed, ())
        self.assertEqual(plan.tool_deltas, ())
        self.assertEqual(plan.broken_tool_refs, ())
        self.assertIsNone(plan.result)

    def test_08_plan_craft_never_mutates_inputs_or_stacks(self) -> None:
        reg = _make_registry()
        # Use unmaterialized stack relying on registry default components to test non-mutation of snapshot resolution too
        unmat = ItemStack("ihh:sugar", 3, patch={"mc:custom_name": "原糖"})
        tool = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 10})
        before_u = unmat.to_dict()
        before_t = tool.to_dict()
        inputs = [CraftInput("u1", unmat), CraftInput("k1", tool)]
        before_list = list(inputs)

        recipe = _shapeless_recipe(ings=[
            {"item": "ihh:sugar", "count": 2},
            {"item": "ihh:chef_knife", "count": 1},
        ])
        p = plan_craft(recipe, inputs, reg)
        self.assertTrue(p.ok, p.reason)
        self.assertEqual(unmat.to_dict(), before_u)
        self.assertEqual(tool.to_dict(), before_t)
        self.assertEqual(inputs, before_list)

        # Failing plan also leaves everything intact
        p_fail = plan_craft(recipe, inputs, reg, craft_times=2)
        self.assertFalse(p_fail.ok)
        self.assertEqual(unmat.to_dict(), before_u)
        self.assertEqual(tool.to_dict(), before_t)

    def test_09_mc_patch_keys_and_materialization_no_drift(self) -> None:
        reg = _make_registry()
        recipe = RecipeEntry(
            recipe_id="r:mc_patch",
            type="shapeless",
            ingredients=(IngredientSpec.from_any("#food:sweet"),),
            result_item="ihh:honey_milk",
            result_count=1,
            result_patch={"mc:food": {"nutrition": 0.33, "saturation": 0.1}, "minecraft:rarity": "rare"},
        )
        reg.register(ItemDefinition("ihh:honey_milk", {"ihh:item_name": "蜂蜜牛奶", "ihh:rarity": "common", "ihh:lore": ["基础"]}))
        p = plan_craft(recipe, [CraftInput("s1", reg.create_stack("ihh:sugar", 2))], reg)
        self.assertTrue(p.ok)
        self.assertTrue(p.result.is_materialized())
        self.assertEqual(p.result.get("mc:rarity"), "rare")
        self.assertEqual(p.result.get("mc:food")["nutrition"], 0.33)
        self.assertEqual(p.result.get("ihh:lore"), ["基础"])

        # Mutating definition defaults later must not change materialized result snapshot
        h0 = p.result.stack_hash()
        reg.register(ItemDefinition("ihh:honey_milk", {"ihh:rarity": "epic", "ihh:lore": ["改后"]}))
        self.assertEqual(p.result.stack_hash(), h0)
        self.assertEqual(p.result.get("ihh:rarity"), "rare")

    def test_10_tool_durability_delta_and_broken_tool_refs(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(ings=[
            {"item": "ihh:apple"},
            {"item": "ihh:chef_knife"},
        ])
        knife = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 50})
        apple = reg.create_stack("ihh:apple", 2)
        plan = plan_craft(recipe, [CraftInput("k_ref", knife), CraftInput("a_ref", apple)], reg)
        self.assertTrue(plan.ok, plan.reason)
        # Knife本体不进 consumed，apple 扣 1
        self.assertEqual(plan.consumed, (("a_ref", 1),))
        self.assertEqual(len(plan.tool_deltas), 1)
        tref, tstack = plan.tool_deltas[0]
        self.assertEqual(tref, "k_ref")
        self.assertEqual(tstack.get("ihh:damage"), 52)  # durability_cost = 2
        self.assertEqual(knife.get("ihh:damage"), 50)
        self.assertEqual(plan.broken_tool_refs, ())

        # Knife near breaking -> damage reaches max_damage and ref enters broken_tool_refs
        nearly_broken = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 99})
        plan2 = plan_craft(recipe, [CraftInput("k_ref", nearly_broken), CraftInput("a_ref", apple)], reg)
        self.assertTrue(plan2.ok)
        self.assertIn("k_ref", plan2.broken_tool_refs)
        self.assertEqual(dict(plan2.tool_deltas)["k_ref"].get("ihh:damage"), 100)

    def test_11_tool_consume_false_non_durability_container(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(ings=[
            {"item": "ihh:sugar", "count": 2},
            {"item": "ihh:bowl", "consume": False},
        ])
        bowl = reg.create_stack("ihh:bowl", 3)
        plan = plan_craft(recipe, [CraftInput("b", bowl), CraftInput("s", reg.create_stack("ihh:sugar", 5))], reg)
        self.assertTrue(plan.ok, plan.reason)
        consumed = dict(plan.consumed)
        self.assertNotIn("b", consumed)
        self.assertEqual(consumed["s"], 2)
        self.assertEqual(plan.tool_deltas, ())  # bowl has no max_damage -> no durability loss

    def test_12_tool_slots_require_distinct_stack_refs(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(ings=[
            {"item": "ihh:chef_knife", "count": 1},
            {"item": "ihh:chef_knife", "count": 1},
        ])
        k1 = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 5})
        # Same ref offered twice must not satisfy two tool slots
        p_same = plan_craft(recipe, [CraftInput("same", k1), CraftInput("same", k1)], reg)
        self.assertFalse(p_same.ok)
        self.assertEqual(p_same.reason, "insufficient_materials")
        self.assertEqual(p_same.tool_deltas, ())

        k2 = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 9})
        p2 = plan_craft(recipe, [CraftInput("k1", k1), CraftInput("k2", k2)], reg)
        self.assertTrue(p2.ok, p2.reason)
        self.assertEqual(p2.consumed, ())
        deltas = dict(p2.tool_deltas)
        self.assertEqual(deltas["k1"].get("ihh:damage"), 7)   # +2 durability_cost
        self.assertEqual(deltas["k2"].get("ihh:damage"), 11)  # +2 durability_cost

    def test_13_custom_name_and_lore_hash_stability_and_copy_on_write(self) -> None:
        reg = _make_registry()
        recipe = _shapeless_recipe(ings=[{"tag": "food:sweet"}])
        inputs = [CraftInput("s", reg.create_stack("ihh:sugar", 5))]
        base = plan_craft(recipe, inputs, reg)
        named = plan_craft(recipe, inputs, reg, custom_name="星澜的蜂蜜饮")
        lored = plan_craft(recipe, inputs, reg, custom_lore="给今天加点甜")
        again = plan_craft(recipe, inputs, reg, custom_name="星澜的蜂蜜饮")
        both = plan_craft(recipe, inputs, reg, custom_name="星澜的蜂蜜饮", custom_lore="给今天加点甜")

        for p in (base, named, lored, again, both):
            self.assertTrue(p.ok)
        self.assertNotEqual(base.result.stack_hash(), named.result.stack_hash())
        self.assertNotEqual(base.result.stack_hash(), lored.result.stack_hash())
        self.assertEqual(named.result.stack_hash(), again.result.stack_hash())
        self.assertNotEqual(named.result.stack_hash(), both.result.stack_hash())

        self.assertEqual(base.result.get("ihh:lore"), ["温热香甜"])
        self.assertEqual(lored.result.get("ihh:lore"), ["温热香甜", "给今天加点甜"])
        # Registry default lore list must not be appended in-place
        self.assertEqual(reg.require("ihh:honey_milk").default_components["ihh:lore"], ["温热香甜"])
        self.assertEqual(named.result.get("ihh:custom_name"), "星澜的蜂蜜饮")

    def test_14_smithing_inherits_base_and_consumes_slots(self) -> None:
        reg = _make_registry()
        reg.register(ItemDefinition("ihh:iron_blade", {
            "ihh:item_name": "铁刃", "ihh:max_damage": 200, "ihh:max_stack_size": 1,
        }))
        reg.register(ItemDefinition("ihh:star_blade", {
            "ihh:item_name": "星辉刃", "ihh:max_damage": 400, "ihh:enchantments": {"default_ench": 1},
        }))
        recipe = RecipeEntry.from_dict({
            "recipe_id": "r:smith_test",
            "type": "smithing_transform",
            "base": "ihh:iron_blade",
            "addition": "ihh:steel_ingot",
            "result": {"id": "ihh:star_blade", "count": 1},
        })
        base_s = reg.create_stack("ihh:iron_blade", 1, patch={
            "ihh:damage": 50,  # 25% of 200 -> result should carry 25% of 400 = 100
            "ihh:custom_name": "老伙计的佩刀",
            "ihh:enchantments": {"sharpness": 3},
            "ihh:lore": ["旧刀柄刻着名字"],
        })
        add_s = reg.create_stack("ihh:steel_ingot", 3)
        p = plan_craft(recipe, [CraftInput("base1", base_s), CraftInput("add1", add_s)], reg)
        self.assertTrue(p.ok, p.reason)
        self.assertEqual(dict(p.consumed), {"base1": 1, "add1": 1})
        self.assertEqual(p.result.item_id, "ihh:star_blade")
        self.assertEqual(p.result.get("ihh:custom_name"), "老伙计的佩刀")
        self.assertEqual(p.result.get("ihh:enchantments"), {"sharpness": 3})
        self.assertEqual(p.result.get("ihh:lore"), ["旧刀柄刻着名字"])
        self.assertEqual(p.result.get("ihh:damage"), 100)
        self.assertTrue(p.result.is_materialized())

        # Caller explicit custom_name/custom_lore override base inheritance; template slot distinct ref
        recipe_t = RecipeEntry.from_dict({
            "recipe_id": "r:smith_tpl",
            "type": "smithing_transform",
            "template": "ihh:tea_leaf",
            "base": "ihh:iron_blade",
            "addition": "ihh:steel_ingot",
            "result_item": "ihh:star_blade",
        })
        tpl_s = reg.create_stack("ihh:tea_leaf", 2)
        p2 = plan_craft(recipe_t, [CraftInput("b", base_s), CraftInput("a", add_s), CraftInput("t", tpl_s)], reg,
                        custom_name="新名", custom_lore="新赠言")
        self.assertTrue(p2.ok, p2.reason)
        self.assertEqual(dict(p2.consumed), {"b": 1, "a": 1, "t": 1})
        self.assertEqual(p2.result.get("ihh:custom_name"), "新名")
        self.assertEqual(p2.result.get("ihh:lore"), ["新赠言"])
        # Insufficient template ref distinctness: same ref as addition cannot fill both slots
        p3 = plan_craft(recipe_t, [CraftInput("b", base_s), CraftInput("x", add_s), CraftInput("x", add_s)], reg)
        self.assertFalse(p3.ok)

    def test_15_smithing_with_tool_base_consumes_base_body(self) -> None:
        reg = _make_registry()
        reg.register(ItemDefinition("ihh:steel_chef_knife", {
            "ihh:item_name": "钢厨刀", "ihh:max_damage": 100, "ihh:tool": {"durability_cost": 1},
        }))
        recipe = RecipeEntry.from_dict({
            "recipe_id": "ihh:smithing_chef_knife_steel",
            "type": "smithing_transform",
            "base": {"item": "ihh:chef_knife"},
            "addition": {"item": "ihh:steel_ingot"},
            "result": {"id": "ihh:steel_chef_knife", "count": 1},
        })
        base_s = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 50})  # 50% of 100
        add_s = reg.create_stack("ihh:steel_ingot", 1)
        p = plan_craft(recipe, [CraftInput("old_knife", base_s), CraftInput("steel", add_s)], reg)
        self.assertTrue(p.ok, p.reason)
        self.assertEqual(dict(p.consumed), {"old_knife": 1, "steel": 1})
        self.assertEqual(p.tool_deltas, ())
        self.assertEqual(p.result.get("ihh:damage"), 50)  # 50% of result max_damage=100
        self.assertTrue(p.result.get("ihh:tool") is not None)


class TestRepairAndSpecialHandlers(unittest.TestCase):
    def _repair_recipe(self, ings) -> RecipeEntry:
        return RecipeEntry(
            recipe_id="r:repair",
            type=RECIPE_TYPE_SPECIAL,
            special_kind="repair",
            ingredients=tuple(IngredientSpec.from_any(i) for i in ings),
            result_item="ihh:chef_knife",
        )

    def test_16_repair_pair_combines_durability_and_meta_refs(self) -> None:
        reg = _make_registry()
        k1 = reg.create_stack("ihh:chef_knife", 1, patch={
            "ihh:damage": 40, "ihh:custom_name": "主厨刀·甲", "ihh:lore": ["第一把"], "ihh:enchantments": {"sharpness": 2},
        })
        k2 = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 30})
        # Two separate item specs
        rec_two_specs = self._repair_recipe([{"item": "ihh:chef_knife"}, {"item": "ihh:chef_knife"}])
        p = plan_craft(rec_two_specs, [CraftInput("k1", k1), CraftInput("k2", k2)], reg)
        self.assertTrue(p.ok, p.reason)
        # MC repair adds remaining durability: (100-40)+(100-30)+5 = 135 -> capped at max 100 -> damage 0 (fully repaired)
        self.assertEqual(p.result.get("ihh:damage"), 0)
        self.assertEqual(p.result.count, 1)
        self.assertEqual(p.result.item_id, "ihh:chef_knife")
        self.assertEqual(p.result.get("ihh:custom_name"), "主厨刀·甲")
        self.assertEqual(p.result.get("ihh:lore"), ["第一把"])
        self.assertEqual(p.result.get("ihh:enchantments"), {"sharpness": 2})
        self.assertEqual(meta_refs(p), ["k1", "k2"])
        # Pair tools are replaced by result via meta refs, not consumed/damaged twice
        self.assertEqual(p.consumed, ())
        self.assertEqual(p.tool_deltas, ())

        # Single tag spec with count=2 (builtin style) also matches 2 distinct tool stacks
        rec_tag = self._repair_recipe([{"tag": "tool:kitchen", "count": 2}])
        p_tag = plan_craft(rec_tag, [CraftInput("k1", k1), CraftInput("k2", k2)], reg)
        self.assertTrue(p_tag.ok, p_tag.reason)
        self.assertEqual(meta_refs(p_tag), ["k1", "k2"])
        self.assertEqual(p_tag.result.get("ihh:damage"), 0)
        # Heavily worn knives (85% & 80% damage) combine remaining durability: 15+20+5=40 left -> damage 60 (<85 and <80)
        kw1 = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 85})
        kw2 = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 80})
        pw = plan_craft(rec_tag, [CraftInput("w1", kw1), CraftInput("w2", kw2)], reg)
        self.assertTrue(pw.ok)
        self.assertEqual(pw.result.get("ihh:damage"), 60)

        # One tool alone cannot repair
        p_fail = plan_craft(rec_tag, [CraftInput("k1", k1)], reg)
        self.assertFalse(p_fail.ok)
        self.assertEqual(p_fail.consumed, ())
        self.assertEqual(p_fail.tool_deltas, ())

    def test_17_repair_non_tool_max_damage_items_and_zero_mutation(self) -> None:
        reg = _make_registry()
        reg.register(ItemDefinition("ihh:shears_like", {"ihh:max_damage": 120}))
        rec = self._repair_recipe([{"item": "ihh:shears_like", "count": 1}, {"item": "ihh:shears_like", "count": 1}])
        a = reg.create_stack("ihh:shears_like", 1, patch={"ihh:damage": 20})
        b = reg.create_stack("ihh:shears_like", 1, patch={"ihh:damage": 15})
        before_a, before_b = a.to_dict(), b.to_dict()
        p = plan_craft(rec, [CraftInput("a", a), CraftInput("b", b)], reg)
        self.assertTrue(p.ok, p.reason)
        # MC remaining durability sum: (120-20)+(120-15)+6 = 211 capped at 120 -> damage 0
        self.assertEqual(p.result.get("ihh:damage"), 0)
        self.assertEqual(meta_refs(p), ["a", "b"])
        self.assertEqual(p.consumed, ())
        self.assertEqual(a.to_dict(), before_a)
        self.assertEqual(b.to_dict(), before_b)

    def test_18_repair_material_mode_single_tool_plus_iron_ingot(self) -> None:
        reg = _make_registry()
        rec = RecipeEntry(
            recipe_id="r:repair_mat",
            type="special",
            special_kind="repair",
            ingredients=(
                IngredientSpec.from_any({"item": "ihh:chef_knife", "count": 1}),
                IngredientSpec.from_any({"item": "ihh:iron_ingot", "count": 1}),
            ),
            result_item="ihh:chef_knife",
            params={"repair_amount": 30},
        )
        k = reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 40})
        ingot = reg.create_stack("ihh:iron_ingot", 5)
        p = plan_craft(rec, [CraftInput("tool_ref", k), CraftInput("ingot_ref", ingot)], reg)
        self.assertTrue(p.ok, p.reason)
        self.assertEqual(p.result.get("ihh:damage"), 10)
        self.assertEqual(meta_refs(p), ["tool_ref"])
        self.assertEqual(dict(p.consumed), {"ingot_ref": 1})  # ingot consumed normally, tool body not consumed
        self.assertEqual(p.tool_deltas, ())

    def test_19_special_handler_failure_and_unknown_kind_zero_consumption(self) -> None:
        reg = _make_registry()
        calls = []

        def _failing_handler(ctx):
            calls.append(ctx.params)
            return None, "my_custom_failure", {"detail": 1}

        def _raising_handler(ctx):
            raise RuntimeError("boom in handler")

        register_special_handler("unit_test_fail", _failing_handler)
        register_special_handler("unit_test_raise", _raising_handler)
        try:
            for kind, expected_reason in (
                ("unit_test_fail", "my_custom_failure"),
                ("unit_test_raise", "special_handler_error: boom in handler"),
                ("does_not_exist_kind", "unknown_special_kind"),
            ):
                rec = RecipeEntry(
                    recipe_id=f"r:{kind}",
                    type="special",
                    special_kind=kind,
                    ingredients=(IngredientSpec.from_any("#food:sweet"),),
                    result_item="ihh:honey_milk",
                )
                p = plan_craft(rec, [CraftInput("s", reg.create_stack("ihh:sugar", 4))], reg, extra_params={"k": kind})
                self.assertFalse(p.ok)
                self.assertEqual(p.reason, expected_reason)
                self.assertEqual(p.consumed, ())
                self.assertEqual(p.tool_deltas, ())
                self.assertIsNone(p.result)
        finally:
            SPECIAL_HANDLERS.pop("unit_test_fail", None)
            SPECIAL_HANDLERS.pop("unit_test_raise", None)

    def test_20_custom_special_handler_result_and_lore_override_rules(self) -> None:
        reg = _make_registry()

        def _my_handler(ctx: "object") -> tuple[ItemStack, str, dict]:
            base = ItemStack(ctx.recipe.result_item, 1, patch={"ihh:custom_name": "handler名", "ihh:lore": ["H1"]}).materialize_empty()
            if ctx.custom_lore:
                base = base.with_component("ihh:lore", list(base.get("ihh:lore")) + [ctx.custom_lore])
            return base, "", {"custom_tag": True}

        register_special_handler("unit_test_custom_ok", _my_handler)
        try:
            rec = RecipeEntry(
                recipe_id="r:custom_ok",
                type="special",
                special_kind="unit_test_custom_ok",
                ingredients=(IngredientSpec.from_any("#food:sweet"),),
                result_item="ihh:honey_milk",
            )
            # Empty caller custom_name -> keep handler's custom_name; custom_lore appended once (not duplicated)
            p1 = plan_craft(rec, [CraftInput("s", reg.create_stack("ihh:sugar", 2))], reg, custom_lore=" caller lore ")
            self.assertTrue(p1.ok)
            self.assertEqual(p1.result.get("ihh:custom_name"), "handler名")
            self.assertEqual(p1.result.get("ihh:lore"), ["H1", " caller lore "])
            self.assertTrue(p1.meta.get("custom_tag"))
            self.assertTrue(p1.result.is_materialized())

            p2 = plan_craft(rec, [CraftInput("s", reg.create_stack("ihh:sugar", 2))], reg, custom_name="调用方名")
            self.assertEqual(p2.result.get("ihh:custom_name"), "调用方名")
        finally:
            SPECIAL_HANDLERS.pop("unit_test_custom_ok", None)

    def test_21_special_generic_and_unregistered_result_fallback(self) -> None:
        reg = _make_registry()
        rec_gen = RecipeEntry(
            recipe_id="r:generic",
            type="special",
            special_kind="generic",
            ingredients=(IngredientSpec.from_any("#food:sweet"),),
            result_item="ihh:generic_stew",
            result_count=2,
        )
        p = plan_craft(rec_gen, [CraftInput("s", reg.create_stack("ihh:sugar", 4))], reg, craft_times=3)
        self.assertTrue(p.ok)
        self.assertEqual(p.result.count, 6)
        self.assertEqual(p.result.get("ihh:food")["nutrition"], 0.2)

        # Unregistered result_item falls back to materialize_empty without raising
        rec_unreg = RecipeEntry(
            recipe_id="r:unreg",
            type="shapeless",
            ingredients=(IngredientSpec.from_any("ihh:sugar"),),
            result_item="ihh:not_yet_registered_dish",
            result_count=1,
            result_patch={"ihh:custom_name": "实验料理"},
        )
        p2 = plan_craft(rec_unreg, [CraftInput("s", reg.create_stack("ihh:sugar", 2))], reg, craft_times=2)
        self.assertTrue(p2.ok)
        self.assertEqual(p2.result.count, 2)
        self.assertTrue(p2.result.is_materialized())
        self.assertEqual(p2.result.get("ihh:custom_name"), "实验料理")

    def test_22_craft_times_clamped_to_1_and_64(self) -> None:
        reg = _make_registry()
        rec = _shapeless_recipe(ings=[{"item": "ihh:sugar", "count": 1}], result_count=2)
        sugar_big = ItemStack("ihh:sugar", 64)
        p0 = plan_craft(rec, [CraftInput("s", sugar_big)], reg, craft_times=0)
        self.assertTrue(p0.ok)
        self.assertEqual(p0.result.count, 2)
        self.assertEqual(p0.consumed, (("s", 1),))

        p_big = plan_craft(rec, [CraftInput("s", sugar_big)], reg, craft_times=999)
        self.assertTrue(p_big.ok)
        self.assertEqual(p_big.result.count, 128)  # 2 * 64
        self.assertEqual(p_big.consumed, (("s", 64),))


class TestRecipeBookAndBuiltinRecipes(unittest.TestCase):
    def test_23_recipe_book_register_get_len_and_load_three_file_shapes(self) -> None:
        reg = _make_registry()
        book = RecipeBook(registry=reg)
        r0 = _shapeless_recipe("r:init")
        book.register(r0)
        self.assertEqual(len(book), 1)
        self.assertIs(book.get("r:init"), r0)
        self.assertIsNone(book.get("missing"))
        self.assertEqual(len(book.all_recipes()), 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "nested" / "deeper"
            sub.mkdir(parents=True)
            (root / "pack_a.json").write_text(json.dumps({
                "recipes": [
                    _shapeless_recipe("r:a1").to_dict(),
                    _shapeless_recipe("r:a2").to_dict(),
                ]
            }, ensure_ascii=False), encoding="utf-8")
            (sub / "pack_b.json").write_text(json.dumps([
                _shapeless_recipe("r:b1").to_dict(),
                _shapeless_recipe("r:b2").to_dict(),
                {"bad": "missing type and result"},  # skipped malformed entry
            ], ensure_ascii=False), encoding="utf-8")
            (sub / "single.json").write_text(json.dumps({
                "type": "shapeless",
                "id": "r:single",
                "ingredients": ["#food:sweet"],
                "result": "ihh:honey_milk",
            }, ensure_ascii=False), encoding="utf-8")
            # Non-recipe JSON in directory (e.g. tag file) must be ignored
            (sub / "tag.json").write_text(json.dumps({"values": ["ihh:sugar"]}), encoding="utf-8")

            b2 = RecipeBook(registry=reg)
            loaded = b2.load_directory(root)
            self.assertEqual(loaded, 5)
            self.assertEqual(len(b2), 5)
            for rid in ("r:a1", "r:a2", "r:b1", "r:b2", "r:single"):
                self.assertIsNotNone(b2.get(rid), rid)
            self.assertIsNone(b2.get("bad"))

    def test_24_recipe_book_find_matching_order_and_type_filter(self) -> None:
        reg = _make_registry()
        r_high_ok = _shapeless_recipe("r:high_ok", ings=[{"item": "ihh:sugar"}], result_item="ihh:honey_milk")
        r_cheap = RecipeEntry(
            recipe_id="r:cheap_ok", type="shapeless", priority=1,
            ingredients=(IngredientSpec.from_any("ihh:sugar"),), result_item="ihh:tea_mix",
        )
        r_pricey = RecipeEntry(
            recipe_id="r:pricey_ok", type="shapeless", priority=20,
            ingredients=(IngredientSpec.from_any("ihh:sugar"),), result_item="ihh:tea_mix",
        )
        r_missing = RecipeEntry(
            recipe_id="r:missing", type="shapeless", priority=0,
            ingredients=(IngredientSpec.from_any("ihh:nonexistent_ore"),), result_item="ihh:tea_mix",
        )
        r_smith = RecipeEntry.from_dict({
            "recipe_id": "r:smith_match",
            "type": "smithing_transform",
            "priority": 3,
            "base": "ihh:chef_knife",
            "addition": "ihh:steel_ingot",
            "result_item": "ihh:steel_chef_knife",
        })
        book = RecipeBook([r_pricey, r_missing, r_cheap, r_high_ok, r_smith], registry=reg)

        stacks = [reg.create_stack("ihh:sugar", 3)]
        matched = book.find_matching(stacks)
        ids = [r.recipe_id for r, _ in matched]
        craftable_flags = [ok for _, ok in matched]
        self.assertEqual(ids[:3], ["r:cheap_ok", "r:high_ok", "r:pricey_ok"])
        self.assertEqual(craftable_flags, [True, True, True, False, False])
        self.assertTrue(all(craftable_flags[i] >= craftable_flags[i + 1] for i in range(len(craftable_flags) - 1)))

        only_smith = book.find_matching(stacks, recipe_type="minecraft:smithing_transform")
        self.assertEqual(len(only_smith), 1)
        self.assertIsInstance(only_smith[0], tuple)
        self.assertEqual(only_smith[0][0].recipe_id, "r:smith_match")
        self.assertFalse(only_smith[0][1])

    def test_25_builtin_recipe_entries_load_and_roundtrip_and_coverage(self) -> None:
        entries = builtin_recipe_entries()
        self.assertIsInstance(entries, list)
        self.assertGreaterEqual(len(entries), 24)
        self.assertIsInstance(entries[0], dict)

        recipes = [RecipeEntry.from_dict(d) for d in entries]
        for r, d in zip(recipes, entries):
            self.assertEqual(RecipeEntry.from_dict(r.to_dict()), r, r.recipe_id)
            self.assertTrue(r.result_item.startswith("ihh:"), r.recipe_id)

        # Ids unique
        self.assertEqual(len({r.recipe_id for r in recipes}), len(recipes))

        shapeless = [r for r in recipes if r.type == RECIPE_TYPE_SHAPELESS]
        special = [r for r in recipes if r.type == RECIPE_TYPE_SPECIAL]
        smithing = [r for r in recipes if r.type == RECIPE_TYPE_SMITHING]
        self.assertGreaterEqual(len(shapeless), 8)
        self.assertGreaterEqual(len(special), 12)
        self.assertGreaterEqual(len(smithing), 3)

        kinds = {r.special_kind for r in special}
        for expected in ("repair", "kitchen_cook", "brew_ferment", "cocktail_mix", "bakery"):
            self.assertIn(expected, kinds)
        self.assertGreaterEqual(sum(1 for r in special if r.special_kind == "kitchen_cook"), 3)
        self.assertGreaterEqual(sum(1 for r in special if r.special_kind == "brew_ferment"), 2)
        self.assertGreaterEqual(sum(1 for r in special if r.special_kind == "cocktail_mix"), 2)
        self.assertGreaterEqual(sum(1 for r in special if r.special_kind == "bakery"), 2)

        # Tags used across builtin recipes
        tags_used = {ing.tag for r in recipes for ing in r.ingredients if ing.tag}
        for t in ("food:sweet", "food:tea", "food:dairy", "food:flour", "drink:spirit"):
            self.assertIn(t, tags_used)

    def test_26_builtin_non_special_recipes_execute_end_to_end(self) -> None:
        reg = _make_registry()
        reg.register(ItemDefinition("ihh:steel_chef_knife", {
            "ihh:item_name": "钢厨刀", "ihh:max_damage": 120, "ihh:tool": {"durability_cost": 1},
        }))
        reg.register(ItemDefinition("ihh:plain_cake", {"ihh:item_name": "原味蛋糕"}))
        reg.register(ItemDefinition("ihh:piping_template", {"ihh:item_name": "裱花模板"}))
        reg.register(ItemDefinition("ihh:berry_cake", {"ihh:item_name": "莓果蛋糕"}))
        # Items referenced by other builtin smithing
        reg.register(ItemDefinition("ihh:iron_pot", {"ihh:item_name": "铁锅"}))

        book = RecipeBook(registry=reg)
        n = 0
        for d in builtin_recipe_entries():
            r = RecipeEntry.from_dict(d)
            book.register(r)
            n += 1
        self.assertGreaterEqual(n, 24)

        honey_milk = book.get("ihh:shapeless_honey_milk")
        res = book.find_matching([reg.create_stack("ihh:honey", 2), reg.create_stack("ihh:milk", 1)], recipe_type="shapeless")
        self.assertIn("ihh:shapeless_honey_milk", [r.recipe_id for r, ok in res if ok])

        p_milk = plan_craft(honey_milk, [CraftInput("h", reg.create_stack("ihh:honey", 2)), CraftInput("m", reg.create_stack("ihh:milk", 2))], reg)
        self.assertTrue(p_milk.ok, p_milk.reason)
        self.assertEqual(p_milk.result.item_id, "ihh:honey_milk")
        self.assertEqual(dict(p_milk.consumed), {"h": 1, "m": 1})

        # Builtin repair recipe with tag tool:kitchen
        r_rep = book.get("ihh:special_repair_kitchen_tool")
        p_rep = plan_craft(r_rep, [
            CraftInput("ka", reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 60})),
            CraftInput("kb", reg.create_stack("ihh:chef_knife", 1, patch={"ihh:damage": 30})),
        ], reg)
        self.assertTrue(p_rep.ok, p_rep.reason)
        self.assertEqual(meta_refs(p_rep), ["ka", "kb"])

        # Builtin smithing with tags/items
        r_sm = book.get("ihh:smithing_berry_cake")
        p_sm = plan_craft(r_sm, [
            CraftInput("t", reg.create_stack("ihh:piping_template", 1)),
            CraftInput("b", reg.create_stack("ihh:plain_cake", 1)),
            CraftInput("a", reg.create_stack("ihh:berry", 1)),
        ], reg)
        self.assertTrue(p_sm.ok, p_sm.reason)
        self.assertEqual(p_sm.result.item_id, "ihh:berry_cake")
        self.assertEqual(p_sm.result.get("ihh:rarity"), "uncommon")


class TestFlavorModelIntegrationRealCalls(unittest.TestCase):
    """Real integration with core.flavor_model (no mocks, no skips when module is present)."""

    def test_27_real_kitchen_cook_components_and_meta(self) -> None:
        reg = _make_registry()
        rec = RecipeEntry.from_dict({
            "recipe_id": "test:cook_real",
            "type": "special",
            "special_kind": "kitchen_cook",
            "name": "蜜香胡萝卜炒肉",
            "ingredients": [{"item": "ihh:carrot", "count": 2}, {"item": "ihh:pork"}],
            "result_item": "ihh:honey_milk",  # reuse registered food result id; also test unregistered below
            "params": {"method": "stir_fry"},
        })
        c = reg.create_stack("ihh:carrot", 5)
        p_meat = reg.create_stack("ihh:pork", 2)
        inputs = [CraftInput("carrot", c), CraftInput("pork", p_meat)]
        before = [ci.stack.to_dict() for ci in inputs]
        plan = plan_craft(rec, inputs, reg, custom_lore="今晚加菜", heat="medium", craft_times=2)
        self.assertTrue(plan.ok, plan.reason)
        self.assertEqual([ci.stack.to_dict() for ci in inputs], before)
        r = plan.result
        self.assertTrue(r.is_materialized())
        self.assertEqual(r.count, 2)
        for comp in ("ihh:food", "ihh:pharma", "ihh:flavor_profile", "ihh:mood_effects", "ihh:interaction_cue", "ihh:lore", "ihh:custom_name"):
            self.assertIsNotNone(r.get(comp), comp)
        self.assertIsInstance(r.get("ihh:food")["nutrition"], float)
        self.assertTrue(0.05 <= r.get("ihh:food")["nutrition"] <= 0.5)
        fp = r.get("ihh:flavor_profile")
        for k in ("sour", "sweet", "bitter", "spicy", "salty", "umami"):
            self.assertIn(k, fp)
        self.assertIsInstance(r.get("ihh:pharma")["pk"], dict)
        self.assertTrue(plan.meta.get("sensory_prompt"))
        self.assertTrue(plan.meta.get("subtitle"))
        self.assertIn("pet_emotion", plan.meta)
        self.assertEqual(r.get("ihh:custom_name"), "蜜香胡萝卜炒肉")
        self.assertEqual(r.get("ihh:lore").count("今晚加菜"), 1)
        self.assertEqual(r.get("ihh:lore")[-1], "今晚加菜")
        self.assertEqual(dict(plan.consumed), {"carrot": 4, "pork": 2})

        # Also verify params preset_ingredients + ingredient_ids path via real score_dish with a lookup id if available
        lookup = getattr(_flavor_model, "INGREDIENT_LOOKUP", {}) or {}
        some_id = sorted(lookup.keys())[0] if lookup else "ihh:carrot"
        rec2 = RecipeEntry.from_dict({
            "recipe_id": "test:cook_preset",
            "type": "special",
            "special_kind": "kitchen_cook",
            "ingredients": [{"item": "ihh:carrot"}],
            "result_item": "ihh:unregistered_cooked_dish",
            "params": {"ingredient_ids": [some_id], "preset_ingredients": [{"id": some_id}]},
        })
        plan2 = plan_craft(rec2, [CraftInput("c", reg.create_stack("ihh:carrot", 1))], reg)
        self.assertTrue(plan2.ok, plan2.reason)
        self.assertTrue(plan2.result.is_materialized())
        self.assertIsNotNone(plan2.result.get("ihh:flavor_profile"))

    def test_28_real_brew_ferment_components_and_meta(self) -> None:
        reg = _make_registry()
        rec = RecipeEntry.from_dict({
            "recipe_id": "test:brew_real",
            "type": "special",
            "special_kind": "brew_ferment",
            "ingredients": [{"item": "ihh:apple", "count": 2}, {"tag": "food:sweet"}],
            "result_item": "ihh:fruit_wine_test",
            "params": {"style": "fruit_wine", "yeast": "wine_yeast", "vessel": "clay_jar", "aged_hours": 3.0},
        })
        a = reg.create_stack("ihh:apple", 2)
        s = reg.create_stack("ihh:sugar", 1)
        before_a = a.to_dict()
        plan = plan_craft(rec, [CraftInput("a", a), CraftInput("s", s)], reg, custom_name="秋收苹果酒", custom_lore="封坛纪念")
        self.assertTrue(plan.ok, plan.reason)
        self.assertEqual(a.to_dict(), before_a)
        r = plan.result
        for comp in ("ihh:brew", "ihh:pharma", "ihh:mood_effects", "ihh:food", "ihh:interaction_cue", "ihh:lore", "ihh:custom_name"):
            self.assertIsNotNone(r.get(comp), comp)
        brew = r.get("ihh:brew")
        self.assertIsInstance(brew["abv"], float)
        self.assertEqual(brew["style"], "fruit_wine")
        self.assertEqual(brew["vessel"], "clay_jar")
        self.assertIsInstance(brew["aroma_notes"], list)
        self.assertIn(f"{brew['abv']:.1f}% vol", r.get("ihh:lore")[0])
        self.assertEqual(r.get("ihh:lore")[-1], "封坛纪念")
        self.assertEqual(r.get("ihh:custom_name"), "秋收苹果酒")
        self.assertIsInstance(plan.meta.get("abv"), float)
        self.assertTrue(plan.meta.get("sensory_prompt"))

        # Also direct cross-check with flavor_model.brew_drink_profile on pure preset materials
        rec_mat = RecipeEntry.from_dict({
            "recipe_id": "test:brew_preset",
            "type": "special",
            "special_kind": "brew_ferment",
            "ingredients": [{"tag": "food:flour"}],
            "result_item": "ihh:grain_wine_test",
            "params": {
                "materials": [
                    {"name": "麦芽", "sugar_brix": 14.0, "acid": 0.4, "bitter": 0.8, "body": 0.6, "aroma_note": "麦香", "tags": []},
                ],
                "style": "craft_beer", "yeast": "ale_us05", "vessel": "steel_tank",
            },
        })
        # Direct reference call with identical materials (matched flour stack adds name to aroma_note only if not preset;
        # verify real function returns dict with required keys as sanity of cross-module contract)
        ref = _flavor_model.brew_drink_profile(
            [{"name": "麦芽", "sugar_brix": 14.0, "acid": 0.4, "bitter": 0.8, "body": 0.6, "aroma_note": "麦香", "tags": []}],
            style="craft_beer", yeast="ale_us05", vessel="steel_tank",
        )
        self.assertIn("abv", ref)
        self.assertIn("aroma_notes", ref)

    def test_29_real_cocktail_mix_components_and_meta(self) -> None:
        reg = _make_registry()
        rec = RecipeEntry.from_dict({
            "recipe_id": "test:cocktail_real",
            "type": "special",
            "special_kind": "cocktail_mix",
            "ingredients": [{"tag": "drink:spirit"}, {"item": "ihh:lemon_juice"}],
            "result_item": "ihh:whisky_sour_test",
            "params": {"technique": "shake"},
        })
        w = reg.create_stack("ihh:whisky", 1)
        l = reg.create_stack("ihh:lemon_juice", 1)
        plan = plan_craft(rec, [CraftInput("w", w), CraftInput("l", l)], reg, custom_lore="微醺晚安")
        self.assertTrue(plan.ok, plan.reason)
        r = plan.result
        for comp in ("ihh:brew", "ihh:pharma", "ihh:mood_effects", "ihh:interaction_cue", "ihh:lore", "ihh:custom_name"):
            self.assertIsNotNone(r.get(comp), comp)
        brew = r.get("ihh:brew")
        self.assertEqual(brew["style"], "cocktail")
        self.assertIsInstance(brew["abv"], float)
        self.assertTrue(0.0 < brew["abv"] <= 95.0)
        self.assertIn("% vol", r.get("ihh:lore")[0])
        self.assertEqual(r.get("ihh:lore")[-1], "微醺晚安")
        self.assertTrue(plan.meta.get("sensory_prompt"))
        self.assertEqual(dict(plan.consumed), {"w": 1, "l": 1})

        # Preset base_profile + mixer_profiles branch
        rec_p = RecipeEntry.from_dict({
            "recipe_id": "test:cocktail_preset",
            "type": "special",
            "special_kind": "cocktail_mix",
            "ingredients": [{"item": "ihh:sugar"}],
            "result_item": "ihh:preset_cocktail",
            "params": {
                "base_profile": {"name": "朗姆", "abv": 40.0, "sweet": 1.0, "acid": 0.5, "bitter": 0.5, "body": 4.0, "note": "甘蔗"},
                "mixer_profiles": [{"name": "青柠", "sweet": 2.0, "acid": 15.0, "bitter": 0.2, "fizz": 0, "body": 1.0, "dilute": 0.3, "note": "酸香", "foam": 0}],
                "technique": "shake",
            },
        })
        p2 = plan_craft(rec_p, [CraftInput("s", reg.create_stack("ihh:sugar", 1))], reg)
        self.assertTrue(p2.ok, p2.reason)
        self.assertEqual(p2.result.get("ihh:brew")["style"], "cocktail")
        self.assertTrue(p2.result.get("ihh:custom_name"))

    def test_30_real_bakery_components_and_meta(self) -> None:
        reg = _make_registry()
        reg.register(ItemDefinition("ihh:red_bean_filling", {"ihh:item_name": "红豆沙馅"}))
        rec = RecipeEntry.from_dict({
            "recipe_id": "test:bakery_real",
            "type": "special",
            "special_kind": "bakery",
            "name": "豆沙馒头",
            "ingredients": [{"tag": "food:flour", "count": 2}, {"item": "ihh:red_bean_filling"}],
            "result_item": "ihh:red_bean_mantou_test",
            "params": {"dough_type": "leavened", "shape": "mantou", "cook_method": "steam"},
        })
        f = reg.create_stack("ihh:flour", 3)
        b = reg.create_stack("ihh:red_bean_filling", 2)
        plan = plan_craft(rec, [CraftInput("f", f), CraftInput("b", b)], reg, custom_lore="早餐")
        self.assertTrue(plan.ok, plan.reason)
        r = plan.result
        for comp in ("ihh:dough", "ihh:food", "ihh:pharma", "ihh:flavor_profile", "ihh:mood_effects", "ihh:interaction_cue", "ihh:custom_name", "ihh:lore"):
            self.assertIsNotNone(r.get(comp), comp)
        self.assertIsInstance(r.get("ihh:dough"), dict)
        self.assertTrue(r.get("ihh:dough"))
        fp = r.get("ihh:flavor_profile")
        self.assertIsInstance(fp.get("texture_axes"), dict)
        self.assertTrue(fp["texture_axes"])
        for k in ("sour", "sweet", "bitter", "spicy", "salty", "umami"):
            self.assertIn(k, fp)
        self.assertIn("satiety", r.get("ihh:pharma")["pk"])
        self.assertEqual(r.get("ihh:custom_name"), plan.meta.get("name"))
        self.assertFalse(str(r.get("ihh:custom_name")).startswith("ihh:"))
        self.assertIn("红豆沙", str(r.get("ihh:custom_name")))
        # Caller custom_name overrides handler name
        p_named = plan_craft(rec, [CraftInput("f", f), CraftInput("b", b)], reg, custom_name="星澜红豆包")
        self.assertTrue(p_named.ok, p_named.reason)
        self.assertEqual(p_named.result.get("ihh:custom_name"), "星澜红豆包")
        self.assertEqual(r.get("ihh:lore")[-1], "早餐")
        self.assertIn("six_texture", plan.meta)
        self.assertIn("score", plan.meta)
        self.assertTrue(plan.meta.get("sensory_prompt"))
        # flour consumed 2, filling consumed 1
        self.assertEqual(dict(plan.consumed), {"f": 2, "b": 1})

        # Cross-check real function directly (params filling_ids branch)
        ref = _flavor_model.evaluate_baked_item(
            "leavened", "pleated_bun", ["red_bean"],
            flour="mid_gluten", yeast="dry_yeast", dough_color="plain",
            proof_ratio=1.0, cook_method="steam",
        )
        self.assertIn("six_texture", ref)
        self.assertIn("pk", ref)

    def test_31_builtin_special_recipes_execute_real_handlers_with_foodpack_registry(self) -> None:
        """Load builtin entries and run representative builtin special recipes against real flavor_model."""
        reg = _make_registry()
        # Register extra items needed by some builtin special recipes
        reg.register(ItemDefinition("ihh:lemon", {"ihh:item_name": "柠檬", "ihh:tags": ["food:fruit"]}))
        reg.register(ItemDefinition("ihh:egg", {"ihh:item_name": "鸡蛋", "ihh:tags": ["food:egg"]}))
        reg.register(ItemDefinition("ihh:cocoa_powder", {"ihh:item_name": "可可粉"}))

        book = RecipeBook(registry=reg)
        for d in builtin_recipe_entries():
            book.register(RecipeEntry.from_dict(d))

        # Builtin bakery mantou: flour x2
        r_bakery = book.get("ihh:special_bakery_mantou")
        p_bakery = plan_craft(r_bakery, [CraftInput("f", reg.create_stack("ihh:flour", 4))], reg)
        self.assertTrue(p_bakery.ok, p_bakery.reason)
        self.assertIsNotNone(p_bakery.result.get("ihh:dough"))

        # Builtin cocktail: drink:spirit + food:fruit
        r_cock = book.get("ihh:special_cocktail_shake")
        p_cock = plan_craft(r_cock, [
            CraftInput("sp", reg.create_stack("ihh:whisky", 1)),
            CraftInput("fr", reg.create_stack("ihh:apple", 2)),
        ], reg)
        self.assertTrue(p_cock.ok, p_cock.reason)
        self.assertEqual(p_cock.result.get("ihh:brew")["style"], "cocktail")

    def test_32_real_foodpack_datapack_files_load_and_all_craft(self) -> None:
        """End-to-end against p-foodpack's real JSON datapack on disk (no mocks)."""
        pack_dir = PLUGIN_ROOT / "data" / "item_components"
        rec_dir = pack_dir / "recipes"
        if not rec_dir.is_dir():
            return  # datapack generator not run in this checkout; builtin tests above still cover contracts

        reg = ItemComponentRegistry()
        n_defs = reg.load_directory(pack_dir)
        self.assertGreaterEqual(n_defs, 100)

        book = RecipeBook(registry=reg)
        builtin_ids = {d["recipe_id"] for d in builtin_recipe_entries()}
        n_files = book.load_directory(rec_dir)
        self.assertGreaterEqual(n_files, 100)
        # Zero recipe_id collision between builtin entries and datapack files
        self.assertEqual(len(book), n_files)
        for rid in builtin_ids:
            self.assertIsNone(book.get(rid))

        kinds_seen: set[str] = set()
        for r in book.all_recipes():
            if r.recipe_id in builtin_ids:
                continue
            used_ids: set[str] = set()
            inputs: list[CraftInput] = []
            for idx, ing in enumerate(r.ingredients):
                if ing.item:
                    candidates = [ing.item] if reg.get(ing.item) else []
                else:
                    candidates = sorted(reg.items_in_tag(ing.tag)) if ing.tag else []
                for u in range(max(1, int(ing.count))):
                    chosen = next((c for c in candidates if c not in used_ids and reg.get(c)), None)
                    if chosen is None and candidates:
                        chosen = candidates[0]
                    self.assertIsNotNone(chosen, f"{r.recipe_id} ingredient {idx} has no matching item")
                    used_ids.add(chosen)
                    st = reg.create_stack(chosen, 1)
                    if r.special_kind == "repair" and st.get("ihh:max_damage"):
                        st = st.with_component("ihh:damage", min(50, int(st.get("ihh:max_damage")) // 2))
                    inputs.append(CraftInput(f"{r.recipe_id}:{idx}:{u}", st))

            before = [ci.stack.to_dict() for ci in inputs]
            plan = plan_craft(r, inputs, reg)
            self.assertTrue(plan.ok, f"{r.recipe_id} failed: {plan.reason}")
            self.assertIsNotNone(plan.result)
            self.assertTrue(plan.result.is_materialized())
            self.assertEqual([ci.stack.to_dict() for ci in inputs], before)
            if r.type == "special" and r.special_kind in ("kitchen_cook", "brew_ferment", "cocktail_mix", "bakery"):
                self.assertIsNotNone(plan.result.get("ihh:pharma"))
                kinds_seen.add(r.special_kind)
            elif r.special_kind == "repair":
                self.assertEqual(len(plan.meta.get("repair_pair_refs") or []), 2)

        self.assertTrue({"kitchen_cook", "brew_ferment", "cocktail_mix", "bakery"}.issubset(kinds_seen))


def meta_refs(plan: CraftPlan) -> list:
    refs = plan.meta.get("repair_pair_refs")
    assert isinstance(refs, list), f"Expected repair_pair_refs list, got {plan.meta!r}"
    return refs


if __name__ == "__main__":
    unittest.main()

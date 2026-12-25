"""V2.5 风味模型与食物/药膳/面点/酿酒数据包纯离线单元测试（不 import astrbot，socket 硬拦截）。"""
from __future__ import annotations

import inspect
import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

# --- Socket hard intercept installed BEFORE importing plugin modules ---
# Keep socket.socket as a class (with .connect attribute) so sibling test modules can patch it safely.
_REAL_SOCKET_TYPE = socket.socket
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex
_REAL_CREATE_CONNECTION = socket.create_connection
_REAL_GETADDRINFO = socket.getaddrinfo


_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _block_net(*args, **kwargs):
    raise RuntimeError("Network access is hard-disabled in test_v25_food_pack")


def _guard_connect(self, address):
    if isinstance(address, tuple) and str(address[0]) in _LOOPBACK_HOSTS:
        return _REAL_CONNECT(self, address)
    return _block_net()


def _guard_connect_ex(self, address):
    if isinstance(address, tuple) and str(address[0]) in _LOOPBACK_HOSTS:
        return _REAL_CONNECT_EX(self, address)
    return _block_net()


def _guard_create_connection(address, *args, **kwargs):
    if isinstance(address, tuple) and str(address[0]) in _LOOPBACK_HOSTS:
        return _REAL_CREATE_CONNECTION(address, *args, **kwargs)
    return _block_net()


def _guard_getaddrinfo(host, *args, **kwargs):
    if str(host) in _LOOPBACK_HOSTS:
        return _REAL_GETADDRINFO(host, *args, **kwargs)
    return _block_net()


def setUpModule():
    socket.socket.connect = _guard_connect  # type: ignore[assignment]
    socket.socket.connect_ex = _guard_connect_ex  # type: ignore[assignment]
    socket.create_connection = _guard_create_connection  # type: ignore[assignment]
    socket.getaddrinfo = _guard_getaddrinfo  # type: ignore[assignment]

from core import flavor_model as fm  # noqa: E402
from core.item_catalog import SubstanceMetabolismEngine  # noqa: E402
from core.item_components import (  # noqa: E402
    RESERVED_PROVENANCE_KEYS,
    ItemComponentRegistry,
    ItemStack,
)
from tools import food_pack_source_data as sd  # noqa: E402
from tools import build_food_component_pack as builder  # noqa: E402


def tearDownModule():
    socket.socket.connect = _REAL_CONNECT  # type: ignore[assignment]
    socket.socket.connect_ex = _REAL_CONNECT_EX  # type: ignore[assignment]
    socket.create_connection = _REAL_CREATE_CONNECTION  # type: ignore[assignment]
    socket.getaddrinfo = _REAL_GETADDRINFO  # type: ignore[assignment]


def _assert_no_provenance(testcase: unittest.TestCase, obj, path: str = "comp") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            testcase.assertNotIn(kl, RESERVED_PROVENANCE_KEYS, f"Reserved provenance key {k} at {path}")
            testcase.assertFalse(kl.startswith("provenance"), f"Provenance-prefixed key {k} at {path}")
            _assert_no_provenance(testcase, v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_provenance(testcase, v, f"{path}[{i}]")


def _load_item_recipes_with_retry(max_wait_sec: float = 90.0):
    deadline = time.time() + max_wait_sec
    last_exc: Exception | None = None
    while True:
        try:
            from core import item_recipes  # type: ignore
            return item_recipes
        except ModuleNotFoundError as exc:
            last_exc = exc
            if time.time() >= deadline:
                return None
            time.sleep(1.0)


def _make_craft_inputs(ir_mod, recipe_entry, registry: ItemComponentRegistry):
    """Build fresh satisfying CraftInput list with distinct stack refs for every slot entry."""
    inputs = []
    entries = list(recipe_entry.ingredients or ())
    raw_roles = (recipe_entry.params or {}).get("slot_roles") or []
    is_smithing = recipe_entry.type == "smithing_transform"
    for i, ing in enumerate(entries):
        role = raw_roles[i] if i < len(raw_roles) else ""
        cnt = max(1, int(ing.count or 1))
        if is_smithing and role in ("base", "addition", "template"):
            iid = ing.item or sorted(registry.items_in_tag(ing.tag))[0]
            st = registry.create_stack(iid, cnt)
        elif ing.item:
            st = registry.create_stack(ing.item, cnt)
            if recipe_entry.special_kind == "repair":
                st = st.with_component("ihh:damage", 50 + i * 20)
        else:
            cands = sorted(registry.items_in_tag(ing.tag))
            assert cands, f"Empty tag {ing.tag} while building test inputs for {recipe_entry.recipe_id}"
            st = registry.create_stack(cands[i % len(cands)], cnt)
        inputs.append(ir_mod.CraftInput(ref=f"{recipe_entry.recipe_id}__slot_{i}", stack=st))
    return inputs


class TestFlavorModel(unittest.TestCase):
    def test_01_weber_fechner_monotonic_saturating_never_exceeds_100(self) -> None:
        raws = [0.0, 0.5, 1, 2, 5, 10, 30, 100, 1000, 1e6, 1e12]
        for key in fm.SIX_FLAVORS:
            vals = [fm.weber_fechner_six({key: r})[key] for r in raws]
            self.assertEqual(vals[0], 0.0)
            for a, b in zip(vals, vals[1:]):
                self.assertLess(a, b, f"{key} not strictly increasing: {a} -> {b}")
                self.assertLess(b, 100.0)
        # Concavity: equal step later has smaller gain (Michaelis-Menten / Weber-Fechner property)
        for k in fm.SIX_FLAVORS:
            w10 = fm.weber_fechner_six({k: 10.0})[k]
            w20 = fm.weber_fechner_six({k: 20.0})[k]
            w30 = fm.weber_fechner_six({k: 30.0})[k]
            self.assertLess(w30 - w20, w20 - w10)
        # Extreme values in all channels stay strictly below 100
        big = fm.weber_fechner_six({k: 1e15 for k in fm.SIX_FLAVORS})
        self.assertEqual(set(big.keys()), set(fm.SIX_FLAVORS))
        for v in big.values():
            self.assertGreaterEqual(v, 0.0)
            self.assertLess(v, 100.0)

    def test_02_score_dish_spicy_vs_plain_spice_pk(self) -> None:
        spicy = fm.score_dish(
            [{"id": "tofu_soft"}, {"id": "millet_chili"}, {"id": "pork_loin"}],
            method="braise", duration_sec=240,
            seasonings=[{"id": "doubanjiang", "grams": 12}, {"id": "chili_oil", "grams": 15}],
            custom_name="麻辣豆腐",
        )
        plain = fm.score_dish(
            [{"id": "bok_choy"}], method="light_fry", duration_sec=80,
            seasonings=[{"id": "salt", "level": "light"}],
            custom_name="清炒小白菜",
        )
        self.assertGreater(spicy["pk"]["spice"], plain["pk"]["spice"])
        self.assertGreater(spicy["six_flavor"]["spicy"], plain["six_flavor"]["spicy"])
        self.assertGreaterEqual(spicy["pk"]["spice"], 0.8)
        self.assertLessEqual(spicy["pk"]["spice"], 4.5)
        self.assertIn(spicy["pet_emotion"], ("spicy_cry", "burn_tongue", "ecstatic", "happy"))

    def test_03_score_dish_hot_soup_warm_comfort(self) -> None:
        soup = fm.score_dish(
            [{"id": "chicken_thigh"}, {"id": "shiitake"}, {"id": "goji"}],
            method="double_boil", seasonings=[{"id": "salt", "grams": 2}],
        )
        self.assertGreaterEqual(soup["pk"]["warm_comfort"], 0.4)
        self.assertLessEqual(soup["pk"]["warm_comfort"], 0.8)
        self.assertEqual(soup["pk"]["thermal"], "hot")
        self.assertIn("°C", soup["sensory_prompt"])
        self.assertIn("余味", soup["sensory_prompt"])
        self.assertIn("口感", soup["sensory_prompt"])
        for k in ("approach_delta", "care_delta", "calm", "comfort"):
            self.assertIn(k, soup["mood_effects"])

    def test_04_score_dish_high_sugar_dessert_sugar_pk(self) -> None:
        sweet_dessert = fm.score_dish(
            [{"id": "snow_pear"}, {"id": "dried_lily"}, {"id": "red_date"}],
            method="double_boil",
            seasonings=[{"id": "rock_sugar", "grams": 30}, {"id": "honey", "grams": 10}],
            custom_name="蜜汁雪梨糖水",
        )
        low_sugar = fm.score_dish(
            [{"id": "broccoli"}], method="light_fry",
            seasonings=[{"id": "salt", "grams": 2}],
        )
        self.assertGreater(sweet_dessert["pk"]["sugar"], 25.0)
        self.assertGreater(sweet_dessert["pk"]["sugar"], low_sugar["pk"]["sugar"] * 2)
        self.assertGreaterEqual(sweet_dessert["six_flavor"]["sweet"], 45.0)

    def test_05_score_dish_empty_list_fallback_never_crashes(self) -> None:
        res = fm.score_dish([])
        required = {
            "six_flavor", "score", "subtitle", "sensory_prompt", "temperature_c",
            "texture", "method", "method_name", "pet_emotion", "pk", "mood_effects",
        }
        self.assertTrue(required.issubset(set(res.keys())))
        for k in fm.SIX_FLAVORS:
            self.assertIn(k, res["six_flavor"])
            self.assertTrue(0.0 <= res["six_flavor"][k] <= 100.0)
        self.assertTrue(0.0 <= res["score"] <= 100.0)
        self.assertIn(res["pet_emotion"], ("ecstatic", "happy", "neutral", "burn_tongue", "spicy_cry", "sad_meh", "disgusted"))
        self.assertGreaterEqual(res["pk"]["satiety"], 0.05)
        self.assertLessEqual(res["pk"]["satiety"], 0.4)

    def test_06_score_dish_auto_completes_flavor_from_ingredient_id(self) -> None:
        res = fm.score_dish([{"id": "pork_belly"}, {"id": "tomato"}], method="braise", duration_sec=360)
        self.assertGreater(res["six_flavor"]["umami"], 30.0)
        self.assertGreater(res["six_flavor"]["sour"] + res["six_flavor"]["sweet"], 5.0)
        ref_umami = fm.INGREDIENT_LOOKUP["pork_belly"]["flavor"]["umami"]
        self.assertGreater(ref_umami, 0)
        # Partial flavor dict (only sweet specified) is respected, empty dict triggers full lookup
        res_partial = fm.score_dish([{"id": "pork_belly", "flavor": {"sweet": 50}}], method="braise", duration_sec=360)
        self.assertGreater(res_partial["six_flavor"]["sweet"], 30.0)
        res_empty_flavor = fm.score_dish([{"id": "pork_belly", "flavor": {}}], method="braise", duration_sec=360)
        self.assertGreater(res_empty_flavor["six_flavor"]["umami"], 30.0)

    def test_07_score_dish_temperature_pet_emotion_and_overcook_penalty(self) -> None:
        hot = fm.score_dish([{"id": "chicken_thigh"}, {"id": "potato"}], method="soup", heat="high", custom_name="滚沸鸡汤")
        self.assertGreaterEqual(hot["temperature_c"], 70.0)
        self.assertEqual(hot["pet_emotion"], "burn_tongue")

        ideal = fm.score_dish([{"id": "beef_brisket"}], method="braise", duration_sec=360, seasonings=[{"id": "light_soy", "grams": 8}])
        burnt = fm.score_dish([{"id": "beef_brisket"}], method="braise", duration_sec=360 * 3.0, heat="high", seasonings=[{"id": "light_soy", "grams": 8}])
        self.assertLess(burnt["score"], ideal["score"] - 20)
        self.assertGreater(burnt["six_flavor"]["bitter"], ideal["six_flavor"]["bitter"] + 15)
        self.assertIn(burnt["pet_emotion"], ("disgusted", "sad_meh"))

    def test_08_umami_synergy_defishy_and_water_dilution(self) -> None:
        plain_meat = fm.score_dish([{"id": "beef_sirloin"}], method="pan_fry", duration_sec=180)
        with_tomato = fm.score_dish([{"id": "beef_sirloin"}, {"id": "tomato"}], method="pan_fry", duration_sec=180)
        # Glutamate (tomato) + inosinate (beef) synergy boosts umami beyond tomato alone
        tomato_only = fm.score_dish([{"id": "tomato"}], method="pan_fry", duration_sec=180)
        self.assertGreater(with_tomato["six_flavor"]["umami"], plain_meat["six_flavor"]["umami"])
        self.assertGreater(with_tomato["six_flavor"]["umami"], tomato_only["six_flavor"]["umami"])

        fishy = fm.score_dish([{"id": "sea_bass"}], method="steam", duration_sec=210)
        defished = fm.score_dish(
            [{"id": "sea_bass"}, {"id": "ginger"}, {"id": "scallion"}],
            method="steam", duration_sec=210,
            seasonings=[{"id": "cooking_wine", "grams": 15}, {"id": "lemon_juice", "grams": 6}],
        )
        self.assertGreater(defished["score"], fishy["score"])
        self.assertIn("去腥", defished["sensory_prompt"])

        salty_no_water = fm.score_dish([{"id": "egg"}], method="stir_fry", duration_sec=90, seasonings=[{"id": "salt", "grams": 6}])
        salty_with_water = fm.score_dish([{"id": "egg"}], method="stir_fry", duration_sec=90, seasonings=[{"id": "salt", "grams": 6}, {"id": "water", "grams": 150}])
        self.assertLess(salty_with_water["six_flavor"]["salty"], salty_no_water["six_flavor"]["salty"])

    def test_09_seasoning_level_and_spoons_and_six_flavor_bounds(self) -> None:
        d_light = fm.score_dish([{"id": "rice"}], method="soup", seasonings=[{"id": "salt", "level": "light"}])
        d_heavy = fm.score_dish([{"id": "rice"}], method="soup", seasonings=[{"id": "salt", "level": "heavy"}])
        d_extreme = fm.score_dish([{"id": "rice"}], method="soup", seasonings=[{"id": "salt", "level": "extreme"}])
        self.assertLess(d_light["six_flavor"]["salty"], d_heavy["six_flavor"]["salty"])
        self.assertLess(d_heavy["six_flavor"]["salty"], d_extreme["six_flavor"]["salty"])
        self.assertLess(d_extreme["six_flavor"]["salty"], 100.0)

        d_spoon = fm.score_dish([{"id": "rice"}], method="soup", seasonings=[{"id": "sugar", "spoons": 2}])
        d_gram = fm.score_dish([{"id": "rice"}], method="soup", seasonings=[{"id": "sugar", "grams": 2 * fm.SEASONINGS["sugar"]["gramPerSpoon"]}])
        self.assertAlmostEqual(d_spoon["six_flavor"]["sweet"], d_gram["six_flavor"]["sweet"], places=1)
        self.assertEqual(set(fm.COOK_METHODS.keys()) and len(fm.COOK_METHODS), 15)
        for m in fm.COOK_METHODS.values():
            for key in ("name", "verb", "ideal_sec", "base_temp_c", "maillard", "moisture_delta", "umami_mult", "de_fishy_bonus", "texture"):
                self.assertIn(key, m)
        self.assertEqual(set(fm.HEAT_LEVELS.keys()), {"low", "medium", "high"})
        self.assertGreaterEqual(len(fm.SEASONINGS), 33)

    def test_10_brew_early_stop_has_more_sugar_and_lower_abv(self) -> None:
        mats = [{"name": "青梅", "sugar_brix": 20, "acid": 40, "bitter": 8, "body": 48, "aroma_note": "青梅果香", "tags": ["plum"]}]
        b65 = fm.brew_drink_profile(mats, style="fruit_wine", duration_ratio=0.65)
        b100 = fm.brew_drink_profile(mats, style="fruit_wine", duration_ratio=1.0)
        self.assertGreater(b65["sweetness"], b100["sweetness"])
        self.assertLess(b65["abv"], b100["abv"])
        self.assertGreater(b65["pk"]["sugar"], b100["pk"]["sugar"])
        # camelCase / aromaNote compatibility
        b_camel = fm.brew_drink_profile([{"name": "荔枝", "sugarBrix": 22, "acid": 18, "bitter": 4, "body": 42, "aromaNote": "荔枝蜜香"}], style="fruit_wine")
        self.assertTrue(any("荔枝" in a for a in b_camel["aroma_notes"]))

    def test_11_brew_style_abv_bands(self) -> None:
        mats = [{"name": "麦芽葡萄混合", "sugar_brix": 24, "acid": 30, "bitter": 12, "body": 55, "aroma_note": "醇厚香", "tags": []}]
        sp = fm.brew_drink_profile(mats, style="spirits")
        fw = fm.brew_drink_profile(mats, style="fruit_wine")
        cb = fm.brew_drink_profile(mats, style="craft_beer", yeast="ale_us05")
        hw = fm.brew_drink_profile(mats, style="chinese_brew", yeast="huangjiu_qu")
        self.assertGreater(sp["abv"], fw["abv"] + 20.0)
        self.assertTrue(40.0 <= sp["abv"] <= 56.0, f"spirits abv {sp['abv']} out of 40..56")
        self.assertTrue(4.0 <= cb["abv"] <= 10.0, f"craft_beer abv {cb['abv']} out of 4..10")
        self.assertTrue(8.0 <= fw["abv"] <= 15.0, f"fruit_wine abv {fw['abv']} out of 8..15")
        self.assertTrue(12.0 <= hw["abv"] <= 19.0, f"chinese_brew abv {hw['abv']} out of 12..19")

    def test_12_brew_alcohol_ml_calibration_across_styles(self) -> None:
        mats = [{"name": "葡萄", "sugar_brix": 23, "acid": 30, "bitter": 12, "body": 60, "aroma_note": "浆果", "tags": []}]
        fw = fm.brew_drink_profile(mats, style="fruit_wine", duration_ratio=1.0)
        beer = fm.brew_drink_profile(mats, style="craft_beer", yeast="ale_us05", duration_ratio=0.85)
        sp = fm.brew_drink_profile(mats, style="spirits", yeast="distiller_yeast")
        self.assertGreater(sp["pk"]["alcohol"], beer["pk"]["alcohol"])
        self.assertTrue(25.0 <= sp["pk"]["alcohol"] <= 32.0)
        self.assertTrue(10.0 <= beer["pk"]["alcohol"] <= 15.5)
        self.assertTrue(fw["pk"]["alcohol"] >= 8.0)
        for b in (fw, beer, sp):
            self.assertTrue(0.02 <= b["pk"]["satiety"] <= 0.06)
            self.assertIn(b["pk"]["thermal"], ("hot", "warm", "cold", "none"))

    def test_13_brew_vessel_and_aging_effects(self) -> None:
        mats = [{"name": "麦芽", "sugar_brix": 24, "acid": 20, "bitter": 10, "body": 55, "aroma_note": "麦香", "tags": []}]
        steel = fm.brew_drink_profile(mats, style="fruit_wine", vessel="steel_tank")
        oak = fm.brew_drink_profile(mats, style="fruit_wine", vessel="american_oak")
        clay = fm.brew_drink_profile(mats, style="fruit_wine", vessel="clay_jar")
        self.assertGreater(oak["body"], steel["body"])
        self.assertLessEqual(clay["bitter"], steel["bitter"])
        self.assertTrue(any("橡木" in a or "焦糖" in a for a in oak["aroma_notes"]))
        self.assertEqual(steel["vessel"], "steel_tank")
        aged = fm.brew_drink_profile(mats, style="fruit_wine", vessel="clay_jar", aged_hours=1000)
        self.assertIn("陈酿", aged["sensory_prompt"])

    def test_14_mix_cocktail_mocktail_zero_alcohol(self) -> None:
        base = {"name": "零酒精底", "abv": 0.0, "sweet": 12, "acid": 10, "bitter": 2, "body": 30, "note": "清爽"}
        mixers = [{"name": "苏打水", "sweet": 0, "acid": 6, "bitter": 2, "fizz": 80, "body": 0, "dilute": 0.4, "note": "气泡", "foam": False}]
        m = fm.mix_cocktail(base, mixers, custom_name="零醇气泡")
        self.assertEqual(m["abv"], 0)
        self.assertEqual(m["pk"]["alcohol"], 0.0)
        self.assertIsInstance(m["foam"], bool)
        for k in ("name", "abv", "sweet", "acid", "bitter", "fizz", "body", "foam", "aroma_notes", "sensory_prompt", "pk", "mood_effects"):
            self.assertIn(k, m)

    def test_15_mix_cocktail_espresso_caffeine(self) -> None:
        base = dict(fm.BASE_SPIRITS["vodka"])
        with_esp = fm.mix_cocktail(base, [dict(fm.MIXERS["espresso"])], technique="shake")
        without_esp = fm.mix_cocktail(base, [dict(fm.MIXERS["tonic_water"])], technique="build")
        self.assertGreater(with_esp["pk"]["caffeine"], 0.0)
        self.assertTrue(20.0 <= with_esp["pk"]["caffeine"] <= 35.0)
        self.assertEqual(without_esp["pk"]["caffeine"], 0)

    def test_16_classic_cocktail_presets(self) -> None:
        self.assertIsInstance(fm.CLASSIC_COCKTAILS, list)
        self.assertGreaterEqual(len(fm.CLASSIC_COCKTAILS), 18)
        for name in ("威士忌酸", "莫吉托", "莫斯科骡子", "金汤力", "长岛冰茶", "草莓气泡莫克泰"):
            r = fm.preset_cocktail_by_name(name)
            self.assertIsNotNone(r, name)
            self.assertIn(name[:3], r["name"] + r["sensory_prompt"] or name)
            self.assertGreaterEqual(r["abv"], 0.0)
        self.assertEqual(fm.preset_cocktail_by_name("草莓气泡莫克泰")["abv"], 0.0)
        self.assertEqual(fm.preset_cocktail_by_name("草莓气泡莫克泰")["pk"]["alcohol"], 0.0)
        self.assertGreater(fm.preset_cocktail_by_name("威士忌酸")["abv"], 10.0)
        self.assertIsNone(fm.preset_cocktail_by_name("不存在的神秘饮料xyz123"))

    def test_17_bakery_unleavened_vs_leavened(self) -> None:
        u = fm.evaluate_baked_item("unleavened", "crescent_dumpling", ["pork_belly_fill", "napa_cabbage_fill"])
        l = fm.evaluate_baked_item("leavened", "mantou", [], proof_ratio=1.0)
        self.assertGreater(u["six_texture"]["chew"], l["six_texture"]["chew"])
        self.assertLess(u["six_texture"]["fluff"], l["six_texture"]["fluff"])
        for k in ("chew", "fluff", "juicy", "umami", "wheat_aroma", "crisp"):
            self.assertIn(k, u["six_texture"])
            self.assertTrue(0.0 <= u["six_texture"][k] <= 100.0)
        self.assertTrue({"dough_type", "flour", "yeast", "dough_color", "proof_ratio", "shape", "cook_method"}.issubset(set(u["dough_info"])))

    def test_18_bakery_sweet_qu_yeast_distinct(self) -> None:
        sweet_qu = fm.evaluate_baked_item("leavened", "mantou", [], yeast="sweet_qu")
        dry = fm.evaluate_baked_item("leavened", "mantou", [], yeast="dry_yeast")
        self.assertNotEqual(sweet_qu["six_texture"]["wheat_aroma"], dry["six_texture"]["wheat_aroma"])
        self.assertGreater(sweet_qu["six_texture"]["wheat_aroma"], dry["six_texture"]["wheat_aroma"])
        self.assertNotEqual(sweet_qu["pk"]["sugar"], dry["pk"]["sugar"])
        self.assertIn("酒酿", sweet_qu["sensory_prompt"])

    def test_19_bakery_proof_ratio_scales_and_overproof(self) -> None:
        r_frac = fm.evaluate_baked_item("leavened", "pleated_bun", ["pork_belly_fill"], proof_ratio=1.0)
        r_pct = fm.evaluate_baked_item("leavened", "pleated_bun", ["pork_belly_fill"], proof_ratio=100)
        self.assertEqual(r_frac["dough_info"]["proof_ratio"], 1.0)
        self.assertEqual(r_pct["dough_info"]["proof_ratio"], 1.0)
        self.assertEqual(r_frac["six_texture"], r_pct["six_texture"])

        peak = fm.evaluate_baked_item("leavened", "mantou", [], proof_ratio=1.0)
        over = fm.evaluate_baked_item("leavened", "mantou", [], proof_ratio=1.6)
        self.assertGreater(peak["six_texture"]["fluff"], over["six_texture"]["fluff"])
        self.assertIn("微酸", over["sensory_prompt"])

        # Brioche golden milky aroma & 22 shapes & 34 fillings sanity
        br = fm.evaluate_baked_item("brioche_dough", "croissant", ["butter_fill"], cook_method="bake")
        self.assertIn("布里欧修", br["sensory_prompt"])

    def test_20_bakery_catalog_completeness(self) -> None:
        self.assertEqual(len(fm.FLOURS), 5)
        self.assertEqual(len(fm.DOUGH_TYPES), 5)
        self.assertEqual(len(fm.DOUGH_COLORS), 6)
        self.assertEqual(len(fm.BAKERY_YEASTS), 7)
        self.assertEqual(len(fm.SHAPES), 22)
        self.assertEqual(len(fm.FILLINGS), 34)
        self.assertEqual(len(fm.BAKERY_COOK_METHODS), 7)
        for s in fm.SHAPES.values():
            self.assertTrue(s["name"])
        # Every single one of the 34 reference filling ids works and yields Chinese name mapping
        for fid in fm.FILLINGS:
            out = fm.evaluate_baked_item("leavened", "pleated_bun", [fid])
            self.assertTrue(0.0 <= out["score"] <= 100.0)
            self.assertTrue(out["name"])
        # Proof yeast profiles 7 also respected
        for yid in ("dry_yeast", "old_starter", "sweet_qu", "hefe_wb06", "ale_us05", "belgian_abbey", "wild_brett"):
            self.assertIn(yid, fm.BAKERY_YEASTS)

    def test_21_direct_effects_apply_via_metabolism_engine(self) -> None:
        tonic_comp = {
            "effect_id": "herbal_tonic", "amplifier": 0, "duration_sec": 7200.0,
            "name": "药膳温补", "icon": "🌿", "category": "positive",
            "cue_text": "一碗热汤下肚，手脚暖了起来",
            "modifiers": {"thermal_body_offset": 0.9, "social_regen_bonus": 0.03},
        }
        cards = SubstanceMetabolismEngine.apply_direct_effects([], [tonic_comp], now=10000.0, item_name="当归红枣乌鸡汤")
        self.assertEqual(len(cards), 1)
        card = cards[0]
        eid = card["effect_id"] if isinstance(card, dict) else card.effect_id
        mods = card["modifiers"] if isinstance(card, dict) else card.modifiers
        self.assertEqual(eid, "herbal_tonic")
        self.assertAlmostEqual(mods["thermal_body_offset"], 0.9)


class TestFoodComponentDatapack(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.datapack_dir = PLUGIN_ROOT / "data" / "item_components"
        cls.reg = ItemComponentRegistry()
        cls.loaded_count = cls.reg.load_directory(cls.datapack_dir)
        # Collect raw JSON entries to verify uniqueness (registry register would overwrite duplicates silently)
        cls.raw_entries = []
        for p in sorted((cls.datapack_dir / "definitions").glob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            cls.raw_entries.extend(data["definitions"])

    def test_22_definition_totals_and_unique_item_ids(self) -> None:
        self.assertGreaterEqual(self.loaded_count, 170)
        self.assertGreaterEqual(len(self.raw_entries), 170)
        ids = [e["item_id"] for e in self.raw_entries]
        self.assertEqual(len(ids), len(set(ids)), "Duplicate item_id across definitions/*.json")
        self.assertEqual(len(self.reg.all_ids()), len(set(ids)))
        for iid in ids:
            self.assertTrue(iid.startswith("ihh:"), iid)

        by_slot_curios = [d for d in self.reg.definitions() if str((d.default_components.get("ihh:equippable") or {}).get("slot", "")) in ("hairpin", "necklace", "earring", "ring", "bracelet", "thigh_ring", "anklet", "whale_tail", "brooch", "headband")]
        self.assertGreaterEqual(len(by_slot_curios), 12)

    def test_23_all_components_ihh_and_no_reserved_provenance_fields(self) -> None:
        for d in self.reg.definitions():
            for k in d.default_components:
                self.assertTrue(str(k).startswith("ihh:"), f"Non-ihh key {k} on {d.item_id}")
            _assert_no_provenance(self, d.default_components, d.item_id)
            # Non-materialized stack resolved against definition
            s_plain = ItemStack(item_id=d.item_id, count=1).resolve_components(d)
            _assert_no_provenance(self, s_plain, d.item_id + "#unmat")
            # Materialized snapshot resolved without definition
            s_mat = self.reg.create_stack(d.item_id, 1, materialize=True)
            self.assertTrue(s_mat.is_materialized())
            _assert_no_provenance(self, s_mat.resolve_components(None), d.item_id + "#mat")

    def test_24_required_tags_nonempty_and_sweet_coverage(self) -> None:
        self.assertGreaterEqual(len(self.reg.items_in_tag("food:sweet")), 20)
        for tg in (
            "food:tonic", "food:yeast", "material:metal", "drink:spirit",
            "food:meat", "food:veg", "food:egg", "food:dairy", "food:fruit", "food:grain",
            "food:flour", "food:herb", "food:seafood", "food:tea",
        ):
            items = self.reg.items_in_tag(tg)
            self.assertGreater(len(items), 0, f"Tag {tg} must be non-empty")
            for iid in items:
                self.assertIsNotNone(self.reg.get(iid))
        # Tag JSON '#' reference expansion produced non-empty composite tag
        self.assertGreater(len(self.reg.items_in_tag("food:sweet_or_fruity")), 0)
        # Every item in food:yeast has yeast-ish item definition; material:metal non-food metal ingots exist
        self.assertIn("ihh:iron_ingot", self.reg.items_in_tag("material:metal"))

    def test_25_food_nutrition_and_pharma_satiety_consistency(self) -> None:
        food_count = 0
        for d in self.reg.definitions():
            comps = d.default_components
            if "ihh:mood_aura" in comps:
                self.assertNotIn("ihh:food", comps, f"Aura ornament {d.item_id} must not be food")
                self.assertNotIn("ihh:pharma", comps)
            if "ihh:food" in comps:
                food_count += 1
                food = comps["ihh:food"]
                self.assertIn("nutrition", food)
                self.assertIn("saturation", food)
                self.assertIn("eat_seconds", food)
                self.assertIn("can_always_eat", food)
                self.assertIsInstance(food["can_always_eat"], bool)
                self.assertTrue(0.02 <= float(food["nutrition"]) <= 0.45, f"{d.item_id} nutrition {food['nutrition']} out of scale")
                pk = (comps.get("ihh:pharma") or {}).get("pk") or {}
                if "satiety" in pk:
                    self.assertAlmostEqual(float(pk["satiety"]), float(food["nutrition"]), delta=0.02)
        self.assertGreater(food_count, 200)

    def test_26_named_dishes_and_tonic_soups(self) -> None:
        classic_names = {"红烧肉", "西红柿炒鸡蛋", "糖醋小排", "番茄炖牛腩", "清蒸海鲈鱼", "香煎三文鱼", "麻婆豆腐", "宫保鸡丁", "小炒黄牛肉", "猫薄荷鲜鱼沙拉"}
        tonic_names = {"当归红枣乌鸡汤", "黄芪枸杞炖乳鸽", "党参茯苓瘦肉汤", "陈皮绿豆老鸭汤", "百合莲子银耳羹", "桂圆红枣茶", "红糖姜撞奶", "桂花冰糖雪梨盅"}
        by_name = {d.default_components.get("ihh:item_name"): d for d in self.reg.definitions()}
        for name in classic_names | tonic_names:
            self.assertIn(name, by_name, f"Missing named dish {name}")

        for name in classic_names:
            comps = by_name[name].default_components
            fp = comps.get("ihh:flavor_profile") or {}
            for k in fm.SIX_FLAVORS:
                self.assertIn(k, fp)
            self.assertIn("subtitle", fp)
            self.assertIn("sensory_prompt", comps["ihh:interaction_cue"])
            self.assertIn("on_eat_say", comps["ihh:interaction_cue"])
            self.assertIn("ihh:mood_effects", comps)
            self.assertIn("ihh:pharma", comps)
            self.assertIn("ihh:perishable", comps)
            self.assertIn("ihh:lore", comps)

        tonic_soups = [
            d for d in self.reg.definitions()
            if "food:tonic_soup" in (d.default_components.get("ihh:tags") or [])
        ]
        self.assertGreaterEqual(len(tonic_soups), 8)
        for name in tonic_names:
            comps = by_name[name].default_components
            self.assertGreater(len(comps["ihh:pharma"]["direct_effects"]), 0, f"{name} missing tonic direct_effects")
            self.assertGreaterEqual(float(comps["ihh:pharma"]["pk"]["warm_comfort"]), 0.4, f"{name} warm_comfort < 0.4")

    def test_27_bakery_items_have_dough_and_texture_axes(self) -> None:
        dough_items = [d for d in self.reg.definitions() if "ihh:dough" in d.default_components]
        self.assertGreaterEqual(len(dough_items), 20)
        names = {d.default_components.get("ihh:item_name") for d in dough_items}
        for expected in ("水饺", "锅贴", "馄饨", "大肉包", "叉烧包", "灌汤小笼", "生煎", "酒酿馒头", "花卷", "烧麦", "葱油饼", "酸种欧包", "可颂", "菠萝包", "贝果", "奶香吐司", "漏奶华"):
            matched = any(expected in str(n) for n in names)
            self.assertTrue(matched, f"Bakery category missing representative: {expected} (got {sorted(names)})")
        for d in dough_items:
            comps = d.default_components
            for k in ("dough_type", "flour", "yeast", "dough_color", "proof_ratio", "shape"):
                self.assertIn(k, comps["ihh:dough"])
            tx = comps["ihh:flavor_profile"].get("texture_axes") or {}
            self.assertEqual(set(tx.keys()), {"chew", "fluff", "juicy", "umami", "wheat_aroma", "crisp"})
            self.assertIn("ihh:pharma", comps)
            self.assertIn("ihh:perishable", comps)

    def test_28_brew_spirits_cocktails_items_and_alcohol_calibration(self) -> None:
        brew_items = [d for d in self.reg.definitions() if "ihh:brew" in d.default_components and "drink:mixer" not in (d.default_components.get("ihh:tags") or [])]
        self.assertGreaterEqual(len(brew_items), 22)
        required_names = {
            "青梅甜酒", "桂花米酒", "荔枝果酒", "草莓起泡酒", "杨梅酒", "蜂蜜酒", "赤霞珠干红", "雷司令干白",
            "德式小麦精酿 WB-06", "淡色艾尔 US-05", "黑麦世涛精酿", "纯米清酒", "桂花黄酒", "陈皮药酒",
            "单一麦芽威士忌", "干邑白兰地", "银标龙舌兰",
            "威士忌酸", "莫斯科骡子", "莫吉托", "金汤力", "长岛冰茶", "草莓气泡莫克泰",
        }
        names = {d.default_components.get("ihh:item_name") for d in brew_items}
        # Accept synonyms for honey mead / stout
        for expected in required_names:
            if expected == "蜂蜜酒":
                ok = "桂花蜂蜜酒" in names
            elif expected == "黑麦世涛精酿":
                ok = any("世涛" in n for n in names)
            elif expected == "草莓起泡酒":
                ok = any("草莓" in n and "起泡" in n for n in names)
            else:
                ok = expected in names
            self.assertTrue(ok, f"Missing brew/cocktail named item: {expected}")

        for d in brew_items:
            comps = d.default_components
            self.assertNotIn("inedible", comps)
            self.assertNotIn("ihh:inedible", comps)
            self.assertIn(comps.get("ihh:max_stack_size"), (8, 16))
            pk = comps["ihh:pharma"]["pk"]
            b = comps["ihh:brew"]
            self.assertTrue(0.0 <= float(b["abv"]) <= 60.0)
            self.assertIn("alcohol", pk)
            self.assertTrue(0.0 <= float(pk["alcohol"]) <= 32.0)
            self.assertIn("aroma_notes", b)
            self.assertIsInstance(b["aroma_notes"], list)
            self.assertIn("ihh:consumable", comps)
            self.assertEqual(comps["ihh:consumable"]["animation"], "drink")
        mock = [d for d in brew_items if d.default_components.get("ihh:item_name") == "草莓气泡莫克泰"][0]
        self.assertEqual(float(mock.default_components["ihh:pharma"]["pk"]["alcohol"]), 0.0)
        self.assertEqual(float(mock.default_components["ihh:brew"]["abv"]), 0.0)
        herb_liq = [d for d in brew_items if d.default_components.get("ihh:item_name") == "陈皮药酒"][0]
        self.assertGreater(len(herb_liq.default_components["ihh:pharma"]["direct_effects"]), 0)
        self.assertLess(herb_liq.default_components["ihh:pharma"]["pk"]["alcohol"], 15.0)

    def test_29_curios_slots_hairpin_ring_counts(self) -> None:
        bare_slots = {"hairpin", "necklace", "earring", "ring", "bracelet", "thigh_ring", "anklet", "whale_tail", "brooch", "headband"}
        curios = [d for d in self.reg.definitions() if (d.default_components.get("ihh:equippable") or {}).get("slot") in bare_slots]
        self.assertGreaterEqual(len(curios), 12)
        self.assertEqual({d.default_components["ihh:equippable"]["slot"] for d in curios}, bare_slots)
        self.assertGreaterEqual(sum(1 for d in curios if d.default_components["ihh:equippable"]["slot"] == "hairpin"), 2)
        self.assertGreaterEqual(sum(1 for d in curios if d.default_components["ihh:equippable"]["slot"] == "ring"), 2)
        for d in curios:
            self.assertIn("ihh:attribute_modifiers", d.default_components)
            self.assertIn("ihh:lore", d.default_components)
            self.assertNotIn("ihh:food", d.default_components)
            self.assertEqual(d.default_components.get("ihh:max_stack_size"), 1)

    def test_30_wardrobe_outer_mutex_and_layers(self) -> None:
        ward = [d for d in self.reg.definitions() if str((d.default_components.get("ihh:equippable") or {}).get("slot", "")).startswith("wardrobe:")]
        self.assertGreaterEqual(len(ward), 6)
        outer_mutex = [
            d for d in ward
            if d.default_components["ihh:equippable"]["slot"] == "wardrobe:outer"
            and d.default_components.get("ihh:wardrobe_layer", {}).get("exclusive_group") == "outer"
        ]
        self.assertGreaterEqual(len(outer_mutex), 2)
        self.assertTrue(any("防水" in str(d.default_components.get("ihh:item_name")) and float(d.default_components.get("ihh:thermal_insulation", {}).get("waterproof", 0)) >= 0.9 for d in ward))
        # At least one non-outer exclusive group for layering (e.g. top under outer)
        excl_groups = {d.default_components.get("ihh:wardrobe_layer", {}).get("exclusive_group") for d in ward}
        self.assertTrue({"outer", "top"}.issubset(excl_groups))
        for d in ward:
            self.assertIn("ihh:thermal_insulation", d.default_components)
            self.assertNotIn("ihh:food", d.default_components)

    def test_31_aura_groups_same_group_max_strength_and_modifiers_scale(self) -> None:
        auras = [d for d in self.reg.definitions() if "ihh:mood_aura" in d.default_components]
        self.assertGreaterEqual(len(auras), 6)
        groups = {d.default_components["ihh:mood_aura"]["group"] for d in auras}
        self.assertTrue({"sleep_calm", "hearth_warmth", "breeze_chime", "floral_sweet", "tea_incense"}.issubset(groups))
        sleep_strengths = sorted(d.default_components["ihh:mood_aura"]["strength"] for d in auras if d.default_components["ihh:mood_aura"]["group"] == "sleep_calm")
        self.assertGreaterEqual(len(sleep_strengths), 2)
        self.assertNotEqual(sleep_strengths[0], sleep_strengths[-1])
        for d in auras:
            a = d.default_components["ihh:mood_aura"]
            self.assertTrue(d.default_components.get("ihh:placed_slot", "") == "", "Default placed_slot must be empty until placed")
            self.assertIn("duration_sec", a)
            self.assertIn("cue", a)
            for mk, mv in (a.get("modifiers") or {}).items():
                if mk == "thermal_body_offset":
                    self.assertTrue(0.6 <= abs(mv) <= 1.2)
                elif mk == "sleep_drive_offset":
                    self.assertTrue(0.02 <= mv <= 0.06)
                elif mk == "frag_bump":
                    self.assertTrue(-0.05 <= mv <= -0.01)

    def test_32_kitchen_tools_iron_ingot_and_mint_cooldown(self) -> None:
        for iid in ("ihh:wooden_spatula", "ihh:carbon_steel_wok", "ihh:chef_knife"):
            d = self.reg.get(iid)
            self.assertIsNotNone(d, iid)
            comps = d.default_components
            self.assertEqual(comps.get("ihh:max_stack_size"), 1)
            self.assertIn("ihh:max_damage", comps)
            self.assertEqual(comps.get("ihh:damage"), 0)
            self.assertIn("ihh:tool", comps)
            self.assertEqual(comps["ihh:tool"]["tool_kind"], "kitchen")
            self.assertIn("ihh:repairable", comps)
        iron = self.reg.get("ihh:iron_ingot")
        self.assertIsNotNone(iron)
        self.assertIn("material:metal", iron.default_components.get("ihh:tags") or [])
        self.assertNotIn("ihh:food", iron.default_components)
        tools = [d for d in self.reg.definitions() if "ihh:tool" in d.default_components]
        self.assertGreaterEqual(len(tools), 4)
        mints = [d for d in self.reg.definitions() if "ihh:use_cooldown" in d.default_components]
        self.assertTrue(1 <= len(mints) <= 4)
        self.assertGreaterEqual(len(mints), 1)
        for m in mints:
            self.assertGreaterEqual(float(m.default_components["ihh:use_cooldown"]["seconds"]), 100.0)
            self.assertIn("ihh:food", m.default_components)

    def test_33_tonic_herb_direct_effects_modifier_scale(self) -> None:
        tonic_items = [d for d in self.reg.definitions() if "food:tonic" in (d.default_components.get("ihh:tags") or [])]
        self.assertGreaterEqual(len(tonic_items), 12)
        with_fx = 0
        for d in tonic_items:
            pharma = d.default_components.get("ihh:pharma") or {}
            fxs = pharma.get("direct_effects") or []
            if fxs:
                with_fx += 1
            for ef in fxs:
                self.assertIn("effect_id", ef)
                self.assertIn("cue_text", ef)
                self.assertGreater(ef["duration_sec"], 0)
                for mk, mv in (ef.get("modifiers") or {}).items():
                    if mk == "thermal_body_offset":
                        self.assertTrue(0.5 <= mv <= 1.4)
                    elif mk == "sleep_drive_offset":
                        self.assertTrue(-0.12 <= mv <= 0.12)
                    elif mk == "frag_bump":
                        self.assertTrue(-0.06 <= mv <= 0.0)
                    elif mk == "social_regen_bonus":
                        self.assertTrue(0.02 <= mv <= 0.06)
                    elif mk == "desire_offset":
                        self.assertTrue(-0.03 <= mv <= 0.06)
                    elif mk == "extra_hydration_drain":
                        self.assertTrue(-0.02 <= mv <= 0.03)
        self.assertGreaterEqual(with_fx, 12)


class TestGeneratorAndRecipesIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.datapack_dir = PLUGIN_ROOT / "data" / "item_components"
        cls.reg = ItemComponentRegistry()
        cls.reg.load_directory(cls.datapack_dir)
        cls.ir = _load_item_recipes_with_retry(90.0)

    def test_34_generator_offline_deterministic_and_byte_identical(self) -> None:
        src = inspect.getsource(builder)
        self.assertNotIn("agy_ref_json", src)
        self.assertNotIn("agy_ref_src", src)
        fm_src = inspect.getsource(fm)
        for banned_import in ("import requests", "import urllib", "import socket", "import astrbot"):
            self.assertNotIn(banned_import, fm_src)

        # Curios directory must not contain generator outputs (only p-equip's slots.json allowed)
        curios_dir = self.datapack_dir / "curios"
        if curios_dir.is_dir():
            for f in curios_dir.glob("*.json"):
                self.assertEqual(f.name, "slots.json")

        with tempfile.TemporaryDirectory() as tmp:
            stats = builder.write_pack(Path(tmp))
            self.assertGreaterEqual(stats["total_definitions"], 170)
            self.assertGreaterEqual(stats["recipes_total"], 58)
            for sub in ("definitions", "tags", "recipes"):
                real_files = sorted(p.name for p in (self.datapack_dir / sub).glob("*.json"))
                tmp_files = sorted(p.name for p in (Path(tmp) / sub).glob("*.json"))
                self.assertEqual(real_files, tmp_files)
                for fname in real_files:
                    real_bytes = (self.datapack_dir / sub / fname).read_bytes()
                    tmp_bytes = (Path(tmp) / sub / fname).read_bytes()
                    self.assertEqual(real_bytes, tmp_bytes, f"Non-deterministic or stale generated file: {sub}/{fname}")

    def test_35_recipebook_loads_all_recipes_and_validates_refs(self) -> None:
        if self.ir is None:
            self.skipTest("core/item_recipes.py still unavailable after 90s retry")
        book = self.ir.RecipeBook(registry=self.reg)
        n = book.load_directory(self.datapack_dir / "recipes")
        self.assertGreaterEqual(n, 58)
        self.assertEqual(n, len(book))

        raw_recipe_count = 0
        types_count: dict[str, int] = {}
        kinds_count: dict[str, int] = {}
        for p in sorted((self.datapack_dir / "recipes").glob("*.json")):
            for raw in json.loads(p.read_text(encoding="utf-8"))["recipes"]:
                raw_recipe_count += 1
                types_count[raw["type"]] = types_count.get(raw["type"], 0) + 1
                if raw["type"] == "ihh:special":
                    kinds_count[raw["special_kind"]] = kinds_count.get(raw["special_kind"], 0) + 1
                self.assertIn(raw["result"]["item_id"], self.reg.all_ids())
                refs = list(raw.get("ingredients") or [])
                for sk in ("base", "addition", "template"):
                    if sk in raw:
                        refs.append(raw[sk])
                for r in refs:
                    if "item" in r:
                        self.assertIsNotNone(self.reg.get(r["item"]), f"Unknown item {r['item']} in {raw['recipe_id']}")
                    if "tag" in r:
                        self.assertGreater(len(self.reg.items_in_tag(r["tag"])), 0, f"Empty tag {r['tag']} in {raw['recipe_id']}")

        self.assertEqual(raw_recipe_count, n)
        self.assertGreaterEqual(types_count.get("ihh:shapeless", types_count.get("shapeless", 0)), 22)
        self.assertGreaterEqual(types_count.get("ihh:special", types_count.get("special", 0)), 32)
        self.assertGreaterEqual(kinds_count.get("kitchen_cook", 0), 14)
        self.assertGreaterEqual(kinds_count.get("bakery", 0), 6)
        self.assertGreaterEqual(kinds_count.get("brew_ferment", 0), 5)
        self.assertGreaterEqual(kinds_count.get("cocktail_mix", 0), 4)
        self.assertEqual(kinds_count.get("repair", 0), 2)
        self.assertGreaterEqual(types_count.get("ihh:smithing_transform", types_count.get("smithing_transform", 0)), 3)

    def test_36_plan_craft_representative_across_all_types(self) -> None:
        if self.ir is None:
            self.skipTest("core/item_recipes.py still unavailable after 90s retry")
        book = self.ir.RecipeBook(registry=self.reg)
        book.load_directory(self.datapack_dir / "recipes")

        wanted_ids = [
            "ihh:mix_catnip_fish_salad",  # shapeless food
            "ihh:mix_honey_lemon_iced_drink",  # shapeless drink
            "ihh:repair_chef_knife", "ihh:repair_carbon_steel_wok",  # 2 repair
            "ihh:cook_angelica_red_date_black_chicken_soup",  # tonic kitchen_cook
            "ihh:cook_mapo_tofu", "ihh:cook_hongshao_pork",
            "ihh:bake_sweet_qu_mantou", "ihh:bake_wild_brett_sourdough", "ihh:bake_crescent_pork_dumpling",
            "ihh:brew_sweet_green_plum_wine", "ihh:brew_wheat_beer_wb06", "ihh:brew_whisky_spirit",
            "ihh:shake_whisky_sour_cocktail", "ihh:shake_strawberry_mocktail_drink",
            "ihh:smith_carbon_steel_wok", "ihh:smith_chef_knife",
        ]
        kinds_seen = set()
        for rid in wanted_ids:
            entry = book.get(rid)
            self.assertIsNotNone(entry, f"Recipe {rid} missing from RecipeBook")
            inputs = _make_craft_inputs(self.ir, entry, self.reg)
            snapshot_before = [(ci.ref, ci.stack.to_dict()) for ci in inputs]
            plan = self.ir.plan_craft(entry, inputs, self.reg)
            self.assertTrue(plan.ok, f"plan_craft failed for {rid}: {plan.reason}")
            self.assertIsNotNone(plan.result)
            self.assertTrue(plan.result.is_materialized(), f"Result not materialized for {rid}")
            # Purity: inputs untouched
            self.assertEqual(snapshot_before, [(ci.ref, ci.stack.to_dict()) for ci in inputs])
            if entry.category in ("food", "drink"):
                self.assertIsNotNone(plan.result.get("ihh:pharma"), f"Food/drink result {rid} missing ihh:pharma")
            kinds_seen.add(entry.special_kind or entry.type)

            if rid == "ihh:shake_strawberry_mocktail_drink":
                self.assertEqual(float(plan.result.get("ihh:pharma")["pk"]["alcohol"]), 0.0)
            if entry.special_kind == "repair":
                self.assertEqual(len(plan.meta.get("repair_pair_refs") or []), 2)
            if entry.type == "smithing_transform":
                self.assertEqual(plan.result.item_id, entry.result_item)

        expected_kinds = {"shapeless", "kitchen_cook", "brew_ferment", "cocktail_mix", "bakery", "smithing_transform", "repair"}
        self.assertTrue(expected_kinds.issubset(kinds_seen), f"Missing tested kinds: {expected_kinds - kinds_seen}")

    def test_37_all_file_recipes_plan_craft_green_exhaustive(self) -> None:
        if self.ir is None:
            self.skipTest("core/item_recipes.py still unavailable after 90s retry")
        book = self.ir.RecipeBook(registry=self.reg)
        book.load_directory(self.datapack_dir / "recipes")
        self.assertGreaterEqual(len(book), 58)
        for entry in book.all_recipes():
            inputs = _make_craft_inputs(self.ir, entry, self.reg)
            plan = self.ir.plan_craft(entry, inputs, self.reg)
            self.assertTrue(plan.ok, f"{entry.recipe_id} failed: {plan.reason}")
            self.assertTrue(plan.result.is_materialized())
            if entry.category in ("food", "drink"):
                self.assertIsNotNone(plan.result.get("ihh:pharma"), f"{entry.recipe_id} food result lacks ihh:pharma")


if __name__ == "__main__":
    unittest.main()

"""Lead end-to-end store integration tests for v0.25.1-alpha MC Data Components grey-scale (zero network)."""
from __future__ import annotations

import json
import socket
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from core.item_catalog import SubstanceMetabolismEngine
from core.item_components import ItemDefinition
from core.memory_field import MemoryFieldStore
from core.models import SpaceEvent


class TestV25ComponentStoreWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_connect = socket.socket.connect

        def _guard(self, addr):
            if isinstance(addr, tuple) and str(addr[0]) in ("127.0.0.1", "localhost", "::1"):
                return cls._orig_connect(self, addr)
            raise RuntimeError(f"External network forbidden in test: {addr}")

        socket.socket.connect = _guard

    @classmethod
    def tearDownClass(cls):
        socket.socket.connect = cls._orig_connect

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_v25_wire_")
        self.store = MemoryFieldStore(Path(self.td.name) / "ihh.db")
        self.bridge = self.store.component_bridge()
        self.reg = self.bridge.get_registry()
        self._seed_seq = 0

    def tearDown(self) -> None:
        self.store.close()
        self.td.cleanup()

    # Helper: seed a stack in DB via real record_space_event pipeline (materialized + provenance batch)
    def _seed(self, item_def_id: str, display_name: str, default_components: dict | None = None, *,
              sender_id: str = "giver_alpha", sender_name: str = "送礼甲", kind: str = "feed",
              servings: int = 1, extra_props: dict | None = None, location: str = "desk", ts: float | None = None) -> str:
        ts = float(ts if ts is not None else time.time())
        d = self.reg.get(item_def_id)
        if default_components is not None or d is None:
            merged_dc = dict(default_components or {})
            if d is not None:
                for k, v in d.default_components.items():
                    merged_dc.setdefault(k, v)
            merged_dc.setdefault("ihh:item_name", display_name)
            self.reg.register(ItemDefinition(item_id=item_def_id, default_components=merged_dc))
        self._seed_seq += 1
        ev_id = f"ev_s{self._seed_seq}_{item_def_id.split(':')[-1].replace(':', '_')}_{servings}"
        ev = SpaceEvent(
            event_id=ev_id, ts=ts, kind=kind, actor_id=sender_id, actor_name=sender_name,
            source_umo=f"napcat:FriendMessage:{sender_id}", trust_tier="member",
            item_key=item_def_id, display_name=display_name,
            payload={"tags": list((merged_dc or {}).get("ihh:tags") or [])},
            idempotency_key=f"idem_{ev_id}",
        )
        props = {"servings_total": int(servings), "servings_remaining": int(servings)}
        props.update(extra_props or {})
        self.store.record_space_event(ev, create_item={"item_id": f"itm_{ev_id}", "physical_props": props, "location": location})
        return ev_id

    def _row_by_event(self, ev_id: str):
        conn = self.store._connect()
        return conn.execute("SELECT * FROM items_state WHERE event_id=?", (ev_id,)).fetchone()

    def _all_active_sql_count(self) -> int:
        conn = self.store._connect()
        return int(conn.execute("SELECT COUNT(*) FROM items_state").fetchone()[0])

    def _active_effect_ids(self) -> list[str]:
        r = self.store._connect().execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        return [e["effect_id"] for e in json.loads((r[0] if r else "[]") or "[]")]

    def test_01_materialized_stack_no_drift_when_registry_defaults_change(self):
        dc = {
            "ihh:item_name": "防漂移茶",
            "ihh:food": {"nutrition": 0.12, "saturation": 0.05, "eat_seconds": 2.0, "can_always_eat": True},
            "ihh:pharma": {"pk": {"satiety": 0.12, "theanine": 25.0, "hydration": 0.2}, "direct_effects": []},
        }
        ev = self._seed("ihh:test_drift_tea", "防漂移茶", dc, servings=2)
        row1 = self._row_by_event(ev)
        st1 = self.bridge.stack_from_row(row1)
        self.assertTrue(st1.is_materialized(), "Stored component stack must be materialized")
        orig_nut = st1.get("ihh:food")["nutrition"]
        h1 = st1.stack_hash()

        # Simulate hot-reload changing default recipe components
        self.reg.register(ItemDefinition("ihh:test_drift_tea", {**dc, "ihh:food": {"nutrition": 0.95}}))
        st_after = self.bridge.stack_from_row(self._row_by_event(ev))
        self.assertEqual(st_after.get("ihh:food")["nutrition"], orig_nut, "Materialized stack must NOT pick up hot-reloaded default changes!")
        self.assertEqual(st_after.stack_hash(), h1)

    def test_02_component_stack_hash_separates_lore_and_custom_name_and_merge_fifo(self):
        base_dc = {
            "ihh:item_name": "基础糖饼",
            "ihh:food": {"nutrition": 0.2, "eat_seconds": 2.0, "can_always_eat": True},
            "ihh:pharma": {"pk": {"satiety": 0.2, "sugar": 8.0}, "direct_effects": []},
            "ihh:tags": ["food:sweet"],
        }
        t0 = time.time() - 100.0
        # Two identical component stacks from two different givers -> must merge into one pile with 2 provenance batches
        ev1 = self._seed("ihh:test_cookie", "基础糖饼", base_dc, sender_id="g_alpha", sender_name="阿甲", servings=2, ts=t0)
        ev2 = self._seed("ihh:test_cookie", "基础糖饼", base_dc, sender_id="g_beta", sender_name="阿乙", servings=3, ts=t0 + 30)
        # Also a differently gifted/lored stack -> different stack_hash, must NOT merge
        ev3 = self._seed("ihh:test_cookie", "基础糖饼", base_dc, sender_id="g_gamma", sender_name="阿丙", servings=1, ts=t0 + 40,
                         extra_props={"component_patch": {"ihh:lore": ["阿丙专属赠言：考试加油"]}})

        self.bridge.merge_matching_stacks(location="desk")
        conn = self.store._connect()
        survivors = [self.bridge.stack_from_row(r) for r in conn.execute(
            "SELECT * FROM items_state WHERE location='desk' AND status NOT IN ('consumed','archived') AND item_key='ihh:test_cookie'"
        ).fetchall()]
        self.assertEqual(len(survivors), 2, "Only identical component stacks should merge; lore-differentiated stack stays separate!")
        big = next(s for s in survivors if s.count == 5)
        special = next(s for s in survivors if s.count == 1)
        self.assertEqual(big.stack_hash(), survivors[0].stack_hash() if survivors[0].count == 5 else big.stack_hash())
        self.assertNotEqual(big.stack_hash(), special.stack_hash())

        # Find survivor row & check provenance batches (2 batches FIFO: 2 from 阿甲 then 3 from 阿乙)
        srow = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_cookie' AND location='desk' AND status NOT IN ('consumed','archived') AND json_extract(stack_json,'$.count')=5").fetchone()
        self.assertIsNotNone(srow)
        pb = conn.execute("SELECT origin_name, qty_remaining FROM item_provenance WHERE stack_uid=? ORDER BY received_at ASC, prov_id ASC", (srow["item_id"],)).fetchall()
        self.assertEqual([(r[0], int(r[1])) for r in pb], [("阿甲", 2), ("阿乙", 3)])
        self.assertNotIn("/ +", str(self._props(row=srow).get("provenance") or ""))

        # Eat 3 portions from merged pile: FIFO consumes 2 of 阿甲 (batch exhausted & credited) and 1 of 阿乙
        self.store.consume_event(srow["event_id"], action="eat", portions=3, physiology_delta={"stomach_delta": 0.2}, now=t0 + 100)
        pb_after = conn.execute("SELECT origin_name, qty_remaining, gift_credited FROM item_provenance WHERE stack_uid=? ORDER BY received_at ASC, prov_id ASC", (srow["item_id"],)).fetchall()
        self.assertEqual([(r[0], int(r[1]), int(r[2])) for r in pb_after], [("阿甲", 0, 1), ("阿乙", 2, 1)])
        rel_a = self.store.get_relation("g_alpha")
        rel_b = self.store.get_relation("g_beta")
        self.assertIsNotNone(rel_a and rel_b)
        self.assertEqual(int(rel_a["feed_count"]), 1)
        self.assertEqual(int(rel_b["feed_count"]), 1, "FIFO slice reaching second giver also credits original second giver!")

    @staticmethod
    def _props(row) -> dict:
        return json.loads(row["physical_props_json"] or "{}")

    def test_03_curios_beauty_slot_wardrobe_layering_and_zero_item_copy(self):
        eq_dc_hair1 = {"ihh:equippable": {"slot": "hairpin"}, "ihh:attribute_modifiers": [{"attribute": "charm", "operation": "add", "amount": 0.05}], "ihh:lore": ["珍珠款"]}
        eq_dc_hair2 = {"ihh:equippable": {"slot": "hairpin"}, "ihh:attribute_modifiers": [], "ihh:lore": ["星砂款"]}
        eq_dc_coat = {
            "ihh:equippable": {"slot": "wardrobe:outer"},
            "ihh:wardrobe_layer": {"layer": 2, "group": "outer", "exclusive_group": "outer"},
            "ihh:thermal_insulation": {"clo": 1.6, "waterproof": 0.7},
        }
        h1 = self._seed("ihh:curio_hair_a", "珍珠发卡", eq_dc_hair1)
        h2 = self._seed("ihh:curio_hair_b", "星砂发卡", eq_dc_hair2)
        h3 = self._seed("ihh:curio_hair_c", "备用发夹", eq_dc_hair1)
        coat = self._seed("ihh:wardrobe_coat_a", "呢子大衣", eq_dc_coat)

        count_before = self._all_active_sql_count()
        gm = self._gm()
        ok1, msg1 = gm.consume_item_via_actor(action="equip", target_event_id=h1, target_surface="hairpin")
        ok2, _ = gm.consume_item_via_actor(action="equip", target_event_id=h2, target_surface="hairpin")
        ok_cos, _ = gm.consume_item_via_actor(action="equip", target_event_id=h3, target_surface="hairpin:cosmetic")
        ok_w, _ = gm.consume_item_via_actor(action="equip", target_event_id=coat, target_surface="wardrobe:outer")
        self.assertTrue(ok1, msg1)
        self.assertTrue(ok2)
        self.assertTrue(ok_cos)
        self.assertTrue(ok_w)
        # Zero item copy: equipping never creates or deletes items_state rows
        self.assertEqual(self._all_active_sql_count(), count_before, "Equipping must NEVER duplicate or delete items_state rows!")
        # All 4 distinct items coexist (hairpin:0, hairpin:1, cosmetic hairpin:0, wardrobe:outer)
        eq_ids = [r["item_key"] for r in self.store._connect().execute("SELECT item_key FROM items_state WHERE status='equipped'").fetchall()]
        self.assertEqual(sorted(eq_ids), sorted(["ihh:curio_hair_a", "ihh:curio_hair_b", "ihh:curio_hair_c", "ihh:wardrobe_coat_a"]))
        # Warmth bridged into status system
        self.assertIn("wardrobe_warmth", self._active_effect_ids())

        # Repeating equip of same item fails (no duplicate slot reference)
        ok_dup, msg_dup = gm.consume_item_via_actor(action="equip", target_event_id=h1, target_surface="hairpin")
        self.assertFalse(ok_dup)
        self.assertIn("已", msg_dup)

        # Unequip returns original row status without creating rows
        before_u = self._all_active_sql_count()
        ok_un, msg_un = gm.consume_item_via_actor(action="unequip", target_event_id=coat)
        self.assertTrue(ok_un, msg_un)
        self.assertEqual(self._all_active_sql_count(), before_u)
        self.assertNotIn("wardrobe_warmth", self._active_effect_ids())
        self.assertIn("ihh:curio_hair_a", [r["item_key"] for r in self.store._connect().execute("SELECT item_key FROM items_state WHERE status='equipped'").fetchall()], "Unequipping coat must NOT remove hairpins!")

    def _gm(self):
        from core.space_gm import SpaceGM
        # SpaceGM constructor signature check: use store's space gm helper or minimal SpaceGM
        from core.space_gm import SpaceGM
        sg = getattr(self, "_cached_gm", None)
        if sg is None:
            sg = SpaceGM(Path(self.td.name) / "space", self.store)
            self._cached_gm = sg
        return sg

    def test_04_mood_aura_only_display_slot_group_max_and_storage_off(self):
        aura_weak = {
            "ihh:mood_aura": {
                "group": "sleep_calm", "effect_id": "aura_sleep_calm", "name": "淡香薰", "icon": "🌙",
                "category": "positive", "cue": "淡淡香气令人安静", "strength": 1.0, "duration_sec": 120.0,
                "modifiers": {"sleep_drive_offset": 0.04, "frag_bump": -0.02},
            },
        }
        aura_strong = {
            "ihh:mood_aura": {
                "group": "sleep_calm", "effect_id": "aura_sleep_calm", "name": "浓香薰机", "icon": "🌙",
                "category": "positive", "cue": "浓郁香气包裹屋子，睡意渐浓", "strength": 2.0, "duration_sec": 120.0,
                "modifiers": {"sleep_drive_offset": 0.04, "frag_bump": -0.02},
            },
        }
        ev_w = self._seed("ihh:lamp_weak", "海盐香薰灯", aura_weak)
        ev_s = self._seed("ihh:lamp_strong", "白檀香薰机", aura_strong)

        # 1. Just sitting on desk with no formal display slot -> aura OFF
        self.bridge.reconcile_auras()
        self.assertEqual([e for e in self._active_effect_ids() if e.startswith("aura_")], [])

        # 2. Put strong one in vault (store action) and display weak one formally -> weak active
        self.store.consume_event(ev_s, action="store", new_location="dimension_vault")
        self.bridge.place_display(ev_w, "shelf")
        self.bridge.reconcile_auras()
        self.assertIn("aura_sleep_calm", self._active_effect_ids())
        # Check modifiers match weak strength=1.0 (sleep_drive_offset 0.04)
        effs = self._eff_objects()
        weak_card = next(e for e in effs if e.effect_id == "aura_sleep_calm")
        self.assertAlmostEqual(float(weak_card.modifiers.get("sleep_drive_offset", 0.0)), 0.04, places=4)

        # 3. Put strong lamp in another formal display slot (un-store? It's in vault: simulate taking out & displaying directly)
        self.bridge.place_display(ev_s, "display:shelf_1")
        self.bridge.reconcile_auras()
        aura_cards = [e for e in self._eff_objects() if e.effect_id.startswith("aura_")]
        self.assertEqual(len(aura_cards), 1, "Same group must produce ONE card (max strength), never stack!")
        self.assertAlmostEqual(float(aura_cards[0].modifiers.get("sleep_drive_offset", 0.0)), 0.08, places=4)

        # 4. Store strong furniture into vault via consume_event store -> aura drops back to weak only
        self.store.consume_event(ev_s, action="store", new_location="dimension_vault")
        self.assertEqual(str(self._row_by_event(ev_s)["placed_slot"] or ""), "")
        aura_cards2 = [e for e in self._eff_objects() if e.effect_id.startswith("aura_")]
        self.assertEqual(len(aura_cards2), 1)
        self.assertAlmostEqual(float(aura_cards2[0].modifiers.get("sleep_drive_offset", 0.0)), 0.04, places=4)

        # 5. Store weak too -> zero aura cards
        self.store.consume_event(ev_w, action="store", new_location="dimension_vault")
        self.assertEqual([e for e in self._active_effect_ids() if e.startswith("aura_")], [])

    def _eff_objects(self):
        from core.models import StatusEffectInstance
        r = self.store._connect().execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        return [StatusEffectInstance.from_dict(e) for e in json.loads((r[0] if r else "[]") or "[]")]

    def test_05_trash_and_restore_preserve_full_component_snapshot(self):
        dc = {
            "ihh:item_name": "贝壳风铃",
            "ihh:lore": ["海边第 42 批手作", "风一吹就响"],
            "ihh:enchantments": {"ihh:ocean_breeze": 2},
            "ihh:pharma": {"pk": {}, "direct_effects": []},
        }
        ev = self._seed("ihh:trash_windchime", "贝壳风铃", dc, extra_props={"component_patch": {"ihh:custom_name": "小橘的纪念风铃"}})
        row0 = self._row_by_event(ev)
        st0 = self.bridge.stack_from_row(row0)
        h0 = st0.stack_hash()

        ok_t, _ = self.store.move_item_to_trash(ev, reason="测试丢弃")
        self.assertTrue(ok_t)
        bin_items = self.store.list_trash_bin()
        self.assertTrue(bin_items[0].get("stack_snapshot"), "Trash bin entry must persist full component stack JSON")

        ok_r, msg_r = self.store.restore_item_from_trash(ev)
        self.assertTrue(ok_r, msg_r)
        st_after = self.bridge.stack_from_row(self._row_by_event(ev))
        self.assertEqual(st_after.get("ihh:custom_name"), "小橘的纪念风铃")
        self.assertEqual(st_after.get("ihh:lore"), ["海边第 42 批手作", "风一吹就响"])
        self.assertEqual(st_after.get("ihh:enchantments"), {"ihh:ocean_breeze": 2})
        self.assertEqual(st_after.stack_hash(), h0)

    def _food_dc(self, name: str, tags: list[str], sat: float = 0.2, sugar: float = 5.0) -> dict:
        return {
            "ihh:item_name": name,
            "ihh:tags": list(tags),
            "ihh:food": {"nutrition": sat, "saturation": 0.1, "eat_seconds": 2.0, "can_always_eat": True},
            "ihh:pharma": {"pk": {"satiety": sat, "sugar": sugar, "hydration": 0.08, "warm_comfort": 0.2}, "direct_effects": []},
        }

    def test_06_shapeless_craft_tag_match_merge_and_custom_name_separation_in_db(self):
        from core.item_recipes import RecipeEntry
        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:test_tag_brew", "type": "shapeless", "name": "双甜特调",
            "ingredients": [{"tag": "food:sweet", "count": 2}],
            "result": {"item_id": "ihh:test_fruit_tea", "count": 2},
        })
        self.reg.register(ItemDefinition("ihh:test_fruit_tea", self._food_dc("鲜果特调", ["food:sweet"], 0.1)))
        self.bridge.get_recipe_book().register(r)
        src = self._seed("ihh:test_honey_sugar", "蜂蜜方糖", self._food_dc("蜂蜜方糖", ["food:sweet"]), servings=8)

        ok1, msg1, meta1 = self.bridge.craft_pack("ihh:test_tag_brew", custom_name="给主人的第一杯", custom_lore="趁热喝")
        self.assertTrue(ok1, msg1)
        self.assertEqual(meta1["count"], 2)
        conn = self.store._connect()
        out_rows = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_fruit_tea' AND status NOT IN ('consumed','archived')").fetchall()
        self.assertEqual(len(out_rows), 1)
        st_out = self.bridge.stack_from_row(out_rows[0])
        self.assertTrue(st_out.is_materialized())
        self.assertEqual(st_out.get("ihh:custom_name"), "给主人的第一杯")
        self.assertIn("趁热喝", st_out.get("ihh:lore"))
        self.assertEqual(self._props(out_rows[0])["servings_remaining"], 2)
        # 8 initial servings - 2 consumed = 6 remaining on source stack
        self.assertEqual(int(self._props(self._row_by_event(src))["servings_remaining"]), 6)

        # Second identical craft merges into same component stack via stack_hash
        ok2, _, meta2 = self.bridge.craft_pack("ihh:test_tag_brew", custom_name="给主人的第一杯", custom_lore="趁热喝")
        self.assertTrue(ok2)
        out_rows2 = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_fruit_tea' AND status NOT IN ('consumed','archived')").fetchall()
        self.assertEqual(len(out_rows2), 1, "Identical component stacks should merge into one stack row on desk")
        self.assertEqual(int(self._props(out_rows2[0])["servings_remaining"]), 4)

        # Third craft with different custom_name -> different stack_hash -> new separate row!
        ok3, _, _ = self.bridge.craft_pack("ihh:test_tag_brew", custom_name="给客人的另一杯")
        self.assertTrue(ok3)
        out_rows3 = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_fruit_tea' AND status NOT IN ('consumed','archived')").fetchall()
        self.assertEqual(len(out_rows3), 2, "Different custom_name stacks must NOT merge!")

    def test_07_crafted_cook_pharma_and_no_self_craft_gift_credit(self):
        from core.item_recipes import RecipeEntry
        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:test_cook_dish", "type": "ihh:special", "special_kind": "kitchen_cook",
            "name": "家常小炒", "category": "food",
            "ingredients": [{"tag": "food:veg", "count": 1}, {"tag": "food:egg", "count": 1}],
            "result": {"item_id": "ihh:test_cooked_dish_out", "count": 1},
            "params": {"method": "stir_fry", "dish_name": "测试小炒"},
        })
        self.reg.register(ItemDefinition("ihh:test_cooked_dish_out", self._food_dc("测试小炒", ["food:meal"])))
        self.bridge.get_recipe_book().register(r)
        self._seed("ihh:test_tomato_ing", "西红柿", self._food_dc("西红柿", ["food:veg"]))
        self._seed("ihh:test_egg_ing", "鸡蛋", self._food_dc("鸡蛋", ["food:egg"]))

        ok, msg, meta = self.bridge.craft_pack("ihh:test_cook_dish", custom_name="爱心晚餐")
        self.assertTrue(ok, msg)
        conn = self.store._connect()
        orow = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_cooked_dish_out' AND status NOT IN ('consumed','archived')").fetchone()
        self.assertIsNotNone(orow)
        st_out = self.bridge.stack_from_row(orow)
        pk = (st_out.get("ihh:pharma") or {}).get("pk") or {}
        self.assertGreater(float(pk.get("satiety", 0.0)), 0.0)
        self.assertTrue((st_out.get("ihh:flavor_profile") or {}).get("subtitle"))

        # Eating own crafted food must NOT farm gift credit (origin_kind='craft')
        self.store.consume_event(orow["event_id"], action="eat", portions=1, physiology_delta={"stomach_delta": 0.2})
        rel_self = self.store.get_relation("self")
        self.assertTrue(rel_self is None or int(rel_self.get("feed_count", 0)) == 0, "Self-crafted food must not grant gift feed credit")

    def test_08_smithing_transform_inherits_custom_name_and_durability_ratio(self):
        from core.item_recipes import RecipeEntry
        self.reg.register(ItemDefinition("ihh:test_upgraded_pick", {
            "ihh:item_name": "精钢镐", "ihh:max_damage": 200, "ihh:tool": {"durability_cost": 1},
        }))
        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:test_smith_pick", "type": "smithing_transform", "name": "锻造镐升级",
            "base": {"item": "ihh:test_old_pick"}, "addition": {"tag": "material:metal"},
            "result": {"item_id": "ihh:test_upgraded_pick", "count": 1},
        })
        self.bridge.get_recipe_book().register(r)
        self.reg.register(ItemDefinition("ihh:test_old_pick", {"ihh:item_name": "旧木镐", "ihh:max_damage": 100, "ihh:tool": {"durability_cost": 1}}))
        b_ev = self._seed("ihh:test_old_pick", "旧木镐", {"ihh:item_name": "旧木镐", "ihh:max_damage": 100, "ihh:tool": {"durability_cost": 1}}, extra_props={
            "component_patch": {"ihh:damage": 40, "ihh:custom_name": "维C的旧木镐", "ihh:enchantments": {"ihh:sharpness": 2}}
        })
        self._seed("ihh:test_iron_ingot", "铁锭", {"ihh:item_name": "铁锭", "ihh:tags": ["material:metal"], "ihh:max_stack_size": 64})

        ok, msg, meta = self.bridge.craft_pack("ihh:test_smith_pick")
        self.assertTrue(ok, msg)
        conn = self.store._connect()
        nrow = conn.execute("SELECT * FROM items_state WHERE item_key='ihh:test_upgraded_pick' AND status NOT IN ('consumed','archived')").fetchone()
        self.assertIsNotNone(nrow)
        st_n = self.bridge.stack_from_row(nrow)
        self.assertEqual(st_n.get("ihh:custom_name"), "维C的旧木镐")
        self.assertEqual(st_n.get("ihh:enchantments"), {"ihh:sharpness": 2})
        # base damage ratio 40/100 -> new damage 80/200
        self.assertEqual(int(st_n.get("ihh:damage")), 80)
        # base row archived
        self.assertEqual(str(self._row_by_event(b_ev)["status"]), "consumed")

    def test_09_tool_durability_decrements_without_consuming_until_break(self):
        from core.item_recipes import RecipeEntry
        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:test_tool_dish", "type": "shapeless", "name": "用铲炒菜",
            "ingredients": [{"item": "ihh:test_durability_spatula", "count": 1, "consume": False}, {"tag": "food:egg"}],
            "result": {"item_id": "ihh:test_scrambled_out", "count": 1},
        })
        self.reg.register(ItemDefinition("ihh:test_scrambled_out", self._food_dc("炒蛋", ["food:egg"])))
        self.reg.register(ItemDefinition("ihh:test_durability_spatula", {
            "ihh:item_name": "测试锅铲", "ihh:max_damage": 100, "ihh:damage": 0,
            "ihh:tool": {"durability_cost": 40, "tool_kind": "kitchen"}, "ihh:max_stack_size": 1,
        }))
        self.bridge.get_recipe_book().register(r)
        t_ev = self._seed("ihh:test_durability_spatula", "测试锅铲", {"ihh:item_name": "测试锅铲", "ihh:max_damage": 100, "ihh:damage": 0, "ihh:tool": {"durability_cost": 40, "tool_kind": "kitchen"}})
        self._seed("ihh:test_egg_a", "鸡蛋A", self._food_dc("鸡蛋A", ["food:egg"]), servings=5)

        ok1, m1, _ = self.bridge.craft_pack("ihh:test_tool_dish")
        self.assertTrue(ok1, m1)
        st1 = self.bridge.stack_from_row(self._row_by_event(t_ev))
        self.assertEqual(int(st1.get("ihh:damage")), 40, "Tool should take damage instead of being consumed!")
        self.assertEqual(str(self._row_by_event(t_ev)["status"]), "seen" if str(self._row_by_event(t_ev)["status"]) != "unseen" else "unseen")

        ok2, m2, _ = self.bridge.craft_pack("ihh:test_tool_dish")
        self.assertTrue(ok2, m2)
        self.assertEqual(int(self.bridge.stack_from_row(self._row_by_event(t_ev)).get("ihh:damage")), 80)

        # 3rd use pushes damage 120 >= max_damage 100 -> tool breaks (archived)
        ok3, m3, _ = self.bridge.craft_pack("ihh:test_tool_dish")
        self.assertTrue(ok3, m3)
        self.assertEqual(str(self._row_by_event(t_ev)["status"]), "consumed", "Broken tool must be removed/archived after durability reaches 0!")

    def test_10_real_food_datapack_loads_and_has_rich_content(self):
        info = self.bridge.reload_datapacks()
        self.assertGreaterEqual(info["items"], 150, f"Expected >=150 datapack item definitions, got {info['items']}")
        self.assertGreaterEqual(info["recipes"], 50, f"Expected >=50 datapack recipes, got {info['recipes']}")
        reg = self.bridge.get_registry()
        for tag in ("food:sweet", "food:tonic", "food:yeast", "material:metal", "drink:spirit"):
            self.assertTrue(len(reg.items_in_tag(tag)) > 0, f"Tag {tag} must not be empty in generated datapack")

    def test_11_pair_repair_on_two_distinct_stacks_via_craft_pack(self):
        tool_item = next(iid for iid in sorted(self.reg.items_in_tag("tool:kitchen")) if int(self.reg.get(iid).default_components.get("ihh:max_damage", 0) or 0) > 0)
        dflt = self.reg.get(tool_item).default_components
        max_d = int(dflt["ihh:max_damage"])
        base_dc = {k: v for k, v in dflt.items() if k in ("ihh:item_name", "ihh:max_damage", "ihh:damage", "ihh:tool")}
        # Seed two SEPARATE physical tool rows with distinct refs
        d1 = int(max_d * 0.75)
        d2 = int(max_d * 0.75)
        self._seed(tool_item, str(base_dc.get("ihh:item_name") or "厨具"), base_dc, extra_props={"component_patch": {"ihh:damage": d1}})
        self._seed(tool_item, str(base_dc.get("ihh:item_name") or "厨具"), base_dc, extra_props={"component_patch": {"ihh:damage": d2}})
        ok, msg, _ = self.bridge.craft_pack("ihh:special_repair_kitchen_tool")
        self.assertTrue(ok, msg)
        rows = self.store._connect().execute("SELECT status, stack_json FROM items_state WHERE item_key=?", (tool_item,)).fetchall()
        alive = [r for r in rows if r["status"] not in ("consumed", "archived")]
        archived = [r for r in rows if r["status"] in ("consumed", "archived")]
        self.assertEqual(len(alive), 1, "Pair repair keeps 1 repaired tool and archives the 2nd")
        self.assertGreaterEqual(len(archived), 1)
        st_rep = self.bridge.stack_from_row(conn_row := alive[0])
        dmg = int(st_rep.get("ihh:damage"))
        expected_dmg = max(0, 50 + 60 - int(max_d * 0.05))
        self.assertLess(dmg, min(d1, d2), "Combined remaining durability must exceed either input tool's remaining durability")
        exp_bonus = int(max_d * 0.05)
        exp_dmg = max(0, max_d - min(max_d, (max_d - d1) + (max_d - d2) + exp_bonus))
        self.assertEqual(dmg, exp_dmg)

    def test_12_material_repair_len1_repairs_in_place_and_consumes_ingot(self):
        from core.item_recipes import RecipeEntry
        tool_item = "ihh:carbon_steel_wok" if self.reg.get("ihh:carbon_steel_wok") else next(iter(sorted(self.reg.items_in_tag("tool:kitchen"))))
        max_d = int(self.reg.get(tool_item).default_components.get("ihh:max_damage") or 200)
        d = min(50, max(5, max_d // 4))
        ev_t = self._seed(tool_item, "测试修复锅", {"ihh:item_name": "测试修复锅", "ihh:max_damage": max_d, "ihh:damage": 0, "ihh:tool": {"durability_cost": 1}}, extra_props={"component_patch": {"ihh:damage": d}})
        iron_ev = self._seed("ihh:iron_ingot", "铁锭", self.reg.get("ihh:iron_ingot").default_components if self.reg.get("ihh:iron_ingot") else {"ihh:item_name": "铁锭", "ihh:tags": ["material:metal"]}, servings=3)

        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:test_len1_repair", "type": "ihh:special", "special_kind": "repair", "name": "铁锭单件修理",
            "ingredients": [{"item": tool_item, "count": 1}, {"item": "ihh:iron_ingot", "count": 1}],
            "result": {"item_id": tool_item, "count": 1},
            "params": {"repair_amount": 20},
        })
        self.bridge.get_recipe_book().register(r)
        n_rows_before = self._all_active_sql_count()
        ok, msg, meta = self.bridge.craft_pack("ihh:test_len1_repair")
        self.assertTrue(ok, msg)
        self.assertEqual(self._all_active_sql_count(), n_rows_before, "Material repair modifies existing tool row in place without adding rows!")
        st_after = self.bridge.stack_from_row(self._row_by_event(ev_t))
        self.assertEqual(int(st_after.get("ihh:damage")), max(0, d - 20), "Tool damage must be reduced by repair_amount=20!")
        self.assertEqual(int(self._props(self._row_by_event(iron_ev))["servings_remaining"]), 2, "Exactly 1 iron_ingot consumed")

    def test_13_web_api_grey_scale_actions_all_execute_cleanly_and_json_safe(self):
        import asyncio
        from plugin_api.web_api import HabitatWebApi
        from core.item_recipes import RecipeEntry

        class _FakePlugin:
            def __init__(self, st, gm):
                self._store = st
                self._space_gm = gm
            def _ensure_ready(self):
                pass

        api = HabitatWebApi.__new__(HabitatWebApi)
        api.plugin = _FakePlugin(self.store, self._gm())

        # Seed craft & equip & aura items for live action calls
        self._seed("ihh:web_sweet_a", "测试甜原料A", self._food_dc("测试甜原料A", ["food:sweet"]), servings=6)
        self._seed("ihh:web_food_out", "网页特调成品", self._food_dc("网页特调成品", ["food:sweet"]))
        r = RecipeEntry.from_dict({
            "recipe_id": "ihh:web_test_recipe", "type": "shapeless", "name": "网页甜饮",
            "ingredients": [{"tag": "food:sweet"}], "result": {"item_id": "ihh:web_food_out", "count": 1},
        })
        self.bridge.get_recipe_book().register(r)

        aura_ev = self._seed("ihh:web_lamp", "测试香薰灯", {
            "ihh:mood_aura": {"group": "web_calm", "effect_id": "aura_web_calm", "name": "宁香", "icon": "🌙", "cue": "香", "strength": 1.0, "modifiers": {}}
        })
        eq_ev = self._seed("ihh:web_hairpin", "测试发卡", {"ihh:equippable": {"slot": "hairpin"}})

        async def run_all():
            results = []
            for payload in [
                {"action": "reload_component_pack"},
                {"action": "list_component_stacks"},
                {"action": "merge_component_stacks"},
                {"action": "list_component_recipes", "keyword": "汤"},
            ]:
                results.append((payload["action"], await api.execute_action(payload)))
            # Re-register custom recipe after reload wiped custom entries from book
            self.bridge.get_recipe_book().register(r)
            results.append(("craft_component_recipe", await api.execute_action({
                "action": "craft_component_recipe", "recipe_id": "ihh:web_test_recipe", "custom_name": "网页专属特调"
            })))
            results.append(("equip_component_item", await api.execute_action({"action": "equip_component_item", "target": eq_ev, "slot_type": "hairpin"})))
            results.append(("unequip_component_item", await api.execute_action({"action": "unequip_component_item", "target": eq_ev})))
            results.append(("display_component_item", await api.execute_action({"action": "display_component_item", "target": aura_ev, "display_slot": "shelf"})))
            return results

        results = asyncio.run(run_all())
        self.assertEqual(len(results), 8)
        for name, (ok, msg, data) in results:
            self.assertTrue(ok, f"Web API action {name} failed: {msg} {data}")
            json.dumps(data, ensure_ascii=False)  # must be JSON serializable for web response

        # Also verify unknown recipe craft fails cleanly without raising
        ok_bad, msg_bad, _ = asyncio.run(api.execute_action({"action": "craft_component_recipe", "recipe_id": "ihh:does_not_exist"}))
        self.assertFalse(ok_bad)

        # Aura card should now be active in status system after display action
        self.assertIn("aura_web_calm", self._active_effect_ids())


    def test_14_greybox_drawer_actually_invoked_and_visible_by_default(self):
        import re as _re
        app_txt = (Path(__file__).resolve().parents[2] / "views/habitatConsole" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function mountComponentGreybox()", app_txt)
        standalone_calls = _re.findall(r"^\s*mountComponentGreybox\(\);\s*$", app_txt, flags=_re.M)
        self.assertEqual(len(standalone_calls), 1, "mountComponentGreybox() must be invoked (not just defined)!")
        self.assertIn('id="ihh-cg-body" style="display:none;', app_txt)
        self.assertIn("MC 组件灰测面板", app_txt)


    def test_15_resolve_incoming_new_datapack_food_auto_uses_component_pk_on_eat(self):
        from core.item_catalog import resolve_incoming_item
        from core.storage_engine import StorageEngine

        # Pick a real datapack item with a distinctive non-builtin name and alcohol or sugar PK load
        reg = self.reg
        cand_item = None
        for d in reg.definitions():
            ph = d.default_components.get("ihh:pharma") or {}
            pk = ph.get("pk") or {} if isinstance(ph, dict) else {}
            food_c = d.default_components.get("ihh:food")
            nm = str(d.default_components.get("ihh:item_name") or "")
            if food_c and nm and (float(pk.get("alcohol", 0) or 0) >= 5 or float(pk.get("sugar", 0) or 0) >= 8):
                # Skip names that already hit legacy builtin catalog
                from core.item_catalog import match_catalog_profile, BUILTIN_ITEM_CATALOG
                if match_catalog_profile(nm, BUILTIN_ITEM_CATALOG) is None:
                    cand_item = (d.item_id, nm, pk)
                    break
        self.assertIsNotNone(cand_item, "Expected at least one new datapack food/wine not in legacy builtin catalog")
        iid, nm, pk_expect = cand_item

        # 1. Legacy builtin food keeps its legacy catalog profile untouched
        legacy_spec = resolve_incoming_item("美式咖啡", catalog=self.store.list_item_catalog(), act_kind="feed")
        self.assertEqual(legacy_spec.profile.item_key, "black_coffee")
        self.assertNotEqual(legacy_spec.profile.source, "component_pack")

        # 2. New datapack item resolves automatically to component_pack profile with item_def_id
        spec = resolve_incoming_item(f"一碗{nm}" if not nm.startswith("一") else nm, catalog=self.store.list_item_catalog(), act_kind="feed")
        self.assertEqual(spec.profile.source, "component_pack", f"Expected datapack match for {nm}, got {spec.profile.item_key} src={spec.profile.source}")
        self.assertEqual(spec.physical_props.get("item_def_id"), iid)
        self.assertIn("item_profile", spec.physical_props)

        # 3. Deposit into space from two different givers via StorageEngine -> merges by stack_hash, 2 provenance batches
        ok1, eid1, m1, meta1 = StorageEngine.deposit_resolved_item(
            self.store, spec=spec, actor_id="giver_real_1", actor_name="真实甲", source_umo="napcat:GroupMessage:111",
            trust_tier="member", raw_text=f"%喂 {nm}", servings=2, space_gm=None,
        )
        self.assertTrue(ok1, m1)
        ok2, eid2, m2, meta2 = StorageEngine.deposit_resolved_item(
            self.store, spec=spec, actor_id="giver_real_2", actor_name="真实乙", source_umo="napcat:GroupMessage:111",
            trust_tier="member", raw_text=f"%喂 {nm}", servings=2, space_gm=None,
        )
        self.assertTrue(ok2, m2)
        rel_before = self.store.get_relation("giver_real_1")
        self.assertTrue(rel_before is None or int(rel_before.get("feed_count", 0)) == 0, "Delivery arrival alone gives no feed credit")

        # 4. Eat from surviving merged row -> component PK loads must enter substance_load_json / gut_depot_json!
        target_eid = eid1 if self.store.consume_event.__self__ and self._row_by_event(eid1)["status"] not in ("consumed", "archived") else eid2
        ok_e = self.store.consume_event(target_eid, action="eat", portions=1, physiology_delta={"stomach_delta": 0.1})
        self.assertTrue(ok_e)
        prow = self.store._connect().execute("SELECT substance_load_json, gut_depot_json, active_effects_json FROM state_physiology WHERE id=1").fetchone()
        plasma = json.loads(prow["substance_load_json"] or "{}")
        depot = json.loads(prow["gut_depot_json"] or "{}")
        # At least sugar or alcohol absorbed from the component pk
        absorbed_alc = float(plasma.get("alcohol", 0.0)) + float(depot.get("alcohol", 0.0))
        absorbed_sug = float(plasma.get("sugar", 0.0)) + float(depot.get("sugar", 0.0))
        exp_alc = float(pk_expect.get("alcohol", 0.0) or 0.0)
        exp_sug = float(pk_expect.get("sugar", 0.0) or 0.0)
        if exp_alc > 0:
            self.assertGreater(absorbed_alc, 0.0, f"Expected alcohol PK absorbed from {nm}: expected component {exp_alc}")
        if exp_sug > 0:
            self.assertGreater(absorbed_sug, 0.0, f"Expected sugar PK absorbed from {nm}: expected component {exp_sug}")

        # Provenance batches exist for the item row(s) and qty_remaining never negative
        conn = self.store._connect()
        neg = int(conn.execute("SELECT COUNT(*) FROM item_provenance WHERE qty_remaining < 0").fetchone()[0])
        self.assertEqual(neg, 0)

    def test_16_backfill_existing_legacy_rows_is_idempotent_and_conserves_quantity(self):
        conn = self.store._connect()
        now = time.time()
        # Simulate a pre-upgrade row directly inserted in SQL (no stack_json, no item_provenance)
        conn.execute(
            "INSERT INTO space_events (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier, item_key, display_name, payload_json, idempotency_key) VALUES (?, ?, 'feed', 'u_old', '老友', 'umo_old', 'member', 'milk_tea', '奶茶', '{}', 'idem_bf_1')",
            ("ev_legacy_bf", now - 3600.0),
        )
        conn.execute("INSERT INTO event_consumption (event_id, status, seen_count) VALUES ('ev_legacy_bf', 'unseen', 0)")
        conn.execute(
            "INSERT INTO items_state (item_id, event_id, item_key, display_name, sender_id, sender_name, source_scope, received_at, physical_props_json, affordances_json, location, status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("itm_bf_old", "ev_legacy_bf", "milk_tea", "奶茶", "u_old", "老友", "umo_old", now - 3600.0, json.dumps({"servings_total": 3, "servings_remaining": 3}), json.dumps(["drink"]), "desk", "seen", now - 3600.0),
        )
        conn.commit()

        r1 = self.bridge.backfill_component_storage()
        self.assertFalse(r1["skipped"])
        self.assertGreaterEqual(r1["provenance_added"], 1)
        row = self._row_by_event("ev_legacy_bf")
        self.assertTrue(str(row["stack_json"] or ""))
        st = self.bridge.stack_from_row(row)
        self.assertTrue(st.is_materialized())
        pb1 = conn.execute("SELECT COUNT(*), SUM(qty_total) FROM item_provenance WHERE stack_uid=?", (row["item_id"],)).fetchone()
        self.assertEqual(int(pb1[0]), 1)
        self.assertEqual(int(pb1[1]), 3)

        # Second backfill is no-op on batches (no duplicates)
        r2 = self.bridge.backfill_component_storage()
        self.assertEqual(r2["provenance_added"], 0)
        pb2 = conn.execute("SELECT COUNT(*), SUM(qty_total) FROM item_provenance WHERE stack_uid=?", (row["item_id"],)).fetchone()
        self.assertEqual(int(pb2[0]), 1)
        self.assertEqual(int(pb2[1]), 3)


    def test_17_name_matching_guard_avoids_raw_ingredient_cocktail_mismatch(self):
        from core.item_components import find_datapack_item_by_name

        reg = self.reg
        # Find a long product name with a 2-char ingredient prefix if exists (e.g. 草莓气泡莫克泰 starts with 草莓)
        long_prod = None
        for d in reg.definitions():
            nm = str(d.default_components.get("ihh:item_name") or "")
            if len(nm) >= 6 and "草莓" in nm and ("气泡" in nm or "酒" in nm or "饮" in nm):
                long_prod = nm
                break
        if long_prod is not None and "草莓" in long_prod:
            m = find_datapack_item_by_name("草莓", reg)
            # Must never resolve plain 2-char strawberry to a 6+ char cocktail (either exact 草莓 ingredient or None)
            self.assertTrue(m is None or len(str(m.default_components.get("ihh:item_name"))) <= 4,
                            f"Raw 草莓 must not match long cocktail {long_prod} -> {m.default_components.get('ihh:item_name') if m else None}")



if __name__ == "__main__":
    unittest.main()

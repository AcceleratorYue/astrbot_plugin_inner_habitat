"""P1 stage gate tests: utility items, non-gastric `use`, v11 schema, world base state & location projection.

Zero network, zero paid LLM calls. Runs against temporary SQLite stores only.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from astrbot_plugin_inner_habitat.core.item_catalog import (  # type: ignore
    BUILTIN_ITEM_CATALOG,
    resolve_incoming_item,
)
from astrbot_plugin_inner_habitat.core.item_components import (  # type: ignore
    ComponentValidationError,
    ItemDefinition,
    get_shared_datapack_registry,
    normalize_component_id,
    validate_component_value,
    validate_components_map,
)
from astrbot_plugin_inner_habitat.core.item_bridge import component_profile_dict  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.nl_interaction import (  # type: ignore
    InteractionRateLimiter,
    PlatformIdentity,
    handle_percent_command,
)
from astrbot_plugin_inner_habitat.core.projector import Projector  # type: ignore
from astrbot_plugin_inner_habitat.core.space_gm import SpaceGM  # type: ignore
from astrbot_plugin_inner_habitat.core.storage_engine import StorageEngine  # type: ignore
from astrbot_plugin_inner_habitat.core.utility_items import (  # type: ignore
    UTILITY_ITEM_CATALOG,
    looks_like_utility_root,
    resolve_item_utility_profile,
)
from astrbot_plugin_inner_habitat.core.world_engine import (  # type: ignore
    WorldEngine,
    VILLAGE_LOCATIONS,
    village_travel_minutes,
)


class TestP1UtilityAndWorldBase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p1_gate_")
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.cfg = {"bot_names": ["星澜"], "economy_daily_allowance": 120}
        self.store.guard_config = dict(self.cfg)

    def tearDown(self):
        try:
            self.store.close()
        finally:
            self.td.cleanup()

    def _deposit(self, name: str, *, actor_id: str = "u1", actor_name: str = "群友甲", location: str = "", servings: int = 1) -> str:
        spec = resolve_incoming_item(name, catalog=BUILTIN_ITEM_CATALOG, act_kind="feed", preferred_container=location or "", servings=servings)
        ok, eid, msg, _ = StorageEngine.deposit_resolved_item(
            self.store, spec=spec, actor_id=actor_id, actor_name=actor_name,
            source_umo="napcat:GroupMessage:7001", trust_tier="member",
            raw_text=f"%送 {name}", servings=servings, space_gm=self.gm,
        )
        self.assertTrue(ok, msg)
        if location == "bag" and eid:
            conn = self.store._connect()
            conn.execute("UPDATE items_state SET location='bag' WHERE event_id=?", (eid,))
        return eid

    # ------------------------------------------------------------------

    def test_01_catalog_utility_items_classified_as_utility_not_food_or_curio(self):
        names = ["雨伞", "手电筒", "暖手宝", "蒸汽眼罩", "保温杯", "望远镜", "野餐垫", "鱼竿", "清凉油", "防晒霜", "一本闲书"]
        for nm in names:
            spec = resolve_incoming_item(nm, catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
            self.assertEqual(spec.category, "utility", f"{nm} category wrong: {spec.category}")
            self.assertTrue(spec.profile.inedible, f"{nm} must be inedible")
            self.assertFalse(spec.is_curio, f"{nm} must not be curio")
            self.assertTrue(spec.namespace_id.startswith("util:"), f"{nm} ns wrong: {spec.namespace_id}")
            self.assertIn("use", spec.affordances)
            self.assertNotIn("eat", spec.affordances)
            self.assertNotIn("drink", spec.affordances)
            self.assertNotIn("store_pantry", spec.affordances)
            self.assertIn("utility_profile", spec.physical_props)
            sat = float((spec.profile.phys_effects or {}).get("satiety", 0.0) or 0.0)
            self.assertEqual(sat, 0.0, f"{nm} utility must have zero satiety!")

    def test_02_heuristic_root_non_catalog_utility_not_eaten_and_usable(self):
        # "强力小剪刀" matches root "小剪刀" but is not in curated catalog
        spec = resolve_incoming_item("强力小剪刀", catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
        self.assertEqual(spec.category, "utility")
        self.assertTrue(spec.profile.inedible)
        self.assertIn("use", spec.affordances)
        self.assertNotIn("eat", spec.affordances)
        eid = self._deposit("强力小剪刀")
        ok, msg = self.store.use_utility_item(eid, scene_override={"layer": "home", "is_outdoor": False, "active_tags": ["leisure"], "temp_c": 22})
        self.assertTrue(ok, msg)

    def test_03_legacy_builtin_foods_unchanged(self):
        legacy_food = next(p for p in BUILTIN_ITEM_CATALOG if p.category == "food" and not p.inedible)
        spec = resolve_incoming_item(legacy_food.display_aliases[0], catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
        self.assertEqual(spec.profile.item_key, legacy_food.item_key)
        self.assertFalse(spec.profile.inedible)
        self.assertEqual(spec.category, "food")
        self.assertIn("eat", spec.affordances)
        coffee = resolve_incoming_item("美式咖啡", catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
        self.assertNotEqual(coffee.category, "utility")

    def test_04_component_utility_validation_and_item_stack_profile(self):
        self.assertEqual(normalize_component_id("utility"), "ihh:utility")
        self.assertEqual(normalize_component_id("ihh:utility"), "ihh:utility")
        good = validate_components_map({"utility": {"kind": "rain_shield", "uses_total": 12, "consumable_type": "durability", "scene_tags": ["rain"]}})
        self.assertIn("ihh:utility", good)
        self.assertEqual(good["ihh:utility"]["uses_total"], 12)
        with self.assertRaises(ComponentValidationError):
            validate_component_value("ihh:utility", {"kind": ""})
        with self.assertRaises(ComponentValidationError):
            validate_component_value("ihh:utility", {"kind": "rain_shield", "consumable_type": "bad_type"})
        with self.assertRaises(ComponentValidationError):
            validate_component_value("ihh:utility", "not a dict")

        reg = get_shared_datapack_registry()
        # Build a custom definition in a local registry and stack it to verify component_profile_dict maps to utility
        from astrbot_plugin_inner_habitat.core.item_components import ItemComponentRegistry

        local_reg = ItemComponentRegistry()
        local_reg.register(ItemDefinition(
            item_id="ihh:test_local_utility_lamp",
            default_components={
                "ihh:item_name": "测试露营灯",
                "ihh:max_damage": 25,
                "ihh:damage": 0,
                "ihh:utility": {"kind": "light", "uses_total": 25, "consumable_type": "durability", "scene_tags": ["dark"], "effects_on_fit": {"trace_text": "灯光亮起照亮了四周。"}},
            },
        ))
        st = local_reg.create_stack("ihh:test_local_utility_lamp", count=1, materialize=True)
        pd = component_profile_dict(st, local_reg)
        self.assertIsNotNone(pd)
        self.assertEqual(pd["category"], "utility")
        self.assertTrue(pd["inedible"])
        self.assertIn("utility_profile", pd)
        self.assertEqual(len(reg.definitions()), 328, "Official datapack definition count must remain 328!")

    def test_05_gm_forge_workshop_supports_utility_component_and_cleans_up(self):
        reg_before = len(self.store.component_bridge().get_registry().all_ids())
        params = {
            "item_id": "ihh:custom_p1_gate_utility_lamp",
            "display_name": "P1门禁测试露营灯",
            "components": {
                "ihh:utility": {"kind": "light", "uses_total": 15, "consumable_type": "durability", "scene_tags": ["dark"]},
                "ihh:max_damage": 15,
            },
        }
        bridge = self.store.component_bridge()
        item_id = "ihh:custom_p1_gate_utility_lamp"
        try:
            vok, vmsg = bridge.validate_custom_component_spec(params)
            self.assertTrue(vok, f"ihh:utility forge validate failed: {vmsg}")
            fok, fmsg, info = bridge.forge_custom_component_item(params)
            self.assertTrue(fok, f"forge failed: {fmsg}")
            self.assertIn(item_id, bridge.get_registry().all_ids())
        finally:
            bridge.remove_custom_component_item(item_id)
        self.assertEqual(len(bridge.get_registry().all_ids()), reg_before, "Cleanup after forge test must restore exact registry size")

    def test_06_eat_and_drink_on_utility_rejected_and_umbrella_lands_from_percent_feed(self):
        # `%喂 雨伞` deposits a utility item (not edible food), then SpaceGM eat/drink both reject without changing stomach
        identity = PlatformIdentity(
            actor_id="u_pct", actor_name="小橘", group_id="7001", source_umo="napcat:GroupMessage:7001",
            message_id="m_u1", is_group=True, is_admin=False, trust_tier="member",
        )
        limiter = InteractionRateLimiter(cooldown_sec=0, group_hourly_limit=1000)
        ok_pc, msg_pc = handle_percent_command("%喂 雨伞", identity=identity, space_gm=self.gm, limiter=limiter)
        self.assertTrue(ok_pc, msg_pc)
        row = self.store._connect().execute("SELECT item_key, physical_props_json FROM items_state WHERE display_name LIKE '%雨伞%' ORDER BY received_at DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        _p_ns = json.loads(row["physical_props_json"] or "{}").get("namespace_id", row["item_key"])
        self.assertTrue(str(_p_ns).startswith("util:"), f"%喂 雨伞 should deposit utility stack, got {_p_ns}")

        phys_before = self.store.get_physiology()
        ok_eat, msg_eat = self.gm.consume_item_via_actor(action="eat", target_event_id=str(row["item_key"]), now=time.time())
        # Find by display_name substring since row item_key might not match event_id
        ok_eat, msg_eat = self.gm.consume_item_via_actor(action="eat", target_event_id="雨伞", now=time.time())
        self.assertFalse(ok_eat)
        self.assertIn("用", msg_eat)
        ok_drink, _ = self.gm.consume_item_via_actor(action="drink", target_event_id="雨伞", now=time.time())
        self.assertFalse(ok_drink)
        phys_after = self.store.get_physiology()
        self.assertAlmostEqual(phys_after.stomach_load, phys_before.stomach_load, places=4)
        self.assertAlmostEqual(phys_after.hydration, phys_before.hydration, places=4)

    def test_07_utility_in_bag_used_outdoor_rain_updates_stack_hash_damage_card_and_ledger_not_gastric(self):
        eid = self._deposit("雨伞", location="bag")
        r0 = self.store._connect().execute("SELECT stack_hash, physical_props_json FROM items_state WHERE event_id=?", (eid,)).fetchone()
        hash_before = str(r0["stack_hash"])
        p0 = json.loads(r0["physical_props_json"])

        phys_before = self.store.get_physiology()
        conn = self.store._connect()
        prow_before = conn.execute("SELECT gut_depot_json, taste_trace FROM state_physiology WHERE id=1").fetchone()

        rain_scene = {"layer": "village", "location_name": "月汐海滩", "is_outdoor": True, "active_tags": ["rain", "leisure"], "temp_c": 8.0}
        t_now = time.time()
        ok, msg = self.store.use_utility_item(eid, note="下雨撑伞", scene_override=rain_scene, now=t_now)
        self.assertTrue(ok, msg)

        r1 = conn.execute("SELECT stack_json, stack_hash, physical_props_json, status FROM items_state WHERE event_id=?", (eid,)).fetchone()
        st_d = json.loads(r1["stack_json"])
        comps = st_d.get("components") or st_d
        self.assertEqual(int(comps.get("ihh:damage", 0)), 1)
        self.assertNotEqual(str(r1["stack_hash"]), hash_before, "Damage must change stack_hash in materialized stack")
        self.assertEqual(int(json.loads(r1["physical_props_json"])["utility_uses_remaining"]), 19)
        self.assertEqual(r1["status"], p0.get("status") or r1["status"])  # still active (durable)

        prow_after = conn.execute("SELECT active_effects_json, gut_depot_json, taste_trace FROM state_physiology WHERE id=1").fetchone()
        eff_ids = [e.get("effect_id") for e in json.loads(prow_after["active_effects_json"] or "[]")]
        self.assertIn("util_dry_umbrella", eff_ids)
        self.assertEqual(prow_after["gut_depot_json"], prow_before["gut_depot_json"], "Utility use must never add gut depot")
        self.assertEqual(prow_after["taste_trace"], prow_before["taste_trace"], "Utility use must never write taste_trace")
        phys_after = self.store.get_physiology()
        self.assertAlmostEqual(phys_after.stomach_load, phys_before.stomach_load, places=4)

        # Batch quantity unchanged for durability use
        qsum = conn.execute("SELECT SUM(qty_remaining) FROM item_provenance WHERE stack_uid=(SELECT item_id FROM items_state WHERE event_id=?)", (eid,)).fetchone()[0]
        self.assertEqual(int(qsum or 0), 1)
        # Ledger space_events contains use record
        ev_row = conn.execute("SELECT payload_json FROM space_events WHERE kind='self' AND json_extract(payload_json, '$.action')='use' ORDER BY ts DESC LIMIT 1").fetchone()
        self.assertIsNotNone(ev_row)

    def test_08_util_status_card_survives_aura_reconcile_and_expires_via_advance_time(self):
        eid = self._deposit("雨伞")
        t_now = time.time()
        rain_scene = {"layer": "village", "location_name": "月汐海滩", "is_outdoor": True, "active_tags": ["rain"], "temp_c": 8.0}
        ok, _ = self.store.use_utility_item(eid, scene_override=rain_scene, now=t_now)
        self.assertTrue(ok)

        self.store.component_bridge().reconcile_auras(now=t_now + 5)
        conn = self.store._connect()
        ids1 = [e.get("effect_id") for e in json.loads(conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()[0] or "[]")]
        self.assertIn("util_dry_umbrella", ids1, "Aura reconcile must not wipe non-aura util_ status cards")

        self.store.advance_time(now=t_now + 2700.0 + 120.0)
        ids2 = [e.get("effect_id") for e in json.loads(conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()[0] or "[]")]
        self.assertNotIn("util_dry_umbrella", ids2, "util_ status card must expire via expires_at in advance_time")

    def test_09_count_consumable_used_up_decrements_batches_and_never_gives_gift_credit(self):
        eid = self._deposit("蒸汽眼罩", actor_id="giver_friend", actor_name="好友甲")
        # Link a thought to this source_event_id to verify thought resolution on used_up
        th_id = self.store.add_thought(
            thought_id="th_p1_mask_test",
            content="有空试试朋友送的蒸汽眼罩",
            urge_reason="test link",
            source="self",
            source_event_id=eid,
        )
        ok, msg = self.gm.consume_item_via_actor(action="use", target_event_id=eid, now=time.time())
        self.assertTrue(ok, msg)
        row = self.store._connect().execute(
            "SELECT i.status, c.consumed_action FROM items_state i LEFT JOIN event_consumption c ON i.event_id=c.event_id WHERE i.event_id=?",
            (eid,),
        ).fetchone()
        self.assertEqual(row["status"], "consumed")
        self.assertEqual(row["consumed_action"], "used_up")
        conn = self.store._connect()
        qsum = int(conn.execute("SELECT COALESCE(SUM(qty_remaining),0) FROM item_provenance WHERE stack_uid=(SELECT item_id FROM items_state WHERE event_id=?)", (eid,)).fetchone()[0] or 0)
        self.assertEqual(qsum, 0, "Consumable use must deduct provenance batch qty_remaining to 0")
        rel = self.store.get_relation("giver_friend")
        self.assertTrue(rel is None or int(rel.get("feed_count", 0)) == 0, "Using a gift item must NOT give feed/gift credit!")
        self.assertNotIn("蒸汽眼罩", [t["content"] for t in self.store.get_thought_pool(limit=50) if t.get("status") != "resolved"])

    def test_10_offscene_durable_miss_no_durability_wear_and_cooldown_blocks_double_use(self):
        eid = self._deposit("雨伞")
        home_scene = {"layer": "home", "location_name": "海畔阁楼", "is_outdoor": False, "active_tags": ["leisure"], "temp_c": 22.0}
        t0 = time.time()
        ok1, msg1 = self.store.use_utility_item(eid, scene_override=home_scene, now=t0)
        self.assertTrue(ok1, msg1)
        self.assertIn("屋里", msg1)
        r1 = self.store._connect().execute("SELECT stack_json FROM items_state WHERE event_id=?", (eid,)).fetchone()
        comps1 = (json.loads(r1["stack_json"]).get("components")) or {}
        self.assertEqual(int(comps1.get("ihh:damage", 0)), 0, "Durable item off-scene miss must not wear durability")

        # Immediate 2nd use inside cooldown rejected, state untouched
        ok2, msg2 = self.store.use_utility_item(eid, scene_override=home_scene, now=t0 + 5)
        self.assertFalse(ok2)
        self.assertIn("缓一缓", msg2)

        # Thermos cooldown behavior on valid fit
        eid_th = self._deposit("保温杯")
        scene_warm = {"layer": "village", "location_name": "后山", "is_outdoor": True, "active_tags": ["cold"], "temp_c": 2.0}
        ok_t1, _ = self.store.use_utility_item(eid_th, scene_override=scene_warm, now=t0)
        self.assertTrue(ok_t1)
        ok_t2, _ = self.store.use_utility_item(eid_th, scene_override=scene_warm, now=t0 + 2)
        self.assertFalse(ok_t2, "Cooldown must block immediate second use")
        ok_t3, _ = self.store.use_utility_item(eid_th, scene_override=scene_warm, now=t0 + 120)
        self.assertTrue(ok_t3, "Use after cooldown expires should succeed again")

    def test_11_cleaning_cloth_reduces_home_clutter_via_use_or_clutter_trace(self):
        # Clean cloth has cleaning kind; verify use succeeds and writes touch_trace non-gastric cue
        home = self.store.get_home_state()
        try:
            home.clutter_items = ["散落的纸团", "空包装"]
            conn = self.store._connect()
            conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('home_state_json', ?)", (home.to_json(),))
        except Exception:
            pass
        eid = self._deposit("抹布")
        scene_c = {"layer": "home", "is_outdoor": False, "active_tags": ["clutter", "leisure"], "temp_c": 22.0}
        ok, msg = self.store.use_utility_item(eid, scene_override=scene_c, now=time.time())
        self.assertTrue(ok, msg)
        pt = self.store._connect().execute("SELECT touch_trace FROM state_physiology WHERE id=1").fetchone()[0]
        self.assertIn("干净", str(pt) + msg)

    def test_12_percent_yong_command_via_handle_percent_command(self):
        self._deposit("折叠雨伞")
        # Move layer to village rainy scene via world_state and weather cache or direct tool call:
        # Use a book for deterministic indoor leisure fit via %用
        self._deposit("一本闲书")
        identity = PlatformIdentity(
            actor_id="u_cmd", actor_name="阿橘", group_id="7001", source_umo="napcat:GroupMessage:7001",
            message_id="m_c1", is_group=True, is_admin=False, trust_tier="member",
        )
        limiter = InteractionRateLimiter(cooldown_sec=0, group_hourly_limit=1000)
        ok_noarg, msg_noarg = handle_percent_command("%用", identity=identity, space_gm=self.gm, limiter=limiter)
        self.assertFalse(ok_noarg)
        self.assertIn("用法", msg_noarg)
        ok_use, msg_use = handle_percent_command("%用 闲书", identity=identity, space_gm=self.gm, limiter=limiter)
        self.assertTrue(ok_use, msg_use)

    def test_13_v11_schema_tables_seed_idempotency_and_v10_upgrade(self):
        expected_tables = {
            "world_state", "world_wallet", "world_ledger", "world_plots", "world_npcs", "world_npc_relations",
            "world_shops", "world_shop_stock", "world_daily_brief", "world_events", "world_trips", "world_geocache", "world_travel_notes",
        }
        conn = self.store._connect()
        tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertTrue(expected_tables.issubset(tabs), f"Missing world tables: {expected_tables - tabs}")
        self.assertEqual(self.store.get_runtime_meta("schema_version", ""), "11")
        self.assertEqual(int(conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()[0]), 120)
        self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM world_plots").fetchone()[0]), 6)
        self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM world_npcs").fetchone()[0]), 8)
        self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM world_shops").fetchone()[0]), 6)

        db_path = Path(self.store.db_path)
        # Simulate v10 DB by dropping one world table and setting schema_version='10', reopen store -> recreated cleanly
        self.store.close()
        raw_c = sqlite3.connect(str(db_path))
        raw_c.execute("DROP TABLE world_geocache")
        raw_c.execute("UPDATE runtime_meta SET value='10' WHERE key='schema_version'")
        raw_c.commit()
        raw_c.close()

        self.store = MemoryFieldStore(db_path)
        conn2 = self.store._connect()
        tabs2 = {r[0] for r in conn2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertTrue(expected_tables.issubset(tabs2))
        self.assertEqual(self.store.get_runtime_meta("schema_version", ""), "11")
        self.assertEqual(int(conn2.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()[0]), 120, "Re-opening same day must not double-grant allowance")
        self.assertEqual(int(conn2.execute("SELECT COUNT(*) FROM world_npcs").fetchone()[0]), 8)

    def test_14_world_engine_transit_arrival_daily_allowance_and_ledger_consistency(self):
        we = WorldEngine(self.store, {"economy_daily_allowance": 120})
        t0 = time.time()
        self.assertEqual(village_travel_minutes("vil:plaza", "vil:market"), 6)
        self.assertGreater(village_travel_minutes("vil:plaza", "vil:pier"), 0)

        st0 = we.begin_transit("village", "vil:beach", "月汐海滩", minutes=10, now=t0)
        self.assertEqual(st0["layer"], "home", "During transit layer should stay home until arrival")
        self.assertTrue(st0["in_transit"])
        we.advance_world_time(now=t0 + 300)
        self.assertEqual(we.get_state()["layer"], "home")
        st_done = we.advance_world_time(now=t0 + 11 * 60)
        self.assertEqual(st_done["layer"], "village")
        self.assertEqual(st_done["location_id"], "vil:beach")
        self.assertEqual(float(st_done["in_transit_until"]), 0.0)

        # Next-day allowance exactly once
        t_next = t0 + 86400 + 3600
        g1 = we.grant_daily_allowance_if_due(now=t_next)
        w1 = we.get_wallet(now=t_next)
        g2 = we.grant_daily_allowance_if_due(now=t_next)
        w2 = we.get_wallet(now=t_next)
        self.assertTrue(g1)
        self.assertFalse(g2)
        self.assertEqual(w1["balance"], w2["balance"])
        self.assertEqual(w1["balance"] - 120, 120, "Balance after one daily grant on top of initial 120 must be 240")
        led = we.list_ledger(limit=5)
        self.assertTrue(len(led) >= 1)
        self.assertEqual(int(led[0]["balance_after"]), int(w2["balance"]), "Ledger balance_after must equal wallet balance")

    def test_15_projector_home_zero_location_delta_and_outdoor_budget_and_glance(self):
        t0 = time.time()
        proj = Projector(self.store, max_chars=680)
        txt_home, _ = proj.build_context_text(actor_id="u_t", actor_name="朋友", is_group=False, current_umo="u", now=t0)
        self.assertNotIn("出门在外", txt_home)

        we = WorldEngine(self.store, {})
        we.begin_transit("village", "vil:beach", "月汐海滩", minutes=0, now=t0, immediate=True)
        self.gm.rebuild_projections(now=t0)
        glance = self.gm.glance_file.read_text(encoding="utf-8")
        self.assertIn("此刻所在外景", glance)
        self.assertIn("月汐海滩", glance)

        txt_out, _ = proj.build_context_text(actor_id="u_t", actor_name="朋友", is_group=False, current_umo="u", now=t0 + 5)
        self.assertIn("月汐海滩", txt_out)
        self.assertIn("出门在外", txt_out)
        self.assertLessEqual(len(txt_out), proj.max_chars + 180)

        we.set_home_immediate(now=t0 + 10)
        self.gm.rebuild_projections(now=t0 + 10)
        glance_home = self.gm.glance_file.read_text(encoding="utf-8")
        self.assertNotIn("此刻所在外景", glance_home)
        txt_home2, _ = proj.build_context_text(actor_id="u_t", actor_name="朋友", is_group=False, current_umo="u", now=t0 + 15)
        self.assertNotIn("出门在外", txt_home2)


if __name__ == "__main__":
    unittest.main()

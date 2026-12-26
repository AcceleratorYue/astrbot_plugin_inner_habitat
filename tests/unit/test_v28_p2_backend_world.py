"""P2 stage gate tests: village backend world engine, farm/shop/economy/gather/fish/events/NPC dialog.

All tests run offline against temporary `MemoryFieldStore` instances (socket external blocked by runner).
Zero LLM calls, zero network requests, zero changes to real-person relations.
"""
from __future__ import annotations

import json
import random
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from astrbot_plugin_inner_habitat.core.item_catalog import BUILTIN_ITEM_CATALOG, resolve_incoming_item  # type: ignore
from astrbot_plugin_inner_habitat.core.models import SpaceEvent  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.space_gm import SpaceGM  # type: ignore
from astrbot_plugin_inner_habitat.core.storage_engine import StorageEngine  # type: ignore
from astrbot_plugin_inner_habitat.core.world_engine import (  # type: ignore
    CURRENCY_NAME,
    VILLAGE_NAME,
    WorldEngine,
    resolve_village_location,
)
from astrbot_plugin_inner_habitat.core.world_farm_shop import estimate_unit_sell_price  # type: ignore
from astrbot_plugin_inner_habitat.core.world_npc_dialog import classify_intent  # type: ignore


class TestP2BackendWorld(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p2_world_")
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.store.guard_config = {"bot_names": ["星澜"], "economy_daily_allowance": 120}
        self.we: WorldEngine = self.store.world_engine()
        self.we.config = dict(self.store.guard_config)
        # Local 09:30 today — stable morning hour for NPC base locations & no midnight crossing
        self.t0 = datetime.now().replace(hour=9, minute=30, second=0, microsecond=0).timestamp()

    def tearDown(self):
        try:
            self.store.close()
        finally:
            self.td.cleanup()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _conn(self):
        return self.store._connect()

    def _balance(self) -> int:
        return int(self._conn().execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()[0])

    def _sum_delta(self) -> int:
        return int(self._conn().execute("SELECT COALESCE(SUM(delta),0) FROM world_ledger").fetchone()[0] or 0)

    def _assert_wallet_conserved(self):
        bal = self._balance()
        self.assertGreaterEqual(bal, 0, "wallet balance must never be negative")
        self.assertEqual(bal, 120 + self._sum_delta(), "balance == 120 initial + SUM(world_ledger.delta)")
        last_led = self._conn().execute("SELECT balance_after FROM world_ledger ORDER BY id DESC LIMIT 1").fetchone()
        if last_led is not None:
            self.assertEqual(int(last_led["balance_after"]), bal, "latest ledger balance_after equals wallet balance")

    def _rel_rows_count(self) -> int:
        return int(self._conn().execute("SELECT COUNT(*) FROM relation_evidence").fetchone()[0] or 0)

    def _feed_sum(self) -> int:
        return int(self._conn().execute("SELECT COALESCE(SUM(feed_count),0) FROM relation_evidence").fetchone()[0] or 0)

    def _goto_arrive(self, target: str, now_ts: float) -> float:
        ok, msg = self.we.go_to(target, now=now_ts)
        self.assertTrue(ok, f"go_to({target}) failed: {msg}")
        st = self.we.get_state()
        iu = float(st["in_transit_until"] or 0.0)
        # Advance well past in_transit_until
        arr_ts = max(now_ts, iu) + 30.0
        self.we.advance_world_time(now=arr_ts)
        return arr_ts

    def _live_bag_rows(self) -> list:
        return list(self._conn().execute(
            "SELECT * FROM items_state WHERE location='bag' AND status NOT IN ('consumed','archived','trashed') ORDER BY received_at DESC"
        ).fetchall())

    def _origin_kind_of(self, item_id: str) -> str:
        r = self._conn().execute("SELECT origin_kind FROM item_provenance WHERE stack_uid=? LIMIT 1", (item_id,)).fetchone()
        return str(r[0]) if r else ""

    def _deposit_utility(self, name: str, location: str = "bag") -> str:
        spec = resolve_incoming_item(name, catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
        ok, eid, msg, _ = StorageEngine.deposit_resolved_item(
            self.store, spec=spec, actor_id="u_giver_test", actor_name="好友甲",
            source_umo="napcat:GroupMessage:1", trust_tier="member", raw_text=f"%送 {name}",
            servings=1, space_gm=None, now=self.t0,
        )
        self.assertTrue(ok, msg)
        self._conn().execute("UPDATE items_state SET location=? WHERE event_id=?", (location, eid))
        return eid

    # ------------------------------------------------------------------
    # 1. Location resolution & travel
    # ------------------------------------------------------------------

    def test_01_location_resolution_and_travel_timing(self):
        self.assertEqual(self.we.resolve_location_ref("home"), "home")
        self.assertEqual(self.we.resolve_location_ref("阁楼"), "home")
        self.assertEqual(self.we.resolve_location_ref("回家"), "home")
        self.assertEqual(self.we.resolve_location_ref("海畔阁楼"), "home")
        self.assertEqual(self.we.resolve_location_ref("home:room"), "home")
        for ref, exp in [
            ("海湾小广场", "vil:plaza"), ("广场", "vil:plaza"), ("vil:plaza", "vil:plaza"),
            ("海风公园", "vil:park"), ("公园", "vil:park"),
            ("月汐海滩", "vil:beach"), ("海滩", "vil:beach"),
            ("半山花田农场", "vil:farm"), ("农场", "vil:farm"),
            ("集市商店街", "vil:market"), ("集市", "vil:market"),
            ("街角茶馆咖啡屋", "vil:teahouse"), ("茶馆", "vil:teahouse"), ("咖啡屋", "vil:teahouse"),
            ("后山树林与溪边", "vil:woods"), ("后山", "vil:woods"), ("树林", "vil:woods"),
            ("旧渔港栈桥", "vil:pier"), ("渔港", "vil:pier"), ("栈桥", "vil:pier"),
        ]:
            self.assertEqual(self.we.resolve_location_ref(ref), exp, f"resolve_location_ref({ref})")
        self.assertIsNone(self.we.resolve_location_ref("火星乌托邦"))
        self.assertEqual(resolve_village_location("海滩"), "vil:beach")

        ok, msg = self.we.go_to("集市", now=self.t0)
        self.assertTrue(ok, msg)
        st_dur = self.we.get_state()
        self.assertTrue(float(st_dur["in_transit_until"]) > self.t0)
        # During transit layer remains home until advance_world_time settles it
        self.assertEqual(st_dur["layer"], "home")
        desc_tr = self.we.describe_current_place(now=self.t0 + 5)
        self.assertIn("正在路上前往", desc_tr)
        ok2, msg2 = self.we.go_to("海滩", now=self.t0 + 10)
        self.assertFalse(ok2)
        self.assertIn("你还在路上前往", msg2)

        self.we.advance_world_time(now=self.t0 + 30 * 60)
        st_done = self.we.get_state()
        self.assertEqual(st_dur["layer"], "home")
        self.assertEqual(st_done["layer"], "village")
        self.assertEqual(st_done["location_id"], "vil:market")

        # Already at target -> (True, 你已经在…)
        ok3, msg3 = self.we.go_to("集市", now=self.t0 + 30 * 60 + 5)
        self.assertTrue(ok3)
        self.assertIn("你已经在", msg3)

        # Home return timing: market -> plaza(6m) + home(10m) = 16m
        t_ret = self.t0 + 31 * 60
        ok4, _ = self.we.go_to("home", now=t_ret)
        self.assertTrue(ok4)
        self.we.advance_world_time(now=t_ret + 16 * 60)
        self.assertEqual(self.we.get_state()["layer"], "home")
        self.assertEqual(self.we.get_state()["location_id"], "home:room")

    # ------------------------------------------------------------------
    # 2. Full farm cycle + origin_kind='grown' + zero gift credit on eating
    # ------------------------------------------------------------------

    def test_02_plant_full_cycle_seed_shop_consume_and_harvest_grown(self):
        t1 = self._goto_arrive("农场", self.t0)
        self.assertEqual(self.we.get_state()["location_id"], "vil:farm")

        shop = self.we.list_shop("shop_seed", now=t1)
        self.assertEqual(shop["shop_id"], "shop_seed")
        sku_info = next(i for i in shop["items"] if i["sku"] == "seed_strawberry")
        eff_price = sku_info["effective_price"]

        bal0 = self._balance()
        ok_b, msg_b = self.we.buy("seed_strawberry", shop_id="shop_seed", count=1, now=t1)
        self.assertTrue(ok_b, msg_b)
        self.assertEqual(self._balance(), bal0 - eff_price)
        self._assert_wallet_conserved()
        led = self._conn().execute("SELECT * FROM world_ledger WHERE kind='buy' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(led)
        self.assertEqual(int(led["delta"]), -eff_price)
        self.assertEqual(str(led["counterparty"]), "shop_seed")

        seed_row = next(r for r in self._live_bag_rows() if r["item_key"] == "seed_strawberry")
        sp = json.loads(seed_row["physical_props_json"])
        self.assertTrue(sp["is_seed"])
        self.assertEqual(sp["seed_crop"], "strawberry")
        self.assertTrue(sp["item_profile"]["inedible"])
        # Seed not edible
        ok_seed_eat, _ = self.gm.consume_item_via_actor(action="eat", target_event_id=str(seed_row["event_id"]), now=t1 + 1)
        self.assertFalse(ok_seed_eat)

        ok_p, msg_p = self.we.plant(0, "草莓苗", now=t1 + 2)
        self.assertTrue(ok_p, msg_p)
        s_after = self._conn().execute("SELECT status, physical_props_json FROM items_state WHERE item_id=?", (str(seed_row["item_id"]),)).fetchone()
        self.assertEqual(s_after["status"], "consumed")
        self.assertEqual(int(json.loads(s_after["physical_props_json"])["servings_remaining"]), 0)
        qsum = int(self._conn().execute("SELECT COALESCE(SUM(qty_remaining),0) FROM item_provenance WHERE stack_uid=?", (str(seed_row["item_id"]),)).fetchone()[0])
        self.assertEqual(qsum, 0)

        ok_dup, _ = self.we.plant(0, "strawberry", now=t1 + 3)
        self.assertFalse(ok_dup, "Non-empty plot must not be planted again")
        ok_oob, _ = self.we.plant(6, "strawberry", now=t1 + 3)
        self.assertFalse(ok_oob)

        plots0 = self.we.list_plots(now=t1 + 4)
        self.assertEqual(plots0[0]["stage"], "seed")
        self.assertEqual(plots0[0]["crop_key"], "strawberry")
        self.assertAlmostEqual(float(plots0[0]["progress"]), 0.0, places=3)

        # Watering cap <= 20%
        okw1, _ = self.we.water(0, now=t1 + 5)
        self.assertTrue(okw1)
        okw2, _ = self.we.water(0, now=t1 + 6)
        self.assertTrue(okw2)
        wbs2 = float(self._conn().execute("SELECT water_boost_sec FROM world_plots WHERE plot_index=0").fetchone()[0])
        grow_sec = 10 * 3600.0
        self.assertLessEqual(wbs2, 0.2 * grow_sec + 1e-6)
        self.assertAlmostEqual(wbs2, 0.2 * grow_sec, delta=1.0)
        for k in range(5):
            self.we.water(0, now=t1 + 10 + k)
        wbs3, q3 = self._conn().execute("SELECT water_boost_sec, quality FROM world_plots WHERE plot_index=0").fetchone()
        self.assertLessEqual(float(wbs3), 0.2 * grow_sec + 1e-6)
        self.assertLessEqual(float(q3), 1.2 + 1e-6)
        self.assertTrue(self.we.list_plots(now=t1 + 20)[0]["watered"])

        # Harvest before mature -> False
        ok_h_early, _ = self.we.harvest(0, now=t1 + 3600)
        self.assertFalse(ok_h_early)

        # Mature at grow_sec - water_boost_sec = 8h
        t_ripe = t1 + 8 * 3600 + 5
        self.we.advance_world_time(now=t_ripe)
        p_ripe = self.we.list_plots(now=t_ripe)[0]
        self.assertEqual(p_ripe["stage"], "ripe")
        self.assertEqual(p_ripe["progress"], 1.0)
        self.assertEqual(p_ripe["ready_in_sec"], 0)

        rel_before = self._rel_rows_count()
        feed_before = self._feed_sum()
        ok_h, msg_h = self.we.harvest(0, now=t_ripe + 1)
        self.assertTrue(ok_h, msg_h)
        self.assertEqual(self.we.list_plots(now=t_ripe + 2)[0]["stage"], "empty")

        berry_row = next(
            (r for r in self._live_bag_rows() if "草莓" in str(r["display_name"]) and self._origin_kind_of(str(r["item_id"])) == "grown"),
            None,
        )
        self.assertIsNotNone(berry_row, "Harvested strawberry with origin_kind='grown' must land in bag")
        bp = json.loads(berry_row["physical_props_json"])
        self.assertEqual(bp.get("source_kind"), "grown")
        self.assertIn("quality", bp)
        self.assertEqual(bp.get("item_def_id"), "ihh:strawberry")
        st_json = json.loads(berry_row["stack_json"] or "{}")
        comps = st_json.get("components") or {}
        self.assertTrue("ihh:food" in comps or "ihh:pharma" in comps or not bp["item_profile"].get("inedible"))
        self.assertFalse(bp["item_profile"].get("inedible"))
        self.assertEqual(int(bp["servings_remaining"]), 4)
        self.assertEqual(self._origin_kind_of(str(berry_row["item_id"])), "grown")

        # Eating it gives zero real-person gift feed credit
        ok_eat, msg_eat = self.gm.consume_item_via_actor(action="eat", target_event_id=str(berry_row["event_id"]), portions=1, now=t_ripe + 10)
        self.assertTrue(ok_eat, f"Eating grown strawberry failed: {msg_eat}")
        self.assertEqual(self._rel_rows_count(), rel_before, "Eating self-grown food must not create real relation rows")
        self.assertEqual(self._feed_sum(), feed_before, "Eating self-grown food must not increment feed_count")

    # ------------------------------------------------------------------
    # 3. Shop location gate, utility items & limited stock
    # ------------------------------------------------------------------

    def test_03_shop_region_utility_use_stock_and_insufficient_balance(self):
        ok_home, msg_home = self.we.buy("util_umbrella", shop_id="shop_daily", now=self.t0)
        self.assertFalse(ok_home)
        self.assertIn("店里", msg_home)

        t1 = self._goto_arrive("集市", self.t0)
        s_here = [s["shop_id"] for s in self.we.shops_here()]
        self.assertIn("shop_daily", s_here)
        self.assertIn("shop_grocery", s_here)
        self.assertIn("shop_curio", s_here)
        self.assertNotIn("shop_fishery", s_here)
        self.assertEqual(self.we.list_shop("no_such_shop"), {})

        ls = self.we.list_shop("shop_daily", now=t1)
        u_sku = next(i for i in ls["items"] if i["sku"] == "util_umbrella")
        self.assertEqual(u_sku["unit_price"], 45)
        self.assertGreaterEqual(u_sku["effective_price"], 1)
        self.assertEqual(u_sku["category"], "utility")
        self.assertEqual(u_sku["stock"], -1)

        ok_u, msg_u = self.we.buy("util_umbrella", shop_id="shop_daily", count=1, now=t1 + 1)
        self.assertTrue(ok_u, msg_u)
        umb = next(r for r in self._live_bag_rows() if "雨伞" in str(r["display_name"]))
        up = json.loads(umb["physical_props_json"])
        self.assertEqual(self._origin_kind_of(str(umb["item_id"])), "bought")
        self.assertEqual(up.get("source_kind"), "bought")
        self.assertIn("use", json.loads(umb["affordances_json"]))
        self.assertNotIn("eat", json.loads(umb["affordances_json"]))
        ok_use, msg_use = self.store.use_utility_item(
            str(umb["item_id"]),
            scene_override={"layer": "village", "location_name": "集市商店街", "is_outdoor": True, "active_tags": ["rain", "leisure"], "temp_c": 18.0},
            now=t1 + 2,
        )
        self.assertTrue(ok_use, msg_use)

        # Limited stock: buy 3 fails when stock=2, buy 2 succeeds, stock becomes 0
        self.assertTrue(self.we.adjust_wallet(100, "测试补给零花钱", now=t1 + 9)[0])
        self._conn().execute("UPDATE world_shop_stock SET stock=2, discount=1.0 WHERE shop_id='shop_daily' AND sku='util_picnic_mat'")
        bal_before_limited = self._balance()
        ok_l3, _ = self.we.buy("util_picnic_mat", shop_id="shop_daily", count=3, now=t1 + 10)
        self.assertFalse(ok_l3)
        self.assertEqual(self._balance(), bal_before_limited)
        ok_l2, msg_l2 = self.we.buy("util_picnic_mat", shop_id="shop_daily", count=2, now=t1 + 11)
        self.assertTrue(ok_l2, msg_l2)
        self.assertEqual(int(self._conn().execute("SELECT stock FROM world_shop_stock WHERE shop_id='shop_daily' AND sku='util_picnic_mat'").fetchone()[0]), 0)
        ok_l_more, _ = self.we.buy("util_picnic_mat", shop_id="shop_daily", count=1, now=t1 + 12)
        self.assertFalse(ok_l_more)
        self._assert_wallet_conserved()

        # Insufficient wallet balance
        bal_now = self._balance()
        if bal_now > 10:
            ok_adj, _ = self.we.adjust_wallet(-(bal_now - 10), "测试压缩钱包", now=t1 + 20)
            self.assertTrue(ok_adj)
        self.assertEqual(self._balance(), 10)
        # Binoculars at curio (95) — go to curio (still inside market location!) and buy expensive item > 10
        ok_poor, msg_poor = self.we.buy("util_binoculars", shop_id="shop_curio", count=1, now=t1 + 21)
        self.assertFalse(ok_poor)
        self.assertIn("星贝", msg_poor)
        self.assertEqual(self._balance(), 10)
        self._assert_wallet_conserved()

    # ------------------------------------------------------------------
    # 4. Sell economy, craft items, demand_mult and 500-step stress
    # ------------------------------------------------------------------

    def test_04_sell_economy_and_500_step_conservation(self):
        # Deposit a real gift from a friend -> is_gift_item True and listed last
        gift_eid = self._deposit_utility("雨伞")
        gift_item_id = str(self._conn().execute("SELECT item_id FROM items_state WHERE event_id=?", (gift_eid,)).fetchone()[0])

        # Construct craft food via public record_space_event(kind='craft')
        craft_props = {
            "tags": ["甜点", "手作", "曲奇"], "servings_total": 5, "servings_remaining": 5,
            "source_kind": "craft", "item_profile": {
                "item_key": "craft_cookie_test", "display_aliases": ["自制黄油曲奇"],
                "category": "food", "phys_effects": {"satiety": 0.2}, "mood_effects": {},
                "inedible": False, "forbidden": False, "source": "gm_inferred",
            },
        }
        ok_ev, craft_eid = self.store.record_space_event(
            SpaceEvent(
                event_id=f"ev_craft_{int(self.t0)}", ts=self.t0, kind="craft", actor_id="self", actor_name="星澜",
                source_umo="space:self", trust_tier="self", item_key="craft_cookie", display_name="自制黄油曲奇",
                payload={"craft": True}, idempotency_key=f"idem_craft_{int(self.t0)}",
            ),
            create_item={"physical_props": craft_props, "location": "bag"},
        )
        self.assertTrue(ok_ev)
        self._conn().execute("UPDATE items_state SET location='bag', status='seen' WHERE event_id=?", (craft_eid,))
        craft_iid = str(self._conn().execute("SELECT item_id FROM items_state WHERE event_id=?", (craft_eid,)).fetchone()[0])

        prev = self.we.sell_list_preview(40, now=self.t0 + 5)
        self.assertGreater(len(prev), 0)
        c_entry = next(e for e in prev if e["item_id"] == craft_iid)
        self.assertEqual(c_entry["source_kind"], "craft")
        self.assertFalse(c_entry["is_gift_item"])
        self.assertGreaterEqual(c_entry["unit_price"], 1)
        gift_entries = [e for e in prev if e["is_gift_item"]]
        if gift_entries:
            last_non_gift_idx = max(i for i, e in enumerate(prev) if not e["is_gift_item"])
            self.assertTrue(all(e["is_gift_item"] for e in prev[last_non_gift_idx + 1:]), "Gift items must be at the end")
        g_prev = next((e for e in prev if e["item_id"] == gift_item_id), None)
        if g_prev is not None:
            self.assertTrue(g_prev["is_gift_item"])

        shop_info = self.we.list_shop("shop_seed", now=self.t0)
        self.assertTrue(shop_info["buy_interest"])
        self.assertGreaterEqual(float(shop_info["buy_interest"]["mult"]), 1.0)
        # Verify demand_mult actually multiplies unit price on matching category
        test_props = {"tags": ["甜点", "曲奇"], "source_kind": "craft", "item_profile": {"category": "food", "inedible": False, "phys_effects": {"satiety": 0.2}}}
        p_plain, _, _, _ = estimate_unit_sell_price(
            display_name="手作曲奇", item_key="c1", props=test_props, origin_kind="craft", buy_interest=None,
        )
        p_hot, reason_hot, _, _ = estimate_unit_sell_price(
            display_name="手作曲奇", item_key="c1", props=test_props, origin_kind="craft",
            buy_interest={"tag": "homemade_sweet", "label": "热销", "mult": 1.2},
        )
        self.assertEqual(p_hot, max(1, int(p_plain * 1.2)))  # floor(round(26*1.2)) >= plain
        self.assertIn("热潮", reason_hot)

        feed_before = self._feed_sum()
        bal0 = self._balance()
        ok_s1, msg_s1 = self.we.sell(craft_eid, portions=3, now=self.t0 + 10)
        self.assertTrue(ok_s1, msg_s1)
        self.assertGreater(self._balance(), bal0)
        row_s1 = self._conn().execute("SELECT physical_props_json, status FROM items_state WHERE item_id=?", (craft_iid,)).fetchone()
        self.assertEqual(int(json.loads(row_s1["physical_props_json"])["servings_remaining"]), 2)
        q1 = int(self._conn().execute("SELECT COALESCE(SUM(qty_remaining),0) FROM item_provenance WHERE stack_uid=?", (craft_iid,)).fetchone()[0])
        self.assertEqual(q1, 2)

        ok_s2, _ = self.we.sell(craft_iid, portions=2, now=self.t0 + 20)
        self.assertTrue(ok_s2)
        row_s2 = self._conn().execute(
            "SELECT i.status, c.status AS cst, c.consumed_action FROM items_state i LEFT JOIN event_consumption c ON i.event_id=c.event_id WHERE i.item_id=?",
            (craft_iid,),
        ).fetchone()
        self.assertEqual(row_s2["status"], "consumed")
        self.assertEqual(row_s2["cst"], "consumed")
        self.assertEqual(row_s2["consumed_action"], "sold")
        ok_s3, _ = self.we.sell(craft_iid, portions=1, now=self.t0 + 21)
        self.assertFalse(ok_s3, "Cannot sell already-consumed item")
        self.assertEqual(self._feed_sum(), feed_before, "Selling craft items must never change feed_count")
        self._assert_wallet_conserved()

        # Gift credit not triggered even if selling explicit gift item (and feed_count stays unchanged)
        ok_gsell, _ = self.we.sell(gift_item_id, portions=1, now=self.t0 + 22)
        self.assertTrue(ok_gsell)
        self.assertEqual(self._feed_sum(), feed_before)
        self._assert_wallet_conserved()

        # 500-step random stress test with Random(42)
        rng = random.Random(42)
        t = self.t0 + 3600
        locations = ["vil:plaza", "vil:park", "vil:beach", "vil:farm", "vil:market", "vil:teahouse", "vil:woods", "vil:pier", "home"]
        feed_start_500 = self._feed_sum()

        for step in range(500):
            op = rng.randrange(9)
            t += rng.choice([5, 20, 60, 180, 600])
            if op == 0:
                # Direct instant transit to keep 500 steps fast and diverse
                dst = rng.choice(locations)
                self.we.begin_transit(
                    "home" if dst == "home" else "village",
                    "home:room" if dst == "home" else dst,
                    "海畔阁楼" if dst == "home" else {"vil:plaza": "海湾小广场", "vil:park": "海风公园", "vil:beach": "月汐海滩", "vil:farm": "半山花田农场", "vil:market": "集市商店街", "vil:teahouse": "街角茶馆咖啡屋", "vil:woods": "后山树林与溪边", "vil:pier": "旧渔港栈桥"}[dst],
                    minutes=0, now=t, immediate=True,
                )
            elif op == 1:
                # Buy seeds (travel instantly to farm shop first half of time)
                self.we.begin_transit("village", "vil:farm", "半山花田农场", minutes=0, now=t, immediate=True)
                c_sku = rng.choice(["seed_cabbage", "seed_mint", "seed_tomato", "seed_strawberry", "seed_sunflower"])
                self.we.buy(c_sku, shop_id="shop_seed", count=rng.randint(1, 2), now=t)
            elif op == 2:
                seeds = [r for r in self._live_bag_rows() if json.loads(r["physical_props_json"]).get("is_seed")]
                if seeds:
                    srow = rng.choice(seeds)
                    ck = json.loads(srow["physical_props_json"]).get("seed_crop", "cabbage")
                    self.we.plant(rng.randint(0, 5), str(ck), now=t)
            elif op == 3:
                self.we.water(rng.randint(0, 5), now=t)
            elif op == 4:
                self.we.harvest(rng.randint(0, 5), now=t)
            elif op in (5, 6):
                prev_rows = self.we.sell_list_preview(8, now=t)
                non_gift_prev = [e for e in prev_rows if not e["is_gift_item"]]
                if non_gift_prev:
                    tgt = rng.choice(non_gift_prev)
                    self.we.sell(tgt["item_id"], portions=1, now=t)
            elif op == 7:
                # Admin adjust bounded to keep balance >= 0 (plus occasional positive reward)
                bal = self._balance()
                delta = rng.randint(1, 40) if (step % 2 == 0 or bal < 30) else -rng.randint(1, min(40, bal))
                self.we.adjust_wallet(delta, "随机压力测试冲正/奖励", now=t)
            else:
                # Craft a handmade good and sometimes sell it
                props_c = {
                    "tags": ["手作", "点心", "甜"], "servings_total": 2, "servings_remaining": 2, "source_kind": "craft",
                    "item_profile": {"item_key": f"craft_{step}", "display_aliases": ["手作果酱"], "category": "food", "inedible": False, "phys_effects": {"satiety": 0.22}, "mood_effects": {}},
                }
                _, ceid = self.store.record_space_event(
                    SpaceEvent(
                        event_id=f"ev_craft_{step}_{int(t)}", ts=t, kind="craft", actor_id="self", actor_name="星澜",
                        source_umo="space:self", trust_tier="self", item_key="craft_jam", display_name="手作果酱",
                        payload={}, idempotency_key=f"idem_craft_{step}_{int(t)}",
                    ),
                    create_item={"physical_props": props_c, "location": "bag"},
                )
                self._conn().execute("UPDATE items_state SET location='bag', status='seen' WHERE event_id=?", (ceid,))
                if rng.random() < 0.7:
                    self.we.sell(ceid, portions=rng.randint(1, 2), now=t + 1)

            # Invariants after EVERY step
            self._assert_wallet_conserved()
            min_q = self._conn().execute("SELECT COALESCE(MIN(qty_remaining), 0) FROM item_provenance").fetchone()[0]
            self.assertGreaterEqual(int(min_q), 0, f"Negative provenance batch at step {step}")
            self.assertEqual(self._feed_sum(), feed_start_500, f"feed_count changed at step {step}")

        # Allowance modifications sanity
        self.assertTrue(self.we.set_allowance(150)[0])
        self.assertFalse(self.we.set_allowance(0)[0])
        self.assertFalse(self.we.set_allowance(6000)[0])
        self.assertTrue(self.we.set_allowance(120)[0])
        self.assertFalse(self.we.adjust_wallet(-999999, "超额扣款")[0])
        self._assert_wallet_conserved()

    # ------------------------------------------------------------------
    # 5. Gather cooldown & night woods flashlight unlock
    # ------------------------------------------------------------------

    def test_05_gather_cooldown_and_night_woods_light_unlock(self):
        t1 = self._goto_arrive("海滩", self.t0)
        ok1, msg1 = self.we.gather(now=t1)
        self.assertTrue(ok1, msg1)
        cd_raw = self.store.get_runtime_meta("gather_cd:vil:beach", "")
        self.assertGreater(float(cd_raw), t1 + 800)

        ok2, msg2 = self.we.gather(now=t1 + 30)
        self.assertFalse(ok2)
        self.assertIn("这附近的资源刚采过一轮", msg2)
        self.assertIn("分钟", msg2)

        ok3, msg3 = self.we.gather(now=t1 + 16 * 60)
        self.assertTrue(ok3, msg3)

        # Night woods without light
        night_base = datetime.now().replace(hour=21, minute=40, second=0, microsecond=0).timestamp()
        tn = self._goto_arrive("后山", night_base)
        ok_dark, msg_dark = self.we.gather(now=tn)
        self.assertTrue(ok_dark, msg_dark)
        self.assertIn("林子里黑漆漆的", msg_dark)
        self.assertIn("手电筒照明", msg_dark)

        # Advance past woods cooldown and use real flashlight -> util_ light card -> night rare gather
        eid_light = self._deposit_utility("手电筒", location="bag")
        t_n2 = tn + 16 * 60 + 60
        ok_use, msg_use = self.store.use_utility_item(
            eid_light,
            scene_override={"layer": "village", "location_name": "后山树林与溪边", "is_outdoor": True, "active_tags": ["dark", "leisure"], "is_dark": True, "temp_c": 8.0},
            now=t_n2 - 5,
        )
        self.assertTrue(ok_use, msg_use)
        effs = json.loads(self._conn().execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()[0] or "[]")
        self.assertTrue(any(str(e.get("effect_id", "")).startswith("util_") and ("lit_path" in str(e.get("effect_id", "")) or "照明" in str(e.get("name", ""))) for e in effs), f"Expected util light card, got {effs}")

        ok_lit, msg_lit = self.we.gather(now=t_n2)
        self.assertTrue(ok_lit, msg_lit)
        self.assertTrue("夜光" in msg_lit or "荧光" in msg_lit, f"Night light gather must show rare unlock hint: {msg_lit}")
        self.assertNotIn("林子里黑漆漆的", msg_lit)

    # ------------------------------------------------------------------
    # 6. Fishing two-stage flow & durability
    # ------------------------------------------------------------------

    def test_06_fishing_two_stage_windows_and_durability(self):
        t1 = self._goto_arrive("海滩", self.t0)
        ok_no_rod, msg_no_rod = self.we.fish(now=t1)
        self.assertFalse(ok_no_rod)
        self.assertIn("鱼竿", msg_no_rod)

        self._deposit_utility("鱼竿", location="bag")
        r_before = self._conn().execute("SELECT stack_json, stack_hash FROM items_state WHERE item_key LIKE '%fishing_rod%' OR item_key='fishing_rod' ORDER BY received_at DESC LIMIT 1").fetchone()
        if r_before is None:
            r_before = self._conn().execute("SELECT stack_json, stack_hash FROM items_state WHERE display_name LIKE '%鱼竿%' ORDER BY received_at DESC LIMIT 1").fetchone()
        comps0 = (json.loads(r_before["stack_json"] or "{}").get("components")) or {}
        dmg0 = int(comps0.get("ihh:damage", 0) or 0)
        hash0 = str(r_before["stack_hash"] or "")

        ok_cast, msg_cast = self.we.fish(now=t1 + 5)
        self.assertTrue(ok_cast, msg_cast)
        self.assertIn("抛竿", msg_cast)
        af_raw = json.loads(self.store.get_runtime_meta("active_fishing", "{}") or "{}")
        self.assertEqual(float(af_raw.get("cast_ts")), t1 + 5)

        ok_early, msg_early = self.we.fish(now=t1 + 7)
        self.assertFalse(ok_early)
        self.assertIn("太早", msg_early)
        self.assertEqual(json.loads(self.store.get_runtime_meta("active_fishing", "{}") or "{}"), {}, "Early reel-in must clear active_fishing")

        t_cast2 = t1 + 20
        ok_c2, _ = self.we.fish(now=t_cast2)
        self.assertTrue(ok_c2)
        ok_reel, msg_reel = self.we.fish(now=t_cast2 + 8)
        self.assertTrue(ok_reel, msg_reel)
        self.assertEqual(json.loads(self.store.get_runtime_meta("active_fishing", "{}") or "{}"), {}, "Valid reel-in must clear active_fishing")

        caught_rows = [r for r in self._live_bag_rows() if self._origin_kind_of(str(r["item_id"])) == "caught"]
        self.assertGreaterEqual(len(caught_rows), 1, "Valid catch or surprise must land in bag with origin_kind='caught'")
        self.assertEqual(json.loads(caught_rows[0]["physical_props_json"]).get("source_kind"), "caught")

        r_after = self._conn().execute("SELECT stack_json, stack_hash FROM items_state WHERE display_name LIKE '%鱼竿%' ORDER BY received_at DESC LIMIT 1").fetchone()
        comps1 = (json.loads(r_after["stack_json"] or "{}").get("components")) or {}
        self.assertEqual(int(comps1.get("ihh:damage", 0) or 0), dmg0 + 1, "Valid catch must deduct 1 rod durability")
        self.assertNotEqual(str(r_after["stack_hash"]), hash0, "Durability change must update stack_hash")
        self._assert_wallet_conserved()

    # ------------------------------------------------------------------
    # 7. Local NPC dialogue, anti-repeat, slots, gift & relation isolation
    # ------------------------------------------------------------------

    def test_07_local_npc_dialog_25_turns_gift_and_isolation(self):
        t1 = self._goto_arrive("农场", self.t0)
        npcs = self.we.list_npcs(now=t1)
        self.assertEqual(len(npcs), 8)
        hs = next(n for n in npcs if n["npc_id"] == "npc_heshen")
        self.assertTrue(hs["here_now"])
        self.assertEqual(hs["location_id"], "vil:farm")

        rel_cnt0 = self._rel_rows_count()
        feed0 = self._feed_sum()

        shop_info = self.we.list_shop("shop_seed", now=t1)
        real_prices = {int(it["effective_price"]) for it in shop_info["items"]} | {int(it["unit_price"]) for it in shop_info["items"]}

        questions = [
            "禾婶你好呀！",            # greet
            "店里有什么卖的？多少钱？",  # ask_shop
            "怎么去海滩啊？",           # ask_direction
            "今天天气怎么样？",         # chat_weather
            "怎么种草莓？请教一下技巧",  # ask_advice
            "小镇最近有什么活动或者新鲜事？", # chat_town_event
            "你是谁？你喜欢什么？",      # ask_about_self
            "谢谢你告诉我这些",         # thanks
            "我给你讲个笑话，哈哈",      # joke_casual
            "随便聊聊家常呗",           # joke_casual
            "我先走啦，再见！",          # farewell
            "草莓种子多少钱一份？",       # ask_shop
            "你好，又见面啦",            # greet
            "天气会不会下雨？",           # chat_weather
            "传送门在哪里怎么走？",        # ask_direction
            "怎么钓鱼？求点建议",          # ask_advice
            "最近公告栏有什么八卦新闻？",   # chat_town_event
            "你平时都喜欢做什么？",        # ask_about_self
            "多谢你啦，辛苦啦",            # thanks
            "讲个有意思的八卦听听",        # chat_town_event
            "嗨，在忙吗",                 # greet
            "货架上有哪些特价商品？",       # ask_shop
            "今天海风大不大，冷不冷？",     # chat_weather
            "我先回去啦，下次聊！",        # farewell
            "闲聊两句，今天过得咋样？",    # joke_casual
        ]
        intents_seen = {classify_intent(q) for q in questions}
        self.assertGreaterEqual(len(intents_seen & {"greet", "ask_shop", "ask_direction", "ask_advice", "chat_weather", "chat_town_event", "ask_about_self", "thanks", "farewell", "joke_casual"}), 10)

        texts: list[str] = []
        ask_shop_texts: list[str] = []
        for i, q in enumerate(questions):
            ok, txt = self.we.talk_npc("npc_heshen", q, now=t1 + i * 5)
            self.assertTrue(ok, f"Turn {i} failed: {txt}")
            self.assertTrue(str(txt).strip())
            if i > 0:
                self.assertNotEqual(txt, texts[i - 1], f"Consecutive duplicate reply at turn {i}")
            texts.append(txt)
            if classify_intent(q) == "ask_shop":
                ask_shop_texts.append(txt)
                self.assertIsNotNone(re.search(r"\d+", txt), f"ask_shop reply must include real price digits: {txt}")

        joined_shop = "\n".join(ask_shop_texts)
        self.assertTrue(any(str(p) in joined_shop for p in real_prices), f"ask_shop texts must include real SKU price numbers: {joined_shop}")
        self.assertGreaterEqual(len(set(texts)), 20, "25 turns across varied intents should produce rich non-repeating lines")

        rel_row = self._conn().execute("SELECT * FROM world_npc_relations WHERE npc_id='npc_heshen'").fetchone()
        self.assertIsNotNone(rel_row)
        self.assertGreaterEqual(int(rel_row["chat_count"]), 25)
        self.assertGreater(float(rel_row["familiarity"]), 0.0)
        self.assertLessEqual(len(json.loads(rel_row["recent_line_keys_json"])), 8)
        self.assertTrue(str(rel_row["last_talk_summary"]))
        self.assertNotIn("0.", str(rel_row["last_talk_summary"]))

        # Gift to NPC via event_id or item_id: world_npc_relations updates, real relation_evidence unchanged
        self.we.buy("food_napa_cabbage", shop_id="shop_grocery", count=1, now=t1 + 200)  # wrong shop -> False
        # Buy cabbage from grocery properly at market OR construct grown/gift-free veg directly at farm
        ok_ev, veg_eid = self.store.record_space_event(
            SpaceEvent(
                event_id="ev_veg_gift_1", ts=t1 + 201, kind="self", actor_id="self", actor_name="星澜",
                source_umo="space:self", trust_tier="self", item_key="ihh:napa_cabbage", display_name="小白菜",
                payload={}, idempotency_key="idem_veg_gift_1",
            ),
            create_item={"physical_props": {"item_def_id": "ihh:napa_cabbage", "tags": ["蔬菜", "青菜"], "source_kind": "grown"}, "location": "bag"},
        )
        self.assertTrue(ok_ev)
        self._conn().execute("UPDATE items_state SET location='bag' WHERE event_id='ev_veg_gift_1'")
        self._conn().execute(
            "UPDATE item_provenance SET origin_kind='grown', origin_actor_id='self', origin_name='星澜' WHERE stack_uid=(SELECT item_id FROM items_state WHERE event_id='ev_veg_gift_1')"
        )

        fam0, warm0 = float(rel_row["familiarity"]), float(rel_row["warmth"])
        ok_g, msg_g = self.we.talk_npc("npc_heshen", "给你带的新鲜蔬菜", gift_event_id="ev_veg_gift_1", now=t1 + 205)
        self.assertTrue(ok_g, msg_g)
        veg_row = self._conn().execute("SELECT item_id, status, physical_props_json FROM items_state WHERE event_id='ev_veg_gift_1'").fetchone()
        self.assertEqual(veg_row["status"], "consumed")
        self.assertEqual(int(json.loads(veg_row["physical_props_json"])["servings_remaining"]), 0)
        q_left = int(self._conn().execute("SELECT COALESCE(SUM(qty_remaining),0) FROM item_provenance WHERE stack_uid=?", (str(veg_row["item_id"]),)).fetchone()[0])
        self.assertEqual(q_left, 0)
        rel_after = self._conn().execute("SELECT familiarity, warmth FROM world_npc_relations WHERE npc_id='npc_heshen'").fetchone()
        self.assertAlmostEqual(float(rel_after["familiarity"]) - fam0, 0.04, places=4)
        self.assertAlmostEqual(float(rel_after["warmth"]) - warm0, 0.06, places=4)

        # Gift via item_id also works
        ok_ev2, veg2_eid = self.store.record_space_event(
            SpaceEvent(
                event_id="ev_veg_gift_2", ts=t1 + 206, kind="self", actor_id="self", actor_name="星澜",
                source_umo="space:self", trust_tier="self", item_key="ihh:milk", display_name="鲜牛奶",
                payload={}, idempotency_key="idem_veg_gift_2",
            ),
            create_item={"physical_props": {"item_def_id": "ihh:milk", "tags": ["奶"], "servings": 2}, "location": "bag"},
        )
        self.assertTrue(ok_ev2)
        self._conn().execute("UPDATE items_state SET location='bag' WHERE event_id='ev_veg_gift_2'")
        vid2 = str(self._conn().execute("SELECT item_id FROM items_state WHERE event_id='ev_veg_gift_2'").fetchone()[0])
        ok_g2, msg_g2 = self.we.talk_npc("npc_heshen", "还有这个送你", gift_event_id=vid2, now=t1 + 210)
        self.assertTrue(ok_g2, msg_g2)
        rem_v2 = int(self._conn().execute("SELECT json_extract(physical_props_json, '$.servings_remaining') FROM items_state WHERE item_id=?", (vid2,)).fetchone()[0])
        self.assertEqual(rem_v2, 1)

        # Real-person relation_evidence NEVER changed
        self.assertEqual(self._rel_rows_count(), rel_cnt0, "NPC dialog/gift must never write real relation rows")
        self.assertEqual(self._feed_sum(), feed0, "NPC dialog/gift must never give real feed credit")

        # Not-present NPC -> False with hint
        ok_np, msg_np = self.we.talk_npc("npc_linjie", "林姐你好", now=t1 + 215)
        self.assertFalse(ok_np)
        self.assertIn("现在不在这儿", msg_np)
        self.assertIn("通常在", msg_np)

    # ------------------------------------------------------------------
    # 8. Daily brief determinism, discount non-compounding & events once-only
    # ------------------------------------------------------------------

    def test_08_daily_brief_deterministic_discount_and_world_events_once(self):
        t = self.t0
        b1 = self.we.ensure_daily_brief(now=t)
        b2 = self.we.ensure_daily_brief(now=t + 120)
        self.assertEqual(b1, b2, "Daily brief on the same date must be byte-identical")
        self.assertEqual(b1["brief_date"], datetime.fromtimestamp(t).strftime("%Y-%m-%d"))
        s = b1["summary"]
        for k in ("buy_interest", "deals", "location_flavors", "npc_notes"):
            self.assertIn(k, s)
        self.assertIn(s["buy_interest"]["tag"], {"homemade_sweet", "fresh_veg", "shell", "fish", "curio"})
        self.assertEqual(len(s["deals"]), 2)
        self.assertEqual(len(s["location_flavors"]), 8)
        self.assertEqual(len(s["npc_notes"]), 8)

        llm_val = int(self._conn().execute("SELECT llm_used FROM world_daily_brief WHERE brief_date=?", (b1["brief_date"],)).fetchone()[0])
        self.assertEqual(llm_val, 0)
        self.assertEqual(self.store.get_runtime_meta("applied_brief_deals_date"), b1["brief_date"])

        # Call repeatedly & advance_world_time -> discounts never compound to 0.64
        self.we.ensure_daily_brief(now=t + 200)
        self.we.ensure_daily_brief(now=t + 300)
        self.we.advance_world_time(now=t + 600)
        discounts = {str(r["sku"]): float(r["discount"]) for r in self._conn().execute("SELECT sku, discount FROM world_shop_stock").fetchall()}
        for d in s["deals"]:
            self.assertAlmostEqual(discounts[d["sku"]], float(d["discount"]), places=6)
            self.assertIn(float(d["discount"]), (0.8, 0.85))
            self.assertNotAlmostEqual(discounts[d["sku"]], 0.64, places=4)
        self.assertTrue(all(d in (1.0, 0.8, 0.85) for d in discounts.values()))

        # Cross-day brief: new valid structure, deals date updated, still non-compounding
        t_next = t + 86400
        b_next = self.we.ensure_daily_brief(now=t_next)
        self.assertNotEqual(b_next["brief_date"], b1["brief_date"])
        self.assertEqual(len(b_next["summary"]["location_flavors"]), 8)
        self.assertEqual(len(b_next["summary"]["npc_notes"]), 8)
        self.assertEqual(len(b_next["summary"]["deals"]), 2)
        self.assertEqual(self.store.get_runtime_meta("applied_brief_deals_date"), b_next["brief_date"])
        discs_next = {str(r["sku"]): float(r["discount"]) for r in self._conn().execute("SELECT sku, discount FROM world_shop_stock").fetchall()}
        self.assertTrue(all(round(d, 2) in (0.8, 0.85, 1.0) for d in discs_next.values()), f"Invalid discount after next-day refresh: {discs_next}")

        # World events: join_event succeeds once with quest_reward ledger, fails second time
        # Use day t+1 events (fresh, non-expired at t_next+30min)
        t_ev = t_next + 1800
        self.we.advance_world_time(now=t_ev)
        evs = self.we.get_active_events(now=t_ev)
        self.assertGreaterEqual(len(evs), 1, "Daily brief should spawn active local world events")
        # Pick a town-wide event if any, else go to event's location
        ev = next((e for e in evs if not e["location_id"]), None)
        if ev is None:
            ev = evs[0]
            t_ev = self._goto_arrive(ev["location_id"], t_ev)
            # Ensure still not expired after travel
            if ev["expires_at"] > 0 and ev["expires_at"] <= t_ev:
                self.we.get_active_events(now=t_ev)
                ev = self.we.get_active_events(now=t_ev)[0]
                t_ev = self._goto_arrive(ev["location_id"], t_ev) if ev["location_id"] else t_ev

        q_led_before = int(self._conn().execute("SELECT COUNT(*) FROM world_ledger WHERE kind='quest_reward'").fetchone()[0])
        ok_j1, msg_j1 = self.we.join_event(ev["event_id"], now=t_ev)
        self.assertTrue(ok_j1, msg_j1)
        q_led_after = int(self._conn().execute("SELECT COUNT(*) FROM world_ledger WHERE kind='quest_reward'").fetchone()[0])
        self.assertGreater(q_led_after, q_led_before, "join_event reward must write world_ledger kind='quest_reward'")
        self._assert_wallet_conserved()

        ok_j2, msg_j2 = self.we.join_event(ev["event_id"], now=t_ev + 5)
        self.assertFalse(ok_j2, "join_event can only succeed once")
        st_ev_db = str(self._conn().execute("SELECT status FROM world_events WHERE event_id=?", (ev["event_id"],)).fetchone()[0])
        self.assertEqual(st_ev_db, "completed")

        # Expiry marking
        self._conn().execute(
            "INSERT OR REPLACE INTO world_events (event_id, title, kind, location_id, status, expires_at, started_at) VALUES ('ev_exp_test', '测试过期小事件', 'flavor', 'vil:park', 'open', ?, ?)",
            (t_ev - 10, t_ev - 3600),
        )
        active_ids = [e["event_id"] for e in self.we.get_active_events(now=t_ev)]
        self.assertNotIn("ev_exp_test", active_ids)
        self.assertEqual(str(self._conn().execute("SELECT status FROM world_events WHERE event_id='ev_exp_test'").fetchone()[0]), "expired")

        # Wrong-location join_event rejected
        self._conn().execute(
            "INSERT OR REPLACE INTO world_events (event_id, title, kind, location_id, status, expires_at, started_at, reward_rule_json) VALUES ('ev_far_test', '远方海滩活动', 'flavor', 'vil:pier', 'open', ?, ?, '{}')",
            (t_ev + 3600, t_ev),
        )
        st_cur = self.we.get_state()
        if st_cur["location_id"] != "vil:pier":
            ok_wrong, _ = self.we.join_event("ev_far_test", now=t_ev)
            self.assertFalse(ok_wrong)

    # ------------------------------------------------------------------
    # 9. Snapshot JSON serializability & contract keys
    # ------------------------------------------------------------------

    def test_09_world_snapshot_json_serializable_and_keys(self):
        t1 = self._goto_arrive("海风公园", self.t0)
        snap = self.we.get_world_snapshot(now=t1 + 10)
        s = json.dumps(snap, ensure_ascii=False)
        self.assertIsInstance(s, str)

        expected_keys = {
            "state", "wallet", "recent_ledger", "plots", "crops", "npcs",
            "locations", "shops", "daily_brief", "active_events", "sell_preview",
            "currency", "village_name",
        }
        self.assertTrue(expected_keys.issubset(set(snap.keys())))
        self.assertEqual(snap["currency"], "星贝")
        self.assertEqual(snap["village_name"], "星湾小镇")
        self.assertEqual(snap["currency"], CURRENCY_NAME)
        self.assertEqual(snap["village_name"], VILLAGE_NAME)
        self.assertEqual(len(snap["locations"]), 8)
        self.assertEqual(len(snap["crops"]), 5)
        self.assertEqual(len(snap["plots"]), 6)
        self.assertEqual(len(snap["npcs"]), 8)
        self.assertEqual(len(snap["shops"]), 6)

        for c in snap["crops"]:
            for k in ("crop_key", "name", "seed_sku", "seed_name", "grow_hours", "yield_count", "seed_price", "harvest_item_def_id", "harvest_name"):
                self.assertIn(k, c)
            self.assertIsInstance(c["grow_hours"], float)
        for p in snap["plots"]:
            self.assertTrue(0.0 <= p["progress"] <= 1.0)
            self.assertGreaterEqual(p["ready_in_sec"], 0)
        loc_park = next(l for l in snap["locations"] if l["location_id"] == "vil:park")
        self.assertTrue(loc_park["is_current"])
        for k in ("location_id", "name", "short", "desc", "adj", "npc_ids", "shop_ids", "active_events", "ripe_plots", "is_current"):
            self.assertIn(k, loc_park)

        # Describe current place includes rich context and zero psych percentages
        desc = self.we.describe_current_place(now=t1 + 20)
        self.assertIn("海风公园", desc)
        self.assertIn("npc_", desc)
        self.assertIn("vil:", desc)
        self.assertNotIn("%", desc)

        # Nonexistent shop returns {}
        self.assertEqual(self.we.list_shop("not_exist", now=t1), {})


if __name__ == "__main__":
    unittest.main()

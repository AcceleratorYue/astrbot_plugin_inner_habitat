"""P2 Web API & WebUI offline gate tests (zero LLM, zero network, temporary SQLite only)."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from core.world_engine import VILLAGE_LOCATIONS  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
import plugin_api.web_api as web_api_mod  # noqa: E402


P2_ACTIONS = {
    "world_go_to",
    "world_return_home",
    "world_plot_water",
    "world_plot_harvest",
    "world_shop_buy",
    "world_shop_sell",
    "world_utility_use",
    "world_allowance_set",
    "world_wallet_adjust",
    "world_event_admin",
}

FROZEN_SNAPSHOT_KEYS = {
    "state",
    "wallet",
    "recent_ledger",
    "plots",
    "crops",
    "npcs",
    "locations",
    "shops",
    "daily_brief",
    "active_events",
    "sell_preview",
    "currency",
    "village_name",
}

SHOP_IDS = ("shop_grocery", "shop_seed", "shop_daily", "shop_curio", "shop_fishery", "shop_teahouse")


def _sample_snapshot(now: float | None = None) -> dict:
    now_ts = float(now if now is not None else time.time())
    npcs = []
    locations = []
    for lid, meta in VILLAGE_LOCATIONS.items():
        locations.append(
            {
                "location_id": lid,
                "name": meta["name"],
                "short": meta["short"],
                "desc": meta["desc"],
                "adj": list(meta["adj"].keys()),
                "npc_ids": [],
                "shop_ids": [],
                "active_events": [],
                "ripe_plots": 1 if lid == "vil:farm" else 0,
                "is_current": lid == "vil:plaza",
            }
        )
    shops = [
        {"shop_id": sid, "name": f"测试店铺{idx + 1}", "location_id": "vil:market", "shop_kind": "grocery", "npc_owner_id": ""}
        for idx, sid in enumerate(SHOP_IDS)
    ]
    npcs.append(
        {
            "npc_id": "npc_xiaoman",
            "name": "小满",
            "role_title": "邮差少女",
            "location_id": "vil:plaza",
            "shop_id": "",
            "here_now": True,
            "rel_stage_label": "熟悉",
        }
    )
    return {
        "state": {
            "layer": "village",
            "location_id": "vil:plaza",
            "location_name": "海湾小广场",
            "region_label": "星湾小镇",
            "in_transit": False,
            "in_transit_until": 0.0,
            "transit_from_name": "",
            "transit_target": {},
        },
        "wallet": {
            "balance": 240,
            "allowance_daily": 120,
            "last_allowance_date": "2026-12-26",
            "total_earned": 240,
            "total_spent": 0,
        },
        "recent_ledger": [
            {
                "id": 1,
                "ts": now_ts - 60,
                "delta": 120,
                "kind": "allowance",
                "item_name": "今日零花钱到账",
                "counterparty": "",
                "balance_after": 240,
                "note": "每日津贴",
            }
        ],
        "plots": [
            {"plot_index": i, "stage": "ripe" if i == 0 else "empty", "crop_name": "草莓" if i == 0 else "", "progress": 1.0 if i == 0 else 0.0, "ready_in_sec": 0, "quality": 1.0}
            for i in range(6)
        ],
        "crops": [{"name": "草莓", "seed_price": 30, "grow_hours": 6, "harvest_portions": 4}],
        "npcs": npcs,
        "locations": locations,
        "shops": shops,
        "daily_brief": {
            "brief_date": "2026-12-26",
            "theme_text": "海风轻柔的集市日",
            "summary": {
                "buy_interest": {"tag": "drink", "label": "热茶饮品收购热潮", "mult": 1.25},
                "deals": [],
                "location_flavors": {"vil:plaza": "广场上新挂了风铃"},
                "npc_notes": {},
            },
        },
        "active_events": [],
        "sell_preview": [],
        "currency": "星贝",
        "village_name": "星湾小镇",
    }


class _DummyContext:
    def __init__(self) -> None:
        self.registered: list[tuple] = []

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered.append((route, handler, list(methods), desc))


class TestV28P2WebApiAndUi(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p2_web_")
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.ready_calls = 0

        def _ensure_ready() -> None:
            self.ready_calls += 1

        self.context = _DummyContext()
        self.plugin = SimpleNamespace(
            _store=self.store,
            _config={"admin_qq": "2394211873", "economy_daily_allowance": 120},
            context=self.context,
            _ensure_ready=_ensure_ready,
        )
        self.api = HabitatWebApi(self.plugin)
        self.engine = self.store.world_engine()

    def tearDown(self) -> None:
        self.store.close()
        self.td.cleanup()

    def _insert_item(
        self,
        *,
        item_id: str,
        event_id: str,
        name: str,
        location: str,
        props: dict,
        affordances: list[str],
        item_key: str = "custom_item",
    ) -> None:
        now_ts = time.time()
        with self.store._lock:
            conn = self.store._connect()
            conn.execute(
                "INSERT OR IGNORE INTO space_events (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier, item_key, display_name, payload_json, idempotency_key) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (event_id, now_ts, "feed", "u_test", "测试管理员", "umo_test", "admin", item_key, name, "{}", f"idem:{event_id}"),
            )
            conn.execute(
                "INSERT OR REPLACE INTO items_state (item_id, event_id, item_key, display_name, sender_id, sender_name, source_scope, received_at, physical_props_json, affordances_json, location, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    item_id,
                    event_id,
                    item_key,
                    name,
                    "u_test",
                    "测试管理员",
                    "private",
                    now_ts,
                    json.dumps(props, ensure_ascii=False),
                    json.dumps(affordances, ensure_ascii=False),
                    location,
                    "unseen",
                    now_ts,
                ),
            )

    def _patch_snapshot_methods(self, snap: dict | None = None):
        snap_obj = snap if snap is not None else _sample_snapshot()

        def _list_shop(shop_id: str, now=None) -> dict:
            return {
                "shop_id": shop_id,
                "name": f"店铺-{shop_id}",
                "location_id": "vil:market",
                "buy_interest": None,
                "items": [
                    {"sku": f"{shop_id}_item1", "display_name": "柠檬热茶", "unit_price": 40, "effective_price": 36, "discount": 0.9, "stock": -1, "category": "drink"}
                ],
            }

        p1 = patch.object(self.engine, "get_world_snapshot", return_value=snap_obj, create=True)
        p2 = patch.object(self.engine, "list_shop", side_effect=_list_shop, create=True)
        return p1, p2

    def test_01_world_route_registered_and_get_world_response(self) -> None:
        fake_web = SimpleNamespace(
            request=SimpleNamespace(query={}),
            json_response=lambda payload: payload,
        )
        with patch.object(web_api_mod, "astrbot_web", fake_web):
            self.api.register()
            route_paths = [r[0] for r in self.context.registered]
            self.assertIn("/astrbot_plugin_inner_habitat/world", route_paths)
            world_reg = [r for r in self.context.registered if r[0] == "/astrbot_plugin_inner_habitat/world"][0]
            self.assertEqual(world_reg[2], ["GET"])

            p1, p2 = self._patch_snapshot_methods()
            with p1, p2:
                res = asyncio.run(self.api.get_world())
            self.assertEqual(res["status"], "ok")
            self.assertTrue(res["data"]["ok"])
            self.assertEqual(res["data"]["world"]["wallet"]["balance"], 240)

    def test_02_build_world_payload_shops_bag_and_store_none(self) -> None:
        self._insert_item(
            item_id="it_bag_cookie",
            event_id="ev_bag_cookie",
            name="手作海盐饼干",
            location="bag",
            props={"namespace_id": "food:cookie", "servings_total": 4, "servings_remaining": 3},
            affordances=["eat"],
        )
        self._insert_item(
            item_id="it_desk_umbrella",
            event_id="ev_desk_umbrella",
            name="晴雨两用伞",
            location="desk",
            props={
                "namespace_id": "util:rain_shield",
                "servings_total": 1,
                "servings_remaining": 1,
                "utility_uses_remaining": 17,
                "utility_profile": {
                    "kind": "rain_shield",
                    "consumable_type": "durability",
                    "uses_total": 20,
                    "scene_tags": ["rain", "sun_exposure"],
                },
            },
            affordances=["use", "inspect"],
        )
        self._insert_item(
            item_id="it_desk_apple",
            event_id="ev_desk_apple",
            name="普通苹果",
            location="desk",
            props={"namespace_id": "food:apple", "servings_remaining": 1},
            affordances=["eat"],
        )
        self._insert_item(
            item_id="it_pantry_milk",
            event_id="ev_pantry_milk",
            name="冰箱鲜奶",
            location="pantry",
            props={"namespace_id": "food:milk", "servings_remaining": 2},
            affordances=["drink"],
        )

        p1, p2 = self._patch_snapshot_methods()
        with p1, p2:
            payload = self.api.build_world_payload()
        self.assertTrue(payload["ok"])
        self.assertTrue(FROZEN_SNAPSHOT_KEYS.issubset(set(payload["world"].keys())))
        self.assertEqual(set(payload["shop_details"].keys()), set(SHOP_IDS))
        for sid in SHOP_IDS:
            self.assertEqual(payload["shop_details"][sid]["shop_id"], sid)
            self.assertIsInstance(payload["shop_details"][sid]["items"], list)

        bag_by_id = {b["item_id"]: b for b in payload["bag_items"]}
        self.assertIn("it_bag_cookie", bag_by_id)
        self.assertIn("it_desk_umbrella", bag_by_id)
        self.assertNotIn("it_desk_apple", bag_by_id, "Desk non-utility food should not be forced into utility/bag list")
        self.assertNotIn("it_pantry_milk", bag_by_id)
        umb = bag_by_id["it_desk_umbrella"]
        for key in ("item_id", "event_id", "display_name", "location", "servings_remaining", "namespace_id", "utility_profile", "affordances"):
            self.assertIn(key, umb)
        self.assertEqual(umb["uses_remaining"], 17)
        self.assertEqual(umb["namespace_id"], "util:rain_shield")
        # Whole payload must be strictly JSON serializable.
        json.dumps(payload, ensure_ascii=False)

        none_plugin = SimpleNamespace(_store=None, _ensure_ready=lambda: None)
        none_api = HabitatWebApi(none_plugin)
        empty = none_api.build_world_payload()
        self.assertFalse(empty["ok"])
        self.assertIn("message", empty)

    def test_03_real_store_world_seed_and_live_snapshot_when_ready(self) -> None:
        self.assertIsNotNone(self.engine)
        self.assertIs(self.store.world_engine(), self.engine)
        with self.store._lock:
            conn = self.store._connect()
            shops_cnt = int(conn.execute("SELECT COUNT(*) FROM world_shops").fetchone()[0])
            plots_cnt = int(conn.execute("SELECT COUNT(*) FROM world_plots").fetchone()[0])
            wallet_row = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
        self.assertEqual(shops_cnt, 6)
        self.assertEqual(plots_cnt, 6)
        self.assertIsNotNone(wallet_row)

        # Once p2-core methods are present in the checkout, also exercise the real engine snapshot directly.
        if hasattr(self.engine, "get_world_snapshot"):
            payload = self.api.build_world_payload()
            self.assertTrue(payload["ok"], payload.get("message"))
            self.assertTrue(FROZEN_SNAPSHOT_KEYS.issubset(set(payload["world"].keys())))
            self.assertEqual(len(payload["shop_details"]), 6)
            json.dumps(payload, ensure_ascii=False)

    def test_04_execute_action_routes_nine_engine_and_utility_actions(self) -> None:
        cases = [
            ("world_go_to", {"action": "world_go_to", "target": "vil:beach"}, self.engine, "go_to", ("vil:beach",), {}),
            ("world_go_to_loc_kw", {"action": "world_go_to", "location_id": "vil:park"}, self.engine, "go_to", ("vil:park",), {}),
            ("world_return_home", {"action": "world_return_home"}, self.engine, "go_to", ("home",), {}),
            ("world_plot_water", {"action": "world_plot_water", "plot_index": "3"}, self.engine, "water", (3,), {}),
            ("world_plot_harvest", {"action": "world_plot_harvest", "plot_index": 0}, self.engine, "harvest", (0,), {}),
            ("world_shop_buy", {"action": "world_shop_buy", "sku": "sku_tea", "shop_id": "shop_teahouse", "count": "2"}, self.engine, "buy", ("sku_tea",), {"shop_id": "shop_teahouse", "count": 2}),
            ("world_shop_sell", {"action": "world_shop_sell", "target_event_id": "ev_1", "portions": "2"}, self.engine, "sell", ("ev_1",), {"portions": 2}),
            ("world_shop_sell_item_fallback", {"action": "world_shop_sell", "item_id": "it_9"}, self.engine, "sell", ("it_9",), {"portions": 1}),
            ("world_utility_use", {"action": "world_utility_use", "target_event_id": "ev_umb"}, self.store, "use_utility_item", ("ev_umb",), {"note": "WebUI 使用"}),
            ("world_allowance_set", {"action": "world_allowance_set", "allowance_daily": "180"}, self.engine, "set_allowance", (180,), {}),
            ("world_wallet_adjust", {"action": "world_wallet_adjust", "delta": "-25", "reason": "修伞支出"}, self.engine, "adjust_wallet", (-25, "修伞支出"), {}),
        ]
        for label, payload, target_obj, method_name, exp_args, exp_kwargs in cases:
            with self.subTest(case=label):
                before_ready = self.ready_calls
                fake_ret = (True, f"handled:{label}")
                with patch.object(target_obj, method_name, return_value=fake_ret, create=True) as m:
                    ok, msg, data = asyncio.run(self.api.execute_action(dict(payload)))
                    self.assertTrue(ok, msg)
                    self.assertEqual(msg, f"handled:{label}")
                    self.assertEqual(data, {"action": payload["action"]})
                    m.assert_called_once_with(*exp_args, **exp_kwargs)
                self.assertGreater(self.ready_calls, before_ready, "_ensure_ready must run (no bypass of plugin gate)")

        # False results from engine must be returned faithfully (not turned into success).
        with patch.object(self.engine, "go_to", return_value=(False, "路上还需要一点时间"), create=True):
            ok_f, msg_f, data_f = asyncio.run(self.api.execute_action({"action": "world_go_to", "target": "vil:pier"}))
        self.assertFalse(ok_f)
        self.assertIn("时间", msg_f)
        self.assertEqual(data_f["action"], "world_go_to")

        # Missing store / engine must fail gracefully rather than raising AttributeError.
        no_store_api = HabitatWebApi(SimpleNamespace(_store=None, _ensure_ready=lambda: None))
        ok_ns, msg_ns, _ = asyncio.run(no_store_api.execute_action({"action": "world_go_to", "target": "vil:park"}))
        self.assertFalse(ok_ns)
        self.assertTrue(msg_ns)

    def test_05_world_event_admin_sql_insert_and_limits(self) -> None:
        long_title = "潮" * 60
        long_narrative = "海风把贝壳吹到了广场上。" * 40
        ok, msg, data = asyncio.run(
            self.api.execute_action(
                {
                    "action": "world_event_admin",
                    "title": long_title,
                    "location_id": "vil:beach",
                    "narrative_md": long_narrative,
                }
            )
        )
        self.assertTrue(ok, msg)
        eid = data["event_id"]
        self.assertTrue(eid.startswith("wevent"))
        with self.store._lock:
            row = self.store._connect().execute("SELECT * FROM world_events WHERE event_id=?", (eid,)).fetchone()
        self.assertIsNotNone(row)
        self.assertLessEqual(len(row["title"]), 40)
        self.assertGreater(len(row["title"]), 0)
        self.assertLessEqual(len(row["narrative_md"]), 200)
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["kind"], "flavor")
        self.assertEqual(row["location_id"], "vil:beach")
        self.assertEqual(row["created_by"], "admin")
        self.assertAlmostEqual(float(row["expires_at"]) - float(row["started_at"]), 6 * 3600, delta=2.0)
        self.assertEqual(float(row["resolved_at"]), 0.0)

        # Defaults & invalid location fallback.
        ok2, _, data2 = asyncio.run(self.api.execute_action({"action": "world_event_admin", "location_id": "nowhere:xyz"}))
        self.assertTrue(ok2)
        with self.store._lock:
            row2 = self.store._connect().execute("SELECT * FROM world_events WHERE event_id=?", (data2["event_id"],)).fetchone()
        self.assertEqual(row2["location_id"], "vil:plaza")
        self.assertTrue(row2["title"])

    def test_06_action_parity_and_frontend_ui_markers(self) -> None:
        web_py = (PLUGIN_ROOT / "plugin_api" / "web_api.py").read_text(encoding="utf-8")
        app_js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")

        backend_if = set(re.findall(r'if action == "([^"]+)"', web_py))
        backend_all_eq = set(re.findall(r'action\s*==\s*"([^"]+)"', web_py))
        frontend = set(re.findall(r'action:\s*"([^"]+)"', app_js))

        self.assertEqual(backend_all_eq, backend_if, "Use canonical `if action == \"...\"` branches for parity scan")
        self.assertEqual(backend_if - frontend, set(), f"Backend actions missing from app.js: {sorted(backend_if - frontend)}")
        self.assertTrue(P2_ACTIONS.issubset(backend_if))
        self.assertTrue(P2_ACTIONS.issubset(frontend))
        for act in sorted(P2_ACTIONS):
            self.assertIn(f'action: "{act}"', app_js)

        for marker in (
            "hud-world-loc",
            "hud-world-money",
            "town-map-layer",
            "world-view-switcher",
            'data-wview="home"',
            'data-wview="town"',
            "town-actor-sprite",
            "./assets/xinglan_chibi_idle.png",
            'class="town-node',
            "data-loc=",
            "TOWN_POS",
            "apiGet(\"world\")",
            "shop_details",
            "bag_items",
            "in_transit",
            "world_overview",
            "world_wallet",
            "world_farm",
            "world_shop",
            "world_bag",
            "data-world-go",
        ):
            self.assertIn(marker, app_js, f"Missing UI marker in app.js: {marker}")

        for coord in ([490, 330], [240, 180], [250, 480], [760, 160], [650, 340], [430, 225], [745, 95], [790, 505]):
            self.assertIn(f"[{coord[0]}, {coord[1]}]", app_js)

        for css_sel in (".town-map-layer", ".town-node-card", ".town-road", ".world-drawer-tabs", "town-view-active"):
            self.assertIn(css_sel, css)

    def test_07_node_syntax_check_if_available(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node executable not installed; skipped JS syntax subprocess check")
        proc = subprocess.run(
            [node, "--check", str(PLUGIN_ROOT / "views" / "habitatConsole" / "app.js")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"node --check failed:\n{proc.stdout}\n{proc.stderr}")

    def test_08_lf_line_endings_preserved(self) -> None:
        for rel in ("plugin_api/web_api.py", "views/habitatConsole/app.js", "views/habitatConsole/styles.css"):
            raw = (PLUGIN_ROOT / rel).read_bytes()
            self.assertEqual(raw.count(b"\r\n"), 0, f"{rel} must keep LF line endings")


if __name__ == "__main__":
    unittest.main(verbosity=2)

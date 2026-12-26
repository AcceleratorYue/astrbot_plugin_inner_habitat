"""P2 stage tests: world_explore / world_market tools, /habitat world, %去哪了 and autonomous hints.

100% offline: zero real LLM API calls, zero non-loopback sockets.
Tests for SpaceToolsService / nl_interaction / main use lightweight fake engines with canned
contract-shaped payloads so they do not depend on p2-core's parallel implementation progress.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from astrbot.api.event import filter as astro_filter  # noqa: E402

from astrbot_plugin_inner_habitat import main as ih_main  # noqa: E402
from astrbot_plugin_inner_habitat.core.autonomous_loop import (  # noqa: E402
    build_autonomous_prompt,
    detect_endogenous_impulses,
)
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # noqa: E402
from astrbot_plugin_inner_habitat.core.nl_interaction import handle_percent_command  # noqa: E402
from astrbot_plugin_inner_habitat.core.space_gm import SpaceGM  # noqa: E402
from astrbot_plugin_inner_habitat.tools.habitat_tools import SpaceToolsService  # noqa: E402


def _today_str() -> str:
    return datetime.fromtimestamp(time.time()).strftime("%Y-%m-%d")


class FakeWorldEngine:
    """Contract-shaped fake WorldEngine that records calls."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {
            "layer": "home",
            "location_id": "home:room",
            "location_name": "海畔阁楼",
            "region_label": "星海湾",
            "in_transit": False,
            "in_transit_until": 0.0,
            "transit_target": {},
            "arrived_at": time.time() - 7200.0,
            "weather_json": {"weather_zh": "晴"},
        }
        self.wallet: dict[str, Any] = {
            "balance": 286,
            "allowance_daily": 120,
            "last_allowance_date": _today_str(),
        }
        self.ledger: list[dict[str, Any]] = [
            {
                "ts": time.time() - i * 600,
                "delta": -15 if i % 2 else 120,
                "kind": "buy" if i % 2 else "allowance",
                "item_name": "热可可" if i % 2 else "今日零花钱",
                "counterparty": "shop_teahouse",
                "balance_after": 286,
                "note": "示例账目",
            }
            for i in range(12)
        ]
        self.plots: list[dict[str, Any]] = [
            {"plot_index": 0, "stage": "grow", "crop_name": "番茄", "progress": 0.7, "ready_in_sec": 3600.0, "quality": 1.0},
            {"plot_index": 1, "stage": "empty", "crop_name": "", "progress": 0.0, "ready_in_sec": 0.0, "quality": 1.0},
            {"plot_index": 2, "stage": "ripe", "crop_name": "小白菜", "progress": 1.0, "ready_in_sec": 0.0, "quality": 1.1},
            {"plot_index": 3, "stage": "sprout", "crop_name": "薄荷", "progress": 0.3, "ready_in_sec": 7200.0, "quality": 1.0},
            {"plot_index": 4, "stage": "seed", "crop_name": "草莓", "progress": 0.1, "ready_in_sec": 9000.0, "quality": 1.0},
            {"plot_index": 5, "stage": "empty", "crop_name": "", "progress": 0.0, "ready_in_sec": 0.0, "quality": 1.0},
        ]
        self.crops: list[dict[str, Any]] = [
            {"name": "小白菜", "seed_name": "小白菜种子", "seed_price": 8, "grow_hours": 3.0, "yield_count": 4},
            {"name": "薄荷", "seed_name": "薄荷种子", "seed_price": 12, "grow_hours": 4.0, "yield_count": 4},
            {"name": "番茄", "seed_name": "番茄苗", "seed_price": 15, "grow_hours": 7.0, "yield_count": 5},
            {"name": "草莓", "seed_name": "草莓苗", "seed_price": 18, "grow_hours": 10.0, "yield_count": 4},
        ]
        self.shops: list[dict[str, Any]] = [
            {"shop_id": "shop_grocery", "name": "林姐杂货食材铺", "location_id": "vil:market", "shop_kind": "grocery", "npc_owner_id": "npc_linjie"},
            {"shop_id": "shop_seed", "name": "禾婶种子园艺铺", "location_id": "vil:farm", "shop_kind": "seed", "npc_owner_id": "npc_heshen"},
            {"shop_id": "shop_daily", "name": "日用百货小铺", "location_id": "vil:market", "shop_kind": "daily", "npc_owner_id": "npc_linjie"},
            {"shop_id": "shop_curio", "name": "旧物寄卖行", "location_id": "vil:market", "shop_kind": "curio", "npc_owner_id": "npc_jiuwu"},
            {"shop_id": "shop_fishery", "name": "海伯水产摊", "location_id": "vil:pier", "shop_kind": "fishery", "npc_owner_id": "npc_haibo"},
            {"shop_id": "shop_teahouse", "name": "苏姨茶咖屋", "location_id": "vil:teahouse", "shop_kind": "teahouse", "npc_owner_id": "npc_suyi"},
        ]
        self.shops_here_list: list[dict[str, Any]] = [self.shops[2]]
        self.shop_items_map: dict[str, list[dict[str, Any]]] = {
            "shop_daily": [
                {"sku": "util_umbrella", "display_name": "折叠雨伞", "unit_price": 45, "effective_price": 36, "discount": 0.8, "stock": 4},
                {"sku": "util_thermos", "display_name": "保温杯", "unit_price": 55, "effective_price": 55, "discount": 1.0, "stock": -1},
                {"sku": "util_warmer", "display_name": "暖手宝", "unit_price": 28, "effective_price": 28, "discount": 1.0, "stock": 10},
            ],
            "shop_grocery": [
                {"sku": "food_milk", "display_name": "鲜牛奶", "unit_price": 12, "effective_price": 12, "discount": 1.0, "stock": -1},
            ],
            "shop_seed": [
                {"sku": "seed_cabbage", "display_name": "小白菜种子", "unit_price": 8, "effective_price": 8, "discount": 1.0, "stock": -1},
            ],
        }
        self.npcs: list[dict[str, Any]] = [
            {"npc_id": "npc_linjie", "name": "林姐", "role_title": "杂货铺老板", "location_id": "vil:market", "here_now": False, "rel_stage_label": "初识", "shop_id": "shop_grocery"},
            {"npc_id": "npc_haibo", "name": "海伯", "role_title": "老渔夫", "location_id": "vil:beach", "here_now": True, "rel_stage_label": "熟络", "shop_id": "shop_fishery"},
        ]
        self.active_events: list[dict[str, Any]] = [
            {
                "event_id": "ev_001",
                "title": "海滩退潮捡贝壳",
                "location_id": "vil:beach",
                "narrative_md": "潮水退下去露出一大片湿沙，贝壳闪闪发亮。" * 5,
                "status": "open",
                "expires_at": time.time() + 3600,
            }
        ]
        self.sell_items: list[dict[str, Any]] = [
            {"item_id": "it_1", "event_id": "ev_sell_1", "display_name": "自制草莓果酱", "servings_remaining": 3, "unit_price": 20, "reason": "林姐今天收甜点", "is_gift_item": False},
            {"item_id": "it_2", "event_id": "ev_sell_2", "display_name": "朋友送的曲奇", "servings_remaining": 1, "unit_price": 15, "reason": "手作甜点", "is_gift_item": True},
        ]
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _rec(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    def called(self, name: str) -> list[tuple[Any, ...]]:
        return [c[1] for c in self.calls if c[0] == name]

    def resolve_location_ref(self, ref: str) -> str | None:
        return ref

    def go_to(self, target: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("go_to", target, now=now)
        return True, f"行程已安排：前往 {target}，大约走一小段路就到。"

    def describe_current_place(self, now: float | None = None) -> str:
        self._rec("describe_current_place")
        if self.state["layer"] == "home":
            return "你正待在温暖的阁楼小屋里，窗外海风吹着。"
        return f"这里是{self.state['location_name']}，海风咸咸的，阳光明媚。"

    def list_plots(self, now: float | None = None) -> list[dict[str, Any]]:
        self._rec("list_plots", now=now)
        return [dict(p) for p in self.plots]

    def list_crops(self) -> list[dict[str, Any]]:
        return [dict(c) for c in self.crops]

    def plant(self, plot_index: int, seed_name: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("plant", plot_index, seed_name, now=now)
        return True, f"已在第 {plot_index} 畦播下「{seed_name}」。"

    def water(self, plot_index: int, now: float | None = None) -> tuple[bool, str]:
        self._rec("water", plot_index, now=now)
        return True, f"第 {plot_index} 畦浇透水了，泥土润润的。"

    def harvest(self, plot_index: int, now: float | None = None) -> tuple[bool, str]:
        self._rec("harvest", plot_index, now=now)
        return True, f"第 {plot_index} 畦收了一篮新鲜菜。"

    def gather(self, now: float | None = None) -> tuple[bool, str]:
        self._rec("gather", now=now)
        return True, "你在附近转了转，捡到几枚漂亮的海玻璃。"

    def fish(self, now: float | None = None) -> tuple[bool, str]:
        self._rec("fish", now=now)
        return True, "你把鱼线远远抛了出去，浮漂轻轻晃着，等鱼上钩吧。"

    def list_shops_all(self) -> list[dict[str, Any]]:
        return [dict(s) for s in self.shops]

    def shops_here(self) -> list[dict[str, Any]]:
        return [dict(s) for s in self.shops_here_list]

    def list_shop(self, shop_id: str, now: float | None = None) -> dict[str, Any]:
        self._rec("list_shop", shop_id)
        sh = next((s for s in self.shops if s["shop_id"] == shop_id), {"shop_id": shop_id, "name": shop_id, "location_id": "vil:market"})
        items = self.shop_items_map.get(shop_id, self.shop_items_map["shop_daily"])
        return {
            "shop_id": shop_id,
            "name": sh["name"],
            "location_id": sh["location_id"],
            "buy_interest": {"label": "今日手作曲奇与甜点热销", "mult": 1.2},
            "items": [dict(i) for i in items],
        }

    def buy(self, sku: str, shop_id: str = "", count: int = 1, now: float | None = None) -> tuple[bool, str]:
        self._rec("buy", sku, shop_id=shop_id, count=count, now=now)
        return True, f"买好了 {count} 份 {sku}，已经收进随身包里。"

    def sell_list_preview(self, limit: int = 40, now: float | None = None) -> list[dict[str, Any]]:
        self._rec("sell_list_preview", limit)
        return [dict(i) for i in self.sell_items[:limit]]

    def sell(self, target: str, portions: int = 1, now: float | None = None) -> tuple[bool, str]:
        self._rec("sell", target, portions=portions)
        return True, f"卖掉 {portions} 份 {target}，赚到了一些星贝。"

    def adjust_wallet(self, delta: int, reason: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("adjust_wallet", delta, reason)
        self.wallet["balance"] += int(delta)
        return True, f"已调整 {delta:+d} 星贝（{reason}），现在余额 {self.wallet['balance']} 星贝。"

    def set_allowance(self, amount: int) -> tuple[bool, str]:
        self._rec("set_allowance", amount)
        self.wallet["allowance_daily"] = int(amount)
        return True, f"每日零花钱额度已改为 {amount} 星贝。"

    def get_wallet(self, now: float | None = None) -> dict[str, Any]:
        return dict(self.wallet)

    def list_ledger(self, limit: int = 20) -> list[dict[str, Any]]:
        return [dict(r) for r in self.ledger[:limit]]

    def get_active_events(self, now: float | None = None) -> list[dict[str, Any]]:
        return [dict(e) for e in self.active_events]

    def join_event(self, event_id: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("join_event", event_id)
        return True, f"你参与了事件 {event_id}，玩得挺开心。"

    def talk_npc(self, npc_id: str, message: str, gift_event_id: str = "", now: float | None = None) -> tuple[bool, str]:
        self._rec("talk_npc", npc_id, message, gift_event_id=gift_event_id)
        return True, f"（{npc_id} 笑着回应）「{message}」——今天海风真舒服呀。"

    def list_npcs(self, now: float | None = None) -> list[dict[str, Any]]:
        return [dict(n) for n in self.npcs]

    def get_state(self) -> dict[str, Any]:
        return dict(self.state)


class FakeStore:
    def __init__(self, we: FakeWorldEngine) -> None:
        self._we = we
        self._lock = None

    def world_engine(self) -> FakeWorldEngine:
        return self._we


def _make_tools_svc(we: FakeWorldEngine) -> SpaceToolsService:
    return SpaceToolsService(FakeStore(we), space_gm=None)  # type: ignore[arg-type]


class TestP2WorldExploreTool(unittest.TestCase):
    def test_invalid_action_lists_options(self):
        svc = _make_tools_svc(FakeWorldEngine())
        out = svc.world_explore(action="fly_to_moon")
        self.assertIn("fly_to_moon", out)
        for k in ("look", "go_to", "talk", "gather", "fish", "join_event"):
            self.assertIn(k, out)

    def test_look_and_stroll(self):
        we = FakeWorldEngine()
        we.state["layer"] = "village"
        we.state["location_name"] = "月汐海滩"
        svc = _make_tools_svc(we)
        look = svc.world_explore(action=" LOOK ")
        self.assertIn("月汐海滩", look)
        self.assertIn("海伯", look)  # here_now NPC listed

        stroll = svc.world_explore(action="stroll")
        self.assertIn("月汐海滩", stroll)
        self.assertGreater(len(stroll), len("这里是月汐海滩，海风咸咸的，阳光明媚。"))

        we_home = FakeWorldEngine()
        svc_home = _make_tools_svc(we_home)
        s_home = svc_home.world_explore(action="stroll")
        self.assertIn("先到小镇户外再慢慢散步吧", s_home)

    def test_go_to_fallback_and_return_home_and_portal(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        out = svc.world_explore(action="go_to", location_id="月汐海滩")
        self.assertIn("月汐海滩", out)
        self.assertEqual(we.called("go_to")[-1][0], "月汐海滩")

        # 模型把地点填进 npc_id
        svc.world_explore(action="go_to", npc_id="vil:beach")
        self.assertEqual(we.called("go_to")[-1][0], "vil:beach")

        # 模型把地点填进 message
        svc.world_explore(action="go_to", message="海风公园")
        self.assertEqual(we.called("go_to")[-1][0], "海风公园")

        before = len(we.called("go_to"))
        hint = svc.world_explore(action="go_to")
        self.assertIn("location_id", hint)
        self.assertEqual(len(we.called("go_to")), before)

        home_out = svc.world_explore(action="return_home")
        self.assertEqual(we.called("go_to")[-1][0], "home")
        self.assertIn("home", home_out)

        portal = svc.world_explore(action="portal_travel")
        self.assertIn("次元传送门的真实地理坐标校准还在最后调试中", portal)
        self.assertIn("星湾小镇", portal)

    def test_gather_fish_talk_and_join_event(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        self.assertIn("海玻璃", svc.world_explore(action="gather"))
        self.assertIn("鱼线", svc.world_explore(action="fish"))

        out = svc.world_explore(action="talk", npc_id="npc_linjie", message="今天有什么新鲜货？")
        self.assertIn("npc_linjie", out)
        args, kw = [c for c in we.calls if c[0] == "talk_npc"][-1][1:]
        self.assertEqual(args[:2], ("npc_linjie", "今天有什么新鲜货？"))
        self.assertIn("gift_event_id", kw)

        # message 为空且 npc_id 像自然问候 -> 提示用法且不调用 talk_npc
        before = len(we.called("talk_npc"))
        hint = svc.world_explore(action="talk", npc_id="今天天气真好呀")
        self.assertIn("message", hint)
        self.assertEqual(len(we.called("talk_npc")), before)

        # join_event 空 event_id 且只有一个活跃事件 -> 自动取第一个
        ev_out = svc.world_explore(action="join_event")
        self.assertEqual(we.called("join_event")[-1][0], "ev_001")
        self.assertIn("ev_001", ev_out)


class TestP2WorldMarketTool(unittest.TestCase):
    def test_invalid_action_and_list_plots(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        bad = svc.world_market(action="unknown_xyz")
        self.assertIn("list_plots", bad)
        self.assertIn("buy", bad)

        out = svc.world_market(action="list_plots")
        for label in ("空地", "种子", "发芽", "生长中", "成熟可收"):
            self.assertIn(label, out)
        self.assertIn("plot_index=1", out)
        self.assertIn("小白菜种子", out)
        self.assertIn("8 星贝", out)
        self.assertIn("收获", out)  # harvest hint for ripe

    def test_plant_water_harvest_auto_index(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        # plot 0 is grow, plot 1 is first empty -> auto-plant chooses plot 1
        out = svc.world_market(action="plant", plot_index=-1, seed_name="草莓苗")
        self.assertIn("第 1 畦", out)
        self.assertEqual(we.called("plant")[-1][:2], (1, "草莓苗"))

        # explicit plot
        svc.world_market(action="plant", plot_index=5, seed_name="薄荷种子")
        self.assertEqual(we.called("plant")[-1][:2], (5, "薄荷种子"))

        # water all non-empty non-ripe -> plots 0, 3, 4
        before_water = len(we.called("water"))
        w_out = svc.world_market(action="water", plot_index=-1)
        watered = [c[0] for c in we.called("water")[before_water:]]
        self.assertEqual(watered, [0, 3, 4])
        self.assertIn("浇了一遍水", w_out)

        # harvest all ripe -> plot 2 only
        h_out = svc.world_market(action="harvest", plot_index=-1)
        self.assertEqual(we.called("harvest")[-1][0], 2)
        self.assertEqual(len(we.called("harvest")), 1)
        self.assertIn("第 2 畦", h_out)

    def test_list_shop_variants(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        # explicit shop
        out = svc.world_market(action="list_shop", shop_id="shop_daily")
        self.assertIn("util_umbrella", out)
        self.assertIn("折叠雨伞", out)
        self.assertIn("原价 45 → 现价 36", out)
        self.assertIn("常备", out)  # stock == -1
        self.assertIn("今日手作曲奇与甜点热销", out)

        # multiple shops here -> list shops + first shop goods
        we.shops_here_list = [we.shops[0], we.shops[2]]
        multi = svc.world_market(action="list_shop")
        self.assertIn("林姐杂货食材铺", multi)
        self.assertIn("shop_daily", multi)
        self.assertIn("鲜牛奶", multi)  # first shop (shop_grocery) items

        # no shops here -> list all 6 shops and location hint
        we.shops_here_list = []
        far = svc.world_market(action="list_shop")
        for s in we.shops:
            self.assertIn(s["name"], far)
        self.assertIn("去对应店里才能购买", far)

    def test_buy_name_mapping_and_sell_wallet(self):
        we = FakeWorldEngine()
        we.shops_here_list = [we.shops[2]]  # shop_daily here
        svc = _make_tools_svc(we)
        out = svc.world_market(action="buy", sku="折叠雨伞", shop_id="shop_daily", portions=2)
        self.assertEqual(we.called("buy")[-1][0], "util_umbrella")
        self.assertIn("买好了", out)
        b_args, b_kw = [c for c in we.calls if c[0] == "buy"][-1][1:]
        self.assertEqual(b_kw["shop_id"], "shop_daily")
        self.assertEqual(b_kw["count"], 2)
        self.assertIn("util_umbrella", out)

        # substring match without shop_id -> searches shops_here
        svc.world_market(action="buy", item_name="保温杯", portions=1)
        self.assertEqual(we.called("buy")[-1][0], "util_thermos")

        # sell with item_name fallback
        svc.world_market(action="sell", item_name="自制草莓果酱", portions=2)
        self.assertEqual(we.called("sell")[-1][0], "自制草莓果酱")
        self.assertIn("portions", [c for c in we.calls if c[0] == "sell"][-1][2])

        prev = svc.world_market(action="sell_preview")
        self.assertIn("自制草莓果酱", prev)
        self.assertIn("（朋友送的）", prev)
        self.assertIn("参考单价 20 星贝", prev)

        wal = svc.world_market(action="wallet")
        self.assertIn("286 星贝", wal)
        self.assertIn("120 星贝", wal)
        self.assertIn("今日零花钱已到账", wal)
        self.assertIn("星贝", wal)
        # HH:MM formatted entries
        hhmm = datetime.fromtimestamp(time.time()).strftime("%H:%M")
        self.assertTrue(any(part in wal for part in [hhmm, "今日零花钱", "热可可"]))

        # today's allowance not yet granted case
        we.wallet["last_allowance_date"] = "2000-01-01"
        wal2 = svc.world_market(action="wallet")
        self.assertIn("尚未发放", wal2)


class _StrictLimiter:
    def check_and_consume(self, **kwargs: Any):
        raise AssertionError("percent %去哪了 must not consume rate quota")


class TestP2PercentCommand(unittest.TestCase):
    def _identity(self) -> SimpleNamespace:
        return SimpleNamespace(actor_id="u_100", source_umo="napcat:GroupMessage:1", is_group=True, is_admin=False, actor_name="群友")

    def test_percent_whereabouts_no_wallet_leak(self):
        for layer, loc, expected_kw in [
            ("home", "海畔阁楼", "阁楼"),
            ("village", "月汐海滩", "月汐海滩"),
            ("portal_real", "杭州西湖", "杭州西湖"),
        ]:
            we = FakeWorldEngine()
            we.state["layer"] = layer
            we.state["location_name"] = loc
            we.wallet["balance"] = 999888
            space_gm = SimpleNamespace(store=FakeStore(we))
            for cmd in ("%去哪了", "%星澜在哪"):
                res = handle_percent_command(cmd, identity=self._identity(), space_gm=space_gm, limiter=_StrictLimiter())  # type: ignore[arg-type]
                self.assertIsNotNone(res)
                ok, text = res
                self.assertTrue(ok)
                self.assertIn(expected_kw, text)
                self.assertNotIn("999888", text)
                self.assertNotIn("星贝", text)
                self.assertNotIn("余额", text)

    def test_percent_transit_and_unrelated(self):
        we = FakeWorldEngine()
        we.state["in_transit"] = True
        we.state["transit_target"] = {"location_name": "海风公园"}
        we.wallet["balance"] = 777777
        space_gm = SimpleNamespace(store=FakeStore(we))
        ok, text = handle_percent_command("%去哪了", identity=self._identity(), space_gm=space_gm, limiter=_StrictLimiter())  # type: ignore[arg-type]
        self.assertTrue(ok)
        self.assertIn("前往", text)
        self.assertIn("海风公园", text)
        self.assertNotIn("777777", text)

        self.assertIsNone(
            handle_percent_command("%不存在的指令", identity=self._identity(), space_gm=space_gm, limiter=_StrictLimiter())  # type: ignore[arg-type]
        )


class _BaseFakeAutonomousStore:
    """Minimal non-world store methods used by detect_endogenous_impulses."""

    def get_unconsumed_events(self, limit: int = 5):
        return []

    def get_committed_snapshot(self):
        return SimpleNamespace(allostatic_drive="", allostatic_policy="", emotional_debt=[])

    def get_thought_pool(self, limit: int = 5, now: float | None = None):
        return []

    def get_open_protocol_blackout(self):
        return None

    def get_active_surface_windows(self, now: float | None = None, min_turns: int = 3):
        return []

    def get_physiology(self):
        return SimpleNamespace(hydration=0.8, stomach_load=0.8)

    def get_home_state(self):
        return SimpleNamespace(clutter_items=[], climate_comfort="comfortable", wetness=0.0, draft_alert="")

    def get_pantry_items(self):
        return []

    def get_active_items(self, include_stale: bool = False):
        return []

    def get_ingredient_items(self):
        return []


class _AutonomousStoreWithWorld(_BaseFakeAutonomousStore):
    def __init__(self, we: FakeWorldEngine) -> None:
        self._we = we

    def world_engine(self) -> FakeWorldEngine:
        return self._we


def _ts_at_hour(hour: int) -> float:
    now_dt = datetime.fromtimestamp(time.time())
    return now_dt.replace(hour=hour, minute=30, second=0, microsecond=0).timestamp()


class TestP2AutonomousImpulsesAndPrompt(unittest.TestCase):
    def test_ripe_and_outdoor_night_impulses(self):
        we = FakeWorldEngine()
        we.state["layer"] = "village"
        we.state["location_name"] = "月汐海滩"
        st = _AutonomousStoreWithWorld(we)
        imps = detect_endogenous_impulses(st, last_wake_at=_ts_at_hour(23) - 1200, now=_ts_at_hour(23))  # type: ignore[arg-type]
        self.assertTrue(any("菜畦" in x and "成熟" in x for x in imps))
        self.assertTrue(imps[0].startswith("天色已晚/夜深了"), imps[:2])
        self.assertIn("return_home", imps[0])

        # daytime outdoor
        imps_day = detect_endogenous_impulses(st, last_wake_at=_ts_at_hour(14) - 600, now=_ts_at_hour(14))  # type: ignore[arg-type]
        self.assertTrue(any("出门在外" in x and "月汐海滩" in x for x in imps_day))
        self.assertFalse(any("该用 return_home 回阁楼休息" in x for x in imps_day))

    def test_home_daytime_stroll_impulse_and_no_world_engine_safe(self):
        we = FakeWorldEngine()  # layer == home
        st = _AutonomousStoreWithWorld(we)
        now = _ts_at_hour(10)
        we.state["arrived_at"] = now - 2 * 3600  # align mock arrival clock with mocked `now` for determinism
        imps = detect_endogenous_impulses(st, last_wake_at=now - 7 * 3600, now=now)  # type: ignore[arg-type]
        self.assertTrue(any("透透气" in x and "星湾小镇" in x for x in imps), imps)

        # without world_engine attribute -> no crash
        imps_plain = detect_endogenous_impulses(_BaseFakeAutonomousStore(), last_wake_at=now - 7 * 3600, now=now)  # type: ignore[arg-type]
        self.assertIsInstance(imps_plain, list)

    def test_build_autonomous_prompt_hints_and_legacy_safety(self):
        with tempfile.TemporaryDirectory(prefix="ihh_p2_prompt_") as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                base_prompt = build_autonomous_prompt(store, gm, impulses=["测试动因"], now=now)
                # 临时关掉真实 world_engine（在基类/包装器上模拟没有该方法的老 mock store）
                class _ProxyNoWorld:
                    def __init__(self, inner: Any) -> None:
                        self.__dict__["_inner"] = inner

                    def __getattr__(self, name: str) -> Any:
                        if name == "world_engine":
                            raise AttributeError(name)
                        return getattr(self.__dict__["_inner"], name)

                proxy_prompt = build_autonomous_prompt(_ProxyNoWorld(store), gm, impulses=["测试动因"], now=now)  # type: ignore[arg-type]
                self.assertIn("[你可以自由做的事（没有必须说话的任务）]", proxy_prompt)
                self.assertNotIn("- 外出提示：你此刻在阁楼里", proxy_prompt)
                self.assertIn("测试动因", proxy_prompt)
                self.assertIsInstance(base_prompt, str)

                # 有 world_engine 且在家
                we_home = FakeWorldEngine()
                store.world_engine = lambda: we_home  # type: ignore[assignment]
                p_home = build_autonomous_prompt(store, gm, impulses=["测试动因"], now=now)
                self.assertIn("- 外出提示：你此刻在阁楼里", p_home)
                self.assertIn("world_explore", p_home)
                self.assertIn("world_market", p_home)
                self.assertIn('space_interact(action="use")', p_home)
                self.assertIn("[你可以自由做的事（没有必须说话的任务）]", p_home)
                self.assertIn("测试动因", p_home)

                # 有 world_engine 且在外
                we_out = FakeWorldEngine()
                we_out.state["layer"] = "village"
                store.world_engine = lambda: we_out  # type: ignore[assignment]
                p_out = build_autonomous_prompt(store, gm, impulses=["测试动因"], now=now)
                self.assertIn("- 你正出门在外：", p_out)
                self.assertIn("return_home", p_out)
                self.assertIn("space_interact(eat/drink)", p_out)
            finally:
                del store.world_engine  # type: ignore[attr-defined]
                store.close()


class TestP2MainToolsAndCommand(unittest.TestCase):
    def _fake_event(self) -> Any:
        return SimpleNamespace(plain_result=lambda text: text, message_str="/habitat world", get_message_str=lambda: "/habitat world")

    def test_tool_registration_names_exact(self):
        import importlib

        lt_mod = importlib.import_module(astro_filter.llm_tool.__module__)
        names = [getattr(t, "name", "") for t in lt_mod.llm_tools.func_list]
        self.assertIn("world_explore", names)
        self.assertIn("world_market", names)
        self.assertEqual(len(names), len(set(names)), "duplicate llm tool names registered")

        cls = ih_main.InnerHabitatPlugin
        for attr_name in ("tool_world_explore", "tool_world_market", "cmd_world"):
            self.assertTrue(hasattr(cls, attr_name), attr_name)

    def test_llm_tools_forward_to_service(self):
        we = FakeWorldEngine()
        svc = _make_tools_svc(we)
        dummy = SimpleNamespace(_tools_svc=svc, _ensure_ready=lambda: None)
        ev = self._fake_event()

        out1 = asyncio.run(
            ih_main.InnerHabitatPlugin.tool_world_explore(
                dummy, ev, action="go_to", location_id="vil:beach"  # type: ignore[arg-type]
            )
        )
        self.assertIn("vil:beach", out1)
        self.assertEqual(we.called("go_to")[-1][0], "vil:beach")

        out2 = asyncio.run(
            ih_main.InnerHabitatPlugin.tool_world_market(
                dummy, ev, action="buy", sku="折叠雨伞", shop_id="shop_daily", portions=3  # type: ignore[arg-type]
            )
        )
        self.assertIn("买好了", out2)
        self.assertEqual(we.called("buy")[-1][0], "util_umbrella")

    def _run_cmd(self, dummy: Any, sub: str = "status", arg: str = "", rest: Any = "") -> list[str]:
        async def _collect() -> list[str]:
            res = []
            gen = ih_main.InnerHabitatPlugin.cmd_world(dummy, self._fake_event(), sub=sub, arg=arg, rest=rest)  # type: ignore[arg-type]
            async for item in gen:
                res.append(item if isinstance(item, str) else str(getattr(item, "text", item)))
            return res

        return asyncio.run(_collect())

    def test_cmd_world_subcommands(self):
        we = FakeWorldEngine()
        dummy = SimpleNamespace(
            _tools_svc=None,
            _store=FakeStore(we),
            _ensure_ready=lambda: None,
        )
        out_status = self._run_cmd(dummy, "status")
        self.assertEqual(len(out_status), 1)
        self.assertIn("阁楼", out_status[0])
        self.assertIn("286 星贝", out_status[0])
        self.assertIn("成熟待收：1 畦", out_status[0])
        self.assertIn("海滩退潮捡贝壳", out_status[0])
        self.assertLessEqual(len(out_status[0]), 1700)

        out_money = self._run_cmd(dummy, "money")
        self.assertIn("账本", out_money[0])
        self.assertIn("+120 星贝", out_money[0])

        out_allow = self._run_cmd(dummy, "allowance", arg="150")
        self.assertIn("150 星贝", out_allow[0])
        self.assertEqual(we.called("set_allowance")[-1][0], 150)

        out_give = self._run_cmd(dummy, "give", arg="50", rest="测试奖励")
        self.assertIn("+50", out_give[0])
        args_give = we.called("adjust_wallet")[-1]
        self.assertEqual(args_give[0], 50)
        self.assertEqual(args_give[1], "测试奖励")

        self._run_cmd(dummy, "go", arg="月汐海滩")
        self.assertEqual(we.called("go_to")[-1][0], "月汐海滩")

        self._run_cmd(dummy, "home")
        self.assertEqual(we.called("go_to")[-1][0], "home")

        out_events = self._run_cmd(dummy, "events")
        self.assertIn("海滩退潮捡贝壳", out_events[0])
        self.assertIn("ev_001", out_events[0])
        self.assertIn("潮水退下去", out_events[0])

        out_portal = self._run_cmd(dummy, "portal")
        self.assertIn("次元传送门真实地图功能将在下一阶段开放", out_portal[0])

        out_unknown = self._run_cmd(dummy, "not_a_cmd")
        self.assertIn("用法", out_unknown[0])
        self.assertIn("/habitat world", out_unknown[0])

    def test_real_memory_store_world_engine_available(self):
        with tempfile.TemporaryDirectory(prefix="ihh_p2_real_we_") as td:
            store = MemoryFieldStore(Path(td) / "habitat.db")
            try:
                store.guard_config = {"economy_daily_allowance": 120}
                we = store.world_engine()
                self.assertIsNotNone(we)
                st = we.get_state()
                self.assertEqual(st["layer"], "home")
                self.assertIs(we, store.world_engine())
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

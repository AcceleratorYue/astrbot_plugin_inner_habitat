"""P3 stage tests: world_explore_async, main tool_world_explore / cmd_world portal & trip, exterior photo linkage.

100% offline: zero real LLM / image-generation calls, zero external sockets.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from astrbot.api.event import filter as astro_filter  # noqa: E402

from astrbot_plugin_inner_habitat import main as ih_main  # noqa: E402
from astrbot_plugin_inner_habitat.core.autonomous_loop import detect_endogenous_impulses  # noqa: E402
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # noqa: E402
from astrbot_plugin_inner_habitat.tools import habitat_tools as ht_mod  # noqa: E402
from astrbot_plugin_inner_habitat.tools.habitat_tools import SpaceToolsService  # noqa: E402

_TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


class FakeP3WorldEngine:
    """Records sync/async calls for the frozen P3 WorldEngine contract."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.awaits: list[str] = []
        self.state: dict[str, Any] = {
            "layer": "portal_real",
            "location_id": "real:hrb:poi_1",
            "location_name": "哈尔滨·中央大街",
            "weather_json": {"weather_label": "小雪", "temp_c": -12.5},
        }
        self.active_trip: dict[str, Any] | None = {
            "trip_id": "trip_hrb_001",
            "destination_name": "哈尔滨·中央大街",
            "location_id": "real:hrb",
            "current_poi_id": "poi_1",
            "weather_json": {"weather_label": "小雪", "temp_c": -12.5, "lighting_label": "雪天柔光"},
            "cultural_json": {"summary": "中央大街是哈尔滨著名的步行街，充满欧式建筑风情。" * 10},
            "pois_json": [
                {"name": "圣索菲亚教堂"},
                {"name": "松花江畔"},
                {"name": "防洪纪念塔"},
                {"name": "马迭尔宾馆"},
                {"name": "老会堂音乐厅"},
                {"name": "第六个不该出现的POI"},
            ],
            "started_at": time.time() - 1800,
            "status": "active",
        }

    def _rec(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    def called(self, name: str) -> list[tuple[Any, ...]]:
        return [c[1] for c in self.calls if c[0] == name]

    # --- Async contract ---
    async def portal_travel(self, destination: str = "", now: float | None = None) -> tuple[bool, str]:
        self.awaits.append("portal_travel")
        self._rec("portal_travel", destination, now=now)
        return True, f"次元传送门已开启，准备前往「{destination or '随机热门目的地'}」！"

    async def refresh_trip_weather(self, trip_id: str = "", now: float | None = None) -> dict[str, Any]:
        self.awaits.append("refresh_trip_weather")
        self._rec("refresh_trip_weather", trip_id, now=now)
        w = {"weather_label": "晴间多云", "temp_c": -5.0}
        if self.active_trip is not None:
            self.active_trip["weather_json"] = w
        return dict(w)

    async def go_poi(self, poi_name: str, now: float | None = None) -> tuple[bool, str]:
        self.awaits.append("go_poi")
        self._rec("go_poi", poi_name, now=now)
        return True, f"正沿着街道前往周边地点：{poi_name}"

    # --- Sync contract ---
    def sightsee(self, now: float | None = None) -> tuple[bool, str]:
        self._rec("sightsee", now=now)
        return True, "你停下脚步欣赏了一会儿街边的风景。"

    def try_local_food(self, food_choice: str = "", now: float | None = None) -> tuple[bool, str]:
        self._rec("try_local_food", food_choice, now=now)
        return True, f"你品尝了当地特色「{food_choice or '招牌小吃'}」，热乎乎的。"

    def buy_souvenir(self, now: float | None = None) -> tuple[bool, str]:
        self._rec("buy_souvenir", now=now)
        return True, "你买下了一份很有当地特色的纪念手信。"

    def write_travel_note(self, text: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("write_travel_note", text, now=now)
        return True, f"已把这段话写进旅行手账：{text}"

    def get_active_trip(self) -> dict[str, Any] | None:
        self._rec("get_active_trip")
        return self.active_trip

    def get_travel_snapshot(self, limit: int = 20) -> dict[str, Any]:
        return {"active_trip": self.active_trip, "recent_trips": [], "travel_notes": [], "journal_dir": ""}

    def go_to(self, target: str, now: float | None = None) -> tuple[bool, str]:
        self._rec("go_to", target, now=now)
        return True, f"正在前往 {target}。"

    def get_state(self) -> dict[str, Any]:
        return dict(self.state)

    def describe_current_place(self, now: float | None = None) -> str:
        return "你正站在哈尔滨·中央大街的面包石路上。"

    def list_npcs(self, now: float | None = None) -> list[dict[str, Any]]:
        return []


class FakeP3Store:
    def __init__(self, we: FakeP3WorldEngine, db_path: Path | None = None) -> None:
        self._we = we
        self.db_path = db_path or Path(tempfile.gettempdir()) / "fake_ihh_p3.db"
        import threading

        self._lock = threading.RLock()

    def world_engine(self) -> FakeP3WorldEngine:
        return self._we


class TestP3WorldExploreAsync(unittest.TestCase):
    def setUp(self) -> None:
        self.we = FakeP3WorldEngine()
        self.svc = SpaceToolsService(FakeP3Store(self.we), space_gm=None)  # type: ignore[arg-type]

    def test_signatures_unchanged_and_new_signature(self):
        sig_sync = inspect.signature(SpaceToolsService.world_explore)
        self.assertEqual(
            list(sig_sync.parameters.keys()),
            ["self", "action", "location_id", "npc_id", "message", "event_id", "gift_event_id"],
        )
        sig_async = inspect.signature(SpaceToolsService.world_explore_async)
        self.assertTrue(inspect.iscoroutinefunction(SpaceToolsService.world_explore_async))
        self.assertEqual(
            list(sig_async.parameters.keys()),
            [
                "self", "action", "location_id", "npc_id", "message", "event_id", "gift_event_id",
                "destination", "poi_name", "text", "food_name",
            ],
        )

    def test_portal_travel_fallbacks_and_await(self):
        out = asyncio.run(self.svc.world_explore_async(action=" Portal_Travel ", destination=" 天津五大道 "))
        self.assertIn("天津五大道", out)
        self.assertEqual(self.we.awaits[-1], "portal_travel")
        self.assertEqual(self.we.called("portal_travel")[-1], ("天津五大道",))

        # destination empty -> location_id
        asyncio.run(self.svc.world_explore_async(action="portal_travel", location_id="杭州西湖"))
        self.assertEqual(self.we.called("portal_travel")[-1], ("杭州西湖",))

        # destination/location_id empty -> npc_id if not an npc_ ID
        asyncio.run(self.svc.world_explore_async(action="portal_travel", npc_id="成都宽窄巷子"))
        self.assertEqual(self.we.called("portal_travel")[-1], ("成都宽窄巷子",))

        # npc_ ID is NOT treated as a destination
        asyncio.run(self.svc.world_explore_async(action="portal_travel", npc_id="npc_linjie"))
        self.assertEqual(self.we.called("portal_travel")[-1], ("",))

    def test_go_poi(self):
        out = asyncio.run(self.svc.world_explore_async(action="go_poi", poi_name="圣索菲亚教堂"))
        self.assertIn("圣索菲亚教堂", out)
        self.assertEqual(self.we.awaits[-1], "go_poi")
        self.assertEqual(self.we.called("go_poi")[-1], ("圣索菲亚教堂",))

        asyncio.run(self.svc.world_explore_async(action="go_poi", location_id="2"))
        self.assertEqual(self.we.called("go_poi")[-1], ("2",))

        asyncio.run(self.svc.world_explore_async(action="go_poi", message="松花江畔"))
        self.assertEqual(self.we.called("go_poi")[-1], ("松花江畔",))

        n_before = len(self.we.called("go_poi"))
        hint = asyncio.run(self.svc.world_explore_async(action="go_poi"))
        self.assertIn("请提供想去的周边 POI", hint)
        self.assertEqual(len(self.we.called("go_poi")), n_before)

    def test_sync_trip_actions(self):
        out_s = asyncio.run(self.svc.world_explore_async(action="sightsee"))
        self.assertIn("风景", out_s)
        self.assertEqual(len(self.we.called("sightsee")), 1)

        asyncio.run(self.svc.world_explore_async(action="try_local_food", food_name="哈尔滨红肠"))
        self.assertEqual(self.we.called("try_local_food")[-1], ("哈尔滨红肠",))

        asyncio.run(self.svc.world_explore_async(action="try_local_food", poi_name="锅包肉"))
        self.assertEqual(self.we.called("try_local_food")[-1], ("锅包肉",))

        asyncio.run(self.svc.world_explore_async(action="try_local_food"))
        self.assertEqual(self.we.called("try_local_food")[-1], ("",))

        out_b = asyncio.run(self.svc.world_explore_async(action="buy_souvenir"))
        self.assertIn("纪念手信", out_b)
        self.assertEqual(len(self.we.called("buy_souvenir")), 1)

        asyncio.run(self.svc.world_explore_async(action="write_note", text="雪落在帽子上真好看。"))
        self.assertEqual(self.we.called("write_travel_note")[-1], ("雪落在帽子上真好看。",))

        asyncio.run(self.svc.world_explore_async(action="write_note", message="用 message 兜底写进手账"))
        self.assertEqual(self.we.called("write_travel_note")[-1], ("用 message 兜底写进手账",))

        n_before = len(self.we.called("write_travel_note"))
        hint = asyncio.run(self.svc.world_explore_async(action="write_note"))
        self.assertIn("第一人称", hint)
        self.assertEqual(len(self.we.called("write_travel_note")), n_before)

    def test_refresh_weather(self):
        out = asyncio.run(self.svc.world_explore_async(action="refresh_weather"))
        self.assertIn("refresh_trip_weather", self.we.awaits)
        self.assertIn("晴间多云", out)
        self.assertIn("-5.0", out)

    def test_non_p3_delegates_to_sync_world_explore(self):
        out_go = asyncio.run(self.svc.world_explore_async(action="go_to", location_id="vil:beach"))
        self.assertIn("vil:beach", out_go)
        self.assertEqual(self.we.called("go_to")[-1][0], "vil:beach")

        # return_home delegated to sync world_explore -> we.go_to("home")
        asyncio.run(self.svc.world_explore_async(action="return_home"))
        self.assertEqual(self.we.called("go_to")[-1][0], "home")

        out_look = asyncio.run(self.svc.world_explore_async(action="look"))
        self.assertIn("中央大街", out_look)


class TestP3MainToolAndCommand(unittest.TestCase):
    def _fake_event(self, blacklisted: bool = False) -> Any:
        return SimpleNamespace(
            plain_result=lambda text: text,
            message_str="/habitat world",
            get_message_str=lambda: "/habitat world",
            _blacklisted=blacklisted,
        )

    def test_tool_world_explore_async_forwarding_and_docstring(self):
        calls: list[dict[str, Any]] = []

        class _SvcAsync:
            async def world_explore_async(self, **kw: Any) -> str:
                calls.append(kw)
                return "async forwarded ok"

        dummy = SimpleNamespace(
            _tools_svc=_SvcAsync(),
            _ensure_ready=lambda: None,
            _is_blacklisted_event=lambda ev: bool(getattr(ev, "_blacklisted", False)),
        )
        ev = self._fake_event()
        out = asyncio.run(
            ih_main.InnerHabitatPlugin.tool_world_explore(
                dummy, ev, action="portal_travel", destination="杭州西湖", poi_name="",
                text="", food_name="", location_id="", npc_id="", message="",
            )  # type: ignore[arg-type]
        )
        self.assertEqual(out, "async forwarded ok")
        self.assertEqual(calls[0]["destination"], "杭州西湖")
        self.assertEqual(
            set(calls[0].keys()),
            {
                "action", "location_id", "npc_id", "message", "event_id", "gift_event_id",
                "destination", "poi_name", "text", "food_name",
            },
        )

        # Blacklist precheck preserved
        out_bl = asyncio.run(
            ih_main.InnerHabitatPlugin.tool_world_explore(
                dummy, self._fake_event(blacklisted=True), action="sightsee"  # type: ignore[arg-type]
            )
        )
        self.assertIn("黑名单", out_bl)
        self.assertEqual(len(calls), 1)

        # Docstring format validated by AstrBot's own docstring parser
        doc = ih_main.InnerHabitatPlugin.tool_world_explore.__doc__ or ""
        for frag in ("destination(string)", "poi_name(string)", "text(string)", "food_name(string)"):
            self.assertIn(frag, doc)
        lt_mod = importlib.import_module(astro_filter.llm_tool.__module__)
        parsed = lt_mod.docstring_parser.parse(doc)
        pmap = {p.arg_name: p.type_name for p in parsed.params}
        for pname in (
            "action", "location_id", "npc_id", "message", "event_id", "gift_event_id",
            "destination", "poi_name", "text", "food_name",
        ):
            self.assertEqual(pmap.get(pname), "string", f"docstring missing string type for {pname}")

        # AsyncMock also recognized as coroutine function
        m_async = AsyncMock(return_value="mock ok")
        dummy_mock = SimpleNamespace(_tools_svc=SimpleNamespace(world_explore_async=m_async), _ensure_ready=lambda: None)
        out_m = asyncio.run(ih_main.InnerHabitatPlugin.tool_world_explore(dummy_mock, ev, action="sightsee"))  # type: ignore[arg-type]
        self.assertEqual(out_m, "mock ok")
        self.assertTrue(m_async.called)

    def test_tool_world_explore_legacy_fallback(self):
        class _SvcLegacyOnly:
            def __init__(self) -> None:
                self.kw: dict[str, Any] | None = None

            def world_explore(self, **kw: Any) -> str:
                self.kw = kw
                return "legacy sync ok"

        svc = _SvcLegacyOnly()
        dummy = SimpleNamespace(_tools_svc=svc, _ensure_ready=lambda: None)
        out = asyncio.run(
            ih_main.InnerHabitatPlugin.tool_world_explore(
                dummy, self._fake_event(), action="go_to", location_id="vil:beach", destination="ignored"  # type: ignore[arg-type]
            )
        )
        self.assertEqual(out, "legacy sync ok")
        self.assertEqual(
            set(svc.kw.keys()),
            {"action", "location_id", "npc_id", "message", "event_id", "gift_event_id"},
        )

    def _run_cmd(self, dummy: Any, sub: str = "status", arg: str = "", rest: Any = "") -> list[str]:
        async def _collect() -> list[str]:
            res: list[str] = []
            gen = ih_main.InnerHabitatPlugin.cmd_world(dummy, self._fake_event(), sub=sub, arg=arg, rest=rest)  # type: ignore[arg-type]
            async for item in gen:
                res.append(item if isinstance(item, str) else str(getattr(item, "text", item)))
            return res

        return asyncio.run(_collect())

    def test_cmd_world_portal_and_trip(self):
        we = FakeP3WorldEngine()
        dummy = SimpleNamespace(_store=FakeP3Store(we), _ensure_ready=lambda: None)

        out_portal = self._run_cmd(dummy, "portal", arg="哈尔滨", rest="中央大街")
        self.assertEqual(len(out_portal), 1)
        self.assertIn("哈尔滨 中央大街", out_portal[0])
        self.assertEqual(we.called("portal_travel")[-1], ("哈尔滨 中央大街",))

        out_portal_empty = self._run_cmd(dummy, "portal", arg="", rest="")
        self.assertIn("随机热门目的地", out_portal_empty[0])
        self.assertEqual(we.called("portal_travel")[-1], ("",))

        out_trip = self._run_cmd(dummy, "trip")[0]
        self.assertIn("哈尔滨·中央大街", out_trip)
        self.assertIn("小雪", out_trip)
        self.assertIn("-12.5", out_trip)
        self.assertIn("人文简介", out_trip)
        # summary truncated to first 100 chars
        full_summary = str(we.active_trip["cultural_json"]["summary"])  # type: ignore[index]
        self.assertIn(full_summary[:100], out_trip)
        self.assertNotIn(full_summary[:120], out_trip)
        # top 5 POIs only
        self.assertIn("圣索菲亚教堂", out_trip)
        self.assertIn("老会堂音乐厅", out_trip)
        self.assertNotIn("第六个不该出现的POI", out_trip)

        # No active trip -> guidance message
        we.active_trip = None
        out_none = self._run_cmd(dummy, "trip")[0]
        self.assertIn("没有在进行的次元旅行", out_none)
        self.assertIn("/habitat world portal <地名>", out_none)

        # Unknown subcommand help includes portal <地名> and trip
        out_unknown = self._run_cmd(dummy, "not_a_cmd")[0]
        self.assertIn("portal <地名>", out_unknown)
        self.assertIn("trip", out_unknown)


class _FakeImageService:
    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.prompts: list[str] = []
        self.count = 0

    async def list_templates(self) -> dict[str, Any]:
        return {"personas": ["星澜_换装底模", "星澜"], "presets": ["自拍", "户外随手拍"]}

    async def generate_image_files(self, **kw: Any) -> dict[str, Any]:
        self.prompts.append(str(kw.get("prompt") or ""))
        self.count += 1
        p = self.out_dir / f"render_{self.count}.png"
        p.write_bytes(_TINY_PNG)
        return {"ok": True, "paths": [str(p)], "error": ""}


class TestP3ExteriorPhotoLinkage(unittest.TestCase):
    def _run_photo(self, svc: SpaceToolsService, img_svc: _FakeImageService, **kw: Any) -> tuple[bool, str, list[str]]:
        async def _fake_require_service(*args: Any, **kwargs: Any) -> Any:
            return img_svc

        orig = ht_mod.require_service
        ht_mod.require_service = _fake_require_service  # type: ignore[assignment]
        try:
            kw.setdefault("wardrobe_sync_enabled", False)
            return asyncio.run(svc.take_home_photo(context=SimpleNamespace(), **kw))
        finally:
            ht_mod.require_service = orig  # type: ignore[assignment]

    def test_exterior_prompt_and_travel_album_and_home_unchanged(self):
        sig_photo = inspect.signature(SpaceToolsService.take_home_photo)
        for p in ("extra_prompt", "preset", "outfit_name", "include_home_scene", "aspect_ratio"):
            self.assertIn(p, sig_photo.parameters)

        with tempfile.TemporaryDirectory(prefix="ihh_p3_photo_") as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            try:
                fake_we = SimpleNamespace(get_active_trip=lambda: {
                    "trip_id": "trip_hrb_001",
                    "destination_name": "哈尔滨·中央大街",
                })
                store.world_engine = lambda: fake_we  # type: ignore[method-assign]
                conn = store._connect()
                conn.execute(
                    "UPDATE world_state SET layer=?, location_id=?, location_name=?, weather_json=? WHERE id=1",
                    ("portal_real", "real:hrb:zhongyang", "哈尔滨·中央大街", json.dumps({"weather_label": "小雪", "temp_c": -12.0}, ensure_ascii=False)),
                )
                svc = SpaceToolsService(store, space_gm=None)  # type: ignore[arg-type]
                img_svc = _FakeImageService(root / "gen_out")
                (root / "gen_out").mkdir(parents=True, exist_ok=True)

                # Default include_home_scene=True must still switch to exterior background
                ok, msg, paths = self._run_photo(svc, img_svc, extra_prompt="开心地朝镜头招手", include_home_scene=True)
                self.assertTrue(ok, msg)
                self.assertTrue(paths and Path(paths[0]).is_file())
                prompt_ext = img_svc.prompts[-1]
                self.assertIn("哈尔滨·中央大街", prompt_ext)
                self.assertIn("小雪", prompt_ext)
                self.assertIn("开心地朝镜头招手", prompt_ext)
                self.assertNotIn("海畔阁楼", prompt_ext)
                self.assertNotIn("seaside", prompt_ext.lower())
                self.assertNotIn("windowsill", prompt_ext.lower())
                self.assertNotIn("indoor", prompt_ext.lower())
                self.assertNotIn("Scene:", prompt_ext)
                self.assertIn("这次外景照片也收进了你的旅行手账相册～", msg)

                rows = conn.execute(
                    "SELECT * FROM world_travel_notes WHERE kind='photo'"
                ).fetchall()
                self.assertEqual(len(rows), 1)
                r0 = dict(rows[0])
                self.assertEqual(r0["trip_id"], "trip_hrb_001")
                self.assertEqual(r0["location_id"], "real:hrb:zhongyang")
                self.assertEqual(r0["location_name"], "哈尔滨·中央大街")
                self.assertEqual(r0["summary"], "在哈尔滨·中央大街拍下的旅行照片")
                self.assertEqual(r0["journal_file"], "")
                expected_dir = (root / "travel_media" / "trip_hrb_001").resolve()
                self.assertTrue(str(r0["photo_path"]))
                p_saved = Path(r0["photo_path"])
                self.assertTrue(p_saved.is_file())
                self.assertEqual(p_saved.parent.resolve(), expected_dir)

                # Back at home: prompt behaves as before and no new photo travel_note is written
                conn.execute(
                    "UPDATE world_state SET layer=?, location_id=?, location_name=?, weather_json=? WHERE id=1",
                    ("home", "home:room", "海畔阁楼", "{}"),
                )
                ok2, msg2, _ = self._run_photo(svc, img_svc, extra_prompt="居家日常", include_home_scene=True)
                self.assertTrue(ok2, msg2)
                prompt_home = img_svc.prompts[-1]
                self.assertIn("Scene:", prompt_home)
                self.assertNotIn("外景地点：", prompt_home)
                self.assertNotIn("这次外景照片也收进了你的旅行手账相册～", msg2)
                cnt_after = conn.execute(
                    "SELECT COUNT(*) FROM world_travel_notes WHERE kind='photo'"
                ).fetchone()[0]
                self.assertEqual(cnt_after, 1)
            finally:
                store.close()


class _ImpulseFakeStore:
    def __init__(self, we: Any) -> None:
        self._we = we

    def get_unconsumed_events(self, limit: int = 5) -> list[Any]:
        return []

    def get_committed_snapshot(self) -> Any:
        return SimpleNamespace(allostatic_drive="", allostatic_policy="", emotional_debt=[])

    def get_thought_pool(self, limit: int = 5, now: float | None = None) -> list[Any]:
        return []

    def get_open_protocol_blackout(self) -> Any:
        return None

    def get_active_surface_windows(self, now: float | None = None, min_turns: int = 3) -> list[Any]:
        return []

    def get_physiology(self) -> Any:
        return SimpleNamespace(hydration=0.8, stomach_load=0.8)

    def get_home_state(self) -> Any:
        return SimpleNamespace(clutter_items=[], climate_comfort="comfortable", wetness=0.0, draft_alert="")

    def get_pantry_items(self) -> list[Any]:
        return []

    def get_active_items(self, include_stale: bool = False) -> list[Any]:
        return []

    def get_ingredient_items(self) -> list[Any]:
        return []

    def get_craft_recipes(self) -> list[Any]:
        return []

    def world_engine(self) -> Any:
        return self._we


class _PortalRealWeForImpulse:
    def list_plots(self, now: float | None = None) -> list[Any]:
        return []

    def get_state(self) -> dict[str, Any]:
        return {"layer": "portal_real", "location_name": "哈尔滨·中央大街"}


class TestP3AutonomousPortalRealHint(unittest.TestCase):
    def test_portal_real_hint(self):
        now = datetime.now().replace(hour=14, minute=0, second=0).timestamp()
        imps = detect_endogenous_impulses(
            _ImpulseFakeStore(_PortalRealWeForImpulse()),  # type: ignore[arg-type]
            last_wake_at=now - 600,
            now=now,
        )
        self.assertTrue(any("你正在真实世界的旅行中" in s for s in imps), imps)


if __name__ == "__main__":
    unittest.main()

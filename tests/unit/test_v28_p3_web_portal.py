"""P3 Portal & Travel Journal Web API / WebUI offline gate tests (zero LLM, zero network)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
try:
    from PIL import Image as _PILImg
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
import plugin_api.web_api as web_api_mod  # noqa: E402


P2_WORLD_ACTIONS = {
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
P3_WORLD_ACTIONS = {"world_portal_search", "world_portal_go", "world_poi_go"}
ALL_WORLD_ACTIONS = P2_WORLD_ACTIONS | P3_WORLD_ACTIONS


class TestV28P3WebPortal(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p3_web_")
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.ready_calls = 0

        def _ensure_ready() -> None:
            self.ready_calls += 1

        self.plugin = SimpleNamespace(
            _store=self.store,
            _config={"admin_qq": "2394211873", "economy_daily_allowance": 120},
            context=SimpleNamespace(),
            _ensure_ready=_ensure_ready,
        )
        self.api = HabitatWebApi(self.plugin)
        self.engine = self.store.world_engine()

    def tearDown(self) -> None:
        self.store.close()
        self.td.cleanup()

    def _patch_base_world_methods(self):
        snap = {"state": {"layer": "home", "location_name": "海畔阁楼"}, "shops": []}
        p1 = patch.object(self.engine, "get_world_snapshot", return_value=snap, create=True)
        p2 = patch.object(
            self.engine,
            "list_shop",
            side_effect=lambda shop_id, **kw: {"shop_id": shop_id, "name": shop_id, "items": []},
            create=True,
        )
        return p1, p2

    def _insert_travel_note(self, note_id: str, kind: str, photo_path: str = "", ts: float | None = None, trip_id: str = "trip1") -> None:
        ts_val = float(ts if ts is not None else time.time())
        with self.store._lock:
            conn = self.store._connect()
            conn.execute(
                "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, photo_path, journal_file, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                (note_id, trip_id, "poi:1", "测试景点", kind, f"summary-{note_id}", photo_path, "", ts_val),
            )

    # ------------------------------------------------------------------
    # 1. POST action branches
    # ------------------------------------------------------------------
    def test_01_world_portal_search_branch_and_thread_offload(self) -> None:
        cands = [
            {"place_name": "五大道文化旅游区", "address_label": "天津市和平区", "lat": 39.113, "lon": 117.199, "source": "osm"},
            {"place_name": "五大道公园", "address_label": "天津市", "lat": 39.11, "lon": 117.2, "source": "offline"},
        ]
        main_thread = threading.get_ident()
        worker_threads: list[int] = []

        def _fake_search(query: str, limit: int = 5, now=None) -> list[dict]:
            worker_threads.append(threading.get_ident())
            self.assertEqual(limit, 6)
            return cands

        with patch.object(self.engine, "search_places", side_effect=_fake_search, create=True) as m:
            ok, msg, info = asyncio.run(self.api.execute_action({"action": "world_portal_search", "query": "  天津五大道  "}))
            self.assertTrue(ok, msg)
            self.assertEqual(msg, "找到 2 个相关地点")
            self.assertEqual(info["query"], "天津五大道")
            self.assertEqual(info["candidates"], cands)
            self.assertEqual(m.call_count, 1)
            self.assertEqual(m.call_args.args[:2], ("天津五大道", 6))
            self.assertTrue(worker_threads and worker_threads[0] != main_thread, "search_places should run via asyncio.to_thread")

        # Destination fallback and exact empty-query rejection.
        with patch.object(self.engine, "search_places", return_value=cands, create=True) as m2:
            ok2, _, info2 = asyncio.run(self.api.execute_action({"action": "world_portal_search", "destination": "杭州西湖"}))
            self.assertTrue(ok2)
            self.assertEqual(info2["query"], "杭州西湖")
            ok3, msg3, info3 = asyncio.run(self.api.execute_action({"action": "world_portal_search", "query": "   "}))
            self.assertFalse(ok3)
            self.assertEqual(msg3, "请输入想查询的城市或景点名字")
            self.assertEqual(info3, {})
            self.assertEqual(m2.call_count, 1, "empty query must not invoke search_places")

        # HTTP post_action wraps third tuple element under response `data`.
        fake_web = SimpleNamespace(
            request=SimpleNamespace(json=AsyncMock(return_value={"action": "world_portal_search", "query": "天津五大道"})),
            json_response=lambda payload: payload,
            error_response=lambda message, status_code=400, data=None: {"status": "error", "message": message, "data": data},
        )
        with patch.object(self.engine, "search_places", return_value=cands, create=True), patch.object(web_api_mod, "astrbot_web", fake_web):
            res = asyncio.run(self.api.post_action())
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["data"]["candidates"], cands)

    def test_02_world_portal_go_awaits_engine_and_passthrough(self) -> None:
        mock_travel = AsyncMock(return_value=(True, "传送门已经打开，出发去大理洱海！"))
        with patch.object(self.engine, "portal_travel", new=mock_travel, create=True):
            before = self.ready_calls
            ok, msg, info = asyncio.run(self.api.execute_action({"action": "world_portal_go", "destination": "  大理洱海  "}))
            self.assertTrue(ok)
            self.assertEqual(msg, "传送门已经打开，出发去大理洱海！")
            self.assertEqual(info, {"action": "world_portal_go"})
            mock_travel.assert_awaited_once_with("大理洱海")
            self.assertGreater(self.ready_calls, before)

        # Empty destination is allowed for engine random recommendation.
        mock_rand = AsyncMock(return_value=(True, "为你随机挑了一处好风景"))
        with patch.object(self.engine, "portal_travel", new=mock_rand, create=True):
            ok_r, _, _ = asyncio.run(self.api.execute_action({"action": "world_portal_go"}))
            self.assertTrue(ok_r)
            mock_rand.assert_awaited_once_with("")

        # Failure tuple is faithfully propagated.
        mock_fail = AsyncMock(return_value=(False, "现在太晚啦，明天再出发吧"))
        with patch.object(self.engine, "portal_travel", new=mock_fail, create=True):
            ok_f, msg_f, info_f = asyncio.run(self.api.execute_action({"action": "world_portal_go", "target": "哈尔滨中央大街"}))
            self.assertFalse(ok_f)
            self.assertIn("明天", msg_f)
            self.assertEqual(info_f, {"action": "world_portal_go"})
            mock_fail.assert_awaited_once_with("哈尔滨中央大街")

    def test_03_world_poi_go_branch(self) -> None:
        mock_poi = AsyncMock(return_value=(True, "正散步去五大道公园"))
        with patch.object(self.engine, "go_poi", new=mock_poi, create=True):
            ok, msg, info = asyncio.run(self.api.execute_action({"action": "world_poi_go", "poi_name": "  五大道公园  "}))
            self.assertTrue(ok)
            self.assertEqual(msg, "正散步去五大道公园")
            self.assertEqual(info, {"action": "world_poi_go"})
            mock_poi.assert_awaited_once_with("五大道公园")

        mock_poi2 = AsyncMock(return_value=(False, "附近没找到这个地方"))
        with patch.object(self.engine, "go_poi", new=mock_poi2, create=True):
            ok_e, msg_e, info_e = asyncio.run(self.api.execute_action({"action": "world_poi_go", "poi_name": "  "}))
            self.assertFalse(ok_e)
            self.assertEqual(msg_e, "请提供想去的周边 POI 名称")
            self.assertEqual(info_e, {})
            mock_poi2.assert_not_awaited()

        # Fallback `target` key.
        mock_poi3 = AsyncMock(return_value=(True, "去民园广场"))
        with patch.object(self.engine, "go_poi", new=mock_poi3, create=True):
            ok_t, _, _ = asyncio.run(self.api.execute_action({"action": "world_poi_go", "target": "民园广场"}))
            self.assertTrue(ok_t)
            mock_poi3.assert_awaited_once_with("民园广场")

    # ------------------------------------------------------------------
    # 2. Thumbnails & journals safety
    # ------------------------------------------------------------------
    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_04_build_world_payload_safe_thumbnails_journals_and_json_parsing(self) -> None:
        db_parent = Path(self.store.db_path).parent
        media_dir = db_parent / "travel_media" / "trip1"
        media_dir.mkdir(parents=True, exist_ok=True)
        inside_png = media_dir / "800x600_rgba.png"
        Image.new("RGBA", (800, 600), (38, 132, 210, 180)).save(inside_png, format="PNG")

        # Valid image outside travel_media is a stronger traversal sentinel than a non-image file.
        outside_png = db_parent / "outside_secret.png"
        Image.new("RGB", (320, 240), (220, 40, 40)).save(outside_png, format="PNG")
        outside_txt = self.root / "win.ini"
        outside_txt.write_text("private-config-do-not-read", encoding="utf-8")

        self._insert_travel_note("n_photo_ok", "photo", str(inside_png), ts=500)
        self._insert_travel_note("n_photo_outside", "photo", str(outside_png), ts=499)
        self._insert_travel_note("n_photo_traversal", "photo", str(outside_txt), ts=498)
        self._insert_travel_note("n_photo_windows", "photo", "C:/Windows/win.ini", ts=497)
        self._insert_travel_note("n_food", "food", str(inside_png), ts=496)  # non-photo never gets thumb

        # Symlink inside travel_media pointing outside must also be rejected when OS permits symlinks.
        symlink_created = False
        try:
            os.symlink(outside_png, media_dir / "link_outside.png")
            self._insert_travel_note("n_photo_symlink", "photo", str(media_dir / "link_outside.png"), ts=495)
            symlink_created = True
        except (OSError, NotImplementedError):
            pass

        journal_dir = self.root / "workspace" / "生活" / "旅行手账"
        journal_dir.mkdir(parents=True, exist_ok=True)
        base_ts = time.time() - 1000
        expected_included = {}
        for idx in range(6):
            fn = f"2026-12-{20 - idx:02d}_洱海手账{idx}.md"
            content = f"# 星澜的旅行手账 {idx}\n\n今天风吹过海面，第 {idx} 篇。\n保留换行与 <b>原样标签文本</b>。\n"
            fp = journal_dir / fn
            fp.write_text(content, encoding="utf-8")
            os.utime(fp, (base_ts - idx * 60, base_ts - idx * 60))
            if idx < 4:
                expected_included[fn] = content

        # Oversized newest .md must be skipped without consuming the 4-file budget.
        huge_md = journal_dir / "2026-12-30_超大文件.md"
        huge_md.write_text("月" * 45000, encoding="utf-8")  # ~135 KB UTF-8 > 100 KB
        os.utime(huge_md, (base_ts + 500, base_ts + 500))

        # Secret markdown outside journal_dir; symlink inside pointing outside must be rejected.
        secret_md = self.root / "secret_outside.md"
        secret_md.write_text("SECRET_JOURNAL_NEVER_READ", encoding="utf-8")
        jlink_created = False
        try:
            os.symlink(secret_md, journal_dir / "2026-12-31_外链.md")
            os.utime(journal_dir / "2026-12-31_外链.md", (base_ts + 400, base_ts + 400))
            jlink_created = True
        except (OSError, NotImplementedError):
            pass
        (journal_dir / "notes.txt").write_text("not markdown", encoding="utf-8")

        travel_snap = {
            "active_trip": {
                "trip_id": "trip1",
                "destination_name": "大理洱海",
                "address_label": "云南省大理市",
                # Intentionally JSON strings to test defensive parsing.
                "weather_json": json.dumps({"temp_c": 19.5, "weather_label": "多云转晴"}, ensure_ascii=False),
                "cultural_json": json.dumps({"title": "洱海", "summary": "高原湖泊"}, ensure_ascii=False),
                "pois_json": json.dumps([{"poi_id": "p1", "name": "洱海生态廊道", "kind": "park"}], ensure_ascii=False),
                "highlights_json": '["看到了海鸥"]',
            },
            "recent_trips": [],
            "travel_notes": [],
            "journal_dir": str(journal_dir),
        }

        def _read_notes_from_db(limit: int = 20) -> dict:
            with self.store._lock:
                rows = self.store._connect().execute(
                    "SELECT note_id, trip_id, location_id, location_name, kind, summary, photo_path, journal_file, ts FROM world_travel_notes ORDER BY ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            notes = [dict(r) for r in rows]
            out = dict(travel_snap)
            out["travel_notes"] = notes
            return out

        p1, p2 = self._patch_base_world_methods()
        with p1, p2, patch.object(self.engine, "get_travel_snapshot", side_effect=_read_notes_from_db, create=True):
            payload = self.api.build_world_payload()

        self.assertTrue(payload["ok"], payload.get("message"))
        for key in ("world", "shop_details", "bag_items", "travel", "journals", "journal_list"):
            self.assertIn(key, payload)

        # JSON string columns became Python dict/list.
        active_trip = payload["travel"]["active_trip"]
        self.assertIsInstance(active_trip["weather_json"], dict)
        self.assertEqual(active_trip["weather_json"]["temp_c"], 19.5)
        self.assertIsInstance(active_trip["pois_json"], list)
        self.assertIsInstance(active_trip["highlights_json"], list)

        by_id = {n["note_id"]: n for n in payload["travel"]["travel_notes"]}
        thumb_ok = by_id["n_photo_ok"].get("thumb_data_url") or ""
        self.assertTrue(thumb_ok.startswith("data:image"), thumb_ok[:40])
        for bad_id in ("n_photo_outside", "n_photo_traversal", "n_photo_windows", "n_food"):
            self.assertFalse(by_id[bad_id].get("thumb_data_url"), f"unsafe/non-photo thumb leaked: {bad_id}")
        if symlink_created:
            self.assertFalse(by_id["n_photo_symlink"].get("thumb_data_url"), "symlink escaping travel_media must be rejected")

        # Journals: exactly the 4 newest valid <=100KB .md files, full text preserved.
        self.assertEqual(set(payload["journals"].keys()), set(expected_included.keys()))
        for fn, text in expected_included.items():
            self.assertEqual(payload["journals"][fn], text)
        self.assertNotIn(huge_md.name, payload["journals"])
        self.assertEqual(len(payload["journal_list"]), 4)
        for meta in payload["journal_list"]:
            self.assertIn("filename", meta)
            self.assertIn("trip_date_hint", meta)
            self.assertIn("size", meta)
            self.assertLessEqual(meta["size"], 100 * 1024)
        if jlink_created:
            self.assertFalse(any("外链" in k for k in payload["journals"]))

        # Entire payload must be JSON-serializable for HTTP response.
        json.dumps(payload, ensure_ascii=False)

    def test_05_travel_fallback_when_snapshot_method_missing(self) -> None:
        # Simulate an engine lacking get_travel_snapshot without mutating class methods globally.
        real_engine = self.engine
        p1, p2 = self._patch_base_world_methods()

        class _EngineProxy:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                if name == "get_travel_snapshot":
                    raise AttributeError(name)
                return getattr(self._inner, name)

        proxy = _EngineProxy(real_engine)
        with p1, p2, patch.object(self.store, "world_engine", return_value=proxy):
            payload = self.api.build_world_payload()
        self.assertTrue(payload["ok"])
        self.assertIsInstance(payload["travel"], dict)
        self.assertEqual(payload["journals"], {})
        self.assertEqual(payload["journal_list"], [])
        json.dumps(payload, ensure_ascii=False)

    # ------------------------------------------------------------------
    # 3. Parity, JS syntax and UI markers
    # ------------------------------------------------------------------
    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_06_parity_node_check_and_ui_markers(self) -> None:
        web_py = (PLUGIN_ROOT / "plugin_api" / "web_api.py").read_text(encoding="utf-8")
        app_js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")

        backend_if = set(re.findall(r'if action == "([^"]+)"', web_py))
        backend_all_eq = set(re.findall(r'action\s*==\s*"([^"]+)"', web_py))
        frontend = set(re.findall(r'action:\s*"([^"]+)"', app_js))

        self.assertEqual(backend_all_eq, backend_if)
        self.assertEqual(backend_if - frontend, set(), f"Missing frontend actions: {sorted(backend_if - frontend)}")
        self.assertTrue(ALL_WORLD_ACTIONS.issubset(backend_if))
        self.assertTrue(ALL_WORLD_ACTIONS.issubset(frontend))
        world_in_backend = {a for a in backend_if if a.startswith("world_")}
        self.assertEqual(len(world_in_backend), 13, f"Expected 13 world POST actions, got {sorted(world_in_backend)}")
        for act in ALL_WORLD_ACTIONS:
            self.assertIn(f'action: "{act}"', app_js)

        for marker in (
            'data-wview="portal"',
            "🌐 次元传送门",
            "portal-map-layer",
            "portal-view-active",
            "world_portal",
            "world_trips",
            "world_portal_search",
            "world_portal_go",
            "world_poi_go",
            "portal-dest-input",
            "state.portalCandidates",
            "world-journal-text",
            "world-photo-thumb",
            "thumb_data_url",
            "journal_list",
            "worldFocusTripId",
            "传送门与旅程",
            "旅行手账",
            "月汐传送门 · 静候开启",
            "正在 ",
            "当地风土百科",
            "天津五大道",
            "东京浅草寺",
        ):
            self.assertIn(marker, app_js, f"Missing app.js marker: {marker}")

        for css_sel in (".portal-map-layer", ".portal-view-active", "@keyframes portalSpin", ".world-journal-text", ".world-photo-thumb"):
            self.assertIn(css_sel, css)

        node = shutil.which("node") or "node"
        proc = subprocess.run(
            [node, "--check", str(PLUGIN_ROOT / "views" / "habitatConsole" / "app.js")],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"node --check failed:\n{proc.stdout}\n{proc.stderr}")

        for rel in ("plugin_api/web_api.py", "views/habitatConsole/app.js", "views/habitatConsole/styles.css", "tests/unit/test_v28_p3_web_portal.py"):
            raw = (PLUGIN_ROOT / rel).read_bytes()
            self.assertEqual(raw.count(b"\r\n"), 0, f"{rel} must stay LF")


if __name__ == "__main__":
    unittest.main(verbosity=2)

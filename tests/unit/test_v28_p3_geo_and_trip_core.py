"""P3 gate tests: geo OSM adapters/cache/throttle + dimensional portal travel/food/souvenir/journal.

100% offline: every HTTP call goes through injected fake `http_get` / `http_post` with call counters.
Zero LLM calls; socket external connections are also blocked by the test runner.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from astrbot_plugin_inner_habitat.core.geo_travel import (  # type: ignore
    GEOCACHE_TTL_SEC,
    OFFLINE_LANDMARKS,
    UA_STR,
    OSMMapProvider,
)
from astrbot_plugin_inner_habitat.core.item_catalog import BUILTIN_ITEM_CATALOG, resolve_incoming_item  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.space_gm import SpaceGM  # type: ignore
from astrbot_plugin_inner_habitat.core.storage_engine import StorageEngine  # type: ignore
from astrbot_plugin_inner_habitat.core.world_engine import WorldEngine  # type: ignore
from astrbot_plugin_inner_habitat.core.world_trip import LOCAL_SPECIALTIES  # type: ignore


class _FakeNet:
    """Scriptable HTTP fake recording every call (url, kwargs) and counting per endpoint family."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str]] = []
        self.nominatim_results = [
            {
                "name": "古文化街",
                "display_name": "古文化街, 南开区, 天津市, 中国",
                "lat": "39.1422",
                "lon": "117.1805",
                "address": {"country_code": "cn"},
            }
        ]
        self.raise_nominatim: Exception | None = None
        self.raise_overpass: Exception | None = None
        self.raise_weather = False
        self.raise_wiki = False
        self.overpass_elements: list[dict] = []
        self.weather_temp = 23.5
        self.weather_code = 0
        self.wiki_extract = "这是一段真实人文百科简介，介绍当地历史沿革、建筑风貌与街区格局。" * 12

    def counts(self) -> dict[str, int]:
        out = {"nominatim": 0, "overpass": 0, "weather": 0, "wiki": 0}
        for _, _, kind in self.calls:
            out[kind] = out.get(kind, 0) + 1
        return out

    def http_get(self, url: str, params=None, headers=None, timeout=8.0):
        kind = "other"
        if "nominatim" in url:
            kind = "nominatim"
        elif "open-meteo" in url:
            kind = "weather"
        elif "wikipedia" in url:
            kind = "wiki"
        self.calls.append((url, {"params": params, "headers": headers, "timeout": timeout}, kind))
        if kind == "nominatim":
            if self.raise_nominatim is not None:
                raise self.raise_nominatim
            return list(self.nominatim_results)
        if kind == "weather":
            if self.raise_weather:
                raise TimeoutError("open-meteo timeout")
            return {
                "latitude": (params or {}).get("latitude"),
                "longitude": (params or {}).get("longitude"),
                "timezone": "Asia/Shanghai",
                "utc_offset_seconds": 28800,
                "current": {
                    "temperature_2m": self.weather_temp,
                    "apparent_temperature": self.weather_temp - 0.8,
                    "precipitation": 0.4 if self.weather_code >= 50 else 0.0,
                    "weather_code": self.weather_code,
                    "wind_speed_10m": 12.0,
                    "is_day": 1,
                },
                "daily": {"sunrise": ["2026-12-26T07:05"], "sunset": ["2026-12-26T16:55"]},
            }
        if kind == "wiki":
            if self.raise_wiki:
                raise TimeoutError("wiki timeout")
            return {"title": (params or {}).get("q", "词条"), "extract": self.wiki_extract}
        raise AssertionError(f"Unexpected GET URL in offline test: {url}")

    def http_post(self, url: str, data=None, params=None, headers=None, timeout=8.0):
        kind = "overpass" if "overpass" in url else "other"
        self.calls.append((url, {"data": data, "headers": headers, "timeout": timeout}, kind))
        if kind == "overpass":
            if self.raise_overpass is not None:
                raise self.raise_overpass
            return {"elements": list(self.overpass_elements)}
        raise AssertionError(f"Unexpected POST URL in offline test: {url}")


def _sample_overpass_elements() -> list[dict]:
    return [
        {"type": "node", "id": 101, "lat": 39.114, "lon": 117.201, "tags": {"leisure": "park", "name": "睦南公园"}},
        {"type": "node", "id": 102, "lat": 39.1132, "lon": 117.2002, "tags": {"amenity": "cafe", "name": "桂园咖啡小馆"}},
        {"type": "node", "id": 103, "lat": 39.1145, "lon": 117.1995, "tags": {"amenity": "restaurant", "name": "老五大道私房菜馆"}},
        {"type": "way", "id": 104, "center": {"lat": 39.115, "lon": 117.202}, "tags": {"tourism": "museum", "name": "五大道历史博物馆"}},
        # Unnamed node must be filtered out
        {"type": "node", "id": 105, "lat": 39.1131, "lon": 117.1991, "tags": {"amenity": "cafe"}},
    ]


class TestP3GeoAndTripCore(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p3_trip_")
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.cfg = {
            "bot_names": ["星澜"],
            "economy_daily_allowance": 120,
            "space_root": str(self.root / "workspace"),
        }
        self.store.guard_config = dict(self.cfg)
        self.we: WorldEngine = self.store.world_engine()
        self.we.config = dict(self.cfg)
        self.net = _FakeNet()
        self.net.overpass_elements = _sample_overpass_elements()
        # Local 10:00 AM today -> never in 1~5 AM night block
        self.t0 = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0).timestamp()
        OSMMapProvider._last_nom_ts = 0.0

    def tearDown(self) -> None:
        try:
            self.store.close()
        finally:
            self.td.cleanup()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _provider(self, **kw) -> OSMMapProvider:
        kw.setdefault("store", self.store)
        kw.setdefault("http_get", self.net.http_get)
        kw.setdefault("http_post", self.net.http_post)
        kw.setdefault("rate_limit_sec", 0.0)
        return OSMMapProvider(**kw)

    def _use_provider(self, **kw) -> OSMMapProvider:
        p = self._provider(**kw)
        self.we.geo_provider = p
        return p

    def _conn(self):
        return self.store._connect()

    def _balance(self) -> int:
        return int(self._conn().execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()[0])

    def _feed_sum(self) -> int:
        return int(self._conn().execute("SELECT COALESCE(SUM(feed_count),0) FROM relation_evidence").fetchone()[0] or 0)

    def _rel_rows_count(self) -> int:
        return int(self._conn().execute("SELECT COUNT(*) FROM relation_evidence").fetchone()[0] or 0)

    def _bag_rows(self) -> list:
        return list(self._conn().execute(
            "SELECT * FROM items_state WHERE location='bag' AND status NOT IN ('consumed','archived','trashed') ORDER BY received_at DESC, rowid DESC"
        ).fetchall())

    def _deposit_utility(self, name: str, location: str = "bag") -> str:
        spec = resolve_incoming_item(name, catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
        ok, eid, msg, _ = StorageEngine.deposit_resolved_item(
            self.store, spec=spec, actor_id="u_giver_p3", actor_name="好友",
            source_umo="napcat:GroupMessage:88", trust_tier="member", raw_text=f"%送 {name}",
            servings=1, space_gm=None, now=self.t0,
        )
        self.assertTrue(ok, msg)
        self._conn().execute("UPDATE items_state SET location=? WHERE event_id=?", (location, eid))
        return eid

    # ------------------------------------------------------------------
    # 1. Geocode cache, TTL, Nominatim params/UA, throttle & exception safety
    # ------------------------------------------------------------------

    def test_01_geocode_cache_ttl_throttle_and_ua(self):
        now_box = [self.t0]
        p = self._provider(rate_limit_sec=0.0, now_fn=lambda: now_box[0])
        r1 = p.geocode("  测试老街 Query ")
        self.assertEqual(len(r1), 1)
        self.assertAlmostEqual(r1[0]["lat"], 39.1422, places=4)
        self.assertAlmostEqual(r1[0]["lon"], 117.1805, places=4)
        self.assertEqual(r1[0]["country_code"], "cn")
        self.assertEqual(self.net.counts()["nominatim"], 1)

        # UA + params check
        nom_calls = [c for c in self.net.calls if c[2] == "nominatim"]
        _, kw0, _ = nom_calls[0]
        self.assertEqual(kw0["headers"]["User-Agent"], UA_STR)
        self.assertIn("github.com/AcceleratorYue/astrbot_plugin_inner_habitat", UA_STR)
        self.assertEqual(kw0["params"]["format"], "jsonv2")
        self.assertEqual(kw0["params"]["accept-language"], "zh-CN")
        self.assertEqual(kw0["params"]["q"], "测试老街 Query")
        self.assertEqual(float(kw0["timeout"]), 8.0)

        # Normalized (lowercase strip) cache hit -> 0 HTTP, 0 sleep
        r2 = p.geocode("测试老街 query")
        self.assertEqual(r2, r1)
        self.assertEqual(self.net.counts()["nominatim"], 1)

        # Row written to world_geocache with 30-day ttl
        row = self._conn().execute("SELECT * FROM world_geocache WHERE query_key='测试老街 query'").fetchone()
        self.assertIsNotNone(row)
        self.assertAlmostEqual(float(row["ttl_sec"]), 30 * 24 * 3600.0, delta=1.0)

        # Expire cache by advancing mock now beyond ttl -> HTTP called again
        now_box[0] = self.t0 + GEOCACHE_TTL_SEC + 30.0
        r3 = p.geocode("测试老街 Query")
        self.assertEqual(len(r3), 1)
        self.assertEqual(self.net.counts()["nominatim"], 2)

        # Throttle: two consecutive uncached requests spaced >= rate_limit_sec using monotonic+sleep
        p_slow = self._provider(rate_limit_sec=0.18)
        t_s = time.monotonic()
        p_slow.geocode("节流验证甲")
        p_slow.geocode("节流验证乙")
        elapsed = time.monotonic() - t_s
        self.assertGreaterEqual(elapsed, 0.17, f"Nominatim throttle too short: {elapsed:.3f}s")

        # Exception -> returns [] without raising
        self.net.raise_nominatim = ConnectionError("offline nominatim")
        self.assertEqual(p.geocode("断网地名绝不抛异常"), [])
        self.net.raise_nominatim = None

    # ------------------------------------------------------------------
    # 2. Overpass POI parsing, classification, center coords & timeout []
    # ------------------------------------------------------------------

    def test_02_overpass_parsing_and_timeout(self):
        p = self._provider()
        pois = p.nearby_pois(39.113, 117.2, radius_m=1500, limit=20)
        # 4 named POIs; unnamed cafe node skipped
        self.assertEqual(len(pois), 4)
        kinds = {poi["kind"] for poi in pois}
        self.assertIn("park", kinds)
        self.assertIn("cafe", kinds)
        self.assertIn("food", kinds)
        self.assertIn("museum", kinds)
        for poi in pois:
            self.assertIsInstance(poi["poi_id"], str)
            self.assertIsInstance(poi["name"], str)
            self.assertIsInstance(poi["lat"], float)
            self.assertIsInstance(poi["lon"], float)
        names = [poi["name"] for poi in pois]
        self.assertIn("五大道历史博物馆", names)
        self.assertNotIn("", names)

        # Overpass QL + headers + timeout check
        post_calls = [c for c in self.net.calls if c[2] == "overpass"]
        self.assertTrue(post_calls)
        _, kw, _ = post_calls[0]
        self.assertIn("out center tags", kw["data"]["data"])
        self.assertIn("around:1500", kw["data"]["data"])
        self.assertEqual(kw["headers"]["User-Agent"], UA_STR)
        self.assertEqual(float(kw["timeout"]), 8.0)

        self.net.raise_overpass = TimeoutError("overpass 8s timeout")
        self.assertEqual(p.nearby_pois(39.113, 117.2), [])
        self.net.raise_overpass = RuntimeError("bad gateway")
        self.assertEqual(p.nearby_pois(39.113, 117.2), [])

    # ------------------------------------------------------------------
    # 3. Offline landmarks >=18 & total-offline search_places / portal_travel
    # ------------------------------------------------------------------

    def test_03_offline_landmarks_and_full_offline_portal(self):
        self.assertGreaterEqual(len(OFFLINE_LANDMARKS), 18)
        slugs = {lm["slug"] for lm in OFFLINE_LANDMARKS}
        self.assertGreaterEqual(len(slugs), 18)
        for lm in OFFLINE_LANDMARKS:
            self.assertTrue(18.0 <= float(lm["lat"]) <= 55.0)
            self.assertTrue(70.0 <= float(lm["lon"]) <= 145.0)
            self.assertTrue(lm["aliases"])
            self.assertTrue(lm["tags"])
            self.assertTrue(str(lm["cultural_summary"]).strip())

        def dead_get(*a, **k):
            raise OSError("completely offline: no network")

        def dead_post(*a, **k):
            raise OSError("completely offline: no network")

        self._use_provider(http_get=dead_get, http_post=dead_post)
        res = self.we.search_places("五大道", limit=5)
        self.assertTrue(res, "offline search_places should return builtin landmarks")
        self.assertEqual(res[0]["source"], "builtin_offline")
        self.assertIn("五大道", res[0]["place_name"])

        ok, msg = asyncio.run(self.we.portal_travel("哈尔滨中央大街", now=self.t0))
        self.assertTrue(ok, msg)
        self.assertIn("18", msg)

        trip = self.we.get_active_trip()
        self.assertIsNotNone(trip)
        self.assertEqual(trip["map_source"], "builtin_offline")
        self.assertEqual(trip["status"], "active")
        self.assertIn("哈尔滨", trip["destination_name"])
        self.assertIn("temp_c", trip["weather_json"])
        self.assertIn("当地气候", trip["weather_json"]["weather_label"])
        self.assertIsInstance(trip["pois_json"], list)
        self.assertEqual(len(trip["pois_json"]), 6)
        self.assertIsInstance(trip["highlights_json"], list)

        # Empty destination while still on the way -> rejected
        we2_ok, _ = asyncio.run(self.we.portal_travel("", now=self.t0 + 30))
        self.assertFalse(we2_ok)  # already in transit -> rejected

        # Arrive after 20 minutes -> portal_real, weather_json synced, home weather untouched
        self.store.set_runtime_meta("weather_cache_json", json.dumps({"temp_c": 26.0, "weather_label": "家里晴天", "weather_kind": "clear"}, ensure_ascii=False))
        home_wc_before = self.store.get_runtime_meta("weather_cache_json")
        self.we.advance_world_time(now=self.t0 + 20 * 60)
        st = self.we.get_state()
        self.assertEqual(st["layer"], "portal_real")
        w_now = json.loads(str(st["weather_json"]))
        self.assertEqual(float(w_now["temp_c"]), 20.0)
        self.assertEqual(self.store.get_runtime_meta("weather_cache_json"), home_wc_before)

        # Late-night (02:30) portal departure rejected
        night_ts = datetime.now().replace(hour=2, minute=30, second=0, microsecond=0).timestamp()
        self.we.set_home_immediate(now=self.t0 + 20 * 60 + 10)
        ok_night, msg_night = asyncio.run(self.we.portal_travel("北京故宫", now=night_ts))
        self.assertFalse(ok_night)
        self.assertTrue("夜深" in msg_night or "凌晨" in msg_night or "休息" in msg_night)

        # Empty destination at daytime -> deterministic offline recommendation succeeds
        ok_empty, msg_empty = asyncio.run(self.we.portal_travel("", now=self.t0 + 3600))
        self.assertTrue(ok_empty, msg_empty)
        self.assertIsNotNone(self.we.get_active_trip())

    # ------------------------------------------------------------------
    # 4. Full travel flow: arrival, weather cache/isolation, POI, PK food, souvenir, journal, home
    # ------------------------------------------------------------------

    def test_04_full_travel_food_pk_souvenir_journal_and_home(self):
        self.store.set_runtime_meta("weather_cache_json", json.dumps({"temp_c": 27.0, "weather_label": "家里晴热", "weather_kind": "clear"}, ensure_ascii=False))
        home_wc_before = self.store.get_runtime_meta("weather_cache_json")

        self.net.weather_temp = 23.5
        self.net.weather_code = 0  # 晴朗 / clear
        self._use_provider()

        # Not at portal_real yet -> food/souvenir/sightsee/go_poi rejected
        self.assertFalse(self.we.try_local_food("煎饼果子", now=self.t0)[0])
        self.assertFalse(self.we.buy_souvenir(now=self.t0)[0])
        self.assertFalse(self.we.sightsee(now=self.t0)[0])
        self.assertFalse(asyncio.run(self.we.go_poi("公园", now=self.t0))[0])

        ok, msg = asyncio.run(self.we.portal_travel("天津五大道", now=self.t0))
        self.assertTrue(ok, msg)
        self.assertIn("18", msg)
        trip_id = str(self.we.get_active_trip()["trip_id"])

        # Nominatim was skipped because offline builtin matched first
        self.assertEqual(self.net.counts()["nominatim"], 0)

        # While in transit -> cannot start another portal
        ok_again, msg_again = asyncio.run(self.we.portal_travel("北京故宫", now=self.t0 + 60))
        self.assertFalse(ok_again)
        self.assertIn("路上", msg_again)

        # Advance 18 minutes (1080s < 1200s weather freshness window) -> arrived at portal_real
        arr_now = self.t0 + 18 * 60
        self.we.advance_world_time(now=arr_now)
        st = self.we.get_state()
        self.assertEqual(st["layer"], "portal_real")
        wj = json.loads(str(st["weather_json"]))
        self.assertAlmostEqual(float(wj["temp_c"]), 23.5, places=3)
        self.assertEqual(wj["kind"], "clear")
        self.assertIn("晴朗", wj["weather_label"])
        self.assertEqual(self.store.get_runtime_meta("weather_cache_json"), home_wc_before)

        desc = self.we.describe_current_place(now=arr_now + 1)
        self.assertIn("五大道", desc)
        self.assertIn("晴朗", desc)
        self.assertIn("睦南公园", desc)
        self.assertIn("go_poi", desc)
        self.assertIn("try_local_food", desc)
        self.assertIn("write_note", desc)

        # refresh_trip_weather within 20 min -> 0 HTTP
        c_before = self.net.counts()["weather"]
        rw = asyncio.run(self.we.refresh_trip_weather(now=arr_now + 60))
        self.assertTrue(rw)
        self.assertEqual(self.net.counts()["weather"], c_before)

        # go_poi by name & by kind alias & numeric string
        ok_p, msg_p = asyncio.run(self.we.go_poi("睦南公园", now=arr_now + 200))
        self.assertTrue(ok_p, msg_p)
        self.assertIn("睦南公园", msg_p)
        self.assertIn("晴朗", msg_p)
        st_p = self.we.get_state()
        self.assertIn("睦南公园", st_p["location_name"])
        poi_notes = self._conn().execute("SELECT * FROM world_travel_notes WHERE kind='poi'").fetchall()
        self.assertTrue(any("睦南公园" in str(r["summary"]) for r in poi_notes))

        ok_k, msg_k = asyncio.run(self.we.go_poi("咖啡", now=arr_now + 210))
        self.assertTrue(ok_k, msg_k)
        self.assertIn("桂园咖啡小馆", msg_k)
        ok_idx, msg_idx = asyncio.run(self.we.go_poi("4", now=arr_now + 220))
        self.assertTrue(ok_idx, msg_idx)
        self.assertIn("五大道历史博物馆", msg_idx)
        ok_bad, msg_bad = asyncio.run(self.we.go_poi("火星基地", now=arr_now + 230))
        self.assertFalse(ok_bad)
        self.assertIn("睦南公园", msg_bad)

        # sightsee twice -> different non-empty texts, notes + highlights appended
        ok_s1, s1 = self.we.sightsee(now=arr_now + 300)
        ok_s2, s2 = self.we.sightsee(now=arr_now + 320)
        self.assertTrue(ok_s1 and ok_s2)
        self.assertNotEqual(s1, s2)
        tr_now = self.we.get_active_trip()
        self.assertIsInstance(tr_now["highlights_json"], list)
        self.assertGreaterEqual(len(tr_now["highlights_json"]), 2)

        # Wikipedia summary truncated to <=300 chars
        cult = tr_now["cultural_json"]
        self.assertIsInstance(cult, dict)
        self.assertTrue(cult.get("summary"))
        self.assertLessEqual(len(str(cult["summary"])), 300)

        # --- try_local_food("煎饼果子") -> wallet/ledger/bag/provenance & real PK eat ---
        bal_before = self._balance()
        ok_f, msg_f = self.we.try_local_food("煎饼果子", now=arr_now + 400)
        self.assertTrue(ok_f, msg_f)
        self.assertIn("煎饼果子", msg_f)
        self.assertIn("space_interact(action='eat'", msg_f)
        self.assertIn(str(bal_before - 26), msg_f)
        self.assertEqual(self._balance(), bal_before - 26)

        led = self._conn().execute("SELECT * FROM world_ledger ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(led["kind"], "buy")
        self.assertEqual(led["counterparty"], "local_food")
        self.assertIn("煎饼果子", led["item_name"])
        self.assertEqual(int(led["delta"]), -26)
        self.assertEqual(int(led["balance_after"]), bal_before - 26)

        food_row = next(r for r in self._bag_rows() if "煎饼果子" in str(r["display_name"]))
        food_props = json.loads(food_row["physical_props_json"])
        self.assertEqual(food_props.get("source_kind"), "bought_local")
        self.assertFalse(food_props["item_profile"]["inedible"])
        prov = self._conn().execute("SELECT origin_kind FROM item_provenance WHERE stack_uid=?", (food_row["item_id"],)).fetchone()
        self.assertEqual(prov[0], "bought_local")
        self.assertEqual(json.loads(food_row["affordances_json"])[0], "eat")

        rel_before, feed_before = self._rel_rows_count(), self._feed_sum()
        phys_before = self.store.get_physiology(now=arr_now + 401)
        eat_now = arr_now + 402
        ok_eat, msg_eat = self.gm.consume_item_via_actor(action="eat", target_event_id=str(food_row["event_id"]), portions=1, now=eat_now)
        self.assertTrue(ok_eat, msg_eat)
        prow = self._conn().execute("SELECT stomach_load, gut_depot_json FROM state_physiology WHERE id=1").fetchone()
        depot_after = json.loads(str(prow["gut_depot_json"] or "{}"))
        depot_sum = sum(float(v or 0) for v in depot_after.values())
        self.assertTrue(float(prow["stomach_load"]) > float(phys_before.stomach_load) or depot_sum > 0.0,
                        f"Expected stomach/gut PK change, stomach={prow['stomach_load']}, depot={depot_after}")
        self.assertEqual(self._feed_sum(), feed_before, "Eating bought_local food must not add feed_count")
        self.assertEqual(self._rel_rows_count(), rel_before, "Eating bought_local food must not create relation rows")

        # Drink specialty check (天津 -> food menu; verify generic drink category via specialty structure & HK travel later or unit check)
        self.assertIn("thermal", LOCAL_SPECIALTIES["天津"][0]["phys_effects"])

        # Insufficient wallet balance -> exact prompt prefix and no deduction
        self._conn().execute("UPDATE world_wallet SET balance=5 WHERE id=1")
        ok_poor, msg_poor = self.we.try_local_food("锅巴菜", now=arr_now + 410)
        self.assertFalse(ok_poor)
        self.assertIn("小钱包里的星贝不太够买这份小吃了，还差", msg_poor)
        self.assertIn(str(22 - 5), msg_poor)
        self.assertEqual(self._balance(), 5)
        self.we.adjust_wallet(120, "测试补满钱包", now=arr_now + 411)

        # --- buy_souvenir -> inedible keepsake, origin_story, place at home windowsill ---
        bal_s0 = self._balance()
        ok_sv, msg_sv = self.we.buy_souvenir(now=arr_now + 420)
        self.assertTrue(ok_sv, msg_sv)
        sv_row = next(
            r for r in self._bag_rows()
            if "origin_story" in json.loads(r["physical_props_json"])
        )
        sv_props = json.loads(sv_row["physical_props_json"])
        self.assertTrue(sv_props.get("inedible"))
        self.assertTrue(sv_props["item_profile"]["inedible"])
        self.assertIn(trip_id, sv_props["trip_id"])
        self.assertIn(str(self.we.get_active_trip()["destination_name"]), sv_props["origin_story"])
        self.assertIn(datetime.fromtimestamp(arr_now + 420).strftime("%Y-%m-%d"), sv_props["origin_story"])
        self.assertEqual(sv_props["source_kind"], "bought_local")
        sv_prov = self._conn().execute("SELECT origin_kind FROM item_provenance WHERE stack_uid=?", (sv_row["item_id"],)).fetchone()
        self.assertEqual(sv_prov[0], "bought_local")
        self.assertEqual(self._balance(), bal_s0 - int(sv_props["buy_price"]))
        led_sv = self._conn().execute("SELECT * FROM world_ledger ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(led_sv["counterparty"], "local_souvenir")
        self.assertEqual(led_sv["kind"], "buy")
        aff_sv = json.loads(sv_row["affordances_json"])
        self.assertIn("place", aff_sv)
        self.assertNotIn("eat", aff_sv)
        st_json_sv = json.loads(str(sv_row["stack_json"] or "{}"))
        comps_sv = st_json_sv.get("components") or {}
        self.assertIn("ihh:lore", comps_sv)
        # Inedible check via GM eat -> rejected
        ok_eat_sv, _ = self.gm.consume_item_via_actor(action="eat", target_event_id=str(sv_row["event_id"]), now=arr_now + 425)
        self.assertFalse(ok_eat_sv)

        # Expired weather refresh (>1200s past latest _fetched_at) -> updates weather & world_state.weather_json
        fa_latest = float(self.we.get_active_trip()["weather_json"].get("_fetched_at") or arr_now)
        far_now = max(arr_now + 1300, fa_latest + 1300)
        self.net.weather_temp = 21.0
        c_w0 = self.net.counts()["weather"]
        rw2 = asyncio.run(self.we.refresh_trip_weather(trip_id, now=far_now))
        self.assertGreaterEqual(self.net.counts()["weather"], c_w0 + 1)
        self.assertAlmostEqual(float(rw2["temp_c"]), 21.0, places=3)
        self.assertAlmostEqual(float(json.loads(str(self.we.get_state()["weather_json"]))["temp_c"]), 21.0, places=3)

        # write_travel_note -> verbatim text, title, LF markdown & journal_file index
        original_note = "今天海边的风吹得人很舒服。"
        ok_n, msg_n = self.we.write_travel_note(original_note, now=far_now + 10)
        self.assertTrue(ok_n)
        self.assertEqual(msg_n, "这段旅途手记已经原样收进你的旅行手账啦。")
        jrow = self._conn().execute("SELECT * FROM world_travel_notes WHERE kind='journal' ORDER BY ts DESC LIMIT 1").fetchone()
        self.assertIsNotNone(jrow)
        self.assertEqual(jrow["summary"], original_note[:120])
        jfile = Path(str(jrow["journal_file"]))
        self.assertTrue(jfile.exists())
        self.assertNotRegex(jfile.name, r'[\\/:*?"<>|]')
        self.assertLessEqual(len(jfile.stem.split("_", 1)[1]), 24)
        raw_bytes = jfile.read_bytes()
        self.assertNotIn(b"\r\n", raw_bytes)
        text_read = jfile.read_text(encoding="utf-8")
        self.assertIn(f"# {datetime.fromtimestamp(far_now + 10).strftime('%Y-%m-%d')} · ", text_read)
        self.assertIn(original_note, text_read)

        # get_active_trip / get_travel_snapshot shapes
        snap_t = self.we.get_travel_snapshot()
        self.assertEqual(snap_t["active_trip"]["trip_id"], trip_id)
        self.assertTrue(snap_t["recent_trips"])
        self.assertTrue(snap_t["travel_notes"])
        self.assertIn("note_id", snap_t["travel_notes"][0])
        self.assertIsInstance(snap_t["journal_dir"], str)
        self.assertEqual(self.store.get_runtime_meta("weather_cache_json"), home_wc_before)

        # Return home -> advance 25 min -> layer home & trip completed
        ret_t = far_now + 30
        ok_go, msg_go = self.we.go_to("home", now=ret_t)
        self.assertTrue(ok_go, msg_go)
        self.we.advance_world_time(now=ret_t + 25 * 60)
        self.assertEqual(self.we.get_state()["layer"], "home")
        trip_done = self.we.get_travel_snapshot(limit=5)["recent_trips"][0]
        self.assertEqual(trip_done["status"], "completed")
        self.assertGreater(float(trip_done["ended_at"]), 0.0)
        self.assertIsNone(self.we.get_active_trip())
        self.assertEqual(self.store.get_runtime_meta("weather_cache_json"), home_wc_before)

        # Place souvenir at home on windowsill
        ok_pl, msg_pl = self.gm.consume_item_via_actor(action="place", target_event_id=str(sv_row["event_id"]), target_surface="windowsill", now=ret_t + 25 * 60 + 10)
        self.assertTrue(ok_pl, msg_pl)
        prow_pl = self._conn().execute("SELECT location, status FROM items_state WHERE event_id=?", (sv_row["event_id"],)).fetchone()
        self.assertEqual(prow_pl["location"], "windowsill")
        self.assertEqual(prow_pl["status"], "placed")

        # get_world_snapshot merges travel keys and remains JSON serializable
        gws = self.we.get_world_snapshot(now=ret_t + 25 * 60 + 20)
        for k in ("active_trip", "recent_trips", "travel_notes", "journal_dir"):
            self.assertIn(k, gws)
        json.dumps(gws, ensure_ascii=False)

    # ------------------------------------------------------------------
    # 5. Harbin snow scene utility items fit (no scene_override) & search ordering
    # ------------------------------------------------------------------

    def test_05_harbin_snow_utility_fit_and_search_dedup(self):
        self.net.weather_temp = -16.0
        self.net.weather_code = 71  # snow
        self._use_provider()

        # Freeze home weather baseline via effective weather mock check: use_utility_item must NOT read home weather
        orig_get_weather = self.store.get_effective_weather

        def forbidden_home_weather(*a, **k):
            raise AssertionError("portal_real utility scene must NOT call get_effective_weather")

        ok, _ = asyncio.run(self.we.portal_travel("哈尔滨中央大街", now=self.t0))
        self.assertTrue(ok)
        arr = self.t0 + 20 * 60
        self.we.advance_world_time(now=arr)
        self.assertEqual(self.we.get_state()["layer"], "portal_real")

        # Explicitly set exact scenario weather_json from contract
        self._conn().execute(
            "UPDATE world_state SET weather_json=? WHERE id=1",
            (json.dumps({"temp_c": -16, "weather_label": "小雪", "kind": "snow"}, ensure_ascii=False),),
        )

        self.store.get_effective_weather = forbidden_home_weather  # type: ignore
        try:
            eid_warm = self._deposit_utility("暖手宝", location="bag")
            eid_umb = self._deposit_utility("折叠雨伞", location="bag")

            ok1, msg1 = self.store.use_utility_item(eid_warm, now=arr + 10)
            self.assertTrue(ok1, msg1)
            ok2, msg2 = self.store.use_utility_item(eid_umb, now=arr + 11)
            self.assertTrue(ok2, msg2)
        finally:
            self.store.get_effective_weather = orig_get_weather  # type: ignore

        effs_row = self._conn().execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        effs = json.loads(str(effs_row[0] or "[]"))
        eff_ids = {str(e.get("effect_id")) for e in effs if isinstance(e, dict)}
        self.assertIn("util_warm_hands", eff_ids, "暖手宝应在哈尔滨零下16°C雪景命中 cold fit")
        self.assertIn("util_dry_umbrella", eff_ids, "雨伞应在哈尔滨小雪天命中 snow fit")

        use_evs = self._conn().execute(
            "SELECT payload_json FROM space_events WHERE display_name IN ('暖手宝', '折叠雨伞') AND kind='self' ORDER BY ts DESC LIMIT 10"
        ).fetchall()
        fits = []
        for r in use_evs:
            p = json.loads(str(r[0] or "{}"))
            if p.get("action") == "use":
                fits.append(bool(p.get("fit")))
        self.assertTrue(fits and all(fits[:2]), f"expected fit=True for both utility uses, got {fits}")

        # Non-gastric assertion for utility items
        prow = self._conn().execute("SELECT stomach_load FROM state_physiology WHERE id=1").fetchone()
        self.assertLessEqual(float(prow["stomach_load"]), 0.3)

        # search_places: builtin first, then cache, then nominatim; dedup by rounded lat/lon; never raises on net error
        # Pre-populate a cache row with same coords as Nominatim result
        self._conn().execute(
            """INSERT OR REPLACE INTO world_geocache
               (query_key, place_name, lat, lon, address_label, cultural_json, raw_json, cached_at, ttl_sec)
               VALUES ('五大道旁胡同', '五大道旁胡同缓存点', 39.12, 117.21, '天津和平区缓存地址', '{}', ?, ?, 2592000)""",
            (json.dumps([{"place_name": "五大道旁胡同缓存点", "address_label": "天津和平区缓存地址", "lat": 39.12001, "lon": 117.21001}]), self.t0),
        )
        self.net.raise_nominatim = TimeoutError("nominatim slow")
        res_off = self.we.search_places("五大道", limit=5, now=self.t0)
        self.assertTrue(res_off)
        self.assertEqual(res_off[0]["source"], "builtin_offline")
        self.assertTrue(all(x["source"] in ("builtin_offline", "cache") for x in res_off))

        self.net.raise_nominatim = None
        self.net.nominatim_results = [
            {"name": "五大道旁胡同缓存点", "display_name": "重复坐标不应重复", "lat": "39.12002", "lon": "117.21002", "address": {"country_code": "cn"}},
            {"name": "民园西里胡同", "display_name": "天津市和平区民园西里", "lat": "39.1155", "lon": "117.2044", "address": {"country_code": "cn"}},
        ]
        res_mix = self.we.search_places("五大道", limit=6, now=self.t0)
        self.assertTrue(res_mix[0]["source"] == "builtin_offline")
        coords = [(round(x["lat"], 4), round(x["lon"], 4)) for x in res_mix]
        self.assertEqual(len(coords), len(set(coords)), "search_places must deduplicate by rounded lat/lon")
        sources = {x["source"] for x in res_mix}
        self.assertTrue(sources.issubset({"builtin_offline", "cache", "nominatim"}))

        # Specialties >= 28 cities
        self.assertGreaterEqual(len(LOCAL_SPECIALTIES), 28)
        for city, items in LOCAL_SPECIALTIES.items():
            self.assertGreaterEqual(len(items), 2, f"{city} should have at least 2 local items")
            for it in items:
                self.assertIsInstance(it["price"], int)
                self.assertTrue(it["phys_effects"])
                self.assertTrue(it["lore"])


    # ------------------------------------------------------------------
    # 6. Non-preset city via Nominatim -> cache reuse, store-named fallback food, drink PK
    # ------------------------------------------------------------------

    def test_06_nominatim_fallback_poi_food_and_drink_pk(self):
        self.net.nominatim_results = [
            {
                "name": "云水谣古镇",
                "display_name": "云水谣古镇, 南靖县, 漳州市, 福建省, 中国",
                "lat": "24.6612",
                "lon": "117.4321",
                "address": {"country_code": "cn"},
            }
        ]
        self.net.overpass_elements = [
            {"type": "node", "id": 901, "lat": 24.6613, "lon": 117.4322, "tags": {"amenity": "restaurant", "name": "土楼人家土菜馆"}},
            {"type": "node", "id": 902, "lat": 24.6618, "lon": 117.4328, "tags": {"amenity": "cafe", "name": "溪边榕树下茶咖"}},
        ]
        self._use_provider()

        ok, msg = asyncio.run(self.we.portal_travel("云水谣古镇", now=self.t0))
        self.assertTrue(ok, msg)
        trip = self.we.get_active_trip()
        self.assertEqual(trip["map_source"], "osm")
        self.assertEqual(trip["destination_name"], "云水谣古镇")
        self.assertEqual(self.net.counts()["nominatim"], 1)

        # Cached in world_geocache -> search_places finds 'cache' source for that exact place
        found = self.we.search_places("云水谣古镇", limit=5, now=self.t0)
        self.assertTrue(found)
        self.assertTrue(any(x["source"] == "cache" for x in found))

        arr = self.t0 + 19 * 60
        self.we.advance_world_time(now=arr)
        self.assertEqual(self.we.get_state()["layer"], "portal_real")

        # Local specialties for 云水谣古镇 not preset -> uses real Overpass restaurant name in food title
        bal0 = self._balance()
        ok_f, msg_f = self.we.try_local_food(now=arr + 10)
        self.assertTrue(ok_f, msg_f)
        self.assertIn("土楼人家土菜馆", msg_f)
        self.assertIn("招牌热食", msg_f)

        # Switch POI and buy drink from cafe menu item -> drink action & hydration/sugar PK
        ok_p, msg_p = asyncio.run(self.we.go_poi("溪边榕树下茶咖", now=arr + 20))
        self.assertTrue(ok_p, msg_p)
        ok_d, msg_d = self.we.try_local_food("特调饮品", now=arr + 30)
        self.assertTrue(ok_d, msg_d)
        drink_row = next(
            r for r in self._bag_rows()
            if "特调饮品" in str(r["display_name"])
        )
        dprops = json.loads(drink_row["physical_props_json"])
        self.assertEqual(dprops["item_profile"]["category"], "drink")
        self.assertIn("drink", json.loads(drink_row["affordances_json"]))
        ok_drink, msg_drink = self.gm.consume_item_via_actor(action="drink", target_event_id=str(drink_row["event_id"]), now=arr + 40)
        self.assertTrue(ok_drink, msg_drink)
        self.assertEqual(self._feed_sum(), 0)
        self.assertEqual(self._balance(), bal0 - 26 - 26)

        # Direct drink specialty from LOCAL_SPECIALTIES (港式丝袜奶茶) via profile -> PK has caffeine/sugar depot
        self.assertEqual(LOCAL_SPECIALTIES["香港"][0]["category"], "drink")
        self.assertIn("caffeine", LOCAL_SPECIALTIES["香港"][0]["phys_effects"])

        # Not-found destination error message matches contract verbatim
        self.net.raise_nominatim = ConnectionError("nominatim down")
        # Reset to home immediate so not blocked by portal_real? portal_travel allowed from portal_real when not in transit:
        ok_nf, msg_nf = asyncio.run(self.we.portal_travel("不存在的神秘地名XYZ123", now=arr + 100))
        self.assertFalse(ok_nf)
        self.assertEqual(msg_nf, "暂时没查到「不存在的神秘地名XYZ123」的地理坐标，换个更具体的地名再试一次吧")

    def test_07_method_async_sync_contract_and_poi_id_match(self):
        for m in ("portal_travel", "refresh_trip_weather", "go_poi"):
            self.assertTrue(inspect.iscoroutinefunction(getattr(WorldEngine, m)), m)
        for m in ("sightsee", "try_local_food", "buy_souvenir", "write_travel_note", "search_places", "get_active_trip", "get_travel_snapshot"):
            self.assertFalse(inspect.iscoroutinefunction(getattr(WorldEngine, m)), m)


if __name__ == "__main__":
    unittest.main()

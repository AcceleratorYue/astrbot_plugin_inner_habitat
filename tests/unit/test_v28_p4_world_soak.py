"""P4 gate tests: world brief/event polish, WorldCausalDirector external-life sparks, and 72h offline soak.

100% offline: non-loopback sockets blocked in setUp, and the soak's geo provider is a pure local fake.
Zero LLM calls; all `llm_used` flags asserted 0.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

from core.geo_travel import OFFLINE_LANDMARKS  # noqa: E402
from core.gm_sandbox import WorldCausalDirector  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.utility_items import resolve_item_utility_profile  # noqa: E402
from core.world_engine import VILLAGE_LOCATIONS, WorldEngine  # noqa: E402
from core.world_farm_shop import (  # noqa: E402
    BUY_INTEREST_OPTIONS,
    CROPS,
    LOCAL_WORLD_EVENTS,
    LOCATION_FLAVOR_POOLS,
    NPC_NOTE_POOLS,
    build_daily_brief_local,
    estimate_unit_sell_price,
    item_interest_match,
)

EIGHT_LOCS = (
    "vil:plaza", "vil:park", "vil:beach", "vil:farm",
    "vil:market", "vil:teahouse", "vil:woods", "vil:pier",
)
EIGHT_NPCS = (
    "npc_laozhou", "npc_heshen", "npc_linjie", "npc_jiuwu",
    "npc_haibo", "npc_suyi", "npc_xiaoman", "npc_ache",
)
RECENT_EVENT_KEYS = {
    "event_id", "title", "kind", "location_id", "narrative_md",
    "status", "resolution_note", "started_at", "expires_at", "resolved_at",
}


class _OfflineFakeGeoProvider:
    """Pure in-memory geo/weather/wiki provider for portal_travel / go_poi: zero network, zero store I/O."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def geocode(self, query: str, limit: int = 5) -> list[dict]:
        self.calls.append(f"geocode:{query}")
        q = str(query or "杭州").strip() or "杭州"
        return [{
            "place_name": q,
            "address_label": f"{q} · 离线街区",
            "lat": 30.25,
            "lon": 120.16,
            "country_code": "cn",
        }]

    def read_geocache(self, query_key: str, now: float | None = None, *, ignore_ttl: bool = False):
        return None

    def nearby_pois(self, lat: float, lon: float, radius_m: int = 1500, limit: int = 20) -> list[dict]:
        self.calls.append("nearby_pois")
        base_lat, base_lon = float(lat), float(lon)
        return [
            {"poi_id": "poi_off_park", "name": "河堤柳荫小公园", "kind": "park", "lat": base_lat + 0.001, "lon": base_lon + 0.001},
            {"poi_id": "poi_off_food", "name": "巷口老汤面馆", "kind": "food", "lat": base_lat + 0.002, "lon": base_lon},
            {"poi_id": "poi_off_cafe", "name": "转角暖阳咖啡屋", "kind": "cafe", "lat": base_lat, "lon": base_lon + 0.002},
            {"poi_id": "poi_off_lm", "name": "老街钟楼广场", "kind": "landmark", "lat": base_lat - 0.001, "lon": base_lon},
        ]

    def fetch_wikipedia_summary(self, title: str, query_key: str = "") -> dict:
        self.calls.append("wiki")
        return {"title": str(title or "当地"), "summary": "这是一段离线预置的人文风物简介，讲述当地老街、河流与居民日常的故事。"}

    def fetch_weather(self, lat: float, lon: float, city_label: str = "", now: float | None = None, timeout: float = 8.0) -> dict:
        self.calls.append("weather")
        return {
            "temp_c": 18.5,
            "apparent_temp_c": 18.0,
            "weather_label": "晴间多云",
            "kind": "clear",
            "wind_kmh": 8.0,
            "utc_offset_sec": 28800,
            "timezone": "Asia/Shanghai",
            "sunrise_hour": 6.8,
            "sunset_hour": 17.2,
            "_fetched_at": float(now if now is not None else 0.0),
        }


class _OfflineTestBase(unittest.TestCase):
    def setUp(self):
        self._prev_connect = socket.socket.connect
        self._prev_connect_ex = socket.socket.connect_ex

        def _guard_connect(sock_self, address):
            if isinstance(address, tuple) and str(address[0]) in ("127.0.0.1", "::1", "localhost"):
                return self._prev_connect(sock_self, address)
            raise RuntimeError(f"OFFLINE SOCKET BLOCKED: {address!r}")

        def _guard_connect_ex(sock_self, address):
            if isinstance(address, tuple) and str(address[0]) in ("127.0.0.1", "::1", "localhost"):
                return self._prev_connect_ex(sock_self, address)
            raise RuntimeError(f"OFFLINE SOCKET CONNECT_EX BLOCKED: {address!r}")

        socket.socket.connect = _guard_connect
        socket.socket.connect_ex = _guard_connect_ex
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p4_soak_test_")
        self.root = Path(self.td.name)

    def tearDown(self):
        socket.socket.connect = self._prev_connect
        socket.socket.connect_ex = self._prev_connect_ex
        self.td.cleanup()

    def _new_store(self, name: str = "habitat.db") -> tuple[MemoryFieldStore, SpaceGM, WorldEngine]:
        db_dir = self.root / name
        db_dir.mkdir(parents=True, exist_ok=True)
        st = MemoryFieldStore(db_dir / "habitat.db")
        gm = SpaceGM(db_dir / "space", st)
        gm.ensure_dirs_and_agent_files()
        st.guard_config = {
            "bot_names": ["星澜"],
            "economy_daily_allowance": 120,
            "weather_mode": "pure_sim",
            "space_root": str(db_dir / "space"),
        }
        we = st.world_engine()
        we.config = dict(st.guard_config)
        return st, gm, we


class TestP4WorldContentAndDirector(_OfflineTestBase):
    def test_01_brief_richness_determinism_and_discount_safety(self) -> None:
        self.assertEqual(set(LOCATION_FLAVOR_POOLS.keys()), set(EIGHT_LOCS))
        for lid in EIGHT_LOCS:
            pool = LOCATION_FLAVOR_POOLS[lid]
            self.assertGreaterEqual(len(pool), 22, f"{lid} flavor pool too small: {len(pool)}")
            self.assertEqual(len(set(pool)), len(pool), f"{lid} flavor pool has duplicate templates")
        for nid in EIGHT_NPCS:
            self.assertIn(nid, NPC_NOTE_POOLS)
            self.assertGreaterEqual(len(NPC_NOTE_POOLS[nid]), 8, f"{nid} npc note pool too small")
            self.assertEqual(len(set(NPC_NOTE_POOLS[nid])), len(NPC_NOTE_POOLS[nid]))

        # Preset world event templates >= 18, all structured and carrying non-empty expire_note
        self.assertGreaterEqual(len(LOCAL_WORLD_EVENTS), 18)
        tpl_ids = [e["tpl_id"] for e in LOCAL_WORLD_EVENTS]
        self.assertEqual(len(set(tpl_ids)), len(tpl_ids), "tpl_id must be unique")
        explicit_locs = 0
        for e in LOCAL_WORLD_EVENTS:
            self.assertIn("location_id", e)
            lid = e["location_id"]
            self.assertIsInstance(lid, str)
            if lid:
                self.assertIn(lid, VILLAGE_LOCATIONS)
                explicit_locs += 1
            self.assertTrue(str(e.get("title") or "").strip())
            self.assertTrue(str(e.get("narrative_md") or "").strip())
            self.assertIsInstance(e.get("reward_rule"), dict)
            self.assertTrue(str(e.get("expire_note") or "").strip(), f"{e['tpl_id']} missing expire_note")
        self.assertGreaterEqual(explicit_locs, 18)

        # Buy-interest tags unchanged and compatible with estimate_unit_sell_price
        valid_tags = {"homemade_sweet", "fresh_veg", "shell", "fish", "curio"}
        self.assertEqual({o["tag"] for o in BUY_INTEREST_OPTIONS}, valid_tags)
        for opt in BUY_INTEREST_OPTIONS:
            self.assertGreaterEqual(float(opt["mult"]), 1.0)
            self.assertIn("1.2", opt["label"])
        craft_hit = estimate_unit_sell_price(
            display_name="手作曲奇饼干", item_key="c1",
            props={"servings_total": 2, "servings_remaining": 2, "tags": ["饼干", "甜"]},
            origin_kind="craft", buy_interest={"tag": "homemade_sweet", "mult": 1.2},
        )
        craft_base = estimate_unit_sell_price(
            display_name="手作曲奇饼干", item_key="c1",
            props={"servings_total": 2, "servings_remaining": 2, "tags": ["饼干", "甜"]},
            origin_kind="craft", buy_interest=None,
        )
        self.assertGreater(craft_hit[0], craft_base[0])
        self.assertIn("收购热潮", craft_hit[1])
        self.assertTrue(item_interest_match("shell", "月牙白贝壳", "k", {}, "gathered", True, "keepsake", ["贝壳"]))
        self.assertTrue(item_interest_match("fish", "海鲈鱼", "ihh:sea_bass", {}, "caught", False, "food", ["鱼"]))

        # Multi-day pure generator slot interpolation check (safe .replace, no leftover braces)
        start_day = datetime(2026, 1, 1, 9, 0, 0)
        weather_pool = ["晴热微风", "绵绵春雨", "薄云微凉", "小雪轻飘", "秋高气爽"]
        for i in range(90):
            dt = start_day + timedelta(days=i)
            ds = dt.strftime("%Y-%m-%d")
            w = weather_pool[i % len(weather_pool)]
            t1, s1 = build_daily_brief_local(ds, w, "")
            t2, s2 = build_daily_brief_local(ds, w, "")
            self.assertEqual((t1, s1), (t2, s2))
            self.assertIsInstance(t1, str)
            self.assertTrue(t1)
            self.assertNotIn("{", t1)
            self.assertEqual(set(s1["location_flavors"].keys()), set(EIGHT_LOCS))
            for lid, txt in s1["location_flavors"].items():
                self.assertIsInstance(txt, str)
                self.assertTrue(txt.strip())
                self.assertNotIn("{", txt)
                self.assertNotIn("}", txt)
            self.assertEqual(len(s1["npc_notes"]), 8)

        # DB-cached brief determinism + reopen store + discount non-compounding
        db_path = self.root / "brief_case" / "habitat.db"
        st, gm, we = self._new_store("brief_case")
        t0 = datetime(2026, 12, 20, 9, 0, 0).timestamp()
        try:
            b1 = we.ensure_daily_brief(now=t0)
            b2 = we.ensure_daily_brief(now=t0 + 180)
            self.assertEqual(b1, b2)
            self.assertEqual(b1["llm_used"], 0)
            self.assertIsInstance(b1["theme_text"], str) and self.assertTrue(b1["theme_text"])
            with st._lock:
                conn = st._connect()
                rows_b = conn.execute("SELECT * FROM world_daily_brief WHERE brief_date=?", (b1["brief_date"],)).fetchall()
                self.assertEqual(len(rows_b), 1)
                self.assertEqual(int(rows_b[0]["llm_used"]), 0)
                disc1 = {(str(r["shop_id"]), str(r["sku"])): float(r["discount"]) for r in conn.execute("SELECT shop_id, sku, discount FROM world_shop_stock").fetchall()}

            # Reopen store at same DB path -> identical cached brief
            st.close()
            st2 = MemoryFieldStore(db_path)
            try:
                we2 = st2.world_engine()
                b3 = we2.ensure_daily_brief(now=t0 + 3600)
                self.assertEqual(b1["brief_date"], b3["brief_date"])
                self.assertEqual(b1["theme_text"], b3["theme_text"])
                self.assertEqual(b1["summary"], b3["summary"])
                self.assertEqual(b3["llm_used"], 0)
                # Repeated same-day ensure + advance_world_time never squares discount
                for k in range(5):
                    we2.ensure_daily_brief(now=t0 + 4000 + k * 60)
                    we2.advance_world_time(now=t0 + 4000 + k * 60)
                with st2._lock:
                    disc_after = {(str(r["shop_id"]), str(r["sku"])): float(r["discount"]) for r in st2._connect().execute("SELECT shop_id, sku, discount FROM world_shop_stock").fetchall()}
                self.assertEqual(disc1, disc_after)
                self.assertTrue(all(round(d, 2) in (0.8, 0.85, 1.0) for d in disc_after.values()))
                for d in b1["summary"]["deals"]:
                    self.assertNotAlmostEqual(disc_after[(d["shop_id"], d["sku"])], float(d["discount"]) ** 2, places=4)

                # Cross-day advance -> new brief_date, valid strings, no compounded discount
                t_next = t0 + 86400.0
                we2.advance_world_time(now=t_next)
                bn = we2.ensure_daily_brief(now=t_next)
                self.assertNotEqual(bn["brief_date"], b1["brief_date"])
                self.assertIsInstance(bn["theme_text"], str)
                self.assertTrue(bn["theme_text"])
                self.assertEqual(len(bn["summary"]["location_flavors"]), 8)
                for txt in bn["summary"]["location_flavors"].values():
                    self.assertIsInstance(txt, str)
                    self.assertTrue(txt)
                    self.assertNotIn("{", txt)
                with st2._lock:
                    disc_next = [float(r["discount"]) for r in st2._connect().execute("SELECT discount FROM world_shop_stock").fetchall()]
                self.assertTrue(all(round(d, 2) in (0.8, 0.85, 1.0) for d in disc_next), f"bad cross-day discounts: {disc_next}")
            finally:
                st2.close()
                st = None
        finally:
            if st is not None:
                st.close()

    def test_02_event_expiry_resolution_and_recent_events_snapshot(self) -> None:
        st, gm, we = self._new_store("ev_case")
        t0 = datetime(2026, 12, 20, 8, 0, 0).timestamp()
        try:
            we.advance_world_time(now=t0)
            exp1 = t0 + 3600.0
            with st._lock:
                conn = st._connect()
                conn.execute(
                    "INSERT OR REPLACE INTO world_events (event_id, title, kind, location_id, narrative_md, status, started_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("ev_soak_tpl_exp", "遗落的速写本", "quest", "vil:plaza", "测试用：广场掉落速写本模板事件", "open", t0, exp1),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO world_events (event_id, title, kind, location_id, narrative_md, status, started_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("ev_soak_custom_exp", "星夜萤火茶话会", "flavor", "vil:park", "测试用：自定义标题无模板事件", "open", t0, exp1),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO world_events (event_id, title, kind, location_id, narrative_md, status, started_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("ev_soak_join_exp", "码头晨雾", "flavor", "vil:pier", "测试用：join_event 惰性过期", "open", t0, exp1),
                )

            # Advance 2 hours past expiry (1h expiry + 2h after -> t0+3h)
            t_after = t0 + 3 * 3600.0
            we.advance_world_time(now=t_after)
            ok_join_exp, _ = we.join_event("ev_soak_join_exp", now=t_after)
            self.assertFalse(ok_join_exp)

            with st._lock:
                r1 = st._connect().execute("SELECT * FROM world_events WHERE event_id='ev_soak_tpl_exp'").fetchone()
                r2 = st._connect().execute("SELECT * FROM world_events WHERE event_id='ev_soak_custom_exp'").fetchone()
                r3 = st._connect().execute("SELECT * FROM world_events WHERE event_id='ev_soak_join_exp'").fetchone()
            for r in (r1, r2, r3):
                self.assertIsNotNone(r)
                self.assertEqual(str(r["status"]), "expired")
                self.assertTrue(str(r["resolution_note"] or "").strip(), f"empty resolution_note on {r['event_id']}")
            self.assertIn("失物招领处", str(r1["resolution_note"]))
            self.assertEqual(str(r2["resolution_note"]), "「星夜萤火茶话会」的热潮渐渐过去，成了街坊闲聊里的一段小事。")

            snap = we.get_world_snapshot(now=t_after)
            self.assertIn("recent_events", snap)
            re_list = snap["recent_events"]
            self.assertIsInstance(re_list, list)
            self.assertLessEqual(len(re_list), 20)
            json.dumps(re_list, ensure_ascii=False)
            json.dumps(snap, ensure_ascii=False)

            for item in re_list:
                self.assertEqual(set(item.keys()), RECENT_EVENT_KEYS)
            recent_by_id = {e["event_id"]: e for e in re_list}
            self.assertIn("ev_soak_tpl_exp", recent_by_id)
            self.assertIn("ev_soak_custom_exp", recent_by_id)
            self.assertEqual(recent_by_id["ev_soak_tpl_exp"]["status"], "expired")
            self.assertTrue(recent_by_id["ev_soak_tpl_exp"]["resolution_note"])
            sort_keys = [e["resolved_at"] if e["resolved_at"] else e["started_at"] for e in re_list]
            self.assertEqual(sort_keys, sorted(sort_keys, reverse=True), "recent_events sort order mismatch")
        finally:
            st.close()

    def test_03_world_causal_director_external_notes_shared_budget(self) -> None:
        t0 = datetime(2026, 12, 20, 10, 0, 0).timestamp()
        today0 = datetime.fromtimestamp(t0).strftime("%Y-%m-%d")

        # A. Empty store without external experiences: identical to original empty behavior
        st_empty, _, _ = self._new_store("dir_empty")
        try:
            self.assertEqual(WorldCausalDirector.tick(st_empty, now=t0), [])
            self.assertEqual(WorldCausalDirector.tick(st_empty, now=t0 + 3600), [])
            self.assertEqual(int(st_empty.get_runtime_meta(f"director_spark_count:{today0}", "0") or 0), 0)
            cnt_th = st_empty._connect().execute("SELECT COUNT(*) FROM thought_pool WHERE source='director'").fetchone()[0]
            self.assertEqual(int(cnt_th), 0)
        finally:
            st_empty.close()

        # B. Store with recent food travel note -> first-person life thought, source='director', shared cap=2
        st, _, _ = self._new_store("dir_travel")
        try:
            with st._lock:
                st._connect().execute(
                    "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, ts) VALUES (?,?,?,?,?,?,?)",
                    ("tn_food_1", "trip_a", "real:1", "杭州", "food", "在杭州尝到了热腾腾的片儿川", t0 - 600.0),
                )
            notes1 = WorldCausalDirector.tick(st, now=t0)
            self.assertEqual(len(notes1), 1)
            txt1 = notes1[0]
            self.assertIn("片儿川", txt1)
            self.assertIsNone(re.search(r"\d", txt1), f"thought must not contain digits: {txt1}")
            self.assertNotIn("http", txt1.lower())
            rows = st._connect().execute("SELECT content, source, urge_reason, target_actor_id FROM thought_pool WHERE source='director'").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(str(rows[0]["content"]), txt1)
            self.assertEqual(str(rows[0]["source"]), "director")
            self.assertEqual(str(rows[0]["urge_reason"]), "外部世界生活见闻")
            self.assertEqual(int(st.get_runtime_meta(f"director_spark_count:{today0}", "0")), 1)

            # Repeat same day: dedup by kind + source_event_id, never exceed daily cap
            for dt_sec in (300, 1800, 7200):
                out = WorldCausalDirector.tick(st, now=t0 + dt_sec)
                self.assertEqual(out, [])
            cnt_dir = int(st._connect().execute("SELECT COUNT(*) FROM thought_pool WHERE source='director'").fetchone()[0])
            self.assertEqual(cnt_dir, 1)

            # Next day with fresh sight note: produces <=2/day and dedupes old note's source_event_id
            t_day2 = t0 + 86400.0
            today2 = datetime.fromtimestamp(t_day2).strftime("%Y-%m-%d")
            with st._lock:
                st._connect().execute(
                    "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, ts) VALUES (?,?,?,?,?,?,?)",
                    ("tn_sight_2", "trip_a", "real:1", "杭州", "sight", "在西湖边看到了粉紫色的晚霞和摇橹船", t_day2 - 300.0),
                )
            out_d2 = WorldCausalDirector.tick(st, now=t_day2)
            self.assertLessEqual(len(out_d2), 2)
            self.assertEqual(len(out_d2), 1)
            self.assertIn("晚霞", out_d2[0])
            d2_count_meta = int(st.get_runtime_meta(f"director_spark_count:{today2}", "0"))
            self.assertLessEqual(d2_count_meta, 2)

            # Stale travel note (>48h old) alone must NOT produce a candidate on a fresh store
            st_old, _, _ = self._new_store("dir_old_note")
            try:
                with st_old._lock:
                    st_old._connect().execute(
                        "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, ts) VALUES (?,?,?,?,?,?,?)",
                        ("tn_old", "trip_old", "", "", "food", "很久以前的旧见闻", t0 - 60 * 3600.0),
                    )
                self.assertEqual(WorldCausalDirector.tick(st_old, now=t0), [])
            finally:
                st_old.close()
        finally:
            st.close()

        # C. Mixed with existing craft candidate + travel note: total daily sparks never exceed original cap 2
        st_mix, _, _ = self._new_store("dir_mix")
        try:
            st_mix.touch_relation_on_chat(actor_id="u_fav_mix", actor_name="维C", ts=t0 - 500.0)
            st_mix.calibrate_relation("u_fav_mix", pinned_min_stage="偏爱", now=t0)
            st_mix.record_crafted_artifact(
                display_name="手作桂花拿铁", craft_kind="drink", servings=2, storable=False,
                location="desk", provenance="星澜亲手合成", now=t0 - 600.0,
            )
            with st_mix._lock:
                st_mix._connect().execute(
                    "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, ts) VALUES (?,?,?,?,?,?,?)",
                    ("tn_mix_1", "trip_m", "real:2", "厦门", "food", "在厦门老街吃到一碗热乎乎的花生汤", t0 - 900.0),
                )
            for day_off in range(4):
                td = t0 + day_off * 86400.0
                tstr = datetime.fromtimestamp(td).strftime("%Y-%m-%d")
                for sub in range(5):
                    WorldCausalDirector.tick(st_mix, now=td + sub * 1800.0)
                sc = int(st_mix.get_runtime_meta(f"director_spark_count:{tstr}", "0") or 0)
                self.assertLessEqual(sc, 2, f"daily spark budget exceeded on day {day_off}: {sc}")
            director_total = int(st_mix._connect().execute("SELECT COUNT(*) FROM thought_pool WHERE source='director'").fetchone()[0])
            self.assertLessEqual(director_total, 8)
        finally:
            st_mix.close()

    def test_05_frontend_chronicle_and_button_increment(self) -> None:
        app_path = ROOT / "views" / "habitatConsole" / "app.js"
        raw = app_path.read_bytes()
        self.assertEqual(raw.count(b"\r\n"), 0, "app.js must preserve LF line endings")
        txt = raw.decode("utf-8")
        self.assertIn("recent_events", txt)
        self.assertIn("w.recent_events", txt)
        self.assertIn("小镇纪事（最近发生的事）", txt)
        self.assertIn("小镇最近风平浪静，新的故事正在悄悄酝酿。", txt)
        self.assertIn("进行中", txt)
        self.assertIn("已完成", txt)
        self.assertIn("已落幕", txt)
        self.assertIn("btn-open-town-panel", txt)
        self.assertIn("🗺 小镇面板", txt)
        self.assertIn('openDrawer("world_overview")', txt)
        node = shutil.which("node")
        self.assertIsNotNone(node, "node executable required for syntax check")
        proc = subprocess.run([node, "--check", str(app_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"node --check failed: {proc.stderr}")


class TestP4World72HourSoak(_OfflineTestBase):
    """72-hour, 144-tick continuous simulation against real backend methods (no mocks on world methods)."""

    def _relation_stats(self, st: MemoryFieldStore) -> tuple[int, int, int, int]:
        with st._lock:
            r = st._connect().execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(feed_count),0) AS fc, COALESCE(SUM(affection_evidence),0) AS aff FROM relation_evidence"
            ).fetchone()
            shop_rows = st._connect().execute(
                "SELECT COUNT(*) FROM relation_evidence WHERE actor_id LIKE 'shop:%' OR actor_id LIKE 'trip:%' OR actor_id LIKE 'npc:%' OR actor_id='self'"
            ).fetchone()[0]
        return int(r["n"]), int(r["fc"]), int(r["aff"]), int(shop_rows)

    def _check_invariants(self, st: MemoryFieldStore, we: WorldEngine, t: float, rel_base: tuple[int, int, int, int]) -> None:
        with st._lock:
            conn = st._connect()
            wrow = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
            self.assertIsNotNone(wrow, f"missing wallet at t={t}")
            bal = int(wrow["balance"] or 0)
            # a. balance >= 0
            self.assertGreaterEqual(bal, 0, f"wallet negative at t={t}: {bal}")
            srow = conn.execute("SELECT COALESCE(SUM(delta),0) FROM world_ledger").fetchone()
            sum_delta = int(srow[0] or 0)
            # b. balance == SUM(delta) + 120 initial seed
            self.assertEqual(bal, sum_delta + 120, f"ledger conservation broken at t={t}: bal={bal}, sum_delta={sum_delta}")
            lrow = conn.execute("SELECT balance_after FROM world_ledger ORDER BY id DESC LIMIT 1").fetchone()
            # c. latest ledger balance_after == balance
            if lrow is not None:
                self.assertEqual(int(lrow["balance_after"]), bal, f"ledger balance_after mismatch at t={t}")
            # d. item_provenance qty_remaining >= 0
            neg_prov = int(conn.execute("SELECT COUNT(*) FROM item_provenance WHERE qty_remaining < 0").fetchone()[0] or 0)
            self.assertEqual(neg_prov, 0, f"negative qty_remaining provenance rows at t={t}: {neg_prov}")
            # e. active items servings_remaining >= 0
            item_rows = conn.execute(
                "SELECT item_id, physical_props_json FROM items_state WHERE status NOT IN ('consumed','archived','trashed')"
            ).fetchall()
            for ir in item_rows:
                try:
                    props = json.loads(ir["physical_props_json"] or "{}")
                except Exception:
                    props = {}
                rem = int(props.get("servings_remaining", props.get("servings_total", 1)) or 0)
                self.assertGreaterEqual(rem, 0, f"negative servings_remaining on {ir['item_id']} at t={t}: {rem}")
            # f. in_transit_until not overdue by more than 1800s after advance_world_time
            srow2 = conn.execute("SELECT in_transit_until FROM world_state WHERE id=1").fetchone()
            iu = float(srow2["in_transit_until"] or 0.0) if srow2 else 0.0
            if iu > 0:
                self.assertLessEqual(t - iu, 1800.0, f"travel overdue >1800s at t={t}, in_transit_until={iu}")
            # g. world_daily_brief <= 1 row per date and llm_used == 0
            dup_brief = conn.execute(
                "SELECT COUNT(*) FROM (SELECT brief_date FROM world_daily_brief GROUP BY brief_date HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            self.assertEqual(int(dup_brief or 0), 0, f"duplicate daily brief rows at t={t}")
            llm_brief = int(conn.execute("SELECT COUNT(*) FROM world_daily_brief WHERE llm_used != 0").fetchone()[0] or 0)
            self.assertEqual(llm_brief, 0, f"brief with llm_used != 0 at t={t}")
            # extra non-gift gift_credited guard
            bad_credit = int(conn.execute(
                "SELECT COUNT(*) FROM item_provenance WHERE origin_kind NOT IN ('gift','mail') AND COALESCE(gift_credited,0) != 0"
            ).fetchone()[0] or 0)
            self.assertEqual(bad_credit, 0, f"non-gift item credited gift at t={t}")

        # h. real-person relation feed_count / affection never inflated by self eating, no shop/trip/npc rows
        rel_now = self._relation_stats(st)
        self.assertEqual(rel_now[1], rel_base[1], f"feed_count changed at t={t}: {rel_base} -> {rel_now}")
        self.assertEqual(rel_now[2], rel_base[2], f"affection_evidence changed at t={t}: {rel_base} -> {rel_now}")
        self.assertEqual(rel_now[3], 0, f"shop:/trip:/npc:/self relation rows created at t={t}")

    @staticmethod
    def _is_edible_row(r, props: dict) -> str | None:
        """Return 'eat', 'drink' or None for an items_state row."""
        ip = props.get("item_profile") if isinstance(props.get("item_profile"), dict) else {}
        ined = bool(props.get("inedible", ip.get("inedible", False)))
        ns = str(props.get("namespace_id") or "")
        cat = str(ip.get("category") or props.get("category") or "").lower()
        ikey = str(r["item_key"] or "")
        if ined or ns.startswith(("curio:", "decor:", "util:", "seed:")) or cat in {"utility", "keepsake", "curio", "decor", "ingredient"} or props.get("is_seed") or ikey.startswith("seed_"):
            return None
        pe = ip.get("phys_effects") if isinstance(ip.get("phys_effects"), dict) else props.get("phys_effects", {})
        pe = pe if isinstance(pe, dict) else {}
        sat = float(pe.get("satiety", 0.0) or 0.0)
        hyd = float(pe.get("hydration", 0.0) or 0.0)
        if cat == "drink" or (hyd > 0 and hyd >= sat):
            return "drink"
        return "eat"

    def test_04_72h_soak_random_life_simulation(self) -> None:
        st, gm, we = self._new_store("soak72")
        we.geo_provider = _OfflineFakeGeoProvider()
        rng = random.Random(20261226)
        t0 = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0).timestamp()
        stats = {
            "ticks": 0, "actions_attempted": {}, "actions_succeeded": {},
            "in_transit_ticks": 0, "utility_use_ok": 0, "director_spark_total_created": 0,
        }

        def _note(act: str, ok: bool) -> None:
            stats["actions_attempted"][act] = stats["actions_attempted"].get(act, 0) + 1
            if ok:
                stats["actions_succeeded"][act] = stats["actions_succeeded"].get(act, 0) + 1

        def _active_item_rows(where_extra: str = "") -> list:
            q = "SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed')"
            if where_extra:
                q += f" AND ({where_extra})"
            with st._lock:
                return st._connect().execute(q).fetchall()

        def _utility_item_rows() -> list:
            out: list = []
            for r in _active_item_rows():
                try:
                    props = json.loads(r["physical_props_json"] or "{}")
                except Exception:
                    props = {}
                if resolve_item_utility_profile(str(r["display_name"]), str(r["item_key"]), props) is not None:
                    out.append(r)
            return out

        def _eat_one_from_locations(locs: tuple[str, ...] | None, t_act: float, prefer_strawberry: bool = False) -> bool:
            rows = _active_item_rows()
            edible: list[tuple[object, str]] = []
            for r in rows:
                loc = str(r["location"] or "")
                if locs is not None and loc not in locs:
                    continue
                try:
                    props = json.loads(r["physical_props_json"] or "{}")
                except Exception:
                    props = {}
                rem = int(props.get("servings_remaining", props.get("servings_total", 1)) or 0)
                if rem <= 0:
                    continue
                act = self._is_edible_row(r, props)
                if act is not None:
                    edible.append((r, act))
            if not edible:
                return False
            if prefer_strawberry:
                sb = [x for x in edible if "草莓" in str(x[0]["display_name"])]
                if sb:
                    edible = sb
            r_pick, act_pick = edible[0] if prefer_strawberry else rng.choice(edible)
            ok, _msg = gm.consume_item_via_actor(
                action=act_pick, target_event_id=str(r_pick["event_id"]), portions=1, now=t_act,
            )
            _note(act_pick, ok)
            return bool(ok)

        try:
            # Seed world at simulated t0 (wallet 120, ledger empty, brief of day seeded)
            we.advance_world_time(now=t0)
            rel_base = self._relation_stats(st)
            self.assertEqual(rel_base, (0, 0, 0, 0))
            self._check_invariants(st, we, t0, rel_base)

            # Pre-soak explicit check: buy 5 strawberries at shop_grocery and eat all 5 -> zero relation credit
            we.go_to("vil:market", now=t0)
            st_st = we.get_state()
            t_arr = max(t0 + 60.0, float(st_st["in_transit_until"] or (t0 + 600.0)) + 10.0)
            st.advance_time(now=t_arr)
            we.advance_world_time(now=t_arr)
            ok_b, msg_b = we.buy("food_strawberry", shop_id="shop_grocery", count=5, now=t_arr)
            self.assertTrue(ok_b, f"pre-soak buy 5 strawberries failed: {msg_b}")
            self._check_invariants(st, we, t_arr, rel_base)
            eaten_sb = 0
            for k in range(5):
                if _eat_one_from_locations(("bag",), t_arr + 60.0 * (k + 1), prefer_strawberry=True):
                    eaten_sb += 1
            self.assertEqual(eaten_sb, 5, f"expected to eat 5 self-bought strawberries, ate {eaten_sb}")
            t_after_sb = t_arr + 400.0
            st.advance_time(now=t_after_sb)
            we.advance_world_time(now=t_after_sb)
            self._check_invariants(st, we, t_after_sb, rel_base)
            self.assertEqual(self._relation_stats(st), (0, 0, 0, 0))

            # Align simulation onto exact 72h grid (t0 + k*1800, 144 ticks); strawberry test ran inside first interval.
            # Ensure store clock is at t0 before starting exact grid (we re-create a clean world clock base):
            # Since advance_time only decays forward, start grid from t_start = t_after_sb rounded to step boundary.
            t_start = t0 + 1800.0  # first grid tick is t_start + 1800 = t0 + 3600 (all > t_after_sb)
            step = 30 * 60
            t_prev = t_after_sb
            min_bal_seen = 10**9
            max_bal_seen = -10**9
            brief_dates: set[str] = set()

            for i in range(144):
                t = t_start + (i + 1) * step
                self.assertGreater(t, t_prev)
                st.advance_time(now=t)
                we.advance_world_time(now=t)
                stats["ticks"] += 1
                t_prev = t

                st_now = we.get_state()
                iu = float(st_now.get("in_transit_until") or 0.0)
                in_transit = iu > t  # use simulated clock t (get_state.in_transit compares against wall clock)
                layer = str(st_now.get("layer") or "home")
                cur_loc = str(st_now.get("location_id") or "home:room")
                hour = datetime.fromtimestamp(t).hour

                if in_transit:
                    stats["in_transit_ticks"] += 1
                    roll = rng.random()
                    if roll < 0.20:
                        _eat_one_from_locations(("bag",), t)
                    # remaining 80%: just advance time (already advanced above)
                elif layer == "home":
                    choice = rng.choices(
                        ["go_village", "portal", "eat_home", "idle"],
                        weights=[35, 10, 20, 35],
                        k=1,
                    )[0]
                    if choice == "go_village":
                        dst = rng.choice(list(VILLAGE_LOCATIONS.keys()))
                        ok, _ = we.go_to(dst, now=t)
                        _note("go_to", ok)
                    elif choice == "portal":
                        dest_lm = rng.choice(OFFLINE_LANDMARKS)
                        dest = str(dest_lm["place_name"])
                        ok, _ = asyncio.run(we.portal_travel(destination=dest, now=t))
                        _note("portal_travel", ok)
                    elif choice == "eat_home":
                        _eat_one_from_locations(("bag", "fridge", "pantry"), t)
                    else:
                        pass
                elif layer == "village":
                    plots = we.list_plots(now=t)
                    ripe_plots = [p for p in plots if str(p.get("stage") or "") == "ripe"]
                    empty_plots = [p for p in plots if str(p.get("stage") or "") == "empty"]
                    seed_crops: list[str] = []
                    for r in _active_item_rows():
                        try:
                            props = json.loads(r["physical_props_json"] or "{}")
                        except Exception:
                            props = {}
                        if props.get("is_seed") and int(props.get("servings_remaining", 1) or 0) > 0:
                            ck = str(props.get("seed_crop") or "")
                            if ck:
                                seed_crops.append(ck)

                    # Shop availability at current location
                    with st._lock:
                        shop_rows = st._connect().execute(
                            "SELECT shop_id FROM world_shops WHERE location_id=? ORDER BY shop_id", (cur_loc,)
                        ).fetchall()
                    shop_ids_here = [str(sr["shop_id"]) for sr in shop_rows]
                    evs_v = we.get_active_events(now=t)
                    here_evs_v = [e for e in evs_v if e.get("location_id") in (cur_loc, "")]

                    # Priority farm chores first, then weighted village activities
                    did_chore = False
                    if ripe_plots and rng.random() < 0.55:
                        p_r = rng.choice(ripe_plots)
                        ok, _ = we.harvest(int(p_r["plot_index"]), now=t)
                        _note("harvest", ok)
                        did_chore = True
                    elif not did_chore and empty_plots and seed_crops and rng.random() < 0.50:
                        p_e = rng.choice(empty_plots)
                        ok, _ = we.plant(int(p_e["plot_index"]), rng.choice(seed_crops), now=t)
                        _note("plant", ok)
                        did_chore = True

                    if not did_chore or rng.random() < 0.30:
                        opts: list[tuple[str, int]] = [
                            ("go_village", 22), ("gather", 12), ("fish", 6),
                            ("join_event", 40 if here_evs_v else 10), ("water", 6),
                        ]
                        if shop_ids_here:
                            opts.extend([("buy", 25), ("sell", 25)])
                        opts.append(("go_home", 45 if (hour >= 22 or hour < 6) else 8))
                        v_act = rng.choices([o[0] for o in opts], weights=[o[1] for o in opts], k=1)[0]

                        if v_act == "go_village":
                            # 45% of strolls head toward a place with an active local event so join_event lands naturally
                            ev_dests = [e["location_id"] for e in we.get_active_events(now=t) if e.get("location_id") in VILLAGE_LOCATIONS]
                            if ev_dests and rng.random() < 0.45:
                                dst_go = str(rng.choice(ev_dests))
                            else:
                                dst_go = rng.choice(list(VILLAGE_LOCATIONS.keys()))
                            ok, _ = we.go_to(dst_go, now=t)
                            _note("go_to", ok)
                        elif v_act == "gather":
                            ok, _ = we.gather(now=t)
                            _note("gather", ok)
                        elif v_act == "fish":
                            ok, _ = we.fish(now=t)
                            _note("fish", ok)
                        elif v_act == "join_event":
                            pool_ev = here_evs_v or evs_v
                            if pool_ev:
                                ev_pick = rng.choice(pool_ev)
                                ok, _ = we.join_event(str(ev_pick["event_id"]), now=t)
                                _note("join_event", ok)
                            else:
                                ok, _ = we.join_event("ev_nonexistent", now=t)
                                _note("join_event", ok)
                        elif v_act == "water":
                            non_empty = [p for p in plots if str(p.get("stage") or "") != "empty"]
                            if non_empty:
                                p_w = rng.choice(non_empty)
                                ok, _ = we.water(int(p_w["plot_index"]), now=t)
                                _note("water", ok)
                        elif v_act == "buy":
                            sid = rng.choice(shop_ids_here)
                            with st._lock:
                                srows = st._connect().execute(
                                    "SELECT sku, unit_price, discount, category FROM world_shop_stock WHERE shop_id=? AND category IN ('food','drink','seed','utility') ORDER BY unit_price ASC LIMIT 10",
                                    (sid,),
                                ).fetchall()
                            if srows:
                                # occasionally buy fishing rod when in market so fishing has a chance to work
                                if cur_loc == "vil:market" and rng.random() < 0.2:
                                    sku_pick = "util_fishing_rod"
                                else:
                                    sku_pick = str(rng.choice(srows)["sku"])
                                ok, _ = we.buy(sku_pick, shop_id=sid, count=1, now=t)
                                _note("buy", ok)
                        elif v_act == "sell":
                            preview = [p for p in we.sell_list_preview(40, now=t) if not p.get("is_gift_item")]
                            if preview:
                                sell_row = rng.choice(preview)
                                ok, _ = we.sell(str(sell_row["item_id"]), portions=1, now=t)
                                _note("sell", ok)
                        elif v_act == "go_home":
                            ok, _ = we.go_to("home", now=t)
                            _note("go_to_home", ok)

                    # Randomly test utility items outdoors in village
                    if rng.random() < 0.22:
                        u_rows = _utility_item_rows()
                        if u_rows:
                            ur = rng.choice(u_rows)
                            ok_u, _ = st.use_utility_item(str(ur["item_id"]), now=t)
                            _note("use_utility", ok_u)
                            if ok_u:
                                stats["utility_use_ok"] += 1
                elif layer == "portal_real":
                    choice = rng.choices(
                        ["sightsee", "food", "souvenir", "poi", "go_home", "go_village"],
                        weights=[25, 18, 18, 16, 12, 11],
                        k=1,
                    )[0]
                    if choice == "sightsee":
                        ok, _ = we.sightsee(now=t)
                        _note("sightsee", ok)
                    elif choice == "food":
                        bal_now = int(we.get_wallet(now=t).get("balance") or 0)
                        ok, _ = we.try_local_food(food_choice="", now=t) if bal_now >= 20 else (False, "")
                        _note("try_local_food", ok)
                    elif choice == "souvenir":
                        ok, _ = we.buy_souvenir(now=t)
                        _note("buy_souvenir", ok)
                    elif choice == "poi":
                        trip = we.get_active_trip()
                        pois: list = []
                        if trip:
                            raw_p = trip.get("pois_json")
                            if isinstance(raw_p, str):
                                try:
                                    raw_p = json.loads(raw_p)
                                except Exception:
                                    raw_p = []
                            if isinstance(raw_p, list):
                                pois = [p for p in raw_p if isinstance(p, dict) and p.get("name")]
                        if pois:
                            p_name = str(rng.choice(pois)["name"])
                            ok, _ = asyncio.run(we.go_poi(poi_name=p_name, now=t))
                            _note("go_poi", ok)
                        else:
                            ok, _ = asyncio.run(we.go_poi(poi_name="公园", now=t))
                            _note("go_poi", ok)
                    elif choice == "go_home":
                        ok, _ = we.go_to("home", now=t)
                        _note("go_to_home", ok)
                    else:
                        ok, _ = we.go_to(rng.choice(list(VILLAGE_LOCATIONS.keys())), now=t)
                        _note("go_to", ok)

                    if rng.random() < 0.15:
                        u_rows = _utility_item_rows()
                        if u_rows:
                            ur = rng.choice(u_rows)
                            ok_u, _ = st.use_utility_item(str(ur["item_id"]), now=t)
                            _note("use_utility", ok_u)
                            if ok_u:
                                stats["utility_use_ok"] += 1
                else:
                    # Any other layer: just go home
                    ok, _ = we.go_to("home", now=t)
                    _note("go_to_home", ok)

                # Every 6 ticks let the causal director run on accumulated real travel notes within budget
                if (i + 1) % 6 == 0:
                    d_before = int(st.get_runtime_meta(f"director_spark_count:{datetime.fromtimestamp(t).strftime('%Y-%m-%d')}", "0") or 0)
                    out_d = WorldCausalDirector.tick(st, now=t)
                    stats["director_spark_total_created"] += len(out_d)
                    tstr = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
                    d_after = int(st.get_runtime_meta(f"director_spark_count:{tstr}", "0") or 0)
                    self.assertLessEqual(d_after, 2, f"director daily spark cap exceeded at t={t}")
                    self.assertLessEqual(d_after - d_before, 2)
                    for txt_d in out_d:
                        self.assertIsNone(re.search(r"\d", txt_d), f"world life thought has digits: {txt_d}")

                # Global invariants every tick
                self._check_invariants(st, we, t, rel_base)
                bal_now = int(we.get_wallet(now=t).get("balance") or 0)
                min_bal_seen = min(min_bal_seen, bal_now)
                max_bal_seen = max(max_bal_seen, bal_now)
                brief_dates.add(datetime.fromtimestamp(t).strftime("%Y-%m-%d"))

            # Post-soak snapshot & travel/journal checks
            t_end = t_start + 144 * step
            snap = we.get_world_snapshot(now=t_end)
            json.dumps(snap, ensure_ascii=False)
            with st._lock:
                conn = st._connect()
                ledger_cnt = int(conn.execute("SELECT COUNT(*) FROM world_ledger").fetchone()[0] or 0)
                trips_cnt = int(conn.execute("SELECT COUNT(*) FROM world_trips").fetchone()[0] or 0)
                notes_cnt = int(conn.execute("SELECT COUNT(*) FROM world_travel_notes").fetchone()[0] or 0)
                ev_completed = int(conn.execute("SELECT COUNT(*) FROM world_events WHERE status='completed'").fetchone()[0] or 0)
                ev_expired = int(conn.execute("SELECT COUNT(*) FROM world_events WHERE status='expired'").fetchone()[0] or 0)
                brief_cnt = int(conn.execute("SELECT COUNT(*) FROM world_daily_brief").fetchone()[0] or 0)
                grown_items = int(conn.execute(
                    "SELECT COUNT(*) FROM item_provenance WHERE origin_kind='grown'"
                ).fetchone()[0] or 0)
                gathered_items = int(conn.execute(
                    "SELECT COUNT(*) FROM item_provenance WHERE origin_kind='gathered'"
                ).fetchone()[0] or 0)

            summary = {
                "sim_span_hours": 72,
                "sim_ticks": stats["ticks"],
                "min_balance": min_bal_seen,
                "max_balance": max_bal_seen,
                "final_balance": int(snap["wallet"]["balance"]),
                "ledger_rows": ledger_cnt,
                "world_trips": trips_cnt,
                "travel_notes": notes_cnt,
                "events_completed": ev_completed,
                "events_expired": ev_expired,
                "brief_rows": brief_cnt,
                "brief_distinct_dates": len(brief_dates),
                "grown_provenance_batches": grown_items,
                "gathered_provenance_batches": gathered_items,
                "in_transit_ticks": stats["in_transit_ticks"],
                "utility_use_ok": stats["utility_use_ok"],
                "director_sparks_created": stats["director_spark_total_created"],
                "attempts": stats["actions_attempted"],
                "succeeded": stats["actions_succeeded"],
            }
            print("SOAK_SUMMARY_JSON=" + json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)

            # Sanity assertions on simulation coverage: real activities actually happened across 72h
            self.assertEqual(stats["ticks"], 144)
            self.assertEqual(rel_base, self._relation_stats(st))
            self.assertGreaterEqual(brief_cnt, 3, "72h span must cross into at least 3 calendar dates")
            self.assertLessEqual(len(snap["recent_events"]), 20)
        finally:
            st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

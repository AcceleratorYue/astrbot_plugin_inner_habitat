"""World engine core: v11 schema DDL, idempotent seed and three-layer world state machine.

Layers:
- `home`       : 海畔阁楼（indoor home，原空间）
- `village`    : 星湾小镇（virtual settlement: plaza/park/beach/farm/market/teahouse/woods/pier）
- `portal_real`: 次元传送门后的真实地理场景

Design invariants:
- SQLite tables + `space_events` ledger are the single source of truth.
- Wallet and ledger updates are always in the SAME SQLite transaction (`BEGIN IMMEDIATE` ... `COMMIT`).
- Daily allowance grant is idempotent by local date (`last_allowance_date`).
- Default NPC & director modes are pure local templates (zero extra LLM calls).
"""
from __future__ import annotations

import json
import math
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA_V11_VERSION = 11
DEFAULT_ALLOWANCE_DAILY = 120
INITIAL_WALLET_BALANCE = 120
CURRENCY_NAME = "星贝"
VILLAGE_NAME = "星湾小镇"
PORTAL_NAME = "月汐传送门"

VILLAGE_LOCATIONS: dict[str, dict[str, Any]] = {
    "vil:plaza": {"name": "海湾小广场", "short": "小广场", "desc": "铺着浅色鹅卵石的海湾小广场，中央立着一座微微发光的月汐传送门，公告栏上贴着今日小镇的新鲜事。", "adj": {"vil:market": 6, "vil:park": 8, "vil:beach": 12, "vil:teahouse": 5}},
    "vil:park": {"name": "海风公园", "short": "公园", "desc": "种满绿植和长椅的海风公园，树影摇晃，常有猫咪趴在墙头晒太阳。", "adj": {"vil:plaza": 8, "vil:beach": 10, "vil:farm": 12, "vil:woods": 15}},
    "vil:beach": {"name": "月汐海滩", "short": "海滩", "desc": "细软白沙铺开的月汐海滩，海浪一层层推上岸，礁石缝里藏着贝壳和海玻璃。", "adj": {"vil:plaza": 12, "vil:park": 10, "vil:pier": 6}},
    "vil:farm": {"name": "半山花田农场", "short": "农场", "desc": "半山腰整整齐齐的菜畦与花田，泥土松软，空气里都是青草和露水的味道。", "adj": {"vil:park": 12, "vil:market": 14, "vil:woods": 15}},
    "vil:market": {"name": "集市商店街", "short": "集市", "desc": "热闹的小商店街，杂货铺、种子铺、日用百货和奇物寄卖行一家挨着一家，招牌被海风吹得轻轻晃。", "adj": {"vil:plaza": 6, "vil:farm": 14, "vil:teahouse": 4}},
    "vil:teahouse": {"name": "街角茶馆咖啡屋", "short": "茶馆", "desc": "街角一间暖灯常亮的小茶咖馆，玻璃窗上总浮着薄薄的热气。", "adj": {"vil:plaza": 5, "vil:market": 4}},
    "vil:woods": {"name": "后山树林与溪边", "short": "后山", "desc": "郁郁葱葱的后山树林，一条小溪顺着石头流过；入了夜林子里黑漆漆的，得拿手电照路。", "adj": {"vil:park": 15, "vil:farm": 15, "vil:pier": 22}},
    "vil:pier": {"name": "旧渔港栈桥", "short": "渔港", "desc": "木桩搭成的旧渔港栈桥伸进海湾深处，渔船随着水波轻轻晃，空气里有淡淡的海盐味。", "adj": {"vil:beach": 6, "vil:woods": 22}},
}

WORLD_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS world_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    layer TEXT NOT NULL DEFAULT 'home',
    location_id TEXT NOT NULL DEFAULT 'home:room',
    location_name TEXT NOT NULL DEFAULT '海畔阁楼',
    region_label TEXT NOT NULL DEFAULT '星海湾',
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    timezone_offset_min INTEGER NOT NULL DEFAULT 480,
    arrived_at REAL NOT NULL DEFAULT 0.0,
    in_transit_until REAL NOT NULL DEFAULT 0.0,
    transit_from_name TEXT NOT NULL DEFAULT '',
    transit_target_json TEXT NOT NULL DEFAULT '{}',
    return_layer TEXT NOT NULL DEFAULT 'home',
    return_location_id TEXT NOT NULL DEFAULT 'home:room',
    weather_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_wallet (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    balance INTEGER NOT NULL DEFAULT 0,
    allowance_daily INTEGER NOT NULL DEFAULT 120,
    last_allowance_date TEXT NOT NULL DEFAULT '',
    total_earned INTEGER NOT NULL DEFAULT 0,
    total_spent INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    delta INTEGER NOT NULL,
    kind TEXT NOT NULL,
    item_id TEXT NOT NULL DEFAULT '',
    item_name TEXT NOT NULL DEFAULT '',
    counterparty TEXT NOT NULL DEFAULT '',
    balance_after INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_world_ledger_ts ON world_ledger (ts DESC);

CREATE TABLE IF NOT EXISTS world_plots (
    plot_index INTEGER PRIMARY KEY,
    seed_item_id TEXT NOT NULL DEFAULT '',
    crop_item_id TEXT NOT NULL DEFAULT '',
    crop_name TEXT NOT NULL DEFAULT '',
    planted_at REAL NOT NULL DEFAULT 0.0,
    stage TEXT NOT NULL DEFAULT 'empty',
    watered_at REAL NOT NULL DEFAULT 0.0,
    water_boost_sec REAL NOT NULL DEFAULT 0.0,
    water_count_stage INTEGER NOT NULL DEFAULT 0,
    quality REAL NOT NULL DEFAULT 1.0,
    ready_at REAL NOT NULL DEFAULT 0.0,
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_npcs (
    npc_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    location_id TEXT NOT NULL,
    personality_md TEXT NOT NULL DEFAULT '',
    speech_style TEXT NOT NULL DEFAULT '',
    favorite_tags_json TEXT NOT NULL DEFAULT '[]',
    work_hours_json TEXT NOT NULL DEFAULT '{}',
    shop_id TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS world_npc_relations (
    npc_id TEXT PRIMARY KEY,
    familiarity REAL NOT NULL DEFAULT 0.0,
    warmth REAL NOT NULL DEFAULT 0.0,
    chat_count INTEGER NOT NULL DEFAULT 0,
    last_talk_summary TEXT NOT NULL DEFAULT '',
    known_facts_json TEXT NOT NULL DEFAULT '[]',
    recent_line_keys_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_shops (
    shop_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    location_id TEXT NOT NULL,
    shop_kind TEXT NOT NULL,
    npc_owner_id TEXT NOT NULL DEFAULT '',
    restock_hour INTEGER NOT NULL DEFAULT 6
);

CREATE TABLE IF NOT EXISTS world_shop_stock (
    shop_id TEXT NOT NULL,
    sku TEXT NOT NULL,
    item_def_id TEXT NOT NULL DEFAULT '',
    custom_spec_json TEXT NOT NULL DEFAULT '{}',
    display_name TEXT NOT NULL,
    unit_price INTEGER NOT NULL,
    stock INTEGER NOT NULL DEFAULT -1,
    max_stock INTEGER NOT NULL DEFAULT -1,
    discount REAL NOT NULL DEFAULT 1.0,
    category TEXT NOT NULL DEFAULT 'general',
    updated_at REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (shop_id, sku)
);

CREATE TABLE IF NOT EXISTS world_daily_brief (
    brief_date TEXT PRIMARY KEY,
    theme_text TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL DEFAULT 0.0,
    llm_used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS world_events (
    event_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'flavor',
    location_id TEXT NOT NULL DEFAULT '',
    narrative_md TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    choices_json TEXT NOT NULL DEFAULT '{}',
    reward_rule_json TEXT NOT NULL DEFAULT '{}',
    started_at REAL NOT NULL DEFAULT 0.0,
    expires_at REAL NOT NULL DEFAULT 0.0,
    resolved_at REAL NOT NULL DEFAULT 0.0,
    resolution_note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'local_director'
);
CREATE INDEX IF NOT EXISTS idx_world_events_status ON world_events (status, expires_at);

CREATE TABLE IF NOT EXISTS world_trips (
    trip_id TEXT PRIMARY KEY,
    destination_input TEXT NOT NULL DEFAULT '',
    destination_name TEXT NOT NULL,
    address_label TEXT NOT NULL DEFAULT '',
    country_code TEXT NOT NULL DEFAULT '',
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    timezone TEXT NOT NULL DEFAULT '',
    utc_offset_sec INTEGER NOT NULL DEFAULT 28800,
    map_source TEXT NOT NULL DEFAULT 'osm',
    weather_json TEXT NOT NULL DEFAULT '{}',
    cultural_json TEXT NOT NULL DEFAULT '{}',
    pois_json TEXT NOT NULL DEFAULT '[]',
    current_poi_id TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL DEFAULT 0.0,
    ended_at REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'active',
    highlights_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_world_trips_status ON world_trips (status, started_at DESC);

CREATE TABLE IF NOT EXISTS world_geocache (
    query_key TEXT PRIMARY KEY,
    place_name TEXT NOT NULL,
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    address_label TEXT NOT NULL DEFAULT '',
    cultural_json TEXT NOT NULL DEFAULT '{}',
    raw_json TEXT NOT NULL DEFAULT '[]',
    cached_at REAL NOT NULL DEFAULT 0.0,
    ttl_sec REAL NOT NULL DEFAULT 2592000
);

CREATE TABLE IF NOT EXISTS world_travel_notes (
    note_id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL DEFAULT '',
    location_id TEXT NOT NULL DEFAULT '',
    location_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'sight',
    summary TEXT NOT NULL DEFAULT '',
    photo_path TEXT NOT NULL DEFAULT '',
    journal_file TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_world_travel_notes_trip ON world_travel_notes (trip_id, ts DESC);
"""

BUILTIN_NPC_SEEDS: list[dict[str, Any]] = [
    ("npc_laozhou", "老周", "海风公园园丁", "vil:park", "温和慢吞吞、说话爱带花草比喻、慈祥的老园丁，把公园的花草当孩子疼。", "温和、慢悠悠、爱说花草比方", ["花", "茶", "园艺", "书"], "shop_seed"),
    ("npc_heshen", "禾婶", "半山农场主", "vil:farm", "爽利大嗓门、热心肠的农场主，直来直去，最看不得土地荒着。", "爽利、热心、嗓门亮", ["蔬菜", "谷物", "乡土点心"], "shop_seed"),
    ("npc_linjie", "林姐", "集市杂货食材铺老板", "vil:market", "精明爽快、会做生意、对熟客照顾周到的铺面老板娘。", "爽快、精明、会吆喝", ["甜点", "零食", "实惠好物"], "shop_grocery"),
    ("npc_jiuwu", "旧物先生", "奇物寄卖行老板", "vil:market", "儒雅神秘、慢条斯理的旧物店老板，喜欢给每件旧物编一段来历故事。", "儒雅、慢条斯理、爱讲故事", ["奇物", "贝壳", "手作摆件", "旧书"], "shop_curio"),
    ("npc_haibo", "海伯", "月汐海滩老渔夫", "vil:beach", "豪迈爽朗的老渔夫，常年与海打交道，最会看潮汐和挑鱼。", "豪迈、嗓门亮、爱讲海上故事", ["鲜鱼", "热汤", "贝壳"], "shop_fishery"),
    ("npc_suyi", "苏姨", "街角茶馆咖啡屋老板娘", "vil:teahouse", "温柔细致、轻声细语、记性极好的茶咖馆老板娘，记得每位熟客的口味。", "温柔、轻声细语、贴心", ["茶饮", "咖啡", "精致甜点"], "shop_teahouse"),
    ("npc_xiaoman", "小满", "海湾广场邮差少女", "vil:plaza", "活泼爱跑腿的邮差少女，消息灵通，满肚子小镇的新鲜八卦。", "活泼、叽叽喳喳、好奇心强", ["糖果", "小玩意", "旅行见闻"], ""),
    ("npc_ache", "阿澈", "广场画画青年 / 传送门向导", "vil:plaza", "在广场写生的青年画家，向往远方，也是月汐传送门的引路人。", "文艺随性、温和浪漫、向往远方", ["画册", "风景", "特色小吃"], ""),
]

SHOP_SEEDS: list[tuple[str, str, str, str, str]] = [
    ("shop_grocery", "林姐杂货食材铺", "vil:market", "grocery", "npc_linjie"),
    ("shop_seed", "禾婶种子园艺铺", "vil:farm", "seed", "npc_heshen"),
    ("shop_daily", "日用百货小铺", "vil:market", "daily", "npc_linjie"),
    ("shop_curio", "旧物寄卖行", "vil:market", "curio", "npc_jiuwu"),
    ("shop_fishery", "海伯水产摊", "vil:pier", "fishery", "npc_haibo"),
    ("shop_teahouse", "苏姨茶咖屋", "vil:teahouse", "teahouse", "npc_suyi"),
]


def seed_world_defaults_conn(conn: Any, now_ts: float | None = None, allowance_daily: int = DEFAULT_ALLOWANCE_DAILY) -> None:
    """Idempotent default seed executed INSIDE caller's open transaction (`conn`)."""
    now = float(now_ts if now_ts is not None else time.time())
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    conn.execute(
        "INSERT OR IGNORE INTO world_state (id, layer, location_id, location_name, region_label, arrived_at, updated_at) VALUES (1, 'home', 'home:room', '海畔阁楼', '星海湾', ?, ?)",
        (now, now),
    )
    conn.execute(
        "INSERT OR IGNORE INTO world_wallet (id, balance, allowance_daily, last_allowance_date, total_earned, total_spent, updated_at) VALUES (1, ?, ?, ?, 0, 0, ?)",
        (int(INITIAL_WALLET_BALANCE), max(1, int(allowance_daily)), today, now),
    )
    for idx in range(6):
        conn.execute("INSERT OR IGNORE INTO world_plots (plot_index, updated_at) VALUES (?, ?)", (idx, now))
    for npc_id, name, role, loc, pers, style, favs, shop_id in BUILTIN_NPC_SEEDS:
        conn.execute(
            "INSERT OR IGNORE INTO world_npcs (npc_id, name, role_title, location_id, personality_md, speech_style, favorite_tags_json, work_hours_json, shop_id, enabled) VALUES (?,?,?,?,?,?,?,?,?,1)",
            (npc_id, name, role, loc, pers, style, json.dumps(favs, ensure_ascii=False), "{}", shop_id),
        )
    for shop_id, name, loc, kind, owner in SHOP_SEEDS:
        conn.execute(
            "INSERT OR IGNORE INTO world_shops (shop_id, name, location_id, shop_kind, npc_owner_id, restock_hour) VALUES (?,?,?,?,?,6)",
            (shop_id, name, loc, kind, owner),
        )


def village_travel_minutes(src_location_id: str, dst_location_id: str) -> int:
    """Shortest walking minutes inside village by static graph (BFS/Dijkstra with simple integer weights)."""
    if src_location_id == dst_location_id:
        return 0
    if src_location_id not in VILLAGE_LOCATIONS or dst_location_id not in VILLAGE_LOCATIONS:
        return 10
    import heapq

    pq: list[tuple[int, str]] = [(0, src_location_id)]
    dist: dict[str, int] = {src_location_id: 0}
    while pq:
        d, cur = heapq.heappop(pq)
        if cur == dst_location_id:
            return max(1, int(d))
        if d > dist.get(cur, 10**9):
            continue
        for nxt, w in (VILLAGE_LOCATIONS[cur]["adj"] or {}).items():
            nd = d + int(w)
            if nd < dist.get(nxt, 10**9):
                dist[nxt] = nd
                heapq.heappush(pq, (nd, nxt))
    return int(dist.get(dst_location_id, 15))


_LOCATION_ALIAS_TABLE: list[tuple[str, str]] = [
    # (canonical target: "home" or "vil:*", alias)
    ("home", "home"), ("home", "home:room"), ("home", "阁楼"), ("home", "海畔阁楼"),
    ("home", "回家"), ("home", "回阁楼"), ("home", "屋里"), ("home", "家里"),
    ("vil:plaza", "vil:plaza"), ("vil:plaza", "海湾小广场"), ("vil:plaza", "小广场"),
    ("vil:plaza", "广场"), ("vil:plaza", "月汐传送门"), ("vil:plaza", "传送门"),
    ("vil:park", "vil:park"), ("vil:park", "海风公园"), ("vil:park", "公园"),
    ("vil:beach", "vil:beach"), ("vil:beach", "月汐海滩"), ("vil:beach", "海滩"),
    ("vil:beach", "沙滩"), ("vil:beach", "海边"),
    ("vil:farm", "vil:farm"), ("vil:farm", "半山花田农场"), ("vil:farm", "半山农场"),
    ("vil:farm", "农场"), ("vil:farm", "花田"), ("vil:farm", "菜地"),
    ("vil:market", "vil:market"), ("vil:market", "集市商店街"), ("vil:market", "商店街"),
    ("vil:market", "集市"),
    ("vil:teahouse", "vil:teahouse"), ("vil:teahouse", "街角茶馆咖啡屋"),
    ("vil:teahouse", "茶馆咖啡屋"), ("vil:teahouse", "茶咖馆"), ("vil:teahouse", "茶咖屋"),
    ("vil:teahouse", "咖啡屋"), ("vil:teahouse", "茶馆"),
    ("vil:woods", "vil:woods"), ("vil:woods", "后山树林与溪边"), ("vil:woods", "后山树林"),
    ("vil:woods", "后山"), ("vil:woods", "树林"), ("vil:woods", "溪边"),
    ("vil:pier", "vil:pier"), ("vil:pier", "旧渔港栈桥"), ("vil:pier", "旧渔港"),
    ("vil:pier", "渔港"), ("vil:pier", "栈桥"),
]


def resolve_village_location(ref: str) -> str | None:
    """Resolve a village location_id / Chinese name (or home aliases) to canonical id.

    Returns `"home"` for home aliases, `"vil:*"` for village locations, `None` if unknown.
    """
    s = str(ref or "").strip().lower()
    if not s:
        return None
    # 1. Exact ID or alias match
    for target, alias in _LOCATION_ALIAS_TABLE:
        if s == alias.lower():
            return target
    # 2. Substring match preferring longer aliases (so 海湾小广场 wins over 广场)
    best: tuple[int, str] | None = None
    for target, alias in _LOCATION_ALIAS_TABLE:
        al = alias.lower()
        if len(al) >= 2 and al in s:
            if best is None or len(al) > best[0]:
                best = (len(al), target)
    return best[1] if best is not None else None


class WorldEngine:
    """P1 core state machine for location/transit & wallet ledger (town activities added in P2)."""

    def __init__(self, store: Any, config: Any | None = None) -> None:
        self.store = store
        self.config = config if config is not None else (getattr(store, "guard_config", {}) or {})
        self._geo_provider: Any = None
        self._trip_service: Any = None

    def get_state(self) -> dict[str, Any]:
        with self.store._lock:
            r = self.store._connect().execute("SELECT * FROM world_state WHERE id=1").fetchone()
            if r is None:
                seed_world_defaults_conn(self.store._connect(), time.time(), self._allowance_daily_cfg())
                r = self.store._connect().execute("SELECT * FROM world_state WHERE id=1").fetchone()
            d = dict(r)
            try:
                d["transit_target"] = json.loads(d.get("transit_target_json") or "{}")
            except Exception:
                d["transit_target"] = {}
            d["in_transit"] = float(d.get("in_transit_until") or 0.0) > time.time()
            return d

    def _allowance_daily_cfg(self) -> int:
        try:
            return max(1, int(self.config.get("economy_daily_allowance", DEFAULT_ALLOWANCE_DAILY) or DEFAULT_ALLOWANCE_DAILY))
        except Exception:
            return DEFAULT_ALLOWANCE_DAILY

    def get_wallet(self, now: float | None = None) -> dict[str, Any]:
        self.grant_daily_allowance_if_due(now=now)
        with self.store._lock:
            r = self.store._connect().execute("SELECT * FROM world_wallet WHERE id=1").fetchone()
            return dict(r) if r else {}

    def list_ledger(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._connect().execute(
                "SELECT * FROM world_ledger ORDER BY id DESC LIMIT ?", (max(1, min(200, int(limit))),)
            ).fetchall()
            return [dict(r) for r in rows]

    def grant_daily_allowance_if_due(self, now: float | None = None) -> bool:
        """Idempotent daily allowance grant in one transaction (wallet + ledger updated together)."""
        now_ts = float(now if now is not None else time.time())
        today = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT * FROM world_wallet WHERE id=1").fetchone()
                if r is None:
                    seed_world_defaults_conn(conn, now_ts, self._allowance_daily_cfg())
                    r = conn.execute("SELECT * FROM world_wallet WHERE id=1").fetchone()
                # Keep schema-level allowance_daily in sync with config changes without overriding manual wallet table value if explicitly set
                allow = int(r["allowance_daily"] or self._allowance_daily_cfg())
                last_date = str(r["last_allowance_date"] or "")
                if last_date == today:
                    conn.execute("COMMIT;")
                    return False
                # On first run right after seed last_date is today (no double grant).
                # If last_date is '' or earlier date, grant once for today.
                bal = int(r["balance"] or 0) + allow
                conn.execute(
                    "UPDATE world_wallet SET balance=?, last_allowance_date=?, total_earned=total_earned+?, updated_at=? WHERE id=1",
                    (bal, today, allow, now_ts),
                )
                self.add_ledger_entry_conn(conn, now_ts, allow, "allowance", f"今日零花钱到账", balance_after=bal, note=f"{today} 每日津贴")
                conn.execute("COMMIT;")
                return True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    @staticmethod
    def add_ledger_entry_conn(conn: Any, now_ts: float, delta: int, kind: str, item_name: str = "", *, balance_after: int, counterparty: str = "", note: str = "", item_id: str = "") -> None:
        conn.execute(
            "INSERT INTO world_ledger (ts, delta, kind, item_id, item_name, counterparty, balance_after, note) VALUES (?,?,?,?,?,?,?,?)",
            (float(now_ts), int(delta), str(kind), str(item_id), str(item_name), str(counterparty), int(balance_after), str(note)),
        )

    def begin_transit(
        self,
        target_layer: str,
        target_location_id: str,
        location_name: str,
        *,
        minutes: int,
        region_label: str = "星海湾",
        lat: float = 0.0,
        lon: float = 0.0,
        weather_json: dict[str, Any] | None = None,
        trip_id: str = "",
        extra_target: dict[str, Any] | None = None,
        now: float | None = None,
        immediate: bool = False,
    ) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        travel_sec = max(0, int(minutes)) * 60
        dur_sec = 0.0 if immediate else float(max(60, travel_sec) if minutes > 0 else 60)
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
                if cur is None:
                    seed_world_defaults_conn(conn, now_ts, self._allowance_daily_cfg())
                    cur = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
                tj = {"layer": target_layer, "location_id": target_location_id, "location_name": location_name, "region_label": region_label, "trip_id": trip_id}
                tj["lat"] = float(lat or 0.0)
                tj["lon"] = float(lon or 0.0)
                if weather_json is not None:
                    tj["weather"] = dict(weather_json)
                if extra_target:
                    tj.update(extra_target)
                if immediate:
                    conn.execute(
                        """UPDATE world_state SET layer=?, location_id=?, location_name=?, region_label=?, lat=?, lon=?,
                           arrived_at=?, in_transit_until=0.0, transit_from_name='', transit_target_json=?,
                           weather_json=COALESCE(?, weather_json), updated_at=? WHERE id=1""",
                        (target_layer, target_location_id, location_name, region_label, lat, lon, now_ts, json.dumps(tj, ensure_ascii=False), json.dumps(weather_json, ensure_ascii=False) if weather_json is not None else None, now_ts),
                    )
                    if target_layer == "home":
                        conn.execute("UPDATE world_trips SET status='completed', ended_at=? WHERE status='active'", (now_ts,))
                else:
                    conn.execute(
                        """UPDATE world_state SET in_transit_until=?, transit_from_name=?, transit_target_json=?, updated_at=? WHERE id=1""",
                        (now_ts + dur_sec, str(cur["location_name"] or ""), json.dumps(tj, ensure_ascii=False), now_ts),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        self.advance_world_time(now=now_ts)
        return self.get_state()

    def advance_world_time(self, now: float | None = None) -> dict[str, Any]:
        """Settle arrivals whose transit timer expired and apply daily allowance (safe to call every tick)."""
        now_ts = float(now if now is not None else time.time())
        self.grant_daily_allowance_if_due(now=now_ts)
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
                if cur is None:
                    seed_world_defaults_conn(conn, now_ts, self._allowance_daily_cfg())
                    cur = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
                iu = float(cur["in_transit_until"] or 0.0)
                if iu > 0 and now_ts >= iu:
                    try:
                        tj = json.loads(cur["transit_target_json"] or "{}")
                    except Exception:
                        tj = {}
                    if not isinstance(tj, dict):
                        tj = {}
                    t_layer = str(tj.get("layer") or "home")
                    t_loc = str(tj.get("location_id") or "home:room")
                    t_name = str(tj.get("location_name") or "海畔阁楼")
                    t_reg = str(tj.get("region_label") or "星海湾")
                    ret_layer = t_layer if t_layer == "home" else "home"
                    ret_loc = "home:room"
                    # Sync destination-local weather into world_state.weather_json on arrival (double-weather isolation:
                    # never touches runtime_meta['weather_cache_json']). Also complete active trips when landing home.
                    w_raw = tj.get("weather") if isinstance(tj.get("weather"), dict) else tj.get("weather_json")
                    if not isinstance(w_raw, dict) or not w_raw:
                        tid_q = str(tj.get("trip_id") or "")
                        if not tid_q and t_loc.startswith("real:"):
                            tid_q = t_loc.split(":", 1)[1]
                        if tid_q:
                            tr_w = conn.execute("SELECT weather_json FROM world_trips WHERE trip_id=?", (tid_q,)).fetchone()
                            if tr_w is not None:
                                try:
                                    cand_w = json.loads(str(tr_w["weather_json"] or "{}"))
                                    if isinstance(cand_w, dict) and cand_w:
                                        w_raw = cand_w
                                except Exception:
                                    pass
                    if isinstance(w_raw, dict) and w_raw:
                        w_to_store = json.dumps(w_raw, ensure_ascii=False)
                    elif t_layer == "portal_real":
                        w_to_store = str(cur["weather_json"] or "{}")
                    else:
                        w_to_store = "{}"
                    lat_to = float(tj.get("lat") if tj.get("lat") is not None else (cur["lat"] or 0.0))
                    lon_to = float(tj.get("lon") if tj.get("lon") is not None else (cur["lon"] or 0.0))
                    conn.execute(
                        """UPDATE world_state SET layer=?, location_id=?, location_name=?, region_label=?,
                           lat=?, lon=?, arrived_at=?, in_transit_until=0.0, transit_from_name='', transit_target_json=?,
                           weather_json=?, return_layer=?, return_location_id=?, updated_at=? WHERE id=1""",
                        (t_layer, t_loc, t_name, t_reg, lat_to, lon_to, now_ts, json.dumps({}, ensure_ascii=False), w_to_store, ret_layer, ret_loc, now_ts),
                    )
                    if t_layer == "home":
                        conn.execute("UPDATE world_trips SET status='completed', ended_at=? WHERE status='active'", (now_ts,))
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        # Outside any open transaction: daily brief (deterministic, llm_used=0) and event expiry
        self.ensure_daily_brief(now=now_ts)
        self.get_active_events(now=now_ts)
        return self.get_state()

    def set_home_immediate(self, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        return self.begin_transit("home", "home:room", "海畔阁楼", minutes=0, region_label="星海湾", now=now_ts, immediate=True)

    # ==================================================================
    # P2 internal helpers
    # ==================================================================

    def _settle_if_due(self, now_ts: float) -> None:
        try:
            with self.store._lock:
                r = self.store._connect().execute("SELECT in_transit_until FROM world_state WHERE id=1").fetchone()
            if r is not None:
                iu = float(r["in_transit_until"] or 0.0)
                if iu > 0 and now_ts >= iu:
                    self.advance_world_time(now=now_ts)
        except Exception:
            pass

    def _state_dict(self) -> dict[str, Any]:
        with self.store._lock:
            r = self.store._connect().execute("SELECT * FROM world_state WHERE id=1").fetchone()
            return dict(r) if r else {}

    def _ensure_shop_stock_seeded_conn(self, conn: Any, now_ts: float) -> None:
        from .world_farm_shop import shop_stock_seed_rows

        for shop_id, *_ in SHOP_SEEDS:
            cnt = int(conn.execute("SELECT COUNT(*) FROM world_shop_stock WHERE shop_id=?", (shop_id,)).fetchone()[0] or 0)
            if cnt > 0:
                continue
            for row in shop_stock_seed_rows(shop_id):
                conn.execute(
                    """INSERT OR IGNORE INTO world_shop_stock
                       (shop_id, sku, item_def_id, custom_spec_json, display_name, unit_price, stock, max_stock, discount, category, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,1.0,?,?)""",
                    (
                        shop_id, row["sku"], row["item_def_id"], json.dumps(row["custom_spec"], ensure_ascii=False),
                        row["display_name"], int(row["unit_price"]), int(row["stock"]), int(row["max_stock"]),
                        row["category"], float(now_ts),
                    ),
                )

    @staticmethod
    def _sync_stack_count_json(raw_sj: str, new_rem: int) -> str:
        if not raw_sj:
            return raw_sj
        try:
            from .item_components import ItemStack
            st = ItemStack.from_dict(json.loads(raw_sj))
            return json.dumps(st.with_count(max(1, int(new_rem))).to_dict(), ensure_ascii=False)
        except Exception:
            return raw_sj

    def _insert_item_conn(
        self,
        conn: Any,
        now_ts: float,
        *,
        display_name: str,
        item_key: str = "",
        item_def_id: str = "",
        props: dict[str, Any] | None = None,
        affordances: list[str] | None = None,
        servings: int = 1,
        origin_kind: str = "bought",
        origin_actor_id: str = "self",
        origin_name: str = "星澜",
        location: str = "bag",
        category: str = "food",
        inedible: bool = False,
        namespace_id: str = "",
        item_profile_override: dict[str, Any] | None = None,
        phys_effects: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        lore: str = "",
    ) -> tuple[str, str]:
        """Insert one item stack + provenance batch INSIDE an already-open `conn` transaction.

        Never touches `relation_evidence` / `feed_count` / `gift_credited`; uses `stack_uid = item_id`.
        Returns (item_id, event_id).
        """
        import uuid as _uuid

        from .models import make_id

        bridge = self.store.component_bridge()
        reg = bridge.get_registry()
        qty = max(1, int(servings))
        p: dict[str, Any] = dict(props or {})
        if tags:
            merged_tags: list[str] = []
            for t in list(p.get("tags") or []) + list(tags):
                st_t = str(t).strip()
                if st_t and st_t not in merged_tags:
                    merged_tags.append(st_t)
            p["tags"] = merged_tags
        if lore and "lore" not in p:
            p["lore"] = str(lore)[:120]

        real_def_id = str(item_def_id or p.get("item_def_id") or "").strip()
        dp_exists = bool(real_def_id and reg.get(real_def_id) is not None)

        if item_profile_override is not None:
            p["item_profile"] = dict(item_profile_override)
        elif not isinstance(p.get("item_profile"), dict) and not dp_exists:
            # Non-datapack explicit profile card so eating / inspection always has exact satiety/inedible
            cat_eff = str(category or "food").lower()
            if phys_effects is not None:
                pe = dict(phys_effects)
            elif inedible:
                pe = {}
            elif cat_eff == "drink":
                pe = {"hydration": 0.18}
            else:
                pe = {"satiety": 0.12, "hydration": 0.05}
            p["item_profile"] = {
                "item_key": str(item_key or f"world_{cat_eff}"),
                "display_aliases": [str(display_name)],
                "category": cat_eff,
                "phys_effects": pe,
                "mood_effects": {},
                "craft_role": "finished",
                "shelf_life_hours": 96.0 if not inedible else 9999.0,
                "inedible": bool(inedible),
                "forbidden": False,
                "source": "gm_inferred",
                "gm_reasoning": "星湾小镇本地物品物性卡",
                "updated_at": float(now_ts),
            }
        if real_def_id:
            p["item_def_id"] = real_def_id
        if namespace_id and "namespace_id" not in p:
            p["namespace_id"] = str(namespace_id)
        p["category"] = str(category or p.get("category") or "food")
        if inedible:
            p["inedible"] = True
        p["source_kind"] = str(origin_kind or p.get("source_kind") or "bought")
        p.setdefault("origin_kind", str(origin_kind))
        p["servings_total"] = qty
        p["servings_remaining"] = qty
        p.setdefault("storable", True)

        ikey = str(item_key or real_def_id or f"world_{category}").strip()
        _st, p_out, st_json, st_hash = bridge.prepare_row_component_fields(
            conn, item_key=ikey, display_name=str(display_name), props=p, count=qty,
        )
        ip_out = p_out.get("item_profile") if isinstance(p_out.get("item_profile"), dict) else {}
        cat_final = str(ip_out.get("category") or p_out.get("category") or category)
        ined_final = bool(ip_out.get("inedible", inedible))
        p_out["category"] = cat_final
        p_out["inedible"] = ined_final
        p_out["source_kind"] = str(origin_kind)
        p_out["origin_kind"] = str(origin_kind)

        if affordances is not None:
            aff = list(affordances)
        elif "utility_profile" in p_out or cat_final == "utility":
            aff = ["use", "inspect", "place", "store", "trash"]
        elif ined_final:
            aff = ["place", "inspect", "store", "trash"]
        else:
            aff = ["eat", "drink", "inspect", "store_pantry", "place", "discard"]
        # Never put 'eat'/'drink' on utility/inedible items (P1 boundary)
        if ined_final or cat_final == "utility":
            aff = [a for a in aff if a not in ("eat", "drink", "store_pantry")]
            if "inspect" not in aff:
                aff.append("inspect")

        item_id = f"{make_id('itm')}_{_uuid.uuid4().hex[:8]}"
        event_id = f"{make_id('evw')}_{_uuid.uuid4().hex[:8]}"
        dt_str = time.strftime("%Y-%m-%d", time.localtime(now_ts))
        p_out.setdefault("provenance", f"来自 {origin_name or '星湾小镇'} · {dt_str}")

        conn.execute(
            """INSERT INTO space_events
               (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier, item_key, display_name, payload_json, idempotency_key)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                event_id, float(now_ts), "self", "self", "星澜", "space:world", "self",
                ikey, str(display_name),
                json.dumps({"action": origin_kind, "origin_kind": origin_kind, "source": "world_engine"}, ensure_ascii=False),
                f"idem_{event_id}",
            ),
        )
        conn.execute(
            "INSERT INTO event_consumption (event_id, status, seen_count) VALUES (?, 'unseen', 0)",
            (event_id,),
        )
        conn.execute(
            """INSERT INTO items_state
               (item_id, event_id, item_key, display_name, sender_id, sender_name, source_scope, received_at,
                physical_props_json, affordances_json, location, status, updated_at, stack_json, stack_hash, placed_slot)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, '')""",
            (
                item_id, event_id, ikey, str(display_name), str(origin_actor_id or "self"), str(origin_name or "星澜"),
                "space:world", float(now_ts), json.dumps(p_out, ensure_ascii=False), json.dumps(aff, ensure_ascii=False),
                str(location or "bag"), "seen", float(now_ts), st_json, st_hash,
            ),
        )
        bridge.add_provenance_batch_conn(
            conn,
            stack_uid=item_id,
            origin_actor_id=str(origin_actor_id or "self"),
            origin_name=str(origin_name or "星澜"),
            origin_kind=str(origin_kind or "bought"),
            source_umo="space:world",
            received_at=float(now_ts),
            qty=qty,
        )
        # Explicit belt-and-suspenders origin_kind set (already inserted as such)
        conn.execute(
            "UPDATE item_provenance SET origin_kind=?, origin_actor_id=?, origin_name=? WHERE stack_uid=?",
            (str(origin_kind), str(origin_actor_id or "self"), str(origin_name or "星澜"), item_id),
        )
        return item_id, event_id

    def _live_items(self) -> list[Any]:
        with self.store._lock:
            rows = self.store._connect().execute(
                "SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed') ORDER BY CASE WHEN location='bag' THEN 0 WHEN location='desk' THEN 1 ELSE 2 END, updated_at DESC"
            ).fetchall()
            return list(rows)

    def _plot_live_view(self, row: Any, now_ts: float) -> dict[str, Any]:
        from .world_farm_shop import CROPS, CROP_MAP, plot_stage_for_ratio, resolve_crop_ref

        stage_db = str(row["stage"] or "empty")
        planted_at = float(row["planted_at"] or 0.0)
        crop_key = str(row["crop_item_id"] or "").strip()
        crop = CROP_MAP.get(crop_key)
        if crop is None and row["crop_name"]:
            crop = resolve_crop_ref(str(row["crop_name"]))
            if crop is not None:
                crop_key = crop["crop_key"]
        if stage_db == "empty" or planted_at <= 0 or crop is None:
            return {
                "plot_index": int(row["plot_index"]),
                "stage": "empty",
                "crop_key": "",
                "crop_name": "",
                "progress": 0.0,
                "ready_in_sec": 0,
                "quality": 1.0,
                "watered": False,
            }
        grow_sec = max(60.0, float(crop["grow_hours"]) * 3600.0)
        wbs = max(0.0, float(row["water_boost_sec"] or 0.0))
        eff = max(0.0, (float(now_ts) - planted_at) + wbs)
        p = eff / grow_sec
        stage = plot_stage_for_ratio(p)
        ready_at = planted_at + grow_sec - wbs
        ready_in = 0 if stage == "ripe" else max(0, int(math.ceil(ready_at - float(now_ts))))
        return {
            "plot_index": int(row["plot_index"]),
            "stage": stage,
            "crop_key": str(crop["crop_key"]),
            "crop_name": str(crop["name"]),
            "progress": float(max(0.0, min(1.0, round(p, 4)))),
            "ready_in_sec": int(ready_in),
            "quality": float(round(float(row["quality"] if row["quality"] is not None else 1.0) or 1.0, 4)),
            "watered": bool(wbs > 0 or float(row["watered_at"] or 0.0) > 0),
        }

    def _has_light_effect_conn(self, conn: Any, now_ts: float) -> bool:
        try:
            r = conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
            effs = json.loads(r[0] or "[]") if r else []
            if not isinstance(effs, list):
                return False
            for e in effs:
                if not isinstance(e, dict):
                    continue
                exp = float(e.get("expires_at") or 0.0)
                if exp > 0 and exp <= now_ts:
                    continue
                eid = str(e.get("effect_id") or "").lower()
                nm = str(e.get("name") or "") + str(e.get("cue_text") or "")
                if eid.startswith("util_") and ("light" in eid or "lit_path" in eid or "照明" in nm or "手电" in nm or "光束" in nm):
                    return True
                if eid.startswith("util_") and ("照明" in nm):
                    return True
        except Exception:
            return False
        return False

    # ==================================================================
    # 1. Location resolution & travel
    # ==================================================================

    def resolve_location_ref(self, ref: str) -> str | None:
        return resolve_village_location(ref)

    def go_to(self, target: str, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        ref = resolve_village_location(target)
        if not ref:
            return False, f"没听出来「{target}」是哪里……小镇里能去的地方有：海湾小广场（vil:plaza）、海风公园、月汐海滩、半山花田农场、集市商店街、街角茶馆、后山树林和旧渔港栈桥，或者回海畔阁楼（home）。"

        self._settle_if_due(now_ts)
        st = self._state_dict()
        if not st:
            self.advance_world_time(now=now_ts)
            st = self._state_dict()

        iu = float(st.get("in_transit_until") or 0.0)
        if iu > now_ts:
            try:
                tj = json.loads(st.get("transit_target_json") or "{}")
                tname = str(tj.get("location_name") or "目的地")
            except Exception:
                tname = "目的地"
            rem_m = max(1, int(math.ceil((iu - now_ts) / 60.0)))
            return False, f"你还在路上前往{tname}，还没走到呢（大约还要 {rem_m} 分钟），到了地方再改道吧。"

        layer = str(st.get("layer") or "home")
        cur_loc = str(st.get("location_id") or "home:room")
        cur_name = str(st.get("location_name") or "海畔阁楼")

        if ref == "home":
            if layer == "home" and cur_loc == "home:room":
                return True, "你已经在海畔阁楼啦，屋里暖烘烘的，不用赶路。"
            if layer == "portal_real":
                minutes = 20
                desc = f"你在{cur_name}寻了一处安静的街角推开月汐传送门的回程门扉，踏上回家的次元光影通道，大约 {minutes} 分钟后就能回到海畔阁楼。"
            elif layer == "village" and cur_loc in VILLAGE_LOCATIONS:
                minutes = 10 + village_travel_minutes(cur_loc, "vil:plaza")
                desc = f"你沿着小镇的石板路从{cur_name}往海湾小广场走，再顺着海岸石阶回海畔阁楼，大约 {minutes} 分钟的路。"
            else:
                minutes = 20
                desc = f"你循着熟悉的月光引路往家的方向走，大约 {minutes} 分钟后就能回到海畔阁楼。"
            self.begin_transit("home", "home:room", "海畔阁楼", minutes=minutes, region_label="星海湾", now=now_ts)
            return True, desc

        # Village target
        if layer == "village" and cur_loc == ref:
            return True, f"你已经在{VILLAGE_LOCATIONS[ref]['name']}（{ref}）啦，不用赶路，四处看看或者找这里的居民聊聊吧。"
        name_zh = VILLAGE_LOCATIONS[ref]["name"]
        if layer == "village" and cur_loc in VILLAGE_LOCATIONS:
            minutes = village_travel_minutes(cur_loc, ref)
            desc = f"你从{cur_name}出发，沿着小镇小路往{name_zh}（{ref}）走去，大约 {minutes} 分钟就能到，海风一路陪着你。"
        elif layer == "portal_real":
            minutes = 25
            desc = f"你从{cur_name}乘次元门的光影阶梯转往星湾小镇，穿过分岔的时空后沿小广场前往{name_zh}（{ref}），大约 {minutes} 分钟后就能到达。"
        else:
            minutes = 10 + village_travel_minutes("vil:plaza", ref)
            desc = f"你从海畔阁楼出发，步行穿过海湾小广场前往{name_zh}（{ref}），大约 {minutes} 分钟后就能到达。"
        self.begin_transit("village", ref, name_zh, minutes=max(1, int(minutes)), region_label="星海湾", now=now_ts)
        return True, desc

    def list_crops(self) -> list[dict[str, Any]]:
        from .world_farm_shop import CROPS

        keys = (
            "crop_key", "name", "seed_sku", "seed_name", "grow_hours",
            "yield_count", "seed_price", "harvest_item_def_id", "harvest_name",
        )
        return [{k: (float(c[k]) if k == "grow_hours" else c[k]) for k in keys} for c in CROPS]

    def list_plots(self, now: float | None = None) -> list[dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        from .world_farm_shop import CROP_MAP

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute("SELECT * FROM world_plots ORDER BY plot_index ASC").fetchall()
                views = []
                for r in rows:
                    v = self._plot_live_view(r, now_ts)
                    views.append(v)
                    ready_at = 0.0
                    if v["stage"] != "empty" and v["crop_key"] in CROP_MAP:
                        grow_sec = float(CROP_MAP[v["crop_key"]]["grow_hours"]) * 3600.0
                        ready_at = float(r["planted_at"] or 0.0) + grow_sec - float(r["water_boost_sec"] or 0.0)
                    conn.execute(
                        "UPDATE world_plots SET stage=?, ready_at=?, updated_at=? WHERE plot_index=?",
                        (v["stage"], ready_at, now_ts, int(r["plot_index"])),
                    )
                conn.execute("COMMIT;")
                return views
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def plant(self, plot_index: int, seed_name: str, now: float | None = None) -> tuple[bool, str]:
        from .world_farm_shop import resolve_crop_ref

        try:
            if isinstance(plot_index, bool):
                raise ValueError("bool")
            pi = int(plot_index)
        except Exception:
            return False, "菜畦编号得是 0 到 5 之间的整数哦。"
        if pi < 0 or pi > 5:
            return False, f"菜畦编号 {plot_index} 超出范围啦，咱们农场一共有 6 块菜畦（编号 0 到 5）。"

        crop = resolve_crop_ref(seed_name)
        if crop is None:
            return False, f"没认出「{seed_name}」是什么作物的种子……种子铺里有小白菜种子、薄荷种子、番茄苗种子、草莓苗种子和向日葵种子。"

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        bridge = self.store.component_bridge()

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                prow = conn.execute("SELECT * FROM world_plots WHERE plot_index=?", (pi,)).fetchone()
                pv = self._plot_live_view(prow, now_ts) if prow is not None else {"stage": "empty"}
                if pv["stage"] != "empty":
                    conn.execute("ROLLBACK;")
                    return False, f"第 {pi + 1} 号菜畦（编号 {pi}）已经种了{pv['crop_name']}啦，现在不能重复种——等成熟收获清空菜畦后再种新种子吧。"

                seed_row = None
                for r in self._live_items():
                    try:
                        props = json.loads(r["physical_props_json"] or "{}")
                    except Exception:
                        props = {}
                    rem = int(props.get("servings_remaining", 1) or 0)
                    if rem <= 0:
                        continue
                    cname = str(r["display_name"] or "")
                    ckey = str(r["item_key"] or "")
                    is_seed_flag = props.get("is_seed") is True and str(props.get("seed_crop") or "") == crop["crop_key"]
                    name_seed_hit = (crop["seed_name"] in cname or "种子" in cname) and any(
                        al in cname for al in crop["aliases"][:5]
                    ) and props.get("source_kind") != "grown" and props.get("source_kind") != "craft"
                    if is_seed_flag or (name_seed_hit and props.get("is_seed") is not False):
                        seed_row = r
                        break
                if seed_row is None:
                    conn.execute("ROLLBACK;")
                    return False, f"随身小包和屋里都找不到「{crop['seed_name']}」（{seed_name}）……去半山花田农场（vil:farm）的禾婶种子园艺铺买一包再来种吧。"

                sprops = json.loads(seed_row["physical_props_json"] or "{}")
                old_rem = max(1, int(sprops.get("servings_remaining", 1) or 1))
                new_rem = max(0, old_rem - 1)
                sprops["servings_remaining"] = new_rem
                bridge.settle_provenance_quantity_conn(conn, str(seed_row["item_id"]), 1, now_ts)

                st_json_new = self._sync_stack_count_json(str(seed_row["stack_json"] or ""), new_rem)
                new_sstatus = "consumed" if new_rem <= 0 else str(seed_row["status"] or "seen")
                if new_sstatus == "consumed":
                    conn.execute(
                        "UPDATE items_state SET status='consumed', physical_props_json=?, stack_json=?, updated_at=? WHERE item_id=?",
                        (json.dumps(sprops, ensure_ascii=False), st_json_new, now_ts, str(seed_row["item_id"])),
                    )
                    cur = conn.execute(
                        "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='planted' WHERE event_id=?",
                        (now_ts, str(seed_row["event_id"])),
                    )
                    if cur.rowcount == 0:
                        conn.execute(
                            "INSERT OR REPLACE INTO event_consumption (event_id, status, seen_count, consumed_at, consumed_action) VALUES (?, 'consumed', 0, ?, 'planted')",
                            (str(seed_row["event_id"]), now_ts),
                        )
                else:
                    conn.execute(
                        "UPDATE items_state SET physical_props_json=?, stack_json=?, updated_at=? WHERE item_id=?",
                        (json.dumps(sprops, ensure_ascii=False), st_json_new, now_ts, str(seed_row["item_id"])),
                    )

                # Initial quality 1.0 (+0.05 with garden trowel on hand)
                quality_init = 1.05 if self._has_trowel_conn(conn) else 1.0
                grow_sec = float(crop["grow_hours"]) * 3600.0
                conn.execute(
                    """UPDATE world_plots
                       SET seed_item_id=?, crop_item_id=?, crop_name=?, planted_at=?, stage='seed',
                           watered_at=0.0, water_boost_sec=0.0, water_count_stage=0, quality=?,
                           ready_at=?, updated_at=?
                       WHERE plot_index=?""",
                    (
                        str(seed_row["item_id"]), crop["crop_key"], crop["name"], float(now_ts),
                        quality_init, float(now_ts) + grow_sec, float(now_ts), pi,
                    ),
                )
                conn.execute("COMMIT;")
                extra = "（随身带了园艺铲松土，作物开局底子更好一些。）" if quality_init > 1.0 else ""
                return True, f"你把「{crop['seed_name']}」播进了第 {pi + 1} 号菜畦松软的泥土里，覆上薄土轻轻拍了拍。大约 {crop['grow_hours']:g} 小时后成熟（种子已消耗 1 份），记得适时浇水哦。{extra}"
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def _has_trowel_conn(self, conn: Any) -> bool:
        rows = conn.execute("SELECT item_key, display_name, physical_props_json FROM items_state WHERE status NOT IN ('consumed','archived','trashed')").fetchall()
        for r in rows:
            try:
                p = json.loads(r["physical_props_json"] or "{}")
            except Exception:
                p = {}
            up = p.get("utility_profile") if isinstance(p.get("utility_profile"), dict) else {}
            ik = str(r["item_key"] or "")
            nm = str(r["display_name"] or "")
            if up.get("kind") == "garden_trowel" or "garden_trowel" in ik or "园艺铲" in nm:
                return True
        return False

    def water(self, plot_index: int, now: float | None = None) -> tuple[bool, str]:
        from .world_farm_shop import CROP_MAP

        try:
            if isinstance(plot_index, bool):
                raise ValueError("bool")
            pi = int(plot_index)
        except Exception:
            return False, "菜畦编号得是 0 到 5 之间的整数哦。"
        if pi < 0 or pi > 5:
            return False, f"菜畦编号 {plot_index} 超出范围（可用 0 到 5）。"
        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT * FROM world_plots WHERE plot_index=?", (pi,)).fetchone()
                v = self._plot_live_view(r, now_ts) if r is not None else {"stage": "empty", "crop_name": ""}
                if v["stage"] == "empty":
                    conn.execute("ROLLBACK;")
                    return False, f"第 {pi + 1} 号菜畦还是空的，先种下种子再浇水吧。"
                if v["stage"] == "ripe":
                    conn.execute("ROLLBACK;")
                    return False, f"第 {pi + 1} 号菜畦的{v['crop_name']}已经成熟啦，不用再多浇水，直接用 harvest 收获吧！"

                crop = CROP_MAP[v["crop_key"]]
                grow_sec = float(crop["grow_hours"]) * 3600.0
                wbs_old = float(r["water_boost_sec"] or 0.0)
                cap = round(0.2 * grow_sec, 4)
                wbs_new = min(cap, round(wbs_old + 0.1 * grow_sec, 4))
                q_old = float(r["quality"] if r["quality"] is not None else 1.0) or 1.0
                q_new = min(1.2, round(q_old + 0.05, 4))
                planted_at = float(r["planted_at"] or now_ts)
                ready_at = planted_at + grow_sec - wbs_new
                new_eff = max(0.0, (now_ts - planted_at) + wbs_new)
                new_stage = "ripe" if new_eff >= grow_sec else ("grow" if new_eff >= 0.55 * grow_sec else ("sprout" if new_eff >= 0.2 * grow_sec else "seed"))

                conn.execute(
                    """UPDATE world_plots
                       SET stage=?, watered_at=?, water_boost_sec=?, water_count_stage=COALESCE(water_count_stage,0)+1,
                           quality=?, ready_at=?, updated_at=?
                       WHERE plot_index=?""",
                    (new_stage, now_ts, wbs_new, q_new, ready_at, now_ts, pi),
                )
                conn.execute("COMMIT;")
                if wbs_new <= wbs_old + 1e-6:
                    return True, f"第 {pi + 1} 号菜畦的{v['crop_name']}已经喝饱了水，土壤湿润度加成的上限已经到了（最多提前两成时间），不过这壶清水还是让它更有精神了一点（品质小幅提升）。"
                if new_stage == "ripe":
                    return True, f"你浇下这轮清水后，第 {pi + 1} 号菜畦的{v['crop_name']}正好吸饱了养分——居然已经成熟可以收获了！"
                pct = int(round(wbs_new / grow_sec * 100))
                return True, f"你提着小水壶细细浇了一轮，第 {pi + 1} 号菜畦的{v['crop_name']}叶片舒展开来，泥土湿润松软（生长加速累计已达基础时长的 {pct}，品质也更好了）。"
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def harvest(self, plot_index: int, now: float | None = None) -> tuple[bool, str]:
        from .world_farm_shop import CROP_MAP

        try:
            if isinstance(plot_index, bool):
                raise ValueError("bool")
            pi = int(plot_index)
        except Exception:
            return False, "菜畦编号得是 0 到 5 之间的整数哦。"
        if pi < 0 or pi > 5:
            return False, f"菜畦编号 {plot_index} 超出范围（可用 0 到 5）。"
        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT * FROM world_plots WHERE plot_index=?", (pi,)).fetchone()
                v = self._plot_live_view(r, now_ts) if r is not None else {"stage": "empty", "crop_name": ""}
                if v["stage"] != "ripe":
                    conn.execute("ROLLBACK;")
                    if v["stage"] == "empty":
                        return False, f"第 {pi + 1} 号菜畦还是空地呢，先去种子铺买种子种下吧。"
                    stage_zh = {"seed": "种子刚埋下", "sprout": "刚冒出嫩芽", "grow": "正在长叶抽茎"}.get(v["stage"], v["stage"])
                    return False, f"第 {pi + 1} 号菜畦的{v['crop_name']}还没成熟（现在{stage_zh}，进度还差一截），再耐心等等或者浇浇水吧。"

                crop = CROP_MAP[v["crop_key"]]
                yc = int(crop["yield_count"])
                quality = float(v["quality"] or 1.0)

                # Clear plot atomically inside the same transaction as item issuance
                conn.execute(
                    """UPDATE world_plots
                       SET seed_item_id='', crop_item_id='', crop_name='', planted_at=0.0, stage='empty',
                           watered_at=0.0, water_boost_sec=0.0, water_count_stage=0, quality=1.0, ready_at=0.0, updated_at=?
                       WHERE plot_index=?""",
                    (now_ts, pi),
                )

                hname = crop["harvest_name"]
                def_id = str(crop["harvest_item_def_id"] or "")
                bridge = self.store.component_bridge()
                if def_id and bridge.get_registry().get(def_id) is not None:
                    self._insert_item_conn(
                        conn, now_ts,
                        display_name=hname, item_key=def_id, item_def_id=def_id,
                        props={"tags": list(crop["tags"]), "quality": quality, "harvested_from_plot": pi},
                        servings=yc, origin_kind="grown", origin_actor_id="self", origin_name="星澜亲手种的",
                        location="bag", category="food", inedible=False,
                    )
                elif def_id:
                    # Fallback edible card if datapack definition missing at runtime
                    self._insert_item_conn(
                        conn, now_ts,
                        display_name=hname, item_key=f"farm_{crop['crop_key']}", item_def_id="",
                        props={"tags": list(crop["tags"]), "quality": quality, "fallback_item_def_id": def_id},
                        phys_effects={"satiety": 0.15, "hydration": 0.06},
                        servings=yc, origin_kind="grown", origin_actor_id="self", origin_name="星澜亲手种的",
                        location="bag", category="food", inedible=False,
                        namespace_id=f"food:grown_{crop['crop_key']}",
                    )
                else:
                    # Sunflower bouquet -> non-food curio keepsake
                    self._insert_item_conn(
                        conn, now_ts,
                        display_name=hname, item_key=f"grown_{crop['crop_key']}_bouquet", item_def_id="",
                        props={"tags": list(crop["tags"]), "quality": quality, "base_price": int(crop["base_price"]), "curio": True},
                        servings=yc, origin_kind="grown", origin_actor_id="self", origin_name="星澜亲手种的",
                        location="bag", category="keepsake", inedible=True,
                        namespace_id=f"curio:grown_{crop['crop_key']}",
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, f"丰收啦！第 {pi + 1} 号菜畦的{crop['name']}熟得正好，你一共收获了 {yc} 份「{hname}」装进随身小包（品质上乘，是自己亲手种的成果！）。拿来吃或者卖掉换星贝都很划算。"

    def _weather_brief_tuple(self, now_ts: float) -> tuple[str, str, float]:
        w_label = "海风轻拂"
        l_label = "光线柔和"
        temp_c = 18.0
        try:
            cfg = self.config if isinstance(self.config, dict) else {}
            w = self.store.get_effective_weather(cfg, now=now_ts)
            w_label = str(getattr(w, "weather_label", "") or "微风轻拂")
            l_label = str(getattr(w, "lighting_label", "") or "光线柔和")
            temp_c = float(getattr(w, "temp_c", 18.0) or 18.0)
        except Exception:
            pass
        return w_label, l_label, temp_c

    def _npcs_at_location_conn(self, conn: Any, lid: str, now_ts: float) -> list[tuple[str, str, str]]:
        from .world_farm_shop import npc_location_at

        out: list[tuple[str, str, str]] = []
        rows = conn.execute("SELECT npc_id, name, location_id, work_hours_json FROM world_npcs WHERE enabled=1 ORDER BY rowid ASC").fetchall()
        for r in rows:
            nl = npc_location_at(str(r["npc_id"]), str(r["location_id"]), now_ts, r["work_hours_json"])
            if nl == lid:
                out.append((str(r["npc_id"]), str(r["name"]), nl))
        return out

    def list_locations(self, now: float | None = None) -> list[dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        plots = self.list_plots(now_ts)
        ripe_n = sum(1 for p in plots if p["stage"] == "ripe")
        evs = self.get_active_events(now_ts)

        with self.store._lock:
            conn = self.store._connect()
            st = conn.execute("SELECT layer, location_id FROM world_state WHERE id=1").fetchone()
            cur_layer = str(st["layer"]) if st else "home"
            cur_loc = str(st["location_id"]) if st else "home:room"
            shop_rows = conn.execute("SELECT shop_id, location_id FROM world_shops").fetchall()
            from .world_farm_shop import npc_location_at as _nlat
            npc_locs = {}
            for r in conn.execute("SELECT npc_id, location_id, work_hours_json FROM world_npcs WHERE enabled=1").fetchall():
                npc_locs[str(r["npc_id"])] = _nlat(str(r["npc_id"]), str(r["location_id"]), now_ts, r["work_hours_json"])

        out: list[dict[str, Any]] = []
        for lid, info in VILLAGE_LOCATIONS.items():
            nids = [nid for nid, nl in npc_locs.items() if nl == lid]
            sids = [str(s["shop_id"]) for s in shop_rows if str(s["location_id"]) == lid]
            loc_evs = [
                {"event_id": e["event_id"], "title": e["title"]}
                for e in evs if e["location_id"] in (lid, "")
            ]
            out.append({
                "location_id": lid,
                "name": str(info["name"]),
                "short": str(info["short"]),
                "desc": str(info["desc"]),
                "adj": list((info.get("adj") or {}).keys()),
                "npc_ids": nids,
                "shop_ids": sids,
                "active_events": loc_evs,
                "ripe_plots": int(ripe_n if lid == "vil:farm" else 0),
                "is_current": bool(cur_layer == "village" and cur_loc == lid),
            })
        return out

    def describe_current_place(self, now: float | None = None) -> str:
        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        st = self._state_dict()
        iu = float(st.get("in_transit_until") or 0.0)
        w_label, l_label, temp_c = self._weather_brief_tuple(now_ts)
        weather_zh = f"{w_label}（体感气温约 {int(round(temp_c))} 摄氏度，{l_label}）"

        if iu > now_ts:
            try:
                tj = json.loads(st.get("transit_target_json") or "{}")
                tname = str(tj.get("location_name") or "目的地")
                tid = str(tj.get("location_id") or "")
            except Exception:
                tname, tid = "目的地", ""
            rem_m = max(1, int(math.ceil((iu - now_ts) / 60.0)))
            from_name = str(st.get("transit_from_name") or st.get("location_name") or "出发地")
            return (
                f"你正在路上前往 {tname}（{tid}），刚离开 {from_name}，按现在的脚程大约还要走 {rem_m} 分钟。\n"
                f"沿途天气：{weather_zh}。\n"
                "路上小贴士：随身小包里带的食物可以直接 eat/drink，实用物品可以用 use；到了目的地再逛街、买卖或找居民聊天。"
            )

        brief = self.ensure_daily_brief(now=now_ts)
        layer = str(st.get("layer") or "home")
        lid = str(st.get("location_id") or "home:room")
        if layer == "portal_real":
            return self.trip_service.describe_real_place(st, now_ts)

        evs = self.get_active_events(now_ts)
        plots = self.list_plots(now_ts)
        with self.store._lock:
            conn = self.store._connect()
            npc_here = self._npcs_at_location_conn(conn, lid, now_ts) if layer == "village" else []
            rel_map = {
                str(r["npc_id"]): float(r["familiarity"] or 0.0)
                for r in conn.execute("SELECT npc_id, familiarity FROM world_npc_relations").fetchall()
            }
            shop_here = conn.execute("SELECT shop_id, name FROM world_shops WHERE location_id=?", (lid,)).fetchall() if layer == "village" else []

        if layer == "home":
            adj_hint = "海畔阁楼在小镇外头：想出门可以用 go_to 去海湾小广场（vil:plaza）或集市（vil:market）等 8 个小镇场所，往返经小广场。"
            return (
                f"你现在在家里的海畔阁楼（home / home:room）——海风轻拂的海湾小屋，温暖熟悉的窝。\n"
                f"窗外天气：{weather_zh}。\n"
                f"今日小镇风物主题：{brief['theme_text']}\n"
                f"小镇总览：{brief['summary']['buy_interest']['label']}。\n"
                f"出行提示：{adj_hint}\n"
                "可用工具提示：回屋里吃喝用 space_interact（eat/drink/use），出门去小镇用 world_explore（go_to/look）或 go_to，买卖与菜畦钱包用 world_market；群里公开问位置只报公开地名、不报钱包。"
            )

        info = VILLAGE_LOCATIONS.get(lid, {})
        name_zh = str(info.get("name") or st.get("location_name") or lid)
        desc = str(info.get("desc") or "")
        flavor = brief["summary"].get("location_flavors", {}).get(lid, "微风拂过小镇，日子慢悠悠地走着。")

        if npc_here:
            npc_parts = []
            for nid, nm, _ in npc_here:
                f0 = rel_map.get(nid, 0.0)
                rl = "初识" if f0 < 0.2 else ("熟络" if f0 < 0.5 else "投缘")
                npc_parts.append(f"{nm}（{nid}，与你们关系：{rl}）")
            npc_zh = "、".join(npc_parts)
        else:
            npc_zh = "这会儿这儿没看到熟悉的镇民面孔（可以逛逛风景或去别家看看）"

        local_evs = [e for e in evs if e["location_id"] in (lid, "")]
        ev_zh = "；".join(f"{e['title']}（event_id: {e['event_id']}）" for e in local_evs) if local_evs else "暂无正在发生的世界小事件（公告栏每日会贴出新趣事）"

        gather_zh = {
            "vil:park": "可采集：公园草地能捡到蒲公英、松果、野花或小野果（gather，15 分钟刷新）。",
            "vil:beach": "可采集/垂钓：海滩能捡贝壳、海螺、海玻璃（gather），也可用鱼竿抛竿钓鱼（fish）。",
            "vil:farm": f"可采集/农事：当前有 {sum(1 for p in plots if p['stage'] == 'ripe')} 块成熟菜畦可收；田边也能采集野菜野花（gather），商店街可买种子。",
            "vil:woods": "可采集：后山溪边有香菇、野果与山货（gather）；入了夜林子里黑，带手电筒照明能解锁夜光稀罕物！",
        }.get(lid, "可采集：这处是镇民聚集区，主要以逛街、买卖、喝茶或聊天互动为主。")

        shop_zh = "、".join(f"{s['name']}（{s['shop_id']}）" for s in shop_here) if shop_here else "本场所暂无店铺（可去集市 vil:market、农场 vil:farm、渔港 vil:pier 或茶馆 vil:teahouse）"
        adj_list = list((info.get("adj") or {}).keys())
        adj_zh = "、".join(f"{VILLAGE_LOCATIONS[a]['name']}（{a}）" for a in adj_list if a in VILLAGE_LOCATIONS)
        adj_zh += "；想回阁楼可 go_to home（海畔阁楼）"

        return (
            f"此刻你在星湾小镇 · {name_zh}（{lid}）。{desc}\n"
            f"当地天气：{weather_zh}\n"
            f"当日风物：{flavor}\n"
            f"当前在场居民：{npc_zh}\n"
            f"进行中世界事件：{ev_zh}\n"
            f"{gather_zh}\n"
            f"这里的店铺：{shop_zh}\n"
            f"相邻可去地点：{adj_zh}\n"
            "可用工具简短提示：world_explore（look/gather/fish/talk/join_event/go_to）、world_market（种植/浇水/收获/list_shop/buy/sell/wallet）；钱包余额见 world_market wallet（仅你与管理员可见）。"
        )
    # ==================================================================
    # P2: Gather & fishing
    # ==================================================================

    def gather(self, now: float | None = None) -> tuple[bool, str]:
        from .world_farm_shop import GATHER_POOLS, NIGHT_WOODS_RARE_POOL

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        st = self._state_dict()
        layer = str(st.get("layer") or "home")
        lid = str(st.get("location_id") or "")
        if layer != "village" or lid not in ("vil:park", "vil:beach", "vil:woods", "vil:farm"):
            return False, "这附近没有可以随手采集的野趣资源……去海风公园（vil:park）、月汐海滩（vil:beach）、半山花田农场（vil:farm）或后山树林（vil:woods）逛逛吧。"

        dt = datetime.fromtimestamp(now_ts)
        hour_f = dt.hour + dt.minute / 60.0
        _w_label, l_label, _temp = self._weather_brief_tuple(now_ts)
        is_dark = (hour_f < 6.5 or hour_f >= 18.5) or ("夜" in l_label) or ("暗" in l_label)

        rng = random.Random(f"gather:{lid}:{now_ts:.3f}")
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                crow = conn.execute("SELECT value FROM runtime_meta WHERE key=?", (f"gather_cd:{lid}",)).fetchone()
                cd_until = 0.0
                if crow is not None:
                    try:
                        cd_until = float(str(crow[0] or "0").strip() or 0.0)
                    except Exception:
                        try:
                            cd_until = float(json.loads(str(crow[0] or "0")))
                        except Exception:
                            cd_until = 0.0
                if cd_until > now_ts:
                    conn.execute("ROLLBACK;")
                    rem_min = max(1, int(math.ceil((cd_until - now_ts) / 60.0)))
                    return False, f"这附近的资源刚采过一轮，过 {rem_min} 分钟再来逛逛吧……让小花小草和小贝壳们歇口气、再冒出一些来。"

                place_name = VILLAGE_LOCATIONS.get(lid, {}).get("name", lid)
                has_light = self._has_light_effect_conn(conn, now_ts)
                night_woods = lid == "vil:woods" and is_dark
                night_unlock = night_woods and has_light

                pool = list(GATHER_POOLS.get(lid, []))
                picks: list[dict[str, Any]] = []
                if night_unlock:
                    picks.append(rng.choice(NIGHT_WOODS_RARE_POOL))
                    if rng.random() < 0.55:
                        picks.append(self._weighted_pick(rng, pool))
                else:
                    for _ in range(rng.choice([1, 2])):
                        picks.append(self._weighted_pick(rng, pool))

                got_names: list[str] = []
                for spec_it in picks:
                    if not spec_it:
                        continue
                    nm = str(spec_it["name"])
                    kind = str(spec_it.get("kind") or "curio")
                    bp = int(spec_it.get("base_price", 8) or 8)
                    tags = list(spec_it.get("tags") or [])
                    lore = str(spec_it.get("lore") or "")
                    got_names.append(nm)
                    if kind == "food":
                        def_id = str(spec_it.get("item_def_id") or "")
                        if def_id and self.store.component_bridge().get_registry().get(def_id) is not None:
                            self._insert_item_conn(
                                conn, now_ts,
                                display_name=nm, item_key=def_id, item_def_id=def_id,
                                props={"tags": tags, "base_price": bp, "gathered_at": now_ts},
                                servings=1, origin_kind="gathered", origin_actor_id="self", origin_name="星澜亲手采集的",
                                location="bag", category="food", inedible=False, lore=lore,
                            )
                        else:
                            self._insert_item_conn(
                                conn, now_ts,
                                display_name=nm, item_key=f"gather_{spec_it['key']}", item_def_id="",
                                props={"tags": tags, "base_price": bp, "gathered_at": now_ts},
                                phys_effects={"satiety": float(spec_it.get("satiety", 0.12)), "hydration": float(spec_it.get("hydration", 0.04))},
                                servings=1, origin_kind="gathered", origin_actor_id="self", origin_name="星澜亲手采集的",
                                location="bag", category="food", inedible=False,
                                namespace_id=f"food:gather_{spec_it['key']}", lore=lore,
                            )
                    else:
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm, item_key=f"curio_gather_{spec_it['key']}", item_def_id="",
                            props={"tags": tags, "base_price": bp, "gathered_at": now_ts, "curio": True},
                            servings=1, origin_kind="gathered", origin_actor_id="self", origin_name="星澜亲手采集的",
                            location="bag", category="keepsake", inedible=True,
                            namespace_id=f"curio:gather_{spec_it['key']}", lore=lore,
                        )

                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES (?, ?)",
                    (f"gather_cd:{lid}", repr(now_ts + 900.0)),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        got_str = "、".join(f"「{n}」" for n in got_names) if got_names else "一点小惊喜"
        text = f"你在{place_name}花了一刻钟慢慢搜寻，采到了 {got_str}，已经收进随身小包（卖去寄卖行或杂货铺都能换星贝）。"
        if night_unlock:
            text = f"手电的光柱切开林间的黑暗，照出了白天看不见的稀罕物！{text}（夜间手电照明解锁了稀有夜光采集！）"
        elif night_woods and not has_light:
            text += "林子里黑漆漆的，要是有手电筒照明，说不定能发现更稀罕的小东西"
        return True, text

    @staticmethod
    def _weighted_pick(rng: random.Random, pool: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not pool:
            return None
        weights = [max(1, int(x.get("weight", 10) or 10)) for x in pool]
        return rng.choices(pool, weights=weights, k=1)[0]

    def fish(self, now: float | None = None) -> tuple[bool, str]:
        from .item_components import ItemStack
        from .world_farm_shop import FISH_COMMON_POOL

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        st = self._state_dict()
        layer = str(st.get("layer") or "home")
        lid = str(st.get("location_id") or "")
        if layer != "village" or lid not in ("vil:beach", "vil:pier"):
            return False, "钓鱼得去水边抛竿才行——月汐海滩（vil:beach）或者旧渔港栈桥（vil:pier）都很合适，先去那边吧。"

        rod_row = None
        for r in self._live_items():
            ik = str(r["item_key"] or "")
            nm = str(r["display_name"] or "")
            if "fishing_rod" in ik or "鱼竿" in nm:
                rod_row = r
                break
        if rod_row is None:
            return False, "随身包里和家里都没找到鱼竿……空手可钓不上鱼哦，先去集市街的日用百货小铺（shop_daily）花 75 星贝买一根鱼竿再来吧！"

        with self.store._lock:
            conn = self.store._connect()
            crow = conn.execute("SELECT value FROM runtime_meta WHERE key='active_fishing'").fetchone()
        af: dict[str, Any] = {}
        if crow is not None and str(crow[0] or "").strip():
            try:
                v = json.loads(str(crow[0]))
                if isinstance(v, dict):
                    af = v
            except Exception:
                af = {}

        if not af.get("cast_ts"):
            spot = lid
            with self.store._lock:
                conn = self.store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('active_fishing', ?)",
                        (json.dumps({"cast_ts": float(now_ts), "spot": spot, "rod_item_id": str(rod_row["item_id"])}, ensure_ascii=False),),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            place_zh = VILLAGE_LOCATIONS.get(spot, {}).get("name", "海边")
            return True, f"抛竿！你在{place_zh}迎着海风把鱼线远远甩了出去，饵钩划出一道银亮的弧线落进水里。浮漂正随着波纹轻轻晃动——过 5 到 45 秒再来调用 fish 收竿，太早或太晚鱼儿都会跑哦！"

        cast_ts = float(af.get("cast_ts") or now_ts)
        spot = str(af.get("spot") or lid)
        dt_sec = float(now_ts) - cast_ts

        if dt_sec < 5.0:
            with self.store._lock:
                conn = self.store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('active_fishing', '{}')")
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            return False, f"太早收竿啦（才过了不到 5 秒）！浮漂还没站稳就被你拽了上来，水花溅了一脸，鱼儿早被惊跑了。已经收起这次的空钩（状态已清空），重新抛竿等至少 5 秒再收吧。"

        if dt_sec > 45.0:
            with self.store._lock:
                conn = self.store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('active_fishing', '{}')")
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            return False, "这次收竿太晚啦——你一走神过去了这么久，鱼儿早把饵叼走、吃干抹净溜之大吉了，浮漂空荡荡的。已清空这次的鱼线状态，重新抛竿吧（5 到 45 秒内收竿最佳）。"

        # Valid window 5..45s
        rng = random.Random(f"fish:{spot}:{now_ts:.3f}")
        roll = rng.random()
        catch_info: dict[str, Any]
        if roll < 0.65:
            base_c = FISH_COMMON_POOL[int(rng.randrange(len(FISH_COMMON_POOL)))]
            catch_info = {"kind": "fish", **base_c}
        elif roll < 0.90:
            catch_info = {"kind": "fish", "item_def_id": "ihh:sea_bass", "name": "海鲈鱼", "satiety": 0.12, "base_price": 16}
        else:
            surprise = rng.choice(["漂流瓶", "旧铁盒"])
            catch_info = {"kind": "curio", "name": surprise, "base_price": 32 if surprise == "漂流瓶" else 26}

        bridge = self.store.component_bridge()
        used_up = False
        uses_left = 1
        catch_name_out = ""
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rrow = conn.execute("SELECT * FROM items_state WHERE item_id=? AND status NOT IN ('consumed','archived','trashed')", (str(rod_row["item_id"]),)).fetchone()
                if rrow is None:
                    conn.execute("ROLLBACK;")
                    return False, "收竿时发现手边的鱼竿已经不在包里了……这次鱼线先收回，找根好鱼竿再来。"
                try:
                    raw_sj = str(rrow["stack_json"] or "")
                    st_obj = ItemStack.from_dict(json.loads(raw_sj)) if raw_sj else bridge.stack_from_row(rrow)
                except Exception:
                    st_obj = bridge.stack_from_row(rrow)
                rprops = json.loads(rrow["physical_props_json"] or "{}")
                uprof = rprops.get("utility_profile") if isinstance(rprops.get("utility_profile"), dict) else {}
                max_d = int(st_obj.get("ihh:max_damage") or uprof.get("uses_total") or 40)
                dmg_old = int(st_obj.get("ihh:damage") or 0)
                dmg_new = min(max_d, dmg_old + 1)
                st_new = st_obj.with_component("ihh:max_damage", max_d).with_component("ihh:damage", dmg_new)
                uses_left = max(0, max_d - dmg_new)
                used_up = uses_left <= 0
                rprops["utility_uses_remaining"] = uses_left
                rprops["last_fished_at"] = now_ts
                new_rstatus = "consumed" if used_up else str(rrow["status"] or "seen")
                conn.execute(
                    "UPDATE items_state SET status=?, physical_props_json=?, stack_json=?, stack_hash=?, updated_at=? WHERE item_id=?",
                    (new_rstatus, json.dumps(rprops, ensure_ascii=False), json.dumps(st_new.to_dict(), ensure_ascii=False), st_new.stack_hash(), now_ts, str(rrow["item_id"])),
                )
                if used_up:
                    conn.execute("UPDATE item_provenance SET qty_remaining=0 WHERE stack_uid=?", (str(rrow["item_id"]),))
                    conn.execute(
                        "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='used_up' WHERE event_id=?",
                        (now_ts, str(rrow["event_id"])),
                    )

                if catch_info["kind"] == "fish":
                    def_id = str(catch_info.get("item_def_id") or "")
                    nm_c = str(catch_info["name"])
                    if def_id and bridge.get_registry().get(def_id) is not None:
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm_c, item_key=def_id, item_def_id=def_id,
                            props={"tags": ["鲜鱼", "鱼", "渔获"], "base_price": int(catch_info.get("base_price", 10))},
                            servings=1, origin_kind="caught", origin_actor_id="self", origin_name="星澜亲手钓到的",
                            location="bag", category="food", inedible=False,
                        )
                    else:
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm_c, item_key=f"caught_{int(now_ts)}", item_def_id="",
                            props={"tags": ["鲜鱼", "鱼", "渔获"], "base_price": int(catch_info.get("base_price", 8))},
                            phys_effects={"satiety": float(catch_info.get("satiety", 0.12)), "hydration": 0.04},
                            servings=1, origin_kind="caught", origin_actor_id="self", origin_name="星澜亲手钓到的",
                            location="bag", category="food", inedible=False,
                            namespace_id=f"food:caught_{int(now_ts)}",
                        )
                    catch_name_out = nm_c
                else:
                    nm_c = str(catch_info["name"])
                    lore_c = "一只被海水冲刷得发亮的旧玻璃瓶，里面卷着半张陌生人的手绘地图。" if nm_c == "漂流瓶" else "一只海边旧铁盒，锈迹斑斑却扣得很紧，里面说不定藏着旧邮票或小零件。"
                    self._insert_item_conn(
                        conn, now_ts,
                        display_name=nm_c, item_key=f"caught_surprise_{nm_c}", item_def_id="",
                        props={"tags": ["奇物", "渔获惊喜", "贝壳" if nm_c == "漂流瓶" else "铁盒", "收藏"], "base_price": int(catch_info["base_price"]), "lore": lore_c, "curio": True},
                        servings=1, origin_kind="caught", origin_actor_id="self", origin_name="星澜亲手钓到的",
                        location="bag", category="keepsake", inedible=True,
                        namespace_id=f"curio:caught_{nm_c}", lore=lore_c,
                    )
                    catch_name_out = nm_c

                conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('active_fishing', '{}')")
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        left_hint = "鱼竿也到了寿终正寝的时候，收竿后光荣退休了（已标为消耗完）。" if used_up else f"鱼竿磨损了一点，还很耐用（大约还能用 {uses_left} 次左右）。"
        return True, f"收竿大成功！鱼线绷得紧紧的，你手腕一使劲，把「{catch_name_out}」从水里拉了上来，水花亮晶晶地甩了一路！渔获已经放进随身小包，{left_hint}"

    # ==================================================================
    # P2: Shops & buy
    # ==================================================================

    def list_shops_all(self) -> list[dict[str, Any]]:
        with self.store._lock:
            conn = self.store._connect()
            rows = {str(r["shop_id"]): dict(r) for r in conn.execute("SELECT * FROM world_shops").fetchall()}
        ordered_ids = [s[0] for s in SHOP_SEEDS] + [sid for sid in rows if sid not in {s[0] for s in SHOP_SEEDS}]
        out: list[dict[str, Any]] = []
        for sid in ordered_ids:
            r = rows.get(sid)
            if not r:
                continue
            out.append({
                "shop_id": str(r["shop_id"]),
                "name": str(r["name"]),
                "location_id": str(r["location_id"]),
                "shop_kind": str(r["shop_kind"]),
                "npc_owner_id": str(r["npc_owner_id"]),
            })
        return out

    def shops_here(self) -> list[dict[str, Any]]:
        st = self._state_dict()
        if str(st.get("layer") or "home") != "village":
            return []
        lid = str(st.get("location_id") or "")
        return [s for s in self.list_shops_all() if s["location_id"] == lid]

    def list_shop(self, shop_id: str, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        brief = self.ensure_daily_brief(now=now_ts)
        sid = str(shop_id or "").strip()
        with self.store._lock:
            conn = self.store._connect()
            srow = conn.execute("SELECT * FROM world_shops WHERE shop_id=?", (sid,)).fetchone()
            if srow is None:
                return {}
            items_rows = conn.execute("SELECT * FROM world_shop_stock WHERE shop_id=? ORDER BY rowid ASC", (sid,)).fetchall()
        bi = brief.get("summary", {}).get("buy_interest") or {}
        interest_out = {
            "tag": str(bi.get("tag") or ""),
            "label": str(bi.get("label") or ""),
            "mult": float(bi.get("mult", 1.0) or 1.0),
        }
        items: list[dict[str, Any]] = []
        for r in items_rows:
            up = int(r["unit_price"])
            disc = float(r["discount"] if r["discount"] is not None else 1.0) or 1.0
            eff = max(1, round(up * disc))
            items.append({
                "sku": str(r["sku"]),
                "item_def_id": str(r["item_def_id"] or ""),
                "display_name": str(r["display_name"]),
                "unit_price": int(up),
                "effective_price": int(eff),
                "discount": float(disc),
                "stock": int(r["stock"]),
                "category": str(r["category"] or "general"),
            })
        return {
            "shop_id": sid,
            "name": str(srow["name"]),
            "location_id": str(srow["location_id"]),
            "buy_interest": interest_out,
            "items": items,
        }

    def _issue_stock_item_conn(self, conn: Any, now_ts: float, shop_row: Any, srow: Any, count: int, unit_price_eff: int) -> None:
        from .item_catalog import BUILTIN_ITEM_CATALOG, resolve_incoming_item

        sid = str(shop_row["shop_id"])
        shop_name = str(shop_row["name"])
        actor_id = f"shop:{sid}"
        disp = str(srow["display_name"])
        sku = str(srow["sku"])
        cat = str(srow["category"] or "")
        def_id = str(srow["item_def_id"] or "")
        try:
            custom = json.loads(srow["custom_spec_json"] or "{}")
        except Exception:
            custom = {}
        if not isinstance(custom, dict):
            custom = {}

        if cat == "seed" or custom.get("kind") == "seed":
            from .world_farm_shop import CROPS
            crop_key = str(custom.get("crop_key") or "")
            if not crop_key:
                for c in CROPS:
                    if c["seed_sku"] == sku:
                        crop_key = c["crop_key"]
                        break
            self._insert_item_conn(
                conn, now_ts,
                display_name=disp, item_key=f"seed_{crop_key}", item_def_id="",
                props={"is_seed": True, "seed_crop": crop_key, "tags": ["种子", "园艺"], "buy_price": int(unit_price_eff)},
                affordances=["inspect", "store", "trash"],
                servings=count, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
                location="bag", category="ingredient", inedible=True,
                namespace_id=f"seed:{crop_key}",
                item_profile_override={
                    "item_key": f"seed_{crop_key}", "display_aliases": [disp, crop_key],
                    "category": "ingredient", "phys_effects": {}, "mood_effects": {},
                    "craft_role": "ingredient", "shelf_life_hours": 9999.0, "inedible": True,
                    "forbidden": False, "source": "gm_inferred", "gm_reasoning": "作物种子（不可直接食用，用于种植）",
                    "updated_at": float(now_ts),
                },
            )
            return

        if cat == "utility" or custom.get("kind") == "utility":
            uk = str(custom.get("item_key") or "")
            if not uk and sku.startswith("util_"):
                uk = sku[len("util_"):]
            target_name = disp
            from .utility_items import UTILITY_ITEM_CATALOG
            for c in UTILITY_ITEM_CATALOG:
                if c["item_key"] == uk:
                    target_name = c["display_name"]
                    break
            spec = resolve_incoming_item(target_name, catalog=BUILTIN_ITEM_CATALOG, act_kind="feed")
            for _i in range(count):
                up_props = dict(spec.physical_props or {})
                up_props["buy_price"] = int(unit_price_eff)
                up_props["source_kind"] = "bought"
                self._insert_item_conn(
                    conn, now_ts,
                    display_name=disp, item_key=str(spec.item_key or uk), item_def_id="",
                    props=up_props,
                    affordances=list(spec.affordances or ["use", "inspect", "place", "store"]),
                    servings=1, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
                    location="bag", category="utility", inedible=True,
                    namespace_id=str(spec.namespace_id or f"util:{uk}"),
                    item_profile_override=up_props.get("item_profile") if isinstance(up_props.get("item_profile"), dict) else None,
                )
            return

        if def_id:
            reg = self.store.component_bridge().get_registry()
            if reg.get(def_id) is not None:
                self._insert_item_conn(
                    conn, now_ts,
                    display_name=disp, item_key=def_id, item_def_id=def_id,
                    props={"tags": list(custom.get("tags") or []), "buy_price": int(unit_price_eff)},
                    servings=count, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
                    location="bag", category=cat if cat in ("food", "drink") else "food", inedible=False,
                )
            else:
                self._insert_item_conn(
                    conn, now_ts,
                    display_name=disp, item_key=f"bought_{sku}", item_def_id="",
                    props={"tags": list(custom.get("tags") or []), "buy_price": int(unit_price_eff), "orig_item_def_id": def_id},
                    phys_effects={"satiety": 0.12, "hydration": 0.12},
                    servings=count, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
                    location="bag", category="drink" if cat == "drink" else "food", inedible=False,
                    namespace_id=f"food:bought_{sku}",
                )
            return

        if custom.get("kind") == "local_food":
            phys = dict(custom.get("phys_effects") or {"hydration": 0.2})
            lcat = str(custom.get("category") or "drink")
            tags_l = list(custom.get("tags") or ["热饮"])
            self._insert_item_conn(
                conn, now_ts,
                display_name=disp, item_key=f"drink_{sku}", item_def_id="",
                props={"tags": tags_l, "buy_price": int(unit_price_eff), "temp": "warm"},
                affordances=["drink", "inspect", "store_pantry", "discard"],
                phys_effects=phys,
                servings=count, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
                location="bag", category=lcat, inedible=False,
                namespace_id=f"food:drink_{sku}",
            )
            return

        bp = int(custom.get("price") or srow["unit_price"] or 10)
        lore = str(custom.get("lore") or f"{disp}，带着小镇特色气息的小物件。")
        self._insert_item_conn(
            conn, now_ts,
            display_name=disp, item_key=f"curio_{sku}", item_def_id="",
            props={"tags": ["奇物", "小玩意", "收藏", "摆件"], "base_price": bp, "buy_price": int(unit_price_eff), "curio": True},
            servings=count, origin_kind="bought", origin_actor_id=actor_id, origin_name=shop_name,
            location="bag", category="keepsake", inedible=True,
            namespace_id=f"curio:{sku}", lore=lore,
        )

    def buy(self, sku: str, shop_id: str = "", count: int = 1, now: float | None = None) -> tuple[bool, str]:
        try:
            if isinstance(count, bool):
                raise ValueError("bool")
            n = int(count)
        except Exception:
            return False, "购买份数必须是 1 到 20 之间的整数。"
        if n < 1 or n > 20:
            return False, f"一次购买 {count} 件超出范围啦，单笔限购 1 到 20 份方便拿稳。"

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        self.get_wallet(now=now_ts)
        self.ensure_daily_brief(now=now_ts)

        q_sku = str(sku or "").strip()
        q_shop = str(shop_id or "").strip()

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                st = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
                layer = str(st["layer"] or "home") if st else "home"
                cur_loc = str(st["location_id"] or "") if st else ""
                cur_name = str(st["location_name"] or cur_loc) if st else cur_loc
                iu = float(st["in_transit_until"] or 0.0) if st else 0.0

                shop_row = None
                srow = None
                if q_shop:
                    shop_row = conn.execute("SELECT * FROM world_shops WHERE shop_id=?", (q_shop,)).fetchone()
                    if shop_row is None:
                        conn.execute("ROLLBACK;")
                        return False, f"找不到编号为 {q_shop} 的店铺……小镇里能逛的有杂货食材铺（shop_grocery）、种子铺（shop_seed）、日用百货（shop_daily）、寄卖行（shop_curio）、水产摊（shop_fishery）和茶咖屋（shop_teahouse）。"
                    shop_name = str(shop_row["name"])
                    shop_loc = str(shop_row["location_id"])
                    loc_zh = VILLAGE_LOCATIONS.get(shop_loc, {}).get("name", shop_loc)
                    if layer != "village" or iu > now_ts or cur_loc != shop_loc:
                        conn.execute("ROLLBACK;")
                        return False, f"买东西得去 {shop_name}（{loc_zh}，{shop_loc}）店里挑才行——你现在在 {cur_name}（{cur_loc}），先 go_to 到店里再购买吧。"
                    srow = conn.execute("SELECT * FROM world_shop_stock WHERE shop_id=? AND sku=?", (q_shop, q_sku)).fetchone()
                    if srow is None:
                        srow = conn.execute("SELECT * FROM world_shop_stock WHERE shop_id=? AND (display_name=? OR display_name LIKE ?) ORDER BY CASE WHEN display_name=? THEN 0 ELSE 1 END LIMIT 1", (q_shop, q_sku, f"%{q_sku}%", q_sku)).fetchone()
                    if srow is None:
                        conn.execute("ROLLBACK;")
                        return False, f"{shop_name}的货架上没有「{q_sku}」这个商品……可以先 list_shop 看看这家店今天卖什么。"
                else:
                    if layer != "village" or iu > now_ts:
                        conn.execute("ROLLBACK;")
                        return False, "买东西得先去小镇的店里才行——你现在不在小镇店铺里，先去集市商店街（vil:market）或对应店铺吧。"
                    srows = conn.execute(
                        "SELECT s.* FROM world_shop_stock s JOIN world_shops w ON w.shop_id = s.shop_id WHERE w.location_id=? ORDER BY w.shop_id, s.rowid",
                        (cur_loc,),
                    ).fetchall()
                    exact = [r for r in srows if str(r["sku"]) == q_sku]
                    fuzzy = [r for r in srows if str(r["sku"]) != q_sku and (str(r["display_name"]) == q_sku or q_sku in str(r["display_name"]))]
                    srow = (exact or fuzzy or [None])[0]
                    if srow is None:
                        conn.execute("ROLLBACK;")
                        return False, f"你现在所在的{cur_name}的店铺里没有卖「{q_sku}」……看看当前店铺的 list_shop 货架，或者 go_to 去卖这个东西的店。"
                    shop_row = conn.execute("SELECT * FROM world_shops WHERE shop_id=?", (str(srow["shop_id"]),)).fetchone()

                stock = int(srow["stock"])
                if stock != -1 and stock < n:
                    conn.execute("ROLLBACK;")
                    return False, f"「{srow['display_name']}」货架上只剩 {max(0, stock)} 件现货了，不够拿 {n} 件……可以少买几件，或者等明天补货再来。"

                up = int(srow["unit_price"])
                disc = float(srow["discount"] if srow["discount"] is not None else 1.0) or 1.0
                unit_eff = max(1, int(round(up * disc)))
                total = unit_eff * n

                wrow = conn.execute("SELECT balance, total_spent FROM world_wallet WHERE id=1").fetchone()
                bal = int(wrow["balance"] or 0) if wrow else 120
                spent = int(wrow["total_spent"] or 0) if wrow else 0
                if bal < total:
                    conn.execute("ROLLBACK;")
                    return False, f"小钱包余额不够啦：买 {n} 份「{srow['display_name']}」需要 {total} 星贝（每件 {unit_eff} 星贝），可小钱包里只有 {bal} 星贝。去种点菜、钓点鱼或者做点手作卖掉攒够钱再来吧！"

                new_bal = bal - total
                conn.execute(
                    "UPDATE world_wallet SET balance=?, total_spent=?, updated_at=? WHERE id=1",
                    (new_bal, spent + total, now_ts),
                )
                self.add_ledger_entry_conn(
                    conn, now_ts, -total, "buy", str(srow["display_name"]),
                    balance_after=new_bal, counterparty=str(srow["shop_id"]),
                    note=f"在{shop_row['name']}购买 {srow['display_name']} ×{n}（单价 {unit_eff} 星贝）",
                )
                if stock != -1:
                    conn.execute(
                        "UPDATE world_shop_stock SET stock=stock-?, updated_at=? WHERE shop_id=? AND sku=?",
                        (n, now_ts, str(srow["shop_id"]), str(srow["sku"])),
                    )

                # Issue items into bag in the SAME transaction (all-or-nothing atomicity)
                self._issue_stock_item_conn(conn, now_ts, shop_row, srow, n, unit_eff)

                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        disc_note = "（赶上了今日折扣价！）" if disc < 0.999 else ""
        return True, f"你在{shop_row['name']}买到了 {n} 份「{srow['display_name']}」{disc_note}，共花 {total} 星贝（单价 {unit_eff} 星贝），东西已经稳稳放进随身小包。小钱包里现在剩 {new_bal} 星贝。"
    # ==================================================================
    # P2: Sell economy & wallet admin
    # ==================================================================

    @staticmethod
    def _main_origin_kind_from_rows(conn: Any, uid: str) -> str:
        r = conn.execute(
            "SELECT origin_kind, SUM(qty_remaining) AS q FROM item_provenance WHERE stack_uid=? GROUP BY origin_kind ORDER BY (q > 0) DESC, q DESC, MIN(received_at) ASC LIMIT 1",
            (str(uid),),
        ).fetchone()
        return str(r[0] or "") if r and r[0] else ""

    def sell_list_preview(self, limit: int = 40, now: float | None = None) -> list[dict[str, Any]]:
        from .world_farm_shop import estimate_unit_sell_price

        now_ts = float(now if now is not None else time.time())
        brief = self.ensure_daily_brief(now=now_ts)
        interest = brief.get("summary", {}).get("buy_interest") or {}
        lim = max(1, min(500, int(limit or 40)))

        with self.store._lock:
            conn = self.store._connect()
            rows = conn.execute(
                """SELECT i.*,
                          (SELECT p.origin_kind FROM item_provenance p
                           WHERE p.stack_uid = i.item_id
                           ORDER BY CASE WHEN p.qty_remaining > 0 THEN 0 ELSE 1 END, p.qty_remaining DESC, p.received_at ASC, p.prov_id ASC
                           LIMIT 1) AS main_origin_kind
                   FROM items_state i
                   WHERE i.status NOT IN ('consumed', 'archived', 'trashed')
                   ORDER BY i.received_at DESC"""
            ).fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                props = json.loads(r["physical_props_json"] or "{}")
            except Exception:
                props = {}
            rem = int(props.get("servings_remaining", props.get("servings_total", 1)) or 0)
            if rem <= 0:
                continue
            okind = str(r["main_origin_kind"] or props.get("source_kind") or "")
            unit_p, reason, src_kind, is_gift = estimate_unit_sell_price(
                display_name=str(r["display_name"]),
                item_key=str(r["item_key"]),
                props=props,
                origin_kind=okind,
                buy_interest=interest,
                item_profile=props.get("item_profile") if isinstance(props.get("item_profile"), dict) else None,
            )
            out.append({
                "item_id": str(r["item_id"]),
                "event_id": str(r["event_id"]),
                "display_name": str(r["display_name"]),
                "servings_remaining": int(rem),
                "location": str(r["location"] or ""),
                "unit_price": int(unit_p),
                "source_kind": str(src_kind or okind),
                "is_gift_item": bool(is_gift),
                "reason": str(reason),
            })
        out.sort(key=lambda d: 1 if d["is_gift_item"] else 0)
        return out[:lim]

    def sell(self, target: str, portions: int = 1, now: float | None = None) -> tuple[bool, str]:
        from .world_farm_shop import estimate_unit_sell_price

        try:
            if isinstance(portions, bool):
                raise ValueError("bool")
            n = int(portions)
        except Exception:
            return False, "出售份数必须是至少 1 的整数。"
        if n < 1:
            return False, "出售份数至少要是 1 份哦。"
        q = str(target or "").strip()
        if not q:
            return False, "请指定要出售的物品名称、item_id 或 event_id。"

        now_ts = float(now if now is not None else time.time())
        brief = self.ensure_daily_brief(now=now_ts)
        interest = brief.get("summary", {}).get("buy_interest") or {}
        demand_label = str(interest.get("label") or "")

        bridge = self.store.component_bridge()
        event_id_out = ""
        sold_out = False
        new_bal = 0
        unit_p = 0
        total = 0
        item_disp = ""

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                live_rows = conn.execute(
                    "SELECT i.*, (SELECT p.origin_kind FROM item_provenance p WHERE p.stack_uid = i.item_id AND p.qty_remaining > 0 ORDER BY p.qty_remaining DESC, p.received_at ASC LIMIT 1) AS okind_pos FROM items_state i WHERE i.status NOT IN ('consumed','archived','trashed') ORDER BY i.received_at DESC"
                ).fetchall()

                row = None
                for r in live_rows:
                    if str(r["item_id"]) == q or str(r["event_id"]) == q:
                        row = r
                        break
                if row is None:
                    exact_name = [r for r in live_rows if str(r["display_name"]) == q or str(r["item_key"]) == q]
                    sub = [r for r in live_rows if q in str(r["display_name"]) or q in str(r["item_key"])]
                    cand = exact_name or sub
                    if cand:
                        non_gift = [r for r in cand if str(r["okind_pos"] or "") not in ("gift", "mail")]
                        row = (non_gift or cand)[0]

                if row is None:
                    conn.execute("ROLLBACK;")
                    return False, f"没有找到可出售的「{q}」……随身包、桌面或屋里现存物品里都没匹配上，可以先 sell_list_preview 看看能卖什么。"

                props = json.loads(row["physical_props_json"] or "{}")
                total_serv = max(1, int(props.get("servings_total", 1) or 1))
                rem = int(props.get("servings_remaining", total_serv) or 0)
                if rem <= 0 or n > rem:
                    conn.execute("ROLLBACK;")
                    return False, f"「{row['display_name']}」现在只剩 {max(0, rem)} 份，不够卖出 {n} 份哦。"

                okind = str(row["okind_pos"] or props.get("source_kind") or self._main_origin_kind_from_rows(conn, str(row["item_id"])) or "")
                unit_p, reason, _src, _ig = estimate_unit_sell_price(
                    display_name=str(row["display_name"]),
                    item_key=str(row["item_key"]),
                    props=props,
                    origin_kind=okind,
                    buy_interest=interest,
                    item_profile=props.get("item_profile") if isinstance(props.get("item_profile"), dict) else None,
                )
                total = int(unit_p) * n
                new_rem = rem - n
                sold_out = new_rem <= 0
                props["servings_remaining"] = new_rem

                # Pure FIFO batch quantity settlement (NEVER gift credit wrapper!)
                bridge.settle_provenance_quantity_conn(conn, str(row["item_id"]), n, now_ts)

                st_json_new = self._sync_stack_count_json(str(row["stack_json"] or ""), new_rem)
                new_status = "consumed" if sold_out else str(row["status"] or "seen")
                conn.execute(
                    "UPDATE items_state SET status=?, physical_props_json=?, stack_json=COALESCE(NULLIF(?, ''), stack_json), updated_at=? WHERE item_id=?",
                    (new_status, json.dumps(props, ensure_ascii=False), st_json_new, now_ts, str(row["item_id"])),
                )
                if sold_out:
                    cur = conn.execute(
                        "UPDATE event_consumption SET status='consumed', consumed_action='sold', consumed_at=? WHERE event_id=?",
                        (now_ts, str(row["event_id"])),
                    )
                    if cur.rowcount == 0:
                        conn.execute(
                            "INSERT OR REPLACE INTO event_consumption (event_id, status, seen_count, consumed_at, consumed_action) VALUES (?, 'consumed', 0, ?, 'sold')",
                            (str(row["event_id"]), now_ts),
                        )

                # Counterparty flavor shop
                st_row = conn.execute("SELECT layer, location_id FROM world_state WHERE id=1").fetchone()
                counterparty = "village_consignment"
                if st_row and str(st_row["layer"]) == "village":
                    lid = str(st_row["location_id"])
                    shops_here_rows = conn.execute("SELECT shop_id FROM world_shops WHERE location_id=? ORDER BY shop_id", (lid,)).fetchall()
                    sids = [str(x["shop_id"]) for x in shops_here_rows]
                    preferred = "shop_grocery" if not props.get("is_seed") and not props.get("category") in ("keepsake", "curio", "decor") else "shop_curio"
                    if preferred in sids:
                        counterparty = preferred
                    elif sids:
                        counterparty = sids[0]

                wrow = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
                bal_old = int(wrow["balance"] or 0) if wrow else 0
                new_bal = bal_old + total
                conn.execute(
                    "UPDATE world_wallet SET balance=?, total_earned=COALESCE(total_earned,0)+?, updated_at=? WHERE id=1",
                    (new_bal, total, now_ts),
                )
                self.add_ledger_entry_conn(
                    conn, now_ts, total, "sell", str(row["display_name"]),
                    balance_after=new_bal, counterparty=counterparty,
                    note=f"售出 {row['display_name']} ×{n}（单价 {unit_p} 星贝）",
                    item_id=str(row["item_id"]),
                )
                item_disp = str(row["display_name"])
                event_id_out = str(row["event_id"])
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        if sold_out and event_id_out:
            try:
                self.store.resolve_matching_thoughts(source_event_id=event_id_out)
            except Exception:
                pass

        hot_note = f"（正赶上今日收购热潮：{demand_label}）" if ("热潮" in reason or "加价" in reason) else ""
        return True, f"你把 {n} 份「{item_disp}」卖给收东西的店家，对方爽快地数给你 {total} 星贝（每份 {unit_p} 星贝）{hot_note}。小钱包里现在攒了 {new_bal} 星贝！"

    def adjust_wallet(self, delta: int, reason: str, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        try:
            d = int(delta)
        except Exception:
            return False, "调整金额必须是整数星贝。"
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
                if r is None:
                    seed_world_defaults_conn(conn, now_ts, self._allowance_daily_cfg())
                    r = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
                bal = int(r["balance"] or 0)
                nb = bal + d
                if nb < 0:
                    conn.execute("ROLLBACK;")
                    return False, f"扣减后余额不能小于 0：小钱包当前只有 {bal} 星贝，没法一次扣掉 {abs(d)} 星贝。"
                conn.execute("UPDATE world_wallet SET balance=?, updated_at=? WHERE id=1", (nb, now_ts))
                self.add_ledger_entry_conn(
                    conn, now_ts, d, "admin_adjust", "管理员调整零花钱",
                    balance_after=nb, counterparty="admin", note=str(reason or "管理员调整"),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, f"小钱包已调整 {'+' if d >= 0 else ''}{d} 星贝（{reason or '管理员调整'}），当前余额 {nb} 星贝。"

    def set_allowance(self, amount: int) -> tuple[bool, str]:
        try:
            if isinstance(amount, bool):
                raise ValueError("bool")
            a = int(amount)
        except Exception:
            return False, "每日零花钱额度必须是 1 到 5000 的整数。"
        if a < 1 or a > 5000:
            return False, f"每日零花钱额度 {amount} 超出范围，允许设置在 1 到 5000 星贝之间。"
        now_ts = time.time()
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT id FROM world_wallet WHERE id=1").fetchone()
                if r is None:
                    seed_world_defaults_conn(conn, now_ts, self._allowance_daily_cfg())
                conn.execute("UPDATE world_wallet SET allowance_daily=?, updated_at=? WHERE id=1", (a, now_ts))
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, f"已把每日零花钱额度调整为 {a} 星贝，之后跨天发放时按这个新标准入账（当日已领过的话明天生效）。"

    # ==================================================================
    # P2: Daily brief & local world events
    # ==================================================================

    def ensure_daily_brief(self, now: float | None = None) -> dict[str, Any]:
        from .world_farm_shop import LOCAL_WORLD_EVENTS, build_daily_brief_local

        now_ts = float(now if now is not None else time.time())
        date_str = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
        w_label, _l_label, _t = self._weather_brief_tuple(now_ts)
        season_zh = ""
        try:
            w = self.store.get_effective_weather(self.config if isinstance(self.config, dict) else {}, now=now_ts)
            season_zh = str(getattr(w, "season_zh", "") or "")
        except Exception:
            season_zh = ""

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                r = conn.execute("SELECT * FROM world_daily_brief WHERE brief_date=?", (date_str,)).fetchone()
                if r is None:
                    theme_text, summary = build_daily_brief_local(date_str, w_label, season_zh)
                    conn.execute(
                        "INSERT INTO world_daily_brief (brief_date, theme_text, summary_json, created_at, llm_used) VALUES (?,?,?,?,0)",
                        (date_str, theme_text, json.dumps(summary, ensure_ascii=False), now_ts),
                    )
                    # Spawn 3 deterministic daily world events idempotently (end of local day expiry)
                    try:
                        end_dt = datetime.fromtimestamp(now_ts).replace(hour=23, minute=59, second=59, microsecond=0)
                        expires_ts = float(end_dt.timestamp())
                    except Exception:
                        expires_ts = now_ts + 12 * 3600.0
                    tpl_map = {t["tpl_id"]: t for t in LOCAL_WORLD_EVENTS}
                    compact_date = date_str.replace("-", "")
                    for tid in (summary.get("story_seeds") or [])[:3]:
                        tpl = tpl_map.get(str(tid))
                        if not tpl:
                            continue
                        ev_id = f"ev_{compact_date}_{tpl['tpl_id']}"
                        conn.execute(
                            """INSERT OR IGNORE INTO world_events
                               (event_id, title, kind, location_id, narrative_md, status, choices_json, reward_rule_json,
                                started_at, expires_at, created_by)
                               VALUES (?,?,?,?,?, 'open', '{}', ?, ?, ?, 'local_director')""",
                            (
                                ev_id, tpl["title"], tpl["kind"], tpl["location_id"], tpl["narrative_md"],
                                json.dumps(tpl["reward_rule"], ensure_ascii=False), now_ts, expires_ts,
                            ),
                        )
                    llm_used = 0
                else:
                    theme_text = str(r["theme_text"] or "")
                    try:
                        summary = json.loads(r["summary_json"] or "{}")
                    except Exception:
                        summary = {}
                    llm_used = int(r["llm_used"] or 0)
                    if llm_used != 0:
                        llm_used = 0

                # Idempotent shelf seed + once-per-day deal application (baseline reset -> absolute discount)
                self._ensure_shop_stock_seeded_conn(conn, now_ts)
                arow = conn.execute("SELECT value FROM runtime_meta WHERE key='applied_brief_deals_date'").fetchone()
                applied_date = str(arow[0] or "") if arow is not None else ""
                if applied_date != date_str:
                    conn.execute("UPDATE world_shop_stock SET discount=1.0, updated_at=?", (now_ts,))
                    deals = summary.get("deals") if isinstance(summary.get("deals"), list) else summary.get("shop_deals")
                    for d in (deals or []):
                        if not isinstance(d, dict):
                            continue
                        try:
                            disc_val = float(d.get("discount", 1.0) or 1.0)
                        except Exception:
                            disc_val = 1.0
                        if disc_val <= 0 or disc_val > 1.0:
                            continue
                        conn.execute(
                            "UPDATE world_shop_stock SET discount=?, updated_at=? WHERE shop_id=? AND sku=?",
                            (disc_val, now_ts, str(d.get("shop_id") or ""), str(d.get("sku") or "")),
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('applied_brief_deals_date', ?)",
                        (date_str,),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return {
            "brief_date": date_str,
            "theme_text": theme_text,
            "summary": summary,
            "llm_used": 0,
        }

    def get_active_events(self, now: float | None = None) -> list[dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        from .world_farm_shop import expire_note_for_event

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                exp_rows = conn.execute(
                    "SELECT event_id, title FROM world_events WHERE status IN ('open','active') AND COALESCE(expires_at, 0) > 0 AND expires_at < ?",
                    (now_ts,),
                ).fetchall()
                for er in exp_rows:
                    exp_note = expire_note_for_event(str(er["title"] or ""), str(er["event_id"] or ""))
                    conn.execute(
                        """UPDATE world_events
                           SET status='expired',
                               resolved_at=CASE WHEN COALESCE(resolved_at, 0) <= 0 THEN ? ELSE resolved_at END,
                               resolution_note=?
                           WHERE event_id=?""",
                        (now_ts, exp_note, str(er["event_id"])),
                    )
                rows = conn.execute(
                    "SELECT * FROM world_events WHERE status IN ('open','active') ORDER BY started_at ASC, rowid ASC"
                ).fetchall()
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return [
            {
                "event_id": str(r["event_id"]),
                "title": str(r["title"]),
                "kind": str(r["kind"]),
                "location_id": str(r["location_id"] or ""),
                "narrative_md": str(r["narrative_md"] or ""),
                "status": str(r["status"]),
                "expires_at": float(r["expires_at"] or 0.0),
            }
            for r in rows
        ]

    def join_event(self, event_id: str, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        eid = str(event_id or "").strip()
        bridge = self.store.component_bridge()
        title = ""
        note_out = ""

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                ev = conn.execute("SELECT * FROM world_events WHERE event_id=?", (eid,)).fetchone()
                if ev is None:
                    conn.execute("ROLLBACK;")
                    return False, f"找不到编号为 {eid} 的小镇事件……看看公告栏或 list 一下当前活跃的事件吧。"
                title = str(ev["title"])
                status = str(ev["status"] or "open")
                exp_at = float(ev["expires_at"] or 0.0)
                if status not in ("open", "active"):
                    conn.execute("ROLLBACK;")
                    return False, f"「{title}」这件事已经结束了（当前状态：{status}），不能重复参与领奖励哦。"
                if exp_at > 0 and exp_at < now_ts:
                    from .world_farm_shop import expire_note_for_event
                    exp_note = expire_note_for_event(title, eid)
                    conn.execute(
                        """UPDATE world_events
                           SET status='expired',
                               resolved_at=CASE WHEN COALESCE(resolved_at, 0) <= 0 THEN ? ELSE resolved_at END,
                               resolution_note=?
                           WHERE event_id=?""",
                        (now_ts, exp_note, eid),
                    )
                    conn.execute("COMMIT;")
                    return False, f"「{title}」已经过啦，热闹散场了，去看看别的新鲜事吧。"

                st = conn.execute("SELECT layer, location_id, location_name FROM world_state WHERE id=1").fetchone()
                layer = str(st["layer"] or "home") if st else "home"
                cur_loc = str(st["location_id"] or "") if st else ""
                cur_name = str(st["location_name"] or cur_loc) if st else cur_loc
                ev_loc = str(ev["location_id"] or "")
                if ev_loc and not (layer == "village" and cur_loc == ev_loc):
                    ev_loc_zh = VILLAGE_LOCATIONS.get(ev_loc, {}).get("name", ev_loc)
                    conn.execute("ROLLBACK;")
                    return False, f"「{title}」得去 {ev_loc_zh}（{ev_loc}）现场参与，你现在在 {cur_name}，先 go_to 过去吧。"

                try:
                    rule = json.loads(ev["reward_rule_json"] or "{}")
                except Exception:
                    rule = {}
                if not isinstance(rule, dict):
                    rule = {}

                try:
                    coins = int(rule.get("coins") or rule.get("amount") or rule.get("reward") or 0)
                except Exception:
                    coins = 0
                items_list = rule.get("items") if isinstance(rule.get("items"), list) else []
                npc_id = str(rule.get("npc_id") or "").strip()
                has_npc_rel = bool(npc_id) and ("familiarity" in rule or "warmth" in rule or True)
                water_plots = bool(rule.get("water_plots") or rule.get("water"))

                if coins == 0 and not items_list and not npc_id and not water_plots:
                    coins = 25

                reward_bits: list[str] = []
                if coins:
                    wrow = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
                    bal_new = int(wrow["balance"] or 0) + coins if wrow else 120 + coins
                    conn.execute(
                        "UPDATE world_wallet SET balance=?, total_earned=COALESCE(total_earned,0)+?, updated_at=? WHERE id=1",
                        (bal_new, coins if coins > 0 else 0, now_ts),
                    )
                    self.add_ledger_entry_conn(
                        conn, now_ts, coins, "quest_reward", title,
                        balance_after=bal_new, counterparty=eid,
                        note=f"参与世界事件「{title}」奖励",
                    )
                    reward_bits.append(f"小钱包进账 {coins} 星贝")

                origin_actor_id = f"npc:{npc_id}" if npc_id else "npc:town_event"
                origin_name = "小镇事件礼物"
                if npc_id:
                    nr = conn.execute("SELECT name FROM world_npcs WHERE npc_id=?", (npc_id,)).fetchone()
                    if nr:
                        origin_name = f"{nr['name']}的谢礼"

                for it in items_list[:8]:
                    if not isinstance(it, dict):
                        continue
                    cnt = max(1, int(it.get("count", 1) or 1))
                    nm = str(it.get("name") or it.get("display_name") or "小镇纪念小礼")
                    kind_it = str(it.get("kind") or "")
                    def_id = str(it.get("item_def_id") or "")
                    if kind_it == "seed" or it.get("crop_key"):
                        from .world_farm_shop import CROP_MAP
                        ck = str(it.get("crop_key") or "strawberry")
                        if ck not in CROP_MAP:
                            ck = "strawberry"
                        cinfo = CROP_MAP[ck]
                        sname = cinfo["seed_name"]
                        if nm != sname:
                            nm_out = sname
                        else:
                            nm_out = nm
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm_out, item_key=f"seed_{ck}", item_def_id="",
                            props={"is_seed": True, "seed_crop": ck, "tags": ["种子", "园艺"]},
                            affordances=["inspect", "store", "trash"],
                            servings=cnt, origin_kind="quest", origin_actor_id=origin_actor_id, origin_name=origin_name,
                            location="bag", category="ingredient", inedible=True, namespace_id=f"seed:{ck}",
                            item_profile_override={
                                "item_key": f"seed_{ck}", "display_aliases": [nm_out, ck],
                                "category": "ingredient", "phys_effects": {}, "mood_effects": {},
                                "craft_role": "ingredient", "shelf_life_hours": 9999.0, "inedible": True,
                                "forbidden": False, "source": "gm_inferred", "gm_reasoning": "事件赠予种子（不可吃）",
                                "updated_at": float(now_ts),
                            },
                        )
                    elif def_id and bridge.get_registry().get(def_id) is not None:
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm, item_key=def_id, item_def_id=def_id,
                            props={"tags": ["事件礼物"]},
                            servings=cnt, origin_kind="quest", origin_actor_id=origin_actor_id, origin_name=origin_name,
                            location="bag", category="food" if kind_it != "drink" else "drink", inedible=False,
                        )
                    elif kind_it in ("food", "drink"):
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm, item_key=f"quest_food_{int(now_ts)}_{cnt}", item_def_id="",
                            phys_effects={"satiety": 0.14, "hydration": 0.1} if kind_it == "food" else {"hydration": 0.22},
                            servings=cnt, origin_kind="quest", origin_actor_id=origin_actor_id, origin_name=origin_name,
                            location="bag", category=kind_it, inedible=False,
                            namespace_id=f"food:quest_{int(now_ts)}",
                        )
                    else:
                        bp = int(it.get("base_price") or 18)
                        self._insert_item_conn(
                            conn, now_ts,
                            display_name=nm, item_key=f"quest_curio_{nm}", item_def_id="",
                            props={"tags": ["奇物", "纪念品", "摆件"], "base_price": bp, "curio": True},
                            servings=cnt, origin_kind="quest", origin_actor_id=origin_actor_id, origin_name=origin_name,
                            location="bag", category="keepsake", inedible=True,
                            namespace_id=f"curio:quest_{nm}", lore="小镇活动得来的纪念小礼物，带着一天的好心情。",
                        )
                    reward_bits.append(f"收获「{nm}」×{cnt}")

                if has_npc_rel:
                    conn.execute(
                        "INSERT OR IGNORE INTO world_npc_relations (npc_id, familiarity, warmth, chat_count, updated_at) VALUES (?,0,0,0,?)",
                        (npc_id, now_ts),
                    )
                    rrow = conn.execute("SELECT familiarity, warmth FROM world_npc_relations WHERE npc_id=?", (npc_id,)).fetchone()
                    if rrow is not None:
                        f0 = float(rrow["familiarity"] or 0.0) + float(rule.get("familiarity", 0.05) or 0.0)
                        w0 = float(rrow["warmth"] or 0.0) + float(rule.get("warmth", 0.04) or 0.0)
                        conn.execute(
                            "UPDATE world_npc_relations SET familiarity=?, warmth=?, updated_at=? WHERE npc_id=?",
                            (min(1.0, round(f0, 4)), min(1.0, round(w0, 4)), now_ts, npc_id),
                        )
                        nname_row = conn.execute("SELECT name FROM world_npcs WHERE npc_id=?", (npc_id,)).fetchone()
                        nname = str(nname_row["name"]) if nname_row else npc_id
                        reward_bits.append(f"{nname}和你更亲近了些")

                if water_plots:
                    from .world_farm_shop import CROP_MAP
                    for pr in conn.execute("SELECT * FROM world_plots").fetchall():
                        pv = self._plot_live_view(pr, now_ts)
                        if pv["stage"] in ("seed", "sprout", "grow") and pv["crop_key"] in CROP_MAP:
                            gs = float(CROP_MAP[pv["crop_key"]]["grow_hours"]) * 3600.0
                            wbs_old = float(pr["water_boost_sec"] or 0.0)
                            wbs_new = min(round(0.2 * gs, 4), round(wbs_old + 0.1 * gs, 4))
                            q_new = min(1.2, round(float(pr["quality"] or 1.0) + 0.05, 4))
                            r_at = float(pr["planted_at"] or now_ts) + gs - wbs_new
                            conn.execute(
                                "UPDATE world_plots SET water_boost_sec=?, quality=?, ready_at=?, watered_at=?, updated_at=? WHERE plot_index=?",
                                (wbs_new, q_new, r_at, now_ts, now_ts, int(pr["plot_index"])),
                            )
                    reward_bits.append("农场里的菜畦也顺便喝饱了水")

                note_out = "；".join(reward_bits) if reward_bits else "留下了一段暖暖的小镇见闻"
                conn.execute(
                    "UPDATE world_events SET status='completed', resolved_at=?, resolution_note=? WHERE event_id=?",
                    (now_ts, note_out, eid),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        narr_short = str(ev["narrative_md"] or "")[:60] if ev["narrative_md"] else ""
        return True, f"你参与了世界事件「{title}」！{narr_short}{'……' if len(str(ev['narrative_md'] or '')) > 60 else ''}——{note_out}。这件事到此圆满收尾，不能重复参加啦。"

    # ==================================================================
    # P2: NPCs & snapshot
    # ==================================================================

    def talk_npc(self, npc_id: str, message: str, gift_event_id: str = "", now: float | None = None) -> tuple[bool, str]:
        from .world_npc_dialog import talk_to_npc

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        return talk_to_npc(store=self.store, npc_id=npc_id, message=message, gift_event_id=gift_event_id, now=now_ts)

    def list_npcs(self, now: float | None = None) -> list[dict[str, Any]]:
        from .world_farm_shop import npc_location_at

        now_ts = float(now if now is not None else time.time())
        self._settle_if_due(now_ts)
        with self.store._lock:
            conn = self.store._connect()
            st = conn.execute("SELECT layer, location_id FROM world_state WHERE id=1").fetchone()
            cur_layer = str(st["layer"]) if st else "home"
            cur_loc = str(st["location_id"]) if st else ""
            npc_rows = {str(r["npc_id"]): r for r in conn.execute("SELECT * FROM world_npcs WHERE enabled=1").fetchall()}
            rel_rows = {str(r["npc_id"]): r for r in conn.execute("SELECT * FROM world_npc_relations").fetchall()}

        order = [t[0] for t in BUILTIN_NPC_SEEDS] + [nid for nid in npc_rows if nid not in {t[0] for t in BUILTIN_NPC_SEEDS}]
        out: list[dict[str, Any]] = []
        for nid in order:
            r = npc_rows.get(nid)
            if r is None:
                continue
            base_l = str(r["location_id"] or "vil:plaza")
            loc_now = npc_location_at(nid, base_l, now_ts, r["work_hours_json"])
            rel = rel_rows.get(nid)
            fam = float(rel["familiarity"] or 0.0) if rel else 0.0
            stage_label = "初识" if fam < 0.2 else ("熟络" if fam < 0.5 else "投缘")
            out.append({
                "npc_id": nid,
                "name": str(r["name"]),
                "role_title": str(r["role_title"]),
                "location_id": str(loc_now),
                "shop_id": str(r["shop_id"] or ""),
                "here_now": bool(cur_layer == "village" and cur_loc == loc_now),
                "rel_stage_label": stage_label,
                "last_talk_summary": str(rel["last_talk_summary"] or "") if rel else "",
            })
        return out

    def get_location_view(self, location_id: str = "", now: float | None = None) -> str:
        """Read-only scenic view of a village/home location (defaults to current place)."""
        now_ts = float(now if now is not None else time.time())
        lid_in = str(location_id or "").strip()
        st = self._state_dict()
        cur_lid = str(st.get("location_id") or "home:room") if str(st.get("layer") or "home") != "home" else "home"
        target = resolve_village_location(lid_in) if lid_in else cur_lid
        if not target or target == cur_lid:
            return self.describe_current_place(now=now_ts)
        if target == "home":
            w_label, l_label, temp_c = self._weather_brief_tuple(now_ts)
            return f"海畔阁楼（home:room）——家里温暖熟悉的客厅与阁楼窗台。窗外{w_label}（约 {int(round(temp_c))} 摄氏度，{l_label}），随时可以 go_to home 回去。"
        info = VILLAGE_LOCATIONS.get(target, {})
        brief = self.ensure_daily_brief(now=now_ts)
        flavor = brief.get("summary", {}).get("location_flavors", {}).get(target, "")
        evs = [e for e in self.get_active_events(now_ts) if e["location_id"] in (target, "")]
        w_label, l_label, temp_c = self._weather_brief_tuple(now_ts)
        with self.store._lock:
            npc_here = self._npcs_at_location_conn(self.store._connect(), target, now_ts)
            shops_here_rows = self.store._connect().execute("SELECT shop_id, name FROM world_shops WHERE location_id=?", (target,)).fetchall()
        npc_txt = "、".join(f"{nm}（{nid}）" for nid, nm, _ in npc_here) or "暂无镇民驻足"
        shop_txt = "、".join(f"{s['name']}（{s['shop_id']}）" for s in shops_here_rows) or "无"
        ev_txt = "、".join(f"{e['title']}（{e['event_id']}）" for e in evs) or "暂无"
        adj_txt = "、".join(f"{VILLAGE_LOCATIONS[a]['name']}（{a}）" for a in (info.get("adj") or {}) if a in VILLAGE_LOCATIONS)
        return (
            f"{info.get('name', target)}（{target}）：{info.get('desc', '')}\n"
            f"天气：{w_label}（约 {int(round(temp_c))} 摄氏度，{l_label}）\n"
            f"当日风物：{flavor}\n在场居民：{npc_txt}\n店铺：{shop_txt}\n"
            f"活跃事件：{ev_txt}\n相邻可去：{adj_txt}\n可用工具：go_to 前往、world_explore 互动、world_market 买卖。"
        )

    # ==================================================================
    # P3: Dimensional portal & real geographic travel (delegated to world_trip / geo_travel)
    # ==================================================================

    @property
    def geo_provider(self) -> Any:
        if self._geo_provider is None:
            from .geo_travel import OSMMapProvider

            self._geo_provider = OSMMapProvider(store=self.store)
        return self._geo_provider

    @geo_provider.setter
    def geo_provider(self, value: Any) -> None:
        self._geo_provider = value

    @property
    def trip_service(self) -> Any:
        if self._trip_service is None:
            from .world_trip import PortalTravelService

            self._trip_service = PortalTravelService(self)
        return self._trip_service

    @trip_service.setter
    def trip_service(self, value: Any) -> None:
        self._trip_service = value

    async def portal_travel(self, destination: str = "", now: float | None = None) -> tuple[bool, str]:
        return await self.trip_service.portal_travel(destination=destination, now=now)

    async def refresh_trip_weather(self, trip_id: str = "", now: float | None = None) -> dict:
        return await self.trip_service.refresh_trip_weather(trip_id=trip_id, now=now)

    async def go_poi(self, poi_name: str, now: float | None = None) -> tuple[bool, str]:
        return await self.trip_service.go_poi(poi_name=poi_name, now=now)

    def sightsee(self, now: float | None = None) -> tuple[bool, str]:
        return self.trip_service.sightsee(now=now)

    def try_local_food(self, food_choice: str = "", now: float | None = None) -> tuple[bool, str]:
        return self.trip_service.try_local_food(food_choice=food_choice, now=now)

    def buy_souvenir(self, now: float | None = None) -> tuple[bool, str]:
        return self.trip_service.buy_souvenir(now=now)

    def write_travel_note(self, text: str, now: float | None = None) -> tuple[bool, str]:
        return self.trip_service.write_travel_note(text=text, now=now)

    def search_places(self, query: str, limit: int = 5, now: float | None = None) -> list[dict]:
        return self.trip_service.search_places(query=query, limit=limit, now=now)

    def get_active_trip(self) -> dict | None:
        return self.trip_service.get_active_trip()

    def get_travel_snapshot(self, limit: int = 20) -> dict:
        return self.trip_service.get_travel_snapshot(limit=limit)

    def get_world_snapshot(self, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        active_events = self.get_active_events(now_ts)
        recent_events: list[dict[str, Any]] = []
        with self.store._lock:
            rrows = self.store._connect().execute(
                """SELECT event_id, title, kind, location_id, narrative_md, status, resolution_note,
                          started_at, expires_at, resolved_at
                   FROM world_events
                   ORDER BY COALESCE(NULLIF(resolved_at, 0), started_at) DESC, rowid DESC
                   LIMIT 20"""
            ).fetchall()
        for r in rrows:
            recent_events.append({
                "event_id": str(r["event_id"] or ""),
                "title": str(r["title"] or ""),
                "kind": str(r["kind"] or ""),
                "location_id": str(r["location_id"] or ""),
                "narrative_md": str(r["narrative_md"] or ""),
                "status": str(r["status"] or ""),
                "resolution_note": str(r["resolution_note"] or ""),
                "started_at": float(r["started_at"] or 0.0),
                "expires_at": float(r["expires_at"] or 0.0),
                "resolved_at": float(r["resolved_at"] or 0.0),
            })
        snap = {
            "state": self.get_state(),
            "wallet": self.get_wallet(now=now_ts),
            "recent_ledger": self.list_ledger(50),
            "plots": self.list_plots(now_ts),
            "crops": self.list_crops(),
            "npcs": self.list_npcs(now_ts),
            "locations": self.list_locations(now_ts),
            "shops": self.list_shops_all(),
            "daily_brief": self.ensure_daily_brief(now_ts),
            "active_events": active_events,
            "recent_events": recent_events,
            "sell_preview": self.sell_list_preview(30, now_ts),
            "currency": CURRENCY_NAME,
            "village_name": VILLAGE_NAME,
        }
        snap.update(self.get_travel_snapshot(20))
        return snap

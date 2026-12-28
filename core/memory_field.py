from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState
from .continuity_monitor import BlackoutWindow
from .crafting import CraftRecipe, default_recipes, infer_ingredient_tags
from .game_corner import GameSession
from .home_space import HOME_CORNERS, PLACEABLE_SURFACES, HomeSpaceEngine
from .item_catalog import (
    BUILTIN_ITEM_CATALOG,
    ItemProfile,
    SubstanceMetabolismEngine,
    heuristic_fallback_profile,
    match_catalog_profile,
)
from .models import (
    AppraisalResult,
    CommittedSnapshot,
    DynamicsParams,
    HomeState,
    ItemState,
    PhysiologyState,
    SpaceEvent,
    StatusEffectInstance,
    SupplyRule,
    TurnEvidence,
    make_id,
)
from .relationship_engine import RelationshipBond, RelationshipEngine
from .wardrobe import OutfitPreset, WardrobeEngine, WardrobeState
from .weather_engine import WeatherSnapshot, simulate_seasonal_weather

SCHEMA_VERSION = 11


class MemoryFieldStore:
    """Single Source of Truth (SSOT) SQLite WAL store for inner_habitat."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._connect()
        self.ensure_schema()
        try:
            self.component_bridge().backfill_component_storage()
        except Exception:
            pass

    def _connect(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=15.0,
                    check_same_thread=False,
                    isolation_level=None,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.execute("PRAGMA busy_timeout=10000;")
                self._conn = conn
            return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                except sqlite3.Error:
                    pass
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def ensure_schema(self) -> None:
        from .world_engine import WORLD_SCHEMA_SQL, seed_world_defaults_conn

        with self._lock:
            conn = self._connect()
            # Note: sqlite3.Connection.executescript() issues an implicit COMMIT
            # and clears any manual BEGIN transaction; execute DDL first, then seed rows transactionally.
            conn.executescript(
                """
                    CREATE TABLE IF NOT EXISTS space_events (
                        event_id TEXT PRIMARY KEY,
                        ts REAL NOT NULL,
                        kind TEXT NOT NULL,
                        actor_id TEXT NOT NULL,
                        actor_name TEXT NOT NULL,
                        source_umo TEXT NOT NULL,
                        trust_tier TEXT NOT NULL,
                        item_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        idempotency_key TEXT UNIQUE NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_space_events_ts ON space_events(ts DESC);

                    CREATE TABLE IF NOT EXISTS event_consumption (
                        event_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        seen_count INTEGER NOT NULL DEFAULT 0,
                        first_seen_at REAL,
                        last_seen_at REAL,
                        consumed_at REAL,
                        consumed_action TEXT,
                        note TEXT,
                        FOREIGN KEY(event_id) REFERENCES space_events(event_id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_event_consumption_status ON event_consumption(status);

                    CREATE TABLE IF NOT EXISTS items_state (
                        item_id TEXT PRIMARY KEY,
                        event_id TEXT NOT NULL,
                        item_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        sender_id TEXT NOT NULL,
                        sender_name TEXT NOT NULL,
                        source_scope TEXT NOT NULL,
                        received_at REAL NOT NULL,
                        physical_props_json TEXT NOT NULL,
                        affordances_json TEXT NOT NULL,
                        location TEXT NOT NULL,
                        status TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        FOREIGN KEY(event_id) REFERENCES space_events(event_id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_items_state_status ON items_state(status);

                    CREATE TABLE IF NOT EXISTS state_physiology (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        stomach_load REAL NOT NULL,
                        hydration REAL NOT NULL,
                        warmth_stimulus TEXT NOT NULL,
                        taste_trace TEXT NOT NULL,
                        touch_trace TEXT NOT NULL,
                        touch_expires_at REAL NOT NULL,
                        last_feed_at REAL NOT NULL,
                        last_rest_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS affect_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        state_version INTEGER NOT NULL,
                        last_committed_turn_seq INTEGER NOT NULL,
                        fast_tensions_json TEXT NOT NULL,
                        slow_mood_json TEXT NOT NULL,
                        open_loops_json TEXT NOT NULL,
                        emotional_debt_json TEXT NOT NULL,
                        allostatic_drive TEXT NOT NULL,
                        stance_hint TEXT NOT NULL,
                        other_intent_tom TEXT NOT NULL,
                        committed_snapshot_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS affect_episodes (
                        episode_id TEXT PRIMARY KEY,
                        ts REAL NOT NULL,
                        umo TEXT NOT NULL,
                        actor_id TEXT NOT NULL,
                        evidence_mode TEXT NOT NULL,
                        cot_sha1 TEXT,
                        cot_chars INTEGER NOT NULL DEFAULT 0,
                        salient_concerns_json TEXT NOT NULL,
                        arousal_tier TEXT NOT NULL,
                        ape_level TEXT NOT NULL,
                        mention_policy TEXT NOT NULL,
                        anchors_json TEXT NOT NULL,
                        salience REAL NOT NULL,
                        last_accessed_at REAL NOT NULL,
                        archived INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_affect_episodes_ts ON affect_episodes(ts DESC);

                    CREATE TABLE IF NOT EXISTS affect_audit (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        run_id TEXT NOT NULL,
                        umo TEXT NOT NULL,
                        turn_seq INTEGER NOT NULL,
                        base_state_version INTEGER NOT NULL,
                        accepted INTEGER NOT NULL,
                        reject_reason TEXT,
                        evidence_mode TEXT NOT NULL,
                        payload_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS thought_pool (
                        thought_id TEXT PRIMARY KEY,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        source TEXT NOT NULL,
                        content TEXT NOT NULL,
                        urge_reason TEXT NOT NULL,
                        status TEXT NOT NULL,
                        ttl_at REAL,
                        target_actor_id TEXT NOT NULL DEFAULT '',
                        target_umo TEXT NOT NULL DEFAULT '',
                        source_event_id TEXT NOT NULL DEFAULT '',
                        metadata_json TEXT NOT NULL DEFAULT '{}'
                    );

                    CREATE TABLE IF NOT EXISTS relation_evidence (
                        actor_id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        stage TEXT NOT NULL,
                        affection_evidence INTEGER NOT NULL DEFAULT 0,
                        interact_count INTEGER NOT NULL DEFAULT 0,
                        feed_count INTEGER NOT NULL DEFAULT 0,
                        judged_count INTEGER NOT NULL DEFAULT 0,
                        aliases_json TEXT NOT NULL,
                        category TEXT NOT NULL,
                        attribution TEXT NOT NULL,
                        last_seen_at REAL NOT NULL,
                        note TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS runtime_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS session_peer_context (
                        umo TEXT NOT NULL,
                        actor_id TEXT NOT NULL,
                        other_intent_tom TEXT NOT NULL,
                        stance_hint TEXT NOT NULL,
                        last_expectation TEXT NOT NULL,
                        open_loops_json TEXT NOT NULL DEFAULT '[]',
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (umo, actor_id)
                    );

                    CREATE TABLE IF NOT EXISTS supply_schedules (
                        rule_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        trigger_type TEXT NOT NULL,
                        trigger_value TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        item_key TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        servings INTEGER NOT NULL DEFAULT 1,
                        storable INTEGER NOT NULL DEFAULT 0,
                        location TEXT NOT NULL DEFAULT 'desk',
                        max_stock INTEGER NOT NULL DEFAULT 4,
                        sender_name TEXT NOT NULL DEFAULT '空间小补给',
                        note TEXT NOT NULL DEFAULT '',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_fired_date TEXT NOT NULL DEFAULT '',
                        last_fired_at REAL NOT NULL DEFAULT 0.0,
                        created_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS game_sessions (
                        session_key TEXT PRIMARY KEY,
                        umo TEXT NOT NULL,
                        game_type TEXT NOT NULL,
                        opponent_id TEXT NOT NULL,
                        opponent_name TEXT NOT NULL,
                        status TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        last_image_path TEXT NOT NULL DEFAULT '',
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS blackout_windows (
                        window_id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        sub_reason TEXT NOT NULL,
                        scope TEXT NOT NULL,
                        started_at REAL NOT NULL,
                        ended_at REAL,
                        duration_sec REAL NOT NULL DEFAULT 0.0,
                        surface_until REAL NOT NULL DEFAULT 0.0,
                        turns_surfaced INTEGER NOT NULL DEFAULT 0,
                        acknowledged INTEGER NOT NULL DEFAULT 0,
                        note TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS gm_observations (
                        obs_id TEXT PRIMARY KEY,
                        ts REAL NOT NULL,
                        trigger_kind TEXT NOT NULL,
                        health_level TEXT NOT NULL,
                        llm_analyzed INTEGER NOT NULL DEFAULT 0,
                        metrics_json TEXT NOT NULL,
                        summary_md TEXT NOT NULL DEFAULT '',
                        highlights_json TEXT NOT NULL DEFAULT '[]',
                        new_issue_ids_json TEXT NOT NULL DEFAULT '[]'
                    );

                    CREATE TABLE IF NOT EXISTS gm_issues (
                        issue_id TEXT PRIMARY KEY,
                        fingerprint TEXT UNIQUE NOT NULL,
                        severity TEXT NOT NULL,
                        category TEXT NOT NULL,
                        title TEXT NOT NULL,
                        diagnosis TEXT NOT NULL,
                        evidence_json TEXT NOT NULL DEFAULT '{}',
                        suggested_action_json TEXT NOT NULL DEFAULT '{}',
                        status TEXT NOT NULL DEFAULT 'open',
                        source TEXT NOT NULL DEFAULT 'auto_patrol',
                        occurrences INTEGER NOT NULL DEFAULT 1,
                        created_at REAL NOT NULL,
                        last_seen_at REAL NOT NULL,
                        resolved_at REAL NOT NULL DEFAULT 0.0
                    );

                    CREATE TABLE IF NOT EXISTS gm_dialog_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL DEFAULT 'default',
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tool_traces_json TEXT NOT NULL DEFAULT '[]',
                        provider_id TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS item_catalog (
                        item_key TEXT PRIMARY KEY,
                        display_aliases_json TEXT NOT NULL DEFAULT '[]',
                        category TEXT NOT NULL DEFAULT 'food',
                        culinary_values_json TEXT NOT NULL DEFAULT '{}',
                        phys_effects_json TEXT NOT NULL DEFAULT '{}',
                        mood_effects_json TEXT NOT NULL DEFAULT '{}',
                        craft_role TEXT NOT NULL DEFAULT 'finished',
                        shelf_life_hours REAL NOT NULL DEFAULT 48.0,
                        inedible INTEGER NOT NULL DEFAULT 0,
                        forbidden INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'builtin',
                        gm_reasoning TEXT NOT NULL DEFAULT '',
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS item_codex (
                        namespace_id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        total_received INTEGER NOT NULL DEFAULT 0,
                        total_consumed INTEGER NOT NULL DEFAULT 0,
                        top_sender_id TEXT NOT NULL DEFAULT '',
                        top_sender_name TEXT NOT NULL DEFAULT '',
                        preference_tag TEXT NOT NULL DEFAULT 'normal',
                        last_seen_at REAL NOT NULL DEFAULT 0.0
                    );
                    """
            )
            conn.executescript(WORLD_SCHEMA_SQL)
            # Safe schema migrations on existing DBs before transaction
            peer_cols = {
                r[1]
                for r in conn.execute("PRAGMA table_info(session_peer_context)").fetchall()
            }
            if "open_loops_json" not in peer_cols:
                conn.execute(
                    "ALTER TABLE session_peer_context ADD COLUMN open_loops_json TEXT NOT NULL DEFAULT '[]'"
                )
            rel_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(relation_evidence)").fetchall()
            }
            rel_migrations = [
                ("peak_stage", "TEXT NOT NULL DEFAULT '初见'"),
                ("axes_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("bond_arc", "TEXT NOT NULL DEFAULT 'steady'"),
                ("arc_reason", "TEXT NOT NULL DEFAULT ''"),
                ("arc_updated_at", "REAL NOT NULL DEFAULT 0.0"),
                ("repair_progress", "INTEGER NOT NULL DEFAULT 0"),
                ("pinned_min_stage", "TEXT NOT NULL DEFAULT ''"),
                ("relationship_label", "TEXT NOT NULL DEFAULT ''"),
                ("last_decay_at", "REAL NOT NULL DEFAULT 0.0"),
                ("stage_since", "REAL NOT NULL DEFAULT 0.0"),
                ("active_seconds_in_stage", "REAL NOT NULL DEFAULT 0.0"),
                ("last_active_day_key", "TEXT NOT NULL DEFAULT ''"),
            ]
            for col_name, col_ddl in rel_migrations:
                if col_name not in rel_cols:
                    conn.execute(f"ALTER TABLE relation_evidence ADD COLUMN {col_name} {col_ddl}")
            phys_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(state_physiology)").fetchall()
            }
            if "substance_load_json" not in phys_cols:
                conn.execute(
                    "ALTER TABLE state_physiology ADD COLUMN substance_load_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "active_buffs_json" not in phys_cols:
                conn.execute(
                    "ALTER TABLE state_physiology ADD COLUMN active_buffs_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "gut_depot_json" not in phys_cols:
                conn.execute(
                    "ALTER TABLE state_physiology ADD COLUMN gut_depot_json TEXT NOT NULL DEFAULT '{}'"
                )
            if "active_effects_json" not in phys_cols:
                conn.execute(
                    "ALTER TABLE state_physiology ADD COLUMN active_effects_json TEXT NOT NULL DEFAULT '[]'"
                )
            items_cols = {r[1] for r in conn.execute("PRAGMA table_info(items_state)").fetchall()}
            for col_name, col_ddl in (
                ("stack_json", "TEXT NOT NULL DEFAULT ''"),
                ("stack_hash", "TEXT NOT NULL DEFAULT ''"),
                ("placed_slot", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in items_cols:
                    conn.execute(f"ALTER TABLE items_state ADD COLUMN {col_name} {col_ddl}")
            from .item_bridge import PROVENANCE_DDL
            conn.executescript(PROVENANCE_DDL)
            th_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(thought_pool)").fetchall()
            }
            for col_name, col_ddl in (
                ("target_actor_id", "TEXT NOT NULL DEFAULT ''"),
                ("target_umo", "TEXT NOT NULL DEFAULT ''"),
                ("source_event_id", "TEXT NOT NULL DEFAULT ''"),
                ("metadata_json", "TEXT NOT NULL DEFAULT '{}'"),
            ):
                if col_name not in th_cols:
                    conn.execute(f"ALTER TABLE thought_pool ADD COLUMN {col_name} {col_ddl}")
            conn.execute("BEGIN IMMEDIATE;")
            try:
                now = time.time()
                for bp in BUILTIN_ITEM_CATALOG:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO item_catalog
                        (item_key, display_aliases_json, category, culinary_values_json,
                         phys_effects_json, mood_effects_json, craft_role, shelf_life_hours,
                         inedible, forbidden, source, gm_reasoning, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            bp.item_key,
                            json.dumps(bp.display_aliases, ensure_ascii=False),
                            bp.category,
                            json.dumps(bp.culinary_values, ensure_ascii=False),
                            json.dumps(bp.phys_effects, ensure_ascii=False),
                            json.dumps(bp.mood_effects, ensure_ascii=False),
                            bp.craft_role,
                            bp.shelf_life_hours,
                            1 if bp.inedible else 0,
                            1 if bp.forbidden else 0,
                            bp.source,
                            bp.gm_reasoning,
                            now,
                        ),
                    )
                # Backfill multi-dimensional axes & recalculated stages for legacy rows cleanly
                for rrow in conn.execute("SELECT * FROM relation_evidence WHERE axes_json = '{}'").fetchall():
                    axes = RelationshipEngine.backfill_axes_from_counts(
                        interact_count=int(rrow["interact_count"] or 0),
                        feed_count=int(rrow["feed_count"] or 0),
                        judged_count=int(rrow["judged_count"] or 0),
                        affection_evidence=int(rrow["affection_evidence"] or 0),
                        stage=str(rrow["stage"] or "初见"),
                    )
                    tmp_bond = RelationshipBond(
                        actor_id=str(rrow["actor_id"]),
                        display_name=str(rrow["display_name"] or ""),
                        stage=str(rrow["stage"] or "初见"),
                        peak_stage=str(rrow["peak_stage"] or rrow["stage"] or "初见"),
                        interact_count=int(rrow["interact_count"] or 1),
                        feed_count=int(rrow["feed_count"] or 0),
                        judged_count=int(rrow["judged_count"] or 0),
                        affection_evidence=int(rrow["affection_evidence"] or 0),
                        familiarity=axes["familiarity"],
                        warmth=axes["warmth"],
                        trust=axes["trust"],
                        playfulness=axes["playfulness"],
                        pinned_min_stage=str(rrow["pinned_min_stage"] or ""),
                    )
                    new_st, new_pk = RelationshipEngine.compute_stage(tmp_bond)
                    conn.execute(
                        "UPDATE relation_evidence SET stage=?, peak_stage=?, axes_json=?, last_decay_at=? WHERE actor_id=?",
                        (new_st, new_pk, json.dumps(axes), now, tmp_bond.actor_id),
                    )
                # Settle legacy instant-touch ('act') rows so they don't clog 信箱/ as unseen items
                conn.execute(
                    """
                    UPDATE event_consumption
                    SET status = 'consumed',
                        consumed_action = COALESCE(consumed_action, 'sensed'),
                        consumed_at = COALESCE(consumed_at, ?)
                    WHERE status IN ('unseen', 'seen_in_prompt')
                      AND event_id IN (SELECT event_id FROM space_events WHERE kind = 'act')
                    """,
                    (now,),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO state_physiology
                    (id, stomach_load, hydration, warmth_stimulus, taste_trace, touch_trace,
                     touch_expires_at, last_feed_at, last_rest_at, updated_at)
                    VALUES (1, 0.25, 0.65, '', '', '', 0.0, 0.0, ?, ?)
                    """,
                    (now, now),
                )
                empty_snap = CommittedSnapshot(updated_at=now)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO affect_state
                    (id, state_version, last_committed_turn_seq, fast_tensions_json, slow_mood_json,
                     open_loops_json, emotional_debt_json, allostatic_drive, stance_hint,
                     other_intent_tom, committed_snapshot_json, updated_at)
                    VALUES (1, 0, 0, '{}', '{}', '[]', '[]', '', '', '', ?, ?)
                    """,
                    (empty_snap.to_json(), now),
                )
                seed_world_defaults_conn(conn, now, 120)
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
                if conn.in_transaction:
                    conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            self._run_v22_storage_migration_once()
            self._run_v22_2_emotion_cleanup_once()
            self._run_v23_0_pk_cleanup_once()

    def _run_v22_storage_migration_once(self) -> None:
        """Idempotent v0.22.0 migration: backfill item_codex & isolate legacy desk curios into dimension_vault."""
        if self.get_runtime_meta("v22_storage_migrated_v2", "") == "1":
            return
        from .item_catalog import resolve_incoming_item

        now_ts = time.time()
        cat = self.list_item_catalog()
        with self._lock:
            conn = self._connect()
            # Ensure builtin star_sand category upgrade takes effect on existing DB rows
            conn.execute(
                "UPDATE item_catalog SET category = 'ingredient' WHERE item_key = 'star_sand' AND source = 'builtin'"
            )
            rows = conn.execute("SELECT * FROM items_state ORDER BY received_at ASC").fetchall()
            codex_agg: dict[str, dict[str, Any]] = {}
            updates: list[tuple[str, str, str, str]] = []
            for r in rows:
                props = json.loads(r["physical_props_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
                dname = str(r["display_name"] or "")
                loc = str(r["location"] or "desk")
                st = str(r["status"] or "seen")
                ns_id = str(props.get("namespace_id") or "").strip()
                tags = list(props.get("tags") or [])
                if (not ns_id) or ns_id == "curio:star_sand":
                    spec = resolve_incoming_item(
                        dname,
                        catalog=cat,
                        act_kind="mail" if str(r["item_key"]) == "letter" else "feed",
                        preferred_container=loc if loc in {"ingredient_box", "pantry", "mailbox", "windowsill", "shelf", "bed_nook"} else "",
                        physical_props=props,
                    )
                    ns_id = spec.namespace_id
                    tags = spec.tags
                    props["namespace_id"] = ns_id
                    props["tags"] = tags
                    if spec.is_curio:
                        props["curio"] = True
                        props["category"] = "keepsake"
                        new_loc = "dimension_vault" if st in {"unseen", "seen", "stale"} else loc
                        new_aff = spec.affordances
                    else:
                        props.pop("curio", None)
                        new_loc = loc
                        new_aff = spec.affordances if ns_id.startswith("ingredient:") else json.loads(r["affordances_json"] or "[]")
                    updates.append((json.dumps(props, ensure_ascii=False), json.dumps(new_aff, ensure_ascii=False), new_loc, str(r["item_id"])))
                qty = max(1, int(props.get("servings_total", 1) or 1))
                rec = codex_agg.setdefault(
                    ns_id,
                    {
                        "display_name": dname,
                        "tags": tags,
                        "total_received": 0,
                        "total_consumed": 0,
                        "top_sender_id": str(r["sender_id"] or ""),
                        "top_sender_name": str(r["sender_name"] or ""),
                        "preference_tag": "curio" if ns_id.startswith("curio:") else "normal",
                        "last_seen_at": float(r["received_at"] or now_ts),
                    },
                )
                rec["total_received"] += qty
                if st == "consumed":
                    rec["total_consumed"] += qty
                rec["last_seen_at"] = max(float(rec["last_seen_at"]), float(r["updated_at"] or r["received_at"] or now_ts))
                if str(r["sender_name"] or "") and not self._is_blocked_relation_name(str(r["sender_name"] or ""), str(r["sender_id"] or "")):
                    rec["top_sender_id"] = str(r["sender_id"] or "")
                    rec["top_sender_name"] = str(r["sender_name"] or "")

            conn.execute("BEGIN IMMEDIATE;")
            try:
                for p_j, a_j, n_loc, iid in updates:
                    conn.execute(
                        "UPDATE items_state SET physical_props_json=?, affordances_json=?, location=? WHERE item_id=?",
                        (p_j, a_j, n_loc, iid),
                    )
                for ns, c in codex_agg.items():
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO item_codex
                        (namespace_id, display_name, tags_json, total_received, total_consumed,
                         top_sender_id, top_sender_name, preference_tag, last_seen_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ns,
                            c["display_name"][:32],
                            json.dumps(c["tags"][:12], ensure_ascii=False),
                            int(c["total_received"]),
                            int(c["total_consumed"]),
                            c["top_sender_id"],
                            c["top_sender_name"],
                            c["preference_tag"],
                            float(c["last_seen_at"]),
                        ),
                    )
                conn.execute("DELETE FROM item_codex WHERE namespace_id = 'curio:star_sand'")
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('v22_storage_migrated_v2', '1')"
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def _run_v22_2_emotion_cleanup_once(self) -> None:
        """Idempotent v0.22.2 cleanup: expire overdue thoughts, dedup stuck open_loops & settle stock supply events."""
        if self.get_runtime_meta("v22_2_emotion_cleaned_v2", "") == "1":
            return
        from .affect_engine import _update_open_loops

        now_ts = time.time()
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                # 1. Expire overdue active thoughts right away
                conn.execute(
                    "UPDATE thought_pool SET status='expired', updated_at=? WHERE status='active' AND ttl_at IS NOT NULL AND ttl_at <= ?",
                    (now_ts, now_ts),
                )
                # 2. Annotate director cookie thought & bind target_actor_id/source_event_id where identifiable
                rows = conn.execute(
                    "SELECT * FROM thought_pool WHERE status='active'"
                ).fetchall()
                for tr in rows:
                    cnt = str(tr["content"] or "")
                    tid = str(tr["thought_id"])
                    if "海盐星星曲奇" in cnt and not str(tr["source_event_id"] or ""):
                        craft_r = conn.execute(
                            "SELECT event_id FROM items_state WHERE display_name LIKE '%海盐星星曲奇%' ORDER BY received_at DESC LIMIT 1"
                        ).fetchone()
                        fav_r = conn.execute(
                            "SELECT actor_id FROM relation_evidence WHERE stage='偏爱' ORDER BY interact_count DESC LIMIT 1"
                        ).fetchone()
                        seid = str(craft_r["event_id"]) if craft_r is not None else ""
                        taid = str(fav_r["actor_id"]) if fav_r is not None else ""
                        conn.execute(
                            "UPDATE thought_pool SET target_actor_id=COALESCE(NULLIF(target_actor_id,''), ?), source_event_id=COALESCE(NULLIF(source_event_id,''), ?) WHERE thought_id=?",
                            (taid, seid, tid),
                        )

                # 3. Clean duplicate/stale affect_state.open_loops & committed_snapshot_json
                arow = conn.execute("SELECT open_loops_json, committed_snapshot_json FROM affect_state WHERE id=1").fetchone()
                if arow is not None:
                    raw_loops = json.loads(arow["open_loops_json"] or "[]")
                    cleaned = _update_open_loops(raw_loops, {"op": "none", "summary": ""}, now_ts)
                    snap_d = json.loads(arow["committed_snapshot_json"] or "{}")
                    if isinstance(snap_d, dict):
                        snap_d["open_loops"] = cleaned
                    conn.execute(
                        "UPDATE affect_state SET open_loops_json=?, committed_snapshot_json=? WHERE id=1",
                        (json.dumps(cleaned, ensure_ascii=False), json.dumps(snap_d, ensure_ascii=False)),
                    )

                # 4. Settle routine ingredient_box / space:supply non-desk stock so they don't clog 待看消息
                conn.execute(
                    """
                    UPDATE event_consumption
                    SET status='consumed',
                        consumed_at=COALESCE(consumed_at, ?),
                        consumed_action=COALESCE(consumed_action, 'stocked')
                    WHERE status IN ('unseen', 'seen_in_prompt')
                      AND event_id IN (
                        SELECT i.event_id FROM items_state i
                        JOIN space_events e ON e.event_id = i.event_id
                        WHERE i.location = 'ingredient_box'
                           OR (e.source_umo = 'space:supply' AND i.location IN ('pantry', 'ingredient_box', 'dimension_vault'))
                      )
                    """,
                    (now_ts,),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('v22_2_emotion_cleaned_v2', '1')"
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def _run_v23_0_pk_cleanup_once(self) -> None:
        """Idempotent v0.23.0 migration: re-evaluate legacy substance loads with 4-class PK + MEC and seed StatusEffects."""
        if self.get_runtime_meta("v23_0_pk_migrated", "") == "1":
            return
        from datetime import datetime as _dt

        now_ts = time.time()
        with self._lock:
            conn = self._connect()
            prow = conn.execute("SELECT * FROM state_physiology WHERE id = 1").fetchone()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if prow is not None:
                    p_keys = set(prow.keys())
                    updated_at = float(prow["updated_at"] or now_ts)
                    dt_h = max(0.0, (now_ts - updated_at) / 3600.0)
                    loads_raw = json.loads(prow["substance_load_json"] or "{}") if "substance_load_json" in p_keys else {}
                    depot_raw = json.loads(prow["gut_depot_json"] or "{}") if "gut_depot_json" in p_keys else {}
                    effs_raw = json.loads(prow["active_effects_json"] or "[]") if "active_effects_json" in p_keys else []
                    dt_obj = _dt.fromtimestamp(now_ts)
                    hr_f = dt_obj.hour + dt_obj.minute / 60.0
                    new_loads, new_depot, new_effs = SubstanceMetabolismEngine.step_pk_and_effects(
                        loads_raw, depot_raw, effs_raw, dt_hours=dt_h, now=now_ts,
                        stomach_load=float(prow["stomach_load"] or 0.25), hour_f=hr_f,
                    )
                    if new_loads and not new_effs:
                        # Seed StatusEffectInstance cards for any genuinely remaining (> MEC) loads
                        _, _, new_effs, _ = SubstanceMetabolismEngine.ingest_with_effects(
                            {}, {}, [], new_loads,
                            item_name="近期饮食", category="drink", portions=1,
                            stomach_load=float(prow["stomach_load"] or 0.25), now=now_ts,
                        )
                        # Restore exact decayed plasma rather than splitting 78/22
                        new_depot = depot_raw
                        new_loads, new_depot, new_effs = SubstanceMetabolismEngine.step_pk_and_effects(
                            loads_raw, depot_raw, new_effs, dt_hours=dt_h, now=now_ts,
                            stomach_load=float(prow["stomach_load"] or 0.25), hour_f=hr_f,
                        )
                    conn.execute(
                        """
                        UPDATE state_physiology
                        SET substance_load_json=?, gut_depot_json=?, active_effects_json=?, updated_at=?
                        WHERE id = 1
                        """,
                        (
                            json.dumps(new_loads, ensure_ascii=False),
                            json.dumps(new_depot, ensure_ascii=False),
                            json.dumps([ef.to_dict(now=now_ts) for ef in new_effs], ensure_ascii=False),
                            now_ts,
                        ),
                    )
                conn.execute("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('v23_0_pk_migrated', '1')")
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # Space Event & Item SSOT
    # ------------------------------------------------------------------

    def component_bridge(self):
        b = getattr(self, "_component_bridge", None)
        if b is None:
            from .item_bridge import ComponentItemBridge
            b = ComponentItemBridge(self)
            self._component_bridge = b
        return b

    def record_space_event(
        self,
        event: SpaceEvent,
        *,
        create_item: dict[str, Any] | None = None,
        physiology_delta: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Atomically persist a spatial event, consumption tracker, optional item, and relation counter."""
        idem = event.idempotency_key or event.event_id
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = conn.execute(
                    "SELECT event_id FROM space_events WHERE idempotency_key = ?",
                    (idem,),
                ).fetchone()
                if existing is not None:
                    conn.execute("COMMIT;")
                    return False, str(existing["event_id"])

                conn.execute(
                    """
                    INSERT INTO space_events
                    (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier,
                     item_key, display_name, payload_json, idempotency_key)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.ts,
                        event.kind,
                        event.actor_id,
                        event.actor_name,
                        event.source_umo,
                        event.trust_tier,
                        event.item_key,
                        event.display_name,
                        json.dumps(event.payload, ensure_ascii=False),
                        idem,
                    ),
                )
                if event.kind == "act":
                    conn.execute(
                        """
                        INSERT INTO event_consumption (event_id, status, seen_count, consumed_at, consumed_action, note)
                        VALUES (?, 'consumed', 0, ?, 'sensed', '')
                        """,
                        (event.event_id, event.ts),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO event_consumption (event_id, status, seen_count)
                        VALUES (?, 'unseen', 0)
                        """,
                        (event.event_id,),
                    )

                if create_item is not None:
                    item_id = str(create_item.get("item_id") or make_id("item"))
                    props = dict(create_item.get("physical_props") or {})
                    servings_total = max(1, int(props.get("servings_total", props.get("servings", 1)) or 1))
                    props.setdefault("servings_total", servings_total)
                    props.setdefault("servings_remaining", max(1, int(props.get("servings_remaining", servings_total) or servings_total)))
                    props.setdefault("storable", bool(props.get("storable", False)))
                    if "provenance" not in props:
                        dt_str = time.strftime("%Y-%m-%d", time.localtime(event.ts))
                        ctx_note = str(create_item.get("provenance_note") or "").strip()
                        props["provenance"] = f"来自 {event.actor_name or '朋友'} · {dt_str}" + (f"（{ctx_note}）" if ctx_note else "")
                    affordances = list(
                        create_item.get("affordances")
                        or ["inspect", "consume", "place", "store", "leave_on_desk"]
                    )
                    location = str(create_item.get("location") or ("pantry" if props.get("storable") and props["servings_total"] > 1 else "desk"))
                    if create_item.get("item_stack") and isinstance(create_item.get("item_stack"), dict):
                        props["component_patch"] = dict(create_item["item_stack"].get("patch") or props.get("component_patch") or {})
                    cnt_init = max(1, int(props.get("servings_remaining", props["servings_total"]) or 1))
                    _cst, props, st_json, st_hash = self.component_bridge().prepare_row_component_fields(
                        conn,
                        item_key=str(event.item_key or event.display_name or "item"),
                        display_name=str(event.display_name or event.item_key or "物品"),
                        props=props,
                        count=cnt_init,
                    )
                    conn.execute(
                        """
                        INSERT INTO items_state
                        (item_id, event_id, item_key, display_name, sender_id, sender_name,
                         source_scope, received_at, physical_props_json, affordances_json,
                         location, status, updated_at, stack_json, stack_hash, placed_slot)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unseen', ?, ?, ?, '')
                        """,
                        (
                            item_id,
                            event.event_id,
                            event.item_key,
                            event.display_name,
                            event.actor_id,
                            event.actor_name,
                            event.source_umo,
                            event.ts,
                            json.dumps(props, ensure_ascii=False),
                            json.dumps(affordances, ensure_ascii=False),
                            location,
                            event.ts,
                            st_json,
                            st_hash,
                        ),
                    )
                    _okind = (
                        "supply" if str(event.actor_id or "") in {"space_supply", "space_system"}
                        else ("mail" if event.kind == "mail" else ("craft" if event.kind == "craft" else "gift"))
                    )
                    self.component_bridge().add_provenance_batch_conn(
                        conn,
                        stack_uid=item_id,
                        origin_actor_id=str(event.actor_id or ""),
                        origin_name=str(event.actor_name or ""),
                        origin_kind=_okind,
                        source_umo=str(event.source_umo or ""),
                        received_at=float(event.ts),
                        qty=int(props.get("servings_total", 1) or 1),
                    )
                    # Keep original arrival provenance string (may include craft provenance_note context); batch table tracks sender/time cleanly

                if physiology_delta:
                    row = conn.execute(
                        "SELECT * FROM state_physiology WHERE id = 1"
                    ).fetchone()
                    stomach = float(row["stomach_load"])
                    hydration = float(row["hydration"])
                    warmth = str(row["warmth_stimulus"])
                    taste = str(row["taste_trace"])
                    touch = str(row["touch_trace"])
                    touch_exp = float(row["touch_expires_at"])
                    last_feed = float(row["last_feed_at"])
                    if "stomach_delta" in physiology_delta and float(physiology_delta.get("stomach_delta") or 0.0) > 0:
                        stomach = max(
                            0.0, min(1.0, stomach + float(physiology_delta["stomach_delta"]))
                        )
                        last_feed = event.ts
                    if "hydration_delta" in physiology_delta:
                        hydration = max(
                            0.0,
                            min(1.0, hydration + float(physiology_delta["hydration_delta"])),
                        )
                    if "warmth_stimulus" in physiology_delta:
                        warmth = str(physiology_delta["warmth_stimulus"])
                    if "taste_trace" in physiology_delta:
                        taste = str(physiology_delta["taste_trace"])
                    if "touch_trace" in physiology_delta:
                        touch = str(physiology_delta["touch_trace"])
                        ttl = float(physiology_delta.get("touch_ttl_sec", 900.0))
                        touch_exp = event.ts + ttl
                    conn.execute(
                        """
                        UPDATE state_physiology
                        SET stomach_load=?, hydration=?, warmth_stimulus=?, taste_trace=?,
                            touch_trace=?, touch_expires_at=?, last_feed_at=?, updated_at=?
                        WHERE id = 1
                        """,
                        (
                            stomach,
                            hydration,
                            warmth,
                            taste,
                            touch,
                            touch_exp,
                            last_feed,
                            event.ts,
                        ),
                    )

                if event.actor_id and event.trust_tier != "self":
                    self._apply_space_event_relation_locked(conn, event=event, create_item=create_item, physiology_delta=physiology_delta)

                conn.execute("COMMIT;")
                return True, event.event_id
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    @staticmethod
    def _guard_get_json_conn(conn: sqlite3.Connection, key: str) -> dict[str, Any]:
        row = conn.execute("SELECT value FROM runtime_meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return {}
        try:
            v = json.loads(row[0] or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _guard_put_json_conn(conn: sqlite3.Connection, key: str, data: dict[str, Any]) -> None:
        conn.execute(
            "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES (?, ?)",
            (key, json.dumps(data, ensure_ascii=False)),
        )

    def _get_or_create_bond_locked(self, conn: sqlite3.Connection, aid: str, aname: str, ts: float) -> RelationshipBond | None:
        row = conn.execute("SELECT * FROM relation_evidence WHERE actor_id = ?", (aid,)).fetchone()
        if row is not None:
            return self._row_to_bond(row)
        if self._is_blocked_relation_name(aname, aid):
            return None
        b_new = RelationshipBond(
            actor_id=aid,
            display_name=aname,
            interact_count=0,
            feed_count=0,
            affection_evidence=0,
            last_seen_ms=int(ts * 1000),
            last_decay_at=ts,
            stage_since=ts,
        )
        conn.execute(
            """
            INSERT INTO relation_evidence
            (actor_id, display_name, stage, peak_stage, affection_evidence, interact_count,
             feed_count, judged_count, aliases_json, category, attribution, last_seen_at, note,
             axes_json, bond_arc, arc_reason, arc_updated_at, repair_progress, pinned_min_stage,
             relationship_label, last_decay_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, '[]', '人', '他', ?, '', ?, ?, '', ?, 0, '', '', ?)
            """,
            (
                aid,
                b_new.display_name,
                b_new.stage,
                b_new.peak_stage,
                b_new.affection_evidence,
                b_new.interact_count,
                b_new.last_seen_ms,
                json.dumps(b_new.axes_dict()),
                b_new.bond_arc,
                ts,
                ts,
            ),
        )
        return b_new

    def _apply_touch_credit_locked(self, conn: sqlite3.Connection, *, actor_id: str, actor_name: str, ts: float) -> tuple[bool, dict[str, Any]]:
        from .relationship_engine import apply_touch_credit, TouchGuardConfig

        aid = (actor_id or "").strip()
        if not aid or aid in {"self", "space_supply", "webui_admin", "space_system"} or aid.startswith("group:"):
            return False, {"reason": "system_actor"}
        day_key = time.strftime("%Y-%m-%d", time.localtime(ts))
        gkey = f"touch_guard_v1:{aid}"
        gj = self._guard_get_json_conn(conn, gkey)
        daily_pats = int(gj.get("daily_pats", 0) or 0) if str(gj.get("day_key") or "") == day_key else 0
        th_raw = gj.get("touch_history") or []
        touch_history = [float(x) for x in th_raw if isinstance(x, (int, float))]
        annoyed_until = float(gj.get("annoyed_until", 0.0) or 0.0)

        cfg_over = getattr(self, "guard_config", None) or {}
        tcfg = TouchGuardConfig(
            cooldown_sec=float(cfg_over["touch_credit_cooldown_sec"]) if cfg_over.get("touch_credit_cooldown_sec") is not None else 12.0,
            annoy_threshold=max(2, int(cfg_over.get("touch_annoyance_threshold", 15) or 15)),
            annoy_duration_sec=float(cfg_over.get("touch_annoyance_duration_sec", 90.0) or 90.0),
        )
        res = apply_touch_credit(
            now=ts,
            touch_history=touch_history,
            is_annoyed_until=annoyed_until,
            daily_pats=daily_pats,
            day_key=day_key,
            config=tcfg,
        )
        self._guard_put_json_conn(conn, gkey, {
            "touch_history": list(res.new_touch_history),
            "annoyed_until": float(res.annoyed_until),
            "daily_pats": int(res.new_daily_pats),
            "day_key": res.day_key or day_key,
        })

        is_dodge = bool(res.is_annoyed)
        if is_dodge:
            # Playful affectionate reaction (NOT cold refusal): still applies tiny 0.15 warmth credit below
            conn.execute(
                "UPDATE state_physiology SET touch_trace = ?, touch_expires_at = ?, updated_at = ? WHERE id = 1",
                ("被摸得头顶痒痒的，笑着偏头躲开了一点，发梢都蹭乱了", max(ts + 30.0, float(res.annoyed_until)), ts),
            )

        scale = float(res.credit_gain_scale)
        if scale <= 0.0:
            return False, {"dodge": False, "reason": res.reason, "credit_gain_scale": 0.0}

        bond = self._get_or_create_bond_locked(conn, aid, actor_name, ts)
        if bond is None:
            return False, {"reason": "blocked_name"}
        pre = (bond.familiarity, bond.warmth, bond.playfulness, bond.trust)
        RelationshipEngine.apply_interaction_event(bond, kind="pat", now=ts, same_day_recent=False)
        bond.familiarity = max(0.0, min(1.0, pre[0] + (bond.familiarity - pre[0]) * scale))
        bond.warmth = max(0.0, min(1.0, pre[1] + (bond.warmth - pre[1]) * scale))
        bond.playfulness = max(0.0, min(1.0, pre[2] + (bond.playfulness - pre[2]) * scale))
        bond.trust = max(0.0, min(1.0, pre[3] + (bond.trust - pre[3]) * scale))
        bond.interact_count = int(bond.interact_count or 0) + 1
        bond.last_seen_ms = int(ts * 1000)
        if actor_name and not self._is_blocked_relation_name(actor_name, aid):
            bond.display_name = actor_name
        RelationshipEngine.evaluate_stage_hysteresis(bond, now=ts)
        self._save_bond_locked(conn, bond)
        return True, {"dodge": is_dodge, "reason": res.reason, "credit_gain_scale": scale}

    def _apply_gift_consumption_credit_locked(
        self,
        conn: sqlite3.Connection,
        *,
        irow: sqlite3.Row,
        props: dict[str, Any],
        prof: ItemProfile,
        ts: float,
        portions: int,
        giver_id_override: str = "",
        giver_name_override: str = "",
        use_props_guard: bool = True,
    ) -> dict[str, Any]:
        from .relationship_engine import compute_gift_credit

        giver_id = str(giver_id_override or irow["sender_id"] or "").strip()
        giver_name = str(giver_name_override or irow["sender_name"] or "").strip()
        if not giver_id or giver_id in {"self", "space_supply", "webui_admin", "space_system"} or giver_id.startswith("group:"):
            return {"applied": False, "reason": "non_gift_source"}
        if use_props_guard and props.get("gift_credited"):
            return {"applied": False, "reason": "item_already_credited"}

        day_key = time.strftime("%Y-%m-%d", time.localtime(ts))
        week_key = time.strftime("%Y-%W", time.localtime(ts))
        gkey = f"gift_guard_v1:{giver_id}"
        gj = self._guard_get_json_conn(conn, gkey)
        daily_full = int(gj.get("daily_full_used", 0) or 0) if str(gj.get("day_key") or "") == day_key else 0
        weekly_full = int(gj.get("weekly_full_used", 0) or 0) if str(gj.get("week_key") or "") == week_key else 0
        kind_counts = dict(gj.get("gift_kind_counts") or {}) if str(gj.get("day_key") or "") == day_key else {}

        tags_raw = props.get("tags") if isinstance(props.get("tags"), list) else []
        tags = [str(t) for t in tags_raw if str(t).strip()]
        dname = str(irow["display_name"] or "")
        cat = str(getattr(prof, "category", "food") or "food")
        if cat == "drink" and "drink" not in tags:
            tags.append("drink")
        if cat in {"food", "ingredient"} and "food" not in tags:
            tags.append("food")
        for kw, tg in (("草莓", "sweet"), ("甜", "sweet"), ("糖", "sweet"), ("茶", "tea"), ("咖啡", "coffee"), ("酒", "alcohol"), ("酿", "alcohol"), ("贝壳", "shell"), ("风铃", "shell")):
            if kw in dname and tg not in tags:
                tags.append(tg)
        taste_map = {"sweet": 1.15, "tea": 1.1, "coffee": 1.05, "shell": 1.2, "alcohol": 0.85}
        item_ref = str(irow["item_key"] or dname or "gift")

        # Anti-grind caps apply to whole consume batch (bounded servings), never per-portion multiplier exploit
        gc = compute_gift_credit(
            item_id=item_ref,
            tags=tags,
            taste_map=taste_map,
            day_key=day_key,
            week_key=week_key,
            daily_full_used=daily_full,
            weekly_full_used=weekly_full,
            gift_kind_counts=kind_counts,
            base_gain=1.0,
        )
        self._guard_put_json_conn(conn, gkey, {
            "daily_full_used": int(gc.daily_full_next),
            "weekly_full_used": int(gc.weekly_full_next),
            "gift_kind_counts": dict(gc.new_kind_counts or {}),
            "day_key": day_key,
            "week_key": week_key,
        })

        # Mark item as credited in physical_props_json atomically in the same transaction so re-placing a curio
        # or eating a multi-portion cake in pieces never multiplies gift credit.
        if use_props_guard:
            props["gift_credited"] = True
            conn.execute(
                "UPDATE items_state SET physical_props_json=?, updated_at=? WHERE event_id=?",
                (json.dumps(props, ensure_ascii=False), ts, str(irow["event_id"])),
            )

        if gc.multiplier <= 0 or not any(float(v or 0.0) > 0 for v in (gc.axis_gains or {}).values()):
            return {"applied": False, "reason": gc.reason, "multiplier": gc.multiplier}

        bond = self._get_or_create_bond_locked(conn, giver_id, giver_name, ts)
        if bond is None:
            return {"applied": False, "reason": "blocked_name"}
        gains = gc.axis_gains or {}
        bond.warmth = max(0.0, min(1.0, float(bond.warmth) + float(gains.get("warmth", 0.0) or 0.0)))
        bond.trust = max(0.0, min(1.0, float(bond.trust) + float(gains.get("trust", 0.0) or 0.0)))
        bond.familiarity = max(0.0, min(1.0, float(bond.familiarity) + float(gains.get("familiarity", 0.0) or 0.0)))
        bond.playfulness = max(0.0, min(1.0, float(bond.playfulness) + float(gains.get("playfulness", 0.0) or 0.0)))
        bond.feed_count = int(bond.feed_count or 0) + 1
        bond.interact_count = int(bond.interact_count or 0) + 1
        if gc.is_full_credit:
            bond.affection_evidence = int(bond.affection_evidence or 0) + 1
        bond.last_seen_ms = int(ts * 1000)
        if giver_name and not self._is_blocked_relation_name(giver_name, giver_id):
            bond.display_name = giver_name
        min_hold_h = float((getattr(self, "guard_config", None) or {}).get("relationship_stage_min_hold_hours", 24.0) or 24.0)
        RelationshipEngine.evaluate_stage_hysteresis(bond, now=ts, min_hold_sec=max(3600.0, min_hold_h * 3600.0))
        self._save_bond_locked(conn, bond)
        return {"applied": True, "multiplier": gc.multiplier, "giver_id": giver_id, "reason": gc.reason}

    def _apply_space_event_relation_locked(
        self,
        conn: sqlite3.Connection,
        *,
        event: SpaceEvent,
        create_item: dict[str, Any] | None,
        physiology_delta: dict[str, Any] | None = None,
    ) -> None:
        # Item delivery/mail arrival registers provenance relation row (0 feed_count, 0 axis gain) until consumed!
        if event.kind in {"feed", "mail"} and create_item is not None:
            aid = str(event.actor_id or "").strip()
            if aid and not aid.startswith("group:") and aid not in {"self", "space_supply", "webui_admin", "space_system"}:
                self._get_or_create_bond_locked(conn, aid, str(event.actor_name or "").strip(), event.ts)
            return
        dname_l = str(event.display_name or "").lower()
        item_key_l = str(event.item_key or "").strip().lower()
        is_touch = (
            event.kind in {"poke", "touch"}
            or item_key_l in {"poke_to_self", "pat", "head_pat", "touch"}
            or (event.kind == "act" and any(k in dname_l for k in ("摸", "揉", "拍拍", "轻拍", "戳", "rua", "顺毛", "捏脸", "pat", "poke")))
        )
        if is_touch:
            self._apply_touch_credit_locked(conn, actor_id=event.actor_id, actor_name=event.actor_name, ts=event.ts)
            return
        self._touch_relation_locked(
            conn,
            actor_id=event.actor_id,
            actor_name=event.actor_name,
            ts=event.ts,
            is_feed=False,
        )

    @staticmethod
    def _is_blocked_relation_name(name: str, actor_id: str = "") -> bool:
        n = (name or "").strip()
        if not n:
            return True
        low = n.lower()
        if low in {
            "system",
            "webui控制台",
            "bot",
            "assistant",
            "none",
            "null",
            "unknown",
            "未知",
            "空间小补给",
            "小空间补给站",
            "空间补给站",
            "控制台玩家",
            "主人（维c）",
        }:
            return True
        if n == actor_id or n.isdigit():
            return True
        if n.startswith("主人（") and n.endswith("）"):
            return True
        return False

    def _touch_relation_locked(
        self,
        conn: sqlite3.Connection,
        *,
        actor_id: str,
        actor_name: str,
        ts: float,
        is_feed: bool = False,
    ) -> None:
        aid = (actor_id or "").strip()
        aname = (actor_name or "").strip()
        if not aid or aid in {"self", "space_supply", "webui_admin", "space_system"} or aid.startswith("group:"):
            return
        is_blocked_name = self._is_blocked_relation_name(aname, aid)

        row = conn.execute(
            "SELECT * FROM relation_evidence WHERE actor_id = ?", (aid,)
        ).fetchone()
        if row is None:
            if is_blocked_name:
                return
            b_new = RelationshipBond(
                actor_id=aid,
                display_name=aname,
                interact_count=1,
                feed_count=1 if is_feed else 0,
                affection_evidence=1 if is_feed else 0,
                last_seen_ms=int(ts * 1000),
                last_decay_at=ts,
            )
            RelationshipEngine.apply_interaction_event(
                b_new, kind="feed" if is_feed else "chat", now=ts, same_day_recent=False
            )
            conn.execute(
                """
                INSERT INTO relation_evidence
                (actor_id, display_name, stage, peak_stage, affection_evidence, interact_count,
                 feed_count, judged_count, aliases_json, category, attribution, last_seen_at, note,
                 axes_json, bond_arc, arc_reason, arc_updated_at, repair_progress, pinned_min_stage,
                 relationship_label, last_decay_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, '[]', '人', '他', ?, '', ?, ?, '', ?, 0, '', '', ?)
                """,
                (
                    aid,
                    b_new.display_name,
                    b_new.stage,
                    b_new.peak_stage,
                    b_new.affection_evidence,
                    b_new.interact_count,
                    b_new.feed_count,
                    b_new.last_seen_ms,
                    json.dumps(b_new.axes_dict()),
                    b_new.bond_arc,
                    ts,
                    ts,
                ),
            )
            return

        bond = self._row_to_bond(row)
        raw_aliases = list(bond.aliases)
        cur_name = bond.display_name
        if self._is_blocked_relation_name(cur_name, aid):
            cur_name = ""
        aliases = [
            str(a).strip()
            for a in raw_aliases
            if str(a).strip() and not self._is_blocked_relation_name(str(a), aid)
        ]
        aliases = list(dict.fromkeys(aliases))
        if aname and not is_blocked_name:
            if cur_name and aname != cur_name and cur_name not in aliases:
                aliases.append(cur_name)
            if aname in aliases:
                aliases = [a for a in aliases if a != aname]
            bond.display_name = aname
        else:
            bond.display_name = cur_name or aid

        prev_seen_sec = bond.last_seen_sec
        same_day_recent = prev_seen_sec > 0 and (ts - prev_seen_sec) < 300.0
        bond.interact_count += 1
        if is_feed:
            bond.feed_count += 1
            bond.affection_evidence += 1
        bond.last_seen_ms = int(ts * 1000)
        bond.aliases = aliases[-10:]
        RelationshipEngine.apply_interaction_event(
            bond,
            kind="feed" if is_feed else "chat",
            now=ts,
            same_day_recent=same_day_recent,
        )
        self._save_bond_locked(conn, bond)

    @staticmethod
    def _row_to_bond(row: sqlite3.Row) -> RelationshipBond:
        keys = set(row.keys())
        axes_raw = row["axes_json"] if "axes_json" in keys else "{}"
        try:
            axes = json.loads(axes_raw or "{}")
        except Exception:
            axes = {}
        if not isinstance(axes, dict) or not axes:
            axes = RelationshipEngine.backfill_axes_from_counts(
                interact_count=int(row["interact_count"] or 0),
                feed_count=int(row["feed_count"] or 0),
                judged_count=int(row["judged_count"] or 0),
                affection_evidence=int(row["affection_evidence"] or 0),
                stage=str(row["stage"] or "初见"),
            )
        return RelationshipBond(
            actor_id=str(row["actor_id"]),
            display_name=str(row["display_name"]),
            stage=str(row["stage"]),
            peak_stage=str(row["peak_stage"] or row["stage"]) if "peak_stage" in keys else str(row["stage"]),
            interact_count=int(row["interact_count"] or 1),
            feed_count=int(row["feed_count"] or 0),
            judged_count=int(row["judged_count"] or 0),
            affection_evidence=int(row["affection_evidence"] or 0),
            aliases=json.loads(row["aliases_json"] or "[]"),
            category=str(row["category"] or "人"),
            attribution=str(row["attribution"] or "他"),
            last_seen_ms=int(row["last_seen_at"] or 0),
            note=str(row["note"] or ""),
            familiarity=float(axes.get("familiarity", 0.08)),
            warmth=float(axes.get("warmth", 0.08)),
            trust=float(axes.get("trust", 0.12)),
            playfulness=float(axes.get("playfulness", 0.06)),
            boundary_strain=float(axes.get("boundary_strain", 0.0)),
            bond_arc=str(row["bond_arc"] or "steady") if "bond_arc" in keys else "steady",
            arc_reason=str(row["arc_reason"] or "") if "arc_reason" in keys else "",
            arc_updated_at=float(row["arc_updated_at"] or 0.0) if "arc_updated_at" in keys else 0.0,
            repair_progress=int(row["repair_progress"] or 0) if "repair_progress" in keys else 0,
            pinned_min_stage=str(row["pinned_min_stage"] or "") if "pinned_min_stage" in keys else "",
            relationship_label=str(row["relationship_label"] or "") if "relationship_label" in keys else "",
            last_decay_at=float(row["last_decay_at"] or 0.0) if "last_decay_at" in keys else 0.0,
            stage_since=float(row["stage_since"] or 0.0) if "stage_since" in keys else 0.0,
            active_seconds_in_stage=float(row["active_seconds_in_stage"] or 0.0) if "active_seconds_in_stage" in keys else 0.0,
            last_active_day_key=str(row["last_active_day_key"] or "") if "last_active_day_key" in keys else "",
        )

    @staticmethod
    def _save_bond_locked(conn: sqlite3.Connection, bond: RelationshipBond) -> None:
        conn.execute(
            """
            UPDATE relation_evidence
            SET display_name=?, stage=?, peak_stage=?, affection_evidence=?, interact_count=?,
                feed_count=?, judged_count=?, aliases_json=?, last_seen_at=?, note=?,
                axes_json=?, bond_arc=?, arc_reason=?, arc_updated_at=?, repair_progress=?,
                pinned_min_stage=?, relationship_label=?, last_decay_at=?,
                stage_since=?, active_seconds_in_stage=?, last_active_day_key=?
            WHERE actor_id = ?
            """,
            (
                bond.display_name,
                bond.stage,
                bond.peak_stage,
                bond.affection_evidence,
                bond.interact_count,
                bond.feed_count,
                bond.judged_count,
                json.dumps(bond.aliases[-10:], ensure_ascii=False),
                bond.last_seen_ms,
                bond.note,
                json.dumps(bond.axes_dict()),
                bond.bond_arc,
                bond.arc_reason,
                bond.arc_updated_at,
                bond.repair_progress,
                bond.pinned_min_stage,
                bond.relationship_label,
                bond.last_decay_at,
                float(getattr(bond, "stage_since", 0.0) or 0.0),
                float(getattr(bond, "active_seconds_in_stage", 0.0) or 0.0),
                str(getattr(bond, "last_active_day_key", "") or ""),
                bond.actor_id,
            ),
        )

    def advance_time(self, now: float | None = None) -> dict[str, int]:
        """Deterministic physical time decay for physiology and climate-coupled item spoilage."""
        now = float(now if now is not None else time.time())
        changed_items = 0
        home_now = self.get_home_state()
        th_target_contrib = 0.0
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                phys = conn.execute(
                    "SELECT * FROM state_physiology WHERE id = 1"
                ).fetchone()
                if phys is not None:
                    dt_hours = max(0.0, (now - float(phys["updated_at"])) / 3600.0)
                    stomach = max(0.0, float(phys["stomach_load"]) - 0.12 * dt_hours)
                    climate_hydro_drain = 0.03 if (home_now.indoor_temp_c >= 26.5 or home_now.indoor_humidity <= 32.0) else 0.0
                    hydration = max(0.0, float(phys["hydration"]) - (0.10 + climate_hydro_drain) * dt_hours)
                    touch_trace = str(phys["touch_trace"])
                    touch_exp = float(phys["touch_expires_at"])
                    if touch_trace and touch_exp <= now:
                        touch_trace = ""
                    p_keys = set(phys.keys())
                    loads_raw = json.loads(phys["substance_load_json"] or "{}") if "substance_load_json" in p_keys else {}
                    depot_raw = json.loads(phys["gut_depot_json"] or "{}") if "gut_depot_json" in p_keys else {}
                    effs_raw = json.loads(phys["active_effects_json"] or "[]") if "active_effects_json" in p_keys else []
                    from datetime import datetime as _dt
                    _dto = _dt.fromtimestamp(now)
                    peak_tracker_raw = conn.execute("SELECT value FROM runtime_meta WHERE key='pk_peak_tracker_json'").fetchone()
                    try:
                        peak_tracker = json.loads(peak_tracker_raw[0] or "{}") if peak_tracker_raw else {}
                    except Exception:
                        peak_tracker = {}
                    if not isinstance(peak_tracker, dict):
                        peak_tracker = {}
                    new_loads, new_depot, new_effs = SubstanceMetabolismEngine.step_pk_and_effects(
                        loads_raw,
                        depot_raw,
                        effs_raw,
                        dt_hours=dt_hours,
                        now=now,
                        stomach_load=stomach,
                        hour_f=_dto.hour + _dto.minute / 60.0,
                        peak_tracker=peak_tracker,
                    )
                    eff = SubstanceMetabolismEngine.evaluate_effects(
                        new_loads, active_effects=new_effs, hour_f=_dto.hour + _dto.minute / 60.0, now=now, gut_depot=new_depot
                    )
                    if eff["extra_hydration_drain"] > 0 and dt_hours > 0:
                        hydration = max(0.0, hydration - eff["extra_hydration_drain"] * dt_hours)
                    conn.execute(
                        "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('pk_peak_tracker_json', ?)",
                        (json.dumps(peak_tracker, ensure_ascii=False),),
                    )
                    try:
                        prev_c_row = conn.execute("SELECT value FROM runtime_meta WHERE key='status_thermal_contrib'").fetchone()
                        prev_c = float(prev_c_row[0] or 0.0) if prev_c_row else 0.0
                    except Exception:
                        prev_c = 0.0
                    th_target_contrib = round(float(eff.get("thermal_body_offset", 0.0) or 0.0) * 0.6 - prev_c, 4)
                    conn.execute(
                        "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('status_thermal_contrib', ?)",
                        (str(round(float(eff.get("thermal_body_offset", 0.0) or 0.0) * 0.6, 4)),),
                    )
                    buffs_raw = json.loads(phys["active_buffs_json"] or "{}") if "active_buffs_json" in p_keys else {}
                    new_buffs = {
                        bk: bv for bk, bv in buffs_raw.items()
                        if isinstance(bv, dict) and float(bv.get("expires_at", 0.0) or 0.0) > now
                    }
                    conn.execute(
                        """
                        UPDATE state_physiology
                        SET stomach_load=?, hydration=?, touch_trace=?, substance_load_json=?,
                            gut_depot_json=?, active_effects_json=?, active_buffs_json=?, updated_at=?
                        WHERE id = 1
                        """,
                        (
                            stomach,
                            hydration,
                            touch_trace,
                            json.dumps(new_loads, ensure_ascii=False),
                            json.dumps(new_depot, ensure_ascii=False),
                            json.dumps([ef.to_dict(now=now) for ef in new_effs], ensure_ascii=False),
                            json.dumps(new_buffs, ensure_ascii=False),
                            now,
                        ),
                    )

                rows = conn.execute(
                    "SELECT * FROM items_state WHERE status IN ('unseen', 'seen')"
                ).fetchall()
                for row in rows:
                    props = json.loads(row["physical_props_json"] or "{}")
                    age = max(0.0, now - float(row["received_at"]))
                    temp = props.get("temp")
                    new_temp = temp
                    if temp in {"hot", "warm"}:
                        if age >= 3600:
                            new_temp = "cold"
                        elif age >= 1200:
                            new_temp = "warm"
                        else:
                            new_temp = "hot"
                    freshness_hl = float(props.get("freshness_half_life_sec", 0) or 0)
                    loc_str = str(row["location"] or "desk")
                    decay_mul = HomeSpaceEngine.spoilage_rate_multiplier(home_now, container=loc_str)
                    is_curio_or_decor = bool(props.get("curio")) or str(props.get("category") or "") in {"decor", "keepsake", "mail"}
                    new_status = str(row["status"])
                    if (not is_curio_or_decor) and freshness_hl > 0 and (age * decay_mul) > freshness_hl * 6:
                        new_status = "stale"
                    if new_temp != temp or new_status != str(row["status"]):
                        props["temp"] = new_temp
                        conn.execute(
                            """
                            UPDATE items_state
                            SET physical_props_json=?, status=?, updated_at=?
                            WHERE item_id=?
                            """,
                            (
                                json.dumps(props, ensure_ascii=False),
                                new_status,
                                now,
                                row["item_id"],
                            ),
                        )
                        if new_status == "stale":
                            conn.execute(
                                """
                                UPDATE event_consumption
                                SET status='expired'
                                WHERE event_id=? AND status IN ('unseen', 'seen_in_prompt')
                                """,
                                (row["event_id"],),
                            )
                        changed_items += 1
                exp_th = conn.execute(
                    """
                    UPDATE thought_pool
                    SET status = 'expired', updated_at = ?
                    WHERE status = 'active' AND ttl_at IS NOT NULL AND ttl_at <= ?
                    """,
                    (now, now),
                )
                expired_thoughts = int(exp_th.rowcount or 0)
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise
        if abs(th_target_contrib) > 1e-6:
            try:
                h_after = self.get_home_state()
                h_after.body_temp_offset = max(-10.0, min(10.0, float(h_after.body_temp_offset or 0.0) + th_target_contrib))
                h_after.updated_at = now
                self.save_home_state(h_after)
            except Exception:
                pass
        try:
            from .world_engine import WorldEngine

            WorldEngine(self, getattr(self, "guard_config", None) or {}).advance_world_time(now=now)
        except Exception:
            pass
        try:
            self.component_bridge().backfill_component_storage(min_interval_sec=60.0, now=now)
            self.component_bridge().reconcile_auras(now=now)
        except Exception:
            pass
        return {"changed_items": changed_items, "expired_thoughts": expired_thoughts}

    def mark_events_seen(self, event_ids: list[str], now: float | None = None) -> None:
        if not event_ids:
            return
        now = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for eid in event_ids:
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET seen_count = seen_count + 1,
                            first_seen_at = COALESCE(first_seen_at, ?),
                            last_seen_at = ?,
                            status = CASE WHEN status = 'unseen' THEN 'seen_in_prompt' ELSE status END
                        WHERE event_id = ?
                        """,
                        (now, now, eid),
                    )
                    conn.execute(
                        """
                        UPDATE items_state
                        SET status = CASE WHEN status = 'unseen' THEN 'seen' ELSE status END,
                            updated_at = ?
                        WHERE event_id = ?
                        """,
                        (now, eid),
                    )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def consume_event(
        self,
        event_id: str,
        *,
        action: str,
        note: str = "",
        new_location: str | None = None,
        physiology_delta: dict[str, Any] | None = None,
        portions: int = 1,
        clutter_label: str = "",
        now: float | None = None,
    ) -> bool:
        now = float(now if now is not None else time.time())
        portions = max(1, int(portions))
        finished_completely = True
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT event_id FROM event_consumption WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False

                irow = conn.execute(
                    "SELECT * FROM items_state WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                props: dict[str, Any] = {}
                cur_loc = "desk"
                if irow is not None:
                    cur_loc = str(irow["location"] or "desk")
                    try:
                        props = json.loads(irow["physical_props_json"] or "{}")
                    except Exception:
                        props = {}
                    if not isinstance(props, dict):
                        props = {}

                _cd_grp = ""
                _cd_sec = 0.0
                _cd_exp = 0.0
                if action in {"eat", "drink"} and irow is not None:
                    _ok_cd, _cd_grp, _cd_sec, _cd_exp = self.component_bridge().consume_cooldown_check_conn(
                        conn, props, self.component_bridge().stack_from_row(irow), now
                    )
                    if not _ok_cd:
                        conn.execute("ROLLBACK;")
                        return False
                    total = max(1, int(props.get("servings_total", 1) or 1))
                    rem = int(props.get("servings_remaining", total) or total)
                    portions = min(max(1, int(portions)), max(1, rem))
                    new_rem = max(0, rem - portions)
                    props["servings_total"] = total
                    props["servings_remaining"] = new_rem
                    props["last_consumed_at"] = now
                    if new_rem > 0:
                        finished_completely = False
                        conn.execute(
                            """
                            UPDATE event_consumption
                            SET status='consumed', consumed_at=?, consumed_action=?, note=?
                            WHERE event_id=?
                            """,
                            (now, f"{action}_portion", note, event_id),
                        )
                        conn.execute(
                            """
                            UPDATE items_state
                            SET status='seen', physical_props_json=?, updated_at=?
                            WHERE event_id=?
                            """,
                            (json.dumps(props, ensure_ascii=False), now, event_id),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE event_consumption
                            SET status='consumed', consumed_at=?, consumed_action=?, note=?
                            WHERE event_id=?
                            """,
                            (now, action, note, event_id),
                        )
                        conn.execute(
                            """
                            UPDATE items_state
                            SET status='consumed', location='archived', physical_props_json=?, updated_at=?
                            WHERE event_id=?
                            """,
                            (json.dumps(props, ensure_ascii=False), now, event_id),
                        )
                elif action == "place" and irow is not None:
                    loc = new_location if new_location in PLACEABLE_SURFACES else "shelf"
                    if "provenance" not in props:
                        dt_s = time.strftime("%Y-%m-%d", time.localtime(float(irow["received_at"] or now)))
                        props["provenance"] = f"来自 {str(irow['sender_name'] or '朋友')} · {dt_s}"
                    if note and "place_note" not in props:
                        props["place_note"] = note[:80]
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET status='consumed', consumed_at=?, consumed_action=?, note=?
                        WHERE event_id=?
                        """,
                        (now, action, note, event_id),
                    )
                    conn.execute(
                        """
                        UPDATE items_state
                        SET status='placed', location=?, physical_props_json=?, updated_at=?
                        WHERE event_id=?
                        """,
                        (loc, json.dumps(props, ensure_ascii=False), now, event_id),
                    )
                elif action == "store_pantry" and irow is not None:
                    props["storable"] = True
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET status='consumed', consumed_at=?, consumed_action=?, note=?
                        WHERE event_id=?
                        """,
                        (now, action, note, event_id),
                    )
                    conn.execute(
                        """
                        UPDATE items_state
                        SET status='seen', location='pantry', physical_props_json=?, updated_at=?
                        WHERE event_id=?
                        """,
                        (json.dumps(props, ensure_ascii=False), now, event_id),
                    )
                elif action in {"store", "move_vault", "collect"} and irow is not None:
                    props["storable"] = True
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET status='consumed', consumed_at=?, consumed_action=?, note=?
                        WHERE event_id=?
                        """,
                        (now, action, note, event_id),
                    )
                    conn.execute(
                        """
                        UPDATE items_state
                        SET status='seen', location='dimension_vault', physical_props_json=?, updated_at=?
                        WHERE event_id=?
                        """,
                        (json.dumps(props, ensure_ascii=False), now, event_id),
                    )
                elif action == "stocked":
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET status='consumed', consumed_at=?, consumed_action=?, note=?
                        WHERE event_id=?
                        """,
                        (now, action, note, event_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE event_consumption
                        SET status='consumed', consumed_at=?, consumed_action=?, note=?
                        WHERE event_id=?
                        """,
                        (now, action, note, event_id),
                    )
                    loc = new_location or "archived"
                    conn.execute(
                        """
                        UPDATE items_state
                        SET status='consumed', location=?, updated_at=?
                        WHERE event_id=?
                        """,
                        (loc, now, event_id),
                    )

                # Non-edible keepsakes (心意小物, e.g. 贝壳/风铃/手作饰品) are received ("收下") rather than eaten:
                # credit original giver on place/pantry/collect via the same daily/weekly cap and once-per-item guard.
                if action in {"place", "store_pantry", "store", "move_vault", "collect"} and irow is not None:
                    prof_keep = self._lookup_item_profile_locked(conn, str(irow["display_name"] or ""), props)
                    if prof_keep.inedible:
                        self.component_bridge().gift_and_provenance_on_consume_conn(
                            conn, irow=irow, props=props, prof=prof_keep, ts=now, portions=1, action=action, allow_gift_credit=True
                        )

                thermal_eaten = ""
                consumed_ns_id = ""
                if physiology_delta or (action in {"eat", "drink"} and irow is not None):
                    prow = conn.execute(
                        "SELECT * FROM state_physiology WHERE id = 1"
                    ).fetchone()
                    stomach = float(prow["stomach_load"])
                    hydration = float(prow["hydration"])
                    warmth = str(prow["warmth_stimulus"])
                    taste = str(prow["taste_trace"])
                    last_feed = float(prow["last_feed_at"])
                    p_keys = set(prow.keys())
                    prev_upd = float(prow["updated_at"] or now)
                    dt_prev_h = max(0.0, (now - prev_upd) / 3600.0)
                    loads_raw = json.loads(prow["substance_load_json"] or "{}") if "substance_load_json" in p_keys else {}
                    depot_raw = json.loads(prow["gut_depot_json"] or "{}") if "gut_depot_json" in p_keys else {}
                    effs_raw = json.loads(prow["active_effects_json"] or "[]") if "active_effects_json" in p_keys else []
                    buffs_raw = json.loads(prow["active_buffs_json"] or "{}") if "active_buffs_json" in p_keys else {}
                    pk_row = conn.execute("SELECT value FROM runtime_meta WHERE key='pk_peak_tracker_json'").fetchone()
                    try:
                        pk_tracker = json.loads(pk_row[0] or "{}") if pk_row else {}
                    except Exception:
                        pk_tracker = {}
                    if not isinstance(pk_tracker, dict):
                        pk_tracker = {}
                    p_delta = dict(physiology_delta or {})

                    # Sync physical/PK decay up to `now` BEFORE adding new dose (fixes pre-ingest zero-decay bug!)
                    if dt_prev_h > 0.0:
                        stomach = max(0.0, stomach - 0.12 * dt_prev_h)
                        hydration = max(0.0, hydration - 0.10 * dt_prev_h)
                        from datetime import datetime as _dt
                        _dto = _dt.fromtimestamp(now)
                        loads_raw, depot_raw, effs_raw = SubstanceMetabolismEngine.step_pk_and_effects(
                            loads_raw, depot_raw, effs_raw, dt_hours=dt_prev_h, now=now,
                            stomach_load=stomach, hour_f=_dto.hour + _dto.minute / 60.0,
                            peak_tracker=pk_tracker,
                        )
                    else:
                        effs_raw = [StatusEffectInstance.from_dict(x) for x in effs_raw]

                    if action in {"eat", "drink"} and irow is not None:
                        prof = self._lookup_item_profile_locked(conn, str(irow["display_name"] or ""), props)
                        consumed_ns_id = str(props.get("namespace_id") or f"food:{prof.item_key}")
                        thermal_eaten = str((prof.phys_effects or {}).get("thermal") or props.get("temp") or "none")
                        if not prof.inedible:
                            loads_raw, depot_raw, effs_raw, _antidote_notes = SubstanceMetabolismEngine.ingest_with_effects(
                                loads_raw,
                                depot_raw,
                                effs_raw,
                                prof.phys_effects,
                                item_name=str(irow["display_name"]),
                                category=prof.category,
                                portions=portions,
                                stomach_load=stomach,
                                now=now,
                                peak_tracker=pk_tracker,
                            )
                            if "stomach_delta" not in p_delta and float(prof.phys_effects.get("satiety", 0.0) or 0.0) != 0.0:
                                p_delta["stomach_delta"] = float(prof.phys_effects["satiety"]) * portions
                            if "hydration_delta" not in p_delta and float(prof.phys_effects.get("hydration", 0.0) or 0.0) != 0.0:
                                p_delta["hydration_delta"] = float(prof.phys_effects["hydration"]) * portions
                            slot_k = "drink" if prof.category == "drink" else "food"
                            buffs_raw[slot_k] = {
                                "name": str(irow["display_name"]),
                                "summary": prof.gm_reasoning[:40],
                                "expires_at": now + 3 * 3600.0,
                            }
                            raw_direct = (prof.phys_effects or {}).get("direct_effects") or (prof.phys_effects or {}).get("status_effects") or []
                            direct_specs = [x for x in raw_direct if isinstance(x, dict) and x.get("effect_id")] if isinstance(raw_direct, list) else []
                            comp_direct = self.component_bridge().component_direct_effects_for_row(irow, props)
                            if comp_direct:
                                direct_specs.extend(comp_direct)
                            if direct_specs:
                                effs_raw = SubstanceMetabolismEngine.apply_direct_effects(
                                    effs_raw, direct_specs, now=now, item_name=str(irow["display_name"])
                                )
                            self.component_bridge().gift_and_provenance_on_consume_conn(
                                conn, irow=irow, props=props, prof=prof, ts=now, portions=portions, action=action, allow_gift_credit=True
                            )
                            self._apply_item_mood_ripple_locked(conn, str(irow["display_name"]), prof, loads_raw, now, active_effects=effs_raw)

                    if "stomach_delta" in p_delta and float(p_delta.get("stomach_delta") or 0.0) > 0:
                        stomach = max(
                            0.0, min(1.0, stomach + float(p_delta["stomach_delta"]))
                        )
                        last_feed = now
                    if "hydration_delta" in p_delta:
                        hydration = max(
                            0.0, min(1.0, hydration + float(p_delta["hydration_delta"]))
                        )
                    if "warmth_stimulus" in p_delta:
                        warmth = str(p_delta["warmth_stimulus"])
                    if "taste_trace" in p_delta:
                        taste = str(p_delta["taste_trace"])
                    conn.execute(
                        "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('pk_peak_tracker_json', ?)",
                        (json.dumps(pk_tracker, ensure_ascii=False),),
                    )
                    conn.execute(
                        """
                        UPDATE state_physiology
                        SET stomach_load=?, hydration=?, warmth_stimulus=?, taste_trace=?,
                            last_feed_at=?, substance_load_json=?, gut_depot_json=?,
                            active_effects_json=?, active_buffs_json=?, updated_at=?
                        WHERE id = 1
                        """,
                        (
                            stomach,
                            hydration,
                            warmth,
                            taste,
                            last_feed,
                            json.dumps(loads_raw, ensure_ascii=False),
                            json.dumps(depot_raw, ensure_ascii=False),
                            json.dumps([ef.to_dict(now=now) for ef in effs_raw], ensure_ascii=False),
                            json.dumps(buffs_raw, ensure_ascii=False),
                            now,
                        ),
                    )
                if irow is not None:
                    if _cd_grp and _cd_exp > now:
                        _cd_map = self._guard_get_json_conn(conn, "item_use_cooldowns_json")
                        _cd_map[_cd_grp] = _cd_exp
                        self._guard_put_json_conn(conn, "item_use_cooldowns_json", _cd_map)
                    self.component_bridge().sync_row_after_consume_action_conn(
                        conn, event_id=event_id, action=action, props=props, now=now
                    )
                conn.execute("COMMIT;")
                try:
                    self.component_bridge().reconcile_auras(now=now)
                except Exception:
                    pass
                if action in {"eat", "drink"} and consumed_ns_id:
                    self.record_item_codex(
                        namespace_id=consumed_ns_id,
                        display_name=str(irow["display_name"] or ""),
                        consumed_delta=portions,
                        now=now,
                    )
                if action in {"eat", "drink"} and thermal_eaten in {"hot", "warm", "cold"}:
                    h_cur = self.get_home_state()
                    self.save_home_state(HomeSpaceEngine.apply_thermal_food_effect(h_cur, thermal_eaten, now=now))
                if physiology_delta and action in {"eat", "drink"}:
                    self.advance_biorhythm(now=now, consumed_food_or_drink=True)
                if finished_completely and clutter_label and action in {"eat", "drink"}:
                    self.add_home_clutter(clutter_label, now=now)
                return True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # Read Helpers for Projector & SpaceGM
    # ------------------------------------------------------------------

    def get_committed_snapshot(self) -> CommittedSnapshot:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT committed_snapshot_json FROM affect_state WHERE id = 1"
            ).fetchone()
            if row is None:
                return CommittedSnapshot()
            return CommittedSnapshot.from_json(row["committed_snapshot_json"])

    def get_physiology(self, *, now: float | None = None) -> PhysiologyState:
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM state_physiology WHERE id = 1").fetchone()
            if row is None:
                return PhysiologyState()
            p_keys = set(row.keys())
            stomach = float(row["stomach_load"])
            hydration = float(row["hydration"])
            touch_trace = str(row["touch_trace"])
            touch_exp = float(row["touch_expires_at"])
            updated_at = float(row["updated_at"])
            loads = json.loads(row["substance_load_json"] or "{}") if "substance_load_json" in p_keys else {}
            depot = json.loads(row["gut_depot_json"] or "{}") if "gut_depot_json" in p_keys else {}
            effs_raw = json.loads(row["active_effects_json"] or "[]") if "active_effects_json" in p_keys else []
            buffs = json.loads(row["active_buffs_json"] or "{}") if "active_buffs_json" in p_keys else {}

            # Pure read-only lazy PK projection when caller supplies current `now`
            effs = [StatusEffectInstance.from_dict(x) for x in effs_raw if isinstance(x, dict)]
            if now is not None and float(now) > updated_at + 1.0:
                now_ts = float(now)
                dt_h = max(0.0, (now_ts - updated_at) / 3600.0)
                stomach = max(0.0, stomach - 0.12 * dt_h)
                hydration = max(0.0, hydration - 0.10 * dt_h)
                if touch_trace and touch_exp <= now_ts:
                    touch_trace = ""
                from datetime import datetime as _dt
                _dto = _dt.fromtimestamp(now_ts)
                loads, depot, effs = SubstanceMetabolismEngine.step_pk_and_effects(
                    loads, depot, effs, dt_hours=dt_h, now=now_ts,
                    stomach_load=stomach, hour_f=_dto.hour + _dto.minute / 60.0,
                )
                updated_at = now_ts
                buffs = {
                    bk: bv for bk, bv in buffs.items()
                    if isinstance(bv, dict) and float(bv.get("expires_at", 0.0) or 0.0) > now_ts
                }

            return PhysiologyState(
                stomach_load=stomach,
                hydration=hydration,
                warmth_stimulus=str(row["warmth_stimulus"]),
                taste_trace=str(row["taste_trace"]),
                touch_trace=touch_trace,
                touch_expires_at=touch_exp,
                last_feed_at=float(row["last_feed_at"]),
                last_rest_at=float(row["last_rest_at"]),
                updated_at=updated_at,
                substance_load=loads,
                gut_depot=depot,
                active_effects=effs,
                active_buffs=buffs,
            )

    def world_engine(self) -> Any:
        """Return (cached per store) WorldEngine state machine for village, economy, farm and travel."""
        we = getattr(self, "_world_engine_cached", None)
        if we is None:
            from .world_engine import WorldEngine

            we = WorldEngine(self, getattr(self, "guard_config", {}) or {})
            self._world_engine_cached = we
        return we

    def use_utility_item(
        self,
        target_ref: str = "",
        *,
        note: str = "",
        now: float | None = None,
        scene_override: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Execute a non-gastric `use` on a utility item inside one atomic transaction."""
        from .utility_items import resolve_item_utility_profile, build_utility_scene_context, execute_utility_use_tx

        now_ts = float(now if now is not None else time.time())
        q = str(target_ref or "").strip()
        row_info: dict[str, Any] = {}
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = None
                if q:
                    row = conn.execute(
                        "SELECT * FROM items_state WHERE (item_id=? OR event_id=?) AND status NOT IN ('consumed','archived','trashed') ORDER BY updated_at DESC LIMIT 1",
                        (q, q),
                    ).fetchone()
                    if row is None:
                        row = conn.execute(
                            "SELECT * FROM items_state WHERE instr(display_name, ?) > 0 AND status NOT IN ('consumed','archived','trashed') ORDER BY CASE WHEN location='bag' THEN 0 ELSE 1 END, updated_at DESC LIMIT 1",
                            (q,),
                        ).fetchone()
                else:
                    cand_rows = conn.execute(
                        "SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed') ORDER BY CASE WHEN location='bag' THEN 0 ELSE 1 END, updated_at DESC LIMIT 80"
                    ).fetchall()
                    for cand in cand_rows:
                        cp = json.loads(cand["physical_props_json"] or "{}")
                        if resolve_item_utility_profile(str(cand["display_name"]), str(cand["item_key"]), cp) is not None:
                            row = cand
                            break
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False, "手边和随身包里暂时没找到可以用的那件物品。"

                props = json.loads(row["physical_props_json"] or "{}")
                uprof = resolve_item_utility_profile(str(row["display_name"]), str(row["item_key"]), props)
                if uprof is None:
                    conn.execute("ROLLBACK;")
                    return False, f"「{row['display_name']}」不是可以拿来用的实用小工具（可以试试穿戴、摆展示位或收好）。"

                scene = scene_override if isinstance(scene_override, dict) else build_utility_scene_context(self, now=now_ts)
                bridge = self.component_bridge()
                res = execute_utility_use_tx(conn, self, bridge, row, uprof, scene, note=note, now=now_ts)
                if not res.get("ok"):
                    conn.execute("ROLLBACK;")
                    return False, str(res.get("text") or "这次没法使用。")
                row_info = {"item_key": str(row["item_key"] or "utility"), "display_name": str(row["display_name"] or "物品"), "item_id": str(row["item_id"]), "event_id": str(row["event_id"])}
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        try:
            self.record_space_event(
                SpaceEvent(
                    event_id=make_id("ev_use"),
                    ts=now_ts,
                    kind="self",
                    actor_id="self",
                    actor_name="星澜",
                    source_umo="space:self",
                    trust_tier="self",
                    item_key=row_info["item_key"],
                    display_name=row_info["display_name"],
                    payload={"action": "use", "target_item_id": row_info["item_id"], "note": str(note or "")[:80], "fit": bool(res.get("fit", True))},
                    idempotency_key=make_id("idem_use"),
                ),
                create_item=None,
            )
        except Exception:
            pass
        if res.get("used_up"):
            try:
                self.resolve_matching_thoughts(source_event_id=row_info["event_id"])
            except Exception:
                pass
        return True, str(res.get("text") or "使用完成。")

    def describe_effective_profile_source(self, item_name: str, props: dict[str, Any] | None = None) -> dict[str, Any]:
        """Describe which profile card governs eating/inspection: component_pack | embedded_snapshot | dictionary | heuristic_fallback."""
        p_dict = props or {}
        with self._lock:
            conn = self._connect()
            if isinstance(p_dict.get("item_profile"), dict):
                raw_p = p_dict["item_profile"]
                src = str(raw_p.get("source") or "")
                kind = "component_pack" if src == "component_pack" else "embedded_snapshot"
                label = "组件物性卡" if kind == "component_pack" else f"物品内嵌卡({src or 'custom'})"
                prof = self._lookup_item_profile_locked(conn, item_name, p_dict)
                return {"source_kind": kind, "label_zh": label, "item_key": prof.item_key, "profile_source": prof.source}
            catalog = [ItemProfile.from_row(r) for r in conn.execute("SELECT * FROM item_catalog").fetchall()]
            hit = match_catalog_profile(item_name, catalog)
            if hit is not None:
                label = "物性词典·GM审查" if hit.source == "gm_inferred" else ("物性词典·手改" if hit.source == "admin_edited" else "物性词典·内置")
                return {"source_kind": "dictionary", "label_zh": label, "item_key": hit.item_key, "profile_source": hit.source}
            prof_fb = heuristic_fallback_profile(item_name, physical_props=p_dict)
            return {"source_kind": "heuristic_fallback", "label_zh": "本地启发兜底", "item_key": prof_fb.item_key, "profile_source": prof_fb.source}

    def _lookup_item_profile_locked(
        self, conn: sqlite3.Connection, item_name: str, props: dict[str, Any] | None = None
    ) -> ItemProfile:
        p_dict = props or {}
        if isinstance(p_dict.get("item_profile"), dict):
            raw_p = p_dict["item_profile"]
            return ItemProfile(
                item_key=str(raw_p.get("item_key") or "custom"),
                display_aliases=[item_name],
                category=str(raw_p.get("category") or "food"),
                culinary_values=dict(raw_p.get("culinary_values") or {}),
                phys_effects=dict(raw_p.get("phys_effects") or {}),
                mood_effects=dict(raw_p.get("mood_effects") or {}),
                craft_role=str(raw_p.get("craft_role") or "finished"),
                shelf_life_hours=float(raw_p.get("shelf_life_hours") or 48.0),
                inedible=bool(raw_p.get("inedible", False)),
                forbidden=bool(raw_p.get("forbidden", False)),
                source=str(raw_p.get("source") or "gm_inferred"),
                gm_reasoning=str(raw_p.get("gm_reasoning") or ""),
            )
        rows = conn.execute("SELECT * FROM item_catalog").fetchall()
        catalog = [ItemProfile.from_row(r) for r in rows]
        hit = match_catalog_profile(item_name, catalog)
        if hit is not None:
            return hit
        return heuristic_fallback_profile(item_name, physical_props=p_dict)

    @staticmethod
    def _apply_item_mood_ripple_locked(
        conn: sqlite3.Connection,
        item_name: str,
        prof: ItemProfile,
        loads_after: dict[str, Any],
        now: float,
        *,
        active_effects: list[Any] | None = None,
    ) -> None:
        """Apply bounded affective ripples from comforting food, crafted keepsakes, or alcohol tipsiness."""
        eff = SubstanceMetabolismEngine.evaluate_effects(loads_after, active_effects=active_effects, now=now)
        mood = prof.mood_effects or {}
        app_delta = float(mood.get("approach_delta", 0.0) or 0.0)
        care_delta = float(mood.get("care_delta", 0.0) or 0.0)
        calm_v = float(mood.get("calm", 0.0) or 0.0)
        comfort_v = float(mood.get("comfort", 0.0) or 0.0)
        if comfort_v > 0:
            care_delta += comfort_v * 0.5
            calm_v = max(calm_v, comfort_v * 0.6)

        if eff["alcohol_state"] == "tipsy":
            app_delta += 0.08
        elif eff["alcohol_state"] == "drunk":
            app_delta += 0.05

        if app_delta <= 0 and care_delta <= 0 and calm_v <= 0 and not eff["caffeine_overdose"]:
            return

        row = conn.execute("SELECT * FROM affect_state WHERE id = 1").fetchone()
        if row is None:
            return
        snap = CommittedSnapshot.from_json(row["committed_snapshot_json"])
        ft = dict(snap.fast_tensions or {})

        if app_delta > 0:
            cur = float((ft.get("approach") or {}).get("level", 0.0) or 0.0)
            nxt = min(1.3, round(cur + app_delta, 4))
            ft["approach"] = {
                "level": nxt,
                "concern": f"享用了{item_name}，心里泛起松快暖意",
                "anchor": f"实物体验：{item_name}",
                "updated_at": now,
            }
        if care_delta > 0:
            cur = float((ft.get("care") or {}).get("level", 0.0) or 0.0)
            nxt = min(1.3, round(cur + care_delta, 4))
            ft["care"] = {
                "level": nxt,
                "concern": f"被{item_name}里裹着的心意暖到了",
                "anchor": f"实物体验：{item_name}",
                "updated_at": now,
            }
        if calm_v >= 0.20 or eff["alcohol_state"] in {"tipsy", "drunk"}:
            # Soothe residual guard / irritation gently
            for neg_d in ("irritated", "guard"):
                if neg_d in ft and isinstance(ft[neg_d], dict):
                    nl = float(ft[neg_d].get("level", 0.0) or 0.0) * (0.75 if eff["alcohol_state"] != "sober" else 0.85)
                    if nl < 0.08:
                        ft.pop(neg_d, None)
                    else:
                        ft[neg_d]["level"] = round(nl, 4)
        if eff["caffeine_overdose"]:
            cur_i = float((ft.get("irritated") or {}).get("level", 0.0) or 0.0)
            ft["irritated"] = {
                "level": min(1.0, round(cur_i + 0.08, 4)),
                "concern": "咖啡喝太多心跳加快，神经有点绷得紧",
                "anchor": f"过量摄入：{item_name}",
                "updated_at": now,
            }

        snap.fast_tensions = ft
        snap.updated_at = now
        snap.state_version = int(row["state_version"] or 0) + 1
        conn.execute(
            "UPDATE affect_state SET state_version=?, fast_tensions_json=?, committed_snapshot_json=?, updated_at=? WHERE id=1",
            (snap.state_version, json.dumps(ft, ensure_ascii=False), snap.to_json(), now),
        )

    def list_item_catalog(self) -> list[ItemProfile]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute("SELECT * FROM item_catalog ORDER BY source DESC, updated_at DESC").fetchall()
            return [ItemProfile.from_row(r) for r in rows]

    def lookup_item_profile(self, item_name: str, props: dict[str, Any] | None = None) -> ItemProfile:
        with self._lock:
            conn = self._connect()
            return self._lookup_item_profile_locked(conn, item_name, props)

    def upsert_item_profile(self, prof: ItemProfile) -> None:
        now = float(prof.updated_at or time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = conn.execute(
                    "SELECT source, display_aliases_json FROM item_catalog WHERE item_key = ?",
                    (prof.item_key,),
                ).fetchone()
                if existing is not None and str(existing["source"]) == "admin_edited" and prof.source != "admin_edited":
                    conn.execute("ROLLBACK;")
                    return
                aliases = list(prof.display_aliases)
                if existing is not None:
                    old_a = json.loads(existing["display_aliases_json"] or "[]")
                    for a in old_a:
                        if a not in aliases:
                            aliases.append(a)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO item_catalog
                    (item_key, display_aliases_json, category, culinary_values_json,
                     phys_effects_json, mood_effects_json, craft_role, shelf_life_hours,
                     inedible, forbidden, source, gm_reasoning, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prof.item_key,
                        json.dumps(aliases[:16], ensure_ascii=False),
                        prof.category,
                        json.dumps(prof.culinary_values, ensure_ascii=False),
                        json.dumps(prof.phys_effects, ensure_ascii=False),
                        json.dumps(prof.mood_effects, ensure_ascii=False),
                        prof.craft_role,
                        float(prof.shelf_life_hours),
                        1 if prof.inedible else 0,
                        1 if prof.forbidden else 0,
                        prof.source,
                        prof.gm_reasoning,
                        now,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def apply_crafted_mood_ripple(self, item_name: str, prof: ItemProfile, *, now: float | None = None) -> None:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._apply_item_mood_ripple_locked(conn, item_name, prof, {}, now_ts)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_active_items(self, *, include_stale: bool = False) -> list[ItemState]:
        statuses = "('unseen', 'seen', 'stale')" if include_stale else "('unseen', 'seen')"
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                f"""
                SELECT i.*, COALESCE(c.seen_count, 0) AS seen_count
                FROM items_state i
                LEFT JOIN event_consumption c ON i.event_id = c.event_id
                WHERE i.status IN {statuses}
                ORDER BY i.received_at DESC
                """
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    @staticmethod
    def _row_to_item(r: sqlite3.Row) -> ItemState:
        keys = set(r.keys())
        return ItemState(
            item_id=str(r["item_id"]),
            event_id=str(r["event_id"]),
            item_key=str(r["item_key"]),
            display_name=str(r["display_name"]),
            sender_id=str(r["sender_id"]),
            sender_name=str(r["sender_name"]),
            source_scope=str(r["source_scope"]),
            received_at=float(r["received_at"]),
            physical_props=json.loads(r["physical_props_json"] or "{}"),
            affordances=json.loads(r["affordances_json"] or "[]"),
            location=str(r["location"]),
            status=str(r["status"]),
            updated_at=float(r["updated_at"]),
            seen_count=int(r["seen_count"] or 0) if "seen_count" in keys else 0,
        )

    def get_placed_items(self, corner: str | None = None) -> list[ItemState]:
        with self._lock:
            conn = self._connect()
            if corner:
                rows = conn.execute(
                    """
                    SELECT i.*, COALESCE(c.seen_count, 0) AS seen_count
                    FROM items_state i
                    LEFT JOIN event_consumption c ON i.event_id = c.event_id
                    WHERE i.status = 'placed' AND i.location = ?
                    ORDER BY i.updated_at DESC
                    """,
                    (corner,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT i.*, COALESCE(c.seen_count, 0) AS seen_count
                    FROM items_state i
                    LEFT JOIN event_consumption c ON i.event_id = c.event_id
                    WHERE i.status = 'placed'
                    ORDER BY i.updated_at DESC
                    """
                ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def get_pantry_items(self) -> list[ItemState]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT i.*, COALESCE(c.seen_count, 0) AS seen_count
                FROM items_state i
                LEFT JOIN event_consumption c ON i.event_id = c.event_id
                WHERE i.status IN ('unseen', 'seen') AND i.location = 'pantry'
                ORDER BY i.updated_at DESC
                """
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def get_ingredient_items(self) -> list[ItemState]:
        """Stardew-style cross-container crafting lookup across ingredient_box, dimension_vault & pantry/desk #ingredient stacks."""
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT i.*, COALESCE(c.seen_count, 0) AS seen_count
                FROM items_state i
                LEFT JOIN event_consumption c ON i.event_id = c.event_id
                WHERE i.status IN ('unseen', 'seen')
                  AND (
                    i.location = 'ingredient_box'
                    OR (i.location = 'dimension_vault' AND i.physical_props_json LIKE '%"ingredient:%' OR (i.location = 'dimension_vault' AND i.physical_props_json LIKE '%"category": "ingredient"%'))
                    OR (i.location IN ('pantry', 'desk') AND i.physical_props_json LIKE '%#ingredient%')
                  )
                ORDER BY i.updated_at DESC
                """
            ).fetchall()
            out: list[ItemState] = []
            for r in rows:
                it = self._row_to_item(r)
                if it.namespace_id.startswith("curio:"):
                    continue
                out.append(it)
            return out

    # ------------------------------------------------------------------
    # Unified Sandbox Storage & Codex Primitives (v0.22.0)
    # ------------------------------------------------------------------

    def try_merge_item_stack(
        self,
        *,
        namespace_id: str,
        display_name: str,
        location: str,
        add_servings: int,
        max_stack: int = 99,
        sender_name: str = "",
        sender_id: str = "",
        item_key: str = "",
        candidate_stack_hash: str = "",
        now: float | None = None,
    ) -> str:
        """Merge servings into an existing active non-stale stack matching namespace_id + display_name + location."""
        now_ts = float(now if now is not None else time.time())
        qty = max(1, int(add_servings))
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT * FROM items_state
                WHERE status IN ('unseen', 'seen') AND location = ?
                ORDER BY updated_at DESC
                """,
                (location,),
            ).fetchall()
            target_row: sqlite3.Row | None = None
            target_props: dict[str, Any] = {}
            for r in rows:
                props = json.loads(r["physical_props_json"] or "{}")
                if not isinstance(props, dict):
                    continue
                it_obj = self._row_to_item(r)
                same_ns = it_obj.namespace_id == namespace_id
                same_name = str(r["display_name"] or "").strip() == display_name.strip()
                if not (same_ns and same_name):
                    continue
                if candidate_stack_hash and str(r["stack_hash"] or ""):
                    # MC component stacking rule: merge only identical `(item_id, stack_hash)`
                    if str(r["stack_hash"] or "") != candidate_stack_hash:
                        continue
                rem = int(props.get("servings_remaining", props.get("servings_total", 1)) or 1)
                if rem + qty <= max_stack:
                    target_row = r
                    target_props = props
                    break
            if target_row is None:
                return ""
            conn.execute("BEGIN IMMEDIATE;")
            try:
                old_tot = max(1, int(target_props.get("servings_total", 1) or 1))
                old_rem = int(target_props.get("servings_remaining", old_tot) or old_tot)
                target_props["servings_total"] = max(old_tot, old_rem + qty)
                target_props["servings_remaining"] = old_rem + qty
                # Provenance tracked in `item_provenance` batches (never string concat like ` / +name`)
                stack_uid = str(target_row["item_id"])
                src_umo = str(target_row["source_scope"] or "")
                self.component_bridge().add_provenance_batch_conn(
                    conn,
                    stack_uid=stack_uid,
                    origin_actor_id=str(sender_id or target_row["sender_id"] or ""),
                    origin_name=str(sender_name or target_row["sender_name"] or ""),
                    origin_kind="gift",
                    source_umo=src_umo,
                    received_at=now_ts,
                    qty=qty,
                )
                target_props["provenance"] = self.component_bridge().format_provenance_conn(conn, stack_uid, sender_name or "朋友")
                st_m = self.component_bridge().stack_from_row(target_row).with_count(int(target_props["servings_remaining"]))
                conn.execute(
                    """
                    UPDATE items_state
                    SET physical_props_json = ?, stack_json = ?, stack_hash = ?, updated_at = ?
                    WHERE event_id = ?
                    """,
                    (json.dumps(target_props, ensure_ascii=False), json.dumps(st_m.to_dict(), ensure_ascii=False), st_m.stack_hash(), now_ts, target_row["event_id"]),
                )
                conn.execute("COMMIT;")
                return str(target_row["event_id"])
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def move_item_location(self, event_id: str, new_location: str, *, now: float | None = None) -> bool:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    """
                    UPDATE items_state
                    SET location = ?, status = CASE WHEN status = 'placed' THEN 'seen' ELSE status END, updated_at = ?
                    WHERE event_id = ? AND status IN ('unseen', 'seen', 'stale', 'placed')
                    """,
                    (new_location, now_ts, event_id),
                )
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def list_trash_bin(self) -> list[dict[str, Any]]:
        raw = self.get_runtime_meta("trash_bin_json", "")
        if not raw:
            return []
        try:
            arr = json.loads(raw)
            return [x for x in arr if isinstance(x, dict)][:5] if isinstance(arr, list) else []
        except Exception:
            return []

    def move_item_to_trash(self, event_id: str, *, reason: str = "", now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM items_state WHERE event_id = ?", (event_id,)).fetchone()
            if row is None:
                return False, ""
            prev_loc = str(row["location"] or "desk")
            prev_status = str(row["status"] or "seen")
            if prev_status in {"consumed", "archived"} and prev_loc == "archived":
                return False, ""
            d_name = str(row["display_name"] or "")
            props = json.loads(row["physical_props_json"] or "{}")
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "UPDATE items_state SET status = 'trashed', location = 'trash', placed_slot = '', updated_at = ? WHERE event_id = ?",
                    (now_ts, event_id),
                )
                conn.execute(
                    "UPDATE event_consumption SET status = 'consumed', consumed_at = ?, consumed_action = 'trashed', note = ? WHERE event_id = ?",
                    (now_ts, reason[:100], event_id),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            bin_items = self.list_trash_bin()
            st_trash = self.component_bridge().stack_from_row(row)
            props["provenance"] = str(props.get("provenance") or "")
            entry = {
                "event_id": event_id,
                "display_name": d_name,
                "stack_snapshot": json.dumps(st_trash.to_dict(), ensure_ascii=False),
                "physical_props_snapshot": json.dumps(props, ensure_ascii=False),
                "namespace_id": str(props.get("namespace_id") or ""),
                "prev_location": prev_loc if prev_loc != "trash" else "desk",
                "prev_status": prev_status if prev_status not in {"trashed", "consumed"} else "seen",
                "reason": reason[:80],
                "trashed_at": now_ts,
            }
            updated_bin = [entry, *[x for x in bin_items if x.get("event_id") != event_id]]
            try:
                self.component_bridge().reconcile_auras(now=now_ts)
            except Exception:
                pass
            # Auto-archive items pushed beyond 5-slot Undo buffer
            for evicted in updated_bin[5:]:
                self._archive_trashed_event(str(evicted.get("event_id") or ""), now_ts)
            self.set_runtime_meta("trash_bin_json", json.dumps(updated_bin[:5], ensure_ascii=False))
            return True, d_name

    def _archive_trashed_event(self, event_id: str, now_ts: float) -> None:
        if not event_id:
            return
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "UPDATE items_state SET status='consumed', location='archived', updated_at=? WHERE event_id=? AND status='trashed'",
                (now_ts, event_id),
            )
            conn.execute("COMMIT;")

    def restore_item_from_trash(self, event_id: str, *, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        bin_items = self.list_trash_bin()
        match = next((x for x in bin_items if x.get("event_id") == event_id), None)
        if match is None:
            return False, "垃圾桶里没找到可撤销恢复的物品。"
        prev_loc = str(match.get("prev_location") or "desk")
        prev_st = str(match.get("prev_status") or "seen")
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if match.get("stack_snapshot"):
                    from .item_components import ItemStack as _IStack
                    st_snap = _IStack.from_dict(json.loads(match["stack_snapshot"]))
                    props_snap = json.loads(match.get("physical_props_snapshot") or "{}")
                    if not isinstance(props_snap, dict) or not props_snap:
                        props_snap = json.loads(self._connect().execute("SELECT physical_props_json FROM items_state WHERE event_id=?", (event_id,)).fetchone()[0] or "{}")
                    rem_snap = max(1, int(props_snap.get("servings_remaining", st_snap.count) or st_snap.count))
                    st_snap = st_snap.with_count(rem_snap)
                    props_snap["servings_remaining"] = rem_snap
                    ps_snap = str(st_snap.get("ihh:placed_slot", "") or "") if prev_loc not in {"dimension_vault", "pantry", "trash", "archived"} else ""
                    cur = conn.execute(
                        "UPDATE items_state SET status=?, location=?, physical_props_json=?, stack_json=?, stack_hash=?, placed_slot=?, updated_at=? WHERE event_id=?",
                        (prev_st, prev_loc, json.dumps(props_snap, ensure_ascii=False), json.dumps(st_snap.to_dict(), ensure_ascii=False), st_snap.stack_hash(), ps_snap, now_ts, event_id),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE items_state SET status=?, location=?, updated_at=? WHERE event_id=?",
                        (prev_st, prev_loc, now_ts, event_id),
                    )
                conn.execute("COMMIT;")
                if cur.rowcount <= 0:
                    return False, "原物品记录已不存在。"
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        try:
            self.component_bridge().reconcile_auras(now=now_ts)
        except Exception:
            pass
        kept = [x for x in bin_items if x.get("event_id") != event_id]
        self.set_runtime_meta("trash_bin_json", json.dumps(kept, ensure_ascii=False))
        return True, f"已从垃圾桶撤回「{match.get('display_name', event_id)}」至 {prev_loc}。"

    def purge_trash_bin(self) -> int:
        now_ts = time.time()
        bin_items = self.list_trash_bin()
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "UPDATE items_state SET status='consumed', location='archived', updated_at=? WHERE status='trashed' OR location='trash'",
                    (now_ts,),
                )
                conn.execute("COMMIT;")
                cnt = max(len(bin_items), int(cur.rowcount or 0))
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        self.set_runtime_meta("trash_bin_json", "[]")
        return cnt

    def record_item_codex(
        self,
        *,
        namespace_id: str,
        display_name: str,
        tags: list[str] | None = None,
        sender_id: str = "",
        sender_name: str = "",
        received_delta: int = 0,
        consumed_delta: int = 0,
        preference_tag: str = "",
        now: float | None = None,
    ) -> None:
        ns = (namespace_id or "").strip()
        if not ns:
            return
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute("SELECT * FROM item_codex WHERE namespace_id = ?", (ns,)).fetchone()
                if row is None:
                    default_pref = "curio" if ns.startswith("curio:") else (preference_tag or "normal")
                    conn.execute(
                        """
                        INSERT INTO item_codex
                        (namespace_id, display_name, tags_json, total_received, total_consumed,
                         top_sender_id, top_sender_name, preference_tag, last_seen_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ns,
                            display_name[:32],
                            json.dumps(tags or [], ensure_ascii=False),
                            max(0, int(received_delta)),
                            max(0, int(consumed_delta)),
                            sender_id,
                            sender_name,
                            default_pref,
                            now_ts,
                        ),
                    )
                else:
                    old_tags = json.loads(row["tags_json"] or "[]")
                    merged_tags = list(dict.fromkeys([*old_tags, *(tags or [])]))[:12]
                    tot_rec = int(row["total_received"] or 0) + max(0, int(received_delta))
                    tot_con = int(row["total_consumed"] or 0) + max(0, int(consumed_delta))
                    pref = preference_tag or str(row["preference_tag"] or "normal")
                    top_id = sender_id or str(row["top_sender_id"] or "")
                    top_nm = sender_name or str(row["top_sender_name"] or "")
                    conn.execute(
                        """
                        UPDATE item_codex
                        SET display_name=?, tags_json=?, total_received=?, total_consumed=?,
                            top_sender_id=?, top_sender_name=?, preference_tag=?, last_seen_at=?
                        WHERE namespace_id=?
                        """,
                        (
                            display_name[:32] or str(row["display_name"]),
                            json.dumps(merged_tags, ensure_ascii=False),
                            tot_rec,
                            tot_con,
                            top_id,
                            top_nm,
                            pref,
                            now_ts,
                            ns,
                        ),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def list_item_codex(self, limit: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM item_codex ORDER BY total_received DESC, last_seen_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "namespace_id": str(r["namespace_id"]),
                        "display_name": str(r["display_name"]),
                        "tags": json.loads(r["tags_json"] or "[]"),
                        "total_received": int(r["total_received"] or 0),
                        "total_consumed": int(r["total_consumed"] or 0),
                        "top_sender_id": str(r["top_sender_id"] or ""),
                        "top_sender_name": str(r["top_sender_name"] or ""),
                        "preference_tag": str(r["preference_tag"] or "normal"),
                        "last_seen_at": float(r["last_seen_at"] or 0.0),
                    }
                )
            return out

    def set_item_codex_preference(self, namespace_id: str, preference_tag: str) -> bool:
        pref = (preference_tag or "normal").strip().lower()
        if pref not in {"favorite", "liked", "normal", "curio", "disliked"}:
            return False
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "UPDATE item_codex SET preference_tag = ? WHERE namespace_id = ?",
                    (pref, namespace_id),
                )
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def deduct_ingredient_allocations(
        self,
        allocations: list[tuple[str, int]],
        *,
        craft_note: str = "",
        now: float | None = None,
    ) -> bool:
        """Atomically deduct ingredient servings during crafting."""
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for eid, qty in allocations:
                    need = max(1, int(qty))
                    row = conn.execute(
                        "SELECT * FROM items_state WHERE event_id = ? AND status IN ('unseen', 'seen')",
                        (eid,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK;")
                        return False
                    props = json.loads(row["physical_props_json"] or "{}")
                    if not isinstance(props, dict):
                        props = {}
                    tot = max(1, int(props.get("servings_total", 1) or 1))
                    rem = int(props.get("servings_remaining", tot) or tot)
                    if rem < need:
                        conn.execute("ROLLBACK;")
                        return False
                    new_rem = rem - need
                    props["servings_total"] = tot
                    props["servings_remaining"] = new_rem
                    props["last_consumed_at"] = now_ts
                    if new_rem > 0:
                        conn.execute(
                            "UPDATE items_state SET status='seen', physical_props_json=?, updated_at=? WHERE event_id=?",
                            (json.dumps(props, ensure_ascii=False), now_ts, eid),
                        )
                        conn.execute(
                            "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='craft_portion', note=? WHERE event_id=?",
                            (now_ts, craft_note, eid),
                        )
                    else:
                        conn.execute(
                            "UPDATE items_state SET status='consumed', location='archived', physical_props_json=?, updated_at=? WHERE event_id=?",
                            (json.dumps(props, ensure_ascii=False), now_ts, eid),
                        )
                        conn.execute(
                            "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='craft_used', note=? WHERE event_id=?",
                            (now_ts, craft_note, eid),
                        )
                conn.execute("COMMIT;")
                return True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_craft_recipes(self) -> list[CraftRecipe]:
        defaults = default_recipes()
        raw = self.get_runtime_meta("craft_recipes_json", "")
        if not raw:
            return defaults
        try:
            arr = json.loads(raw)
            if isinstance(arr, list) and arr:
                saved = [CraftRecipe.from_dict(x) for x in arr if isinstance(x, dict)]
                saved_ids = {r.recipe_id for r in saved}
                for dr in defaults:
                    if dr.recipe_id not in saved_ids:
                        saved.append(dr)
                return saved
        except Exception:
            pass
        return defaults

    def save_craft_recipes(self, recipes: list[CraftRecipe]) -> None:
        self.set_runtime_meta(
            "craft_recipes_json",
            json.dumps([r.to_dict() for r in recipes], ensure_ascii=False),
        )

    def upsert_craft_recipe(self, recipe: CraftRecipe) -> list[CraftRecipe]:
        recipes = self.get_craft_recipes()
        found = False
        for i, r in enumerate(recipes):
            if r.recipe_id == recipe.recipe_id:
                recipes[i] = recipe
                found = True
                break
        if not found:
            recipes.append(recipe)
        self.save_craft_recipes(recipes)
        return recipes

    def delete_craft_recipe(self, recipe_id: str) -> bool:
        recipes = self.get_craft_recipes()
        kept = [r for r in recipes if r.recipe_id != recipe_id or not r.is_custom]
        if len(kept) == len(recipes):
            return False
        self.save_craft_recipes(kept)
        return True

    def record_crafted_artifact(
        self,
        *,
        display_name: str,
        craft_kind: str,
        servings: int,
        storable: bool,
        location: str,
        provenance: str,
        tags: list[str] | None = None,
        craft_image_path: str = "",
        item_profile: ItemProfile | None = None,
        now: float | None = None,
    ) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        eid = make_id("craft")
        is_decor = craft_kind == "decor"
        ev = SpaceEvent(
            event_id=eid,
            ts=now_ts,
            kind="self",
            actor_id="self",
            actor_name="星澜",
            source_umo="space:craft",
            trust_tier="self",
            item_key=make_id("citem")[:16],
            display_name=display_name,
            payload={"raw_text": f"[自主合成] {display_name}", "craft_kind": craft_kind},
            idempotency_key=f"craft:{eid}",
        )
        props: dict[str, Any] = {
            "category": craft_kind,
            "portion": "multi" if servings > 1 else "standard",
            "servings_total": max(1, servings),
            "servings_remaining": max(1, servings),
            "storable": storable,
            "provenance": provenance,
            "sensory": f"星澜亲手制作的{display_name}",
            "freshness_half_life_sec": 14 * 86400 if storable else 7200,
        }
        if tags:
            props["tags"] = tags
        if craft_image_path:
            props["craft_image_path"] = craft_image_path
        if item_profile is not None:
            props["item_profile"] = item_profile.to_dict()
        if craft_kind in {"food", "drink"}:
            props["temp"] = "warm" if not storable else "none"

        aff = (
            ["place", "inspect"]
            if (is_decor or (item_profile is not None and item_profile.inedible))
            else (["drink", "store_pantry"] if craft_kind == "drink" else ["eat", "store_pantry"])
        )
        ok, real_eid = self.record_space_event(
            ev,
            create_item={
                "physical_props": props,
                "affordances": aff,
                "location": location,
            },
        )
        if ok and is_decor:
            self.consume_event(
                real_eid,
                action="place",
                new_location=location if location in PLACEABLE_SURFACES else "windowsill",
                note="自主合成后直接摆在空间角落",
                now=now_ts,
            )
        elif ok:
            # Mark event_consumption as settled so crafted food doesn't sit in 'unread mail'
            with self._lock:
                conn = self._connect()
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='crafted' WHERE event_id=?",
                    (now_ts, real_eid),
                )
                conn.execute("COMMIT;")
        return ok, real_eid

    def attach_craft_image(self, event_id: str, image_path: str) -> bool:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT physical_props_json FROM items_state WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False
                props = json.loads(row["physical_props_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
                props["craft_image_path"] = image_path
                conn.execute(
                    "UPDATE items_state SET physical_props_json = ?, updated_at = ? WHERE event_id = ?",
                    (json.dumps(props, ensure_ascii=False), time.time(), event_id),
                )
                conn.execute("COMMIT;")
                return True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def count_active_servings(self, *, item_key: str = "", display_name: str = "") -> int:
        total = 0
        key_l = (item_key or "").strip().lower()
        name_l = (display_name or "").strip().lower()
        for it in self.get_active_items():
            if key_l and it.item_key.lower() == key_l:
                total += it.servings_remaining
            elif name_l and it.display_name.lower() == name_l:
                total += it.servings_remaining
        return total

    # ------------------------------------------------------------------
    # Home Space State (v0.10.0)
    # ------------------------------------------------------------------

    def get_home_state(self) -> HomeState:
        raw = self.get_runtime_meta("home_state_json", "")
        return HomeState.from_json(raw)

    def save_home_state(self, home: HomeState) -> None:
        self.set_runtime_meta("home_state_json", home.to_json())

    def get_effective_weather(self, config: Any = None, *, now: float | None = None) -> WeatherSnapshot:
        """
        Return cached Open-Meteo weather when configured & fresh (<= 60 min),
        otherwise run deterministic seasonal/diurnal climate simulation.
        """
        now_ts = float(now if now is not None else time.time())
        mode = str((config or {}).get("weather_mode", "auto") or "auto") if isinstance(config, dict) else "auto"
        city = str((config or {}).get("weather_city", "") or "").strip() if isinstance(config, dict) else ""
        lat = float((config or {}).get("weather_lat", 0.0) or 0.0) if isinstance(config, dict) else 0.0
        lon = float((config or {}).get("weather_lon", 0.0) or 0.0) if isinstance(config, dict) else 0.0
        if mode != "pure_sim" and (city or (lat != 0.0 and lon != 0.0)):
            raw = self.get_runtime_meta("weather_cache_json", "")
            if raw:
                try:
                    snap = WeatherSnapshot.from_dict(json.loads(raw))
                    if snap.source == "open_meteo" and (now_ts - snap.updated_at) <= 3600.0:
                        return snap
                except Exception:
                    pass
        return simulate_seasonal_weather(now=now_ts)

    def save_weather_cache(self, snap: WeatherSnapshot, geo_cache: dict[str, Any] | None = None) -> None:
        self.set_runtime_meta("weather_cache_json", json.dumps(snap.to_dict(), ensure_ascii=False))
        if geo_cache is not None:
            self.set_runtime_meta("weather_geo_cache_json", json.dumps(geo_cache, ensure_ascii=False))

    def get_weather_geo_cache(self) -> dict[str, Any]:
        raw = self.get_runtime_meta("weather_geo_cache_json", "{}")
        try:
            d = json.loads(raw or "{}")
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def advance_home_state(
        self, *, now: float | None = None, weather_snap: WeatherSnapshot | None = None, config: Any = None
    ) -> HomeState:
        now_ts = float(now if now is not None else time.time())
        prev = self.get_home_state()
        bio = self.get_biorhythm_state()
        phys = self.get_physiology()
        outfit = self.get_wardrobe_state().current_outfit()
        ws = weather_snap or self.get_effective_weather(config, now=now_ts)
        nxt = HomeSpaceEngine.advance(
            prev,
            now=now_ts,
            bio=bio,
            phys=phys,
            weather_snap=ws,
            outfit_clo=float(getattr(outfit, "thermal_clo", 0.65) or 0.65),
            outfit_waterproof=bool(getattr(outfit, "waterproof", False)),
        )
        self.save_home_state(nxt)
        return nxt

    def add_home_clutter(self, label: str, *, now: float | None = None) -> HomeState:
        now_ts = float(now if now is not None else time.time())
        prev = self.get_home_state()
        nxt = HomeSpaceEngine.add_clutter(prev, label, now=now_ts)
        self.save_home_state(nxt)
        return nxt

    def tidy_home(self, *, now: float | None = None) -> tuple[HomeState, list[str]]:
        now_ts = float(now if now is not None else time.time())
        prev = self.get_home_state()
        nxt, cleared = HomeSpaceEngine.tidy(prev, now=now_ts)
        self.save_home_state(nxt)
        return nxt, cleared

    # ------------------------------------------------------------------
    # Wardrobe State (v0.11.0)
    # ------------------------------------------------------------------

    def get_wardrobe_state(self) -> WardrobeState:
        raw = self.get_runtime_meta("wardrobe_state_json", "")
        return WardrobeState.from_json(raw)

    def save_wardrobe_state(self, wardrobe: WardrobeState) -> None:
        self.set_runtime_meta("wardrobe_state_json", wardrobe.to_json())

    def advance_wardrobe_state(
        self, *, now: float | None = None, weather_snap: WeatherSnapshot | None = None, config: Any = None
    ) -> WardrobeState:
        now_ts = float(now if now is not None else time.time())
        prev = self.get_wardrobe_state()
        bio = self.get_biorhythm_state()
        home = self.get_home_state()
        ws = weather_snap or self.get_effective_weather(config, now=now_ts)
        nxt = WardrobeEngine.advance(prev, now=now_ts, bio=bio, weather_snap=ws, home=home)
        if nxt is not prev or not self.get_runtime_meta("wardrobe_state_json", ""):
            self.save_wardrobe_state(nxt)
        return nxt

    def change_wardrobe_outfit(
        self,
        outfit_query: str,
        *,
        pin_hours: float = 6.0,
        now: float | None = None,
    ) -> tuple[bool, str, OutfitPreset | None]:
        now_ts = float(now if now is not None else time.time())
        q = (outfit_query or "").strip().lower()
        w = self.get_wardrobe_state()
        matched: OutfitPreset | None = None
        for o in w.outfits:
            if not o.unlocked:
                continue
            if q == o.outfit_id.lower() or q == o.name.lower() or q in o.name.lower():
                matched = o
                break
        if matched is None:
            avail = "、".join(o.name for o in w.outfits if o.unlocked)
            return False, f"衣柜里没有找到「{outfit_query}」，目前可穿：{avail}", None
        w.current_outfit_id = matched.outfit_id
        w.last_changed_at = now_ts
        w.manual_pin_until = now_ts + max(0.0, pin_hours) * 3600.0
        self.save_wardrobe_state(w)
        return True, f"已换上「{matched.name}」：{matched.description_zh or matched.outfit_prompt[:48]}", matched

    def add_wardrobe_outfit(self, outfit: OutfitPreset) -> WardrobeState:
        w = self.get_wardrobe_state()
        replaced = False
        for i, existing in enumerate(w.outfits):
            if existing.outfit_id == outfit.outfit_id or existing.name == outfit.name:
                w.outfits[i] = outfit
                replaced = True
                break
        if not replaced:
            w.outfits.append(outfit)
        self.save_wardrobe_state(w)
        return w

    def remove_wardrobe_outfit(self, outfit_id: str) -> bool:
        if outfit_id == "default_star_sea":
            return False
        w = self.get_wardrobe_state()
        before = len(w.outfits)
        w.outfits = [o for o in w.outfits if o.outfit_id != outfit_id]
        if len(w.outfits) == before:
            return False
        if w.current_outfit_id == outfit_id:
            w.current_outfit_id = w.outfits[0].outfit_id if w.outfits else "default_star_sea"
        self.save_wardrobe_state(w)
        return True

    def record_wardrobe_photo(self, photo_meta: dict[str, Any]) -> WardrobeState:
        w = self.get_wardrobe_state()
        new_path = str(photo_meta.get("path") or "").strip()
        deduped = [
            ph for ph in w.recent_photos
            if not new_path or str(ph.get("path") or "").strip() != new_path
        ]
        w.recent_photos = [photo_meta, *deduped][:12]
        self.save_wardrobe_state(w)
        return w

    def delete_wardrobe_photo(self, path_or_index: str) -> bool:
        w = self.get_wardrobe_state()
        key = (path_or_index or "").strip()
        if not key:
            return False
        kept = [ph for ph in w.recent_photos if str(ph.get("path") or "") != key]
        if len(kept) == len(w.recent_photos) and key.isdigit():
            idx = int(key)
            if 0 <= idx < len(w.recent_photos):
                kept = [ph for i, ph in enumerate(w.recent_photos) if i != idx]
        if len(kept) == len(w.recent_photos):
            return False
        w.recent_photos = kept
        self.save_wardrobe_state(w)
        return True

    # ------------------------------------------------------------------
    # Supply Schedules CRUD (v0.10.0)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_supply_rule(r: sqlite3.Row) -> SupplyRule:
        return SupplyRule(
            rule_id=str(r["rule_id"]),
            title=str(r["title"]),
            trigger_type=str(r["trigger_type"]),
            trigger_value=str(r["trigger_value"]),
            kind=str(r["kind"]),
            item_key=str(r["item_key"]),
            display_name=str(r["display_name"]),
            servings=int(r["servings"] or 1),
            storable=bool(int(r["storable"] or 0)),
            location=str(r["location"] or "desk"),
            max_stock=int(r["max_stock"] or 4),
            sender_name=str(r["sender_name"] or "空间小补给"),
            note=str(r["note"] or ""),
            enabled=bool(int(r["enabled"] or 0)),
            last_fired_date=str(r["last_fired_date"] or ""),
            last_fired_at=float(r["last_fired_at"] or 0.0),
            created_at=float(r["created_at"] or 0.0),
        )

    def create_supply_rule(self, rule: SupplyRule) -> SupplyRule:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO supply_schedules
                    (rule_id, title, trigger_type, trigger_value, kind, item_key, display_name,
                     servings, storable, location, max_stock, sender_name, note, enabled,
                     last_fired_date, last_fired_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule.rule_id,
                        rule.title,
                        rule.trigger_type,
                        rule.trigger_value,
                        rule.kind,
                        rule.item_key,
                        rule.display_name,
                        max(1, int(rule.servings)),
                        1 if rule.storable else 0,
                        rule.location,
                        max(1, int(rule.max_stock)),
                        rule.sender_name,
                        rule.note,
                        1 if rule.enabled else 0,
                        rule.last_fired_date,
                        rule.last_fired_at,
                        rule.created_at or time.time(),
                    ),
                )
                conn.execute("COMMIT;")
                return rule
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def list_supply_rules(self, *, enabled_only: bool = False) -> list[SupplyRule]:
        with self._lock:
            conn = self._connect()
            q = "SELECT * FROM supply_schedules"
            if enabled_only:
                q += " WHERE enabled = 1"
            q += " ORDER BY created_at ASC"
            return [self._row_to_supply_rule(r) for r in conn.execute(q).fetchall()]

    def get_supply_rule(self, rule_id: str) -> SupplyRule | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM supply_schedules WHERE rule_id = ?", (rule_id,)
            ).fetchone()
            return self._row_to_supply_rule(row) if row is not None else None

    def set_supply_rule_enabled(self, rule_id: str, enabled: bool) -> bool:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "UPDATE supply_schedules SET enabled = ? WHERE rule_id = ?",
                    (1 if enabled else 0, rule_id),
                )
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def delete_supply_rule(self, rule_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute("DELETE FROM supply_schedules WHERE rule_id = ?", (rule_id,))
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def mark_supply_rule_fired(self, rule_id: str, *, date_key: str, fired_at: float) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "UPDATE supply_schedules SET last_fired_date = ?, last_fired_at = ? WHERE rule_id = ?",
                    (date_key, fired_at, rule_id),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_unconsumed_events(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT e.*, c.status AS consumption_status, c.seen_count
                FROM space_events e
                JOIN event_consumption c ON e.event_id = c.event_id
                LEFT JOIN items_state i ON e.event_id = i.event_id
                WHERE c.status IN ('unseen', 'seen_in_prompt')
                  AND e.kind != 'act'
                  AND COALESCE(i.location, 'desk') != 'ingredient_box'
                  AND NOT (e.source_umo = 'space:supply' AND COALESCE(i.location, '') IN ('pantry', 'ingredient_box', 'dimension_vault'))
                ORDER BY e.ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "event_id": str(r["event_id"]),
                    "ts": float(r["ts"]),
                    "kind": str(r["kind"]),
                    "actor_id": str(r["actor_id"]),
                    "actor_name": str(r["actor_name"]),
                    "source_umo": str(r["source_umo"]),
                    "trust_tier": str(r["trust_tier"]),
                    "item_key": str(r["item_key"]),
                    "display_name": str(r["display_name"]),
                    "payload": json.loads(r["payload_json"] or "{}"),
                    "consumption_status": str(r["consumption_status"]),
                    "seen_count": int(r["seen_count"]),
                }
                for r in rows
            ]

    def get_thought_pool(self, limit: int = 20, *, now: float | None = None) -> list[dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT * FROM thought_pool
                WHERE status = 'active'
                  AND (ttl_at IS NULL OR ttl_at > ?)
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (now_ts, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def expire_stale_thoughts(self, *, now: float | None = None) -> int:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "UPDATE thought_pool SET status='expired', updated_at=? WHERE status='active' AND ttl_at IS NOT NULL AND ttl_at <= ?",
                    (now_ts, now_ts),
                )
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def has_thought_for_source_event(self, source_event_id: str) -> bool:
        seid = (source_event_id or "").strip()
        if not seid:
            return False
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT 1 FROM thought_pool WHERE source_event_id = ? LIMIT 1",
                (seid,),
            ).fetchone()
            return row is not None

    def get_relation_bond(self, actor_id: str) -> RelationshipBond | None:
        if not actor_id:
            return None
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM relation_evidence WHERE actor_id = ?", (actor_id,)
            ).fetchone()
            return self._row_to_bond(row) if row is not None else None

    def get_relation(self, actor_id: str) -> dict[str, Any] | None:
        bond = self.get_relation_bond(actor_id)
        return bond.to_legacy_dict() if bond is not None else None

    def get_all_relations(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM relation_evidence ORDER BY last_seen_at DESC"
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for row in rows:
                b = self._row_to_bond(row)
                out[b.actor_id] = {
                    "阶段": b.stage,
                    "峰值阶段": b.peak_stage,
                    "好感": b.affection_evidence,
                    "交互": b.interact_count,
                    "投喂": b.feed_count,
                    "判过": b.judged_count,
                    "称呼": b.display_name,
                    "别名": b.aliases,
                    "类别": b.category,
                    "归属": b.attribution,
                    "上次": b.last_seen_ms,
                    "关系轴": b.axes_dict(),
                    "关系弧": b.bond_arc,
                    "关系弧说明": b.arc_reason,
                    "保底阶段": b.pinned_min_stage,
                    "主观标签": b.relationship_label,
                    "印象笔记": b.note,
                }
            return out

    def update_relation_after_appraisal(
        self,
        actor_id: str,
        appraisal: AppraisalResult,
        ev: TurnEvidence,
        *,
        now: float | None = None,
        verified_loop_resolution: bool = False,
    ) -> RelationshipBond | None:
        if not actor_id:
            return None
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT * FROM relation_evidence WHERE actor_id = ?", (actor_id,)
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    return None
                bond = self._row_to_bond(row)
                RelationshipEngine.apply_turn_appraisal(bond, appraisal=appraisal, ev=ev, now=now_ts, verified_loop_resolution=verified_loop_resolution)
                self._save_bond_locked(conn, bond)
                conn.execute("COMMIT;")
                return bond
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def record_relation_game_or_craft(
        self,
        actor_id: str,
        *,
        kind: str = "game_play",
        now: float | None = None,
    ) -> None:
        if not actor_id:
            return
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT * FROM relation_evidence WHERE actor_id = ?", (actor_id,)
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    return
                bond = self._row_to_bond(row)
                RelationshipEngine.apply_interaction_event(bond, kind=kind, now=now_ts)
                self._save_bond_locked(conn, bond)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def calibrate_relation(
        self,
        actor_id: str,
        *,
        pinned_min_stage: str | None = None,
        relationship_label: str | None = None,
        note: str | None = None,
        axes_override: dict[str, float] | None = None,
        reset_arc: bool = False,
        now: float | None = None,
    ) -> tuple[bool, RelationshipBond | None]:
        if not actor_id:
            return False, None
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT * FROM relation_evidence WHERE actor_id = ?", (actor_id,)
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False, None
                bond = self._row_to_bond(row)
                if pinned_min_stage is not None:
                    ps = pinned_min_stage.strip()
                    if ps == "" or ps in {"初见", "相识", "熟人", "挚友", "偏爱"}:
                        bond.pinned_min_stage = ps
                if relationship_label is not None:
                    bond.relationship_label = relationship_label.strip()[:30]
                if note is not None:
                    bond.note = note.strip()[:120]
                if isinstance(axes_override, dict):
                    if "familiarity" in axes_override:
                        bond.familiarity = max(0.0, min(1.0, float(axes_override["familiarity"])))
                    if "warmth" in axes_override:
                        bond.warmth = max(0.0, min(1.0, float(axes_override["warmth"])))
                    if "trust" in axes_override:
                        bond.trust = max(0.0, min(1.0, float(axes_override["trust"])))
                    if "playfulness" in axes_override:
                        bond.playfulness = max(0.0, min(1.0, float(axes_override["playfulness"])))
                if reset_arc:
                    bond.bond_arc = "steady"
                    bond.arc_reason = ""
                    bond.repair_progress = 0
                    bond.arc_updated_at = now_ts
                bond.stage, bond.peak_stage = RelationshipEngine.compute_stage(bond)
                self._save_bond_locked(conn, bond)
                conn.execute("COMMIT;")
                return True, bond
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def apply_relation_decay_all(self, *, now: float | None = None) -> int:
        now_ts = float(now if now is not None else time.time())
        blackouts = self.list_blackout_windows(limit=30, since_ts=now_ts - 35 * 86400.0)
        changed = 0
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute("SELECT * FROM relation_evidence").fetchall()
                for row in rows:
                    bond = self._row_to_bond(row)
                    if RelationshipEngine.advance_decay(bond, now=now_ts, blackout_windows=blackouts):
                        self._save_bond_locked(conn, bond)
                        changed += 1
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return changed

    # ------------------------------------------------------------------
    # CAS State Commit & Runtime Meta
    # ------------------------------------------------------------------

    def commit_affect_cas(
        self,
        *,
        run_id: str,
        umo: str,
        turn_seq: int,
        base_state_version: int,
        evidence_mode: str,
        new_snapshot: CommittedSnapshot,
        audit_payload: dict[str, Any],
        max_stale_age_sec: float = 120.0,
        task_started_at: float = 0.0,
        strict_version: bool = False,
    ) -> tuple[bool, int, str]:
        """Strictly ordered CAS commit for asynchronous post-turn updates."""
        now = time.time()
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT state_version, last_committed_turn_seq, updated_at, committed_snapshot_json FROM affect_state WHERE id = 1"
                ).fetchone()
                cur_ver = int(row["state_version"])
                last_global_seq = int(row["last_committed_turn_seq"])
                last_umo_row = conn.execute(
                    "SELECT COALESCE(MAX(turn_seq), 0) AS mseq FROM affect_audit WHERE umo = ? AND accepted = 1",
                    (umo,),
                ).fetchone()
                last_umo_seq = int(last_umo_row["mseq"]) if last_umo_row is not None else 0

                reject_reason = ""
                version_mismatch = bool(base_state_version and int(base_state_version) != cur_ver)
                ref_started = float(task_started_at or 0.0) or float(new_snapshot.updated_at or 0.0)
                if turn_seq <= last_umo_seq:
                    reject_reason = f"stale_turn_seq:{turn_seq}<={last_umo_seq}"
                elif ref_started and (now - ref_started) > max_stale_age_sec:
                    reject_reason = "expired_async_task"
                elif strict_version and version_mismatch:
                    reject_reason = f"stale_state_version:{base_state_version}!={cur_ver}"

                if reject_reason:
                    conn.execute(
                        """
                        INSERT INTO affect_audit
                        (ts, run_id, umo, turn_seq, base_state_version, accepted, reject_reason, evidence_mode, payload_json)
                        VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
                        """,
                        (
                            now,
                            run_id,
                            umo,
                            turn_seq,
                            base_state_version,
                            reject_reason,
                            evidence_mode,
                            json.dumps(audit_payload, ensure_ascii=False),
                        ),
                    )
                    conn.execute("COMMIT;")
                    return False, cur_ver, reject_reason

                if version_mismatch and not strict_version:
                    # Cross-UMO concurrent task completed with an older base snapshot:
                    # rebase-merge fields so one session's update never silently wipes another session's emotion fields!
                    cur_committed = CommittedSnapshot.from_json(str(row["committed_snapshot_json"] or ""))
                    merged = CommittedSnapshot.from_json(new_snapshot.to_json())
                    # Merge fast tensions per direction (keep higher level / fresher anchor)
                    ft: dict[str, Any] = {k: dict(v) for k, v in (cur_committed.fast_tensions or {}).items() if isinstance(v, dict)}
                    for k, v in (merged.fast_tensions or {}).items():
                        if not isinstance(v, dict):
                            continue
                        old_v = ft.get(k)
                        if not isinstance(old_v, dict) or float(v.get("level", 0) or 0) >= float(old_v.get("level", 0) or 0):
                            ft[k] = dict(v)
                    merged.fast_tensions = ft
                    sm_levels = dict((cur_committed.slow_mood or {}).get("levels") or {})
                    sm_vel = dict((cur_committed.slow_mood or {}).get("velocity") or {})
                    for k, v in ((merged.slow_mood or {}).get("levels") or {}).items():
                        try:
                            sm_levels[k] = max(float(sm_levels.get(k, 0.0)), float(v))
                        except Exception:
                            pass
                    merged.slow_mood = {**dict(merged.slow_mood or {}), "levels": sm_levels, "velocity": sm_vel}
                    # Union open loops by summary & debts by summary (keep max weight)
                    loops = list(cur_committed.open_loops or [])
                    seen_summaries = {str(x.get("summary") or "") for x in loops if isinstance(x, dict)}
                    for lp in (merged.open_loops or []):
                        if isinstance(lp, dict) and str(lp.get("summary") or "") not in seen_summaries:
                            loops.append(lp)
                            seen_summaries.add(str(lp.get("summary") or ""))
                    merged.open_loops = loops[:8]
                    debts = list(cur_committed.emotional_debt or [])
                    dmap = {str(d.get("summary") or ""): dict(d) for d in debts if isinstance(d, dict)}
                    for d in (merged.emotional_debt or []):
                        if isinstance(d, dict):
                            key = str(d.get("summary") or "")
                            if key not in dmap or float(d.get("weight", 0) or 0) >= float(dmap[key].get("weight", 0) or 0):
                                dmap[key] = dict(d)
                    merged.emotional_debt = list(dmap.values())[:5]
                    # Preserve baseline/dominant state monotonically
                    bm = dict(cur_committed.baseline_mood or {})
                    bm.update({k: v for k, v in (merged.baseline_mood or {}).items() if v is not None})
                    merged.baseline_mood = bm
                    if cur_committed.dominant_direction and merged.dominant_direction != cur_committed.dominant_direction:
                        merged.dominant_direction = cur_committed.dominant_direction
                        merged.dominant_since = cur_committed.dominant_since
                        merged.dominant_strength = cur_committed.dominant_strength
                    new_snapshot = merged
                    audit_payload = {**dict(audit_payload or {}), "rebase_merged": True}

                next_ver = cur_ver + 1
                next_seq_val = max(last_global_seq, turn_seq)
                new_snapshot.state_version = next_ver
                new_snapshot.last_committed_turn_seq = next_seq_val
                new_snapshot.updated_at = now
                conn.execute(
                    """
                    UPDATE affect_state
                    SET state_version=?, last_committed_turn_seq=?, fast_tensions_json=?,
                        slow_mood_json=?, open_loops_json=?, emotional_debt_json=?,
                        allostatic_drive=?, stance_hint=?, other_intent_tom=?,
                        committed_snapshot_json=?, updated_at=?
                    WHERE id = 1
                    """,
                    (
                        next_ver,
                        next_seq_val,
                        json.dumps(new_snapshot.fast_tensions, ensure_ascii=False),
                        json.dumps(new_snapshot.slow_mood, ensure_ascii=False),
                        json.dumps(new_snapshot.open_loops, ensure_ascii=False),
                        json.dumps(new_snapshot.emotional_debt, ensure_ascii=False),
                        new_snapshot.allostatic_drive,
                        new_snapshot.stance_hint,
                        new_snapshot.other_intent_tom,
                        new_snapshot.to_json(),
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO affect_audit
                    (ts, run_id, umo, turn_seq, base_state_version, accepted, reject_reason, evidence_mode, payload_json)
                    VALUES (?, ?, ?, ?, ?, 1, '', ?, ?)
                    """,
                    (
                        now,
                        run_id,
                        umo,
                        turn_seq,
                        base_state_version,
                        evidence_mode,
                        json.dumps(audit_payload, ensure_ascii=False),
                    ),
                )
                conn.execute("COMMIT;")
                return True, next_ver, ""
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def next_turn_seq(self) -> int:
        """Persistently allocate a monotonically increasing turn_seq across restarts."""
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT value FROM runtime_meta WHERE key = 'turn_seq_counter'"
                ).fetchone()
                cur = int(row["value"]) if row is not None else 0
                if cur == 0:
                    st_row = conn.execute(
                        "SELECT last_committed_turn_seq FROM affect_state WHERE id = 1"
                    ).fetchone()
                    if st_row is not None:
                        cur = max(cur, int(st_row["last_committed_turn_seq"] or 0))
                nxt = cur + 1
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('turn_seq_counter', ?)",
                    (str(nxt),),
                )
                conn.execute("COMMIT;")
                return nxt
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def insert_affect_episode(
        self,
        *,
        episode_id: str,
        ts: float,
        umo: str,
        actor_id: str,
        evidence_mode: str,
        cot_sha1: str,
        cot_chars: int,
        salient_concerns: list[dict[str, Any]],
        arousal_tier: str,
        ape_level: str,
        mention_policy: str,
        anchors: list[str],
        salience: float,
    ) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO affect_episodes
                    (episode_id, ts, umo, actor_id, evidence_mode, cot_sha1, cot_chars,
                     salient_concerns_json, arousal_tier, ape_level, mention_policy,
                     anchors_json, salience, last_accessed_at, archived)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        episode_id,
                        ts,
                        umo,
                        actor_id,
                        evidence_mode,
                        cot_sha1,
                        cot_chars,
                        json.dumps(salient_concerns, ensure_ascii=False),
                        arousal_tier,
                        ape_level,
                        mention_policy,
                        json.dumps(anchors, ensure_ascii=False),
                        salience,
                        ts,
                    ),
                )
                if actor_id:
                    conn.execute(
                        """
                        UPDATE relation_evidence
                        SET judged_count = judged_count + 1
                        WHERE actor_id = ?
                        """,
                        (actor_id,),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def touch_relation_on_chat(
        self, *, actor_id: str, actor_name: str, ts: float | None = None
    ) -> None:
        if not actor_id:
            return
        ts = float(ts if ts is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._touch_relation_locked(
                    conn, actor_id=actor_id, actor_name=actor_name, ts=ts, is_feed=False
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def reconsolidate_on_ape(self, *, actor_id: str, ts: float) -> int:
        """Raise salience of recent matching episodes when a sharp prediction error occurs."""
        if not actor_id:
            return 0
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    """
                    UPDATE affect_episodes
                    SET salience = MIN(1.0, salience + 0.18),
                        last_accessed_at = ?
                    WHERE actor_id = ? AND archived = 0 AND ts >= ?
                    """,
                    (ts, actor_id, ts - 7 * 86400.0),
                )
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_peer_context(
        self,
        umo: str,
        actor_id: str,
        *,
        max_age_sec: float = 7200.0,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        if not umo or not actor_id:
            return None
        now = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM session_peer_context WHERE umo = ? AND actor_id = ?",
                (umo, actor_id),
            ).fetchone()
            if row is None:
                return None
            if (now - float(row["updated_at"])) > max_age_sec:
                return None
            try:
                peer_loops = json.loads(row["open_loops_json"] or "[]")
            except Exception:
                peer_loops = []
            return {
                "umo": str(row["umo"]),
                "actor_id": str(row["actor_id"]),
                "other_intent_tom": str(row["other_intent_tom"]),
                "stance_hint": str(row["stance_hint"]),
                "last_expectation": str(row["last_expectation"]),
                "open_loops": peer_loops if isinstance(peer_loops, list) else [],
                "updated_at": float(row["updated_at"]),
            }

    def upsert_peer_context(
        self,
        *,
        umo: str,
        actor_id: str,
        other_intent_tom: str,
        stance_hint: str,
        last_expectation: str,
        open_loops: list[dict[str, Any]] | None = None,
        updated_at: float | None = None,
    ) -> None:
        if not umo or not actor_id:
            return
        now = float(updated_at if updated_at is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if open_loops is None:
                    prev_row = conn.execute(
                        "SELECT open_loops_json FROM session_peer_context WHERE umo = ? AND actor_id = ?",
                        (umo, actor_id),
                    ).fetchone()
                    loops_json = str(prev_row["open_loops_json"]) if prev_row is not None else "[]"
                else:
                    loops_json = json.dumps(open_loops, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO session_peer_context
                    (umo, actor_id, other_intent_tom, stance_hint, last_expectation, open_loops_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (umo, actor_id, other_intent_tom, stance_hint, last_expectation, loops_json, now),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def add_thought(
        self,
        *,
        thought_id: str = "",
        content: str,
        urge_reason: str = "",
        source: str = "self",
        ttl_hours: float = 48.0,
        target_actor_id: str = "",
        target_umo: str = "",
        source_event_id: str = "",
        metadata: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> str:
        from .affect_engine import _bigram_jaccard

        now = float(now if now is not None else time.time())
        tid_new = (thought_id or "").strip() or make_id("th")
        ttl_at = now + ttl_hours * 3600.0 if ttl_hours > 0 else None
        clean_cnt = (content or "").strip()
        seid = (source_event_id or "").strip()
        taid = (target_actor_id or "").strip()
        tumo = (target_umo or "").strip()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                # 1. Source event idempotency (even if historically resolved/expired)
                if seid:
                    old_ev = conn.execute(
                        "SELECT thought_id FROM thought_pool WHERE source_event_id = ? LIMIT 1",
                        (seid,),
                    ).fetchone()
                    if old_ev is not None:
                        conn.execute("COMMIT;")
                        return str(old_ev["thought_id"])

                # 2. Deduplicate active non-expired similar thoughts
                active_rows = conn.execute(
                    "SELECT thought_id, content, target_actor_id FROM thought_pool WHERE status = 'active' AND (ttl_at IS NULL OR ttl_at > ?)",
                    (now,),
                ).fetchall()
                for ar in active_rows:
                    oc = str(ar["content"] or "").strip()
                    same_target = (not taid) or (not str(ar["target_actor_id"] or "")) or (str(ar["target_actor_id"]) == taid)
                    if same_target and (oc == clean_cnt or _bigram_jaccard(oc, clean_cnt) >= 0.68):
                        conn.execute(
                            """
                            UPDATE thought_pool
                            SET updated_at = ?, ttl_at = COALESCE(?, ttl_at),
                                target_actor_id = COALESCE(NULLIF(target_actor_id, ''), ?),
                                target_umo = COALESCE(NULLIF(target_umo, ''), ?)
                            WHERE thought_id = ?
                            """,
                            (now, ttl_at, taid, tumo, str(ar["thought_id"])),
                        )
                        conn.execute("COMMIT;")
                        return str(ar["thought_id"])

                conn.execute(
                    """
                    INSERT INTO thought_pool
                    (thought_id, created_at, updated_at, source, content, urge_reason, status, ttl_at,
                     target_actor_id, target_umo, source_event_id, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
                    """,
                    (
                        tid_new,
                        now,
                        now,
                        source,
                        clean_cnt,
                        urge_reason,
                        ttl_at,
                        taid,
                        tumo,
                        seid,
                        meta_json,
                    ),
                )
                conn.execute("COMMIT;")
                return tid_new
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def resolve_thought(self, thought_id: str, *, now: float | None = None) -> bool:
        now = float(now if now is not None else time.time())
        tid = (thought_id or "").strip()
        if not tid:
            return False
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    """
                    UPDATE thought_pool
                    SET status = 'resolved', updated_at = ?
                    WHERE thought_id = ? AND status = 'active'
                    """,
                    (now, tid),
                )
                if int(cur.rowcount or 0) == 0 and len(tid) >= 4:
                    # Fuzzy content fallback if caller passed thought summary instead of exact id
                    rows = conn.execute(
                        "SELECT thought_id, content FROM thought_pool WHERE status = 'active' AND (ttl_at IS NULL OR ttl_at > ?)",
                        (now,),
                    ).fetchall()
                    for r in rows:
                        rc = str(r["content"] or "")
                        if tid in rc or rc in tid:
                            cur = conn.execute(
                                "UPDATE thought_pool SET status='resolved', updated_at=? WHERE thought_id=?",
                                (now, str(r["thought_id"])),
                            )
                            break
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0) > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def resolve_matching_thoughts(
        self,
        *,
        actor_id: str = "",
        umo: str = "",
        source_event_id: str = "",
        text_hint: str = "",
        force_actor_match: bool = False,
        now: float | None = None,
    ) -> list[str]:
        """Auto-resolve active thoughts fulfilled by item consumption or matching conversation reply."""
        import re as _re

        now_ts = float(now if now is not None else time.time())
        aid = (actor_id or "").strip()
        u = (umo or "").strip()
        seid = (source_event_id or "").strip()
        hint = (text_hint or "").strip()
        resolved_ids: list[str] = []

        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM thought_pool WHERE status = 'active' AND (ttl_at IS NULL OR ttl_at > ?)",
                (now_ts,),
            ).fetchall()
            for r in rows:
                tid = str(r["thought_id"])
                r_seid = str(r["source_event_id"] or "")
                r_aid = str(r["target_actor_id"] or "")
                r_umo = str(r["target_umo"] or "")
                r_cnt = str(r["content"] or "")
                hit = False
                if seid and r_seid and r_seid == seid:
                    hit = True
                elif (aid and r_aid == aid) or (u and r_umo == u):
                    if force_actor_match:
                        hit = True
                    elif hint:
                        # Extract key quoted/named phrases or >=2-char entity tokens from thought content
                        quoted = _re.findall(r"[「“\"]([^」”\"]{2,16})[」”\"]", r_cnt)
                        cjk_chunks = _re.findall(r"[\u4e00-\u9fff]{2,}", r_cnt)
                        skip_words = {"下次", "聊天", "可以", "顺口", "分享", "一下", "亲手", "做好", "提醒", "记得", "刚才", "那个", "还没", "当面", "白天", "碰见", "补上", "主人"}
                        tokens = quoted + [
                            c[i : i + 2]
                            for c in cjk_chunks
                            if c not in skip_words and len(c) >= 2
                            for i in range(0, min(len(c) - 1, 6), 2)
                        ]
                        matched_toks = [t for t in dict.fromkeys(tokens) if len(t) >= 2 and t not in skip_words and t in hint]
                        if len(matched_toks) >= (1 if quoted and any(q in hint for q in quoted) else 2):
                            hit = True
                if hit:
                    resolved_ids.append(tid)

            if resolved_ids:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    for tid in resolved_ids:
                        conn.execute(
                            "UPDATE thought_pool SET status='resolved', updated_at=? WHERE thought_id=? AND status='active'",
                            (now_ts, tid),
                        )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
        return resolved_ids

    def get_runtime_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT value FROM runtime_meta WHERE key = ?", (key,)
            ).fetchone()
            return str(row["value"]) if row is not None else default

    def set_runtime_meta(self, key: str, value: str) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO runtime_meta (key, value) VALUES (?, ?)",
                    (key, str(value)),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_biorhythm_state(self) -> BiorhythmState:
        raw = self.get_runtime_meta("biorhythm_state_json", "")
        return BiorhythmState.from_json(raw)

    def save_biorhythm_state(self, bio: BiorhythmState) -> None:
        self.set_runtime_meta("biorhythm_state_json", bio.to_json())

    def advance_biorhythm(
        self,
        *,
        now: float | None = None,
        curfew_active: bool = False,
        params: BiorhythmParams | None = None,
        chat_turn_occurred: bool = False,
        turn_intensity: float = 1.0,
        is_emergency_or_task: bool = False,
        consumed_food_or_drink: bool = False,
    ) -> BiorhythmState:
        now_ts = float(now if now is not None else time.time())
        prev = self.get_biorhythm_state()
        phys = self.get_physiology()
        snap = self.get_committed_snapshot()
        home_now = self.get_home_state()
        ws_now = self.get_effective_weather(now=now_ts)
        eff_params = params or BiorhythmParams()
        next_bio = BiorhythmEngine.advance(
            prev,
            now=now_ts,
            phys=phys,
            allostatic_load=float(getattr(snap, "allostatic_load", 0.0) or 0.0),
            curfew_active=curfew_active,
            params=eff_params,
            chat_turn_occurred=chat_turn_occurred,
            turn_intensity=turn_intensity,
            is_emergency_or_task=is_emergency_or_task,
            consumed_food_or_drink=consumed_food_or_drink,
            home=home_now,
            weather_snap=ws_now,
        )
        self.save_biorhythm_state(next_bio)
        return next_bio

    def get_recent_active_sessions(self, limit: int = 8) -> list[dict[str, Any]]:
        """List recent active sessions & peers from peer_context + space_events (no numeric scores)."""
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT umo, MAX(updated_at) AS last_ts
                FROM session_peer_context
                WHERE umo != ''
                GROUP BY umo
                ORDER BY last_ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            out = [{"umo": str(r["umo"]), "last_ts": float(r["last_ts"])} for r in rows]
            if len(out) < limit:
                ev_rows = conn.execute(
                    """
                    SELECT source_umo AS umo, MAX(ts) AS last_ts
                    FROM space_events
                    WHERE source_umo != '' AND trust_tier != 'self'
                    GROUP BY source_umo
                    ORDER BY last_ts DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                known = {x["umo"] for x in out}
                for r in ev_rows:
                    u = str(r["umo"])
                    if u not in known:
                        out.append({"umo": u, "last_ts": float(r["last_ts"])})
                        known.add(u)
            return out[:limit]

    def get_evidence_mode_stats(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT evidence_mode, accepted, COUNT(*) AS cnt
                FROM affect_audit
                GROUP BY evidence_mode, accepted
                """
            ).fetchall()
            stats = {"cot_ok": 0, "overt_ok": 0, "rejected": 0}
            for r in rows:
                cnt = int(r["cnt"] or 0)
                if not int(r["accepted"] or 0):
                    stats["rejected"] += cnt
                elif str(r["evidence_mode"]) == "cot":
                    stats["cot_ok"] += cnt
                else:
                    stats["overt_ok"] += cnt
            return stats

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            ev_total = conn.execute("SELECT COUNT(*) FROM space_events").fetchone()[0]
            unseen = conn.execute(
                "SELECT COUNT(*) FROM event_consumption WHERE status = 'unseen'"
            ).fetchone()[0]
            seen_prompt = conn.execute(
                "SELECT COUNT(*) FROM event_consumption WHERE status = 'seen_in_prompt'"
            ).fetchone()[0]
            items_active = conn.execute(
                "SELECT COUNT(*) FROM items_state WHERE status IN ('unseen', 'seen')"
            ).fetchone()[0]
            rel_cnt = conn.execute("SELECT COUNT(*) FROM relation_evidence").fetchone()[0]
            ep_cnt = conn.execute(
                "SELECT COUNT(*) FROM affect_episodes WHERE archived = 0"
            ).fetchone()[0]
            placed_cnt = conn.execute(
                "SELECT COUNT(*) FROM items_state WHERE status = 'placed'"
            ).fetchone()[0]
            rules_cnt = conn.execute("SELECT COUNT(*) FROM supply_schedules").fetchone()[0]
            aff = conn.execute(
                "SELECT state_version, last_committed_turn_seq, allostatic_drive FROM affect_state WHERE id = 1"
            ).fetchone()
            ev_stats = self.get_evidence_mode_stats()
            return {
                "events_total": int(ev_total),
                "events_unseen": int(unseen),
                "events_seen_in_prompt": int(seen_prompt),
                "items_active": int(items_active),
                "placed_count": int(placed_cnt),
                "ingredients_count": len(self.get_ingredient_items()),
                "supply_rules_count": int(rules_cnt),
                "relations_count": int(rel_cnt),
                "episodes_active": int(ep_cnt),
                "state_version": int(aff["state_version"]) if aff else 0,
                "last_committed_turn_seq": int(aff["last_committed_turn_seq"]) if aff else 0,
                "allostatic_drive": str(aff["allostatic_drive"]) if aff else "",
                **ev_stats,
            }

    # ------------------------------------------------------------------
    # Game Corner Sessions & Stats (v0.13.0)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_game_session(r: sqlite3.Row) -> GameSession:
        try:
            st = json.loads(r["state_json"] or "{}")
        except Exception:
            st = {}
        return GameSession(
            session_key=str(r["session_key"]),
            umo=str(r["umo"]),
            game_type=str(r["game_type"]),
            opponent_id=str(r["opponent_id"]),
            opponent_name=str(r["opponent_name"]),
            status=str(r["status"]),
            state=st if isinstance(st, dict) else {},
            last_image_path=str(r["last_image_path"] or ""),
            updated_at=float(r["updated_at"] or 0.0),
        )

    def get_game_session(self, umo: str, game_type: str) -> GameSession | None:
        key = f"{umo}:{game_type}"
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM game_sessions WHERE session_key = ?", (key,)).fetchone()
            return self._row_to_game_session(row) if row is not None else None

    def get_active_game_for_umo(self, umo: str) -> GameSession | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM game_sessions WHERE umo = ? AND status IN ('playing', 'waiting_p2', 'lobby') ORDER BY updated_at DESC LIMIT 1",
                (umo,),
            ).fetchone()
            return self._row_to_game_session(row) if row is not None else None

    def list_game_sessions(self, limit: int = 20) -> list[GameSession]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM game_sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_game_session(r) for r in rows]

    def save_game_session(self, sess: GameSession) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO game_sessions
                    (session_key, umo, game_type, opponent_id, opponent_name, status, state_json, last_image_path, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sess.session_key,
                        sess.umo,
                        sess.game_type,
                        sess.opponent_id,
                        sess.opponent_name,
                        sess.status,
                        json.dumps(sess.state, ensure_ascii=False),
                        sess.last_image_path,
                        sess.updated_at or time.time(),
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def delete_game_session(self, session_key: str) -> bool:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute("DELETE FROM game_sessions WHERE session_key = ?", (session_key,))
                conn.execute("COMMIT;")
                return cur.rowcount > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_game_stats(self) -> dict[str, int]:
        raw = self.get_runtime_meta("game_stats_json", "")
        base = {"played": 0, "player_wins": 0, "bot_wins": 0, "draws": 0, "pvp_finished": 0}
        if not raw:
            return base
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for k in base:
                    base[k] = int(data.get(k, 0) or 0)
        except Exception:
            pass
        return base

    def record_game_outcome(self, status: str) -> dict[str, int]:
        st = self.get_game_stats()
        if status in {"player_win", "bot_win", "draw", "finished"}:
            st["played"] += 1
            if status == "player_win":
                st["player_wins"] += 1
            elif status == "bot_win":
                st["bot_wins"] += 1
            elif status == "draw":
                st["draws"] += 1
            else:
                st["pvp_finished"] += 1
            self.set_runtime_meta("game_stats_json", json.dumps(st))
        return st

    def list_game_history(self, limit: int = 30) -> list[dict[str, Any]]:
        raw = self.get_runtime_meta("game_history_json", "")
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return [x for x in data if isinstance(x, dict)][: max(1, int(limit))] if isinstance(data, list) else []
        except Exception:
            return []

    def record_game_history(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        from datetime import datetime

        cur = self.list_game_history(limit=50)
        ts_val = float(entry.get("ts") or time.time())
        clean = {
            "game_type": str(entry.get("game_type") or "gomoku"),
            "mode": str(entry.get("mode") or ""),
            "status": str(entry.get("status") or ""),
            "opponent_name": str(entry.get("opponent_name") or "朋友"),
            "p2_name": str(entry.get("p2_name") or ""),
            "umo": str(entry.get("umo") or ""),
            "summary": str(entry.get("summary") or "")[:140],
            "ts": ts_val,
            "time_str": datetime.fromtimestamp(ts_val).strftime("%m-%d %H:%M"),
        }
        updated = [clean, *cur][:30]
        self.set_runtime_meta("game_history_json", json.dumps(updated, ensure_ascii=False))
        return updated

    # ------------------------------------------------------------------
    # Blackout & Hibernation Continuity Ledger (v0.14.0)
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_blackout(r: sqlite3.Row) -> BlackoutWindow:
        return BlackoutWindow(
            window_id=str(r["window_id"]),
            kind=str(r["kind"]),
            sub_reason=str(r["sub_reason"]),
            scope=str(r["scope"]),
            started_at=float(r["started_at"]),
            ended_at=float(r["ended_at"]) if r["ended_at"] is not None else None,
            duration_sec=float(r["duration_sec"] or 0.0),
            surface_until=float(r["surface_until"] or 0.0),
            turns_surfaced=int(r["turns_surfaced"] or 0),
            acknowledged=bool(int(r["acknowledged"] or 0)),
            note=str(r["note"] or ""),
        )

    def upsert_blackout_window(self, win: BlackoutWindow) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO blackout_windows
                    (window_id, kind, sub_reason, scope, started_at, ended_at, duration_sec, surface_until, turns_surfaced, acknowledged, note)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        win.window_id,
                        win.kind,
                        win.sub_reason,
                        win.scope,
                        win.started_at,
                        win.ended_at,
                        win.duration_sec,
                        win.surface_until,
                        win.turns_surfaced,
                        1 if win.acknowledged else 0,
                        win.note,
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_open_protocol_blackout(self) -> BlackoutWindow | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT * FROM blackout_windows WHERE kind = 'protocol_offline' AND ended_at IS NULL ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            return self._row_to_blackout(row) if row is not None else None

    def list_blackout_windows(
        self,
        *,
        limit: int = 20,
        since_ts: float = 0.0,
        min_duration_sec: float = 0.0,
    ) -> list[BlackoutWindow]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT * FROM blackout_windows
                WHERE started_at >= ? AND (ended_at IS NULL OR duration_sec >= ?)
                ORDER BY started_at DESC LIMIT ?
                """,
                (since_ts, min_duration_sec, limit),
            ).fetchall()
            return [self._row_to_blackout(r) for r in rows]

    def get_active_surface_windows(
        self,
        *,
        now: float | None = None,
        min_turns: int = 3,
    ) -> list[BlackoutWindow]:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT * FROM blackout_windows
                WHERE ended_at IS NOT NULL
                  AND acknowledged = 0
                  AND (surface_until >= ? OR turns_surfaced < ?)
                ORDER BY ended_at DESC LIMIT 4
                """,
                (now_ts, min_turns),
            ).fetchall()
            return [self._row_to_blackout(r) for r in rows]

    def bump_blackout_turns_surfaced(self, window_ids: list[str]) -> None:
        if not window_ids:
            return
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                for wid in window_ids:
                    conn.execute(
                        "UPDATE blackout_windows SET turns_surfaced = turns_surfaced + 1 WHERE window_id = ?",
                        (wid,),
                    )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def acknowledge_blackout_windows(self, window_id: str = "") -> int:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if window_id:
                    cur = conn.execute(
                        "UPDATE blackout_windows SET acknowledged = 1 WHERE window_id = ?",
                        (window_id,),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE blackout_windows SET acknowledged = 1 WHERE ended_at IS NOT NULL"
                    )
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # GM Telemetry, Observations, Issues & Isolated Dialog (v0.16.0)
    # ------------------------------------------------------------------

    def record_inject_telemetry(
        self,
        *,
        chars: int,
        trimmed: bool,
        hard_cut: bool,
        now: float | None = None,
    ) -> None:
        now_ts = float(now if now is not None else time.time())
        cutoff = now_ts - 86400.0
        raw = self.get_runtime_meta("inject_telemetry_24h", "[]")
        try:
            arr = json.loads(raw or "[]")
            if not isinstance(arr, list):
                arr = []
        except Exception:
            arr = []
        arr = [x for x in arr if isinstance(x, list) and len(x) == 4 and float(x[0]) >= cutoff]
        arr.append([int(now_ts), int(chars), 1 if trimmed else 0, 1 if hard_cut else 0])
        self.set_runtime_meta("inject_telemetry_24h", json.dumps(arr[-400:]))

    def get_inject_telemetry_24h(self, *, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        cutoff = now_ts - 86400.0
        try:
            arr = json.loads(self.get_runtime_meta("inject_telemetry_24h", "[]") or "[]")
        except Exception:
            arr = []
        valid = [x for x in arr if isinstance(x, list) and len(x) == 4 and float(x[0]) >= cutoff]
        total = len(valid)
        trimmed = sum(int(x[2]) for x in valid)
        hard_cut = sum(int(x[3]) for x in valid)
        avg_chars = round(sum(int(x[1]) for x in valid) / total, 1) if total else 0.0
        return {
            "inject_total_24h": total,
            "inject_trimmed_24h": trimmed,
            "inject_hard_cut_24h": hard_cut,
            "trim_rate": round(trimmed / total, 4) if total else 0.0,
            "avg_inject_chars": avg_chars,
        }

    def insert_gm_observation(
        self,
        *,
        obs_id: str,
        ts: float,
        trigger_kind: str,
        health_level: str,
        llm_analyzed: bool,
        metrics: dict[str, Any],
        summary_md: str,
        highlights: list[str],
        new_issue_ids: list[str],
    ) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO gm_observations
                    (obs_id, ts, trigger_kind, health_level, llm_analyzed, metrics_json,
                     summary_md, highlights_json, new_issue_ids_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        obs_id,
                        ts,
                        trigger_kind,
                        health_level,
                        1 if llm_analyzed else 0,
                        json.dumps(metrics, ensure_ascii=False),
                        summary_md,
                        json.dumps(highlights, ensure_ascii=False),
                        json.dumps(new_issue_ids, ensure_ascii=False),
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def list_gm_observations(self, *, limit: int = 20, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        with self._lock:
            conn = self._connect()
            total = int(conn.execute("SELECT COUNT(*) FROM gm_observations").fetchone()[0])
            rows = conn.execute(
                "SELECT * FROM gm_observations ORDER BY ts DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "obs_id": str(r["obs_id"]),
                        "ts": float(r["ts"]),
                        "trigger_kind": str(r["trigger_kind"]),
                        "health_level": str(r["health_level"]),
                        "llm_analyzed": bool(r["llm_analyzed"]),
                        "metrics": json.loads(r["metrics_json"] or "{}"),
                        "summary_md": str(r["summary_md"]),
                        "highlights": json.loads(r["highlights_json"] or "[]"),
                        "new_issue_ids": json.loads(r["new_issue_ids_json"] or "[]"),
                    }
                )
            return out, total

    def upsert_gm_issue(
        self,
        *,
        fingerprint: str,
        severity: str,
        category: str,
        title: str,
        diagnosis: str,
        evidence: dict[str, Any] | None = None,
        suggested_action: dict[str, Any] | None = None,
        source: str = "auto_patrol",
        now: float | None = None,
    ) -> tuple[str, bool]:
        """Insert new issue or bump occurrences on existing fingerprint."""
        fp = (fingerprint or "").strip()[:120] or make_id("fp")
        now_ts = float(now if now is not None else time.time())
        sev = severity if severity in {"info", "warn", "bug"} else "info"
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = conn.execute(
                    "SELECT * FROM gm_issues WHERE fingerprint = ?", (fp,)
                ).fetchone()
                if row is not None:
                    cur_status = str(row["status"])
                    new_occ = int(row["occurrences"] or 1) + 1
                    new_status = "open" if cur_status == "resolved" else cur_status
                    conn.execute(
                        """
                        UPDATE gm_issues
                        SET severity=?, title=?, diagnosis=?, evidence_json=?,
                            suggested_action_json=?, status=?, occurrences=?, last_seen_at=?
                        WHERE fingerprint = ?
                        """,
                        (
                            sev,
                            title[:80],
                            diagnosis[:600],
                            json.dumps(evidence or {}, ensure_ascii=False),
                            json.dumps(suggested_action or {}, ensure_ascii=False),
                            new_status,
                            new_occ,
                            now_ts,
                            fp,
                        ),
                    )
                    conn.execute("COMMIT;")
                    return str(row["issue_id"]), False
                iid = make_id("iss")
                conn.execute(
                    """
                    INSERT INTO gm_issues
                    (issue_id, fingerprint, severity, category, title, diagnosis, evidence_json,
                     suggested_action_json, status, source, occurrences, created_at, last_seen_at, resolved_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, 1, ?, ?, 0.0)
                    """,
                    (
                        iid,
                        fp,
                        sev,
                        category[:40],
                        title[:80],
                        diagnosis[:600],
                        json.dumps(evidence or {}, ensure_ascii=False),
                        json.dumps(suggested_action or {}, ensure_ascii=False),
                        source,
                        now_ts,
                        now_ts,
                    ),
                )
                conn.execute("COMMIT;")
                return iid, True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def list_gm_issues(
        self,
        *,
        status: str = "all",
        severity: str = "all",
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            if status == "active":
                where.append("status IN ('open', 'acknowledged')")
            else:
                where.append("status = ?")
                params.append(status)
        if severity and severity != "all":
            where.append("severity = ?")
            params.append(severity)
        sql_w = ("WHERE " + " AND ".join(where)) if where else ""
        with self._lock:
            conn = self._connect()
            total = int(conn.execute(f"SELECT COUNT(*) FROM gm_issues {sql_w}", tuple(params)).fetchone()[0])
            rows = conn.execute(
                f"""
                SELECT * FROM gm_issues {sql_w}
                ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END,
                         last_seen_at DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params) + (limit, offset),
            ).fetchall()
            return [self._row_to_gm_issue(r) for r in rows], total

    def get_gm_issue(self, issue_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM gm_issues WHERE issue_id = ?", (issue_id,)).fetchone()
            return self._row_to_gm_issue(row) if row is not None else None

    @staticmethod
    def _row_to_gm_issue(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "issue_id": str(r["issue_id"]),
            "fingerprint": str(r["fingerprint"]),
            "severity": str(r["severity"]),
            "category": str(r["category"]),
            "title": str(r["title"]),
            "diagnosis": str(r["diagnosis"]),
            "evidence": json.loads(r["evidence_json"] or "{}"),
            "suggested_action": json.loads(r["suggested_action_json"] or "{}"),
            "status": str(r["status"]),
            "source": str(r["source"]),
            "occurrences": int(r["occurrences"] or 1),
            "created_at": float(r["created_at"]),
            "last_seen_at": float(r["last_seen_at"]),
            "resolved_at": float(r["resolved_at"] or 0.0),
        }

    def update_gm_issue_status(self, issue_id: str, status: str, *, now: float | None = None) -> bool:
        if status not in {"open", "acknowledged", "resolved", "ignored"}:
            return False
        now_ts = float(now if now is not None else time.time())
        res_ts = now_ts if status == "resolved" else 0.0
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "UPDATE gm_issues SET status = ?, resolved_at = ? WHERE issue_id = ?",
                    (status, res_ts, issue_id),
                )
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0) > 0
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def append_gm_dialog(
        self,
        *,
        role: str,
        content: str,
        session_id: str = "default",
        tool_traces: list[dict[str, Any]] | None = None,
        provider_id: str = "",
        now: float | None = None,
    ) -> int:
        now_ts = float(now if now is not None else time.time())
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    """
                    INSERT INTO gm_dialog_history
                    (session_id, role, content, tool_traces_json, provider_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        role,
                        content,
                        json.dumps(tool_traces or [], ensure_ascii=False),
                        provider_id,
                        now_ts,
                    ),
                )
                conn.execute("COMMIT;")
                return int(cur.lastrowid or 0)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    def get_gm_dialog_history(self, *, session_id: str = "default", limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM gm_dialog_history
                    WHERE session_id = ?
                    ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "session_id": str(r["session_id"]),
                    "role": str(r["role"]),
                    "content": str(r["content"]),
                    "tool_traces": json.loads(r["tool_traces_json"] or "[]"),
                    "provider_id": str(r["provider_id"]),
                    "created_at": float(r["created_at"]),
                }
                for r in rows
            ]

    def clear_gm_dialog_history(self, *, session_id: str = "default") -> int:
        with self._lock:
            conn = self._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    "DELETE FROM gm_dialog_history WHERE session_id = ?", (session_id,)
                )
                conn.execute("COMMIT;")
                return int(cur.rowcount or 0)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # GM Phase 3 Controlled Proposals (runtime_meta persistence)
    # ------------------------------------------------------------------

    def list_gm_proposals(self) -> list[dict[str, Any]]:
        raw = self.get_runtime_meta("gm_proposals_json", "[]")
        try:
            arr = json.loads(raw or "[]")
            return [x for x in arr if isinstance(x, dict)]
        except Exception:
            return []

    def get_gm_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        for p in self.list_gm_proposals():
            if str(p.get("proposal_id") or "") == proposal_id:
                return p
        return None

    def save_gm_proposal(self, prop: dict[str, Any]) -> None:
        arr = self.list_gm_proposals()
        pid = str(prop.get("proposal_id") or "")
        arr = [x for x in arr if str(x.get("proposal_id") or "") != pid]
        arr.append(prop)
        self.set_runtime_meta("gm_proposals_json", json.dumps(arr[-40:], ensure_ascii=False))

    def mark_gm_proposal(self, proposal_id: str, status: str, *, result_msg: str = "") -> bool:
        arr = self.list_gm_proposals()
        changed = False
        for p in arr:
            if str(p.get("proposal_id") or "") == proposal_id:
                p["status"] = status
                p["result_msg"] = result_msg
                p["resolved_at"] = int(time.time())
                changed = True
                break
        if changed:
            self.set_runtime_meta("gm_proposals_json", json.dumps(arr[-40:], ensure_ascii=False))
        return changed

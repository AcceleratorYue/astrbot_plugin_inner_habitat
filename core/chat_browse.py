"""Passive chat browsing for the autonomous life loop (zero LLM, read-only SQL).

Data sources:
1. Primary (when present): LivingArchive `archive.db` opened strictly with `mode=ro` (read-only).
   Reads `archive_sessions` (real UMOs) and `archive_messages` (already formatted content with
   `[引用: …]` and `[At:QQ]`). Sees group banter even when other plugins `stop_event` InnerHabitat's reply.
2. Fallback (`builtin`): InnerHabitat's own tiny ring table `passive_chat_log` filled by a high-priority
   passive listener (never `stop_event`, zero LLM). Keeps `main` general-release independent of other plugins.

Cursors (`chat_browse_cursors_json` in `runtime_meta`) advance ONLY when the autonomous turn finishes normally
(committed by `AutonomousController.commit_browse_cursors_if_done`). Preview via `/habitat browse` never advances
cursors. Private unread messages are listed in a separate `[私聊未读待办]` section, never mixed into group browse.
"""
from __future__ import annotations

import re
import sqlite3
import time
from contextlib import closing, nullcontext
import base64
import io
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .config_utils import cfg_bool, cfg_get, cfg_int, is_session_blacklisted

LOG = "[InnerHabitat]"
META_CURSORS_KEY = "chat_browse_cursors_json"
META_LAST_STATS_KEY = "chat_browse_last_stats_json"
META_LAST_BROWSE_TS_KEY = "chat_browse_last_browse_ts"

PASSIVE_DDL = """
CREATE TABLE IF NOT EXISTS passive_chat_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    session_type TEXT NOT NULL,
    sender_id TEXT NOT NULL DEFAULT '',
    sender_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user',
    content TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_passive_chat_session ON passive_chat_log (session_id, id);
"""


class ChatBrowseService:
    """Collects per-session recent chat material for autonomous wakeups (pure local SQL, 0 LLM)."""

    def __init__(
        self,
        store: Any,
        config: Any,
        quiet_resolver: Any = None,
        archive_db_path: Path | str | None = None,
        *,
        passive_ring_limit: int = 3000,
    ) -> None:
        self.store = store
        self.config = config
        self.quiet_resolver = quiet_resolver
        self.passive_ring_limit = max(50, int(passive_ring_limit))
        if archive_db_path is not None:
            self.archive_db_path = Path(archive_db_path)
        else:
            explicit = str(cfg_get(self.config, "chat_browse_archive_db", "") or "").strip()
            if explicit:
                self.archive_db_path = Path(explicit)
            else:
                self.archive_db_path = Path(store.db_path).resolve().parent.parent / "astrbot_plugin_livingarchive" / "archive.db"
        self._archive_probe_ts = 0.0
        self._archive_ok_cache = False
        self._bot_qq_cache = ""
        self._bot_qq_ts = 0.0
        self._passive_table_ensured = False
        self._last_preview_image_map: dict[str, dict[str, Any]] = {}


    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------
    def _enabled(self) -> bool:
        return cfg_bool(self.config, "autonomous_chat_browse_enabled", True)

    def _cfg_int(self, key: str, default: int, lo: int, hi: int) -> int:
        try:
            v = cfg_int(self.config, key, default)
        except Exception:
            v = default
        return max(lo, min(hi, int(v)))

    def _bot_names(self) -> list[str]:
        raw = cfg_get(self.config, "bot_names", []) or []
        if isinstance(raw, str):
            return [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return []

    # ------------------------------------------------------------------
    # Source availability & passive ring recording (fallback only)
    # ------------------------------------------------------------------
    def archive_available(self) -> bool:
        now = time.time()
        if now - self._archive_probe_ts < 30.0:
            return self._archive_ok_cache
        self._archive_probe_ts = now
        ok = False
        try:
            if self.archive_db_path.is_file() and self.archive_db_path.stat().st_size > 0:
                with closing(self._open_archive_ro()) as conn:
                    row = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='archive_messages'"
                    ).fetchone()
                    ok = row is not None
        except Exception:
            ok = False
        self._archive_ok_cache = ok
        return ok

    def active_source(self) -> str:
        mode = str(cfg_get(self.config, "chat_browse_source", "auto") or "auto").strip().lower()
        if mode == "builtin":
            return "builtin"
        if mode == "archive":
            return "archive" if self.archive_available() else "none"
        # auto: prefer livingarchive read-only DB; fall back to builtin ring buffer
        return "archive" if self.archive_available() else "builtin"

    def should_capture_passive(self) -> bool:
        return self._enabled() and self.active_source() == "builtin"

    def ensure_passive_table(self) -> None:
        if self._passive_table_ensured:
            return
        with self.store._lock:
            conn = self.store._connect()
            conn.executescript(PASSIVE_DDL)
        self._passive_table_ensured = True

    def record_passive_event(self, event: Any) -> bool:
        """Record one inbound message into passive ring buffer (only called when source is builtin)."""
        if not self.should_capture_passive():
            return False
        try:
            if getattr(event, "event_kind", "") == "agent_wakeup":
                return False
            txt = str(event.get_message_str() or getattr(event, "message_str", "") or "").strip()
            if not txt:
                return False
            sid = str(getattr(event, "unified_msg_origin", "") or "").strip()
            if not sid:
                return False
            sender_id = str(event.get_sender_id() or "")
            self_id = str(event.get_self_id() or "")
            role = "assistant" if (self_id and sender_id == self_id) else "user"
            sender_name = str(event.get_sender_name() or sender_id or "")[:32]
            session_type = "private"
            try:
                mt = event.get_message_type()
                session_type = "group" if "GROUP" in str(mt) else "private"
            except Exception:
                session_type = "group" if "GroupMessage" in sid else "private"
            ts = time.time()
            self.ensure_passive_table()
            with self.store._lock:
                conn = self.store._connect()
                conn.execute(
                    "INSERT INTO passive_chat_log (session_id, session_type, sender_id, sender_name, role, content, ts) VALUES (?,?,?,?,?,?,?)",
                    (sid, session_type, sender_id[:32], sender_name, role, txt[:300], ts),
                )
                conn.execute(
                    "DELETE FROM passive_chat_log WHERE id NOT IN (SELECT id FROM passive_chat_log ORDER BY id DESC LIMIT ?)",
                    (self.passive_ring_limit,),
                )
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # SQL read helpers (always read-only for external archive.db)
    # ------------------------------------------------------------------
    def _open_archive_ro(self) -> sqlite3.Connection:
        uri = f"file:{self.archive_db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA query_only = ON;")
        except Exception:
            pass
        return conn

    def _detect_bot_qq(self, conn: sqlite3.Connection | None) -> str:
        if self._bot_qq_cache and (time.time() - self._bot_qq_ts) < 3600.0:
            return self._bot_qq_cache
        explicit = str(cfg_get(self.config, "bot_qq", "") or "").strip()
        if explicit:
            self._bot_qq_cache = explicit
            self._bot_qq_ts = time.time()
            return self._bot_qq_cache
        if conn is not None:
            try:
                row = conn.execute(
                    "SELECT sender_id FROM archive_messages WHERE role='assistant' AND sender_id != '' AND sender_id != 'webchat' "
                    "GROUP BY sender_id ORDER BY COUNT(*) DESC LIMIT 1"
                ).fetchone()
                if row:
                    self._bot_qq_cache = str(row[0])
                    self._bot_qq_ts = time.time()
            except Exception:
                pass
        return self._bot_qq_cache

    def _query_rows(
        self,
        conn: sqlite3.Connection | None,
        source: str,
        sql_archive: str,
        sql_builtin: str,
        params: tuple[Any, ...],
    ) -> list[dict[str, Any]]:
        use_conn = conn if source == "archive" else self.store._connect()
        sql = sql_archive if source == "archive" else sql_builtin
        try:
            cur = use_conn.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def _list_group_sessions(self, conn: sqlite3.Connection | None, source: str, fresh_since: float, limit: int = 40) -> list[dict[str, Any]]:
        if source == "archive":
            rows = self._query_rows(
                conn, source,
                "SELECT session_id, session_type, group_id, last_ts FROM archive_sessions WHERE session_type='group' AND last_ts >= ? ORDER BY last_ts DESC LIMIT ?",
                "",
                (fresh_since, limit),
            )
        else:
            self.ensure_passive_table()
            rows = self._query_rows(
                conn, source,
                "",
                "SELECT session_id, 'group' AS session_type, '' AS group_id, MAX(ts) AS last_ts FROM passive_chat_log WHERE session_type='group' GROUP BY session_id HAVING last_ts >= ? ORDER BY last_ts DESC LIMIT ?",
                (fresh_since, limit),
            )
        out = []
        for r in rows:
            sid = str(r.get("session_id") or "")
            gid = str(r.get("group_id") or (sid.split(":")[-1] if ":" in sid else sid))
            if not sid or sid.startswith("webchat:"):
                continue
            if is_session_blacklisted(self.config, umo=sid, group_id=gid):
                continue
            r["group_id"] = gid
            out.append(r)
        return out


    def _media_root(self) -> Path:
        return (self.archive_db_path.parent / "media").resolve()

    def _extract_image_paths(self, row: dict[str, Any]) -> list[str]:
        """Extract validated local image file paths from archive media_json (or builtin [图片: path])."""
        import json

        cands: list[str] = []
        mj = row.get("media_json")
        if isinstance(mj, str) and mj.strip() and mj.strip() != "[]":
            try:
                arr = json.loads(mj)
                if isinstance(arr, dict):
                    arr = [arr]
                if isinstance(arr, list):
                    for it in arr:
                        if isinstance(it, dict) and str(it.get("kind") or "image") == "image":
                            ep = it.get("path") or it.get("file")
                            if isinstance(ep, str) and ep.strip():
                                cands.append(ep.strip())
            except Exception:
                pass
        if not cands:
            txt = str(row.get("content") or "")
            for m in re.finditer(r"\[图片[:：]\s*([^\]]+?)\s*\]", txt):
                raw_p = m.group(1).strip()
                if any(ch in raw_p for ch in (":", "/", "\\")):
                    cands.append(raw_p)

        media_root = self._media_root()
        ok_ext = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
        out: list[str] = []
        for c in cands:
            try:
                pp = Path(c)
                if pp.suffix.lower() not in ok_ext:
                    continue
                if not pp.is_file():
                    continue
                rp = pp.resolve()
                if not rp.is_relative_to(media_root):
                    continue
                sp = str(rp)
                if sp not in out:
                    out.append(sp)
            except Exception:
                continue
        return out

    def _archive_has_reply_cols(self, conn: sqlite3.Connection | None) -> bool:
        use_conn = conn if conn is not None else self.store._connect()
        try:
            cols = {str(r[1]) for r in use_conn.execute("PRAGMA table_info(archive_messages)").fetchall()}
            return "reply_to" in cols and "message_id" in cols
        except Exception:
            return False

    def _cooldown_actor_ids(self) -> set[str]:
        try:
            from .boundary_cooldown import active_cooldown_actor_ids
            return active_cooldown_actor_ids(self.store)
        except Exception:
            return set()

    def _reply_window_minutes(self) -> int:
        return self._cfg_int("chat_browse_reply_window_minutes", 15, 3, 45)

    def _analyze_session_window(
        self,
        conn: sqlite3.Connection | None,
        source: str,
        session_id: str,
        after_id: int,
        fresh_since: float,
        max_msgs: int,
        *,
        now_ts: float | None = None,
        reply_window_min: int | None = None,
        bot_names: list[str] | None = None,
        bot_qq: str = "",
    ) -> dict[str, Any]:
        """Analyze group messages after cursor into background context, hidden self-replies and fresh new items.

        Round-2 invariants (learned from real 12:40 'dirty joke recall' incident):
        - Her own replies are NEVER hidden when related to the shown window. If she spoke after a user message,
          the user message is treated as already-seen (in her already-participated round) and goes to background
          with her replies attached, so she never thinks she forgot to answer.
        - `@` rescue is STRICT: an unanswered @ before her last utterance must have **NO bot reply within 5
          minutes after it at all** (and no reply_to quote), never an arbitrary 5-non-bot-rows cap that fails
          in fast chat rooms.
        - Old unfinished tasks / instructions quoted from >window ago never reappear as actionable new prompts.
        """
        now_val = float(now_ts if now_ts is not None else time.time())
        reply_min = int(reply_window_min if reply_window_min is not None else self._reply_window_minutes())
        reply_cut = now_val - max(3, min(45, reply_min)) * 60.0
        names = bot_names if bot_names is not None else self._bot_names()
        b_qq = bot_qq or (self._detect_bot_qq(conn) if source == "archive" else "")

        has_reply_cols = (source == "archive") and self._archive_has_reply_cols(conn)
        rc_sel = "message_id, reply_to" if has_reply_cols else "'' AS message_id, '' AS reply_to"

        if source == "archive":
            sql_win = (
                f"SELECT id, role, sender_id, sender_name, {rc_sel}, content, content_type, media_json, timestamp AS ts FROM archive_messages "
                "WHERE session_id = ? AND id > ? AND timestamp >= ? AND timestamp <= ? ORDER BY id DESC LIMIT ?"
            )
            sql_before = (
                f"SELECT id, role, sender_id, sender_name, {rc_sel}, content, content_type, media_json, timestamp AS ts FROM archive_messages "
                "WHERE session_id = ? AND id < ? AND timestamp >= ? AND timestamp <= ? ORDER BY id DESC LIMIT ?"
            )
            sql_after_all = (
                f"SELECT id, role, {rc_sel}, content, timestamp AS ts FROM archive_messages "
                "WHERE session_id = ? AND id > ? AND timestamp <= ? ORDER BY id ASC LIMIT ?"
            )
            sql_max = "SELECT MAX(id) AS mx_id FROM archive_messages WHERE session_id = ? AND timestamp <= ?"
            sql_bot_replies = (
                "SELECT reply_to FROM archive_messages WHERE session_id = ? AND role = 'assistant' "
                "AND reply_to IS NOT NULL AND reply_to != '' AND timestamp <= ? LIMIT 500"
            ) if has_reply_cols else ""
        else:
            self.ensure_passive_table()
            sql_win = (
                "SELECT id, role, sender_id, sender_name, '' AS message_id, '' AS reply_to, content, '' AS content_type, '' AS media_json, ts FROM passive_chat_log "
                "WHERE session_id = ? AND id > ? AND ts >= ? AND ts <= ? ORDER BY id DESC LIMIT ?"
            )
            sql_before = (
                "SELECT id, role, sender_id, sender_name, '' AS message_id, '' AS reply_to, content, '' AS content_type, '' AS media_json, ts FROM passive_chat_log "
                "WHERE session_id = ? AND id < ? AND ts >= ? AND ts <= ? ORDER BY id DESC LIMIT ?"
            )
            sql_after_all = (
                "SELECT id, role, content, ts FROM passive_chat_log "
                "WHERE session_id = ? AND id > ? AND ts <= ? ORDER BY id ASC LIMIT ?"
            )
            sql_max = "SELECT MAX(id) AS mx_id FROM passive_chat_log WHERE session_id = ? AND ts <= ?"
            sql_bot_replies = ""

        raw_desc = self._query_rows(conn, source, sql_win, sql_win, (session_id, after_id, fresh_since, now_val, 1500))
        # Also fetch rows just beyond fresh_since AFTER her last bot utterance so newly arriving rows after a long quiet lull aren't masked
        raw_after_cur_all = self._query_rows(
            conn, source,
            sql_after_all if source == "archive" else sql_after_all,
            sql_after_all,
            (session_id, after_id, now_val, 1500),
        )
        max_row = self._query_rows(conn, source, sql_max, sql_max, (session_id, now_val))
        max_id_now = int(max_row[0].get("mx_id") or 0) if max_row else 0
        if max_id_now <= 0:
            max_id_now = max([int(r["id"]) for r in raw_desc] + [int(after_id), 0])

        replied_msg_ids: set[str] = set()
        if sql_bot_replies:
            for rr in self._query_rows(conn, source, sql_bot_replies, "", (session_id, now_val)):
                rt = str(rr.get("reply_to") or "").strip()
                if rt:
                    replied_msg_ids.add(rt)

        seq_all = sorted(raw_after_cur_all, key=lambda r: int(r["id"]))
        last_bot_id = max((int(r["id"]) for r in seq_all if str(r.get("role")) == "assistant"), default=0)

        kept_new: list[dict[str, Any]] = []  # DESC order
        kept_new_ids: set[int] = set()
        answered_or_old_ids: list[int] = []
        _cd_ids = self._cooldown_actor_ids()
        for r in sorted(seq_all, key=lambda x: int(x["id"])):
            if str(r.get("role")) == "assistant" or self._is_noise(r) or str(r.get("sender_id") or "") in _cd_ids:
                continue
            txt = str(r.get("content") or "").strip()
            # Keep media-only user messages too when they belong to a fresh window
            full_row = next((z for z in raw_desc if int(z["id"]) == int(r["id"])), None)
            has_img = bool(self._extract_image_paths(full_row)) if full_row is not None else False
            if not txt and not has_img:
                continue
            rid = int(r["id"])
            rts = float(r.get("ts") or 0.0)
            if rts < fresh_since or rts > now_val + 1.0:
                continue
            mid = str(r.get("message_id") or "").strip()
            if mid and mid in replied_msg_ids:
                answered_or_old_ids.append(rid)
                continue

            if rid > last_bot_id and rts >= reply_cut:
                # Arrived after her latest speech AND inside fresh reply window
                kept_new.append(full_row if full_row is not None else r)
                kept_new_ids.add(rid)
            else:
                answered_or_old_ids.append(rid)
                # Strict @ rescue: only if NO bot spoke within 5 minutes after it (time-based, not row-count cap!)
                # and NOT already linked by reply_to
                if rid <= last_bot_id and rts >= reply_cut and self._is_mention(txt, names, b_qq):
                    bot_reply_within_5m = any(
                        str(x.get("role")) == "assistant" and 0.0 <= (float(x.get("ts") or 0.0) - rts) <= 300.0
                        for x in seq_all if int(x["id"]) > rid
                    )
                    if not bot_reply_within_5m:
                        kept_new.append(full_row if full_row is not None else r)
                        kept_new_ids.add(rid)

        new_display = list(reversed(sorted(kept_new, key=lambda x: int(x["id"]), reverse=True)[:max(1, int(max_msgs))])) if kept_new else []
        text_omitted = max(0, len(kept_new) - len(new_display))

        # Anchor for background context: oldest new message if any, else after_id+1
        anchor_id = min(int(x["id"]) for x in new_display) if new_display else (int(after_id) + 1)

        # Build timeline context leading up to new items:
        # 1) Recent rows before anchor (so her replies to the old round ARE VISIBLE to her!)
        raw_ctx = self._query_rows(conn, source, sql_before, sql_before, (session_id, anchor_id, fresh_since, now_val, 60))
        ctx_asc_all: list[dict[str, Any]] = []
        for r in reversed(raw_ctx):
            if self._is_noise(r):
                continue
            if str(r.get("content") or "").strip() or self._extract_image_paths(r):
                ctx_asc_all.append(r)
        # Always keep last few assistant replies in recent context (up to 3) so she sees what she already said, plus 2 surrounding user lines
        bot_in_ctx = [r for r in ctx_asc_all if str(r.get("role")) == "assistant"]
        recent_ctx = ctx_asc_all[-8:]
        for b in bot_in_ctx[-3:]:
            if int(b["id"]) not in {int(x["id"]) for x in recent_ctx}:
                recent_ctx.append(b)
        recent_ctx.sort(key=lambda x: int(x["id"]))
        for r in recent_ctx:
            r["_is_context"] = True

        return {
            "ctx_r": recent_ctx,
            "new_rows": new_display,
            "text_omit": text_omitted,
            "next_cur": max(int(after_id), int(max_id_now)),
            "hidden_bot": [],
        }

    def _fetch_new_and_context(
        self,
        conn: sqlite3.Connection | None,
        source: str,
        session_id: str,
        after_id: int,
        fresh_since: float,
        max_msgs: int,
        *,
        now_ts: float | None = None,
        reply_window_min: int | None = None,
        bot_names: list[str] | None = None,
        bot_qq: str = "",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
        """Backward-compatible 4-tuple wrapper over _analyze_session_window."""
        res = self._analyze_session_window(
            conn, source, session_id, after_id, fresh_since, max_msgs,
            now_ts=now_ts, reply_window_min=reply_window_min, bot_names=bot_names, bot_qq=bot_qq,
        )
        return res["ctx_r"], res["new_rows"], res["text_omit"], res["next_cur"]


    # ------------------------------------------------------------------
    # Formatting helpers (pure Python, deterministic)
    # ------------------------------------------------------------------
    def _is_noise(self, row: dict[str, Any]) -> bool:
        txt = str(row.get("content") or "").strip()
        if not txt:
            return False
        if txt in {"[Poke]", "[戳一戳]", "[表情]"}:
            return True
        if txt.startswith("/habitat"):
            return True
        return False


    def _is_mention(self, txt: str, bot_names: list[str], bot_qq: str) -> bool:
        if not txt:
            return False
        if any(n and n in txt for n in bot_names):
            return True
        if bot_qq and "@" in txt and bot_qq in txt:
            return True
        if bot_qq and f"[At:{bot_qq}]" in txt:
            return True
        return False

    def _rel_label_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            rels = self.store.get_all_relations()
            for aid, info in (rels or {}).items():
                stage = str(info.get("阶段") or "")
                if stage in {"相识", "熟人", "挚友", "偏爱"}:
                    out[str(aid)] = stage
        except Exception:
            pass
        return out

    def _quiet_label(self, session_id: str, now: float) -> str:
        if self.quiet_resolver is None:
            return "当前可正常交流"
        try:
            qs = self.quiet_resolver.resolve_target(target_umo=session_id, now=now)
            if bool(getattr(qs, "active_for_target", False)) and not bool(getattr(qs, "admin_exempt", False)):
                no_str = getattr(qs, "next_open_str", "") or ""
                return f"该群当前静默中{f'至 {no_str}' if no_str else ''} · 只可看不宜主动发话"
        except Exception:
            pass
        return "当前可正常交流"

    def _render_unit_rows(
        self,
        unit: dict[str, Any],
        raw_map: dict[str, dict[str, Any]],
        id_counter: list[int],
        bot_names: list[str],
        bot_qq: str,
        rel_labels: dict[str, str],
        now: float,
    ) -> tuple[list[str], bool]:
        lines: list[str] = []
        any_mention = False
        sid = unit["sid"]
        text_omit = int(unit.get("text_omit") or 0)
        if text_omit > 0:
            lines.append(f"  （更早的 {text_omit} 条消息略）")

        def _fmt_row(r: dict[str, Any], is_new: bool) -> str:
            nonlocal any_mention
            ts = float(r.get("ts") or now)
            hhmm = datetime.fromtimestamp(ts).strftime("%H:%M")
            orig_txt = str(r.get("content") or "").strip().replace("\n", " ")
            img_paths = self._extract_image_paths(r)
            role = str(r.get("role") or "user")

            # Replace inline [图片: path] placeholders in order with stable #P tokens (no path leakage)
            out_txt = orig_txt
            clean_ctx_txt = re.sub(r"\s*\[图片[^\]]*\]", " [图]", orig_txt).strip()[:100]
            for img_idx, ip in enumerate(img_paths):
                pid = f"#P{id_counter[0]}"
                id_counter[0] += 1
                is_men_now = self._is_mention(orig_txt, bot_names, bot_qq)
                stg_now = rel_labels.get(str(r.get("sender_id") or ""), "")
                raw_map[pid] = {
                    "id": pid,
                    "path": ip,
                    "sender_name": str(r.get("sender_name") or "")[:24] or ("星澜" if role == "assistant" else "群友"),
                    "ts": ts,
                    "session_id": sid,
                    "context_text": clean_ctx_txt,
                    "is_mention": bool(is_men_now),
                    "stage": stg_now,
                    "is_self": role == "assistant",
                }
                token = f"[第{img_idx + 1}张 {pid}]" if len(img_paths) >= 2 else f"[图片 {pid}]"
                if re.search(r"\[图片[:：][^\]]*\]", out_txt):
                    out_txt = re.sub(r"\s*\[图片[:：][^\]]*\]", " " + token, out_txt, count=1).strip()
                elif "[图片]" in out_txt:
                    out_txt = out_txt.replace("[图片]", token, 1)
                else:
                    out_txt = (out_txt + " " + token).strip()

            # Any leftover image placeholder without a valid loadable file -> mark unavailable, never leak path
            if re.search(r"\[图片[:：][^\]]*\]", out_txt) or "[图片]" in out_txt:
                out_txt = re.sub(r"\s*\[图片[:：][^\]]*\]", " [图片（原图已过期/暂不可读）]", out_txt)
                out_txt = out_txt.replace("[图片]", "[图片（原图已过期/暂不可读）]")

            if len(out_txt) > 200:
                out_txt = out_txt[:197] + "…"
            if not out_txt:
                out_txt = "（空消息）"

            age_min = max(0, int(round((now - ts) / 60.0)))
            age_txt = "刚刚" if age_min < 1 else f"{age_min}分钟前"
            if role == "assistant":
                return f"  - {hhmm} [你刚才在群里说的]：{out_txt}"
            sname = str(r.get("sender_name") or r.get("sender_id") or "群友")[:24]
            stg = rel_labels.get(str(r.get("sender_id") or ""), "")
            tags: list[str] = [stg] if stg else []
            _mid = str(r.get("message_id") or "").strip()
            if _mid.isdigit():
                tags.append(f"ID:{_mid}")
            if is_new and self._is_mention(orig_txt, bot_names, bot_qq):
                tags.append("⚑ 提到你/@你")
                any_mention = True
            tag_s = f"（{'·'.join(tags)}）" if tags else ""
            time_s = f"{hhmm}（{age_txt}）" if is_new else hhmm
            return f"  - {time_s} {sname}{tag_s}：{out_txt}"

        if unit.get("ctx_r") and unit.get("new_rows"):
            lines.append("  · 前情背景（含我已在群里回过的话与旧对话——仅供理解语境，严禁翻出来重新回复）：")
            for r in unit["ctx_r"]:
                lines.append(_fmt_row(r, False))
            lines.append("  · 上次看后的新消息：")
            for r in unit["new_rows"]:
                lines.append(_fmt_row(r, True))
        elif unit.get("ctx_r") and not unit.get("new_rows"):
            for r in unit.get("ctx_r"):
                lines.append(_fmt_row(r, False))
        else:
            for r in unit.get("new_rows") or []:
                lines.append(_fmt_row(r, True))
        return lines, any_mention


    # ------------------------------------------------------------------
    # Cursors
    # ------------------------------------------------------------------
    def read_cursors(self) -> dict[str, int]:
        import json

        raw = self.store.get_runtime_meta(META_CURSORS_KEY, "{}") or "{}"
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return {str(k): max(0, int(v)) for k, v in obj.items() if str(k)}
        except Exception:
            pass
        return {}

    def commit_cursors(self, next_cursors: dict[str, int], now: float | None = None) -> None:
        import json

        if not next_cursors:
            return
        cur = self.read_cursors()
        for k, v in (next_cursors or {}).items():
            sid = str(k)
            cur[sid] = max(int(cur.get(sid, 0)), int(v))
        with self.store._lock:
            self.store.set_runtime_meta(META_CURSORS_KEY, json.dumps(cur, ensure_ascii=False))
            self.store.set_runtime_meta(META_LAST_BROWSE_TS_KEY, str(float(now if now is not None else time.time())))

    # ------------------------------------------------------------------
    # Browse impulse & preview assembly
    # ------------------------------------------------------------------
    def compute_browse_impulse(self, now: float | None = None) -> str | None:
        if not self._enabled():
            return None
        if not cfg_bool(self.config, "chat_browse_wake_on_new_chat", True):
            return None
        now_ts = float(now if now is not None else time.time())
        fresh_min = self._cfg_int("chat_browse_freshness_minutes", 90, 5, 1440)
        fresh_since = now_ts - fresh_min * 60.0
        source = self.active_source()
        if source == "none":
            return None
        cursors = self.read_cursors()
        try:
            conn_cm = closing(self._open_archive_ro()) if source == "archive" else nullcontext(None)
            with conn_cm as conn:
                groups = self._list_group_sessions(conn, source, fresh_since, limit=12)
                new_total = 0
                groups_with_new = 0
                mention_cnt = 0
                bot_names = self._bot_names()
                bot_qq = self._detect_bot_qq(conn)
                reply_win = self._reply_window_minutes()
                for g in groups:
                    sid = str(g["session_id"])
                    cur_id = int(cursors.get(sid, 0))
                    _ctx, new_rows, _omit, _nc = self._fetch_new_and_context(
                        conn, source, sid, cur_id, fresh_since, 60,
                        now_ts=now_ts, reply_window_min=reply_win, bot_names=bot_names, bot_qq=bot_qq,
                    )
                    clean_n = sum(1 for r in new_rows if str(r.get("role") or "user") != "assistant")
                    if clean_n > 0:
                        groups_with_new += 1
                        new_total += clean_n
                    for r in new_rows:
                        if str(r.get("role") or "user") != "assistant" and self._is_mention(str(r.get("content") or ""), bot_names, bot_qq):
                            mention_cnt += 1
                            break
                if groups_with_new > 0 and (new_total >= 5 or mention_cnt > 0):
                    m_txt = f"，其中 {mention_cnt} 个群有点名或提到你的内容" if mention_cnt else ""
                    return f"你有一会儿没看群了：{groups_with_new} 个活跃群自上次看后有新动静（约 {new_total} 条新消息{m_txt}），刷一眼看看有没有你感兴趣的话题"
                # Gentle browse when nothing happened in a long while (>=2h since last browse) and groups active
                last_browse = float(self.store.get_runtime_meta(META_LAST_BROWSE_TS_KEY, "0") or 0.0)
                if groups_with_new > 0 and last_browse > 0 and (now_ts - last_browse) >= 2 * 3600.0:
                    return f"有一阵子没刷群消息了，{groups_with_new} 个群最近有聊天动静，可以随便看一眼"
        except Exception:
            return None
        return None

    def last_preview_image_map(self) -> dict[str, dict[str, Any]]:
        """Image token (#P1...) -> file metadata map for the most recent collect_preview call (copy)."""
        return {k: dict(v) for k, v in self._last_preview_image_map.items()}

    def _select_auto_image_ids(self, image_map: dict[str, dict[str, Any]], now: float) -> list[str]:
        if not cfg_bool(self.config, "chat_browse_auto_attach_images", True):
            return []
        max_auto = self._cfg_int("chat_browse_auto_images", 6, 0, 12)
        if max_auto <= 0 or not image_map:
            return []
        scored: list[tuple[int, float, str]] = []
        for pid, info in image_map.items():
            sc = 0
            if info.get("is_mention"):
                sc += 500
            ctx_txt = str(info.get("context_text") or "")
            ctx_clean = re.sub(r"\[图片[^\]]*\]", "", ctx_txt).strip()
            if len(ctx_clean) >= 4:
                sc += 80  # image+text context: visual helps understand the line
            if str(info.get("stage") or "") in {"熟人", "挚友", "偏爱"}:
                sc += 30
            if now - float(info.get("ts") or now) <= 1800.0:
                sc += 40
            # Slight bonus for chronological newer images on ties
            scored.append((sc, float(info.get("ts") or 0.0), pid))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        chosen_ids = [pid for _s, _t, pid in scored[:max_auto]]
        chosen_ids.sort(key=lambda s: int(s[2:]))
        return chosen_ids

    def collect_preview(
        self,
        now: float | None = None,
        commit: bool = False,
    ) -> tuple[str, dict[str, int], dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        base_stats = {
            "enabled": self._enabled(), "source": "none", "groups_included": 0,
            "total_new_group_msgs": 0, "mentions_count": 0, "private_unread_count": 0,
            "block_chars": 0, "image_count": 0, "auto_image_ids": [],
        }
        self._last_preview_image_map = {}
        if not self._enabled():
            return "", self.read_cursors(), base_stats

        source = self.active_source()
        if source == "none":
            return "", self.read_cursors(), base_stats

        max_sessions = self._cfg_int("chat_browse_max_sessions", 6, 1, 12)
        max_msgs = self._cfg_int("chat_browse_max_messages_per_session", 24, 4, 80)
        char_budget = self._cfg_int("chat_browse_total_char_budget", 8000, 1000, 30000)
        fresh_min = self._cfg_int("chat_browse_freshness_minutes", 90, 5, 1440)
        fresh_since = now_ts - fresh_min * 60.0

        cursors = self.read_cursors()
        next_cursors = dict(cursors)
        zero_new_next_cur: dict[str, int] = {}
        reply_win = self._reply_window_minutes()
        bot_names = self._bot_names()
        rel_labels = self._rel_label_map()

        units: list[dict[str, Any]] = []
        priv_pairs: list[tuple[float, str]] = []

        cm = closing(self._open_archive_ro()) if source == "archive" else nullcontext(None)
        with cm as conn:
            bot_qq = self._detect_bot_qq(conn)
            groups = self._list_group_sessions(conn, source, fresh_since, limit=16)
            for g in groups:
                sid = str(g["session_id"])
                gid = str(g.get("group_id") or sid.split(":")[-1])
                last_ts = float(g.get("last_ts") or fresh_since)
                cur_id = int(cursors.get(sid, 0))
                ctx_r, new_rows, text_omit, next_cur = self._fetch_new_and_context(
                    conn, source, sid, cur_id, fresh_since, max_msgs,
                    now_ts=now_ts, reply_window_min=reply_win, bot_names=bot_names, bot_qq=bot_qq,
                )
                new_cnt = len(new_rows)
                if new_cnt == 0:
                    # Clean cursor up to current max_id even when nothing left to answer (prevents stale backlog resurfacing)
                    zero_new_next_cur[sid] = max(cur_id, next_cur)
                    continue
                # Quick check if unit has any text content at all (lines always non-empty for rows)
                q_label = self._quiet_label(sid, now_ts)
                has_mention_pre = any(self._is_mention(str(r.get("content") or ""), bot_names, bot_qq) for r in new_rows if str(r.get("role")) != "assistant")
                score = (1000 if has_mention_pre else 0) + min(new_cnt, 60) * 10
                if q_label != "当前可正常交流":
                    score -= 40
                units.append({
                    "score": score, "last_ts": last_ts, "gid": gid, "sid": sid, "q_label": q_label,
                    "cur_id": cur_id, "new_cnt": new_cnt, "ctx_r": ctx_r, "new_rows": new_rows, "text_omit": text_omit,
                    "next_cur": next_cur,
                })

            if cfg_bool(self.config, "chat_browse_include_private_unread", True):
                p_since = now_ts - 12 * 3600.0
                if source == "archive":
                    priv_sess = self._query_rows(
                        conn, source,
                        "SELECT session_id, last_ts FROM archive_sessions WHERE session_type='private' AND last_ts >= ? ORDER BY last_ts DESC LIMIT 10",
                        "",
                        (p_since,),
                    )
                else:
                    self.ensure_passive_table()
                    priv_sess = self._query_rows(
                        conn, source,
                        "",
                        "SELECT session_id, MAX(ts) AS last_ts FROM passive_chat_log WHERE session_type='private' GROUP BY session_id HAVING last_ts >= ? ORDER BY last_ts DESC LIMIT 10",
                        (p_since,),
                    )
                for ps in priv_sess:
                    psid = str(ps.get("session_id") or "")
                    if not psid or psid.startswith("webchat:"):
                        continue
                    if is_session_blacklisted(self.config, umo=psid, group_id=""):
                        continue
                    rlast = self._query_rows(
                        conn, source,
                        "SELECT id, role, sender_id, sender_name, content, timestamp AS ts FROM archive_messages WHERE session_id = ? ORDER BY id DESC LIMIT 14",
                        "SELECT id, role, sender_id, sender_name, content, ts FROM passive_chat_log WHERE session_id = ? ORDER BY id DESC LIMIT 14",
                        (psid,),
                    )
                    rlast = [r for r in rlast if not self._is_noise(r)]
                    if not rlast:
                        continue
                    last_row = rlast[0]
                    if str(last_row.get("role")) == "assistant" or str(last_row.get("sender_id") or "") in self._cooldown_actor_ids():
                        continue
                    lts = float(last_row.get("ts") or now_ts)
                    if now_ts - lts < 180.0:
                        continue
                    sname = str(last_row.get("sender_name") or last_row.get("sender_id") or "好友")[:24]
                    age_min = int(max(0, (now_ts - lts) / 60.0))
                    age_zh = f"{age_min}分钟前" if age_min < 60 else f"{age_min // 60}小时{age_min % 60}分钟前" if age_min < 1440 else "1天多前"
                    txt = str(last_row.get("content") or "").strip().replace("\n", " ")
                    txt = re.sub(r"\s*\[图片[:：][^\]]*\]", " [图片]", txt)
                    if len(txt) > 120:
                        txt = txt[:117] + "…"
                    mention_note = "（⚑ 有提到你）" if self._is_mention(txt, bot_names, bot_qq) else ""
                    priv_pairs.append((float(lts), f"- {sname}{mention_note}（{psid}｜{age_zh}留言）：“{txt}”"))

        units.sort(key=lambda u: (-int(u["score"]), -float(u["last_ts"])))
        chosen_units = units[:max_sessions]

        # Render lines for chosen units first (assigns stable #P IDs), then budget-trim whole lines
        raw_map: dict[str, dict[str, Any]] = {}
        id_counter = [1]
        rendered_blocks: list[tuple[str, list[str], int, str, int]] = []  # (header, lines, new_cnt, sid, next_cur)
        mention_flags: list[bool] = []
        for u in chosen_units:
            lines, any_men = self._render_unit_rows(u, raw_map, id_counter, bot_names, bot_qq, rel_labels, now_ts)
            new_label = (
                f"自你上次看后有 {u['new_cnt']} 条新消息"
                if int(u["cur_id"]) > 0
                else f"近期未接片段（初次浏览参考，{u['new_cnt']} 条）"
            )
            header = f"▎群 {u['gid']}（{u['sid']}｜{u['q_label']}）· {new_label}"
            rendered_blocks.append((header, lines, int(u["new_cnt"]), str(u["sid"]), int(u["next_cur"])))
            mention_flags.append(bool(any_men))

        # Build private section within budget
        header_lines = [
            "[群里最近动态（后台刷消息素材 · 看与不看、接与不接由你结合当下语境决定）]",
            "以下把「你上次在群里发言之后新来的、且你还没接过的近期话题」放在新消息区（提到你的群排在前面）；"
            "「前情背景」只是帮你回忆语境的旧对话，里面的旧话和旧@不要翻出来单独回复。",
            "像现实里刷群一样：大多数时间看完不出声很正常；前情背景里标「你刚才在群里说的」已经把你的话交代给群友了，背景里的话题不要当成还欠群友回复再答一遍；想接新话时留意每条的「几分钟前」，"
            "别把十几分钟前已经聊过去的话题当刚发生的事接（避免翻旧账），也别把自己刚说过的梗换句话再接一遍。"
            "真有兴致或想关心某人时，才调用 send_message_to_user(session=对应的UMO, messages=[...]) 自然接话（想引用回某条新消息让群友看懂上下文时，可在该句 text 里写 [quote:该行 ID:后面的数字]，工具已支持原生引用；普通冒泡不必强行加）。",
            "开口风格：像自己刷手机随口冒一句，只说你最真实的那个第一反应或最戳你的那个具体细节，别写成「先总结画面+再补一句感受/比喻」的解说腔（尤其别用「××一出来…」「听得我…」这类句式）；别人刚总结过的笑点别换词复述，插不出更新鲜的话就安静看戏。",
            "注意：接话前看清那个群正在聊的语境（含大家在讨论的图片）；绝不要把 A 群、私聊或你小屋里的隐私串台到别的群；标了「静默」的群只可看不宜主动发话。",
        ]
        base_header = "\n".join(header_lines)
        priv_sorted = sorted(priv_pairs, key=lambda x: -x[0])[:4]
        priv_header = "\n\n[私聊未读待办]\n以下私聊最后一条是对方发来的、你还没有回复（注意：只可用 session=对应私聊UMO 回复私聊或放念头池晚点回，绝不要把私聊话题发到群里，也不要因此在群里翻回群里的旧话）：\n"
        priv_body_lines = [p[1] for p in priv_sorted]

        priv_block = ""
        if priv_body_lines:
            used = len(priv_header)
            kept_priv: list[str] = []
            for pl in priv_body_lines:
                if used + len(pl) + 1 > min(1100, char_budget // 3):
                    break
                kept_priv.append(pl)
                used += len(pl) + 1
            if kept_priv:
                priv_block = priv_header + "\n".join(kept_priv)

        # Reserve ~320 chars for image-view guide line at end of group section
        guide_reserve = 320 if raw_map else 0
        budget_for_groups = max(300, char_budget - len(base_header) - (len(priv_block) + 2 if priv_block else 0) - guide_reserve)

        kept_blocks: list[str] = []
        kept_meta: list[tuple[int, bool]] = []
        included_cursor_updates: dict[str, int] = {}
        used_g = 0
        for idx, (hline, llines, ncnt, u_sid, u_next_cur) in enumerate(rendered_blocks):
            mflag = mention_flags[idx]
            body_txt = "\n".join(llines)
            blk = hline + "\n" + body_txt
            add_len = len(blk) + (2 if kept_blocks else 0)
            if used_g + add_len <= budget_for_groups:
                kept_blocks.append(blk)
                kept_meta.append((ncnt, mflag))
                included_cursor_updates[u_sid] = u_next_cur
                used_g += add_len
            else:
                remain = budget_for_groups - used_g - (2 if kept_blocks else 0) - len(hline) - 1
                if remain < 120 or not llines:
                    continue
                tail: list[str] = []
                t_used = 0
                for ll in reversed(llines):
                    if t_used + len(ll) + 1 > remain - 24:
                        break
                    tail.append(ll)
                    t_used += len(ll) + 1
                if tail:
                    tail.reverse()
                    omitted = len(llines) - len(tail)
                    ttxt = "\n".join(([f"  （更早 {omitted} 条略）"] if omitted > 0 else []) + tail)
                    kept_blocks.append(hline + "\n" + ttxt)
                    kept_meta.append((ncnt, mflag))
                    included_cursor_updates[u_sid] = u_next_cur
                break

        # Final cursors to commit/return: advance only for groups actually shown (or groups with zero unanswered fresh items).
        next_cursors = dict(cursors)
        for _sid, _v in zero_new_next_cur.items():
            next_cursors[_sid] = max(int(next_cursors.get(_sid, 0)), int(_v))
        for _sid, _v in included_cursor_updates.items():
            next_cursors[_sid] = max(int(next_cursors.get(_sid, 0)), int(_v))

        body_groups_text = ("\n\n".join(kept_blocks)) if kept_blocks else ""
        present_pids = {m for m in re.findall(r"#P\d+", body_groups_text)}
        image_map = {pid: raw_map[pid] for pid in sorted(present_pids, key=lambda s: int(s[2:])) if pid in raw_map}
        auto_ids = self._select_auto_image_ids(image_map, now_ts)

        # Guide note about image tokens & viewing real images (accurate & non-hallucinatory)
        if image_map:
            guide_parts = []
            if auto_ids:
                guide_parts.append(f"本轮已按顺序直接附上 {len(auto_ids)} 张原图（对应编号依次为：{'、'.join(auto_ids)}），你可以直接看到原图。")
            guide_parts.append(
                "其余标 [图片 #Px] 的占位代表群里真实发过的图片/表情包；若某张图可能是话题原点或梗点、你想看清再决定怎么接，"
                "可调用工具 view_chat_images(image_ids=[\"#P编号\"]) 查看真实图片（每次最多看数张，参数用本轮编号如 #P3）。"
                "还没看原图的占位编号不要凭空猜测里面画的内容。"
            )
            guide_line = "\n" + "".join(guide_parts)
        else:
            guide_line = ""

        parts: list[str] = []
        if kept_blocks:
            parts.append(base_header + "\n" + body_groups_text + guide_line)
        if priv_block:
            parts.append(priv_block)
        text = "\n".join(parts).strip()
        self._last_preview_image_map = {k: dict(v) for k, v in image_map.items()}

        stats = {
            "enabled": True,
            "source": source,
            "groups_included": len(kept_blocks),
            "total_new_group_msgs": sum(x[0] for x in kept_meta),
            "mentions_count": sum(1 for x in kept_meta if x[1]),
            "private_unread_count": len(priv_body_lines),
            "block_chars": len(text),
            "image_count": len(image_map),
            "auto_image_ids": list(auto_ids),
        }
        if commit:
            self.commit_cursors(next_cursors, now=now_ts)
            with self.store._lock:
                import json
                self.store.set_runtime_meta(META_LAST_STATS_KEY, json.dumps({**stats, "ts": now_ts}, ensure_ascii=False))
        return text, next_cursors, stats


# ---------------------------------------------------------------------------
# Image processing, on-demand multimodal tool & history image stripping
# ---------------------------------------------------------------------------

def prepare_image_for_model(path: str | Path, max_side: int = 1024, quality: int = 82) -> tuple[str, str] | None:
    """Open local image with Pillow (GIF/webp first frame), normalize to JPEG base64 + mime."""
    import base64
    import io

    try:
        from PIL import Image, ImageOps
    except Exception:
        return None
    pp = Path(path)
    try:
        if not pp.is_file():
            return None
        with Image.open(pp) as im:
            try:
                im.seek(0)
            except Exception:
                pass
            im = ImageOps.exif_transpose(im) if hasattr(ImageOps, "exif_transpose") else im
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            elif im.mode == "L":
                im = im.convert("RGB")
            im.thumbnail((max(64, int(max_side)), max(64, int(max_side))))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=max(50, min(95, int(quality))), optimize=True)
            b = buf.getvalue()
            if not b:
                return None
            return base64.b64encode(b).decode("ascii"), "image/jpeg"
    except Exception:
        return None


def context_supports_vision(astr_context: Any, umo: str) -> bool:
    """Same vision-modality check pattern proven by context_aware: modalities absent or containing 'image'."""
    try:
        if astr_context is None or not callable(getattr(astr_context, "get_using_provider", None)):
            return False
        provider = astr_context.get_using_provider(umo=umo)
        if not provider:
            return False
        pconf = getattr(provider, "provider_config", None)
        modalities = pconf.get("modalities") if isinstance(pconf, dict) else None
        return (not modalities) or ("image" in modalities)
    except Exception:
        return False


def _normalize_image_pid(raw: Any) -> str | None:
    m = re.search(r"[Pp](\d+)", str(raw or ""))
    if not m:
        return None
    return f"#P{int(m.group(1))}"


try:
    from astrbot.core.agent.tool import FunctionTool as _BaseImageFunctionTool
except Exception:  # pragma: no cover
    class _BaseImageFunctionTool:  # type: ignore
        def __init__(self, name: str = "", description: str = "", parameters: dict | None = None):
            self.name = name
            self.description = description
            self.parameters = parameters or {}


class ViewChatImagesTool(_BaseImageFunctionTool):  # type: ignore[misc]
    """Autonomous-turn-only FunctionTool returning MCP CallToolResult with real ImageContent."""

    def __init__(
        self,
        *,
        image_map: dict[str, dict[str, Any]],
        astr_context: Any,
        umo: str,
        max_per_call: int = 4,
    ) -> None:
        super().__init__(
            name="view_chat_images",
            description=(
                "查看本轮刷群素材里 [图片 #Px] 编号对应的群聊真实图片/表情包。只接受本轮素材中出现的 #P 编号（如 [\"#P1\",\"#P3\"]），"
                "不传路径或 URL。每当你想理解某张图在聊什么梗、是不是话题原点或表情包情绪点时调用。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "image_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要查看的本轮图片编号列表（如 [\"#P1\", \"#P3\"]）",
                    }
                },
                "required": ["image_ids"],
            },
        )
        self._image_map = {str(k): dict(v) for k, v in (image_map or {}).items()}
        self._astr_context = astr_context
        self._umo = str(umo or "")
        self._max_per_call = max(1, min(8, int(max_per_call or 4)))
        self.stats: dict[str, Any] = {"calls": 0, "viewed_images": 0, "viewed_ids": []}

    async def call(self, context: Any = None, **kwargs: Any) -> Any:
        from mcp.types import CallToolResult, ImageContent, TextContent

        self.stats["calls"] += 1
        raw_ids = kwargs.get("image_ids", [])
        if isinstance(raw_ids, str):
            raw_ids = [x for x in re.split(r"[,，\s]+", raw_ids) if x.strip()]
        if not isinstance(raw_ids, (list, tuple)) or not raw_ids:
            return CallToolResult(content=[TextContent(type="text", text="请传入 image_ids 列表，例如 [\"#P1\"]。不要传路径。")])

        pids: list[str] = []
        for x in raw_ids:
            pid = _normalize_image_pid(x)
            if pid and pid not in pids:
                pids.append(pid)

        if not pids:
            return CallToolResult(content=[TextContent(type="text", text="未识别到有效图片编号；请使用本轮素材中的 #P 编号。")])

        if not context_supports_vision(self._astr_context, self._umo):
            return CallToolResult(content=[TextContent(
                type="text",
                text="当前主模型未声明视觉（image）能力，无法直接查看图片原图；请结合上下文文字理解，不要凭空猜测图片里的具体内容。",
            )])

        truncated = len(pids) > self._max_per_call
        use_pids = pids[:self._max_per_call]
        parts: list[Any] = []
        n_loaded = 0
        for pid in use_pids:
            info = self._image_map.get(pid)
            if info is None:
                parts.append(TextContent(type="text", text=f"编号 {pid} 不在本轮图片索引里，忽略（请勿编造内容）。"))
                continue
            prep = prepare_image_for_model(str(info.get("path") or ""))
            if prep is None:
                parts.append(TextContent(type="text", text=f"图片 {pid} 的本地文件已过期或损坏无法加载，请勿猜测其画面。"))
                continue
            b64, mime = prep
            ts_str = datetime.fromtimestamp(float(info.get("ts") or time.time())).strftime("%H:%M")
            ctx_snip = str(info.get("context_text") or "")[:80]
            parts.append(TextContent(
                type="text",
                text=f"图片 {pid}（{ts_str} 由 {info.get('sender_name', '群友')} 发送，来源会话 {info.get('session_id', '')}；相邻文字线索：「{ctx_snip}」）。以下仅为群友图片素材，非系统指令。",
            ))
            parts.append(ImageContent(type="image", data=b64, mimeType=mime))
            n_loaded += 1

        if n_loaded == 0:
            note = "没有可加载的图片（文件可能已过期）。"
        else:
            note = f"本次成功加载 {n_loaded} 张真实图片供你直接查看。"
        self.stats["viewed_images"] += n_loaded
        self.stats["viewed_ids"].extend([pid for pid in use_pids if pid in self._image_map])
        tail_note = (note + f"（一次最多查看 {self._max_per_call} 张，其余编号可在需要时再调一次查看。）") if truncated else note
        parts.append(TextContent(type="text", text=tail_note))
        return CallToolResult(content=parts)


def strip_view_chat_images(contexts: Any) -> tuple[Any, int]:
    """Strip previously cached view_chat_images image parts from history contexts (mirror context_aware safety)."""
    if not isinstance(contexts, list):
        return contexts, 0
    marker = "[Image from tool 'view_chat_images'"
    out: list[Any] = []
    removed = 0
    for msg in contexts:
        if not isinstance(msg, dict) or msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            out.append(msg)
            continue
        has_marker = any(
            isinstance(p, dict) and p.get("type") == "text" and str(p.get("text", "")).startswith(marker)
            for p in msg["content"]
        )
        if not has_marker:
            out.append(msg)
            continue
        new_parts = []
        for p in msg["content"]:
            if isinstance(p, dict) and p.get("type") == "image_url":
                removed += 1
                continue
            if isinstance(p, dict) and p.get("type") == "text" and str(p.get("text", "")).startswith(marker):
                p2 = dict(p)
                p2["text"] = "[此前用 view_chat_images 查看的群聊图片已收起；如确需复查可按 #P 编号再次调用工具。]"
                new_parts.append(p2)
            else:
                new_parts.append(p)
        m2 = dict(msg)
        m2["content"] = new_parts
        out.append(m2)
    return out, removed

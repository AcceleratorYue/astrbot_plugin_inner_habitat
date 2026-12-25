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
                # store.db_path = <plugin_data>/astrbot_plugin_inner_habitat/habitat.db
                self.archive_db_path = Path(store.db_path).resolve().parent.parent / "astrbot_plugin_livingarchive" / "archive.db"
        self._archive_probe_ts = 0.0
        self._archive_ok_cache = False
        self._bot_qq_cache = ""
        self._bot_qq_ts = 0.0
        self._passive_table_ensured = False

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

    _MEDIA_RE = re.compile(r"^\[(图片|表情包|表情|转发|视频|语音|文件)([:：\s\]]|$)")

    def _is_media_only(self, row: dict[str, Any]) -> bool:
        txt = str(row.get("content") or "").strip()
        if self._MEDIA_RE.match(txt):
            return True
        ct = str(row.get("content_type") or "")
        if ct and ct != "text" and (txt.startswith("[") or not txt):
            return True
        return False

    def _fetch_new_and_context(
        self,
        conn: sqlite3.Connection | None,
        source: str,
        session_id: str,
        after_id: int,
        fresh_since: float,
        max_msgs: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int, int]:
        """Returns (context_rows, new_text_rows_display, text_omitted_count, media_count, next_cursor_max_id_at_now)."""
        if source == "archive":
            sql_new = (
                "SELECT id, role, sender_id, sender_name, content, content_type, timestamp AS ts FROM archive_messages "
                "WHERE session_id = ? AND id > ? AND timestamp >= ? ORDER BY id DESC LIMIT ?"
            )
            sql_ctx = (
                "SELECT id, role, sender_id, sender_name, content, content_type, timestamp AS ts FROM archive_messages "
                "WHERE session_id = ? AND id < ? AND timestamp >= ? ORDER BY id DESC LIMIT ?"
            )
            sql_max = "SELECT MAX(id) AS mx_id FROM archive_messages WHERE session_id = ? AND timestamp <= ?"
        else:
            self.ensure_passive_table()
            sql_new = (
                "SELECT id, role, sender_id, sender_name, content, '' AS content_type, ts FROM passive_chat_log "
                "WHERE session_id = ? AND id > ? AND ts >= ? ORDER BY id DESC LIMIT ?"
            )
            sql_ctx = (
                "SELECT id, role, sender_id, sender_name, content, '' AS content_type, ts FROM passive_chat_log "
                "WHERE session_id = ? AND id < ? AND ts >= ? ORDER BY id DESC LIMIT ?"
            )
            sql_max = "SELECT MAX(id) AS mx_id FROM passive_chat_log WHERE session_id = ? AND ts <= ?"

        now_ts = time.time()
        raw_new_desc = self._query_rows(conn, source, sql_new, sql_new, (session_id, after_id, fresh_since, 1500))
        max_row = self._query_rows(conn, source, sql_max, sql_max, (session_id, now_ts + 3600.0))
        max_id_now = int(max_row[0].get("mx_id") or 0) if max_row else 0
        if max_id_now <= 0:
            max_id_now = max([int(r["id"]) for r in raw_new_desc] + [int(after_id), 0])

        clean_desc = [r for r in raw_new_desc if not self._is_noise(r) and not self._is_media_only(r)]
        media_count = sum(1 for r in raw_new_desc if not self._is_noise(r) and self._is_media_only(r))
        next_cursor = max(int(after_id), max_id_now)

        if int(after_id) == 0:
            first_sample = list(reversed(clean_desc[:max_msgs]))
            return [], first_sample, 0, media_count, next_cursor

        new_display = list(reversed(clean_desc[:max_msgs])) if clean_desc else []
        text_omitted = max(0, len(clean_desc) - len(new_display))
        ctx_clean: list[dict[str, Any]] = []
        if len(clean_desc) < 4:
            anchor_id = int(clean_desc[-1]["id"]) if clean_desc else (int(after_id) if after_id > 0 else 10**18)
            raw_ctx = self._query_rows(conn, source, sql_ctx, sql_ctx, (session_id, anchor_id, fresh_since, 12))
            ctx_clean = [r for r in reversed(raw_ctx) if not self._is_noise(r) and not self._is_media_only(r)]
            ctx_clean = ctx_clean[-4:]
        for r in ctx_clean:
            r["_is_context"] = True
        return ctx_clean, new_display, text_omitted, media_count, next_cursor


    # ------------------------------------------------------------------
    # Formatting helpers (pure Python, deterministic)
    # ------------------------------------------------------------------
    def _is_noise(self, row: dict[str, Any]) -> bool:
        txt = str(row.get("content") or "").strip()
        if not txt or txt in {"[Poke]", "[戳一戳]", "[表情]"}:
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

    def _render_session_lines(
        self,
        rows_ctx: list[dict[str, Any]],
        new_rows: list[dict[str, Any]],
        text_omitted: int,
        bot_names: list[str],
        bot_qq: str,
        rel_labels: dict[str, str],
        now: float,
        max_msgs: int,
    ) -> tuple[list[str], bool]:
        lines: list[str] = []
        any_mention = False
        def _fmt_row(r: dict[str, Any], is_new: bool) -> str:
            nonlocal any_mention
            ts = float(r.get("ts") or now)
            hhmm = datetime.fromtimestamp(ts).strftime("%H:%M")
            txt = str(r.get("content") or "").strip().replace("\n", " ")
            if len(txt) > 160:
                txt = txt[:157] + "…"
            role = str(r.get("role") or "user")
            if role == "assistant":
                return f"  - {hhmm} [你刚才在群里说的]：{txt}"
            sname = str(r.get("sender_name") or r.get("sender_id") or "群友")[:24]
            sid = str(r.get("sender_id") or "")
            tags: list[str] = []
            stg = rel_labels.get(sid, "")
            if stg:
                tags.append(stg)
            if self._is_mention(txt, bot_names, bot_qq):
                tags.append("⚑ 提到你/@你")
                if is_new:
                    any_mention = True
            tag_s = f"（{'·'.join(tags)}）" if tags else ""
            return f"  - {hhmm} {sname}{tag_s}：{txt}"

        if text_omitted and int(text_omitted) > 0:
            lines.append(f"  （更早的 {int(text_omitted)} 条文字消息略）")
        if rows_ctx and new_rows:
            lines.append("  · 前情背景（上次看之前的上下文）：")
            for r in rows_ctx:
                lines.append(_fmt_row(r, False))
            lines.append("  · 上次看后的新消息：")
            for r in new_rows:
                lines.append(_fmt_row(r, True))
        else:
            for r in new_rows:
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
                for g in groups:
                    sid = str(g["session_id"])
                    cur_id = int(cursors.get(sid, 0))
                    rows = self._query_rows(
                        conn, source,
                        "SELECT id, content, content_type FROM archive_messages WHERE session_id = ? AND id > ? AND timestamp >= ? ORDER BY id DESC LIMIT 1500",
                        "SELECT id, content, '' AS content_type FROM passive_chat_log WHERE session_id = ? AND id > ? AND ts >= ? ORDER BY id DESC LIMIT 1500",
                        (sid, cur_id, fresh_since),
                    )
                    clean_n = sum(1 for r in rows if not self._is_noise(r) and not self._is_media_only(r))
                    if clean_n > 0:
                        groups_with_new += 1
                        new_total += clean_n
                    for r in rows:
                        if self._is_mention(str(r.get("content") or ""), bot_names, bot_qq):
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

    def collect_preview(
        self,
        now: float | None = None,
        commit: bool = False,
    ) -> tuple[str, dict[str, int], dict[str, Any]]:
        now_ts = float(now if now is not None else time.time())
        base_stats = {
            "enabled": self._enabled(), "source": "none", "groups_included": 0,
            "total_new_group_msgs": 0, "mentions_count": 0, "private_unread_count": 0, "block_chars": 0,
        }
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
        bot_names = self._bot_names()
        rel_labels = self._rel_label_map()

        session_blocks: list[tuple[int, float, str, int, bool]] = []

        cm = closing(self._open_archive_ro()) if source == "archive" else nullcontext(None)
        with cm as conn:
            bot_qq = self._detect_bot_qq(conn)
            groups = self._list_group_sessions(conn, source, fresh_since, limit=16)
            for g in groups:
                sid = str(g["session_id"])
                gid = str(g.get("group_id") or sid.split(":")[-1])
                last_ts = float(g.get("last_ts") or fresh_since)
                cur_id = int(cursors.get(sid, 0))
                ctx_r, new_rows, text_omit, media_n, next_cur = self._fetch_new_and_context(conn, source, sid, cur_id, fresh_since, max_msgs)
                new_cnt_clean = len(new_rows)
                if new_cnt_clean == 0:
                    next_cursors[sid] = max(cur_id, next_cur)
                    continue
                next_cursors[sid] = max(cur_id, next_cur)
                lines, any_mention = self._render_session_lines(
                    ctx_r, new_rows, int(text_omit or 0), bot_names, bot_qq, rel_labels, now_ts, max_msgs,
                )
                if not lines:
                    continue
                q_label = self._quiet_label(sid, now_ts)
                media_note = f" · 另有 {media_n} 条图片/表情/转发" if media_n > 0 else ""
                new_label = (
                    f"自你上次看后有 {new_cnt_clean} 条新文字消息"
                    if cur_id > 0
                    else f"近期活跃片段（初次浏览参考，{new_cnt_clean} 条文字）"
                )
                header = f"▎群 {gid}（{sid}｜{q_label}）· {new_label}{media_note}"
                score = (1000 if any_mention else 0) + min(new_cnt_clean, 60) * 10
                if q_label != "当前可正常交流":
                    score -= 40  # Still browsable, just rank quiet groups slightly below talkable ones when tied
                blk = header + "\n" + "\n".join(lines)
                session_blocks.append((score, last_ts, blk, new_cnt_clean, any_mention))

            # Private unread section (separate from group browse!)
            priv_pairs: list[tuple[float, str]] = []
            include_priv = cfg_bool(self.config, "chat_browse_include_private_unread", True)
            if include_priv:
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
                    # Must have a user message last (after any assistant message), and older than 180s grace period
                    last_row = rlast[0]
                    if str(last_row.get("role")) == "assistant":
                        continue
                    lts = float(last_row.get("ts") or now_ts)
                    if now_ts - lts < 180.0:
                        continue
                    sname = str(last_row.get("sender_name") or last_row.get("sender_id") or "好友")[:24]
                    age_min = int(max(0, (now_ts - lts) / 60.0))
                    age_zh = f"{age_min}分钟前" if age_min < 60 else f"{age_min // 60}小时{age_min % 60}分钟前" if age_min < 1440 else "1天多前"
                    txt = str(last_row.get("content") or "").strip().replace("\n", " ")
                    if len(txt) > 120:
                        txt = txt[:117] + "…"
                    mention_note = "（⚑ 有提到你）" if self._is_mention(txt, bot_names, bot_qq) else ""
                    priv_pairs.append((float(lts), f"- {sname}{mention_note}（{psid}｜{age_zh}留言）：“{txt}”"))

        # Sort group sessions by priority then recency, select top max_sessions with strict budget
        session_blocks.sort(key=lambda x: (-x[0], -x[1]))
        chosen = session_blocks[:max_sessions]

        header_lines = [
            "[群里最近动态（后台刷消息素材 · 看与不看、接与不接完全由你决定）]",
            "以下是你刚刷到的活跃群近况（已把提到你的群排在前面）。像现实里刷群一样：大多数时间看完不出声很正常；"
            "只有当你对某段话题真有兴致、有话想说或想关心某人时，才调用 send_message_to_user(session=对应的UMO, messages=[...]) 去接话。",
            "注意：接话前先看清那个群正在聊的语境；绝不要把 A 群、私聊或你小屋里的隐私串台到别的群；标了「静默」的群只可看、不要主动发话。",
        ]
        base_header = "\n".join(header_lines)
        priv_sorted = sorted(priv_pairs, key=lambda x: -x[0])[:4]
        priv_header = (
            "\n\n[私聊未读待办]\n以下私聊最后一条是对方发来的、你还没有回复（可决定现在回、放进念头池晚点回，或暂不处理）：\n"
        )
        priv_body_lines = [p[1] for p in priv_sorted]

        # Compute strict budget allocation: private section capped to <= 1100 chars, groups get the rest (never mid-line slice)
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

        budget_for_groups = char_budget - len(base_header) - (len(priv_block) + 2 if priv_block else 0)
        kept_blocks: list[str] = []
        kept_meta: list[tuple[int, bool]] = []
        used_g = 0
        for idx, (_sc, _lt, blk, _ncm, _mflag) in enumerate(chosen):
            add_len = len(blk) + (2 if kept_blocks else 0)
            if used_g + add_len <= budget_for_groups:
                kept_blocks.append(blk)
                kept_meta.append((_ncm, _mflag))
                used_g += add_len
            else:
                # Try trimming oldest lines of this block to fit remaining budget cleanly on line boundaries
                blines = blk.split("\n")
                hline, llines = blines[0], blines[1:]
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
                    kept_meta.append((_ncm, _mflag))
                break

        parts: list[str] = []
        if kept_blocks:
            parts.append(base_header + "\n" + "\n\n".join(kept_blocks))
        if priv_block:
            parts.append(priv_block)
        text = "\n".join(parts).strip()

        # Monotonic cursor progress for groups whose messages were skipped from display by group-count limit? Only commit cursors of included groups?
        # To avoid re-reading skipped groups forever while not skipping new groups unexpectedly: commit all queried active non-blacklisted group cursors.
        stats = {
            "enabled": True,
            "source": source,
            "groups_included": len(kept_blocks),
            "total_new_group_msgs": sum(x[0] for x in kept_meta),
            "mentions_count": sum(1 for x in kept_meta if x[1]),
            "private_unread_count": len(priv_body_lines),
            "block_chars": len(text),
        }
        if commit:
            self.commit_cursors(next_cursors, now=now_ts)
            with self.store._lock:
                import json
                self.store.set_runtime_meta(META_LAST_STATS_KEY, json.dumps({**stats, "ts": now_ts}, ensure_ascii=False))
        return text, next_cursors, stats

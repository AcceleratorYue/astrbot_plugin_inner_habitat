from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .affect_engine import AffectEngine
from .biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState
from .config_utils import call_llm_with_safe_fallback, cfg_bool, cfg_get
from .memory_field import MemoryFieldStore
from .models import CommittedSnapshot, ExtractorHealth, make_id
from .quiet_resolver import QuietHoursResolver
from .space_gm import SpaceGM, _atomic_write_text, _sanitize_untrusted

DREAM_SYSTEM_PROMPT = """你是星澜（海与夜空缝合而成的鲸鱼娘）。现在是深夜睡眠与做梦时间，外界喧嚣静下来了。
你将基于今天白天的零散时间日记碎片、真实经历摘要、未了结的预期落差（emotional_debt）、活跃挂念以及长期记忆碎片，完成两件事：
1. 进行温柔而诚实的「做梦与认知重评（Cognitive Reappraisal）」；
2. 把今天分段记下的时间流水账日记（若有），归档梳理成**一篇完整、连贯、有真实生活质感与情绪弧光的个人日记散文**（合并重复报时和重复的“肚子空/吹风”套话，保留真实发生的人、食物、事件和心态转变）。
3. 如果今天发生了真正值得长期记住的约定、专属称呼或边界认知（0–2 条），写入 `scar_candidates` 并标明来源依据。

【原则】
1. 不编造没发生过的人物或具体聊天原话，只围绕材料里真实发生过的事做梦、重评或整理。
2. 对白天积累的别扭、防备、烦躁或预期落差，如果睡一觉想通了，把对应编号列入 `resolved_debt_indices` 并给出温和重评。
3. 绝不输出任何数值评分。

【严格输出 JSON】
{
  "dream_narrative": "120-260字，带深海/星夜质感与今日碎片重构的梦境片段（第一人称“我”）",
  "polished_daily_diary": "220-480字，将今日零散时间流水账梳理成一篇完整流畅的日终日记（第一人称“我”，自然分段，不要按整点报时）",
  "resolved_debt_indices": [0],
  "reappraisal_note": "<=60字，一句话总结今晚想通了什么或心境松了哪一块",
  "next_day_thought": "<=45字，明天醒来还挂在心上的一件小事（没有则空串）",
  "scar_candidates": [
    {
      "text": "<=50字，今天真正值得长期沉淀的约定/人际事实/界线认知",
      "source_ref": "来自今日日记或评估摘要的具体出处",
      "scope": "#全局"
    }
  ]
}"""


def _pick_diary_archive_target(space_gm: SpaceGM, now_dt: datetime) -> tuple[str, Path] | None:
    """
    Pick the raw daily diary file to archive:
    - During 00:00-05:59, prefer yesterday's unarchived diary first.
    - Otherwise check today's unarchived diary.
    """
    candidates: list[str] = []
    if now_dt.hour < 6:
        candidates.append((now_dt - timedelta(days=1)).strftime("%Y-%m-%d"))
    candidates.append(now_dt.strftime("%Y-%m-%d"))

    for date_key in candidates:
        p = space_gm.diary_dir / f"{date_key}.md"
        if not p.is_file():
            continue
        raw_backup = space_gm.diary_dir / ".raw" / f"{date_key}.raw.md"
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "<!-- ARCHIVED_DIARY -->" in txt and raw_backup.is_file():
            continue
        return date_key, p
    return None


@dataclass(slots=True)
class CircadianStatus:
    phase: str  # awake_active | wind_down | sleeping_dream
    bio_phase: str  # 7-state biorhythm phase (deep_sleep | wind_down | wake_inertia | morning_clear | afternoon_dip | daytime_steady | evening_bright | dark_phase_rest)
    hour: int
    minute: int
    nocturnal_curfew_active: bool
    sleep_pressure: float  # Process S in [0, 1]
    allow_social_autonomous: bool
    dream_due_tonight: bool
    description: str
    biorhythm: BiorhythmState | None = None


def compute_circadian_status(
    *,
    store: MemoryFieldStore,
    quiet_resolver: QuietHoursResolver,
    wind_down_minutes: int = 30,
    sleep_start_hour: int = 0,
    sleep_end_hour: int = 6,
    now: float | None = None,
    persist: bool = False,
) -> CircadianStatus:
    """Couple Borbély Two-Process Biorhythm + Social Energy with quiet_hours nocturnal curfew."""
    now_ts = float(now if now is not None else time.time())
    dt = datetime.fromtimestamp(now_ts)
    hh, mm = dt.hour, dt.minute

    q_admin = quiet_resolver.resolve_target(
        target_umo="napcat:FriendMessage:__circadian_probe__",
        caller_actor_id="__circadian_probe__",
        now=now_ts,
    )
    curfew_active = q_admin.is_nocturnal_curfew

    params = BiorhythmParams(
        sleep_start_hour=float(sleep_start_hour % 24),
        sleep_end_hour=float(sleep_end_hour % 24),
    )
    prev_bio = store.get_biorhythm_state()
    phys = store.get_physiology()
    snap = store.get_committed_snapshot()
    bio = BiorhythmEngine.advance(
        prev_bio,
        now=now_ts,
        phys=phys,
        allostatic_load=float(getattr(snap, "allostatic_load", 0.0) or 0.0),
        curfew_active=curfew_active,
        params=params,
    )
    if persist:
        store.save_biorhythm_state(bio)

    if bio.is_sleeping or curfew_active:
        phase = "sleeping_dream"
        allow_social = False
    elif bio.phase == "wind_down":
        phase = "wind_down"
        allow_social = True
    elif bio.phase == "dark_phase_rest":
        phase = "awake_active"
        allow_social = bio.social_energy >= 0.22
    else:
        phase = "awake_active"
        allow_social = True

    rhythm_desc, _ = BiorhythmEngine.render_non_numeric_cues(bio, phys, now=now_ts)
    desc = f"{dt:%H:%M} [{bio.phase}] {rhythm_desc}"

    today_key = dt.strftime("%Y-%m-%d")
    last_dream = store.get_runtime_meta("last_dream_date", "")
    dream_due = bio.is_sleeping and (last_dream != today_key)

    return CircadianStatus(
        phase=phase,
        bio_phase=bio.phase,
        hour=hh,
        minute=mm,
        nocturnal_curfew_active=curfew_active,
        sleep_pressure=bio.sleep_pressure,
        allow_social_autonomous=allow_social,
        dream_due_tonight=dream_due,
        description=desc,
        biorhythm=bio,
    )



async def compute_circadian_status_async(
    *,
    store: MemoryFieldStore,
    quiet_resolver: QuietHoursResolver,
    wind_down_minutes: int = 30,
    sleep_start_hour: int = 0,
    sleep_end_hour: int = 6,
    now: float | None = None,
    persist: bool = False,
) -> CircadianStatus:
    """Couple Borbély Two-Process Biorhythm + Social Energy with quiet_hours nocturnal curfew."""
    now_ts = float(now if now is not None else time.time())
    dt = datetime.fromtimestamp(now_ts)
    hh, mm = dt.hour, dt.minute

    q_admin = await quiet_resolver.resolve_target_async(
        target_umo="napcat:FriendMessage:__circadian_probe__",
        caller_actor_id="__circadian_probe__",
        now=now_ts,
    )
    curfew_active = q_admin.is_nocturnal_curfew

    params = BiorhythmParams(
        sleep_start_hour=float(sleep_start_hour % 24),
        sleep_end_hour=float(sleep_end_hour % 24),
    )
    prev_bio = store.get_biorhythm_state()
    phys = store.get_physiology()
    snap = store.get_committed_snapshot()
    bio = BiorhythmEngine.advance(
        prev_bio,
        now=now_ts,
        phys=phys,
        allostatic_load=float(getattr(snap, "allostatic_load", 0.0) or 0.0),
        curfew_active=curfew_active,
        params=params,
    )
    if persist:
        store.save_biorhythm_state(bio)

    if bio.is_sleeping or curfew_active:
        phase = "sleeping_dream"
        allow_social = False
    elif bio.phase == "wind_down":
        phase = "wind_down"
        allow_social = True
    elif bio.phase == "dark_phase_rest":
        phase = "awake_active"
        allow_social = bio.social_energy >= 0.22
    else:
        phase = "awake_active"
        allow_social = True

    rhythm_desc, _ = BiorhythmEngine.render_non_numeric_cues(bio, phys, now=now_ts)
    desc = f"{dt:%H:%M} [{bio.phase}] {rhythm_desc}"

    today_key = dt.strftime("%Y-%m-%d")
    last_dream = store.get_runtime_meta("last_dream_date", "")
    dream_due = bio.is_sleeping and (last_dream != today_key)

    return CircadianStatus(
        phase=phase,
        bio_phase=bio.phase,
        hour=hh,
        minute=mm,
        nocturnal_curfew_active=curfew_active,
        sleep_pressure=bio.sleep_pressure,
        allow_social_autonomous=allow_social,
        dream_due_tonight=dream_due,
        description=desc,
        biorhythm=bio,
    )


def _strip_json(raw: str) -> str:
    txt = (raw or "").strip()
    if "```" in txt:
        import re

        m = re.search(r"```(?:json)?\s*(.*?)\s*```", txt, re.DOTALL | re.IGNORECASE)
        if m:
            txt = m.group(1).strip()
    if not txt.startswith("{"):
        s, e = txt.find("{"), txt.rfind("}")
        if s >= 0 and e > s:
            txt = txt[s : e + 1]
    return txt


def _read_recent_digests(space_gm: SpaceGM, since_ts: float, limit: int = 18) -> list[dict[str, Any]]:
    if not space_gm.judge_digest_file.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in reversed(space_gm.judge_digest_file.read_text(encoding="utf-8", errors="replace").splitlines()):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if float(obj.get("ts", 0.0) or 0.0) >= since_ts:
            out.append(obj)
            if len(out) >= limit:
                break
    return list(reversed(out))


DREAM_CLAIM_META_KEY = "dream_inflight_claim_json"
_DREAM_CLAIM_LOCK = threading.Lock()
_DREAM_FALLBACK_META: dict[int, dict[str, str]] = {}
_LM_FALLBACK_LAST_RUN: dict[int, float] = {}


def _meta_get(store: Any, key: str, default: str = "") -> str:
    getter = getattr(store, "get_runtime_meta", None)
    if callable(getter):
        try:
            return str(getter(key, default) or default)
        except Exception:
            return default
    return _DREAM_FALLBACK_META.setdefault(id(store), {}).get(key, default)


def _meta_set(store: Any, key: str, value: str) -> None:
    setter = getattr(store, "set_runtime_meta", None)
    if callable(setter):
        setter(key, str(value))
    else:
        _DREAM_FALLBACK_META.setdefault(id(store), {})[key] = str(value)


def try_claim_dream_date(
    store: Any,
    date_str: str,
    now: float | None = None,
    min_interval_sec: float = 0.0,
    *,
    force: bool = False,
    min_force_interval_sec: float = 1800.0,
    claim_stale_sec: float = 900.0,
) -> tuple[bool, str]:
    """Atomically claim a dream-consolidation slot for ``date_str`` (in-process lock + runtime_meta).

    Returns ``(claimed, reason)``:
    - ``already_done_today``: non-force run when ``last_dream_date`` already equals ``date_str``.
    - ``force_cooldown``: ``force=True`` within ``min_force_interval_sec`` of the last force
      start/completion, or while another forced dream for this date is still in flight.
    - ``inflight_busy``: another non-force dream for this date is currently in flight.
    - ``min_interval_not_reached``: optional ``min_interval_sec`` spacing after last completed dream.
    On claim grant, writes an inflight lease to ``runtime_meta`` (released by caller) and for
    ``force=True`` immediately records ``last_dream_force_ts`` so repeated manual clicks cannot
    fan out LLM calls even before the first run finishes.
    """
    t = float(now if now is not None else time.time())
    dkey = str(date_str or "").strip()
    with _DREAM_CLAIM_LOCK:
        last_dream_date = _meta_get(store, "last_dream_date", "")
        if not force and last_dream_date == dkey and dkey:
            return False, "already_done_today"

        raw_claim = _meta_get(store, DREAM_CLAIM_META_KEY, "")
        if raw_claim:
            try:
                cl = json.loads(raw_claim)
            except Exception:
                cl = {}
            if isinstance(cl, dict) and str(cl.get("date") or "") == dkey and dkey:
                age = t - float(cl.get("ts", 0.0) or 0.0)
                if 0 <= age < max(60.0, float(claim_stale_sec)):
                    return False, "force_cooldown" if force else "inflight_busy"

        last_force_ts = float(_meta_get(store, "last_dream_force_ts", "0") or 0.0)
        last_done_ts = float(_meta_get(store, "last_dream_done_ts", "0") or 0.0)
        if force:
            # Check BOTH force start time and last completion time for cooldown.
            for ref in (last_force_ts, last_done_ts):
                if ref > 0 and (t - ref) < max(0.0, float(min_force_interval_sec)):
                    return False, "force_cooldown"
        elif min_interval_sec > 0 and last_done_ts > 0 and (t - last_done_ts) < float(min_interval_sec):
            return False, "min_interval_not_reached"

        _meta_set(store, DREAM_CLAIM_META_KEY, json.dumps({"date": dkey, "ts": t, "force": bool(force)}, ensure_ascii=False))
        if force:
            _meta_set(store, "last_dream_force_ts", str(t))
        return True, "claimed"


def _release_dream_claim(store: Any, date_str: str) -> None:
    with _DREAM_CLAIM_LOCK:
        raw_claim = _meta_get(store, DREAM_CLAIM_META_KEY, "")
        if not raw_claim:
            return
        try:
            cl = json.loads(raw_claim)
        except Exception:
            cl = {}
        if not isinstance(cl, dict) or str(cl.get("date") or "") == str(date_str):
            try:
                _meta_set(store, DREAM_CLAIM_META_KEY, "")
            except Exception:
                pass


def _read_recent_livingmemory_snippets(
    lm_db_path: Path | None,
    since_ts: float,
    limit: int = 8,
    *,
    session_ids: list[str] | None = None,
) -> list[str]:
    """Read recent active LivingMemory memories with type-consistent epoch SQL filtering.

    Fixes the historic bug where epoch float ``since_ts`` was compared against ISO TEXT
    ``created_at`` (or vice versa) causing SQLite to match months/years of old memories.
    - Dynamically inspects ``PRAGMA table_info(documents)`` for ``metadata`` / ``created_at`` / ``status``.
    - Prefers ``json_extract(metadata, '$.create_time')`` (epoch seconds) and falls back to
      converting ``created_at`` consistently via ``strftime('%s', ...)`` for ISO strings or
      ``CAST`` for numeric epoch strings (never mixes TEXT and REAL comparisons).
    - Excludes deleted/archived/forgotten states and private-visibility memories when no
      explicit ``session_ids`` scope is supplied, and strictly caps ``LIMIT`` (<=50).
    """
    if lm_db_path is None or not lm_db_path.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{lm_db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        try:
            info_rows = con.execute("PRAGMA table_info(documents)").fetchall()
            cols = {str(r[1]) for r in info_rows if len(r) > 1}
            if "text" not in cols:
                return []

            has_meta = "metadata" in cols
            created_epoch: str | None = None
            if "created_at" in cols:
                created_epoch = (
                    "CASE WHEN CAST(created_at AS REAL) > 100000000.0 "
                    "THEN CAST(created_at AS REAL) "
                    "ELSE CAST(strftime('%s', created_at) AS REAL) END"
                )
            ts_expr: str | None = None
            if has_meta:
                meta_ts = "CAST(json_extract(metadata, '$.create_time') AS REAL)"
                ts_expr = f"COALESCE({meta_ts}, {created_epoch})" if created_epoch else meta_ts
            elif created_epoch:
                ts_expr = created_epoch
            if not ts_expr:
                return []

            conds: list[str] = [f"({ts_expr}) IS NOT NULL AND ({ts_expr}) >= ?"]
            params: list[Any] = [float(since_ts)]

            inactive_sql = "('deleted','archived','forgotten','merged','superseded','inactive','tombstoned')"
            if has_meta:
                conds.append(f"COALESCE(json_extract(metadata, '$.status'), 'active') NOT IN {inactive_sql}")
            if "status" in cols:
                conds.append(f"(status IS NULL OR CAST(status AS TEXT) NOT IN {inactive_sql})")

            sids = [str(s).strip() for s in (session_ids or []) if str(s).strip()][:16]
            if has_meta and sids:
                ph = ",".join("?" for _ in sids)
                conds.append(
                    f"(json_extract(metadata, '$.session_id') IN ({ph}) "
                    f"OR json_extract(metadata, '$.source_session_id') IN ({ph}))"
                )
                params.extend(sids)
                params.extend(sids)
            elif has_meta:
                # Without a session scope, never pull explicitly private cross-session notes.
                conds.append("COALESCE(json_extract(metadata, '$.visibility'), 'public') != 'private'")

            lim = max(1, min(int(limit or 8), 50))
            params.append(lim)
            sql = (
                f"SELECT text FROM documents WHERE {' AND '.join(conds)} "
                f"ORDER BY ({ts_expr}) DESC LIMIT ?"
            )
            rows = con.execute(sql, tuple(params)).fetchall()
            return [_sanitize_untrusted(str(r[0] or ""), 150) for r in rows if str(r[0] or "").strip()]
        finally:
            con.close()
    except Exception as exc:
        logger.debug(f"[InnerHabitat] LivingMemory 只读片段查询跳过: {exc}")
        return []


async def trigger_livingmemory_nocturnal_maintenance(
    context: Any,
    *,
    enabled: bool = False,
    min_interval_sec: float = 20 * 3600.0,
    store: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Coordinate with LivingMemory nocturnal maintenance ONLY when explicitly enabled.

    Default ``enabled=False`` is a hard cost guard: LivingMemory's private
    ``consolidation_manager.maybe_run`` and ``atom_lifecycle_manager.run_maintenance`` make
    hidden paid LLM calls, so they are NEVER touched unless the user explicitly opts in
    (config ``dream_lm_maintenance_enabled=True`` / param ``lm_maintenance_enabled=True``).
    Even when enabled, enforces ``min_interval_sec`` (default 20h) between runs.
    """
    if not enabled:
        return {"skipped": True, "reason": "disabled_by_default"}

    now_ts = float(now if now is not None else time.time())
    with _DREAM_CLAIM_LOCK:
        if store is not None and callable(getattr(store, "get_runtime_meta", None)):
            try:
                last_maint = float(store.get_runtime_meta("last_lm_nocturnal_maint_ts", "0") or 0.0)
            except Exception:
                last_maint = 0.0
        else:
            last_maint = float(_LM_FALLBACK_LAST_RUN.get(id(context), 0.0))
        min_gap = max(0.0, float(min_interval_sec))
        if last_maint > 0 and (now_ts - last_maint) < min_gap:
            return {
                "skipped": True,
                "reason": "min_interval_not_reached",
                "remaining_sec": int(max(0.0, last_maint + min_gap - now_ts)),
            }
        # Pre-record attempt timestamp before awaiting external managers to block re-entry.
        if store is not None and callable(getattr(store, "set_runtime_meta", None)):
            try:
                store.set_runtime_meta("last_lm_nocturnal_maint_ts", str(now_ts))
            except Exception:
                pass
        else:
            _LM_FALLBACK_LAST_RUN[id(context)] = now_ts

    summary: dict[str, Any] = {"linked": False, "skipped": False, "consolidation": None, "atom_maintenance": None}
    if context is None or not callable(getattr(context, "get_registered_star", None)):
        summary["reason"] = "context_or_livingmemory_unavailable"
        return summary
    try:
        meta = context.get_registered_star("astrbot_plugin_livingmemory")
        if meta is None or not getattr(meta, "activated", False):
            summary["reason"] = "livingmemory_not_activated"
            return summary
        lm_star = getattr(meta, "star_cls", None)
        init = getattr(lm_star, "initializer", None)
        if lm_star is None or init is None or not getattr(init, "is_initialized", False):
            summary["reason"] = "livingmemory_not_initialized"
            return summary

        summary["linked"] = True
        cm = getattr(init, "consolidation_manager", None)
        if cm is not None and callable(getattr(cm, "maybe_run", None)):
            last_run = float(getattr(cm, "_last_run_at", 0.0) or 0.0)
            if (now_ts - last_run) >= 18 * 3600:
                summary["consolidation"] = await cm.maybe_run("daily")
            else:
                summary["consolidation"] = {"skipped": True, "reason": "recent_run_within_18h"}

        am = getattr(init, "atom_lifecycle_manager", None)
        if am is not None and callable(getattr(am, "run_maintenance", None)):
            summary["atom_maintenance"] = await am.run_maintenance()
    except Exception as exc:
        logger.warning(f"[InnerHabitat] 夜间联动 LivingMemory 整理跳过: {exc}")
        summary["error"] = str(exc)
    return summary


async def run_dream_consolidation_cycle(
    *,
    context: Any,
    health: ExtractorHealth,
    store: MemoryFieldStore,
    space_gm: SpaceGM,
    livingmemory_db_path: Path | None = None,
    force: bool = False,
    now: float | None = None,
    lm_maintenance_enabled: bool = False,
    min_force_interval_sec: float = 1800.0,
    lm_maintenance_min_interval_sec: float = 20 * 3600.0,
    config: Any = None,
    max_provider_attempts: int = 2,
) -> tuple[bool, str, dict[str, Any]]:
    """Nocturnal Sleep & Dream Cycle (transaction/CAS-first, cost-guarded, idempotent).

    Order of side effects:
    1. Claim today's dream slot (non-force same-day dedup; force cooldown default 1800s).
       No LLM is called if already done today or inside force cooldown.
    2. Prepare narrative/diary/reappraisal in memory (LLM once if available, else local template).
       LLM exceptions NEVER raise out of the cycle — they degrade to local deterministic template.
    3. Commit core DB state FIRST (AffectEngine.apply_dream_reappraisal via ``commit_affect_cas``,
       physiology/biorhythm rest, and ``last_dream_date``). If CAS rejects or DB commit fails,
       NO files/thoughts/scars are written and ``last_dream_date`` is NOT set (so no lost dream
       and no half-written file projections).
    4. Only AFTER core DB commits succeed, project files (dream md, diary archive, scars, projection
       rebuild). File write errors are logged as warnings and NEVER cause a full-night LLM re-run.
    5. LivingMemory private maintenance is OFF by default (``lm_maintenance_enabled=False`` /
       config ``dream_lm_maintenance_enabled=False``) because it burns hidden paid LLM tokens.
    """
    now_ts = float(now if now is not None else time.time())
    dt = datetime.fromtimestamp(now_ts)
    today_key = dt.strftime("%Y-%m-%d")

    lm_enabled = bool(lm_maintenance_enabled) or (
        cfg_bool(config, "dream_lm_maintenance_enabled", False) if config is not None else False
    )
    force_cd = max(
        0.0,
        float(
            cfg_get(config, "dream_force_cooldown_sec", min_force_interval_sec)
            if config is not None
            else min_force_interval_sec
        ),
    )

    if not force and store.get_runtime_meta("last_dream_date", "") == today_key:
        return False, f"今晚（{today_key}）已完成过做梦整理循环。", {
            "skipped": True,
            "reason": "already_done_today",
        }

    claimed, claim_reason = try_claim_dream_date(
        store,
        today_key,
        now_ts,
        force=force,
        min_force_interval_sec=force_cd,
    )
    if not claimed:
        if claim_reason == "force_cooldown":
            return False, (
                f"手动强制做梦处于冷却期（最小间隔 {int(force_cd)} 秒，reason=force_cooldown），"
                "为避免重复烧模型本次未调用 LLM。"
            ), {"skipped": True, "reason": "force_cooldown"}
        return False, f"做梦整理本次跳过（reason={claim_reason}）。", {
            "skipped": True,
            "reason": claim_reason,
        }

    try:
        since_ts = now_ts - 24 * 3600.0
        digests = _read_recent_digests(space_gm, since_ts=since_ts, limit=16)
        lm_snippets = _read_recent_livingmemory_snippets(livingmemory_db_path, since_ts=since_ts, limit=8)
        snap: CommittedSnapshot = store.get_committed_snapshot()

        dream_dir = space_gm.life_dir / "做梦"
        dream_file = dream_dir / f"{today_key}.md"

        diary_target = _pick_diary_archive_target(space_gm, dt)
        raw_diary_text = ""
        if diary_target is not None:
            try:
                raw_diary_text = diary_target[1].read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw_diary_text = ""

        dream_narrative = ""
        polished_diary = ""
        reappraisal_note = ""
        resolved_indices: list[int] = []
        next_thought = ""
        scar_candidates: list[dict[str, Any]] = []

        if health.available and health.provider_id and context is not None:
            if callable(getattr(context, "llm_generate_with_fallback", None)) or callable(
                getattr(context, "llm_generate", None)
            ):
                digest_lines = [
                    f"- [{datetime.fromtimestamp(float(d['ts'])):%H:%M}] {(d.get('actor') or {}).get('name', '?')}: "
                    + ("；".join(c.get("concern", "") for c in (d.get("salient_concerns") or [])) or "情绪平稳")
                    for d in digests[-15:]
                ]
                debt_lines = [
                    f"[{idx}] {str(item.get('summary') or '')}"
                    for idx, item in enumerate(snap.emotional_debt or [])
                ]
                raw_excerpt = raw_diary_text[-12000:] if raw_diary_text else "（今日暂无零散日记正文）"
                prompt = (
                    f"时间：{dt:%Y-%m-%d %H:%M}\n"
                    f"待归档日记日期：{diary_target[0] if diary_target else today_key}\n"
                    f"睡前心境底色：{snap.mood_summary_text or '平稳'}\n"
                    f"未解落差与情绪债务：\n" + ("\n".join(debt_lines) if debt_lines else "（无）") + "\n\n"
                    f"今日评估片段：\n" + ("\n".join(digest_lines) if digest_lines else "（今日较安静，暂无记录）") + "\n\n"
                    f"今日零散日记流水（待整理成完整一篇）：\n{raw_excerpt}\n\n"
                    f"今日长期记忆片段（LivingMemory 只读）：\n" + ("\n".join(f"- {s}" for s in lm_snippets) if lm_snippets else "（暂无）")
                )
                try:
                    resp = await call_llm_with_safe_fallback(
                        context,
                        chat_provider_id=health.provider_id,
                        prompt=prompt,
                        system_prompt=DREAM_SYSTEM_PROMPT,
                        fallback_provider_ids=health.fallback_ids or None,
                        max_provider_attempts=max(1, min(int(max_provider_attempts or 2), 2)),
                        cooldown_guard=None,
                    )
                    raw_out = str(getattr(resp, "completion_text", "") or "")
                    parsed = json.loads(_strip_json(raw_out))
                    if isinstance(parsed, dict):
                        dream_narrative = str(parsed.get("dream_narrative") or "").strip()
                        polished_diary = str(
                            parsed.get("polished_daily_diary") or parsed.get("daily_diary_summary") or ""
                        ).strip()
                        reappraisal_note = str(parsed.get("reappraisal_note") or "").strip()
                        resolved_indices = [
                            int(x) for x in (parsed.get("resolved_debt_indices") or []) if isinstance(x, int)
                        ]
                        next_thought = str(parsed.get("next_day_thought") or "").strip()
                        raw_scars = parsed.get("scar_candidates")
                        if isinstance(raw_scars, list):
                            scar_candidates = [x for x in raw_scars if isinstance(x, dict)]
                        elif isinstance(parsed.get("scar_worthy"), dict) and parsed["scar_worthy"].get("should_write"):
                            scar_candidates = [parsed["scar_worthy"]]
                        logger.info(
                            f"[InnerHabitat] 做梦重评 LLM 完成 | provider={health.provider_id} "
                            f"dream_chars={len(dream_narrative)} diary_chars={len(polished_diary)} "
                            f"resolved_debt={len(resolved_indices)} scars={len(scar_candidates)}"
                        )
                except Exception as exc:
                    # LLM failure degrades ONCE to local deterministic template; never retries LLM tonight.
                    logger.warning(f"[InnerHabitat] 做梦重评模型失败/解析降级为本地模板: {type(exc).__name__}: {exc}")
        else:
            logger.warning(
                f"[InnerHabitat] 做梦重评跳过模型调用，使用确定性恢复 | "
                f"available={health.available} provider={health.provider_id!r}"
            )

        if not dream_narrative:
            dream_narrative = (
                "今晚海底安静下来，白天的只言片语像碎贝壳一样慢慢沉到沙底。"
                "那些没接上的话头和微微卡住的地方，在水流里慢慢泡软了边角，好像也没那么尖了。"
            )
        if not reappraisal_note:
            reappraisal_note = "夜深休眠后，白天未消散的紧绷自然缓降"

        dream_md = [
            f"# 星澜的梦境记录 · {today_key}",
            "",
            f"> 记录时间：{dt:%Y-%m-%d %H:%M:%S} | 回顾评估 {len(digests)} 条 | LivingMemory 参考 {len(lm_snippets)} 条",
            "",
            "## 梦境",
            dream_narrative,
            "",
            "## 睡中重评与心绪调适",
            f"- {reappraisal_note}",
        ]
        if next_thought:
            dream_md.append(f"- 留给明天醒来的念头：{next_thought}")

        # ------------------------------------------------------------------
        # Phase A: Core DB commits BEFORE any workspace file writes
        # ------------------------------------------------------------------
        new_snap = AffectEngine.apply_dream_reappraisal(
            snap,
            resolved_debt_indices=resolved_indices,
            reappraisal_note=reappraisal_note,
            now=now_ts,
        )
        turn_seq = store.next_turn_seq()
        accepted, new_ver, reject_reason = store.commit_affect_cas(
            run_id=make_id("dream"),
            umo="space:dream",
            turn_seq=turn_seq,
            base_state_version=snap.state_version,
            evidence_mode="dream_reappraisal",
            new_snapshot=new_snap,
            audit_payload={
                "dream_file": dream_file.name,
                "resolved_debt_indices": resolved_indices,
                "reappraisal_note": reappraisal_note,
                "digests_reviewed": len(digests),
            },
            max_stale_age_sec=86400.0,
        )
        if not accepted:
            # No files, no thoughts, no scars, no last_dream_date -> safe retry later without duplication.
            return False, (
                f"做梦重评数据库 CAS 提交未通过（{reject_reason}），已在写文件前中止，未产生文件副作用。"
            ), {
                "reason": f"cas_rejected:{reject_reason}",
                "cas_accepted": False,
            }

        # Mark date completed in DB immediately after CAS success so file errors never re-run LLM.
        store.set_runtime_meta("last_dream_date", today_key)
        store.set_runtime_meta("last_dream_done_ts", str(now_ts))

        # Restore rested physiological & biorhythm state after dream consolidation
        try:
            with store._lock:
                conn = store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "UPDATE state_physiology SET last_rest_at = ?, touch_trace = '', updated_at = ? WHERE id = 1",
                        (now_ts, now_ts),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
        except Exception as exc:
            logger.warning(f"[InnerHabitat] 做梦后生理休息状态落盘警告（不影响已完成重评）: {exc}")

        try:
            bio_cur = store.get_biorhythm_state()
            bio_cur.social_energy = max(bio_cur.social_energy, 0.92)
            bio_cur.sleep_fragmentation = 0.0
            bio_cur.woken_turns_during_sleep = 0
            bio_cur.updated_at = now_ts
            store.save_biorhythm_state(bio_cur)
        except Exception as exc:
            logger.warning(f"[InnerHabitat] 做梦后生物钟恢复落盘警告: {exc}")

        try:
            store.set_runtime_meta("last_diary_write_ts", str(now_ts))
        except Exception:
            pass

        if next_thought:
            try:
                store.add_thought(
                    thought_id=make_id("dreamth"),
                    content=next_thought[:140],
                    urge_reason="昨夜做梦时留到醒来的惦记",
                    source="dream",
                    now=now_ts,
                )
            except Exception as exc:
                logger.warning(f"[InnerHabitat] 梦境晨起念头入库警告: {exc}")

        # ------------------------------------------------------------------
        # Phase B: File projections AFTER core DB commits (errors logged only)
        # ------------------------------------------------------------------
        file_warnings: list[str] = []
        archived_diary_name = ""
        scars_written = 0

        try:
            dream_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(dream_file, "\n".join(dream_md) + "\n")
        except Exception as exc:
            file_warnings.append(f"dream_file:{exc}")
            logger.warning(f"[InnerHabitat] 梦境文件投影写入失败（DB 已完成，不重跑 LLM）: {exc}")

        try:
            if diary_target is not None:
                target_date, target_path = diary_target
                raw_dir = space_gm.diary_dir / ".raw"
                raw_dir.mkdir(parents=True, exist_ok=True)
                raw_backup_path = raw_dir / f"{target_date}.raw.md"
                if not raw_backup_path.exists() and raw_diary_text.strip():
                    _atomic_write_text(raw_backup_path, raw_diary_text)
                body = polished_diary or f"夜里安静整理了一遍 {target_date} 经过的 {len(digests)} 件事，{reappraisal_note}。"
                archived_md = (
                    f"# 星澜日记 · {target_date}\n\n"
                    f"<!-- ARCHIVED_DIARY -->\n"
                    f"> 夜间做梦归档整理于 {dt:%Y-%m-%d %H:%M}（原始流水碎片已留存于 `.raw/{target_date}.raw.md`）\n\n"
                    f"{body.strip()}\n"
                )
                _atomic_write_text(target_path, archived_md)
                archived_diary_name = target_path.name
            elif polished_diary:
                space_gm.append_diary_entry(f"[睡前整理] {polished_diary}", now=now_ts)
                archived_diary_name = f"{today_key}.md"
        except Exception as exc:
            file_warnings.append(f"diary_archive:{exc}")
            logger.warning(f"[InnerHabitat] 日记归档文件投影写入失败（DB 已完成，不重跑 LLM）: {exc}")

        for sc in scar_candidates[:2]:
            txt = str(sc.get("text") or "").strip()
            src = str(sc.get("source_ref") or f"dream:{today_key}").strip()
            scope = str(sc.get("scope") or "#全局").strip() or "#全局"
            if txt and src:
                try:
                    space_gm.append_scar_entry(
                        content=txt,
                        source_ref=src,
                        trace_type="事实",
                        level="直接",
                        scope_tag=scope,
                        now=now_ts,
                    )
                    scars_written += 1
                except Exception as exc:
                    file_warnings.append(f"scar:{exc}")
                    logger.warning(f"[InnerHabitat] 梦境刻痕写入警告: {exc}")

        # Phase C: LivingMemory private maintenance (disabled by default -> 0 LLM)
        lm_result = await trigger_livingmemory_nocturnal_maintenance(
            context,
            enabled=lm_enabled,
            min_interval_sec=float(lm_maintenance_min_interval_sec),
            store=store,
            now=now_ts,
        )

        try:
            space_gm.rebuild_projections(now=now_ts)
        except Exception as exc:
            logger.warning(f"[InnerHabitat] 做梦后空间投影重建警告: {exc}")

        return True, (
            f"已完成夜间做梦与日记归档整理（梦境 {dream_file.name}"
            + (f"，日记归档 {archived_diary_name}" if archived_diary_name else "")
            + f"）：回顾 {len(digests)} 条评估与 {len(lm_snippets)} 条记忆，"
            f"重评消解 {len(resolved_indices)} 项情绪债务，沉淀刻痕 {scars_written} 条（CAS={accepted}, v{new_ver}）。"
        ), {
            "reason": "completed",
            "dream_file": str(dream_file),
            "archived_diary": archived_diary_name,
            "scars_written": scars_written,
            "digests_reviewed": len(digests),
            "lm_snippets": len(lm_snippets),
            "lm_maintenance": lm_result,
            "state_version": new_ver,
            "cas_accepted": accepted,
            "file_warnings": file_warnings,
        }
    except Exception as exc:
        logger.warning(f"[InnerHabitat] 做梦整理异常中止（未重跑 LLM 循环）: {type(exc).__name__}: {exc}")
        return False, f"做梦整理异常中止（已安全回滚未完成部分）: {exc}", {
            "reason": "exception",
            "error": f"{type(exc).__name__}:{exc}"[:240],
        }
    finally:
        _release_dream_claim(store, today_key)

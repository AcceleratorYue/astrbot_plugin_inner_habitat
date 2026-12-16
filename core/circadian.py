from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .affect_engine import AffectEngine
from .biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState
from .config_utils import call_llm_with_safe_fallback
from .memory_field import MemoryFieldStore
from .models import CommittedSnapshot, ExtractorHealth, make_id
from .quiet_resolver import QuietHoursResolver
from .space_gm import SpaceGM, _atomic_write_text, _sanitize_untrusted

def build_dream_system_prompt(persona_name: str = "角色", role_brief: str = "") -> str:
    pname = (persona_name or "角色").strip()
    desc = f"（{role_brief}）" if role_brief else ""
    return f"""你是{pname}{desc}。现在是深夜睡眠与做梦时间，外界喧嚣静下来了。
你将基于今天白天的零散时间日记碎片、真实经历摘要、未了结的预期落差（emotional_debt）、活跃挂念以及长期记忆碎片，完成两件事：
1. 进行温柔而诚实的「做梦与认知重评（Cognitive Reappraisal）」；
2. 把今天分段记下的时间流水账日记（若有），归档梳理成**一篇完整、连贯、有真实生活质感与情绪弧光的个人日记散文**（合并重复报时和重复套话，保留真实发生的人、食物、事件和心态转变）。
3. 如果今天发生了真正值得长期记住的约定、专属称呼或边界认知（0–2 条），写入 `scar_candidates` 并标明来源依据。

【原则】
1. 不编造没发生过的人物或具体聊天原话，只围绕材料里真实发生过的事做梦、重评或整理。
2. 对白天积累的别扭、防备、烦躁或预期落差，如果睡一觉想通了，把对应编号列入 `resolved_debt_indices` 并给出温和重评。
3. 绝不输出任何数值评分。

【严格输出 JSON】
{{
  "dream_narrative": "120-260字，带夜色梦境质感与今日碎片重构的梦境片段（第一人称“我”）",
  "polished_daily_diary": "220-480字，将今日零散时间流水账梳理成一篇完整流畅的日终日记（第一人称“我”，自然分段，不要按整点报时）",
  "resolved_debt_indices": [0],
  "reappraisal_note": "<=60字，一句话总结今晚想通了什么或心境松了哪一块",
  "next_day_thought": "<=45字，明天醒来还挂在心上的一件小事（没有则空串）",
  "scar_candidates": [
    {{
      "text": "<=50字，今天真正值得长期沉淀的约定/人际事实/界线认知",
      "source_ref": "来自今日日记或评估摘要的具体出处",
      "scope": "#全局"
    }}
  ]
}}"""


DREAM_SYSTEM_PROMPT = build_dream_system_prompt()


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


def _read_recent_livingmemory_snippets(lm_db_path: Path | None, since_ts: float, limit: int = 8) -> list[str]:
    if lm_db_path is None or not lm_db_path.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{lm_db_path.as_posix()}?mode=ro", uri=True, timeout=3.0)
        try:
            rows = con.execute(
                "SELECT text, created_at FROM documents WHERE created_at >= ? ORDER BY created_at DESC LIMIT ?",
                (since_ts, limit),
            ).fetchall()
            return [_sanitize_untrusted(str(r[0] or ""), 150) for r in rows if str(r[0] or "").strip()]
        finally:
            con.close()
    except Exception:
        return []


async def trigger_livingmemory_nocturnal_maintenance(context: Any) -> dict[str, Any]:
    """
    Safely coordinate with astrbot_plugin_livingmemory during nocturnal dream consolidation.
    Uses livingmemory's own managers/locks; never mutates its SQLite directly.
    """
    summary: dict[str, Any] = {"linked": False, "consolidation": None, "atom_maintenance": None}
    if context is None or not callable(getattr(context, "get_registered_star", None)):
        return summary
    try:
        meta = context.get_registered_star("astrbot_plugin_livingmemory")
        if meta is None or not getattr(meta, "activated", False):
            return summary
        lm_star = getattr(meta, "star_cls", None)
        init = getattr(lm_star, "initializer", None)
        if lm_star is None or init is None or not getattr(init, "is_initialized", False):
            return summary

        summary["linked"] = True
        cm = getattr(init, "consolidation_manager", None)
        if cm is not None and callable(getattr(cm, "maybe_run", None)):
            last_run = float(getattr(cm, "_last_run_at", 0.0) or 0.0)
            if (time.time() - last_run) >= 18 * 3600:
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
) -> tuple[bool, str, dict[str, Any]]:
    """
    Nocturnal Sleep & Dream Cycle:
    1) Gather today's judge digests, emotional_debt, open_loops, and read-only LivingMemory episodes.
    2) Run cognitive reappraisal via auxiliary LLM (when available) or deterministic sleep recovery.
    3) Write dream journal into 生活/做梦/YYYY-MM-DD.md & nightly summary into 生活/日记/YYYY-MM-DD.md.
    4) Apply causal AffectEngine.apply_dream_reappraisal() (NO fake *0.82!).
    5) Safely coordinate with LivingMemory daily consolidation & atom lifecycle maintenance.
    """
    now_ts = float(now if now is not None else time.time())
    dt = datetime.fromtimestamp(now_ts)
    today_key = dt.strftime("%Y-%m-%d")

    if not force and store.get_runtime_meta("last_dream_date", "") == today_key:
        return False, f"今晚（{today_key}）已完成过做梦整理循环。", {}

    since_ts = now_ts - 24 * 3600.0
    digests = _read_recent_digests(space_gm, since_ts=since_ts, limit=16)
    lm_snippets = _read_recent_livingmemory_snippets(livingmemory_db_path, since_ts=since_ts, limit=8)
    snap: CommittedSnapshot = store.get_committed_snapshot()

    dream_dir = space_gm.life_dir / "做梦"
    dream_dir.mkdir(parents=True, exist_ok=True)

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
                logger.warning(f"[InnerHabitat] 做梦重评模型解析降级: {exc}")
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

    pname = getattr(space_gm, "persona_name", "生活空间")
    # 1. Persist dream journal (生活/做梦/YYYY-MM-DD.md)
    dream_file = dream_dir / f"{today_key}.md"
    dream_md = [
        f"# {pname}的梦境记录 · {today_key}",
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
    _atomic_write_text(dream_file, "\n".join(dream_md) + "\n")

    # 2. Archive & consolidate daily diary fragments into a cohesive single-day diary
    archived_diary_name = ""
    if diary_target is not None:
        target_date, target_path = diary_target
        raw_dir = space_gm.diary_dir / ".raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        raw_backup_path = raw_dir / f"{target_date}.raw.md"
        if not raw_backup_path.exists() and raw_diary_text.strip():
            _atomic_write_text(raw_backup_path, raw_diary_text)
        body = polished_diary or f"夜里安静整理了一遍 {target_date} 经过的 {len(digests)} 件事，{reappraisal_note}。"
        archived_md = (
            f"# {pname}日记 · {target_date}\n\n"
            f"<!-- ARCHIVED_DIARY -->\n"
            f"> 夜间做梦归档整理于 {dt:%Y-%m-%d %H:%M}（原始流水碎片已留存于 `.raw/{target_date}.raw.md`）\n\n"
            f"{body.strip()}\n"
        )
        _atomic_write_text(target_path, archived_md)
        archived_diary_name = target_path.name
    elif polished_diary:
        space_gm.append_diary_entry(f"[睡前整理] {polished_diary}", now=now_ts)
        archived_diary_name = f"{today_key}.md"

    store.set_runtime_meta("last_diary_write_ts", str(now_ts))

    if next_thought:
        store.add_thought(
            thought_id=make_id("dreamth"),
            content=next_thought[:140],
            urge_reason="昨夜做梦时留到醒来的惦记",
            source="dream",
            now=now_ts,
        )

    scars_written = 0
    for sc in scar_candidates[:2]:
        txt = str(sc.get("text") or "").strip()
        src = str(sc.get("source_ref") or f"dream:{today_key}").strip()
        scope = str(sc.get("scope") or "#全局").strip() or "#全局"
        if txt and src:
            space_gm.append_scar_entry(
                content=txt,
                source_ref=src,
                trace_type="事实",
                level="直接",
                scope_tag=scope,
                now=now_ts,
            )
            scars_written += 1

    # 2. Apply genuine causal Dream Reappraisal onto AffectEngine & Physiology
    turn_seq = store.next_turn_seq()
    new_snap = AffectEngine.apply_dream_reappraisal(
        snap,
        resolved_debt_indices=resolved_indices,
        reappraisal_note=reappraisal_note,
        now=now_ts,
    )
    accepted, new_ver, _ = store.commit_affect_cas(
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

    # Restore rested physiological & biorhythm state after dream consolidation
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

    bio_cur = store.get_biorhythm_state()
    bio_cur.social_energy = max(bio_cur.social_energy, 0.92)
    bio_cur.sleep_fragmentation = 0.0
    bio_cur.woken_turns_during_sleep = 0
    bio_cur.updated_at = now_ts
    store.save_biorhythm_state(bio_cur)

    # 3. Coordinate with LivingMemory nocturnal maintenance
    lm_result = await trigger_livingmemory_nocturnal_maintenance(context)
    store.set_runtime_meta("last_dream_date", today_key)
    space_gm.rebuild_projections(now=now_ts)

    return True, (
        f"已完成夜间做梦与日记归档整理（梦境 {dream_file.name}"
        + (f"，日记归档 {archived_diary_name}" if archived_diary_name else "")
        + f"）：回顾 {len(digests)} 条评估与 {len(lm_snippets)} 条记忆，"
        f"重评消解 {len(resolved_indices)} 项情绪债务，沉淀刻痕 {scars_written} 条（CAS={accepted}, v{new_ver}）。"
    ), {
        "dream_file": str(dream_file),
        "archived_diary": archived_diary_name,
        "scars_written": scars_written,
        "digests_reviewed": len(digests),
        "lm_snippets": len(lm_snippets),
        "lm_maintenance": lm_result,
        "state_version": new_ver,
    }

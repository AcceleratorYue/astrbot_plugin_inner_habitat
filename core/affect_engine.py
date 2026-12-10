from __future__ import annotations

import math
from typing import Any

from .models import AppraisalResult, CommittedSnapshot, SalientConcern, TurnEvidence, make_id

# Non-numeric persistence -> internal tension increment
PERSISTENCE_IMPULSE = {
    "fleeting": 0.35,
    "lingering": 0.65,
    "deep": 1.00,
}

# Opposite direction pairs for FadeMem-inspired competition
OPPOSITE_DIRECTIONS: dict[str, set[str]] = {
    "approach": {"guard", "withdraw", "irritated"},
    "care": {"irritated", "withdraw"},
    "guard": {"approach", "care"},
    "withdraw": {"approach", "care"},
    "irritated": {"approach", "care"},
    "curious": set(),
}

NEGATIVE_DIRECTIONS = {"guard", "withdraw", "irritated"}

DIRECTION_ZH = {
    "approach": "想亲近搭话",
    "care": "有点挂念在意",
    "curious": "心里勾起了好奇",
    "guard": "心里微存防备",
    "withdraw": "想往后退一步静一静",
    "irritated": "心里微微有点别扭烦躁",
}

FAST_HALF_LIFE_SEC = 2.5 * 3600.0
SLOW_HALF_LIFE_SEC = 18.0 * 3600.0
DEBT_HALF_LIFE_SEC = 16.0 * 3600.0
HYSTERESIS_THRESHOLD = 0.55
ALLOSTASIS_HOURS_THRESHOLD = 4.0
ALLOSTASIS_STREAK_THRESHOLD = 6


def _decay_factor(dt_sec: float, half_life_sec: float) -> float:
    if dt_sec <= 0 or half_life_sec <= 0:
        return 1.0
    return math.pow(0.5, dt_sec / half_life_sec)


def _clamp(val: float, lo: float = 0.0, hi: float = 1.8) -> float:
    return max(lo, min(hi, val))


def _update_open_loops(
    existing: list[dict[str, Any]],
    action: dict[str, str],
    now: float,
) -> list[dict[str, Any]]:
    op = str(action.get("op") or "none").lower()
    summary = str(action.get("summary") or "").strip()
    loops = [dict(x) for x in existing if isinstance(x, dict)]
    if op == "none" or not summary:
        return loops[:6]
    if op == "add":
        # Avoid near-duplicate summaries
        for item in loops:
            if item.get("summary") == summary:
                item["updated_at"] = now
                return loops[:6]
        loops.insert(0, {"id": make_id("loop"), "summary": summary, "created_at": now, "updated_at": now})
    elif op == "resolve":
        key_tokens = [tok for tok in (summary[:6], summary[-4:]) if len(tok) >= 2]
        filtered = [
            item
            for item in loops
            if summary not in str(item.get("summary", ""))
            and str(item.get("summary", "")) not in summary
            and not any(tok in str(item.get("summary", "")) for tok in key_tokens)
        ]
        loops = filtered
    elif op == "revise":
        if loops:
            loops[0]["summary"] = summary
            loops[0]["updated_at"] = now
        else:
            loops.insert(0, {"id": make_id("loop"), "summary": summary, "created_at": now, "updated_at": now})
    return loops[:6]


def _render_mood_summary(
    fast_tensions: dict[str, Any],
    slow_mood: dict[str, Any],
    allostatic_drive: str,
) -> str:
    """
    Synthesize natural, non-numeric mood text.
    Strictly preserves coexisting tensions (never averages opposing feelings to 'calm').
    """
    active_fast: list[tuple[str, float, str]] = []
    for direction, slot in fast_tensions.items():
        if not isinstance(slot, dict):
            continue
        lvl = float(slot.get("level", 0.0) or 0.0)
        if lvl >= 0.28:
            concern = str(slot.get("concern") or "").strip()
            active_fast.append((direction, lvl, concern))
    active_fast.sort(key=lambda x: -x[1])

    phrases: list[str] = []
    if active_fast:
        top_dir, _, top_concern = active_fast[0]
        base = DIRECTION_ZH.get(top_dir, top_dir)
        # Check if an opposing direction is ALSO active — preserve tension!
        opposites = OPPOSITE_DIRECTIONS.get(top_dir, set())
        opp_hit = next((x for x in active_fast[1:] if x[0] in opposites and x[1] >= 0.28), None)
        if opp_hit is not None:
            opp_phrase = DIRECTION_ZH.get(opp_hit[0], opp_hit[0])
            phrases.append(f"心里同时在拉扯：一方面{base}，另一方面又{opp_phrase}")
        elif top_concern:
            phrases.append(f"因「{top_concern}」而{base}")
        else:
            phrases.append(base)

    # Slow mood background with hysteresis
    slow_vals = slow_mood.get("levels") or {}
    if isinstance(slow_vals, dict) and slow_vals:
        top_slow_dir, top_slow_val = max(
            ((k, float(v)) for k, v in slow_vals.items()),
            key=lambda kv: kv[1],
            default=("", 0.0),
        )
        if top_slow_val >= HYSTERESIS_THRESHOLD:
            slow_zh = DIRECTION_ZH.get(top_slow_dir, "")
            if slow_zh and (not active_fast or active_fast[0][0] != top_slow_dir):
                phrases.append(f"最近整体底色偏向{slow_zh}")

    if allostatic_drive:
        phrases.append(allostatic_drive)

    return "；".join(phrases)


def _derive_arousal_tier(concerns: list[SalientConcern], prev_check: str) -> str:
    if prev_check == "sharp_gap" or any(c.persistence == "deep" for c in concerns):
        return "high"
    if any(c.persistence == "lingering" for c in concerns) or prev_check == "mild_gap":
        return "mid"
    return "low"


def _derive_mention_policy(concerns: list[SalientConcern], arousal_tier: str) -> str:
    dirs = {c.direction for c in concerns}
    if "guard" in dirs or "withdraw" in dirs:
        return "tone_only"
    if arousal_tier == "high":
        return "soft_echo"
    return "soft_echo"


class AffectEngine:
    """Dual-timescale concern & tension dynamics with allostatic negative feedback."""

    @staticmethod
    def evolve_snapshot(
        prev: CommittedSnapshot,
        appraisal: AppraisalResult,
        ev: TurnEvidence,
        *,
        now: float,
        prev_expectation: str | None = None,
    ) -> tuple[CommittedSnapshot, dict[str, Any]]:
        dt = max(0.0, now - (prev.updated_at or now))
        fast_decay = _decay_factor(dt, FAST_HALF_LIFE_SEC)
        slow_decay = _decay_factor(dt, SLOW_HALF_LIFE_SEC)
        debt_decay = _decay_factor(dt, DEBT_HALF_LIFE_SEC)

        # 1. Decay fast tension slots
        fast_tensions: dict[str, Any] = {}
        for direction, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            lvl = float(slot.get("level", 0.0) or 0.0) * fast_decay
            if lvl >= 0.08:
                fast_tensions[direction] = {
                    "level": round(lvl, 4),
                    "concern": str(slot.get("concern") or ""),
                    "anchor": str(slot.get("anchor") or ""),
                    "updated_at": float(slot.get("updated_at", now)),
                }

        # 2. Apply new salient concerns + FadeMem conflict competition
        for c in appraisal.salient_concerns:
            impulse = PERSISTENCE_IMPULSE.get(c.persistence, 0.35)
            for opp in OPPOSITE_DIRECTIONS.get(c.direction, set()):
                if opp in fast_tensions:
                    # Dampen competing older impulse gently without erasing genuine tension
                    fast_tensions[opp]["level"] = round(
                        fast_tensions[opp]["level"] * 0.72, 4
                    )
            cur = fast_tensions.get(c.direction, {"level": 0.0})
            prev_lvl = float(cur.get("level", 0.0) or 0.0)
            # Saturating reinforcement
            new_lvl = _clamp(prev_lvl + impulse * (1.0 - min(0.85, prev_lvl / 1.8)))
            fast_tensions[c.direction] = {
                "level": round(new_lvl, 4),
                "concern": c.concern,
                "anchor": c.anchor,
                "updated_at": now,
            }

        # 3. Second-order Slow Mood Field (EMA + momentum velocity + hysteresis)
        prev_slow = prev.slow_mood or {}
        prev_levels = dict(prev_slow.get("levels") or {})
        prev_vel = dict(prev_slow.get("velocity") or {})
        new_levels: dict[str, float] = {}
        new_vel: dict[str, float] = {}

        all_dirs = set(prev_levels.keys()) | set(fast_tensions.keys())
        for d in all_dirs:
            s_old = float(prev_levels.get(d, 0.0) or 0.0) * slow_decay
            v_old = float(prev_vel.get(d, 0.0) or 0.0) * 0.6
            f_cur = float((fast_tensions.get(d) or {}).get("level", 0.0) or 0.0)
            # First-order pull + second-order momentum
            alpha = 0.22
            delta = alpha * (f_cur - s_old)
            v_new = 0.55 * v_old + 0.45 * delta
            s_new = _clamp(s_old + delta + 0.35 * v_new, 0.0, 1.4)
            if s_new >= 0.05:
                new_levels[d] = round(s_new, 4)
                new_vel[d] = round(v_new, 4)

        slow_mood = {"levels": new_levels, "velocity": new_vel}

        # 4. Open loops & Emotional Debt (with APE prediction gap sensitivity)
        open_loops = _update_open_loops(prev.open_loops, appraisal.open_loop_action, now)
        debt_list: list[dict[str, Any]] = []
        for item in prev.emotional_debt or []:
            if not isinstance(item, dict):
                continue
            w = float(item.get("weight", 0.0) or 0.0) * debt_decay
            if w >= 0.12:
                copy_item = dict(item)
                copy_item["weight"] = round(w, 4)
                debt_list.append(copy_item)

        prev_check = str(appraisal.expectation_next.get("prev_check") or "none")
        effective_prev_exp = (
            prev.last_expectation if prev_expectation is None else prev_expectation
        )
        if prev_check == "sharp_gap" and effective_prev_exp:
            debt_list.insert(
                0,
                {
                    "summary": f"刚才与预期「{effective_prev_exp}」落空了",
                    "weight": 0.85,
                    "ts": now,
                },
            )
        debt_list = debt_list[:5]

        # 5. Allostatic Negative-Feedback Regulator (anti-echo-chamber)
        neg_slow_peak = max((new_levels.get(d, 0.0) for d in NEGATIVE_DIRECTIONS), default=0.0)
        if neg_slow_peak >= HYSTERESIS_THRESHOLD:
            neg_streak_turns = prev.negative_streak_turns + 1
            neg_streak_since = prev.negative_streak_since or now
        else:
            neg_streak_turns = 0
            neg_streak_since = 0.0

        allostatic_drive = ""
        if neg_streak_turns >= ALLOSTASIS_STREAK_THRESHOLD or (
            neg_streak_since > 0 and (now - neg_streak_since) >= ALLOSTASIS_HOURS_THRESHOLD * 3600.0
        ):
            allostatic_drive = (
                "连续绷着有点耗神了，心里想自己退回安静角落吹吹风、写点碎碎念或搞点小东西换口气"
            )
            # Softly vent stuck negative slow momentum toward baseline so regulation takes hold
            for d in NEGATIVE_DIRECTIONS:
                if d in new_levels:
                    new_levels[d] = round(new_levels[d] * 0.82, 4)

        mood_summary = _render_mood_summary(fast_tensions, slow_mood, allostatic_drive)
        last_exp = str(appraisal.expectation_next.get("expect") or "")
        if not last_exp and appraisal.is_emotionally_neutral:
            last_exp = ""

        # Keep protective stance_hint if non-empty; clear stale stance when turn is neutral
        stance_hint = appraisal.stance_hint
        other_intent = appraisal.other_intent_tom

        new_snap = CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=ev.turn_seq,
            fast_tensions=fast_tensions,
            slow_mood=slow_mood,
            open_loops=open_loops,
            emotional_debt=debt_list,
            allostatic_drive=allostatic_drive,
            stance_hint=stance_hint,
            other_intent_tom=other_intent,
            mood_summary_text=mood_summary,
            last_expectation=last_exp,
            negative_streak_turns=neg_streak_turns,
            negative_streak_since=neg_streak_since,
            updated_at=now,
        )

        arousal_tier = _derive_arousal_tier(appraisal.salient_concerns, prev_check)
        mention_policy = _derive_mention_policy(appraisal.salient_concerns, arousal_tier)
        episode_meta = {
            "arousal_tier": arousal_tier,
            "ape_level": prev_check,
            "mention_policy": mention_policy,
            "salience": 0.9 if arousal_tier == "high" else (0.6 if arousal_tier == "mid" else 0.3),
        }
        return new_snap, episode_meta

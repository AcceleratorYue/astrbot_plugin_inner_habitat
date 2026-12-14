from __future__ import annotations

import math
from typing import Any

from .models import (
    AppraisalResult,
    CommittedSnapshot,
    DynamicsParams,
    SalientConcern,
    TurnEvidence,
    make_id,
)

# Evidence-grounded salience impulse weights
PERSISTENCE_IMPULSE = {
    "fleeting": 0.35,
    "lingering": 0.65,
    "deep": 1.00,
}

EVIDENCE_WEIGHT = {
    "explicit_cot": 1.00,
    "clear_utterance": 0.85,
    "behavioral_cue": 0.70,
}

RANK_DECAY = (1.0, 0.85, 0.72)

# Decoupled opposition:
# - Routine guard/withdraw NEVER erodes genuine approach/care;
# - Only sustained irritation gently dampens approach, while warmth actively soothes residual strain.
OPPOSITE_DIRECTIONS: dict[str, set[str]] = {
    "approach": {"irritated"},
    "care": {"irritated", "guard", "withdraw"},
    "guard": set(),
    "withdraw": set(),
    "irritated": {"approach"},
    "curious": set(),
}

POSITIVE_DIRECTIONS = {"approach", "care"}
NEGATIVE_DIRECTIONS = {"guard", "withdraw", "irritated"}

STRAIN_DIRECTION_WEIGHT = {
    "irritated": 1.00,
    "withdraw": 1.00,
    "guard": 0.60,
}

DIRECTION_ZH = {
    "approach": "想亲近搭话",
    "care": "有点挂念在意",
    "curious": "心里勾起了好奇",
    "guard": "心里微存防备",
    "withdraw": "想往后退一步静一静",
    "irritated": "心里微微有点别扭烦躁",
}

POLICY_DESCRIPTIONS = {
    "cognitive_reappraisal": "积攒了不少没理清的预期落差，想找一段安静时间重盘一下今天的事、看开些",
    "attentional_deployment": "心里一直绷着有点累，想把注意力挪到桌面物件、画画或手边小事上缓一缓",
    "situation_retreat": "持续紧绷且精力消耗偏高，想悄悄退回安静的海天交界处吹风独处、少凑热闹",
    "expression_modulation": "心里还留着防备与别扭，先稳住外显分寸与语气边界、不急着把情绪全倒出来",
}

DEFAULT_PARAMS = DynamicsParams()


def _decay_factor(dt_sec: float, half_life_sec: float) -> float:
    if dt_sec <= 0 or half_life_sec <= 0:
        return 1.0
    return math.pow(0.5, dt_sec / half_life_sec)


def _clamp(val: float, lo: float = 0.0, hi: float = 1.8) -> float:
    return max(lo, min(hi, val))


def _bigram_jaccard(a: str, b: str) -> float:
    sa = {a[i : i + 2] for i in range(max(0, len(a) - 1))} if len(a) >= 2 else ({a} if a else set())
    sb = {b[i : i + 2] for i in range(max(0, len(b) - 1))} if len(b) >= 2 else ({b} if b else set())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def _loops_overlap(a: str, b: str, *, jaccard_thr: float = 0.45) -> bool:
    if not a or not b:
        return False
    if a == b or a in b or b in a or _bigram_jaccard(a, b) >= jaccard_thr:
        return True
    # Also detect shared >=7-char core tail/subclause (e.g., "...；续挂待维C回音（问候+考试）")
    if len(a) >= 7 and len(b) >= 7:
        for i in range(0, len(a) - 6):
            sub = a[i : i + 7]
            if sub in b:
                return True
    return False


def _update_open_loops(
    existing: list[dict[str, Any]],
    action: dict[str, str],
    now: float,
    *,
    ttl_hours: float = 72.0,
) -> list[dict[str, Any]]:
    op = str(action.get("op") or "none").lower()
    summary = str(action.get("summary") or "").strip()
    cutoff = now - max(1.0, ttl_hours) * 3600.0
    loops: list[dict[str, Any]] = []
    for x in existing:
        if not isinstance(x, dict):
            continue
        ts_ref = float(x.get("updated_at") or x.get("created_at") or now)
        if ts_ref < cutoff:
            continue
        s_txt = str(x.get("summary") or "").strip()
        if not s_txt:
            continue
        if any(_loops_overlap(s_txt, str(k.get("summary") or ""), jaccard_thr=0.45) for k in loops):
            continue
        loops.append(dict(x))

    if op == "none" or not summary:
        return loops[:6]
    if op == "add":
        for i, item in enumerate(loops):
            old_s = str(item.get("summary") or "")
            if _loops_overlap(old_s, summary, jaccard_thr=0.42):
                item["summary"] = summary
                item["updated_at"] = now
                if i > 0:
                    loops.insert(0, loops.pop(i))
                return loops[:6]
        loops.insert(0, {"id": make_id("loop"), "summary": summary, "created_at": now, "updated_at": now})
    elif op == "resolve":
        key_tokens = [tok for tok in (summary[:6], summary[-4:]) if len(tok) >= 2]
        loops = [
            item
            for item in loops
            if not _loops_overlap(summary, str(item.get("summary", "")), jaccard_thr=0.38)
            and not any(tok in str(item.get("summary", "")) for tok in key_tokens)
        ]
    elif op == "revise":
        best_idx = -1
        best_sim = 0.0
        for i, item in enumerate(loops):
            sim = _bigram_jaccard(summary, str(item.get("summary", "")))
            if sim > best_sim:
                best_sim = sim
                best_idx = i
        if best_idx >= 0 and best_sim >= 0.25:
            loops[best_idx]["summary"] = summary
            loops[best_idx]["updated_at"] = now
            if best_idx > 0:
                loops.insert(0, loops.pop(best_idx))
        elif loops:
            loops[0]["summary"] = summary
            loops[0]["updated_at"] = now
        else:
            loops.insert(0, {"id": make_id("loop"), "summary": summary, "created_at": now, "updated_at": now})
    return loops[:6]


update_open_loops = _update_open_loops


def compute_allostatic_load(
    slow_levels: dict[str, float],
    debt_list: list[dict[str, Any]],
    *,
    fatigue_level: float = 0.0,
    params: DynamicsParams = DEFAULT_PARAMS,
) -> float:
    """
    Predictive Interoceptive Allostasis (inspired by Caria & Pezzulo 2026):
    L_allo = w_strain * max(0, E_strain - setpoint) + w_fatigue * fatigue + w_debt * sum(debt)
    """
    neg_vals = sorted(
        (
            float(slow_levels.get(d, 0.0) or 0.0) * STRAIN_DIRECTION_WEIGHT.get(d, 1.0)
            for d in NEGATIVE_DIRECTIONS
        ),
        reverse=True,
    )
    e_strain = (neg_vals[0] + 0.35 * sum(neg_vals[1:])) if neg_vals else 0.0
    strain_excess = max(0.0, e_strain - params.setpoint_sustainable)
    debt_sum = sum(float(item.get("weight", 0.0) or 0.0) for item in debt_list if isinstance(item, dict))
    debt_norm = min(1.5, debt_sum)
    load = (
        params.weight_strain * strain_excess
        + params.weight_fatigue * max(0.0, min(1.0, fatigue_level))
        + params.weight_debt * debt_norm
    )
    return round(load, 4)


def select_efe_regulation_policy(
    *,
    allostatic_load: float,
    slow_levels: dict[str, float],
    debt_list: list[dict[str, Any]],
    fatigue_level: float,
    items_active_count: int = 0,
    thoughts_active_count: int = 0,
    is_wind_down_or_sleep: bool = False,
    params: DynamicsParams = DEFAULT_PARAMS,
) -> tuple[str, str]:
    """
    Approximate Expected Free Energy (EFE) policy selection across 4 Gross regulation strategies:
    G(pi) = pragmatic_cost(pi) + epistemic_risk(pi) - expected_load_reduction(pi)
    Selects argmin_pi G(pi). Does NOT arbitrarily mutate internal levels here;
    actual attenuation happens only when the chosen regulatory action executes!
    """
    if not params.use_allostasis or allostatic_load < params.allostasis_load_threshold:
        return "", ""

    debt_sum = sum(float(item.get("weight", 0.0) or 0.0) for item in debt_list if isinstance(item, dict))
    neg_peak = max((float(slow_levels.get(d, 0.0) or 0.0) for d in NEGATIVE_DIRECTIONS), default=0.0)

    # Lower G = more preferred policy
    g_scores: dict[str, float] = {}

    # 1. Cognitive Reappraisal: best when unresolved debt is prominent or during wind-down/sleep
    reapp_reduction = 0.55 * min(1.5, debt_sum) + (0.45 if is_wind_down_or_sleep else 0.15)
    g_scores["cognitive_reappraisal"] = 0.35 + (0.20 if neg_peak > 0.85 else 0.0) - reapp_reduction

    # 2. Attentional Deployment: best when concrete space affordances (items/thoughts) are present
    has_anchors = 1.0 if (items_active_count > 0 or thoughts_active_count > 0) else 0.0
    att_reduction = 0.45 * has_anchors + 0.30 * min(1.0, neg_peak)
    g_scores["attentional_deployment"] = (0.30 if has_anchors else 0.85) - att_reduction

    # 3. Situation Retreat: best when fatigue & strain are both elevated or late at night
    retreat_reduction = 0.55 * max(fatigue_level, 0.25 if is_wind_down_or_sleep else 0.0) + 0.45 * min(1.2, neg_peak)
    g_scores["situation_retreat"] = 0.38 - retreat_reduction

    # 4. Expression Modulation: fallback protective poise when strain is moderate without retreat cues
    expr_reduction = 0.40 * min(1.0, neg_peak)
    g_scores["expression_modulation"] = 0.42 + 0.25 * fatigue_level - expr_reduction

    chosen = min(g_scores.items(), key=lambda kv: kv[1])[0]
    return chosen, POLICY_DESCRIPTIONS[chosen]


def _render_mood_summary(
    fast_tensions: dict[str, Any],
    slow_mood: dict[str, Any],
    allostatic_drive: str,
    hysteresis_threshold: float = 0.50,
    *,
    allow_slow_bias: bool = True,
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
        opposites = OPPOSITE_DIRECTIONS.get(top_dir, set())
        opp_hit = next((x for x in active_fast[1:] if x[0] in opposites and x[1] >= 0.28), None)
        # Preserve classic mixed-tension phrasing when guard/withdraw co-occur alongside approach/care
        if opp_hit is None and top_dir in POSITIVE_DIRECTIONS:
            opp_hit = next((x for x in active_fast[1:] if x[0] in NEGATIVE_DIRECTIONS and x[1] >= 0.28), None)
        elif opp_hit is None and top_dir in NEGATIVE_DIRECTIONS:
            opp_hit = next((x for x in active_fast[1:] if x[0] in POSITIVE_DIRECTIONS and x[1] >= 0.28), None)
        if opp_hit is not None:
            opp_phrase = DIRECTION_ZH.get(opp_hit[0], opp_hit[0])
            phrases.append(f"心里同时在拉扯：一方面{base}，另一方面又{opp_phrase}")
        elif top_concern:
            phrases.append(f"因「{top_concern}」而{base}")
        else:
            phrases.append(base)
        # If top tension is neutral curiosity, don't let it shadow active positive warmth!
        if top_dir == "curious":
            pos_hit = next((x for x in active_fast[1:] if x[0] in POSITIVE_DIRECTIONS and x[1] >= 0.28), None)
            if pos_hit is not None:
                p_zh = DIRECTION_ZH.get(pos_hit[0], pos_hit[0])
                p_con = pos_hit[2]
                phrases.append(f"同时心底因「{p_con}」而{p_zh}" if p_con else f"同时心底{p_zh}")

    slow_vals = slow_mood.get("levels") or {}
    if allow_slow_bias and isinstance(slow_vals, dict) and slow_vals:
        top_slow_dir, top_slow_val = max(
            ((k, float(v)) for k, v in slow_vals.items()),
            key=lambda kv: kv[1],
            default=("", 0.0),
        )
        if top_slow_val >= hysteresis_threshold:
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


def _derive_mention_policy(concerns: list[SalientConcern], arousal_tier: str, policy: str = "") -> str:
    """
    Four visibility policies consumed downstream by Projector:
    - tone_only: genuine defensive restraint / retreat -> keep boundary & undertone only
    - explicit_share: strong positive/relational arousal -> openly share warmth/affection
    - warm_express: mild/moderate positive mood -> let warmth & friendliness surface naturally
    - soft_echo: default gentle background nuance
    """
    dirs = {c.direction for c in concerns}
    has_pos = bool(dirs & POSITIVE_DIRECTIONS)
    has_hard_irr = any(c.direction == "irritated" and c.persistence != "fleeting" for c in concerns)
    if policy == "situation_retreat":
        return "tone_only"
    if has_pos and not has_hard_irr:
        if arousal_tier == "high" or sum(1 for c in concerns if c.direction in POSITIVE_DIRECTIONS) >= 2:
            return "explicit_share"
        return "warm_express"
    if policy == "expression_modulation" or (bool(dirs & NEGATIVE_DIRECTIONS) and not has_pos):
        return "tone_only"
    if arousal_tier == "high" and "curious" in dirs and "irritated" not in dirs:
        return "explicit_share"
    return "soft_echo"


class AffectEngine:
    """Dual-timescale concern dynamics + Active-Inference allostatic regulation."""

    @staticmethod
    def evolve_snapshot(
        prev: CommittedSnapshot,
        appraisal: AppraisalResult,
        ev: TurnEvidence,
        *,
        now: float,
        prev_expectation: str | None = None,
        fatigue_level: float = 0.0,
        items_active_count: int = 0,
        thoughts_active_count: int = 0,
        is_wind_down_or_sleep: bool = False,
        update_global_loops: bool = True,
        relation_stage: str = "",
        relation_playfulness: float = 0.0,
        params: DynamicsParams = DEFAULT_PARAMS,
    ) -> tuple[CommittedSnapshot, dict[str, Any]]:
        dt = max(0.0, now - (prev.updated_at or now))
        fast_decay_neg = _decay_factor(dt, params.fast_half_life_sec)
        fast_decay_pos = _decay_factor(dt, params.fast_half_life_sec * 1.50)
        slow_decay_neg = _decay_factor(dt, params.slow_half_life_sec)
        slow_decay_pos = _decay_factor(dt, params.slow_half_life_sec * 1.25)
        debt_decay = _decay_factor(dt, params.debt_half_life_sec)

        # 1. Fast tension pool decay (positive lingers 1.5x gentler)
        fast_tensions: dict[str, Any] = {}
        for direction, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            df = fast_decay_pos if direction in POSITIVE_DIRECTIONS else fast_decay_neg
            lvl = float(slot.get("level", 0.0) or 0.0) * df
            if lvl >= 0.08:
                fast_tensions[direction] = {
                    "level": round(lvl, 4),
                    "concern": str(slot.get("concern") or ""),
                    "anchor": str(slot.get("anchor") or ""),
                    "updated_at": float(slot.get("updated_at", now)),
                }

        # 2. Evidence-weighted salient concern injection + balanced cross-inhibition
        high_trust_peer = relation_stage in {"挚友", "偏爱"} or relation_playfulness >= 0.55
        for idx, c in enumerate(appraisal.salient_concerns):
            base_imp = PERSISTENCE_IMPULSE.get(c.persistence, 0.35)
            ev_w = EVIDENCE_WEIGHT.get(getattr(c, "evidence_type", "clear_utterance"), 0.85)
            rank_w = RANK_DECAY[idx] if idx < len(RANK_DECAY) else 0.60
            pos_boost = 1.18 if c.direction in POSITIVE_DIRECTIONS else 1.0
            # High-trust peers enjoy a playful banter buffer against fleeting irritation
            if high_trust_peer and c.direction == "irritated" and c.persistence == "fleeting":
                pos_boost = 0.45
            impulse = base_imp * ev_w * rank_w * pos_boost

            for opp in OPPOSITE_DIRECTIONS.get(c.direction, set()):
                if opp in fast_tensions:
                    if c.direction == "irritated" and c.persistence == "fleeting":
                        continue
                    damp = 0.78 if c.direction in POSITIVE_DIRECTIONS else 0.86
                    fast_tensions[opp]["level"] = round(fast_tensions[opp]["level"] * damp, 4)

            cur = fast_tensions.get(c.direction, {"level": 0.0})
            prev_lvl = float(cur.get("level", 0.0) or 0.0)
            new_lvl = _clamp(prev_lvl + impulse * (1.0 - min(0.85, prev_lvl / 1.8)))
            fast_tensions[c.direction] = {
                "level": round(new_lvl, 4),
                "concern": c.concern,
                "anchor": c.anchor,
                "updated_at": now,
            }

        # 3. Second-order Slow Mood Field (EMA + optional momentum velocity)
        # Note: neutral turns only allow natural exponential decay without letting lingering fast_tensions re-pump slow_mood.
        prev_slow = prev.slow_mood or {}
        prev_levels = dict(prev_slow.get("levels") or {})
        prev_vel = dict(prev_slow.get("velocity") or {})
        new_levels: dict[str, float] = {}
        new_vel: dict[str, float] = {}
        has_new_stimulus = bool(appraisal.salient_concerns) and not appraisal.is_emotionally_neutral

        all_dirs = set(prev_levels.keys()) | (set(fast_tensions.keys()) if has_new_stimulus else set())
        for d in all_dirs:
            sd = slow_decay_pos if d in POSITIVE_DIRECTIONS else slow_decay_neg
            s_old = float(prev_levels.get(d, 0.0) or 0.0) * sd
            v_old = float(prev_vel.get(d, 0.0) or 0.0) * 0.6
            if has_new_stimulus:
                f_cur = float((fast_tensions.get(d) or {}).get("level", 0.0) or 0.0)
                delta = params.slow_alpha * (f_cur - s_old)
                if params.use_momentum:
                    v_new = params.momentum_beta * v_old + (1.0 - params.momentum_beta) * delta
                    s_new = _clamp(s_old + delta + params.momentum_gain * v_new, 0.0, 1.4)
                else:
                    v_new = 0.0
                    s_new = _clamp(s_old + delta, 0.0, 1.4)
            else:
                v_new = 0.0
                s_new = _clamp(s_old, 0.0, 1.4)
            if s_new >= 0.05:
                new_levels[d] = round(s_new, 4)
                new_vel[d] = round(v_new, 4)

        slow_mood = {"levels": new_levels, "velocity": new_vel}

        # 4. Open loops & Emotional Debt (APE-gated + daytime alignment relief)
        ol_op = str((appraisal.open_loop_action or {}).get("op") or "none").lower()
        if update_global_loops:
            open_loops = _update_open_loops(prev.open_loops, appraisal.open_loop_action, now)
        elif ol_op == "resolve":
            # Allow resolving matching global loops when fulfilled in normal conversation
            open_loops = _update_open_loops(prev.open_loops, appraisal.open_loop_action, now)
        else:
            open_loops = _update_open_loops(prev.open_loops, {"op": "none", "summary": ""}, now)
        prev_check = str(appraisal.expectation_next.get("prev_check") or "none")
        align_factor = 0.55 if prev_check == "aligned" else 1.0
        debt_list: list[dict[str, Any]] = []
        for item in prev.emotional_debt or []:
            if not isinstance(item, dict):
                continue
            w = float(item.get("weight", 0.0) or 0.0) * debt_decay * align_factor
            if w >= 0.12:
                copy_item = dict(item)
                copy_item["weight"] = round(w, 4)
                debt_list.append(copy_item)

        effective_prev_exp = prev.last_expectation if prev_expectation is None else prev_expectation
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

        # 5. Predictive Interoceptive Allostasis + EFE Policy Selection
        # Notice: NO artificial `new_levels[d] * 0.82` shortcut here!
        # Tension only eases when a concrete regulatory action (e.g. Dream Reappraisal / Space Activity) runs.
        allo_load = compute_allostatic_load(
            new_levels,
            debt_list,
            fatigue_level=fatigue_level,
            params=params,
        )
        allo_policy, allo_drive = select_efe_regulation_policy(
            allostatic_load=allo_load,
            slow_levels=new_levels,
            debt_list=debt_list,
            fatigue_level=fatigue_level,
            items_active_count=items_active_count,
            thoughts_active_count=thoughts_active_count,
            is_wind_down_or_sleep=is_wind_down_or_sleep,
            params=params,
        )

        neg_slow_peak = max(
            (new_levels.get(d, 0.0) * (0.70 if d == "guard" else 1.0) for d in NEGATIVE_DIRECTIONS),
            default=0.0,
        )
        if neg_slow_peak >= params.hysteresis_threshold:
            neg_streak_turns = prev.negative_streak_turns + 1
            neg_streak_since = prev.negative_streak_since or now
        else:
            neg_streak_turns = 0
            neg_streak_since = 0.0

        mood_summary = _render_mood_summary(
            fast_tensions,
            slow_mood,
            allo_drive,
            hysteresis_threshold=params.hysteresis_threshold,
        )
        last_exp = str(appraisal.expectation_next.get("expect") or "")
        stance_hint = appraisal.stance_hint
        arousal_tier = _derive_arousal_tier(appraisal.salient_concerns, prev_check)
        mention_policy = _derive_mention_policy(appraisal.salient_concerns, arousal_tier, allo_policy)
        if allo_policy == "expression_modulation" and not stance_hint:
            stance_hint = "心里绷着时说话留三分余地，不必硬撑或急着倾倒情绪"

        new_snap = CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=ev.turn_seq,
            fast_tensions=fast_tensions,
            slow_mood=slow_mood,
            open_loops=open_loops,
            emotional_debt=debt_list,
            allostatic_drive=allo_drive,
            allostatic_load=allo_load,
            allostatic_policy=allo_policy,
            mention_policy=mention_policy,
            stance_hint=stance_hint,
            other_intent_tom=appraisal.other_intent_tom,
            mood_summary_text=mood_summary,
            last_expectation=last_exp,
            negative_streak_turns=neg_streak_turns,
            negative_streak_since=neg_streak_since,
            updated_at=now,
        )

        episode_meta = {
            "arousal_tier": arousal_tier,
            "ape_level": prev_check,
            "mention_policy": mention_policy,
            "allostatic_load": allo_load,
            "allostatic_policy": allo_policy,
            "salience": 0.9 if arousal_tier == "high" else (0.6 if arousal_tier == "mid" else 0.3),
        }
        return new_snap, episode_meta

    @staticmethod
    def apply_dream_reappraisal(
        prev: CommittedSnapshot,
        *,
        resolved_debt_indices: list[int],
        reappraisal_note: str,
        now: float,
        params: DynamicsParams = DEFAULT_PARAMS,
    ) -> CommittedSnapshot:
        """
        Causal emotion regulation outcome from Nocturnal Sleep & Dream Cognitive Reappraisal:
        Resolves reappraised emotional_debt items and relaxes slow/fast strain proportionally
        to the fraction of debt resolved + physiological rest recovery (NOT arbitrary magic attenuation).
        """
        old_debts = list(prev.emotional_debt or [])
        resolved_set = {i for i in resolved_debt_indices if 0 <= i < len(old_debts)}
        remaining_debt = [d for i, d in enumerate(old_debts) if i not in resolved_set]

        # Reappraisal relief ratio: baseline sleep consolidation (0.35) + proportional debt resolution
        resolved_ratio = (len(resolved_set) / len(old_debts)) if old_debts else 0.5
        relief_factor = max(0.30, 1.0 - (0.30 + 0.35 * resolved_ratio))

        new_fast: dict[str, Any] = {}
        for d, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            factor = relief_factor if d in NEGATIVE_DIRECTIONS else 0.60
            lvl = float(slot.get("level", 0.0) or 0.0) * factor
            if lvl >= 0.08:
                new_fast[d] = {**slot, "level": round(lvl, 4), "updated_at": now}

        prev_slow = prev.slow_mood or {}
        new_levels: dict[str, float] = {}
        for d, val in (prev_slow.get("levels") or {}).items():
            factor = relief_factor if d in NEGATIVE_DIRECTIONS else 0.80
            nv = float(val) * factor
            if nv >= 0.05:
                new_levels[d] = round(nv, 4)

        slow_mood = {"levels": new_levels, "velocity": {}}
        new_load = compute_allostatic_load(new_levels, remaining_debt, fatigue_level=0.05, params=params)
        allo_policy, allo_drive = select_efe_regulation_policy(
            allostatic_load=new_load,
            slow_levels=new_levels,
            debt_list=remaining_debt,
            fatigue_level=0.05,
            params=params,
        )
        mood_summary = _render_mood_summary(
            new_fast,
            slow_mood,
            allo_drive or (f"睡过一觉后：{reappraisal_note}" if reappraisal_note else ""),
            hysteresis_threshold=params.hysteresis_threshold,
        )

        cleaned_loops = _update_open_loops(prev.open_loops, {"op": "none", "summary": ""}, now)
        return CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=prev.last_committed_turn_seq,
            fast_tensions=new_fast,
            slow_mood=slow_mood,
            open_loops=cleaned_loops,
            emotional_debt=remaining_debt,
            allostatic_drive=allo_drive,
            allostatic_load=new_load,
            allostatic_policy=allo_policy,
            stance_hint="",
            other_intent_tom="",
            mood_summary_text=mood_summary,
            last_expectation="",
            negative_streak_turns=0 if not allo_policy else prev.negative_streak_turns,
            negative_streak_since=0.0 if not allo_policy else prev.negative_streak_since,
            updated_at=now,
        )

    @staticmethod
    def project_decayed_view(
        prev: CommittedSnapshot,
        *,
        now: float,
        allow_slow_bias: bool = True,
        params: DynamicsParams = DEFAULT_PARAMS,
    ) -> CommittedSnapshot:
        """
        Pure read-only time-decay projection for Projector so long idle/sleep gaps
        accurately decay stale tension before rendering the next turn's prompt.
        """
        dt = max(0.0, now - (prev.updated_at or now))
        fast_decay_neg = _decay_factor(dt, params.fast_half_life_sec)
        fast_decay_pos = _decay_factor(dt, params.fast_half_life_sec * 1.50)
        slow_decay_neg = _decay_factor(dt, params.slow_half_life_sec)
        slow_decay_pos = _decay_factor(dt, params.slow_half_life_sec * 1.25)
        debt_decay = _decay_factor(dt, params.debt_half_life_sec)

        new_fast: dict[str, Any] = {}
        for d, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            df = fast_decay_pos if d in POSITIVE_DIRECTIONS else fast_decay_neg
            lvl = float(slot.get("level", 0.0) or 0.0) * df
            if lvl >= 0.08:
                new_fast[d] = {**slot, "level": round(lvl, 4)}

        prev_slow = prev.slow_mood or {}
        new_levels: dict[str, float] = {}
        for d, val in (prev_slow.get("levels") or {}).items():
            sd = slow_decay_pos if d in POSITIVE_DIRECTIONS else slow_decay_neg
            nv = float(val) * sd
            if nv >= 0.05:
                new_levels[d] = round(nv, 4)
        new_slow = {"levels": new_levels, "velocity": dict(prev_slow.get("velocity") or {})}

        new_debt: list[dict[str, Any]] = []
        for item in prev.emotional_debt or []:
            if not isinstance(item, dict):
                continue
            w = float(item.get("weight", 0.0) or 0.0) * debt_decay
            if w >= 0.12:
                new_debt.append({**item, "weight": round(w, 4)})

        cleaned_loops = _update_open_loops(prev.open_loops, {"op": "none", "summary": ""}, now)
        has_structured_mood = bool(prev.fast_tensions or (prev.slow_mood or {}).get("levels"))
        if has_structured_mood:
            mood_txt = _render_mood_summary(
                new_fast,
                new_slow,
                prev.allostatic_drive if new_fast or new_debt else "",
                hysteresis_threshold=params.hysteresis_threshold,
                allow_slow_bias=allow_slow_bias,
            )
        else:
            mood_txt = prev.mood_summary_text if dt <= 4 * 3600.0 else ""
        return CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=prev.last_committed_turn_seq,
            fast_tensions=new_fast,
            slow_mood=new_slow,
            open_loops=cleaned_loops,
            emotional_debt=new_debt,
            allostatic_drive=prev.allostatic_drive if new_fast or new_debt else "",
            allostatic_load=prev.allostatic_load,
            allostatic_policy=prev.allostatic_policy,
            mention_policy=prev.mention_policy,
            stance_hint=prev.stance_hint,
            other_intent_tom=prev.other_intent_tom,
            mood_summary_text=mood_txt,
            last_expectation=prev.last_expectation,
            negative_streak_turns=prev.negative_streak_turns,
            negative_streak_since=prev.negative_streak_since,
            updated_at=prev.updated_at,
        )

    @staticmethod
    def apply_attentional_relief(
        prev: CommittedSnapshot,
        *,
        action_label: str,
        now: float,
        params: DynamicsParams = DEFAULT_PARAMS,
    ) -> CommittedSnapshot:
        """
        Causal regulation outcome when XingLan actively shifts attention to a physical space activity
        (e.g. eating warm food, organizing items, writing diary/skill).
        """
        new_fast: dict[str, Any] = {}
        for d, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            factor = 0.65 if d in NEGATIVE_DIRECTIONS else 0.90
            lvl = float(slot.get("level", 0.0) or 0.0) * factor
            if lvl >= 0.08:
                new_fast[d] = {**slot, "level": round(lvl, 4), "updated_at": now}

        prev_slow = prev.slow_mood or {}
        slow_levels = dict(prev_slow.get("levels") or {})
        new_load = compute_allostatic_load(slow_levels, prev.emotional_debt, fatigue_level=0.15, params=params)
        allo_policy, allo_drive = select_efe_regulation_policy(
            allostatic_load=new_load,
            slow_levels=slow_levels,
            debt_list=prev.emotional_debt,
            fatigue_level=0.15,
            params=params,
        )
        mood_summary = _render_mood_summary(
            new_fast,
            prev_slow,
            allo_drive,
            hysteresis_threshold=params.hysteresis_threshold,
        ) or f"刚刚{action_label}了一会儿，心绪稍微松快了些"

        return CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=prev.last_committed_turn_seq,
            fast_tensions=new_fast,
            slow_mood=prev_slow,
            open_loops=list(prev.open_loops or []),
            emotional_debt=list(prev.emotional_debt or []),
            allostatic_drive=allo_drive,
            allostatic_load=new_load,
            allostatic_policy=allo_policy,
            stance_hint=prev.stance_hint,
            other_intent_tom=prev.other_intent_tom,
            mood_summary_text=mood_summary,
            last_expectation=prev.last_expectation,
            negative_streak_turns=prev.negative_streak_turns,
            negative_streak_since=prev.negative_streak_since,
            updated_at=now,
        )

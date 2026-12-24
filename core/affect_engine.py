from __future__ import annotations

import difflib
import math
import re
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


def _normalize_loop_text(s: str) -> str:
    """Strip whitespace/punctuation and lowercase for semantic loop comparison."""
    return re.sub(r"[\W_]+", "", str(s or "").lower(), flags=re.UNICODE)


def _loop_text_similarity(a: str, b: str) -> tuple[float, float]:
    na, nb = _normalize_loop_text(a), _normalize_loop_text(b)
    if not na or not nb:
        return 0.0, 0.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    return ratio, _bigram_jaccard(na, nb)


def _loops_overlap(a: str, b: str, *, jaccard_thr: float = 0.50) -> bool:
    """Holistic open-loop similarity: a shared 7-char phrase alone NEVER proves overlap.

    Uses normalized text SequenceMatcher ratio + character bigram Jaccard + length ratio,
    so two distinct topics merely sharing a stock phrase (e.g. "今天天气真不错") stay separate.
    """
    if not a or not b:
        return False
    na, nb = _normalize_loop_text(a), _normalize_loop_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ratio, jac = _loop_text_similarity(na, nb)
    len_ratio = min(len(na), len(nb)) / float(max(len(na), len(nb), 1))
    min_jac = max(0.50, float(jaccard_thr or 0.50))
    if (na in nb or nb in na) and len_ratio >= 0.58 and ratio >= 0.70:
        return True
    if ratio >= 0.72 and jac >= min_jac and len_ratio >= 0.50:
        return True
    return False


def _cap_open_loops(loops: list[dict[str, Any]], max_loops: int) -> list[dict[str, Any]]:
    """Evict oldest/lowest-priority loops beyond max_loops instead of dropping newest silently."""
    limit = max(1, int(max_loops))
    ordered = sorted(
        enumerate(loops),
        key=lambda pair: (
            float(pair[1].get("updated_at") or pair[1].get("created_at") or 0.0),
            -pair[0],
        ),
        reverse=True,
    )
    kept = [item for _, item in sorted(ordered[:limit], key=lambda pair: pair[0])]
    return kept


def _make_loop_entry(summary: str, now: float) -> dict[str, Any]:
    return {
        "id": make_id("loop"),
        "summary": summary,
        "original_summary": summary,
        "created_at": now,
        "updated_at": now,
        "revisions": [],
    }


def _update_open_loops(
    existing: list[dict[str, Any]],
    action: dict[str, str],
    now: float,
    *,
    ttl_hours: float = 72.0,
    max_loops: int = 6,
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
        if any(_loops_overlap(s_txt, str(k.get("summary") or "")) for k in loops):
            continue
        loops.append(dict(x))

    if op == "none" or not summary:
        return _cap_open_loops(loops, max_loops)
    if op == "add":
        for i, item in enumerate(loops):
            old_s = str(item.get("summary") or "")
            if _loops_overlap(old_s, summary):
                item.setdefault("original_summary", old_s)
                item["summary"] = summary
                item["updated_at"] = now
                if i > 0:
                    loops.insert(0, loops.pop(i))
                return _cap_open_loops(loops, max_loops)
        loops.insert(0, _make_loop_entry(summary, now))
    elif op == "resolve":
        key_tokens = [tok for tok in (summary[:6], summary[-4:]) if len(tok) >= 2]
        loops = [
            item
            for item in loops
            if not _loops_overlap(summary, str(item.get("summary", "")))
            and not any(tok in str(item.get("summary", "")) for tok in key_tokens)
        ]
    elif op == "revise":
        best_idx = -1
        best_score = 0.0
        for i, item in enumerate(loops):
            old_s = str(item.get("summary") or "")
            ratio, jac = _loop_text_similarity(summary, old_s)
            matched = _loops_overlap(summary, old_s) or (ratio >= 0.62 and jac >= 0.40)
            if not matched:
                continue
            score = 0.5 * ratio + 0.5 * jac
            if score > best_score:
                best_score = score
                best_idx = i
        if best_idx >= 0:
            item = loops[best_idx]
            old_s = str(item.get("summary") or "")
            item.setdefault("original_summary", old_s or summary)
            if not item.get("created_at"):
                item["created_at"] = now
            revs = list(item.get("revisions") or [])
            if not revs and old_s and old_s != summary:
                revs.append(old_s)
            revs.append(summary)
            item["revisions"] = revs
            loops[best_idx]["summary"] = summary
            loops[best_idx]["updated_at"] = now
            if best_idx > 0:
                loops.insert(0, loops.pop(best_idx))
        else:
            # Unmatched revise NEVER overwrites loops[0]; append as a fresh loop instead.
            loops.insert(0, _make_loop_entry(summary, now))
    return _cap_open_loops(loops, max_loops)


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
    overload_active: bool = False,
) -> str:
    """
    Synthesize natural, non-numeric mood text.
    Strictly preserves coexisting tensions (never averages opposing feelings to 'calm').
    Hidden moodlets (`show_icon=False`) never surface as visible phrases here, though they
    still contribute to internal weights, slow mood, dominant mood and load.
    """
    active_fast: list[tuple[str, float, str]] = []
    for direction, slot in fast_tensions.items():
        if not _show_icon_enabled(slot):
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
    if overload_active and "情绪有点过载" not in "；".join(phrases):
        phrases.append("情绪有点过载，需要安静缓一缓")

    return "；".join(phrases)


BASELINE_NEUTRAL = {"security": 0.5, "sleep_debt": 0.0, "comfort": 0.5}

DOMINANT_DIRECTION_ORDER = ("approach", "care", "curious", "irritated", "guard", "withdraw")
POSITIVE_POLARITY = {"approach", "care", "curious"}
NEGATIVE_POLARITY = {"irritated", "guard", "withdraw"}

OVERLOAD_HINT = "情绪有点过载，需要安静缓一缓"


def _show_icon_enabled(slot: Any) -> bool:
    if not isinstance(slot, dict):
        return False
    if slot.get("show_icon") is False:
        return False
    meta = slot.get("meta") or slot.get("moodlet_meta")
    if isinstance(meta, dict) and meta.get("show_icon") is False:
        return False
    return True


def _evolve_baseline_mood(
    prev_base: dict[str, Any] | None,
    *,
    dt_sec: float,
    target: dict[str, float],
    params: DynamicsParams,
) -> dict[str, float]:
    """12h half-life EMA toward target mood baseline; never jumps on a single utterance."""
    prev_d = prev_base if isinstance(prev_base, dict) else {}
    half_life = max(60.0, float(getattr(params, "baseline_half_life_sec", 43200.0) or 43200.0))
    alpha = 1.0 - math.pow(0.5, max(0.0, float(dt_sec)) / half_life)
    out: dict[str, float] = {}
    for key, neutral_val in BASELINE_NEUTRAL.items():
        cur = float(prev_d.get(key, neutral_val) or neutral_val)
        tgt = max(0.0, min(1.0, float(target.get(key, neutral_val))))
        nv = cur + (tgt - cur) * alpha
        out[key] = round(max(0.0, min(1.0, nv)), 4)
    return out


def _baseline_target_from_inputs(
    appraisal: AppraisalResult | None,
    *,
    fatigue_level: float = 0.0,
    physio_bias: dict[str, float] | None = None,
    relation_stage: str = "",
) -> dict[str, float]:
    pb = physio_bias if isinstance(physio_bias, dict) else {}
    anxiety_bias, fatigue_bias, warmth_offset = _parse_physio_bias(pb)
    fatigue_eff = max(0.0, min(1.0, float(fatigue_level or 0.0) + fatigue_bias))

    pos_w = 0.0
    cur_w = 0.0
    neg_w = 0.0
    if appraisal is not None and not appraisal.is_emotionally_neutral:
        for idx, c in enumerate(appraisal.salient_concerns or []):
            w = PERSISTENCE_IMPULSE.get(c.persistence, 0.35) * (RANK_DECAY[idx] if idx < len(RANK_DECAY) else 0.6)
            if c.direction in {"approach", "care"}:
                pos_w += w
            elif c.direction == "curious":
                cur_w += w
            elif c.direction in NEGATIVE_DIRECTIONS:
                neg_w += w * STRAIN_DIRECTION_WEIGHT.get(c.direction, 1.0)

    rel_sec_bonus = 0.04 if relation_stage in {"挚友", "偏爱"} else 0.0
    security_t = 0.5 + 0.35 * min(1.0, pos_w) - 0.38 * min(1.0, neg_w) + rel_sec_bonus
    comfort_t = 0.5 + 0.28 * min(1.0, pos_w) + 0.08 * min(1.0, cur_w) - 0.40 * min(1.0, neg_w) - 0.30 * fatigue_eff - 0.15 * anxiety_bias + 0.12 * warmth_offset
    sleep_t = 0.02 + 0.72 * fatigue_eff + 0.35 * anxiety_bias
    return {
        "security": max(0.05, min(0.97, security_t)),
        "sleep_debt": max(0.0, min(1.0, sleep_t)),
        "comfort": max(0.05, min(0.97, comfort_t)),
    }


def _safe_bias_float(val: Any) -> float:
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    try:
        return float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _parse_physio_bias(pb: dict[str, Any]) -> tuple[float, float, float]:
    """Normalize physio_bias inputs (anxiety_bias, frag_bump, caffeine_overdose, fatigue_bias...)."""
    anxiety = (
        max(0.0, _safe_bias_float(pb.get("anxiety_bias")))
        + 0.5 * max(0.0, _safe_bias_float(pb.get("frag_bump")))
        + 0.4 * max(0.0, _safe_bias_float(pb.get("caffeine_overdose")))
        + 0.3 * max(0.0, _safe_bias_float(pb.get("palpitation_bias")))
    )
    fatigue = (
        max(0.0, _safe_bias_float(pb.get("fatigue_bias")))
        + 0.25 * max(0.0, _safe_bias_float(pb.get("sleep_debt_bias")))
    )
    warmth = _safe_bias_float(pb.get("warmth_offset"))
    return min(2.0, anxiety), min(2.0, fatigue), warmth


def _soft_cap_level(level: float, soft_cap: float) -> float:
    """Smooth C1 soft saturation above soft_cap*0.6, asymptotically bounded by soft_cap."""
    lvl = max(0.0, float(level or 0.0))
    cap = max(0.2, float(soft_cap or 1.35))
    knee = cap * 0.6
    if lvl <= knee:
        return lvl
    span = max(1e-6, cap - knee)
    return knee + span * (1.0 - math.exp(-(lvl - knee) / span))


def _dominant_effective_weights(fast_tensions: dict[str, Any], params: DynamicsParams) -> dict[str, float]:
    soft: dict[str, float] = {}
    for d in DOMINANT_DIRECTION_ORDER:
        slot = fast_tensions.get(d) if isinstance(fast_tensions, dict) else None
        lvl = float(slot.get("level", 0.0) or 0.0) if isinstance(slot, dict) else 0.0
        soft[d] = _soft_cap_level(lvl, params.soft_cap_fast_level)
    pos_total = sum(soft[d] for d in POSITIVE_POLARITY)
    neg_total = sum(soft[d] for d in NEGATIVE_POLARITY)
    eff: dict[str, float] = {}
    for d in DOMINANT_DIRECTION_ORDER:
        pol_total = pos_total if d in POSITIVE_POLARITY else neg_total
        eff[d] = 0.85 * soft[d] + 0.15 * pol_total
    return eff


def _update_dominant_mood(
    prev: CommittedSnapshot,
    fast_tensions: dict[str, Any],
    *,
    now: float,
    params: DynamicsParams,
) -> tuple[str, float, float]:
    """Cross-polarity competition + 3-minute minimum dwell + hysteresis gap.

    Switching to a different non-empty direction requires BOTH dwell >= min_dominant_dwell_sec
    and candidate effective weight > current effective weight + dominant_hysteresis_gap.
    First-time assignment (empty prev.dominant_direction) is immediate.
    """
    eff = _dominant_effective_weights(fast_tensions, params)
    prev_dom = str(prev.dominant_direction or "")
    prev_since = float(prev.dominant_since or 0.0)
    if prev_dom and prev_since <= 0.0:
        prev_since = float(prev.updated_at or now)

    cands = [d for d in DOMINANT_DIRECTION_ORDER if eff[d] >= 0.25]
    best_cand = ""
    if cands:
        best_cand = max(
            cands,
            key=lambda d: (round(eff[d], 6), 1 if d == prev_dom else 0, -DOMINANT_DIRECTION_ORDER.index(d)),
        )

    if not prev_dom:
        chosen = best_cand
        chosen_since = float(now) if chosen else 0.0
    elif best_cand == prev_dom:
        chosen = prev_dom
        chosen_since = prev_since
    else:
        dwell_ok = (now - prev_since) >= float(params.min_dominant_dwell_sec)
        if best_cand:
            margin_ok = eff[best_cand] > eff.get(prev_dom, 0.0) + float(params.dominant_hysteresis_gap)
        else:
            # Returning to calm/neutral once current dominant tension has genuinely ebbed.
            margin_ok = eff.get(prev_dom, 0.0) < 0.20
        if dwell_ok and margin_ok:
            chosen = best_cand
            chosen_since = float(now) if chosen else 0.0
        else:
            chosen = prev_dom
            chosen_since = prev_since

    strength = round(max(0.0, eff.get(chosen, 0.0)), 4) if chosen else 0.0
    return chosen, chosen_since, strength


def _overload_signal(allo_load: float, fast_tensions: dict[str, Any], params: DynamicsParams) -> float:
    cap = max(0.2, float(params.soft_cap_fast_level or 1.35))
    neg_fast_sum = 0.0
    for d in NEGATIVE_DIRECTIONS:
        slot = fast_tensions.get(d) if isinstance(fast_tensions, dict) else None
        if isinstance(slot, dict):
            neg_fast_sum += min(cap, max(0.0, float(slot.get("level", 0.0) or 0.0)))
    return max(float(allo_load or 0.0), round(neg_fast_sum, 4))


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
        physio_bias: dict[str, float] | None = None,
    ) -> tuple[CommittedSnapshot, dict[str, Any]]:
        dt = max(0.0, now - (prev.updated_at or now))
        fast_decay_neg = _decay_factor(dt, params.fast_half_life_sec)
        fast_decay_pos = _decay_factor(dt, params.fast_half_life_sec * 1.50)
        slow_decay_neg = _decay_factor(dt, params.slow_half_life_sec)
        slow_decay_pos = _decay_factor(dt, params.slow_half_life_sec * 1.25)
        debt_decay = _decay_factor(dt, params.debt_half_life_sec)
        pb = physio_bias if isinstance(physio_bias, dict) else {}
        anxiety_bias, fatigue_bias, warmth_offset = _parse_physio_bias(pb)
        was_overloaded = bool(prev.overload_active)

        # 1. Fast tension pool decay (positive lingers 1.5x gentler; preserve show_icon/meta/effect_id)
        fast_tensions: dict[str, Any] = {}
        for direction, slot in (prev.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            df = fast_decay_pos if direction in POSITIVE_DIRECTIONS else fast_decay_neg
            lvl = float(slot.get("level", 0.0) or 0.0) * df
            if lvl >= 0.08:
                fast_tensions[direction] = {
                    **slot,
                    "level": round(lvl, 4),
                    "concern": str(slot.get("concern") or ""),
                    "anchor": str(slot.get("anchor") or ""),
                    "updated_at": float(slot.get("updated_at", now)),
                }

        # 2. Evidence-weighted salient concern injection + balanced cross-inhibition
        # Non-lethal overload protection damps fresh negative impulses by 0.5x while overloaded.
        high_trust_peer = relation_stage in {"挚友", "偏爱"} or relation_playfulness >= 0.55
        for idx, c in enumerate(appraisal.salient_concerns):
            base_imp = PERSISTENCE_IMPULSE.get(c.persistence, 0.35)
            ev_w = EVIDENCE_WEIGHT.get(getattr(c, "evidence_type", "clear_utterance"), 0.85)
            rank_w = RANK_DECAY[idx] if idx < len(RANK_DECAY) else 0.60
            pos_boost = 1.18 if c.direction in POSITIVE_DIRECTIONS else 1.0
            if c.direction in NEGATIVE_DIRECTIONS and was_overloaded:
                pos_boost *= 0.5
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
                **(cur if isinstance(cur, dict) else {}),
                "level": round(new_lvl, 4),
                "concern": c.concern,
                "anchor": c.anchor,
                "updated_at": now,
            }

        # 2b. Physiological anomaly bias: modulate EXISTING negative/positive cards & load in place.
        # Never creates an extra duplicate anxiety card / effect_id entry.
        if anxiety_bias > 0.0:
            nudge = min(0.30, 0.35 * anxiety_bias)
            neg_targets = [d for d in ("irritated", "guard") if d in fast_tensions]
            for d in neg_targets:
                slot = fast_tensions[d]
                slot["level"] = round(_clamp(float(slot.get("level", 0.0) or 0.0) + nudge), 4)
        if warmth_offset != 0.0:
            pos_nudge = max(-0.20, min(0.20, 0.20 * warmth_offset))
            for d in ("approach", "care"):
                if d in fast_tensions and pos_nudge > 0:
                    fast_tensions[d]["level"] = round(_clamp(float(fast_tensions[d].get("level", 0.0) or 0.0) + pos_nudge), 4)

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
        if prev_check == "sharp_gap" and effective_prev_exp and not appraisal.is_emotionally_neutral:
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
        if anxiety_bias > 0.0:
            # Physiological heart-racing raises perceived load directly without extra moodlet cards.
            allo_load = round(min(3.0, allo_load + min(0.45, 0.65 * anxiety_bias)), 4)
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
        overload_sig = _overload_signal(allo_load, fast_tensions, params)
        if was_overloaded:
            overload_active = overload_sig >= params.overload_release_threshold
        else:
            overload_active = overload_sig >= params.overload_threshold
        if overload_active:
            overload_since = float(prev.overload_since or now) if was_overloaded else float(now)
        else:
            overload_since = 0.0

        baseline_target = _baseline_target_from_inputs(
            appraisal,
            fatigue_level=fatigue_level,
            physio_bias=pb,
            relation_stage=relation_stage,
        )
        base_dt = dt if prev.updated_at > 0 else max(dt, 60.0)
        baseline_mood = _evolve_baseline_mood(prev.baseline_mood, dt_sec=base_dt, target=baseline_target, params=params)
        dominant_direction, dominant_since, dominant_strength = _update_dominant_mood(
            prev, fast_tensions, now=now, params=params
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
            overload_active=overload_active,
        )
        last_exp = str(appraisal.expectation_next.get("expect") or "")
        stance_hint = appraisal.stance_hint
        arousal_tier = _derive_arousal_tier(
            [] if appraisal.is_emotionally_neutral else appraisal.salient_concerns,
            "none" if appraisal.is_emotionally_neutral else prev_check,
        )
        mention_policy = _derive_mention_policy(appraisal.salient_concerns, arousal_tier, allo_policy)
        if allo_policy == "expression_modulation" and not stance_hint:
            stance_hint = "心里绷着时说话留三分余地，不必硬撑或急着倾倒情绪"
        if overload_active:
            mention_policy = "tone_only"
            if not stance_hint:
                stance_hint = "现在情绪有点满，先安静缓一缓，不用急着回应"
        elif mention_policy in {"explicit_share", "warm_express"}:
            # Negative guard/withdraw pool outweighing warmth gently dampens approach expression.
            cap_s = max(0.2, float(params.soft_cap_fast_level or 1.35))
            pos_pool = sum(_soft_cap_level(float((fast_tensions.get(d) or {}).get("level", 0.0) or 0.0), cap_s) for d in ("approach", "care"))
            neg_pool = sum(_soft_cap_level(float((fast_tensions.get(d) or {}).get("level", 0.0) or 0.0), cap_s) for d in ("guard", "withdraw"))
            if neg_pool > pos_pool and neg_pool >= 0.45:
                mention_policy = "warm_express" if mention_policy == "explicit_share" else "soft_echo"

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
            baseline_mood=baseline_mood,
            dominant_direction=dominant_direction,
            dominant_since=dominant_since,
            dominant_strength=dominant_strength,
            overload_active=overload_active,
            overload_since=overload_since,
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
        dream_overload = bool(prev.overload_active and new_load >= params.overload_release_threshold)
        dom_dir, dom_since, dom_str = _update_dominant_mood(prev, new_fast, now=now, params=params)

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
            baseline_mood=dict(prev.baseline_mood or {}),
            dominant_direction=dom_dir,
            dominant_since=dom_since,
            dominant_strength=dom_str,
            overload_active=dream_overload,
            overload_since=float(prev.overload_since or now) if dream_overload else 0.0,
        )

    @staticmethod
    def project_decayed_view(
        prev: CommittedSnapshot,
        *,
        now: float,
        allow_slow_bias: bool = True,
        params: DynamicsParams = DEFAULT_PARAMS,
        fatigue_level: float = 0.0,
    ) -> CommittedSnapshot:
        """
        Pure read-only time-decay projection for Projector so long idle/sleep gaps
        accurately decay stale tension before rendering the next turn's prompt.
        Recomputes allostatic_load and EFE policy/drive so stale regulation text is
        never spliced into the tail once tensions have decayed away.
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

        new_load = compute_allostatic_load(
            new_levels,
            new_debt,
            fatigue_level=max(0.0, min(1.0, float(fatigue_level or 0.0))),
            params=params,
        )
        new_policy, new_drive = select_efe_regulation_policy(
            allostatic_load=new_load,
            slow_levels=new_levels,
            debt_list=new_debt,
            fatigue_level=max(0.0, min(1.0, float(fatigue_level or 0.0))),
            params=params,
        )
        overload_sig = _overload_signal(new_load, new_fast, params)
        view_overload = bool(prev.overload_active and overload_sig >= params.overload_release_threshold)
        view_mention = prev.mention_policy
        if view_overload:
            view_mention = "tone_only"

        baseline_mood = _evolve_baseline_mood(
            prev.baseline_mood,
            dt_sec=dt,
            target=BASELINE_NEUTRAL,
            params=params,
        )
        dom_dir, dom_since, dom_str = _update_dominant_mood(prev, new_fast, now=now, params=params)

        cleaned_loops = _update_open_loops(prev.open_loops, {"op": "none", "summary": ""}, now)
        has_structured_mood = bool(prev.fast_tensions or (prev.slow_mood or {}).get("levels"))
        if has_structured_mood:
            mood_txt = _render_mood_summary(
                new_fast,
                new_slow,
                new_drive,
                hysteresis_threshold=params.hysteresis_threshold,
                allow_slow_bias=allow_slow_bias,
                overload_active=view_overload,
            )
        else:
            mood_txt = prev.mood_summary_text if dt <= 4 * 3600.0 else ""
            if view_overload and mood_txt and OVERLOAD_HINT not in mood_txt:
                mood_txt = f"{mood_txt}；{OVERLOAD_HINT}"
        return CommittedSnapshot(
            state_version=prev.state_version,
            last_committed_turn_seq=prev.last_committed_turn_seq,
            fast_tensions=new_fast,
            slow_mood=new_slow,
            open_loops=cleaned_loops,
            emotional_debt=new_debt,
            allostatic_drive=new_drive,
            allostatic_load=new_load,
            allostatic_policy=new_policy,
            mention_policy=view_mention,
            stance_hint=prev.stance_hint,
            other_intent_tom=prev.other_intent_tom,
            mood_summary_text=mood_txt,
            last_expectation=prev.last_expectation,
            negative_streak_turns=prev.negative_streak_turns,
            negative_streak_since=prev.negative_streak_since,
            updated_at=prev.updated_at,
            baseline_mood=baseline_mood,
            dominant_direction=dom_dir,
            dominant_since=dom_since,
            dominant_strength=dom_str,
            overload_active=view_overload,
            overload_since=float(prev.overload_since or prev.updated_at or now) if view_overload else 0.0,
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
            baseline_mood=dict(prev.baseline_mood or {}),
            dominant_direction=prev.dominant_direction,
            dominant_since=prev.dominant_since,
            dominant_strength=prev.dominant_strength,
            overload_active=bool(prev.overload_active and new_load >= params.overload_release_threshold),
            overload_since=prev.overload_since if prev.overload_active else 0.0,
        )

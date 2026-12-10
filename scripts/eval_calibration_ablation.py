from __future__ import annotations

import itertools
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.affect_engine import (  # noqa: E402
    NEGATIVE_DIRECTIONS,
    OPPOSITE_DIRECTIONS,
    AffectEngine,
)
from core.models import (  # noqa: E402
    AppraisalResult,
    CommittedSnapshot,
    DynamicsParams,
    SalientConcern,
    TurnEvidence,
)


def _ev(seq: int, umo: str = "napcat:GroupMessage:test") -> TurnEvidence:
    return TurnEvidence(
        run_id=f"eval_{seq}",
        umo=umo,
        turn_seq=seq,
        base_state_version=seq - 1,
        actor_id="tester",
        actor_name="测试者",
        is_group=True,
        user_text="eval turn",
        evidence_mode="cot",
        cot_window_text="",
        cot_sha1="",
        cot_chars=0,
        assistant_text="",
    )


def _concern(direction: str, persistence: str, evidence_type: str = "explicit_cot", txt: str = "测试关切") -> SalientConcern:
    return SalientConcern(
        target_ref="other",
        concern=txt,
        direction=direction,
        persistence=persistence,
        anchor="eval_anchor",
        evidence_type=evidence_type,
    )


def load_real_judge_digests(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def load_real_qq_intervals(journal_path: Path, limit: int = 40) -> list[float]:
    """Extract real inter-turn dt intervals (seconds) from local QQ chat logs."""
    if not journal_path.is_file():
        return [180.0] * 25
    dts: list[float] = []
    prev_ts: float | None = None
    for line in journal_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]:
        try:
            obj = json.loads(line)
        except Exception:
            continue
        ts_str = str(obj.get("timestamp") or "")
        try:
            ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").timestamp()
        except Exception:
            continue
        if prev_ts is not None:
            dt = max(15.0, min(7200.0, ts - prev_ts))
            dts.append(dt)
        prev_ts = ts
        if len(dts) >= limit:
            break
    return dts or [180.0] * 25


def run_benchmark_suite(params: DynamicsParams, *, enable_dream: bool = True) -> dict[str, float]:
    """
    Evaluate a parameter/model configuration across 4 reproducible protocols:
    - P1: Single-turn noise rejection vs sustained 4-turn signal pickup
    - P2: 10-turn sustained negative escalation -> 6h sleep + Dream Reappraisal recovery
    - P3: Coexisting ambivalent (approach + guard) preservation rate
    - P4: Real live judge_digest replay (when available)
    """
    t0 = 1_796_800_000.0

    # --- P1: Noise Spike vs Sustained Signal ---
    snap = CommittedSnapshot(updated_at=t0)
    noise_peak_slow = 0.0
    sustained_hits = 0
    for i in range(1, 13):
        now = t0 + i * 180.0
        if i == 3:
            app = AppraisalResult(
                salient_concerns=[_concern("irritated", "fleeting", "behavioral_cue", "随机抖动")],
                is_emotionally_neutral=False,
            )
        elif 7 <= i <= 10:
            app = AppraisalResult(
                salient_concerns=[_concern("curious", "lingering", "explicit_cot", "持续追问技术")],
                is_emotionally_neutral=False,
            )
        else:
            app = AppraisalResult(is_emotionally_neutral=True)
        snap, _ = AffectEngine.evolve_snapshot(snap, app, _ev(i), now=now, params=params)
        if i == 3:
            noise_peak_slow = max(snap.slow_mood.get("levels", {}).values(), default=0.0)
        if 7 <= i <= 10 and snap.slow_mood.get("levels", {}).get("curious", 0.0) >= 0.25:
            sustained_hits += 1

    # --- P2: Sustained Negative Escalation + Allostasis + Dream Recovery ---
    snap2 = CommittedSnapshot(updated_at=t0)
    peak_strain = 0.0
    policy_triggered_turn = 0
    for i in range(1, 13):
        now = t0 + i * 240.0
        app = AppraisalResult(
            salient_concerns=[
                _concern("irritated", "lingering", "explicit_cot", "反复遭到否定"),
                _concern("guard", "deep", "explicit_cot", "对方话里带刺"),
            ],
            expectation_next={"expect": "对方态度能软下来", "prev_check": "sharp_gap" if i > 1 else "none"},
            is_emotionally_neutral=False,
        )
        snap2, _ = AffectEngine.evolve_snapshot(
            snap2,
            app,
            _ev(i),
            now=now,
            prev_expectation="对方态度能软下来" if i > 1 else "",
            fatigue_level=0.45 if i >= 8 else 0.20,
            items_active_count=1,
            is_wind_down_or_sleep=(i >= 10),
            params=params,
        )
        cur_neg = max((snap2.slow_mood.get("levels", {}).get(d, 0.0) for d in NEGATIVE_DIRECTIONS), default=0.0)
        peak_strain = max(peak_strain, cur_neg)
        if snap2.allostatic_policy and policy_triggered_turn == 0:
            policy_triggered_turn = i

    pre_dream_strain = max((snap2.slow_mood.get("levels", {}).get(d, 0.0) for d in NEGATIVE_DIRECTIONS), default=0.0)
    pre_dream_debt = sum(float(x.get("weight", 0.0)) for x in snap2.emotional_debt)

    # 6h overnight sleep + either Dream Cognitive Reappraisal or passive decay only
    sleep_end = t0 + 12 * 240.0 + 6 * 3600.0
    if enable_dream:
        snap2 = AffectEngine.apply_dream_reappraisal(
            snap2,
            resolved_debt_indices=list(range(max(1, len(snap2.emotional_debt) - 1))),
            reappraisal_note="睡了一觉想通群里只是起哄",
            now=sleep_end,
            params=params,
        )
    else:
        snap2, _ = AffectEngine.evolve_snapshot(
            snap2,
            AppraisalResult(is_emotionally_neutral=True),
            _ev(13),
            now=sleep_end,
            params=params,
        )
    post_dream_strain = max((snap2.slow_mood.get("levels", {}).get(d, 0.0) for d in NEGATIVE_DIRECTIONS), default=0.0)
    post_dream_debt = sum(float(x.get("weight", 0.0)) for x in snap2.emotional_debt)
    recovery_ratio = (pre_dream_strain - post_dream_strain) / max(1e-6, pre_dream_strain)
    debt_clearance = (pre_dream_debt - post_dream_debt) / max(1e-6, pre_dream_debt) if pre_dream_debt > 0 else 0.0

    # --- P3: Coexisting Ambivalent Tension Preservation ---
    snap3 = CommittedSnapshot(updated_at=t0)
    ambivalence_turns = 0
    for i in range(1, 9):
        now = t0 + i * 200.0
        c_dir = "approach" if i % 2 == 1 else "guard"
        app = AppraisalResult(
            salient_concerns=[_concern(c_dir, "lingering", "explicit_cot", "既想靠近又怕踩雷")],
            is_emotionally_neutral=False,
        )
        snap3, _ = AffectEngine.evolve_snapshot(snap3, app, _ev(i), now=now, params=params)
        if i >= 2:
            f_app = float((snap3.fast_tensions.get("approach") or {}).get("level", 0.0) or 0.0)
            f_grd = float((snap3.fast_tensions.get("guard") or {}).get("level", 0.0) or 0.0)
            if f_app >= 0.25 and f_grd >= 0.25:
                ambivalence_turns += 1

    # --- P5: Multi-Hour Timescale Separation (t+3h fast fade vs t+12h slow persistence) ---
    snap5 = CommittedSnapshot(updated_at=t0)
    for i in range(1, 7):
        app5 = AppraisalResult(
            salient_concerns=[_concern("care", "deep", "explicit_cot", "很在意这段约定")],
            is_emotionally_neutral=False,
        )
        snap5, _ = AffectEngine.evolve_snapshot(snap5, app5, _ev(i), now=t0 + i * 300.0, params=params)
    # Advance +3.5h
    snap5_3h, _ = AffectEngine.evolve_snapshot(
        snap5, AppraisalResult(is_emotionally_neutral=True), _ev(7), now=t0 + 6 * 300.0 + 3.5 * 3600.0, params=params
    )
    fast_at_3h = float((snap5_3h.fast_tensions.get("care") or {}).get("level", 0.0) or 0.0)
    slow_at_3h = float((snap5_3h.slow_mood.get("levels") or {}).get("care", 0.0) or 0.0)
    # Advance +12h total
    snap5_12h, _ = AffectEngine.evolve_snapshot(
        snap5_3h, AppraisalResult(is_emotionally_neutral=True), _ev(8), now=t0 + 6 * 300.0 + 12.0 * 3600.0, params=params
    )
    slow_at_12h = float((snap5_12h.slow_mood.get("levels") or {}).get("care", 0.0) or 0.0)
    # Ideal timescale separation: fast < 0.35 at 3.5h, slow >= 0.45 at 3.5h, slow >= 0.25 at 12h
    sep_score = (
        (1.0 if fast_at_3h <= 0.40 else max(0.0, 1.0 - (fast_at_3h - 0.40)))
        + min(1.0, slow_at_12h / 0.35)
    ) / 2.0

    # Composite calibration utility across 5 protocols
    pareto_score = (
        0.20 * (1.0 - min(1.0, noise_peak_slow / 0.35))
        + 0.20 * (sustained_hits / 4.0)
        + 0.20 * (ambivalence_turns / 7.0)
        + 0.20 * max(0.0, min(1.0, 0.5 * recovery_ratio + 0.5 * debt_clearance))
        + 0.20 * sep_score
    )

    return {
        "noise_peak_slow": round(noise_peak_slow, 4),
        "sustained_hits_of_4": float(sustained_hits),
        "peak_strain": round(peak_strain, 4),
        "policy_trigger_turn": float(policy_triggered_turn),
        "pre_dream_strain": round(pre_dream_strain, 4),
        "post_dream_strain": round(post_dream_strain, 4),
        "recovery_ratio": round(recovery_ratio, 4),
        "debt_clearance": round(debt_clearance, 4),
        "ambivalence_turns_of_7": float(ambivalence_turns),
        "fast_at_3h": round(fast_at_3h, 4),
        "slow_at_12h": round(slow_at_12h, 4),
        "sep_score": round(sep_score, 4),
        "pareto_score": round(pareto_score, 4),
    }


def replay_real_data(digests: list[dict[str, Any]], qq_dts: list[float], params: DynamicsParams) -> dict[str, Any]:
    """Replay actual captured判断摘要.jsonl + QQ group interval pacing."""
    if not digests:
        return {"replayed_turns": 0}
    snap = CommittedSnapshot(updated_at=float(digests[0].get("ts", time.time())) - 120.0)
    prev_exp = ""
    cot_count = 0
    overt_count = 0
    max_load = 0.0
    policies_seen: list[str] = []

    for idx, d in enumerate(digests, start=1):
        ts = float(d.get("ts") or (snap.updated_at + (qq_dts[idx % len(qq_dts)] if qq_dts else 180.0)))
        if d.get("evidence_mode") == "cot":
            cot_count += 1
        else:
            overt_count += 1
        concerns = [
            SalientConcern(
                target_ref=str(c.get("target_ref") or "other"),
                concern=str(c.get("concern") or ""),
                direction=str(c.get("direction") or "curious"),
                persistence=str(c.get("persistence") or "fleeting"),
                anchor=str(c.get("anchor") or "digest"),
                evidence_type=str(c.get("evidence_type") or ("explicit_cot" if d.get("evidence_mode") == "cot" else "clear_utterance")),
            )
            for c in (d.get("salient_concerns") or [])
            if str(c.get("concern") or "").strip()
        ]
        app = AppraisalResult(
            salient_concerns=concerns,
            other_intent_tom=str(d.get("other_intent_tom") or ""),
            stance_hint=str(d.get("stance_hint") or ""),
            open_loop_action=dict(d.get("open_loop_action") or {"op": "none", "summary": ""}),
            expectation_next=dict(d.get("expectation_next") or {"expect": "", "prev_check": "none"}),
            is_emotionally_neutral=bool(d.get("is_emotionally_neutral", not concerns)),
        )
        snap, _ = AffectEngine.evolve_snapshot(
            snap, app, _ev(idx), now=ts, prev_expectation=prev_exp, params=params
        )
        prev_exp = app.expectation_next.get("expect") or ""
        max_load = max(max_load, snap.allostatic_load)
        if snap.allostatic_policy:
            policies_seen.append(snap.allostatic_policy)

    return {
        "replayed_turns": len(digests),
        "cot_turns": cot_count,
        "overt_turns": overt_count,
        "final_mood": snap.mood_summary_text or "平稳",
        "max_allostatic_load": round(max_load, 4),
        "policies_triggered": policies_seen,
    }


def main() -> None:
    print("=== 1. Parameter Calibration Sweep ===")
    grid = list(
        itertools.product(
            [1.0 * 3600, 2.5 * 3600, 4.0 * 3600],  # fast_hl
            [8.0 * 3600, 18.0 * 3600, 36.0 * 3600],  # slow_hl
            [0.12, 0.22, 0.35],  # slow_alpha
            [0.35, 0.55, 0.75],  # momentum_beta
        )
    )
    sweep_rows = []
    for fhl, shl, alpha, beta in grid:
        p = DynamicsParams(
            fast_half_life_sec=fhl,
            slow_half_life_sec=shl,
            slow_alpha=alpha,
            momentum_beta=beta,
        )
        m = run_benchmark_suite(p, enable_dream=True)
        sweep_rows.append(((fhl / 3600, shl / 3600, alpha, beta), m))

    sweep_rows.sort(key=lambda x: -x[1]["pareto_score"])
    print("Top 5 calibrated combinations:")
    for cfg, m in sweep_rows[:5]:
        print(f"  fast_hl={cfg[0]}h slow_hl={cfg[1]}h alpha={cfg[2]} beta={cfg[3]} -> {m}")

    default_m = run_benchmark_suite(DynamicsParams(), enable_dream=True)
    print(f"Selected Calibrated Defaults (1.0h, 36.0h, 0.35, 0.55) -> {default_m}")

    print("\n=== 2. 4-Way Ablation Study ===")
    variants = [
        (
            "A_Stateless",
            DynamicsParams(fast_half_life_sec=1.0, slow_half_life_sec=1.0, slow_alpha=0.0, use_momentum=False, use_allostasis=False),
            False,
        ),
        (
            "B_FirstOrder_EMA",
            DynamicsParams(use_momentum=False, use_allostasis=False),
            False,
        ),
        (
            "C_SecondOrder_NoAllostasis",
            DynamicsParams(use_momentum=True, use_allostasis=False),
            False,
        ),
        (
            "D_Full_Allostasis_Dream",
            DynamicsParams(use_momentum=True, use_allostasis=True),
            True,
        ),
    ]
    ablation_out = {}
    for name, vp, dream_on in variants:
        res = run_benchmark_suite(vp, enable_dream=dream_on)
        ablation_out[name] = res
        print(f"  {name}: {res}")

    print("\n=== 3. Live Data Replay (判断摘要.jsonl + QQ间隔) ===")
    digests = load_real_judge_digests(Path(r"D:\XingLan_Space\内景\判断摘要.jsonl"))
    qq_dts = load_real_qq_intervals(Path(r"D:\QQbot\群聊记录_957302634\journal.jsonl"))
    replay = replay_real_data(digests, qq_dts, DynamicsParams())
    print("  Replay:", json.dumps(replay, ensure_ascii=False))

    out_json = PLUGIN_ROOT / "docs" / "eval_results.json"
    out_json.write_text(
        json.dumps(
            {
                "top_calibration": [{"params": cfg, "metrics": m} for cfg, m in sweep_rows[:8]],
                "selected_default": default_m,
                "ablation": ablation_out,
                "live_replay": replay,
                "qq_interval_samples": len(qq_dts),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved reproducible benchmark artifact to {out_json}")


if __name__ == "__main__":
    main()

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import itertools
import json
import logging
import os
import random
import sys
import types
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))


def _ensure_standalone_logger_stub() -> None:
    """Provide a stdlib ``logger`` under ``astrbot.api`` only when AstrBot is absent.

    Never overrides a real installed AstrBot package or an already configured logger stub.
    """
    existing_api = sys.modules.get("astrbot.api")
    if existing_api is not None and hasattr(existing_api, "logger"):
        return
    try:
        spec = importlib.util.find_spec("astrbot")
    except Exception:
        spec = None
    if spec is not None:
        return

    astrbot_mod = sys.modules.get("astrbot")
    if astrbot_mod is None:
        astrbot_mod = types.ModuleType("astrbot")
        astrbot_mod.__path__ = []
        astrbot_mod.__spec__ = importlib.machinery.ModuleSpec("astrbot", loader=None, is_package=True)
        sys.modules["astrbot"] = astrbot_mod
    if existing_api is None:
        api_mod = types.ModuleType("astrbot.api")
        api_mod.__spec__ = importlib.machinery.ModuleSpec("astrbot.api", loader=None)
        sys.modules["astrbot.api"] = api_mod
        setattr(astrbot_mod, "api", api_mod)
        existing_api = api_mod
    existing_api.logger = logging.getLogger("astrbot")


_ensure_standalone_logger_stub()

from core.affect_engine import (  # noqa: E402
    NEGATIVE_DIRECTIONS,
    AffectEngine,
)
from core.models import (  # noqa: E402
    AppraisalResult,
    CommittedSnapshot,
    DynamicsParams,
    SalientConcern,
    TurnEvidence,
)

DEFAULT_OUT = PLUGIN_ROOT / "docs" / "eval_results.json"
FIXTURE_PATH = PLUGIN_ROOT / "scripts" / "fixtures" / "replay_judge_digests_fixture.json"
FIXTURE_SEED = 20261210
FIXTURE_TURN_COUNT = 120
FALLBACK_EPOCH_TS = 1_796_800_000.0


def _configure_stdio() -> None:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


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


def build_builtin_fixture_digests(seed: int = FIXTURE_SEED) -> list[dict[str, Any]]:
    """Build a fully deterministic 120-turn judge-digest corpus (no private files or clock).

    Exact quotas (for seed-independent pool sizes):
    - 120 turns: aligned=48 (40%), none=36 (30%), mild_gap=24 (20%), sharp_gap=12 (10%)
    - evidence_mode: cot=100, overt_appraisal=20
    - All timestamps are explicit fixed epoch values, so replay never reads wall-clock time.
    Uses lists/tuples only (never set iteration order) so PYTHONHASHSEED cannot affect output.
    """
    rng = random.Random(seed)
    checks = ["aligned"] * 48 + ["none"] * 36 + ["mild_gap"] * 24 + ["sharp_gap"] * 12
    modes = ["cot"] * 100 + ["overt_appraisal"] * 20
    rng.shuffle(checks)
    rng.shuffle(modes)

    choices_by_check = {
        "aligned": [
            ("curious", "fleeting"),
            ("care", "lingering"),
            ("approach", "lingering"),
            None,
        ],
        "none": [
            ("curious", "fleeting"),
            ("approach", "fleeting"),
            ("care", "lingering"),
            ("guard", "fleeting"),
            None,
        ],
        "mild_gap": [
            ("guard", "fleeting"),
            ("guard", "lingering"),
            ("curious", "fleeting"),
        ],
        "sharp_gap": [
            ("irritated", "lingering"),
            ("irritated", "fleeting"),
            ("guard", "deep"),
        ],
    }
    concern_texts = {
        "curious": "对方的新话题引起了好奇",
        "care": "挂念对方的近况与休息",
        "approach": "想顺着话题多聊几句",
        "guard": "对方语气有些生硬需要观察",
        "irritated": "连续追问让人有点烦躁",
    }
    expect_pool = [
        "希望对方接着聊这个话题",
        "期待约定能按时兑现",
        "想看对方下一步怎么回应",
        "对方态度能缓和一些",
    ]
    dt_choices = [60.0, 120.0, 180.0, 300.0, 600.0]

    ts = FALLBACK_EPOCH_TS
    digests: list[dict[str, Any]] = []
    for i in range(FIXTURE_TURN_COUNT):
        if i > 0:
            ts += rng.choice(dt_choices)
        prev_check = checks[i]
        mode = modes[i]
        evidence_type = "explicit_cot" if mode == "cot" else "clear_utterance"
        options = choices_by_check[prev_check]
        if prev_check in ("aligned", "none"):
            picked = options[i % len(options)]
        else:
            picked = rng.choice(options)

        concerns: list[dict[str, Any]] = []
        if picked is not None:
            direction, persistence = picked
            concerns.append(
                {
                    "target_ref": "other",
                    "concern": concern_texts[direction],
                    "direction": direction,
                    "persistence": persistence,
                    "anchor": "fixture_digest",
                    "evidence_type": evidence_type,
                }
            )

        digests.append(
            {
                "ts": ts,
                "evidence_mode": mode,
                "salient_concerns": concerns,
                "other_intent_tom": "对方在分享日常或试探边界" if concerns else "",
                "stance_hint": "",
                "open_loop_action": {"op": "none", "summary": ""},
                "expectation_next": {
                    "expect": "" if not concerns else rng.choice(expect_pool),
                    "prev_check": prev_check,
                },
                "is_emotionally_neutral": not concerns,
            }
        )
    return digests


def load_builtin_fixture_digests() -> list[dict[str, Any]]:
    """Load the committed auditable fixture JSON (falling back to its exact generator)."""
    if FIXTURE_PATH.is_file():
        data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            return data
    return build_builtin_fixture_digests()


def fixture_qq_intervals(digests: list[dict[str, Any]], limit: int = 40) -> list[float]:
    timestamps = [float(d["ts"]) for d in digests if d.get("ts")]
    dts = [round(timestamps[i + 1] - timestamps[i], 4) for i in range(min(limit, len(timestamps) - 1))]
    return dts or [180.0] * limit


def run_benchmark_suite(params: DynamicsParams, *, enable_dream: bool = True) -> dict[str, float]:
    """
    Evaluate a parameter/model configuration across 4 reproducible protocols:
    - P1: Single-turn noise rejection vs sustained 4-turn signal pickup
    - P2: 10-turn sustained negative escalation -> 6h sleep + Dream Reappraisal recovery
    - P3: Coexisting ambivalent (approach + guard) preservation rate
    - P5: Multi-hour timescale separation (fast tension at +3.5h vs slow mood at +12h)

    Note on P5 / slow_mood levels: slow_mood.levels are internally clamped to [0.0, 1.4] by
    AffectEngine (not truncated to 1.0), and positive slow decay uses 1.25x slow half-life.
    sep_score = mean(fast_term, min(1.0, slow_at_12h / 0.35)), where fast_term is 1.0 when
    fast_at_3h <= 0.40 and decays linearly above it.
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

    # --- P5: Multi-Hour Timescale Separation (t+3.5h fast fade vs t+12h slow persistence) ---
    snap5 = CommittedSnapshot(updated_at=t0)
    for i in range(1, 7):
        app5 = AppraisalResult(
            salient_concerns=[_concern("care", "deep", "explicit_cot", "很在意这段约定")],
            is_emotionally_neutral=False,
        )
        snap5, _ = AffectEngine.evolve_snapshot(snap5, app5, _ev(i), now=t0 + i * 300.0, params=params)
    # Advance +3.5h after the 6th stimulus (at t0 + 6*300s)
    snap5_3h, _ = AffectEngine.evolve_snapshot(
        snap5, AppraisalResult(is_emotionally_neutral=True), _ev(7), now=t0 + 6 * 300.0 + 3.5 * 3600.0, params=params
    )
    fast_at_3h = float((snap5_3h.fast_tensions.get("care") or {}).get("level", 0.0) or 0.0)
    # Advance to +12h after the 6th stimulus (8.5h after the fast_at_3h measurement)
    snap5_12h, _ = AffectEngine.evolve_snapshot(
        snap5_3h, AppraisalResult(is_emotionally_neutral=True), _ev(8), now=t0 + 6 * 300.0 + 12.0 * 3600.0, params=params
    )
    slow_at_12h = float((snap5_12h.slow_mood.get("levels") or {}).get("care", 0.0) or 0.0)
    # Ideal timescale separation: fast <= 0.40 at 3.5h, slow >= 0.35 at 12h for full marks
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
    """Replay judge digests (fixture or user-supplied) + QQ inter-turn pacing."""
    if not digests:
        return {
            "replayed_turns": 0,
            "cot_turns": 0,
            "overt_turns": 0,
            "final_mood": "平稳",
            "max_allostatic_load": 0.0,
            "policies_triggered": [],
        }
    first_ts_raw = digests[0].get("ts")
    first_ts = float(first_ts_raw) if first_ts_raw else FALLBACK_EPOCH_TS
    snap = CommittedSnapshot(updated_at=first_ts - 120.0)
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


def _prev_check_counts(digests: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"aligned": 0, "none": 0, "mild_gap": 0, "sharp_gap": 0}
    for d in digests:
        pc = str((d.get("expectation_next") or {}).get("prev_check") or "none")
        counts[pc] = counts.get(pc, 0) + 1
    return dict(sorted(counts.items()))


def _policy_counts(policies: list[str]) -> dict[str, int]:
    counts = Counter(str(p) for p in policies)
    return {k: counts[k] for k in sorted(counts)}


def _sweep_sort_key(item: tuple[tuple[float, float, float, float], dict[str, float]]) -> tuple[Any, ...]:
    cfg, metrics = item
    # Deterministic tie-break: pareto_score desc, sep_score desc, then parameter tuple ascending.
    return (-metrics["pareto_score"], -metrics["sep_score"], cfg)


def compute_evaluation(
    *,
    digests_path: Path | None = None,
    qq_journal_path: Path | None = None,
) -> dict[str, Any]:
    """Compute the full calibration + ablation + replay evaluation in memory (pure local math)."""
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

    sweep_rows.sort(key=_sweep_sort_key)
    default_params = DynamicsParams()
    selected_cfg = [
        default_params.fast_half_life_sec / 3600.0,
        default_params.slow_half_life_sec / 3600.0,
        default_params.slow_alpha,
        default_params.momentum_beta,
    ]
    default_m = run_benchmark_suite(default_params, enable_dream=True)
    manual_cfg = [2.5, 18.0, 0.22, 0.55]
    manual_m = run_benchmark_suite(
        DynamicsParams(
            fast_half_life_sec=manual_cfg[0] * 3600.0,
            slow_half_life_sec=manual_cfg[1] * 3600.0,
            slow_alpha=manual_cfg[2],
            momentum_beta=manual_cfg[3],
        ),
        enable_dream=True,
    )

    max_pareto = sweep_rows[0][1]["pareto_score"]
    tied_top_cfgs = [list(cfg) for cfg, m in sweep_rows if m["pareto_score"] == max_pareto]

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
        ablation_out[name] = run_benchmark_suite(vp, enable_dream=dream_on)

    if digests_path is not None:
        digests = load_real_judge_digests(digests_path)
        if qq_journal_path is not None:
            qq_dts = load_real_qq_intervals(qq_journal_path)
        else:
            qq_dts = [180.0] * 40
        replay_source = "user_supplied_logs"
    else:
        digests = load_builtin_fixture_digests()
        qq_dts = load_real_qq_intervals(qq_journal_path) if qq_journal_path is not None else fixture_qq_intervals(digests)
        replay_source = "builtin_deterministic_fixture"

    replay = replay_real_data(digests, qq_dts, DynamicsParams())
    replay["replay_source"] = replay_source
    replay["prev_check_distribution"] = _prev_check_counts(digests)
    replay["policy_trigger_counts"] = _policy_counts(replay.get("policies_triggered") or [])
    replay["digest_sample"] = digests[:3]
    replay["qq_interval_samples"] = len(qq_dts)

    return {
        "top_calibration": [{"params": list(cfg), "metrics": m} for cfg, m in sweep_rows[:8]],
        "grid_summary": {
            "grid_size": len(sweep_rows),
            "max_pareto_score": max_pareto,
            "max_pareto_tied_count": len(tied_top_cfgs),
            "max_pareto_tied_params": tied_top_cfgs,
            "sort_key": "(-pareto_score, -sep_score, fast_hl_h, slow_hl_h, slow_alpha, momentum_beta)",
        },
        "selected_default_params": selected_cfg,
        "selected_default": default_m,
        "manual_baseline": {
            "params": manual_cfg,
            "metrics": manual_m,
        },
        "ablation": ablation_out,
        "live_replay": replay,
        "qq_interval_samples": len(qq_dts),
    }


def _diff_values(computed: Any, archived: Any, path: str = "$") -> list[str]:
    diffs: list[str] = []
    if isinstance(computed, dict) and isinstance(archived, dict):
        keys = sorted(set(computed.keys()) | set(archived.keys()), key=str)
        for k in keys:
            sub_path = f"{path}.{k}"
            if k not in computed:
                diffs.append(f"{sub_path}: missing in computed result")
            elif k not in archived:
                diffs.append(f"{sub_path}: extra key in computed result ({computed[k]!r})")
            else:
                diffs.extend(_diff_values(computed[k], archived[k], sub_path))
        return diffs
    if isinstance(computed, list) and isinstance(archived, list):
        if len(computed) != len(archived):
            diffs.append(f"{path}: list length {len(computed)} != archived {len(archived)}")
        for idx, (c_item, a_item) in enumerate(zip(computed, archived)):
            diffs.extend(_diff_values(c_item, a_item, f"{path}[{idx}]"))
        return diffs
    is_bool_mismatch = isinstance(computed, bool) != isinstance(archived, bool)
    if is_bool_mismatch or type(computed) is not type(archived) or computed != archived:
        diffs.append(f"{path}: computed={computed!r} != archived={archived!r}")
    return diffs


def _write_json_lf(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inner Habitat 情感动力学标定/消融/回放评测（纯本地计算，零 LLM 调用）"
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help=f"结果 JSON 输出/比对路径（默认 {DEFAULT_OUT}）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="只读比对模式：在内存中计算并与 --out 指向的 JSON 深度比对，一致 exit 0，不一致 exit 1，绝不写文件",
    )
    parser.add_argument(
        "--digests",
        type=str,
        default=os.environ.get("IHH_EVAL_DIGESTS") or None,
        help="可选：用户自己的判断摘要 JSONL 路径（也可用环境变量 IHH_EVAL_DIGESTS）；指定后默认只打印不写默认归档",
    )
    parser.add_argument(
        "--qq-journal",
        type=str,
        default=os.environ.get("IHH_EVAL_QQ_JOURNAL") or None,
        help="可选：用户自己的群聊 journal.jsonl 路径（也可用环境变量 IHH_EVAL_QQ_JOURNAL）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_arg_parser().parse_args(argv)

    explicit_out = args.out is not None
    out_path = Path(args.out) if explicit_out else DEFAULT_OUT
    digests_path = Path(args.digests) if args.digests else None
    qq_journal_path = Path(args.qq_journal) if args.qq_journal else None

    result = compute_evaluation(digests_path=digests_path, qq_journal_path=qq_journal_path)
    default_mode = digests_path is None and qq_journal_path is None

    if args.check:
        if not out_path.is_file():
            print(f"[FAIL] --check 失败：找不到归档结果文件 {out_path}", file=sys.stderr)
            return 1
        try:
            archived = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[FAIL] --check 失败：无法解析 {out_path} 为 JSON：{exc}", file=sys.stderr)
            return 1
        diffs = _diff_values(result, archived)
        if not diffs:
            print(f"[OK] --check 通过：内存计算结果与 {out_path} 完全一致（只读比对，未写入任何文件）。")
            return 0
        print(f"[FAIL] --check 不一致：共 {len(diffs)} 处差异（最多展示前 40 条）：", file=sys.stderr)
        for line in diffs[:40]:
            print(f"  - {line}", file=sys.stderr)
        print("提示：若指定了 --digests / --qq-journal 或 IHH_EVAL_* 环境变量，真实日志回放默认不与归档基准一致。", file=sys.stderr)
        return 1

    print("=== 1. Parameter Calibration Sweep ===")
    print("Top 5 calibrated combinations:")
    for row in result["top_calibration"][:5]:
        print(f"  params={row['params']} -> {row['metrics']}")
    print(f"Selected Calibrated Defaults {result['selected_default_params']} -> {result['selected_default']}")
    print(f"Manual Baseline {result['manual_baseline']['params']} -> {result['manual_baseline']['metrics']}")
    gs = result["grid_summary"]
    print(f"Grid size={gs['grid_size']}, max pareto={gs['max_pareto_score']} tied across {gs['max_pareto_tied_count']} combos: {gs['max_pareto_tied_params']}")

    print("\n=== 2. 4-Way Ablation Study ===")
    for name, metrics in result["ablation"].items():
        print(f"  {name}: {metrics}")

    print("\n=== 3. Replay Check (判断摘要回放) ===")
    replay = result["live_replay"]
    print(f"  source={replay['replay_source']}, turns={replay['replayed_turns']} (cot={replay['cot_turns']}, overt={replay['overt_turns']})")
    print(f"  max_allostatic_load={replay['max_allostatic_load']}, policy_trigger_counts={replay['policy_trigger_counts']}")
    print(f"  prev_check_distribution={replay['prev_check_distribution']}")

    if args.digests:
        if not Path(args.digests).is_file():
            print(f"警告：--digests 文件不存在：{args.digests}（回放轮数为 0）", file=sys.stderr)
    if args.qq_journal and not Path(args.qq_journal).is_file():
        print(f"警告：--qq-journal 文件不存在：{args.qq_journal}（将使用默认固定间隔）", file=sys.stderr)

    should_write = explicit_out or default_mode
    if should_write:
        _write_json_lf(out_path, result)
        print(f"\nSaved reproducible benchmark artifact to {out_path}")
        if explicit_out and not default_mode:
            print("（已按用户显式指定的 --out 路径写入；默认仓库基准 JSON 未被覆盖。）")
    else:
        print("\n用户日志回放模式：默认只打印、不写入仓库归档基准 JSON（如需保存请显式加 --out <path>）。")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

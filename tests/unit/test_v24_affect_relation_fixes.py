from __future__ import annotations

import inspect
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.affect_engine import (  # noqa: E402
    BASELINE_NEUTRAL,
    AffectEngine,
    _loops_overlap,
    _soft_cap_level,
    _update_open_loops,
    compute_allostatic_load,
)
from core.continuity_monitor import BlackoutWindow, ProtocolHealthSnapshot  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import (  # noqa: E402
    AppraisalResult,
    CommittedSnapshot,
    DynamicsParams,
    SalientConcern,
    TurnEvidence,
)
from core.projector import Projector, build_mood_brief  # noqa: E402
from core.relationship_engine import (  # noqa: E402
    _APOLOGY_WORDS,
    GiftCreditResult,
    RelationshipBond,
    RelationshipEngine,
    TouchCreditResult,
    TouchGuardConfig,
    apply_touch_credit,
    can_propagate_gossip,
    compute_gift_credit,
    gossip_topic_boost,
    relay_gossip_step,
)


def _ev(seq: int = 1, text: str = "你好", *, kept_silent: bool = False, actor: str = "u1", group: bool = False) -> TurnEvidence:
    return TurnEvidence(
        run_id=f"r_{seq}",
        umo=f"napcat:{'GroupMessage' if group else 'FriendMessage'}:g1",
        turn_seq=seq,
        base_state_version=0,
        actor_id=actor,
        actor_name="测试",
        is_group=group,
        user_text=text,
        cot_window_text="",
        cot_sha1="",
        cot_chars=0,
        evidence_mode="overt_appraisal",
        assistant_text="",
        kept_silent=kept_silent,
        created_at=1000.0 + seq,
    )


def _appr(
    direction: str = "approach",
    persistence: str = "lingering",
    *,
    neutral: bool = False,
    prev_check: str = "none",
    expect: str = "",
    loop_op: str = "none",
    loop_summary: str = "",
    concern: str = "原话测试刺激",
) -> AppraisalResult:
    concerns = [] if neutral else [SalientConcern("other", concern, direction, persistence, "原话锚点")]
    return AppraisalResult(
        salient_concerns=concerns,
        open_loop_action={"op": loop_op, "summary": loop_summary},
        expectation_next={"expect": expect, "prev_check": prev_check},
        is_emotionally_neutral=neutral,
        valid=True,
    )


class _SpyRng:
    def __init__(self, value: float = 0.1) -> None:
        self.value = value
        self.calls = 0

    def random(self) -> float:
        self.calls += 1
        return self.value


class TestV24AffectRelationFixes(unittest.TestCase):
    # ------------------------------------------------------------------
    # A. Affect: 3-layer mood, physio bias, dominant hysteresis, overload, bugs
    # ------------------------------------------------------------------

    def test_01_baseline_ema_gentler_than_fast_tensions(self) -> None:
        params = DynamicsParams()
        t0 = 10_000.0
        snap = CommittedSnapshot(updated_at=t0)
        init_base = dict(snap.baseline_mood)
        fast_deltas = []
        for i in range(1, 6):
            now = t0 + i * 300.0  # strong stimulus once every 5 minutes
            prev_fast = float((snap.fast_tensions.get("approach") or {}).get("level", 0.0))
            snap, _ = AffectEngine.evolve_snapshot(
                snap,
                _appr("approach", "deep"),
                _ev(i),
                now=now,
                params=params,
            )
            new_fast = snap.fast_tensions["approach"]["level"]
            fast_deltas.append(new_fast - prev_fast)
            for k in BASELINE_NEUTRAL:
                self.assertIn(k, snap.baseline_mood)
                self.assertGreaterEqual(snap.baseline_mood[k], 0.0)
                self.assertLessEqual(snap.baseline_mood[k], 1.0)
        sec_shift = abs(snap.baseline_mood["security"] - 0.5)
        self.assertLess(sec_shift, 0.05)
        self.assertLess(sec_shift, max(fast_deltas) * 0.1)
        self.assertGreater(snap.fast_tensions["approach"]["level"], 0.4)

    def test_02_baseline_offline_10h_half_life_decay_to_neutral(self) -> None:
        params = DynamicsParams()
        t0 = 50_000.0
        prev = CommittedSnapshot(
            updated_at=t0,
            baseline_mood={"security": 0.90, "sleep_debt": 0.60, "comfort": 0.20},
        )
        ratio = math.pow(0.5, (10.0 * 3600.0) / params.baseline_half_life_sec)
        dec10 = AffectEngine.project_decayed_view(prev, now=t0 + 10 * 3600.0, params=params)
        for k, neutral_v in BASELINE_NEUTRAL.items():
            expected = round(neutral_v + (prev.baseline_mood[k] - neutral_v) * ratio, 4)
            self.assertAlmostEqual(dec10.baseline_mood[k], expected, places=3)
            self.assertLess(
                abs(dec10.baseline_mood[k] - neutral_v),
                abs(prev.baseline_mood[k] - neutral_v) * 0.65,
            )
        dec24 = AffectEngine.project_decayed_view(prev, now=t0 + 24 * 3600.0, params=params)
        self.assertLess(
            abs(dec24.baseline_mood["security"] - BASELINE_NEUTRAL["security"]),
            abs(dec10.baseline_mood["security"] - BASELINE_NEUTRAL["security"]),
        )

    def test_03_physio_bias_modulates_without_duplicate_anxiety_card(self) -> None:
        t0 = 20_000.0
        prev = CommittedSnapshot(
            fast_tensions={
                "irritated": {
                    "level": 0.40,
                    "concern": "有点烦",
                    "anchor": "a",
                    "effect_id": "mood:irritated:base",
                    "updated_at": t0,
                }
            },
            updated_at=t0,
        )
        plain, _ = AffectEngine.evolve_snapshot(prev, _appr(neutral=True), _ev(1), now=t0 + 10)
        biased, _ = AffectEngine.evolve_snapshot(
            prev,
            _appr(neutral=True),
            _ev(1),
            now=t0 + 10,
            physio_bias={"anxiety_bias": 0.3},
        )
        self.assertEqual(set(biased.fast_tensions.keys()), set(prev.fast_tensions.keys()))
        effect_ids = [s.get("effect_id") for s in biased.fast_tensions.values()]
        self.assertEqual(len(effect_ids), len(set(effect_ids)))
        self.assertGreater(biased.fast_tensions["irritated"]["level"], plain.fast_tensions["irritated"]["level"])
        self.assertGreater(biased.allostatic_load, plain.allostatic_load)

        # frag_bump / caffeine_overdose aliases map to bias without creating cards either
        frag_biased, _ = AffectEngine.evolve_snapshot(
            prev, _appr(neutral=True), _ev(1), now=t0 + 10, physio_bias={"frag_bump": 0.6}
        )
        self.assertEqual(set(frag_biased.fast_tensions.keys()), {"irritated"})
        self.assertGreater(frag_biased.allostatic_load, plain.allostatic_load)

    def test_04_physio_fatigue_bias_raises_sleep_debt_target(self) -> None:
        t0 = 30_000.0
        prev = CommittedSnapshot(updated_at=t0)
        rested, _ = AffectEngine.evolve_snapshot(prev, _appr(neutral=True), _ev(1), now=t0 + 600)
        tired, _ = AffectEngine.evolve_snapshot(
            prev, _appr(neutral=True), _ev(1), now=t0 + 600, physio_bias={"fatigue_bias": 0.6}
        )
        self.assertGreater(tired.baseline_mood["sleep_debt"], rested.baseline_mood["sleep_debt"])
        self.assertGreaterEqual(tired.baseline_mood["sleep_debt"], 0.0)

    def test_05_hidden_show_icon_card_internal_weight_only(self) -> None:
        now = time.time()
        hidden_concern = "SECRET_HIDDEN_CONCERN_XYZ"
        prev = CommittedSnapshot(
            fast_tensions={
                "irritated": {
                    "level": 0.85,
                    "concern": hidden_concern,
                    "anchor": "a",
                    "show_icon": False,
                    "updated_at": now,
                },
                "approach": {
                    "level": 0.55,
                    "concern": "想自然搭话",
                    "anchor": "b",
                    "updated_at": now,
                },
            },
            slow_mood={"levels": {"irritated": 0.5}, "velocity": {}},
            updated_at=now,
        )
        evolved, _ = AffectEngine.evolve_snapshot(
            prev, _appr(neutral=True), _ev(1), now=now + 30
        )
        # Hidden irritated still drives internal dominant/weight computation
        self.assertEqual(evolved.dominant_direction, "irritated")
        self.assertNotIn(hidden_concern, evolved.mood_summary_text)
        self.assertNotIn("心里微微有点别扭烦躁", evolved.mood_summary_text)

        # Hidden card also feeds internal slow-mood pull on a non-opposing stimulus turn
        stim, _ = AffectEngine.evolve_snapshot(prev, _appr("curious", "lingering"), _ev(2), now=now + 30)
        slow_irr = stim.slow_mood["levels"].get("irritated", 0.0)
        self.assertGreater(slow_irr, 0.45)  # pulled up from hidden fast irritated (~0.85)

        # meta.show_icon=False also respected
        meta_prev = CommittedSnapshot(
            fast_tensions={
                "guard": {"level": 0.9, "concern": "HIDDEN_META_GUARD", "meta": {"show_icon": False}}
            },
            updated_at=now,
        )
        meta_dec = AffectEngine.project_decayed_view(meta_prev, now=now + 10)
        self.assertNotIn("HIDDEN_META_GUARD", meta_dec.mood_summary_text)
        self.assertEqual(meta_dec.dominant_direction, "guard")

        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "h.db")
            try:
                store.commit_affect_cas(
                    run_id="h1", umo="u1", turn_seq=1, base_state_version=0, evidence_mode="cot",
                    new_snapshot=prev, audit_payload={},
                )
                txt, _ = Projector(store).build_context_text(
                    actor_id="u1", actor_name="U", is_group=False, now=now + 10
                )
                self.assertNotIn(hidden_concern, txt)
            finally:
                store.close()

    def test_06_soft_cap_bounds_extreme_fast_levels(self) -> None:
        params = DynamicsParams()
        self.assertAlmostEqual(_soft_cap_level(0.5, 1.35), 0.5, places=6)
        s1 = _soft_cap_level(1.8, params.soft_cap_fast_level)
        s2 = _soft_cap_level(50.0, params.soft_cap_fast_level)
        self.assertLess(s1, params.soft_cap_fast_level)
        self.assertLessEqual(s2, params.soft_cap_fast_level)
        self.assertLess(s2 - s1, 0.2)
        prev = CommittedSnapshot(
            fast_tensions={"irritated": {"level": 1.8, "concern": "爆", "anchor": "a"}},
            updated_at=1000.0,
        )
        snap, _ = AffectEngine.evolve_snapshot(prev, _appr("irritated", "deep"), _ev(1), now=1010.0)
        self.assertLessEqual(snap.dominant_strength, params.soft_cap_fast_level)
        self.assertLessEqual(snap.fast_tensions["irritated"]["level"], 1.8)

    def test_07_dominant_alternating_20s_stimuli_no_flapping(self) -> None:
        t0 = 100_000.0
        snap = CommittedSnapshot(updated_at=t0)
        dirs: list[str] = []
        for i in range(1, 11):
            d = "approach" if i % 2 == 1 else "irritated"
            snap, _ = AffectEngine.evolve_snapshot(
                snap, _appr(d, "lingering"), _ev(i), now=t0 + i * 20.0
            )
            dirs.append(snap.dominant_direction)
        first_dom = dirs[0]
        self.assertTrue(first_dom)
        self.assertEqual(dirs[0], "approach")
        # Within 180s minimum dwell of the first dominant (set at t0+20 -> until t0+200), never flips.
        # For turns 1..9 timestamps are t0+20 .. t0+180 -> elapsed dwell < 180s.
        for d in dirs[:9]:
            self.assertEqual(d, first_dom)
        # Never alternates back and forth minute to minute
        switches = sum(1 for a, b in zip(dirs, dirs[1:]) if a != b)
        self.assertLessEqual(switches, 1)

    def test_08_dominant_240s_strong_switch_and_gap_hysteresis(self) -> None:
        t0 = 200_000.0
        prev = CommittedSnapshot(
            fast_tensions={"approach": {"level": 0.30, "concern": "旧暖意", "anchor": "a", "updated_at": t0}},
            slow_mood={"levels": {"approach": 0.2}, "velocity": {}},
            dominant_direction="approach",
            dominant_since=t0,
            dominant_strength=0.3,
            updated_at=t0,
        )
        # After 240s, clearly stronger negative candidate switches.
        switched, _ = AffectEngine.evolve_snapshot(
            prev, _appr("irritated", "deep"), _ev(2), now=t0 + 240.0
        )
        self.assertEqual(switched.dominant_direction, "irritated")
        self.assertEqual(switched.dominant_since, t0 + 240.0)

        # Same 240s dwell elapsed, but new candidate NOT stronger by hysteresis gap -> stays.
        prev_strong = CommittedSnapshot(
            fast_tensions={"approach": {"level": 0.85, "concern": "强暖意", "anchor": "a", "updated_at": t0}},
            dominant_direction="approach",
            dominant_since=t0,
            dominant_strength=0.85,
            updated_at=t0,
        )
        kept, _ = AffectEngine.evolve_snapshot(
            prev_strong, _appr("curious", "fleeting"), _ev(3), now=t0 + 240.0
        )
        self.assertEqual(kept.dominant_direction, "approach")
        self.assertEqual(kept.dominant_since, t0)
        self.assertGreaterEqual(kept.dominant_strength, 0.0)
        # project_decayed_view also computes/updates dominant fields
        dec = AffectEngine.project_decayed_view(switched, now=t0 + 300.0)
        self.assertIsInstance(dec.dominant_direction, str)
        self.assertGreaterEqual(dec.dominant_strength, 0.0)

    def test_09_overload_double_threshold_nonlethal_and_gentle_text(self) -> None:
        params = DynamicsParams()
        t0 = 300_000.0
        hot_prev = CommittedSnapshot(
            fast_tensions={
                "irritated": {"level": 1.2, "concern": "刺", "anchor": "a"},
                "guard": {"level": 0.9, "concern": "防", "anchor": "b"},
            },
            slow_mood={"levels": {"irritated": 0.9, "guard": 0.6}, "velocity": {}},
            updated_at=t0,
        )
        over, _ = AffectEngine.evolve_snapshot(hot_prev, _appr("irritated", "deep"), _ev(1), now=t0 + 10, params=params)
        self.assertTrue(over.overload_active)
        self.assertEqual(over.overload_since, t0 + 10)
        self.assertEqual(over.mention_policy, "tone_only")
        self.assertIn("情绪有点过载，需要安静缓一缓", over.mood_summary_text)
        self.assertNotIn("0.", over.mood_summary_text)

        # Non-lethal: existing emotions not zeroed, and fresh negative impulse damped vs non-overloaded control
        self.assertGreater(over.fast_tensions["irritated"]["level"], 0.0)
        normal_prev = CommittedSnapshot(
            fast_tensions={"irritated": {"level": 0.5, "concern": "c", "anchor": "a"}},
            overload_active=False,
            updated_at=t0,
        )
        over_prev2 = CommittedSnapshot(
            fast_tensions={"irritated": {"level": 0.5, "concern": "c", "anchor": "a"}},
            overload_active=True,
            overload_since=t0 - 100,
            updated_at=t0,
        )
        n_out, _ = AffectEngine.evolve_snapshot(normal_prev, _appr("irritated", "lingering"), _ev(2), now=t0 + 10)
        o_out, _ = AffectEngine.evolve_snapshot(over_prev2, _appr("irritated", "lingering"), _ev(2), now=t0 + 10)
        self.assertLess(o_out.fast_tensions["irritated"]["level"], n_out.fast_tensions["irritated"]["level"])

        # Hysteresis band: load/neg_fast sum between 0.85 and 1.35 keeps previous overload state
        band_prev_on = CommittedSnapshot(
            fast_tensions={"irritated": {"level": 0.55}, "guard": {"level": 0.5}},
            overload_active=True,
            overload_since=t0,
            updated_at=t0,
        )
        band_prev_off = CommittedSnapshot(
            fast_tensions={"irritated": {"level": 0.55}, "guard": {"level": 0.5}},
            overload_active=False,
            updated_at=t0,
        )
        b_on, _ = AffectEngine.evolve_snapshot(band_prev_on, _appr(neutral=True), _ev(3), now=t0 + 20)
        b_off, _ = AffectEngine.evolve_snapshot(band_prev_off, _appr(neutral=True), _ev(3), now=t0 + 20)
        self.assertTrue(b_on.overload_active)
        self.assertFalse(b_off.overload_active)
        self.assertEqual(b_on.overload_since, t0)

        released = AffectEngine.project_decayed_view(over, now=t0 + 72 * 3600.0, params=params)
        self.assertFalse(released.overload_active)
        self.assertEqual(released.overload_since, 0.0)

    def test_10_neutral_sharp_gap_creates_zero_debt(self) -> None:
        now = time.time()
        prev = CommittedSnapshot(updated_at=now - 60, last_expectation="他答应今天来")
        out, meta = AffectEngine.evolve_snapshot(
            prev,
            _appr(neutral=True, prev_check="sharp_gap"),
            _ev(1),
            now=now,
        )
        self.assertEqual(out.emotional_debt, [])
        self.assertEqual(meta["arousal_tier"], "low")
        # Existing debt is not amplified by non-aligned align_factor on neutral turn
        prev_with_debt = CommittedSnapshot(
            emotional_debt=[{"summary": "旧债", "weight": 0.5, "ts": now - 3600}],
            last_expectation="他答应来",
            updated_at=now,
        )
        kept_debt, _ = AffectEngine.evolve_snapshot(
            prev_with_debt, _appr(neutral=True, prev_check="sharp_gap"), _ev(2), now=now + 1
        )
        self.assertLessEqual(len(kept_debt.emotional_debt), 1)
        self.assertLessEqual(kept_debt.emotional_debt[0]["weight"], 0.5)
        # Non-neutral sharp_gap with expectation still creates debt legitimately
        non_neu, _ = AffectEngine.evolve_snapshot(
            prev, _appr("irritated", "lingering", neutral=False, prev_check="sharp_gap"), _ev(3), now=now
        )
        self.assertGreaterEqual(len(non_neu.emotional_debt), 1)

    def test_11_open_loop_revise_no_match_never_overwrites_first(self) -> None:
        now = time.time()
        existing = [
            {"id": "l0", "summary": "给阿维画完那张海边夕阳草稿", "created_at": now - 3600, "updated_at": now - 600},
            {"id": "l1", "summary": "问林檎借的螺丝刀什么时候归还", "created_at": now - 3000, "updated_at": now - 500},
        ]
        out = _update_open_loops(
            existing, {"op": "revise", "summary": "明天下午三点去车站接表姐"}, now
        )
        summaries = [x["summary"] for x in out]
        self.assertIn("给阿维画完那张海边夕阳草稿", summaries)
        self.assertIn("问林檎借的螺丝刀什么时候归还", summaries)
        self.assertIn("明天下午三点去车站接表姐", summaries)
        self.assertEqual(len(out), 3)
        new_item = next(x for x in out if x["summary"] == "明天下午三点去车站接表姐")
        self.assertEqual(new_item["original_summary"], "明天下午三点去车站接表姐")
        self.assertEqual(out[0]["summary"], "明天下午三点去车站接表姐")

    def test_12_open_loop_revise_match_keeps_original_and_version_chain(self) -> None:
        now = time.time()
        orig_summary = "确认一下糖是不是他专门买的"
        rev1 = "确认一下糖是不是他专门买的而且是不是低糖款"
        rev2 = "确认一下糖是不是他专门买的以及低糖款放在哪"
        existing = [
            {
                "id": "l0",
                "summary": rev1,
                "original_summary": orig_summary,
                "created_at": now - 7200,
                "updated_at": now - 1800,
                "revisions": [orig_summary, rev1],
            }
        ]
        out = _update_open_loops(existing, {"op": "revise", "summary": rev2}, now)
        self.assertEqual(len(out), 1)
        item = out[0]
        self.assertEqual(item["summary"], rev2)
        self.assertEqual(item["original_summary"], orig_summary)
        self.assertEqual(item["created_at"], now - 7200)
        self.assertIn(rev2, item["revisions"])
        self.assertIn(orig_summary, item["revisions"])

    def test_13_open_loop_shared_7char_phrase_not_duplicate_and_cap_evicts_oldest(self) -> None:
        a1 = "今天天气真不错，我们下午一起去河边放风筝吧"
        b1 = "今天天气真不错，但是数据库备份任务又报错了"
        a2 = "我刚刚看到你说的那句话，想起小时候外婆家"
        b2 = "我刚刚看到你说的那张图，服务器配置要改了"
        self.assertFalse(_loops_overlap(a1, b1))
        self.assertFalse(_loops_overlap(a2, b2))

        now = time.time()
        loops = [{"id": "1", "summary": a1, "created_at": now - 100, "updated_at": now - 100}]
        merged = _update_open_loops(loops, {"op": "add", "summary": b1}, now)
        self.assertEqual(len(merged), 2)

        # Cap eviction drops oldest updated_at rather than overwriting arbitrary loops[0]
        distinct_summaries = [
            "给阿维画完海边夕阳的水彩草稿",
            "归还林檎借我的那把十字螺丝刀",
            "周末去巷口买新到的耶加咖啡豆",
            "修一下阳台上接触不良的台灯开关",
            "核对下周演唱会门票的看台座位",
            "给窗台的绿萝换一个大一号的花盆",
        ]
        old_loops = [
            {"id": f"k{i}", "summary": distinct_summaries[i], "created_at": now - (100 - i) * 100, "updated_at": now - (100 - i) * 100}
            for i in range(6)
        ]
        capped = _update_open_loops(old_loops, {"op": "add", "summary": "全新的第六条之外的新约定事项"}, now, max_loops=6)
        self.assertEqual(len(capped), 6)
        self.assertTrue(any(x["summary"] == "全新的第六条之外的新约定事项" for x in capped))
        self.assertFalse(any("海边夕阳的水彩草稿" in x["summary"] for x in capped))
        self.assertTrue(any("绿萝换一个大一号的花盆" in x["summary"] for x in capped))

    def test_14_project_decayed_view_recomputes_load_and_clears_stale_policy(self) -> None:
        t0 = time.time() - 30 * 86400.0
        prev = CommittedSnapshot(
            slow_mood={"levels": {"irritated": 1.2}, "velocity": {}},
            emotional_debt=[{"summary": "旧债", "weight": 0.9, "ts": t0}],
            allostatic_load=1.66,
            allostatic_policy="situation_retreat",
            allostatic_drive="STALE_DRIVE_藏起来别出现",
            mention_policy="tone_only",
            mood_summary_text="旧的烦躁；STALE_DRIVE_藏起来别出现",
            updated_at=t0,
        )
        params = DynamicsParams()
        dec = AffectEngine.project_decayed_view(prev, now=t0 + 20 * 86400.0, params=params)
        expected_load = compute_allostatic_load(dec.slow_mood["levels"], dec.emotional_debt, fatigue_level=0.0, params=params)
        self.assertAlmostEqual(dec.allostatic_load, expected_load, places=4)
        self.assertLess(dec.allostatic_load, prev.allostatic_load * 0.1)
        self.assertEqual(dec.allostatic_policy, "")
        self.assertEqual(dec.allostatic_drive, "")
        self.assertNotIn("STALE_DRIVE_藏起来别出现", dec.mood_summary_text)
        # Pure read-only projection does not mutate prev
        self.assertEqual(prev.allostatic_load, 1.66)
        self.assertEqual(prev.allostatic_drive, "STALE_DRIVE_藏起来别出现")

    # ------------------------------------------------------------------
    # B. Relationship: trust half-life, stage hysteresis, last_seen, resolve, permissions
    # ------------------------------------------------------------------

    def test_15_trust_half_life_decay_30d_grace_blackout_and_floors(self) -> None:
        t0 = 1_760_000_000.0
        base_kwargs = dict(
            actor_id="u_tr", display_name="老相识", stage="熟人", peak_stage="熟人",
            interact_count=30, familiarity=0.5, warmth=0.5, trust=0.70, playfulness=0.4,
            last_seen_ms=int(t0 * 1000), last_decay_at=t0, stage_since=t0 - 30 * 86400.0,
        )
        b_decay = RelationshipBond(**base_kwargs)
        RelationshipEngine.advance_decay(b_decay, now=t0 + 30 * 86400.0, blackout_windows=[])
        # 48h grace -> 28 effective days = exactly one 28d trust half-life -> ~0.35
        self.assertAlmostEqual(b_decay.trust, 0.35, delta=0.03)
        self.assertLess(b_decay.trust, 0.70 * 0.6)

        b_grace = RelationshipBond(**base_kwargs)
        RelationshipEngine.advance_decay(b_grace, now=t0 + 24 * 3600.0, blackout_windows=[])
        self.assertAlmostEqual(b_grace.trust, 0.70, places=4)

        b_blk = RelationshipBond(**base_kwargs)
        win = BlackoutWindow(
            window_id="w_hib", kind="hibernation", sub_reason="graceful_stop", scope="all",
            started_at=t0, ended_at=t0 + 30 * 86400.0, duration_sec=30 * 86400.0,
        )
        RelationshipEngine.advance_decay(b_blk, now=t0 + 30 * 86400.0, blackout_windows=[win])
        self.assertAlmostEqual(b_blk.trust, 0.70, places=4)

        b_pin = RelationshipBond(**{**base_kwargs, "pinned_min_stage": "熟人", "trust": 0.90})
        RelationshipEngine.advance_decay(b_pin, now=t0 + 400 * 86400.0, blackout_windows=[])
        self.assertGreaterEqual(b_pin.trust, 0.45)
        b_peak = RelationshipBond(**{**base_kwargs, "peak_stage": "挚友", "trust": 0.90})
        RelationshipEngine.advance_decay(b_peak, now=t0 + 400 * 86400.0, blackout_windows=[])
        self.assertGreaterEqual(b_peak.trust, 0.12)

    def test_16_compute_stage_no_078_self_acceleration_discount(self) -> None:
        bond = RelationshipBond(
            actor_id="u1", display_name="A", stage="挚友", peak_stage="挚友",
            interact_count=40, feed_count=20,
            familiarity=0.60, warmth=0.50, trust=0.50, playfulness=0.40,
        )
        # Old rec_mul=0.78 thresholds: tru>=0.468, warm>=0.4524 -> wrongly jumped to 偏爱.
        stage, peak = RelationshipEngine.compute_stage(bond)
        self.assertEqual(stage, "挚友")
        self.assertEqual(peak, "挚友")
        bond.pinned_min_stage = "偏爱"
        st_pin, _ = RelationshipEngine.compute_stage(bond)
        self.assertEqual(st_pin, "偏爱")

    def test_17_stage_promotion_single_step_dwell_and_active_seconds(self) -> None:
        t0 = 1_770_000_000.0
        bond = RelationshipBond(
            actor_id="u_p", display_name="P", stage="熟人", peak_stage="熟人",
            interact_count=80, feed_count=20, familiarity=0.6, warmth=0.68, trust=0.72, playfulness=0.6,
            stage_since=t0, active_seconds_in_stage=0.0,
        )
        # 25h dwell passed, numeric metrics exceed 偏爱, but active_seconds_in_stage insufficient
        st1, _ = RelationshipEngine.evaluate_stage_hysteresis(bond, now=t0 + 25 * 3600.0)
        self.assertEqual(st1, "熟人")
        # Enough active seconds -> single step promotion to 挚友 only (not straight to 偏爱)
        bond.active_seconds_in_stage = 1800.0
        st2, _ = RelationshipEngine.evaluate_stage_hysteresis(bond, now=t0 + 25 * 3600.0)
        self.assertEqual(st2, "挚友")
        self.assertEqual(bond.stage_since, t0 + 25 * 3600.0)
        self.assertEqual(bond.active_seconds_in_stage, 0.0)
        # Still cannot cascade straight to 偏爱 on the very next minute
        bond.active_seconds_in_stage = 5000.0
        st3, _ = RelationshipEngine.evaluate_stage_hysteresis(bond, now=t0 + 25 * 3600.0 + 60.0)
        self.assertEqual(st3, "挚友")
        # Low-tier hold is shortened (<=6h) as documented
        low = RelationshipBond(actor_id="l", display_name="L", stage="相识", peak_stage="相识",
                               interact_count=30, familiarity=0.5, stage_since=t0, active_seconds_in_stage=700)
        st_low, _ = RelationshipEngine.evaluate_stage_hysteresis(low, now=t0 + 7 * 3600.0)
        self.assertEqual(st_low, "熟人")

    def test_18_stage_demotion_two_threshold_band_and_pin_and_legacy_since(self) -> None:
        t0 = 1_771_000_000.0
        bond = RelationshipBond(
            actor_id="u_d", display_name="D", stage="偏爱", peak_stage="偏爱",
            interact_count=80, feed_count=20, familiarity=0.5, warmth=0.56, trust=0.60, playfulness=0.4,
            stage_since=t0, active_seconds_in_stage=5000.0,
        )
        # Below T_up (trust 0.68, warm 0.62) but above T_down=0.86*T_up (trust 0.5848, warm 0.5332) -> holds 偏爱
        st_hold, _ = RelationshipEngine.evaluate_stage_hysteresis(bond, now=t0 + 5 * 86400.0)
        self.assertEqual(st_hold, "偏爱")
        # Drop below hold line: before min_hold_sec stays; after min_hold_sec demotes.
        fresh = RelationshipBond(
            actor_id="f", display_name="F", stage="偏爱", peak_stage="偏爱",
            interact_count=80, feed_count=20, warmth=0.30, trust=0.30, familiarity=0.4,
            stage_since=t0,
        )
        s_before = RelationshipEngine.evaluate_stage_hysteresis(fresh, now=t0 + 3600.0, min_hold_sec=86400.0)[0]
        self.assertEqual(s_before, "偏爱")
        s_after = RelationshipEngine.evaluate_stage_hysteresis(fresh, now=t0 + 25 * 3600.0, min_hold_sec=86400.0)[0]
        self.assertNotEqual(s_after, "偏爱")

        # pinned_min_stage floor always wins even with zero axes & huge dwell
        pinned = RelationshipBond(
            actor_id="pn", display_name="PN", stage="偏爱", peak_stage="偏爱", pinned_min_stage="熟人",
            interact_count=80, familiarity=0.05, warmth=0.05, trust=0.05, stage_since=t0 - 10 * 86400.0,
        )
        st_pin, _ = RelationshipEngine.evaluate_stage_hysteresis(pinned, now=t0)
        self.assertEqual(st_pin, "熟人")
        self.assertEqual(pinned.peak_stage, "偏爱")

        # Legacy stage_since==0 initializes from last_decay_at instead of now -> no bogus reset
        legacy = RelationshipBond(
            actor_id="lg", display_name="LG", stage="熟人", peak_stage="熟人",
            last_decay_at=t0 - 7200.0, last_seen_ms=int((t0 - 3600.0) * 1000), stage_since=0.0,
        )
        RelationshipEngine.evaluate_stage_hysteresis(legacy, now=t0)
        self.assertEqual(legacy.stage_since, t0 - 7200.0)

    def test_19_active_seconds_rule_and_game_craft_last_seen_refresh(self) -> None:
        t0 = 1_772_000_000.0
        bond = RelationshipBond(actor_id="g1", display_name="G", last_seen_ms=int((t0 - 1000) * 1000))
        for kind in ("game_play", "game", "craft"):
            now = t0 + 100.0
            before_act = bond.active_seconds_in_stage
            RelationshipEngine.apply_interaction_event(bond, kind=kind, now=now)
            self.assertEqual(bond.last_seen_ms, int(now * 1000))
            self.assertEqual(bond.active_seconds_in_stage, before_act + 300.0)
            t0 = now

        act_after_normal = bond.active_seconds_in_stage
        RelationshipEngine.apply_interaction_event(bond, kind="chat", now=t0 + 120.0, same_day_recent=True)
        self.assertEqual(bond.active_seconds_in_stage, act_after_normal + 60.0)
        self.assertTrue(bond.last_active_day_key)

        act_before_touch = bond.active_seconds_in_stage
        RelationshipEngine.apply_interaction_event(bond, kind="pat", now=t0 + 200.0)
        self.assertEqual(bond.active_seconds_in_stage, act_before_touch)
        self.assertEqual(bond.last_seen_ms, int((t0 + 200.0) * 1000))

    def test_20_estranged_reunion_thaws_on_chat_but_never_by_touch(self) -> None:
        bond = RelationshipBond(
            actor_id="est", display_name="疏", bond_arc="estranged", arc_reason="40天未见",
            stage="熟人", peak_stage="熟人", interact_count=20, feed_count=5,
        )
        # Touch/pat never thaws estranged or adds repair_progress (anti head-pat abuse)
        for t in range(5):
            RelationshipEngine.apply_interaction_event(bond, kind="pat", now=1_700_000_000.0 + t * 100)
            self.assertEqual(bond.bond_arc, "estranged")
            self.assertEqual(bond.repair_progress, 0)
        # Genuine returning conversation thaws estranged (documented 久别重逢 design)
        RelationshipEngine.apply_interaction_event(bond, kind="chat", now=1_700_000_600.0)
        self.assertEqual(bond.bond_arc, "steady")

        # Strained hurt arc still requires verbal repair steps, never touch or single chat
        b2 = RelationshipBond(
            actor_id="st", display_name="伤", bond_arc="strained", arc_reason="争执",
            stage="熟人", peak_stage="熟人", interact_count=20, repair_progress=0,
        )
        for t in range(6):
            RelationshipEngine.apply_interaction_event(b2, kind="pat", now=1_700_001_000.0 + t * 100)
            self.assertEqual(b2.bond_arc, "strained")
            self.assertEqual(b2.repair_progress, 0)
        RelationshipEngine.apply_interaction_event(b2, kind="chat", now=1_700_001_700.0)
        self.assertEqual(b2.bond_arc, "strained")

        # Reunion discount only applies below peak and capped at peak (never above former peak)
        b_rec = RelationshipBond(
            actor_id="rec", display_name="归", stage="熟人", peak_stage="偏爱",
            interact_count=40, feed_count=20, familiarity=0.60, warmth=0.59, trust=0.56, playfulness=0.40,
        )
        s_rec, p_rec = RelationshipEngine.compute_stage(b_rec)
        self.assertEqual(s_rec, "偏爱")
        self.assertEqual(p_rec, "偏爱")
        b_cap = RelationshipBond(
            actor_id="cap", display_name="限", stage="熟人", peak_stage="挚友",
            interact_count=40, feed_count=20, familiarity=0.60, warmth=0.59, trust=0.56, playfulness=0.40,
        )
        s_cap, _ = RelationshipEngine.compute_stage(b_cap)
        self.assertEqual(s_cap, "挚友")  # recovered former peak 挚友 but never jumped to 偏爱 above peak

    def test_21_resolve_needs_verified_loop_resolution_flag(self) -> None:
        t0 = time.time()
        app = AppraisalResult(
            salient_concerns=[], open_loop_action={"op": "resolve", "summary": "之前那件事搞定了"},
            expectation_next={"prev_check": "none"}, is_emotionally_neutral=True, valid=True,
        )
        b_unverified = RelationshipBond(actor_id="u", display_name="U", trust=0.30, warmth=0.30)
        b_verified = RelationshipBond(actor_id="u", display_name="U", trust=0.30, warmth=0.30)
        RelationshipEngine.apply_turn_appraisal(b_unverified, appraisal=app, ev=_ev(1), now=t0)
        RelationshipEngine.apply_turn_appraisal(
            b_verified, appraisal=app, ev=_ev(1), now=t0, verified_loop_resolution=True
        )
        self.assertAlmostEqual(b_unverified.trust, 0.30, places=4)
        self.assertGreater(b_verified.trust, b_unverified.trust + 0.03)

    def test_22_high_stage_and_pure_guards_never_touch_permissions(self) -> None:
        t0 = time.time()
        bond = RelationshipBond(actor_id="m1", display_name="普通成员", stage="偏爱", peak_stage="偏爱",
                                interact_count=100, warmth=0.9, trust=0.9, playfulness=0.9, familiarity=0.9)
        RelationshipEngine.apply_interaction_event(bond, kind="chat", now=t0)
        RelationshipEngine.apply_turn_appraisal(bond, appraisal=_appr("care", "deep"), ev=_ev(1), now=t0 + 10)
        RelationshipEngine.evaluate_stage_hysteresis(bond, now=t0 + 20)
        self.assertFalse(hasattr(bond, "is_admin"))
        self.assertEqual(bond.category, "人")
        self.assertEqual(bond.attribution, "他")
        for fn in (apply_touch_credit, compute_gift_credit, can_propagate_gossip, relay_gossip_step, gossip_topic_boost):
            self.assertNotIn("is_admin", inspect.signature(fn).parameters)

    # ------------------------------------------------------------------
    # C. Anti-farm: apology/touch, touch credit, gift credit, gossip
    # ------------------------------------------------------------------

    def test_23_apology_words_verbal_only_and_pat_text_no_repair(self) -> None:
        for w in ("摸摸头", "抱抱", "哄"):
            self.assertNotIn(w, _APOLOGY_WORDS)
        for w in ("对不起", "抱歉", "sorry", "我错了", "是我不好"):
            self.assertIn(w, _APOLOGY_WORDS)
        now = time.time()
        bond = RelationshipBond(actor_id="s1", display_name="S", bond_arc="strained", arc_updated_at=now - 3600)
        RelationshipEngine.apply_turn_appraisal(
            bond, appraisal=_appr(neutral=True), ev=_ev(1, "摸摸头"), now=now
        )
        self.assertEqual(bond.repair_progress, 0)
        self.assertEqual(bond.bond_arc, "strained")
        RelationshipEngine.apply_turn_appraisal(
            bond, appraisal=_appr(neutral=True), ev=_ev(2, "对不起，是我不好"), now=now + 60
        )
        self.assertGreaterEqual(bond.repair_progress, 1)

    def test_24_touch_kinds_never_increment_repair_progress(self) -> None:
        now = time.time()
        bond = RelationshipBond(actor_id="s2", display_name="S2", bond_arc="strained",
                                repair_progress=0, arc_updated_at=now, trust=0.4)
        for i, k in enumerate(("pat", "touch", "act", "poke", "head_pat", "pat", "act") * 3):
            RelationshipEngine.apply_interaction_event(bond, kind=k, now=now + i * 200)
        self.assertEqual(bond.repair_progress, 0)
        self.assertEqual(bond.bond_arc, "strained")
        self.assertLessEqual(bond.trust, 0.4)
        # Verbal apology on strained bond still repairs (control)
        RelationshipEngine.apply_turn_appraisal(
            bond, appraisal=_appr(neutral=True), ev=_ev(99, "抱歉，刚刚语气重了"), now=now + 10000
        )
        self.assertGreater(bond.repair_progress, 0)

    def test_25_touch_credit_4_in_10min_dodge_until_expiry_and_cooldown(self) -> None:
        hist: list[float] = []
        until = 0.0
        daily = 0
        base = 1_000_000.0
        r_first = apply_touch_credit(now=base, touch_history=hist, is_annoyed_until=until, daily_pats=daily, day_key="2026-12-25")
        self.assertIsInstance(r_first, TouchCreditResult)
        self.assertGreater(r_first.credit_gain_scale, 0.0)
        # Cooldown: 20s after credited touch gets reduced/zero credit
        hist = r_first.new_touch_history
        r_cool = apply_touch_credit(now=base + 20.0, touch_history=hist, is_annoyed_until=0.0, daily_pats=r_first.new_daily_pats, day_key="2026-12-25")
        self.assertLess(r_cool.credit_gain_scale, r_first.credit_gain_scale)
        self.assertEqual(r_cool.credit_gain_scale, 0.0)
        self.assertEqual(r_cool.reason, "touch_cooldown")

        # Fresh isolated 4 raw attempts inside 10min (last at base+1200 so outside cooldown of first)
        h4: list[float] = []
        u4 = 0.0
        d4 = 0
        res4 = None
        for dt in (0.0, 20.0, 40.0, 60.0):
            res4 = apply_touch_credit(now=base + dt, touch_history=h4, is_annoyed_until=u4, daily_pats=d4, day_key="d")
            h4, u4, d4 = res4.new_touch_history, res4.annoyed_until, res4.new_daily_pats
        assert res4 is not None
        self.assertTrue(res4.is_annoyed)
        self.assertTrue(res4.triggered_annoyance)
        self.assertEqual(res4.dodge_action, "dodge_protect_head")
        self.assertEqual(res4.credit_gain_scale, 0.0)
        self.assertAlmostEqual(res4.annoyed_until, base + 60.0 + 1200.0, places=3)
        self.assertEqual(len(res4.new_touch_history), 4)

        # Poke during annoyed window: still dodges, 0 credit, does NOT extend expiry
        mid = apply_touch_credit(
            now=base + 60.0 + 300.0, touch_history=res4.new_touch_history,
            is_annoyed_until=res4.annoyed_until, daily_pats=res4.new_daily_pats, day_key="d",
            config={"cooldown_sec": 90.0},
        )
        self.assertTrue(mid.is_annoyed)
        self.assertFalse(mid.triggered_annoyance)
        self.assertEqual(mid.credit_gain_scale, 0.0)
        self.assertEqual(mid.dodge_action, "dodge_protect_head")
        self.assertEqual(mid.annoyed_until, res4.annoyed_until)

        # After 20min expiry -> recovers cleanly with positive credit
        after = apply_touch_credit(
            now=res4.annoyed_until + 10.0, touch_history=mid.new_touch_history,
            is_annoyed_until=mid.annoyed_until, daily_pats=mid.new_daily_pats, day_key="d",
        )
        self.assertFalse(after.is_annoyed)
        self.assertFalse(after.triggered_annoyance)
        self.assertEqual(after.dodge_action, "")
        self.assertGreater(after.credit_gain_scale, 0.0)
        self.assertIsInstance(TouchGuardConfig(), TouchGuardConfig)

    def test_26_touch_credit_daily_cap_and_spaced_100s_spam(self) -> None:
        cap_res = apply_touch_credit(
            now=5000.0, touch_history=[], is_annoyed_until=0.0, daily_pats=8, day_key="2026-12-25",
            config={"annoy_threshold": 4},
        )
        self.assertEqual(cap_res.credit_gain_scale, 0.0)
        self.assertEqual(cap_res.reason, "daily_touch_cap_reached")

        # 10 touches spaced 100s apart with high annoy threshold to isolate window curve & daily cap:
        # credit never increases and later touches are strictly 0 gain.
        h: list[float] = []
        d = 0
        zero_after: list[float] = []
        for i in range(10):
            r = apply_touch_credit(
                now=10_000.0 + i * 100.0, touch_history=h, is_annoyed_until=0.0,
                daily_pats=d, day_key="2026-12-25", config={"annoy_threshold": 999},
            )
            h, d = r.new_touch_history, r.new_daily_pats
            self.assertLessEqual(r.credit_gain_scale, 1.0 if i == 0 else 0.6)
            zero_after.append(r.credit_gain_scale)
        self.assertTrue(all(v == 0.0 for v in zero_after[5:]))
        self.assertLessEqual(d, 8)
        # Unconfigured defaults also give strictly 0 credit on the tail of that 100s-spaced burst
        h2: list[float] = []
        d2 = 0
        u2 = 0.0
        tail_zero = []
        for i in range(10):
            r = apply_touch_credit(now=20_000.0 + i * 100.0, touch_history=h2, is_annoyed_until=u2, daily_pats=d2, day_key="x")
            h2, d2, u2 = r.new_touch_history, r.new_daily_pats, r.annoyed_until
            tail_zero.append(r.credit_gain_scale)
        self.assertTrue(all(v == 0.0 for v in tail_zero[5:]))

    def test_27_gift_weekly_caps_and_daily_diminishing(self) -> None:
        g1 = compute_gift_credit(
            item_id="cake", tags=["food:sweet"], taste_map={"food:sweet": 1.0}, day_key="d1", week_key="w1",
            daily_full_used=0, weekly_full_used=0,
        )
        self.assertIsInstance(g1, GiftCreditResult)
        self.assertEqual(g1.weekly_full_next, 1)
        self.assertEqual(g1.daily_full_next, 1)
        self.assertTrue(g1.is_full_credit)
        self.assertAlmostEqual(g1.multiplier, 1.0, places=4)
        self.assertLessEqual(g1.axis_gains["warmth"], 0.06)
        self.assertGreater(g1.axis_gains["warmth"], 0.03)

        # Second weekly gift on a NEW day: week_mult 0.6 * day_mult 1.0 = 0.6 (consumes 2nd weekly slot)
        g2 = compute_gift_credit(
            item_id="cake2", tags=["food:sweet"], taste_map={"food:sweet": 1.0}, day_key="d2", week_key="w1",
            daily_full_used=0, weekly_full_used=g1.weekly_full_next, gift_kind_counts=g1.new_kind_counts,
        )
        self.assertAlmostEqual(g2.multiplier, 0.6, places=4)
        self.assertEqual(g2.weekly_full_next, 2)

        # Same day second gift (fresh week counter so weekly cap not binding) -> daily partial 0.25
        gd = compute_gift_credit(
            item_id="cake", tags=[], day_key="d1", week_key="w1", daily_full_used=1, weekly_full_used=0,
        )
        self.assertAlmostEqual(gd.multiplier, 0.25, places=4)
        self.assertFalse(gd.is_full_credit)

        # 3rd weekly gift onward: strictly zero
        g3 = compute_gift_credit(
            item_id="cake", tags=["food:sweet"], day_key="d3", week_key="w1",
            daily_full_used=0, weekly_full_used=g2.weekly_full_next, gift_kind_counts=g2.new_kind_counts,
        )
        self.assertEqual(g3.multiplier, 0.0)
        self.assertEqual(g3.reason, "weekly_gift_cap_reached")
        self.assertTrue(all(v == 0.0 for v in g3.axis_gains.values()))
        self.assertEqual(g3.weekly_full_next, 2)
        self.assertEqual(g3.daily_full_next, 0)

    def test_28_gift_taste_matrix_repeat_decay_and_caps(self) -> None:
        tmap = {"food:sweet": 1.25, "food:bitter": 0.4}
        liked = compute_gift_credit(item_id="a", tags=["food:sweet"], taste_map=tmap, day_key="d", week_key="w",
                                    daily_full_used=0, weekly_full_used=0)
        disliked = compute_gift_credit(item_id="b", tags=["food:bitter"], taste_map=tmap, day_key="d", week_key="w",
                                       daily_full_used=0, weekly_full_used=0)
        self.assertGreater(liked.axis_gains["warmth"], disliked.axis_gains["warmth"])
        mixed = compute_gift_credit(item_id="c", tags=["food:sweet", "food:bitter"], taste_map=tmap, day_key="d", week_key="w",
                                    daily_full_used=0, weekly_full_used=0)
        # Arithmetic mean of matched tags: (1.25 + 0.4)/2 = 0.825
        self.assertAlmostEqual(mixed.multiplier, 0.825, places=4)

        rep0 = compute_gift_credit(item_id="same", tags=[], day_key="d", week_key="w",
                                   daily_full_used=0, weekly_full_used=0, gift_kind_counts={})
        rep2 = compute_gift_credit(item_id="same", tags=[], day_key="d", week_key="w",
                                   daily_full_used=0, weekly_full_used=0, gift_kind_counts={"same": 2})
        self.assertLess(rep2.multiplier, rep0.multiplier)
        self.assertEqual(rep2.new_kind_counts["same"], 3)

        huge = compute_gift_credit(item_id="x", tags=["food:sweet"], taste_map={"food:sweet": 99.0}, day_key="d", week_key="w",
                                   daily_full_used=0, weekly_full_used=0, base_gain=10.0)
        self.assertLessEqual(huge.axis_gains["warmth"], 0.06)
        self.assertLessEqual(huge.axis_gains["trust"], 0.04)

    def test_29_25_feeds_or_pats_cannot_farm_high_stage(self) -> None:
        t0 = 1_774_000_000.0
        bond = RelationshipBond(actor_id="farmer", display_name="刷", interact_count=0, trust=0.12, warmth=0.08)
        d_used, w_used, kinds = 0, 0, {}
        for i in range(25):
            g = compute_gift_credit(
                item_id="same_gift", tags=["food:sweet"], taste_map={"food:sweet": 1.25},
                day_key="same_day", week_key="w1", daily_full_used=d_used, weekly_full_used=w_used, gift_kind_counts=kinds,
            )
            d_used, w_used, kinds = g.daily_full_next, g.weekly_full_next, g.new_kind_counts
            for ax, dv in g.axis_gains.items():
                setattr(bond, ax, min(1.0, getattr(bond, ax) + dv))
            # Also run normal interaction event to verify ordinary feed path cannot skyrocket
            bond.interact_count += 1
            bond.feed_count += 1
            RelationshipEngine.apply_interaction_event(bond, kind="feed", now=t0 + i * 600.0, same_day_recent=True)
        self.assertNotIn(bond.stage, {"挚友", "偏爱"})

        # 25 pats combined with touch credit scale: trust/repair/stage never farmed
        pb = RelationshipBond(actor_id="patfarmer", display_name="摸", interact_count=0, trust=0.12)
        h: list[float] = []
        u, d = 0.0, 0
        for i in range(25):
            r = apply_touch_credit(now=t0 + i * 130.0, touch_history=h, is_annoyed_until=u, daily_pats=d, day_key="d")
            h, u, d = r.new_touch_history, r.annoyed_until, r.new_daily_pats
            pb.warmth = min(1.0, pb.warmth + 0.02 * r.credit_gain_scale)
            pb.interact_count += 1
            RelationshipEngine.apply_interaction_event(pb, kind="pat", now=t0 + i * 130.0)
        self.assertNotIn(pb.stage, {"挚友", "偏爱"})
        self.assertLess(pb.trust, 0.2)

    def test_30_gossip_privacy_and_scope_gate_before_any_rng(self) -> None:
        now = 1_700_000_000.0
        base_entry = {
            "id": "g1", "scope_id": "group:A", "origin_scope_id": "group:A",
            "subject_actor_id": "u1", "about_actor_id": "u2", "tag": "rumor",
            "summary": "某人好像喜欢草莓蛋糕", "topic_weight": 0.8, "hop_count": 0,
            "never_gossip": False, "created_at": now - 60.0,
        }
        spy = _SpyRng(0.0)  # would always propagate if called!

        cases = []
        e_priv = {**base_entry, "never_gossip": True}
        cases.append((e_priv, "group:A", "never_gossip"))
        e_cross = {**base_entry, "scope_id": "private:B", "origin_scope_id": "group:A"}
        cases.append((e_cross, "private:B", "scope_mismatch"))  # origin group != current private
        e_cross2 = {**base_entry, "current": "x"}
        cases.append(({**base_entry}, "group:OTHER", "scope_mismatch"))
        e_origin = {**base_entry, "origin_scope_id": "group:OTHER"}
        cases.append((e_origin, "group:A", "scope_mismatch"))
        e_old = {**base_entry, "created_at": now - 80 * 3600.0}
        cases.append((e_old, "group:A", "expired"))
        e_hop3 = {**base_entry, "hop_count": 3}
        cases.append((e_hop3, "group:A", "max_hops_reached"))
        _ = e_cross2

        for entry, scope, expected_reason in cases:
            ok, reason = can_propagate_gossip(entry, current_scope_id=scope, now=now)
            self.assertFalse(ok)
            self.assertEqual(reason, expected_reason)
            out = relay_gossip_step(entry, current_scope_id=scope, now=now, rng=spy)
            self.assertIsNone(out)
            self.assertEqual(spy.calls, 0, f"rng must NEVER be called on refused gossip ({reason})")

        ok, reason = can_propagate_gossip(base_entry, current_scope_id="group:A", now=now)
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")

    def test_31_gossip_relay_success_decays_topic_and_strips_trust(self) -> None:
        now = 1_700_000_000.0
        entry = {
            "id": "g9", "scope_id": "group:A", "origin_scope_id": "group:A",
            "subject_actor_id": "u1", "tag": "taste", "summary": "喜欢喝乌龙",
            "topic_weight": 0.8, "hop_count": 0, "never_gossip": False,
            "created_at": now - 3600.0, "trust_delta": 0.5, "trust": 0.9,
        }
        spy = _SpyRng(0.1)
        out = relay_gossip_step(entry, current_scope_id="group:A", now=now, hop_probability=0.5, u=0.2, rng=spy)
        self.assertIsNotNone(out)
        assert out is not None
        self.assertEqual(spy.calls, 0)  # explicit u bypasses rng
        self.assertEqual(out["hop_count"], 1)
        self.assertLess(out["topic_weight"], 0.8)
        self.assertGreater(out["topic_weight"], 0.0)
        self.assertNotIn("trust_delta", out)
        self.assertNotIn("trust", out)
        self.assertEqual(out["origin_scope_id"], "group:A")

        # With u omitted, rng.random() is called exactly once AFTER gate passes
        out_rng = relay_gossip_step(entry, current_scope_id="group:A", now=now, hop_probability=0.5, rng=spy)
        self.assertIsNotNone(out_rng)
        self.assertEqual(spy.calls, 1)

        # Roll above probability -> no relay, still no extra rng call when u supplied
        spy2 = _SpyRng(0.99)
        miss = relay_gossip_step(entry, current_scope_id="group:A", now=now, hop_probability=0.5, u=0.99, rng=spy2)
        self.assertIsNone(miss)
        self.assertEqual(spy2.calls, 0)

    def test_32_gossip_max_3_hops_chain_and_topic_boost_time_decay(self) -> None:
        now = 1_700_000_000.0
        cur = {
            "id": "chain", "scope_id": "g1", "origin_scope_id": "g1",
            "summary": "传闻", "topic_weight": 1.0, "hop_count": 0,
            "never_gossip": False, "created_at": now,
        }
        for expected_hop in (1, 2, 3):
            nxt = relay_gossip_step(cur, current_scope_id="g1", now=now, u=0.0)
            self.assertIsNotNone(nxt)
            assert nxt is not None
            self.assertEqual(nxt["hop_count"], expected_hop)
            cur = nxt
        spy = _SpyRng(0.0)
        blocked = relay_gossip_step(cur, current_scope_id="g1", now=now, rng=spy)
        self.assertIsNone(blocked)
        self.assertEqual(spy.calls, 0)

        b_boost_later = gossip_topic_boost(entry={"topic_weight": 1.0, "created_at": now}, now=now + 24 * 3600.0)
        self.assertAlmostEqual(b_boost_later, 0.5, places=3)
        bond = RelationshipBond(actor_id="u", display_name="U", trust=0.42)
        gossip_topic_boost({"topic_weight": 1.0, "created_at": now}, now=now)
        self.assertAlmostEqual(bond.trust, 0.42, places=4)

    # ------------------------------------------------------------------
    # D. Projector: cross-session debt privacy, group device privacy, whole-sentence brief
    # ------------------------------------------------------------------

    def test_33_projector_emotional_debt_privacy_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "h.db")
            try:
                now = time.time()
                store.touch_relation_on_chat(actor_id="u_owner", actor_name="主人", ts=now - 60)
                store.calibrate_relation("u_owner", pinned_min_stage="熟人", now=now - 50)
                store.touch_relation_on_chat(actor_id="u_mem", actor_name="群友", ts=now - 60)
                marker_debt = "PRIVATE_DEBT_9988"
                marker_loop = "PRIVATE_LOOP_7766"
                snap = CommittedSnapshot(
                    state_version=1,
                    last_committed_turn_seq=1,
                    emotional_debt=[{"summary": f"{marker_debt} 私聊冲突", "weight": 0.8, "ts": now}],
                    open_loops=[{"id": "l1", "summary": f"{marker_loop} 私聊待办", "created_at": now, "updated_at": now}],
                    mood_summary_text="心里有点烦闷",
                    mention_policy="tone_only",
                    updated_at=now,
                )
                ok, _, rej = store.commit_affect_cas(
                    run_id="rp", umo="private:u_owner", turn_seq=1, base_state_version=0,
                    evidence_mode="cot", new_snapshot=snap, audit_payload={},
                )
                self.assertTrue(ok, rej)
                proj = Projector(store, max_chars=900)

                for aid in ("u_stranger", "u_mem"):
                    txt_g, _ = proj.build_context_text(
                        actor_id=aid, actor_name="群友", is_group=True,
                        current_umo="group:999", now=now + 20,
                    )
                    self.assertNotIn(marker_debt, txt_g)
                    self.assertNotIn(marker_loop, txt_g)

                # Non-allowed private casual (初见) also guarded
                store.touch_relation_on_chat(actor_id="u_new", actor_name="新友", ts=now)
                txt_new_priv, _ = proj.build_context_text(
                    actor_id="u_new", actor_name="新友", is_group=False,
                    current_umo="private:u_new", now=now + 25,
                )
                self.assertNotIn(marker_debt, txt_new_priv)

                # Allowed private view (owner non-初见 private, allow_global_loops=True) shows per original rules
                txt_owner, _ = proj.build_context_text(
                    actor_id="u_owner", actor_name="主人", is_group=False,
                    current_umo="private:u_owner", now=now + 30,
                )
                self.assertIn(marker_debt, txt_owner)

                # show_icon=False debt never displayed even when allowed
                snap2 = CommittedSnapshot(
                    emotional_debt=[{"summary": "HIDDEN_DEBT_XYZ", "weight": 0.9, "show_icon": False}],
                    mood_summary_text="还行", updated_at=now + 40,
                )
                store.commit_affect_cas(
                    run_id="rp2", umo="private:u_owner", turn_seq=2, base_state_version=1,
                    evidence_mode="cot", new_snapshot=snap2, audit_payload={},
                )
                txt_hid, _ = proj.build_context_text(
                    actor_id="u_owner", actor_name="主人", is_group=False,
                    current_umo="private:u_owner", now=now + 45,
                )
                self.assertNotIn("HIDDEN_DEBT_XYZ", txt_hid)
            finally:
                store.close()

    def test_34_projector_group_hides_napcat_device_details(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "h.db")
            try:
                now = time.time()
                psnap = ProtocolHealthSnapshot(
                    status="ws_disconnected", adapter_found=True, ws_connected=False,
                    qq_online=True, offline_since=now - 120, detail="NapCat WS disconnected",
                )
                proj = Projector(store, max_chars=680)
                txt_priv, _ = proj.build_context_text(
                    actor_id="admin", actor_name="主人", is_group=False, protocol_snap=psnap, now=now,
                )
                self.assertIn("NapCat", txt_priv)
                txt_grp, _ = proj.build_context_text(
                    actor_id="random_user", actor_name="路人", is_group=True, protocol_snap=psnap, now=now,
                )
                self.assertNotIn("NapCat", txt_grp)
                self.assertNotIn("协议端", txt_grp)
                self.assertNotIn("休眠", txt_grp)
                self.assertIn("外部通信边界", txt_grp)
                self.assertIn("无从知晓", txt_grp)
            finally:
                store.close()

    def test_35_mood_brief_canonical_order_whole_sentences_and_budget(self) -> None:
        snap = CommittedSnapshot(
            baseline_mood={"security": 0.85, "sleep_debt": 0.05, "comfort": 0.70},
            fast_tensions={
                "approach": {"level": 0.7, "effect_id": "c:approach"},
                "irritated": {"level": 0.9, "concern": "HIDDEN_CARD_MUST_NOT_LIST", "show_icon": False},
                "care": {"level": 0.5, "effect_id": "c:care"},
            },
            overload_active=False,
        )
        mood_line = "因为那句玩笑心里有些别扭；同时心底又有一点挂念"
        s = build_mood_brief(snap, mood_line, mention_policy="tone_only", max_chars=300)
        self.assertTrue(s.endswith("。"))
        self.assertLessEqual(len(s), 300)
        self.assertNotIn("…", s)
        self.assertNotIn("HIDDEN_CARD_MUST_NOT_LIST", s)
        self.assertIn("仅保留语气克制与边界感", s)
        # Every segment is a complete known sentence (no sliced half-clause)
        segments = [seg + "。" for seg in s.split("。") if seg]
        for seg in segments:
            self.assertTrue(seg.endswith("。"))
            self.assertGreaterEqual(len(seg), 4)
        # Canonical order: baseline -> dominant/mood -> visible cards -> boundary
        i_base = s.index("心里底色安稳松弛")
        i_mood = s.index("因为那句玩笑心里有些别扭")
        i_card = s.index("可见心情：")
        i_bound = s.index("仅保留语气克制与边界感")
        self.assertLess(i_base, i_mood)
        self.assertLess(i_mood, i_card)
        self.assertLess(i_card, i_bound)
        # Visible cards sorted deterministically: approach (0.7) before care (0.5); hidden irritated excluded from card list
        self.assertLess(s.index("想亲近搭话", i_card), s.index("有点挂念在意", i_card))
        self.assertEqual(s, build_mood_brief(snap, mood_line, mention_policy="tone_only", max_chars=300))

        # Tight budget 220 with very long mood text: never exceeds budget, never emits partial clause
        long_line = "；".join(f"第{i}段情绪描述包含一段很长很长的具体前因后果与人物细节描述" for i in range(12))
        tight = build_mood_brief(snap, long_line, mention_policy="explicit_share", max_chars=220)
        self.assertLessEqual(len(tight), 220)
        self.assertTrue(tight.endswith("。"))
        self.assertNotIn("…", tight)
        self.assertIn("可自然提起这份在意", tight)
        full_candidates = set(_complete_sentence_set(long_line))
        full_candidates.add("语境契合时可自然提起这份在意。")
        for seg in (x + "。" for x in tight.split("。") if x):
            if seg.startswith("可见心情：") or seg in ("心里底色安稳松弛，透着暖意。",) or seg == "此刻仅保留语气克制与边界感，不摊开细节。":
                continue
            self.assertIn(seg, full_candidates)
        self.assertIn("可自然提起这份在意", tight)

        # Mention policy anchors
        self.assertIn("仅保留语气克制与边界感", build_mood_brief(snap, mood_line, mention_policy="tone_only"))
        self.assertIn("可自然提起这份在意", build_mood_brief(snap, mood_line, mention_policy="explicit_share"))

    def test_36_projector_tail_only_deterministic_and_system_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "h.db")
            try:
                now = time.time()
                store.commit_affect_cas(
                    run_id="pd", umo="private:u1", turn_seq=1, base_state_version=0,
                    evidence_mode="cot",
                    new_snapshot=CommittedSnapshot(
                        fast_tensions={"approach": {"level": 0.6, "concern": "聊天开心", "anchor": "a", "updated_at": now}},
                        baseline_mood={"security": 0.7, "sleep_debt": 0.1, "comfort": 0.7},
                        mention_policy="tone_only", mood_summary_text="因「聊天开心」而想亲近搭话",
                        updated_at=now,
                    ),
                    audit_payload={},
                )
                proj = Projector(store, mood_brief_max_chars=240)
                self.assertEqual(proj.mood_brief_max_chars, 240)
                self.assertEqual(Projector(store, mood_brief_max_chars=999).mood_brief_max_chars, 360)
                self.assertEqual(Projector(store, mood_brief_max_chars=5).mood_brief_max_chars, 220)

                req = type("Req", (), {
                    "system_prompt": "BASE_SYSTEM_PROMPT_KEEP_ME",
                    "contexts": [{"role": "user", "content": "hi"}],
                    "extra_user_content_parts": [],
                })()
                orig_sys = req.system_prompt
                orig_ctx = list(req.contexts)
                proj.inject_into_request(req, actor_id="u1", actor_name="U", is_group=False, now=now + 10)
                self.assertEqual(len(req.extra_user_content_parts), 1)
                part1 = req.extra_user_content_parts[0].text
                proj.inject_into_request(req, actor_id="u1", actor_name="U", is_group=False, now=now + 10)
                self.assertEqual(len(req.extra_user_content_parts), 1)
                part2 = req.extra_user_content_parts[0].text
                self.assertEqual(part1, part2)
                self.assertEqual(req.system_prompt, orig_sys)
                self.assertEqual(req.contexts, orig_ctx)
                self.assertIn("仅保留语气克制与边界感", part1)
                self.assertTrue(getattr(req.extra_user_content_parts[0], "_no_save", False))
            finally:
                store.close()


def _complete_sentence_set(line: str) -> list[str]:
    out = []
    for part in line.split("；"):
        s = part.strip()
        if s:
            out.append(s + "。")
    return out


if __name__ == "__main__":
    unittest.main(verbosity=2)

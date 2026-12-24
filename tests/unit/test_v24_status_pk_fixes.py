from __future__ import annotations

import copy
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.item_catalog import (  # noqa: E402
    BAND_SPECS,
    PK_SPECS,
    SubstanceMetabolismEngine as S,
    _evaluate_pk_bands,
)
from core.models import PK_CONCENTRATION_EFFECT_IDS, StatusEffectInstance  # noqa: E402


def _t0() -> float:
    return datetime(2026, 12, 15, 12, 0).timestamp()


def _snap_objects(items: list) -> str:
    """Canonical byte-level snapshot of a mixed list of StatusEffectInstance and dicts."""
    plain = []
    for x in items:
        if isinstance(x, StatusEffectInstance):
            plain.append({"__obj__": True, **x.to_dict(now=1_700_000_000.0)})
        else:
            plain.append(copy.deepcopy(x))
    return json.dumps(plain, sort_keys=True, ensure_ascii=False)


class TestV24StatusPKFixes(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Merge semantics + copy-on-write immutability
    # ------------------------------------------------------------------

    def test_01_low_level_never_extends_high_level_and_pure_merge(self) -> None:
        now = 1_000_000.0
        old = S._make_effect("caffeinated", amplifier=1, duration_sec=2000.0, now=now, sources=["浓咖啡"], managed_by="pk_concentration")
        new_low = S._make_effect("caffeinated", amplifier=0, duration_sec=3600.0, now=now, sources=["淡咖啡", "水"], managed_by="pk_concentration")
        effs = [old]
        snap_old = old.to_dict(now=now)
        snap_new = new_low.to_dict(now=now)

        out = S._upsert_effect(effs, new_low)
        self.assertEqual(len(out), 1)
        merged = out[0]
        # Old higher-tier card expiry & max_duration_sec untouched (严禁低等级续命!)
        self.assertEqual(merged.expires_at, now + 2000.0)
        self.assertEqual(merged.max_duration_sec, 2000.0)
        self.assertEqual(merged.amplifier, 1)
        # Source traceability merged (<=4) on a new object, inputs completely untouched
        self.assertEqual(merged.source_items, ["浓咖啡", "淡咖啡", "水"])
        self.assertIsNot(merged, old)
        self.assertIsNot(merged, new_low)
        self.assertEqual(old.to_dict(now=now), snap_old)
        self.assertEqual(new_low.to_dict(now=now), snap_new)
        self.assertEqual(effs, [old])

    def test_02_high_overrides_equal_max_and_source_cap4_no_new_mutation(self) -> None:
        now = 2_000_000.0
        old = S._make_effect("sugar_rush", amplifier=0, duration_sec=800.0, now=now, sources=["A", "B"], managed_by="pk_concentration")
        new_high = S._make_effect(
            "sugar_rush", amplifier=1, duration_sec=3600.0, now=now,
            sources=["C", "D", "E", "F", "G"], managed_by="pk_concentration",
        )
        snap_new = copy.deepcopy(new_high.to_dict(now=now))
        out_high = S._upsert_effect([old], new_high, now=now)
        self.assertEqual(len(out_high), 1)
        self.assertEqual(out_high[0].amplifier, 1)
        self.assertEqual(out_high[0].expires_at, new_high.expires_at)
        self.assertEqual(out_high[0].max_duration_sec, new_high.max_duration_sec)
        self.assertLessEqual(len(out_high[0].source_items), 4)
        self.assertEqual(out_high[0].source_items, ["A", "B", "C", "D"])
        # new_ef never mutated nor aliased
        self.assertEqual(new_high.to_dict(now=now), snap_new)
        self.assertIsNot(out_high[0], new_high)

        # Same amplifier: max(expires_at) and monotonic consistent max_duration_sec
        old2 = S._make_effect("tipsy", amplifier=1, duration_sec=3000.0, now=now, managed_by="pk_concentration")
        old2.expires_at = now + 1000.0
        old2.max_duration_sec = 2000.0
        new_eq = S._make_effect("tipsy", amplifier=1, duration_sec=3000.0, now=now, managed_by="pk_concentration")
        new_eq.expires_at = now + 3000.0
        new_eq.max_duration_sec = 1800.0
        out_eq = S._upsert_effect([old2], new_eq)
        self.assertEqual(out_eq[0].expires_at, now + 3000.0)
        self.assertEqual(out_eq[0].max_duration_sec, max(2000.0, 1800.0))
        # Unchanged lower-level branch without touching expires_at even when new shorter/longer
        out_low_long = S._upsert_effect([old2], S._make_effect("tipsy", amplifier=0, duration_sec=9999.0, now=now))
        self.assertEqual(out_low_long[0].expires_at, old2.expires_at)
        self.assertEqual(out_low_long[0].max_duration_sec, old2.max_duration_sec)

    def test_03_composite_key_direct_and_pk_coexist_and_independent(self) -> None:
        now = _t0()
        direct_jit = S._make_effect(
            "caffeine_jitter", amplifier=1, duration_sec=7200.0, now=now,
            sources=["食物直接Buff"], managed_by="direct_apply",
        )
        pk_jit = S._make_effect(
            "caffeine_jitter", amplifier=0, duration_sec=5400.0, now=now,
            sources=["血浆浓度"], managed_by="pk_concentration",
        )
        merged1 = S._upsert_effect([direct_jit], pk_jit)
        self.assertEqual(len(merged1), 2, "同 effect_id 不同 managed_by 必须独立并存")
        merged2 = S._upsert_effect(merged1, S._make_effect("caffeine_jitter", amplifier=0, duration_sec=5400.0, now=now, managed_by="pk_concentration"))
        self.assertEqual(len(merged2), 2)
        direct_cards = [e for e in merged2 if e.managed_by == "direct_apply"]
        pk_cards = [e for e in merged2 if e.managed_by == "pk_concentration"]
        self.assertEqual(len(direct_cards), 1)
        self.assertEqual(direct_cards[0].amplifier, 1)
        self.assertEqual(direct_cards[0].expires_at, now + 7200.0)
        self.assertEqual(len(pk_cards), 1)
        self.assertEqual(pk_cards[0].amplifier, 0)

        # PK sync with zero caffeine must remove ONLY pk_concentration card, never direct_apply one
        _, _, stepped = S.step_pk_and_effects({}, {}, merged2, dt_hours=0.5, now=now + 1800.0)
        self.assertTrue(any(e.effect_id == "caffeine_jitter" and e.managed_by == "direct_apply" for e in stepped))
        self.assertFalse(any(e.effect_id == "caffeine_jitter" and e.managed_by == "pk_concentration" for e in stepped))
        # PK presence and direct presence also merge independently via _upsert_effect with new PK higher amp
        higher_pk = S._make_effect("caffeine_jitter", amplifier=1, duration_sec=5400.0, now=now, managed_by="pk_concentration")
        up = S._upsert_effect([direct_jit], higher_pk)
        self.assertEqual(len(up), 2)
        self.assertTrue(any(e.managed_by == "direct_apply" and e.amplifier == 1 and e.expires_at == now + 7200.0 for e in up))

    def test_04_step_and_ingest_never_mutate_caller_lists_or_objects(self) -> None:
        now = _t0()
        p_in = {"caffeine": 240.0, "alcohol": 20.0, "cold_shock": 1.0}
        d_in = {"caffeine": 60.0, "alcohol": 10.0}
        e_in: list = [
            S._make_effect("caffeine_jitter", amplifier=1, duration_sec=5000.0, now=now),
            S._make_effect("hangover", amplifier=0, duration_sec=4000.0, now=now),
            S._make_effect("frost_chill", amplifier=0, duration_sec=3000.0, now=now),
            {
                "effect_id": "well_fed", "name": "满足饱腹", "icon": "🍚", "category": "positive",
                "amplifier": 0, "max_duration_sec": 3600.0, "expires_at": now + 3500.0,
                "source_items": ["米饭"], "ambient": False, "cue_text": "肚子里踏实暖和",
                "modifiers": {"social_regen_bonus": 0.03},
            },
        ]
        p_copy, d_copy = copy.deepcopy(p_in), copy.deepcopy(d_in)
        snap_bytes = _snap_objects(e_in)
        e_copy = copy.deepcopy(e_in)

        p1, d1, e1 = S.step_pk_and_effects(p_in, d_in, e_in, dt_hours=2.0, now=now + 7200.0, peak_tracker={})
        self.assertIsInstance(p1, dict)
        self.assertIsInstance(e1, list)
        p2, d2, e2, notes = S.ingest_with_effects(
            p_in, d_in, e_in, {"theanine": 35.0, "hydration": 0.30, "warm_comfort": 0.8},
            item_name="温热的茶", category="drink", now=now + 60.0,
        )
        self.assertTrue(notes)

        self.assertEqual(p_in, p_copy)
        self.assertEqual(d_in, d_copy)
        self.assertEqual(e_in, e_copy)
        self.assertEqual(_snap_objects(e_in), snap_bytes, "输入 active_effects 前后 JSON 快照必须逐字节一致")

    def test_05_make_effect_managed_by_param_and_source_items_cap(self) -> None:
        now = _t0()
        self.assertEqual(S._make_effect("caffeine_jitter", now=now).managed_by, "pk_concentration")
        self.assertEqual(S._make_effect("tipsy", now=now).managed_by, "pk_concentration")
        self.assertEqual(S._make_effect("hangover", now=now).managed_by, "direct_apply")
        self.assertEqual(S._make_effect("sugar_crash", now=now).managed_by, "direct_apply")
        self.assertEqual(S._make_effect("well_fed", now=now).managed_by, "direct_apply")
        forced_direct = S._make_effect("tipsy", now=now, managed_by="direct_apply", sources=["1", "2", "3", "4", "5"])
        self.assertEqual(forced_direct.managed_by, "direct_apply")
        self.assertEqual(len(forced_direct.source_items), 4)

    # ------------------------------------------------------------------
    # 2. managed_by dual-track + PK bands + antagonist suppression windows
    # ------------------------------------------------------------------

    def test_06_pk_removal_never_wipes_direct_apply_even_same_effect_id(self) -> None:
        now = _t0()
        p, d, effs, _ = S.ingest_with_effects({}, {}, [], {"alcohol": 35.0}, item_name="烈酒", category="drink", now=now)
        effs = S.apply_direct_effects(effs, [{"effect_id": "drunk", "amplifier": 0, "duration_sec": 6 * 3600}], now=now, item_name="彩蛋")
        self.assertEqual(len([e for e in effs if e.effect_id == "drunk"]), 2)

        # Advance 5h: 35ml alcohol cleared to 0 (~3.7h), direct drunk (6h) must survive
        p2, d2, effs2 = S.step_pk_and_effects(p, d, effs, dt_hours=5.0, now=now + 5 * 3600.0, hour_f=17.0)
        self.assertNotIn("alcohol", p2)
        drunks = [e for e in effs2 if e.effect_id == "drunk"]
        self.assertEqual(len(drunks), 1)
        self.assertEqual(drunks[0].managed_by, "direct_apply")
        self.assertAlmostEqual(drunks[0].expires_at, now + 6 * 3600.0, places=3)

        # PK tipsy removed at >=26 alcohol while direct tipsy stays
        p3, d3, effs3, _ = S.ingest_with_effects(p2, d2, effs2, {"alcohol": 30.0}, item_name="再喝一杯", category="drink", now=now + 5 * 3600.0)
        effs3 = S.apply_direct_effects(effs3, [{"effect_id": "tipsy", "amplifier": 1, "duration_sec": 3600}], now=now + 5 * 3600.0)
        self.assertFalse(any(e.effect_id == "tipsy" and e.managed_by == "pk_concentration" for e in effs3))
        self.assertTrue(any(e.effect_id == "tipsy" and e.managed_by == "direct_apply" for e in effs3))

    def test_07_pk_band_lease_renewal_survives_fixed_timer_and_well_fed_no_jump(self) -> None:
        now = _t0()
        p, d, effs, _ = S.ingest_with_effects(
            {}, {}, [], {"caffeine": 420.0, "satiety": 0.6}, item_name="超大杯特浓", category="drink", stomach_load=0.6, now=now
        )
        jit0 = next(e for e in effs if e.effect_id == "caffeine_jitter")
        # Band nominal duration 5400s = 1.5h; step 2.0h (>1.5h) in 0.5h chunks with well_fed around
        cur_p, cur_d, cur_e, t_cur = p, d, effs, now
        for step_i in range(4):
            t_cur += 0.5 * 3600.0
            cur_p, cur_d, cur_e = S.step_pk_and_effects(cur_p, cur_d, cur_e, dt_hours=0.5, now=t_cur, hour_f=12.0 + (t_cur - now) / 3600.0)
        self.assertEqual(jit0.max_duration_sec, 5400.0)
        raw_band = _evaluate_pk_bands(cur_p, cur_d, 14.0)
        self.assertIsNotNone(raw_band["caffeine_jitter"], "测试前提：2h 后总咖啡因负荷仍在 jitter 阈值之上")
        jit_live = [e for e in cur_e if e.effect_id == "caffeine_jitter" and e.managed_by == "pk_concentration"]
        self.assertTrue(jit_live, "浓度仍处于 jitter 档位时，超过固定 5400s 后卡不应消失")
        self.assertGreater(jit_live[0].expires_at, t_cur)

        # evaluate_effects: well_fed-only card list must not suppress concentration effects
        ev_empty = S.evaluate_effects(cur_p, active_effects=[], now=t_cur, hour_f=14.0, gut_depot=cur_d)
        well_fed_only = [e for e in cur_e if e.effect_id == "well_fed"]
        ev_wf = S.evaluate_effects(cur_p, active_effects=well_fed_only, now=t_cur, hour_f=14.0, gut_depot=cur_d)
        ev_cards = S.evaluate_effects(cur_p, active_effects=cur_e, now=t_cur, hour_f=14.0, gut_depot=cur_d)
        self.assertEqual(ev_empty["frag_bump"], ev_wf["frag_bump"])
        self.assertEqual(ev_empty["sleep_drive_offset"], ev_wf["sleep_drive_offset"])
        self.assertGreater(ev_wf["frag_bump"], 0.0, "即使只有 well_fed 卡，浓度超阈值也必须算出 jitter frag_bump")
        # well_fed bonus coexists (not all-or-nothing)
        if well_fed_only and well_fed_only[0].expires_at > t_cur:
            self.assertGreater(ev_wf["social_regen_bonus"], ev_empty["social_regen_bonus"])
        self.assertEqual(ev_cards["frag_bump"], ev_wf["frag_bump"])

    def test_08_single_band_threshold_source_consistency(self) -> None:
        now = _t0()
        self.assertIn("caffeine", PK_SPECS)
        self.assertEqual(set(BAND_SPECS), set(PK_CONCENTRATION_EFFECT_IDS))
        b = _evaluate_pk_bands
        self.assertIsNone(b({}, {})["tipsy"])
        self.assertEqual(b({"alcohol": 6.0}, {})["tipsy"]["amplifier"], 0)
        self.assertEqual(b({"alcohol": 16.0}, {})["tipsy"]["amplifier"], 1)
        self.assertEqual(b({"alcohol": 25.0}, {})["tipsy"]["amplifier"], 1)
        self.assertIsNone(b({"alcohol": 25.0}, {})["drunk"])
        self.assertEqual(b({"alcohol": 26.0}, {})["drunk"]["amplifier"], 0)
        self.assertIsNone(b({"alcohol": 26.0}, {})["tipsy"])
        self.assertEqual(b({"sugar": 35.0}, {})["sugar_rush"]["amplifier"], 1)
        self.assertEqual(b({"sugar": 34.9}, {})["sugar_rush"]["amplifier"], 0)
        self.assertEqual(b({"spice": 2.0}, {})["spicy_kick"]["amplifier"], 1)
        self.assertEqual(b({"spice": 1.9}, {})["spicy_kick"]["amplifier"], 0)
        self.assertEqual(b({"cold_shock": 1.5}, {})["frost_chill"]["amplifier"], 1)
        self.assertEqual(b({"cold_shock": 1.4}, hour_f=12.0)["frost_chill"]["amplifier"], 0)
        self.assertEqual(b({"cold_shock": 0.8}, hour_f=22.0)["frost_chill"]["amplifier"], 1)
        self.assertEqual(b({"cold_shock": 0.8}, hour_f=12.0)["frost_chill"]["amplifier"], 0)
        self.assertIsNone(b({"cold_shock": 0.74}, hour_f=22.0)["frost_chill"])

        # Full parity: evaluate(loads, no cards) == evaluate(loads, synced cards) for grid of loads
        samples = [
            {"alcohol": 12.0}, {"alcohol": 22.0}, {"alcohol": 30.0}, {"alcohol": 48.0},
            {"sugar": 15.0}, {"sugar": 38.0}, {"spice": 1.0}, {"spice": 2.5},
            {"warm_comfort": 1.0}, {"warm_comfort": 1.6}, {"cold_shock": 1.0}, {"cold_shock": 1.7},
            {"caffeine": 45.0}, {"caffeine": 120.0}, {"caffeine": 220.0}, {"caffeine": 300.0},
        ]
        for loads in samples:
            for hr in (12.0, 23.0):
                _, _, cards = S.step_pk_and_effects(loads, {}, [], dt_hours=0.0, now=now, hour_f=hr)
                ev_no_cards = S.evaluate_effects(loads, active_effects=None, hour_f=hr, now=now)
                ev_with_cards = S.evaluate_effects(loads, active_effects=cards, hour_f=hr, now=now)
                self.assertEqual(ev_no_cards, ev_with_cards, f"loads={loads} hour={hr} 卡与裸浓度回退必须一致")

    def test_09_tea_suppression_window_blocks_20min_rebound_across_persist(self) -> None:
        now = _t0()
        pj, dj, ej, _ = S.ingest_with_effects({}, {}, [], {"caffeine": 300.0}, item_name="浓缩咖啡", category="drink", now=now)
        self.assertEqual(next(e for e in ej if e.effect_id == "caffeine_jitter").amplifier, 1)

        pt: dict = {}
        pj2, dj2, ej2, notes = S.ingest_with_effects(
            pj, dj, ej, {"theanine": 35.0}, item_name="浓茶", category="drink", now=now + 60.0, peak_tracker=pt
        )
        cj_after = next(e for e in ej2 if e.effect_id == "caffeine_jitter")
        self.assertEqual(cj_after.amplifier, 0)
        self.assertIn("茶氨酸", "".join(notes))
        self.assertAlmostEqual(pt["_suppress_caffeine_jitter_until"], now + 60.0 + 1800.0, places=4)
        self.assertEqual(pt["_suppress_caffeine_jitter_amp"], 0)

        # Restart-simulated persistence of tracker + effects
        pt_rt = json.loads(json.dumps(pt))
        ej_rt = [StatusEffectInstance.from_dict(d) for d in json.loads(json.dumps([e.to_dict(now=now + 60.0) for e in ej2]))]
        pj3, dj3, ej3 = S.step_pk_and_effects(pj2, dj2, ej_rt, dt_hours=20.0 / 60.0, now=now + 60.0 + 1200.0, peak_tracker=pt_rt, hour_f=12.0)
        # Raw concentration still inside un-suppressed jitter band (proves suppression did the work)
        raw_bands = _evaluate_pk_bands(pj3, dj3, 12.0, now=now + 60.0 + 1200.0, peak_tracker={})
        self.assertIsNotNone(raw_bands["caffeine_jitter"], "20分钟后咖啡因血浆负荷仍在 jitter 阈值之上")
        cj20 = next(e for e in ej3 if e.effect_id == "caffeine_jitter")
        self.assertEqual(cj20.amplifier, 0, "抑制窗内心悸等级绝不因 PK 同步反弹回升")
        self.assertTrue(all(e.managed_by in {"pk_concentration", "direct_apply"} for e in ej3))

        # Also amp==0 jitter halved duration branch + suppression
        _, _, ej_low, _ = S.ingest_with_effects(pj2, dj2, [], {"theanine": 35.0}, item_name="清茶", category="drink", now=now + 70.0)
        # Direct jitter amp 0 card halving
        direct_j = S.apply_direct_effects([], [{"effect_id": "caffeine_jitter", "amplifier": 0, "duration_sec": 3600}], now=now + 70.0)
        pt_low: dict = {}
        _, _, ej_low2, _ = S.ingest_with_effects({}, {}, direct_j, {"theanine": 20.0}, item_name="清茶", category="drink", now=now + 80.0, peak_tracker=pt_low)
        d_j = next(e for e in ej_low2 if e.effect_id == "caffeine_jitter" and e.managed_by == "direct_apply")
        self.assertLess(d_j.expires_at - (now + 80.0), 1900.0)
        self.assertEqual(pt_low["_suppress_caffeine_jitter_amp"], 0)

    def test_10_spicy_cold_suppression_window_blocks_bounce(self) -> None:
        now = _t0()
        p, d, effs, _ = S.ingest_with_effects({}, {}, [], {"spice": 3.0}, item_name="超辣火锅", category="food", now=now)
        sp0 = next(e for e in effs if e.effect_id == "spicy_kick")
        self.assertEqual(sp0.amplifier, 1)

        pt: dict = {}
        p2, d2, effs2, notes = S.ingest_with_effects(
            p, d, effs, {"cold_shock": 1.2, "thermal": "cold"}, item_name="冰可乐", category="drink", now=now + 60.0, peak_tracker=pt
        )
        sp1 = next(e for e in effs2 if e.effect_id == "spicy_kick")
        self.assertEqual(sp1.amplifier, 0)
        self.assertLess(sp1.expires_at - (now + 60.0), (sp0.expires_at - now) * 0.6)
        self.assertTrue(any("辣" in n for n in notes))
        self.assertAlmostEqual(pt["_suppress_spicy_kick_until"], now + 60.0 + 900.0, places=4)

        # 5 minutes later spice load still >=2.0 raw II band, but suppression keeps amp 0
        p3, d3, effs3 = S.step_pk_and_effects(p2, d2, effs2, dt_hours=5.0 / 60.0, now=now + 360.0, peak_tracker=pt)
        raw_band = _evaluate_pk_bands(p3, d3, 12.0)
        self.assertIsNotNone(raw_band["spicy_kick"])
        self.assertEqual(raw_band["spicy_kick"]["amplifier"], 1, "测试前提：5分钟后原辣度浓度本应仍为 II")
        sp2 = next(e for e in effs3 if e.effect_id == "spicy_kick")
        self.assertEqual(sp2.amplifier, 0)

    def test_11_apply_direct_effects_contract_and_direct_only_time_expiry(self) -> None:
        now = _t0()
        in_effs = [S._make_effect("well_fed", now=now, duration_sec=3600.0)]
        in_snap = _snap_objects(in_effs)
        specs = [
            {"effect_id": "caffeine_jitter", "amplifier": 0, "duration_sec": 1800},
            {"effect_id": "mystic_aura_buff", "amplifier": 1, "duration_sec": 900},
        ]
        out = S.apply_direct_effects(in_effs, specs, now=now, item_name="秘制料理")
        self.assertEqual(_snap_objects(in_effs), in_snap)
        self.assertEqual(len(out), 3)
        by_id = {e.effect_id: e for e in out}
        self.assertEqual(by_id["caffeine_jitter"].managed_by, "direct_apply")
        self.assertAlmostEqual(by_id["caffeine_jitter"].expires_at, now + 1800.0, places=4)
        self.assertEqual(by_id["mystic_aura_buff"].managed_by, "direct_apply")
        self.assertTrue(by_id["mystic_aura_buff"].name and by_id["mystic_aura_buff"].icon)
        self.assertEqual(by_id["mystic_aura_buff"].source_items, ["秘制料理"])

        # Direct cards ignore PK concentrations and only die on their own expires_at
        p, d, s1 = S.step_pk_and_effects({}, {}, out, dt_hours=0.2, now=now + 720.0)  # 12 min
        alive_ids = {e.effect_id for e in s1}
        self.assertIn("mystic_aura_buff", alive_ids)  # expires at now+900
        self.assertIn("caffeine_jitter", alive_ids)   # expires at now+1800
        _, _, s2 = S.step_pk_and_effects(p, d, s1, dt_hours=0.2, now=now + 1500.0)  # 25 min (>15m aura)
        alive2 = {e.effect_id for e in s2}
        self.assertNotIn("mystic_aura_buff", alive2)
        self.assertIn("caffeine_jitter", alive2)
        _, _, s3 = S.step_pk_and_effects(p, d, s2, dt_hours=0.2, now=now + 1900.0)  # >30m jitter
        self.assertFalse(any(e.effect_id == "caffeine_jitter" for e in s3))

    # ------------------------------------------------------------------
    # 3. evaluate_effects alcohol_state / hangover_risk & dual-source merge
    # ------------------------------------------------------------------

    def test_12_alcohol_state_drunk_unified_and_hangover_risk_bool(self) -> None:
        now = _t0()
        required_keys = {
            "cues", "sleep_drive_offset", "frag_bump", "desire_offset",
            "extra_hydration_drain", "social_regen_bonus", "thermal_body_offset",
            "alcohol_state", "caffeine_overdose", "hangover_risk",
        }
        ev2 = S.evaluate_effects({"alcohol": 45.0}, now=now)  # >=42 -> drunk II
        self.assertTrue(required_keys.issubset(ev2.keys()))
        self.assertEqual(ev2["alcohol_state"], "drunk")
        self.assertIs(ev2["hangover_risk"], True)
        self.assertLessEqual(len(ev2["cues"]), 3)
        self.assertEqual(len(ev2["cues"]), len(set(ev2["cues"])))

        # Direct card drunk II with empty loads also yields alcohol_state='drunk'
        card_d2 = S.apply_direct_effects([], [{"effect_id": "drunk", "amplifier": 1, "duration_sec": 1800}], now=now)
        ev_card = S.evaluate_effects({}, active_effects=card_d2, now=now)
        self.assertEqual(ev_card["alcohol_state"], "drunk")
        self.assertIs(ev_card["hangover_risk"], True)

        ev1 = S.evaluate_effects({"alcohol": 30.0}, now=now)
        self.assertEqual(ev1["alcohol_state"], "drunk")
        self.assertIs(ev1["hangover_risk"], False)

        evt = S.evaluate_effects({"alcohol": 22.0}, now=now)  # 6..25 unified tipsy (was 6..19 in old fallback)
        self.assertEqual(evt["alcohol_state"], "tipsy")
        self.assertIs(evt["hangover_risk"], False)

        # Expired cards are ignored even when concentrations also present; missing PK bands backfilled
        expired_tipsy = S._make_effect("tipsy", now=now - 7200, duration_sec=3600)
        ev_exp = S.evaluate_effects({"alcohol": 30.0}, active_effects=[expired_tipsy], now=now)
        self.assertEqual(ev_exp["alcohol_state"], "drunk")

    # ------------------------------------------------------------------
    # 4. Offline exact-cross settlement + peak_tracker persistence
    # ------------------------------------------------------------------

    def test_13_offline_10h_no_wake_up_hangover_and_exact_t_cross_window(self) -> None:
        t0 = _t0()
        p0, d0, e0, _ = S.ingest_with_effects({}, {}, [], {"alcohol": 38.0}, item_name="威士忌", category="drink", now=t0)
        pt10: dict = {}
        p10, d10, e10 = S.step_pk_and_effects(p0, d0, e0, dt_hours=10.0, now=t0 + 10 * 3600.0, hour_f=4.0, peak_tracker=pt10)
        self.assertNotIn("alcohol", p10)
        self.assertNotIn("alcohol", d10)
        self.assertFalse(any(e.effect_id == "hangover" for e in e10), "10h 离线中途早已酒醒并结束宿醉，醒来绝不能新长 2h 宿醉")
        t_cross = float(pt10["_last_alc_cross_ts"])
        self.assertGreater(t_cross, t0 + 3 * 3600.0)
        self.assertLess(t_cross, t0 + 6 * 3600.0)
        self.assertLess(t_cross, t0 + 10 * 3600.0)
        self.assertGreaterEqual(pt10["peak_alcohol"], 28.0)
        self.assertFalse(pt10["_had_drunk"])

        # Within-window cross: at dt=5.2h hangover is active with expires_at = t_cross + 7200 (not now + 7200)
        pt5: dict = {}
        _, _, e5 = S.step_pk_and_effects(p0, d0, e0, dt_hours=5.2, now=t0 + 5.2 * 3600.0, hour_f=17.2, peak_tracker=pt5)
        ho = next((e for e in e5 if e.effect_id == "hangover"), None)
        self.assertIsNotNone(ho)
        self.assertEqual(ho.managed_by, "direct_apply")
        self.assertTrue(ho.ambient)
        now5 = t0 + 5.2 * 3600.0
        self.assertAlmostEqual(ho.expires_at, pt5["_last_alc_cross_ts"] + 7200.0, delta=1.0)
        self.assertLess(ho.expires_at - now5, 7200.0 * 0.8, "剩余时长必须显著小于整段 7200s")
        self.assertAlmostEqual(ho.expires_at - now5, pt5["_last_alc_cross_ts"] + 7200.0 - now5, places=3)

        # Sugar crash exact cross likewise
        ps0, ds0, es0, _ = S.ingest_with_effects({}, {}, [], {"sugar": 42.0}, item_name="焦糖蛋糕", category="food", now=t0)
        pt_s1: dict = {}
        _, _, es1 = S.step_pk_and_effects(ps0, ds0, es0, dt_hours=3.5, now=t0 + 3.5 * 3600.0, peak_tracker=pt_s1)
        sc = next((e for e in es1 if e.effect_id == "sugar_crash"), None)
        self.assertIsNotNone(sc)
        self.assertEqual(sc.managed_by, "direct_apply")
        self.assertAlmostEqual(sc.expires_at, pt_s1["_last_sugar_cross_ts"] + 3600.0, delta=1.0)
        pt_s6: dict = {}
        _, _, es6 = S.step_pk_and_effects(ps0, ds0, es0, dt_hours=6.0, now=t0 + 6.0 * 3600.0, peak_tracker=pt_s6)
        self.assertFalse(any(e.effect_id == "sugar_crash" for e in es6))

    def test_14_big_10h_step_vs_600_one_min_steps_consistent(self) -> None:
        t0 = _t0()
        for phys in ({"alcohol": 38.0}, {"caffeine": 260.0, "alcohol": 38.0}):
            p0, d0, e0, _ = S.ingest_with_effects({}, {}, [], phys, item_name="混合饮品", category="drink", now=t0)
            pt_big: dict = {}
            pb, db, eb = S.step_pk_and_effects(p0, d0, e0, dt_hours=10.0, now=t0 + 10 * 3600.0, hour_f=4.0, peak_tracker=pt_big)

            pt_sm: dict = {}
            ps, ds, es = p0, d0, copy.deepcopy(e0)
            for i in range(600):
                now_i = t0 + (i + 1) * 60.0
                hr_i = (18.0 + (i + 1) / 60.0) % 24.0
                ps, ds, es = S.step_pk_and_effects(ps, ds, es, dt_hours=1.0 / 60.0, now=now_i, hour_f=hr_i, peak_tracker=pt_sm)

            # Core PK loads basically identical (within integration sub-slice rounding tolerance)
            for k in set(pb) | set(ps):
                self.assertAlmostEqual(pb.get(k, 0.0), ps.get(k, 0.0), delta=0.5, msg=f"{phys} key {k} big vs small diverged")
            for k in set(db) | set(ds):
                self.assertAlmostEqual(db.get(k, 0.0), ds.get(k, 0.0), delta=0.05)
            # Effect identity & tiers match; neither resurrects hangover
            ids_big = sorted((e.effect_id, e.amplifier, e.managed_by) for e in eb)
            ids_sm = sorted((e.effect_id, e.amplifier, e.managed_by) for e in es)
            self.assertEqual(ids_big, ids_sm)
            self.assertFalse(any(e.effect_id == "hangover" for e in eb))
            self.assertFalse(any(e.effect_id == "hangover" for e in es))
            self.assertAlmostEqual(pt_big["_last_alc_cross_ts"], pt_sm["_last_alc_cross_ts"], delta=540.0)
            ev_b = S.evaluate_effects(pb, active_effects=eb, hour_f=4.0, now=t0 + 10 * 3600.0)
            ev_s = S.evaluate_effects(ps, active_effects=es, hour_f=4.0, now=t0 + 10 * 3600.0)
            self.assertEqual(ev_b, ev_s)

    def test_15_peak_tracker_ingest_immediate_persist_and_replay_settlement(self) -> None:
        t0 = _t0()
        # Drink updates peaks immediately (before any tick) -> safe even if process restarts right after drinking
        pt_drink: dict = {}
        p0, d0, e0, _ = S.ingest_with_effects(
            {}, {}, [], {"alcohol": 38.0, "sugar": 15.0}, item_name="甜酒", category="drink", now=t0, peak_tracker=pt_drink
        )
        self.assertGreaterEqual(pt_drink["peak_alcohol"], 38.0)
        self.assertGreaterEqual(pt_drink["_cycle_peak_alcohol"], 38.0)
        self.assertTrue(pt_drink["_had_drunk"])
        self.assertTrue(pt_drink["peak_sugar"] >= 15.0)
        self.assertTrue(pt_drink["_had_sugar2"] is False)

        # JSON dumps -> loads restart simulation
        pt_restored = json.loads(json.dumps(pt_drink))
        e_restored = [StatusEffectInstance.from_dict(x) for x in json.loads(json.dumps([e.to_dict(now=t0) for e in e0]))]
        _, _, e_big = S.step_pk_and_effects(p0, d0, e_restored, dt_hours=5.2, now=t0 + 5.2 * 3600.0, peak_tracker=pt_restored)
        ho = next((e for e in e_big if e.effect_id == "hangover"), None)
        self.assertIsNotNone(ho, "重启后凭持久化 peak_tracker 周期峰值仍能正确结算宿醉")
        self.assertAlmostEqual(ho.expires_at, pt_restored["_last_alc_cross_ts"] + 7200.0, delta=1.0)
        self.assertLess(ho.expires_at - (t0 + 5.2 * 3600.0), 7200.0)

        # Legacy restore path: only peak_alcohol + current high loads (no _cycle keys)
        legacy_tracker = {"peak_alcohol": 40.0}
        _, _, e_leg = S.step_pk_and_effects(
            {"alcohol": 30.0}, {}, [], dt_hours=5.2, now=t0 + 5.2 * 3600.0, peak_tracker=legacy_tracker
        )
        # 30ml plasma clears linearly (~3.3h) + 2h window -> within 5.2h may have expired or active; verify _last_alc_cross_ts recorded mid-window
        self.assertGreater(legacy_tracker["_last_alc_cross_ts"], t0 + 2 * 3600.0)
        self.assertLess(legacy_tracker["_last_alc_cross_ts"], t0 + 4 * 3600.0)
        for h in [e for e in e_leg if e.effect_id == "hangover"]:
            self.assertAlmostEqual(h.expires_at, legacy_tracker["_last_alc_cross_ts"] + 7200.0, delta=1.0)

    def test_16_return_tuple_shapes_and_multiple_cold_brew_cycles_no_stale_peak_leak(self) -> None:
        now = _t0()
        res3 = S.step_pk_and_effects({}, {}, [], dt_hours=1.0, now=now)
        self.assertEqual(len(res3), 3)
        pt: dict = {}
        res3b = S.step_pk_and_effects({}, {}, [], dt_hours=1.0, now=now, peak_tracker=pt)
        self.assertEqual(len(res3b), 3)
        res4 = S.ingest_with_effects({}, {}, [], {"caffeine": 20.0}, item_name="美式", now=now, peak_tracker=pt)
        self.assertEqual(len(res4), 4)

        # First heavy cycle crosses -> resets cycle peak; a later light beer (<28) does NOT spawn hangover
        p1, d1, e1, _ = S.ingest_with_effects({}, {}, [], {"alcohol": 38.0}, item_name="烈酒", category="drink", now=now, peak_tracker=pt)
        pt_cyc: dict = {}
        p1, d1, e1 = S.step_pk_and_effects(p1, d1, e1, dt_hours=5.2, now=now + 5.2 * 3600.0, hour_f=17.2, peak_tracker=pt_cyc)
        # Now ingest second small drink (12ml alcohol -> tipsy only, never >=26 drunk band nor >=28) after hangover ended
        t_later = now + 10 * 3600.0  # first hangover expired by 6.35h
        p2, d2, e2, _ = S.ingest_with_effects(p1, d1, e1, {"alcohol": 12.0}, item_name="小杯啤酒", category="drink", now=t_later, peak_tracker=pt_cyc)
        # Cycle peak for alcohol was cleared when tot hit 0; light drink tot=12 < 26 -> _had_drunk False
        self.assertFalse(pt_cyc["_had_drunk"])
        _, _, e_after = S.step_pk_and_effects(p2, d2, e2, dt_hours=4.0, now=t_later + 4 * 3600.0, peak_tracker=pt_cyc)
        self.assertFalse(any(e.effect_id == "hangover" for e in e_after), "前一轮历史峰值不得让第二轮小酌产生宿醉")


if __name__ == "__main__":
    unittest.main(verbosity=2)

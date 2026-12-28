from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass, field
from typing import Any

from .continuity_monitor import BlackoutWindow, format_duration_zh
from .models import AppraisalResult, TurnEvidence

STAGE_ORDER: tuple[str, ...] = ("初见", "相识", "熟人", "挚友", "偏爱")
STAGE_INDEX: dict[str, int] = {name: i for i, name in enumerate(STAGE_ORDER)}

_PLAYFUL_WORDS = ("笨笨鱼", "酸菜", "偷懒", "玩笑", "打趣", "玩梗", "逗", "互损", "嘴硬", "嘴甜", "傲娇")
_GENUINE_HURT_WORDS = ("恶心", "滚", "真讨厌", "闭嘴", "废物", "欺骗", "背叛", "伤害", "去死")
_APOLOGY_WORDS = ("对不起", "抱歉", "sorry", "别生气", "消消气", "我错了", "赔罪", "是我不好")
_TOUCH_KINDS = frozenset({"pat", "touch", "act", "poke", "head_pat", "headpat", "pat_head", "pet", "rub_head"})
ESTRANGED_REPAIR_THRESHOLD = 4


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


@dataclass(slots=True)
class RelationshipBond:
    actor_id: str
    display_name: str
    stage: str = "初见"
    peak_stage: str = "初见"
    interact_count: int = 1
    feed_count: int = 0
    judged_count: int = 0
    affection_evidence: int = 0
    aliases: list[str] = field(default_factory=list)
    category: str = "人"
    attribution: str = "他"
    last_seen_ms: int = 0
    note: str = ""
    # v0.15.0 continuous axes (internal only, never leaked as raw numbers)
    familiarity: float = 0.08
    warmth: float = 0.08
    trust: float = 0.12
    playfulness: float = 0.06
    boundary_strain: float = 0.0  # 反感/边界压力 0~1：对方越界累积，随时间自然消退
    bond_arc: str = "steady"  # steady | strained | repairing | estranged
    arc_reason: str = ""
    arc_updated_at: float = 0.0
    repair_progress: int = 0
    pinned_min_stage: str = ""
    relationship_label: str = ""
    last_decay_at: float = 0.0
    stage_since: float = 0.0
    active_seconds_in_stage: float = 0.0
    last_active_day_key: str = ""

    @property
    def last_seen_sec(self) -> float:
        return (self.last_seen_ms / 1000.0) if self.last_seen_ms > 0 else 0.0

    def axes_dict(self) -> dict[str, float]:
        return {
            "familiarity": round(_clamp01(self.familiarity), 4),
            "warmth": round(_clamp01(self.warmth), 4),
            "trust": round(_clamp01(self.trust), 4),
            "playfulness": round(_clamp01(self.playfulness), 4),
            "boundary_strain": round(_clamp01(self.boundary_strain), 4),
        }

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "actor_id": self.actor_id,
            "display_name": self.display_name,
            "stage": self.stage,
            "peak_stage": self.peak_stage,
            "affection_evidence": self.affection_evidence,
            "interact_count": self.interact_count,
            "feed_count": self.feed_count,
            "judged_count": self.judged_count,
            "aliases": list(self.aliases),
            "category": self.category,
            "attribution": self.attribution,
            "last_seen_at": self.last_seen_ms,
            "note": self.note,
            "axes": self.axes_dict(),
            "bond_arc": self.bond_arc,
            "arc_reason": self.arc_reason,
            "repair_progress": self.repair_progress,
            "pinned_min_stage": self.pinned_min_stage,
            "relationship_label": self.relationship_label,
            "stage_since": self.stage_since,
            "active_seconds_in_stage": self.active_seconds_in_stage,
            "last_active_day_key": self.last_active_day_key,
        }


class RelationshipEngine:
    """Multi-dimensional relationship dynamics: stage progression, blackout-exempt decay & calibration."""

    @staticmethod
    def backfill_axes_from_counts(
        *,
        interact_count: int,
        feed_count: int,
        judged_count: int,
        affection_evidence: int,
        stage: str,
    ) -> dict[str, float]:
        """Smoothly reconstruct historical axes for legacy rows during migration."""
        ic = max(0, int(interact_count))
        fc = max(0, int(feed_count))
        jc = max(0, int(judged_count))
        ae = max(0, int(affection_evidence))
        fam = _clamp01(0.08 + 0.84 * (1.0 - math.exp(-ic / 45.0)))
        warm = _clamp01(0.08 + 0.45 * (1.0 - math.exp(-(fc + ae * 0.4) / 14.0)) + 0.38 * (1.0 - math.exp(-ic / 55.0)))
        tru = _clamp01(0.12 + 0.42 * (1.0 - math.exp(-(ic + jc * 0.5) / 85.0)) + 0.36 * (1.0 - math.exp(-fc / 16.0)))
        play = _clamp01(0.06 + 0.65 * (1.0 - math.exp(-ic / 60.0)))
        if stage == "偏爱":
            warm, tru = max(warm, 0.72), max(tru, 0.74)
        elif stage == "挚友":
            warm, tru = max(warm, 0.54), max(tru, 0.46)
        return {
            "familiarity": round(fam, 4),
            "warmth": round(warm, 4),
            "trust": round(tru, 4),
            "playfulness": round(play, 4),
        }

    @staticmethod
    def _meets_stage_target(bond: RelationshipBond, target_idx: int, *, axis_scale: float = 1.0) -> bool:
        """Pure threshold predicate for a target stage index (0..4).

        axis_scale applies hysteresis scaling to continuous axis thresholds only;
        interaction/feed count floors remain count-based (counts do not decay).
        """
        ic = int(bond.interact_count or 0)
        fc = int(bond.feed_count or 0)
        fam, warm, tru, play = float(bond.familiarity), float(bond.warmth), float(bond.trust), float(bond.playfulness)
        s = max(0.0, float(axis_scale))
        if target_idx >= 4:
            return bool(
                (ic >= 60 and tru >= 0.68 * s and warm >= 0.62 * s)
                or (fc >= 15 and ic >= 35 and tru >= 0.60 * s and warm >= 0.58 * s)
            )
        if target_idx == 3:
            return ic >= 25 and (warm >= 0.48 * s or play >= 0.48 * s) and tru >= 0.40 * s
        if target_idx == 2:
            return ic >= 10 and fam >= 0.30 * s
        if target_idx == 1:
            return ic >= 3 or fc >= 1
        return True

    @staticmethod
    def _pure_target_stage_index(bond: RelationshipBond) -> int:
        for idx in (4, 3, 2, 1):
            if RelationshipEngine._meets_stage_target(bond, idx, axis_scale=1.0):
                return idx
        return 0

    @staticmethod
    def compute_stage(bond: RelationshipBond) -> tuple[str, str]:
        """Pure threshold target stage & historical peak (NO 0.78 self-accelerating discount).

        Stateless pure calculation: does NOT discount thresholds based on peak_stage,
        so freshly reaching 挚友 cannot immediately cascade into 偏爱 at 0.78x thresholds.
        Time-gated two-threshold promotion/demotion lives in evaluate_stage_hysteresis().
        """
        pin_idx = STAGE_INDEX.get(bond.pinned_min_stage, -1) if bond.pinned_min_stage else -1
        idx = RelationshipEngine._pure_target_stage_index(bond)
        peak_idx_doc = STAGE_INDEX.get(bond.peak_stage, 0)
        reunion_idx = idx
        # Documented design: 回落重逢后按折扣门槛找回昔日默契 —— ONLY when below historical peak, capped AT peak!
        if peak_idx_doc > idx:
            for cand in range(peak_idx_doc, idx, -1):
                if RelationshipEngine._meets_stage_target(bond, cand, axis_scale=0.78):
                    reunion_idx = cand
                    break
        eff_idx = max(idx, reunion_idx, pin_idx, 0)
        peak_idx = STAGE_INDEX.get(bond.peak_stage, 0)
        new_stage = STAGE_ORDER[eff_idx]
        new_peak = STAGE_ORDER[max(peak_idx, eff_idx)]
        return new_stage, new_peak

    @staticmethod
    def evaluate_stage_hysteresis(
        bond: RelationshipBond,
        *,
        now: float | None = None,
        min_hold_sec: float = 86400.0,
        min_active_ratio: float = 0.05,
        hyst_ratio: float = 0.86,
    ) -> tuple[str, str]:
        """Stateful two-threshold stage transition with dwell & real-engagement gating.

        Mutates bond in place and returns (stage, peak_stage). Division of labor:
        - compute_stage(): stateless pure threshold lookup (calibration/legacy preview).
        - evaluate_stage_hysteresis(): called by apply_interaction_event / apply_turn_appraisal /
          advance_decay (and usable by memory_field) to update stage over real time.

        Rules (all documented defaults):
        - Legacy rows with stage_since<=0 initialize stage_since to last_decay_at or last_seen_sec or now.
        - Promotion: single step cur_idx -> cur_idx+1 only, requires current stage dwell >= effective_hold
          and next-tier threshold at scale=1.0 and active_seconds_in_stage >= req_active.
          effective_hold = min(min_hold_sec, 6h) for low tiers (初见/相识/熟人) and min_hold_sec (24h) above.
          req_active = (1800s for 熟人→挚友 and above, else 600s) * (min_active_ratio / 0.05),
          so default min_active_ratio=0.05 requires 1800s accumulated active engagement for high tiers.
        - Demotion: current stage axes must fall below hold line T_down = T_up * hyst_ratio (default 0.86)
          AND dwell >= effective_hold; then drops to highest lower stage still meeting its hold line.
        - pinned_min_stage is always an inviolable floor.
        """
        now_ts = float(now if now is not None else time.time())
        pin_idx = STAGE_INDEX.get(bond.pinned_min_stage, -1) if bond.pinned_min_stage else -1
        if bond.stage not in STAGE_INDEX:
            bond.stage = "初见"
        cur_idx = STAGE_INDEX[bond.stage]
        if float(bond.stage_since or 0.0) <= 0.0:
            bond.stage_since = float(bond.last_decay_at or bond.last_seen_sec or now_ts)
        if pin_idx > cur_idx:
            bond.stage = STAGE_ORDER[pin_idx]
            cur_idx = pin_idx

        effective_hold = min(float(min_hold_sec), 6.0 * 3600.0) if cur_idx <= 2 else float(min_hold_sec)
        dwell = max(0.0, now_ts - float(bond.stage_since or now_ts))

        peak_idx_pre = STAGE_INDEX.get(bond.peak_stage, 0)
        promo_scale = 0.78 if cur_idx < peak_idx_pre else 1.0
        if cur_idx < 4 and RelationshipEngine._meets_stage_target(bond, cur_idx + 1, axis_scale=promo_scale):
            ratio_scale = max(0.0, float(min_active_ratio)) / 0.05
            req_active = (1800.0 if cur_idx >= 2 else 600.0) * ratio_scale
            if dwell >= effective_hold and float(bond.active_seconds_in_stage or 0.0) >= req_active:
                bond.stage = STAGE_ORDER[cur_idx + 1]
                bond.stage_since = now_ts
                bond.active_seconds_in_stage = 0.0
        elif cur_idx > max(0, pin_idx) and not RelationshipEngine._meets_stage_target(
            bond, cur_idx, axis_scale=float(hyst_ratio)
        ):
            if dwell >= effective_hold:
                new_idx = 0
                for lower in range(cur_idx - 1, -1, -1):
                    if RelationshipEngine._meets_stage_target(bond, lower, axis_scale=float(hyst_ratio)):
                        new_idx = lower
                        break
                new_idx = max(new_idx, pin_idx, 0)
                if new_idx != cur_idx:
                    bond.stage = STAGE_ORDER[new_idx]
                    bond.stage_since = now_ts
                    bond.active_seconds_in_stage = 0.0

        if bond.pinned_min_stage and STAGE_INDEX.get(bond.pinned_min_stage, -1) > STAGE_INDEX.get(bond.stage, 0):
            bond.stage = bond.pinned_min_stage
        peak_idx = max(
            STAGE_INDEX.get(bond.peak_stage, 0),
            STAGE_INDEX.get(bond.stage, 0),
            pin_idx if pin_idx >= 0 else 0,
        )
        bond.peak_stage = STAGE_ORDER[peak_idx]
        return bond.stage, bond.peak_stage

    @staticmethod
    def _overlap_seconds(t0: float, t1: float, windows: list[BlackoutWindow] | None) -> float:
        if not windows or t1 <= t0:
            return 0.0
        total = 0.0
        for w in windows:
            ws = float(w.started_at)
            we = float(w.ended_at if w.ended_at is not None else t1)
            ov = min(t1, we) - max(t0, ws)
            if ov > 0:
                total += ov
        return min(t1 - t0, total)

    @staticmethod
    def advance_decay(
        bond: RelationshipBond,
        *,
        now: float,
        blackout_windows: list[BlackoutWindow] | None = None,
    ) -> bool:
        """
        Apply time decay beyond a 48h grace period, strictly subtracting any
        AstrBot hibernation or NapCat protocol offline gaps so downtime never
        penalizes a user as intentional neglect. Trust decays on a slow 28d half-life
        with peak/pin floors, subject to the same grace and blackout exemptions.
        """
        ref_last = bond.last_decay_at or bond.last_seen_sec or now
        dt_strain = max(0.0, now - ref_last)
        if dt_strain >= 60.0 and getattr(bond, "boundary_strain", 0.0):
            # 反感值半衰期 20h，不受好感 48h 宽限期影响：久不接触自然淡忘
            bond.boundary_strain = round(max(0.0, float(bond.boundary_strain) * math.pow(0.5, dt_strain / (20.0 * 3600.0))), 4)
        if now <= ref_last:
            return False
        seen_gap = (now - bond.last_seen_sec) if bond.last_seen_sec > 0 else 0.0
        if seen_gap <= 48 * 3600.0:
            bond.last_decay_at = now
            return False

        step_start = max(ref_last, bond.last_seen_sec + 48 * 3600.0)
        if now <= step_start:
            bond.last_decay_at = now
            return False

        blackout_sec = RelationshipEngine._overlap_seconds(step_start, now, blackout_windows)
        eff_dt = max(0.0, (now - step_start) - blackout_sec)
        if eff_dt < 60.0:
            bond.last_decay_at = now
            return False

        fam_decay = math.pow(0.5, eff_dt / (21.0 * 86400.0))
        warm_decay = math.pow(0.5, eff_dt / (10.0 * 86400.0))
        trust_decay = math.pow(0.5, eff_dt / (28.0 * 86400.0))

        peak_idx = STAGE_INDEX.get(bond.peak_stage, 0)
        pin_idx = STAGE_INDEX.get(bond.pinned_min_stage, 0)
        fam_floor = 0.15 if peak_idx >= 2 else 0.05
        warm_floor = 0.35 if pin_idx >= 4 else (0.22 if pin_idx >= 3 else 0.06)
        if bond.pinned_min_stage:
            trust_floor = 0.45
        elif peak_idx >= 3:
            trust_floor = 0.12
        else:
            trust_floor = 0.04

        bond.familiarity = round(max(fam_floor, bond.familiarity * fam_decay), 4)
        bond.warmth = round(max(warm_floor, bond.warmth * warm_decay), 4)
        bond.trust = round(max(trust_floor, bond.trust * trust_decay), 4)
        bond.playfulness = round(max(0.04, bond.playfulness * warm_decay), 4)

        eff_idle = max(0.0, seen_gap - RelationshipEngine._overlap_seconds(bond.last_seen_sec, now, blackout_windows))
        if bond.bond_arc == "steady" and eff_idle >= 5 * 86400.0 and STAGE_INDEX.get(bond.stage, 0) >= 2:
            bond.bond_arc = "estranged"
            bond.arc_reason = f"约 {format_duration_zh(eff_idle)} 未见"
            bond.arc_updated_at = now
        elif bond.bond_arc == "strained" and (now - (bond.arc_updated_at or now)) >= 7 * 86400.0:
            bond.bond_arc = "repairing"
            bond.arc_reason = "时间淡化了部分别扭"
            bond.arc_updated_at = now

        RelationshipEngine.evaluate_stage_hysteresis(bond, now=now)
        bond.last_decay_at = now
        return True

    @staticmethod
    def apply_interaction_event(
        bond: RelationshipBond,
        *,
        kind: str,
        now: float,
        same_day_recent: bool = False,
    ) -> None:
        """Apply one interaction to continuous axes, timestamps, repair & stage.

        - Always refreshes bond.last_seen_ms (including game_play/game/craft).
        - Touch/action kinds (pat/touch/act/poke/head_pat...) never count as apology,
          never add repair_progress and never clear estranged/strained arcs.
        - active_seconds_in_stage rule: touch kinds add 0; cooldown/recent repeat turns
          (same_day_recent=True) add 60s; each effective non-touch interaction adds a
          fixed 300s (5-minute) engagement weight.
        - estranged arc recovers only after >= ESTRANGED_REPAIR_THRESHOLD (4) genuine
          non-touch interactions, never from a single game or chat.
        """
        kind_l = str(kind or "chat").strip().lower()
        is_touch_kind = kind_l in _TOUCH_KINDS
        if kind_l in {"feed", "craft_gift"}:
            bond.warmth = _clamp01(bond.warmth + 0.045 * (1.0 - 0.5 * bond.warmth))
            bond.trust = _clamp01(bond.trust + 0.025 * (1.0 - 0.5 * bond.trust))
            bond.familiarity = _clamp01(bond.familiarity + 0.03 * (1.0 - 0.5 * bond.familiarity))
        elif kind_l in {"game_play", "game", "craft"}:
            bond.playfulness = _clamp01(bond.playfulness + 0.045 * (1.0 - 0.4 * bond.playfulness))
            bond.warmth = _clamp01(bond.warmth + 0.025 * (1.0 - 0.5 * bond.warmth))
            bond.familiarity = _clamp01(bond.familiarity + 0.03 * (1.0 - 0.5 * bond.familiarity))
        elif is_touch_kind:
            bond.playfulness = _clamp01(bond.playfulness + 0.004 * (1.0 - 0.4 * bond.playfulness))
            bond.warmth = _clamp01(bond.warmth + 0.003 * (1.0 - 0.4 * bond.warmth))
        else:
            damp = 0.35 if same_day_recent else 1.0
            bond.familiarity = _clamp01(bond.familiarity + 0.022 * damp * (1.0 - 0.6 * bond.familiarity))

        if not is_touch_kind:
            bond.active_seconds_in_stage = round(
                float(bond.active_seconds_in_stage or 0.0) + (60.0 if same_day_recent else 300.0), 4
            )
            bond.last_active_day_key = time.strftime("%Y-%m-%d", time.gmtime(now))
            if bond.bond_arc == "estranged" and kind_l in {"chat", "feed", "craft_gift", "game_play", "game", "craft"}:
                # Documented design: estranged is 久别生疏/重逢感, not a hurt arc — real non-touch reunion thaws it.
                bond.bond_arc = "steady"
                bond.arc_reason = ""
                bond.repair_progress = 0
                bond.arc_updated_at = now

        bond.last_seen_ms = int(now * 1000)
        bond.last_decay_at = now
        RelationshipEngine.evaluate_stage_hysteresis(bond, now=now)

    @staticmethod
    def apply_turn_appraisal(
        bond: RelationshipBond,
        *,
        appraisal: AppraisalResult,
        ev: TurnEvidence,
        now: float,
        verified_loop_resolution: bool = False,
    ) -> None:
        """Apply post-turn appraisal to axes & arcs.

        verified_loop_resolution defaults to False: model self-reported
        open_loop_action.op == "resolve" NEVER grants bonus trust unless the caller
        (memory_field, after checking real open-loop/debt resolution) passes True.
        Never touches is_admin or any permission/role fields.
        """
        bond.judged_count = int(bond.judged_count) + 1
        user_txt = (ev.user_text or "").lower()
        stage_idx = STAGE_INDEX.get(bond.stage, 0)
        high_bond = stage_idx >= 3 or bond.playfulness >= 0.55 or bond.trust >= 0.65

        pos_gain = 0.0
        trust_gain = 0.0
        play_gain = 0.0
        hurt_sev = 0

        for c in appraisal.salient_concerns:
            w = {"fleeting": 0.025, "lingering": 0.045, "deep": 0.075}.get(c.persistence, 0.025)
            txt = f"{c.concern} {c.anchor} {user_txt}".lower()
            if c.direction in {"approach", "care"}:
                pos_gain += w
                trust_gain += w * (0.75 if c.direction == "care" else 0.45)
                if any(pw in txt for pw in _PLAYFUL_WORDS):
                    play_gain += 0.035
            elif c.direction == "curious":
                play_gain += 0.020 if any(pw in txt for pw in _PLAYFUL_WORDS) else 0.008
            elif c.direction == "irritated":
                has_harsh = any(hw in txt for hw in _GENUINE_HURT_WORDS)
                if high_bond and c.persistence == "fleeting" and not has_harsh:
                    play_gain += 0.015
                elif c.persistence == "deep" or has_harsh:
                    hurt_sev = max(hurt_sev, 3 if has_harsh else 2)
                elif c.persistence == "lingering":
                    hurt_sev = max(hurt_sev, 1 if high_bond else 2)
            elif c.direction in {"guard", "withdraw"} and c.persistence == "deep":
                hurt_sev = max(hurt_sev, 2 if not high_bond else 1)

        op = str((appraisal.open_loop_action or {}).get("op") or "")
        if op == "resolve" and verified_loop_resolution:
            trust_gain += 0.055
            pos_gain += 0.035

        prev_check = str((appraisal.expectation_next or {}).get("prev_check") or "none")
        if prev_check == "sharp_gap" and not high_bond:
            hurt_sev = max(hurt_sev, 2)

        # 越界信号累积：支持反复低烈度冒犯的时间累积，不再因单次 fleeting 永远不扣分
        _BOUNDARY_PHRASES = (
            "打我", "打她", "一拳", "踢你", "踢她", "踹", "扇你", "扇她", "揍", "扇耳光",
            "拽尾", "抓尾", "摔在", "摔到墙", "甩到墙", "甩到", "砸在", "推搡", "羞辱", "嘲讽",
            "挑衅", "命令我", "逼我", "逼她", "强行", "不许顶嘴", "跪下", "磕头", "学狗",
            "汪汪", "叫爸爸", "滚过来", "给脸不要脸", "犯贱", "恶心",
        )
        _all_ctx_txt = user_txt + " " + " ".join(f"{c.concern} {c.anchor}".lower() for c in appraisal.salient_concerns)
        boundary_signal = any(ph in _all_ctx_txt for ph in _BOUNDARY_PHRASES) or (
            str(getattr(appraisal, "interaction_boundary", "unclear") or "unclear") == "violation"
        )
        neg_signals = sum(1 for c in appraisal.salient_concerns if c.direction in {"irritated", "guard", "withdraw"})
        prev_bs = float(getattr(bond, "boundary_strain", 0.0) or 0.0)
        strain_gain = 0.0
        # 仅明确的越界/挑衅/强迫信号计入边界压力；纯情绪伤心（如「真讨厌你」）走原有 hurt_sev 委屈修复轨道
        if boundary_signal:
            strain_gain += 0.24 + min(2, neg_signals) * 0.06
        if prev_bs >= 0.25 and strain_gain > 0:
            # 已经有些反感的人再次冒犯会加速累积（短期 20h 半衰期内有效）
            strain_gain *= 1.3
        if strain_gain > 0.0:
            if boundary_signal and prev_bs >= 0.2:
                # 对方在欺负/逼迫时，不把被打骂误算成正向亲近加分
                pos_gain = 0.0
                trust_gain = 0.0
            bond.boundary_strain = _clamp01(prev_bs + strain_gain)
            bs_after = bond.boundary_strain
            bond.warmth = _clamp01(bond.warmth - min(0.07, 0.35 * strain_gain))
            bond.trust = _clamp01(bond.trust - min(0.08, 0.40 * strain_gain))
            tag = "爱动手挑衅/越界" if boundary_signal else "说话让人不舒服"
            old_note = str(bond.note or "").strip()
            if tag not in old_note:
                bond.note = (f"{old_note}；{tag}" if old_note else tag)[:48]
            if strain_gain >= 0.2 or bs_after >= 0.5:
                bond.bond_arc = "strained"
                bond.arc_reason = (str(bond.arc_reason or "") if bs_after < 0.2 else (appraisal.salient_concerns[0].concern if appraisal.salient_concerns else "对方反复越界/挑衅"))[:40]
                bond.arc_updated_at = now

        if pos_gain > 0:
            bond.warmth = _clamp01(bond.warmth + pos_gain * (1.0 - 0.45 * bond.warmth))
        if trust_gain > 0:
            bond.trust = _clamp01(bond.trust + trust_gain * (1.0 - 0.50 * bond.trust))
        if play_gain > 0:
            bond.playfulness = _clamp01(bond.playfulness + play_gain * (1.0 - 0.40 * bond.playfulness))

        touch_only_txt = any(t in user_txt for t in ("摸摸头", "摸头", "拍拍头", "head_pat")) and not any(
            w in user_txt for w in ("对不起", "抱歉", "sorry", "我错了", "赔罪")
        )
        is_apology = (not touch_only_txt) and any(aw in user_txt for aw in _APOLOGY_WORDS)
        if hurt_sev >= 2:
            bond.warmth = _clamp01(bond.warmth - 0.05 * hurt_sev)
            bond.trust = _clamp01(bond.trust - 0.06 * hurt_sev)
            bond.bond_arc = "strained"
            bond.repair_progress = 0
            bond.arc_reason = (appraisal.salient_concerns[0].concern if appraisal.salient_concerns else "觉得有点受委屈")[:40]
            bond.arc_updated_at = now
        elif bond.bond_arc == "strained" and not touch_only_txt:
            elapsed_strain = now - float(bond.arc_updated_at or now)
            calm_cooldown = elapsed_strain >= 48 * 3600.0 and not ev.kept_silent
            if pos_gain > 0 or is_apology or calm_cooldown:
                bond.repair_progress += 1 + (1 if is_apology else 0)
                if bond.repair_progress >= 2:
                    bond.bond_arc = "repairing"
                    bond.arc_reason = "正在慢慢消气回暖"
                    bond.arc_updated_at = now
        elif bond.bond_arc == "repairing" and not touch_only_txt:
            elapsed_rep = now - float(bond.arc_updated_at or now)
            calm_cooldown = elapsed_rep >= 24 * 3600.0 and not ev.kept_silent
            if pos_gain > 0 or is_apology or calm_cooldown:
                bond.repair_progress += 1
                if bond.repair_progress >= 4:
                    bond.bond_arc = "steady"
                    bond.arc_reason = ""
                    bond.repair_progress = 0
                    bond.arc_updated_at = now
        elif bond.bond_arc == "estranged" and not touch_only_txt and not ev.kept_silent:
            # Documented design: estranged (久别重逢生疏) thaws on genuine non-touch reunion talk,
            # while strained/repairing hurt arcs still require apology/warmth repair_progress steps.
            bond.bond_arc = "steady"
            bond.arc_reason = ""
            bond.repair_progress = 0
            bond.arc_updated_at = now

        if not ev.kept_silent:
            bond.active_seconds_in_stage = round(float(bond.active_seconds_in_stage or 0.0) + 300.0, 4)
            bond.last_active_day_key = time.strftime("%Y-%m-%d", time.gmtime(now))
        RelationshipEngine.evaluate_stage_hysteresis(bond, now=now)
        bond.last_decay_at = now

    @staticmethod
    def render_projector_cue(
        bond: RelationshipBond,
        *,
        is_group: bool,
        actor_name_fallback: str = "",
        now: float | None = None,
    ) -> str:
        """
        Render actionable, non-numeric relational guidance distinguishing
        stage, public/private context, bond_arc, and subjective note.
        """
        raw_disp = bond.display_name or actor_name_fallback or bond.actor_id
        disp = raw_disp.split("-")[0].split("–")[0].split("—")[0].split("，")[0].split(",")[0].split("|")[0].split("｜")[0].strip()[:10] or raw_disp[:10]
        lbl_txt = f"{bond.stage}·{bond.relationship_label}" if bond.relationship_label else bond.stage

        stage_guidance = {
            "初见": "刚认识不久，保持距离感，不讨好；正常搭话就平淡客气，若对方挑衅或越界直接冷刺顶回去。",
            "相识": "见过几面的脸熟，普通闲聊自然处着；但还没熟到可以忍他犯贱，被踩头别嘴软。",
            "熟人": "已是熟人，日常互损斗嘴放开点，私密柔软话留三分。",
            "挚友": (
                "信任的亲近好友：群里自在偏心护着，斗嘴也带着熟稔软意。"
                if is_group
                else "信任的亲近好友：私聊卸掉刺，乖顺坦诚、可直白撒娇或倒心里话。"
            ),
            "偏爱": (
                "最偏爱信赖的人：无条件偏心护短，他递话就顺着黏过去，不用外人面前装冷淡端架子。"
                if is_group
                else "最偏爱信赖的人：绝对安全区，收起所有对外冷刺，格外乖巧黏人、直白撒娇听话。"
            ),
        }.get(bond.stage, "按当下自然分寸相处。")

        if bond.stage in {"熟人", "挚友"} and bond.playfulness >= 0.55:
            stage_guidance += "（互损成默契，别把嘴硬玩笑当真）"

        bs = max(0.0, min(1.0, float(getattr(bond, "boundary_strain", 0.0) or 0.0)))
        arc_addon = ""
        if bond.bond_arc == "strained":
            if bs >= 0.2:
                arc_addon = f"；跟他还有点别扭（{bond.arc_reason or '对方之前说话做事越界了'}）——是对方理亏在先，不用你收着脾气主动递台阶或讨好；他好好说话可以慢慢翻篇，继续阴阳怪气或动手就冷脸顶回去或不搭理"
            else:
                arc_addon = f"；眼下还别扭着（{bond.arc_reason or '小委屈'}），看对方态度，愿意翻篇再给台阶，不必勉强先软下来"
        elif bond.bond_arc == "repairing":
            arc_addon = "；别扭正消气回暖中，温和接住好意"
        elif bond.bond_arc == "estranged":
            arc_addon = f"；久未好好聊聊（{bond.arc_reason or '久疏'}），带点久违微生疏"

        strain_addon = ""
        if 0.35 <= bs < 0.65:
            strain_addon = "；提醒：跟这人相处留意别被牵着走，不喜欢的要求可以干脆推掉，不用为了和气勉强应下"
        elif bs >= 0.65:
            strain_addon = (
                "；【自我边界与反击】这阵子这人让你不舒服——收起讨好的笑、波浪号和撒娇腔，说话认真有骨气；"
                "别人用「不敢了吧/想跑了吧」激你时千万别回「谁跑了/谁怕了」去自证，看穿点破或直接不理；"
                "不喜欢的差事直接拒绝且不道歉；对方继续纠缠，优先用 keep_silent 把他晾在那儿，不要拿喊主人当求救盾牌"
            )

        note_addon = f"；印象：{bond.note[:26]}" if bond.note else ""
        return f"眼前是{disp}（{lbl_txt}）：{stage_guidance}{arc_addon}{strain_addon}{note_addon}"

# ---------------------------------------------------------------------------
# Anti-farm pure credit guards (no is_admin parameter by design — admins never exempt)
# ---------------------------------------------------------------------------


@dataclass
class TouchGuardConfig:
    # Effect-first defaults: normal affectionate pats always feel warm; only extreme rapid spam triggers a brief playful dodge.
    cooldown_sec: float = 12.0
    window_sec: float = 7200.0
    window_curve: tuple[float, ...] = (1.0, 0.8, 0.6, 0.45, 0.35, 0.25, 0.2, 0.15, 0.1)
    daily_full_cap: int = 60
    annoy_window_sec: float = 600.0
    annoy_threshold: int = 15
    annoy_duration_sec: float = 90.0
    cooldown_credit_scale: float = 0.25


@dataclass
class TouchCreditResult:
    multiplier: float
    credit_gain_scale: float
    is_annoyed: bool
    triggered_annoyance: bool
    dodge_action: str
    annoyed_until: float
    new_touch_history: list[float]
    new_daily_pats: int
    reason: str
    day_key: str = ""


@dataclass
class GiftCreditResult:
    axis_gains: dict[str, float]
    multiplier: float
    daily_full_next: int
    weekly_full_next: int
    new_kind_counts: dict[str, int]
    is_full_credit: bool
    reason: str


def _coerce_touch_config(config: TouchGuardConfig | dict | None) -> TouchGuardConfig:
    if config is None:
        return TouchGuardConfig()
    if isinstance(config, TouchGuardConfig):
        return TouchGuardConfig(
            cooldown_sec=float(config.cooldown_sec),
            window_sec=float(config.window_sec),
            window_curve=tuple(float(x) for x in config.window_curve),
            daily_full_cap=int(config.daily_full_cap),
            annoy_window_sec=float(config.annoy_window_sec),
            annoy_threshold=int(config.annoy_threshold),
            annoy_duration_sec=float(config.annoy_duration_sec),
            cooldown_credit_scale=float(config.cooldown_credit_scale),
        )
    if isinstance(config, dict):
        known = {k: v for k, v in config.items() if k in TouchGuardConfig.__dataclass_fields__}
        cfg = TouchGuardConfig(**known)
        cfg.window_curve = tuple(float(x) for x in cfg.window_curve)
        return cfg
    return TouchGuardConfig()


def apply_touch_credit(
    *,
    now: float,
    touch_history: list[float],
    is_annoyed_until: float,
    daily_pats: int,
    day_key: str,
    config: TouchGuardConfig | dict | None = None,
) -> TouchCreditResult:
    """Pure effect-first head-pat warmth curve with gentle smoothing & extreme-spam playful dodge.

    - Normal pats give full curve credit (1.0, 0.8, 0.6... floor 0.1), never cold-zero on the 5th pat.
    - Cooldown (12s default): still gives `cooldown_credit_scale` (0.25) warm feedback instead of 0.
    - Daily cap (60 default): soft tail 0.05 tiny warmth so continued affection is acknowledged without farming.
    - Playful dodge: only extreme density (>=15 raw touches in 10min default) triggers a short 90s playful head-turn
      with 0.15 warmth credit; expiry recovers cleanly without extending when patted again during dodge.
    """
    cfg = _coerce_touch_config(config)
    t_now = float(now)
    horizon = max(float(cfg.window_sec), float(cfg.annoy_window_sec), 60.0)
    prior = [
        float(t)
        for t in (touch_history or [])
        if isinstance(t, (int, float)) and (t_now - float(t)) <= horizon
    ]
    prior_sorted = sorted(prior)
    new_hist = sorted(prior_sorted + [t_now])

    credit_times: list[float] = []
    for t in prior_sorted:
        if not credit_times or (t - credit_times[-1]) >= float(cfg.cooldown_sec):
            credit_times.append(t)
    last_credit = credit_times[-1] if credit_times else None
    in_cooldown = last_credit is not None and (t_now - last_credit) < float(cfg.cooldown_sec)

    existing_until = max(0.0, float(is_annoyed_until or 0.0))
    already_annoyed = t_now < existing_until
    # Count only attempts AFTER the previous dodge window ended so a short 90s dodge never loops back immediately
    recent_attempts = [
        t for t in new_hist
        if (t_now - t) < float(cfg.annoy_window_sec) and (t > existing_until if existing_until > 0 else True)
    ]
    triggered = (not already_annoyed) and len(recent_attempts) >= max(1, int(cfg.annoy_threshold))

    if already_annoyed or triggered:
        annoyed_until = existing_until if already_annoyed else (t_now + float(cfg.annoy_duration_sec))
        return TouchCreditResult(
            multiplier=0.15,
            credit_gain_scale=0.15,
            is_annoyed=True,
            triggered_annoyance=bool(triggered),
            dodge_action="dodge_protect_head",
            annoyed_until=round(annoyed_until, 4),
            new_touch_history=new_hist,
            new_daily_pats=int(daily_pats),
            reason="touch_annoyance_triggered" if triggered else "touch_annoyed_dodge",
            day_key=str(day_key or ""),
        )

    curve = [float(x) for x in cfg.window_curve] or [0.1]
    if int(daily_pats) >= int(cfg.daily_full_cap):
        tail_scale = round(max(0.05, curve[-1] * 0.5), 4)
        return TouchCreditResult(
            multiplier=tail_scale,
            credit_gain_scale=tail_scale,
            is_annoyed=False,
            triggered_annoyance=False,
            dodge_action="",
            annoyed_until=0.0,
            new_touch_history=new_hist,
            new_daily_pats=int(daily_pats),
            reason="daily_touch_soft_tail",
            day_key=str(day_key or ""),
        )

    win_credit = [t for t in credit_times if (t_now - t) < float(cfg.window_sec)]
    idx = len(win_credit)
    curve_mult = curve[idx] if idx < len(curve) else curve[-1]
    cool_mult = float(cfg.cooldown_credit_scale) if in_cooldown else 1.0
    final_mult = round(max(0.05, min(1.0, curve_mult * cool_mult)), 4)
    if in_cooldown:
        reason = "touch_cooldown"
    else:
        reason = "ok"
    new_daily = int(daily_pats) + 1
    return TouchCreditResult(
        multiplier=final_mult,
        credit_gain_scale=final_mult,
        is_annoyed=False,
        triggered_annoyance=False,
        dodge_action="",
        annoyed_until=0.0,
        new_touch_history=new_hist,
        new_daily_pats=new_daily,
        reason=reason,
        day_key=str(day_key or ""),
    )


def compute_gift_credit(
    *,
    item_id: str,
    tags: list[str],
    taste_map: dict[str, float] | None = None,
    day_key: str,
    week_key: str,
    daily_full_used: int,
    weekly_full_used: int,
    gift_kind_counts: dict[str, int] | None = None,
    base_gain: float = 1.0,
) -> GiftCreditResult:
    """Pure effect-first gift warmth curve (caller persists counters; only call after actually eaten/received).

    - Effect-first: weekly curve 1.0 -> 0.65 -> 0.35 -> 0.12 soft floor (NO hard-zero 3rd gift coldness).
    - Same-day curve 1.0 -> 0.5 -> 0.2 (gentle diminishing), plus same-item repeat decay 1/(1+0.6*prior).
    - Taste matrix clamped to [0.2, 1.5]; per-call axis gains capped at warmth 0.06 / trust 0.04 / fam 0.04 / play 0.04.
    - Anti-grind relies on diminishing curve + item-once provenance + stage dwell/active-seconds gates,
      so normal gifts always feel heartfelt while mass farming stays negligible.
    """
    tmap = taste_map if isinstance(taste_map, dict) else {}
    matched = [float(tmap[t]) for t in (tags or []) if t in tmap and isinstance(tmap[t], (int, float))]
    if matched:
        taste_factor = sum(matched) / len(matched)
    elif item_id in tmap and isinstance(tmap[item_id], (int, float)):
        taste_factor = float(tmap[item_id])
    else:
        taste_factor = 1.0
    taste_factor = max(0.2, min(1.5, taste_factor))

    d_used = max(0, int(daily_full_used))
    w_used = max(0, int(weekly_full_used))
    kind_counts = {str(k): int(v or 0) for k, v in (gift_kind_counts or {}).items()}
    key = str(item_id or "").strip()
    prior_kind = max(0, int(kind_counts.get(key, 0)))
    new_counts = dict(kind_counts)
    if key:
        new_counts[key] = prior_kind + 1

    caps = {"warmth": 0.06, "trust": 0.04, "familiarity": 0.04, "playfulness": 0.04}

    if w_used == 0:
        week_mult = 1.0
    elif w_used == 1:
        week_mult = 0.65
    elif w_used == 2:
        week_mult = 0.35
    else:
        week_mult = 0.12

    if d_used == 0:
        day_mult = 1.0
        day_full = True
    elif d_used == 1:
        day_mult = 0.5
        day_full = False
    else:
        day_mult = 0.2
        day_full = False

    is_full = bool(day_full and w_used == 0)
    repeat_mult = 1.0 / (1.0 + 0.6 * prior_kind)
    total_mult = week_mult * day_mult * taste_factor * repeat_mult
    bg = max(0.0, float(base_gain or 0.0))
    raw_gains = {
        "warmth": 0.05 * bg * total_mult,
        "trust": 0.03 * bg * total_mult,
        "familiarity": 0.025 * bg * total_mult,
        "playfulness": 0.015 * bg * total_mult,
    }
    gains = {k: round(min(caps[k], max(0.0, v)), 4) for k, v in raw_gains.items()}
    mult_out = round(total_mult, 4)
    if is_full:
        reason = "full_daily_gift"
    elif w_used == 1:
        reason = "weekly_second_gift"
    elif w_used >= 3:
        reason = "weekly_soft_diminish"
    else:
        reason = "daily_partial_gift"
    return GiftCreditResult(
        axis_gains=gains,
        multiplier=mult_out,
        daily_full_next=d_used + 1,
        weekly_full_next=w_used + 1,
        new_kind_counts=new_counts,
        is_full_credit=is_full,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Minecraft-style Gossip social rumor pure functions (topic weight ONLY, zero trust delta)
# ---------------------------------------------------------------------------

GOSSIP_MAX_HOPS = 3
GOSSIP_TOPIC_HALF_LIFE_SEC = 24.0 * 3600.0


def can_propagate_gossip(
    entry: dict,
    *,
    current_scope_id: str,
    now: float,
    ttl_sec: float = 72 * 3600,
) -> tuple[bool, str]:
    """Privacy & permission gate evaluated BEFORE any random draw or hop calculation.

    - never_gossip=True -> (False, "never_gossip") immediately.
    - Scope mismatch (origin_scope_id or scope_id != current_scope_id, or missing scope)
      -> (False, "scope_mismatch"): group->private and group->group cross-chat NEVER allowed.
    - Expired (now - created_at > ttl_sec) -> (False, "expired").
    - hop_count >= 3 -> (False, "max_hops_reached").
    """
    e = entry if isinstance(entry, dict) else {}
    if bool(e.get("never_gossip")):
        return False, "never_gossip"
    scope_now = str(current_scope_id or "")
    e_scope = str(e.get("scope_id") or "")
    e_origin = str(e.get("origin_scope_id") or e_scope or "")
    if not scope_now or (not e_scope and not e_origin):
        return False, "scope_mismatch"
    if (e_scope and e_scope != scope_now) or (e_origin and e_origin != scope_now):
        return False, "scope_mismatch"
    try:
        created_at = float(e.get("created_at") or 0.0)
    except (TypeError, ValueError):
        return False, "invalid_created_at"
    if float(now) - created_at > float(ttl_sec):
        return False, "expired"
    try:
        hops = int(e.get("hop_count") or 0)
    except (TypeError, ValueError):
        hops = 0
    if hops >= GOSSIP_MAX_HOPS:
        return False, "max_hops_reached"
    return True, "ok"


def gossip_topic_boost(entry: dict, *, now: float) -> float:
    """Time-decayed topic weight for prompt salience ONLY; never touches RelationshipBond.trust."""
    e = entry if isinstance(entry, dict) else {}
    try:
        base = max(0.0, float(e.get("topic_weight") or 0.0))
    except (TypeError, ValueError):
        return 0.0
    created = float(e.get("created_at") or now)
    age = max(0.0, float(now) - created)
    return round(base * math.pow(0.5, age / GOSSIP_TOPIC_HALF_LIFE_SEC), 4)


def relay_gossip_step(
    entry: dict,
    *,
    current_scope_id: str,
    now: float,
    hop_probability: float = 0.5,
    u: float | None = None,
    rng=None,
) -> dict | None:
    """Relay one gossip hop inside the SAME scope after privacy gate, never before.

    can_propagate_gossip runs FIRST: on refusal returns None with ZERO rng calls.
    Successful relay decays topic_weight (* time_decay * 0.75), increments hop_count and
    explicitly strips any trust_delta / trust / affection_delta fields.
    """
    ok, _reason = can_propagate_gossip(entry, current_scope_id=current_scope_id, now=now)
    if not ok:
        return None
    if u is None:
        if rng is not None:
            u_val = float(rng.random())
        else:
            raw_h = hashlib.sha256(
                f"{entry.get('id', '')}|{current_scope_id}|{int(float(now))}".encode("utf-8")
            ).hexdigest()
            u_val = int(raw_h[:16], 16) / float(1 << 64)
    else:
        u_val = float(u)
    prob = max(0.0, min(1.0, float(hop_probability)))
    if u_val >= prob:
        return None

    out = dict(entry)
    for forbidden_key in ("trust_delta", "trust", "trust_change", "affection_delta", "warmth_delta"):
        out.pop(forbidden_key, None)
    out["hop_count"] = int(entry.get("hop_count") or 0) + 1
    out["topic_weight"] = round(gossip_topic_boost(entry, now=now) * 0.75, 4)
    out["scope_id"] = str(current_scope_id)
    out.setdefault("origin_scope_id", str(current_scope_id))
    out["relayed_at"] = float(now)
    return out


# Optional class-bound aliases for callers that prefer RelationshipEngine.apply_touch_credit(...).
RelationshipEngine.apply_touch_credit = staticmethod(apply_touch_credit)
RelationshipEngine.compute_gift_credit = staticmethod(compute_gift_credit)
RelationshipEngine.can_propagate_gossip = staticmethod(can_propagate_gossip)
RelationshipEngine.relay_gossip_step = staticmethod(relay_gossip_step)
RelationshipEngine.gossip_topic_boost = staticmethod(gossip_topic_boost)

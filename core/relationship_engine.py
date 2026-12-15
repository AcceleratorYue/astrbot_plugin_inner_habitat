from __future__ import annotations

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
_APOLOGY_WORDS = ("对不起", "抱歉", "sorry", "别生气", "消消气", "哄", "抱抱", "摸摸头", "我错了", "赔罪")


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
    bond_arc: str = "steady"  # steady | strained | repairing | estranged
    arc_reason: str = ""
    arc_updated_at: float = 0.0
    repair_progress: int = 0
    pinned_min_stage: str = ""
    relationship_label: str = ""
    last_decay_at: float = 0.0

    @property
    def last_seen_sec(self) -> float:
        return (self.last_seen_ms / 1000.0) if self.last_seen_ms > 0 else 0.0

    def axes_dict(self) -> dict[str, float]:
        return {
            "familiarity": round(_clamp01(self.familiarity), 4),
            "warmth": round(_clamp01(self.warmth), 4),
            "trust": round(_clamp01(self.trust), 4),
            "playfulness": round(_clamp01(self.playfulness), 4),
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
    def compute_stage(bond: RelationshipBond) -> tuple[str, str]:
        """Compute current stage & peak_stage respecting pinned_min_stage & peak reunion bonus."""
        ic = bond.interact_count
        fc = bond.feed_count
        fam, warm, tru, play = bond.familiarity, bond.warmth, bond.trust, bond.playfulness
        peak_idx = STAGE_INDEX.get(bond.peak_stage, 0)
        # Reunion bonus: recovering a previously reached stage takes 0.78x the axes threshold
        rec_mul = 0.78 if peak_idx >= 3 else 1.0

        idx = 0
        if (
            (ic >= 60 and tru >= 0.68 * rec_mul and warm >= 0.62 * rec_mul)
            or (fc >= 15 and ic >= 35 and tru >= 0.60 * rec_mul and warm >= 0.58 * rec_mul)
        ):
            idx = 4  # 偏爱
        elif ic >= 25 and (warm >= 0.48 * rec_mul or play >= 0.48 * rec_mul) and tru >= 0.40 * rec_mul:
            idx = 3  # 挚友
        elif ic >= 10 and fam >= 0.30:
            idx = 2  # 熟人
        elif ic >= 3 or fc >= 1:
            idx = 1  # 相识

        pin_idx = STAGE_INDEX.get(bond.pinned_min_stage, -1)
        eff_idx = max(idx, pin_idx)
        new_stage = STAGE_ORDER[eff_idx]
        new_peak = STAGE_ORDER[max(peak_idx, eff_idx)]
        return new_stage, new_peak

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
        penalizes a user as intentional neglect.
        """
        ref_last = bond.last_decay_at or bond.last_seen_sec or now
        if now <= ref_last:
            return False
        seen_gap = (now - bond.last_seen_sec) if bond.last_seen_sec > 0 else 0.0
        # 48h grace period since last user interaction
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

        peak_idx = STAGE_INDEX.get(bond.peak_stage, 0)
        pin_idx = STAGE_INDEX.get(bond.pinned_min_stage, 0)
        fam_floor = 0.15 if peak_idx >= 2 else 0.05
        warm_floor = 0.35 if pin_idx >= 4 else (0.22 if pin_idx >= 3 else 0.06)

        bond.familiarity = round(max(fam_floor, bond.familiarity * fam_decay), 4)
        bond.warmth = round(max(warm_floor, bond.warmth * warm_decay), 4)
        bond.playfulness = round(max(0.04, bond.playfulness * warm_decay), 4)

        # Neglect arc after >= 5 effective non-blackout days for familiar+ contacts
        eff_idle = max(0.0, seen_gap - RelationshipEngine._overlap_seconds(bond.last_seen_sec, now, blackout_windows))
        if bond.bond_arc == "steady" and eff_idle >= 5 * 86400.0 and STAGE_INDEX.get(bond.stage, 0) >= 2:
            bond.bond_arc = "estranged"
            bond.arc_reason = f"约 {format_duration_zh(eff_idle)} 未见"
            bond.arc_updated_at = now
        elif bond.bond_arc == "strained" and (now - (bond.arc_updated_at or now)) >= 7 * 86400.0:
            # Time softens strained edges gradually if no fresh offense occurred
            bond.bond_arc = "repairing"
            bond.arc_reason = "时间淡化了部分别扭"
            bond.arc_updated_at = now

        bond.stage, bond.peak_stage = RelationshipEngine.compute_stage(bond)
        bond.last_decay_at = now
        return True

    @staticmethod
    def apply_interaction_event(
        bond: RelationshipBond,
        *,
        kind: str,  # chat | feed | craft_gift | game_play
        now: float,
        same_day_recent: bool = False,
    ) -> None:
        if kind == "feed" or kind == "craft_gift":
            bond.warmth = _clamp01(bond.warmth + 0.045 * (1.0 - 0.5 * bond.warmth))
            bond.trust = _clamp01(bond.trust + 0.025 * (1.0 - 0.5 * bond.trust))
            bond.familiarity = _clamp01(bond.familiarity + 0.03 * (1.0 - 0.5 * bond.familiarity))
        elif kind == "game_play":
            bond.playfulness = _clamp01(bond.playfulness + 0.045 * (1.0 - 0.4 * bond.playfulness))
            bond.warmth = _clamp01(bond.warmth + 0.025 * (1.0 - 0.5 * bond.warmth))
            bond.familiarity = _clamp01(bond.familiarity + 0.03 * (1.0 - 0.5 * bond.familiarity))
        else:
            # Marginal dampening prevents single-minute chat spam from skyrocketing intimacy
            damp = 0.35 if same_day_recent else 1.0
            bond.familiarity = _clamp01(bond.familiarity + 0.022 * damp * (1.0 - 0.6 * bond.familiarity))

        if bond.bond_arc == "estranged" and kind in {"chat", "feed", "craft_gift", "game_play"}:
            bond.bond_arc = "steady"
            bond.arc_reason = ""
            bond.arc_updated_at = now
        bond.stage, bond.peak_stage = RelationshipEngine.compute_stage(bond)

    @staticmethod
    def apply_turn_appraisal(
        bond: RelationshipBond,
        *,
        appraisal: AppraisalResult,
        ev: TurnEvidence,
        now: float,
    ) -> None:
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
                    # High-trust banter buffer: treat playful sparring as harmless
                    play_gain += 0.015
                elif c.persistence == "deep" or has_harsh:
                    hurt_sev = max(hurt_sev, 3 if has_harsh else 2)
                elif c.persistence == "lingering":
                    hurt_sev = max(hurt_sev, 1 if high_bond else 2)
            elif c.direction in {"guard", "withdraw"} and c.persistence == "deep":
                hurt_sev = max(hurt_sev, 2 if not high_bond else 1)

        if str((appraisal.open_loop_action or {}).get("op") or "") == "resolve":
            trust_gain += 0.055
            pos_gain += 0.035

        prev_check = str((appraisal.expectation_next or {}).get("prev_check") or "none")
        if prev_check == "sharp_gap" and not high_bond:
            hurt_sev = max(hurt_sev, 2)

        # Apply positive updates
        if pos_gain > 0:
            bond.warmth = _clamp01(bond.warmth + pos_gain * (1.0 - 0.45 * bond.warmth))
        if trust_gain > 0:
            bond.trust = _clamp01(bond.trust + trust_gain * (1.0 - 0.50 * bond.trust))
        if play_gain > 0:
            bond.playfulness = _clamp01(bond.playfulness + play_gain * (1.0 - 0.40 * bond.playfulness))

        # Rupture & repair state transitions
        is_apology = any(aw in user_txt for aw in _APOLOGY_WORDS)
        if hurt_sev >= 2:
            bond.warmth = _clamp01(bond.warmth - 0.05 * hurt_sev)
            bond.trust = _clamp01(bond.trust - 0.06 * hurt_sev)
            bond.bond_arc = "strained"
            bond.repair_progress = 0
            bond.arc_reason = (appraisal.salient_concerns[0].concern if appraisal.salient_concerns else "觉得有点受委屈")[:40]
            bond.arc_updated_at = now
        elif bond.bond_arc == "strained":
            elapsed_strain = now - float(bond.arc_updated_at or now)
            calm_cooldown = elapsed_strain >= 48 * 3600.0 and not ev.kept_silent
            if pos_gain > 0 or is_apology or calm_cooldown:
                bond.repair_progress += 1 + (1 if is_apology else 0)
                if bond.repair_progress >= 2:
                    bond.bond_arc = "repairing"
                    bond.arc_reason = "正在慢慢消气回暖"
                    bond.arc_updated_at = now
        elif bond.bond_arc == "repairing":
            elapsed_rep = now - float(bond.arc_updated_at or now)
            calm_cooldown = elapsed_rep >= 24 * 3600.0 and not ev.kept_silent
            if pos_gain > 0 or is_apology or calm_cooldown:
                bond.repair_progress += 1
                if bond.repair_progress >= 4:
                    bond.bond_arc = "steady"
                    bond.arc_reason = ""
                    bond.repair_progress = 0
                    bond.arc_updated_at = now
        elif bond.bond_arc == "estranged":
            bond.bond_arc = "steady"
            bond.arc_reason = ""
            bond.arc_updated_at = now

        bond.stage, bond.peak_stage = RelationshipEngine.compute_stage(bond)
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
            "初见": "刚认识不久，语气轻巧礼貌有分寸，不倒私人烦恼。",
            "相识": "见过几面的熟脸，可自然搭话，不过分越界。",
            "熟人": "已是熟人，日常调侃接梗自然，私密柔软话保留三分。",
            "挚友": (
                "信任的亲近好友：群里自在斗嘴，别过分端着。"
                if is_group
                else "信任的亲近好友：私聊不用端着，可坦诚聊近况或打趣。"
            ),
            "偏爱": (
                "格外偏爱信赖的人：容错极高，群里可带点傲娇默契接梗但保留外人前体面。"
                if is_group
                else "最偏爱信赖的人：两人的安全区，可直白流露偏心、想念与撒娇。"
            ),
        }.get(bond.stage, "按当下自然分寸相处。")

        if bond.stage in {"熟人", "挚友"} and bond.playfulness >= 0.55:
            stage_guidance += "（互损成默契，别把嘴硬玩笑当真）"

        arc_addon = ""
        if bond.bond_arc == "strained":
            arc_addon = f"；眼下还别扭着（{bond.arc_reason or '小委屈'}），语气收着等台阶"
        elif bond.bond_arc == "repairing":
            arc_addon = "；别扭正消气回暖中，温和接住好意"
        elif bond.bond_arc == "estranged":
            arc_addon = f"；久未好好聊聊（{bond.arc_reason or '久疏'}），带点久违微生疏"

        note_addon = f"；印象：{bond.note[:26]}" if bond.note else ""
        return f"眼前是{disp}（{lbl_txt}）：{stage_guidance}{arc_addon}{note_addon}"

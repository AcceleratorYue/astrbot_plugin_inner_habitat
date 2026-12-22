from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .models import PhysiologyState


@dataclass(slots=True)
class BiorhythmParams:
    """
    Calibrated parameters grounded in:
    - Borbély Two-Process Model (tau_wake=18.2h, tau_sleep=4.2h)
    - Åkerstedt & Folkard TPMA Wake Inertia (tau_inertia=18min)
    - Dual-harmonic circadian pacemaker + social/cognitive energy depletion (oasyce_psyche)
    """

    tau_wake_sec: float = 18.2 * 3600.0
    tau_sleep_sec: float = 4.2 * 3600.0
    tau_inertia_sec: float = 18.0 * 60.0
    sleep_start_hour: float = 1.0  # 01:00 default aligned with empirical QQ 01:30-07:00 valley
    sleep_end_hour: float = 7.0    # 07:00 default wake
    circadian_amp1: float = 0.62
    circadian_amp2: float = 0.30
    social_drain_per_turn: float = 0.045
    social_recover_per_hour: float = 0.16
    dark_phase_threshold: float = 0.28
    postprandial_stomach_threshold: float = 0.78
    hunger_stomach_threshold: float = 0.18
    thirst_hydration_threshold: float = 0.28


@dataclass(slots=True)
class BiorhythmState:
    sleep_pressure: float = 0.20        # Process S in [0, 1]
    circadian_drive: float = 0.35       # Process C in [-1, +1] (positive = alert/bright)
    sleep_inertia: float = 0.0          # Process W in [0, 1]
    social_energy: float = 0.85         # Mira bright/dark social battery in [0, 1]
    sleep_fragmentation: float = 0.0    # [0, 1] penalty from repeated nocturnal disruptions
    is_sleeping: bool = False
    phase: str = "morning_clear"        # deep_sleep | wind_down | wake_inertia | morning_clear | afternoon_dip | evening_bright | dark_phase_rest
    reply_desire: float = 0.75          # [0.05, 1.0]
    budget_scale: float = 1.0           # [0.40, 1.20]
    attention_threshold_offset: float = 0.0  # [-0.15, +1.50] for attention_gate
    silence_tendency: str = "none"      # none | mild | strong
    woken_turns_during_sleep: int = 0
    sleep_started_at: float = 0.0
    last_wake_at: float = 0.0
    last_chat_at: float = 0.0
    updated_at: float = 0.0

    @classmethod
    def from_json(cls, raw: str | dict[str, Any] | None) -> "BiorhythmState":
        if not raw:
            return cls()
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls(
            sleep_pressure=float(data.get("sleep_pressure", 0.20) or 0.20),
            circadian_drive=float(data.get("circadian_drive", 0.35) or 0.35),
            sleep_inertia=float(data.get("sleep_inertia", 0.0) or 0.0),
            social_energy=float(data.get("social_energy", 0.85) or 0.85),
            sleep_fragmentation=float(data.get("sleep_fragmentation", 0.0) or 0.0),
            is_sleeping=bool(data.get("is_sleeping", False)),
            phase=str(data.get("phase") or "morning_clear"),
            reply_desire=float(data.get("reply_desire", 0.75) or 0.75),
            budget_scale=float(data.get("budget_scale", 1.0) or 1.0),
            attention_threshold_offset=float(data.get("attention_threshold_offset", 0.0) or 0.0),
            silence_tendency=str(data.get("silence_tendency") or "none"),
            woken_turns_during_sleep=int(data.get("woken_turns_during_sleep", 0) or 0),
            sleep_started_at=float(data.get("sleep_started_at", 0.0) or 0.0),
            last_wake_at=float(data.get("last_wake_at", 0.0) or 0.0),
            last_chat_at=float(data.get("last_chat_at", 0.0) or 0.0),
            updated_at=float(data.get("updated_at", 0.0) or 0.0),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sleep_pressure": round(self.sleep_pressure, 4),
            "circadian_drive": round(self.circadian_drive, 4),
            "sleep_inertia": round(self.sleep_inertia, 4),
            "social_energy": round(self.social_energy, 4),
            "sleep_fragmentation": round(self.sleep_fragmentation, 4),
            "is_sleeping": self.is_sleeping,
            "phase": self.phase,
            "reply_desire": round(self.reply_desire, 4),
            "budget_scale": round(self.budget_scale, 4),
            "attention_threshold_offset": round(self.attention_threshold_offset, 4),
            "silence_tendency": self.silence_tendency,
            "woken_turns_during_sleep": self.woken_turns_during_sleep,
            "sleep_started_at": self.sleep_started_at,
            "last_wake_at": self.last_wake_at,
            "last_chat_at": self.last_chat_at,
            "updated_at": self.updated_at,
        }


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def _in_hour_window(hour_f: float, start_h: float, end_h: float) -> bool:
    s = start_h % 24.0
    e = end_h % 24.0
    h = hour_f % 24.0
    if s < e:
        return s <= h < e
    return h >= s or h < e


def _sleep_midpoint(start_h: float, end_h: float) -> float:
    dur = (end_h - start_h) % 24.0
    if dur <= 0.1:
        dur = 6.5
    return (start_h + dur * 0.5) % 24.0


def compute_circadian_wave(hour_f: float, params: BiorhythmParams) -> float:
    """
    Dual-harmonic Process C(t) in [-1, +1]:
    - Circadian trough aligned to sleep midpoint (~04:00)
    - Morning clear rise (~09:30), post-lunch dip (~14:30), evening bright wake-maintenance peak (~20:30)
    """
    mid = _sleep_midpoint(params.sleep_start_hour, params.sleep_end_hour)
    phi1 = 2.0 * math.pi * ((hour_f - mid) / 24.0)
    # Peak 2nd harmonic near morning (~mid+5.2h => 09:12) and evening (~mid+17.2h => 21:12),
    # creating a genuine post-lunch trough near ~mid+11.2h (~15:12)
    phi2 = 4.0 * math.pi * ((hour_f - (mid + 5.0)) / 24.0)
    raw = -params.circadian_amp1 * math.cos(phi1) + params.circadian_amp2 * math.cos(phi2)
    norm = max(0.5, params.circadian_amp1 + params.circadian_amp2)
    return _clamp(raw / norm, -1.0, 1.0)


class BiorhythmEngine:
    """Continuous Borbély Two-Process (S, C) + TPMA Inertia (W) + Social Battery & Somatic Coupling."""

    @staticmethod
    def advance(
        prev: BiorhythmState,
        *,
        now: float,
        phys: PhysiologyState | None = None,
        allostatic_load: float = 0.0,
        curfew_active: bool = False,
        params: BiorhythmParams = BiorhythmParams(),
        chat_turn_occurred: bool = False,
        turn_intensity: float = 1.0,
        is_emergency_or_task: bool = False,
        consumed_food_or_drink: bool = False,
        home: Any = None,
        weather_snap: Any = None,
    ) -> BiorhythmState:
        dt = max(0.0, now - (prev.updated_at or now))
        # Clamp extreme offline gaps smoothly to max 48h step
        dt = min(dt, 48.0 * 3600.0)

        dt_obj = datetime.fromtimestamp(now)
        hour_f = dt_obj.hour + dt_obj.minute / 60.0 + dt_obj.second / 3600.0

        c_val = compute_circadian_wave(hour_f, params)
        in_sleep_sched = _in_hour_window(hour_f, params.sleep_start_hour, params.sleep_end_hour) or curfew_active
        wind_start = (params.sleep_start_hour - 1.0) % 24.0
        in_wind_down = (not in_sleep_sched) and _in_hour_window(hour_f, wind_start, params.sleep_start_hour)

        s = prev.sleep_pressure
        w = prev.sleep_inertia
        e_soc = prev.social_energy
        frag = prev.sleep_fragmentation
        sleeping = prev.is_sleeping
        woken_turns = prev.woken_turns_during_sleep
        sleep_started = prev.sleep_started_at
        last_wake = prev.last_wake_at
        last_chat = prev.last_chat_at

        if prev.updated_at <= 0.0:
            # First-boot initialization at realistic circadian baseline
            sleeping = in_sleep_sched
            s = 0.62 if in_sleep_sched else (0.58 if in_wind_down else 0.24)
            w = 0.0
            e_soc = 0.45 if in_sleep_sched else 0.85
            sleep_started = now if sleeping else 0.0
            last_wake = 0.0 if sleeping else now
        else:
            # 1. Process S + Social Energy + Wake Inertia over dt
            if sleeping:
                # Sleep dissipation slows if repeatedly woken (fragmentation)
                eff_tau_sleep = params.tau_sleep_sec * (1.0 + 0.65 * frag)
                s = s * math.exp(-dt / eff_tau_sleep)
                # Social energy restores quickly during sleep
                e_soc = _clamp(e_soc + (dt / 3600.0) * (params.social_recover_per_hour * 1.45))
                w = 0.0
            else:
                # Wake accumulation: higher under allostatic strain
                strain_accel = 1.0 + 0.25 * min(1.5, max(0.0, allostatic_load))
                s = 1.0 - (1.0 - s) * math.exp(-(dt * strain_accel) / params.tau_wake_sec)
                # Quiet solo recovery begins after >= 10 minutes without active chat
                quiet_elapsed = (now - last_chat) if last_chat > 0 else dt
                if dt > 0 and (not chat_turn_occurred or quiet_elapsed >= 600.0):
                    eff_quiet = max(0.0, min(dt, quiet_elapsed - 300.0) if last_chat > 0 else dt)
                    if eff_quiet > 0:
                        e_soc = _clamp(e_soc + (eff_quiet / 3600.0) * params.social_recover_per_hour)
                # Exponential decay of sleep inertia after waking
                w = w * math.exp(-dt / params.tau_inertia_sec)
                if w < 0.02:
                    w = 0.0
                # Fragmentation slowly clears during wakefulness/rest
                frag = max(0.0, frag - (dt / 3600.0) * 0.12)

        # 2. Apply instant interaction effects
        if consumed_food_or_drink:
            e_soc = _clamp(e_soc + 0.08)

        if chat_turn_occurred:
            last_chat = now
            drain = params.social_drain_per_turn * max(0.4, min(2.2, turn_intensity))
            if allostatic_load >= 0.6:
                drain *= 1.35
            e_soc = _clamp(e_soc - drain)

            if sleeping:
                woken_turns += 1
                frag = _clamp(frag + 0.09)
                # If she is pulled into a technical/emergency task or sustained awake chatter (>=4 turns in sleep),
                # she temporarily snaps out of sleep with noticeable wake inertia!
                if is_emergency_or_task or woken_turns >= 4:
                    sleeping = False
                    last_wake = now
                    w = 0.72
                    woken_turns = 0

        # 3. Phillips-Robinson Hysteresis Sleep/Wake State Transitions
        # Coupled with per-substance PK/PD effects (e.g. caffeine delays sleep, alcohol overdose fragments sleep)
        sub_eff: dict[str, Any] = {}
        if phys is not None and (getattr(phys, "substance_load", None) or getattr(phys, "active_effects", None)):
            from .item_catalog import SubstanceMetabolismEngine

            sub_eff = SubstanceMetabolismEngine.evaluate_effects(
                getattr(phys, "substance_load", None) or {},
                active_effects=getattr(phys, "active_effects", None),
                hour_f=hour_f,
                now=now,
            )
            if sub_eff.get("frag_bump", 0.0) > 0:
                dt_h = max(0.05, dt / 3600.0)
                frag = _clamp(frag + float(sub_eff["frag_bump"]) * min(1.0, dt_h))
            if sub_eff.get("social_regen_bonus", 0.0) > 0 and dt > 0:
                e_soc = _clamp(e_soc + float(sub_eff["social_regen_bonus"]) * min(1.0, dt / 3600.0))

        since_last_chat = (now - last_chat) if last_chat > 0 else 9999.0
        sleep_drive = s - 0.28 * c_val + float(sub_eff.get("sleep_drive_offset", 0.0) or 0.0)
        if not sleeping:
            # Enter sleep when in sleep window AND either idle >= 8 min or high sleep drive (>= 0.68)
            can_drift_off = since_last_chat >= 480.0 or sleep_drive >= 0.68
            if in_sleep_sched and can_drift_off and sleep_drive >= 0.34:
                sleeping = True
                sleep_started = now
                woken_turns = 0
                w = 0.0
            elif (not in_sleep_sched) and sleep_drive >= 0.88 and since_last_chat >= 1800.0:
                # Severe exhaustion nap after extreme stay-up
                sleeping = True
                sleep_started = now
                woken_turns = 0
                w = 0.0
        else:
            # Wake up when outside sleep schedule and rested (or past sleep_end + 45 min),
            # OR when daytime sleep drive drops low enough
            slept_hours = (now - sleep_started) / 3600.0 if sleep_started > 0 else 0.0
            if (not in_sleep_sched) and (sleep_drive <= 0.18 or slept_hours >= 4.5 or (c_val >= 0.05 and s <= 0.42)):
                sleeping = False
                last_wake = now
                w = 0.68 if s > 0.32 else 0.48
                woken_turns = 0

        # 4. Somatic Modifiers from PhysiologyState
        postprandial_dip = 0.0
        hunger_thirst_drag = 0.0
        if phys is not None:
            if phys.stomach_load >= params.postprandial_stomach_threshold and phys.last_feed_at > 0:
                if (now - phys.last_feed_at) <= 2700.0:
                    postprandial_dip = 0.11
            if phys.stomach_load <= params.hunger_stomach_threshold:
                hunger_thirst_drag += 0.05
            if phys.hydration <= params.thirst_hydration_threshold:
                hunger_thirst_drag += 0.05

        # 5. Classify Continuous Phases (ordered physiologically, not arbitrary cutoffs)
        if sleeping:
            phase = "deep_sleep"
        elif w >= 0.14:
            phase = "wake_inertia"
        elif e_soc < params.dark_phase_threshold:
            phase = "dark_phase_rest"
        elif in_wind_down or (sleep_drive >= 0.56 and (hour_f >= 21.5 or hour_f < 6.0)):
            phase = "wind_down"
        elif 13.0 <= hour_f <= 15.8 and (c_val < 0.35 or postprandial_dip > 0):
            phase = "afternoon_dip"
        elif 17.5 <= hour_f <= 23.0 and c_val >= 0.28 and e_soc >= 0.45:
            phase = "evening_bright"
        elif 6.0 <= hour_f < 13.0:
            phase = "morning_clear"
        else:
            phase = "daytime_steady"

        # 6. Compute Unified Behavioral Control Outputs
        base_desire = (
            0.62
            + 0.26 * c_val
            - 0.34 * s
            - 0.26 * w
            + 0.24 * (e_soc - 0.5)
            - postprandial_dip
            - hunger_thirst_drag
            + float(sub_eff.get("desire_offset", 0.0) or 0.0)
        )
        if sleeping:
            # Uninterrupted sleep keeps faint (~0.18) reachability on first turn; repeated disruptions floor at 0.05
            sleep_penalty = 0.22 + 0.13 * min(3, woken_turns)
            base_desire -= sleep_penalty
        reply_desire = _clamp(base_desire, 0.05, 1.0)

        # Budget scale [0.40, 1.20] (non-task length scaling)
        if phase == "deep_sleep":
            budget_scale = 0.42 if woken_turns <= 1 else 0.35
            threshold_offset = 1.40
            silence_tendency = "strong" if (woken_turns >= 1 or reply_desire <= 0.16) else "mild"
        elif phase == "dark_phase_rest":
            budget_scale = 0.65
            threshold_offset = 0.60
            silence_tendency = "mild"
        elif phase == "wake_inertia":
            budget_scale = 0.72
            threshold_offset = 0.35
            silence_tendency = "mild"
        elif phase == "wind_down":
            budget_scale = 0.75
            threshold_offset = 0.45
            silence_tendency = "mild"
        elif phase == "afternoon_dip":
            budget_scale = 0.80
            threshold_offset = 0.28
            silence_tendency = "none" if reply_desire >= 0.45 else "mild"
        elif phase == "evening_bright":
            budget_scale = 1.15 if e_soc >= 0.55 else 0.95
            threshold_offset = -0.12 if e_soc >= 0.55 else 0.05
            silence_tendency = "none"
        else:  # morning_clear / daytime_steady
            budget_scale = 1.02 if phase == "morning_clear" else 0.96
            threshold_offset = 0.0 if phase == "morning_clear" else 0.08
            silence_tendency = "none"

        if postprandial_dip > 0 and phase not in {"deep_sleep"}:
            budget_scale = max(0.60, budget_scale * 0.88)
            threshold_offset = min(1.50, threshold_offset + 0.15)

        # Climate & Wetness subtle modulation (Don't Starve rain dampness / clear sunshine)
        if home is not None:
            wet_val = float(getattr(home, "wetness", 0.0) or 0.0)
            comfort = str(getattr(home, "climate_comfort", "comfortable") or "comfortable")
            if wet_val >= 40.0 or comfort in {"freezing", "muggy"}:
                reply_desire = _clamp(reply_desire - 0.05, 0.05, 1.0)
        if weather_snap is not None and not sleeping:
            w_kind = str(getattr(weather_snap, "weather_kind", "clear") or "clear")
            if w_kind == "clear" and bool(getattr(weather_snap, "is_day", True)):
                reply_desire = _clamp(reply_desire + 0.03, 0.05, 1.0)
            elif w_kind in {"rain", "thunder"}:
                threshold_offset = min(1.50, threshold_offset + 0.06)

        return BiorhythmState(
            sleep_pressure=round(s, 4),
            circadian_drive=round(c_val, 4),
            sleep_inertia=round(w, 4),
            social_energy=round(e_soc, 4),
            sleep_fragmentation=round(frag, 4),
            is_sleeping=sleeping,
            phase=phase,
            reply_desire=round(reply_desire, 4),
            budget_scale=round(budget_scale, 4),
            attention_threshold_offset=round(threshold_offset, 4),
            silence_tendency=silence_tendency,
            woken_turns_during_sleep=woken_turns,
            sleep_started_at=sleep_started,
            last_wake_at=last_wake,
            last_chat_at=last_chat,
            updated_at=now,
        )

    @staticmethod
    def render_non_numeric_cues(
        bio: BiorhythmState,
        phys: PhysiologyState | None = None,
        *,
        now: float | None = None,
    ) -> tuple[str, str]:
        """
        Translate continuous biorhythm & somatic states into pure experiential Chinese text
        (STRICTLY ZERO raw floats leaked into the main LLM prompt!).
        Returns (rhythm_line, speech_pace_line).
        """
        now_ts = float(now if now is not None else time.time())
        phase = bio.phase

        rhythm_map = {
            "deep_sleep": "夜深了正在迷糊犯困睡着，眼皮重得很，只想缩回海天交界处闭眼休息",
            "wind_down": "忙了一天困意慢慢涌上来了，动作和思绪都放慢下来准备歇着",
            "wake_inertia": "刚睡醒没多久，脑子还有点发懵慢半拍，鳍耳懒洋洋贴在脸侧",
            "morning_clear": "休息过后头脑清亮轻快，正处在容易集中精神的时段",
            "daytime_steady": "白天状态平稳舒缓，呼吸与节奏都自然从容",
            "afternoon_dip": "午后微微有点犯倦走神，只想浮在水面发会儿呆",
            "evening_bright": "夜色升起来了，整个人正处于明亮舒展的时段，精神头正好",
            "dark_phase_rest": "刚才连续接了太多话、社交电量快见底了，转入「暗面」只想安静浮着喘口气",
        }
        rhythm_parts = [rhythm_map.get(phase, "状态平稳")]

        if bio.sleep_fragmentation >= 0.25 and phase in {"wake_inertia", "morning_clear"}:
            rhythm_parts.append("昨夜睡得有点碎，还带着几分熬夜后的余倦")
        if phys is not None:
            if phys.stomach_load >= 0.78 and phys.last_feed_at > 0 and (now_ts - phys.last_feed_at) <= 2700:
                rhythm_parts.append("刚吃饱胃里暖洋洋的，连带着有点犯食困发懒")
            elif phys.stomach_load <= 0.18:
                rhythm_parts.append("饿久了心里耐心也跟着变浅")
            if phys.hydration <= 0.28:
                rhythm_parts.append("嗓子发干不太想一直多说")

        pace_map = {
            "deep_sleep": (
                "半梦半醒极度犯困，非正事闲聊可只用极简含糊几字敷衍，或直接调用 keep_silent 翻身继续睡"
                if bio.woken_turns_during_sleep == 0
                else "夜里已被吵醒多次极困，非紧急正事优先调用 keep_silent 安静继续睡，绝不硬撑长聊"
            ),
            "dark_phase_rest": "低耗能暗面模式：话少短句，插不上或懒得接就用 keep_silent 潜水歇着",
            "wake_inertia": "刚醒还迷糊着，短句轻应就好，不急着连珠炮接梗",
            "wind_down": "语速放轻放缓，简短温和收尾，别再新开长话题",
            "afternoon_dip": "稍微犯懒，短反应或表情包为主，不费神长篇大论",
            "evening_bright": "语气灵动鲜活，熟人或有趣话头可自然多接一两句",
            "morning_clear": "清晰利落，正事与闲聊都从容自然",
        }
        pace_line = pace_map.get(phase, "")
        return "；".join(rhythm_parts), pace_line

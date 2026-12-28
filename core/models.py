from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


def make_id(prefix: str) -> str:
    return f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


@dataclass(slots=True)
class SpaceEvent:
    event_id: str
    ts: float
    kind: str  # feed | act | mail | poke | system
    actor_id: str
    actor_name: str
    source_umo: str
    trust_tier: str  # admin | member | self
    item_key: str
    display_name: str
    payload: dict[str, Any] = field(default_factory=dict)
    idempotency_key: str = ""

    def to_timeline_dict(self) -> dict[str, Any]:
        return {
            "schema": "inner_habitat.event/1",
            "event_id": self.event_id,
            "ts": self.ts,
            "kind": self.kind,
            "actor_id": self.actor_id,
            "actor_name": self.actor_name,
            "source_umo": self.source_umo,
            "trust_tier": self.trust_tier,
            "item_key": self.item_key,
            "display_name": self.display_name,
            "payload": self.payload,
        }


@dataclass(slots=True)
class ItemState:
    item_id: str
    event_id: str
    item_key: str
    display_name: str
    sender_id: str
    sender_name: str
    source_scope: str
    received_at: float
    physical_props: dict[str, Any]
    affordances: list[str]
    location: str  # desk | pantry | windowsill | shelf | bed_nook | collection | archived
    status: str  # unseen | seen | placed | consumed | stale
    updated_at: float
    seen_count: int = 0

    @property
    def servings_total(self) -> int:
        try:
            return max(1, int((self.physical_props or {}).get("servings_total", 1) or 1))
        except (TypeError, ValueError):
            return 1

    @property
    def servings_remaining(self) -> int:
        props = self.physical_props or {}
        if "servings_remaining" not in props:
            return 0 if self.status == "consumed" else self.servings_total
        try:
            return max(0, int(props.get("servings_remaining", 0) or 0))
        except (TypeError, ValueError):
            return 1

    @property
    def is_storable(self) -> bool:
        return bool((self.physical_props or {}).get("storable", False))

    @property
    def namespace_id(self) -> str:
        props = self.physical_props or {}
        ns = str(props.get("namespace_id") or "").strip()
        if ns and ":" in ns:
            return ns
        cat = str(props.get("category") or "food").strip().lower()
        if self.location == "ingredient_box" or cat == "ingredient":
            prefix = "ingredient"
        elif cat == "decor":
            prefix = "decor"
        elif cat == "keepsake" or bool(props.get("curio")):
            prefix = "curio"
        elif self.item_key == "letter":
            prefix = "mail"
        else:
            prefix = "food"
        return f"{prefix}:{self.item_key or 'item'}"

    @property
    def tags(self) -> list[str]:
        props = self.physical_props or {}
        raw = props.get("tags")
        out: list[str] = []
        if isinstance(raw, list):
            for t in raw:
                s = str(t).strip().lower()
                if s and s not in out:
                    out.append(s)
        return out

    @property
    def provenance(self) -> str:
        props = self.physical_props or {}
        p = str(props.get("provenance") or "").strip()
        if p:
            return p
        dt_str = time.strftime("%Y-%m-%d", time.localtime(self.received_at or time.time()))
        return f"来自 {self.sender_name or '朋友'} · {dt_str}"

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "event_id": self.event_id,
            "item_key": self.item_key,
            "namespace_id": self.namespace_id,
            "tags": self.tags,
            "display_name": self.display_name,
            "sender_id": self.sender_id,
            "sender_name": self.sender_name,
            "source_scope": self.source_scope,
            "received_at": int(self.received_at),
            "physical_props": self.physical_props,
            "affordances": self.affordances,
            "location": self.location,
            "status": self.status,
            "updated_at": int(self.updated_at),
            "servings_total": self.servings_total,
            "servings_remaining": self.servings_remaining,
            "storable": self.is_storable,
            "provenance": self.provenance,
        }


@dataclass(slots=True)
class HomeState:
    current_corner: str = "windowsill"  # windowsill | tea_corner | desk | shelf | bed_nook
    activity: str = "靠在窗台边听风声发呆"
    lighting: str = "柔和日光"
    weather: str = "微风晴朗"
    clutter_items: list[str] = field(default_factory=list)
    tidiness: str = "整洁清爽"
    atmosphere_updated_at: float = 0.0
    corner_entered_at: float = 0.0
    updated_at: float = 0.0
    # Indoor Microclimate & Don't Starve / Cold Sweat Thermal-Wetness State (v0.22.0)
    indoor_temp_c: float = 22.0
    indoor_humidity: float = 50.0
    hvac_mode: str = "auto"  # off | cool | heat | auto
    hvac_target_c: float = 22.5
    window_state: str = "closed"  # closed | cracked_vent | open
    wetness: float = 0.0  # [0.0, 100.0] Don't Starve rain/dampness gauge
    body_temp_offset: float = 0.0  # [-10.0, +10.0] thermal inertia & hot/cold food boost
    acclimation_bias_c: float = 0.0  # [-3.0, +3.0] Cold Sweat gradual seasonal acclimation
    climate_comfort: str = "comfortable"  # freezing | chilly | comfortable | warm | muggy
    draft_alert: str = ""
    climate_updated_at: float = 0.0

    @classmethod
    def from_json(cls, raw: str | dict[str, Any] | None) -> "HomeState":
        if not raw:
            return cls()
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return cls()
        if not isinstance(data, dict):
            return cls()
        clutter = [str(x).strip() for x in (data.get("clutter_items") or []) if str(x).strip()]
        hvac_m = str(data.get("hvac_mode") or "auto").strip().lower()
        if hvac_m not in {"off", "cool", "heat", "auto"}:
            hvac_m = "auto"
        win_s = str(data.get("window_state") or "closed").strip().lower()
        if win_s not in {"closed", "cracked_vent", "open"}:
            win_s = "closed"
        comfort = str(data.get("climate_comfort") or "comfortable").strip().lower()
        if comfort not in {"freezing", "chilly", "comfortable", "warm", "muggy"}:
            comfort = "comfortable"
        return cls(
            current_corner=str(data.get("current_corner") or "windowsill"),
            activity=str(data.get("activity") or "靠在窗台边听风声发呆"),
            lighting=str(data.get("lighting") or "柔和日光"),
            weather=str(data.get("weather") or "微风晴朗"),
            clutter_items=clutter[:8],
            tidiness=str(data.get("tidiness") or ("整洁清爽" if not clutter else "微微有些杂乱")),
            atmosphere_updated_at=float(data.get("atmosphere_updated_at", 0.0) or 0.0),
            corner_entered_at=float(data.get("corner_entered_at", 0.0) or 0.0),
            updated_at=float(data.get("updated_at", 0.0) or 0.0),
            indoor_temp_c=float(data.get("indoor_temp_c", 22.0) if data.get("indoor_temp_c") is not None else 22.0),
            indoor_humidity=float(data.get("indoor_humidity", 50.0) if data.get("indoor_humidity") is not None else 50.0),
            hvac_mode=hvac_m,
            hvac_target_c=max(16.0, min(30.0, float(data.get("hvac_target_c", 22.5) if data.get("hvac_target_c") is not None else 22.5))),
            window_state=win_s,
            wetness=max(0.0, min(100.0, float(data.get("wetness", 0.0) or 0.0))),
            body_temp_offset=max(-10.0, min(10.0, float(data.get("body_temp_offset", 0.0) or 0.0))),
            acclimation_bias_c=max(-3.0, min(3.0, float(data.get("acclimation_bias_c", 0.0) or 0.0))),
            climate_comfort=comfort,
            draft_alert=str(data.get("draft_alert") or ""),
            climate_updated_at=float(data.get("climate_updated_at", 0.0) or 0.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_corner": self.current_corner,
            "activity": self.activity,
            "lighting": self.lighting,
            "weather": self.weather,
            "clutter_items": list(self.clutter_items),
            "tidiness": self.tidiness,
            "atmosphere_updated_at": self.atmosphere_updated_at,
            "corner_entered_at": self.corner_entered_at,
            "updated_at": self.updated_at,
            "indoor_temp_c": round(float(self.indoor_temp_c), 1),
            "indoor_humidity": round(float(self.indoor_humidity), 0),
            "hvac_mode": self.hvac_mode,
            "hvac_target_c": round(float(self.hvac_target_c), 1),
            "window_state": self.window_state,
            "wetness": round(float(self.wetness), 1),
            "body_temp_offset": round(float(self.body_temp_offset), 2),
            "acclimation_bias_c": round(float(self.acclimation_bias_c), 2),
            "climate_comfort": self.climate_comfort,
            "draft_alert": self.draft_alert,
            "climate_updated_at": float(self.climate_updated_at),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


@dataclass(slots=True)
class SupplyRule:
    rule_id: str
    title: str
    trigger_type: str  # daily_time | interval_hours | low_vital_fallback
    trigger_value: str  # "08:00" | "12" | "hydration<=0.25" or "stomach<=0.18"
    kind: str  # feed | mail | act
    item_key: str
    display_name: str
    servings: int = 1
    storable: bool = False
    location: str = "desk"  # desk | pantry
    max_stock: int = 4
    sender_name: str = "空间小补给"
    note: str = ""
    enabled: bool = True
    last_fired_date: str = ""
    last_fired_at: float = 0.0
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "title": self.title,
            "trigger_type": self.trigger_type,
            "trigger_value": self.trigger_value,
            "kind": self.kind,
            "item_key": self.item_key,
            "display_name": self.display_name,
            "servings": self.servings,
            "storable": self.storable,
            "location": self.location,
            "max_stock": self.max_stock,
            "sender_name": self.sender_name,
            "note": self.note,
            "enabled": self.enabled,
            "last_fired_date": self.last_fired_date,
            "last_fired_at": self.last_fired_at,
            "created_at": self.created_at,
        }


PK_CONCENTRATION_EFFECT_IDS: frozenset[str] = frozenset({
    "caffeinated", "caffeine_jitter", "zen_tea", "tipsy", "drunk",
    "sugar_rush", "cozy_warmth", "spicy_kick", "frost_chill",
})

_ROMAN_TIERS: tuple[str, ...] = ("I", "II", "III", "IV", "V")


@dataclass(slots=True)
class StatusEffectInstance:
    """Minecraft-style status effect bound to real-world pharmacokinetics."""

    effect_id: str
    name: str
    icon: str = "✨"
    category: str = "positive"  # positive | negative | mixed
    amplifier: int = 0  # 0 -> I, 1 -> II, 2 -> III
    max_duration_sec: float = 3600.0
    expires_at: float = 0.0
    source_items: list[str] = field(default_factory=list)
    ambient: bool = False
    cue_text: str = ""
    modifiers: dict[str, float] = field(default_factory=dict)
    # "pk_concentration" = driven by PK concentration bands; "direct_apply" = direct timed buff (never wiped by PK band sync)
    managed_by: str = ""

    def __post_init__(self) -> None:
        if not self.managed_by:
            self.managed_by = "pk_concentration" if self.effect_id in PK_CONCENTRATION_EFFECT_IDS else "direct_apply"

    @property
    def tier_label(self) -> str:
        idx = max(0, min(len(_ROMAN_TIERS) - 1, int(self.amplifier or 0)))
        return _ROMAN_TIERS[idx]

    def remaining_sec(self, now: float) -> float:
        return max(0.0, float(self.expires_at or 0.0) - float(now))

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        rem = self.remaining_sec(now_ts)
        max_d = max(1.0, float(self.max_duration_sec or rem or 1.0))
        pct = max(0, min(100, int(round((rem / max_d) * 100))))
        return {
            "effect_id": self.effect_id,
            "name": self.name,
            "icon": self.icon,
            "category": self.category,
            "amplifier": int(self.amplifier or 0),
            "tier_label": self.tier_label,
            "duration_sec": round(rem, 1),
            "max_duration_sec": round(max_d, 1),
            "progress_pct": pct,
            "expires_at": float(self.expires_at or 0.0),
            "source_items": list(self.source_items or [])[:6],
            "ambient": bool(self.ambient),
            "cue_text": self.cue_text,
            "modifiers": {k: round(float(v), 4) for k, v in (self.modifiers or {}).items()},
            "managed_by": self.managed_by,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StatusEffectInstance":
        if not isinstance(data, dict):
            return cls(effect_id="unknown", name="未知")
        return cls(
            effect_id=str(data.get("effect_id") or "unknown"),
            name=str(data.get("name") or ""),
            icon=str(data.get("icon") or "✨"),
            category=str(data.get("category") or "positive"),
            amplifier=max(0, int(data.get("amplifier", 0) or 0)),
            max_duration_sec=max(60.0, float(data.get("max_duration_sec", 3600.0) or 3600.0)),
            expires_at=float(data.get("expires_at", 0.0) or 0.0),
            source_items=[str(x) for x in (data.get("source_items") or []) if str(x).strip()][:6],
            ambient=bool(data.get("ambient", False)),
            cue_text=str(data.get("cue_text") or ""),
            modifiers={
                str(k): float(v)
                for k, v in (data.get("modifiers") or {}).items()
                if isinstance(v, (int, float))
            },
            managed_by=str(data.get("managed_by") or ""),
        )


@dataclass(slots=True)
class PhysiologyState:
    stomach_load: float = 0.25
    hydration: float = 0.65
    warmth_stimulus: str = ""
    taste_trace: str = ""
    touch_trace: str = ""
    touch_expires_at: float = 0.0
    last_feed_at: float = 0.0
    last_rest_at: float = 0.0
    updated_at: float = 0.0
    substance_load: dict[str, float] = field(default_factory=dict)
    gut_depot: dict[str, float] = field(default_factory=dict)
    active_effects: list[StatusEffectInstance] = field(default_factory=list)
    active_buffs: dict[str, Any] = field(default_factory=dict)

    def to_json_dict(self, *, now: float | None = None) -> dict[str, Any]:
        from .item_catalog import PK_SPECS

        now_ts = float(now if now is not None else time.time())
        active_effs = [
            ef.to_dict(now=now_ts)
            for ef in (self.active_effects or [])
            if ef.expires_at > now_ts
        ]
        pk_meta = {
            k: {
                "model": sp.get("model"),
                "mec": sp.get("mec"),
                "half_life_h": sp.get("half_life_h"),
                "rate_per_h": sp.get("rate_per_h"),
                "cap": sp.get("cap"),
            }
            for k, sp in PK_SPECS.items()
        }
        return {
            "stomach_load": round(self.stomach_load, 3),
            "hydration": round(self.hydration, 3),
            "warmth_stimulus": self.warmth_stimulus,
            "taste_trace": self.taste_trace,
            "touch_trace": self.touch_trace,
            "touch_expires_at": int(self.touch_expires_at),
            "last_feed_at": int(self.last_feed_at),
            "last_rest_at": int(self.last_rest_at),
            "updated_at": int(self.updated_at),
            "substance_load": {k: round(float(v), 3) for k, v in (self.substance_load or {}).items()},
            "gut_depot": {k: round(float(v), 3) for k, v in (self.gut_depot or {}).items()},
            "active_effects": active_effs,
            "active_buffs": dict(self.active_buffs or {}),
            "pk_meta": pk_meta,
        }

    def to_descriptive_cues(self, now: float) -> list[str]:
        """Convert internal physical variables & active StatusEffects into non-numeric sensory descriptions."""
        from datetime import datetime
        from .item_catalog import SubstanceMetabolismEngine

        cues: list[str] = []
        if self.last_feed_at > 0 and (now - self.last_feed_at) < 5400 and self.stomach_load >= 0.55:
            cues.append("刚才吃过东西，肚子还有点饱")
        elif self.stomach_load <= 0.15:
            cues.append("肚子里空空的，有点想垫点吃的")
        if self.hydration <= 0.25:
            cues.append("嗓子微微有点干")
        if self.taste_trace and self.last_feed_at > 0 and (now - self.last_feed_at) < 1800:
            cues.append(self.taste_trace)
        if self.touch_trace and self.touch_expires_at > now:
            cues.append(self.touch_trace)
        dt = datetime.fromtimestamp(now)
        active_effs = [ef for ef in (self.active_effects or []) if ef.expires_at > now]
        if self.substance_load or active_effs:
            eff = SubstanceMetabolismEngine.evaluate_effects(
                self.substance_load,
                active_effects=active_effs,
                hour_f=dt.hour + dt.minute / 60.0,
                now=now,
            )
            for sc in eff.get("cues") or []:
                if sc and sc not in cues:
                    cues.append(sc)
        return cues[:4]


@dataclass(slots=True)
class CommittedSnapshot:
    state_version: int = 0
    last_committed_turn_seq: int = 0
    fast_tensions: dict[str, Any] = field(default_factory=dict)
    slow_mood: dict[str, Any] = field(default_factory=dict)
    open_loops: list[dict[str, Any]] = field(default_factory=list)
    emotional_debt: list[dict[str, Any]] = field(default_factory=list)
    allostatic_drive: str = ""
    allostatic_load: float = 0.0
    allostatic_policy: str = ""  # cognitive_reappraisal | attentional_deployment | situation_retreat | expression_modulation
    mention_policy: str = "soft_echo"  # explicit_share | soft_echo | tone_only
    stance_hint: str = ""
    other_intent_tom: str = ""
    mood_summary_text: str = ""
    last_expectation: str = ""
    negative_streak_turns: int = 0
    negative_streak_since: float = 0.0
    updated_at: float = 0.0
    # Three-layer emotion state: 12h slow baseline EMA, dominant mood hysteresis & non-lethal overload guard
    baseline_mood: dict[str, float] = field(default_factory=dict)
    dominant_direction: str = ""
    dominant_since: float = 0.0
    dominant_strength: float = 0.0
    overload_active: bool = False
    overload_since: float = 0.0

    @classmethod
    def from_json(cls, raw: str | dict[str, Any] | None) -> "CommittedSnapshot":
        if not raw:
            return cls()
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            return cls()
        return cls(
            state_version=int(data.get("state_version", 0) or 0),
            last_committed_turn_seq=int(data.get("last_committed_turn_seq", 0) or 0),
            fast_tensions=dict(data.get("fast_tensions") or {}),
            slow_mood=dict(data.get("slow_mood") or {}),
            open_loops=list(data.get("open_loops") or []),
            emotional_debt=list(data.get("emotional_debt") or []),
            allostatic_drive=str(data.get("allostatic_drive") or ""),
            allostatic_load=float(data.get("allostatic_load", 0.0) or 0.0),
            allostatic_policy=str(data.get("allostatic_policy") or ""),
            mention_policy=str(data.get("mention_policy") or "soft_echo"),
            stance_hint=str(data.get("stance_hint") or ""),
            other_intent_tom=str(data.get("other_intent_tom") or ""),
            mood_summary_text=str(data.get("mood_summary_text") or ""),
            last_expectation=str(data.get("last_expectation") or ""),
            negative_streak_turns=int(data.get("negative_streak_turns", 0) or 0),
            negative_streak_since=float(data.get("negative_streak_since", 0.0) or 0.0),
            updated_at=float(data.get("updated_at", 0.0) or 0.0),
            baseline_mood={str(k): float(v) for k, v in (data.get("baseline_mood") or {}).items() if isinstance(v, (int, float))},
            dominant_direction=str(data.get("dominant_direction") or ""),
            dominant_since=float(data.get("dominant_since", 0.0) or 0.0),
            dominant_strength=float(data.get("dominant_strength", 0.0) or 0.0),
            overload_active=bool(data.get("overload_active", False)),
            overload_since=float(data.get("overload_since", 0.0) or 0.0),
        )

    def to_json(self) -> str:
        return json.dumps(
            {
                "state_version": self.state_version,
                "last_committed_turn_seq": self.last_committed_turn_seq,
                "fast_tensions": self.fast_tensions,
                "slow_mood": self.slow_mood,
                "open_loops": self.open_loops,
                "emotional_debt": self.emotional_debt,
                "allostatic_drive": self.allostatic_drive,
                "allostatic_load": round(self.allostatic_load, 4),
                "allostatic_policy": self.allostatic_policy,
                "mention_policy": self.mention_policy,
                "stance_hint": self.stance_hint,
                "other_intent_tom": self.other_intent_tom,
                "mood_summary_text": self.mood_summary_text,
                "last_expectation": self.last_expectation,
                "negative_streak_turns": self.negative_streak_turns,
                "negative_streak_since": self.negative_streak_since,
                "updated_at": self.updated_at,
                "baseline_mood": dict(self.baseline_mood or {}),
                "dominant_direction": self.dominant_direction,
                "dominant_since": self.dominant_since,
                "dominant_strength": round(self.dominant_strength, 4),
                "overload_active": bool(self.overload_active),
                "overload_since": self.overload_since,
            },
            ensure_ascii=False,
        )


@dataclass(slots=True)
class ExtractorHealth:
    available: bool
    source: str  # plugin_config | host_functional_provider | unavailable
    provider_id: str = ""
    fallback_ids: list[str] = field(default_factory=list)
    warning: str = ""


@dataclass(slots=True)
class TurnEvidence:
    run_id: str
    umo: str
    turn_seq: int
    base_state_version: int
    actor_id: str
    actor_name: str
    is_group: bool
    user_text: str
    cot_window_text: str
    cot_sha1: str
    cot_chars: int
    evidence_mode: str  # cot | overt_appraisal
    assistant_text: str
    tool_calls: list[str] = field(default_factory=list)
    kept_silent: bool = False
    silent_reason: str = ""
    run_end_reason: str = "completed"
    is_autonomous: bool = False
    created_at: float = field(default_factory=time.time)


@dataclass(slots=True)
class SalientConcern:
    target_ref: str  # self | other | situation
    concern: str
    direction: str  # approach | guard | withdraw | curious | care | irritated
    persistence: str  # fleeting | lingering | deep
    anchor: str
    evidence_type: str = "clear_utterance"  # explicit_cot | clear_utterance | behavioral_cue

    def to_dict(self) -> dict[str, str]:
        return {
            "target_ref": self.target_ref,
            "concern": self.concern,
            "direction": self.direction,
            "persistence": self.persistence,
            "anchor": self.anchor,
            "evidence_type": self.evidence_type,
        }


@dataclass(slots=True)
class AppraisalResult:
    salient_concerns: list[SalientConcern] = field(default_factory=list)
    stage1_observation: str = ""
    stage2_mental_state: str = ""
    other_intent_tom: str = ""
    stance_hint: str = ""
    open_loop_action: dict[str, str] = field(default_factory=lambda: {"op": "none", "summary": ""})
    expectation_next: dict[str, str] = field(
        default_factory=lambda: {"expect": "", "prev_check": "none"}
    )
    is_emotionally_neutral: bool = True
    interaction_boundary: str = "unclear"  # friendly | unclear | violation（语义裁判，默认 unclear 保守）
    boundary_reason: str = ""
    valid: bool = True
    reject_reason: str = ""

    def to_digest_dict(self) -> dict[str, Any]:
        return {
            "stage1_observation": self.stage1_observation,
            "stage2_mental_state": self.stage2_mental_state,
            "salient_concerns": [c.to_dict() for c in self.salient_concerns],
            "other_intent_tom": self.other_intent_tom,
            "stance_hint": self.stance_hint,
            "open_loop_action": self.open_loop_action,
            "expectation_next": self.expectation_next,
            "is_emotionally_neutral": self.is_emotionally_neutral,
            "interaction_boundary": self.interaction_boundary,
            "boundary_reason": self.boundary_reason,
        }


@dataclass(slots=True)
class DynamicsParams:
    """Empirically calibrated parameters for affective dynamics & interoceptive allostasis.

    Defaults selected via 81-point grid sweep + 72-turn live replay (scripts/eval_calibration_ablation.py):
    - fast_half_life_sec=3600.0 (1.0h) and slow_half_life_sec=129600.0 (36.0h) belong to one of the 3
      tied top pareto_score=0.8814 combinations from the 81-point grid sweep (strongest slow-mood continuity);
    - exact reproducible benchmark metrics live in docs/eval_results.json (regenerate/verify via
      `python scripts/eval_calibration_ablation.py --check`); see docs/calibration_and_ablation_report.md.
    """

    fast_half_life_sec: float = 1.0 * 3600.0
    slow_half_life_sec: float = 36.0 * 3600.0
    debt_half_life_sec: float = 16.0 * 3600.0
    slow_alpha: float = 0.35
    momentum_beta: float = 0.55
    momentum_gain: float = 0.35
    hysteresis_threshold: float = 0.50
    setpoint_sustainable: float = 0.45
    allostasis_load_threshold: float = 0.72
    weight_strain: float = 1.00
    weight_fatigue: float = 0.45
    weight_debt: float = 0.40
    use_momentum: bool = True
    use_allostasis: bool = True
    baseline_half_life_sec: float = 12.0 * 3600.0   # 12h slow baseline EMA
    min_dominant_dwell_sec: float = 180.0            # 3-minute minimum dwell on surface dominant mood
    dominant_hysteresis_gap: float = 0.14
    soft_cap_fast_level: float = 1.35
    overload_threshold: float = 1.35
    overload_release_threshold: float = 0.85


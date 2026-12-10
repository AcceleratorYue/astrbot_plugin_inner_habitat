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
    location: str  # desk | collection | archived
    status: str  # unseen | seen | consumed | stale
    updated_at: float
    seen_count: int = 0

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "event_id": self.event_id,
            "item_key": self.item_key,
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
        }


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

    def to_json_dict(self) -> dict[str, Any]:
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
        }

    def to_descriptive_cues(self, now: float) -> list[str]:
        """Convert internal physical variables into non-numeric sensory descriptions."""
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
        return cues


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
        }


@dataclass(slots=True)
class DynamicsParams:
    """Empirically calibrated parameters for affective dynamics & interoceptive allostasis.

    Defaults selected via 81-point grid sweep + 72-turn live replay (scripts/eval_calibration_ablation.py):
    - fast_half_life_sec=3600.0 (1.0h): clears transient fast spike to 0.157 by +3.5h
    - slow_half_life_sec=129600.0 (36.0h): preserves 0.413 slow mood continuity across 12h
    - slow_alpha=0.35, momentum_beta=0.55: 4/4 sustained pickup with 0.099 noise peak (<< 0.50 hysteresis)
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


"""Ports & Adapters for optional companion plugins and built-in self-sufficient fallbacks."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .memory_field import MemoryFieldStore

logger = logging.getLogger("astrbot_plugin_inner_habitat.integrations")


@dataclass(slots=True)
class ReplyModulation:
    desire: float = 0.65
    threshold_offset: float = 0.0
    budget_scale: float = 1.0
    silence_hint: str = ""
    silence_reason: str = ""
    source: str = "builtin"


class BuiltinAttentionModulator:
    """Self-sufficient reply modulation with optional sibling-plugin extra bridging."""

    def modulate(
        self,
        *,
        bio: Any,
        is_group: bool = False,
        is_admin: bool = False,
        is_urgent: bool = False,
        bond_stage: str = "",
        close_stages: set[str] | None = None,
    ) -> ReplyModulation:
        if bio is None:
            return ReplyModulation()
        if is_urgent:
            return ReplyModulation(
                desire=max(0.7, float(getattr(bio, "reply_desire", 0.7) or 0.7)),
                threshold_offset=0.0,
                budget_scale=max(1.0, float(getattr(bio, "budget_scale", 1.0) or 1.0)),
                source="builtin_urgent",
            )
        desire = float(getattr(bio, "reply_desire", 0.65) or 0.65)
        th_off = float(getattr(bio, "attention_threshold_offset", 0.0) or 0.0)
        b_scale = float(getattr(bio, "budget_scale", 1.0) or 1.0)
        is_sleeping = bool(getattr(bio, "is_sleeping", False))
        woken = int(getattr(bio, "woken_turns_during_sleep", 0) or 0)
        near = bond_stage in (close_stages or {"挚友", "偏爱"})
        s_hint = ""
        s_reason = ""
        if is_sleeping and not is_admin and not near and (woken >= 1 or desire <= 0.16):
            s_hint = "strong"
            s_reason = "正在熟睡且非紧急对话，建议保持轻声或安静歇息"
        elif is_sleeping and is_group and not near:
            s_hint = "mild"
            s_reason = "夜间休息时段，略微放缓插话"
        return ReplyModulation(
            desire=desire,
            threshold_offset=th_off,
            budget_scale=b_scale,
            silence_hint=s_hint,
            silence_reason=s_reason,
            source="builtin",
        )


class SafeImageGenBridge:
    """Safe, non-destructive probe and optional sync with astrbot_plugin_image_generation."""

    def __init__(self) -> None:
        self._warned_missing = False

    @staticmethod
    def is_available(context: Any) -> bool:
        if context is None or not callable(getattr(context, "get_registered_star", None)):
            return False
        try:
            m = context.get_registered_star("astrbot_plugin_image_generation")
            return bool(m is not None and getattr(m, "activated", False))
        except Exception:
            return False

"""Host and sibling-plugin capability probing matrix for stock AstrBot >= 4.30 compatibility."""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any


def _has_module(mod: str) -> bool:
    try:
        importlib.import_module(mod)
        return True
    except Exception:
        return False


def _has_star(context: Any, name: str) -> bool:
    if context is None:
        return False
    getter = getattr(context, "get_registered_star", None)
    if not callable(getter):
        return False
    try:
        meta = getter(name)
        return bool(meta is not None and getattr(meta, "activated", False))
    except Exception:
        return False


@dataclass(slots=True)
class CapabilityEntry:
    key: str
    ok: bool
    detail: str = ""
    fallback: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "ok": self.ok,
            "detail": self.detail,
            "fallback": self.fallback,
        }


@dataclass(slots=True)
class CapabilityMatrix:
    astrbot_version: str = "unknown"
    caps: dict[str, CapabilityEntry] = field(default_factory=dict)

    def ok(self, key: str) -> bool:
        c = self.caps.get(key)
        return bool(c and c.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "astrbot_version": self.astrbot_version,
            "capabilities": {k: v.to_dict() for k, v in self.caps.items()},
        }

    def summary_line(self) -> str:
        enabled = [k for k, v in self.caps.items() if v.ok]
        return f"AstrBot {self.astrbot_version} | 可用能力 {len(enabled)}/{len(self.caps)}"

    @classmethod
    def probe(cls, context: Any = None) -> "CapabilityMatrix":
        ver = "unknown"
        try:
            import astrbot  # type: ignore

            ver = str(getattr(astrbot, "__version__", "") or getattr(astrbot, "VERSION", "4.30+"))
        except Exception:
            pass

        has_temp = False
        try:
            from astrbot.core.agent.message import TextPart  # type: ignore

            has_temp = callable(getattr(TextPart, "mark_as_temp", None))
        except Exception:
            has_temp = False

        has_wake = False
        try:
            from astrbot.core.agent_wakeup import wake_main_agent  # type: ignore

            has_wake = callable(wake_main_agent)
        except Exception:
            has_wake = False

        has_db = callable(getattr(context, "get_db", None)) if context is not None else False
        has_persona_mgr = getattr(context, "persona_manager", None) is not None if context is not None else False
        has_web_api = callable(getattr(context, "register_web_api", None)) if context is not None else False
        has_tool_loop = callable(getattr(context, "tool_loop_agent", None)) if context is not None else False

        has_pillow = False
        try:
            from PIL import Image  # type: ignore  # noqa: F401

            has_pillow = True
        except Exception:
            has_pillow = False

        caps = {
            "temp_text_part": CapabilityEntry("temp_text_part", has_temp, "TextPart.mark_as_temp()", "跳过临时注入"),
            "wake_main_agent": CapabilityEntry("wake_main_agent", has_wake, "astrbot.core.agent_wakeup.wake_main_agent", "降级或手动唤醒"),
            "db_get_db": CapabilityEntry("db_get_db", has_db, "Context.get_db()", "回退 conversation_manager.db"),
            "persona_manager": CapabilityEntry("persona_manager", has_persona_mgr, "Context.persona_manager", "使用插件配置 persona_name"),
            "register_web_api": CapabilityEntry("register_web_api", has_web_api, "Context.register_web_api", "仅命令行交互"),
            "tool_loop_agent": CapabilityEntry("tool_loop_agent", has_tool_loop, "Context.tool_loop_agent", "GM 降级为单轮 llm_generate"),
            "pillow": CapabilityEntry("pillow", has_pillow, "PIL.Image", "棋牌与指南图仅文本输出"),
            "quiet_hours": CapabilityEntry("quiet_hours", _has_star(context, "astrbot_plugin_quiet_hours"), "astrbot_plugin_quiet_hours", "使用内置夜间静默门控"),
            "livingmemory": CapabilityEntry("livingmemory", _has_star(context, "astrbot_plugin_livingmemory"), "astrbot_plugin_livingmemory", "使用内置做梦整理"),
            "image_generation": CapabilityEntry("image_generation", _has_star(context, "astrbot_plugin_image_generation"), "astrbot_plugin_image_generation", "纯文字空间互动与预设展示"),
            "attention_gate": CapabilityEntry("attention_gate", _has_star(context, "astrbot_plugin_attention_gate"), "astrbot_plugin_attention_gate", "本地生物钟调幅"),
            "reply_budget": CapabilityEntry("reply_budget", _has_star(context, "astrbot_plugin_reply_budget"), "astrbot_plugin_reply_budget", "本地字数提示"),
            "suanle_bushuo": CapabilityEntry("suanle_bushuo", _has_star(context, "astrbot_plugin_suanle_bushuo"), "astrbot_plugin_suanle_bushuo", "本地睡意门控"),
        }
        return cls(astrbot_version=ver, caps=caps)

"""PersonaProfile & WorldTerms — single source of truth for persona identity and prompts."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config_utils import cfg_get, cfg_list
from .lexicon import DEFAULT_CORNER_LABELS, DEFAULT_DIRECTION_LABELS, DEFAULT_STAGE_LABELS


@dataclass(frozen=True, slots=True)
class PathNames:
    life_dir: str = "生活"
    inner_dir: str = "内景"
    mailbox_dir: str = "信箱"
    diary_dir: str = "日记"
    dream_dir: str = "做梦"
    timeline_dir: str = "时间线"
    glance_file: str = "GLANCE.md"
    desk_file: str = "桌面.md"
    scars_file: str = "刻痕.jsonl"
    judge_digest_file: str = "判断摘要.jsonl"


@dataclass(frozen=True, slots=True)
class WorldTerms:
    world_name: str = "海畔小屋"
    corners: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(DEFAULT_CORNER_LABELS))
    stage_labels: tuple[str, ...] = DEFAULT_STAGE_LABELS
    direction_labels: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DIRECTION_LABELS))
    gm_terminal_name: str = "GM 空间观测终端"


@dataclass(frozen=True, slots=True)
class PersonaProfile:
    profile_id: str = "default"
    name: str = "星伴"
    aliases: tuple[str, ...] = ("星伴", "助手")
    role_brief: str = "拥有独立生活空间、日常作息与情绪记忆的伙伴"
    appearance_anchor: str = ""
    operator_title: str = "管理员"
    theme_id: str = "neutral"
    source: str = "builtin"  # host_persona | plugin_config | profile_file | builtin
    paths: PathNames = field(default_factory=PathNames)
    terms: WorldTerms = field(default_factory=WorldTerms)

    @property
    def all_call_names(self) -> list[str]:
        out: list[str] = []
        for x in (self.name, *self.aliases):
            s = str(x or "").strip()
            if s and s not in out:
                out.append(s)
        return out

    @property
    def imagegen_persona_name(self) -> str:
        return f"{self.name}_换装底模"

    @property
    def blocked_operator_names(self) -> set[str]:
        base = {"system", "webui", "控制台", "管理员", "operator", "self", self.name.lower()}
        op = self.operator_title.strip().lower()
        if op:
            base.add(op)
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "aliases": list(self.aliases),
            "role_brief": self.role_brief,
            "appearance_anchor": self.appearance_anchor,
            "operator_title": self.operator_title,
            "world_name": self.terms.world_name,
            "theme_id": self.theme_id,
            "source": self.source,
            "gm_terminal_name": self.terms.gm_terminal_name,
        }


def _safe_host_persona_name(context: Any, *, bind_id: str = "", umo: str | None = None) -> tuple[str, str]:
    mgr = getattr(context, "persona_manager", None)
    if mgr is None:
        return "", ""
    obj: Any = None
    try:
        if bind_id and callable(getattr(mgr, "get_persona_v3_by_id", None)):
            obj = mgr.get_persona_v3_by_id(bind_id)
        elif callable(getattr(mgr, "get_default_persona_v3", None)):
            import asyncio, inspect

            res = mgr.get_default_persona_v3(umo)
            if inspect.isawaitable(res):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                if loop is None:
                    obj = asyncio.run(res)
                else:
                    return "", ""
            else:
                obj = res
    except Exception:
        return "", ""
    if not isinstance(obj, dict):
        return "", ""
    pname = str(obj.get("name") or "").strip()
    pprompt = str(obj.get("prompt") or "").strip()
    if pname.lower() in {"", "default", "astrbot", "none"}:
        return "", ""
    return pname, pprompt[:180]


async def resolve_persona_profile_async(
    *,
    context: Any = None,
    config: Any = None,
    data_dir: Path | None = None,
    umo: str | None = None,
) -> PersonaProfile:
    """Resolve PersonaProfile with 4-tier fallback:
    1. host_persona (when bind_host_persona enabled)
    2. plugin_config explicit persona_name / bot_names / world_name
    3. plugin_data/profiles/<id>.json
    4. builtin neutral profile
    """
    cfg_name = str(cfg_get(config, "persona_name", "") or "").strip()
    cfg_aliases = cfg_list(config, "persona_aliases", []) or cfg_list(config, "bot_names", [])
    cfg_world = str(cfg_get(config, "world_name", "") or "").strip()
    cfg_anchor = str(cfg_get(config, "appearance_anchor", "") or "").strip()
    cfg_op = str(cfg_get(config, "operator_title", "") or "").strip()
    cfg_theme = str(cfg_get(config, "theme_id", "neutral") or "neutral").strip() or "neutral"
    bind_host = bool(cfg_get(config, "bind_host_persona", True))
    bind_id = str(cfg_get(config, "bind_persona_id", "") or "").strip()

    file_data: dict[str, Any] = {}
    if data_dir is not None:
        p = Path(data_dir) / "profiles" / "default.json"
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    file_data = raw
            except Exception:
                pass

    host_name = ""
    host_brief = ""
    if bind_host and context is not None:
        mgr = getattr(context, "persona_manager", None)
        if mgr is not None:
            try:
                obj = None
                if bind_id and callable(getattr(mgr, "get_persona_v3_by_id", None)):
                    obj = mgr.get_persona_v3_by_id(bind_id)
                elif callable(getattr(mgr, "get_default_persona_v3", None)):
                    obj = await mgr.get_default_persona_v3(umo)
                if isinstance(obj, dict):
                    cand = str(obj.get("name") or "").strip()
                    if cand.lower() not in {"", "default", "astrbot", "none"}:
                        host_name = cand
                        host_brief = str(obj.get("prompt") or "").replace("\n", " ").strip()[:140]
            except Exception:
                pass

    if cfg_name:
        final_name = cfg_name
        source = "plugin_config"
    elif host_name:
        final_name = host_name
        source = "host_persona"
    elif str(file_data.get("name") or "").strip():
        final_name = str(file_data["name"]).strip()
        source = "profile_file"
    else:
        final_name = "星伴"
        source = "builtin"

    aliases = [str(x).strip() for x in cfg_aliases if str(x).strip()]
    if not aliases and isinstance(file_data.get("aliases"), list):
        aliases = [str(x).strip() for x in file_data["aliases"] if str(x).strip()]
    if final_name not in aliases:
        aliases.insert(0, final_name)

    world_name = cfg_world or str(file_data.get("world_name") or "").strip() or f"{final_name}的生活小屋"
    anchor = cfg_anchor or str(file_data.get("appearance_anchor") or "").strip()
    op_title = cfg_op or str(file_data.get("operator_title") or "").strip() or "管理员"
    brief = host_brief or str(file_data.get("role_brief") or "").strip() or "拥有独立生活空间、日常作息与情绪记忆的伙伴"

    return PersonaProfile(
        profile_id="default",
        name=final_name,
        aliases=tuple(aliases),
        role_brief=brief,
        appearance_anchor=anchor,
        operator_title=op_title,
        theme_id=cfg_theme,
        source=source,
        terms=WorldTerms(world_name=world_name),
    )


def resolve_persona_profile_sync(
    *,
    context: Any = None,
    config: Any = None,
    data_dir: Path | None = None,
) -> PersonaProfile:
    cfg_name = str(cfg_get(config, "persona_name", "") or "").strip()
    cfg_aliases = cfg_list(config, "persona_aliases", []) or cfg_list(config, "bot_names", [])
    cfg_world = str(cfg_get(config, "world_name", "") or "").strip()
    cfg_anchor = str(cfg_get(config, "appearance_anchor", "") or "").strip()
    cfg_op = str(cfg_get(config, "operator_title", "") or "").strip()
    cfg_theme = str(cfg_get(config, "theme_id", "neutral") or "neutral").strip() or "neutral"
    bind_host = bool(cfg_get(config, "bind_host_persona", True))
    bind_id = str(cfg_get(config, "bind_persona_id", "") or "").strip()

    file_data: dict[str, Any] = {}
    if data_dir is not None:
        p = Path(data_dir) / "profiles" / "default.json"
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    file_data = raw
            except Exception:
                pass

    host_name, host_brief = ("", "")
    if bind_host and context is not None:
        host_name, host_brief = _safe_host_persona_name(context, bind_id=bind_id)

    if cfg_name:
        final_name = cfg_name
        source = "plugin_config"
    elif host_name:
        final_name = host_name
        source = "host_persona"
    elif str(file_data.get("name") or "").strip():
        final_name = str(file_data["name"]).strip()
        source = "profile_file"
    else:
        final_name = "星伴"
        source = "builtin"

    aliases = [str(x).strip() for x in cfg_aliases if str(x).strip()]
    if not aliases and isinstance(file_data.get("aliases"), list):
        aliases = [str(x).strip() for x in file_data["aliases"] if str(x).strip()]
    if final_name not in aliases:
        aliases.insert(0, final_name)

    world_name = cfg_world or str(file_data.get("world_name") or "").strip() or f"{final_name}的生活小屋"
    anchor = cfg_anchor or str(file_data.get("appearance_anchor") or "").strip()
    op_title = cfg_op or str(file_data.get("operator_title") or "").strip() or "管理员"
    brief = host_brief or str(file_data.get("role_brief") or "").strip() or "拥有独立生活空间、日常作息与情绪记忆的伙伴"

    return PersonaProfile(
        profile_id="default",
        name=final_name,
        aliases=tuple(aliases),
        role_brief=brief,
        appearance_anchor=anchor,
        operator_title=op_title,
        theme_id=cfg_theme,
        source=source,
        terms=WorldTerms(world_name=world_name),
    )

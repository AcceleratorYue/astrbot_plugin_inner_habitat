from __future__ import annotations

import inspect
import logging
from typing import Any

from .models import ExtractorHealth

logger = logging.getLogger("astrbot_plugin_inner_habitat.config")

DEFAULTS: dict[str, Any] = {
    "enable": True,
    "persona_name": "",
    "persona_aliases": [],
    "world_name": "",
    "operator_title": "管理员",
    "appearance_anchor": "",
    "bind_host_persona": True,
    "bind_persona_id": "",
    "theme_id": "neutral",
    "bridge_companion_plugins": True,
    "inject_enabled": True,
    "inject_minimal_when_neutral": False,
    "space_root": "",
    "admin_qq": "",
    "admin_umo": "",
    "max_inject_chars": 550,
    "extraction_mode": "significant_only",
    "extraction_every_n": 1,
    "extractor_provider_id": "",
    "nl_interaction_enabled": True,
    "nl_cooldown_seconds": 60,
    "nl_group_hourly_limit": 30,
    "nl_confidence_threshold": 0.80,
    "bot_names": [],
    "autonomous_enabled": False,
    "autonomous_poll_minutes": 15,
    "autonomous_min_interval_minutes": 45,
    "autonomous_idle_guard_seconds": 180,
    "autonomous_max_turns_per_cid": 24,
    "dream_cycle_enabled": True,
    "sleep_start_hour": 0,
    "sleep_end_hour": 6,
    "biorhythm_enabled": True,
    "sleep_behavior_mode": "adaptive",  # adaptive | soft_only | deep_rest_gate
    "home_space_enabled": True,
    "wardrobe_image_sync": True,
    "visual_interaction_enabled": True,
    "visual_group_policy": "directed_only",  # directed_only | off
    "supply_scheduler_enabled": True,
    "game_use_light_model": True,
    "game_provider_id": "",
    "game_default_gomoku_difficulty": "hard",  # normal | hard | master
    "game_llm_commentary_on_percent": True,
    "presence_monitor_enabled": True,
    "napcat_probe_interval_seconds": 30,
    "hibernation_min_gap_seconds": 180,
    "blackout_surface_hours": 2,
    "blackout_surface_min_turns": 3,
    "napcat_offline_block_outbound": True,
    "gm_provider_id": "",
    "gm_patrol_enabled": True,
    "gm_patrol_hour": 23,
    "gm_max_steps": 16,
    "gm_tool_call_timeout": 30,
    "weather_mode": "auto",
    "weather_city": "",
    "weather_lat": 0.0,
    "weather_lon": 0.0,
    "session_blacklist": [],
    "debug_log": True,
}


def cfg_get(config: Any, key: str, default: Any = None) -> Any:
    fallback = DEFAULTS.get(key) if default is None else default
    if config is None:
        return fallback
    if isinstance(config, dict):
        return config.get(key, fallback)
    getter = getattr(config, "get", None)
    if callable(getter):
        try:
            return getter(key, fallback)
        except TypeError:
            pass
    return getattr(config, key, fallback)


def cfg_bool(config: Any, key: str, default: bool = False) -> bool:
    val = cfg_get(config, key, default)
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        lower = val.strip().lower()
        if lower in {"1", "true", "yes", "on", "是"}:
            return True
        if lower in {"0", "false", "no", "off", "否"}:
            return False
    return bool(val)


def cfg_int(config: Any, key: str, default: int = 0) -> int:
    val = cfg_get(config, key, default)
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def cfg_list(config: Any, key: str, default: list[str] | None = None) -> list[str]:
    raw = cfg_get(config, key, default if default is not None else [])
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
    return list(default or [])


def resolve_extractor_provider(context: Any, plugin_config: Any) -> ExtractorHealth:
    """Self-check C2/C4 functional_provider_id availability with safe plugin fallback."""
    explicit_id = str(cfg_get(plugin_config, "extractor_provider_id", "") or "").strip()

    def _provider_exists(pid: str) -> bool:
        if not pid or context is None:
            return False
        pm = getattr(context, "provider_manager", None)
        inst_map = getattr(pm, "inst_map", None) if pm is not None else None
        if isinstance(inst_map, dict):
            return pid in inst_map
        getter = getattr(context, "get_provider_by_id", None)
        if callable(getter):
            try:
                return getter(pid) is not None
            except Exception:
                return False
        return False

    host_cfg: dict[str, Any] = {}
    if context is not None and callable(getattr(context, "get_config", None)):
        try:
            raw_cfg = context.get_config() or {}
            if isinstance(raw_cfg, dict):
                host_cfg = raw_cfg.get("provider_settings", {}) or {}
        except Exception:
            host_cfg = {}

    host_func_id = str(host_cfg.get("functional_provider_id", "") or "").strip()
    raw_fallbacks = host_cfg.get("functional_fallback_provider_ids") or []
    fallbacks = [str(x).strip() for x in raw_fallbacks if str(x).strip()]

    if explicit_id:
        if _provider_exists(explicit_id) or context is None:
            return ExtractorHealth(
                available=True,
                source="plugin_config",
                provider_id=explicit_id,
                fallback_ids=[fb for fb in fallbacks if fb != explicit_id],
            )
        return ExtractorHealth(
            available=False,
            source="unavailable",
            provider_id=explicit_id,
            fallback_ids=fallbacks,
            warning=f"插件配置的 extractor_provider_id={explicit_id!r} 在宿主中不存在",
        )

    if host_func_id:
        if _provider_exists(host_func_id) or context is None:
            return ExtractorHealth(
                available=True,
                source="host_functional_provider",
                provider_id=host_func_id,
                fallback_ids=[fb for fb in fallbacks if fb != host_func_id],
            )
        valid_fb = [fb for fb in fallbacks if _provider_exists(fb)]
        if valid_fb:
            return ExtractorHealth(
                available=True,
                source="host_functional_provider_fallback",
                provider_id=valid_fb[0],
                fallback_ids=valid_fb[1:],
                warning=f"主 functional_provider_id={host_func_id!r} 未加载，回退到 {valid_fb[0]!r}",
            )
        return ExtractorHealth(
            available=False,
            source="unavailable",
            provider_id=host_func_id,
            fallback_ids=fallbacks,
            warning=f"宿主 functional_provider_id={host_func_id!r} 及备选均不可用",
        )

    # Priority 3: Graceful stock-AstrBot fallback when host lacks functional_provider_id
    # (e.g. clean upstream AstrBot >= 4.30 without local C2/C4 patch).
    candidates = [p for p in list_host_chat_provider_ids(context) if _provider_exists(p)]
    if candidates:
        return ExtractorHealth(
            available=True,
            source="auto_host_chat_fallback",
            provider_id=candidates[0],
            fallback_ids=candidates[1:4],
            warning="未显式指定 extractor_provider_id 且宿主无 functional_provider_id，已自动借用首个可用对话模型",
        )

    return ExtractorHealth(
        available=False,
        source="unavailable",
        warning=(
            "宿主未提供任何可用对话模型且插件未设置 extractor_provider_id；"
            "辅助评估已自动降级为纯规则兜底状态"
        ),
    )


def _supports_fallback_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
        return "fallback_provider_ids" in sig.parameters
    except (TypeError, ValueError):
        return False


async def call_llm_with_safe_fallback(
    context: Any,
    *,
    chat_provider_id: str,
    prompt: str | None = None,
    system_prompt: str | None = None,
    image_urls: list[str] | None = None,
    contexts: list[Any] | None = None,
    fallback_provider_ids: list[str] | None = None,
) -> Any:
    """Invoke AstrBot LLM safely across both patched hosts (native fallback) and stock hosts (serial retry).

    Stock AstrBot 4.30.2 ``Context.llm_generate`` drops unknown ``**kwargs`` including
    ``fallback_provider_ids``. Inspecting the callable prevents silent fallback loss.
    """
    if context is None:
        raise RuntimeError("context_missing")

    llm_fb = getattr(context, "llm_generate_with_fallback", None)
    llm_raw = getattr(context, "llm_generate", None)

    kwargs: dict[str, Any] = {}
    if prompt is not None:
        kwargs["prompt"] = prompt
    if system_prompt is not None:
        kwargs["system_prompt"] = system_prompt
    if image_urls:
        kwargs["image_urls"] = image_urls
    if contexts:
        kwargs["contexts"] = contexts

    fb_clean = [str(p).strip() for p in (fallback_provider_ids or []) if str(p).strip() and str(p).strip() != chat_provider_id]

    if callable(llm_fb):
        return await llm_fb(
            chat_provider_id=chat_provider_id,
            fallback_provider_ids=fb_clean or None,
            **kwargs,
        )

    if not callable(llm_raw):
        raise RuntimeError("context_missing_llm_generate")

    if _supports_fallback_kwarg(llm_raw):
        return await llm_raw(
            chat_provider_id=chat_provider_id,
            fallback_provider_ids=fb_clean or None,
            **kwargs,
        )

    chain = [chat_provider_id] + fb_clean[:3]
    last_exc: Exception | None = None
    for pid in chain:
        try:
            resp = await llm_raw(chat_provider_id=pid, **kwargs)
            if pid != chat_provider_id:
                logger.info(f"[InnerHabitat] 辅助模型主链不可用，串行回退成功：{chat_provider_id} -> {pid}")
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.debug(f"[InnerHabitat] 辅助模型调用尝试 {pid!r} 失败: {exc}")
            continue
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("llm_generate_no_providers")


def list_host_chat_provider_ids(context: Any) -> list[str]:
    """Enumerate enabled text/chat provider ids in host config (excluding embedding/rerank/tts/stt)."""
    if context is None:
        return []
    out: list[str] = []
    if callable(getattr(context, "get_config", None)):
        try:
            raw = context.get_config() or {}
            if isinstance(raw, dict):
                for item in raw.get("provider") or []:
                    if not isinstance(item, dict) or not item.get("enable", False):
                        continue
                    pid = str(item.get("id") or "").strip()
                    ptype = str(item.get("type") or "").lower()
                    if not pid:
                        continue
                    if any(k in ptype for k in ("embedding", "rerank", "tts", "stt", "decision")):
                        continue
                    out.append(pid)
        except Exception:
            pass
    if not out and callable(getattr(context, "get_all_providers", None)):
        try:
            for p in context.get_all_providers() or []:
                meta = getattr(p, "meta", None)
                pid = str(meta().id if callable(meta) else getattr(p, "id", "") or "").strip()
                if pid:
                    out.append(pid)
        except Exception:
            pass
    return out


def resolve_game_provider(context: Any, plugin_config: Any) -> ExtractorHealth:
    """
    Resolve an independent lightweight model for multi-turn Game Corner sessions.
    Never coupled to extractor_provider_id or functional_provider_id unless explicitly chosen.
    """
    explicit_id = str(cfg_get(plugin_config, "game_provider_id", "") or "").strip()

    def _provider_exists(pid: str) -> bool:
        if not pid or context is None:
            return False
        pm = getattr(context, "provider_manager", None)
        inst_map = getattr(pm, "inst_map", None) if pm is not None else None
        if isinstance(inst_map, dict):
            return pid in inst_map
        getter = getattr(context, "get_provider_by_id", None)
        if callable(getter):
            try:
                return getter(pid) is not None
            except Exception:
                return False
        return False

    if explicit_id:
        if _provider_exists(explicit_id) or context is None:
            return ExtractorHealth(
                available=True,
                source="game_plugin_config",
                provider_id=explicit_id,
            )
        return ExtractorHealth(
            available=False,
            source="unavailable",
            provider_id=explicit_id,
            warning=f"插件配置的 game_provider_id={explicit_id!r} 在宿主中不存在",
        )

    candidates = list_host_chat_provider_ids(context)
    if not candidates:
        return ExtractorHealth(
            available=False,
            source="unavailable",
            warning="未检测到可用轻量化聊天模型（沿用本地规则台词或宿主默认路由）",
        )

    def _light_rank(pid: str) -> tuple[int, str]:
        import re
        low = pid.lower()
        is_heavy = any(k in low for k in ("thinking", "search", "pro", "5.4", "v4-pro", "m4", "high"))
        # Note: strip 'gemini' before matching 'mini' so gemini-* isn't misclassified as *-mini
        low_no_gemini = low.replace("gemini", "")
        is_ultra_light = bool(
            re.search(r"(flash-lite|[-_/]lite\b|\bmini\b|[-_/]mini\b|\bnano\b|\bhaiku\b)", low_no_gemini)
        )
        if is_ultra_light and not is_heavy:
            return (0, pid)
        if "flash" in low and not is_heavy:
            return (1, pid)
        if not is_heavy:
            return (2, pid)
        return (3, pid)

    ranked = sorted((c for c in candidates if _provider_exists(c)), key=_light_rank)
    if not ranked:
        ranked = sorted(candidates, key=_light_rank)
    chosen = ranked[0]
    return ExtractorHealth(
        available=True,
        source="auto_lightweight",
        provider_id=chosen,
        fallback_ids=[c for c in ranked[1:4] if c != chosen],
    )


def resolve_gm_provider(
    context: Any,
    plugin_config: Any,
    extractor_health: ExtractorHealth | None = None,
) -> ExtractorHealth:
    """
    Resolve LLM provider for GM Patrol & Copilot Subagent:
    1. Explicit `gm_provider_id` in plugin config if non-empty.
    2. Reuse `extractor_provider_id` / `extractor_health` if available.
    3. Fallback to `resolve_extractor_provider(...)`.
    """
    explicit = str(cfg_get(plugin_config, "gm_provider_id", "") or "").strip()
    if explicit:
        available_ids = list_host_chat_provider_ids(context)
        if available_ids and explicit not in available_ids:
            return ExtractorHealth(
                available=False,
                source="gm_config_missing",
                provider_id="",
                warning=f"gm_provider_id={explicit} 未在当前启用模型列表中",
            )
        fallbacks = [p for p in available_ids if p != explicit][:3]
        return ExtractorHealth(
            available=True,
            source="gm_config",
            provider_id=explicit,
            fallback_ids=fallbacks,
        )
    if extractor_health is not None and extractor_health.available and extractor_health.provider_id:
        return ExtractorHealth(
            available=True,
            source=f"reuse_extractor({extractor_health.source})",
            provider_id=extractor_health.provider_id,
            fallback_ids=list(extractor_health.fallback_ids),
        )
    base = resolve_extractor_provider(context, plugin_config)
    return ExtractorHealth(
        available=base.available,
        source=f"reuse_extractor({base.source})" if base.available else base.source,
        provider_id=base.provider_id,
        fallback_ids=list(base.fallback_ids),
        warning=base.warning,
    )


def normalize_blacklist_entries(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace("，", ",").replace("\n", ",").split(",")]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
    return out


def is_session_blacklisted(
    plugin_config: Any,
    *,
    umo: str = "",
    group_id: str = "",
    actor_id: str = "",
) -> bool:
    """
    Check whether a session matches `session_blacklist`:
    - Exact UMO: `napcat:GroupMessage:123456` or `napcat:FriendMessage:789`
    - Explicit prefix: `group:123456` or `user:789`
    - Bare id: `123456` (matches group_id==id, or private chat actor_id==id, or umo ending with `:{id}`)
    """
    entries = normalize_blacklist_entries(cfg_get(plugin_config, "session_blacklist", []))
    if not entries:
        return False

    u = (umo or "").strip()
    gid = (group_id or "").strip()
    aid = (actor_id or "").strip()
    if not gid and ":GroupMessage:" in u:
        gid = u.split(":GroupMessage:", 1)[1].strip()
    if not aid and ":FriendMessage:" in u:
        aid = u.split(":FriendMessage:", 1)[1].strip()

    for raw_ent in entries:
        ent = raw_ent.strip()
        if not ent:
            continue
        low = ent.lower()
        if low.startswith("group:"):
            target = ent.split(":", 1)[1].strip()
            if target and (gid == target or u.endswith(f":GroupMessage:{target}")):
                return True
        elif low.startswith("user:"):
            target = ent.split(":", 1)[1].strip()
            if target and (aid == target or u.endswith(f":FriendMessage:{target}")):
                return True
        elif ":" in ent:
            if u == ent or (ent.endswith("*") and u.startswith(ent[:-1])):
                return True
        else:
            if gid and gid == ent:
                return True
            if not gid and aid and aid == ent:
                return True
            if u and u.endswith(f":{ent}"):
                return True
    return False

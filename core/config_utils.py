from __future__ import annotations

import asyncio
import inspect
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from astrbot.api import logger

from .models import ExtractorHealth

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
    "max_inject_chars": 680,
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
    "game_llm_commentary_on_percent": False,
    "game_gomoku_llm_on_percent": False,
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
    # --- Cost guard / anti-runaway defaults (v24 hardening) ---
    "allow_host_model_for_extraction": False,
    "appraisal_include_cot": False,
    "appraisal_max_per_hour": 30,
    "appraisal_max_per_day": 120,
    "evaluate_autonomous_turns": False,
    "appraisal_local_fallback_on_skip": False,
    "dream_lm_maintenance_enabled": False,
    "dream_force_cooldown_sec": 1800.0,
    "gm_auto_llm_summary": False,
    "photo_tool_cooldown_sec": 120.0,
    "item_profile_llm_enabled": False,
    "nl_llm_hourly_cap": 20,
    "visual_llm_hourly_cap": 20,
    "web_owner_usernames": [],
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


class ProviderCooldownError(RuntimeError):
    """Raised before any network request when a provider is inside cooldown."""

    def __init__(self, provider_id: str, remaining_sec: float) -> None:
        self.provider_id = provider_id
        self.remaining_sec = max(0.0, float(remaining_sec))
        super().__init__(f"provider_in_cooldown:{provider_id}:{int(self.remaining_sec)}s")


class LLMRequestBudgetExhaustedError(RuntimeError):
    """Raised before any network request when an outer request budget is exhausted."""

    def __init__(self) -> None:
        super().__init__("llm_request_budget_exhausted")


def _accepts_var_kwargs(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    except (TypeError, ValueError):
        return False


def _exc_chain_nodes(exc: BaseException, max_depth: int = 4) -> list[BaseException]:
    nodes: list[BaseException] = []
    cur: Any = exc
    seen: set[int] = set()
    for _ in range(max_depth):
        if cur is None or not isinstance(cur, BaseException) or id(cur) in seen:
            break
        seen.add(id(cur))
        nodes.append(cur)
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return nodes


def _extract_status_code(exc: BaseException) -> int | None:
    for node in _exc_chain_nodes(exc):
        sc = getattr(node, "status_code", None)
        if sc is None:
            resp = getattr(node, "response", None)
            sc = getattr(resp, "status_code", None) if resp is not None else None
        try:
            if sc is not None:
                val = int(sc)
                if 100 <= val <= 599:
                    return val
        except (TypeError, ValueError):
            continue
    return None


def _exception_text(exc: BaseException | str) -> str:
    if isinstance(exc, str):
        return exc.lower()
    parts: list[str] = []
    for node in _exc_chain_nodes(exc):
        cls_name = type(node).__name__
        try:
            msg = str(node)
        except Exception:
            msg = ""
        parts.append(f"{cls_name}: {msg}")
        body = getattr(node, "body", None)
        if isinstance(body, str) and body.strip():
            parts.append(body[:600])
        else:
            resp = getattr(node, "response", None)
            rtext = getattr(resp, "text", None) if resp is not None else None
            if isinstance(rtext, str) and rtext and len(rtext) < 4000:
                parts.append(rtext[:600])
    return "\n".join(parts).lower()


def _is_timeout_like(exc: BaseException | str) -> bool:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, BaseException):
        for node in _exc_chain_nodes(exc):
            if isinstance(node, (TimeoutError, asyncio.TimeoutError)):
                return True
            cname = type(node).__name__.lower()
            if "timeout" in cname or "timedout" in cname:
                return True
    txt = _exception_text(exc)
    return bool(re.search(r"\btimed\s*out\b|\btimeout\b|\b超时\b", txt))


def _is_rate_limit_text(txt: str) -> bool:
    if not txt:
        return False
    return bool(
        re.search(
            r"\brate[_\s-]?limit\b|\btoo\s+many\s+requests\b|\b429\b|限流|请求过于频繁|\brequests\s+per\s+(?:min|sec|hour)|\brpm\b|\btpm\b",
            txt,
        )
    )


def _is_quota_or_auth_text(txt: str) -> bool:
    if not txt:
        return False
    return bool(
        re.search(
            r"insufficient[_\s-]*(?:quota|balance|credit)|"
            r"余额不足|欠费|账户余额|充值后|\barrearage\b|"
            r"invalid[_\s-]*api[_\s-]*key|incorrect[_\s-]*api[_\s-]*key|invalid\s+token|"
            r"\bauthentication\s+(?:failed|error)\b|\bunauthorized\b|"
            r"\bpermission[_\s-]?denied\b|\bforbidden\b|"
            r"\b401\b|\b402\b|\b403\b",
            txt,
        )
        or ("billing" in txt and ("hard" in txt or "limit" in txt or "exceeded" in txt or "expired" in txt))
        or ("quota" in txt and "exceeded" in txt and not _is_rate_limit_text(txt))
    )


def is_non_retryable_llm_error(exc: BaseException | str) -> bool:
    """Return True for errors that must NEVER trigger cross-provider or blind retry.

    Covered:
    - 401 / 403 (bad or forbidden API key, permission denied)
    - 402 / insufficient quota / insufficient balance / arrears (billing exhaustion)
    - 400 parameter error (unless timeout or rate-limit wording indicates otherwise)
    - cooldown / budget guard rejections themselves (never recursively retry guard blocks)
    Timeouts (even if message embeds digits), 429 rate limits and 5xx errors return False.
    """
    if isinstance(exc, (ProviderCooldownError, LLMRequestBudgetExhaustedError)):
        return True
    if isinstance(exc, BaseException) and _is_timeout_like(exc):
        return False
    txt = _exception_text(exc)
    if _is_timeout_like(exc) and not isinstance(exc, (ProviderCooldownError, LLMRequestBudgetExhaustedError)):
        # Pure timeout wording without explicit auth/quota HTTP status is retryable.
        sc0 = _extract_status_code(exc) if isinstance(exc, BaseException) else None
        if sc0 not in {400, 401, 402, 403}:
            return False

    # Billing/quota exhaustion and invalid keys take precedence over HTTP 429 wrappers
    # (some OpenAI-compatible vendors wrap insufficient_quota inside HTTP 429).
    if _is_quota_or_auth_text(txt):
        return True

    sc = _extract_status_code(exc) if isinstance(exc, BaseException) else None
    if sc in (401, 402, 403):
        return True
    if sc == 429:
        return False
    if sc is not None and 500 <= sc < 600:
        return False
    if sc == 400:
        return not _is_rate_limit_text(txt)

    # Class-name markers from OpenAI / Anthropic / httpx SDKs.
    if isinstance(exc, BaseException):
        for node in _exc_chain_nodes(exc):
            cname = type(node).__name__.lower()
            if cname in {"authenticationerror", "permissiondeniederror", "badrequesterror", "badrequest"}:
                return True
            if cname in {"ratelimiterror", "internalservererror", "apiconnectionerror", "apitimeouterror"}:
                return False

    if _is_rate_limit_text(txt):
        return False
    if re.search(r"(?:status(?:\s*code)?|error\s*code|http(?:\s*status)?)[\"'\s:=\[\]]*400\b", txt) or re.search(
        r"\b400\s+bad\s+request\b", txt
    ):
        return True
    if "bad request" in txt and "timeout" not in txt:
        return True
    return False


def is_retryable_rate_or_server_error(exc: BaseException | str) -> bool:
    """Return True for 429 rate limits, network timeouts and 5xx server/transport errors."""
    if isinstance(exc, (ProviderCooldownError, LLMRequestBudgetExhaustedError)):
        return False
    if isinstance(exc, str):
        txt = _exception_text(exc)
        return _is_rate_limit_text(txt) or _is_timeout_like(exc) or bool(
            re.search(r"\b5(?:00|02|03|04|29)\b|service\s+unavailable|bad\s+gateway|overloaded|gateway\s+timeout", txt)
        )
    if _is_timeout_like(exc):
        return True
    txt = _exception_text(exc)
    if _is_quota_or_auth_text(txt):
        return False
    sc = _extract_status_code(exc)
    if sc == 429 or (sc is not None and 500 <= sc < 600):
        return True
    if _is_rate_limit_text(txt):
        return True
    if isinstance(exc, ConnectionError):
        return True
    if re.search(r"\b5(?:00|02|03|04|29)\b|internal\s+server\s+error|bad\s+gateway|service\s+unavailable|gateway\s+timeout|overloaded", txt):
        return True
    for node in _exc_chain_nodes(exc):
        cname = type(node).__name__.lower()
        if cname in {"ratelimiterror", "internalservererror", "apiconnectionerror", "apitimeouterror", "connecterror", "readerror", "networkerror"}:
            return True
    return False


class ProviderCooldownGuard:
    """Thread-safe per-provider cooldown registry with optional ``runtime_meta`` persistence.

    Cooldown policy:
    - 401/403/402/quota/auth failures -> ``auth_cooldown_sec`` (default 1800s = 30 min).
    - HTTP 429 rate limit             -> ``rate_cooldown_sec`` (default 300s = 5 min).
    - Timeouts                        -> ``timeout_cooldown_sec`` (default 300s) after
      ``timeout_threshold`` consecutive timeouts (default 1 = trip immediately).
    - 400 parameter errors raise immediately without cross-provider retry; they do not
      impose a 30-minute ban on the provider (prompt-specific issues may not affect others).

    ``to_dict()`` / ``from_dict()`` and ``bind_store()`` allow persistence across restarts
    via ``store.get_runtime_meta`` / ``store.set_runtime_meta``.
    """

    def __init__(
        self,
        *,
        auth_cooldown_sec: float = 1800.0,
        rate_cooldown_sec: float = 300.0,
        timeout_cooldown_sec: float = 300.0,
        timeout_threshold: int = 1,
    ) -> None:
        self.auth_cooldown_sec = max(1.0, float(auth_cooldown_sec))
        self.rate_cooldown_sec = max(1.0, float(rate_cooldown_sec))
        self.timeout_cooldown_sec = max(1.0, float(timeout_cooldown_sec))
        self.timeout_threshold = max(1, int(timeout_threshold))
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._store: Any = None
        self._meta_key: str = "provider_cooldowns_json"

    def is_cooling_down(self, provider_id: str, now: float | None = None) -> bool:
        return self.remaining_sec(provider_id, now=now) > 0.0

    def remaining_sec(self, provider_id: str, now: float | None = None) -> float:
        if not provider_id:
            return 0.0
        t = float(now if now is not None else time.time())
        with self._lock:
            ent = self._entries.get(str(provider_id))
            if not ent:
                return 0.0
            rem = float(ent.get("cooldown_until", 0.0) or 0.0) - t
            return max(0.0, rem)

    def check_allow(self, provider_id: str, now: float | None = None) -> tuple[bool, str]:
        rem = self.remaining_sec(provider_id, now=now)
        if rem > 0.0:
            return False, f"provider_in_cooldown:{int(rem)}s"
        return True, ""

    def record_failure(self, provider_id: str, exc: BaseException | str, *, now: float | None = None) -> str:
        pid = str(provider_id or "").strip()
        if not pid:
            return ""
        t = float(now if now is not None else time.time())
        reason = ""
        with self._lock:
            ent = self._entries.setdefault(pid, {})
            if isinstance(exc, ProviderCooldownError):
                return ""
            if is_non_retryable_llm_error(exc) and (isinstance(exc, str) or _is_quota_or_auth_text(_exception_text(exc)) or (_extract_status_code(exc) in (401, 402, 403))):
                ent["cooldown_until"] = max(float(ent.get("cooldown_until", 0.0) or 0.0), t + self.auth_cooldown_sec)
                reason = "auth_or_quota_cooldown"
            elif isinstance(exc, str) and re.search(r"\b40[123]\b|invalid_api_key|unauthorized|余额不足", exc.lower()):
                ent["cooldown_until"] = max(float(ent.get("cooldown_until", 0.0) or 0.0), t + self.auth_cooldown_sec)
                reason = "auth_or_quota_cooldown"
            elif is_retryable_rate_or_server_error(exc):
                txt = _exception_text(exc)
                is_rl = (_extract_status_code(exc) == 429 if isinstance(exc, BaseException) else "429" in txt) or (
                    _is_rate_limit_text(txt) and not _is_timeout_like(exc)
                )
                if is_rl:
                    ent["cooldown_until"] = max(float(ent.get("cooldown_until", 0.0) or 0.0), t + self.rate_cooldown_sec)
                    reason = "rate_limit_cooldown"
                else:
                    ent["consecutive_timeouts"] = int(ent.get("consecutive_timeouts", 0) or 0) + 1
                    if ent["consecutive_timeouts"] >= self.timeout_threshold:
                        ent["cooldown_until"] = max(float(ent.get("cooldown_until", 0.0) or 0.0), t + self.timeout_cooldown_sec)
                        reason = "timeout_or_server_cooldown"
            try:
                err_txt = exc if isinstance(exc, str) else f"{type(exc).__name__}:{exc}"
            except Exception:
                err_txt = "error"
            ent["last_error"] = str(err_txt)[:200]
            ent["last_error_ts"] = t
            ent["last_reason"] = reason
        self._persist_if_bound()
        return reason

    def record_success(self, provider_id: str) -> None:
        pid = str(provider_id or "").strip()
        if not pid:
            return
        with self._lock:
            ent = self._entries.get(pid)
            if ent is not None:
                ent["consecutive_timeouts"] = 0

    def clear(self, provider_id: str | None = None) -> None:
        with self._lock:
            if provider_id is None:
                self._entries.clear()
            else:
                self._entries.pop(str(provider_id), None)
        self._persist_if_bound()

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        t = float(now if now is not None else time.time())
        with self._lock:
            out: dict[str, Any] = {}
            for pid, ent in self._entries.items():
                cu = float(ent.get("cooldown_until", 0.0) or 0.0)
                # Keep active cooldowns plus recent (non-expired 24h) error counters.
                if cu > t or (float(ent.get("last_error_ts", 0.0) or 0.0) and t - float(ent["last_error_ts"]) < 86400.0):
                    out[pid] = dict(ent)
            return out

    def load_dict(self, data: Any, *, now: float | None = None) -> None:
        if isinstance(data, str):
            try:
                data = json.loads(data) if data.strip() else {}
            except Exception:
                data = {}
        if not isinstance(data, dict):
            return
        t = float(now if now is not None else time.time())
        with self._lock:
            for pid, ent in data.items():
                if not isinstance(ent, dict) or not str(pid).strip():
                    continue
                clean = dict(ent)
                cu = float(clean.get("cooldown_until", 0.0) or 0.0)
                if cu <= t and not clean.get("consecutive_timeouts"):
                    continue
                self._entries[str(pid)] = clean
        self._persist_if_bound()

    @classmethod
    def from_dict(cls, data: Any, **kwargs: Any) -> "ProviderCooldownGuard":
        g = cls(**kwargs)
        g.load_dict(data)
        return g

    def bind_store(self, store: Any, meta_key: str = "provider_cooldowns_json") -> None:
        """Load persisted cooldowns from ``store.runtime_meta`` and auto-persist future trips."""
        self._store = None
        self._meta_key = str(meta_key or "provider_cooldowns_json")
        if store is None:
            return
        try:
            raw = store.get_runtime_meta(self._meta_key, "{}")
            self.load_dict(raw)
        except Exception:
            pass
        self._store = store

    def _persist_if_bound(self) -> None:
        store = self._store
        if store is None:
            return
        try:
            store.set_runtime_meta(self._meta_key, json.dumps(self.to_dict(), ensure_ascii=False))
        except Exception:
            pass


_SHARED_COOLDOWN_GUARD = ProviderCooldownGuard()


def get_shared_cooldown_guard() -> ProviderCooldownGuard:
    """Process-wide shared cooldown guard (bind ``store`` once in ``main.py`` to persist)."""
    return _SHARED_COOLDOWN_GUARD


def _consume_request_budget(budget: list[int] | None) -> None:
    if budget is None:
        return
    if not budget or int(budget[0]) <= 0:
        raise LLMRequestBudgetExhaustedError()
    budget[0] = int(budget[0]) - 1


async def _invoke_llm_single_candidate(
    fn: Any,
    *,
    pid: str,
    kwargs: dict[str, Any],
    force_no_fallback: bool,
) -> Any:
    """Call one LLM method for ONE provider id without letting the host expand fallback chains.

    Passing ``fallback_provider_ids=[]`` is honored by AstrBot's ``llm_generate`` /
    ``llm_generate_with_fallback`` to disable host default ``functional_fallback_provider_ids``
    and model fallback lists. If a minimal fake lacks that kwarg in its signature, retry once
    without it — Python raises argument-binding ``TypeError`` before the coroutine body starts,
    so zero network requests are duplicated.
    """
    if not force_no_fallback:
        return await fn(chat_provider_id=pid, **kwargs)
    if _supports_fallback_kwarg(fn) or _accepts_var_kwargs(fn):
        try:
            return await fn(chat_provider_id=pid, fallback_provider_ids=[], **kwargs)
        except TypeError as exc:
            msg = str(exc)
            if "fallback_provider_ids" in msg and "unexpected keyword" in msg:
                return await fn(chat_provider_id=pid, **kwargs)
            raise
    return await fn(chat_provider_id=pid, **kwargs)


async def call_llm_with_safe_fallback(
    context: Any,
    *,
    chat_provider_id: str,
    prompt: str | None = None,
    system_prompt: str | None = None,
    image_urls: list[str] | None = None,
    contexts: list[Any] | None = None,
    fallback_provider_ids: list[str] | None = None,
    max_provider_attempts: int = 2,
    allow_cross_fallback_on_4xx: bool = False,
    forbid_host_default_fallback: bool = False,
    cooldown_guard: ProviderCooldownGuard | None = None,
    request_budget: list[int] | None = None,
) -> Any:
    """Cost-guarded LLM call with bounded provider attempts, error grading and cooldowns.

    - ``max_provider_attempts`` (default 2, max 2 recommended): maximum provider ids tried in
      this call (primary + at most ``max_provider_attempts - 1`` explicit fallbacks). Default
      NEVER rotates across 3-4 providers, and never passes ``None`` fallback list that would
      make AstrBot borrow ``functional_fallback_provider_ids``.
    - ``allow_cross_fallback_on_4xx`` (default False): when False (recommended), 400/401/402/403,
      auth errors and insufficient quota raise immediately with ZERO cross-provider retry.
      Even when True, 401/402/403/quota/auth errors still refuse cross-provider switching.
    - ``forbid_host_default_fallback`` (default False): hard single-shot mode for lightweight
      tasks (game commentary / move hints). Forces ``max_provider_attempts=1``, prefers
      ``context.llm_generate(..., fallback_provider_ids=[])`` (falls back to
      ``llm_generate_with_fallback`` with ``fallback_provider_ids=[]`` if ``llm_generate``
      is absent), so the host fallback chain is never used and at most 1 request is made.
    - ``cooldown_guard``: optional ``ProviderCooldownGuard`` instance; defaults to the shared
      singleton ``get_shared_cooldown_guard()``. Providers currently cooling down raise
      ``ProviderCooldownError`` before any LLM request is sent.
    - ``request_budget``: optional 1-element list ``[remaining_requests]`` decremented
      atomically (in-process synchronous pre-decrement before ``await``) for each underlying
      LLM attempt so outer retry loops can share a hard request ceiling.
    """
    if context is None:
        raise RuntimeError("context_missing")
    primary = str(chat_provider_id or "").strip()
    if not primary:
        raise RuntimeError("chat_provider_id_missing")

    guard = cooldown_guard if cooldown_guard is not None else get_shared_cooldown_guard()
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

    seen_fb: set[str] = {primary}
    fb_clean: list[str] = []
    for raw_fb in fallback_provider_ids or []:
        s = str(raw_fb or "").strip()
        if s and s not in seen_fb:
            seen_fb.add(s)
            fb_clean.append(s)

    max_attempts = max(1, int(max_provider_attempts or 1))
    if forbid_host_default_fallback:
        max_attempts = 1

    # Primary cooldown gate: never burn API while cooling down; raise before fallback loop
    # unless an explicit non-cooling fallback is configured for rate-limit-style failover.
    if guard.is_cooling_down(primary):
        raise ProviderCooldownError(primary, guard.remaining_sec(primary))

    if forbid_host_default_fallback:
        fn = llm_raw if callable(llm_raw) else (llm_fb if callable(llm_fb) else None)
        if fn is None:
            raise RuntimeError("context_missing_llm_generate")
        _consume_request_budget(request_budget)
        try:
            resp = await _invoke_llm_single_candidate(fn, pid=primary, kwargs=kwargs, force_no_fallback=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            guard.record_failure(primary, exc)
            raise
        guard.record_success(primary)
        return resp

    # Native host ``llm_generate_with_fallback``: iterate candidates ourselves, passing an
    # EMPTY fallback list per candidate so host cannot swallow 401/403 or fan out across N ids.
    if callable(llm_fb):
        candidates = [primary] + fb_clean[: max(0, max_attempts - 1)]
        last_exc: Exception | None = None
        made = 0
        for pid in candidates:
            if made >= max_attempts:
                break
            if pid != primary and guard.is_cooling_down(pid):
                logger.debug(f"[InnerHabitat] 跳过冷却期备用模型 {pid}")
                continue
            try:
                _consume_request_budget(request_budget)
            except LLMRequestBudgetExhaustedError:
                if last_exc is not None:
                    raise last_exc
                raise
            made += 1
            try:
                resp = await _invoke_llm_single_candidate(llm_fb, pid=pid, kwargs=kwargs, force_no_fallback=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                guard.record_failure(pid, exc)
                logger.debug(f"[InnerHabitat] 模型调用失败 pid={pid!r}: {type(exc).__name__}: {exc}")
                if is_non_retryable_llm_error(exc):
                    if allow_cross_fallback_on_4xx and not (
                        isinstance(exc, (ProviderCooldownError, LLMRequestBudgetExhaustedError))
                        or _is_quota_or_auth_text(_exception_text(exc))
                        or (_extract_status_code(exc) in (401, 402, 403))
                    ):
                        continue
                    raise
                continue
            guard.record_success(pid)
            if pid != primary:
                logger.info(f"[InnerHabitat] 辅助模型主链限流/超时，受控回退成功：{primary} -> {pid}（总尝试 {made} 次）")
            return resp
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("llm_generate_no_available_providers")

    if not callable(llm_raw):
        raise RuntimeError("context_missing_llm_generate")

    if _supports_fallback_kwarg(llm_raw):
        # Host context exposing only llm_generate with explicit fallback kwarg.
        # Forward the bounded fallback list ONCE (at most max_attempts candidates total)
        # rather than squaring host-native retries with outer loops.
        native_fb = fb_clean[: max(0, max_attempts - 1)] if max_attempts > 1 else []
        _consume_request_budget(request_budget)
        try:
            resp = await llm_raw(chat_provider_id=primary, fallback_provider_ids=native_fb, **kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            guard.record_failure(primary, exc)
            raise
        guard.record_success(primary)
        return resp

    # Stock host without ``fallback_provider_ids`` parameter: serial loop over bounded chain.
    chain = [primary] + fb_clean[: max(0, max_attempts - 1)]
    last_exc = None
    made = 0
    for pid in chain:
        if made >= max_attempts:
            break
        if pid != primary and guard.is_cooling_down(pid):
            continue
        try:
            _consume_request_budget(request_budget)
        except LLMRequestBudgetExhaustedError:
            if last_exc is not None:
                raise last_exc
            raise
        made += 1
        try:
            resp = await llm_raw(chat_provider_id=pid, **kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            guard.record_failure(pid, exc)
            logger.debug(f"[InnerHabitat] 辅助模型调用尝试 {pid!r} 失败: {exc}")
            if is_non_retryable_llm_error(exc):
                raise
            continue
        guard.record_success(pid)
        if pid != primary:
            logger.info(f"[InnerHabitat] 辅助模型主链不可用，串行回退成功：{primary} -> {pid}")
        return resp
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("llm_generate_no_providers")


@dataclass(slots=True)
class ExtractionProviderDecision:
    """Result of strict extraction provider resolution (cost-guard default deny)."""

    provider_id: str = ""
    model_label: str = ""
    source: str = "unavailable"  # explicit | host_functional_explicit | unavailable
    allowed: bool = False
    reason: str = ""
    fallback_ids: list[str] = field(default_factory=list)
    warning: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_label": self.model_label,
            "source": self.source,
            "allowed": self.allowed,
            "reason": self.reason,
            "fallback_ids": list(self.fallback_ids),
            "warning": self.warning,
        }

    def to_extractor_health(self) -> ExtractorHealth:
        ok = bool(self.allowed and self.provider_id)
        return ExtractorHealth(
            available=ok,
            source=self.source if ok else "unavailable",
            provider_id=self.provider_id,
            fallback_ids=list(self.fallback_ids) if ok else [],
            warning=self.warning if self.warning else ("" if ok else self.reason),
        )


def _provider_exists_for_resolution(context: Any, pid: str) -> bool:
    if not pid or context is None:
        return False
    pm = getattr(context, "provider_manager", None)
    inst_map = getattr(pm, "inst_map", None) if pm is not None else None
    if isinstance(inst_map, dict):
        return inst_map.get(pid) is not None
    getter = getattr(context, "get_provider_by_id", None)
    if callable(getter):
        try:
            return getter(pid) is not None
        except Exception:
            return False
    return False


def _provider_model_label(context: Any, pid: str) -> str:
    if context is not None and callable(getattr(context, "get_config", None)):
        try:
            raw = context.get_config() or {}
            for item in raw.get("provider") or []:
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    mdl = str(item.get("model") or "").strip()
                    if mdl:
                        return mdl
        except Exception:
            pass
    return pid


def _read_host_functional_ids(context: Any) -> tuple[str, list[str]]:
    host_cfg: dict[str, Any] = {}
    if context is not None and callable(getattr(context, "get_config", None)):
        try:
            raw_cfg = context.get_config() or {}
            if isinstance(raw_cfg, dict):
                host_cfg = raw_cfg.get("provider_settings", {}) or {}
        except Exception:
            host_cfg = {}
    func_id = str(host_cfg.get("functional_provider_id", "") or "").strip()
    raw_fbs = host_cfg.get("functional_fallback_provider_ids") or []
    fbs = [str(x).strip() for x in raw_fbs if str(x).strip() and str(x).strip() != func_id]
    return func_id, fbs


def resolve_extraction_provider_strict(config: Any, context: Any) -> ExtractionProviderDecision:
    """Strictly resolve extraction provider WITHOUT silently borrowing host main chat model.

    NOTE parameter order: ``(config, context)`` (config first).

    1. Explicit ``extractor_provider_id`` in plugin config -> used when it exists in host
       (``source="explicit"``, ``reason="ok"``); if configured but missing in host, returns
       ``allowed=False, reason="explicit_extractor_provider_not_found"`` rather than silently
       switching to an expensive host main model.
    2. Empty ``extractor_provider_id`` -> returns ``allowed=False`` with
       ``reason="extraction_model_not_configured"`` UNLESS ``allow_host_model_for_extraction``
       is explicitly ``True`` in config.
    3. Only when ``allow_host_model_for_extraction=True`` and ``extractor_provider_id`` is empty,
       uses host ``functional_provider_id`` (``source="host_functional_explicit"``). Never falls
       back to arbitrary host chat providers or host fallback chains.
    """
    explicit_id = str(cfg_get(config, "extractor_provider_id", "") or "").strip()
    if not explicit_id:
        # Defensive alias if a caller/config migration used the longer key name.
        explicit_id = str(cfg_get(config, "extraction_provider_id", "") or "").strip()

    if explicit_id:
        mdl = _provider_model_label(context, explicit_id)
        if context is None or _provider_exists_for_resolution(context, explicit_id):
            return ExtractionProviderDecision(
                provider_id=explicit_id,
                model_label=mdl,
                source="explicit",
                allowed=True,
                reason="ok",
                fallback_ids=[],
            )
        return ExtractionProviderDecision(
            provider_id=explicit_id,
            model_label=mdl,
            source="unavailable",
            allowed=False,
            reason="explicit_extractor_provider_not_found",
            fallback_ids=[],
            warning=f"插件配置的 extractor_provider_id={explicit_id!r} 在宿主中未加载或不存在（已拒绝静默回退宿主主模型）",
        )

    allow_host = cfg_bool(config, "allow_host_model_for_extraction", False)
    if not allow_host:
        return ExtractionProviderDecision(
            provider_id="",
            model_label="",
            source="unavailable",
            allowed=False,
            reason="extraction_model_not_configured",
            fallback_ids=[],
            warning="未配置 extractor_provider_id 且 allow_host_model_for_extraction=False，已阻止借用宿主付费主模型",
        )

    host_func_id, _host_fbs = _read_host_functional_ids(context)
    if host_func_id and (context is None or _provider_exists_for_resolution(context, host_func_id)):
        return ExtractionProviderDecision(
            provider_id=host_func_id,
            model_label=_provider_model_label(context, host_func_id),
            source="host_functional_explicit",
            allowed=True,
            reason="allow_host_model_for_extraction_enabled",
            fallback_ids=[],
            warning="已显式允许借用宿主 functional_provider_id 做评估；仍受小时/日预算上限保护",
        )
    return ExtractionProviderDecision(
        provider_id=host_func_id,
        model_label=host_func_id,
        source="unavailable",
        allowed=False,
        reason="host_functional_provider_unavailable",
        fallback_ids=[],
        warning="已允许借用宿主功能模型，但宿主 functional_provider_id 未配置或未加载（拒绝改用主聊天模型）",
    )


def resolve_extractor_health_strict(context: Any, plugin_config: Any) -> ExtractorHealth:
    """Drop-in strict replacement for ``resolve_extractor_provider(context, plugin_config)``.

    Keeps ``(context, plugin_config)`` argument order identical to the legacy resolver so
    ``main.py`` call sites can swap 1:1 without borrowing host main chat models.
    """
    return resolve_extraction_provider_strict(plugin_config, context).to_extractor_health()


_BUDGET_LOCK = threading.Lock()


def check_llm_budget_allowance(
    counters: dict[str, Any] | str | None,
    *,
    now: float,
    max_per_hour: int,
    max_per_day: int,
    key: str = "appraisal",
    cost: int = 1,
) -> tuple[bool, str, dict[str, Any]]:
    """Atomically check & pre-deduct hourly/daily LLM budget in a serializable counter dict.

    Does NOT mutate the caller's ``counters`` dict in place — returns a fresh ``dict`` that the
    caller should persist (e.g. ``json.dumps`` into ``store.set_runtime_meta``). Accepts a JSON
    string directly as ``counters`` for convenience.

    Bucket layout per ``key``:
      ``{"hour_bucket": int(now // 3600), "hour_used": int,
        "day_bucket": int(now // 86400), "day_used": int, "last_ts": float}``

    Semantics:
    - ``max_per_hour <= 0`` or ``max_per_day <= 0`` blocks ALL calls (returns reason
      ``"hourly_budget_exceeded"`` / ``"daily_budget_exceeded"``). Pass a huge number to disable
      a specific cap. Denied calls NEVER increment counters ("不扣多").
    - Multiple keys (e.g. ``appraisal``, ``nl``, ``visual``) can coexist in one counter dict.
    """
    src: dict[str, Any] = {}
    if isinstance(counters, str):
        try:
            parsed = json.loads(counters) if counters.strip() else {}
            if isinstance(parsed, dict):
                src = parsed
        except Exception:
            src = {}
    elif isinstance(counters, dict):
        src = counters

    out: dict[str, Any] = dict(src)
    entry_raw = out.get(key)
    entry: dict[str, Any] = dict(entry_raw) if isinstance(entry_raw, dict) else {}

    t = float(now)
    hb = int(t // 3600)
    db = int(t // 86400)
    if int(entry.get("hour_bucket", -1)) != hb:
        entry["hour_bucket"] = hb
        entry["hour_used"] = 0
    else:
        entry["hour_used"] = max(0, int(entry.get("hour_used", 0) or 0))
    if int(entry.get("day_bucket", -1)) != db:
        entry["day_bucket"] = db
        entry["day_used"] = 0
    else:
        entry["day_used"] = max(0, int(entry.get("day_used", 0) or 0))

    step = max(1, int(cost or 1))
    hour_used = int(entry["hour_used"])
    day_used = int(entry["day_used"])

    with _BUDGET_LOCK:
        out["version"] = 1
        if max_per_hour is not None and int(max_per_hour) <= 0:
            out[key] = entry
            return False, "hourly_budget_exceeded", out
        if max_per_day is not None and int(max_per_day) <= 0:
            out[key] = entry
            return False, "daily_budget_exceeded", out
        if max_per_hour is not None and hour_used + step > int(max_per_hour):
            out[key] = entry
            return False, "hourly_budget_exceeded", out
        if max_per_day is not None and day_used + step > int(max_per_day):
            out[key] = entry
            return False, "daily_budget_exceeded", out

        entry["hour_used"] = hour_used + step
        entry["day_used"] = day_used + step
        entry["last_ts"] = t
        out[key] = entry
        return True, "ok", out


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

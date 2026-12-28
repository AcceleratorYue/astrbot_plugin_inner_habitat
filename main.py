from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
from datetime import datetime
from sys import maxsize
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image as MsgImage
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

try:
    from astrbot.core.star.filter.command import GreedyStr
except ImportError:  # pragma: no cover
    GreedyStr = str  # type: ignore

try:
    from .service_compat import (
        ServiceRequirement,
        attach_component,
        provide_services,
        requires_services,
    )
    from .service_protocol import HabitatStateService
except ImportError:  # pragma: no cover
    from service_compat import (  # type: ignore[no-redef]
        ServiceRequirement,
        attach_component,
        provide_services,
        requires_services,
    )
    from service_protocol import HabitatStateService  # type: ignore[no-redef]


@requires_services([ServiceRequirement("quiet", "acceleratoryue/astrbot_plugin_quiet_hours", "quiet-status")])
class _QuietStatusBridge:
    def __init__(self) -> None:
        self.quiet: Any = None
        self.ready = False

    async def on_services_ready(self) -> None:
        self.ready = True

    async def on_services_lost(self) -> None:
        self.ready = False


@requires_services([ServiceRequirement("special_days", "acceleratoryue/astrbot_plugin_special_days", "special-days")])
class _SpecialDaysBridge:
    def __init__(self) -> None:
        self.special_days: Any = None
        self.ready = False

    async def on_services_ready(self) -> None:
        self.ready = True

    async def on_services_lost(self) -> None:
        self.ready = False


@requires_services([ServiceRequirement("image_gen", "railgun19457/astrbot_plugin_image_generation", "image-generation")])
class _ImageGenBridge:
    def __init__(self) -> None:
        self.image_gen: Any = None
        self.ready = False

    async def on_services_ready(self) -> None:
        self.ready = True

    async def on_services_lost(self) -> None:
        self.ready = False


class _HabitatStateServiceImpl:
    def __init__(self, plugin: "InnerHabitatPlugin") -> None:
        self._plugin = plugin

    async def status(self) -> dict[str, Any]:
        self._plugin._ensure_ready()
        assert self._plugin._store is not None
        snap = self._plugin._store.get_committed_snapshot()
        phys = self._plugin._store.get_physiology()
        home = self._plugin._store.advance_home_state()
        wardrobe = self._plugin._store.advance_wardrobe_state()
        outfit = wardrobe.current_outfit()
        circ = None
        if self._plugin._autonomous is not None:
            circ = await self._plugin._autonomous.current_circadian_async()
        bio = getattr(circ, "biorhythm", None)
        return {
            "version": VERSION,
            "initialized": bool(self._plugin._initialized),
            "bio_phase": str(getattr(bio, "phase", "awake_active") if bio else "awake_active"),
            "reply_desire": float(getattr(bio, "reply_desire", 1.0) if bio else 1.0),
            "threshold_offset": float(getattr(bio, "attention_threshold_offset", 0.0) if bio else 0.0),
            "budget_scale": float(getattr(bio, "budget_scale", 1.0) if bio else 1.0),
            "curfew_active": bool(getattr(circ, "nocturnal_curfew_active", False) if circ else False),
            "mood": str(getattr(snap, "mood_summary_text", "") or ""),
            "allostatic_load": float(getattr(snap, "allostatic_load", 0.0) or 0.0),
            "weather": str(home.weather),
            "lighting": str(home.lighting),
            "corner": str(home.current_corner),
            "outfit": str(outfit.name),
            "hydration": float(getattr(phys, "hydration", 0.65) or 0.65),
            "stomach_load": float(getattr(phys, "stomach_load", 0.25) or 0.25),
        }

    async def modulations(
        self,
        *,
        is_group: bool = False,
        is_admin: bool = False,
        is_urgent: bool = False,
    ) -> dict[str, Any]:
        self._plugin._ensure_ready()
        assert self._plugin._store is not None
        snap = self._plugin._store.get_committed_snapshot()
        phys = self._plugin._store.get_physiology()
        circ = None
        if self._plugin._autonomous is not None:
            circ = await self._plugin._autonomous.current_circadian_async()
        bio = getattr(circ, "biorhythm", None)
        if bio is not None and not is_urgent:
            offset = float(getattr(bio, "attention_threshold_offset", 0.0) or 0.0)
            budget = float(getattr(bio, "budget_scale", 1.0) or 1.0)
            desire = float(getattr(bio, "reply_desire", 1.0) or 1.0)
            phase = str(bio.phase)
        else:
            offset = 0.0
            budget = 1.0
            desire = 1.0
            phase = str(getattr(bio, "phase", "awake_active") if bio else "awake_active")
        if is_group and not is_admin and not is_urgent:
            offset = max(offset, 0.0)
        return {
            "bio_phase": phase,
            "reply_desire": desire,
            "threshold_offset": offset,
            "budget_scale": budget,
            "allostatic_load": float(getattr(snap, "allostatic_load", 0.0) or 0.0),
            "hydration": float(getattr(phys, "hydration", 0.65) or 0.65),
        }

from .core.affect_engine import DIRECTION_ZH, AffectEngine, update_open_loops
from .core.autonomous_loop import AUTONOMOUS_SOURCE_ID, AutonomousController, evaluate_private_repeat_guard
from .core.boundary_cooldown import (
    DEFAULT_COOLDOWN_MINUTES,
    IGNORE_DEFAULT_MINUTES,
    clear_actor_cooldown as _clear_cd_impl,
    extract_reply_target_qq,
    parse_ignore_intent,
    resolve_target_with_gm,
    active_cooldown_actor_ids,
    clear_actor_cooldown,
    extract_qq_from_text,
    is_actor_in_cooldown,
    read_active_cooldowns,
    set_actor_cooldown,
)
from .core.chat_browse import (
    ChatBrowseService,
    ViewChatImagesTool,
    context_supports_vision,
    prepare_image_for_model,
    strip_view_chat_images,
)
from .core.biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState
from .core.config_utils import (
    call_llm_with_safe_fallback,
    cfg_bool,
    cfg_get,
    cfg_int,
    check_llm_budget_allowance,
    get_shared_cooldown_guard,
    is_session_blacklisted,
    normalize_blacklist_entries,
    resolve_extractor_health_strict,
    resolve_extraction_provider_strict,
    resolve_game_provider,
    resolve_gm_provider,
)
from .core.continuity_monitor import ContinuityMonitor, format_duration_zh
from .core.cot_extractor import (
    ExtractorCircuitBreaker,
    collect_turn_evidence,
    local_fallback_appraisal_result,
    run_appraisal_extraction,
)
from .core.gm_advisor import GMAdvisor, GMAdvisorTools
from .core.gm_observer import GMObserver, export_issue_developer_brief
from .core.item_catalog import infer_item_profile_via_gm, match_catalog_profile
from .core.memory_field import MemoryFieldStore
from .core.models import ExtractorHealth, SpaceEvent, SupplyRule, TurnEvidence, make_id
from .core.multimodal_interaction import (
    VisualDedupCache,
    VisualMediaPayload,
    extract_visual_payload,
    record_visual_interaction,
    run_visual_l2_extraction,
    visual_l0_gate,
)
from .core.nl_interaction import (
    InteractionRateLimiter,
    LocalActionRateGuard,
    PlatformIdentity,
    detect_poke_to_self,
    extract_clean_body_and_targets,
    extract_platform_identity,
    handle_mail_item_json,
    handle_percent_command,
    l1_prescreen,
    parse_game_percent_command,
    record_parsed_interaction,
    verify_nl_spatial_action,
)
from .core.projector import Projector, strip_habitat_parts
from .core.quiet_resolver import QuietHoursResolver
from .core.space_gm import SpaceGM
from .core.supply_scheduler import SupplyScheduler, preset_supply_rules
from .core.wardrobe import WARDROBE_BASE_PERSONA_NAME, WardrobeEngine
from .core.crafting import CraftingEngine
from .plugin_api.web_api import HabitatWebApi
from .tools.habitat_tools import SpaceToolsService

PLUGIN_NAME = "astrbot_plugin_inner_habitat"
VERSION = "0.28.3-alpha"
LOG = "[InnerHabitat]"

_URGENT_TASK_KW = (
    "报错",
    "异常",
    "紧急",
    "救命",
    "叫醒",
    "起床",
    "快醒",
    "代码",
    "排查",
    "修复",
    "怎么实现",
    "怎么写",
    "帮我写",
    "帮我改",
    "文件",
    "脚本",
    "详细",
    "教程",
    "bug",
)


_GAME_MOVE_COORD_RE = re.compile(r"^\s*(?:我?(?:下|落|走)在?\s*)?[A-Oa-o]\s*(?:[1-9]|1[0-5])\s*$")
_GAME_TURN_KW = (
    "五子棋",
    "黑白棋",
    "21点",
    "二十一点",
    "摆擂",
    "应战",
    "上桌",
    "抽庄",
    "发牌",
    "要牌",
    "停牌",
    "开牌",
    "提示一步",
    "游戏规则",
)


def _is_game_turn_text(text: str, *, has_active_game: bool) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if any(k in t for k in _GAME_TURN_KW):
        return True
    if has_active_game and (
        bool(_GAME_MOVE_COORD_RE.match(t))
        or t in {"提示", "求助", "认输", "重开", "新局", "再来一局", "要", "停", "不抓"}
    ):
        return True
    return False


def _is_emergency_or_task(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if t.startswith("/"):
        return True
    low = t.lower()
    return any(kw in low for kw in _URGENT_TASK_KW)


def _optional_filter_hook(name: str, **kwargs: Any):
    hook = getattr(filter, name, None)
    if callable(hook):
        return hook(**kwargs)

    def decorator(func):
        return func

    return decorator


class InnerHabitatPlugin(Star):
    """AstrBot 内生情感与虚拟生活空间插件（M0+M1+M2+M3 完整闭环）。"""

    def __init__(self, context: Context, config: Any | None = None) -> None:
        super().__init__(context)
        self._config = config if config is not None else {}
        self._store: MemoryFieldStore | None = None
        self._space_gm: SpaceGM | None = None
        self._projector: Projector | None = None
        self._tools_svc: SpaceToolsService | None = None
        self._rate_limiter: InteractionRateLimiter | None = None
        self._quiet_resolver: QuietHoursResolver | None = None
        self._autonomous: AutonomousController | None = None
        self._chat_browse: ChatBrowseService | None = None
        self._web_api: HabitatWebApi | None = None
        self._visual_dedup = VisualDedupCache(ttl_sec=600.0, max_size=256)
        self._supply_scheduler: SupplyScheduler | None = None
        self._version = VERSION
        self._extractor_health: ExtractorHealth | None = None
        self._game_health: ExtractorHealth | None = None
        self._gm_health: ExtractorHealth | None = None
        self._last_ext_retry_ts: float = 0.0
        self._continuity = ContinuityMonitor()
        self._hooked_napcat_bots: set[int] = set()
        self._breaker = ExtractorCircuitBreaker(failure_threshold=3, cooldown_sec=600.0)
        self._data_dir: Path | None = None
        self._inject_override: bool | None = None
        self._auto_override: bool | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._eval_sem: asyncio.Semaphore | None = None
        self._shutting_down = False
        self._initialized = False
        self._quiet_bridge = _QuietStatusBridge()
        self._special_days_bridge = _SpecialDaysBridge()
        self._image_gen_bridge = _ImageGenBridge()
        logger.info(f"{LOG} 插件 v{VERSION} 已实例化")

    async def initialize(self) -> None:
        self._shutting_down = False
        self._ensure_ready()
        provide_services(self.context, (HabitatStateService, _HabitatStateServiceImpl(self)))
        attach_component(self.context, self._quiet_bridge)
        attach_component(self.context, self._special_days_bridge)
        attach_component(self.context, self._image_gen_bridge)
        if self._web_api is None:
            self._web_api = HabitatWebApi(self, PLUGIN_NAME)
        self._web_api.register()
        self._attach_napcat_passive_hooks()
        if self._autonomous is not None:
            self._autonomous.start_clock()
            # Initial non-blocking NapCat probe right after startup
            try:
                if cfg_bool(self._config, "presence_monitor_enabled", True):
                    p = await self._continuity.probe_napcat_platform(self.context)
                    self._continuity.protocol_snap = p
            except Exception:
                pass
        if self._extractor_health is not None:
            h = self._extractor_health
            if h.available and not h.warning:
                logger.info(
                    f"{LOG} v{VERSION} 就绪 | data={self._data_dir} | "
                    f"space={self._space_gm.root if self._space_gm else '?'} | "
                    f"extractor={h.provider_id} ({h.source}) | auto={self._is_auto_enabled()}"
                )
            elif h.available:
                logger.warning(
                    f"{LOG} v{VERSION} 就绪（辅助模型走回退链）| extractor={h.provider_id} | {h.warning}"
                )
            else:
                all_p = []
                try:
                    g_p = getattr(self.context, "get_all_providers", None)
                    all_p = list(g_p() or []) if callable(g_p) else []
                except Exception:
                    all_p = []
                if not all_p:
                    logger.info(f"{LOG} v{VERSION} 等待 AstrBot 模型就绪后将自动恢复辅助评估器")
                else:
                    logger.warning(f"{LOG} v{VERSION} 启动自检降级：{h.warning}")

    async def terminate(self) -> None:
        self._shutting_down = True
        if self._web_api is not None:
            self._web_api.unregister()
        if self._autonomous is not None:
            await self._autonomous.stop_clock()
        pending = list(self._bg_tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._bg_tasks.clear()
        if self._store is not None:
            ContinuityMonitor.record_clean_shutdown(self._store)
            self._store.close()
            self._store = None
        self._initialized = False
        logger.info(f"{LOG} 插件 v{VERSION} 已清理并关闭存储")

    @staticmethod
    def _display_user_text_for_appraisal(event: Any) -> str:
        """Return user's text for post-hoc appraisal, marking [图片]/[表情] so LLM knows image-only turns were sent."""
        txt = str(getattr(event, "message_str", "") or "").strip()
        msg_obj = getattr(event, "message_obj", None)
        chain = getattr(msg_obj, "message", None) if msg_obj is not None else None
        tags: list[str] = []
        has_img = False
        has_face = False
        if isinstance(chain, list):
            for comp in chain:
                cn = type(comp).__name__.lower()
                if "image" in cn:
                    has_img = True
                elif "face" in cn or "marketface" in cn:
                    has_face = True
        if has_img and "[图片]" not in txt:
            tags.append("[图片]")
        if has_face and "[表情" not in txt:
            tags.append("[表情]")
        extra = " ".join(tags)
        out = f"{txt} {extra}".strip() if txt else (extra or "（空）")
        return out

    def _resolve_data_dir(self) -> Path:
        try:
            return Path(StarTools.get_data_dir(PLUGIN_NAME))
        except Exception:
            try:
                from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

                p = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
                p.mkdir(parents=True, exist_ok=True)
                return p
            except Exception:
                p = Path(__file__).resolve().parent / "_fallback_data"
                p.mkdir(parents=True, exist_ok=True)
                return p

    def _resolve_livingmemory_db(self) -> Path | None:
        try:
            lm_dir = self._data_dir.parent / "astrbot_plugin_livingmemory" if self._data_dir else None
            if lm_dir is not None:
                cand = lm_dir / "livingmemory.db"
                if cand.is_file():
                    return cand
        except Exception:
            pass
        return None

    def _resolve_astrbot_data_dir(self) -> Path | None:
        if self._data_dir is None:
            return None
        try:
            cand = self._data_dir.parent.parent
            if cand.is_dir():
                return cand
        except Exception:
            pass
        return None

    def _ensure_ready(self) -> None:
        if self._initialized and self._store is not None and self._space_gm is not None:
            return
        self._data_dir = self._resolve_data_dir()
        self._store = MemoryFieldStore(self._data_dir / "habitat.db")
        raw_space = str(cfg_get(self._config, "space_root", "") or "").strip()
        space_root = Path(raw_space) if raw_space else (self._data_dir / "space")
        self._space_gm = SpaceGM(space_root, self._store)
        self._space_gm.ensure_dirs_and_agent_files()

        # Reconcile whole-host hibernation gap BEFORE overwriting last_alive_at
        if cfg_bool(self._config, "presence_monitor_enabled", True):
            hib_win = ContinuityMonitor.reconcile_startup_hibernation(
                self._store,
                min_gap_sec=float(max(30, cfg_int(self._config, "hibernation_min_gap_seconds", 180))),
                surface_hours=float(max(1, cfg_int(self._config, "blackout_surface_hours", 2))),
            )
            if hib_win is not None:
                logger.info(
                    f"{LOG} 检测到整机休眠后苏醒 | {hib_win.note} | id={hib_win.window_id}"
                )
                if hib_win.duration_sec >= 600.0:
                    self._space_gm.append_timeline_event(
                        SpaceEvent(
                            event_id=hib_win.window_id,
                            ts=hib_win.ended_at or time.time(),
                            kind="self",
                            actor_id="self",
                            actor_name="星澜",
                            source_umo="space:hibernation",
                            trust_tier="self",
                            item_key="hibernation_resume",
                            display_name=f"休眠苏醒({format_duration_zh(hib_win.duration_sec)})",
                            payload={"raw_text": hib_win.note, "sub_reason": hib_win.sub_reason},
                            idempotency_key=f"hib:{hib_win.window_id}",
                        )
                    )
        else:
            ContinuityMonitor.record_alive_pulse(self._store)

        self._space_gm.rebuild_projections()
        self._projector = Projector(
            self._store,
            max_chars=cfg_int(self._config, "max_inject_chars", 680),
            inject_minimal_when_neutral=cfg_bool(
                self._config, "inject_minimal_when_neutral", False
            ),
        )
        self._tools_svc = SpaceToolsService(
            self._store,
            self._space_gm,
            livingmemory_db_path=self._resolve_livingmemory_db(),
            config_getter=lambda k, d: cfg_get(self._config, k, d),
        )
        self._rate_limiter = InteractionRateLimiter(
            cooldown_sec=cfg_int(self._config, "nl_cooldown_seconds", 60),
            group_hourly_limit=cfg_int(self._config, "nl_group_hourly_limit", 30),
        )
        self._extractor_health = resolve_extractor_health_strict(self.context, self._config)
        get_shared_cooldown_guard().bind_store(self._store, "provider_cooldowns_json")
        self._store.guard_config = dict(self._config) if isinstance(self._config, dict) else {}
        self._game_health = resolve_game_provider(self.context, self._config)
        self._gm_health = resolve_gm_provider(self.context, self._config, self._extractor_health)
        self._quiet_resolver = QuietHoursResolver(
            context=self.context,
            astrbot_data_dir=self._resolve_astrbot_data_dir(),
        )
        self._chat_browse = ChatBrowseService(
            store=self._store,
            config=self._config,
            quiet_resolver=self._quiet_resolver,
        )
        self._autonomous = AutonomousController(
            context=self.context,
            config=self._config,
            store=self._store,
            space_gm=self._space_gm,
            quiet_resolver=self._quiet_resolver,
            livingmemory_db_path=self._resolve_livingmemory_db(),
            extractor_health=self._extractor_health,
            continuity=self._continuity,
            gm_patrol_cb=self._scheduled_gm_patrol,
            chat_browse=self._chat_browse,
        )
        if self._eval_sem is None:
            self._eval_sem = asyncio.Semaphore(2)
        self._initialized = True

    def _attach_napcat_passive_hooks(self) -> None:
        """Passively listen to OneBot v11 meta_events (heartbeat / lifecycle) on aiocqhttp bot."""
        try:
            pm = getattr(self.context, "platform_manager", None)
            if pm is None or not callable(getattr(pm, "get_insts", None)):
                return
            for inst in pm.get_insts() or []:
                meta = inst.meta() if callable(getattr(inst, "meta", None)) else None
                m_name = str(getattr(meta, "name", "") or "").lower()
                m_id = str(getattr(meta, "id", "") or "").lower()
                if m_name != "aiocqhttp" and "napcat" not in m_id:
                    continue
                bot = getattr(inst, "bot", None)
                if bot is None or id(bot) in self._hooked_napcat_bots:
                    continue
                on_meta = getattr(bot, "on_meta_event", None)
                if callable(on_meta):
                    self._hooked_napcat_bots.add(id(bot))

                    @on_meta("heartbeat")
                    async def _on_hb(ev: Any) -> None:
                        st = ev.get("status") if isinstance(ev, dict) else {}
                        on_flag = st.get("online") if isinstance(st, dict) else None
                        good_flag = st.get("good") if isinstance(st, dict) else None
                        eff = False if (on_flag is False or good_flag is False) else True
                        self._continuity.notify_passive_heartbeat(qq_online=eff)

                    @on_meta("lifecycle")
                    async def _on_lc(ev: Any) -> None:
                        sub = str(ev.get("sub_type") or "") if isinstance(ev, dict) else ""
                        if sub == "connect":
                            self._continuity.notify_passive_heartbeat(qq_online=True)
        except Exception:
            logger.debug(f"{LOG} 挂载 NapCat meta_event 监听跳过", exc_info=True)

    def _save_cfg_value(self, key: str, value: Any) -> None:
        if isinstance(self._config, dict):
            self._config[key] = value
        else:
            try:
                self._config[key] = value
            except Exception:
                setattr(self._config, key, value)
        saver = getattr(self._config, "save_config", None)
        if callable(saver):
            try:
                saver()
            except Exception:
                logger.warning(f"{LOG} 保存配置 {key} 失败", exc_info=True)

    def _save_cfg_flag(self, key: str, value: bool) -> None:
        self._save_cfg_value(key, value)

    def _is_blacklisted(self, *, umo: str = "", group_id: str = "", actor_id: str = "") -> bool:
        return is_session_blacklisted(
            self._config, umo=umo, group_id=group_id, actor_id=actor_id
        )

    def _is_blacklisted_event(self, event: AstrMessageEvent) -> bool:
        if getattr(event, "source_id", "") == AUTONOMOUS_SOURCE_ID:
            return False
        ident = extract_platform_identity(event)
        return self._is_blacklisted(
            umo=ident.source_umo, group_id=ident.group_id, actor_id=ident.actor_id
        )

    def _refresh_extractor_health(self, *, force: bool = False) -> ExtractorHealth:
        if (
            not force
            and self._extractor_health is not None
            and self._extractor_health.available
        ):
            return self._extractor_health
        now_ts = time.time()
        if (
            not force
            and self._extractor_health is not None
            and (now_ts - self._last_ext_retry_ts) < 10.0
        ):
            return self._extractor_health
        self._last_ext_retry_ts = now_ts
        prev_ok = bool(self._extractor_health and self._extractor_health.available)
        h = resolve_extractor_health_strict(self.context, self._config)
        self._extractor_health = h
        if h.available:
            self._game_health = resolve_game_provider(self.context, self._config)
            self._gm_health = resolve_gm_provider(self.context, self._config, h)
            if self._autonomous is not None:
                self._autonomous.extractor_health = h
            if not prev_ok:
                logger.info(
                    f"{LOG} 辅助评估器已完成就绪恢复 | provider={h.provider_id} ({h.source})"
                )
        return h

    def _refresh_game_provider(self) -> ExtractorHealth:
        self._game_health = resolve_game_provider(self.context, self._config)
        return self._game_health

    def _refresh_gm_provider(self) -> ExtractorHealth:
        gm_h = resolve_gm_provider(self.context, self._config, self._extractor_health)
        # Never let GM LLM silently borrow host fallback chain when allow_host_model_for_extraction=False:
        # it may only call explicit gm_provider_id or an allowed explicit extractor model.
        explicit_gm = str(cfg_get(self._config, "gm_provider_id", "") or "").strip()
        if not explicit_gm and gm_h.available and not cfg_bool(self._config, "allow_host_model_for_extraction", False):
            if self._extractor_health is None or not self._extractor_health.available or gm_h.provider_id != self._extractor_health.provider_id:
                gm_h = ExtractorHealth(
                    available=False,
                    source="blocked_host_fallback",
                    provider_id="",
                    warning="未显式配置 gm_provider_id / extractor_provider_id，已阻止 GM 借用宿主模型",
                )
        self._gm_health = gm_h
        return self._gm_health

    def _gm_log_path(self) -> Path | None:
        dd = self._resolve_astrbot_data_dir()
        if dd is None:
            return None
        cand = dd / "logs" / "astrbot.log"
        return cand if cand.is_file() else None

    def _gm_obs_md_path(self) -> Path | None:
        if self._data_dir is None:
            return None
        return self._data_dir / "GM运行观察.md"

    def _build_gm_tools_svc(self) -> GMAdvisorTools:
        assert self._store is not None
        return GMAdvisorTools(
            plugin_root=Path(__file__).resolve().parent,
            store=self._store,
            config=self._config,
            space_gm=self._space_gm,
            extractor_health=self._extractor_health,
            gm_health=self._gm_health or self._refresh_gm_provider(),
            breaker_status=self._breaker.status_dict(),
            protocol_status=self._continuity.protocol_snap.to_dict(),
            log_path=self._gm_log_path(),
            version=VERSION,
        )

    async def run_gm_patrol_now(self, *, trigger_kind: str = "manual", force_llm: bool = False, now: float | None = None) -> dict[str, Any]:
        self._ensure_ready()
        assert self._store is not None
        if force_llm and trigger_kind == "manual":
            now_f = float(now if now is not None else time.time())
            last_f = float(self._store.get_runtime_meta("last_manual_gm_llm_patrol_ts", "0") or 0.0)
            if now_f - last_f < 60.0:
                return {
                    "obs_id": "cooldown_skipped",
                    "trigger_kind": trigger_kind,
                    "health_level": "cached_cooldown",
                    "llm_analyzed": False,
                    "new_issue_ids": [],
                    "highlights": [],
                    "summary_md": "刚刚已经做过一次手动 GM LLM 巡检（冷却 60 秒），请稍后再试。",
                    "cooldown_skipped": True,
                    "llm_skip_reason": "force_cooldown",
                }
            self._store.set_runtime_meta("last_manual_gm_llm_patrol_ts", str(now_f))
        gm_h = self._refresh_gm_provider()
        if force_llm and not (gm_h and gm_h.available):
            force_llm = False
        return await GMObserver.run_patrol(
            self._store,
            self._config,
            context=self.context,
            gm_health=gm_h,
            extractor_health=self._extractor_health,
            breaker_status=self._breaker.status_dict(),
            protocol_status=self._continuity.protocol_snap.to_dict(),
            log_path=self._gm_log_path(),
            obs_md_path=self._gm_obs_md_path(),
            trigger_kind=trigger_kind,
            force_llm=force_llm,
            allow_llm_summary=cfg_bool(self._config, "gm_auto_llm_summary", False) if not force_llm else True,
            now=now,
        )

    async def _scheduled_gm_patrol(self, *, now: float | None = None) -> None:
        if self._store is None or not cfg_bool(self._config, "gm_patrol_enabled", True):
            return
        now_ts = float(now if now is not None else time.time())
        from datetime import datetime as _dt
        cur_dt = _dt.fromtimestamp(now_ts)
        patrol_hr = cfg_int(self._config, "gm_patrol_hour", 23) % 24
        today_str = cur_dt.strftime("%Y-%m-%d")
        last_daily = self._store.get_runtime_meta("last_gm_daily_date", "")
        last_patrol_ts = float(self._store.get_runtime_meta("last_gm_patrol_ts", "0") or 0)

        if last_daily != today_str and cur_dt.hour >= patrol_hr:
            await self.run_gm_patrol_now(trigger_kind="daily", force_llm=False, now=now_ts)
            return
        if (now_ts - last_patrol_ts) >= 3600.0:
            await self.run_gm_patrol_now(trigger_kind="anomaly", force_llm=False, now=now_ts)

    async def _pick_xinglan_gomoku_move(
        self,
        *,
        umo: str,
        player_move: str,
    ) -> str:
        """When playing `vs_xinglan` Gomoku, let the lightweight game model pick one move from top tactical spots."""
        if not cfg_bool(self._config, "game_use_light_model", True):
            return ""
        if not cfg_bool(self._config, "game_gomoku_llm_on_percent", True):
            return ""
        if self._game_health is None or not self._game_health.available:
            return ""
        llm_fn = getattr(self.context, "llm_generate", None)
        if not callable(llm_fn) or self._store is None:
            return ""
        sess = self._store.get_game_session(umo, "gomoku")
        if sess is None or str((sess.state or {}).get("mode") or "") != "vs_xinglan":
            return ""
        from .core.game_corner import GameCornerEngine

        cands = GameCornerEngine.gomoku_top_candidates(sess.state.get("board") or [], limit=6)
        if not cands:
            return ""
        try:
            snap = self._store.get_committed_snapshot()
            mood = (snap.mood_summary_text or "平稳").strip()
            prompt = (
                f"你在和朋友下五子棋（你执蓝紫后手，心情：{mood}），对方刚下了 {player_move}。\n"
                f"候选高价值空位：{', '.join(cands)}。\n"
                "只输出你决定落的这一个坐标（例如 F8），不要多余文字。"
            )
            cd_map = getattr(self, "_game_llm_cd", None)
            if cd_map is None:
                cd_map = self._game_llm_cd = {}
            cd_key = f"gomoku:{umo}"
            now_cd = time.time()
            if now_cd - float(cd_map.get(cd_key, 0.0)) < 60.0:
                return ""
            cd_map[cd_key] = now_cd
            resp = await asyncio.wait_for(
                call_llm_with_safe_fallback(
                    self.context,
                    chat_provider_id=self._game_health.provider_id,
                    prompt=prompt,
                    forbid_host_default_fallback=True,
                    cooldown_guard=get_shared_cooldown_guard(),
                ),
                timeout=1.8,
            )
            txt = str(getattr(resp, "completion_text", "") or "").strip().upper()
            m = re.search(r"\b([A-O](?:1[0-5]|[1-9]))\b", txt)
            if m and m.group(1) in cands:
                return m.group(1)
        except Exception:
            pass
        return ""

    async def _generate_light_game_commentary(
        self,
        *,
        base_msg: str,
        game_type: str,
        actor_name: str,
    ) -> str:
        """Use the independent lightweight game model for a snappy 1-sentence mood-aware comment."""
        if not cfg_bool(self._config, "game_use_light_model", True):
            return base_msg
        if not cfg_bool(self._config, "game_llm_commentary_on_percent", True):
            return base_msg
        if self._game_health is None or not self._game_health.available:
            return base_msg
        llm_fn = getattr(self.context, "llm_generate", None)
        if not callable(llm_fn):
            return base_msg
        try:
            assert self._store is not None
            snap = self._store.get_committed_snapshot()
            mood = (snap.mood_summary_text or "平常心情").strip()
            prompt = (
                f"你现在是星澜（心情：{mood}），正和「{actor_name}」在游戏角玩 {game_type}。\n"
                f"刚发生的棋牌结算/落子结果：{base_msg}\n"
                "请用第一人称口吻回一句自然鲜活的话（<=32字，带点此刻心情或吐槽），不要重复多余格式。"
            )
            cd_map = getattr(self, "_game_llm_cd", None)
            if cd_map is None:
                cd_map = self._game_llm_cd = {}
            cd_key = f"comm:{game_type}:{actor_name}"
            now_cd = time.time()
            if now_cd - float(cd_map.get(cd_key, 0.0)) < 60.0:
                return base_msg
            cd_map[cd_key] = now_cd
            resp = await asyncio.wait_for(
                call_llm_with_safe_fallback(
                    self.context,
                    chat_provider_id=self._game_health.provider_id,
                    prompt=prompt,
                    forbid_host_default_fallback=True,
                    cooldown_guard=get_shared_cooldown_guard(),
                ),
                timeout=2.2,
            )
            txt = str(getattr(resp, "completion_text", "") or "").strip()
            if txt and len(txt) <= 120:
                return f"{base_msg}\n星澜：{txt}"
        except Exception:
            pass
        return base_msg

    def _is_inject_enabled(self) -> bool:
        if self._inject_override is not None:
            return self._inject_override
        return cfg_bool(self._config, "inject_enabled", True)

    def _set_inject_enabled(self, enabled: bool) -> None:
        self._inject_override = enabled
        self._save_cfg_flag("inject_enabled", enabled)

    def _is_auto_enabled(self) -> bool:
        if self._auto_override is not None:
            return self._auto_override
        return cfg_bool(self._config, "autonomous_enabled", False)

    def _set_auto_enabled(self, enabled: bool) -> None:
        self._auto_override = enabled
        self._save_cfg_flag("autonomous_enabled", enabled)

    @staticmethod
    def _actor_from_event(event: AstrMessageEvent) -> tuple[str, str, bool]:
        ident = extract_platform_identity(event)
        return ident.actor_id, ident.actor_name, ident.is_group

    @staticmethod
    def _is_poke_to_self(event: AstrMessageEvent) -> bool:
        return detect_poke_to_self(event)

    def _biorhythm_params(self) -> BiorhythmParams:
        return BiorhythmParams(
            sleep_start_hour=float(cfg_int(self._config, "sleep_start_hour", 0) % 24),
            sleep_end_hour=float(cfg_int(self._config, "sleep_end_hour", 6) % 24),
        )

    def _is_curfew_active(self, now: float) -> bool:
        if self._quiet_resolver is None:
            return False
        try:
            q = self._quiet_resolver.resolve_target(
                target_umo="napcat:FriendMessage:__circadian_probe__",
                caller_actor_id="__circadian_probe__",
                now=now,
            )
            return bool(q.is_nocturnal_curfew)
        except Exception:
            return False

    def _advance_biorhythm_now(
        self,
        *,
        chat_turn_occurred: bool = False,
        turn_intensity: float = 1.0,
        is_emergency_or_task: bool = False,
        now: float | None = None,
    ) -> BiorhythmState | None:
        if self._store is None or not cfg_bool(self._config, "biorhythm_enabled", True):
            return None
        now_ts = float(now if now is not None else time.time())
        return self._store.advance_biorhythm(
            now=now_ts,
            curfew_active=self._is_curfew_active(now_ts),
            params=self._biorhythm_params(),
            chat_turn_occurred=chat_turn_occurred,
            turn_intensity=turn_intensity,
            is_emergency_or_task=is_emergency_or_task,
        )

    def _should_extract_turn(self, ev: TurnEvidence) -> bool:
        if ev.is_autonomous and not cfg_bool(self._config, "evaluate_autonomous_turns", False):
            return False
        mode = str(cfg_get(self._config, "extraction_mode", "significant_only") or "significant_only")
        if mode == "every_n_turns":
            n = max(1, cfg_int(self._config, "extraction_every_n", 1))
            return (ev.turn_seq % n) == 0
        if mode == "significant_only":
            return bool(
                ev.cot_window_text
                or ev.kept_silent
                or ev.tool_calls
                or len(ev.user_text or "") >= 12
            )
        return True

    def _track_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    @_optional_filter_hook("on_plugin_loaded")
    async def on_all_plugins_loaded(self, *_args: Any, **_kwargs: Any) -> None:
        if self._shutting_down or not self._initialized:
            return
        self._refresh_extractor_health(force=True)
        self._attach_napcat_passive_hooks()
        self._track_task(self._sync_weather_if_needed(force=True))

    async def _sync_weather_if_needed(self, *, force: bool = False) -> Any:
        if self._shutting_down or self._store is None or self._space_gm is None:
            return None
        w_mode = str(cfg_get(self._config, "weather_mode", "auto") or "auto")
        w_city = str(cfg_get(self._config, "weather_city", "") or "").strip()
        w_lat = float(cfg_get(self._config, "weather_lat", 0.0) or 0.0)
        w_lon = float(cfg_get(self._config, "weather_lon", 0.0) or 0.0)
        if w_mode == "pure_sim" or (not w_city and w_lat == 0.0 and w_lon == 0.0):
            return None
        now_ts = time.time()
        last_w_ts = float(self._store.get_runtime_meta("last_open_meteo_ts", "0") or 0.0)
        last_q_city = self._store.get_runtime_meta("last_weather_query_city", "")
        if not force and last_q_city == w_city and (now_ts - last_w_ts) < 900.0:
            return None
        try:
            from .core.weather_engine import fetch_open_meteo_weather

            ws, new_geo, msg_w = await fetch_open_meteo_weather(
                city=w_city,
                lat=w_lat,
                lon=w_lon,
                geo_cache=self._store.get_weather_geo_cache(),
                now=now_ts,
            )
            if ws is not None:
                self._store.save_weather_cache(ws, new_geo)
                self._store.set_runtime_meta("last_open_meteo_ts", str(int(now_ts)))
                self._store.set_runtime_meta("last_weather_query_city", w_city)
                self._store.advance_home_state(now=now_ts, weather_snap=ws, config=self._config)
                self._space_gm.rebuild_projections(now=now_ts)
                if cfg_bool(self._config, "debug_log", True):
                    logger.info(
                        f"{LOG} 实时天气已同步 | {ws.city_label} {ws.temp_c}°C {ws.weather_label} ({ws.weather_kind})"
                    )
                return ws
            logger.debug(f"{LOG} Open-Meteo 同步未返回新快照: {msg_w}")
        except Exception as exc:
            logger.debug(f"{LOG} Open-Meteo 天气同步跳过: {exc}")
        return None

    def _get_action_guard(self) -> LocalActionRateGuard:
        if getattr(self, "_local_action_guard", None) is None:
            raw = self._store.get_runtime_meta("local_action_rate_guard_json", "{}") if self._store is not None else "{}"
            self._local_action_guard = LocalActionRateGuard.from_dict(raw, hourly_cap=20)
        return self._local_action_guard

    async def _acquire_l2_llm_slot(self, lguard: Any, actor_id: str, scope_key: str, *, hourly_cap: int, max_wait_sec: float = 4.5) -> tuple[bool, str]:
        """Effect-first L2 slot acquisition: wait briefly in queue for an in-flight action on same actor/scope
        instead of dropping a genuine consecutive gift/feed on the floor."""
        deadline = time.monotonic() + max(0.1, float(max_wait_sec))
        while True:
            ok_go, why_no = lguard.try_begin_llm(
                actor_id, scope_key, now=time.time(), hourly_cap=hourly_cap
            )
            if ok_go:
                self._save_action_guard()
                return True, why_no
            if why_no != "inflight_busy" or time.monotonic() >= deadline:
                return False, why_no
            await asyncio.sleep(0.25)

    def _save_action_guard(self) -> None:
        if self._store is not None and getattr(self, "_local_action_guard", None) is not None:
            self._store.set_runtime_meta(
                "local_action_rate_guard_json",
                json.dumps(self._local_action_guard.to_dict(), ensure_ascii=False),
            )

    async def _run_nl_verification(
        self,
        *,
        clean_text: str,
        identity: PlatformIdentity,
    ) -> bool:
        if self._shutting_down or self._space_gm is None or self._rate_limiter is None:
            return False
        self._refresh_extractor_health()
        if self._extractor_health is None or not self._extractor_health.available:
            return False
        # Rate limit & single-flight budget reserved BEFORE calling LLM (admin not exempt by default)
        ok_rate, _ = self._rate_limiter.check_and_consume(
            actor_id=identity.actor_id,
            source_umo=identity.source_umo,
            is_group=identity.is_group,
            is_admin=identity.is_admin,
        )
        if not ok_rate:
            return False
        lguard = self._get_action_guard()
        scope_key = identity.source_umo or (f"group:{identity.group_id}" if identity.is_group else f"private:{identity.actor_id}")
        ok_go, why_no = await self._acquire_l2_llm_slot(
            lguard, identity.actor_id, scope_key,
            hourly_cap=cfg_int(self._config, "nl_llm_hourly_cap", 300),
            max_wait_sec=4.5,
        )
        if not ok_go:
            if cfg_bool(self._config, "debug_log", True):
                logger.debug(f"{LOG} NL L2 在飞闸/小时预算拦截 | {why_no} actor={identity.actor_id}")
            return False
        llm_consumed = True
        try:
            res = await verify_nl_spatial_action(
                self.context,
                self._extractor_health,
                clean_text=clean_text,
                identity=identity,
                max_provider_attempts=2,
                cooldown_guard=get_shared_cooldown_guard(),
            )
            llm_consumed = not res.reason.startswith(("l2_error:", "extractor_unavailable")) and (
                "provider_in_cooldown" not in res.reason and "ProviderCooldownError" not in res.reason
            )
        except asyncio.CancelledError:
            lguard.end_llm(identity.actor_id, scope_key, success_or_consume=False)
            self._save_action_guard()
            raise
        except Exception:
            lguard.end_llm(identity.actor_id, scope_key, success_or_consume=False)
            self._save_action_guard()
            return False
        lguard.end_llm(identity.actor_id, scope_key, success_or_consume=llm_consumed)
        self._save_action_guard()
        try:
            threshold = float(cfg_get(self._config, "nl_confidence_threshold", 0.80) or 0.80)
        except (TypeError, ValueError):
            threshold = 0.80
        if not res.accepted or res.confidence < threshold:
            if cfg_bool(self._config, "debug_log", True):
                logger.info(
                    f"{LOG} 自然语言 L2 未确认投递 | actor={identity.actor_name}({identity.actor_id}) "
                    f"reason={res.reason} conf={res.confidence:.2f} text={clean_text[:40]!r}"
                )
            return False

        created, eid = record_parsed_interaction(
            self._space_gm,
            identity=identity,
            act_kind=res.act_kind,
            display_name=res.display_name,
            item_key=res.item_key,
            raw_text=clean_text,
            physical_props=res.physical_props,
            affordances=res.affordances,
            physiology_hint=res.physiology_hint,
            source_channel="nl",
        )
        if created and cfg_bool(self._config, "debug_log", True):
            logger.info(
                f"{LOG} 自然语言空间互动入账 | eid={eid} kind={res.act_kind} "
                f"item={res.display_name} actor={identity.actor_name}({identity.actor_id}) conf={res.confidence:.2f}"
            )
        if created and res.act_kind in {"feed", "mail"}:
            self._track_task(
                self._ensure_item_catalog_profile(
                    res.display_name, act_kind=res.act_kind, physical_props=res.physical_props
                )
            )
        return created

    def _log_profile_review_notice(self, level: str, dedupe_key: str, msg: str, cooldown_sec: float = 600.0) -> None:
        cache = getattr(self, "_profile_review_notice_cache", None)
        if cache is None:
            cache = self._profile_review_notice_cache = {}
        now_ts = time.time()
        if now_ts - float(cache.get(dedupe_key, 0.0) or 0.0) < cooldown_sec:
            return
        if len(cache) > 256:
            for k in list(cache.keys()):
                if now_ts - float(cache.get(k, 0.0) or 0.0) > 2 * 86400.0:
                    cache.pop(k, None)
        cache[dedupe_key] = now_ts
        if level == "warning":
            logger.warning(msg)
        else:
            logger.info(msg)

    async def _ensure_item_catalog_profile(
        self,
        item_name: str,
        *,
        act_kind: str = "feed",
        physical_props: dict[str, Any] | None = None,
    ) -> None:
        clean_item_name = re.sub(r"\s+", " ", str(item_name or "")).strip()[:32]
        if self._shutting_down or self._store is None or not clean_item_name:
            return
        if not cfg_bool(self._config, "item_profile_llm_enabled", True):
            self._log_profile_review_notice(
                "info", f"disabled:{clean_item_name}",
                f"{LOG} 跳过 GM 物性审查 | name={clean_item_name} reason=item_profile_llm_disabled",
            )
            return

        props_l = physical_props if isinstance(physical_props, dict) else {}
        ep = props_l.get("item_profile")
        if isinstance(ep, dict) and str(ep.get("source") or "") in {"component_pack", "gm_inferred", "admin_edited"}:
            self._log_profile_review_notice(
                "info", f"emb:{clean_item_name}:{ep.get('source')}",
                f"{LOG} 跳过 GM 物性审查（已有权威内嵌/组件物性卡）| name={clean_item_name} source={ep.get('source')}",
            )
            return

        # New component datapack items already carry calibrated PK/pharma cards: never burn GM LLM to re-guess them
        try:
            from .core.item_components import find_datapack_item_by_name

            dp_hit = find_datapack_item_by_name(clean_item_name)
            if dp_hit is not None and any(
                dp_hit.default_components.get(k) is not None for k in ("ihh:food", "ihh:pharma", "ihh:brew")
            ):
                self._log_profile_review_notice(
                    "info", f"dp:{clean_item_name}",
                    f"{LOG} 跳过 GM 物性审查（已有数据包组件物性卡）| name={clean_item_name} item_def_id={dp_hit.item_id}",
                )
                return
        except Exception:
            pass

        try:
            catalog = self._store.list_item_catalog()
            hit = match_catalog_profile(clean_item_name, catalog)
            if hit is not None:
                self._log_profile_review_notice(
                    "info", f"incat:{clean_item_name}:{hit.item_key}",
                    f"{LOG} 跳过 GM 物性审查（物性词典已收录）| name={clean_item_name} hit_key={hit.item_key} src={hit.source}",
                )
                return
        except Exception as exc_c:
            self._log_profile_review_notice(
                "warning", f"cat_err:{clean_item_name}",
                f"{LOG} GM 物性审查词典查询异常 | name={clean_item_name} err={type(exc_c).__name__}:{str(exc_c)[:80]}",
            )
            return

        inflight = getattr(self, "_profile_review_inflight", None)
        if inflight is None:
            inflight = self._profile_review_inflight = set()
        if clean_item_name in inflight:
            self._log_profile_review_notice(
                "info", f"inflight:{clean_item_name}",
                f"{LOG} 跳过 GM 物性审查（同名正在审查中）| name={clean_item_name}",
            )
            return

        gm_h = self._refresh_gm_provider()
        if gm_h is None or not gm_h.available or not gm_h.provider_id:
            self._log_profile_review_notice(
                "info", f"noprov:{clean_item_name}",
                f"{LOG} 跳过 GM 物性审查（GM 模型未就绪）| name={clean_item_name} warning={getattr(gm_h, 'warning', '')}",
            )
            return

        inflight.add(clean_item_name)
        try:
            prof = await infer_item_profile_via_gm(
                self.context,
                gm_h,
                clean_item_name,
                act_kind=act_kind,
                physical_props=physical_props,
            )
            if prof is None or str(prof.source or "") != "gm_inferred":
                reason_txt = str(getattr(prof, "gm_reasoning", "") or "local_heuristic_fallback")
                is_rule_skip = reason_txt.startswith("规则跳过") or "违禁" in reason_txt
                self._log_profile_review_notice(
                    "info" if is_rule_skip else "warning",
                    f"notgm:{clean_item_name}:{reason_txt[:24]}",
                    f"{LOG} GM 物性审查{'本地规则跳过' if is_rule_skip else '未产出有效模型卡（未写入词典，保留兜底）'} | "
                    f"name={clean_item_name} provider={gm_h.provider_id} reason={reason_txt}",
                    cooldown_sec=600.0,
                )
                return
            self._store.upsert_item_profile(prof)
            logger.info(
                f"{LOG} GM 物性审查已收录进词典 | name={clean_item_name} key={prof.item_key} "
                f"provider={gm_h.provider_id} satiety={float(prof.phys_effects.get('satiety', 0.0) or 0.0):.2f}"
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log_profile_review_notice(
                "warning", f"exc:{clean_item_name}:{type(exc).__name__}",
                f"{LOG} GM 物性审查异常 | name={clean_item_name} err={type(exc).__name__}: {str(exc)[:120]}",
                cooldown_sec=600.0,
            )
        finally:
            inflight.discard(clean_item_name)

    async def _run_visual_verification(
        self,
        *,
        payload: VisualMediaPayload,
        clean_text: str,
        identity: PlatformIdentity,
        at_bot: bool,
    ) -> bool:
        if self._shutting_down or self._space_gm is None or self._rate_limiter is None:
            return False
        self._refresh_extractor_health()
        if self._extractor_health is None:
            return False
        ok_rate, _ = self._rate_limiter.check_and_consume(
            actor_id=identity.actor_id,
            source_umo=identity.source_umo,
            is_group=identity.is_group,
            is_admin=identity.is_admin,
        )
        if not ok_rate:
            return False
        lguard = self._get_action_guard()
        scope_key = identity.source_umo or (f"group:{identity.group_id}" if identity.is_group else f"private:{identity.actor_id}")
        ok_go, _ = await self._acquire_l2_llm_slot(
            lguard, identity.actor_id, scope_key,
            hourly_cap=cfg_int(self._config, "visual_llm_hourly_cap", 300),
            max_wait_sec=4.5,
        )
        if not ok_go:
            return False
        llm_consumed = True
        try:
            res = await run_visual_l2_extraction(
                context=self.context,
                health=self._extractor_health,
                payload=payload,
                clean_text=clean_text,
                actor_name=identity.actor_name,
                is_group=identity.is_group,
                at_bot=at_bot,
                dedup_cache=self._visual_dedup,
                actor_id=identity.actor_id,
                scope_id=identity.source_umo,
                max_retries=0,
                max_provider_attempts=2,
                cooldown_guard=get_shared_cooldown_guard(),
            )
            if res.reason in {
                "cross_context_cache_intent_required", "visual_no_directed_intent",
                "group_intent_recheck_failed", "visual_provider_unavailable",
            } or res.reason.startswith(("visual_llm_err:", "qq_face_", "mface_")):
                llm_consumed = False
        except asyncio.CancelledError:
            lguard.end_llm(identity.actor_id, scope_key, success_or_consume=False)
            self._save_action_guard()
            raise
        except Exception:
            lguard.end_llm(identity.actor_id, scope_key, success_or_consume=False)
            self._save_action_guard()
            return False
        lguard.end_llm(identity.actor_id, scope_key, success_or_consume=llm_consumed)
        self._save_action_guard()
        if not res.accepted:
            if cfg_bool(self._config, "debug_log", True):
                logger.info(
                    f"{LOG} 图片/表情包视觉判定未入空间 | actor={identity.actor_name}({identity.actor_id}) "
                    f"reason={res.reason} conf={res.confidence:.2f}"
                )
            return False
        created, eid = record_visual_interaction(
            self._space_gm,
            identity=identity,
            parsed=res,
            raw_text=clean_text,
        )
        if created and cfg_bool(self._config, "debug_log", True):
            servings = (res.physical_props or {}).get("servings_total", 1)
            logger.info(
                f"{LOG} 图片/表情包互动已落盘: {res.act_kind}:{res.display_name}(x{servings}) "
                f"from={identity.actor_name}({identity.actor_id}) reason={res.reason} eid={eid}"
            )
        return created

    async def _process_turn_appraisal(self, ev: TurnEvidence) -> None:
        if self._shutting_down or self._store is None or self._space_gm is None:
            return
        if ev.is_autonomous and not cfg_bool(self._config, "evaluate_autonomous_turns", False):
            return
        dec = resolve_extraction_provider_strict(self._config, self.context)
        cd_guard = get_shared_cooldown_guard()
        pid_llm = (self._extractor_health.provider_id if self._extractor_health else "") or ""
        can_call_llm = bool(
            dec.allowed
            and self._extractor_health is not None
            and self._extractor_health.available
            and self._extractor_health.provider_id
            and self._breaker.allow()
            and not (pid_llm and cd_guard.is_cooling_down(pid_llm))
        )
        task_started_ts = time.time()

        sem = self._eval_sem or asyncio.Semaphore(2)
        async with sem:
            if self._shutting_down:
                return
            try:
                prev_snap = self._store.get_committed_snapshot()
                peer_ctx = (
                    None
                    if ev.is_autonomous
                    else self._store.get_peer_context(ev.umo, ev.actor_id, max_age_sec=4 * 3600.0)
                )
                prev_exp = str((peer_ctx or {}).get("last_expectation") or "")

                bond = None if ev.is_autonomous else self._store.get_relation_bond(ev.actor_id)
                rel_summary = ""
                if bond is not None:
                    lbl_p = f"/{bond.relationship_label}" if bond.relationship_label else ""
                    arc_p = f"，当前关系弧={bond.bond_arc}" if bond.bond_arc != "steady" else ""
                    play_p = "，彼此熟稔爱互损逗乐" if bond.playfulness >= 0.55 else ""
                    note_p = f"，主观印象：{bond.note}" if bond.note else ""
                    rel_summary = (
                        f"关系阶段：{bond.stage}{lbl_p}"
                        f"（交互{bond.interact_count}次，投喂{bond.feed_count}次{arc_p}{play_p}{note_p}）"
                    )
                loop_texts = [
                    str(x.get("summary") or "")
                    for x in (
                        list((peer_ctx or {}).get("open_loops") or [])
                        + list(prev_snap.open_loops or [])
                    )
                    if isinstance(x, dict) and str(x.get("summary") or "").strip()
                ][:6]

                used_local_fallback = False
                appraisal = None
                if can_call_llm:
                    raw_budget = self._store.get_runtime_meta("llm_budget_counters_json", "{}")
                    ok_b, b_reason, new_budget = check_llm_budget_allowance(
                        raw_budget,
                        now=time.time(),
                        max_per_hour=cfg_int(self._config, "appraisal_max_per_hour", 30),
                        max_per_day=cfg_int(self._config, "appraisal_max_per_day", 120),
                        key="appraisal",
                    )
                    if not ok_b:
                        can_call_llm = False
                        if cfg_bool(self._config, "debug_log", True):
                            logger.info(f"{LOG} 后台评估预算耗尽转本地兜底 | {b_reason} seq={ev.turn_seq}")
                    else:
                        self._store.set_runtime_meta("llm_budget_counters_json", json.dumps(new_budget, ensure_ascii=False))

                if can_call_llm:
                    task_started_ts = time.time()
                    self._refresh_extractor_health()
                    if self._extractor_health is not None:
                        appraisal = await run_appraisal_extraction(
                            self.context,
                            self._extractor_health,
                            ev,
                            prev_expectation=prev_exp,
                            relation_summary=rel_summary,
                            active_open_loops=loop_texts,
                            include_cot=cfg_bool(self._config, "appraisal_include_cot", True),
                            max_total_requests=2,
                            cooldown_guard=cd_guard,
                        )
                    if appraisal is not None and not appraisal.valid:
                        rr = appraisal.reject_reason or ""
                        if "provider_in_cooldown" not in rr and "ProviderCooldownError" not in rr:
                            self._breaker.record_failure(rr)
                        logger.info(
                            f"{LOG} 评估萃取未通过（转零费用本地兜底，不重试网络/鉴权错误）| "
                            f"turn_seq={ev.turn_seq} reason={rr}"
                        )
                        appraisal = None
                if appraisal is None:
                    appraisal = local_fallback_appraisal_result(ev.user_text, ev.assistant_text, now=time.time())
                    used_local_fallback = True
                    task_started_ts = time.time()
                else:
                    self._breaker.record_success()
                now = time.time()
                latest_snap = self._store.get_committed_snapshot()
                circ_stat = self._autonomous.current_circadian(now=now) if self._autonomous else None
                phys = self._store.get_physiology()
                fatigue = float(circ_stat.sleep_pressure if circ_stat else 0.15)
                if phys.hydration <= 0.35 or phys.stomach_load <= 0.15:
                    fatigue = min(1.0, fatigue + 0.15)
                is_global_loop = ev.is_autonomous or (
                    bool(appraisal.salient_concerns)
                    and all(c.target_ref == "self" for c in appraisal.salient_concerns)
                )
                new_snap, ep_meta = AffectEngine.evolve_snapshot(
                    latest_snap,
                    appraisal,
                    ev,
                    now=now,
                    prev_expectation=prev_exp,
                    fatigue_level=fatigue,
                    items_active_count=len(self._store.get_active_items()),
                    thoughts_active_count=len(self._store.get_thought_pool(limit=5)),
                    is_wind_down_or_sleep=bool(
                        circ_stat and circ_stat.phase in {"wind_down", "sleeping_dream"}
                    ),
                    update_global_loops=is_global_loop,
                    relation_stage=bond.stage if bond is not None else "",
                    relation_playfulness=bond.playfulness if bond is not None else 0.0,
                )

                audit_payload = {
                    "cot_sha1": ev.cot_sha1,
                    "cot_chars": ev.cot_chars,
                    "kept_silent": ev.kept_silent,
                    "is_autonomous": ev.is_autonomous,
                    "tool_calls": ev.tool_calls,
                    **appraisal.to_digest_dict(),
                    "mood_summary": new_snap.mood_summary_text,
                    "allostatic_drive": new_snap.allostatic_drive,
                }
                accepted, new_ver, reject_reason = self._store.commit_affect_cas(
                    run_id=ev.run_id,
                    umo=ev.umo,
                    turn_seq=ev.turn_seq,
                    base_state_version=ev.base_state_version,
                    new_snapshot=new_snap,
                    audit_payload={**audit_payload, "used_local_fallback": used_local_fallback},
                    evidence_mode=(f"{ev.evidence_mode}_local" if used_local_fallback else ev.evidence_mode),
                    max_stale_age_sec=120.0,
                    task_started_at=task_started_ts,
                )
                if not accepted:
                    logger.info(
                        f"{LOG} 异步评估已过期丢弃（CAS）| turn_seq={ev.turn_seq} reason={reject_reason}"
                    )
                    return

                # Relationship chat counter is credited ONLY after CAS commit succeeds (never pre-LLM / on CAS reject).
                if (
                    ev.actor_id
                    and not ev.is_autonomous
                    and not (ev.is_group and ev.kept_silent)
                    and str(ev.actor_name or "").strip().lower() != "system"
                    and f":GroupMessage:{ev.actor_id}" not in str(ev.umo or "")
                ):
                    self._store.touch_relation_on_chat(
                        actor_id=ev.actor_id, actor_name=ev.actor_name, ts=ev.created_at
                    )

                if not ev.is_autonomous:
                    peer_loops = list((peer_ctx or {}).get("open_loops") or [])
                    verified_loop_resolution = False
                    if str((appraisal.open_loop_action or {}).get("op") or "") == "resolve" and not used_local_fallback:
                        act_sum = str((appraisal.open_loop_action or {}).get("summary") or "").strip()
                        for lp in peer_loops:
                            lp_sum = str(lp.get("summary") if isinstance(lp, dict) else lp or "").strip()
                            if not lp_sum:
                                continue
                            gram_hit = False
                            if len(act_sum) >= 4 and len(lp_sum) >= 4:
                                gram_hit = any(act_sum[i:i + 4] in lp_sum for i in range(len(act_sum) - 3))
                            if (act_sum and (act_sum[:16] in lp_sum or lp_sum[:16] in (act_sum or ""))) or (
                                lp_sum[:8] and lp_sum[:8] in (ev.user_text or "")
                            ) or gram_hit:
                                verified_loop_resolution = True
                                break
                    if not is_global_loop and not (ev.is_group and ev.kept_silent):
                        peer_loops = update_open_loops(peer_loops, appraisal.open_loop_action, now)
                    else:
                        peer_loops = update_open_loops(peer_loops, {"op": "none", "summary": ""}, now)
                    self._store.upsert_peer_context(
                        umo=ev.umo,
                        actor_id=ev.actor_id,
                        other_intent_tom=appraisal.other_intent_tom,
                        stance_hint=appraisal.stance_hint,
                        last_expectation=str(appraisal.expectation_next.get("expect") or ""),
                        open_loops=peer_loops,
                        updated_at=now,
                    )
                    # Auto-settle active target thoughts fulfilled in real spoken replies
                    if not ev.kept_silent and ev.assistant_text:
                        ol_sum = str((appraisal.open_loop_action or {}).get("summary") or "") if str((appraisal.open_loop_action or {}).get("op") or "") == "resolve" else ""
                        hint_txt = f"{ev.assistant_text} {ev.user_text} {ol_sum}".strip()
                        self._store.resolve_matching_thoughts(
                            actor_id=ev.actor_id,
                            umo=ev.umo,
                            text_hint=hint_txt,
                            now=now,
                        )
                    if (
                        not used_local_fallback
                        and ev.actor_id
                        and not (ev.is_group and ev.kept_silent and appraisal.is_emotionally_neutral)
                        and str(ev.actor_name or "").strip().lower() != "system"
                        and f":GroupMessage:{ev.actor_id}" not in str(ev.umo or "")
                    ):
                        updated_bond = self._store.update_relation_after_appraisal(
                            ev.actor_id, appraisal, ev, now=now, verified_loop_resolution=verified_loop_resolution
                        )
                        if (
                            updated_bond is not None
                            and not updated_bond.note
                            and updated_bond.judged_count >= 10
                            and updated_bond.judged_count % 10 == 0
                            and appraisal.stage2_mental_state
                            and not appraisal.is_emotionally_neutral
                        ):
                            self._store.calibrate_relation(
                                ev.actor_id,
                                note=appraisal.stage2_mental_state[:48],
                                now=now,
                            )

                if not appraisal.is_emotionally_neutral or ep_meta["ape_level"] == "sharp_gap":
                    self._store.insert_affect_episode(
                        episode_id=make_id("ep"),
                        ts=now,
                        umo="space:self" if ev.is_autonomous else ev.umo,
                        actor_id="self" if ev.is_autonomous else ev.actor_id,
                        evidence_mode=ev.evidence_mode,
                        cot_sha1=ev.cot_sha1,
                        cot_chars=ev.cot_chars,
                        salient_concerns=[c.to_dict() for c in appraisal.salient_concerns],
                        arousal_tier=ep_meta["arousal_tier"],
                        ape_level=ep_meta["ape_level"],
                        mention_policy=ep_meta["mention_policy"],
                        anchors=[c.anchor for c in appraisal.salient_concerns],
                        salience=float(ep_meta["salience"]),
                    )
                if ep_meta["ape_level"] == "sharp_gap" and ev.actor_id and not ev.is_autonomous:
                    self._store.reconsolidate_on_ape(actor_id=ev.actor_id, ts=now)

                self._space_gm.append_judge_digest(
                    {
                        "schema": "inner_habitat.judge_digest/1",
                        "ts": now,
                        "run_id": ev.run_id,
                        "turn_seq": ev.turn_seq,
                        "state_version": new_ver,
                        "umo": "space:self" if ev.is_autonomous else ev.umo,
                        "actor": {"id": "self" if ev.is_autonomous else ev.actor_id, "name": "星澜" if ev.is_autonomous else ev.actor_name},
                        "evidence_mode": ev.evidence_mode,
                        "is_autonomous": ev.is_autonomous,
                        "cot_sha1": ev.cot_sha1,
                        "cot_chars": ev.cot_chars,
                        "kept_silent": ev.kept_silent,
                        "allostatic_drive": new_snap.allostatic_drive,
                        **appraisal.to_digest_dict(),
                    }
                )
                self._space_gm.rebuild_projections(now=now)

                if cfg_bool(self._config, "debug_log", True):
                    logger.info(
                        f"{LOG} 评估提交成功 v{new_ver} | seq={ev.turn_seq} mode={ev.evidence_mode} "
                        f"auto={ev.is_autonomous} cot_chars={ev.cot_chars} concerns={len(appraisal.salient_concerns)} "
                        f"ape={ep_meta['ape_level']} neutral={appraisal.is_emotionally_neutral}"
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(f"{LOG} 异步评估任务执行异常 turn_seq={ev.turn_seq}")

    # ------------------------------------------------------------------
    # M2/M3 消息入站拦截 + 主人活动让路
    # ------------------------------------------------------------------

    @filter.event_message_type(filter.EventMessageType.ALL, priority=maxsize - 3)
    async def on_passive_chat_capture(self, event: AstrMessageEvent) -> None:
        """High-priority passive chat ring recorder (fallback source only; never stops event or calls LLM)."""
        try:
            if getattr(event, "event_kind", "") == "agent_wakeup":
                return
            if not cfg_bool(self._config, "autonomous_chat_browse_enabled", True):
                return
            if self._chat_browse is None:
                if self._store is None:
                    return
                self._chat_browse = ChatBrowseService(store=self._store, config=self._config, quiet_resolver=self._quiet_resolver)
            if self._chat_browse.should_capture_passive():
                self._chat_browse.record_passive_event(event)
        except Exception:
            pass

    def _boundary_admin_ids(self) -> set[str]:
        ids = {str(cfg_get(self._config, "admin_qq", "") or "").strip()}
        admin_umo = str(cfg_get(self._config, "admin_umo", "") or "").strip()
        if ":" in admin_umo:
            tail = admin_umo.split(":")[-1].strip()
            if tail.isdigit():
                ids.add(tail)
        ids.discard("")
        return ids

    def _is_event_sender_admin(self, event: Any, sender_id: str = "") -> bool:
        admin_ids = self._boundary_admin_ids()
        if sender_id and sender_id in admin_ids:
            return True
        try:
            return bool(event.is_admin())
        except Exception:
            pass
        try:
            role = str(getattr(getattr(event, "message_obj", None), "sender", None) or "")
            if "admin" in role.lower() and sender_id and sender_id in admin_ids:
                return True
        except Exception:
            pass
        return False

    @filter.event_message_type(filter.EventMessageType.ALL, priority=2000000)
    async def enforce_boundary_cooldown_inbound(self, event: AstrMessageEvent) -> None:
        """全方位冷静屏蔽入口：群聊/私聊命中冷静名单的非管理员直接阻断事件（0 模型调用），管理员 100% 豁免。"""
        if not cfg_bool(self._config, "enable", True):
            return
        if getattr(event, "event_kind", "") == "agent_wakeup" or getattr(event, "source_id", "") == AUTONOMOUS_SOURCE_ID:
            return
        try:
            sender_id = str(event.get_sender_id() or "").strip()
            if not sender_id:
                try:
                    sender_id = str(event.message_obj.sender.user_id or "").strip()
                except Exception:
                    sender_id = ""
            is_admin_sender = self._is_event_sender_admin(event, sender_id)
            if is_admin_sender and self._store is None:
                self._ensure_ready()
            if is_admin_sender:
                # Admin natural-language ignore/unignore instruction (explicit QQ/quote -> instant local; ambiguous -> GM model)
                raw_txt = str(getattr(event, "message_str", "") or "").strip()
                intent = parse_ignore_intent(raw_txt)
                if intent and self._store is not None:
                    self._handle_admin_ignore_intent(event, intent, sender_id)
                return
            if not sender_id:
                return
            self._ensure_ready()
            if self._store is None:
                return
            if is_actor_in_cooldown(self._store, sender_id):
                event.set_extra("_habitat_skip_turn", True)
                logger.info(f"{LOG} 命中全方位冷静屏蔽：已拦截 {sender_id} 入站事件（群/私聊统一隔离，主人豁免）")
                try:
                    event.stop_event()
                except Exception:
                    pass
        except Exception:
            logger.debug(f"{LOG} 冷静屏蔽入站检查异常（放行）", exc_info=True)

    def _handle_admin_ignore_intent(self, event: Any, intent: dict, admin_id: str) -> None:
        """Apply admin ignore/unignore command: instant local resolution or background GM target resolution."""
        if self._store is None:
            return
        admin_ids = self._boundary_admin_ids()
        self_qq = str(event.get_self_id() or "").strip()
        tq = str(intent.get("explicit_qq") or "").strip()
        if tq and (tq in admin_ids or (self_qq and tq == self_qq)):
            logger.info(f"{LOG} 主人无视指令目标为管理员/Bot自身，按安全规则忽略")
            return
        if not tq:
            tq = extract_reply_target_qq(event)
            if tq and (tq in admin_ids or (self_qq and tq == self_qq)):
                tq = ""

        if tq:
            if intent.get("cancel"):
                _ok, msg = clear_actor_cooldown(self._store, tq)
            else:
                _ok, msg = set_actor_cooldown(
                    self._store, tq, minutes=int(intent.get("minutes") or IGNORE_DEFAULT_MINUTES),
                    reason=f"主人{admin_id}口头指令：无视/别理", admin_ids=admin_ids,
                )
            logger.info(f"{LOG} 主人无视指令已本地立即执行：{msg}")
            return

        # Ambiguous reference (e.g. 「星澜，别理他」with no @/QQ/reply): ask GM model once in background
        gm_pid = ""
        if self._gm_health is not None and getattr(self._gm_health, "available", False):
            gm_pid = str(self._gm_health.provider_id or "")
        gm_pid = gm_pid or str(cfg_get(self._config, "gm_provider_id", "") or cfg_get(self._config, "extractor_provider_id", "") or "")
        if not gm_pid:
            return
        mode = "cancel" if intent.get("cancel") else "ignore"
        mins = int(intent.get("minutes") or IGNORE_DEFAULT_MINUTES)
        raw_txt = str(getattr(event, "message_str", "") or "")
        umo = str(getattr(event, "unified_msg_origin", "") or "")

        coro = self._async_resolve_admin_ignore_with_gm(gm_pid, raw_text=raw_txt, umo=umo, mode=mode, minutes_hint=mins, self_qq=self_qq, admin_id=admin_id)
        if callable(getattr(self, "_track_task", None)):
            self._track_task(coro)
        else:
            asyncio.create_task(coro)

    def _recent_speaker_candidates(self, umo: str, self_qq: str, admin_ids: set[str], limit: int = 18) -> list[tuple[str, str, str]]:
        """Read-only recent speakers in the current session from LivingArchive (or empty if unavailable)."""
        arc_path = None
        try:
            cb = getattr(self, "_chat_browse", None)
            arc_path = getattr(cb, "archive_db_path", None)
        except Exception:
            arc_path = None
        if arc_path is None:
            try:
                from pathlib import Path as _P
                cand = _P(r"D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_livingarchive\archive.db")
                arc_path = cand if cand.is_file() else None
            except Exception:
                arc_path = None
        if arc_path is None:
            return []
        import sqlite3 as _sq
        import contextlib as _ctx
        out_map: dict[str, tuple[str, str, str]] = {}
        try:
            with _ctx.closing(_sq.connect(f"file:{arc_path.as_posix()}?mode=ro", uri=True, timeout=2.0)) as conn:
                rows = conn.execute(
                    "SELECT role, sender_id, sender_name, content FROM archive_messages WHERE session_id=? AND role!='assistant' ORDER BY id DESC LIMIT 40",
                    (umo,),
                ).fetchall()
            for role, sid, sname, content in rows:
                sid_s = str(sid or "").strip()
                if not sid_s.isdigit() or sid_s in admin_ids or (self_qq and sid_s == self_qq):
                    continue
                if sid_s not in out_map:
                    out_map[sid_s] = (sid_s, str(sname or "")[:24], str(content or "").replace("\n", " ")[:90])
                if len(out_map) >= limit:
                    break
        except Exception:
            return []
        return list(out_map.values())

    async def _async_resolve_admin_ignore_with_gm(self, gm_pid: str, *, raw_text: str, umo: str, mode: str, minutes_hint: int, self_qq: str, admin_id: str) -> None:
        if self._store is None:
            return
        admin_ids = self._boundary_admin_ids()
        candidates = await asyncio.to_thread(self._recent_speaker_candidates, umo, self_qq, admin_ids)
        res = await resolve_target_with_gm(
            self.context,
            gm_pid,
            raw_text=raw_text,
            candidates=candidates,
            mode=mode,
            self_qq=self_qq,
            admin_ids=admin_ids,
            minutes_hint=minutes_hint,
        )
        try:
            self._store.set_runtime_meta("last_gm_ignore_resolution_json", json.dumps({"ts": time.time(), "raw_text": raw_text[:80], "mode": mode, "result": res}, ensure_ascii=False))
        except Exception:
            pass
        if res.get("applied") and self._store is not None:
            tq = str(res.get("target_qq") or "")
            if mode == "cancel":
                _ok, msg = clear_actor_cooldown(self._store, tq)
            else:
                _ok, msg = set_actor_cooldown(self._store, tq, minutes=int(res.get("minutes") or minutes_hint), reason=f"GM解析主人指令（{res.get('reason') or '指代确认'}）", admin_ids=admin_ids)
            logger.info(f"{LOG} GM 解析主人忽略指令成功并执行：{msg} (confidence={res.get('confidence')})")
        else:
            logger.info(f"{LOG} GM 解析主人忽略指令未执行（置信不足或被安全门拦截）：{res.get('reason')}")

    @filter.event_message_type(filter.EventMessageType.ALL, priority=10)
    async def on_message(self, event: AstrMessageEvent) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        if getattr(event, "event_kind", "") == "agent_wakeup":
            return
        try:
            self._ensure_ready()
            assert self._space_gm is not None and self._rate_limiter is not None
            admin_qq = str(cfg_get(self._config, "admin_qq", "") or "").strip()
            admin_umo = str(cfg_get(self._config, "admin_umo", "") or "").strip()
            identity = extract_platform_identity(event, admin_qq=admin_qq)

            try:
                if str(event.get_self_id() or "") == identity.actor_id:
                    return
            except Exception:
                pass

            if identity.source_umo.startswith("napcat:") and self._store is not None:
                closed_blk = self._continuity.notify_inbound_napcat_message(self._store)
                if closed_blk is not None:
                    logger.info(
                        f"{LOG} 收到 QQ 入站消息，自动解除协议端掉线状态 | 掉线持续 {format_duration_zh(closed_blk.duration_sec)}"
                    )
                    self._space_gm.rebuild_projections()

            if self._is_blacklisted(
                umo=identity.source_umo,
                group_id=identity.group_id,
                actor_id=identity.actor_id,
            ):
                event.set_extra("_habitat_skip_turn", True)
                return

            if admin_umo and identity.source_umo == admin_umo and self._autonomous is not None:
                self._autonomous.notify_admin_activity()

            if self._is_poke_to_self(event):
                record_parsed_interaction(
                    self._space_gm,
                    identity=identity,
                    act_kind="act",
                    display_name="戳一戳",
                    item_key="poke_to_self",
                    raw_text="[戳一戳]",
                    physiology_hint="head_pat",
                    source_channel="notice_poke",
                )
                return

            clean_text, at_bot, has_foreign_at = extract_clean_body_and_targets(event)
            visual_payload = extract_visual_payload(event)
            if not clean_text and not visual_payload.has_any:
                return

            if clean_text.startswith("%"):
                pc_head = clean_text.split(maxsplit=1)[0].strip().lower()
                if pc_head in {"%互动说明", "%星澜说明书", "%怎么玩", "%空间说明", "%说明书"}:
                    await self._send_guide_card_event(event)
                    event.stop_event()
                    return

                g_cmd = parse_game_percent_command(clean_text)
                if g_cmd is not None and self._tools_svc is not None:
                    hits_map = getattr(self, "_percent_game_hits", None)
                    if hits_map is None:
                        hits_map = self._percent_game_hits = {}
                    now_g = time.time()
                    arr = [t for t in hits_map.get(identity.actor_id, []) if now_g - t < 60.0]
                    if len(arr) >= 20:
                        event.stop_event()
                        return
                    arr.append(now_g)
                    hits_map[identity.actor_id] = arr
                    g_act, g_type, g_arg = g_cmd
                    def_diff = str(cfg_get(self._config, "game_default_gomoku_difficulty", "hard") or "hard")
                    bot_ov = ""
                    if g_type == "gomoku" and g_act == "start_or_move" and g_arg:
                        bot_ov = await self._pick_xinglan_gomoku_move(
                            umo=identity.source_umo, player_move=g_arg
                        )
                    ok_g, msg_g, img_g = self._tools_svc.play_board_game(
                        action=g_act,
                        game_type=g_type,
                        move=g_arg,
                        difficulty=def_diff,
                        bot_override_coord=bot_ov,
                        umo=identity.source_umo,
                        actor_id=identity.actor_id,
                        actor_name=identity.actor_name,
                        event=None,
                    )
                    if ok_g and g_act not in {"rules", "status", "history"}:
                        msg_g = await self._generate_light_game_commentary(
                            base_msg=msg_g, game_type=g_type, actor_name=identity.actor_name
                        )
                    if img_g and Path(img_g).is_file():
                        from astrbot.api.message_components import Plain
                        await event.send(event.chain_result([MsgImage.fromFileSystem(img_g), Plain(msg_g)]))
                    else:
                        await event.send(event.plain_result(msg_g))
                    event.stop_event()
                    return

                res = handle_percent_command(
                    clean_text,
                    identity=identity,
                    space_gm=self._space_gm,
                    limiter=self._rate_limiter,
                )
                if res is not None:
                    ok_pc, reply_txt = res
                    if ok_pc and clean_text.split()[0].lower() in {"%喂", "%递", "%送", "%囤", "%囤原料"}:
                        arg_part = clean_text.split(maxsplit=1)[1].strip() if len(clean_text.split(maxsplit=1)) > 1 else ""
                        if arg_part:
                            self._track_task(self._ensure_item_catalog_profile(arg_part, act_kind="feed"))
                    await event.send(event.plain_result(reply_txt))
                    event.stop_event()
                return

            # Route natural-chat game turns to independent lightweight game model (save main LLM cost)
            if (
                clean_text
                and cfg_bool(self._config, "game_use_light_model", True)
                and self._game_health is not None
                and self._game_health.available
                and not event.get_extra("selected_provider")
                and self._store is not None
            ):
                has_active_g = self._store.get_active_game_for_umo(identity.source_umo) is not None
                if _is_game_turn_text(clean_text, has_active_game=has_active_g):
                    event.set_extra("selected_provider", self._game_health.provider_id)
                    if cfg_bool(self._config, "debug_log", True):
                        logger.info(
                            f"{LOG} 游戏回合自动切至轻量模型 | umo={identity.source_umo} | model={self._game_health.provider_id}"
                        )

            is_urgent = _is_emergency_or_task(clean_text)
            bio = self._advance_biorhythm_now(chat_turn_occurred=False)
            if bio is not None:
                event.set_extra("_habitat_biorhythm_phase", bio.phase)
                event.set_extra("_habitat_reply_desire", bio.reply_desire)
                event.set_extra(
                    "_habitat_threshold_offset",
                    0.0 if is_urgent else bio.attention_threshold_offset,
                )
                event.set_extra(
                    "_habitat_budget_scale", 1.0 if is_urgent else bio.budget_scale
                )
                event.set_extra("_habitat_is_emergency_or_task", is_urgent)

                sleep_mode = str(cfg_get(self._config, "sleep_behavior_mode", "adaptive") or "adaptive").lower()
                if (
                    sleep_mode == "deep_rest_gate"
                    and bio.is_sleeping
                    and not is_urgent
                    and bio.woken_turns_during_sleep >= 1
                    and (not identity.is_group or at_bot)
                ):
                    if cfg_bool(self._config, "debug_log", True):
                        logger.info(
                            f"{LOG} 深睡静默模式挂起非紧急打扰 | umo={identity.source_umo} "
                            f"actor={identity.actor_name} woken={bio.woken_turns_during_sleep}"
                        )
                    event.stop_event()
                    return

            if self._extractor_health is None or not self._extractor_health.available:
                return

            bot_names = list(cfg_get(self._config, "bot_names", []) or [])
            nl_triggered = False
            if clean_text and cfg_bool(self._config, "nl_interaction_enabled", True):
                if l1_prescreen(
                    clean_text,
                    is_group=identity.is_group,
                    bot_names=bot_names,
                    at_bot=at_bot,
                    has_foreign_at=has_foreign_at,
                ):
                    can_go, _ = self._rate_limiter.can_accept(
                        actor_id=identity.actor_id,
                        source_umo=identity.source_umo,
                        is_group=identity.is_group,
                        is_admin=identity.is_admin,
                    )
                    if can_go:
                        nl_triggered = True
                        if cfg_bool(self._config, "debug_log", True):
                            logger.info(
                                f"{LOG} 自然语言 L1 命中，触发 L2 判定 | actor={identity.actor_name}({identity.actor_id}) "
                                f"group={identity.is_group} at_bot={at_bot} text={clean_text[:40]!r}"
                            )
                        nl_task = self._track_task(
                            self._run_nl_verification(clean_text=clean_text, identity=identity)
                        )
                        event.set_extra("_habitat_nl_task", nl_task)

            if (
                not nl_triggered
                and visual_payload.has_any
                and cfg_bool(self._config, "visual_interaction_enabled", True)
            ):
                vis_policy = str(cfg_get(self._config, "visual_group_policy", "directed_only") or "directed_only")
                if visual_l0_gate(
                    visual_payload,
                    clean_text=clean_text,
                    is_group=identity.is_group,
                    at_bot=at_bot,
                    has_foreign_at=has_foreign_at,
                    bot_names=bot_names,
                    group_policy=vis_policy,
                ):
                    can_go, _ = self._rate_limiter.can_accept(
                        actor_id=identity.actor_id,
                        source_umo=identity.source_umo,
                        is_group=identity.is_group,
                        is_admin=identity.is_admin,
                    )
                    if can_go:
                        if cfg_bool(self._config, "debug_log", True):
                            logger.info(
                                f"{LOG} 图片/表情包 Tier 0 命中，触发视觉判定 | actor={identity.actor_name}({identity.actor_id}) "
                                f"imgs={len(visual_payload.image_urls)} faces={len(visual_payload.face_ids)} mfaces={len(visual_payload.mface_summaries)}"
                            )
                        v_task = self._track_task(
                            self._run_visual_verification(
                                payload=visual_payload,
                                clean_text=clean_text,
                                identity=identity,
                                at_bot=at_bot,
                            )
                        )
                        event.set_extra("_habitat_visual_task", v_task)
        except Exception:
            logger.exception(f"{LOG} on_message 互动解析异常（已放行主流程）")

    # ------------------------------------------------------------------
    # 运行时钩子协同（含 M3 自主外发技术防洪保护）
    # ------------------------------------------------------------------

    @filter.on_using_llm_tool(priority=50)
    async def guard_autonomous_outbound_tool(
        self,
        event: AstrMessageEvent,
        tool: Any,
        tool_args: dict | None,
    ) -> None:
        """
        Technical flood/duplicate guard + blacklist + exact per-group quiet_hours enforcement
        for autonomous wakeup send_message_to_user.
        (Note: native `generate_image` is NEVER passively rewritten; explicit wardrobe/home
        photos go through the dedicated `take_wardrobe_photo` / `wardrobe_action` tools.)
        """
        tool_name = getattr(tool, "name", "")
        if getattr(event, "source_id", "") != AUTONOMOUS_SOURCE_ID:
            return
        if tool_name != "send_message_to_user":
            return
        if not isinstance(tool_args, dict) or self._autonomous is None:
            return
        target_session = str(tool_args.get("session") or "")
        if target_session and self._is_blacklisted(umo=target_session):
            logger.warning(
                f"{LOG} 自主外发命中会话黑名单拦截 | session={target_session}"
            )
            tool_args["messages"] = []
            return
        # Block autonomous outbound to (or group-mentioning) actors currently in boundary cooldown
        _st_cd = getattr(self, "_store", None)
        if _st_cd is not None and target_session:
            try:
                cd_map = read_active_cooldowns(_st_cd)
                if cd_map:
                    target_tail = target_session.split(":")[-1].strip()
                    hit_cd = False
                    if target_tail and target_tail in cd_map and "FriendMessage" in target_session:
                        hit_cd = True
                    else:
                        msgs_txt = json.dumps(tool_args.get("messages") or [], ensure_ascii=False)
                        for _aid in cd_map:
                            if f"[At:{_aid}]" in msgs_txt or f"@{_aid}" in msgs_txt or f"[at:{_aid}]" in msgs_txt:
                                hit_cd = True
                                break
                    if hit_cd:
                        logger.info(f"{LOG} 自主外发命中冷静屏蔽拦截：不对冷静期对象主动发信或在群里@ | target={target_session}")
                        tool_args["messages"] = []
                        return
            except Exception:
                pass
        # Block QQ outbound attempts cleanly when NapCat protocol link is offline, and park intent in thought_pool
        if (
            cfg_bool(self._config, "napcat_offline_block_outbound", True)
            and self._continuity.protocol_snap.is_offline
            and (not target_session or "napcat" in target_session.lower())
        ):
            msgs = tool_args.get("messages") or []
            preview = str(msgs[0])[:60] if isinstance(msgs, list) and msgs else ""
            if preview and self._store is not None:
                self._store.add_thought(
                    source="protocol_offline_outbox",
                    content=f"想对 {target_session} 说的话暂时发不出去（{preview}）",
                    urge_reason="NapCat 协议端离线，先暂存进念头池等重连后再决定",
                    target_umo=target_session,
                    ttl_hours=24.0,
                )
            logger.warning(
                f"{LOG} NapCat 协议端离线，已拦截自主环向 {target_session} 的无效发信并转存念头池"
            )
            tool_args["messages"] = []
            return
        if self._quiet_resolver is not None and target_session:
            qstat = self._quiet_resolver.resolve_target(target_umo=target_session)
            if qstat.active_for_target and not qstat.admin_exempt:
                logger.warning(
                    f"{LOG} 自主外发命中精准静默规则拦截 | session={target_session} | {qstat.reason}"
                )
                tool_args["messages"] = []
                return
        # Private-chat repeat guard: never re-answer an already-answered private message when user has no new message
        try:
            archive_path = getattr(getattr(self._autonomous, "chat_browse", None), "archive_db_path", None)
            ok_pm, reason_pm = await asyncio.to_thread(
                evaluate_private_repeat_guard,
                archive_path,
                target_session,
                tool_args.get("messages"),
            )
            if not ok_pm:
                logger.info(f"{LOG} 自主私聊重复回复拦截：{reason_pm} | session={target_session}")
                tool_args["messages"] = []
                return
        except Exception:
            logger.debug(f"{LOG} 私聊防重复检查异常（默认放行）", exc_info=True)

        ok, reason = self._autonomous.flood_guard.allow_send(
            target_session,
            tool_args.get("messages"),
        )
        if not ok:
            logger.warning(f"{LOG} 自主外发触发技术防洪保护：{reason}")
            tool_args["messages"] = []

    def _attach_autonomous_browse_images(self, event: Any, req: ProviderRequest) -> None:
        """Autonomous-only: mount view_chat_images tool on req.func_tool and attach selected real images if vision-capable."""
        img_map = event.get_extra("_chat_browse_images_map", {}) if callable(getattr(event, "get_extra", None)) else {}
        auto_ids = event.get_extra("_chat_browse_auto_ids", []) if callable(getattr(event, "get_extra", None)) else []
        img_map = img_map if isinstance(img_map, dict) else {}
        auto_ids = [str(x) for x in auto_ids] if isinstance(auto_ids, list) else []

        # 1. Mount on-demand image tool ONLY on this autonomous turn's toolset (main chat 9-tool list unchanged)
        fts = getattr(req, "func_tool", None)
        if img_map and fts is not None and hasattr(fts, "add_tool") and fts.get_tool("view_chat_images") is None:
            max_per = max(1, min(8, cfg_int(self._config, "chat_browse_tool_max_images", 4)))
            try:
                fts.add_tool(ViewChatImagesTool(
                    image_map=img_map,
                    astr_context=self.context,
                    umo=str(getattr(event, "unified_msg_origin", "") or ""),
                    max_per_call=max_per,
                ))
                logger.info(f"{LOG} 本轮自主刷群已动态挂载按需看图工具 view_chat_images | 索引图片={len(img_map)} 张")
            except Exception as exc_m:
                logger.debug(f"{LOG} 挂载 view_chat_images 失败: {exc_m}")

        # 2. Auto-attach selected topic-origin images only when current provider supports vision (never break text-only APIs)
        if not auto_ids or not cfg_bool(self._config, "chat_browse_auto_attach_images", True):
            return
        umo = str(getattr(event, "unified_msg_origin", "") or "")
        if not context_supports_vision(self.context, umo):
            return
        urls = list(getattr(req, "image_urls", None) or [])
        known = set(urls)
        added = 0
        for pid in auto_ids:
            info = img_map.get(pid)
            if not isinstance(info, dict):
                continue
            prep = prepare_image_for_model(str(info.get("path") or ""))
            if prep is None:
                continue
            b64, mime = prep
            data_url = f"data:{mime};base64,{b64}"
            if data_url in known:
                continue
            known.add(data_url)
            urls.append(data_url)
            added += 1
        if added:
            req.image_urls = urls
            logger.info(f"{LOG} 自主刷群首回合直接附上话题相关原图 | count={added}")

    @filter.on_llm_request(priority=5000)
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        try:
            self._ensure_ready()
            if self._projector is None or self._store is None:
                return
            try:
                cleaned_ctx, removed_imgs = strip_view_chat_images(getattr(req, "contexts", None))
                if removed_imgs:
                    req.contexts = cleaned_ctx
            except Exception:
                pass

            is_auto = getattr(event, "source_id", "") == AUTONOMOUS_SOURCE_ID

            nl_task = event.get_extra("_habitat_nl_task")
            if isinstance(nl_task, asyncio.Task) and not nl_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(nl_task), timeout=2.2)
                except Exception:
                    pass

            vis_task = event.get_extra("_habitat_visual_task")
            if isinstance(vis_task, asyncio.Task) and not vis_task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(vis_task), timeout=2.2)
                except Exception:
                    pass

            admin_qq = str(cfg_get(self._config, "admin_qq", "") or "").strip()
            ident = extract_platform_identity(event, admin_qq=admin_qq)
            umo = ident.source_umo
            if not is_auto and (
                event.get_extra("_habitat_skip_turn")
                or self._is_blacklisted(
                    umo=umo, group_id=ident.group_id, actor_id=ident.actor_id
                )
            ):
                strip_habitat_parts(req)
                event.set_extra("_habitat_skip_turn", True)
                return
            user_text = self._display_user_text_for_appraisal(event)

            base_ver = self._store.get_committed_snapshot().state_version
            event.set_extra(
                "_habitat_turn_meta",
                {
                    "run_id": make_id("run"),
                    "base_state_version": base_ver,
                    "actor_id": "self" if is_auto else ident.actor_id,
                    "actor_name": "星澜" if is_auto else ident.actor_name,
                    "is_group": False if is_auto else ident.is_group,
                    "umo": umo,
                    "user_text": user_text,
                    "is_autonomous": is_auto,
                },
            )

            # Autonomous turns already receive full structured materials in their prompt
            if is_auto:
                try:
                    self._attach_autonomous_browse_images(event, req)
                except Exception as exc_img:
                    logger.debug(f"{LOG} 自主刷群图像挂载/附图跳过: {exc_img}")
                return

            now_ts = time.time()
            is_urgent = bool(
                event.get_extra("_habitat_is_emergency_or_task", False)
                or _is_emergency_or_task(user_text)
            )
            bio = self._advance_biorhythm_now(chat_turn_occurred=False, now=now_ts)
            if bio is not None:
                event.set_extra("_habitat_biorhythm_phase", bio.phase)
                event.set_extra("_habitat_reply_desire", bio.reply_desire)
                event.set_extra(
                    "_habitat_threshold_offset",
                    0.0 if is_urgent else bio.attention_threshold_offset,
                )
                event.set_extra(
                    "_habitat_budget_scale", 1.0 if is_urgent else bio.budget_scale
                )
                event.set_extra("_habitat_is_emergency_or_task", is_urgent)

                sleep_mode = str(cfg_get(self._config, "sleep_behavior_mode", "adaptive") or "adaptive").lower()
                if sleep_mode != "soft_only" and not is_urgent:
                    req_bond = self._store.get_relation_bond(ident.actor_id)
                    is_fav_peer = (not ident.is_group) and req_bond is not None and req_bond.stage in {"偏爱", "挚友"}
                    if bio.phase == "deep_sleep":
                        if (bio.woken_turns_during_sleep >= 1 or bio.reply_desire <= 0.16) and not is_fav_peer:
                            event.set_extra("_habitat_sleep_silence_nudge", "strong")
                            event.set_extra(
                                "_habitat_sleep_silence_reason",
                                "夜深正在熟睡且已被叫醒过或极度犯困，非紧急闲聊建议调用 keep_silent 翻身继续睡",
                            )
                        else:
                            event.set_extra("_habitat_sleep_silence_nudge", "mild")
                            event.set_extra(
                                "_habitat_sleep_silence_reason",
                                (
                                    "正值深睡迷糊犯困，但如果是偏爱/亲近的人来找，愿意迷糊回他一两句"
                                    if is_fav_peer
                                    else "正值深睡刚迷糊睁眼，若懒得接话可调用 keep_silent 继续睡"
                                ),
                            )
                    elif bio.phase == "dark_phase_rest" and not is_fav_peer:
                        event.set_extra("_habitat_sleep_silence_nudge", "mild")
                        event.set_extra(
                            "_habitat_sleep_silence_reason",
                            "社交电量见底转入「暗面」休息，非必要时建议调用 keep_silent 潜水歇会儿",
                        )

            if not self._is_inject_enabled():
                return

            weather_snap = self._store.get_effective_weather(self._config, now=now_ts)
            home_state = (
                self._store.advance_home_state(now=now_ts, weather_snap=weather_snap)
                if cfg_bool(self._config, "home_space_enabled", True)
                else None
            )
            wardrobe_state = (
                self._store.advance_wardrobe_state(now=now_ts, weather_snap=weather_snap)
                if cfg_bool(self._config, "home_space_enabled", True)
                else None
            )

            surfaced_ids = self._projector.inject_into_request(
                req,
                actor_id=ident.actor_id,
                actor_name=ident.actor_name,
                is_group=ident.is_group,
                current_umo=umo,
                user_text=user_text,
                biorhythm=bio,
                home=home_state,
                wardrobe=wardrobe_state,
                weather_snap=weather_snap,
                protocol_snap=self._continuity.protocol_snap,
                blackout_min_turns=cfg_int(self._config, "blackout_surface_min_turns", 3),
                now=now_ts,
            )
            if surfaced_ids:
                self._store.mark_events_seen(surfaced_ids)
            if cfg_bool(self._config, "debug_log", True) and surfaced_ids:
                logger.info(
                    f"{LOG} 已注入临时内景块 | umo={umo} | surfaced={len(surfaced_ids)}"
                )
        except Exception:
            logger.exception(f"{LOG} on_llm_request 注入异常（已放行主流程）")

    @_optional_filter_hook("on_agent_begin", priority=100)
    async def on_agent_begin(self, event: AstrMessageEvent, run_context: Any) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        if event.get_extra("_habitat_skip_turn") or self._is_blacklisted_event(event):
            event.set_extra("_habitat_skip_turn", True)
            return
        try:
            msgs = getattr(run_context, "messages", None)
            if isinstance(msgs, list):
                event.set_extra("_habitat_msg_start_idx", len(msgs))
        except Exception:
            pass

    @filter.on_llm_request(priority=-200000)
    async def strip_external_chat_scene_for_autonomous(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """Clean external chat-history/reply-pressure injections and stale cross-turn contexts from autonomous turns.

        Runs at priority=-200000 AFTER ContextAware (-10), smart_reply_tag and reply_budget (-100000) have injected (note: larger priority runs first in AstrBot).
        Only touches `source_id == AUTONOMOUS_SOURCE_ID`; never touches normal live replies.
        Removes proven causes of "answered once, then autonomously replies again":
        - `<conversation_scene>` / context_aware scene blocks (old private-chat context & images)
        - `【最近消息 ID】` / `## 回复形式控制` blocks (lists old user message IDs without her replies, tempting re-quotes)
        - `<reply_budget>` (contains "正常任务别调 keep_silent", forcing her to output content instead of staying quiet)
        - `req.contexts` accumulated across ~12 prior autonomous turns (each containing stale "new messages" prompts)
        """
        if getattr(event, "source_id", "") != AUTONOMOUS_SOURCE_ID:
            return
        try:
            removed = 0
            markers = (
                "<conversation_scene>",
                "context_aware_scene_v3",
                "<reply_budget>",
                "【最近消息 ID】",
                "## 回复形式控制",
            )
            extra = getattr(req, "extra_user_content_parts", None)
            if isinstance(extra, list):
                kept = []
                for part in extra:
                    txt = part.get("text") if isinstance(part, dict) else getattr(part, "text", "")
                    s_txt = str(txt or "")
                    if any(mk in s_txt for mk in markers):
                        removed += 1
                        continue
                    kept.append(part)
                if removed:
                    req.extra_user_content_parts = kept

            # Clear external chat reply-budget blocks from system_prompt if appended there
            sp = str(getattr(req, "system_prompt", "") or "")
            if "context_aware_scene_v3" in sp or "<reply_budget>" in sp:
                sp2 = re.sub(
                    r"<!--\s*context_aware_scene_v3\s*-->\s*<conversation_scene>.*?</conversation_scene>",
                    "",
                    sp,
                    flags=re.S,
                ).replace("<!-- context_aware_scene_v3 -->", "")
                sp2 = re.sub(r"<reply_budget>.*?</reply_budget>", "", sp2, flags=re.S)
                if sp2 != sp:
                    req.system_prompt = sp2
                    removed += 1

            # Isolate autonomous turn from cross-turn stale user prompts ("new messages" of previous hours)
            old_ctx = getattr(req, "contexts", None)
            if isinstance(old_ctx, list) and old_ctx:
                req.contexts = []
                removed += len(old_ctx)

            # Append dedicated autonomous bubble style anchor AT THE END (after reply_budget has run),
            # guiding speaking voice rather than imposing a rigid character-count box.
            style_anchor = (
                "【你此刻刷群随口插话的说话风格】\n"
                "- 你是自己刷群看到别人聊天、觉得有意思随口冒一句，不是在被提问答题，也不是给画面写解说词。第一反应脱口而出，不用先交代前情再补一句感受。\n"
                "- 只抓最戳你的那一个具体细节（一个眼神、一句话、一个离谱的反差动作），用日常大白话直说，句子是连贯的一整句，不要拆成两句对称的短句，不要凑四字对仗。\n"
                "- 严禁这类解说腔和万能套话：「××一出来，××当场……」「这声××听得我……」「仙气碎成渣」式文艺比喻总结，也不要把群友刚说过的意思换个词再总结一遍。\n"
                "- 群里别人刚已经说过的笑点和结论，不复读、不接龙点评；如果你想说的话跟群里刚有人表达过的意思差不多，那就别发，安静看戏也是完全正常的。想引用素材里某条具体消息时，在该句 text 里写 [quote:该行ID:后的数字]（只用素材行里给出的真实 ID，绝不编造；普通冒泡不必每条都加引用）。"
            )
            from .core.projector import make_temp_text_part as _mk_tmp_part
            anchor_part = _mk_tmp_part(style_anchor)
            extra_now = getattr(req, "extra_user_content_parts", None)
            if isinstance(extra_now, list):
                req.extra_user_content_parts = list(extra_now) + [anchor_part]
            else:
                req.extra_user_content_parts = [anchor_part]

            logger.info(
                f"{LOG} 已清理自主回合外部私聊场景/引用ID列表/禁静默指令/旧跨轮上下文并附加刷群风格锚点 | removed={removed}"
            )
        except Exception:
            logger.debug(f"{LOG} 清理自主回合外部注入异常（跳过）", exc_info=True)

    @filter.on_llm_response(priority=120)
    async def on_llm_response(
        self, event: AstrMessageEvent, resp: LLMResponse | None
    ) -> None:
        if resp is None or not cfg_bool(self._config, "enable", True):
            return
        try:
            rc = getattr(resp, "reasoning_content", None)
            if isinstance(rc, str) and rc.strip():
                clean_rc = rc.strip()
                chunks = event.get_extra("_habitat_resp_cot_chunks")
                if not isinstance(chunks, list):
                    chunks = []
                if not any(clean_rc in x or x in clean_rc for x in chunks):
                    chunks.append(clean_rc)
                event.set_extra("_habitat_resp_cot_chunks", chunks)
                event.set_extra("_habitat_resp_cot", "\n---\n".join(chunks))
        except Exception:
            pass

    @filter.on_decorating_result(priority=50)
    async def attach_habitat_pending_images(self, event: AstrMessageEvent) -> None:
        """Attach locally generated photos (wardrobe selfies / future craft renders & game boards) to outgoing result."""
        if not cfg_bool(self._config, "enable", True):
            return
        pending = event.get_extra("_habitat_pending_images")
        if not isinstance(pending, list) or not pending:
            return
        event.set_extra("_habitat_pending_images", [])
        imgs = []
        for raw_p in pending:
            p_str = str(raw_p or "").strip()
            if p_str and Path(p_str).is_file():
                imgs.append(MsgImage.fromFileSystem(p_str))
        if not imgs:
            return
        res = event.get_result()
        if res is None:
            event.set_result(event.chain_result(imgs))
            return
        chain = getattr(res, "chain", None)
        if isinstance(chain, list):
            chain.extend(imgs)
        else:
            event.set_result(event.chain_result(imgs))

    @_optional_filter_hook("on_agent_done", priority=-100)
    async def on_agent_done(
        self,
        event: AstrMessageEvent,
        run_context: Any,
        response: LLMResponse | None,
    ) -> None:
        if getattr(event, "source_id", "") == AUTONOMOUS_SOURCE_ID and self._autonomous is not None:
            was_stopped = bool(self._autonomous._active_stop_signal is not None and self._autonomous._active_stop_signal.is_set())
            self._autonomous._active_stop_signal = None
            try:
                self._autonomous.commit_browse_cursors_if_done(completed=not was_stopped)
            except Exception:
                pass

        if self._shutting_down or not cfg_bool(self._config, "enable", True):
            return
        if event.get_extra("_habitat_skip_turn") or self._is_blacklisted_event(event):
            return
        try:
            self._ensure_ready()
            if self._store is None:
                return
            is_auto = getattr(event, "source_id", "") == AUTONOMOUS_SOURCE_ID
            meta = event.get_extra("_habitat_turn_meta")
            if not isinstance(meta, dict):
                sender_id, sender_name, is_group = self._actor_from_event(event)
                meta = {
                    "run_id": make_id("run"),
                    "base_state_version": self._store.get_committed_snapshot().state_version,
                    "actor_id": "self" if is_auto else sender_id,
                    "actor_name": "星澜" if is_auto else sender_name,
                    "is_group": False if is_auto else is_group,
                    "umo": str(getattr(event, "unified_msg_origin", "") or ""),
                    "user_text": self._display_user_text_for_appraisal(event),
                    "is_autonomous": is_auto,
                }
            # Allocate monotonic turn_seq at turn completion (prevents slow CoT turns losing to quick chats)
            turn_seq = self._store.next_turn_seq()

            kept_silent = bool(
                event.get_extra("_suanle_silent_requested", False)
                or event.get_extra("_suanle_raw_silent_detected", False)
            )
            silent_reason = str(event.get_extra("_suanle_silent_reason", "") or "")
            start_idx = event.get_extra("_habitat_msg_start_idx")
            resp_cot = str(event.get_extra("_habitat_resp_cot", "") or "")

            ev = collect_turn_evidence(
                run_id=str(meta["run_id"]),
                umo=str(meta["umo"]),
                turn_seq=turn_seq,
                base_state_version=int(meta["base_state_version"]),
                actor_id=str(meta["actor_id"]),
                actor_name=str(meta["actor_name"]),
                is_group=bool(meta["is_group"]),
                user_text=str(meta["user_text"]),
                run_context=run_context,
                response=response,
                resp_cot_extra=resp_cot,
                kept_silent=kept_silent,
                silent_reason=silent_reason,
                start_msg_idx=start_idx if isinstance(start_idx, int) else None,
                is_autonomous=bool(meta.get("is_autonomous", is_auto)),
            )

            if not ev.is_autonomous:
                is_urgent = bool(event.get_extra("_habitat_is_emergency_or_task", False))
                reply_len = len(ev.assistant_text or "")
                turn_intensity = 0.25 if kept_silent else (0.85 + min(0.95, reply_len / 120.0))
                self._advance_biorhythm_now(
                    chat_turn_occurred=(not kept_silent),
                    turn_intensity=turn_intensity,
                    is_emergency_or_task=(is_urgent and not kept_silent),
                )

            if not self._should_extract_turn(ev):
                return
            self._track_task(self._process_turn_appraisal(ev))
        except Exception:
            logger.exception(f"{LOG} on_agent_done 派发评估失败（不影响主流程）")

    # ------------------------------------------------------------------
    # M2 通道 C：星澜自主空间工具（LLM Tools）
    # ------------------------------------------------------------------

    @filter.llm_tool(name="space_interact")
    async def tool_space_interact(
        self,
        event: AstrMessageEvent,
        action: str,
        target_event_id: str = "",
        target_surface: str = "",
        portions: int = 1,
        note: str = "",
    ) -> str:
        """处置你生活空间里的实物、茶水角冰箱、次元仓库奇物或桌面杂物（查看/吃/喝/摆上窗台书架/存冰箱或次元仓库/拆解摆件/扔垃圾桶清理）。
        多份装的水或食物每次 eat/drink 默认消耗 1 份；纪念品可用 place 摆到 windowsill/shelf/desk/bed_nook；可长期存放的水果零食可用 store_pantry 存冰箱；杂物/奇物/放坏的食物可用 trash 或 cleanup_stale 扔进垃圾桶清理！
        优先响应当前对话者递来的物件；与某人聊天时请勿顺手消耗另一窗口别人送来的礼物。
        穿戴饰品/叠穿衣物用 equip（target_surface 填槽名如 hairpin、necklace、wardrobe:outer，末尾加 :cosmetic 表示纯外观美容位），脱下用 unequip；家具/摆件正式摆入展示槽开启光环用 display（target_surface 填 shelf/windowsill/desk 或 display:shelf_0），收进仓库或丢弃光环会自动关闭。
        提示：工具返回的“已放入…（ev_…）”这类文字是系统给你的记账流水，不是要在聊天里念出来的话，回话时用你自己的日常口吻随口带过。

        Args:
            action(string): 要执行的动作：eat、drink、use（主动使用实用物品如雨伞/暖手宝/手电/保温杯/书）、place、store_pantry、move_fridge、move_vault、tidy、store、discard、trash、salvage、inspect、cleanup_stale，或 equip（穿戴）、unequip（脱下）、display（正式摆上展示槽）
            target_event_id(string): 可选，目标物件的 event_id 或名称；action 为 tidy 或 cleanup_stale 时可留空
            target_surface(string): place 时可填 windowsill/shelf/desk 等；equip 时填槽位名（如 hairpin、necklace、wardrobe:outer）；display 时填展示面或展示槽标识
            portions(number): 当 action 为 eat 或 drink 时本次消耗几份，默认为 1
            note(string): 可选，你自己的随手备注或清理原因
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        return self._tools_svc.space_interact(
            action=action,
            target_event_id=target_event_id,
            target_surface=target_surface,
            portions=portions,
            note=note,
        )

    @filter.llm_tool(name="world_explore")
    async def tool_world_explore(
        self,
        event: AstrMessageEvent,
        action: str,
        location_id: str = "",
        npc_id: str = "",
        message: str = "",
        event_id: str = "",
        gift_event_id: str = "",
        destination: str = "",
        poi_name: str = "",
        text: str = "",
        food_name: str = "",
    ) -> str:
        """外出探索、星湾小镇互动与次元传送门真实地理旅行的移动/体验工具。在家或小镇可用 go_to 去小镇场所、look 看周围、stroll 散步、gather 采集、fish 垂钓、talk 和居民聊天、join_event 参与小事件；用 portal_travel 开启次元传送门去真实城市或景点（destination 填「天津五大道」「杭州西湖」「大理洱海」等，留空随机去热门地），抵达真实目的地后可 go_poi 逛周边真实地点、sightsee 欣赏风景、try_local_food 品尝当地特色小吃、buy_souvenir 买纪念手信、write_note 用自己第一人称口吻写旅行手账、refresh_weather 刷新当地天气，玩完用 return_home 回海畔阁楼。看菜畦、播种浇水收获、逛店买卖和查小钱包请配合 world_market 工具；撑伞、开手电等实用物品用 space_interact(action="use")。

        Args:
            action(string): 要执行的动作：look（查看当前场所场景、在场居民与附近可去方向）、go_to（前往小镇场所）、return_home（返回海畔阁楼）、stroll（在当前场所散步）、gather（采集当前场所资源，如贝壳/野花/蘑菇）、fish（在海边/渔港/溪边抛竿或收竿，需鱼竿）、talk（和当前场所的 NPC 说话）、join_event（参与世界小事件）、portal_travel（开启次元传送门去真实城市/景点，地名填 destination）、go_poi（在当前真实目的地周边某个真实 POI 逛逛，填 poi_name）、sightsee（欣赏周围风景并记录见闻）、try_local_food（品尝当地特色小吃，可选 food_name）、buy_souvenir（买当地特色纪念手信带回）、write_note（把自己的旅行感想写进旅行手账，正文填 text，要用你自己的第一人称口吻写哦）、refresh_weather（刷新并查看当前真实目的地天气）
            location_id(string): 当 action 为 go_to 时填目标小镇地点：vil:plaza（小广场）、vil:park（海风公园）、vil:beach（月汐海滩）、vil:farm（农场）、vil:market（集市商店街）、vil:teahouse（街角茶馆）、vil:woods（后山树林）、vil:pier（旧渔港）或中文地名如「月汐海滩」「公园」「农场」；也可填 home 回家；go_poi 时也可作 POI 名称/序号兜底
            npc_id(string): 当 action 为 talk 时填小镇居民的 npc_id（如 npc_linjie、npc_heshen，可先 look 看在场居民）
            message(string): 当 action 为 talk 时填想对 NPC 说的话（自然口语即可）；write_note 时若 text 留空也可把想写手账的话填这里
            event_id(string): 当 action 为 join_event 时填要参与的事件 event_id（只有一个活跃事件时可留空自动参与）
            gift_event_id(string): 可选，当 action 为 talk 时顺手送给 NPC 的一件自己物品的 event_id
            destination(string): 当 action 为 portal_travel 时填想去的真实地名或景点名（如「天津五大道」「杭州西湖」「大理洱海」「哈尔滨中央大街」），留空则从热门/灵感目的地中随机选
            poi_name(string): 当 action 为 go_poi 时填周边真实 POI 的名字或序号（如「中央大街」「圣索菲亚教堂」或「2」）；try_local_food 时若 food_name 留空也可填想吃的菜名
            text(string): 当 action 为 write_note 时填想写进旅行手账的正文（用你自己的第一人称口吻写，不要写成系统播报）
            food_name(string): 可选，当 action 为 try_local_food 时指定想品尝的当地小吃/菜名，留空则自动品尝当地招牌特色
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        blacklist_fn = getattr(self, "_is_blacklisted_event", None)
        if callable(blacklist_fn) and blacklist_fn(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        fn_async = getattr(self._tools_svc, "world_explore_async", None)
        if callable(fn_async) and (inspect.iscoroutinefunction(fn_async) or asyncio.iscoroutinefunction(fn_async)):
            return await fn_async(
                action=action,
                location_id=location_id,
                npc_id=npc_id,
                message=message,
                event_id=event_id,
                gift_event_id=gift_event_id,
                destination=destination,
                poi_name=poi_name,
                text=text,
                food_name=food_name,
            )
        return self._tools_svc.world_explore(
            action=action,
            location_id=location_id,
            npc_id=npc_id,
            message=message,
            event_id=event_id,
            gift_event_id=gift_event_id,
        )

    @filter.llm_tool(name="world_market")
    async def tool_world_market(
        self,
        event: AstrMessageEvent,
        action: str,
        plot_index: int = -1,
        seed_name: str = "",
        shop_id: str = "",
        sku: str = "",
        target_event_id: str = "",
        portions: int = 1,
        item_name: str = "",
    ) -> str:
        """星湾小镇的菜畦种植（看菜畦/播种/浇水/收获）、商店逛街购物、出售变现与小钱包查询工具。出门去农场或商店街可用 world_explore(action="go_to", location_id=...)（如 vil:farm 农场、vil:market 集市）。这是星澜自己的零花钱与生活事务，不涉及情绪数值。

        Args:
            action(string): 要执行的动作：list_plots（查看 6 块菜畦状态和种子价格/生长时长参考）、plant（播种，填 seed_name；plot_index 填 -1 或不填时自动找第一块空地）、water（浇水，plot_index=-1 时自动给所有生长中的菜畦浇水）、harvest（收获，plot_index=-1 时自动收所有成熟菜畦）、list_shop（看当前场所店铺货架、价格、折扣和今日收购热潮，也可指定 shop_id 查看）、buy（购买商品，sku 可填货架 sku 或商品中文名）、sell（出售物品换星贝，用 target_event_id 或 item_name 指定）、sell_preview（查看当前可出售物品与参考单价）、wallet（查看小钱包余额、每日零花钱与最近 5 笔账目）
            plot_index(number): 菜畦编号（0 到 5 的整数，是地块序号不是别的数值）；填 -1 表示自动选空地/批量浇水/批量收成熟菜畦
            seed_name(string): 当 action 为 plant 时填种子名或作物名（如 小白菜种子、薄荷种子、番茄苗、草莓苗、向日葵种子）
            shop_id(string): 可选，指定商店 ID（shop_grocery 食材铺、shop_seed 种子铺、shop_daily 日用百货、shop_curio 寄卖行、shop_fishery 水产摊、shop_teahouse 茶咖屋）；list_shop 在店门前不填默认看当前店，buy 不填默认在当前店买
            sku(string): 当 action 为 buy 时填商品 sku（如 sku_xxx）或商品中文名（如「折叠雨伞」「草莓酱」），也可把商品中文名填在 item_name
            target_event_id(string): 当 action 为 sell 时填要出售物品的 event_id（可先用 sell_preview 查）
            portions(number): 当 action 为 buy 或 sell 时购买/出售份数，默认 1 份
            item_name(string): 可选，buy 或 sell 时也可直接填物品中文名代替 sku 或 target_event_id
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        blacklist_fn = getattr(self, "_is_blacklisted_event", None)
        if callable(blacklist_fn) and blacklist_fn(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        return self._tools_svc.world_market(
            action=action,
            plot_index=plot_index,
            seed_name=seed_name,
            shop_id=shop_id,
            sku=sku,
            target_event_id=target_event_id,
            portions=portions,
            item_name=item_name,
        )

    @filter.llm_tool(name="home_action")
    async def tool_home_action(
        self,
        event: AstrMessageEvent,
        action: str,
        corner: str = "",
        activity: str = "",
        hvac_mode: str = "",
        hvac_target_c: float | None = None,
        window_state: str = "",
    ) -> str:
        """查看自己的小屋总览（含室内温度/湿度/空调/开窗状态）、查看冰箱储备、在五个角落间移动，或开关空调暖气与窗户调节室温。

        Args:
            action(string): 要执行的动作，必须是 check_room、check_pantry、move_corner、do_ritual、set_hvac、set_window 之一
            corner(string): 当 action 为 move_corner 或 do_ritual 时填入角落ID：windowsill、tea_corner、desk、shelf、bed_nook
            activity(string): 可选，正在做的居家小事简述（如“泡了一杯热乌龙看窗外雨”）
            hvac_mode(string): 当 action 为 set_hvac 时填入：auto（恒温自动）、heat（制热）、cool（制冷）、off（关闭）
            hvac_target_c(number): 可选，当 action 为 set_hvac 时目标温度（16~30°C）
            window_state(string): 当 action 为 set_window 时填入：closed（关窗）、cracked_vent（留缝透气）、open（全开窗）
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        return self._tools_svc.home_action(
            action=action,
            corner=corner,
            activity=activity,
            hvac_mode=hvac_mode,
            hvac_target_c=hvac_target_c,
            window_state=window_state,
        )

    @filter.llm_tool(name="wardrobe_action")
    async def tool_wardrobe_action(
        self,
        event: AstrMessageEvent,
        action: str,
        outfit_name: str = "",
        outfit_prompt: str = "",
        preset: str = "",
        extra_prompt: str = "",
    ) -> str:
        """查看衣柜穿搭、换装、新增自定义穿搭，或联动生图插件拍一张符合此刻穿搭、所在小屋角落与窗外天色的生活留影。

        Args:
            action(string): 要执行的动作，必须是 list_outfits、change_outfit、create_outfit、take_home_photo 之一
            outfit_name(string): 当 action 为 change_outfit/create_outfit 时填入穿搭名称；take_home_photo 时可留空使用当前穿搭
            outfit_prompt(string): 仅当 action 为 create_outfit 时必填：英文服饰外貌描述（只写衣服与饰品，不改发色瞳色尾巴）
            preset(string): 可选，take_home_photo 使用的生图预设名（默认用当前穿搭关联预设，如 自拍 / 立绘 / 户外随手拍）
            extra_prompt(string): 可选，take_home_photo 时的动作、神情或镜头补充描述
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        act = (action or "").strip().lower()
        if act == "take_home_photo":
            ident = extract_platform_identity(
                event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
            )
            _, msg, _ = await self._tools_svc.take_home_photo(
                context=self.context,
                event=event,
                extra_prompt=extra_prompt,
                preset=preset,
                outfit_name=outfit_name,
                unified_msg_origin=ident.source_umo or None,
                sender_id=ident.actor_id if ident.source_umo else None,
                group_id=ident.group_id or None,
                is_admin=bool(event.is_admin()),
                caller_type="user" if ident.source_umo else "system",
                cooldown_sec=float(cfg_get(self._config, "photo_tool_cooldown_sec", 120.0) or 0.0),
            )
            return msg
        return self._tools_svc.wardrobe_action(
            action=act,
            outfit_name=outfit_name,
            outfit_prompt=outfit_prompt,
            preset=preset,
        )

    @filter.llm_tool(name="take_wardrobe_photo")
    async def tool_take_wardrobe_photo(
        self,
        event: AstrMessageEvent,
        extra_prompt: str = "",
        include_home_scene: bool = True,
        include_desk_props: bool = True,
        outfit_name: str = "",
        preset: str = "",
        aspect_ratio: str = "3:4",
    ) -> str:
        """【星澜当前穿搭自拍 / 小屋近照专用】当用户想看你现在穿着什么、此刻在小屋里干嘛、或要求用当前衣柜穿搭拍生活照/随手拍时，请显式调用本工具。
        若用户提供了参考图/引用图改图、指定其他特定服装（如星空裙/汉服）、或一般自由创意画图，请直接调用通用 `generate_image`，不要使用本工具。

        Args:
            extra_prompt(string): 可选，神情、动作、镜头或户外背景补充描述
            include_home_scene(boolean): 是否带入此刻所在小屋角落与天气光影，默认为 true；若要户外外景可设为 false
            include_desk_props(boolean): 是否顺便把桌边手头正放着的物件当成小道具（仅当 include_home_scene 为 true 时生效）
            outfit_name(string): 可选，指定衣柜里已解锁的穿搭名称，留空则自动穿当前衣服
            preset(string): 可选，生图预设名（如 自拍 / 立绘 / 户外随手拍），留空用当前穿搭关联预设
            aspect_ratio(string): 可选图片比例（如 3:4 / 1:1 / 16:9），默认 3:4
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        ident = extract_platform_identity(
            event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
        )
        _, msg, _ = await self._tools_svc.take_home_photo(
            context=self.context,
            event=event,
            extra_prompt=extra_prompt,
            preset=preset,
            outfit_name=outfit_name,
            include_home_scene=include_home_scene,
            include_desk_props=include_desk_props,
            aspect_ratio=aspect_ratio,
            unified_msg_origin=ident.source_umo or None,
            sender_id=ident.actor_id if ident.source_umo else None,
            group_id=ident.group_id or None,
            is_admin=bool(event.is_admin()),
            caller_type="user" if ident.source_umo else "system",
            cooldown_sec=float(cfg_get(self._config, "photo_tool_cooldown_sec", 120.0) or 0.0),
        )
        return msg

    @filter.llm_tool(name="craft_item")
    async def tool_craft_item(
        self,
        event: AstrMessageEvent,
        action: str,
        recipe_id: str = "auto",
        render_image: bool = False,
        share_in_reply: bool = False,
        custom_name: str = "",
        custom_lore: str = "",
        craft_times: int = 1,
    ) -> str:
        """查看原料储物箱与合成配方并制作手作或烹饪/烘焙/酿酒/调酒物品；除原有手作外，还支持 MC 组件配方数据包（按食材标签匹配、自定义菜名与赠言、smithing 升级）。

        Args:
            action(string): 要执行的动作：list_recipes、check_ingredients、craft（原有手作），或 list_pack（查组件配方包）、craft_pack（用组件数据包配方合成/做菜/烘焙/酿酒）
            recipe_id(string): 当 action 为 craft/craft_pack 时填配方ID或名称（craft 填 auto 自动挑选；list_pack 时可填关键词筛选）
            render_image(boolean): 可选，是否顺便调用生图插件渲染这件手作物品的效果图（仅原 handcraft 流程）
            share_in_reply(boolean): 可选，若已渲染出成品效果图，是否附在本轮回复里分享给对方看
            custom_name(string): 可选，craft_pack 时给成品写自定义名称（会写进组件 custom_name，不会与同名普通菜误合并）
            custom_lore(string): 可选，craft_pack 时附加一行风味手账/心意赠言到 lore 组件（送礼者与时间由系统批次表自动记录，勿手写）
            craft_times(number): 可选，craft_pack 时一次连续合成的批次数，默认 1
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        act = (action or "").strip().lower()
        if act in {"list_recipes", "check_ingredients"}:
            return self._tools_svc.craft_list_or_check(action=act)
        if act == "list_pack":
            return self._tools_svc.list_component_pack(keyword="" if recipe_id in {"", "auto"} else recipe_id)
        if act == "craft_pack":
            return self._tools_svc.craft_component_pack(
                recipe_id="" if recipe_id == "auto" else recipe_id,
                custom_name=custom_name or "",
                custom_lore=custom_lore or "",
                craft_times=max(1, int(craft_times or 1)),
            )
        if act == "craft":
            ident = extract_platform_identity(
                event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
            )
            _, msg, _ = await self._tools_svc.craft_and_optionally_render(
                recipe_id=recipe_id or "auto",
                render_image=bool(render_image),
                share_in_reply=bool(share_in_reply),
                context=self.context,
                event=event,
                unified_msg_origin=ident.source_umo or None,
                sender_id=ident.actor_id if ident.source_umo else None,
                group_id=ident.group_id or None,
                is_admin=ident.is_admin,
                caller_type="user" if ident.source_umo else "system",
            )
            return msg
        return f"不支持的合成动作 `{action}`；可选：list_recipes / check_ingredients / craft。"

    @filter.llm_tool(name="play_board_game")
    async def tool_play_board_game(
        self,
        event: AstrMessageEvent,
        action: str,
        game_type: str = "gomoku",
        move: str = "",
        mode: str = "",
        difficulty: str = "",
        bj_mode: str = "",
    ) -> str:
        """在星澜游戏角陪对方或群友玩视觉棋牌游戏：五子棋支持和星澜对战(vs_xinglan)/和脚本对战(vs_bot三档)/和群友对战(pvp)；黑白棋支持与星澜对战(vs_xinglan)/与群友对战(pvp)；21点支持1v1(solo_1v1)/星澜坐庄多人桌(multi_xinglan_dealer)/星澜GM发牌抽庄多人桌(multi_gm_player_dealer)。支持战术提示与查规则，每次操作均实时生成棋盘/牌桌画面并随回复发出。

        Args:
            action(string): 要执行的动作，必须是 start_or_move、start、move、hint、restart、status、rules 之一
            game_type(string): 游戏类型，必须是 gomoku（五子棋）、reversi（黑白棋）、blackjack（21点）之一
            move(string): 落子坐标或牌桌操作（五子棋/黑白棋填如 H8/D3/应战/摆擂；21点填 上桌/发牌/要牌/停牌/开牌）
            mode(string): 可选，棋类模式：vs_xinglan（和星澜对战）、vs_bot（和脚本对战）、pvp（和群友对战，星澜裁判）
            difficulty(string): 可选，五子棋脚本对战(vs_bot)难度：normal（普通）、hard（进阶）、master（大师）
            bj_mode(string): 可选，21点模式：solo_1v1（1v1）、multi_xinglan_dealer（星澜坐庄多人）、multi_gm_player_dealer（星澜GM发牌抽庄多人）
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        ident = extract_platform_identity(event)
        def_diff = difficulty or str(cfg_get(self._config, "game_default_gomoku_difficulty", "hard") or "hard")
        umo_s = ident.source_umo or "space:chat"
        bot_ov = ""
        if game_type in {"gomoku", "五子棋"} and action in {"start_or_move", "move"} and move:
            bot_ov = await self._pick_xinglan_gomoku_move(umo=umo_s, player_move=move)
        _, msg, _ = self._tools_svc.play_board_game(
            action=action,
            game_type=game_type,
            move=move,
            mode=mode,
            difficulty=def_diff,
            bj_mode=bj_mode,
            bot_override_coord=bot_ov,
            umo=umo_s,
            actor_id=ident.actor_id,
            actor_name=ident.actor_name,
            event=event,
        )
        return msg

    @filter.llm_tool(name="space_write_trace")
    async def tool_space_write_trace(
        self,
        event: AstrMessageEvent,
        content: str,
        trace_type: str = "diary",
        source_ref: str = "",
        scope_tag: str = "",
    ) -> str:
        """把真实想法记入你的空间日记，或把带来源的要事写进刻痕账本。

        Args:
            content(string): 要记下来的内容正文
            trace_type(string): diary（生活日记）或 scar（带出处刻痕）
            source_ref(string): 当 trace_type 为 scar 时必填：来源依据（例如聊天会话/文件行号）
            scope_tag(string): 作用域标签，如 #全局 或 #群:123456
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        ident = extract_platform_identity(event)
        default_scope = f"#群:{ident.group_id}" if ident.is_group and ident.group_id else f"#私聊:{ident.actor_id}"
        return self._tools_svc.space_write_trace(
            content=content,
            trace_type=trace_type,
            source_ref=source_ref,
            scope_tag=scope_tag,
            default_scope=default_scope,
        )

    @filter.llm_tool(name="inner_thought_manage")
    async def tool_inner_thought_manage(
        self,
        event: AstrMessageEvent,
        op: str,
        content: str = "",
        urge_reason: str = "",
        thought_id: str = "",
        minutes: float = DEFAULT_COOLDOWN_MINUTES,
    ) -> str:
        """管理你心里的隐性念头池，或在被人反复纠缠冒犯时给自己设立/解除冷静屏蔽边界。

        Args:
            op(string): 操作类型：念头操作为 add、resolve 或 list；边界屏蔽操作为 cooldown_user（把纠缠你的人加入全方位冷静屏蔽）、resume_user（解除对某人的冷静屏蔽）、list_cooldown（查看当前屏蔽中的人）
            content(string): op=add 时填写具体念头内容；op=cooldown_user 或 resume_user 时填写对方的纯数字 QQ 号（也可填 [At:12345] 形式）；op=cooldown_user 时可在 urge_reason 简述对方什么行为让你想躲开
            urge_reason(string): op=add 时填写为什么突然想到这件事；op=cooldown_user 时可填屏蔽原因
            thought_id(string): op=resolve 时填写要划掉的 thought_id
            minutes(number): op=cooldown_user 时填写冷静屏蔽分钟数（5~180，默认 45；到期自动恢复）
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        op_norm = str(op or "").strip().lower()
        if op_norm in {"cooldown_user", "resume_user", "list_cooldown"}:
            assert self._store is not None
            admin_ids = self._boundary_admin_ids()
            if op_norm == "cooldown_user":
                target_qq = extract_qq_from_text(content) or extract_qq_from_text(thought_id)
                ok_c, msg_c = set_actor_cooldown(
                    self._store, target_qq, minutes=minutes, reason=(urge_reason or "对方反复纠缠冒犯"),
                    admin_ids=admin_ids,
                )
                return msg_c
            if op_norm == "resume_user":
                target_qq = extract_qq_from_text(content) or extract_qq_from_text(thought_id)
                _ok, msg_r = clear_actor_cooldown(self._store, target_qq)
                return msg_r
            cds = read_active_cooldowns(self._store)
            if not cds:
                return "当前没有处于冷静屏蔽中的人。"
            now_t = time.time()
            lines = []
            for aid, info in cds.items():
                rem = max(1, int((float(info.get("until") or now_t) - now_t) / 60.0))
                lines.append(f"- {aid}：剩余约 {rem} 分钟（原因：{info.get('reason') or '未填写'}）")
            return "当前全方位冷静屏蔽中的人：\n" + "\n".join(lines)
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        ident = extract_platform_identity(
            event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
        )
        return self._tools_svc.inner_thought_manage(
            op=op, content=content, urge_reason=urge_reason, thought_id=thought_id,
            caller_is_admin=(ident.is_admin and not ident.is_group),
            caller_umo=ident.source_umo,
            caller_actor_id=ident.actor_id,
        )

    @filter.llm_tool(name="recall_peer_context")
    async def tool_recall_peer_context(
        self,
        event: AstrMessageEvent,
        target_query: str,
        limit: int = 5,
    ) -> str:
        """只读检索某位熟人或群友的交互档案及允许作用域内的历史记忆。

        Args:
            target_query(string): 对方昵称、QQ 号或群号
            limit(number): 最多返回的记忆条目数，默认 5
        """
        self._ensure_ready()
        assert self._tools_svc is not None
        if self._is_blacklisted_event(event):
            return "当前会话位于插件黑名单中，已保持静默隔离。"
        admin_qq = str(cfg_get(self._config, "admin_qq", "") or "").strip()
        ident = extract_platform_identity(event, admin_qq=admin_qq)
        is_admin_priv = ident.is_admin and (not ident.is_group)
        return self._tools_svc.recall_peer_context(
            target_query=target_query,
            current_umo=ident.source_umo,
            is_group=ident.is_group,
            is_admin_private=is_admin_priv,
            limit=max(1, int(limit)),
        )

    # ------------------------------------------------------------------
    # 管理命令组 /habitat 与 /mail_item
    # ------------------------------------------------------------------

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mail_item")
    async def cmd_mail_item(self, event: AstrMessageEvent, raw_json: str = ""):
        """[Admin] 结构化投喂道具包裹（物理与可供性协议）。"""
        self._ensure_ready()
        assert self._space_gm is not None
        admin_qq = str(cfg_get(self._config, "admin_qq", "") or "").strip()
        identity = extract_platform_identity(event, admin_qq=admin_qq)
        text = str(getattr(event, "message_str", "") or "").strip()
        payload = raw_json
        if not payload and " " in text:
            payload = text.split(maxsplit=1)[1]
        if not payload:
            yield event.plain_result("用法：/mail_item {\"id\":\"...\",\"name\":\"...\",\"description\":\"...\"}")
            return
        _, reply_txt = handle_mail_item_json(payload, identity=identity, space_gm=self._space_gm)
        yield event.plain_result(reply_txt)

    @filter.command_group("habitat")
    def habitat(self):
        """内生情感与虚拟生活空间管理命令"""
        pass

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("status")
    async def cmd_status(self, event: AstrMessageEvent):
        self._ensure_ready()
        assert self._store is not None and self._space_gm is not None
        stats = self._store.get_stats()
        h = self._extractor_health
        ext_line = (
            f"{h.provider_id} ({h.source})"
            if h and h.available
            else f"不可用 ({h.warning if h else 'unknown'})"
        )
        brk = self._breaker.status_dict()
        brk_line = (
            f"OPEN (冷却剩余 {brk['remaining_cooldown_sec']}s)"
            if brk["open"]
            else f"CLOSED (连续失败={brk['consecutive_failures']})"
        )
        auto_cid = self._store.get_runtime_meta("autonomous_cid", "未创建")
        lines = [
            f"InnerHabitat v{VERSION}",
            f"- 总开关: {cfg_bool(self._config, 'enable', True)} | 注入(AB): {self._is_inject_enabled()} | NL解析: {cfg_bool(self._config, 'nl_interaction_enabled', True)} | 自主环: {self._is_auto_enabled()}",
            f"- 空间根: {self._space_gm.root} | 隔离自主CID: {auto_cid[:12] if auto_cid != '未创建' else '未创建'}",
            f"- 数据库: {self._store.db_path}",
            f"- 辅助评估: {ext_line} | 熔断器: {brk_line}",
            f"- 证据统计: cot={stats['cot_ok']} | overt={stats['overt_ok']} | cas_rejected={stats['rejected']} | 经历节点={stats['episodes_active']}",
            f"- 空间 SSOT: 事件={stats['events_total']} (unseen={stats['events_unseen']}, seen={stats['events_seen_in_prompt']}) | 活跃物件={stats['items_active']} | 人物物证={stats['relations_count']}",
            f"- 状态版本: v{stats['state_version']} (turn_seq={stats['last_committed_turn_seq']})",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("mood")
    async def cmd_mood(self, event: AstrMessageEvent):
        self._ensure_ready()
        assert self._store is not None
        snap = self._store.get_committed_snapshot()
        ident = extract_platform_identity(event)
        peer_ctx = self._store.get_peer_context(ident.source_umo, ident.actor_id, max_age_sec=7200.0)
        active_dirs = [
            f"{DIRECTION_ZH.get(k, k)}({v.get('concern', '')})"
            for k, v in (snap.fast_tensions or {}).items()
            if isinstance(v, dict) and float(v.get("level", 0.0) or 0.0) >= 0.2
        ]
        loops = [
            str(lp.get("summary") or "")
            for lp in (snap.open_loops or [])
            if isinstance(lp, dict) and str(lp.get("summary") or "").strip()
        ]
        lines = [
            f"星澜当前内景快照 (v{snap.state_version} / seq={snap.last_committed_turn_seq})",
            f"- 心境余韵：{snap.mood_summary_text or '平稳无明显波澜'}",
            f"- 活跃关切：{'；'.join(active_dirs) if active_dirs else '暂无'}",
            f"- 未了挂念：{'；'.join(loops) if loops else '暂无'}",
            f"- 当前窗口/对象 ToM：{(peer_ctx or {}).get('other_intent_tom') or '无'} | 分寸：{(peer_ctx or {}).get('stance_hint') or '自然随心'}",
            f"- 异稳态调节：{snap.allostatic_drive or '未触发'}",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("glance")
    async def cmd_glance(self, event: AstrMessageEvent):
        self._ensure_ready()
        assert self._space_gm is not None
        if not self._space_gm.glance_file.exists():
            self._space_gm.rebuild_projections()
        text = self._space_gm.glance_file.read_text(encoding="utf-8")
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("rebuild")
    async def cmd_rebuild(self, event: AstrMessageEvent):
        self._ensure_ready()
        assert self._space_gm is not None
        res = self._space_gm.rebuild_projections()
        yield event.plain_result(
            f"已从 SQLite SSOT 幂等重建全部衍生投影："
            f"活跃物件={res['active_items']}，未处理信件={res['unseen_mail']}，"
            f"人物={res['relations']}，GLANCE字数={res['glance_chars']}。"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("ab")
    async def cmd_ab(self, event: AstrMessageEvent, mode: str = "status"):
        self._ensure_ready()
        val = (mode or "").strip().lower()
        if val in {"on", "1", "true", "开"}:
            self._set_inject_enabled(True)
            yield event.plain_result("已开启 InnerHabitat 临时体感注入（A/B=ON）。")
        elif val in {"off", "0", "false", "关"}:
            self._set_inject_enabled(False)
            yield event.plain_result("已关闭 InnerHabitat 临时体感注入（A/B=OFF，仅保留空间落账与评估）。")
        else:
            yield event.plain_result(
                f"当前 A/B 注入状态：{'ON' if self._is_inject_enabled() else 'OFF'}（用法：/habitat ab on|off）"
            )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("auto")
    async def cmd_auto(self, event: AstrMessageEvent, mode: str = "status"):
        self._ensure_ready()
        val = (mode or "").strip().lower()
        if val in {"on", "1", "true", "开"}:
            self._set_auto_enabled(True)
            yield event.plain_result("已开启 M3 自由自主环（时钟每轮检查内生冲动，不设聊天次数与对象硬上限）。")
        elif val in {"off", "0", "false", "关"}:
            self._set_auto_enabled(False)
            yield event.plain_result("已暂停 M3 自由自主环（仍可用 /habitat wake 手动唤醒单次检查）。")
        else:
            yield event.plain_result(
                f"当前自主环状态：{'ON' if self._is_auto_enabled() else 'OFF'}（用法：/habitat auto on|off）"
            )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("wake")
    async def cmd_wake(self, event: AstrMessageEvent):
        """[Admin] 立即触发一次隔离会话的自由自主生活回合（background_task 模式）。"""
        self._ensure_ready()
        assert self._autonomous is not None
        ok, msg = await self._autonomous.wake_once(reason="admin_manual_wake", force=True)
        yield event.plain_result(msg)

    async def run_manual_dream_guarded(self) -> tuple[bool, str, dict[str, Any]]:
        """OWNER-triggered manual dream with persistent force cooldown to stop click-spam paid LLM calls."""
        self._ensure_ready()
        assert self._store is not None and self._autonomous is not None
        now_ts = time.time()
        cd_sec = float(cfg_get(self._config, "dream_force_cooldown_sec", 1800.0) or 1800.0)
        last_ts = float(self._store.get_runtime_meta("last_manual_dream_force_ts", "0") or 0.0)
        if cd_sec > 0 and now_ts - last_ts < cd_sec:
            remain = int(cd_sec - (now_ts - last_ts))
            return False, f"距离上次手动做梦重评还不到冷却时间，请 {remain} 秒后再试（防止重复触发模型调用）。", {"reason": "manual_force_cooldown"}
        if getattr(self._autonomous, "_running_lock", None) is not None and self._autonomous._running_lock.locked():
            return False, "当前已有自主或整理回合在运行中，本次未触发做梦。", {"reason": "running_lock_busy"}
        self._store.set_runtime_meta("last_manual_dream_force_ts", str(now_ts))
        return await self._autonomous.trigger_dream_cycle(force=True)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("dream")
    async def cmd_dream(self, event: AstrMessageEvent):
        """[Admin] 立即运行一次夜间做梦重评（带手动冷却防刷，外部记忆插件整理默认不联动）。"""
        self._ensure_ready()
        ok_m, msg_m, _ = await self.run_manual_dream_guarded()
        yield event.plain_result(msg_m)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("quiet")
    async def cmd_quiet(self, event: AstrMessageEvent, target: str = ""):
        """[Admin] 精确诊断指定群号/UMO 及管理员的实时静默状态与昼夜节律。"""
        self._ensure_ready()
        assert self._quiet_resolver is not None and self._autonomous is not None
        circ = self._autonomous.current_circadian()
        q_arg = (target or "").strip()
        if not q_arg:
            target_umo = str(getattr(event, "unified_msg_origin", "") or "")
        elif ":" in q_arg:
            target_umo = q_arg
        else:
            target_umo = f"napcat:GroupMessage:{q_arg}"
        caller_id = str(event.get_sender_id() or "")
        st_for_caller = self._quiet_resolver.resolve_target(
            target_umo=target_umo, caller_actor_id=caller_id
        )
        st_for_bot = self._quiet_resolver.resolve_target(
            target_umo=target_umo, caller_actor_id=""
        )
        lines = [
            f"昼夜生物钟：{circ.phase} | {circ.description} | 今晚待做梦={circ.dream_due_tonight}",
            f"目标会话：{target_umo}",
            f"- 管理员本人发话判定：{'管理员豁免' if st_for_caller.admin_exempt else st_for_caller.reason}",
            f"- 自主外发/普通群友判定：{'静默中 (' + st_for_bot.reason + ')' if st_for_bot.active_for_target else ('管理员私聊豁免' if st_for_bot.admin_exempt else st_for_bot.reason)}",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("avoid")
    async def cmd_avoid(self, event: AstrMessageEvent, qq: str = "", minutes: float = DEFAULT_COOLDOWN_MINUTES):
        """[Admin] 帮星澜把某人加入全方位冷静屏蔽（如 /habitat avoid 123456 60）；不带 QQ 参数时列出当前名单。"""
        self._ensure_ready()
        assert self._store is not None
        target_qq = extract_qq_from_text(qq)
        if not target_qq:
            cds = read_active_cooldowns(self._store)
            if not cds:
                yield event.plain_result("当前没有处于全方位冷静屏蔽中的人。")
                return
            now_t = time.time()
            lines = [f"- {aid}：剩余约 {max(1, int((float(v.get('until') or now_t) - now_t)/60))} 分钟（{v.get('reason') or ''}）" for aid, v in cds.items()]
            yield event.plain_result("当前冷静屏蔽名单：\n" + "\n".join(lines))
            return
        _ok, msg = set_actor_cooldown(
            self._store, target_qq, minutes=minutes, reason="主人手动设置冷静回避", admin_ids=self._boundary_admin_ids()
        )
        yield event.plain_result(msg)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("unavoid")
    async def cmd_unavoid(self, event: AstrMessageEvent, qq: str = ""):
        """[Admin] 解除星澜对某人的全方位冷静屏蔽（如 /habitat unavoid 123456）。"""
        self._ensure_ready()
        assert self._store is not None
        target_qq = extract_qq_from_text(qq)
        _ok, msg = clear_actor_cooldown(self._store, target_qq)
        yield event.plain_result(msg)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("presence")
    async def cmd_presence(self, event: AstrMessageEvent, sub: str = "status", arg: str = ""):
        """[Admin] 查看 NapCat 连接与整机休眠记录：/habitat presence [status|probe|ack|sim_sleep <分钟>]"""
        self._ensure_ready()
        assert self._store is not None and self._space_gm is not None
        op = (sub or "status").strip().lower()
        if op == "probe":
            probe = await self._continuity.probe_napcat_platform(self.context)
            trans, _ = self._continuity.step_protocol_state(
                self._store, probe, surface_hours=float(max(1, cfg_int(self._config, "blackout_surface_hours", 2)))
            )
            self._space_gm.rebuild_projections()
            yield event.plain_result(
                f"NapCat 实时探测：{probe.status} | WS={probe.ws_connected} | QQ在线={probe.qq_online} | 状态变更={trans}\n详情：{probe.detail}"
            )
            return
        if op == "ack":
            cnt = self._store.acknowledge_blackout_windows(arg.strip())
            yield event.plain_result(f"已将 {cnt} 条盲区提示标记为已知晓。")
            return
        if op == "sim_sleep":
            mins = max(5, int(arg.strip() or 120)) if (arg.strip().isdigit() or not arg.strip()) else 120
            hib = ContinuityMonitor.reconcile_startup_hibernation(
                self._store,
                force_simulated_gap_sec=mins * 60.0,
                surface_hours=float(max(1, cfg_int(self._config, "blackout_surface_hours", 2))),
            )
            self._space_gm.rebuild_projections()
            yield event.plain_result(f"已注入模拟休眠记录：{hib.note if hib else '失败'}")
            return

        ps = self._continuity.protocol_snap
        wins = self._store.list_blackout_windows(limit=5)
        lines = [
            "通信与时间连续性状态：",
            f"- NapCat 协议端：{ps.status}（{ps.detail or '等待首轮探测'}）",
            f"- 本次连续运行：{format_duration_zh(time.time() - self._continuity.boot_ts)}",
            f"- 近期离线/休眠留档（共 {len(wins)} 条展示）：",
        ]
        for w in wins:
            lbl = "整机休眠" if w.kind == "hibernation" else "协议端掉线"
            lines.append(
                f"  · [{lbl}] {w.to_dict()['started_str']} ~ {w.to_dict()['ended_str']} ({format_duration_zh(w.duration_sec)})"
            )
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("blacklist")
    async def cmd_blacklist(self, event: AstrMessageEvent, sub: str = "list", target: str = ""):
        """[Admin] 管理会话黑名单：/habitat blacklist [list | add [UMO或群号] | remove [UMO或群号]]"""
        self._ensure_ready()
        op = (sub or "list").strip().lower()
        entries = normalize_blacklist_entries(cfg_get(self._config, "session_blacklist", []))
        cur_umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
        val = (target or "").strip() or cur_umo

        if op in {"add", "添加", "拉黑"}:
            if not val:
                yield event.plain_result("请提供要拉黑的会话 UMO 或群号。")
                return
            if val not in entries:
                entries.append(val)
                self._save_cfg_value("session_blacklist", entries)
            yield event.plain_result(f"已将「{val}」加入 InnerHabitat 会话黑名单（现共 {len(entries)} 项）。")
            return
        if op in {"remove", "del", "rm", "移出", "解除"}:
            if val in entries:
                entries = [x for x in entries if x != val]
                self._save_cfg_value("session_blacklist", entries)
                yield event.plain_result(f"已将「{val}」移出 InnerHabitat 会话黑名单。")
                return
            yield event.plain_result(f"黑名单中未找到精确匹配项「{val}」；当前共有 {len(entries)} 项。")
            return
        if not entries:
            yield event.plain_result("当前会话黑名单为空。用法：/habitat blacklist add [UMO或群号] / remove [UMO或群号]")
            return
        yield event.plain_result("当前会话黑名单：\n" + "\n".join(f"- {e}" for e in entries))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("relation")
    async def cmd_relation(self, event: AstrMessageEvent, sub: str = "view", target: str = "", val: str = ""):
        """[Admin] 查看或主观校准人物关系：/habitat relation [view <QQ> | pin <QQ> <阶段> | label <QQ> <标签> | calm <QQ>]"""
        self._ensure_ready()
        assert self._store is not None and self._space_gm is not None
        op = (sub or "view").strip().lower()
        aid = (target or "").strip() or str(event.get_sender_id() or "")
        if op == "pin":
            ok, b = self._store.calibrate_relation(aid, pinned_min_stage=(val or "").strip())
            self._space_gm.rebuild_projections()
            yield event.plain_result(
                f"已为 {b.display_name}({aid}) 设定保底阶段=「{b.pinned_min_stage or '不保底'}」，当前阶段=「{b.stage}」。"
                if ok and b is not None
                else f"未找到 {aid} 的人物档案。"
            )
            return
        if op == "label":
            ok, b = self._store.calibrate_relation(aid, relationship_label=(val or "").strip())
            self._space_gm.rebuild_projections()
            yield event.plain_result(
                f"已为 {b.display_name}({aid}) 设定主观关系标签=「{b.relationship_label or '空'}」。"
                if ok and b is not None
                else f"未找到 {aid} 的人物档案。"
            )
            return
        if op == "calm":
            ok, b = self._store.calibrate_relation(aid, reset_arc=True)
            self._space_gm.rebuild_projections()
            yield event.plain_result(
                f"已抚平 {b.display_name}({aid}) 的别扭/异常关系弧，恢复 steady 常态。"
                if ok and b is not None
                else f"未找到 {aid} 的人物档案。"
            )
            return
        b = self._store.get_relation_bond(aid)
        if b is None:
            yield event.plain_result(f"未找到 {aid} 的关系档案。")
            return
        ax = b.axes_dict()
        yield event.plain_result(
            f"人物关系档案 · {b.display_name} ({b.actor_id})\n"
            f"- 阶段：{b.stage}（峰值：{b.peak_stage}｜保底：{b.pinned_min_stage or '无'}｜标签：{b.relationship_label or '无'}）\n"
            f"- 关系弧：{b.bond_arc}{f' ({b.arc_reason})' if b.arc_reason else ''}\n"
            f"- 四维轴：熟稔={ax['familiarity']:.2f} ｜ 暖意={ax['warmth']:.2f} ｜ 信赖={ax['trust']:.2f} ｜ 默契={ax['playfulness']:.2f}\n"
            f"- 客观物证：交互={b.interact_count} ｜ 投喂={b.feed_count} ｜ 评估={b.judged_count}\n"
            f"- 印象笔记：{b.note or '暂无'}"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("gm")
    async def cmd_gm(
        self,
        event: AstrMessageEvent,
        sub: str = "issues",
        arg: str = "",
        rest: GreedyStr = GreedyStr,
    ):
        """[Admin] GM 运行观察、顾问问答与受控提案审批：
        /habitat gm [patrol | issues | report <issue_id> | proposals | apply <id> | dismiss <id> | rollback <id> | ask <问题>]
        """
        self._ensure_ready()
        assert self._store is not None
        sub_text = str(sub or "").strip()
        op = (sub_text or "issues").lower()
        arg_text = arg.strip() if isinstance(arg, str) else ""
        rest_text = rest.strip() if isinstance(rest, str) else ""
        arg_all = " ".join(x for x in (arg_text, rest_text) if x).strip()

        raw_msg = ""
        try:
            raw_val = event.get_message_str() or getattr(event, "message_str", "")
            raw_msg = (raw_val or "").strip() if isinstance(raw_val, str) else ""
        except Exception:
            fb = getattr(event, "message_str", "")
            raw_msg = fb.strip() if isinstance(fb, str) else ""

        third_tail = ""
        if raw_msg:
            m = re.search(r"^\S+\s+gm\s+\S+\s*(.*)$", raw_msg, re.IGNORECASE | re.DOTALL)
            if m:
                third_tail = (m.group(1) or "").strip()

        ask_ops = {"ask", "chat", "问"}
        known_ops = {
            "patrol", "issues", "report",
            *ask_ops,
            "proposals", "prop", "提案",
            "apply", "ok", "确认",
            "dismiss", "ignore", "no", "忽略",
            "rollback", "rb", "回滚",
        }

        if op == "patrol":
            res = await self.run_gm_patrol_now(trigger_kind="manual", force_llm=True)
            yield event.plain_result(
                f"GM 体检完成 [{res['health_level']}]（LLM归纳={'是' if res['llm_analyzed'] else '否'}）：\n"
                f"{res['summary_md']}\n"
                f"- 观察文件：{self._gm_obs_md_path()}"
            )
            return

        if op == "report" and (arg_text or third_tail):
            issue_id = arg_text or third_tail
            brief = export_issue_developer_brief(
                self._store,
                issue_id,
                config=self._config,
                log_path=self._gm_log_path(),
                version=VERSION,
            )
            yield event.plain_result(brief[:1800])
            return

        question = ""
        if op in ask_ops:
            question = third_tail or arg_all
        elif op not in known_ops and sub_text:
            # 允许直接输入 /habitat gm <问题> 或直接以 sub 传问题文本
            question = (sub_text + (" " + arg_all if arg_all else "")).strip()

        if question or op in ask_ops:
            if not question:
                yield event.plain_result("用法：/habitat gm ask <想问 GM 的问题>（例如：星澜今天为什么不爱说话？）")
                return
            gm_h = (
                self._refresh_gm_provider()
                if callable(getattr(self, "_refresh_gm_provider", None))
                else resolve_gm_provider(self.context, self._config, getattr(self, "_extractor_health", None))
            )
            if gm_h is None or not getattr(gm_h, "available", False) or not getattr(gm_h, "provider_id", ""):
                warning = str(getattr(gm_h, "warning", "") or "").strip() if gm_h is not None else ""
                detail = warning or "请先在插件设置中配置 gm_provider_id（或可用的 extractor_provider_id）"
                yield event.plain_result(f"GM 模型未就绪/当前不可用：{detail}")
                return
            try:
                sender_fn = getattr(event, "get_sender_id", None)
                sender_id = sender_fn() if callable(sender_fn) else "admin"
            except Exception:
                sender_id = "admin"
            session_id = f"qq:{sender_id or 'admin'}"
            svc_fn = getattr(self, "_build_gm_tools_svc", None)
            tools_svc = svc_fn() if callable(svc_fn) else None
            res = await GMAdvisor.chat(
                context=self.context,
                gm_health=gm_h,
                tools_svc=tools_svc,
                store=self._store,
                user_message=question,
                session_id=session_id,
            )
            if not res.get("ok"):
                yield event.plain_result(str(res.get("reply") or "GM 暂未能生成回答"))
                return
            reply = str(res.get("reply") or "").strip()[:1800] or "GM 暂未能生成回答"
            tool_names: list[str] = []
            for tr in res.get("tool_traces") or []:
                if isinstance(tr, dict):
                    tn = str(tr.get("tool") or tr.get("name") or tr.get("tool_name") or "").strip()
                else:
                    tn = str(getattr(tr, "tool", None) or getattr(tr, "name", None) or tr or "").strip()
                if tn and tn not in tool_names:
                    tool_names.append(tn)
            if tool_names:
                reply += "\n\n（GM 本轮调用了工具：" + ", ".join(tool_names)[:80] + "）"
            if res.get("degraded_fallback"):
                reply += "\n（提示：本轮子智能体工具循环异常/未完整取证，以上为回退内容）"
            yield event.plain_result(reply)
            return

        if op in {"proposals", "prop", "提案"}:
            props = list(self._store.list_gm_proposals() or [])
            if not props:
                yield event.plain_result("当前暂无 GM 调整提案。")
                return
            ordered = sorted(
                reversed(props),
                key=lambda x: 0 if str(x.get("status") or "").lower() == "pending" else 1,
            )
            shown = ordered[:10]
            lines = [f"GM 调整提案（共 {len(props)} 条，显示 {len(shown)} 条）："]
            for pr in shown:
                st = str(pr.get("status") or "unknown")
                pid_s = str(pr.get("proposal_id") or "?")
                at_s = str(pr.get("action_type") or "?")
                title_s = str(pr.get("title") or pr.get("summary") or "")
                lines.append(f"[{st}] {pid_s} | {at_s} | {title_s}")
            if any(str(pr.get("status") or "").lower() == "pending" for pr in props):
                lines.append("用 `/habitat gm apply <id>` 确认、`dismiss <id>` 忽略、`rollback <id>` 回滚已应用项")
            yield event.plain_result("\n".join(lines))
            return

        if op in {"apply", "ok", "确认", "dismiss", "ignore", "no", "忽略", "rollback", "rb", "回滚"}:
            raw_tokens = raw_msg.split() if raw_msg else []
            raw_last = raw_tokens[-1] if len(raw_tokens) >= 4 else ""
            pid = (arg_text or rest_text or raw_last).strip()
            if not pid:
                yield event.plain_result("用法：/habitat gm apply <proposal_id>（或 dismiss <id> 忽略、rollback <id> 回滚已应用项）")
                return
            if op in {"apply", "ok", "确认"}:
                from .plugin_api.web_api import apply_gm_proposal
                ok_r, msg_r = await apply_gm_proposal(self, pid)
            elif op in {"dismiss", "ignore", "no", "忽略"}:
                from .plugin_api.web_api import dismiss_gm_proposal
                ok_r, msg_r = await dismiss_gm_proposal(self, pid)
            else:
                from .plugin_api.web_api import rollback_gm_proposal
                ok_r, msg_r = await rollback_gm_proposal(self, pid)
            yield event.plain_result(("✅ " if ok_r else "❌ ") + str(msg_r or ""))
            return

        issues, total = self._store.list_gm_issues(status="active", limit=8)
        if not issues:
            yield event.plain_result("GM Issue 提案箱当前无未处理隐患（使用 `/habitat gm patrol` 可立即让 GM 体检一次）。")
            return
        lines = [f"GM 活跃 Issue 提案箱（共 {total} 条）："]
        for iss in issues:
            lines.append(f"- [{iss['severity']}] {iss['issue_id']} | {iss['title']}（命中 {iss['occurrences']} 次）")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("world")
    async def cmd_world(
        self,
        event: AstrMessageEvent,
        sub: str = "status",
        arg: str = "",
        rest: GreedyStr = GreedyStr,
    ) -> Any:
        """[Admin] 星湾小镇与外出世界管理：
        /habitat world [status | go <场所名或ID> | home | portal <地名> | trip | money | allowance <星贝整数> | give <星贝整数> [理由] | events]
        """
        self._ensure_ready()
        raw_sub = str(sub or "").strip()
        op = (raw_sub or "status").lower()
        alias_map = {
            "状态": "status",
            "去": "go",
            "前往": "go",
            "回家": "home",
            "回阁楼": "home",
            "钱包": "money",
            "账": "money",
            "零花钱": "allowance",
            "津贴": "allowance",
            "奖励": "give",
            "给钱": "give",
            "事件": "events",
            "传送门": "portal",
            "旅行": "trip",
            "旅途": "trip",
            "行程": "trip",
        }
        op = alias_map.get(op, op)
        arg_text = arg.strip() if isinstance(arg, str) else ""
        rest_text = rest.strip() if isinstance(rest, str) else ""
        arg_all = " ".join(x for x in (arg_text, rest_text) if x).strip()

        store = getattr(self, "_store", None)
        if store is None:
            store = getattr(getattr(self, "_space_gm", None), "store", None)
        if store is None or not callable(getattr(store, "world_engine", None)):
            yield event.plain_result("世界引擎尚未初始化完成，请稍后再试。")
            return
        we = store.world_engine()

        def _fmt_wallet_line(w: dict[str, Any]) -> str:
            today = datetime.fromtimestamp(time.time()).strftime("%Y-%m-%d")
            last_d = str(w.get("last_allowance_date") or "")
            st_txt = "今日已到账" if last_d == today else "今日未到账/跨天自动发"
            return (
                f"小钱包余额：{int(w.get('balance') or 0)} 星贝｜每日零花钱额度：{int(w.get('allowance_daily') or 0)} 星贝"
                f"（{st_txt}，最近发放日 {last_d or '暂无'}）"
            )

        def _fmt_ledger_rows(rows: list[dict[str, Any]]) -> list[str]:
            out: list[str] = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                try:
                    tstr = datetime.fromtimestamp(float(r.get("ts") or 0.0)).strftime("%m-%d %H:%M")
                except Exception:
                    tstr = "--"
                d = int(r.get("delta") or 0)
                dtxt = f"+{d}" if d >= 0 else f"{d}"
                label = str(r.get("item_name") or r.get("note") or r.get("kind") or "变动")
                ba = r.get("balance_after")
                out.append(f"- {tstr} {dtxt} 星贝｜{label}｜余 {ba} 星贝" if ba is not None else f"- {tstr} {dtxt} 星贝｜{label}")
            return out

        if op == "status":
            place_txt = str(we.describe_current_place() or "").strip()
            w = we.get_wallet() or {}
            plots = list(we.list_plots() or [])
            ripe_cnt = sum(1 for p in plots if isinstance(p, dict) and p.get("stage") == "ripe")
            lines = [
                "【星湾世界 · 当前状态】",
                place_txt or "暂无场所描述。",
                _fmt_wallet_line(w),
                f"菜畦成熟待收：{ripe_cnt} 畦（共 {len(plots) or 6} 畦）",
            ]
            try:
                evs = list(we.get_active_events() or [])[:5]
            except Exception:
                evs = []
            if evs:
                lines.append("活跃世界事件（最多显示 5 条）：")
                for e in evs:
                    lines.append(f"- {e.get('title')}（{e.get('event_id')}）")
            else:
                lines.append("当前暂无活跃世界事件。")
            text = "\n".join(lines)
            yield event.plain_result(text[:1700])
            return

        if op == "go":
            if not arg_all:
                yield event.plain_result("用法：/habitat world go <场所名或ID>（如 /habitat world go 月汐海滩 或 vil:park）")
                return
            _ok, msg = we.go_to(arg_all, now=time.time())
            yield event.plain_result(str(msg or ""))
            return

        if op == "home":
            _ok, msg = we.go_to("home", now=time.time())
            yield event.plain_result(str(msg or ""))
            return

        if op in {"money", "wallet"}:
            w = we.get_wallet() or {}
            lines = ["【小钱包与账本】", _fmt_wallet_line(w), "最近 10 条账本明细："]
            lines.extend(_fmt_ledger_rows(list(we.list_ledger(10) or [])) or ["- 暂无账目记录。"])
            yield event.plain_result("\n".join(lines)[:1700])
            return

        if op == "allowance":
            m = re.search(r"\d+", arg_all)
            if not m:
                yield event.plain_result("用法：/habitat world allowance <星贝整数>（如 /habitat world allowance 150）")
                return
            _ok, msg = we.set_allowance(int(m.group(0)))
            yield event.plain_result(str(msg or ""))
            return

        if op == "give":
            m = re.search(r"-?\d+", arg_all)
            if not m:
                yield event.plain_result("用法：/habitat world give <星贝整数> [理由]（如 /habitat world give 50 辛苦啦）")
                return
            delta = int(m.group(0))
            reason = (arg_all[: m.start()] + arg_all[m.end() :]).strip()
            _ok, msg = we.adjust_wallet(delta, reason or "管理员给的特别奖励")
            yield event.plain_result(str(msg or ""))
            return

        if op == "events":
            evs = list(we.get_active_events() or [])
            if not evs:
                yield event.plain_result("当前没有活跃的世界小事件。")
                return
            lines = ["【当前活跃世界小事件】"]
            for e in evs[:20]:
                if not isinstance(e, dict):
                    continue
                narrative = str(e.get("narrative_md") or "").strip()[:160]
                lines.append(
                    f"- 【{e.get('title')}】（event_id: `{e.get('event_id')}`）｜地点：{e.get('location_id')}｜状态：{e.get('status')}\n  {narrative}"
                )
            yield event.plain_result("\n".join(lines)[:1700])
            return

        if op == "portal":
            target = arg_all.strip()
            fn_portal = getattr(we, "portal_travel", None)
            if callable(fn_portal):
                res_p = fn_portal(target)
                if inspect.isawaitable(res_p):
                    res_p = await res_p
                _ok, msg = res_p
                yield event.plain_result(str(msg or ""))
            else:
                yield event.plain_result("次元传送门真实地图功能将在下一阶段开放，敬请期待～（当前可先让她用 world_explore 去星湾小镇逛逛）")
            return

        if op == "trip":
            trip = None
            try:
                fn_trip = getattr(we, "get_active_trip", None)
                trip = fn_trip() if callable(fn_trip) else None
            except Exception:
                trip = None
            if not trip or not isinstance(trip, dict):
                yield event.plain_result(
                    "当前没有在进行的次元旅行。可在广场或任意处用 `/habitat world portal <地名>` 开启一段真实地理旅行～"
                )
                return
            dest_name = str(trip.get("destination_name") or "未知目的地").strip() or "未知目的地"
            try:
                st_t = we.get_state() or {}
            except Exception:
                st_t = {}
            cur_loc = str(st_t.get("location_name") or st_t.get("location_id") or "旅途中")
            weather = trip.get("weather_json") or {}
            if isinstance(weather, str):
                try:
                    weather = json.loads(weather)
                except Exception:
                    weather = {}
            if not isinstance(weather, dict):
                weather = {}
            w_label = str(weather.get("weather_label") or weather.get("weather_zh") or weather.get("weather") or "暂无天气数据")
            temp_c = weather.get("temp_c")
            weather_txt = f"{w_label}，{temp_c}°C" if temp_c is not None and str(temp_c) != "" else w_label
            cultural = trip.get("cultural_json") or {}
            if isinstance(cultural, str):
                try:
                    cultural = json.loads(cultural)
                except Exception:
                    cultural = {}
            summary = str(cultural.get("summary") or "").strip() if isinstance(cultural, dict) else ""
            if len(summary) > 100:
                summary = summary[:100] + "…"
            pois = trip.get("pois_json") or []
            if isinstance(pois, str):
                try:
                    pois = json.loads(pois)
                except Exception:
                    pois = []
            poi_names: list[str] = []
            if isinstance(pois, list):
                for p in pois[:5]:
                    if isinstance(p, dict):
                        nm = str(p.get("name") or p.get("title") or "").strip()
                    else:
                        nm = str(p or "").strip()
                    if nm:
                        poi_names.append(nm)
            lines = [
                "【当前次元旅行 · 旅途实况】",
                f"目的地：{dest_name}",
                f"当前位置：{cur_loc}",
                f"当地天气：{weather_txt}",
            ]
            if summary:
                lines.append(f"人文简介：{summary}")
            if poi_names:
                lines.append("周边 POI：" + "、".join(poi_names))
            lines.append("想回家随时可用 return_home 或 `/habitat world home`。")
            yield event.plain_result("\n".join(lines)[:1700])
            return

        yield event.plain_result(
            "未知子命令。用法：/habitat world [status | go <场所名或ID> | home | portal <地名> | trip | money（或 wallet） | "
            "allowance <星贝整数> | give <星贝整数> [理由] | events]"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("browse")
    async def cmd_browse(self, event: AstrMessageEvent, arg: str = "") -> Any:
        """[Admin] 预览自主环下次刷群素材：/habitat browse [full]（纯本地只读预览，不推进游标、不调 LLM）"""
        self._ensure_ready()
        if self._chat_browse is None:
            yield event.plain_result("刷群浏览模块尚未就绪。")
            return
        block, _curs, stats = self._chat_browse.collect_preview(now=time.time(), commit=False)
        head = (
            f"自主刷群预览（只读预览，不推进游标、0 LLM）\n"
            f"- 开关={stats.get('enabled')} | 数据源={stats.get('source')}（archive=LivingArchive只读 / builtin=内景被动环形缓存）\n"
            f"- 覆盖活跃群={stats.get('groups_included')} 个 · 新消息合计={stats.get('total_new_group_msgs')} 条 · 提到你的群={stats.get('mentions_count')} 个\n"
            f"- 私聊未读待办={stats.get('private_unread_count')} 条 · 本次素材字符数={stats.get('block_chars')}"
        )
        want_full = str(arg or "").strip().lower() in {"full", "1", "完整", "all"}
        body = block or "（当前最近新鲜期内没有可展示的活跃群新消息或未读私聊。）"
        limit = 3200 if want_full else 1600
        if len(body) > limit:
            cut = body.rfind("\n", 0, limit)
            if cut < limit // 2:
                cut = limit
            head_b = head + "\n\n" + body[:cut] + f"\n…（还有 {len(body) - cut} 字，可加参数 full 查看）"
        else:
            head_b = head + "\n\n" + body
        yield event.plain_result(head_b)
        if len(body) > limit and want_full:
            yield event.plain_result("【刷群素材下半段】\n" + body[limit:limit + 3200])

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("bio")
    async def cmd_bio(self, event: AstrMessageEvent):
        """[Admin] 查看 Borbély 双过程生物钟、社交电量与当前调制参数。"""
        self._ensure_ready()
        assert self._store is not None
        bio = self._advance_biorhythm_now(chat_turn_occurred=False) or self._store.get_biorhythm_state()
        phys = self._store.get_physiology()
        rhythm_line, pace_line = BiorhythmEngine.render_non_numeric_cues(bio, phys)
        lines = [
            f"星澜实时生物钟状态（phase={bio.phase} | sleeping={bio.is_sleeping}）",
            f"- 睡眠压力 S={bio.sleep_pressure:.2f} | 昼夜节律 C={bio.circadian_drive:+.2f} | 起床惯性 W={bio.sleep_inertia:.2f} | 社交电量={bio.social_energy:.2f}",
            f"- 调制参数：reply_desire={bio.reply_desire:.2f} | 篇幅缩放={bio.budget_scale:.2f}x | 群插话阈值偏移={bio.attention_threshold_offset:+.2f} | 沉默倾向={bio.silence_tendency}",
            f"- 睡眠模式={cfg_get(self._config, 'sleep_behavior_mode', 'adaptive')} | 睡中叫醒次数={bio.woken_turns_during_sleep} | 睡眠碎片={bio.sleep_fragmentation:.2f}",
            f"- 自然体感：{rhythm_line}",
            f"- 说话节奏：{pace_line}",
        ]
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("home")
    async def cmd_home(self, event: AstrMessageEvent):
        """[Admin] 查看星澜小屋五角落布局、天气光影、摆件溯源与茶水角余量。"""
        self._ensure_ready()
        assert self._space_gm is not None
        self._space_gm.rebuild_projections()
        yield event.plain_result(self._space_gm.home_file.read_text(encoding="utf-8"))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("wardrobe")
    async def cmd_wardrobe(self, event: AstrMessageEvent, sub: str = "list", arg: str = ""):
        """[Admin] 管理衣柜与生图联动：/habitat wardrobe list | sync | change <名> | photo"""
        self._ensure_ready()
        assert self._store is not None and self._tools_svc is not None
        op = (sub or "list").strip().lower()
        if op == "sync":
            w = self._store.get_wardrobe_state()
            _, msg = WardrobeEngine.sync_to_image_generation(self.context, w)
            yield event.plain_result(msg)
            return
        if op == "change":
            msg = self._tools_svc.wardrobe_action(action="change_outfit", outfit_name=arg)
            yield event.plain_result(msg)
            return
        if op == "photo":
            ident = extract_platform_identity(
                event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
            )
            ok, msg, paths = await self._tools_svc.take_home_photo(
                context=self.context,
                event=event,
                extra_prompt=arg,
                unified_msg_origin=ident.source_umo or None,
                sender_id=ident.actor_id if ident.source_umo else None,
                group_id=ident.group_id or None,
                is_admin=ident.is_admin,
                caller_type="user" if ident.source_umo else "system",
            )
            if ok and paths:
                yield event.chain_result([MsgImage.fromFileSystem(p) for p in paths if Path(p).is_file()])
            else:
                yield event.plain_result(msg)
            return
        yield event.plain_result(self._tools_svc.wardrobe_action(action="list_outfits"))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("craft")
    async def cmd_craft(self, event: AstrMessageEvent, sub: str = "list", arg: str = ""):
        """[Admin] 合成工坊与原料查看：/habitat craft list | ingredients | make <配方名或auto> | render <配方名或auto>"""
        self._ensure_ready()
        assert self._tools_svc is not None
        op = (sub or "list").strip().lower()
        if op == "ingredients":
            yield event.plain_result(self._tools_svc.craft_list_or_check(action="check_ingredients"))
            return
        if op in {"make", "render"}:
            ident = extract_platform_identity(
                event, admin_qq=str(cfg_get(self._config, "admin_qq", "") or "").strip()
            )
            do_render = op == "render"
            ok, msg, detail = await self._tools_svc.craft_and_optionally_render(
                recipe_id=arg or "auto",
                render_image=do_render,
                share_in_reply=do_render,
                context=self.context,
                event=event,
                unified_msg_origin=ident.source_umo or None,
                sender_id=ident.actor_id if ident.source_umo else None,
                group_id=ident.group_id or None,
                is_admin=ident.is_admin,
                caller_type="user" if ident.source_umo else "system",
            )
            img_p = str(detail.get("craft_image_path") or "")
            if ok and do_render and img_p and Path(img_p).is_file():
                yield event.chain_result([MsgImage.fromFileSystem(img_p)])
            else:
                yield event.plain_result(msg)
            return
        yield event.plain_result(self._tools_svc.craft_list_or_check(action="list_recipes"))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("game")
    async def cmd_game(self, event: AstrMessageEvent, game_type: str = "rules", move: str = ""):
        """[Admin] 棋牌角状态、战绩、规则与测试：/habitat game [rules|status|history|gomoku|reversi|blackjack] [参数]"""
        self._ensure_ready()
        assert self._tools_svc is not None
        gt = (game_type or "rules").strip().lower()
        ident = extract_platform_identity(event)
        if gt in {"rules", "规则"}:
            yield event.plain_result(self._tools_svc.play_board_game(action="rules", game_type=move)[1])
            return
        if gt in {"status", "状态"}:
            ok, msg, img_p = self._tools_svc.play_board_game(
                action="status", game_type=move, umo=ident.source_umo or "space:admin"
            )
            if img_p and Path(img_p).is_file():
                from astrbot.api.message_components import Plain
                yield event.chain_result([MsgImage.fromFileSystem(img_p), Plain(msg)])
            else:
                yield event.plain_result(msg)
            return
        if gt in {"history", "历史", "战绩"}:
            _, msg, _ = self._tools_svc.play_board_game(action="history", game_type=move)
            yield event.plain_result(msg)
            return
        ok, msg, img_p = self._tools_svc.play_board_game(
            action="start_or_move",
            game_type=gt,
            move=move,
            difficulty=str(cfg_get(self._config, "game_default_gomoku_difficulty", "hard") or "hard"),
            umo=ident.source_umo or "space:admin",
            actor_id=ident.actor_id,
            actor_name=ident.actor_name,
        )
        if img_p and Path(img_p).is_file():
            from astrbot.api.message_components import Plain
            yield event.chain_result([MsgImage.fromFileSystem(img_p), Plain(msg)])
        else:
            yield event.plain_result(msg)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("supply")
    async def cmd_supply(self, event: AstrMessageEvent, sub: str = "list", arg: str = ""):
        """[Admin] 管理定时补给排班：/habitat supply list | preset | run <id> | toggle <id> | remove <id>"""
        self._ensure_ready()
        assert self._store is not None and self._space_gm is not None
        if self._supply_scheduler is None:
            self._supply_scheduler = SupplyScheduler(self._store, self._space_gm)
        op = (sub or "list").strip().lower()
        target = (arg or "").strip()

        if op == "preset":
            presets = preset_supply_rules()
            for r in presets:
                self._store.create_supply_rule(r)
            yield event.plain_result(f"已导入 {len(presets)} 条默认空间补给预设（早间温水、茶水角矿泉水、海盐饼干、缺水兜底）。")
            return
        if op == "run":
            if not target:
                msgs = self._supply_scheduler.tick()
                yield event.plain_result("补给巡检执行结果：\n" + ("\n".join(msgs) if msgs else "当前无到期或满足条件的补给规则。"))
                return
            rule = self._store.get_supply_rule(target)
            if rule is None:
                yield event.plain_result(f"未找到补给规则 `{target}`。")
                return
            ok, msg = self._supply_scheduler.fire_rule(rule, force=True)
            yield event.plain_result(msg)
            return
        if op == "toggle" and target:
            rule = self._store.get_supply_rule(target)
            if rule is None:
                yield event.plain_result(f"未找到补给规则 `{target}`。")
                return
            self._store.set_supply_rule_enabled(target, not rule.enabled)
            yield event.plain_result(f"已将「{rule.title}」切换为 {'启用' if not rule.enabled else '暂停'}。")
            return
        if op == "remove" and target:
            ok = self._store.delete_supply_rule(target)
            yield event.plain_result(f"已删除规则 `{target}`。" if ok else f"未找到规则 `{target}`。")
            return

        rules = self._store.list_supply_rules()
        pantry = self._store.get_pantry_items()
        lines = [
            f"茶水角长期储备（{len(pantry)} 种）："
            + ("；".join(f"{p.display_name}({p.servings_remaining}/{p.servings_total}份)" for p in pantry) or "暂无"),
            f"定时补给规则（{len(rules)} 条）：",
        ]
        for r in rules:
            st = "启用" if r.enabled else "暂停"
            lines.append(
                f"- [{st}] {r.title} (`{r.rule_id}`) | {r.trigger_type}={r.trigger_value} → {r.display_name}×{r.servings} ({r.location}, 上限{r.max_stock})"
            )
        if not rules:
            lines.append("- （暂无规则；发送 `/habitat supply preset` 可一键导入推荐补给方案，或在 WebUI「星澜的小屋」可视化配置）")
        yield event.plain_result("\n".join(lines))

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("test_event")
    async def cmd_test_event(self, event: AstrMessageEvent, item_name: str = "热腾腾的白米饭"):
        self._ensure_ready()
        assert self._space_gm is not None
        ident = extract_platform_identity(event)
        eid = make_id("evt")
        ev = SpaceEvent(
            event_id=eid,
            ts=time.time(),
            kind="feed",
            actor_id=ident.actor_id,
            actor_name=ident.actor_name,
            source_umo=ident.source_umo or "manual:test",
            trust_tier=ident.trust_tier,
            item_key="test_feed",
            display_name=item_name,
            payload={"raw_text": f"/habitat test_event {item_name}"},
            idempotency_key=f"{ident.source_umo}:{ident.message_id}:{eid}",
        )
        created, real_eid = self._space_gm.record_external_event(
            ev,
            create_item={
                "physical_props": {
                    "temp": "hot",
                    "portion": "standard",
                    "sensory": "刚端上来还冒着微热气",
                    "freshness_half_life_sec": 3600,
                },
                "affordances": ["eat", "leave_on_desk", "save_for_later"],
                "location": "desk",
            },
            physiology_delta={"warmth_stimulus": "手边多了温热感"},
        )
        yield event.plain_result(
            f"M0 测试事件写入{'成功' if created else '幂等复用'}：{real_eid}（{item_name}），已同步更新 GLANCE 与桌面投影。"
        )

    @staticmethod
    def _guide_card_path() -> Path:
        return Path(__file__).resolve().parent / "assets" / "xinglan_guide_card.png"

    async def _send_guide_card_event(self, event: AstrMessageEvent) -> None:
        from astrbot.api.message_components import Plain

        p = self._guide_card_path()
        caption = "哒哒～这是星澜亲手整理的小屋互动说明书，点开大图看看平时在群里都能怎么找我玩呀✨"
        if p.is_file():
            await event.send(event.chain_result([MsgImage.fromFileSystem(str(p)), Plain(caption)]))
        else:
            await event.send(
                event.plain_result(
                    "唔…说明书卡片图好像刚好没放到 assets 目录里！平时可以 @星澜 给我投喂吃的喝的、摸摸头，或者用 `%喂` / `%五子棋` / `%黑白棋` / `%21点` / `%空间` 来找我玩呀～"
                )
            )

    @habitat.command("guide")
    async def cmd_guide(self, event: AstrMessageEvent):
        """查看面向群友的星澜小屋互动说明书图文卡片"""
        from astrbot.api.message_components import Plain

        p = self._guide_card_path()
        caption = "哒哒～这是星澜亲手整理的小屋互动说明书，点开大图看看平时在群里都能怎么找我玩呀✨"
        if p.is_file():
            yield event.chain_result([MsgImage.fromFileSystem(str(p)), Plain(caption)])
        else:
            yield event.plain_result(
                "平时可以在群里 @星澜 给我投喂零食饮品、摸摸头，或发 `%喂` / `%摸头` / `%五子棋` / `%黑白棋` / `%21点` / `%空间` 来找我玩呀～"
            )

    @habitat.command("说明书")
    async def cmd_guide_zh(self, event: AstrMessageEvent):
        """/habitat 说明书（同 /habitat guide）"""
        async for res in self.cmd_guide(event):
            yield res

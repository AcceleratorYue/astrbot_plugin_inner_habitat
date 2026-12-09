from __future__ import annotations

from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .core.config_utils import cfg_bool, cfg_get, cfg_int, resolve_extractor_provider
from .core.memory_field import MemoryFieldStore
from .core.models import ExtractorHealth, SpaceEvent, make_id
from .core.projector import Projector
from .core.space_gm import SpaceGM

PLUGIN_NAME = "astrbot_plugin_inner_habitat"
VERSION = "0.1.0"
LOG = "[InnerHabitat]"


class InnerHabitatPlugin(Star):
    """AstrBot 内生情感与虚拟生活空间插件（M0 基础设施与零破坏注入）。"""

    def __init__(self, context: Context, config: Any | None = None) -> None:
        super().__init__(context)
        self._config = config if config is not None else {}
        self._store: MemoryFieldStore | None = None
        self._space_gm: SpaceGM | None = None
        self._projector: Projector | None = None
        self._extractor_health: ExtractorHealth | None = None
        self._data_dir: Path | None = None
        self._inject_override: bool | None = None
        self._initialized = False
        logger.info(f"{LOG} 插件 v{VERSION} 已实例化")

    async def initialize(self) -> None:
        self._ensure_ready()
        if self._extractor_health is not None:
            h = self._extractor_health
            if h.available and not h.warning:
                logger.info(
                    f"{LOG} v{VERSION} 就绪 | data={self._data_dir} | "
                    f"space={self._space_gm.root if self._space_gm else '?'} | "
                    f"extractor={h.provider_id} ({h.source})"
                )
            elif h.available:
                logger.warning(
                    f"{LOG} v{VERSION} 就绪（辅助模型走回退链）| extractor={h.provider_id} | {h.warning}"
                )
            else:
                logger.warning(f"{LOG} v{VERSION} 启动自检降级：{h.warning}")

    async def terminate(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None
        self._initialized = False
        logger.info(f"{LOG} 插件 v{VERSION} 已清理并关闭存储")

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

    def _ensure_ready(self) -> None:
        if self._initialized and self._store is not None and self._space_gm is not None:
            return
        self._data_dir = self._resolve_data_dir()
        self._store = MemoryFieldStore(self._data_dir / "habitat.db")
        space_root = Path(str(cfg_get(self._config, "space_root") or r"D:\XingLan_Space"))
        self._space_gm = SpaceGM(space_root, self._store)
        self._space_gm.ensure_dirs_and_agent_files()
        self._space_gm.rebuild_projections()
        self._projector = Projector(
            self._store,
            max_chars=cfg_int(self._config, "max_inject_chars", 380),
            inject_minimal_when_neutral=cfg_bool(
                self._config, "inject_minimal_when_neutral", False
            ),
        )
        self._extractor_health = resolve_extractor_provider(self.context, self._config)
        self._initialized = True

    def _is_inject_enabled(self) -> bool:
        if self._inject_override is not None:
            return self._inject_override
        return cfg_bool(self._config, "inject_enabled", True)

    def _set_inject_enabled(self, enabled: bool) -> None:
        self._inject_override = enabled
        if isinstance(self._config, dict):
            self._config["inject_enabled"] = enabled
        else:
            try:
                self._config["inject_enabled"] = enabled
            except Exception:
                setattr(self._config, "inject_enabled", enabled)
        saver = getattr(self._config, "save_config", None)
        if callable(saver):
            try:
                saver()
            except Exception:
                logger.warning(f"{LOG} 保存 inject_enabled 配置失败", exc_info=True)

    @staticmethod
    def _actor_from_event(event: AstrMessageEvent) -> tuple[str, str, bool]:
        sender_id = ""
        sender_name = ""
        is_group = False
        try:
            sender_id = str(event.get_sender_id() or "")
        except Exception:
            sender_id = ""
        try:
            sender_name = str(event.get_sender_name() or "")
        except Exception:
            sender_name = ""
        try:
            is_group = event.is_private_chat() is False
        except Exception:
            is_group = False
        return sender_id, sender_name or sender_id or "访客", is_group

    # ------------------------------------------------------------------
    # LLM 请求前临时体感注入（优先级 5000：避开 -10，早于 AstrNa(1000)）
    # ------------------------------------------------------------------

    @filter.on_llm_request(priority=5000)
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        if not self._is_inject_enabled():
            return
        try:
            self._ensure_ready()
            if self._projector is None or self._store is None:
                return
            sender_id, sender_name, is_group = self._actor_from_event(event)
            surfaced_ids = self._projector.inject_into_request(
                req,
                actor_id=sender_id,
                actor_name=sender_name,
                is_group=is_group,
            )
            if surfaced_ids:
                self._store.mark_events_seen(surfaced_ids)
            if cfg_bool(self._config, "debug_log", True) and surfaced_ids:
                logger.info(
                    f"{LOG} 已注入临时内景块 | umo={getattr(event, 'unified_msg_origin', '')} | "
                    f"surfaced={len(surfaced_ids)}"
                )
        except Exception:
            logger.exception(f"{LOG} on_llm_request 注入异常（已放行主流程）")

    # ------------------------------------------------------------------
    # 管理与验证命令组 /habitat
    # ------------------------------------------------------------------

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
        lines = [
            f"InnerHabitat v{VERSION}",
            f"- 总开关: {cfg_bool(self._config, 'enable', True)} | 注入(AB): {self._is_inject_enabled()} | 中性极简: {cfg_bool(self._config, 'inject_minimal_when_neutral', False)}",
            f"- 空间根: {self._space_gm.root}",
            f"- 数据库: {self._store.db_path}",
            f"- 辅助评估自检: {ext_line}",
            f"- SSOT 统计: 事件={stats['events_total']} (unseen={stats['events_unseen']}, seen={stats['events_seen_in_prompt']}) | 活跃物件={stats['items_active']} | 人物物证={stats['relations_count']}",
            f"- 状态版本: v{stats['state_version']} (turn_seq={stats['last_committed_turn_seq']})",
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
            yield event.plain_result("已关闭 InnerHabitat 临时体感注入（A/B=OFF，仅保留空间落账）。")
        else:
            yield event.plain_result(f"当前 A/B 注入状态：{'ON' if self._is_inject_enabled() else 'OFF'}（用法：/habitat ab on|off）")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @habitat.command("test_event")
    async def cmd_test_event(self, event: AstrMessageEvent, item_name: str = "热腾腾的白米饭"):
        """[M0测试] 从平台锚定身份写入一笔可控物理投喂事件并重建投影。"""
        self._ensure_ready()
        assert self._space_gm is not None
        sender_id, sender_name, _ = self._actor_from_event(event)
        umo = str(getattr(event, "unified_msg_origin", "") or "manual:test")
        msg_id = str(getattr(getattr(event, "message_obj", None), "message_id", "") or make_id("msg"))
        eid = make_id("evt")
        ev = SpaceEvent(
            event_id=eid,
            ts=__import__("time").time(),
            kind="feed",
            actor_id=sender_id or "admin",
            actor_name=sender_name,
            source_umo=umo,
            trust_tier="admin",
            item_key="test_feed",
            display_name=item_name,
            payload={"raw_text": f"/habitat test_event {item_name}"},
            idempotency_key=f"{umo}:{msg_id}:{eid}",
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

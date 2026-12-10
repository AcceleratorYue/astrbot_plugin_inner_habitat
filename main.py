from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .core.affect_engine import DIRECTION_ZH, AffectEngine
from .core.config_utils import cfg_bool, cfg_get, cfg_int, resolve_extractor_provider
from .core.cot_extractor import (
    ExtractorCircuitBreaker,
    collect_turn_evidence,
    run_appraisal_extraction,
)
from .core.memory_field import MemoryFieldStore
from .core.models import ExtractorHealth, SpaceEvent, TurnEvidence, make_id
from .core.projector import Projector
from .core.space_gm import SpaceGM

PLUGIN_NAME = "astrbot_plugin_inner_habitat"
VERSION = "0.2.0"
LOG = "[InnerHabitat]"


def _optional_filter_hook(name: str, **kwargs: Any):
    hook = getattr(filter, name, None)
    if callable(hook):
        return hook(**kwargs)

    def decorator(func):
        return func

    return decorator


class InnerHabitatPlugin(Star):
    """AstrBot 内生情感与虚拟生活空间插件（M0+M1：双轨 CoT 评估与异稳态闭环）。"""

    def __init__(self, context: Context, config: Any | None = None) -> None:
        super().__init__(context)
        self._config = config if config is not None else {}
        self._store: MemoryFieldStore | None = None
        self._space_gm: SpaceGM | None = None
        self._projector: Projector | None = None
        self._extractor_health: ExtractorHealth | None = None
        self._breaker = ExtractorCircuitBreaker(failure_threshold=3, cooldown_sec=600.0)
        self._data_dir: Path | None = None
        self._inject_override: bool | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._eval_sem: asyncio.Semaphore | None = None
        self._shutting_down = False
        self._initialized = False
        logger.info(f"{LOG} 插件 v{VERSION} 已实例化")

    async def initialize(self) -> None:
        self._shutting_down = False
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
        self._shutting_down = True
        pending = list(self._bg_tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._bg_tasks.clear()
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
        if self._eval_sem is None:
            self._eval_sem = asyncio.Semaphore(2)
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

    def _should_extract_turn(self, ev: TurnEvidence) -> bool:
        mode = str(cfg_get(self._config, "extraction_mode", "every_turn") or "every_turn")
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

    async def _process_turn_appraisal(self, ev: TurnEvidence) -> None:
        if self._shutting_down or self._store is None or self._space_gm is None:
            return
        if self._extractor_health is None or not self._extractor_health.available:
            return
        if not self._breaker.allow():
            if cfg_bool(self._config, "debug_log", True):
                logger.debug(f"{LOG} 熔断器开启中，跳过本轮情绪评估 turn_seq={ev.turn_seq}")
            return

        sem = self._eval_sem or asyncio.Semaphore(2)
        async with sem:
            if self._shutting_down:
                return
            try:
                if ev.actor_id:
                    self._store.touch_relation_on_chat(
                        actor_id=ev.actor_id,
                        actor_name=ev.actor_name,
                        ts=ev.created_at,
                    )
                prev_snap = self._store.get_committed_snapshot()
                rel = self._store.get_relation(ev.actor_id)
                rel_summary = ""
                if rel is not None:
                    rel_summary = f"关系阶段：{rel.get('stage', '初见')}（交互{rel.get('interact_count', 1)}次，投喂{rel.get('feed_count', 0)}次）"
                loop_texts = [
                    str(x.get("summary") or "")
                    for x in (prev_snap.open_loops or [])
                    if isinstance(x, dict) and str(x.get("summary") or "").strip()
                ]

                appraisal = await run_appraisal_extraction(
                    self.context,
                    self._extractor_health,
                    ev,
                    prev_expectation=prev_snap.last_expectation,
                    relation_summary=rel_summary,
                    active_open_loops=loop_texts,
                )
                if not appraisal.valid:
                    tripped = self._breaker.record_failure(appraisal.reject_reason)
                    logger.warning(
                        f"{LOG} 评估萃取未通过 | turn_seq={ev.turn_seq} reason={appraisal.reject_reason} "
                        f"breaker_tripped={tripped}"
                    )
                    return

                self._breaker.record_success()
                now = time.time()
                # Re-read latest committed snapshot immediately before state transition
                latest_snap = self._store.get_committed_snapshot()
                new_snap, ep_meta = AffectEngine.evolve_snapshot(
                    latest_snap,
                    appraisal,
                    ev,
                    now=now,
                )

                audit_payload = {
                    "cot_sha1": ev.cot_sha1,
                    "cot_chars": ev.cot_chars,
                    "kept_silent": ev.kept_silent,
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
                    evidence_mode=ev.evidence_mode,
                    new_snapshot=new_snap,
                    audit_payload=audit_payload,
                )
                if not accepted:
                    logger.info(
                        f"{LOG} 异步评估已过期丢弃（CAS）| turn_seq={ev.turn_seq} reason={reject_reason}"
                    )
                    return

                if not appraisal.is_emotionally_neutral or ep_meta["ape_level"] == "sharp_gap":
                    self._store.insert_affect_episode(
                        episode_id=make_id("ep"),
                        ts=now,
                        umo=ev.umo,
                        actor_id=ev.actor_id,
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
                if ep_meta["ape_level"] == "sharp_gap" and ev.actor_id:
                    self._store.reconsolidate_on_ape(actor_id=ev.actor_id, ts=now)

                # Digest-only write to 内景/判断摘要.jsonl (NEVER raw CoT)
                self._space_gm.append_judge_digest(
                    {
                        "schema": "inner_habitat.judge_digest/1",
                        "ts": now,
                        "run_id": ev.run_id,
                        "turn_seq": ev.turn_seq,
                        "state_version": new_ver,
                        "umo": ev.umo,
                        "actor": {"id": ev.actor_id, "name": ev.actor_name},
                        "evidence_mode": ev.evidence_mode,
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
                        f"cot_chars={ev.cot_chars} concerns={len(appraisal.salient_concerns)} "
                        f"ape={ep_meta['ape_level']} neutral={appraisal.is_emotionally_neutral}"
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(f"{LOG} 异步评估任务执行异常 turn_seq={ev.turn_seq}")

    # ------------------------------------------------------------------
    # 运行时四段钩子协同
    # ------------------------------------------------------------------

    @filter.on_llm_request(priority=5000)
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        try:
            self._ensure_ready()
            if self._projector is None or self._store is None:
                return
            sender_id, sender_name, is_group = self._actor_from_event(event)
            umo = str(getattr(event, "unified_msg_origin", "") or "")
            user_text = str(getattr(req, "prompt", None) or getattr(event, "message_str", "") or "")

            turn_seq = self._store.next_turn_seq()
            base_ver = self._store.get_committed_snapshot().state_version
            event.set_extra(
                "_habitat_turn_meta",
                {
                    "run_id": make_id("run"),
                    "turn_seq": turn_seq,
                    "base_state_version": base_ver,
                    "actor_id": sender_id,
                    "actor_name": sender_name,
                    "is_group": is_group,
                    "umo": umo,
                    "user_text": user_text,
                },
            )

            if not self._is_inject_enabled():
                return

            surfaced_ids = self._projector.inject_into_request(
                req,
                actor_id=sender_id,
                actor_name=sender_name,
                is_group=is_group,
                current_umo=umo,
            )
            if surfaced_ids:
                self._store.mark_events_seen(surfaced_ids)
            if cfg_bool(self._config, "debug_log", True) and surfaced_ids:
                logger.info(
                    f"{LOG} 已注入临时内景块 | umo={umo} | seq={turn_seq} | surfaced={len(surfaced_ids)}"
                )
        except Exception:
            logger.exception(f"{LOG} on_llm_request 注入异常（已放行主流程）")

    @_optional_filter_hook("on_agent_begin", priority=100)
    async def on_agent_begin(self, event: AstrMessageEvent, run_context: Any) -> None:
        if not cfg_bool(self._config, "enable", True):
            return
        try:
            msgs = getattr(run_context, "messages", None)
            if isinstance(msgs, list):
                event.set_extra("_habitat_msg_start_idx", len(msgs))
        except Exception:
            pass

    @filter.on_llm_response(priority=120)
    async def on_llm_response(
        self, event: AstrMessageEvent, resp: LLMResponse | None
    ) -> None:
        """Capture resp.reasoning_content before suanle_bushuo(priority=90) clears it."""
        if resp is None or not cfg_bool(self._config, "enable", True):
            return
        try:
            rc = getattr(resp, "reasoning_content", None)
            if isinstance(rc, str) and rc.strip():
                event.set_extra("_habitat_resp_cot", rc.strip())
        except Exception:
            pass

    @_optional_filter_hook("on_agent_done", priority=-100)
    async def on_agent_done(
        self,
        event: AstrMessageEvent,
        run_context: Any,
        response: LLMResponse | None,
    ) -> None:
        if self._shutting_down or not cfg_bool(self._config, "enable", True):
            return
        try:
            self._ensure_ready()
            if self._store is None:
                return
            meta = event.get_extra("_habitat_turn_meta")
            if not isinstance(meta, dict):
                sender_id, sender_name, is_group = self._actor_from_event(event)
                meta = {
                    "run_id": make_id("run"),
                    "turn_seq": self._store.next_turn_seq(),
                    "base_state_version": self._store.get_committed_snapshot().state_version,
                    "actor_id": sender_id,
                    "actor_name": sender_name,
                    "is_group": is_group,
                    "umo": str(getattr(event, "unified_msg_origin", "") or ""),
                    "user_text": str(getattr(event, "message_str", "") or ""),
                }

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
                turn_seq=int(meta["turn_seq"]),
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
            )

            if not self._should_extract_turn(ev):
                return
            if self._extractor_health is None or not self._extractor_health.available:
                return
            self._track_task(self._process_turn_appraisal(ev))
        except Exception:
            logger.exception(f"{LOG} on_agent_done 派发评估失败（不影响主流程）")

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
        brk = self._breaker.status_dict()
        brk_line = (
            f"OPEN (冷却剩余 {brk['remaining_cooldown_sec']}s)"
            if brk["open"]
            else f"CLOSED (连续失败={brk['consecutive_failures']})"
        )
        lines = [
            f"InnerHabitat v{VERSION}",
            f"- 总开关: {cfg_bool(self._config, 'enable', True)} | 注入(AB): {self._is_inject_enabled()} | 抽取频率: {cfg_get(self._config, 'extraction_mode', 'every_turn')}",
            f"- 空间根: {self._space_gm.root}",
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
            f"- 上轮预期：{snap.last_expectation or '暂无'}",
            f"- ToM/分寸：{snap.other_intent_tom or '无'} | {snap.stance_hint or '自然随心'}",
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
            ts=time.time(),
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

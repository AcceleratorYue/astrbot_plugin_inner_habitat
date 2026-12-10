from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .config_utils import cfg_bool, cfg_get, cfg_int
from .memory_field import MemoryFieldStore
from .space_gm import SpaceGM, _age_label

AUTONOMOUS_SOURCE_ID = "inner_habitat:autonomous"


class OutboundFloodGuard:
    """
    Technical bug/flood protection for autonomous send_message_to_user calls.
    Because Context.send_message() bypasses quiet_hours and attention_gate,
    this guards ONLY against runaway duplicate/rapid loops without limiting genuine social freedom.
    """

    def __init__(self, *, min_interval_per_session_sec: float = 30.0, dedup_window_sec: float = 600.0) -> None:
        self.min_interval_per_session_sec = max(5.0, float(min_interval_per_session_sec))
        self.dedup_window_sec = max(30.0, float(dedup_window_sec))
        self._last_sent_at: dict[str, float] = {}
        self._recent_hashes: dict[str, deque[tuple[float, str]]] = {}

    def allow_send(self, target_session: str, messages_payload: Any, *, now: float | None = None) -> tuple[bool, str]:
        now = float(now if now is not None else time.time())
        sess = str(target_session or "").strip() or "default"
        last = self._last_sent_at.get(sess, 0.0)
        if last > 0 and (now - last) < self.min_interval_per_session_sec:
            return False, f"技术防洪保护：对同一会话 {sess} 两次自主外发间隔不足 {int(self.min_interval_per_session_sec)}s"

        serialized = json.dumps(messages_payload, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha1(serialized.encode("utf-8", "replace")).hexdigest()[:16]
        dq = self._recent_hashes.setdefault(sess, deque(maxlen=10))
        while dq and (now - dq[0][0]) > self.dedup_window_sec:
            dq.popleft()
        if any(h == digest for _, h in dq):
            return False, "技术防重保护：短时间内检测到完全相同的重复消息内容"

        self._last_sent_at[sess] = now
        dq.append((now, digest))
        return True, ""


class AutonomousSessionManager:
    """
    Manages a dedicated Conversation row under admin_umo using db.create_conversation()
    directly — NEVER calling conversation_manager.new_conversation(), which would overwrite sel_conv_id!
    """

    META_CID_KEY = "autonomous_cid"
    META_TURNS_KEY = "autonomous_cid_turns"

    def __init__(self, store: MemoryFieldStore, *, admin_umo: str, max_turns: int = 40) -> None:
        self.store = store
        self.admin_umo = admin_umo
        self.max_turns = max(5, int(max_turns))

    async def get_or_create_cid(self, context: Any, *, force_rotate: bool = False) -> str | None:
        mgr = getattr(context, "conversation_manager", None)
        if mgr is None or getattr(mgr, "db", None) is None:
            return None

        cur_cid = self.store.get_runtime_meta(self.META_CID_KEY, "").strip()
        try:
            turns = int(self.store.get_runtime_meta(self.META_TURNS_KEY, "0") or "0")
        except ValueError:
            turns = 0

        if cur_cid and not force_rotate and turns < self.max_turns:
            try:
                conv_store = getattr(mgr.db, "conversation_store", None)
                meta = await conv_store.get_metadata(cur_cid) if conv_store is not None else None
                if meta is not None and str(getattr(meta, "umo", "")) == self.admin_umo:
                    return cur_cid
            except Exception:
                pass

        platform_id = self.admin_umo.split(":", 1)[0] if ":" in self.admin_umo else "napcat"
        conv = await mgr.db.create_conversation(
            user_id=self.admin_umo,
            platform_id=platform_id,
            title="[InnerHabitat] 星澜自主生活空间",
        )
        new_cid = str(getattr(conv, "conversation_id", "") or "")
        if new_cid:
            self.store.set_runtime_meta(self.META_CID_KEY, new_cid)
            self.store.set_runtime_meta(self.META_TURNS_KEY, "0")
        return new_cid or None

    def bump_turn(self) -> int:
        try:
            turns = int(self.store.get_runtime_meta(self.META_TURNS_KEY, "0") or "0") + 1
        except ValueError:
            turns = 1
        self.store.set_runtime_meta(self.META_TURNS_KEY, str(turns))
        return turns


def read_quiet_hours_notice(now: float | None = None) -> str:
    """Read quiet_hours config (read-only) to give environmental awareness without hard bans."""
    now_dt = datetime.fromtimestamp(float(now if now is not None else time.time()))
    hhmm = now_dt.strftime("%H:%M")
    if 0 <= now_dt.hour < 7:
        period = "深夜/凌晨时段，多数群友可能在睡觉休息"
    elif 7 <= now_dt.hour < 12:
        period = "上午时段"
    elif 12 <= now_dt.hour < 14:
        period = "中午时段"
    elif 14 <= now_dt.hour < 19:
        period = "下午时段"
    else:
        period = "晚上时段"

    cfg_path = Path(r"D:\QQbot\astrbot\data\config\astrbot_plugin_quiet_hours_config.json")
    active_schemes: list[str] = []
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if cfg.get("enabled"):
                for sc in cfg.get("schemes") or []:
                    if not isinstance(sc, dict) or not sc.get("enabled"):
                        continue
                    for win in sc.get("windows") or []:
                        if isinstance(win, str) and "-" in win:
                            s, e = [x.strip() for x in win.split("-", 1)]
                            if (s <= e and s <= hhmm <= e) or (s > e and (hhmm >= s or hhmm <= e)):
                                active_schemes.append(str(sc.get("name") or win))
                                break
        except Exception:
            pass
    if active_schemes:
        return f"当前本地时间 {hhmm}（{period}；宿主静默时段命中：{', '.join(active_schemes)}）"
    return f"当前本地时间 {hhmm}（{period}）"


def detect_endogenous_impulses(
    store: MemoryFieldStore,
    *,
    last_wake_at: float,
    now: float | None = None,
) -> list[str]:
    """Identify authentic internal/environmental reasons to wake (no scripted daily caps)."""
    now = float(now if now is not None else time.time())
    impulses: list[str] = []
    unconsumed = store.get_unconsumed_events(limit=5)
    unseen_only = [e for e in unconsumed if e["consumption_status"] == "unseen"]
    if unseen_only:
        impulses.append(f"桌面或信箱有 {len(unseen_only)} 条刚到还未看的互动")

    snap = store.get_committed_snapshot()
    if snap.allostatic_drive:
        impulses.append("触发了异稳态自我调节需求（想独处喘口气或调整心境）")
    if snap.emotional_debt:
        impulses.append(f"心里还留着 {len(snap.emotional_debt)} 件落差或未清的情绪余波")
    if store.get_thought_pool(limit=5):
        impulses.append("念头池里有挂着的事还没决定要不要做或说")

    idle_hours = (now - last_wake_at) / 3600.0 if last_wake_at > 0 else 99.0
    if idle_hours >= 2.0:
        impulses.append("距离上次自主整理已有一阵子，可做自由漫游或睡眠梳理")
    return impulses


def build_autonomous_prompt(
    store: MemoryFieldStore,
    space_gm: SpaceGM,
    *,
    impulses: list[str],
    reason: str = "",
    now: float | None = None,
) -> str:
    """Assemble pure objective materials for the PIANO single cognitive controller turn."""
    now = float(now if now is not None else time.time())
    snap = store.get_committed_snapshot()
    phys = store.get_physiology()
    items = store.get_active_items()
    thoughts = store.get_thought_pool(limit=8)
    relations = store.get_all_relations()
    recent_sessions = store.get_recent_active_sessions(limit=8)
    glance_txt = (
        space_gm.glance_file.read_text(encoding="utf-8")
        if space_gm.glance_file.is_file()
        else ""
    )

    lines = [
        "[内生自主生活回合 · 无预设剧本 · 你拥有完全行动主权]",
        f"- 时间与环境感知：{read_quiet_hours_notice(now)}",
        f"- 唤醒动因：{'；'.join(impulses) if impulses else (reason or '自由漫游时段')}",
    ]
    if snap.mood_summary_text:
        lines.append(f"- 当前心境余韵：{snap.mood_summary_text}")
    if snap.allostatic_drive:
        lines.append(f"- 自我调节倾向：{snap.allostatic_drive}")
    if snap.open_loops:
        loops_txt = "；".join(str(x.get("summary") or "") for x in snap.open_loops[:3] if x.get("summary"))
        if loops_txt:
            lines.append(f"- 心里挂着：{loops_txt}")

    cues = phys.to_descriptive_cues(now)
    if cues:
        lines.append(f"- 客观身体体感：{'；'.join(cues)}")

    if items:
        item_lines = [
            f"{it.display_name}（{it.sender_name}，{_age_label(it.received_at, now)}，可选：{','.join(it.affordances[:3])}，id={it.event_id}）"
            for it in items[:4]
        ]
        lines.append("- 桌边未处置物件：" + "；".join(item_lines))

    if thoughts:
        th_lines = [f"{t['content']}（{t['thought_id']}）" for t in thoughts[:4]]
        lines.append("- 念头池：" + "；".join(th_lines))

    if recent_sessions:
        sess_txt = "；".join(
            f"{s['umo']}（{_age_label(s['last_ts'], now)}）" for s in recent_sessions[:6]
        )
        lines.append(f"- 最近联系过的会话：{sess_txt}")

    if relations:
        top_rels = list(relations.items())[:6]
        rel_txt = "；".join(
            f"{info.get('称呼')}({aid}, {info.get('阶段')})" for aid, info in top_rels
        )
        lines.append(f"- 客观熟人印象：{rel_txt}")

    if glance_txt:
        lines.append("\n[当前空间总览 GLANCE]\n" + glance_txt.strip())

    lines.append(
        "\n[你可以自由做的事（没有必须说话的任务）]\n"
        "1. **纯内部生活（零打扰）**：用 `space_interact` 吃掉/收起桌上的物件、用 `space_write_trace` 写生活日记或记刻痕、"
        "用 `inner_thought_manage` 梳理念头、或用工作区文件/Python工具整理自己的 `D:\\XingLan_Space`（包括更新 `EXTRA_PROMPT.md` 或沉淀 `skills/<名>/SKILL.md`）。\n"
        "2. **自主对外互动（不设限）**：如果心里真的有冲动想找某人或去某个群冒泡，请先按需调用 `recall_peer_context` 对齐近况，再调用 `send_message_to_user(session=..., messages=[...])`；"
        "注意跨会话工具会直接送达，深夜或免打扰时段请自己掂量分寸。若不想说话，直接静默结束即可（本回合不会自动向外界发字）。"
    )
    return "\n".join(lines)


class AutonomousController:
    """Coordinates idle-first background_task wakeups, preemption, and clock consolidation."""

    def __init__(
        self,
        *,
        context: Any,
        config: Any,
        store: MemoryFieldStore,
        space_gm: SpaceGM,
    ) -> None:
        self.context = context
        self.config = config
        self.store = store
        self.space_gm = space_gm
        self.flood_guard = OutboundFloodGuard()
        self._running_lock = asyncio.Lock()
        self._clock_task: asyncio.Task[Any] | None = None
        self._active_stop_signal: asyncio.Event | None = None
        self._last_admin_msg_at: float = 0.0
        self._last_wake_at: float = 0.0
        self._consecutive_errors = 0
        self._stopped = False

    def _admin_umo(self) -> str:
        return str(cfg_get(self.config, "admin_umo", "napcat:FriendMessage:2394211873") or "napcat:FriendMessage:2394211873")

    def start_clock(self) -> None:
        self._stopped = False
        if self._clock_task is None or self._clock_task.done():
            self._clock_task = asyncio.create_task(self._clock_loop())

    async def stop_clock(self) -> None:
        self._stopped = True
        if self._active_stop_signal is not None:
            self._active_stop_signal.set()
        if self._clock_task is not None and not self._clock_task.done():
            self._clock_task.cancel()
            try:
                await self._clock_task
            except asyncio.CancelledError:
                pass
        self._clock_task = None

    def notify_admin_activity(self, now: float | None = None) -> None:
        self._last_admin_msg_at = float(now if now is not None else time.time())
        if self._active_stop_signal is not None and not self._active_stop_signal.is_set():
            self._active_stop_signal.set()
            logger.info("[InnerHabitat] 检测到管理员即时来信，已向运行中的自主回合发出让路信号")

    def _admin_turn_active(self, admin_umo: str) -> bool:
        try:
            rt_mgr = getattr(self.context, "_astr_agent_runtime", None) or getattr(
                self.context, "astr_agent_runtime", None
            )
            if rt_mgr is not None and callable(getattr(rt_mgr, "active_turn", None)):
                return rt_mgr.active_turn(admin_umo) is not None
        except Exception:
            pass
        return False

    async def _clock_loop(self) -> None:
        while not self._stopped:
            poll_min = max(1, cfg_int(self.config, "autonomous_poll_minutes", 5))
            try:
                await asyncio.sleep(poll_min * 60)
            except asyncio.CancelledError:
                return
            if self._stopped or not cfg_bool(self.config, "enable", True):
                continue
            try:
                self.space_gm.rebuild_projections()
                if not cfg_bool(self.config, "autonomous_enabled", False):
                    continue
                if self._consecutive_errors >= 3:
                    continue
                min_gap_sec = max(60, cfg_int(self.config, "autonomous_min_interval_minutes", 20) * 60)
                now = time.time()
                if self._last_wake_at > 0 and (now - self._last_wake_at) < min_gap_sec:
                    continue
                impulses = detect_endogenous_impulses(
                    self.store, last_wake_at=self._last_wake_at, now=now
                )
                if not impulses:
                    continue
                await self.wake_once(reason="clock_impulse", impulses=impulses, force=False)
            except asyncio.CancelledError:
                return
            except Exception:
                self._consecutive_errors += 1
                logger.exception("[InnerHabitat] 内生时钟轮询异常")

    async def wake_once(
        self,
        *,
        reason: str = "manual",
        impulses: list[str] | None = None,
        force: bool = False,
    ) -> tuple[bool, str]:
        if self._running_lock.locked():
            return False, "当前已有自主回合正在运行（Single-Flight 保护）"

        admin_umo = self._admin_umo()
        now = time.time()
        idle_guard = max(0, cfg_int(self.config, "autonomous_idle_guard_seconds", 60))
        if not force:
            if (now - self._last_admin_msg_at) < idle_guard:
                return False, f"管理员刚发言不久（<{idle_guard}s），延后自主唤醒以避免抢锁"
            if self._admin_turn_active(admin_umo):
                return False, "管理员当前正有主回合运行中，延后自主唤醒"

        async with self._running_lock:
            try:
                from astrbot.core.agent.events import AgentSessionRef
                from astrbot.core.platform.agent_wakeup_event import AgentWakeupEvent
                from astrbot.core.platform.message_session import MessageSession

                session = MessageSession.from_str(admin_umo)
                platform = self.context.get_platform_inst(session.platform_id)
                if platform is None:
                    return False, f"找不到平台适配器 `{session.platform_id}`"

                max_turns = max(5, cfg_int(self.config, "autonomous_max_turns_per_cid", 40))
                sess_mgr = AutonomousSessionManager(
                    self.store, admin_umo=admin_umo, max_turns=max_turns
                )
                autonomous_cid = await sess_mgr.get_or_create_cid(self.context)
                if not autonomous_cid:
                    return False, "创建隔离自主会话失败"

                eff_impulses = impulses if impulses is not None else detect_endogenous_impulses(
                    self.store, last_wake_at=self._last_wake_at, now=now
                )
                prompt = build_autonomous_prompt(
                    self.store,
                    self.space_gm,
                    impulses=eff_impulses,
                    reason=reason,
                    now=now,
                )

                stop_signal = asyncio.Event()
                self._active_stop_signal = stop_signal
                event = AgentWakeupEvent(
                    context=self.context,
                    session=session,
                    platform_meta=platform.meta(),
                    prompt=prompt,
                    source="background_task",
                    source_id=AUTONOMOUS_SOURCE_ID,
                    role="admin",
                    agent_session=AgentSessionRef(runtime="astrbot", session_id=autonomous_cid),
                )
                # Verified against attention_gate/send_gate/request_kind.py:84
                event.set_extra("_send_gate_internal", True)
                event.set_extra("_background_stop_signal", stop_signal)

                await self.context.get_event_queue().put(event)
                sess_mgr.bump_turn()
                self._last_wake_at = now
                self._consecutive_errors = 0
                logger.info(
                    f"[InnerHabitat] 已入队自主回合 | cid={autonomous_cid} reason={reason} impulses={len(eff_impulses)}"
                )
                return True, f"已唤醒独立自主回合（cid={autonomous_cid[:8]}…，静默 background_task 模式）"
            except Exception as exc:
                self._consecutive_errors += 1
                logger.exception("[InnerHabitat] 自主唤醒入队失败")
                return False, f"自主唤醒失败：{exc}"
            finally:
                # Note: stop_signal remains referenced by the queued event while active;
                # clear our pointer once a new turn starts or on shutdown.
                pass

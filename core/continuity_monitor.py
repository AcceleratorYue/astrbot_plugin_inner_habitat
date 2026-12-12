from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .memory_field import MemoryFieldStore

try:
    from astrbot.api import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("inner_habitat.continuity")


_RETROSPECTIVE_KW = (
    "昨天",
    "昨晚",
    "前天",
    "刚",
    "刚才",
    "刚刚",
    "掉线",
    "离线",
    "断网",
    "断线",
    "失联",
    "休眠",
    "去哪",
    "干嘛去",
    "怎么没回",
    "没理",
    "没说话",
    "那会儿",
    "那段时间",
    "期间",
    "睡着",
    "不在",
)


def format_duration_zh(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    if sec < 60:
        return f"{sec}秒"
    mins, rem_s = divmod(sec, 60)
    hours, rem_m = divmod(mins, 60)
    days, rem_h = divmod(hours, 24)
    if days > 0:
        return f"{days}天{rem_h}小时{rem_m}分钟" if rem_m else f"{days}天{rem_h}小时"
    if hours > 0:
        return f"{hours}小时{rem_m}分钟" if rem_m else f"{hours}小时"
    return f"{mins}分钟" if rem_s == 0 or mins >= 5 else f"{mins}分{rem_s}秒"


def _fmt_dt(ts: float) -> str:
    if ts <= 0:
        return "未知时间"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


@dataclass(slots=True)
class BlackoutWindow:
    window_id: str
    kind: str  # hibernation | protocol_offline
    sub_reason: str  # graceful_stop | unexpected_halt | ws_disconnected | qq_offline
    scope: str  # all | napcat
    started_at: float
    ended_at: float | None = None
    duration_sec: float = 0.0
    surface_until: float = 0.0
    turns_surfaced: int = 0
    acknowledged: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "kind": self.kind,
            "sub_reason": self.sub_reason,
            "scope": self.scope,
            "started_at": self.started_at,
            "started_str": _fmt_dt(self.started_at),
            "ended_at": self.ended_at,
            "ended_str": _fmt_dt(self.ended_at) if self.ended_at else "仍在进行中",
            "duration_sec": round(self.duration_sec, 1),
            "duration_zh": format_duration_zh(self.duration_sec),
            "surface_until": self.surface_until,
            "turns_surfaced": self.turns_surfaced,
            "acknowledged": self.acknowledged,
            "note": self.note,
        }


@dataclass(slots=True)
class ProtocolHealthSnapshot:
    status: str = "unknown"  # online | ws_disconnected | qq_offline | unknown
    adapter_found: bool = False
    ws_connected: bool = False
    qq_online: bool | None = None
    last_heartbeat_at: float = 0.0
    consecutive_failures: int = 0
    offline_since: float = 0.0
    detail: str = ""

    @property
    def is_offline(self) -> bool:
        return self.status in {"ws_disconnected", "qq_offline"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "adapter_found": self.adapter_found,
            "ws_connected": self.ws_connected,
            "qq_online": self.qq_online,
            "last_heartbeat_at": self.last_heartbeat_at,
            "consecutive_failures": self.consecutive_failures,
            "offline_since": self.offline_since,
            "offline_since_str": _fmt_dt(self.offline_since) if self.offline_since else "",
            "detail": self.detail,
        }


class ContinuityMonitor:
    """
    Monitors two distinct connectivity/liveness boundaries:
      1) Protocol-level (NapCat / aiocqhttp) disconnect or QQ offline while AstrBot runs.
      2) Whole-host hibernation (AstrBot shutdown / crash / power-off) via dual-anchor timestamps.
    """

    def __init__(self, *, boot_ts: float | None = None) -> None:
        self.boot_ts: float = float(boot_ts if boot_ts is not None else time.time())
        self.protocol_snap = ProtocolHealthSnapshot()
        self._pending_fail_count: int = 0
        self._pending_fail_since: float = 0.0
        self._last_status_rpc_ts: float = 0.0
        self._last_cached_qq_online: bool | None = None
        self._last_hb_ts: float = 0.0

    def notify_passive_heartbeat(self, *, qq_online: bool | None = None, now: float | None = None) -> None:
        now_ts = float(now if now is not None else time.time())
        self._last_hb_ts = now_ts
        if qq_online is not None:
            self._last_cached_qq_online = qq_online

    def notify_inbound_napcat_message(self, store: "MemoryFieldStore", *, now: float | None = None) -> BlackoutWindow | None:
        """Any inbound message from NapCat immediately proves the protocol link is live."""
        now_ts = float(now if now is not None else time.time())
        self._last_hb_ts = now_ts
        self._last_cached_qq_online = True
        probe = ProtocolHealthSnapshot(
            status="online",
            adapter_found=True,
            ws_connected=True,
            qq_online=True,
            last_heartbeat_at=now_ts,
            detail="收到 NapCat 实时入站消息，确认连接正常",
        )
        _, closed = self.step_protocol_state(store, probe, now=now_ts)
        return closed

    async def probe_napcat_platform(self, context: Any, *, now: float | None = None) -> ProtocolHealthSnapshot:
        """Inspect live AstrBot aiocqhttp / NapCat adapter without modifying host code."""
        now_ts = float(now if now is not None else time.time())
        if context is None:
            return ProtocolHealthSnapshot(status="unknown", adapter_found=False, detail="无宿主上下文")

        insts: list[Any] = []
        pm = getattr(context, "platform_manager", None)
        if pm is not None and callable(getattr(pm, "get_insts", None)):
            try:
                insts = list(pm.get_insts() or [])
            except Exception:
                insts = []
        if not insts and callable(getattr(context, "get_platform_inst", None)):
            try:
                one = context.get_platform_inst("napcat")
                if one is not None:
                    insts = [one]
            except Exception:
                pass

        napcat_inst = None
        for inst in insts:
            meta_fn = getattr(inst, "meta", None)
            meta = meta_fn() if callable(meta_fn) else None
            m_id = str(getattr(meta, "id", "") or "").lower()
            m_name = str(getattr(meta, "name", "") or "").lower()
            if m_name == "aiocqhttp" or "napcat" in m_id:
                napcat_inst = inst
                break

        if napcat_inst is None:
            return ProtocolHealthSnapshot(
                status="unknown",
                adapter_found=False,
                detail="未找到已启用的 NapCat(aiocqhttp) 适配器实例",
            )

        bot = getattr(napcat_inst, "bot", None)
        if bot is None:
            return ProtocolHealthSnapshot(
                status="ws_disconnected",
                adapter_found=True,
                ws_connected=False,
                detail="适配器存在但底层 CQHttp 实例尚未就绪",
            )

        ws_api = getattr(bot, "_wsr_api_clients", None)
        ws_evt = getattr(bot, "_wsr_event_clients", None)
        ws_connected = bool(ws_api) or bool(ws_evt)

        if not ws_connected:
            return ProtocolHealthSnapshot(
                status="ws_disconnected",
                adapter_found=True,
                ws_connected=False,
                qq_online=False,
                last_heartbeat_at=self._last_hb_ts,
                detail="NapCat 反向 WebSocket 客户端未连接",
            )

        # WS is connected — probe OneBot get_status cleanly at most every 45s (or if stale)
        qq_online = self._last_cached_qq_online
        if (now_ts - self._last_status_rpc_ts) >= 45.0 or qq_online is None:
            get_status = getattr(bot, "get_status", None)
            if callable(get_status):
                self._last_status_rpc_ts = now_ts
                try:
                    # Prefer explicit self_id when _wsr_api_clients has keys
                    kw = {}
                    if isinstance(ws_api, dict) and ws_api:
                        kw["self_id"] = next(iter(ws_api.keys()))
                    res = await asyncio.wait_for(get_status(**kw), timeout=4.0)
                    if isinstance(res, dict):
                        on_flag = res.get("online")
                        good_flag = res.get("good")
                        if on_flag is False or good_flag is False:
                            qq_online = False
                        else:
                            qq_online = True
                            self._last_hb_ts = now_ts
                    else:
                        qq_online = True
                except Exception as exc:
                    # RPC timeout while WS socket exists may mean NapCat hung or QQ stalled
                    return ProtocolHealthSnapshot(
                        status="qq_offline",
                        adapter_found=True,
                        ws_connected=True,
                        qq_online=False,
                        last_heartbeat_at=self._last_hb_ts,
                        detail=f"NapCat WS 已连但 get_status 探测失败 ({type(exc).__name__})",
                    )
            else:
                qq_online = True
            self._last_cached_qq_online = qq_online

        if qq_online is False:
            return ProtocolHealthSnapshot(
                status="qq_offline",
                adapter_found=True,
                ws_connected=True,
                qq_online=False,
                last_heartbeat_at=self._last_hb_ts,
                detail="NapCat WS 在线，但 QQ 账号状态显示离线/掉线",
            )

        return ProtocolHealthSnapshot(
            status="online",
            adapter_found=True,
            ws_connected=True,
            qq_online=True,
            last_heartbeat_at=self._last_hb_ts or now_ts,
            detail="NapCat 反向 WS 与 QQ 在线状态均正常",
        )

    def step_protocol_state(
        self,
        store: "MemoryFieldStore",
        probe: ProtocolHealthSnapshot,
        *,
        now: float | None = None,
        debounce_sec: float = 20.0,
        min_failures: int = 2,
        surface_hours: float = 2.0,
    ) -> tuple[str, BlackoutWindow | None]:
        """
        Advance protocol health state machine with anti-jitter debouncing.
        Returns (transition, affected_window) where transition is one of:
        'unchanged_online' | 'pending_fail' | 'entered_offline' | 'still_offline' | 'recovered' | 'unknown'
        """
        now_ts = float(now if now is not None else time.time())
        open_win = store.get_open_protocol_blackout()

        if probe.status == "unknown":
            self.protocol_snap = probe
            return "unknown", open_win

        if probe.status == "online":
            self._pending_fail_count = 0
            self._pending_fail_since = 0.0
            probe.consecutive_failures = 0
            probe.offline_since = 0.0
            self.protocol_snap = probe
            if open_win is not None:
                open_win.ended_at = now_ts
                open_win.duration_sec = max(0.0, now_ts - open_win.started_at)
                open_win.surface_until = now_ts + max(0.5, surface_hours) * 3600.0
                open_win.note = f"NapCat 已于 {_fmt_dt(now_ts)} 恢复连接（掉线 {format_duration_zh(open_win.duration_sec)}）"
                store.upsert_blackout_window(open_win)
                return "recovered", open_win
            return "unchanged_online", None

        # Failing (ws_disconnected or qq_offline)
        if open_win is not None:
            open_win.duration_sec = max(0.0, now_ts - open_win.started_at)
            open_win.sub_reason = probe.status
            store.upsert_blackout_window(open_win)
            probe.consecutive_failures = max(min_failures, self._pending_fail_count + 1)
            probe.offline_since = open_win.started_at
            self.protocol_snap = probe
            return "still_offline", open_win

        # Not yet officially offline — apply anti-jitter debounce
        if self._pending_fail_count == 0:
            self._pending_fail_since = now_ts
        self._pending_fail_count += 1
        elapsed = now_ts - self._pending_fail_since
        # Also don't trigger immediately within 15s of AstrBot cold boot before NapCat connects
        since_boot = now_ts - self.boot_ts
        if (self._pending_fail_count >= max(1, min_failures) or elapsed >= debounce_sec) and since_boot >= 15.0:
            from .models import make_id

            win = BlackoutWindow(
                window_id=make_id("blk"),
                kind="protocol_offline",
                sub_reason=probe.status,
                scope="napcat",
                started_at=self._pending_fail_since or now_ts,
                ended_at=None,
                duration_sec=max(0.0, now_ts - (self._pending_fail_since or now_ts)),
                surface_until=now_ts + max(0.5, surface_hours) * 3600.0,
                note=probe.detail,
            )
            store.upsert_blackout_window(win)
            probe.consecutive_failures = self._pending_fail_count
            probe.offline_since = win.started_at
            self.protocol_snap = probe
            return "entered_offline", win

        probe.consecutive_failures = self._pending_fail_count
        self.protocol_snap = probe
        return "pending_fail", None

    @staticmethod
    def reconcile_startup_hibernation(
        store: "MemoryFieldStore",
        *,
        now: float | None = None,
        min_gap_sec: float = 180.0,
        surface_hours: float = 2.0,
        force_simulated_gap_sec: float = 0.0,
    ) -> BlackoutWindow | None:
        """
        Compare current boot time against last_alive_at & clean_shutdown_at BEFORE updating pulse.
        Creates a `hibernation` BlackoutWindow whenever downtime >= min_gap_sec.
        """
        from .models import make_id

        now_ts = float(now if now is not None else time.time())
        if force_simulated_gap_sec > 0:
            sleep_start = now_ts - force_simulated_gap_sec
            sub_reason = "simulated_hibernation"
            gap = force_simulated_gap_sec
        else:
            raw_alive = store.get_runtime_meta("last_alive_at", "")
            raw_clean = store.get_runtime_meta("clean_shutdown_at", "")
            last_alive = float(raw_alive) if raw_alive else 0.0
            clean_shut = float(raw_clean) if raw_clean else 0.0
            sleep_start = max(last_alive, clean_shut)
            # Clear stale clean_shutdown_at and immediately stamp current alive pulse
            store.set_runtime_meta("clean_shutdown_at", "")
            store.set_runtime_meta("last_alive_at", f"{now_ts:.3f}")
            if sleep_start <= 0.0:
                return None
            gap = now_ts - sleep_start
            if gap < max(30.0, min_gap_sec):
                # Short reload / quick restart -> not a hibernation
                return None
            sub_reason = "graceful_stop" if (clean_shut > 0 and clean_shut >= last_alive - 45.0) else "unexpected_halt"

        # If a protocol_offline window was still open when the machine halted, close it at sleep_start
        open_proto = store.get_open_protocol_blackout()
        if open_proto is not None:
            open_proto.ended_at = max(open_proto.started_at, sleep_start)
            open_proto.duration_sec = max(0.0, open_proto.ended_at - open_proto.started_at)
            open_proto.surface_until = now_ts + max(0.5, surface_hours) * 3600.0
            open_proto.note = "整机休眠前协议端曾离线"
            store.upsert_blackout_window(open_proto)

        reason_zh = {
            "graceful_stop": "正常关闭休眠",
            "unexpected_halt": "异常中断/断电休眠",
            "simulated_hibernation": "模拟测试休眠",
        }.get(sub_reason, sub_reason)

        win = BlackoutWindow(
            window_id=make_id("hib"),
            kind="hibernation",
            sub_reason=sub_reason,
            scope="all",
            started_at=sleep_start,
            ended_at=now_ts,
            duration_sec=gap,
            surface_until=now_ts + max(0.5, surface_hours) * 3600.0,
            turns_surfaced=0,
            acknowledged=False,
            note=f"{reason_zh}（{_fmt_dt(sleep_start)} → {_fmt_dt(now_ts)}，共 {format_duration_zh(gap)}）",
        )
        store.upsert_blackout_window(win)
        return win

    @staticmethod
    def record_alive_pulse(store: "MemoryFieldStore", *, now: float | None = None) -> None:
        now_ts = float(now if now is not None else time.time())
        store.set_runtime_meta("last_alive_at", f"{now_ts:.3f}")

    @staticmethod
    def record_clean_shutdown(store: "MemoryFieldStore", *, now: float | None = None) -> None:
        now_ts = float(now if now is not None else time.time())
        store.set_runtime_meta("clean_shutdown_at", f"{now_ts:.3f}")
        store.set_runtime_meta("last_alive_at", f"{now_ts:.3f}")

    @staticmethod
    def render_epistemic_blackout_lines(
        store: "MemoryFieldStore",
        *,
        user_text: str = "",
        protocol_snap: ProtocolHealthSnapshot | None = None,
        surface_min_turns: int = 3,
        now: float | None = None,
    ) -> tuple[list[str], list[str]]:
        """
        Build objective anti-hallucination blackout lines for temporary prompt injection.
        Returns (lines, window_ids_surfaced).
        """
        now_ts = float(now if now is not None else time.time())
        lines: list[str] = []
        surfaced_ids: list[str] = []
        seen_ids: set[str] = set()

        # 1. Ongoing NapCat disconnect / QQ offline
        open_proto = store.get_open_protocol_blackout()
        if open_proto is not None:
            dur = format_duration_zh(max(0.0, now_ts - open_proto.started_at))
            sub_zh = "QQ 账号离线" if open_proto.sub_reason == "qq_offline" else "NapCat 协议端断开"
            lines.append(
                f"· 外部通信盲区（客观事实）：{sub_zh}，自 {_fmt_dt(open_proto.started_at)} 起已持续 {dur}，"
                "目前收不到 QQ 群和私聊新消息、消息也无法发往 QQ；QQ 侧此期间动静完全无从知晓。"
            )
            seen_ids.add(open_proto.window_id)
        elif protocol_snap is not None and protocol_snap.is_offline:
            sub_zh = "QQ 账号离线" if protocol_snap.status == "qq_offline" else "NapCat 协议端断开"
            lines.append(
                f"· 外部通信提示：{sub_zh}，暂时无法与 QQ 侧收发消息。"
            )

        # 2. Recent hibernation / protocol recovery within active surface window
        active_resumes = store.get_active_surface_windows(now=now_ts, min_turns=surface_min_turns)
        for w in active_resumes[:2]:
            if w.window_id in seen_ids:
                continue
            seen_ids.add(w.window_id)
            surfaced_ids.append(w.window_id)
            dur = format_duration_zh(w.duration_sec)
            if w.kind == "hibernation":
                kind_zh = "整机休眠（停止运行）" if w.sub_reason != "unexpected_halt" else "整机意外中断休眠"
                lines.append(
                    f"· 刚从休眠苏醒（客观事实）：我于 {_fmt_dt(w.started_at)} 进入{kind_zh}，直到 {_fmt_dt(w.ended_at or now_ts)} 才重新连上（持续 {dur}）。"
                )
            else:
                lines.append(
                    f"· 刚从掉线恢复（客观事实）：QQ 协议端曾于 {_fmt_dt(w.started_at)}～{_fmt_dt(w.ended_at or now_ts)} 掉线（持续 {dur}），刚刚恢复连接。"
                )

        # 3. 7-day retrospective query recall if user asks about past absence / missed messages
        if user_text and any(kw in user_text for kw in _RETROSPECTIVE_KW):
            hist = store.list_blackout_windows(
                limit=3,
                since_ts=now_ts - 7 * 86400.0,
                min_duration_sec=180.0,
            )
            for w in hist:
                if w.window_id in seen_ids or w.ended_at is None:
                    continue
                seen_ids.add(w.window_id)
                dur = format_duration_zh(w.duration_sec)
                lbl = "整机休眠" if w.kind == "hibernation" else "QQ掉线"
                lines.append(
                    f"· 近期离线留档（{lbl}）：{_fmt_dt(w.started_at)}～{_fmt_dt(w.ended_at)}（共 {dur}）期间完全处于离线盲区。"
                )

        if lines:
            lines.append(
                "· 认知边界约束：上述休眠/掉线盲区期间，QQ群聊、私聊与外界发生了什么我完全没有看到、无从知晓；若对方问起，必须坦诚表示那会儿休眠/掉线了不知道，严禁凭空编造！"
            )
        return lines, surfaced_ids

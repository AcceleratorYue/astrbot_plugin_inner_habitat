from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .memory_field import MemoryFieldStore

from astrbot.api import logger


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

_ONEBOT_TYPES = {"aiocqhttp", "onebot", "onebot_v11", "napcat", "llonebot", "lagrange"}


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


def _status_str(val: Any) -> str:
    if val is None:
        return ""
    if hasattr(val, "value"):
        return str(getattr(val, "value") or "").strip().lower()
    return str(val).strip().lower()


def _friendly_platform_label(m_type: str, m_id: str, disp: str = "") -> str:
    if disp and disp.lower() != m_type.lower():
        return disp
    known = {
        "aiocqhttp": "OneBot/NapCat",
        "qq_official": "QQ官方Bot",
        "qq_official_webhook": "QQ官方Webhook",
        "telegram": "Telegram",
        "discord": "Discord",
        "lark": "飞书",
        "dingtalk": "钉钉",
        "wecom": "企业微信",
        "wecom_ai_bot": "企微智能机器人",
        "weixin_official_account": "微信公众号",
        "weixin_oc": "微信",
        "slack": "Slack",
        "satori": "Satori",
        "kook": "KOOK",
        "line": "LINE",
        "mattermost": "Mattermost",
        "misskey": "Misskey",
        "webchat": "WebChat",
    }
    return known.get(m_type.lower(), disp or m_id or m_type or "协议端")


@dataclass(slots=True)
class BlackoutWindow:
    window_id: str
    kind: str  # hibernation | protocol_offline
    sub_reason: str  # graceful_stop | unexpected_halt | ws_disconnected | qq_offline | adapter_error
    scope: str  # all | napcat | telegram | discord | ...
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
    status: str = "unknown"  # online | ws_disconnected | qq_offline | adapter_error | unknown
    adapter_found: bool = False
    ws_connected: bool = False
    qq_online: bool | None = None
    last_heartbeat_at: float = 0.0
    consecutive_failures: int = 0
    offline_since: float = 0.0
    detail: str = ""
    platform_id: str = ""
    platform_type: str = ""
    adapter_label: str = ""
    checked_adapters: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_offline(self) -> bool:
        return self.status in {"ws_disconnected", "qq_offline", "adapter_error"}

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
            "platform_id": self.platform_id,
            "platform_type": self.platform_type,
            "adapter_label": self.adapter_label,
            "checked_adapters": list(self.checked_adapters),
        }


class ContinuityMonitor:
    """
    Monitors two distinct connectivity/liveness boundaries across ALL AstrBot IM adapters:
      1) Multi-protocol adapter connectivity & health (aiocqhttp/OneBot, Telegram, Discord,
         Lark, DingTalk, WeCom, Satori, KOOK, Slack, QQ Official, Weixin, WebChat, etc.).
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

    def notify_passive_heartbeat(
        self,
        *,
        qq_online: bool | None = None,
        platform_online: bool | None = None,
        now: float | None = None,
    ) -> None:
        now_ts = float(now if now is not None else time.time())
        self._last_hb_ts = now_ts
        flag = platform_online if platform_online is not None else qq_online
        if flag is not None:
            self._last_cached_qq_online = flag

    def notify_inbound_message(
        self,
        store: "MemoryFieldStore",
        *,
        source_umo: str = "",
        now: float | None = None,
    ) -> BlackoutWindow | None:
        """Any inbound message from an external platform adapter immediately proves the link is live."""
        now_ts = float(now if now is not None else time.time())
        self._last_hb_ts = now_ts
        self._last_cached_qq_online = True
        p_id = source_umo.split(":", 1)[0].strip() if ":" in (source_umo or "") else ""
        label = p_id or "外部消息通道"
        probe = ProtocolHealthSnapshot(
            status="online",
            adapter_found=True,
            ws_connected=True,
            qq_online=True,
            last_heartbeat_at=now_ts,
            platform_id=p_id,
            platform_type=p_id or "external",
            adapter_label=label,
            detail=f"收到来自 {label} 的实时入站消息，确认连接正常",
        )
        _, closed = self.step_protocol_state(store, probe, now=now_ts)
        return closed

    def notify_inbound_napcat_message(self, store: "MemoryFieldStore", *, now: float | None = None) -> BlackoutWindow | None:
        """Backwards-compatible alias for `notify_inbound_message`."""
        return self.notify_inbound_message(store, source_umo="napcat:inbound", now=now)

    async def _probe_onebot_inst(
        self,
        inst: Any,
        *,
        m_id: str,
        m_name: str,
        label: str,
        now_ts: float,
    ) -> ProtocolHealthSnapshot:
        bot = getattr(inst, "bot", None)
        if bot is None:
            # Check Platform.status before concluding missing bot
            st_val = _status_str(getattr(inst, "status", None))
            return ProtocolHealthSnapshot(
                status="ws_disconnected",
                adapter_found=True,
                ws_connected=False,
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} 适配器存在但底层实例尚未就绪 ({st_val or 'no_bot'})",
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
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} 反向 WebSocket 客户端未连接",
            )

        qq_online = self._last_cached_qq_online
        if (now_ts - self._last_status_rpc_ts) >= 45.0 or qq_online is None:
            get_status = getattr(bot, "get_status", None)
            if callable(get_status):
                self._last_status_rpc_ts = now_ts
                try:
                    kw: dict[str, Any] = {}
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
                    return ProtocolHealthSnapshot(
                        status="qq_offline",
                        adapter_found=True,
                        ws_connected=True,
                        qq_online=False,
                        last_heartbeat_at=self._last_hb_ts,
                        platform_id=m_id,
                        platform_type=m_name,
                        adapter_label=label,
                        detail=f"{label} WS 已连但 get_status 探测失败 ({type(exc).__name__})",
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
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} 连接存在，但账号状态显示离线/掉线",
            )

        return ProtocolHealthSnapshot(
            status="online",
            adapter_found=True,
            ws_connected=True,
            qq_online=True,
            last_heartbeat_at=self._last_hb_ts or now_ts,
            platform_id=m_id,
            platform_type=m_name,
            adapter_label=label,
            detail=f"{label} 连接与账号在线状态均正常",
        )

    def _probe_generic_inst(
        self,
        inst: Any,
        *,
        m_id: str,
        m_name: str,
        label: str,
        now_ts: float,
    ) -> ProtocolHealthSnapshot:
        """Universal health check for ANY AstrBot Platform adapter (Telegram, Discord, Lark, Satori, etc.)."""
        st_val = _status_str(getattr(inst, "status", None))
        last_err = getattr(inst, "last_error", None)
        err_msg = str(getattr(last_err, "message", "") or "")[:80] if last_err is not None else ""

        if st_val in {"error", "stopped"}:
            return ProtocolHealthSnapshot(
                status="ws_disconnected" if st_val == "stopped" else "adapter_error",
                adapter_found=True,
                ws_connected=False,
                qq_online=False,
                last_heartbeat_at=self._last_hb_ts,
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} ({m_name}) 状态={st_val}" + (f" · {err_msg}" if err_msg else ""),
            )

        if st_val == "pending" and (now_ts - self.boot_ts) >= 20.0:
            return ProtocolHealthSnapshot(
                status="ws_disconnected",
                adapter_found=True,
                ws_connected=False,
                qq_online=False,
                last_heartbeat_at=self._last_hb_ts,
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} ({m_name}) 长时间处于 pending 未就绪",
            )

        # Inspect optional client / websocket signals if exposed by adapter
        client_obj = None
        get_client = getattr(inst, "get_client", None)
        if callable(get_client):
            try:
                client_obj = get_client()
            except Exception:
                client_obj = None
        if client_obj is None:
            client_obj = getattr(inst, "client", None) or getattr(inst, "bot", None)

        if client_obj is not None:
            is_closed_fn = getattr(client_obj, "is_closed", None)
            if callable(is_closed_fn):
                try:
                    if bool(is_closed_fn()):
                        return ProtocolHealthSnapshot(
                            status="ws_disconnected",
                            adapter_found=True,
                            ws_connected=False,
                            qq_online=False,
                            last_heartbeat_at=self._last_hb_ts,
                            platform_id=m_id,
                            platform_type=m_name,
                            adapter_label=label,
                            detail=f"{label} ({m_name}) 客户端连接已关闭",
                        )
                except Exception:
                    pass
            is_ready_fn = getattr(client_obj, "is_ready", None)
            if callable(is_ready_fn) and (now_ts - self.boot_ts) >= 20.0:
                try:
                    if not bool(is_ready_fn()):
                        return ProtocolHealthSnapshot(
                            status="ws_disconnected",
                            adapter_found=True,
                            ws_connected=False,
                            qq_online=False,
                            last_heartbeat_at=self._last_hb_ts,
                            platform_id=m_id,
                            platform_type=m_name,
                            adapter_label=label,
                            detail=f"{label} ({m_name}) 客户端尚未 ready",
                        )
                except Exception:
                    pass
            for attr in ("connected", "is_connected", "running"):
                val = getattr(client_obj, attr, None)
                if val is False and (now_ts - self.boot_ts) >= 20.0:
                    return ProtocolHealthSnapshot(
                        status="ws_disconnected",
                        adapter_found=True,
                        ws_connected=False,
                        qq_online=False,
                        last_heartbeat_at=self._last_hb_ts,
                        platform_id=m_id,
                        platform_type=m_name,
                        adapter_label=label,
                        detail=f"{label} ({m_name}) {attr}=False",
                    )

        # Telegram python-telegram-bot `application.running` check
        app_obj = getattr(inst, "application", None)
        if app_obj is not None and getattr(app_obj, "running", None) is False and (now_ts - self.boot_ts) >= 20.0:
            return ProtocolHealthSnapshot(
                status="ws_disconnected",
                adapter_found=True,
                ws_connected=False,
                qq_online=False,
                last_heartbeat_at=self._last_hb_ts,
                platform_id=m_id,
                platform_type=m_name,
                adapter_label=label,
                detail=f"{label} ({m_name}) polling/application 未运行",
            )

        return ProtocolHealthSnapshot(
            status="online",
            adapter_found=True,
            ws_connected=True,
            qq_online=True,
            last_heartbeat_at=self._last_hb_ts or now_ts,
            platform_id=m_id,
            platform_type=m_name,
            adapter_label=label,
            detail=f"{label} ({m_name}) 运行正常" + (f" [{st_val}]" if st_val else ""),
        )

    async def probe_platforms(
        self,
        context: Any,
        *,
        target_umo: str = "",
        now: float | None = None,
    ) -> ProtocolHealthSnapshot:
        """Inspect ALL live AstrBot platform adapters (OneBot/NapCat + Telegram/Discord/Lark/Satori/WebChat/etc.)."""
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
            hint_pid = target_umo.split(":", 1)[0].strip() if ":" in (target_umo or "") else ""
            for cand in dict.fromkeys([x for x in (hint_pid, "napcat", "aiocqhttp") if x]):
                try:
                    one = context.get_platform_inst(cand)
                    if one is not None:
                        insts.append(one)
                except Exception:
                    pass

        if not insts:
            return ProtocolHealthSnapshot(
                status="unknown",
                adapter_found=False,
                detail="未找到已启用的消息平台适配器实例",
            )

        target_prefix = target_umo.split(":", 1)[0].strip().lower() if ":" in (target_umo or "") else ""
        external_entries: list[tuple[Any, str, str, str]] = []
        webchat_entries: list[tuple[Any, str, str, str]] = []
        for inst in insts:
            meta_fn = getattr(inst, "meta", None)
            meta = meta_fn() if callable(meta_fn) else None
            m_id = str(getattr(meta, "id", "") or "").strip()
            m_name = str(getattr(meta, "name", "") or "").strip().lower()
            m_disp = str(getattr(meta, "adapter_display_name", "") or "").strip()
            label = _friendly_platform_label(m_name, m_id, m_disp)
            item = (inst, m_id or m_name or "default", m_name or "unknown", label)
            if m_name == "webchat" or m_id.lower() == "webchat":
                webchat_entries.append(item)
            else:
                external_entries.append(item)

        pool = external_entries or webchat_entries
        if target_prefix and target_prefix != "webchat":
            matched = [
                x for x in external_entries
                if x[1].lower() == target_prefix or x[2] == target_prefix or target_prefix in x[1].lower()
            ]
            if matched:
                pool = matched

        results: list[ProtocolHealthSnapshot] = []
        checked_summary: list[dict[str, Any]] = []
        for inst, m_id, m_name, label in pool:
            is_onebot = (m_name in _ONEBOT_TYPES) or any(k in m_id.lower() for k in ("napcat", "llonebot", "lagrange", "onebot"))
            if is_onebot:
                snap = await self._probe_onebot_inst(inst, m_id=m_id, m_name=m_name, label=label, now_ts=now_ts)
            else:
                snap = self._probe_generic_inst(inst, m_id=m_id, m_name=m_name, label=label, now_ts=now_ts)
            results.append(snap)
            checked_summary.append({
                "id": m_id,
                "type": m_name,
                "label": label,
                "status": snap.status,
                "detail": snap.detail,
            })

        offline_snaps = [s for s in results if s.is_offline]
        chosen = offline_snaps[0] if offline_snaps else results[0]
        chosen.checked_adapters = checked_summary
        if len(results) > 1 and not offline_snaps:
            names = "、".join(f"{c['label']}(在线)" for c in checked_summary[:4])
            chosen.detail = f"多平台通道在线：{names}"
        return chosen

    async def probe_napcat_platform(self, context: Any, *, now: float | None = None) -> ProtocolHealthSnapshot:
        """Backwards-compatible alias for `probe_platforms`."""
        return await self.probe_platforms(context, now=now)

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
                lbl = probe.adapter_label or probe.platform_id or "协议端"
                open_win.note = f"{lbl} 已于 {_fmt_dt(now_ts)} 恢复连接（掉线 {format_duration_zh(open_win.duration_sec)}）"
                store.upsert_blackout_window(open_win)
                return "recovered", open_win
            return "unchanged_online", None

        # Failing (ws_disconnected or qq_offline or adapter_error)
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
        since_boot = now_ts - self.boot_ts
        if (self._pending_fail_count >= max(1, min_failures) or elapsed >= debounce_sec) and since_boot >= 15.0:
            from .models import make_id

            scope = (probe.platform_id or probe.platform_type or "external").strip() or "external"
            win = BlackoutWindow(
                window_id=make_id("blk"),
                kind="protocol_offline",
                sub_reason=probe.status,
                scope=scope,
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
            store.set_runtime_meta("clean_shutdown_at", "")
            store.set_runtime_meta("last_alive_at", f"{now_ts:.3f}")
            if sleep_start <= 0.0:
                return None
            gap = now_ts - sleep_start
            if gap < max(30.0, min_gap_sec):
                return None
            sub_reason = "graceful_stop" if (clean_shut > 0 and clean_shut >= last_alive - 45.0) else "unexpected_halt"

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

        lbl_proto = (protocol_snap.adapter_label if protocol_snap and protocol_snap.adapter_label else "外部消息协议端")

        # 1. Ongoing protocol disconnect / account offline
        open_proto = store.get_open_protocol_blackout()
        if open_proto is not None:
            dur = format_duration_zh(max(0.0, now_ts - open_proto.started_at))
            sc_name = open_proto.scope if open_proto.scope not in {"", "external"} else lbl_proto
            sub_zh = f"{sc_name} 账号离线" if open_proto.sub_reason == "qq_offline" else f"{sc_name} 协议端断开"
            lines.append(
                f"· 外部通信盲区（客观事实）：{sub_zh}，自 {_fmt_dt(open_proto.started_at)} 起已持续 {dur}，"
                "目前收不到对应群聊和私聊新消息、消息也无法外发；此期间外界动静完全无从知晓。"
            )
            seen_ids.add(open_proto.window_id)
        elif protocol_snap is not None and protocol_snap.is_offline:
            sub_zh = f"{lbl_proto} 账号离线" if protocol_snap.status == "qq_offline" else f"{lbl_proto} 协议端断开"
            lines.append(
                f"· 外部通信提示：{sub_zh}，暂时无法与对应外部通道收发消息。"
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
                sc_label = w.scope if w.scope not in {"", "external"} else "外部协议端"
                lines.append(
                    f"· 刚从掉线恢复（客观事实）：{sc_label} 协议端曾于 {_fmt_dt(w.started_at)}～{_fmt_dt(w.ended_at or now_ts)} 掉线（持续 {dur}），刚刚恢复连接。"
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
                lbl = "整机休眠" if w.kind == "hibernation" else "协议端掉线"
                lines.append(
                    f"· 近期离线留档（{lbl}）：{_fmt_dt(w.started_at)}～{_fmt_dt(w.ended_at)}（共 {dur}）期间完全处于离线盲区。"
                )

        if lines:
            lines.append(
                "· 认知边界约束：上述休眠/掉线盲区期间，群聊、私聊与外界发生了什么我完全没有看到、无从知晓；若对方问起，必须坦诚表示那会儿休眠/掉线了不知道，严禁凭空编造！"
            )
        return lines, surfaced_ids

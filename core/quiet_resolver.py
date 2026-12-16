from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

try:
    from ..service_compat import require_service
except ImportError:  # pragma: no cover
    from service_compat import require_service  # type: ignore[no-redef]
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any

from astrbot.api import logger

_TIME_RE = re.compile(r"^\s*(\d{1,2})\s*[:：]\s*(\d{1,2})\s*$")


@dataclass(slots=True)
class QuietTargetStatus:
    target_umo: str
    target_id: str
    is_group: bool
    active_for_target: bool
    admin_exempt: bool
    is_group_exempt: bool
    is_temp_silence: bool
    is_nocturnal_curfew: bool
    matched_schemes: list[str] = field(default_factory=list)
    next_open_str: str = ""
    reason: str = ""


def _parse_hhmm(raw: str) -> dt_time | None:
    m = _TIME_RE.match(str(raw or ""))
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return dt_time(hh, mm)
    return None


def _parse_weekdays(raw: str) -> set[int]:
    txt = str(raw or "").strip()
    if not txt:
        return {1, 2, 3, 4, 5, 6, 7}
    days: set[int] = set()
    for part in re.split(r"[,，\s]+", txt):
        if part.isdigit():
            d = int(part)
            if 1 <= d <= 7:
                days.add(d)
    return days or {1, 2, 3, 4, 5, 6, 7}


def _parse_umo_parts(umo: str) -> tuple[str, bool, str]:
    """Return (platform, is_group, session_id) for e.g. napcat:GroupMessage:751966140 or discord:ChannelMessage:c1."""
    parts = str(umo or "").split(":", 2)
    if len(parts) < 3:
        return "", False, str(umo or "").strip()
    plat, mtype, sid = parts[0], parts[1], parts[2].strip()
    m_low = mtype.lower()
    is_grp = any(k in m_low for k in ("group", "channel", "guild", "supergroup"))
    return plat, is_grp, sid


class QuietHoursResolver:
    """
    Exact per-group & per-user quiet_hours evaluator aligned with astrbot_plugin_quiet_hours.
    Reads live Star state if loaded, falling back seamlessly to config/state/holiday files.
    """

    def __init__(
        self,
        *,
        context: Any = None,
        astrbot_data_dir: Path | None = None,
        config_path: Path | None = None,
        state_path: Path | None = None,
        holiday_path: Path | None = None,
        cmd_config_path: Path | None = None,
    ) -> None:
        self.context = context
        self._probe_warned = False
        base = astrbot_data_dir
        self.config_path = config_path or (
            base / "config" / "astrbot_plugin_quiet_hours_config.json" if base else None
        )
        self.state_path = state_path or (
            base / "plugin_data" / "astrbot_plugin_quiet_hours" / "quiet_hours_state.json"
            if base
            else None
        )
        self.holiday_path = holiday_path or (
            base / "plugin_data" / "astrbot_plugin_quiet_hours" / "holidays_cache.json"
            if base
            else None
        )
        self.cmd_config_path = cmd_config_path or (base / "cmd_config.json" if base else None)

    def _load_json(self, path: Path | None) -> dict[str, Any]:
        if path is None or not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _live_quiet_star(self) -> Any | None:
        if self.context is None:
            return None
        getter = getattr(self.context, "get_registered_star", None)
        if not callable(getter):
            return None
        try:
            meta = getter("astrbot_plugin_quiet_hours")
            if meta is not None and getattr(meta, "activated", False):
                star = getattr(meta, "star_cls", None)
                if star is not None and not isinstance(getattr(star, "_holidays", None), dict) and not self._probe_warned:
                    self._probe_warned = True
                    logger.info("[InnerHabitat] quiet_hours 内部结构与预期不符，已安全降级为本地配置文件兜底")
                return star
        except Exception:
            return None
        return None

    def _admin_ids(self, qcfg: dict[str, Any]) -> set[str]:
        admins: set[str] = set()
        cmd_cfg = self._load_json(self.cmd_config_path)
        for x in cmd_cfg.get("admins_id") or []:
            s = str(x or "").strip()
            if s:
                admins.add(s)
        for x in qcfg.get("extra_admin_ids") or []:
            s = str(x or "").strip()
            if s:
                admins.add(s)
        return admins

    def _holiday_map(self) -> dict[date, bool]:
        """Return date -> is_off_day map (True=holiday rest, False=makeup workday)."""
        live = self._live_quiet_star()
        if live is not None and isinstance(getattr(live, "_holidays", None), dict):
            out: dict[date, bool] = {}
            for d, info in live._holidays.items():
                if not isinstance(d, date):
                    continue
                if isinstance(info, (tuple, list)) and len(info) >= 2:
                    out[d] = bool(info[1])
                elif isinstance(info, dict):
                    out[d] = bool(info.get("isOffDay", True))
                else:
                    out[d] = bool(info)
            return out

        raw = self._load_json(self.holiday_path)
        out = {}
        days_val = raw.get("days")
        if isinstance(days_val, list):
            for entry in days_val:
                if isinstance(entry, (list, tuple)) and len(entry) >= 3:
                    try:
                        out[date.fromisoformat(str(entry[0])[:10])] = bool(entry[2])
                    except ValueError:
                        pass
                elif isinstance(entry, dict) and entry.get("date"):
                    try:
                        out[date.fromisoformat(str(entry["date"])[:10])] = bool(entry.get("isOffDay", True))
                    except ValueError:
                        pass
        elif isinstance(days_val, dict):
            for k, v in days_val.items():
                is_off = v.get("isOffDay") if isinstance(v, dict) else bool(v)
                try:
                    out[date.fromisoformat(str(k)[:10])] = bool(is_off)
                except ValueError:
                    pass
        return out

    def _runtime_overrides(self) -> tuple[set[str], dict[str, float]]:
        live = self._live_quiet_star()
        if live is not None:
            exempt = set(getattr(live, "_exempt_groups", set()) or set())
            temps = dict(getattr(live, "_temp_silences", {}) or {})
            return exempt, temps
        st = self._load_json(self.state_path)
        exempt = {str(x).strip() for x in (st.get("exempt_groups") or []) if str(x).strip()}
        temps = {
            str(k).strip(): float(v)
            for k, v in (st.get("temp_silences") or {}).items()
            if str(k).strip()
        }
        return exempt, temps

    @staticmethod
    def _scheme_matches_target(
        scheme: dict[str, Any],
        *,
        target_umo: str,
        target_id: str,
        is_group: bool,
        global_scope: str,
    ) -> bool:
        if not scheme.get("enabled", True):
            return False
        scope_ok = (
            global_scope == "all"
            or (global_scope == "groups" and is_group)
            or (global_scope == "private" and not is_group)
        )
        session_tokens = {x for x in (target_umo.strip(), target_id.strip()) if x}
        mode = str(scheme.get("session_filter_mode") or "whitelist").strip().lower()
        if mode == "exempt":
            if not scope_ok:
                return False
            exempt_set = {str(x).strip() for x in (scheme.get("exempt_sessions") or []) if str(x).strip()}
            if exempt_set and (session_tokens & exempt_set):
                return False
            return True
        whitelist = {str(x).strip() for x in (scheme.get("whitelist") or []) if str(x).strip()}
        if whitelist:
            return bool(session_tokens & whitelist)
        return scope_ok

    @staticmethod
    def _scheme_active_at(
        scheme: dict[str, Any],
        *,
        now_dt: datetime,
        holidays: dict[date, bool],
        holiday_enabled: bool,
    ) -> tuple[bool, datetime | None]:
        weekdays = _parse_weekdays(str(scheme.get("weekdays") or ""))
        h_mode = str(scheme.get("holidays") or "run").strip().lower()
        today = now_dt.date()

        def day_matches(d: date) -> bool:
            if holiday_enabled and d in holidays:
                is_off = holidays[d]
                if h_mode == "skip":
                    return (not is_off)
                if h_mode == "only":
                    return bool(is_off)
            if h_mode == "only" and holiday_enabled:
                return False
            return d.isoweekday() in weekdays

        windows = []
        for w in scheme.get("windows") or []:
            if isinstance(w, str) and "-" in w:
                parts = w.split("-", 1)
                t_start = _parse_hhmm(parts[0])
                t_end = _parse_hhmm(parts[1])
                if t_start and t_end and t_start != t_end:
                    windows.append((t_start, t_end))

        if not windows:
            return False, None

        for anchor_offset in (-1, 0):
            d = today + timedelta(days=anchor_offset)
            if not day_matches(d):
                continue
            for t_start, t_end in windows:
                s_dt = datetime.combine(d, t_start, tzinfo=now_dt.tzinfo)
                if t_start < t_end:
                    e_dt = datetime.combine(d, t_end, tzinfo=now_dt.tzinfo)
                else:
                    e_dt = datetime.combine(d + timedelta(days=1), t_end, tzinfo=now_dt.tzinfo)
                if s_dt <= now_dt < e_dt:
                    return True, e_dt
        return False, None

    def resolve_target(
        self,
        *,
        target_umo: str,
        caller_actor_id: str = "",
        now: float | None = None,
    ) -> QuietTargetStatus:
        """
        Compute exact quiet status for a target session & caller.
        Mirrors: bypass_admins -> temp_silences -> exempt_groups -> per-scheme whitelist/exempt.
        """
        now_ts = float(now if now is not None else time.time())
        now_dt = datetime.fromtimestamp(now_ts)
        _, is_group, target_id = _parse_umo_parts(target_umo)

        qcfg = self._load_json(self.config_path)
        enabled = bool(qcfg.get("enabled", True))
        bypass_admins = bool(qcfg.get("bypass_admins", True))
        global_scope = str(qcfg.get("scope") or "all").strip().lower()
        holiday_enabled = bool(qcfg.get("holiday_enabled", True))
        admins = self._admin_ids(qcfg)

        check_id = caller_actor_id.strip() if caller_actor_id.strip() else ("" if is_group else target_id)
        is_admin = bool(bypass_admins and check_id and check_id in admins)

        exempt_groups, temp_silences = self._runtime_overrides()
        holidays = self._holiday_map() if holiday_enabled else {}

        schemes = qcfg.get("schemes") or []
        curfew_active = False
        matched_schemes: list[str] = []
        latest_open: datetime | None = None

        if enabled:
            # Check nocturnal curfew scheme globally for circadian coupling
            for sc in schemes:
                if not isinstance(sc, dict) or not sc.get("enabled", True):
                    continue
                sc_name = str(sc.get("name") or "")
                sc_active, end_dt = self._scheme_active_at(
                    sc, now_dt=now_dt, holidays=holidays, holiday_enabled=holiday_enabled
                )
                if sc_active and ("宵禁" in sc_name or "night" in sc_name.lower() or "夜间" in sc_name):
                    curfew_active = True
                if sc_active and self._scheme_matches_target(
                    sc,
                    target_umo=target_umo,
                    target_id=target_id,
                    is_group=is_group,
                    global_scope=global_scope,
                ):
                    matched_schemes.append(sc_name or "定时静默")
                    if end_dt is not None and (latest_open is None or end_dt > latest_open):
                        latest_open = end_dt

        # Temp silence beats group_exempt, while bypass_admins beats all blocking
        temp_until_ts = temp_silences.get(target_id) if is_group else None
        is_temp = bool(temp_until_ts is not None and float(temp_until_ts) > now_ts)
        is_grp_exempt = bool(is_group and target_id in exempt_groups)

        if is_admin:
            return QuietTargetStatus(
                target_umo=target_umo,
                target_id=target_id,
                is_group=is_group,
                active_for_target=False,
                admin_exempt=True,
                is_group_exempt=is_grp_exempt,
                is_temp_silence=is_temp,
                is_nocturnal_curfew=curfew_active,
                matched_schemes=matched_schemes,
                next_open_str="",
                reason="管理员豁免所有静默规则",
            )

        if is_temp and temp_until_ts is not None:
            open_dt = datetime.fromtimestamp(float(temp_until_ts))
            return QuietTargetStatus(
                target_umo=target_umo,
                target_id=target_id,
                is_group=is_group,
                active_for_target=True,
                admin_exempt=False,
                is_group_exempt=False,
                is_temp_silence=True,
                is_nocturnal_curfew=curfew_active,
                matched_schemes=["单独静默"],
                next_open_str=open_dt.strftime("%H:%M"),
                reason=f"群 {target_id} 处于手动临时静默中（至 {open_dt:%H:%M}）",
            )

        if is_grp_exempt:
            return QuietTargetStatus(
                target_umo=target_umo,
                target_id=target_id,
                is_group=is_group,
                active_for_target=False,
                admin_exempt=False,
                is_group_exempt=True,
                is_temp_silence=False,
                is_nocturnal_curfew=curfew_active,
                matched_schemes=[],
                next_open_str="",
                reason=f"群 {target_id} 已临时豁免定时静默",
            )

        active = bool(matched_schemes)
        open_str = latest_open.strftime("%H:%M") if latest_open else ""
        reason = (
            f"命中静默方案：{', '.join(matched_schemes)}（{open_str} 结束）"
            if active
            else "当前可正常对话"
        )
        return QuietTargetStatus(
            target_umo=target_umo,
            target_id=target_id,
            is_group=is_group,
            active_for_target=active,
            admin_exempt=False,
            is_group_exempt=False,
            is_temp_silence=False,
            is_nocturnal_curfew=curfew_active,
            matched_schemes=matched_schemes,
            next_open_str=open_str,
            reason=reason,
        )


    async def resolve_target_async(
        self,
        *,
        target_umo: str,
        caller_actor_id: str = "",
        now: float | None = None,
    ) -> QuietTargetStatus:
        """优先经 AstrBot 官方 quiet-status 服务查询静默状态；服务未启用时回退本地精确计算。"""
        svc = await require_service(
            self.context, "acceleratoryue/astrbot_plugin_quiet_hours", "quiet-status", timeout=0
        )
        if svc is not None:
            try:
                data = await svc.is_quiet_for_target(
                    str(target_umo or ""), str(caller_actor_id or "")
                )
                if isinstance(data, dict) and "active_for_target" in data:
                    return QuietTargetStatus(
                        target_umo=str(data.get("target_umo") or target_umo),
                        target_id=str(data.get("target_id") or ""),
                        is_group=bool(data.get("is_group", False)),
                        active_for_target=bool(data.get("active_for_target", False)),
                        admin_exempt=bool(data.get("admin_exempt", False)),
                        is_group_exempt=bool(data.get("is_group_exempt", False)),
                        is_temp_silence=bool(data.get("is_temp_silence", False)),
                        is_nocturnal_curfew=bool(data.get("is_nocturnal_curfew", False)),
                        matched_schemes=list(data.get("matched_schemes") or []),
                        next_open_str=str(data.get("next_open_str") or ""),
                        reason=str(data.get("reason") or ""),
                    )
            except Exception as exc:
                logger.debug(f"[InnerHabitat] quiet-status 服务查询回退：{exc}")
        return self.resolve_target(
            target_umo=target_umo, caller_actor_id=caller_actor_id, now=now
        )

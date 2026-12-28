"""全方位冷静屏蔽（边界回避冷却名单）——纯本地状态与判定，0 额外模型调用。

设计口径（作者 2026-12-28 拍板）：
- 屏蔽就是全方位屏蔽：对命中冷静期的非管理员对象，群聊入站、私聊入站、刷群新消息、私聊未读待办、
  自主外发给该人（或群里点名 @ 该人）统一隔离；避免只屏蔽群聊却从私聊漏出继续被骚扰。
- 管理员（admin_qq / admin_umo 对应的 QQ）100% 豁免，任何路径都不能把主人或管理员加进冷静名单。
- 冷却状态持久化于 `runtime_meta`（JSON），重启/热重载不丢失，到期自动失效；可随时通过工具或命令解除。
"""
from __future__ import annotations

import json
import time
from typing import Any

META_COOLDOWNS_KEY = "boundary_cooldowns_json"

MIN_COOLDOWN_MINUTES = 5
MAX_COOLDOWN_MINUTES = 180
DEFAULT_COOLDOWN_MINUTES = 45


def _load_raw(store: Any) -> dict[str, dict[str, Any]]:
    try:
        raw = store.get_runtime_meta(META_COOLDOWNS_KEY, "{}") or "{}"
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return {str(k): v for k, v in obj.items() if str(k) and isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _save_raw(store: Any, data: dict[str, dict[str, Any]]) -> None:
    store.set_runtime_meta(META_COOLDOWNS_KEY, json.dumps(data, ensure_ascii=False))


def read_active_cooldowns(store: Any, now: float | None = None) -> dict[str, dict[str, Any]]:
    """Return only non-expired cooldown entries."""
    now_ts = float(now if now is not None else time.time())
    out: dict[str, dict[str, Any]] = {}
    for aid, info in _load_raw(store).items():
        try:
            until = float(info.get("until") or 0.0)
        except Exception:
            until = 0.0
        if until > now_ts:
            item = dict(info)
            item["until"] = until
            out[aid] = item
    return out


def active_cooldown_actor_ids(store: Any, now: float | None = None) -> set[str]:
    return set(read_active_cooldowns(store, now=now).keys())


def is_actor_in_cooldown(store: Any, actor_id: Any, now: float | None = None) -> bool:
    aid = str(actor_id or "").strip()
    if not aid:
        return False
    return aid in read_active_cooldowns(store, now=now)


def is_admin_actor(actor_id: Any, admin_ids: Any) -> bool:
    aid = str(actor_id or "").strip()
    admins = {str(x or "").strip() for x in (admin_ids or set()) if str(x or "").strip()}
    return bool(aid and aid in admins)


def set_actor_cooldown(
    store: Any,
    actor_id: Any,
    *,
    minutes: float = DEFAULT_COOLDOWN_MINUTES,
    reason: str = "",
    admin_ids: Any = (),
    now: float | None = None,
) -> tuple[bool, str]:
    aid = str(actor_id or "").strip()
    if not aid or not aid.isdigit():
        return False, "无效的 QQ 号，请输入对方的纯数字 QQ 号（例如 content='123456789'）。"
    if is_admin_actor(aid, admin_ids):
        return False, "该对象是管理员/主人，永不进入冷静屏蔽名单。"
    try:
        m_val = float(minutes)
    except Exception:
        m_val = float(DEFAULT_COOLDOWN_MINUTES)
    m_val = max(MIN_COOLDOWN_MINUTES, min(MAX_COOLDOWN_MINUTES, m_val))
    now_ts = float(now if now is not None else time.time())
    data = read_active_cooldowns(store, now=now_ts)
    data[aid] = {
        "until": round(now_ts + m_val * 60.0, 3),
        "set_at": round(now_ts, 3),
        "minutes": m_val,
        "reason": str(reason or "")[:60],
    }
    _save_raw(store, data)
    return True, f"已将 {aid} 加入全方位冷静屏蔽名单 {int(m_val)} 分钟（群聊/私聊入站、刷群消息与主动发信同步隔离）。"


def clear_actor_cooldown(store: Any, actor_id: Any) -> tuple[bool, str]:
    aid = str(actor_id or "").strip()
    if not aid:
        return False, "请提供要解除屏蔽的对方 QQ 号。"
    data = _load_raw(store)
    existed = aid in data
    data.pop(aid, None)
    _save_raw(store, data)
    if existed:
        return True, f"已解除对 {aid} 的冷静屏蔽，恢复正常往来。"
    return True, f"{aid} 当前不在冷静屏蔽名单中。"


def extract_qq_from_text(text: Any) -> str:
    """Extract a QQ number (5-12 digits) from raw input or mention tags like [At:12345]."""
    import re
    s = str(text or "").strip()
    m = re.search(r"(\d{5,12})", s)
    return m.group(1) if m else ""

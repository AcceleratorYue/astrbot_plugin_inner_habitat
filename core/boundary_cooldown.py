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
# ---------------- 主人「无视 / 忽略 / 别理」语义指令解析与 GM 目标解析 ----------------

IGNORE_DEFAULT_MINUTES = 120
GM_IGNORE_SYSTEM_PROMPT = (
    "你是星澜的 GM（Game Master）参谋助手，负责从给定的最近对话记录中判断主人要求「无视/屏蔽/别理」或「取消屏蔽」的具体对象 QQ 号。\n"
    "只输出一个严格 JSON 对象，不要任何多余文字或 Markdown：\n"
    '{"target_qq":"纯数字QQ号（留空表示未确定）","minutes":120,"confidence":0.0,"reason":"<=20字理由"}\n'
    "严格规则：\n"
    "1. target_qq 只能从下方给出的候选发言者 QQ 列表中选择，绝不编造候选列表之外的 QQ；\n"
    "2. 绝不把主人/管理员本人、星澜机器人自己选为目标；\n"
    "3. 若主人是在开玩笑、说反话（如「别理我」指主人自己）、或在讨论别人而不是命令星澜屏蔽某人，target_qq 必须留空；\n"
    "4. 只有当你把握很大（confidence >= 0.8）才填 target_qq，拿不准就留空 target_qq、confidence 如实给低值；minutes 为 5~180 整数。"
)


def parse_ignore_intent(text: Any) -> dict[str, Any] | None:
    """Detect whether an admin utterance is an explicit ignore/mute or unmute instruction.

    Pure local deterministic gate (0 LLM): errs toward catching genuine admin commands while
    filtering obvious self-reference ('别理我'), negations ('不用无视他'), and third-party chatter.
    Returns dict {is_command, cancel, minutes, explicit_qq} or None.
    """
    import re
    raw = str(text or "").strip()
    if not raw or raw.startswith("/"):
        return None

    # Explicit cancel/unignore phrases take priority
    cancel_phrases = (
        "不用无视", "别无视", "取消无视", "不用忽略", "别忽略", "取消忽略",
        "不用屏蔽", "取消屏蔽", "解除屏蔽", "不用拉黑", "别拉黑", "解除拉黑",
        "不用别理", "可以理他", "可以理她", "接着理他", "把他放出来",
    )
    is_cancel_combo = ("取消" in raw or "解除" in raw) and ("屏蔽" in raw or "拉黑" in raw or "无视" in raw) and not ("取消屏蔽吗" in raw or "要不要取消" in raw)
    if is_cancel_combo:
        cancel_phrases = ("取消",) + tuple(cancel_phrases)
    for cp in cancel_phrases:
        if cp in raw:
            # Must be directed as an instruction (contains 星澜 / 你 / command tone), else not command
            break
    else:
        cp = ""

    minutes = IGNORE_DEFAULT_MINUTES
    m_min = re.search(r"(\d{1,3})\s*(?:分钟|分\b|min)", raw, re.I)
    m_hr = re.search(r"(\d+(?:\.\d+)?)\s*(?:小时|钟头)", raw)
    if m_min:
        minutes = int(m_min.group(1))
    elif m_hr:
        minutes = max(5, min(180, int(float(m_hr.group(1)) * 60)))
    elif "半小时" in raw or "半个小时" in raw:
        minutes = 30
    elif "一小时" in raw or "一个小时" in raw:
        minutes = 60
    elif any(h in raw for h in ("两小时", "俩小时", "两个小时")):
        minutes = 120
    elif "三小时" in raw:
        minutes = 180

    explicit_qq = extract_qq_from_text(raw)

    if cp:
        is_directed = ("星澜" in raw or "你" in raw or raw.startswith("取消") or raw.startswith("解除") or raw.startswith("不用"))
        if not is_directed:
            return None
        return {"is_command": True, "cancel": True, "minutes": minutes, "explicit_qq": explicit_qq}

    # Remove self-reference phrases like 别理我/无视我 to check whether a third-person target also exists
    self_ref_only = any(p in raw for p in ("别理我", "无视我", "不用理我", "不要理我")) and not any(
        t in raw for t in ("他", "她", "它", "那家伙", "这人", "那个人", "这家伙", "那小子", "这帮")
    )
    if self_ref_only:
        return None

    has_kw = any(k in raw for k in ("无视", "屏蔽", "拉黑", "晾着", "不理", "别理", "别搭理", "别管他", "别接他", "不用回他", "别回他", "不用理", "不用管他", "别管他"))
    if not has_kw:
        return None

    # Exclude obvious narrative about third parties ignoring others, or questions
    narrative_only = ("为什么无视" in raw or "老是无视" in raw or "总是无视" in raw or "怎么老无视" in raw) and not any(
        a in raw for a in ("星澜", "你听", "你给我", "帮我")
    )
    if narrative_only:
        return None

    # Imperative anchor: addressed to bot (星澜 / 你 / starts with keyword) or has clear imperative object
    imperative_obj = any(
        p in raw for p in (
            "他", "她", "那家伙", "这人", "那个人", "这家伙", "那小子", "屏蔽", "拉黑", "晾着",
        )
    )
    imperative_addr = ("星澜" in raw) or ("你" in raw) or any(raw.lstrip().startswith(k) for k in ("无视", "屏蔽", "拉黑", "别理", "不理", "别搭理", "晾着"))
    if not (imperative_addr or imperative_obj):
        return None
    # Avoid pure questions like 星澜你怎么不理他 (has 为什么/怎么 in middle without 别/不要/不用)
    if "怎么不理" in raw and not any(x in raw for x in ("别", "不要", "不用", "无视", "屏蔽", "拉黑")):
        return None

    return {"is_command": True, "cancel": False, "minutes": max(5, min(180, int(minutes))), "explicit_qq": explicit_qq}


def extract_reply_target_qq(event: Any) -> str:
    """Extract sender QQ from a Reply component on the event, if present."""
    try:
        comps = list(getattr(getattr(event, "message_obj", None), "message", []) or [])
        for comp in comps:
            cname = type(comp).__name__.lower()
            if "reply" in cname or hasattr(comp, "target_id"):
                sid = str(getattr(comp, "sender_id", "") or "").strip()
                if sid.isdigit() and 5 <= len(sid) <= 12:
                    return sid
    except Exception:
        pass
    return ""


async def resolve_target_with_gm(
    context: Any,
    gm_provider_id: str,
    *,
    raw_text: str,
    candidates: list[tuple[str, str, str]],
    mode: str = "ignore",
    self_qq: str = "",
    admin_ids: Any = (),
    minutes_hint: int = IGNORE_DEFAULT_MINUTES,
) -> dict[str, Any]:
    """Use GM model to resolve an ambiguous admin ignore/unignore target from recent speakers.

    Makes AT MOST ONE LLM call (max_provider_attempts=1, forbid_host_default_fallback=True, request_budget=[1]).
    Local safety gate: target_qq must be inside candidate QQ set, never admin/bot self, confidence >= 0.8.
    Returns {"applied": bool, "target_qq": str, "minutes": int, "confidence": float, "reason": str}.
    """
    import json as _json
    from .config_utils import call_llm_with_safe_fallback

    admins = {str(x or "").strip() for x in (admin_ids or ()) if str(x or "").strip()}
    cand_ids = {str(c[0]).strip() for c in candidates if str(c[0]).strip().isdigit()}
    cand_ids -= admins
    if self_qq:
        cand_ids.discard(str(self_qq).strip())

    safe_cands = [
        (str(c[0]).strip(), str(c[1] or "")[:24], str(c[2] or "")[:90])
        for c in candidates
        if str(c[0]).strip() in cand_ids
    ]
    if not safe_cands:
        return {"applied": False, "target_qq": "", "minutes": minutes_hint, "confidence": 0.0, "reason": "no_valid_candidates"}

    cand_lines = "\n".join(f"- QQ {cid}（昵称：{cname}）最近说：{txt}" for cid, cname, txt in safe_cands[:20])
    mode_desc = "取消屏蔽（解除拉黑/恢复搭理）" if mode == "cancel" else "无视/屏蔽/别理（加入冷静屏蔽）"
    user_prompt = (
        f"【主人操作意图】{mode_desc}\n"
        f"【主人原话】{str(raw_text or '')[:300]}\n"
        f"【候选发言者 QQ 列表】（只允许从这里选）：{', '.join(sorted(cand_ids))}\n"
        f"【最近对话记录】\n{cand_lines}\n\n"
        "请判断主人指的是哪位候选发言者，只输出指定 JSON。"
    )

    try:
        resp = await call_llm_with_safe_fallback(
            context,
            chat_provider_id=str(gm_provider_id or "").strip(),
            prompt=user_prompt,
            system_prompt=GM_IGNORE_SYSTEM_PROMPT,
            fallback_provider_ids=[],
            max_provider_attempts=1,
            forbid_host_default_fallback=True,
            request_budget=[1],
        )
    except Exception as exc:
        return {"applied": False, "target_qq": "", "minutes": minutes_hint, "confidence": 0.0, "reason": f"gm_error:{type(exc).__name__}"}

    raw_out = str(getattr(resp, "completion_text", "") or "")
    m_obj = __import__("re").search(r"\{.*\}", raw_out, __import__("re").S)
    if not m_obj:
        return {"applied": False, "target_qq": "", "minutes": minutes_hint, "confidence": 0.0, "reason": "gm_bad_json"}
    try:
        d = _json.loads(m_obj.group(0))
    except Exception:
        return {"applied": False, "target_qq": "", "minutes": minutes_hint, "confidence": 0.0, "reason": "gm_json_parse_fail"}

    tq = str(d.get("target_qq") or "").strip()
    try:
        conf = float(d.get("confidence") or 0.0)
    except Exception:
        conf = 0.0
    try:
        mins = max(5, min(180, int(float(d.get("minutes") or minutes_hint))))
    except Exception:
        mins = minutes_hint
    reason = str(d.get("reason") or "")[:40]

    # Hard local safety gate
    if not tq or tq not in cand_ids or tq in admins or (self_qq and tq == str(self_qq).strip()):
        return {"applied": False, "target_qq": "", "minutes": mins, "confidence": conf, "reason": "target_rejected_by_safety_gate:" + reason}
    if conf < 0.8:
        return {"applied": False, "target_qq": "", "minutes": mins, "confidence": conf, "reason": "low_confidence:" + reason}

    return {"applied": True, "target_qq": tq, "minutes": mins, "confidence": conf, "reason": reason}

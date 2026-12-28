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

from .circadian import CircadianStatus, compute_circadian_status, compute_circadian_status_async, run_dream_consolidation_cycle
from .config_utils import cfg_bool, cfg_get, cfg_int, is_session_blacklisted, normalize_blacklist_entries
from .continuity_monitor import ContinuityMonitor, ProtocolHealthSnapshot, format_duration_zh
from .memory_field import MemoryFieldStore
from .models import ExtractorHealth
from .quiet_resolver import QuietHoursResolver, QuietTargetStatus
try:
    from ..service_compat import require_service
except ImportError:  # pragma: no cover
    from service_compat import require_service  # type: ignore[no-redef]
from .space_gm import SpaceGM, _age_label

AUTONOMOUS_SOURCE_ID = "inner_habitat:autonomous"


_GENERIC_CARE_PHRASES = {
    "早上好", "早安", "晚上好", "晚安", "中午好", "主人早安", "主人晚安",
    "好好吃饭", "记得吃早饭", "记得吃早饭哦", "好好吃早饭", "记得吃饭", "按时吃饭",
    "早点睡觉", "早点睡", "多喝水", "注意身体", "照顾好自己", "爱你", "亲亲", "抱抱",
    "多喝热水", "好好休息", "早点休息", "晚安好梦", "做个好梦", "早安呀主人",
}


def _normalize_cn_phrase(txt: str) -> str:
    import re as _re
    s = str(txt or "")
    # Strip image/file/forward placeholders and quote markers so only real words match
    s = _re.sub(r"\[图片[^\]]*\]|\[表情[^\]]*\]|\[转发[^\]]*\]|\[视频[^\]]*\]|\[文件[^\]]*\]", "", s)
    s = _re.sub(r"\[(?:quote|At|at)[^\]]*\]", "", s)
    return _re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", s)


def _longest_common_substring(a: str, b: str) -> str:
    """Pure DP-free (by length window) longest common substring for short strings."""
    if not a or not b:
        return ""
    best = ""
    # Check substrings of a from longest to length 4 for containment in b (short inputs so fast)
    la, lb = len(a), len(b)
    maxlen = min(la, lb)
    for length in range(maxlen, 3, -1):
        for i in range(0, la - length + 1):
            sub = a[i:i + length]
            if sub in b:
                return sub
    return ""


def evaluate_private_repeat_guard(
    archive_db_path: Any,
    target_session: str,
    messages_payload: Any,
    *,
    now: float | None = None,
) -> tuple[bool, str]:
    """Prevent autonomous `send_message_to_user` from re-answering messages she already replied to.

    - Private chats (FriendMessage): if the user has NO new unreplied message at the tail, block
      quote-tags or substantive overlaps with recently answered user messages.
    - Group chats: ONLY block repeating/rephrasing her own very recent outbound lines (within 20 min);
      fresh replies to other people's recent topics are never touched (fail-open on any error).
    """
    sess = str(target_session or "").strip()
    is_private = ("FriendMessage" in sess) or (":Friend" in sess)
    if not sess or archive_db_path is None:
        return True, ""
    import contextlib as _ctx
    import sqlite3 as _sq
    from datetime import datetime as _dt

    p = Path(str(archive_db_path))
    if not p.is_file():
        return True, ""
    now_ts = float(now if now is not None else time.time())

    texts_out = []
    if isinstance(messages_payload, list):
        for m in messages_payload:
            if isinstance(m, dict):
                texts_out.append(str(m.get("text") or m.get("content") or ""))
            else:
                texts_out.append(str(m or ""))
    elif isinstance(messages_payload, str):
        texts_out = [messages_payload]
    out_raw = " ".join(t for t in texts_out if t).strip()
    if not out_raw:
        return True, ""

    try:
        with _ctx.closing(_sq.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=2.0)) as conn:
            rows_desc = conn.execute(
                "SELECT role, content, timestamp, message_id FROM archive_messages WHERE session_id = ? ORDER BY id DESC LIMIT 30",
                (sess,),
            ).fetchall()
        if not rows_desc:
            return True, ""
        rows = list(reversed(rows_desc))

        if not is_private:
            # Group self-echo guard: never repeat her own just-spoken lines verbatim/near-verbatim within 20m
            recent_self = [
                str(r[1] or "") for r in rows
                if str(r[0]) == "assistant" and 0.0 <= (now_ts - float(r[2] or 0.0)) <= 20 * 60
            ]
            clean_out = _normalize_cn_phrase(out_raw)
            if len(clean_out) >= 6 and recent_self:
                import difflib as _dl
                for prev in recent_self[-10:]:
                    cp = _normalize_cn_phrase(prev)
                    if len(cp) < 6:
                        continue
                    lcs = _longest_common_substring(clean_out, cp)
                    ratio = _dl.SequenceMatcher(None, clean_out, cp).ratio()
                    if ratio >= 0.62 or (len(lcs) >= 8 and lcs not in _GENERIC_CARE_PHRASES):
                        return False, (
                            f"防群内自我重复拦截：这句话与你刚在该群说过的话高度相似（「{prev[:26]}…」），"
                            "不要换几个词把同一个梗/意思紧接着又说一遍。请只针对真正的新话头自然接话，否则 keep_silent。"
                        )
            return True, ""

        # Private sessions: require that the latest user message IS already answered by her
        last_user_idx = None
        for i in range(len(rows) - 1, -1, -1):
            if str(rows[i][0] or "user") != "assistant":
                last_user_idx = i
                break
        if last_user_idx is None:
            return True, ""

        after_last_u = [r for r in rows[last_user_idx + 1:] if str(r[0]) == "assistant"]
        if not after_last_u:
            # User has an unanswered message -> always allow
            return True, ""

        last_bot_ts = max(float(r[2] or 0.0) for r in after_last_u)
        bot_hm = _dt.fromtimestamp(last_bot_ts).strftime("%H:%M") if last_bot_ts else "?"

        # Gather recent answered user messages (up to last 6 user rows before her latest reply)
        recent_u_rows = [
            r for r in rows[:rows.index(after_last_u[-1])]
            if str(r[0] or "user") != "assistant"
        ][-6:]

        if _re_quote_tag(out_raw):
            lu_ts0 = float(recent_u_rows[-1][2] or 0.0) if recent_u_rows else 0.0
            lu_hm0 = _dt.fromtimestamp(lu_ts0).strftime("%H:%M") if lu_ts0 else "?"
            return False, (
                f"防私聊重复回复拦截：对方近期私聊（最近一条 {lu_hm0}）你已经回复过了（最后回复 {bot_hm}），之后对方没有新留言；"
                "不要用 [quote]/引用 再去回复旧私聊。若是全新话题请去掉引用、直接讲新内容；否则请 keep_silent。"
            )

        # Check quoted message ID tokens if model wrote raw ID text
        for ur in recent_u_rows:
            mid = str(ur[3] or "").strip()
            uts = float(ur[2] or 0.0)
            if mid and len(mid) >= 5 and mid in out_raw and 0.0 <= (now_ts - uts) <= 3 * 3600:
                uhms = _dt.fromtimestamp(uts).strftime("%H:%M")
                return False, f"防私聊重复回复拦截：文本中包含了 {uhms} 已回复旧消息的 ID（{mid}），对方无新留言，请勿重答旧话。"

        # Substantive overlap check against last 6 already-answered user messages within 3 hours
        clean_out = _normalize_cn_phrase(out_raw)
        for ur in reversed(recent_u_rows):
            uts = float(ur[2] or 0.0)
            if uts <= 0 or (now_ts - uts) < 60.0 or (now_ts - uts) > 3 * 3600:
                continue
            clean_lu = _normalize_cn_phrase(str(ur[1] or ""))
            lcs = _longest_common_substring(clean_out, clean_lu)
            if len(lcs) >= 4 and lcs not in _GENERIC_CARE_PHRASES:
                uhms = _dt.fromtimestamp(uts).strftime("%H:%M")
                return False, (
                    f"防私聊重复接话拦截：这句话与 {uhms} 对方已经聊过、你也已回复过的旧话（「{str(ur[1])[:22]}…」）"
                    f"高度重合（共同片段「{lcs}」），对方之后没有新留言，不要隔一阵又把已回复的旧话翻出来说一遍。"
                    "如果是全新话题就换全新的内容说，否则请 keep_silent。"
                )

        # Rule C: rephrasing her OWN just-sent reply when the user has not said anything new since
        for br in reversed(after_last_u[-4:]):
            bts = float(br[2] or 0.0)
            if bts <= 0 or (now_ts - bts) > 3 * 3600:
                continue
            clean_b = _normalize_cn_phrase(str(br[1] or ""))
            lcs_b = _longest_common_substring(clean_out, clean_b)
            if len(lcs_b) >= 5 and lcs_b not in _GENERIC_CARE_PHRASES:
                bhms = _dt.fromtimestamp(bts).strftime("%H:%M")
                return False, (
                    f"防私聊自我重复拦截：你在 {bhms} 刚给对方的私聊回复里已经说过这层意思（「{str(br[1])[:26]}…」），"
                    f"本次内容与它重合（「{lcs_b}」），而对方此后没有新留言。不要把刚说过的话换种说法再发一遍，请 keep_silent。"
                )
        return True, ""
    except Exception:
        return True, ""


def _re_quote_tag(txt: str) -> bool:
    import re as _re
    return bool(_re.search(r"\[(?:quote|QUOTE|引用|回复)(?:[:：\]][^\]]*)?", str(txt or ""))) or ("[quote" in str(txt or "").lower())


class OutboundFloodGuard:
    """
    Technical bug/flood protection for autonomous send_message_to_user calls.
    Guards ONLY against runaway duplicate/rapid loops without imposing arbitrary daily caps.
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
        get_db_fn = getattr(context, "get_db", None)
        db = get_db_fn() if callable(get_db_fn) else None
        if db is None:
            mgr = getattr(context, "conversation_manager", None)
            db = getattr(mgr, "db", None) if mgr is not None else None
        if db is None:
            return None

        cur_cid = self.store.get_runtime_meta(self.META_CID_KEY, "").strip()
        try:
            turns = int(self.store.get_runtime_meta(self.META_TURNS_KEY, "0") or "0")
        except ValueError:
            turns = 0

        if cur_cid and not force_rotate and turns < self.max_turns:
            try:
                conv_store = getattr(db, "conversation_store", None)
                meta = await conv_store.get_metadata(cur_cid) if conv_store is not None else None
                if meta is not None and str(getattr(meta, "umo", "")) == self.admin_umo:
                    return cur_cid
            except Exception:
                pass

        platform_id = self.admin_umo.split(":", 1)[0] if ":" in self.admin_umo else "napcat"
        conv = await db.create_conversation(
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
        impulses.append(f"异稳态调节策略[{snap.allostatic_policy or 'self_care'}]：{snap.allostatic_drive}")
    if snap.emotional_debt:
        impulses.append(f"心里还留着 {len(snap.emotional_debt)} 件落差或未清的情绪余波")
    if store.get_thought_pool(limit=5, now=now):
        impulses.append("念头池里有挂着的事还没决定要不要做或说")

    open_proto = store.get_open_protocol_blackout()
    if open_proto is not None:
        impulses.append(
            f"QQ 协议端已断开约 {format_duration_zh(max(0.0, now - open_proto.started_at))}，暂时只能留在自己小屋里独处整理"
        )
    else:
        recent_resumes = store.get_active_surface_windows(now=now, min_turns=3)
        if recent_resumes and recent_resumes[0].kind == "hibernation":
            impulses.append(
                f"刚从持续 {format_duration_zh(recent_resumes[0].duration_sec)} 的休眠中苏醒，时间似乎跳过了一截"
            )

    phys = store.get_physiology()
    home = store.get_home_state()
    pantry = store.get_pantry_items()
    if len(home.clutter_items) >= 2:
        impulses.append(f"屋里留着{'、'.join(home.clutter_items[-2:])}等杂物，想顺手收拾整齐")
    if home.climate_comfort in {"freezing", "chilly"}:
        impulses.append("屋里这会儿偏凉，可以关窗、调高空调制热或换上暖和点儿的衣服")
    elif home.climate_comfort in {"muggy"}:
        impulses.append("屋里有点闷热，想开窗透透气或者调低空调制冷")
    if home.wetness >= 35.0 or home.draft_alert:
        impulses.append(home.draft_alert or "刚才沾了点雨露湿气，想关好窗靠暖气烘干一下")
    all_active_incl_stale = store.get_active_items(include_stale=True)
    stale_or_curio = [
        it for it in all_active_incl_stale if it.status == "stale" or it.namespace_id.startswith("curio:")
    ]
    if len(stale_or_curio) >= 2:
        impulses.append(f"桌面/储物里攒了 {len(stale_or_curio)} 件放坏或多余奇物，可用 space_interact(cleanup_stale/trash) 扔进垃圾桶")
    if pantry and (phys.hydration <= 0.32 or phys.stomach_load <= 0.24):
        impulses.append(f"有些{'渴了' if phys.hydration <= 0.32 else '饿了'}，茶水角小冰箱里正备着{pantry[0].display_name}")

    from .crafting import CraftingEngine
    ingredients = store.get_ingredient_items()
    if ingredients:
        recipes = store.get_craft_recipes()
        craftable = CraftingEngine.find_craftable_recipes(recipes, ingredients)
        if craftable:
            names = "、".join(r.name for r, _ in craftable[:3])
            impulses.append(f"原料箱有充足材料可做手工/点心（{names}），闲暇时可自主合成并酌情渲染成品图分享")

    idle_hours = (now - last_wake_at) / 3600.0 if last_wake_at > 0 else 99.0
    if idle_hours >= 3.5:
        impulses.append("距离上次自主整理已有一阵子，可做自由漫游或空间整理")
    try:
        we = store.world_engine()
        try:
            plots_now = list(we.list_plots(now) or [])
        except TypeError:
            plots_now = list(we.list_plots() or [])
        if any(isinstance(p, dict) and p.get("stage") == "ripe" for p in plots_now):
            impulses.append("星湾小镇农场的菜畦里有作物成熟了，可以去收菜")
        st_w = we.get_state() or {}
        layer_w = str(st_w.get("layer") or "home")
        hour_w = datetime.fromtimestamp(now).hour
        if layer_w != "home":
            if hour_w < 6 or hour_w >= 21:
                impulses.insert(0, "天色已晚/夜深了，你还在外面，该用 return_home 回阁楼休息了")
            else:
                loc_w = str(st_w.get("location_name") or "小镇").strip() or "小镇"
                impulses.append(
                    f"你现在出门在外（在{loc_w}），可以继续逛、吃喝随身包里的东西、和小镇居民聊聊或用 world_market 逛逛店"
                )
                try:
                    if layer_w == "portal_real":
                        impulses.append(
                            f"你正在真实世界的旅行中（此刻在{loc_w}），可以用 sightsee 看看风景、try_local_food 品尝当地小吃、write_note 写段旅行手账，想回家用 return_home"
                        )
                except Exception:
                    pass
        else:
            if idle_hours >= 6.0 and 8 <= hour_w < 18:
                arrived_ts = float(st_w.get("arrived_at") or 0.0)
                if arrived_ts <= 0 or (now - arrived_ts) >= 1800.0:
                    impulses.append(
                        "屋里一切都好，如果想透透气也可以去星湾小镇的海边或公园走走（用 `world_explore(action='go_to', ...)`），不想去就继续宅着"
                    )
    except Exception:
        pass
    return impulses


def build_autonomous_prompt(
    store: MemoryFieldStore,
    space_gm: SpaceGM,
    *,
    impulses: list[str],
    quiet_resolver: QuietHoursResolver | None = None,
    circadian: CircadianStatus | None = None,
    protocol_snap: ProtocolHealthSnapshot | None = None,
    session_blacklist: list[str] | None = None,
    reason: str = "",
    now: float | None = None,
) -> str:
    """Assemble pure objective materials + per-session exact quiet_hours status."""
    now = float(now if now is not None else time.time())
    snap = store.get_committed_snapshot()
    phys = store.get_physiology()
    items = store.get_active_items()
    thoughts = store.get_thought_pool(limit=8, now=now)
    relations = store.get_all_relations()
    recent_sessions = store.get_recent_active_sessions(limit=8)
    glance_txt = (
        space_gm.glance_file.read_text(encoding="utf-8")
        if space_gm.glance_file.is_file()
        else ""
    )

    dt_str = datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M")
    circ_desc = circadian.description if circadian else f"当前本地时间 {dt_str}"
    bio = getattr(circadian, "biorhythm", None)
    bio_phase = str(getattr(bio, "phase", "") or getattr(circadian, "bio_phase", "") or "awake_active")
    lines = [
        "[内生自主生活回合 · 无预设剧本 · 你拥有完全行动主权]",
        f"- 时间与生物钟：{dt_str} · {circ_desc}",
        f"- 唤醒动因：{'；'.join(impulses) if impulses else (reason or '自由漫游时段')}",
    ]
    if bio is not None:
        if bio_phase == "wake_inertia":
            lines.append("- 节律偏向：刚醒没多久，先顾自己喝口水、翻看昨夜睡眠期间有没有未读来信或梦里留下的念头。")
        elif bio_phase == "afternoon_dip":
            lines.append("- 节律偏向：午后有些犯懒走神，适合吃桌边点心或整理念头，不必勉强找话题闲扯。")
        elif bio_phase == "dark_phase_rest":
            lines.append("- 节律偏向：处于「暗面」低电量状态，只安静整理内部空间与情绪，暂不主动往外热闹。")
        elif bio_phase == "evening_bright":
            lines.append("- 节律偏向：傍晚亮面活力较好，若真有念头或礼物回礼，对外搭话最自然。")
        if phys.stomach_load <= 0.18:
            lines.append("- 躯体感受提醒：已经饿了好一阵了，看看桌面有没有吃的；真没有的话也可记入念头或和熟人提一嘴。")
    try:
        from .boundary_cooldown import read_active_cooldowns
        _cds = read_active_cooldowns(store)
        if _cds:
            _cd_parts = []
            for _aid, _info in list(_cds.items())[:5]:
                _rem = max(1, int((float(_info.get("until") or now) - now) / 60.0))
                _rsn = str(_info.get("reason") or "")[:18]
                _cd_parts.append(f"{_aid}（剩余约 {_rem} 分钟{_rsn and "，原因：" + _rsn}）")
            lines.append("- 你正在冷静回避的人（全方位屏蔽中，绝不主动私聊、在群里@或在群里隔空议论他们）：" + "；".join(_cd_parts))
    except Exception:
        pass
    if snap.mood_summary_text:
        lines.append(
            f"- 当前心境余韵（情绪背景，不是待办任务）：{snap.mood_summary_text}"
            "——这只是刚才互动的情绪余温；若里面提到的梗、话题或关系定位你刚才已经在聊天里回应过了，就不代表还欠一轮，绝不要拿它当理由再主动重复说一遍。"
        )
    if snap.allostatic_drive:
        lines.append(f"- 异稳态主动调节建议（{snap.allostatic_policy}）：{snap.allostatic_drive}")
    if snap.open_loops:
        fresh_loops = []
        for x in snap.open_loops:
            if not isinstance(x, dict) or not x.get("summary"):
                continue
            try:
                c_ts = float(x.get("created_at") or x.get("updated_at") or now)
            except Exception:
                c_ts = now
            if now - c_ts <= 24 * 3600:
                fresh_loops.append(str(x.get("summary") or ""))
        loops_txt = "；".join(fresh_loops[:3])
        if loops_txt:
            lines.append(
                f"- 心里挂着（近期旧事备忘，非对方新留言；若对应的话你已经回复过对方，就不要再重复主动提起）：{loops_txt}"
            )

    cues = phys.to_descriptive_cues(now)
    if cues:
        lines.append(f"- 客观身体体感：{'；'.join(cues)}")

    home = store.get_home_state()
    wardrobe = store.get_wardrobe_state()
    cur_outfit = wardrobe.current_outfit()
    placed_items = store.get_placed_items()
    pantry_items = [it for it in items if it.location == "pantry"]
    ingredient_items = store.get_ingredient_items()
    curio_items = [it for it in items if it.namespace_id.startswith("curio:")]
    desk_items = [it for it in items if it.location in {"desk", "mailbox"} and not it.namespace_id.startswith("curio:")]
    from .home_space import COMFORT_ZH_MAP, HVAC_MODE_ZH, WINDOW_STATE_ZH

    lines.append(
        f"- 当前小屋状态：位置={home.current_corner}（{home.activity}）｜穿着={cur_outfit.name}｜天气光影={home.weather}·{home.lighting}"
        f"｜室内={home.indoor_temp_c:.1f}°C({COMFORT_ZH_MAP.get(home.climate_comfort, home.climate_comfort)})"
        f"·空调={HVAC_MODE_ZH.get(home.hvac_mode, home.hvac_mode)}({home.hvac_target_c:.0f}°C)"
        f"·窗户={WINDOW_STATE_ZH.get(home.window_state, home.window_state)}"
        + (f"·雨露={home.wetness:.0f}%" if home.wetness >= 10 else "")
        + f"｜整洁度={home.tidiness}"
    )
    if curio_items:
        lines.append(f"- 次元仓库奇物格：{len(curio_items)} 件趣味奇物（可用 space_interact(trash) 丢进垃圾桶清理）")
    if pantry_items:
        p_lines = [
            f"{it.display_name}(余{it.servings_remaining}/{it.servings_total}份, id={it.event_id})"
            for it in pantry_items[:4]
        ]
        lines.append("- 茶水角小冰箱长期储备：" + "；".join(p_lines))
    if ingredient_items:
        from .crafting import CraftingEngine
        recipes = store.get_craft_recipes()
        craftable = CraftingEngine.find_craftable_recipes(recipes, ingredient_items)
        ing_txt = "、".join(f"{it.display_name}({it.servings_remaining}份)" for it in ingredient_items[:5])
        lines.append(
            f"- 原料储物箱：{ing_txt}"
            + (f"｜当前可合成：{'、'.join(r.name for r, _ in craftable[:4])}" if craftable else "")
        )
    if placed_items:
        pl_lines = [f"{it.display_name}@{it.location}({it.provenance})" for it in placed_items[:4]]
        lines.append("- 屋里已摆放的纪念品：" + "；".join(pl_lines))

    if desk_items:
        item_lines = [
            f"{it.display_name}（{it.sender_name}，{_age_label(it.received_at, now)}，可选：{','.join(it.affordances[:4])}，id={it.event_id}）"
            for it in desk_items[:4]
        ]
        lines.append("- 桌边未处置物件：" + "；".join(item_lines))

    if thoughts:
        th_lines = [f"{t['content']}（{t['thought_id']}）" for t in thoughts[:4]]
        lines.append("- 念头池：" + "；".join(th_lines))

    if recent_sessions:
        bl_cfg = {"session_blacklist": session_blacklist or []}
        sess_parts = []
        for s in recent_sessions[:8]:
            u = str(s["umo"])
            if session_blacklist and is_session_blacklisted(bl_cfg, umo=u):
                continue
            age_s = _age_label(s["last_ts"], now)
            if quiet_resolver is not None:
                qs: QuietTargetStatus = quiet_resolver.resolve_target(target_umo=u, now=now)
                if qs.admin_exempt:
                    q_tag = "管理员豁免全时段可达"
                elif qs.active_for_target:
                    q_tag = f"静默中({','.join(qs.matched_schemes)}{'至'+qs.next_open_str if qs.next_open_str else ''})"
                else:
                    q_tag = "当前可正常交流"
                sess_parts.append(f"{u}（{age_s}｜{q_tag}）")
            else:
                sess_parts.append(f"{u}（{age_s}）")
        if sess_parts:
            lines.append("- 最近联系过的会话及实时静默门控：\n  · " + "\n  · ".join(sess_parts[:6]))

    if relations:
        from .relationship_engine import STAGE_INDEX

        sorted_rels = sorted(
            relations.items(),
            key=lambda kv: (
                STAGE_INDEX.get(str(kv[1].get("阶段") or "初见"), 0),
                int(kv[1].get("交互", 0) or 0),
            ),
            reverse=True,
        )[:6]
        rel_bits = []
        for aid, info in sorted_rels:
            st = str(info.get("阶段") or "初见")
            lbl = str(info.get("主观标签") or "")
            arc = str(info.get("关系弧") or "steady")
            note = str(info.get("印象笔记") or "")
            st_show = f"{st}·{lbl}" if lbl else st
            arc_tag = f"[{arc}]" if arc != "steady" else ""
            rel_bits.append(f"{info.get('称呼')}({aid}, {st_show}{arc_tag}{', 印象:' + note[:20] if note else ''})")
        lines.append(f"- 重要关系与近况（优先惦记高阶梯或久未联系/修复中对象）：{'；'.join(rel_bits)}")

    if glance_txt:
        lines.append("\n[当前空间总览 GLANCE]\n" + glance_txt.strip())

    try:
        last_diary_ts = float(store.get_runtime_meta("last_diary_write_ts", "0") or "0")
    except ValueError:
        last_diary_ts = 0.0
    diary_cooldown_hint = ""
    if last_diary_ts > 0 and (now - last_diary_ts) < 3.0 * 3600.0:
        mins_ago = max(1, int((now - last_diary_ts) / 60))
        diary_cooldown_hint = (
            f"\n（提示：距上次写日记才过 {mins_ago} 分钟，请勿每轮重复按钟点报时写“肚子空/吹风”流水账；"
            "若无真正值得留念的新变化，优先打理物件/念头/技能或直接静默结束即可。）"
        )

    blk_lines, _ = ContinuityMonitor.render_epistemic_blackout_lines(
        store,
        protocol_snap=protocol_snap,
        surface_min_turns=3,
        now=now,
    )
    if blk_lines:
        lines.append("\n[离线/休眠与时间连续性边界]")
        lines.extend(blk_lines)

    open_proto = store.get_open_protocol_blackout()
    proto_offline_now = (open_proto is not None) or (protocol_snap is not None and protocol_snap.is_offline)
    outbound_clause = (
        "2. **QQ 协议端当前离线**：外部 QQ 通道已断开，**请勿尝试调用 `send_message_to_user` 向 QQ 发消息**（发不出去）；"
        "若有什么想等重连后对谁说的话，请先用 `inner_thought_manage` 放进念头池，或写进日记。\n"
        if proto_offline_now
        else (
            "2. **自主对外互动**：若真想找某人或某群说话，可先调用 `recall_peer_context` 对齐近况，再调用 `send_message_to_user(session=..., messages=[...])`；请尊重上方各群的「静默中」标记（系统也会拦截对非豁免静默群的自主打扰；管理员永远不受静默限制）。若不想说话，直接静默结束即可。\n"
            "   · 【场景边界】本回合以你的私聊会话作为后台运行容器启动，但你此刻是在「后台刷群 / 自由生活」：若发消息给某个群，必须用该群自己的 `session=群UMO` 且只谈该群的新话题；严禁把私聊对象的私人回应/私聊话题发到群里，也严禁把你刚在群里说过的梗或别人已撤回的话题在群里重新翻出来回复。同样地，若历史或外部场景里出现你与主人的私聊旧对话，只要对方的留言你已经回复过、之后对方没有新留言，就严禁再向私聊重复回应、续答或用 [quote] 引用那些旧消息（私聊回话只处理明确的新留言或全新主动开启的话题）。"
        )
    )

    lines.append(
        "\n[你可以自由做的事（没有必须说话的任务）]\n"
        "1. **纯内部生活（零打扰）**：用 `space_interact` 吃掉/收起桌上的物件、在确实有新感触时用 `space_write_trace` 写日记或刻痕、"
        f"用 `inner_thought_manage` 梳理念头、或用工作区文件/Python工具整理自己的 `{space_gm.root}`（包括更新 `EXTRA_PROMPT.md` 或沉淀 `skills/<名>/SKILL.md`）。\n"
        + outbound_clause
        + diary_cooldown_hint
    )
    try:
        layer_p = str((store.world_engine().get_state() or {}).get("layer") or "home")
        if layer_p == "home":
            lines.append(
                "- 外出提示：你此刻在阁楼里；想出门看看可以调 world_explore(action='go_to', location_id='vil:beach' 或 vil:park 等) 去星湾小镇；"
                '种花收菜、逛店买卖和看小钱包用 world_market 工具。在外时如需使用雨伞/暖手宝/保温杯等实用物品，用 `space_interact(action="use")`。'
            )
        else:
            lines.append(
                '- 你正出门在外：周围情况和可去地点可用 world_explore(action="look") 查看；想回阁楼调 world_explore(action="return_home")；'
                '吃饭喝水直接对随身包里的食物用 space_interact(eat/drink) 即可。如需使用雨伞/暖手宝/保温杯等实用物品，用 `space_interact(action="use")`。'
            )
    except Exception:
        pass
    return "\n".join(lines)


class AutonomousController:
    """Coordinates idle-first background_task wakeups, circadian sleep/dream consolidation, and preemption."""

    def __init__(
        self,
        *,
        context: Any,
        config: Any,
        store: MemoryFieldStore,
        space_gm: SpaceGM,
        quiet_resolver: QuietHoursResolver | None = None,
        livingmemory_db_path: Path | None = None,
        extractor_health: ExtractorHealth | None = None,
        continuity: ContinuityMonitor | None = None,
        gm_patrol_cb: Any = None,
        chat_browse: Any = None,
    ) -> None:
        self.context = context
        self.config = config
        self.store = store
        self.space_gm = space_gm
        self.quiet_resolver = quiet_resolver or QuietHoursResolver(context=context)
        self.livingmemory_db_path = livingmemory_db_path
        self.extractor_health = extractor_health or ExtractorHealth(available=False, source="unavailable")
        self.continuity = continuity or ContinuityMonitor()
        self.gm_patrol_cb = gm_patrol_cb
        self.flood_guard = OutboundFloodGuard()
        self.supply_scheduler: Any = None
        self._running_lock = asyncio.Lock()
        self._clock_task: asyncio.Task[Any] | None = None
        self._presence_task: asyncio.Task[Any] | None = None
        self._active_stop_signal: asyncio.Event | None = None
        self._last_admin_msg_at: float = 0.0
        self._last_wake_at: float = 0.0
        self._consecutive_errors = 0
        self._stopped = False
        self.chat_browse = chat_browse
        self._pending_browse_cursors: dict[str, int] | None = None

    def _admin_umo(self) -> str:
        return str(cfg_get(self.config, "admin_umo", "") or "").strip()

    def current_circadian(self, now: float | None = None, *, persist: bool = False) -> CircadianStatus:
        return compute_circadian_status(
            store=self.store,
            quiet_resolver=self.quiet_resolver,
            sleep_start_hour=cfg_int(self.config, "sleep_start_hour", 0),
            sleep_end_hour=cfg_int(self.config, "sleep_end_hour", 6),
            now=now,
            persist=persist,
        )

    async def current_circadian_async(self, now: float | None = None, *, persist: bool = False) -> CircadianStatus:
        return await compute_circadian_status_async(
            store=self.store,
            quiet_resolver=self.quiet_resolver,
            sleep_start_hour=cfg_int(self.config, "sleep_start_hour", 0),
            sleep_end_hour=cfg_int(self.config, "sleep_end_hour", 6),
            now=now,
            persist=persist,
        )

    def start_clock(self) -> None:
        self._stopped = False
        if self._clock_task is None or self._clock_task.done():
            self._clock_task = asyncio.create_task(self._clock_loop())
        if self._presence_task is None or self._presence_task.done():
            self._presence_task = asyncio.create_task(self._presence_loop())

    async def stop_clock(self) -> None:
        self._stopped = True
        if self._active_stop_signal is not None:
            self._active_stop_signal.set()
        for t in (self._clock_task, self._presence_task):
            if t is not None and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
        self._clock_task = None
        self._presence_task = None

    async def _presence_loop(self) -> None:
        """Lightweight 30s heartbeat & NapCat protocol link probe loop."""
        while not self._stopped:
            interval = max(15, cfg_int(self.config, "napcat_probe_interval_seconds", 30))
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                return
            if self._stopped or not cfg_bool(self.config, "enable", True):
                continue
            try:
                now = time.time()
                ContinuityMonitor.record_alive_pulse(self.store, now=now)
                if not cfg_bool(self.config, "presence_monitor_enabled", True):
                    continue
                probe = await self.continuity.probe_napcat_platform(self.context, now=now)
                surf_h = float(max(1, cfg_int(self.config, "blackout_surface_hours", 2)))
                trans, win = self.continuity.step_protocol_state(
                    self.store,
                    probe,
                    now=now,
                    surface_hours=surf_h,
                )
                if trans == "entered_offline" and win is not None:
                    logger.warning(f"[InnerHabitat] 检测到协议端离线 ({win.sub_reason}) | detail={probe.detail}")
                    self.space_gm.rebuild_projections(now=now)
                elif trans == "recovered" and win is not None:
                    logger.info(
                        f"[InnerHabitat] QQ 协议端已重连恢复 | 离线持续 {format_duration_zh(win.duration_sec)}"
                    )
                    self.space_gm.rebuild_projections(now=now)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.debug("[InnerHabitat] 在线探测循环异常", exc_info=True)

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

    async def trigger_dream_cycle(self, *, force: bool = False) -> tuple[bool, str, dict[str, Any]]:
        if self._running_lock.locked():
            return False, "当前已有自主或整理回合在运行中", {}
        async with self._running_lock:
            return await run_dream_consolidation_cycle(
                context=self.context,
                health=self.extractor_health,
                store=self.store,
                space_gm=self.space_gm,
                livingmemory_db_path=self.livingmemory_db_path,
                force=force,
                config=self.config,
            )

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
                now = time.time()
                if cfg_bool(self.config, "supply_scheduler_enabled", True):
                    if self.supply_scheduler is None:
                        from .supply_scheduler import SupplyScheduler
                        self.supply_scheduler = SupplyScheduler(self.store, self.space_gm)
                    fired = self.supply_scheduler.tick(now=now)
                    for fm in fired:
                        logger.info(f"[InnerHabitat] 定时空间补给已送达 | {fm}")
                w_mode = str(cfg_get(self.config, "weather_mode", "auto") or "auto")
                w_city = str(cfg_get(self.config, "weather_city", "") or "").strip()
                w_lat = float(cfg_get(self.config, "weather_lat", 0.0) or 0.0)
                w_lon = float(cfg_get(self.config, "weather_lon", 0.0) or 0.0)
                if w_mode != "pure_sim" and (w_city or (w_lat != 0.0 and w_lon != 0.0)):
                    last_w_ts = float(self.store.get_runtime_meta("last_open_meteo_ts", "0") or 0)
                    if (now - last_w_ts) >= 900.0:
                        from .weather_engine import fetch_open_meteo_weather

                        ws, new_geo, _ = await fetch_open_meteo_weather(
                            city=w_city,
                            lat=w_lat,
                            lon=w_lon,
                            geo_cache=self.store.get_weather_geo_cache(),
                            now=now,
                        )
                        if ws is not None:
                            self.store.save_weather_cache(ws, new_geo)
                            self.store.set_runtime_meta("last_open_meteo_ts", str(int(now)))
                ws_eff = self.store.get_effective_weather(self.config, now=now)
                self.store.advance_wardrobe_state(now=now, weather_snap=ws_eff, config=self.config)
                self.store.apply_relation_decay_all(now=now)
                self.store.advance_home_state(now=now, weather_snap=ws_eff, config=self.config)
                from .gm_sandbox import WorldCausalDirector
                WorldCausalDirector.tick(self.store, now=now)
                self.space_gm.rebuild_projections(now=now)
                if callable(self.gm_patrol_cb) and cfg_bool(self.config, "gm_patrol_enabled", True):
                    try:
                        await self.gm_patrol_cb(now=now)
                    except Exception:
                        logger.debug("[InnerHabitat] 定时 GM 巡检跳过", exc_info=True)
                if not cfg_bool(self.config, "autonomous_enabled", False):
                    continue
                if self._consecutive_errors >= 3:
                    continue

                circ = await self.current_circadian_async(now=now, persist=True)
                # Circadian Nocturnal Coupling:
                # During sleeping_dream, halt regular social autonomous wakeups
                # and instead perform 1 nocturnal Dream & LivingMemory consolidation cycle!
                if circ.phase == "sleeping_dream":
                    if cfg_bool(self.config, "dream_cycle_enabled", True) and circ.dream_due_tonight:
                        ok_d, msg_d, _ = await self.trigger_dream_cycle(force=False)
                        if ok_d:
                            logger.info(f"[InnerHabitat] 夜间做梦周期完成 | {msg_d}")
                    continue

                if not circ.allow_social_autonomous:
                    continue

                min_gap_sec = max(60, cfg_int(self.config, "autonomous_min_interval_minutes", 20) * 60)
                if self._last_wake_at > 0 and (now - self._last_wake_at) < min_gap_sec:
                    continue
                impulses = detect_endogenous_impulses(
                    self.store, last_wake_at=self._last_wake_at, now=now
                )
                if self.chat_browse is not None and cfg_bool(self.config, "autonomous_chat_browse_enabled", True):
                    try:
                        cb_imp = self.chat_browse.compute_browse_impulse(now=now)
                        if cb_imp and cb_imp not in impulses:
                            impulses.append(cb_imp)
                    except Exception:
                        pass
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
        if not admin_umo:
            return False, "未配置 admin_umo，已安全跳过跨会话自主唤醒（请在插件配置填写管理员会话 UMO 后启用）"
        now = time.time()
        circ = await self.current_circadian_async(now=now)
        if not force and not circ.allow_social_autonomous:
            return False, f"当前处于{circ.phase}阶段，已暂停常规社交自主唤醒"

        idle_guard = max(0, cfg_int(self.config, "autonomous_idle_guard_seconds", 60))
        if not force:
            if (now - self._last_admin_msg_at) < idle_guard:
                return False, f"管理员刚发言不久（<{idle_guard}s），延后自主唤醒以避免抢锁"
            if self._admin_turn_active(admin_umo):
                return False, "管理员当前正有主回合运行中，延后自主唤醒"

        self._pending_browse_cursors = None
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
                    quiet_resolver=self.quiet_resolver,
                    circadian=circ,
                    protocol_snap=self.continuity.protocol_snap,
                    session_blacklist=normalize_blacklist_entries(cfg_get(self.config, "session_blacklist", [])),
                    reason=reason,
                    now=now,
                )
                sd_svc = await require_service(
                    self.context, "acceleratoryue/astrbot_plugin_special_days", "special-days", timeout=0
                )
                if sd_svc is not None:
                    try:
                        sd_summary = await sd_svc.today_summary(admin_umo)
                        if sd_summary:
                            prompt = f"{prompt}\n\n[今日特殊日程参考]\n{sd_summary}"
                    except Exception:
                        pass

                browse_img_map: dict[str, Any] = {}
                browse_auto_ids: list[str] = []
                if self.chat_browse is not None and cfg_bool(self.config, "autonomous_chat_browse_enabled", True):
                    try:
                        browse_txt, next_curs, browse_stats = await asyncio.to_thread(
                            self.chat_browse.collect_preview, now=now, commit=False
                        )
                        if browse_txt:
                            prompt = f"{prompt}\n\n{browse_txt}"
                            self._pending_browse_cursors = dict(next_curs)
                            browse_img_map = self.chat_browse.last_preview_image_map()
                            browse_auto_ids = list(browse_stats.get("auto_image_ids") or [])
                        self.store.set_runtime_meta("chat_browse_last_stats_json", json.dumps({**browse_stats, "wake_ts": now}, ensure_ascii=False))
                        logger.info(
                            f"[InnerHabitat] 自主刷群素材已附入提示词 | groups={browse_stats.get('groups_included', 0)} "
                            f"new_msgs={browse_stats.get('total_new_group_msgs', 0)} mentions={browse_stats.get('mentions_count', 0)} "
                            f"priv_unread={browse_stats.get('private_unread_count', 0)} chars={browse_stats.get('block_chars', 0)} src={browse_stats.get('source')}"
                        )
                    except Exception as exc_b:
                        logger.debug(f"[InnerHabitat] 自主刷群素材收集跳过: {exc_b}")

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
                event.set_extra("_send_gate_internal", True)
                event.set_extra("_background_stop_signal", stop_signal)
                event.set_extra("_chat_browse_images_map", browse_img_map)
                event.set_extra("_chat_browse_auto_ids", browse_auto_ids)

                await self.context.get_event_queue().put(event)
                sess_mgr.bump_turn()
                self._last_wake_at = now
                self._consecutive_errors = 0
                logger.info(
                    f"[InnerHabitat] 已入队自主回合 | cid={autonomous_cid} phase={circ.phase} reason={reason}"
                )
                return True, f"已唤醒独立自主回合（cid={autonomous_cid[:8]}…，昼夜节律={circ.phase}）"
            except Exception as exc:
                self._pending_browse_cursors = None
                self._consecutive_errors += 1
                logger.exception("[InnerHabitat] 自主唤醒入队失败")
                return False, f"自主唤醒失败：{exc}"
    def commit_browse_cursors_if_done(self, *, completed: bool = True) -> None:
        """Commit passive browse cursors only after the autonomous turn completes without admin preemption."""
        pending = self._pending_browse_cursors
        self._pending_browse_cursors = None
        if not completed or not pending or self.chat_browse is None:
            return
        try:
            self.chat_browse.commit_cursors(pending)
        except Exception:
            logger.debug("[InnerHabitat] 提交自主刷群游标失败", exc_info=True)

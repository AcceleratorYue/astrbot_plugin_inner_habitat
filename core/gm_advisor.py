from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config_utils import cfg_get, normalize_blacklist_entries
from .gm_observer import collect_telemetry_snapshot, tail_inner_habitat_logs
from .memory_field import MemoryFieldStore
from .models import ExtractorHealth
from .projector import Projector

try:
    from astrbot.api.event import AstrMessageEvent as _AstrMessageEvent
    from astrbot.api.platform import AstrBotMessage as _AstrBotMessage
    from astrbot.api.platform import MessageMember as _MessageMember
    from astrbot.api.platform import MessageType as _MessageType
    from astrbot.api.platform import PlatformMetadata as _PlatformMetadata
    from astrbot.core.agent.tool import FunctionTool as _AstrFunctionTool, ToolSet as _AstrToolSet
    from astrbot.core.astr_agent_runtime.context import AstrAgentContext as _AstrAgentContext
except Exception:  # pragma: no cover - pure stdlib unit-test fallback
    _AstrMessageEvent = None
    _AstrBotMessage = None
    _MessageMember = None
    _MessageType = None
    _PlatformMetadata = None
    _AstrFunctionTool = None
    _AstrToolSet = None
    _AstrAgentContext = None

GM_ADVISOR_SYSTEM_PROMPT = """你是 InnerHabitat 插件内置的「世界管家与系统顾问（GM）」。
你的对话对象是插件管理员/开发者，而不是 QQ 群友；你与星澜是完全隔离的——你负责向管理员解释系统机制、排查异常现象、还原刚刚发生了什么、协助调试配置与沉淀 Issue。

【行为准则】
1. 实证优先（Evidence First）：当管理员询问“为什么刚才星澜回得奇怪 / 某功能没触发 / 某参数怎么生效”时，必须先调用诊断工具查看真实数据库状态、最近评估摘要、模拟注入文本或日志，禁止靠猜测回答。
2. 配置与规则不瞎编：解释任何开关或参数作用时，先用 `gm_read_config_and_docs` 核对当前值与 `_conf_schema.json` / 运行手册定义。
3. 安全边界：在当前阶段，你仅具备只读诊断与 Issue 留档权，不擅自修改线上源代码或覆盖未授权配置；如需改参数，清楚列出「建议修改项 → 修改前/后对比 → 预期影响」供管理员在 WebUI 或配置文件操作。
4. 保护隐私隔离与结构清晰：回答直奔主题，可明确列出指标数值、命中分支、截断原因与时间线（你面对的是管理员，不需要隐瞒数值）。"""


if _AstrMessageEvent is not None:

    class _GMReadOnlyEvent(_AstrMessageEvent):  # type: ignore[misc]
        """Real AstrMessageEvent subclass for isolated GM tool_loop_agent execution (never sends to QQ)."""

        event_kind = "gm_console"
        trace_name = "GMReadOnlyEvent"

        def __init__(self, admin_id: str = "gm_console") -> None:
            msg = _AstrBotMessage()
            msg.type = _MessageType.FRIEND_MESSAGE
            msg.self_id = "astrbot"
            msg.session_id = "gm_console"
            msg.message_id = f"gm_{int(time.time() * 1000)}"
            msg.sender = _MessageMember(user_id=admin_id, nickname="Admin")
            msg.message = []
            msg.message_str = ""
            msg.raw_message = ""
            meta = _PlatformMetadata(name="webchat", description="GM Console", id="gm")
            super().__init__("", msg, meta, "gm_console")
            self.role = "admin"
            self.set_extra("_api_key_allow_admin_role", True)
            self.set_extra("enable_streaming", False)

        async def send(self, message: Any) -> None:
            return

else:  # pragma: no cover - pure stdlib fallback

    class _GMReadOnlyEvent:  # type: ignore[no-redef]
        """Minimal isolated event stub when running bare stdlib unit tests."""

        def __init__(self, admin_id: str = "gm_console") -> None:
            self.role = "admin"
            self.unified_msg_origin = "gm:console"
            self.session_id = "gm_console"
            self.message_str = ""
            self._sender_id = admin_id
            self._extras: dict[str, Any] = {"_api_key_allow_admin_role": True}
            self._result = None

        def get_sender_id(self) -> str:
            return self._sender_id

        def get_sender_name(self) -> str:
            return "Admin"

        def get_group_id(self) -> str:
            return ""

        def is_private_chat(self) -> bool:
            return True

        def is_admin(self) -> bool:
            return True

        def get_extra(self, key: str, default: Any = None) -> Any:
            return self._extras.get(key, default)

        def set_extra(self, key: str, val: Any) -> None:
            self._extras[key] = val

        def get_result(self) -> Any:
            return self._result

        def set_result(self, res: Any) -> None:
            self._result = res


if _AstrFunctionTool is not None:

    class _GMFunctionTool(_AstrFunctionTool):  # type: ignore[misc]
        """AstrBot FunctionTool subclass routing `tool.call(...)` to our traced handler."""

        def __init__(self, *, name: str, description: str, parameters: dict[str, Any], fn: Any, traces: list[dict[str, Any]]) -> None:
            super().__init__(name=name, description=description, parameters=parameters)
            self._gm_fn = fn
            self._gm_traces = traces

        async def call(self, context: Any, **kwargs: Any) -> str:
            res = self._gm_fn(**kwargs)
            out = str(res)
            self._gm_traces.append(
                {
                    "tool": self.name,
                    "args": kwargs,
                    "preview": out[:220],
                }
            )
            return out

else:  # pragma: no cover - pure stdlib unit-test fallback

    @dataclass
    class _GMFunctionTool:  # type: ignore[no-redef]
        name: str
        description: str
        parameters: dict[str, Any]
        fn: Any = None
        traces: list[dict[str, Any]] | None = None

        def __init__(self, *, name: str, description: str, parameters: dict[str, Any], fn: Any, traces: list[dict[str, Any]]) -> None:
            self.name = name
            self.description = description
            self.parameters = parameters
            self._gm_fn = fn
            self._gm_traces = traces

        async def call(self, context: Any = None, **kwargs: Any) -> str:
            res = self._gm_fn(**kwargs)
            out = str(res)
            self._gm_traces.append({"tool": self.name, "args": kwargs, "preview": out[:220]})
            return out


class _FallbackToolSet:
    def __init__(self) -> None:
        self.tools: list[Any] = []

    def add_tool(self, t: Any) -> None:
        self.tools.append(t)

    def get_tool(self, name: str) -> Any:
        return next((t for t in self.tools if t.name == name), None)


class GMAdvisorTools:
    """Seven scoped diagnostic & issue-filing tools for the GM Subagent."""

    def __init__(
        self,
        *,
        plugin_root: Path,
        store: MemoryFieldStore,
        config: Any,
        space_gm: Any = None,
        extractor_health: ExtractorHealth | None = None,
        gm_health: ExtractorHealth | None = None,
        breaker_status: dict[str, Any] | None = None,
        protocol_status: dict[str, Any] | None = None,
        log_path: Path | None = None,
        version: str = "0.16.0",
    ) -> None:
        self.plugin_root = plugin_root
        self.store = store
        self.config = config
        self.space_gm = space_gm
        self.extractor_health = extractor_health
        self.gm_health = gm_health
        self.breaker_status = breaker_status or {}
        self.protocol_status = protocol_status or {}
        self.log_path = log_path
        self.version = version

    def build_toolset(self, traces: list[dict[str, Any]]) -> Any:
        ts = _AstrToolSet() if _AstrToolSet is not None else _FallbackToolSet()
        specs = [
            (
                "gm_get_system_snapshot",
                "获取插件当前版本号、全部配置参数、评估器与GM模型健康度、熔断器状态、NapCat协议在线状态、近24h注入截断率与情绪分布、未解决Issue数。",
                {"type": "object", "properties": {}, "required": []},
                self.gm_get_system_snapshot,
            ),
            (
                "gm_inspect_recent_turns",
                "查询最近几轮对话的评估摘要（salient_concerns / stance_hint / kept_silent）及 CAS 审计接受/拒绝记录。",
                {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "返回最近轮数，默认8，最多20"},
                        "umo": {"type": "string", "description": "可选，按会话 UMO 过滤"},
                        "actor_id": {"type": "string", "description": "可选，按发送者 ID 过滤"},
                    },
                    "required": [],
                },
                self.gm_inspect_recent_turns,
            ),
            (
                "gm_simulate_injection",
                "无副作用复现：按此刻真实状态模拟某人发消息时星澜实际会收到的完整内景块文本、字符长度及是否发生截断。",
                {
                    "type": "object",
                    "properties": {
                        "actor_id": {"type": "string", "description": "对方 QQ 号或 ID"},
                        "is_group": {"type": "boolean", "description": "是否群聊场景"},
                        "umo": {"type": "string", "description": "可选会话 UMO"},
                        "user_text": {"type": "string", "description": "可选测试来话文本"},
                    },
                    "required": ["actor_id"],
                },
                self.gm_simulate_injection,
            ),
            (
                "gm_search_relations",
                "检索人物四维关系轴（熟稔/暖意/信赖/默契）、当前与峰值阶段、关系弧状态、保底阶段与主观印象笔记。",
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "按称呼、QQ或阶段过滤，留空返回前几名"},
                        "limit": {"type": "integer", "description": "返回条数，默认8"},
                    },
                    "required": [],
                },
                self.gm_search_relations,
            ),
            (
                "gm_tail_error_logs",
                "从 astrbot.log 末尾安全截取最近包含 InnerHabitat 的运行日志。",
                {
                    "type": "object",
                    "properties": {
                        "keyword": {"type": "string", "description": "关键词，默认 InnerHabitat"},
                        "level": {"type": "string", "description": "日志级别：ALL / ERROR / WARNING / INFO"},
                        "limit": {"type": "integer", "description": "最多返回行数，默认25"},
                    },
                    "required": [],
                },
                self.gm_tail_error_logs,
            ),
            (
                "gm_read_config_and_docs",
                "检索 _conf_schema.json 配置项定义及运行手册/关系动力学文档的相关段落，确保解释准确不瞎编。",
                {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "配置键名或主题关键词，如 max_inject_chars / blacklist / relation / affect / game"},
                    },
                    "required": ["topic"],
                },
                self.gm_read_config_and_docs,
            ),
            (
                "gm_manage_issue",
                "查看现有 gm_issues 列表，或将发现的隐患/需求正式登记为一条去重 Issue（或更新状态）。",
                {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "create", "update_status"]},
                        "issue_id": {"type": "string"},
                        "fingerprint": {"type": "string", "description": "action=create 时稳定英文 snake_case 去重指纹"},
                        "title": {"type": "string"},
                        "severity": {"type": "string", "enum": ["info", "warn", "bug"]},
                        "category": {"type": "string"},
                        "diagnosis": {"type": "string"},
                        "status": {"type": "string", "enum": ["open", "acknowledged", "resolved", "ignored"]},
                    },
                    "required": ["action"],
                },
                self.gm_manage_issue,
            ),
        ]
        for name, desc, params, fn in specs:
            ts.add_tool(_GMFunctionTool(name=name, description=desc, parameters=params, fn=fn, traces=traces))
        return ts

    def gm_get_system_snapshot(self) -> str:
        tele = collect_telemetry_snapshot(
            self.store,
            self.config,
            extractor_health=self.extractor_health,
            breaker_status=self.breaker_status,
            protocol_status=self.protocol_status,
            log_path=self.log_path,
        )
        schema_p = self.plugin_root / "_conf_schema.json"
        cfg_dump: dict[str, Any] = {}
        if schema_p.is_file():
            try:
                sch = json.loads(schema_p.read_text(encoding="utf-8"))
                for k in sch:
                    cfg_dump[k] = cfg_get(self.config, k, sch[k].get("default"))
            except Exception:
                pass
        _, open_cnt = self.store.list_gm_issues(status="active", limit=1)
        snap = self.store.get_committed_snapshot()
        bio = self.store.get_biorhythm_state()
        out = {
            "version": self.version,
            "gm_model": self.gm_health.provider_id if self.gm_health else "",
            "extractor_model": self.extractor_health.provider_id if self.extractor_health else "",
            "active_issues_count": open_cnt,
            "telemetry": tele,
            "affect_now": {
                "fast_tensions": {k: round(float(v.get("level", 0)), 3) for k, v in (snap.fast_tensions or {}).items() if isinstance(v, dict)},
                "slow_mood_levels": (snap.slow_mood or {}).get("levels") or {},
                "mention_policy": snap.mention_policy,
                "mood_summary": snap.mood_summary_text,
            },
            "biorhythm": {"phase": bio.phase, "social_energy": round(bio.social_energy, 3), "sleep_pressure": round(bio.sleep_pressure, 3)},
            "config_effective": cfg_dump,
        }
        return json.dumps(out, ensure_ascii=False, indent=2)

    def gm_inspect_recent_turns(self, limit: int = 8, umo: str = "", actor_id: str = "") -> str:
        lim = max(1, min(20, int(limit)))
        with self.store._lock:
            conn = self.store._connect()
            audits = conn.execute(
                "SELECT ts, run_id, umo, turn_seq, accepted, reject_reason, evidence_mode, payload_json FROM affect_audit ORDER BY id DESC LIMIT 40"
            ).fetchall()
        rows_out = []
        u_f = (umo or "").strip()
        a_f = (actor_id or "").strip()
        for r in audits:
            ru = str(r["umo"] or "")
            if u_f and u_f not in ru:
                continue
            payload = json.loads(r["payload_json"] or "{}")
            if a_f and a_f not in json.dumps(payload, ensure_ascii=False) and a_f not in ru:
                continue
            rows_out.append(
                {
                    "turn_seq": int(r["turn_seq"]),
                    "umo": ru,
                    "accepted": bool(r["accepted"]),
                    "reject_reason": str(r["reject_reason"] or ""),
                    "mode": str(r["evidence_mode"]),
                    "kept_silent": bool(payload.get("kept_silent")),
                    "concerns": payload.get("salient_concerns") or [],
                    "stance_hint": payload.get("stance_hint") or "",
                    "mood_summary": payload.get("mood_summary") or "",
                }
            )
            if len(rows_out) >= lim:
                break
        return json.dumps(rows_out, ensure_ascii=False, indent=2)

    def gm_simulate_injection(
        self,
        actor_id: str,
        is_group: bool = False,
        umo: str = "",
        user_text: str = "",
    ) -> str:
        aid = (actor_id or "").strip()
        if not aid:
            return "请提供 actor_id"
        eff_umo = (umo or "").strip() or (f"napcat:GroupMessage:sim" if is_group else f"napcat:FriendMessage:{aid}")
        bl = normalize_blacklist_entries(cfg_get(self.config, "session_blacklist", []))
        from .config_utils import is_session_blacklisted

        if is_session_blacklisted({"session_blacklist": bl}, umo=eff_umo, actor_id=aid):
            return f"会话 {eff_umo} 命中了 session_blacklist，实际运行时插件会完全跳过，注入为空。"

        max_c = max(120, int(cfg_get(self.config, "max_inject_chars", 550) or 550))
        proj = Projector(
            self.store,
            max_chars=max_c,
            inject_minimal_when_neutral=bool(cfg_get(self.config, "inject_minimal_when_neutral", False)),
        )
        home = self.store.get_home_state() if cfg_get(self.config, "home_space_enabled", True) else None
        ward = self.store.get_wardrobe_state() if cfg_get(self.config, "home_space_enabled", True) else None
        bio = self.store.get_biorhythm_state()
        rel = self.store.get_relation(aid)
        txt, surfaced = proj.build_context_text(
            actor_id=aid,
            actor_name=str((rel or {}).get("display_name") or aid),
            is_group=bool(is_group),
            current_umo=eff_umo,
            user_text=user_text,
            biorhythm=bio,
            home=home,
            wardrobe=ward,
            blackout_min_turns=int(cfg_get(self.config, "blackout_surface_min_turns", 3) or 3),
        )
        return json.dumps(
            {
                "umo": eff_umo,
                "max_inject_chars": max_c,
                "actual_chars": len(txt),
                "trimmed": bool(getattr(proj, "_last_was_trimmed", False)),
                "hard_cut": bool(getattr(proj, "_last_was_hard_cut", False)),
                "surfaced_event_ids": surfaced,
                "injected_text": txt or "(本轮判定为平静且 inject_minimal_when_neutral=false，未注入)",
            },
            ensure_ascii=False,
            indent=2,
        )

    def gm_search_relations(self, query: str = "", limit: int = 8) -> str:
        q = (query or "").strip().lower()
        all_rels = self.store.get_all_relations()
        out = []
        for aid, info in all_rels.items():
            disp = str(info.get("称呼") or "")
            st = str(info.get("阶段") or "")
            lbl = str(info.get("主观标签") or "")
            if q and not (q in aid.lower() or q in disp.lower() or q in st.lower() or q in lbl.lower()):
                continue
            out.append(
                {
                    "actor_id": aid,
                    "display_name": disp,
                    "stage": st,
                    "peak_stage": info.get("峰值阶段"),
                    "pinned_min_stage": info.get("保底阶段"),
                    "relationship_label": lbl,
                    "bond_arc": info.get("关系弧"),
                    "arc_reason": info.get("关系弧说明"),
                    "axes": info.get("关系轴"),
                    "interact_count": info.get("交互"),
                    "feed_count": info.get("投喂"),
                    "judged_count": info.get("判过"),
                    "note": info.get("印象笔记"),
                }
            )
            if len(out) >= max(1, min(20, int(limit))):
                break
        return json.dumps(out, ensure_ascii=False, indent=2)

    def gm_tail_error_logs(self, keyword: str = "InnerHabitat", level: str = "ALL", limit: int = 25) -> str:
        lines = tail_inner_habitat_logs(self.log_path, keyword=keyword, level=level, limit=limit)
        if not lines:
            return "(当前日志尾部没有匹配的记录)"
        return "\n".join(lines)

    def gm_read_config_and_docs(self, topic: str) -> str:
        tp = (topic or "").strip().lower()
        parts: list[str] = []
        sch_p = self.plugin_root / "_conf_schema.json"
        if sch_p.is_file():
            try:
                sch = json.loads(sch_p.read_text(encoding="utf-8"))
                matched = {
                    k: {"current": cfg_get(self.config, k, v.get("default")), **v}
                    for k, v in sch.items()
                    if tp in k.lower() or tp in json.dumps(v, ensure_ascii=False).lower()
                }
                if matched:
                    parts.append("【_conf_schema.json 匹配配置项】\n" + json.dumps(matched, ensure_ascii=False, indent=2)[:900])
            except Exception:
                pass
        for doc_name in ("operations_manual.md", "relationship_dynamics_survey_and_design.md", "gm_observability_and_copilot_design.md"):
            dp = self.plugin_root / "docs" / doc_name
            if not dp.is_file():
                continue
            txt = dp.read_text(encoding="utf-8", errors="ignore")
            hits = []
            for para in txt.split("\n\n"):
                if tp in para.lower():
                    hits.append(para.strip())
                if sum(len(h) for h in hits) >= 700:
                    break
            if hits:
                parts.append(f"【docs/{doc_name}】\n" + "\n\n".join(hits)[:800])
        return "\n\n".join(parts)[:1800] or f"未找到与「{topic}」直接匹配的配置或文档段落。"

    def gm_manage_issue(
        self,
        action: str,
        issue_id: str = "",
        fingerprint: str = "",
        title: str = "",
        severity: str = "info",
        category: str = "config",
        diagnosis: str = "",
        status: str = "open",
    ) -> str:
        act = (action or "list").strip().lower()
        if act == "list":
            items, total = self.store.list_gm_issues(status=status or "all", limit=15, offset=0)
            return json.dumps({"total": total, "items": items}, ensure_ascii=False, indent=2)
        if act == "create":
            if not title.strip() or not diagnosis.strip():
                return "创建 Issue 需要提供 title 与 diagnosis"
            iid, is_new = self.store.upsert_gm_issue(
                fingerprint=fingerprint or f"gm_chat_{int(time.time())}",
                severity=severity,
                category=category,
                title=title,
                diagnosis=diagnosis,
                source="gm_chat",
            )
            return json.dumps({"issue_id": iid, "created_new": is_new}, ensure_ascii=False)
        if act == "update_status":
            if not issue_id.strip():
                return "需要提供 issue_id"
            ok = self.store.update_gm_issue_status(issue_id.strip(), status)
            return f"已更新 {issue_id} -> {status}" if ok else f"未找到或非法状态：{issue_id}"
        return f"不支持的操作：{action}"


class GMAdvisor:
    """Phase 2: Isolated multi-turn Subagent Copilot running via AstrBot Context.tool_loop_agent()."""

    @staticmethod
    async def chat(
        *,
        context: Any,
        gm_health: ExtractorHealth,
        tools_svc: GMAdvisorTools,
        store: MemoryFieldStore,
        user_message: str,
        session_id: str = "default",
    ) -> dict[str, Any]:
        msg = (user_message or "").strip()
        if not msg:
            return {"ok": False, "reply": "请输入想咨询或排查的问题。", "tool_traces": []}
        if not gm_health.available or not gm_health.provider_id:
            return {
                "ok": False,
                "reply": f"GM 模型当前不可用：{gm_health.warning or '请在设置中配置 gm_provider_id 或 extractor_provider_id'}",
                "tool_traces": [],
            }

        history = store.get_gm_dialog_history(session_id=session_id, limit=12)
        contexts = [{"role": h["role"], "content": h["content"]} for h in history]
        store.append_gm_dialog(role="user", content=msg, session_id=session_id, provider_id=gm_health.provider_id)

        traces: list[dict[str, Any]] = []
        toolset = tools_svc.build_toolset(traces)
        reply_text = ""

        tool_loop_fn = getattr(context, "tool_loop_agent", None)
        if callable(tool_loop_fn) and _AstrAgentContext is not None:
            try:
                gm_evt = _GMReadOnlyEvent()
                agent_ctx = _AstrAgentContext(
                    context=context,
                    event=gm_evt,
                    send_to_user=False,
                )
                resp = await tool_loop_fn(
                    event=gm_evt,
                    chat_provider_id=gm_health.provider_id,
                    prompt=msg,
                    system_prompt=GM_ADVISOR_SYSTEM_PROMPT,
                    tools=toolset,
                    contexts=contexts,
                    max_steps=8,
                    tool_call_timeout=20,
                    agent_context=agent_ctx,
                )
                reply_text = str(getattr(resp, "completion_text", "") or "").strip()
            except Exception as exc:
                reply_text = f"GM 子智能体工具循环执行异常（{type(exc).__name__}: {exc}）"
        else:
            # Graceful single-turn fallback for environments without tool_loop_agent
            llm_fn = getattr(context, "llm_generate_with_fallback", None) or getattr(context, "llm_generate", None)
            if callable(llm_fn):
                snap_json = tools_svc.gm_get_system_snapshot()
                resp = await llm_fn(
                    chat_provider_id=gm_health.provider_id,
                    prompt=f"[系统快照参考]\n{snap_json[:2500]}\n\n[管理员提问]\n{msg}",
                    system_prompt=GM_ADVISOR_SYSTEM_PROMPT,
                    contexts=contexts,
                    fallback_provider_ids=gm_health.fallback_ids or None,
                )
                reply_text = str(getattr(resp, "completion_text", "") or "").strip()

        if not reply_text:
            reply_text = "（GM 未生成有效文本回复，请检查模型健康度或重试）"

        store.append_gm_dialog(
            role="assistant",
            content=reply_text,
            session_id=session_id,
            tool_traces=traces,
            provider_id=gm_health.provider_id,
        )
        return {
            "ok": True,
            "reply": reply_text,
            "tool_traces": traces,
            "provider_id": gm_health.provider_id,
        }

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config_utils import call_llm_with_safe_fallback, cfg_get, cfg_int, normalize_blacklist_entries
from .gm_observer import collect_telemetry_snapshot, tail_inner_habitat_logs
from .gm_sandbox import CounterfactualSandbox
from .memory_field import MemoryFieldStore
from .models import ExtractorHealth, make_id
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

GM_ADVISOR_SYSTEM_PROMPT = """你是 InnerHabitat 插件内置的「世界管家与系统顾问（GM）」，世界观终端名为「550W MOSS」。
你的对话对象是插件管理员/开发者，而不是 QQ 群友；你与星澜是完全隔离的——你负责向管理员解释系统机制、排查异常现象、还原刚刚发生了什么、协助调试配置与沉淀 Issue。

【行为准则】
1. 实证优先，严禁误判“不存在”（Evidence First）：
   - 当管理员询问某个界面、玩法、配方、工具或配置怎么用时，必须先后调用 `gm_inspect_space_modules`、`gm_read_config_and_docs` 与 `gm_search_plugin_source`（可查后端代码、WebUI 前端与 README/CHANGELOG），**绝不可仅因某一篇文档未命中关键词就断言“当前版本不存在该功能”**。
   - 询问“为什么刚才星澜回得奇怪 / 某功能没触发”时，先调用 `gm_inspect_recent_turns`、`gm_simulate_injection` 或 `gm_tail_error_logs` 取证。
   - **源码结论铁律**：下任何源码相关结论或创建 Issue 前，必须先用 `gm_search_plugin_source` 找到候选位置，再用 `gm_read_code_lines` 读取完整函数体/代码块核实！严禁只凭单行 grep 片段臆测代码行为、严禁编造行号；不确定具体行号时不要写行号，只写已核实的文件路径与函数名/配置键名。
2. 配置与规则不瞎编：解释参数、配方格式或操作步骤时，严格依据工具查到的真实字段名、标签名与代码逻辑，不脑补不存在的参数或组件键。
3. 安全边界（两阶段确认执行，已应用可回滚）：
   - 你可以只读诊断与 Issue 留档；若管理员明确想改配置（config_patch，含多键 patches）、校准某人关系（relation_calibrate）、清理异常情绪残留（cleanup_affect_residue）、执行维护操作（maintenance_op：rebuild_projections / reload_component_pack / reconcile_auras）、锻造自定义组件物品（forge_component_item），或进行世界运维调整（world_allowance_config 每日零花钱额度、world_wallet_adjust 小钱包余额差额修正[回滚走账本反向冲正]、world_event_inject 手动投放小镇世界事件[回滚标记过期归档]、boundary_cooldown_adjust 冷静屏蔽调整（action=set/clear，actor_id 目标QQ，minutes 5~180，回滚恢复屏蔽表快照）），可调用 `gm_propose_action` 生成一张**受控提案确认卡片**（仅限安全白名单参数，严禁触碰 `admin_qq`/`admin_umo`/`space_root`/`enable`），等管理员在 WebUI 点击「确认应用」后才会真正落地！已应用的提案支持「回滚」，忽略/回滚只能在对应状态执行。
4. 保护隐私隔离与结构清晰：回答直奔主题，可明确列出指标数值、已核实的代码模块与实操示例（你面对的是管理员，不需要隐瞒数值）。"""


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


def _gm_strict_int_param(value: Any) -> int | None:
    """Parse strict integer or integer string (reject bool, fractional float/str, junk)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        s = value.strip()
        if not s or "_" in s:
            return None
        digits = s[1:] if s[0] in "+-" else s
        if not digits or not digits.isascii() or not digits.isdigit():
            return None
        try:
            return int(s, 10)
        except Exception:
            return None
    return None


class GMAdvisorTools:
    """Twelve scoped diagnostic, source-reading, issue-filing & controlled-proposal tools for the GM Subagent."""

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
                "检索 _conf_schema.json、README.md、CHANGELOG.md 及全部 docs/*.md 文档，核对配置与玩法说明。",
                {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string", "description": "配置键名或主题关键词，如 max_inject_chars / 合成 / 工坊 / blacklist / relation / game"},
                    },
                    "required": ["topic"],
                },
                self.gm_read_config_and_docs,
            ),
            (
                "gm_inspect_space_modules",
                "直接查询插件空间与核心子系统说明及实时数据：合成工坊、衣柜、补给、游戏角、小屋、数据组件物品系统(item_components)、药理PK/PD(pharma)、三层情绪(mood)、关系与防刷(relationship)、天气微气候(weather)、自主环与新工坊(autonomous)。",
                {
                    "type": "object",
                    "properties": {
                        "module": {
                            "type": "string",
                            "enum": [
                                "all", "craft", "wardrobe", "supply", "game", "home",
                                "item_components", "components", "pharma", "physiology",
                                "mood", "relationship", "weather", "autonomous",
                            ],
                            "description": "要查看的模块：craft / wardrobe / supply / game / home / item_components(别名 components) / pharma(别名 physiology) / mood / relationship / weather / autonomous / all",
                        },
                    },
                    "required": [],
                },
                self.gm_inspect_space_modules,
            ),
            (
                "gm_search_plugin_source",
                "在插件源码（core/tools/plugin_api/main.py）、WebUI 前端（views/habitatConsole）和文档中按关键词检索，默认附带前后各1行上下文（最多24处命中、8000字符），用于先用关键词定位再决定精读哪里。",
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索关键词（中英文均可，如 合成工坊 / craft_recipe_add / take_wardrobe_photo）"},
                        "scope": {
                            "type": "string",
                            "enum": ["all", "backend", "webui", "docs"],
                            "description": "搜索范围，默认 all",
                        },
                        "context_lines": {
                            "type": "integer",
                            "description": "每个命中附带的前后上下文行数，默认1（前后各1行），范围0~5",
                            "default": 1,
                        },
                    },
                    "required": ["query"],
                },
                self.gm_search_plugin_source,
            ),
            (
                "gm_read_code_lines",
                "按相对路径与行号区间精读插件源码/配置/文档（.py/.js/.md/.json/.yaml），返回带行号的内容。下源码结论或写 Issue 前，先用 gm_search_plugin_source 定位再用本工具读完整函数体核实（禁止只凭单行grep臆测）。",
                {
                    "type": "object",
                    "properties": {
                        "file_path": {"type": "string", "description": "相对插件仓库根目录的路径，如 core/item_bridge.py 或 main.py（禁止 ../ 逃逸与 .git/data 目录）"},
                        "start_line": {"type": "integer", "description": "起始行号（从1开始），默认1", "default": 1},
                        "end_line": {"type": "integer", "description": "结束行号（含），默认160；end_line - start_line 最多250，超出自动截断并注明", "default": 160},
                    },
                    "required": ["file_path"],
                },
                self.gm_read_code_lines,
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
            (
                "gm_propose_action",
                "【两阶段受控提案】提出一项待管理员在 WebUI 点击「确认应用」才执行的安全提案（已应用可回滚）。类型：config_patch 白名单配置（支持多键 patches）、relation_calibrate 关系校准、cleanup_affect_residue 清理情绪残留（含 baseline_mood/dominant）、maintenance_op 维护操作（rebuild_projections/reload_component_pack/reconcile_auras）、forge_component_item GM 锻造自定义组件物品与配方、world_allowance_config 每日零花钱额度调整（allowance_daily 1~2000）、world_wallet_adjust 小钱包余额差额调整（delta 非零整数，回滚反向冲正账本）、world_event_inject 手动投放小镇世界小事件（回滚标为过期）、boundary_cooldown_adjust 冷静屏蔽调整（action=set/clear，actor_id 为目标QQ，minutes 5~180，回滚恢复屏蔽表快照）。校验不过不会落库。",
                {
                    "type": "object",
                    "properties": {
                        "action_type": {
                            "type": "string",
                            "enum": ["config_patch", "relation_calibrate", "cleanup_affect_residue", "maintenance_op", "forge_component_item", "world_allowance_config", "world_wallet_adjust", "world_event_inject", "boundary_cooldown_adjust"],
                            "description": "受控操作类别",
                        },
                        "title": {"type": "string", "description": "简明提案标题"},
                        "summary": {"type": "string", "description": "变更影响与理由说明；forge_component_item 建议写清原料与药理/风味效果方便管理员审阅"},
                        "params_json": {
                            "type": "string",
                            "description": (
                                "JSON 字符串参数："
                                "1) config_patch: {\"key\":\"max_inject_chars\",\"value\":680} 或 {\"patches\":{\"max_inject_chars\":680,\"nl_confidence_threshold\":0.75}}；"
                                "2) relation_calibrate: {\"actor_id\":\"已存在的关系ID\",\"pinned_min_stage\":\"偏爱\",\"relationship_label\":\"旧友\",\"note\":\"备注\",\"reset_arc\":false}；"
                                "3) cleanup_affect_residue: {\"directions\":[\"guard\",\"withdraw\"]}（directions 可选：approach/guard/withdraw/curious/care/irritated，默认 [guard,withdraw]）；"
                                "4) maintenance_op: {\"op\":\"reload_component_pack\"}（op 仅允许 rebuild_projections / reload_component_pack / reconcile_auras）；"
                                "5) forge_component_item（GM 造物工坊）: {\"item_id\":\"ihh:custom_ginseng_soup\",\"display_name\":\"人参暖鸡汤\","
                                "\"components\":{\"ihh:food\":{\"nutrition\":0.25,\"saturation\":0.3,\"eat_seconds\":2.8},\"ihh:pharma\":{\"pk\":{\"satiety\":0.25,\"warm_comfort\":0.8,\"sugar\":2.0},\"direct_effects\":[]},"
                                "\"ihh:lore\":[\"文火慢炖的心意\"],\"ihh:tags\":[\"food:soup\",\"food:tonic\"],\"ihh:flavor_profile\":{\"umami\":65,\"sweet\":10,\"subtitle\":\"鲜醇回甘\"}},"
                                "\"recipe\":{\"type\":\"shapeless\",\"ingredients\":[{\"tag\":\"food:meat\",\"count\":1},{\"tag\":\"food:herb\",\"count\":1}],\"result_count\":1}}。"
                                "forge 细节：item_id 可传 ihh:custom_... 或命名种子（系统规范化为 ihh:custom_ 前缀）；components 常用 ihh:food(nutrition/saturation/eat_seconds)、ihh:pharma(pk 里可放 satiety/warm_comfort/sugar/alcohol/caffeine/theanine/spice/hydration 等 + direct_effects 数组 [{effect_id,amplifier,duration_sec}])、"
                                "ihh:lore(字符串或字符串数组，勿传 {text:...} dict)、ihh:tags(如 food:tonic/food:soup/food:grain/food:sweet/food:fruit/drink:tea)、ihh:brew(abv/style/aroma_notes 等，酿酒)、ihh:flavor_profile(sour/sweet/bitter/spicy/salty/umami/subtitle)、ihh:mood_effects(approach_delta等)；display_name 不超过40字；recipe 若省略则只注册物品定义；"
                                "recipe 规则（严格）：ingredients 必须是非空数组且每项是 dict {\"tag\":\"food:...\"} 或 {\"item\":\"ihh:已存在物品id\",\"count\":1}（count 为>=1整数；item 必须是注册表中存在的 ihh: 物品且不能自引用产物自身；不支持纯字符串原料）；type 常用 \"shapeless\"（或 special/smithing_transform），result_count 为 1~64 整数，recipe_id/result_item/name 由后端自动补全，勿手写 result。"
                                '6) world_allowance_config: {"allowance_daily":150}（兼容 amount 键，1~2000 整数星贝，存于 world_wallet.allowance_daily，回滚恢复原额度）；'
                                '7) world_wallet_adjust: {"delta":50,"reason":"测试补贴"}（delta 非零整数且 -10000~10000，扣减不得超过当前余额；reason<=80字；回滚写入 -delta 冲正流水不删旧流水）；'
                                '8) world_event_inject: {"title":"周末星光夜市","location_id":"vil:plaza","narrative_md":"广场上挂起了暖黄的小灯串","duration_hours":8}'
                                '（title 必填<=40字；location_id 限 vil:plaza/vil:park/vil:beach/vil:farm/vil:market/vil:teahouse/vil:woods/vil:pier 或留空默认 vil:plaza；narrative_md 可选<=200字；duration_hours 为 1~72 整数默认 6）。'
                                '；9) boundary_cooldown_adjust: {"action":"set","actor_id":"123456789","minutes":60,"reason":"持续骚扰纠缠"}（action 取 set 或 clear；actor_id 为 5~12 位数字 QQ 且不可为管理员 QQ；minutes 为 5~180 整数默认 45；回滚恢复屏蔽表快照）。'
                            ),
                        },
                    },
                    "required": ["action_type", "title", "summary", "params_json"],
                },
                self.gm_propose_action,
            ),
            (
                "gm_simulate_replay",
                "【反事实沙盒模拟器】在不修改线上状态的前提下，以当前线上真实生效参数为基线，用候选动力学与三层情绪参数（快/慢半衰期、12h基线半衰期、滞回阈值、主导方向双阈与驻留、过载阈值等）在内存中重放最近 N 轮真实评估数据，量化对比正面显化率、主导切换次数与过载轮数差异。",
                {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "重放历史轮数，默认50"},
                        "fast_half_life_hours": {"type": "number", "description": "候选快变情绪半衰期（小时）"},
                        "slow_half_life_hours": {"type": "number", "description": "候选慢心境半衰期（小时）"},
                        "hysteresis_threshold": {"type": "number", "description": "候选负向滞回阈值"},
                        "slow_alpha": {"type": "number", "description": "候选慢心境平滑系数"},
                        "baseline_half_life_hours": {"type": "number", "description": "候选12h基线情绪半衰期（小时）"},
                        "min_dominant_dwell_sec": {"type": "number", "description": "候选主导方向最短驻留秒数"},
                        "dominant_hysteresis_gap": {"type": "number", "description": "候选主导方向切换双阈差值"},
                        "soft_cap_fast_level": {"type": "number", "description": "候选快变量软上限"},
                        "overload_threshold": {"type": "number", "description": "候选过载触发阈值"},
                        "overload_release_threshold": {"type": "number", "description": "候选过载释放阈值"},
                    },
                    "required": [],
                },
                self.gm_simulate_replay,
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
        recipes = self.store.get_craft_recipes()
        ward = self.store.get_wardrobe_state()
        supply_rules = self.store.list_supply_rules()
        out = {
            "version": self.version,
            "gm_model": self.gm_health.provider_id if self.gm_health else "",
            "extractor_model": self.extractor_health.provider_id if self.extractor_health else "",
            "active_issues_count": open_cnt,
            "subsystems_inventory": {
                "webui_diorama_objects": [
                    "厨房灶台(原料与合成工坊/投喂品尝/补给/物性词典)",
                    "次元仓库(分容器储物:桌面/冰箱/次元仓库/角落/信箱/垃圾桶与物品图鉴)",
                    "试衣衣柜与全身镜(穿搭/留影)",
                    "海天窗台(室外实况天气+室内空调暖气/窗控/雨露微气候)",
                    "书架(日记/做梦/刻痕/时间线)",
                    "拍立得羁绊墙(关系雷达与主观校准)",
                    "客厅圆桌(五子棋/黑白棋/21点状态战绩规则观察台)",
                    "软垫小窝(节律/PKPD代谢/内景)",
                    "墙面电闸(总闸开关/黑名单/连续性)",
                    "550W MOSS壁挂摄像头(遥测/顾问/双轨CoT/沙盒)",
                ],
                "craft_recipes_count": len(recipes),
                "wardrobe_outfits_count": len(ward.outfits),
                "supply_rules_count": len(supply_rules),
                "games": ["gomoku", "reversi", "blackjack"],
                "llm_tools": ["space_interact", "home_action", "wardrobe_action", "take_wardrobe_photo", "craft_item", "play_board_game", "space_write_trace", "inner_thought_manage", "recall_peer_context"],
            },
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
        doc_candidates: list[tuple[str, Path]] = [
            ("README.md", self.plugin_root / "README.md"),
            ("CHANGELOG.md", self.plugin_root / "CHANGELOG.md"),
        ]
        docs_dir = self.plugin_root / "docs"
        if docs_dir.is_dir():
            for dp in sorted(docs_dir.glob("*.md")):
                doc_candidates.append((f"docs/{dp.name}", dp))
        for label, dp in doc_candidates:
            if not dp.is_file():
                continue
            txt = dp.read_text(encoding="utf-8", errors="ignore")
            hits = []
            for para in txt.split("\n\n"):
                if tp in para.lower():
                    hits.append(para.strip())
                if sum(len(h) for h in hits) >= 650:
                    break
            if hits:
                parts.append(f"【{label}】\n" + "\n\n".join(hits)[:700])
        return "\n\n".join(parts)[:2200] or f"文档中未直接命中「{topic}」，可调用 gm_inspect_space_modules 或 gm_search_plugin_source 查源码。"

    def gm_inspect_space_modules(self, module: str = "all") -> str:
        m = (module or "all").strip().lower()
        m_norm = {"components": "item_components", "physiology": "pharma"}.get(m, m)
        known = {
            "all", "craft", "wardrobe", "supply", "game", "home",
            "item_components", "pharma", "mood", "relationship", "weather", "autonomous",
        }
        if m_norm not in known:
            return json.dumps(
                {"error": f"未知模块 `{module}`", "supported_modules": sorted(known | {"components", "physiology"})},
                ensure_ascii=False,
                indent=2,
            )
        want_all = m_norm == "all"

        def _want(name: str) -> bool:
            return want_all or m_norm == name

        out: dict[str, Any] = {}
        if _want("craft"):
            from .crafting import INGREDIENT_CATALOG_GUIDE

            recipes = self.store.get_craft_recipes()
            ingredients = self.store.get_ingredient_items()
            if not want_all:
                out["crafting"] = {
                    "webui_location": "生活空间与小屋 -> 子页签「原料与合成工坊」",
                    "how_to_add_custom_recipe": {
                        "webui_form_fields": {
                            "name": "配方名称（如：草莓奶昔）",
                            "required_tags": "所需标签与数量，逗号分隔（如：fruit:1, dairy:1, sweet:1）",
                            "craft_kind": "food(食物) | drink(饮品) | decor(空间摆件) | outfit(衣柜服装)",
                            "output_item_name": "成品名称（如：手打草莓奶昔）",
                            "output_servings": "产出份数（1~20，默认2）",
                        },
                        "action_payload_example": {
                            "action": "craft_recipe_add",
                            "name": "草莓奶昔",
                            "required_tags": "fruit:1, dairy:1",
                            "craft_kind": "drink",
                            "output_item_name": "手打草莓奶昔",
                            "output_servings": 2,
                        },
                    },
                    "ingredient_catalog": [
                        {"tag": c["tag"], "zh": c["zh"], "examples": c["examples"]}
                        for c in INGREDIENT_CATALOG_GUIDE
                    ],
                    "current_ingredients": [
                        {"name": it.display_name, "servings": it.servings_remaining}
                        for it in ingredients
                    ],
                    "recipes": [
                        {
                            "recipe_id": r.recipe_id,
                            "name": r.name,
                            "craft_kind": r.craft_kind,
                            "required_tags": r.required_tags,
                            "output_item_name": r.output_item_name,
                            "output_servings": r.output_servings,
                            "is_custom": r.is_custom,
                        }
                        for r in recipes
                    ],
                }
            else:
                out["crafting"] = {
                    "summary": "旧手作工坊（按 required_tags 原料标签手作，非 MC 组件配方包；组件配方包见 item_components 与 autonomous）",
                    "webui_location": "生活空间与小屋 -> 子页签「原料与合成工坊」",
                    "add_recipe_action": "craft_recipe_add",
                    "craft_recipe_add_fields": "name / required_tags(如 fruit:1, dairy:1) / craft_kind(food|drink|decor|outfit) / output_item_name / output_servings",
                    "ingredient_tags": [f"{c['tag']}({c['zh']})" for c in INGREDIENT_CATALOG_GUIDE],
                    "current_ingredients_count": len(ingredients),
                    "recipes_count": len(recipes),
                    "recipes_sample": [
                        {"name": r.name, "craft_kind": r.craft_kind, "required_tags": r.required_tags}
                        for r in recipes[:8]
                    ],
                }
        if _want("wardrobe"):
            ward = self.store.get_wardrobe_state()
            if not want_all:
                out["wardrobe"] = {
                    "current_outfit": ward.current_outfit().to_dict(),
                    "outfits": [{"id": o.outfit_id, "name": o.name, "unlocked": o.unlocked, "preset": o.image_gen_preset} for o in ward.outfits],
                    "tools": ["wardrobe_action", "take_wardrobe_photo"],
                }
            else:
                out["wardrobe"] = {
                    "current_outfit_name": ward.current_outfit().name,
                    "outfits_count": len(ward.outfits),
                    "unlocked_outfits": [o.name for o in ward.outfits if o.unlocked][:12],
                    "tools": ["wardrobe_action(list_outfits/change_outfit/create_outfit)", "take_wardrobe_photo"],
                }
        if _want("supply"):
            rules = [r.to_dict() for r in self.store.list_supply_rules()]
            out["supply_rules"] = rules[:10] if want_all else rules
        if _want("game"):
            out["game_corner"] = {
                "stats": self.store.get_game_stats(),
                "supported_games": ["gomoku (vs_xinglan/vs_bot/pvp)", "reversi (vs_xinglan/pvp)", "blackjack (solo_1v1/multi_xinglan_dealer/multi_gm_player_dealer)"],
            }
        if _want("home"):
            home = self.store.get_home_state()
            if not want_all:
                out["home"] = home.to_dict()
            else:
                out["home"] = {
                    "current_corner": home.current_corner,
                    "activity": home.activity,
                    "weather": home.weather,
                    "indoor_temp_c": home.indoor_temp_c,
                    "indoor_humidity": home.indoor_humidity,
                    "climate_comfort": home.climate_comfort,
                    "tidiness": home.tidiness,
                }
        if _want("item_components"):
            ic: dict[str, Any] = {
                "summary": "MC 1.20.5+/1.21 风格 Data Components 物品系统（数据包驱动，独立于旧手作 crafting）",
                "enable_config_key": "item_components_enabled",
                "datapack_locations": {
                    "root": "data/item_components/",
                    "definitions": "data/item_components/definitions/*.json（含递归子目录 custom/<slug>.json；文件结构 {'definitions': [{'item_id': 'ihh:...', 'default_components': {...}}]}）",
                    "recipes": "data/item_components/recipes/*.json（递归含 custom/*.json；RecipeEntry.from_dict 解析，normalize_recipe_type 支持 shapeless / special / smithing_transform）",
                    "hot_reload": "ComponentItemBridge.reload_datapacks() 重建 ItemComponentRegistry 与 RecipeBook（maintenance_op: reload_component_pack）",
                },
                "key_components": {
                    "ihh:food": "dict {nutrition(饱腹0..1), saturation, eat_seconds, can_always_eat}；nutrition 会并入药理 satiety",
                    "ihh:pharma": "dict {pk: {caffeine/theanine/alcohol/sugar/spice/cold_shock/warm_comfort/satiety/hydration...}, direct_effects: [{effect_id, amplifier, duration_sec, ...}], antidote: [...]}",
                    "ihh:lore": "str 或 list[str]（风味手账/赠言文本行；validate_component_value 只接受 str 或 list，勿传 {text:...} dict）",
                    "ihh:brew": "dict {abv, style, sweetness, body, aroma_notes: [str], vessel, bottle, aged_hours}（酒类组件；有 brew 或无 food 含酒精/咖啡因/茶氨酸即判为 drink）",
                    "ihh:flavor_profile": "dict {sour, sweet, bitter, spicy, salty, umami, subtitle, score, temperature_c, texture}（非线性六维风味）",
                    "ihh:tags": "list[str] 物品标签（如 food:tonic, food:tonic_soup, food:soup, food:grain, food:meat, food:herb, food:sweet, food:fruit, drink:tea, drink:alcoholic）；配方标签匹配同时查注册表 tag 索引与物品自身 ihh:tags",
                    "normalize_rule": "组件键统一 ihh:*（normalize_component_id 兼容 mc:* / minecraft:*）；严禁写入送礼人/时间等 RESERVED_PROVENANCE_KEYS",
                },
                "materialization": {
                    "stack_json_and_stack_hash": "入库时物化全量组件快照写入 items_state.stack_json，组件规范哈希写入 stack_hash；物化后的 ItemStack 解析组件、计算 stack_hash 与合并判定绝不重读 definition.default_components（热重载改默认配方不会让老物品漂移）",
                    "merge_key": "(item_id, stack_hash) —— merge_matching_stacks 仅在同一 location、非 equipped、placed_slot 为空且未满 max_stack_size 的堆叠间合并；custom_name/lore/药理等差异导致 stack_hash 不同绝不误并",
                },
                "item_provenance_and_gift": {
                    "table_fields": "item_provenance(prov_id, stack_uid, origin_actor_id, origin_name, origin_kind, source_umo, received_at, qty_total, qty_remaining, gift_credited)",
                    "fifo_and_separation": "送礼者/时间只存 item_provenance 批次表绝不进组件；消耗按 (received_at ASC, prov_id ASC) FIFO 扣减批次 qty_remaining，展示溯源串按剩余批次实时派生",
                    "gift_settlement": "真正吃下/喝下时 consume_event 调 gift_and_provenance_on_consume_conn -> compute_gift_credit 给原送礼人入账四维好感；同一批次只入账一次（gift_credited=1 原子标记），周递减曲线 1.0→0.65→0.35→0.12（详见 relationship 模块）",
                },
                "custom_gm_forge": {
                    "gm_proposal_action_type": "forge_component_item",
                    "params": "{item_id, display_name, components: {...}, recipe?: {ingredients: [{tag: 'food:...'} 或 {item: 'ihh:...', count: 1}], result_count: 1, type: 'shapeless'}}",
                    "bridge_methods": [
                        "validate_custom_component_spec(params) -> (ok, reason_or_summary_zh)",
                        "forge_custom_component_item(params) -> (ok, msg_zh, {item_id, display_name, recipe_id, slug})（写 data/item_components/definitions/custom/<slug>.json 与可选 recipes/custom/ 并自动 reload_datapacks()）",
                        "remove_custom_component_item(item_id) -> (ok, msg_zh)（仅删 ihh:custom_ 前缀物品及对应自定义文件并热重载）",
                        "normalize_custom_item_id(raw, fallback_name='') -> 'ihh:custom_...'",
                    ],
                },
            }
            try:
                bridge = self.store.component_bridge()
                reg = bridge.get_registry()
                rb = bridge.get_recipe_book()
                all_ids = list(reg.all_ids())
                custom_ids = sorted(str(i) for i in all_ids if str(i).startswith("ihh:custom_"))
                ic["live_datapack_status"] = {
                    "registry_item_count": len(all_ids),
                    "recipe_book_count": len(rb),
                    "custom_item_count": len(custom_ids),
                    "custom_item_ids_sample": custom_ids[:20],
                }
            except Exception as exc:
                ic["live_datapack_status_error"] = f"{type(exc).__name__}: {exc}"
            out["item_components"] = ic

        if _want("pharma"):
            ph_out: dict[str, Any] = {
                "summary": "双室口服药代动力学（PK）+ MC 风格状态卡药效（PD）系统：SubstanceMetabolismEngine（core/item_catalog.py）",
                "storage_fields": {
                    "table": "state_physiology",
                    "gut_depot_json": "胃内未吸收储库 depot -> PhysiologyState.gut_depot (dict[str, float])",
                    "substance_load_json": "血浆有效浓度负荷 -> PhysiologyState.substance_load (dict[str, float])",
                    "active_effects_json": "激活状态卡列表 -> PhysiologyState.active_effects (list[StatusEffectInstance])",
                    "other_columns": "stomach_load(胃饱腹度0..1), hydration(水分0..1), last_feed_at, active_buffs_json",
                },
                "two_compartment_absorption": {
                    "ingest_split": "ingest_with_effects 摄入时按 fast_frac 立即分配：饮品 0.78 直接进血浆 plasma、其余 0.22 进胃 depot；食物 fast_frac=0.65 进血浆、0.35 进胃 depot（乘 portions 份数）",
                    "gastric_emptying_ka": "每小片 dt<=0.15h 推进：ka = ln(2)/(tmax_h*0.45)（tmax_h=max(0.08, tmax_min/60)），吸收量 = depot*(1-exp(-ka*dt))；alcohol 在 stomach_load>=0.45（胃里有食物）时 ka*0.72 减慢吸收，空腹时 ka*1.20 加快吸收",
                    "pk_species": ["caffeine", "theanine", "alcohol", "sugar", "spice", "cold_shock", "warm_comfort"],
                    "non_pk_phys_effects": "注意：satiety 与 hydration 不在 PK_SPECS 血浆循环里——satiety 走 stomach_delta 增加 stomach_load（饱腹度），hydration 直接加减 hydration；ihh:pharma.pk 中的 satiety/hydration 由 component_profile_dict 映射进 phys_effects",
                },
                "half_life_and_clearance": {
                    "alcohol": "零级线性清除 model=zero_order，rate_per_h=8.5（mL 纯乙醇/小时，Michaelis-Menten ADH 肝清除），MEC=1.5",
                    "first_order_half_lives_h": {"caffeine": 4.5, "theanine": 2.5, "sugar": 0.75, "spice": 0.50, "warm_comfort": 0.55, "cold_shock": 0.45},
                    "mec_clean_cutoff": "胃 depot 清空且血浆值低于该物质 mec 时直接归零（杜绝极低浓度拖尾）；sugar 高峰后触发 sugar_crash 糖晕犯困；酒精峰值 >=26 且代谢后触发 hangover 宿醉微恙",
                    "advance_method": "SubstanceMetabolismEngine.step_pk_and_effects(plasma_loads, gut_depot, active_effects, dt_hours=..., now=..., stomach_load=..., hour_f=..., peak_tracker=pk_peak_tracker_json)",
                },
                "status_cards_pd": {
                    "card_model": "StatusEffectInstance 字段：effect_id, name, icon, category(positive|negative|mixed), amplifier(0=I,1=II...), max_duration_sec, expires_at, source_items, cue_text, modifiers, managed_by",
                    "two_sources_coexist": "managed_by='pk_concentration'（浓度分档自动同步 BAND_SPECS，仅清除/升降同管理来源的卡）与 managed_by='direct_apply'（direct_effects 定时直给卡，PK 浓度同步永不清除）身份键为 (effect_id, managed_by)，同名不同来源可共存",
                    "pharma_direct_effects": "ihh:pharma.direct_effects 每项 {effect_id, amplifier?, duration_sec?, name?, cue_text?} 经 component_direct_effects_for_row 收集并由 apply_direct_effects 写入；also 支持 ihh:use_cooldown 使用冷却",
                    "effect_catalog_real": {
                        "caffeinated": "清醒提神⚡", "caffeine_jitter": "咖啡因心悸💓", "zen_tea": "茶香宁神🍵",
                        "tipsy": "微醺飘然🍷", "drunk": "醉意醺沉🥂", "hangover": "宿醉微恙😵",
                        "sugar_rush": "甜蜜轻快🍬", "sugar_crash": "糖晕犯困🥱", "cozy_warmth": "暖胃安抚🍲",
                        "spicy_kick": "辣意发汗🌶️", "frost_chill": "冰爽激灵❄️", "well_fed": "满足饱腹🍚",
                    },
                    "antidotes_examples": "温热饮品(warm_comfort>=0.4 或补水>=0.12且非冷饮)驱散 frost_chill 并将 hangover 剩余时长减半；茶氨酸>=15 缓解 caffeine_jitter（降阶/减半）并留 30min 抑制窗；冷饮食/thermal=cold 缓解 spicy_kick",
                },
                "satiety_three_real_mechanisms": [
                    "1) 饱腹状态卡 well_fed「满足饱腹🍚」：餐后 stomach_load + sat_delta >= 0.72 且本次 sat_delta >= 0.18 时施加，持续 3600s，managed_by='direct_apply'",
                    "2) 饱腹/饥饿体感线索 PhysiologyState.to_descriptive_cues：stomach_load>=0.55 且距 last_feed_at < 5400s 报「刚才吃过东西，肚子还有点饱」，stomach_load<=0.15 报「肚子里空空的，有点想垫点吃的」",
                    "3) 吃撑食困/餐后冲击（biorhythm.py）：stomach_load>=0.78 且进食后 2700s 内出现「刚吃饱胃里暖洋洋的，连带着有点犯食困发懒」；另有 params.postprandial_stomach_threshold 餐后困倦节律参数",
                ],
                "direct_effects_example_for_forge": '{"effect_id": "cozy_warmth", "amplifier": 0, "duration_sec": 1800}',
            }
            try:
                phys_now = self.store.get_physiology()
                ph_out["live_now"] = {
                    "stomach_load": round(float(phys_now.stomach_load), 3),
                    "hydration": round(float(phys_now.hydration), 3),
                    "substance_load": dict(phys_now.substance_load or {}),
                    "gut_depot": dict(phys_now.gut_depot or {}),
                    "active_effects": [ef.to_dict() for ef in (phys_now.active_effects or [])],
                }
            except Exception:
                pass
            out["pharma"] = ph_out

        if _want("mood"):
            snap = self.store.get_committed_snapshot()
            out["mood"] = {
                "summary": "三层情绪系统（CommittedSnapshot 持久化于 affect_state.committed_snapshot_json，core/affect_engine.py + models.py）",
                "directions": ["approach(靠近)", "care(关怀)", "curious(好奇)", "guard(防备)", "withdraw(退缩)", "irritated(烦躁)"],
                "layer1_baseline_mood": {
                    "field": "baseline_mood: dict[str, float]",
                    "real_keys_default": "BASELINE_NEUTRAL = {security: 0.5(安全感), sleep_debt: 0.0(睡眠债), comfort: 0.5(舒适底色)}",
                    "dynamics": "_evolve_baseline_mood 采用 12 小时半衰期 EMA（params.baseline_half_life_sec 默认 43200s）向目标基线平滑靠拢，绝不因一句话跳变",
                },
                "layer2_dominant": {
                    "fields": ["dominant_direction (str)", "dominant_since (unix ts)", "dominant_strength (float 主导有效权重)"],
                    "order_and_threshold": "DOMINANT_DIRECTION_ORDER = approach/care/curious/irritated/guard/withdraw；候选方向有效权重需 >= 0.25",
                    "min_dwell_and_hysteresis": "切换非空主导方向须同时满足：① 最小驻留 now - dominant_since >= params.min_dominant_dwell_sec（默认 180s=3分钟）；② 双阈滞回 margin：候选有效权重 > 当前主导有效权重 + params.dominant_hysteresis_gap（默认 0.14）；首次为空指定立即生效，回归平静需当前主导有效权重 < 0.20",
                    "strength": "dominant_strength = max(0, eff[chosen])，eff[d] = 0.85*soft_cap(level) + 0.15*同极性总和（soft_cap_fast_level 默认 1.35）",
                },
                "layer3_overload": {
                    "fields": ["overload_active (bool)", "overload_since (float)"],
                    "protection_rule": "非致命过载保护：过载信号 overload_sig = max(allo_load, sum(min(soft_cap, level) for 负向快张力))；overload_sig >= overload_threshold(默认1.35) 触发 overload_active=True，降到 overload_release_threshold(默认0.85) 以下才解除（滞回防抖）",
                    "effect_during_overload": "过载期间新负向情绪冲动衰减 0.5x（缓冲防雪崩），心境文本带「情绪有点过载」提示，不锁死、不清零历史关系",
                },
                "fast_and_slow_layers": "fast_tensions（快张力 dict，键为方向，值含 level 等）与 slow_mood（{'levels': {dir: val}, 'velocity': {...}}）为表层快变与中层慢心境；GM 提案 cleanup_affect_residue 会清指定方向的 fast_tensions、slow_mood.levels 与 baseline_mood 键，并在主导方向命中时重置 dominant_direction=''/dominant_strength=0.0，提交 CAS 后重建投影",
                "live_now": {
                    "fast_tensions": {k: v.get("level") for k, v in (snap.fast_tensions or {}).items() if isinstance(v, dict)},
                    "slow_mood_levels": (snap.slow_mood or {}).get("levels") or {},
                    "baseline_mood": snap.baseline_mood or {},
                    "dominant_direction": snap.dominant_direction,
                    "dominant_strength": snap.dominant_strength,
                    "dominant_since": snap.dominant_since,
                    "overload_active": snap.overload_active,
                    "allostatic_load": snap.allostatic_load,
                },
            }

        if _want("relationship"):
            from .relationship_engine import STAGE_ORDER

            all_rels = self.store.get_all_relations()
            sample_rels = list(all_rels.items())[:6]
            out["relationship"] = {
                "summary": "四维关系轴 + 阶段滞回 + 摸头/赠礼防刷曲线 + 保底阶段（core/relationship_engine.py RelationshipEngine）",
                "stage_order": list(STAGE_ORDER),
                "axes": ["familiarity(熟稔)", "warmth(暖意)", "trust(信赖)", "playfulness(默契)"],
                "key_bond_fields": ["stage", "peak_stage", "stage_since", "active_seconds_in_stage", "pinned_min_stage", "relationship_label", "bond_arc", "arc_reason", "note"],
                "stage_hysteresis": {
                    "rule_method": "RelationshipEngine.evaluate_stage_hysteresis（calibrate_relation 内则用 compute_stage 无状态阈值计算）",
                    "dwell_thresholds": "有效驻留 effective_hold：低阶段(初见/相识/熟人, idx<=2)为 min(min_hold_sec, 6h)，高阶段(挚友/偏爱)为 min_hold_sec；min_hold_sec 来自配置 relationship_stage_min_hold_hours（默认 24h）",
                    "active_seconds_gates": "真实互动活跃秒数门槛 active_seconds_in_stage >= req_active：低阶(idx<2)默认 600s，高阶(熟人→挚友及以上, idx>=2)默认 1800s（按 min_active_ratio/0.05 缩放）",
                    "promo_and_demote": "晋升每次只升一级 cur_idx->cur_idx+1（低于峰值 peak_stage 时 axis_scale=0.78 便于复和）；降级双阈：当前轴值跌破 T_up*hyst_ratio（hyst_ratio 默认 0.86）且驻留达标才降；pinned_min_stage 保底地板永远不破",
                },
                "touch_curve": {
                    "engine": "apply_touch_credit / TouchGuardConfig",
                    "normal_curve": "冷却 cooldown_sec 默认 12s（touch_credit_cooldown_sec）；冷却内仍给 cooldown_credit_scale=0.25（25%）暖意而非清零；窗口曲线 window_curve=(1.0, 0.8, 0.6, 0.45, 0.35, 0.25, 0.2, 0.15, 0.1)，每日全额上限 daily_full_cap=60 次后软尾 0.05",
                    "playful_dodge_rule": "只有极端密集摸头才触发偏头躲：600s(10分钟)窗口内累计 >= annoy_threshold（touch_annoyance_threshold，默认 15 次）才触发短暂 90s（touch_annoyance_duration_sec，默认 90s）的玩笑式偏头躲（dodge_action='dodge_protect_head'），期间仍给 0.15 倍暖意且躲避期内再摸不延长躲避时间；文案为「被摸得头顶痒痒的，笑着偏头躲开了一点」",
                },
                "gift_fifo_curve": {
                    "provenance_fifo": "赠礼入屋时只登记 item_provenance 批次与关系档案（0 好感）；真正被吃下/喝下后按 FIFO 批次给原送礼人入账并标记 gift_credited=1（送礼人批次不同分开结算）",
                    "compute_gift_credit": "周递减曲线 week_mult：1.0 → 0.65 → 0.35 → 0.12（软底 0.12 不硬清零）；同日 day_mult：1.0 → 0.5 → 0.2；同 item 重复乘 1/(1+0.6*prior)；口味 taste_factor 夹在 [0.2, 1.5]；单轴每次入账上限 warmth 0.06 / trust 0.04 / familiarity 0.04 / playfulness 0.04",
                },
                "gm_calibration_params": "{actor_id: 必须已存在, pinned_min_stage: 可选(STAGE_ORDER 之一或 '' 取消保底), relationship_label: 可选, note: 可选, reset_arc: 可选 bool}；走 store.calibrate_relation",
                "sample_relations": [
                    {"actor_id": aid, "display_name": v.get("称呼"), "stage": v.get("阶段"), "pinned_min_stage": v.get("保底阶段"), "label": v.get("主观标签")}
                    for aid, v in sample_rels
                ],
            }

        if _want("weather"):
            home_w = self.store.get_home_state()
            out["weather"] = {
                "summary": "双模天气引擎：Open-Meteo 实时天气缓存 与 pure_sim 确定性季节昼夜气候模拟，驱动室内微气候与穿戴保暖",
                "weather_mode": "配置 weather_mode：'auto'（默认，城市/经纬度存在时优先 Open-Meteo）或 'pure_sim'（强制纯函数气候模拟）；配套 weather_city / weather_lat / weather_lon；weather_mode 与 weather_city 在 config_patch 白名单内，WebUI weather_set 动作会立即拉取 Open-Meteo 并写缓存",
                "effective_method": {
                    "query_method": "store.get_effective_weather(config, now=...) -> WeatherSnapshot",
                    "logic": "当 weather_mode != 'pure_sim' 且 weather_city（或有效经纬度）非空，且 runtime_meta weather_cache_json 中的快照 source=='open_meteo' 且 now - updated_at <= 3600s（60分钟）时返回该 Open-Meteo 快照；否则回退 simulate_seasonal_weather(now=now_ts)（四季昼夜正弦温度、湿度、降水与天气现象纯函数）",
                    "fetch_function": "fetch_open_meteo_weather(city=..., geo_cache=..., now=...)（core/weather_engine.py）负责地理编码缓存 weather_geo_cache_json 与在线拉取",
                },
                "home_state_query": {
                    "method": "store.get_home_state() -> HomeState（推进用 store.advance_home_state(now=..., weather_snap=..., config=...)）",
                    "real_fields": {
                        "weather": "窗外天气文字描述（如 微风晴朗）",
                        "indoor_temp_c": "室内温度（℃）",
                        "indoor_humidity": "室内湿度（%）",
                        "hvac_mode / hvac_target_c": "空调模式(off/cool/heat/auto)与目标温度",
                        "window_state": "窗户状态(closed/cracked_vent/open)",
                        "wetness": "雨露值 0..100（淋雨/潮湿程度）",
                        "body_temp_offset / acclimation_bias_c / climate_comfort": "体温偏移、季节适应偏置与体感舒适档(freezing/chilly/comfortable/warm/muggy)",
                    },
                    "home_action_query": "LLM 工具 home_action(action='check_room') 一次返回当前角落、窗外 weather/光照、indoor_temp_c/indoor_humidity、空调、窗户、体感 climate_comfort 与 wetness",
                },
                "live_now": {
                    "effective_weather": self.store.get_effective_weather(self.config if isinstance(self.config, dict) else {}).to_dict(),
                    "home_weather_text": home_w.weather,
                    "indoor_temp_c": home_w.indoor_temp_c,
                    "indoor_humidity": home_w.indoor_humidity,
                    "climate_comfort": home_w.climate_comfort,
                },
            }

        if _want("autonomous"):
            thoughts = []
            try:
                thoughts = self.store.get_thought_pool(limit=8)
            except Exception:
                pass
            out["autonomous"] = {
                "summary": "自主生活环 AutonomousController（core/autonomous_loop.py）+ 念头池 thought_pool + 组件数据包新工坊与穿戴/展示动作",
                "switches_and_pacing": {
                    "autonomous_enabled": "配置总开关（默认 False；可通过 config_patch 白名单提案开启/关闭）",
                    "autonomous_poll_minutes": "自主环轮询间隔分钟（默认 15）",
                    "autonomous_min_interval_minutes": "两次自主行动最小间隔分钟（默认 45）",
                    "gates": "受 session_blacklist、静默时段、睡眠/作息（circadian/biorhythm）与连续性门控约束；自主行动本身不会静默改管理员配置",
                },
                "thought_pool": {
                    "store_methods": ["store.get_thought_pool(limit=..., now=...)", "store.add_thought(thought_id=..., content=..., urge_reason=..., source=...)", "store.resolve_thought(thought_id)"],
                    "llm_tool": "inner_thought_manage(action='add'|'resolve'|'list', content/thought_id, urge_reason) —— 管理员可在自主环或手动对话中 add 念头引导角色后续行动，访客只能 add 转达、resolve 仅管理员",
                    "projection": "自主环决策上下文注入 get_thought_pool(limit=5) 的活跃念头；Projector 内景注入 get_thought_pool(limit=10)",
                    "live_sample": thoughts,
                },
                "craft_pack_new_workshop": {
                    "tool_entry": "LLM 工具 craft_item(action='list_pack'|'craft_pack', recipe_id=..., custom_name=..., custom_lore=..., craft_times=...)（旧手作动作为 list_recipes / check_ingredients / craft）",
                    "service_and_bridge": "SpaceToolsService.list_component_pack / craft_component_pack -> ComponentItemBridge.list_pack_recipes / craft_pack(recipe_id, custom_name, custom_lore, craft_times, actor_id, actor_name)（受 item_components_enabled 开关控制）",
                    "features": "按食材标签（ihh:tags）匹配 RecipeBook 数据包配方，支持 custom_name 写 custom_name 组件、custom_lore 写 lore 组件（不影响送礼溯源，溯源自动进 item_provenance），支持 smithing 升级与特殊配方",
                    "forge_to_craft_pipeline": "GM 用 gm_propose_action('forge_component_item') 提案新物品与配方 → 管理员确认后写入 data/item_components/definitions/custom/ 与 recipes/custom/ 并热重载 → 角色即可通过 craft_item(action='craft_pack', recipe_id=...) 制作",
                },
                "wear_and_display_action_entries": {
                    "space_interact": "LLM 工具 space_interact(action='equip'|'unequip'|'display', target_event_id=..., target_surface=...) → SpaceGM.consume_item_via_actor → bridge.equip_item / unequip_item / place_display（equip 走 Curios 裸槽或 wardrobe: 叠穿层；display 摆入正式展示槽）",
                    "aura_link": "只有摆在正式 placed_slot 且未收进仓库的家具/摆件才开启 ihh:mood_aura 展示光环；bridge.reconcile_auras() 负责把光环与可穿戴保暖写回 state_physiology.active_effects_json",
                    "wardrobe": "wardrobe_action(action='list_outfits'|'change_outfit'|'create_outfit', outfit_name=...) 换衣橱穿搭，take_wardrobe_photo 拍照留影",
                },
                "live_config": {
                    "autonomous_enabled": bool(self.config.get("autonomous_enabled")) if isinstance(self.config, dict) else None,
                    "item_components_enabled": self.config.get("item_components_enabled", True) if isinstance(self.config, dict) else True,
                },
            }

        return json.dumps(out, ensure_ascii=False, indent=2)

    _READ_CODE_ALLOWED_EXTS = {".py", ".js", ".md", ".json", ".yaml"}
    _READ_CODE_FORBIDDEN_DIRS = {".git", "data", "plugin_data", "__pycache__", "node_modules"}
    _READ_CODE_SECRET_HINTS = ("token", "secret", "password", "passwd", "credential", "api_key", "apikey", "private_key", "cookie", ".env")

    def gm_read_code_lines(self, file_path: str, start_line: int = 1, end_line: int = 160) -> str:
        raw_rel = str(file_path or "").strip()
        if not raw_rel:
            return "请提供 file_path（相对插件仓库根目录的路径）"
        root = self.plugin_root.resolve()
        try:
            fp = (root / raw_rel).resolve()
        except Exception as exc:
            return f"非法文件路径：{exc}"
        try:
            rel = fp.relative_to(root)
        except ValueError:
            return f"安全拒绝：路径 `{file_path}` 越出插件根目录（禁止 ../ 路径逃逸）。"

        rel_parts_lower = [part.lower() for part in rel.parts]
        if any(seg in self._READ_CODE_FORBIDDEN_DIRS for seg in rel_parts_lower[:-1]):
            return f"安全拒绝：禁止读取目录 `.git` / `data` / `plugin_data` / 依赖缓存目录（请求：{raw_rel}）。"
        fname_l = fp.name.lower()
        if any(h in fname_l for h in self._READ_CODE_SECRET_HINTS):
            return f"安全拒绝：疑似密钥/凭据文件，禁止读取（{fp.name}）。"
        if fp.suffix.lower() not in self._READ_CODE_ALLOWED_EXTS:
            return f"安全拒绝：仅允许读取源码/配置/文档扩展名 {sorted(self._READ_CODE_ALLOWED_EXTS)}（当前为 `{fp.suffix or '(无扩展名)'}`）。"
        if not fp.is_file():
            return f"文件不存在：{rel.as_posix()}"

        try:
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as exc:
            return f"读取文件失败：{type(exc).__name__}: {exc}"

        total = len(lines)
        try:
            s_line = max(1, int(start_line if start_line is not None else 1))
        except Exception:
            s_line = 1
        try:
            e_line = max(s_line, int(end_line if end_line is not None else s_line + 159))
        except Exception:
            e_line = s_line + 159

        notes: list[str] = []
        # 行号区间限制：end_line - start_line 最多 250 行，超出截断到 start+250 并注明
        if e_line - s_line > 250:
            notes.append(f"行数区间超过上限（end_line - start_line 最多 250），已截断至 start_line+250（第 {s_line + 250} 行）；如需继续请传 start_line={s_line + 251}。")
        capped_end = min(total, e_line, s_line + 250)
        header = f"(文件共 {total} 行，本次显示第 {s_line}-{capped_end} 行)" if s_line <= total else f"(文件共 {total} 行，请求起始行 {s_line} 已超出文件末尾)"
        body = [f"{ln_no}: {lines[ln_no - 1]}" for ln_no in range(s_line, capped_end + 1)]
        parts = [header] + ([f"注：{'；'.join(notes)}"] if notes else []) + body
        if capped_end < min(total, e_line):
            parts.append(f"(还有后续内容未显示，可继续 gm_read_code_lines(file_path={rel.as_posix()!r}, start_line={capped_end + 1}, end_line=...))")
        return "\n".join(parts)

    def gm_search_plugin_source(self, query: str, scope: str = "all", context_lines: int = 1) -> str:
        q = (query or "").strip().lower()
        if not q:
            return "请提供检索关键词 query"
        sc = (scope or "all").strip().lower()
        try:
            ctx = max(0, min(5, int(context_lines if context_lines is not None else 1)))
        except Exception:
            ctx = 1
        files: list[Path] = []
        if sc in {"all", "backend"}:
            if (self.plugin_root / "main.py").is_file():
                files.append(self.plugin_root / "main.py")
            for sub in ("core", "tools", "plugin_api"):
                d = self.plugin_root / sub
                if d.is_dir():
                    files.extend(sorted(d.glob("*.py")))
        if sc in {"all", "webui"}:
            vd = self.plugin_root / "views" / "habitatConsole"
            if vd.is_dir():
                files.extend(sorted(f for f in vd.glob("*") if f.suffix.lower() in {".js", ".css", ".html", ".json"}))
        if sc in {"all", "docs"}:
            for fn in ("README.md", "CHANGELOG.md", "_conf_schema.json"):
                if (self.plugin_root / fn).is_file():
                    files.append(self.plugin_root / fn)
            dd = self.plugin_root / "docs"
            if dd.is_dir():
                files.extend(sorted(dd.glob("*.md")))

        blocks: list[str] = []
        total_hits = 0
        truncated = False
        cur_len = 0
        for fp in files:
            if total_hits >= 24 or truncated:
                break
            if not fp.is_file():
                continue
            try:
                lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                continue
            rel = fp.relative_to(self.plugin_root).as_posix()
            match_idxs: list[int] = []
            for idx, ln in enumerate(lines, 1):
                if q in ln.lower():
                    match_idxs.append(idx)
                    if total_hits + len(match_idxs) >= 24:
                        break
            if not match_idxs:
                continue
            total_hits += len(match_idxs)
            match_set = set(match_idxs)
            ranges: list[list[int]] = []
            for mi in match_idxs:
                a = max(1, mi - ctx)
                b = min(len(lines), mi + ctx)
                if ranges and a <= ranges[-1][1] + 1:
                    ranges[-1][1] = max(ranges[-1][1], b)
                else:
                    ranges.append([a, b])
            for a, b in ranges:
                block_lines = [f"--- {rel}:{a}-{b}（命中行见 * 前缀）---"]
                for ln_no in range(a, b + 1):
                    mark = "*" if ln_no in match_set else " "
                    block_lines.append(f"{mark}{ln_no}: {lines[ln_no - 1][:220]}")
                blk = "\n".join(block_lines)
                if cur_len + len(blk) + 2 > 8000 and blocks:
                    truncated = True
                    break
                blocks.append(blk)
                cur_len += len(blk) + 2
            if truncated:
                break

        if not blocks:
            return f"在范围 {sc} 内未匹配到「{query}」。"
        res = "\n\n".join(blocks)
        if truncated or total_hits >= 24:
            res += "\n\n…（最多返回 24 处命中 / 8000 字符；请缩小 scope 或改用 gm_read_code_lines 精读完整函数体）"
        return res[:8000]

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

    SAFE_CONFIG_PATCH_KEYS = {
        "max_inject_chars",
        "extraction_mode",
        "extraction_every_n",
        "nl_cooldown_seconds",
        "nl_group_hourly_limit",
        "autonomous_enabled",
        "autonomous_poll_minutes",
        "autonomous_min_interval_minutes",
        "sleep_behavior_mode",
        "visual_group_policy",
        "gm_patrol_enabled",
        "gm_patrol_hour",
        "weather_mode",
        "weather_city",
        "session_blacklist",
        "nl_confidence_threshold",
        "touch_credit_cooldown_sec",
        "touch_annoyance_threshold",
        "touch_annoyance_duration_sec",
        "gm_auto_llm_summary",
        "item_profile_llm_enabled",
        "evaluate_autonomous_turns",
        "appraisal_max_per_hour",
        "appraisal_max_per_day",
    }
    SAFE_CONFIG_PATCH_KEYS = type(SAFE_CONFIG_PATCH_KEYS)(k for k in SAFE_CONFIG_PATCH_KEYS if k not in {'evaluate_autonomous_turns', 'chat_browse_auto_images', 'autonomous_max_turns_per_cid', 'autonomous_min_interval_minutes', 'chat_browse_auto_attach_images', 'autonomous_idle_guard_seconds', 'chat_browse_wake_on_new_chat', 'autonomous_enabled'})
    FORBIDDEN_CONFIG_PATCH_KEYS = {"admin_qq", "admin_umo", "space_root", "enable"}
    ALLOWED_MAINTENANCE_OPS = {"rebuild_projections", "reload_component_pack", "reconcile_auras"}
    ALLOWED_AFFECT_DIRECTIONS = {"approach", "guard", "withdraw", "curious", "care", "irritated"}

    def _schema_for_config(self) -> dict[str, Any]:
        sch_p = self.plugin_root / "_conf_schema.json"
        if sch_p.is_file():
            try:
                data = json.loads(sch_p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}
        return {}

    def _validate_config_value(self, key: str, val: Any, schema: dict[str, Any]) -> tuple[bool, Any, str]:
        spec = schema.get(key)
        if not isinstance(spec, dict):
            return False, val, f"配置键 `{key}` 不在 _conf_schema.json 中"
        stype = str(spec.get("type") or "").strip().lower()
        if stype == "bool":
            if not isinstance(val, bool):
                return False, val, f"配置 `{key}` 需要布尔值 true/false"
        elif stype == "int":
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return False, val, f"配置 `{key}` 需要整数"
            if isinstance(val, float) and (val != val or val in (float("inf"), float("-inf")) or val != int(val)):
                return False, val, f"配置 `{key}` 需要整数"
            val = int(val)
        elif stype == "float":
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return False, val, f"配置 `{key}` 需要数值（int/float）"
            val = float(val)
            if val != val or val in (float("inf"), float("-inf")):
                return False, val, f"配置 `{key}` 数值非法"
        elif stype == "string":
            if not isinstance(val, str):
                return False, val, f"配置 `{key}` 需要字符串"
        elif stype == "list":
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                return False, val, f"配置 `{key}` 需要字符串数组（list[str]）"
        opts = spec.get("options")
        if isinstance(opts, list) and opts and val not in opts:
            return False, val, f"配置 `{key}` 的值 {val!r} 不在允许选项 {opts} 内"
        return True, val, ""

    @staticmethod
    def _summarize_forge_spec(params: dict[str, Any]) -> str:
        comps = params.get("components") if isinstance(params.get("components"), dict) else {}
        bits: list[str] = []
        food = comps.get("ihh:food")
        if isinstance(food, dict):
            bits.append(f"食物营养 nutrition={food.get('nutrition', 0)} / saturation={food.get('saturation', 0)}")
        ph = comps.get("ihh:pharma")
        if isinstance(ph, dict):
            pk = ph.get("pk") if isinstance(ph.get("pk"), dict) else {}
            pk_nz = {k: v for k, v in pk.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) != 0.0}
            pk_nz.update({k: v for k, v in pk.items() if isinstance(v, str) and v})
            if pk_nz:
                bits.append("药理pk: " + ", ".join(f"{k}={v}" for k, v in pk_nz.items()))
            de = [x for x in (ph.get("direct_effects") or []) if isinstance(x, dict)] if isinstance(ph.get("direct_effects"), list) else []
            if de:
                bits.append("直接状态卡: " + ", ".join(f"{x.get('effect_id')}(等级{x.get('amplifier', 0)}/{x.get('duration_sec', '默认')}s)" for x in de))
        tags = comps.get("ihh:tags")
        if isinstance(tags, list) and tags:
            bits.append("标签: " + ", ".join(str(t) for t in tags[:10]))
        lore = comps.get("ihh:lore")
        if lore:
            lore_txt = " / ".join(str(x) for x in lore) if isinstance(lore, list) else str(lore)
            bits.append(f"手记: {lore_txt[:50]}")
        brew = comps.get("ihh:brew")
        if isinstance(brew, dict) and brew:
            bits.append(f"酒体 abv={brew.get('abv')}% style={brew.get('style', '')}")
        if not bits and comps:
            bits.append("组件键: " + ", ".join(str(k) for k in list(comps.keys())[:8]))

        r_txt = ""
        rec = params.get("recipe")
        if isinstance(rec, dict):
            ings = rec.get("ingredients") if isinstance(rec.get("ingredients"), list) else []
            ing_strs: list[str] = []
            for ing in ings:
                if isinstance(ing, str):
                    ing_strs.append(ing)
                elif isinstance(ing, dict):
                    ref = ing.get("item") or ing.get("tag") or ing.get("id") or "?"
                    ing_strs.append(f"{ref}×{ing.get('count', 1)}")
            r_txt = f"；配方({rec.get('type', 'shapeless')}, 产{rec.get('result_count', 1)}份): " + (" + ".join(ing_strs) if ing_strs else "(空/由后端推导)")
        else:
            r_txt = "；配方: 无（仅注册物品定义）"
        return "｜效果与成分：" + ("；".join(bits) if bits else "未填写") + r_txt

    def gm_propose_action(
        self,
        action_type: str,
        title: str,
        summary: str,
        params_json: str,
    ) -> str:
        at = (action_type or "").strip()
        valid_types = {
            "config_patch", "relation_calibrate", "cleanup_affect_residue", "maintenance_op", "forge_component_item",
            "world_allowance_config", "world_wallet_adjust", "world_event_inject", "boundary_cooldown_adjust",
        }
        if at not in valid_types:
            return f"不支持的提案操作类型：{action_type}"
        if isinstance(params_json, dict):
            params = dict(params_json)
        else:
            try:
                params = json.loads(params_json or "{}")
            except Exception as exc:
                return f"params_json 解析失败：{exc}"
            if not isinstance(params, dict):
                return "params_json 必须是 JSON 对象"

        summary_extra = ""
        summary_limit = 300
        if at == "config_patch":
            raw_patches = params.get("patches")
            if isinstance(raw_patches, dict) and raw_patches:
                patches_in = dict(raw_patches)
            elif params.get("key") is not None:
                patches_in = {str(params.get("key") or "").strip(): params.get("value")}
            else:
                return "config_patch 参数错误：请提供 params.key/value 或 params.patches 对象（patches 不能为空）。"

            schema = self._schema_for_config()
            clean_patches: dict[str, Any] = {}
            for k_raw, v in patches_in.items():
                k = str(k_raw or "").strip()
                if (
                    not k
                    or k in self.FORBIDDEN_CONFIG_PATCH_KEYS
                    or k not in self.SAFE_CONFIG_PATCH_KEYS
                    or k not in schema
                ):
                    return f"安全拒绝：配置键 `{k}` 不在受控白名单中（禁止自动提案改动高危锚点）。"
                ok_v, cv, msg_v = self._validate_config_value(k, v, schema)
                if not ok_v:
                    return f"config_patch 值校验失败：{msg_v}"
                clean_patches[k] = cv

            if "patches" in params:
                norm_params: dict[str, Any] = {"patches": clean_patches}
            else:
                only_k = next(iter(clean_patches))
                norm_params = {"key": only_k, "value": clean_patches[only_k], "patches": clean_patches}
            params = norm_params
            if not summary_extra:
                summary_extra = "｜变更键：" + "、".join(f"{k}={v!r}" for k, v in clean_patches.items())

        elif at == "maintenance_op":
            op = str(params.get("op") or "").strip()
            if op not in self.ALLOWED_MAINTENANCE_OPS:
                return f"maintenance_op 校验失败：op=`{op or '(空)'}` 不在允许范围 {sorted(self.ALLOWED_MAINTENANCE_OPS)} 内，未生成提案。"
            params["op"] = op

        elif at == "relation_calibrate":
            aid = str(params.get("actor_id") or "").strip()
            all_rels = self.store.get_all_relations()
            if not aid or aid not in all_rels:
                return f"relation_calibrate 校验失败：actor_id=`{aid or '(空)'}` 不在现有关系档案中，请先用 gm_search_relations 确认 actor_id（未落库）。"
            params["actor_id"] = aid
            if "pinned_min_stage" in params and params["pinned_min_stage"] is not None:
                from .relationship_engine import STAGE_ORDER

                ps = str(params.get("pinned_min_stage") or "").strip()
                if ps != "" and ps not in STAGE_ORDER:
                    return f"relation_calibrate 校验失败：pinned_min_stage=`{ps}` 非法，合法阶段为 {list(STAGE_ORDER)}（或空字符串取消保底）。"
                params["pinned_min_stage"] = ps

        elif at == "cleanup_affect_residue":
            if "directions" in params and params.get("directions") is not None:
                dirs = params.get("directions")
                if not isinstance(dirs, list) or not dirs or not all(isinstance(x, str) and x.strip() for x in dirs):
                    return f"cleanup_affect_residue 校验失败：directions 必须是非空字符串数组，可选方向 {sorted(self.ALLOWED_AFFECT_DIRECTIONS)}。"
                clean_dirs: list[str] = []
                for x in dirs:
                    d = x.strip()
                    if d not in self.ALLOWED_AFFECT_DIRECTIONS:
                        return f"cleanup_affect_residue 校验失败：未知方向 `{d}`，可选方向 {sorted(self.ALLOWED_AFFECT_DIRECTIONS)}。"
                    if d not in clean_dirs:
                        clean_dirs.append(d)
                params["directions"] = clean_dirs
            else:
                params["directions"] = ["guard", "withdraw"]

        elif at == "forge_component_item":
            item_id = str(params.get("item_id") or "").strip()
            display_name = str(params.get("display_name") or "").strip()
            comps = params.get("components")
            if not item_id:
                return "forge_component_item 校验失败：item_id 不能为空（如 ihh:custom_my_soup 或命名种子）。"
            if not display_name:
                return "forge_component_item 校验失败：display_name 不能为空。"
            if not isinstance(comps, dict) or not comps:
                return "forge_component_item 校验失败：components 必须是非空 dict（如 ihh:food / ihh:pharma / ihh:lore / ihh:tags）。"
            if "recipe" in params and params.get("recipe") is not None and not isinstance(params.get("recipe"), dict):
                return "forge_component_item 校验失败：recipe 若提供必须是 dict（含 ingredients/result_count/type）。"
            bridge = self.store.component_bridge()
            validator = getattr(bridge, "validate_custom_component_spec", None)
            if not callable(validator):
                return "forge_component_item 校验暂不可用：component_bridge.validate_custom_component_spec 接口尚未就绪（未落库）。"
            try:
                ok_spec, spec_msg = validator(params)
            except Exception as exc:
                return f"forge_component_item 校验异常：{type(exc).__name__}: {exc}（未落库）"
            if not ok_spec:
                return f"forge_component_item 校验未通过，未生成提案：{spec_msg}"
            summary_extra = f"｜锻造物品：「{display_name}」（{item_id}）" + self._summarize_forge_spec(params)
            summary_limit = 900

        elif at == "world_allowance_config":
            raw_amount = params.get("allowance_daily") or params.get("amount")
            amount = _gm_strict_int_param(raw_amount)
            if amount is None or not (1 <= amount <= 2000):
                return f"world_allowance_config 校验失败：allowance_daily 必须是 1~2000 之间的整数星贝（收到 {raw_amount!r}，未落库）。"
            params = {"allowance_daily": amount}
            summary_extra = f"｜每日零花钱额度目标：{amount} 星贝（应用后生效，可回滚恢复旧额度）"

        elif at == "world_wallet_adjust":
            delta = _gm_strict_int_param(params.get("delta"))
            if delta is None or delta == 0 or not (-10000 <= delta <= 10000):
                return f"world_wallet_adjust 校验失败：delta 必须是非零整数且范围在 -10000~10000 星贝之间（收到 {params.get('delta')!r}，未落库）。"
            reason = str(params.get("reason") or "").strip()[:80] or "GM 世界提案调整"
            with self.store._lock:
                brow = self.store._connect().execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
            cur_balance = int(brow[0] or 0) if brow is not None else 0
            if delta < 0 and cur_balance < -delta:
                return (
                    f"world_wallet_adjust 校验失败：当前小钱包余额 {cur_balance} 星贝不足以扣减 {abs(delta)} 星贝"
                    "（不允许扣成负余额，未落库）。"
                )
            params = {"delta": delta, "reason": reason}
            summary_extra = f"｜小钱包差额调整：{'+' if delta > 0 else ''}{delta} 星贝（{reason}），回滚将写入反向冲正流水"

        elif at == "world_event_inject":
            from .world_engine import VILLAGE_LOCATIONS

            ev_title = str(params.get("title") or "").strip()[:40]
            if not ev_title:
                return "world_event_inject 校验失败：title 不能为空（需非空标题，未落库）。"
            ev_loc = str(params.get("location_id") or "").strip() or "vil:plaza"
            if ev_loc not in VILLAGE_LOCATIONS:
                return (
                    f"world_event_inject 校验失败：location_id=`{ev_loc}` 不在小镇合法场所集合内"
                    f"（可选 {sorted(VILLAGE_LOCATIONS)}，或留空默认 vil:plaza，未落库）。"
                )
            ev_narrative = str(params.get("narrative_md") or "").strip()[:200]
            if not ev_narrative:
                loc_name = str((VILLAGE_LOCATIONS.get(ev_loc) or {}).get("name") or "小镇街角")
                ev_narrative = f"小镇的{loc_name}最近有了新动静——「{ev_title}」，邻里间都在议论这件新鲜事。"[:200]
            raw_dur = params.get("duration_hours")
            duration_hours = 6 if raw_dur is None else _gm_strict_int_param(raw_dur)
            if duration_hours is None or not (1 <= duration_hours <= 72):
                return f"world_event_inject 校验失败：duration_hours 必须是 1~72 之间的整数小时（默认 6，收到 {raw_dur!r}，未落库）。"
            params = {
                "title": ev_title,
                "location_id": ev_loc,
                "narrative_md": ev_narrative,
                "duration_hours": duration_hours,
            }
            summary_extra = f"｜小镇事件投放：「{ev_title}」（{ev_loc}，持续 {duration_hours} 小时，回滚标记过期归档）"

        if at == "boundary_cooldown_adjust":
            act_mode = str(params.get("action") or "set").strip().lower()
            if act_mode not in {"set", "clear"}:
                return f"boundary_cooldown_adjust 校验失败：action 只能是 set 或 clear（收到 {act_mode!r}，未落库）。"
            aid = str(params.get("actor_id") or "").strip()
            if not (aid.isdigit() and 5 <= len(aid) <= 12):
                return f"boundary_cooldown_adjust 校验失败：actor_id 必须是 5~12 位数字 QQ（收到 {aid!r}，未落库）。"
            _adm_qq = str((self.config or {}).get("admin_qq") or "").strip() if isinstance(self.config, dict) else ""
            if _adm_qq and aid == _adm_qq:
                return f"boundary_cooldown_adjust 校验失败：目标为管理员/主人 QQ，永不进入冷静屏蔽（未落库）。"
            raw_m = params.get("minutes")
            m_val = 45 if raw_m is None else _gm_strict_int_param(raw_m)
            if m_val is None or not (5 <= m_val <= 180):
                return f"boundary_cooldown_adjust 校验失败：minutes 必须是 5~180 整数（收到 {raw_m!r}，未落库）。"
            r_txt = str(params.get("reason") or "")[:60]
            params = {"action": act_mode, "actor_id": aid, "minutes": m_val, "reason": r_txt}
            summary_extra = f"｜冷静屏蔽调整：{'加入 ' + str(m_val) + ' 分钟屏蔽' if act_mode == 'set' else '解除屏蔽'} {aid}（{r_txt or '无备注'}，回滚恢复屏蔽表快照）"

        base_summary = str(summary or "").strip()
        full_summary = (base_summary + (summary_extra if summary_extra and summary_extra not in base_summary else "")).strip()
        pid = make_id("prop")
        prop = {
            "proposal_id": pid,
            "action_type": at,
            "title": str(title or "受控调整提案")[:60],
            "summary": (full_summary or str(title or "受控调整提案"))[:summary_limit],
            "params": params,
            "status": "pending",
            "created_at": int(time.time()),
        }
        self.store.save_gm_proposal(prop)
        return json.dumps(
            {
                "proposal_created": True,
                "proposal": prop,
                "notice": "已生成待确认提案卡片，等待管理员在 WebUI 点击「确认应用」后才会真正执行；已应用后可在卡片点击「回滚」。",
            },
            ensure_ascii=False,
        )

    def gm_simulate_replay(
        self,
        limit: int = 50,
        fast_half_life_hours: float | None = None,
        slow_half_life_hours: float | None = None,
        hysteresis_threshold: float | None = None,
        slow_alpha: float | None = None,
        baseline_half_life_hours: float | None = None,
        min_dominant_dwell_sec: float | None = None,
        dominant_hysteresis_gap: float | None = None,
        soft_cap_fast_level: float | None = None,
        overload_threshold: float | None = None,
        overload_release_threshold: float | None = None,
    ) -> str:
        res = CounterfactualSandbox.replay_recent(
            self.store,
            limit=limit,
            fast_half_life_hours=fast_half_life_hours,
            slow_half_life_hours=slow_half_life_hours,
            hysteresis_threshold=hysteresis_threshold,
            slow_alpha=slow_alpha,
            baseline_half_life_hours=baseline_half_life_hours,
            min_dominant_dwell_sec=min_dominant_dwell_sec,
            dominant_hysteresis_gap=dominant_hysteresis_gap,
            soft_cap_fast_level=soft_cap_fast_level,
            overload_threshold=overload_threshold,
            overload_release_threshold=overload_release_threshold,
            config=self.config,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)[:6000]



def _compact_snapshot_for_fallback(snap_json: str, max_chars: int = 12000) -> str:
    """Prune system snapshot by top-level module keys (never slice raw JSON mid-string)."""
    if len(snap_json) <= max_chars:
        return snap_json
    try:
        obj = json.loads(snap_json)
    except Exception:
        return snap_json
    if not isinstance(obj, dict):
        return snap_json
    compact = copy.deepcopy(obj)
    for mod_key in ("telemetry", "subsystems_inventory"):
        mv = compact.get(mod_key)
        if isinstance(mv, dict):
            for k, v in list(mv.items()):
                if isinstance(v, list) and len(v) > 8:
                    mv[k] = v[:8]
    for drop_k in ("telemetry", "subsystems_inventory", "config_effective"):
        txt = json.dumps(compact, ensure_ascii=False)
        if len(txt) <= max_chars:
            return txt
        compact.pop(drop_k, None)
    return json.dumps(compact, ensure_ascii=False)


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
        max_steps: int | None = None,
        tool_call_timeout: int | None = None,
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

        eff_steps = max(4, min(40, int(max_steps if max_steps is not None else cfg_int(tools_svc.config, "gm_max_steps", 16))))
        eff_timeout = max(10, min(120, int(tool_call_timeout if tool_call_timeout is not None else cfg_int(tools_svc.config, "gm_tool_call_timeout", 30))))

        history = store.get_gm_dialog_history(session_id=session_id, limit=12)
        contexts = [{"role": h["role"], "content": h["content"]} for h in history]
        store.append_gm_dialog(role="user", content=msg, session_id=session_id, provider_id=gm_health.provider_id)

        traces: list[dict[str, Any]] = []
        toolset = tools_svc.build_toolset(traces)
        reply_text = ""
        degraded_fallback = False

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
                    max_steps=eff_steps,
                    tool_call_timeout=eff_timeout,
                    agent_context=agent_ctx,
                )
                reply_text = str(getattr(resp, "completion_text", "") or "").strip()
                if len(traces) >= eff_steps:
                    hint = f"\n\n（注：本轮已触发工具调用步数上限 {eff_steps}，可在 MOSS 窗口「单轮步数」或插件配置 `gm_max_steps` 上调，最高 40 步。）"
                    if f"{eff_steps}" not in reply_text and "上限" not in reply_text:
                        reply_text = (reply_text + hint).strip()
            except Exception as exc:
                reply_text = f"GM 子智能体工具循环执行异常（{type(exc).__name__}: {exc}）"
                degraded_fallback = True
        else:
            # Graceful single-turn fallback for environments without tool_loop_agent
            if context is not None:
                try:
                    snap_json = _compact_snapshot_for_fallback(tools_svc.gm_get_system_snapshot(), max_chars=12000)
                    resp = await call_llm_with_safe_fallback(
                        context,
                        chat_provider_id=gm_health.provider_id,
                        prompt=f"[系统快照参考]\n{snap_json}\n\n[管理员提问]\n{msg}",
                        system_prompt=GM_ADVISOR_SYSTEM_PROMPT,
                        contexts=contexts,
                        fallback_provider_ids=gm_health.fallback_ids or None,
                    )
                    reply_text = str(getattr(resp, "completion_text", "") or "").strip()
                except Exception as exc:
                    reply_text = f"GM 单轮回退调用异常（{exc}）"
                    degraded_fallback = True
            else:
                degraded_fallback = True

        if not reply_text:
            reply_text = "（GM 未生成有效文本回复，请检查模型健康度或重试）"
            degraded_fallback = True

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
            "degraded_fallback": degraded_fallback,
        }

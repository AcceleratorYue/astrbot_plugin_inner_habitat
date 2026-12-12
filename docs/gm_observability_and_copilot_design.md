# InnerHabitat GM 自维护与顾问子智能体系统：全四阶段架构与调研归档（v0.16.0+）

> **剧场隔离铁律**：GM 属于系统架构观察员与管理员/开发者参谋，所有诊断账本、对话记录、观察日志（`plugin_data/.../GM运行观察.md`）均严禁放入星澜 Agent 工作区（`D:\XingLan_Space`），也绝不通过 `Projector` 或 `GLANCE.md` 泄露给星澜本人，彻底维持世界模型“幕后主持人”边界。

---

## 一、调研与工程依据

1. **游戏世界主持人与角色分离范式（POMDP Orchestration）**
   - [Orchestrated Reality: From Role-Play to Living, Playable Game Worlds (arXiv, 2026)](<https://ar5iv.labs.arxiv.org/html/2606.16014#1>)：明确区分单例世界调度者（GM）与角色（Character）的观测空间：GM 持有全局账本、规则与物理演进；角色仅感知去数值化的第一人称投影。
2. **可观测性驱动自维护与元认知反思**
   - [Agentic Harness Engineering: Observability-Driven Evolution](<https://huggingface.co/datasets/cy0307/awesome-loop-engineering/blob/556f90ec13396be95398ef75d19f4f01788439a4/README.md#4>)
   - [MARS: Meta-cognitive Reflection for Efficient Self-Improvement (2026)](<https://bytez.com/docs/arxiv/2601.11974/paper#1>)
   - [Self-Improving AI Application Architectures (JAIMES)](<https://blog.leadingedje.com/post/ai/selfimprovingagenticapplications.html#self-improving-ai-systems#conversation-analysis#evaluating-new-agents#conversation-analysis#1>)
   - **核心收敛原则**：
     - **零成本确定性探针先行**：用纯 Python 统计结构化指标，只有跨越异常阈值或到了每日巡检窗口才唤起一次 GM LLM；
     - **受控写权限与防污染**：GM 不得直接改写插件源码或未确认的线上状态，问题先以带指纹去重、带证据链的 Issue 提案落盘。
3. **AstrBot v4.30+ 原生子智能体能力验证**
   - 直接查验宿主 `astrbot.core.star.context.Context.tool_loop_agent(...)` 源码确认：可在插件内使用 `ToolSet` + `FunctionTool` + `AstrAgentContext(..., send_to_user=False)` 启动完全隔离的多步工具调用子智能体，不触碰 QQ 外发通道，不写入星澜对话历史，且支持独立 `gm_provider_id`（默认复用 `extractor_provider_id` / 宿主功能模型）。

---

## 二、Phase 1 & Phase 2（v0.16.0 已落地）

### 1. Phase 1：确定性遥测探针 + GM 运行观察日志 + Issue 提案箱
- **新增数据表（`SCHEMA_VERSION = 7`）**：
  - `gm_observations`：记录每次体检（`daily` / `anomaly` / `manual`）的 `metrics_json`、健康等级（`healthy | attention | degraded`）、`summary_md`、`highlights_json` 与关联 Issue；
  - `gm_issues`：按 `fingerprint` 唯一索引去重，记录 `severity`（`info | warn | bug`）、`category`、`diagnosis`、`evidence_json`、`suggested_action_json`、`status`（`open | acknowledged | resolved | ignored`）及复现次数 `occurrences`；
  - 滚动 24h 注入遥测环（`runtime_meta.inject_telemetry_24h`）：实测 `Projector` 每轮字符数、是否丢弃 `"trim"` 段落、是否触发硬截断。
- **6 维度零 Token 体检探针（`core/gm_observer.py`）**：
  1. 注入截断率 (`trim_rate >= 0.25` 或 `hard_cut > 0`)
  2. 过去 24h 情感方向漂移与 CAS 过期拒收率 (`cas_reject_rate >= 0.20` / 负向畸高 `>= 0.55`)
  3. Extractor 熔断器状态与健康度
  4. 长期滞留 `strained`（`> 48h`）未修复的关系档案
  5. 静态配置冲突（如开启自主环却未设 `admin_umo`、群聊策略为 `directed_only` 却未填 `bot_names`）
  6. `astrbot.log` 末尾 `512KB` 中带 `[InnerHabitat]` / `astrbot_plugin_inner_habitat` 的 `WARNING` / `ERROR` / `Traceback` 去重统计。
- **独立人类可读日志**：每次体检自动生成 `D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_inner_habitat\GM运行观察.md`（不碰 `D:\XingLan_Space`）。

### 2. Phase 2：WebUI「GM 顾问与自检」独立子智能体对话框
- **隔离运行机制（`core/gm_advisor.py`）**：
  - 通过 `Context.tool_loop_agent(...)` + 专属 `ToolSet`（7 个专用诊断工具：`gm_get_system_snapshot`、`gm_inspect_recent_turns`、`gm_simulate_injection`、`gm_search_relations`、`gm_tail_error_logs`、`gm_read_config_and_docs`、`gm_manage_issue`）；
  - 对话持久化于 `gm_dialog_history`，每轮保存 `tool_traces_json`，可在 WebUI 展开查证 GM 本轮实际调用了哪几个工具取证。
- **模型配置 (`gm_provider_id`)**：支持在设置或 WebUI 下拉切换 GM 专用模型；留空默认继承 `extractor_provider_id` 或宿主功能模型。

---

## 三、Phase 3：受控协同运维与开发者报告闭环（后续规划定稿）

### 1. 「提案 → 确认卡片 → 执行并留痕」两阶段安全写操作
在 Phase 2 只读诊断的基础上，增加**带显式确认卡片的受控执行通道**（严禁 GM 在后台静默修改线上配置，所有写动作采用 `Propose -> Confirm -> Apply` 模式）：
- **受控动作白名单（`gm_propose_action` 工具）**：
  1. `config_patch`：仅允许修改白名单参数（`max_inject_chars`、`extraction_mode`、`nl_cooldown_seconds`、`session_blacklist`、`autonomous_enabled` 等），**绝不允许修改 `admin_qq`、`admin_umo`、`space_root` 等高危锚点**；
  2. `relation_calibrate`：协助校准指定人物的 `pinned_min_stage`、`relationship_label`、`note` 或抚平误判 `strained`；
  3. `cleanup_affect_residue`：在确认存在误判残留时，有针对性地回落某方向的异常快慢张力；
  4. `maintenance_op`：触发 `rebuild_projections`、探测 NapCat、关闭过期黑名单/测试对局。
- **交互形态**：GM 在对话里调用 `gm_propose_action` 后，并不直接执行，而是往当前回复附带一张结构化 JSON 提案卡片（含变更前值、变更后值、预期影响、回滚方案）；WebUI 在该条消息下方渲染「确认应用」/「暂不执行」按钮，管理员点击后走 `/action` 完成变更并自动把对应 `gm_issues` 标为 `resolved`。

### 2. 「一键导出标准诊断报告」与回归快照
- 在每个 `gm_issue` 卡片新增 **「复制开发者诊断包」**：自动拼装脱敏后的 `Issue 详情 + 24h 遥测指标 + 相关轮次 affect_audit / Projector 模拟输出 + 精确日志片段 + 当前插件版本号与非默配置差异`，生成固定 Markdown 模板，直接复制交给开发者即可零沟通成本定位代码问题。
- 为每条 `resolved` 的 Issue 记录解决前后的对比遥测（例如 `trim_rate` 是否从 `35%` 降到 `0%`），形成闭环效果校验。

---

## 四、Phase 4：离线沙盒回放与世界因果导演（远期规划定稿）

### 1. 「What-If」历史回放模拟器（Counterfactual Affect & Relation Sandbox）
- **背景**：每次修改 `DynamicsParams`（半衰期、动量系数、正向保护倍率）或关系跃迁门槛，直接上线盲测风险高且验证周期长。
- **实现方案**：
  - 新增 `core/gm_sandbox.py` + `gm_simulate_replay` 工具；
  - 从 SQLite `affect_audit` 与 `affect_episodes` 抽取最近 `N` 轮（如 50–120 轮）真实 `AppraisalResult` 与 `TurnEvidence` 时序；
  - 在**纯内存副本**中用新的参数组合（如 `fast_half_life_sec=5400` 或新的关系容错权重）从零重演一遍，输出与线上基线对比统计：
    - 负向连击触发轮次变化、正面 `warm_express`/`explicit_share` 放行率变化、`allostatic_load` 峰值对比、典型 3 轮对话的 `Projector` 文本差异；
  - 让 GM 能用数据直接回答：*“把某参数调低后，过去两天对管理员的正面外显率会从 28% 提升到 64%，同时不会放过真实冲突。”*

### 2. 世界因果导演（Narrative & Ritual Director）
- **痛点**：目前空间活动（穿衣、做饼干、摆贝壳、下棋）与群聊社交之间主要靠随机念头或被动注入连接。
- **GM 导演职责（不直接替星澜说话，只投放合法世界因果）**：
  - 当星澜在小屋里刚完成一件高匹配度手作（如给某位 `挚友`/`偏爱` 的人准备了热饮或拍了新穿搭照片），而对方恰在过去 24h 有活跃互动或处于 `estranged` 久未联系，GM 在夜间/空闲巡检时向 `thought_pool` 投递一条具象念头（例如 `“刚烤好的海盐曲奇还留着几块，下次遇到维C可以顺口提一句”`），让空间生活自然长进对话里；
  - **严格限频与去重**：每日最多由 GM 导演投递 1–2 条轻量因果引子，避免自主环和念头池被刷屏。

### 3. 主权自省催化（激活 `EXTRA_PROMPT.md` 与 `skills/`）
- **边界尊重**：不越俎代庖替星澜写 `EXTRA_PROMPT.md` 或 `skills/`。
- **实现方式**：在每周一次的 GM 巡检总结里，如果观测到连续出现 ≥ 3 次的可复用交互模式（例如 *“群友连续一周高频邀战五子棋且偏爱高难度”、“某位老友每次考完试必来讨放松”*），GM 只在 **星澜自主环 (`build_autonomous_prompt`) 的“本周生活规律观察”小框** 里递上一条中性事实素材，由星澜自己在自主思考后决定是否写进她的 `日记/`、`EXTRA_PROMPT.md` 或沉淀为一个 `skills/<名>/SKILL.md`。

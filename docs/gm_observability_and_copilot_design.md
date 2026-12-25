# InnerHabitat GM 自维护与顾问子智能体系统：全四阶段架构与调研归档（v0.16.0+）

> **剧场隔离铁律**：GM 属于系统架构观察员与管理员/开发者参谋，所有诊断账本、对话记录、观察日志（`plugin_data/.../GM运行观察.md`）均严禁放入星澜 Agent 工作区（`D:\XingLan_Space`），也绝不通过 `Projector` 或 `GLANCE.md` 泄露给星澜本人，彻底维持世界模型“幕后主持人”边界。
>
> **延伸策划文档**：关于 **GM 维护的真实物性字典与沙盒合成 2.0（仿饥荒/星露谷/MC）、WebUI 2.0 模块化重构、纯 SVG 数据图表与插件图标 `logo.png`** 的完整细节与 `Step 1 ~ Step 4` 分阶段推进路线，详见 [physical_crafting_and_webui_redesign_plan.md](./physical_crafting_and_webui_redesign_plan.md)。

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

### 3. 实物/饮食/手工品的多维物理与情绪效应（GM 物性推理 + 剂量曲线）
- **调研依据**：
  - [Caffeine and cognition: a cognitive architecture-based review (Taylor & Francis, 2024)](<https://www.tandfonline.com/doi/full/10.1080/1463922X.2024.2323547?scroll=top&needAccess=true#3>)
  - [When to sleep and consume caffeine to boost alertness (Sleep / Borbély + PK/PD, 2024)](<https://academic.oup.com/sleep/advance-article-pdf/doi/10.1093/sleep/zsae195/59036237/zsae195.pdf?__cf_chl_tk=bLxqnv8GmqERpqcWED.8cnmEaBQY1Ei2U71YRjzqwrU-1778218447-1.0.1.1-DJIsSz_JDXISNc.rWheTRoBzz3W7i8fG4IO4PQSrtFc#1#1#1>)
  - 经典 **倒 U 形剂量-效应曲线（Inverted-U Dose-Response）** 与 **一级药代动力学半衰期衰减（Pharmacokinetics）**：单次少量、适量与短期连续过量摄入同一种食物/饮品，会产生截然不同的生理与心理效果。
- **架构落地规划**：
  1. **GM 物性标签解析（入库时一次性标注，零反复消耗）**：
     - 当投喂或合成产生新物件（食物/饮品/收藏品/手工艺品）时，GM 根据物理常识为其补齐结构化效应档案 `effect_profile_json`：
       - **活性成分与半衰期**：如 `caffeine`（咖啡/浓茶，半衰期 `5h`）、`theanine_calm`（乌龙/洋甘菊，半衰期 `3h`）、`sugar_rush`（甜点奶茶，短效冲高后轻度回落）、`alcohol_relax`（微醺饮品）、`spicy_heat`（辣味刺激）、`comfort_warmth`（热粥/热汤）；
       - **手作/收藏品情绪增益**：如手工曲奇、贝壳风铃、手织围巾不仅提升 `stomach`/`warmth`，制作完成或把玩时还直接按分量向 `AffectEngine` 注入温和的正向涟漪（`care` / `approach` / 安抚 `irritated`）。
  2. **体征代谢账本（`state_physiology.substance_load_json`）与三档剂量区间**：
     - 每次 `eat`/`drink` 后按分量累加当前体内负荷，并随时间按半衰期自然代谢清除，且直接与我们现有的 `BiorhythmEngine` 耦合：
     - **少量（Low）**：轻微提神或微暖舒缓（略微压低 `sleep_pressure` 感知、`rhythm_line` 柔和描述 *“嘴里还留着一点清苦咖啡香，精神略醒了些”*）；
     - **适量（Optimal）**：最佳专注与愉悦状态（稳步提高 `social_energy` 恢复、安抚轻度焦躁、延长清醒专注）；
     - **过量（Overdose，如连喝 3–4 杯黑咖啡或暴食高糖/辣食）**：触发倒 U 形下行风险！产生心悸手抖、胃部发沉/胀气、入夜睡意被强行卡住（失眠/浅睡碎片化 `sleep_fragmentation` 上升）以及烦躁阈值变低等真实身体体感。

---

## 四、Phase 4：真实气候天气引擎、离线沙盒回放与世界因果导演（远期规划定稿）

### 1. 季节昼夜温差与真实/模拟双模天气系统（`core/weather_engine.py`）
- **外部免费免 Key 气象接口调研结论**：
  - **[Open-Meteo Weather API](<https://open-meteo.com/en>)**（完全开源免费、无需 API Key、全球 2–11km 分辨率）：支持经纬度直查实时气温 `temperature_2m`、体感温度 `apparent_temperature`、降水量 `precipitation`、风速 `wind_speed_10m`、标准 WMO 天气代码 `weather_code`（晴/多云/雾/小雨/雷雨/降雪）以及每日精确日出日落时间 `sunrise`/`sunset`；另可通过 Open-Meteo Geocoding API 自动将配置的城市名（如 `Tianjin` / `Beijing` / `Tokyo`）一次解析为经纬度缓存。
- **双模无缝降级架构（`weather_mode`: `open_meteo` | `pure_sim`）**：
  - **Mode A · 真实气候同步 (`open_meteo`)**：配置城市或经纬度，每 `45 分钟` 后台异步拉取一次并缓存于 `runtime_meta`，网络异常或离线时自动无缝退回 Mode B，绝不阻塞对话；
  - **Mode B · 纯函数季节与昼夜模拟 (`pure_seasonal_sim`)**：不依赖任何外部网络，依据真实日历日期自动进入 **春 / 夏 / 秋 / 冬** 四季基准温带（冬寒夏暑春秋温和），叠加 **正弦昼夜温差曲线**（午后 14:00 升温至日高、凌晨 04:00 降至日谷）与 **马尔可夫季节天气状态机**（梅雨/春雨、夏雷阵雨、秋高气爽、冬日落雪）。
- **深度世界耦合**：
  - 取代当前 `HomeSpaceEngine` 仅按小时粗分 4 档静态天气的逻辑；
  - 同步驱动：① **小屋氛围**（雨雪夜窗台起雾、冬夜冷风推高对热茶/热汤的渴望）；② **衣柜自动换装建议**（夏热换 `海风轻裙`、冬寒/骤降偏爱 `毛衣`/`睡衣` 与保暖提醒）；③ **生理与情绪耦合**（阴雨天略增慵懒困意、晴朗微风微增轻快愉悦）。

### 2. 「What-If」历史回放模拟器（Counterfactual Affect & Relation Sandbox）
- **背景**：每次修改 `DynamicsParams`（半衰期、动量系数、正向保护倍率）或关系跃迁门槛，直接上线盲测风险高且验证周期长。
- **实现方案**：
  - 新增 `core/gm_sandbox.py` + `gm_simulate_replay` 工具；
  - 从 SQLite `affect_audit` 与 `affect_episodes` 抽取最近 `N` 轮（如 50–120 轮）真实 `AppraisalResult` 与 `TurnEvidence` 时序；
  - 在**纯内存副本**中用新的参数组合（如 `fast_half_life_sec=5400` 或新的关系容错权重）从零重演一遍，输出与线上基线对比统计：
    - 负向连击触发轮次变化、正面 `warm_express`/`explicit_share` 放行率变化、`allostatic_load` 峰值对比、典型 3 轮对话的 `Projector` 文本差异；
  - 让 GM 能用数据直接回答：*“把某参数调低后，过去两天对管理员的正面外显率会从 28% 提升到 64%，同时不会放过真实冲突。”*

### 3. 世界因果导演（Narrative & Ritual Director）
- **痛点**：目前空间活动（穿衣、做饼干、摆贝壳、下棋）与群聊社交之间主要靠随机念头或被动注入连接。
- **GM 导演职责（不直接替星澜说话，只投放合法世界因果）**：
  - 当星澜在小屋里刚完成一件高匹配度手作（如给某位 `挚友`/`偏爱` 的人准备了热饮或拍了新穿搭照片），而对方恰在过去 24h 有活跃互动或处于 `estranged` 久未联系，GM 在夜间/空闲巡检时向 `thought_pool` 投递一条具象念头（例如 `“刚烤好的海盐曲奇还留着几块，下次遇到维C可以顺口提一句”`），让空间生活自然长进对话里；
  - **严格限频与去重**：每日最多由 GM 导演投递 1–2 条轻量因果引子，避免自主环和念头池被刷屏。

### 4. 主权自省催化（激活 `EXTRA_PROMPT.md` 与 `skills/`）
- **边界尊重**：不越俎代庖替星澜写 `EXTRA_PROMPT.md` 或 `skills/`。
- **实现方式**：在每周一次的 GM 巡检总结里，如果观测到连续出现 ≥ 3 次的可复用交互模式（例如 *“群友连续一周高频邀战五子棋且偏爱高难度”、“某位老友每次考完试必来讨放松”*），GM 只在 **星澜自主环 (`build_autonomous_prompt`) 的“本周生活规律观察”小框** 里递上一条中性事实素材，由星澜自己在自主思考后决定是否写进她的 `日记/`、`EXTRA_PROMPT.md` 或沉淀为一个 `skills/<名>/SKILL.md`。

---

## 五、GM 2.0 四包升级落地（`v0.26.0-alpha`，自用 `xinglan`）

> 设计原则按作者最新裁决执行：**实现效果优先，节省开销其次；不为省钱阉割诊断、造物与生活导演能力。** GM 模型默认保持管理员配置（`gm_provider_id` 未改动），通过增强取证工具与确定性硬探针直接提升准确率。

### 1. A 包：诊断准确性与受控提案闭环（工具 11 → 12）
- **源码精读工具 `gm_read_code_lines`**：按文件与行号区间（单次最多 250 行，限制在仓库内源码/文档/配置白名单路径，拒绝 `data/` 与越界路径）读取完整函数体；`gm_search_plugin_source` 支持 `context_lines` 上下文扩窗与更高返回预算。系统提示词要求写代码结论/Issue 前必须读函数体核实，杜绝单行 grep 脑补行号。
- **空间模块地图扩容**：`gm_inspect_space_modules` 在原 5 模块基础上补齐 `item_components`（数据包组件/物化/批次溯源 FIFO/合并键）、`pharma`/`physiology`（双室 PK 与状态卡）、`mood`（三层情绪基线与主导方向滞回）、`relationship`（新温和曲线与阶段滞回）、`weather`、`autonomous`。
- **提案前置可执行校验与多键补丁**：`config_patch` 支持单键或 `patches` 多键批量调整（白名单扩充至安全体验参数）；`maintenance_op` 限定已实现操作（`rebuild_projections` / `reload_component_pack` / `reconcile_auras`）；`relation_calibrate` 预检目标人物存在；`forge_component_item` 经 `ComponentItemBridge.validate_custom_component_spec` 预检。所有失败提案直接拒绝落库，不再产生「点了确认才报错」的死提案。
- **三层情绪清理与一键回滚**：`cleanup_affect_residue` 同步清理 `baseline_mood` 与命中方向的 `dominant_direction`/`dominant_strength` 并重置驻留计时。每次 `apply` 前把修改前旧值/字段快照写入提案 `rollback_snapshot`，通过模块级 `apply_gm_proposal` / `dismiss_gm_proposal` / `rollback_gm_proposal`（Web API 与 QQ 共用）执行，新增 `gm_proposal_rollback` 动作与 WebUI「↩ 回滚」按钮（仅 `applied` 状态可回滚）。

### 2. B 包：v0.25 全系统零 Token 硬探针与 Issue 复验闭环
- 新增确定性硬探针：`item_provenance_negative_remaining`（批次剩余负值，`bug`）、`item_provenance_orphan_batches`（孤儿溯源批次）、`item_stack_json_unmaterialized`（存活物品未物化快照）、`aura_or_status_effect_residue`（过期状态卡残留/光环源已撤）、`pharma_load_abnormal_value`（药理负荷 NaN/异常负值）、`mood_dominant_direction_stuck`（主导方向超 3 天未变且与近 24h 评估刺激方向脱节）。同时在遥测快照中暴露 `components` / `pharma` / `mood_layers` / `cooldowns` 四组结构化指标。
- **Issue 复验闭环**：已标 `resolved` 且处于复验观察期（7 天）内的 issue，一旦其指纹对应的探针异常再次命中，自动重新打开为 `open` 并在诊断与 highlights 中记录「复验未通过自动重开」；`runtime_error_log_recent` 在 24h 错误归零后自动闭环确认。
- **巡检 LLM 触发**：保留指纹变化触发，并新增「距上次 LLM 分析超 12h」周期触发（开启 `gm_auto_llm_summary` 时），避免指纹未变就永远只做模板体检。

### 3. C 包：世界生活导演升级与 GM 造物工坊
- **`WorldCausalDirector` 升级**：修复只认 `craft_` 事件前缀漏掉新组件工坊产物的缺陷（同时修掉 `craft_pack` 事件 ID `[-16:]` 把 `evpack_` 前缀切没的 bug），识别 `craft_`/`evpack_` 双前缀；新增**收礼回响契机**（读取 `item_provenance` 的 `origin_name`/`origin_actor_id` 与物品来源，生成「某人送来的某物还在手边…」自然念头并锚定 `target_actor_id`）；目标亲友结合阶段与近期互动轮换而非永远固定第 1 人；每天最多 2 条去重生活契机 + 按 ISO 周去重的主权自省素材。
- **GM 造物工坊**：在 GM 对话框描述想要的药膳/果酒/点心，GM 生成 `forge_component_item` 提案（含 `components` 与 `recipe` 原料配方）。确认应用后由 `ComponentItemBridge.forge_custom_component_item` 写入 `data/item_components/definitions/custom/<slug>.json` 与 `recipes/custom/<slug>.json`（标准格式，天然被 `load_directory`/`rglob` 与共享 mtime 名称匹配加载），`reload_datapacks()` 后立即可被 `%` 投喂匹配、`list_pack` 检索与 `craft_pack` 制作；回滚通过 `remove_custom_component_item` 仅删 `ihh:custom_` 文件并热重载，绝不触碰官方物品。

### 4. D 包：真实基线回放沙盒与 QQ 内 GM 交互
- **回放模拟**：`CounterfactualSandbox.replay_recent` 基线改为按线上真实生效 `DynamicsParams` 构建（`baseline_source` 标明来源），新增可调 `baseline_half_life_hours`、`min_dominant_dwell_sec`、`dominant_hysteresis_gap`、`soft_cap_fast_level`、`overload_threshold`、`overload_release_threshold`，并在对比结果中输出 `dominant_switches`、`overload_turns`、`final_baseline_mood` 与 `diff_summary`。
- **QQ 内 GM 交互**：管理员指令 `/habitat gm` 在 `patrol / issues / report` 外新增 `ask <问题>`（QQ 直接跟 GM 子智能体对谈，带工具调用摘要）、`proposals`（查看提案列表）、`apply <id>` / `dismiss <id>` / `rollback <id>`（与 WebUI 共用同一执行与回滚实现）。

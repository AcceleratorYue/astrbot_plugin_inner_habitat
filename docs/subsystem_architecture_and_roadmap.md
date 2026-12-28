# InnerHabitat 模块化子系统架构归档与推进路线图

> **文档定位**：本文是 `astrbot_plugin_inner_habitat` 全仓模块化拆解、子系统职责边界、跨域解耦硬约束与分阶段演进路线的**权威架构归档**，与仓库 `README.md` 的架构导航对应。文中所有模块路径、类名、表名、工具名、配置键与数量均已对照当前源码核实；历史立项文档中的规划性模块名（如早期草图中的 `core/capabilities.py`、`core/profile.py`、`core/theme_manager.py`）若未落盘为同名文件，均以本章列出的**真实代码归属**为准。
>
> **适用版本与分支关系**：当前自用分支 `xinglan` 版本为 **`v0.28.0-alpha`**（`metadata.yaml` 与 `main.py` 中 `VERSION = "0.28.0-alpha"`，对应发布 tag `v0.28.0-alpha`），数据库 `MemoryFieldStore.SCHEMA_VERSION = 11`；公开通用分支 `main` 当前独立推进至 **`v0.24.0-beta.2`**（commit `881d5b8`），**不自动跟随 `xinglan` 的每次提交**，仅在作者确认后按去私人资产、去硬编码配置的标准移植（见第六章 Phase R3）。

![InnerHabitat 分支子系统与模块化架构树](assets/system_architecture.svg)

---

## 一、架构总览与设计第一原则

全插件采用 **1 个内核底座（`S0`）+ 9 个业务与外部世界子系统（`S1`–`S9`）** 共 **10 个子系统** 的组织方式。早期版本采用 `S0`–`S8` 九大划分；v0.28 引入外部世界三层空间、星湾小镇经济/NPC、实用物品 `utility` 第四类与次元传送门真实地理旅行后，相关状态、账本与流程已横跨家感、物品、自主环与前端多个域。为保持历史文档与代码注释中 `S0`–`S8` 编号引用**平滑兼容、绝不重排旧编号**，新增 **`S9` 外部世界与生存生活层** 承接该域，并复用 `S0` 账本、`S6` 物品组件/溯源与 `S8` WebUI/GM 能力。

1. **单一事实源（SSOT）与事件溯源**：SQLite `habitat.db`（WAL 模式、单连接加 `store._lock` 串行写、`BEGIN IMMEDIATE` 事务）是唯一权威状态源。领域对象契约集中在 `core/models.py`（`SpaceEvent`、`ItemState`、`HomeState`、`CommittedSnapshot` 等）。异步评估回写通过 `MemoryFieldStore.commit_affect_cas(...)` 按 `base_state_version` 做比较并交换（CAS），防止慢速辅模型旧结果覆盖新状态；失败/过期写入进入审计而不污染现行状态。
2. **衍生投影可毁重建**：`space_root`（留空默认 `<AstrBot 数据目录>/plugin_data/astrbot_plugin_inner_habitat/space/`）下的 `GLANCE.md`、`生活/桌面.md`、`生活/房间总览.md`、`内景/人.json` 等文件均由 `core/space_gm.py`（`SpaceGM`）从 SQLite 派生，删除或误改后可随时用 `/habitat rebuild` 或 WebUI `rebuild_projections` 动作无损重建。`EXTRA_PROMPT.md`、`skills/<名>/SKILL.md`、她自写的 `生活/日记/YYYY-MM-DD.md` 与 `内景/刻痕.jsonl` 属角色主权区，插件永不整文件覆盖。
3. **主模型上下文「去数字 / 非数值体感」且受字符预算约束**：注入主模型的内景块只表达自然语言心境余韵、身体体感、物件可供性与关系分寸，不直接念出数值面板；由 `core/projector.py`（`Projector`）统一组装并受 `max_inject_chars`（默认 `680`）预算约束，超出时按优先级裁剪可选项而保留核心心情与挂念。她外出时仅追加精炼的位置/外景提示（在家 `layer == "home"` 时**零额外位置增量**）。
4. **前缀缓存零破坏（Temp Part 注入）**：内景块通过 `extra_user_content_parts` 挂载带 `INNER_HABITAT_MARKER` 的临时文本部件，并调用 AstrBot `TextPart.mark_as_temp()` 标记为临时部件，使其不污染会话历史与系统前缀；插件卸载或清理钩子用 `strip_habitat_parts` 移除，保证宿主前缀缓存命中率。
5. **边界、隐私与隐私域隔离**：`session_blacklist` 命中会话彻底不注入、不评估、不外发；多群/私聊按 UMO 与会话作用域隔离关系与印象；`内景/判断摘要.jsonl` 只落 `cot_sha1` 摘要与短锚点，绝不落完整裸 CoT；外部 `LivingArchive` `archive.db` 与 `LivingMemory` `livingmemory.db` 严格以只读方式访问（`mode=ro`）。
6. **效果优先、不做扫兴硬归零**：物理事件与生理/心境调节追求「可解释的连续因果 + 有分寸的边界表达」，不因单次微小越界把情绪、关系或生理值粗暴归零；防刷、防越权与防禁忌优先采用**入库前准入、事务内约束与软性行为引导**，而非生硬阻断角色表达。
7. **纯本地确定性兜底、能 0 LLM 则不花 Token**：物品本地启发式物性、Borbély 生物钟本地计算、纯 Python 风味模型、小镇每日简报与事件、8 位 NPC 本地模板对话、GM 硬探针巡检均为纯本地确定性实现（0 网络 / 0 LLM）；只有当视觉素材可用或作者显式触发时才按需调用模型。

---

## 二、全子系统职责边界与模块归属表（`S0`–`S9`）

> 归属原则：每个 `core/*.py` 模块在表中有**唯一主属子系统**（共 39 个 `.py` 文件，含包入口 `core/__init__.py`），跨域协作在正文与详解中注明；根目录 `main.py`、`service_compat.py`、`service_protocol.py` 以及 `tools/`、`plugin_api/`、`views/` 同步标明归属。所有列出的 `.py` 文件均已在仓库中逐一核实存在。

| 编号 | 子系统名称 | 主属模块（均已核实存在） | 核心职责与唯一所有权 | 唯一事实表 / 存储 | 公开入口与当前状态 |
|---|---|---|---|---|---|
| **`S0`** | **内核底座与持久化 SSOT 层** | `main.py`、`core/__init__.py`、`core/models.py`、`core/memory_field.py`、`core/config_utils.py`、`service_compat.py`、`service_protocol.py` | 插件生命周期、`@filter` 事件钩子与 LLM 工具/指令注册、SQLite WAL 事务与 `SCHEMA_VERSION = 11` 迁移、CAS 快照提交、领域数据类契约、配置读取与 Provider 冷却/回退/预算护栏、官方插件间服务 `HabitatStateService` 暴露 | 全部 SQLite 基础表（`space_events`、`items_state`、`event_consumption`、`affect_state`、`affect_episodes`、`affect_audit`、`state_physiology`、`runtime_meta` 等；建库初始化共 33 张业务表，另加 SQLite 自带 `sqlite_sequence`） | `MemoryFieldStore`（含 `store.world_engine()`、`store.component_bridge()`、`get_runtime_meta`/`set_runtime_meta`）、`InnerHabitatPlugin`；`service_compat.provide_services`。**已上线稳定运行** |
| **`S1`** | **认知评估、情绪动力学与内景投影** | `core/cot_extractor.py`、`core/affect_engine.py`、`core/projector.py` | CoT / 显式双轨情绪评估、评估熔断器与本地降级评估、快慢双场连续张力与异稳态负荷（allostatic load）、未了挂念 open loops 更新与消解、EFE 调节策略选择、非数值体感块组装与 `mark_as_temp()` 注入裁剪 | `affect_state`（单行当前快照 + `state_version`）、`affect_episodes`、`affect_audit`（CAS 审计）、`thought_pool`（念头池，由 S1/S7 协同读写） | `AffectEngine`、`Projector.build_context_text` / `inject_into_request` 与模块级 `build_mood_brief` / `make_temp_text_part`（由 `main.py` `on_llm_request` 调用）。**已上线稳定运行** |
| **`S2`** | **真人社会关系、自然语言与多模态门禁** | `core/relationship_engine.py`、`core/boundary_cooldown.py`、`core/nl_interaction.py`、`core/multimodal_interaction.py` | 五阶真人关系与四维方向轴、冲突/修复弧、触摸与赠礼防刷冷却、群际八卦传播；平台身份锚定（`PlatformIdentity`）、引用与旁人剥离、L1 预筛 + L2 四否决校验、`%` 快捷指令解析与限流；图片/`mface` 表情包 L0/L2 门禁与防伪造系统指令识别 | `relation_evidence`（客观互动物证流水）、`runtime_meta` 内关系派生快照、`session_peer_context`；消费计数见 `event_consumption` | `RelationshipEngine`、`compute_gift_credit` / `apply_touch_credit`、`handle_percent_command`、`handle_mail_item_json`、`run_visual_l2_extraction`。**已上线稳定运行** |
| **`S3`** | **衣橱穿搭、形象底模与自我表达** | `core/wardrobe.py`（协同：`main.py` 内 `_ImageGenBridge`、`_send_guide_card_event`，`assets/xinglan_guide_card.png`，穿戴侧协同 `S6` `core/item_equip.py`） | 多套预设与自定义穿搭管理、节律/温度自动换装建议、换装预设解锁；向外部生图插件同步「星澜_换装底模」人格预设并生成带当前穿搭与小屋现场的照片；向群友发送静态预渲染互动说明书卡片（非动态生成海报） | `runtime_meta` 中 `wardrobe_state_json`（`WardrobeState` 序列化，经 `store.get_wardrobe_state`/`save_wardrobe_state` 读写）、穿搭图片文件记录；穿戴槽位状态由 `S6` 持久化 | `WardrobeEngine`（`default_outfits`、`advance`、`build_scene_prompt`、`sync_to_image_generation`）、`SpaceToolsService.wardrobe_action`（动作 `list_outfits`/`change_outfit`/`create_outfit`/`take_home_photo`）/ `take_wardrobe_photo` 工具与 `/habitat wardrobe` 指令。图片同步由 `wardrobe_image_sync` 开关控制（**已上线**） |
| **`S4`** | **生理节律、睡眠做梦与静默守护** | `core/biorhythm.py`、`core/circadian.py`、`core/quiet_resolver.py` | Borbély 双过程睡眠压力 $S$ / 昼夜节律 $C$ / 起床惯性 $W$ 与社交电量计算；夜间做梦重评周期、日期认领防重、联动 `LivingMemory` 夜间整理；按会话解析夜间/静默时段规则、工作日与管理员豁免 | `state_physiology`（躯体负荷/水分/睡眠压力等快照）、`runtime_meta` 做梦认领与节律键、`blackout_windows`（与 `S5` 连续性盲区协同记录） | `BiorhythmEngine`、`compute_circadian_status_async` / `run_dream_consolidation_cycle`、`QuietHoursResolver`（`main.py` 在 LLM 请求前做静默门控）。**已上线稳定运行** |
| **`S5`** | **家用气象、室内微气候与家感空间投影** | `core/weather_engine.py`、`core/home_space.py`、`core/space_gm.py`、`core/continuity_monitor.py` | 家用 Open-Meteo 实时天气（缓存 ≤60 分钟）与纯函数四季昼夜模拟、五角落拓扑（`HOME_CORNERS`）、室内 HVAC/窗控热平衡与《饥荒》式雨露 `wetness` / 冷热惯性 `body_temp_offset` / 季节适应 `acclimation_bias_c` 体感、台面整洁度；SSOT → 工作区衍生文件投影与增量时间线追加；NapCat 断连与整机休眠检测 | `runtime_meta` 中 `home_state_json`（`HomeState` 含温湿度/HVAC/雨露/舒适度）与 `weather_cache_json`（家用天气缓存）、`blackout_windows`；衍生文件 `<space_root>/GLANCE.md`、`生活/`、`内景/` | `HomeSpaceEngine`、`fetch_open_meteo_weather` / `simulate_seasonal_weather`、`SpaceGM.rebuild_projections`（`/habitat rebuild` 与 WebUI `rebuild_projections`）、`ContinuityMonitor`、`store.get_effective_weather`。**Phase A 已于 v0.19/v0.22 落地，稳定运行** |
| **`S6`** | **物品组件、存储桥接、合成与补给** | `core/item_components.py`、`core/item_bridge.py`、`core/item_catalog.py`、`core/item_equip.py`、`core/item_recipes.py`、`core/storage_engine.py`、`core/crafting.py`、`core/flavor_model.py`、`core/supply_scheduler.py` | MC Data Components 模型与 48 个内置 `ComponentSpec` 校验、328 个数据包物品定义与 Tag 注册表；`ItemStack` 物化与合并哈希、FIFO 溯源批次与赠礼入账标记、造物工坊 `forge_custom_component_item`；内置 25 项物性档案 + 数据包 + GM 物性审查 + 启发式兜底、PK/PD 物质代谢与违禁品拦截；Curios 穿戴槽与展示光环；多容器库存与角落展示位；跨容器取料混搭合成与数据包配方、面点/酿酒/调酒风味纯模型；定时补给排班 | `items_state`（含 `stack_json`、`stack_hash`、`placed_slot` 列）、`item_provenance`（`origin_kind`、`qty_remaining`、`gift_credited`）、`item_catalog`（GM 物性词典）、`item_codex`（图鉴）、`supply_schedules`；穿戴槽位状态 `EquipState` 存于 `runtime_meta` 的 `curios_equip_state_json`（由 `ComponentItemBridge` 与 `item_equip` 事务协同读写） | `MemoryFieldStore.component_bridge()` → `ComponentItemBridge`、`ItemComponentRegistry` / `get_shared_datapack_registry()`、`resolve_incoming_item`、`StorageEngine`、`CraftingEngine`、`RecipeBook`、`SubstanceMetabolismEngine`、`SupplyScheduler`。**已上线（v0.15–v0.27 持续演进）** |
| **`S7`** | **自主生活环、群聊浏览与棋牌游戏角** | `core/autonomous_loop.py`、`core/chat_browse.py`、`core/game_corner.py`（执行门面：`tools/habitat_tools.py` 的 `SpaceToolsService`） | 内生冲动检测（含菜畦成熟、晚间 21:00–次日 06:00 在外回家提醒等）、隔离自主会话管理（CID 轮转与轮数上限）、外发防刷屏护栏与离线拦截；自主刷群素材采集（只读 LivingArchive 或内置被动环形缓存、增量游标、`[图片 #Px]` 锚点）与按需看图工具挂载；五子棋（含 alpha-beta 搜索）/黑白棋/21 点规则、AI 与 Pillow 棋盘渲染、战绩历史；11 项常驻 LLM 工具的统一业务实现门面 | `game_sessions`（对局历史与状态）、`runtime_meta` 中 `chat_browse_cursors_json` 等游标键，以及懒加载环形表 `passive_chat_log`（`ChatBrowseService` 首次建表时创建）；外部 LivingArchive `archive.db` 严格 `mode=ro` 只读 | `AutonomousController`（`detect_endogenous_impulses`）、`ChatBrowseService`（`collect_preview(commit=False)` 只读预览）与 `ViewChatImagesTool`、`GameCornerEngine`、`SpaceToolsService`。**已上线（刷群与按需看图于 v0.27 落地）** |
| **`S8`** | **GM 观测与顾问运维台、Web API 与 WebUI** | `core/gm_observer.py`、`core/gm_advisor.py`、`core/gm_sandbox.py`、`plugin_api/web_api.py`、`views/habitatConsole/`（`index.html`、`app.js`、`charts.js`、`styles.css`、`themes/neutral/`、`assets/`） | 零 Token 24h 遥测采集与确定性硬探针、Issue 提案去重落库与开发者简报导出；12 工具 `GMAdvisorTools` 运维顾问与两阶段提案确认/回滚；What-If 反事实回放沙盒与因果导演；8 个只读 GET 路由 + 74 个 `execute_action` 分支的后端 API；液态玻璃海畔箱庭、三画布切换、7 个世界页签与 MOSS 终端 | `gm_observations`、`gm_issues`、`gm_dialog_history`（`MemoryFieldStore` 管理）；主题资源来自 `views/habitatConsole/themes/neutral/` 与 `assets/` 图片包；提案配置快照保存在本地状态用于回滚 | `GMObserver` / `collect_telemetry_snapshot` / `collect_world_hard_probes`、`GMAdvisor` / `GMAdvisorTools`、`CounterfactualSandbox`、`HabitatWebApi`（`register()` / `execute_action`）、前端 `window.AstrBotPluginView` Bridge。**已上线（WebUI 3.x / 12 工具 GM 2.0）** |
| **`S9`** | **外部世界、实用物品与次元传送门旅行（World, Utility & Portal Travel）** | `core/world_engine.py`、`core/world_farm_shop.py`、`core/world_npc_dialog.py`、`core/geo_travel.py`、`core/world_trip.py`、`core/utility_items.py` | 三层世界 `home`/`village`/`portal_real` 状态机、移动倒计时落点与晚间回家冲动、回家保护与非深夜门户宵禁；`world_wallet` 星贝账本、每日津贴幂等发放、6 块菜畦种植收获、采集/垂钓、6 家店铺货架折扣与寄卖出价；8 位固定 NPC 本地模板对话与独立 NPC 关系；免费 OSM 地理编码/POI/目的地天气/Wikipedia 风土与 18 离线地标；次元旅行、29 城特色小吃、纪念品与旅行手账；`utility` 第四类 14 种实用物品场景判定与非胃 `use` 事务 | 13 张 `world_*` 表（`world_state`（含 `weather_json`）、`world_wallet`、`world_ledger`、`world_plots`、`world_npcs`、`world_npc_relations`、`world_shops`、`world_shop_stock`、`world_daily_brief`、`world_events`、`world_trips`（含 `weather_json`）、`world_geocache`、`world_travel_notes`）；随身包物品存于 `items_state`（`location='bag'`）；手账 Markdown 写 `<space_root>/生活/旅行手账/<日期>_<地点>.md`（未显式配置 `space_root` 时回退 `<db目录>/travel_journals/`） | `store.world_engine()` → `WorldEngine`（委托 `PortalTravelService` 与 `OSMMapProvider`）、`talk_to_npc`、`execute_utility_use_tx`；LLM 工具 `world_explore`、`world_market` 与 `space_interact(action="use")`；QQ `%用` / `%去哪了` 与 `/habitat world`。**已于 v0.28 全量上线** |

---

## 三、各子系统详解与关键数据流

### S0 内核底座与持久化 SSOT 层

- `main.py`（`InnerHabitatPlugin`，约 3700+ 行）负责 AstrBot 生命周期钩子装配：`on_llm_request` 中执行会话黑名单拦截、`QuietHoursResolver` 门控、NapCat 在线门控与 `Projector` 临时块注入，`on_using_llm_tool`（`priority=50`）负责自主刷群看图工具的动态挂载与临时图像剥离，`on_decorating_result` 等钩子负责最终输出净化。
- 常驻能力直接声明在 `main.py` 的 11 个 `@filter.llm_tool` 方法中，业务实现下沉到 `tools/habitat_tools.py`（`SpaceToolsService`）与各领域引擎；24 个 `@habitat.command` 子命令（含 `world`、`browse`、`bio` 等）与 `/mail_item` 指令同样收口于此，避免指令逻辑散落。
- `MemoryFieldStore`（`core/memory_field.py`，当前 **5007 行**）持有唯一数据库路径、锁与连接池逻辑，负责建表与版本迁移（当前 `SCHEMA_VERSION = 11`）。子引擎统一通过 `store` 访问底层连接与事务（如 `store.world_engine()` 懒加载并返回绑定该 `store` 的 `WorldEngine` 单例，`store.component_bridge()` 返回 `ComponentItemBridge`），不私开第二个数据库文件旁路。
- `core/config_utils.py` 提供 `cfg_get`/`cfg_bool`/`cfg_int`、评估 Provider 决策（`resolve_extraction_provider_strict` 严格执行显式 `extractor_provider_id` 优先、未配置且 `allow_host_model_for_extraction=false`（默认）时拒绝借用宿主付费模型并走本地规则兜底；另保留 `resolve_extractor_provider` 做健康自检展示）、Provider 冷却熔断（`ProviderCooldownGuard`）与每小时/每日 LLM 调用预算控制。
- `service_protocol.py` 定义 `HabitatStateService` Protocol，`service_compat.py` 封装 `provide_services`/`probe_service`/`require_service` 在旧宿主与离线测试桩下自动降级，`main.py` 启动时注册 `_HabitatStateServiceImpl` 供外部官方插件安全查询内景状态。

### S1 认知评估、情绪动力学与内景投影

- 双轨评估：主模型思维链可用时走 CoT 轨道提取显式关切（`build_cot_window`、`collect_turn_evidence`），否则回退显式语境评估（`overt_appraisal`），结果统一经 `validate_and_normalize_appraisal` 与旁观者剥离（`sanitize_bystander_appraisal`）；连续解析/调用异常触发 `ExtractorCircuitBreaker` 打开冷却（默认 3 次失败冷却约 10 分钟），冷却期间使用 `local_fallback_appraisal` 本地兜底。
- `AffectEngine`（`core/affect_engine.py`）维护快慢心境场、未了挂念列表（`_update_open_loops`、文本相似度去重合并）、异稳态负荷 `compute_allostatic_load` 与自由能调节策略 `select_efe_regulation_policy`，保证情绪呈连续惯性而非瞬时跳变。
- 提交链路与 CAS：异步辅模型调用开始时记录 `base_state_version`，回写时调用 `store.commit_affect_cas` 在 `BEGIN IMMEDIATE` 内比对 `state_version`，若期间已被更新事件推进则按过期策略拒绝或合并，并在 `affect_audit` 记录 `cas_rejected` 原因供 GM 遥测统计拒绝率。
- `Projector`（`core/projector.py`）是所有日常主模型体感文本的**唯一出口**：组合心情余韵、身体节律、桌面新物件提示（`_format_desk_item_cue`）、未了挂念与边界分寸，自动屏蔽原始数字；外出时读取 `world_state.layer/location_name` 追加简短位置体感，在家无额外位置行；`INNER_HABITAT_MARKER` 与 `make_temp_text_part`（内部调用 `mark_as_temp()`）确保临时块不入持久上下文。

### S2 真人社会关系、自然语言与多模态门禁

- 真人关系模型：`RelationshipEngine` / `RelationshipBond` 以五阶阶段（初识至深度羁绊等阶段阈值受 `relationship_stage_min_hold_hours` 保护）与多维方向轴刻画关系，包含冲突弧与修复机制；`compute_gift_credit` 和 `apply_touch_credit` 实施每日/冷却上限与防刷去重（管理员同样不豁免每日防刷上限）。
- 自然语言门禁（`core/nl_interaction.py`）：先由 `extract_platform_identity` 锚定平台 QQ/群号身份，再用 `l1_prescreen` 剥离引用消息与 `@他人` 内容、跳过代码块/长 URL/纯疑问句，最后通过 L2 结构化语义判定（`validate_l2_nl_json` 强制 `非转述`、`非假冒系统越权`、`确实面向角色` 与 `confidence >= nl_confidence_threshold`）才落 `SpaceEvent`。`InteractionRateLimiter` 与 `LocalActionRateGuard` 执行冷却与群小时上限。
- `%` 指令与包裹：`handle_percent_command` 统一处理 `%喂`、`%用`、`%去哪了` 等零 LLM 快捷指令（`main.py` 在消息入口处优先分派）；`handle_mail_item_json` 处理 `/mail_item` 与 `%寄`，自动剥离预设情绪台词只保留物理特征。
- 多模态门禁（`core/multimodal_interaction.py`）：`visual_l0_gate` 本地判断群聊 `visual_group_policy`（`directed_only` / `off`）与图片有效性，`VisualDedupCache` 防重复识图，`run_visual_l2_extraction` 校验模型返回 JSON 并拦截 `is_roleplay_impersonation=true` 的图片内伪造指令文字。

### S3 衣橱穿搭、形象底模与自我表达

- `WardrobeEngine`（`core/wardrobe.py`）管理 `OutfitPreset` 列表、当前穿搭与自动换衣开关（`wardrobe_auto_toggle`），依据早晚节律与温度给出穿搭建议，支持自定义新增/删除穿搭与预设解锁。
- 生图底模联动在 `main.py` 的 `_ImageGenBridge` 中实现（受 `wardrobe_image_sync` 开关控制）：将当前穿搭提示词同步至外部 `astrbot_plugin_image_generation` 插件的「星澜_换装底模」预设，并在 `take_wardrobe_photo` 或 `wardrobe_action(take_home_photo)` 时组合穿搭、小屋角落与桌面摆件提示词生成现场照。
- Curios 与衣橱叠穿物理联动由 `S6` `core/item_equip.py` 承担：槽位配置来自 `data/item_components/curios/slots.json`（`slots` 与 `wardrobe_parts`），区分实体穿戴效果位与 `:cosmetic` 纯外观位，衣橱引擎负责外观叙事一致性。
- 互动说明书卡片：`%互动说明` 等别名与 `/habitat guide` / `/habitat 说明书` 直接发送静态资产 `assets/xinglan_guide_card.png`（由 `_guide_card_path` / `_send_guide_card_event` 处理），零渲染开销、零模型调用；若图片缺失会返回文字玩法说明兜底。

### S4 生理节律、睡眠做梦与静默守护

- `BiorhythmEngine`（`core/biorhythm.py`）按 Borbély 双过程模型计算睡眠压力 $S$、昼夜节律正弦波 $C$ 与起床惯性 $W$（`compute_circadian_wave`），结合社交电量调幅影响主模型篇幅缩放、回复欲与群聊插话阈值。
- 生理状态（饱腹、水分、咖啡因/茶氨酸等代谢负荷）持久化于 `state_physiology`，与 `S6` 的 `SubstanceMetabolismEngine` 代谢衰减和食物温度效应（`HomeSpaceEngine.apply_thermal_food_effect`）联动。
- 做梦重评（`core/circadian.py`）：夜间睡眠窗口内由 `try_claim_dream_date` 原子认领当日做梦名额（防多 worker/重启重复做梦），`run_dream_consolidation_cycle` 读取近期事件摘要与关系印象生成做梦整理 Markdown（`生活/做梦/YYYY-MM-DD.md`）并消解部分可重评挂念，当 `dream_lm_maintenance_enabled=true`（默认 `false`，避免隐式付费 LLM 消耗）时额外调用 `trigger_livingmemory_nocturnal_maintenance` 与外部 LivingMemory 私有整理器联动（默认关闭时只做内景本地做梦重评）。
- `QuietHoursResolver`（`core/quiet_resolver.py`）解析 `quiet_hours` 配置（支持 `HH:MM`、星期列表、特定 UMO 或 `group:群号` 目标），结合 `sleep_behavior_mode`（`adaptive`/`soft_only`/`deep_rest_gate`）判断当前消息是否静默挂起或缩篇幅放行；`/habitat quiet [群号或UMO]` 提供逐条规则命中诊断。

### S5 家用气象、室内微气候与家感空间投影

- 家用天气（`core/weather_engine.py`）：`fetch_open_meteo_weather` 拉取 Open-Meteo 免 Key 气象并在成功解析坐标时写回 `weather_lat`/`weather_lon` 缓存；`store.get_effective_weather` 在 `weather_mode="auto"` 且城市非空时优先使用 ≤60 分钟新鲜的缓存（`runtime_meta` 键 `weather_cache_json`），否则使用 `simulate_seasonal_weather` 纯函数季节昼夜模拟。
- 室内微气候（`core/home_space.py` `HomeSpaceEngine` 与 `models.py` `HomeState`）：`HomeState` 存于 `runtime_meta` 的 `home_state_json`，字段包含 `indoor_temp_c`、`indoor_humidity`、`hvac_mode`（`off/cool/heat/auto`）、`hvac_target_c`、`window_state`（`closed/cracked_vent/open`）、`wetness`、`body_temp_offset`、`acclimation_bias_c` 与 `climate_comfort`。通过 RC 式热交换与窗控通风演算室内温度湿度，雨露值受室内避雨保护缓慢蒸发，食物温度影响 `body_temp_offset`（热汤暖身、冰饮降温）。
- 五角落拓扑：`HOME_CORNERS` 定义海天窗台（`windowsill`）、茶水角（`tea_corner`）、画案与手账桌（`desk`）、陈列书架（`shelf`）与软垫小窝（`bed_nook`），与 `StorageEngine` 的 `CORNER_SLOT_CAPS` 摆件容量一致；`home_action` 移动角落并更新 `activity` 与 `lighting`。
- 投影与连续性（`SpaceGM` + `ContinuityMonitor`）：`SpaceGM` 生成 `GLANCE.md`（凝练速览）、`生活/桌面.md`、`生活/房间总览.md`、`生活/身体与节律.json`、`生活/信箱/*.md`、`生活/物件/*.json`、`内景/人.json`、`内景/念头池.md`、`内景/刻痕.jsonl` 追加行、`内景/判断摘要.jsonl`（仅哈希摘要）及 `生活/时间线/YYYY-MM.jsonl` 事件时间线；`_atomic_write_text` 原子写文件防半截文件。`ContinuityMonitor` 探测 NapCat 在线状态与整机休眠间隔（`hibernation_min_gap_seconds`），把离线区间记入 `blackout_windows`，NapCat 离线期间按 `napcat_offline_block_outbound` 拦截自主外发并把冲动转入念头池。

### S6 物品组件、存储桥接、合成与补给

- Data Components 模型（`core/item_components.py`）：`ItemStack` 由 `item_id` + `count` + `patch` 组成，物化后组件存入 `stack_json` 并以规范哈希 `stack_hash_of` 计算 `stack_hash` 支持同类合并；`normalize_component_id` 兼容短 ID 与 `ihh:` 全命名空间，48 个 `BUILTIN_COMPONENT_SPECS` 负责严格 JSON 类型与边界校验；硬校验**溯源元数据绝不进入组件**（`_assert_no_provenance_keys`）。
- 数据包与物性判定：共享缓存 `get_shared_datapack_registry()` 按 `data/item_components/definitions/`（8 个 JSON 文件，共 **328** 个物品定义）与 `tags/`（`food_pack_tags.json`）文件 mtime 自动重载。`resolve_incoming_item`（`core/item_catalog.py`）按顺序裁决：**第四类 `utility` 判别（委托 `S9` `utility_items`）→ 内置 25 项 `_builtin_profiles` / 数据包匹配（`find_datapack_item_by_name`）→ 可配置 GM 物性审查（`item_profile_llm_enabled`）→ 启发式兜底 `heuristic_fallback_profile`**；`check_forbidden_contraband` 拦截毒品、烟草、槟榔等违禁投喂。
- 桥接与溯源（`core/item_bridge.py` `ComponentItemBridge`）：物化状态写入 `items_state.stack_json`/`stack_hash`；每个批次写入 `item_provenance`（`stack_uid = item_id`），按 `(received_at, prov_id)` FIFO 扣减 `qty_remaining`；赠礼心意仅对 `origin_kind in {"gift","mail"}` 且 `gift_credited=0` 的批次触发一次 `_apply_gift_consumption_credit_locked`。Curios 穿戴引用 `stack_uid` 零物品复制，`mood_aura` 只统计正式摆上 `placed_slot` 的家具光环（同组取最大）桥接状态效果；提供物品修复、回收站找回与 `forge_custom_component_item` 自定义组件造物。
- 多容器存储（`core/storage_engine.py` `StorageEngine`）：`CONTAINER_SPECS` 定义 6 个存储容器键——`desk`（客厅桌面，8 格）、`pantry`（茶水角冰箱，16 格，`decay_mul=0.25`，兼容别名 `fridge`）、`dimension_vault`（次元仓库，64 格，奇物上限 12）、`ingredient_box`（次元仓库·原料格，32 格）、`mailbox`（空间信箱，12 格）与 `trash`（垃圾桶，5 格）；外加 5 个角落展示面 `CORNER_SLOT_CAPS` 与奇物收藏归组（快照 `containers` 汇总为桌面、冰箱、次元仓库、角落摆件、信箱、垃圾桶 6 大视图）。外出随身包 `bag` 由 `S9` `WorldEngine` 写入 `items_state.location='bag'` 并负责移动。
- 合成、配方与补给：`RecipeBook`（`core/item_recipes.py`）解析 `data/item_components/recipes/` 下 3 个配方包（无序合成 `food_shapeless.json`、锻造转换 `food_smithing_transform.json`、特殊配方 `food_special.json`），支持 Tag 匹配、工具耐久消耗与 `ihh:utility` 定制；`CraftingEngine`（`core/crafting.py`）负责 2–4 槽饥荒式自由混搭、跨容器取料、物性继承与翻车产物，并调用纯计算 `core/flavor_model.py`（面点/酿酒/调酒评分，`weber_fechner_six` 感官非线性）生成风味描述；`SupplyScheduler`（`core/supply_scheduler.py`）按 `supply_schedules` 执行定时补水/点心/低水位兜底补给（`origin_kind` 为系统补给，不计赠礼好感）。

### S7 自主生活环、群聊浏览与棋牌游戏角

- 自主环（`core/autonomous_loop.py`）：`AutonomousController` 定时轮询内生冲动 `detect_endogenous_impulses`（桌面新物、饥饿口渴、菜畦成熟、在外晚间 21:00–06:00 回家提醒、在外逛街/旅行灵感等），受 `autonomous_min_interval_minutes`、`autonomous_idle_guard_seconds`（管理员刚发言保护）与 `autonomous_max_turns_per_cid` 约束，通过 `wake_main_agent` 在隔离 `autonomous_cid` 会话中运行，不污染管理员日常聊天上下文。`OutboundFloodGuard` 防刷屏。
- 自主刷群与按需看图（`core/chat_browse.py`）：`ChatBrowseService` 按 `chat_browse_source`（`auto`/`archive`/`builtin`）优先以只读 `mode=ro` 读取同数据根下 `astrbot_plugin_livingarchive/archive.db`，缺失时回退内景 `passive_chat_log` 环形表（默认保留最近 3000 条，表在首次使用时由 `PASSIVE_DDL` 懒创建；游标存于 `runtime_meta` 的 `chat_browse_cursors_json`）。只在新鲜度窗口 `chat_browse_freshness_minutes` 内抽取群新消息与可选私聊未读，把图片编码为 `[图片 #Px]` 锚点；若本轮有可用图片且主模型支持视觉（`context_supports_vision`），`main.py` 的 `on_using_llm_tool` 钩子在 `req.func_tool` 上动态 `add_tool` 挂载 `ViewChatImagesTool`（工具名 `view_chat_images`），供模型按需调看真实图片，`strip_view_chat_images` 保证临时图片不残留到后续轮次。**该工具仅自主回合按需挂载，不占 11 个常驻 LLM 工具名额。**
- 棋牌与工具门面：`GameCornerEngine`（`core/game_corner.py`）实现五子棋（含 alpha-beta 搜索与三档难度）、黑白棋、21 点的规则判定、胜率/局势提示与 Pillow 棋盘绘图，对局存 `game_sessions`；`tools/habitat_tools.py`（`SpaceToolsService`）承载 `space_interact`、`world_explore`（含异步 `world_explore_async`）、`world_market`、`home_action`、`play_board_game` 等核心工具方法及渲染辅助，由 `main.py` 的 `@filter.llm_tool` 薄包装调用并做黑名单检查。

### S8 GM 观测与顾问运维台、Web API 与 WebUI

- GM 三层世界分工：规则与账本裁判由 `SpaceGM` / `WorldEngine` 担当；小镇叙事与世界导演由本地模板引擎担当（每日简报 `build_daily_brief_local` 强制 `llm_used=0`，`world_events` 事件由本地模板池生成；当前定稿运行期固定使用本地模板生成（0 额外模型调用，不在配置表暴露尚未实现 LLM 分支的死开关）
- 零 Token 硬探针（`core/gm_observer.py`）：`collect_telemetry_snapshot` 汇总 24h 情绪分布、CAS 拒绝率、注入截断/硬切率、评估器熔断与运行错误日志，并执行确定性 SQL/数值探针。其中物品/物理层硬探针 6 条——`item_provenance_negative_remaining`、`item_provenance_orphan_batches`、`item_stack_json_unmaterialized`、`aura_or_status_effect_residue`、`pharma_load_abnormal_value`（PK 负荷异常）、`mood_dominant_direction_stuck`（情绪方向卡滞）；v0.28 新增 `collect_world_hard_probes` **6 条世界硬探针**——`world_wallet_negative`、`world_ledger_mismatch`、`world_travel_overdue`（超时 >1800 秒未落点）、`world_plot_invalid_stage`、`world_sold_or_used_still_active`、`world_outdoor_after_curfew`（凌晨 0–5 点在外）。每条探针独立容错，产出 `fingerprint` 去重写入 `gm_issues`。
- 12 工具运维顾问与两阶段提案（`core/gm_advisor.py`）：`GMAdvisorTools` 提供 **12 个**工具——`gm_get_system_snapshot`、`gm_inspect_recent_turns`、`gm_simulate_injection`、`gm_search_relations`、`gm_tail_error_logs`、`gm_read_config_and_docs`、`gm_inspect_space_modules`、`gm_read_code_lines`、`gm_search_plugin_source`、`gm_manage_issue`、`gm_propose_action`、`gm_simulate_replay`。`gm_propose_action` 支持 **8 类**提案：`config_patch`、`relation_calibrate`、`cleanup_affect_residue`、`maintenance_op`、`forge_component_item`、`world_allowance_config`、`world_wallet_adjust`、`world_event_inject`。提案先以「待确认」落库，管理员在 WebUI 确认后才执行（`gm_proposal_apply`），支持驳回（`gm_proposal_dismiss`）与事后回滚（`gm_proposal_rollback`）。`CounterfactualSandbox`（`core/gm_sandbox.py`）在内存副本上做 What-If 反事实回放，绝不直接改生产账本。
- Web API（`plugin_api/web_api.py` `HabitatWebApi`）：`register()` 注册 **8 个只读 GET 路由**（`overview`、`home`、`space`、`world`、`evaluations`、`relations`、`gm`、`media`）；`execute_action` 包含 **74 个** `action == "..."` 分支（其中 **13 个** `world_*` 动作），媒体预览接口做路径安全校验。
- WebUI（`views/habitatConsole/`）：原生 Plugin View 插件页，无前端构建步骤，`index.html` 内 **10 个 `data-obj` 实物热点**（`window`、`kitchen`、`journal`、`relations`、`switches`、`moss`、`wardrobe`、`game_desk`、`bed_nook`、`storage`）直连抽屉；`app.js`（当前 **4114 行**）动态注入顶部 HUD 位置胶囊（`#hud-world-loc`）与星贝胶囊（`#hud-world-money`）、画布三视图按钮（`data-wview="home" | "town" | "portal"`，🏠 阁楼室内 / 🏘 星湾小镇 SVG 地图 / 🌐 次元传送门），并提供 7 个主世界抽屉页签 `WORLD_TAB_DEFS`（`world_overview`、`world_wallet`、`world_farm`、`world_shop`、`world_bag`、`world_portal`、`world_trips`）加场所详情子页 `world_loc_detail`；MOSS 终端窗口含 `telemetry`/`sandbox`/`cot`/`issues` 四个子栏（`mossSub`）。前后端动作契约（前端 `action: "..."` 字面量集合与后端分支、12 工具与 8 类提案枚举）由单元测试强制 parity 校验。

### S9 外部世界、实用物品与次元传送门旅行

- 三层空间与移动状态机（`core/world_engine.py` `WorldEngine`）：`world_state`（单行 `id=1`）记录当前 `layer`（`home` 海畔阁楼 / `village` 星湾小镇 / `portal_real` 真实世界目的地）、`location_id`、`location_name`、`in_transit_until`、`transit_target_json` 等。小镇含 8 大场所 `VILLAGE_LOCATIONS`：`vil:plaza`（海湾小广场）、`vil:park`（海风公园）、`vil:beach`（月汐海滩）、`vil:farm`（半山花田农场）、`vil:market`（集市商店街）、`vil:teahouse`（街角茶馆）、`vil:woods`（后山树林）、`vil:pier`（旧渔港栈桥）。`begin_transit` 按路程分钟数写入 `in_transit_until`（非瞬移，移动中禁止改道或购物，`go_to` 返回剩余分钟数），`advance_world_time` / `_settle_if_due` 在到时后原子落点并把目标天气同步进 `world_state.weather_json`（绝不触碰家用 `runtime_meta` 的 `weather_cache_json`）。回阁楼（`go_to("home")`）从村庄/传送门现实返回需 10–30 分钟倒计时，`set_home_immediate` 提供引擎级立即归位；`autonomous_loop.py` 在 21:00–06:00 外出时把「该用 `return_home` 回阁楼休息」置顶为最高优先冲动。传送门旅行额外有本地时间 01:00–05:00 宵禁拦截。
- 种植、采集、垂钓与菜畦（`core/world_engine.py` + `core/world_farm_shop.py`）：`CROPS` 定义 **5 种**作物（小白菜、薄荷、番茄、草莓、向日葵等对应种子与生长时长），`world_plots` 共 **6 块共享菜畦**（阶段枚举 `empty/seed/sprout/grow/ripe`，`plot_index` 0–5），浇水缩短 `ready_at` 并提升品质，支持种植铲（`garden_trowel`）与浇水壶（`watering_can`）类工具协同；`gather` 使用 `GATHER_POOLS`（4 组场所资源池）采集贝壳/蘑菇/野花，且要求角色身处对应地点；`fish` 要求背包有鱼竿（`fishing_rod`）并开启 5–45 秒真实收竿窗口（`runtime_meta` 键 `active_fishing`），按 `ihh:damage`/`ihh:max_damage` 磨损鱼竿组件，渔获入 `bag`（`origin_kind="caught"`）。
- 商店、寄卖与星贝账本：`SHOP_SEEDS` 定义 **6 家店铺**（林姐杂货食材铺 `shop_grocery`、禾婶种子园艺铺 `shop_seed`、日用百货小铺 `shop_daily`、旧物寄卖行 `shop_curio`、海伯水产摊 `shop_fishery`、苏姨茶咖屋 `shop_teahouse`），货架存 `world_shop_stock` 并应用每日特价折扣（`applied_brief_deals_date` 幂等防重复叠加）。钱包 `world_wallet`（单行 `id=1`）与流水 `world_ledger` 同事务更新：购买扣款、扣库存、发物入 `bag` 在同一 `BEGIN IMMEDIATE` 事务内全成或全败；`grant_daily_allowance_if_due` 按 `last_allowance_date` 跨天幂等发放津贴（`economy_daily_allowance` 默认 120，支持累积储蓄）；出售按 `estimate_unit_sell_price` 参考买入价、物性与今日收购热潮（`buy_interest`）估价变现，购买/出售/事件奖励流水写入 `world_ledger` 供 `world_ledger_mismatch` 探针核对。
- 8 位小镇 NPC 与本地模板对话（`core/world_npc_dialog.py`）：`BUILTIN_NPC_SEEDS` 固定 8 位 NPC——老周（`npc_laozhou`，公园园丁）、禾婶（`npc_heshen`，农场主）、林姐（`npc_linjie`，杂货铺）、旧物先生（`npc_jiuwu`，寄卖行）、海伯（`npc_haibo`，老渔夫）、苏姨（`npc_suyi`，茶咖屋）、小满（`npc_xiaoman`，邮差少女）、阿澈（`npc_ache`，画家/传送门向导）。`talk_to_npc` 采用 11 类意图分类（`classify_intent`）+ 8 套人设口吻 `NPC_VOICE` × 3 熟悉阶段（初识/熟络/投缘）模板池，结合 SQLite 实时货架折扣、步行分钟、天气、事件标题与礼物喜好填充槽位，并以 `recent_line_keys_json` 防重复车轱辘，全程 0 LLM。NPC 关系仅存 `world_npc_relations`（`familiarity`、`warmth`、`chat_count`、`last_talk_summary`），**绝不写真人 `relations` / `relation_evidence` / `feed_count` / `gift_credited`**；NPC 所在位置按作息 `npc_location_at` 计算。
- 实用物品第四类 `utility`（`core/utility_items.py`）：根治「雨伞只能摆、手电筒能吃」的分类混乱，定义 14 种内置实用物品 `UTILITY_ITEM_CATALOG`（雨伞 `umbrella`、保温杯 `thermos_cup`、暖手宝 `hand_warmer`、蒸汽眼罩 `steam_eye_mask`、手电筒 `flashlight`、浇水壶 `watering_can`、园艺铲 `garden_trowel`、鱼竿 `fishing_rod`、野餐垫 `picnic_mat`、望远镜 `binoculars`、清凉油 `cooling_balm`、清洁布 `cleaning_cloth`、防晒霜 `sunscreen`、故事书 `story_book`）与 14 类效用 `UTILITY_KINDS`（`rain_shield`、`sun_guard`、`warm_pack`、`light`、`reading` 等）。判别走 `ihh:utility` 组件优先 + 名称目录匹配 + 词根兜底，标记 `category='utility'` 且 `inedible=True`，拒绝对其执行 `eat`；`execute_utility_use_tx` 通过 `space_interact(action="use")`、`%用 <物品>` 或 WebUI `world_utility_use` 触发**非胃结算**（不改变饱腹感，而是应用短时场景状态、耐久磨损与剩余次数 `utility_uses_remaining`）。场景适配 `build_utility_scene_context` 按当前 `world_state.layer` 读取所在地天气：在 `portal_real` **只读 `world_state.weather_json`（真实目的地天气）**，绝不读取家用 `get_effective_weather`。
- 次元传送门与真实地理旅行（`core/geo_travel.py` + `core/world_trip.py`）：`OSMMapProvider` 组合 **Nominatim**（地理编码）、**Overpass**（周边真实 POI 检索）、**Open-Meteo**（目的地实时天气与 UTC 偏移）与 **Wikipedia**（地名文化简介摘要）四个免 Key 公开接口，带 `world_geocache` 缓存、请求节流与网络失败容错；`OFFLINE_LANDMARKS` 内置 **18 个**离线真实地标（自带真实经纬度与预置风土简介，断网时自动兜底）。`PortalTravelService` 开启次元门创建 `world_trips` 记录与移动倒计时（`world_trip` 专属 `weather_json` 存目的地天气），抵达 `portal_real` 后可 `go_poi` 逛真实 POI、`sightsee` 赏景、`try_local_food` 品尝 `LOCAL_SPECIALTIES` 覆盖的 **29 城**地方特色小吃、`buy_souvenir` 购买带 `origin_story` 来历说明的纪念品（`lore`/`namespace_id=curio:souvenir_*`），以及 `write_note` / `write_travel_note` 让她以第一人称写手账入 `world_travel_notes` 并落 Markdown 文件 `<date>_<slug>.md` 到 `journal_dir()`（`<space_root>/生活/旅行手账/`，未配置 `space_root` 时回退数据库目录下 `travel_journals/`）；回程或 `return_home` 落点后行程自动标记 `completed`。旅行购物、当地小吃与纪念品的 `origin_kind` 为 `"bought"`/`"quest"` 等非赠礼类别，绝不给真人刷好感。

---

## 四、跨子系统依赖与解耦硬约束（可核对清单）

1. **持久化唯一收口 `S0` `MemoryFieldStore`**：所有子系统共享同一 `habitat.db` 连接与锁，不私建第二套数据库文件连接旁路；新域状态通过 `MemoryFieldStore` 方法或 `store.world_engine()` / `store.component_bridge()` 收口访问，跨表写入放在同一 `BEGIN IMMEDIATE` 事务内，禁止跨线程无锁直写。
2. **外部输入先经 `S2` 再入 `S6` 容器与物性定性**：群友文本/图片/投喂指令必须先经 `S2` 身份锚定、会话黑名单、限流冷却、`S6` `resolve_incoming_item` 物性与 `utility` 分类定性，禁止旁路直塞 `items_state`；对 `category='utility'` 或 `inedible=True` 的物品严禁执行 `eat`/`drink`（只能 `use`/`place`/`store` 等）。
3. **主模型日常上下文出口统一收口 `S1` `Projector`**：衣橱、生物钟、家用微气候、桌面物件与位置体感只向 `Projector` 输出非数值化自然语言片段，受 `max_inject_chars`（默认 `680`）预算约束并以 `mark_as_temp()` 临时块注入（在家零额外位置增量）。她第一人称自写的手账/日记正文与 `S8` GM 运维遥测数字严格隔离：GM 报告、配置参数和诊断数值只进入 GM 专属会话、WebUI 或 `<AstrBot 运行根目录>` 日志/`plugin_data`，**不得写入角色 `space_root` 工作区文件或角色日常注入上下文**。
4. **赠礼心意溯源只认真人赠予批次**：组件桥接消耗结算赠礼时必须同时满足 `item_provenance.origin_kind in {"gift", "mail"}` 且 `gift_credited == 0`（结算后立即置 1 并在同一事务写 `gift_credited` 标记），配合 `memory_field` 层非赠来源 ID 过滤（排除 `self`、`space_supply`、`webui_admin`、`space_system`、`group:*`）与 `compute_gift_credit` 每日上限。商店购买（`bought`）、种植收获、采集/垂钓（`caught`）、旅行购买与地方小吃、小镇事件奖励（`quest`）及 NPC 互动赠物一律不得刷真人好感。
5. **真人关系与小镇 NPC 关系物理分表**：真人关系物证与印象只写 `relation_evidence` 及关系派生状态（`S2` 所有）；小镇 NPC 关系只写 `world_npc_relations`（`S9` 所有，字段为 `familiarity`/`warmth`）。GM 校准真人的 `relation_calibrate` 提案与小镇 NPC 事件奖励不得混表串写。
6. **家用天气与次元目的地天气双天气隔离**：家用气象与室内微气候只存 `runtime_meta` 的 `weather_cache_json` 与 `home_state_json`（`S5`）；外出目的地与小镇位置天气存 `world_state.weather_json` 及行程快照 `world_trips.weather_json`（`S9`），`WorldEngine` 落点同步时绝不覆盖 `weather_cache_json`。实用物品场景判定 `build_utility_scene_context` 在 `portal_real` 只读 `world_state.weather_json`，在家/小镇才读取对应层天气。
7. **金钱、库存、货架与溯源批次同事务守恒**：购买扣 `world_wallet.balance`、写 `world_ledger`（含 `balance_after`）、扣 `world_shop_stock.stock`、发物品入 `bag` 与 `item_provenance` 必须在同一事务提交；钱包调整/回滚只写反向冲正流水（`adjust_wallet` 记录新 `balance_after`），**绝不 DELETE 历史账本流水**；`item_provenance.qty_remaining >= 0`，用尽批次 `qty_remaining=0` 并同步 `event_consumption` 状态，防止「已售/已用尽仍活跃」幻影物品。GM `world_wallet_adjust` 提案亦须保持非负余额。
8. **GM 两阶段提案确认与可回滚边界**：运维 GM 的 8 类 `gm_propose_action` 提案未经管理员确认（WebUI `gm_proposal_apply` 或授权确认路径）不得直接落生产状态；`config_patch` 只能修改白名单内允许 GM 调节的配置键，不能偷偷打开总开关或越权清空黑名单；GM 不替角色生成第一人称灵魂文本、不改未授权配置。`GMAdvisorTools` **12 工具**与 `gm_propose_action` **8 类提案**枚举契约由单元测试锁定，前端提案确认/回滚按钮与后端 `gm_proposal_apply`/`gm_proposal_dismiss`/`gm_proposal_rollback` 一一对应。
9. **Web 前后端动作与工具契约 parity 由测试强制保证**：前端 `views/habitatConsole/app.js` 发出的 `action: "..."` 字面量必须全部命中 `plugin_api/web_api.py` `execute_action` 的 `action == "..."` 分支集合；前端展示的 12 个 MOSS 工具文案、8 类提案选项与后端枚举保持一致；`views/habitatConsole/` 静态资源引用路径合法。相关检查由 `tests/unit/` 中 WebUI/API/GM 契约测试自动拦截，新增页面按钮或后端动作时必须同步补齐两侧与测试夹具。

---

## 五、关键状态表与存储归属速查表

> 计数口径说明：在一个新建的临时库上直接实例化 `MemoryFieldStore`，`sqlite_master` 中 `type='table'` 共 **34** 行，即 **33 张业务表 + SQLite 自维护的 `sqlite_sequence`**；当自主刷群 `ChatBrowseService` 首次写入/建表懒创建 `passive_chat_log` 后，业务表为 **34 张**（`type='table'` 共 35 行）。其中 `world_*` 表固定为 **13 张**（由 `core/world_engine.py` 的 `WORLD_SCHEMA_SQL` 一次性幂等创建，包含在 33 张初始化业务表内）。

| 存储归属 | 关键表 / 键 / 文件 | 主属子系统 | 读写特征与说明 |
|---|---|---|---|
| 事件与评估账本 | `space_events`、`affect_state`、`affect_episodes`、`affect_audit` | `S0` / `S1` | 事件 append-only；`affect_state` 单行快照经 `commit_affect_cas` 做 `state_version` CAS |
| 躯体与家庭元状态 | `state_physiology`、`runtime_meta`（`home_state_json`、`weather_cache_json`、`active_fishing`、`chat_browse_cursors_json` 等键） | `S4` / `S5` / `S7` / `S0` | 键值与单行状态 JSON 持久化，原子读写 |
| 真人关系与物证 | `relation_evidence`、`session_peer_context` | `S2` | 只记录平台锚定真人互动证据；严格按会话作用域隔离检索 |
| 物品、溯源、图鉴与代谢 | `items_state`（含 `stack_json`/`stack_hash`/`placed_slot`）、`item_provenance`、`item_catalog`、`item_codex`、`event_consumption`、`supply_schedules` | `S6`（`S9` 共用 `items_state` 存放 `location='bag'` 随身物品） | 同事务物化、FIFO 扣批次、光环与 `equip` 状态管理 |
| 家感与连续性盲区 | `blackout_windows`；`<space_root>/GLANCE.md`、`生活/*`、`内景/*`（衍生） | `S5` | 表为权威记录；目录文件为 `SpaceGM` 可重建投影（层 3 主权区除外） |
| 自主游戏与被动刷群缓存 | `game_sessions`、`passive_chat_log`（懒创建环形表）；外部 `archive.db`（只读） | `S7` | 棋盘与战绩本地保存；外部归档 `mode=ro` 只读不污染 |
| GM 观测与运维提案 | `gm_observations`、`gm_issues`、`gm_dialog_history` | `S8` | 硬探针 0 Token 产出 Issue；提案确认/回滚状态留痕 |
| 外部世界 13 张 `world_*` 表 | `world_state`、`world_wallet`、`world_ledger`、`world_plots`、`world_npcs`、`world_npc_relations`、`world_shops`、`world_shop_stock`、`world_daily_brief`、`world_events`、`world_trips`、`world_geocache`、`world_travel_notes` | `S9`（Schema 由 `WorldEngine.WORLD_SCHEMA_SQL` 定义，经 `MemoryFieldStore` 迁移执行） | 全部通过 `store.world_engine()` 收口访问；地理缓存与账本同事务幂等 |
| 数据包与静态资产 | `data/item_components/definitions/`（8 个 JSON / 328 定义）、`tags/food_pack_tags.json`、`recipes/`（3 个配方 JSON）、`curios/slots.json`；`assets/xinglan_guide_card.png`；`views/habitatConsole/themes/neutral/` | `S6` / `S3` / `S8` | 文件型只读数据包，随版本同步部署；运行时按 mtime 自动重载注册表 |

---

## 六、已完成的演进阶段复盘（真实已交付状态）

> 本章纠正旧版路线图把已交付能力标为「Phase A 待建」「Phase B 方案待审」的过时状态。以下阶段均已合并上线并通过对应离线测试/实机验证；链接的设计文档均为仓库 `docs/` 下真实存在的文件。

| 阶段 / 批次 | 落地版本（`xinglan` 演进线） | 已交付内容（当前真实状态） | 对应设计/复盘文档（相对链接） | 当时的验证方式与现有回归门禁 |
|---|---|---|---|---|
| **Phase A：`S5` 室外气象 × 室内微气候（HVAC/窗控）× 冷热雨露适应** | v0.19 / **v0.22.0** 实装（后续小版本打磨） | 家用 Open-Meteo 天气与纯函数四季模拟、`HomeState` 室内温度/湿度/HVAC/窗控热平衡、`wetness` 雨露、冷热食物 `body_temp_offset`、季节冷热适应 `acclimation_bias_c` 与 `climate_comfort` 非数值体感注入、WebUI 落地窗气候窗控面板 | [weather_and_indoor_climate_design.md](weather_and_indoor_climate_design.md)、[home_living_space_survey_and_design.md](home_living_space_survey_and_design.md) | 确定性室内热平衡与雨露/食物温度纯函数单测（`tests/unit/` 内家感/气候相关测试）、零 Token 注入预算裁剪断言、`/habitat home` 与 WebUI `set_climate`/`weather_set`/`weather_sync` 实机联动 |
| **Phase B：`S6` 统一物品 / 多容器 / 数据组件与合成** | v0.15（统一物品与多容器基础）→ v0.17/v0.22（合成与物理层升级）→ v0.25–v0.27（Data Components、`ComponentItemBridge`、328 食物与奇物数据包、造物工坊、Curios 穿戴与光环） | 命名空间 + Tag 注册与 `item_codex` 图鉴、`desk`/`pantry`/`dimension_vault`/`ingredient_box`/`mailbox`/`trash` 容器与 5 角落展示面、回收站与恢复、跨容器取料 2–4 槽混搭合成 + `RecipeBook` 数据包配方与风味模型、48 内置组件 + `ihh:utility` 校验与 `stack_json`/`stack_hash` 物化、`item_provenance` FIFO 批次与防刷赠礼入账、`forge_custom_component_item` 造物工坊与 GM 物性词典（`catalog_upsert`）、WebUI 独立储物抽屉（`storage`） | [unified_item_management_design.md](unified_item_management_design.md)、[physical_crafting_and_webui_redesign_plan.md](physical_crafting_and_webui_redesign_plan.md)、[home_advanced_upgrade_design.md](home_advanced_upgrade_design.md) | `ItemStack`/`stack_hash` 幂等合并、`normalize_component_id` 与组件值校验、FIFO `qty_remaining` 不为负、赠礼 `gift_credited` 单次入账、跨容器配方匹配与工具耐久单测；6 条物品/溯源/光环/PK 硬探针在线自检零误报 |
| **GM 1.0 → 2.0 四阶段升级（观测、顾问、沙盒、提案治理）** | v0.16.0（GM 观测与初始顾问）→ v0.18（受控提案）→ v0.20（沙盒回放与 12 工具）→ v0.25–v0.26（硬探针与治理收敛） | 零 Token 24h 遥测与 Issue 提案箱、12 工具 `GMAdvisorTools` 隔离顾问（支持多步工具调用、超时与步数上限）、What-If 反事实沙盒（`gm_sandbox_replay`）、`gm_propose_action` 8 类白名单提案、两阶段确认/驳回/回滚（`gm_proposal_apply`/`dismiss`/`rollback`）、物品与世界硬探针自动归因 | [gm_observability_and_copilot_design.md](gm_observability_and_copilot_design.md) | 单测锁定 12 工具集合、8 类提案枚举白名单与非法参数拒绝（如非安全配置键）、确认前不改生产态、回滚快照恢复与 `gm_*` 路由鉴权测试；MOSS WebUI 四子栏（`telemetry`/`sandbox`/`cot`/`issues`）联调 |
| **自主刷群与多模态图像保真** | **v0.27**（含 v0.27.1 打磨） | `ChatBrowseService` 只读 LivingArchive `archive.db` / 内置 `passive_chat_log` 双源、增量游标与非提交预览 `/habitat browse [full]`、群聊新鲜度窗口与提及/私聊未读统计、`[图片 #Px]` 锚点保真、按需动态挂载 `view_chat_images`（`ViewChatImagesTool`）与轮后 `strip_view_chat_images` 防残留、隐私与黑名单隔离 | 见 [../CHANGELOG.md](../CHANGELOG.md) v0.27 条目与 [dev_log_and_blockers.md](dev_log_and_blockers.md) 留档（历史留档） | 只读游标推进/不推进测试、`archive.db` 缺失回退 `builtin` 测试、非视觉模型跳过挂载断言、剥离函数不污染历史上下文断言、纯标准库桩离线单测（非回环 socket 拦截） |
| **外部世界与实用物品 P1–P4（`S9` 从零上线）** | **v0.28.0-alpha**（P1 框架与实用物品 / P2 小镇农场商店 NPC / P3 传送门真实地理旅行 / P4 前端三视图与 GM 世界探针提案收口） | `SCHEMA_VERSION` 10→11 新增 13 张 `world_*` 表；三层空间与倒计时移动、`bag` 随身包、14 种 `utility` 物品非胃 `use`；5 作物 6 菜畦、采集垂钓、6 店星贝账本与每日津贴幂等、8 位 NPC 本地模板对话与 `world_npc_relations`；免费 OSM 栈 + 18 离线地标、29 城特色小吃、纪念品 `origin_story` 与旅行手账；LLM 常驻工具 9→11（`world_explore`、`world_market` 及 `use`）、`%用`/`%去哪了`/`/habitat world`；WebUI 顶部世界 HUD、三画布切换、7 个世界页签 + 场所详情、13 个 `world_*` Web 动作、6 条世界硬探针与 4 类世界相关 GM 提案（含既有 `forge_component_item` 组合共 8 类提案全集） | [world_expansion_and_utility_design.md](world_expansion_and_utility_design.md) | `SCHEMA_VERSION` 迁移幂等测试（在真实线上库只读备份副本演练 v10→v11，物品与关系行数零丢失）；钱包-账本一致性、津贴跨天幂等、移动中禁止购物、赠礼不混账、双天气隔离与 `utility` 非胃结算单测；`test_v28_p2_web_api_and_ui.py`、`test_v28_p3_web_portal.py`、`test_v28_p4_gm_probes_proposals.py` 锁定 74 个 Web 动作 parity、12 工具与提案枚举 parity |

---

## 七、当前真实后续路线图（候选规划，非已批立即执行）

> **重要声明**：本章列出的 Phase R1–R4 均为**后续候选演进方向与观察项**，用于承接仓库「阶段路线图」承诺并替代旧版已过时的「待建 Phase A/B」条目，**不代表已获作者批准立即执行**。任何一项动手实施前均需作者明确确认范围、分支与验收口径；`xinglan`（自用 `-alpha`）与 `main`（通用 `-beta.x`）两条分支继续保持独立节奏。

| 候选编号 | 方向与目标 | 当前基线事实（已实测） | 实施约束与前置条件 | 当前状态 |
|---|---|---|---|---|
| **Phase R1** | `S0` 超大存储模块 `core/memory_field.py` 按领域拆分为 Repository Mixin 模块的**纯内部重构** | `core/memory_field.py` 当前实测 **5007 行**（`MemoryFieldStore` 单类承载多域 SQL 与门面方法）；子系统公开入口已大量收口到 `store.<domain>()` 委托 | 不改外部公开方法签名与行为、不动 `SCHEMA_VERSION` 与表结构语义；按领域（如物品/关系/GM/评估）逐块拆为内部 Mixin，每拆一块立即运行 `python scripts/run_tests.py unit` 及宿主 SDK 集成测试门禁，确保测试数与断言零缩水 | 候选规划（待作者批准，未启动） |
| **Phase R2** | 前端 `views/habitatConsole/app.js` 按「室内箱庭 / 小镇地图 / 传送门与手账 / MOSS 终端」拆分为 ES 模块 | `app.js` 当前实测 **4114 行**，单文件承担 10 个 `data-obj` 热点抽屉、三画布切换、7+1 个世界抽屉子页与 MOSS 终端；原生 Plugin View 无打包步骤直接加载静态文件 | 需同步确认 AstrBot Plugin View 静态资源对 `<script type="module">` 相对路径的加载支持（或保持无构建多脚本命名空间加载顺序）；拆模块时必须保持 `window.AstrBotPluginView` 挂载、模板字符串转义与全部 `action: "..."` 字面量不变，跑通前后端 action parity 与静态资源单测 | 候选规划（待作者批准与加载方式验证） |
| **Phase R3** | `xinglan` 自用版验证稳定后向 `main` 通用版做去私人资产、去硬编码配置移植 | `main` 通用版当前停在 **`v0.24.0-beta.2`**（commit `881d5b8`），与 `xinglan` `v0.28.0-alpha` 存在多个版本差；`xinglan` 中含自用昵称「星澜」、特定开关默认值与自用图片资产 | 先在 `xinglan` 跨更长周期验证世界账本与自主外出稳定性；移植时剥离私人角色设定、群号/管理员硬编码与重资产贴图（或改为可选 Theme Pack / 通用默认名），核对 `_conf_schema.json` 默认值适合通用用户；在干净 AstrBot 4.30+ 环境跑通 `tests/integration/` 后再单独发 `main` 的 `-beta.x` 版本，**不自动跟随 `xinglan` tag** | 候选规划（按版本里程碑择机评估） |
| **Phase R4** | M2 独立新内核 `inner_habitat_harness` 与长期实机稳定性数据积累 | 当前世界与生理/关系演进均落在本插件仓库 `astrbot_plugin_inner_habitat`（`xinglan` 分支）内，仓库中并不存在正在开发的 `inner_habitat_harness` 内核代码目录 | **M2 独立内核项目当前处于暂停状态**：不自动恢复 M2 新内核开发，外部世界拓展优先在本插件 `xinglan` 分支内演进；长期方向仅做跨平台（QQ 多端/多群规模）、跨月周期的实机稳定性与前缀缓存命中率、熔断率数据积累（依赖 `tests/integration/` 与 GM 遥测持续观测） | **暂停观察项**（M2 不自动恢复；数据积累长期持续） |

---

## 八、相关文档索引

- 运维部署、86 项配置全表、指令/工具速查与测试评测复现：[operations_manual.md](operations_manual.md)
- 外部世界与实用物品完整设计定稿：[world_expansion_and_utility_design.md](world_expansion_and_utility_design.md)
- 室内微气候与 Phase A 设计：[weather_and_indoor_climate_design.md](weather_and_indoor_climate_design.md)
- 统一物品/容器/合成设计：[unified_item_management_design.md](unified_item_management_design.md)
- GM 观测与顾问四阶段设计：[gm_observability_and_copilot_design.md](gm_observability_and_copilot_design.md)
- 物理合成、WebUI 2.0 与家感进阶方案：[physical_crafting_and_webui_redesign_plan.md](physical_crafting_and_webui_redesign_plan.md)、[home_advanced_upgrade_design.md](home_advanced_upgrade_design.md)
- 版本变更明细（已交付事实源之一）：[../CHANGELOG.md](../CHANGELOG.md)
- 历史版本快照（仅供追溯，不代表当前现状）：[architecture_v0.2.md](architecture_v0.2.md)、[dev_log_and_blockers.md](dev_log_and_blockers.md)、[evidence_and_literature_survey.md](evidence_and_literature_survey.md)

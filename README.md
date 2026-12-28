# astrbot_plugin_inner_habitat

<div align="center">

**面向 AstrBot `v4.30.2+` 的「内生情感与虚拟生活空间」复合功能插件**

![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.30.2-4e73df?style=flat-square)
![Version](https://img.shields.io/badge/version-0.29.0--alpha-22a06b?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Unit Tests](https://img.shields.io/badge/unit%20tests-481%20passing-22a06b?style=flat-square)
![Integration Tests](https://img.shields.io/badge/integration%20tests-10%20passing-4e73df?style=flat-square)

> **分支与版本规范**：
> - **`xinglan` 分支（`-alpha` 系列，当前 `v0.28.3-alpha`）**：面向自用定制环境的完整版，包含星澜专属海畔阁楼美术资产、16 张四时四季实景大背景、550W/MOSS 壁挂终端与深度插件生态耦合；
> - **`main` 分支（未来 `-beta.x` 系列）**：预留用于去定制化、零第三方 IP 资产、开箱即用可换皮的公共通用发行版。

</div>

---

## 项目自述：我们做了什么，以及没做什么

`astrbot_plugin_inner_habitat` 是为 **AstrBot `v4.30.2+`** 编写的一个实验性人格内生状态与虚拟生活空间框架（核心运行代码约 50,600 行 Python + 约 4,300 行互动箱庭前端 JS，另在 `requirements.txt` 声明图像渲染依赖 `Pillow`）。

我们试图回答一个具体的问题：**能不能不靠“好感度 0–100 数值表 + 定时整点群发问候”，让一个 AI 角色拥有持续的时间流、跨轮的情绪余韵与可自主打理的“房间”？**

### 我们实际做实了哪些工程设计
1. **零前缀缓存破坏的上下文注入**：不在 `system_prompt` 塞实时状态，而是通过 `TextPart(...).mark_as_temp()` 将极简状态作为临时块随请求挂出（`sys_len` 与 `sys_h` 经 `cache_diag` 实测恒定），避免击穿 DeepSeek / Gemini 等前段提示词缓存。
2. **CoT / 语境双轨捕捉与异步顺序提交**：在原生 `on_agent_begin` 锚定本轮切片起点、在 `on_llm_response` 抢在静默插件清空之前留存思考文本，再提取结构化摘要并做 **Digest-Only 落盘**（`判断摘要.jsonl` 只存显著锚点、三阶段 ToM 与 SHA1 摘要，不存完整裸思维链）；后台异步写入通过单调 `turn_seq` + SQLite CAS 事务拦截迟到乱序覆盖。
3. **对主模型零数字暴露的连续张力场与昼夜节律**：底层以标定后的双时间尺度（快场 1.0h / 慢场 36.0h + 二阶动量）保持持续性与正负张力共存，但**对主模型与人物档案零数字暴露情绪门槛**；可预测内感受负荷 $L_{\text{allo}}$ 与 Gross 4 策略选型只在日间期望对齐、消费空间物件或夜间耦合 `quiet_hours` 的「做梦认知重评循环」中随真实动作因果缓解，并在睡眠期安全联动 `LivingMemory` 做夜间整理。
4. **SSOT 与可毁重建的生活空间**：所有投喂、互动与物件冷热腐坏由 SQLite WAL 事件账本维护，目录内的 `GLANCE.md`、`桌面.md`、`人.json` 等均是可随时删掉重建的投影，而角色自己的 `EXTRA_PROMPT.md`、`skills/` 与日记完全归属 Agent 自主权。

### 我们坦诚交代的边界与局限
- **不是完整的学术算法复现**：三阶段因果 ToM、证据加权显著萃取与期望自由能选型借鉴了 *HitEmotion*、*AppraiSal* 与 *Caria & Pezzulo (2026)* 的结构思想，但**未在本地训练微调或求解连续微分方程**；底层已完成 81 组网格标定、4 组消融对照与可复现基准回放校验（v0.6.0 早期另有 72 轮历史日志回放快照；现支持 `--check` 跨机复现，见 [标定与消融报告](docs/calibration_and_ablation_report.md)），本质上仍是一套面向工程落地的**低维解析近似系统**。
- **强绑定 AstrBot `v4.30+` 架构**：依赖新版 `AgentWakeupEvent`、`ViewSpec`、`astrbot.api.web` 与 `TextPart.mark_as_temp()`；虽已完成纯净 Python 核心单测分离，但跨平台（除 `aiocqhttp` 外）与跨月长程运行仍需持续积累验证。
- **默认安全出厂配置**：从 `v0.7.0` 起默认清空私人身份与本地路径（`admin_qq=""`、`admin_umo=""`、`space_root=""`、`extraction_mode="significant_only"`），开箱即用不越权。

---

## 整体架构与模块化子系统树

<p align="center">
  <img src="docs/assets/system_architecture.svg" alt="InnerHabitat 分支子系统与模块化架构树" width="100%" />
</p>

> 完整模块化拆解、依赖约束与阶段路线图见 **[docs/subsystem_architecture_and_roadmap.md](docs/subsystem_architecture_and_roadmap.md)**。

```text
  用户消息 / 显式指令(/ %) / 自然语言动作解析 (L1 本地预筛 + L2 四否决)
                 │                                  │
                 ▼                                  ▼
   on_llm_request(5000)                  SpaceGM (独立工作区或 plugin_data/space)
   · 注入 temp TextPart                  · SQLite WAL + 时间线 SSOT
   · 不改 system_prompt (零毁缓存)        · 幂等投影: GLANCE/桌面/信箱/物件
                 │                                  ▲
                 ▼                                  │ 工具写回 / 消费
   AstrBot 原生 Runner + 11 项常驻空间/世界工具 ──────────────┘
                 │
   on_agent_begin(100) + on_llm_response(120) + on_agent_done(-100)
                 │
                 ▼
   双轨评估萃取器 (ThinkPart.think / 语境兜底) → 连续张力场 + 内感受异稳态
   → 单调 turn_seq CAS 原子提交 → Digest-Only 落盘 (内景/判断摘要.jsonl)
                 │
                 ▼
   异步昼夜时钟（耦合 quiet_hours 分群/管理员规则 + 夜间做梦重评与 LivingMemory 联动）
```

---

## 快速开始

### 1. 安装与部署
将仓库克隆或同步至 AstrBot 插件目录 `data/plugins/astrbot_plugin_inner_habitat`：

```bash
cd /path/to/AstrBot/data/plugins
git clone https://github.com/AcceleratorYue/astrbot_plugin_inner_habitat.git
```

安装后在 AstrBot WebUI「插件管理」重载或启用本插件（无额外第三方 pip 依赖）：
- **开箱安全默认**：首次启动默认将账本建在 `data/plugin_data/astrbot_plugin_inner_habitat/habitat.db`，空间目录建在 `.../space/`，管理员鉴权默认跟随宿主 `event.is_admin()`；若需启用 M3 跨端自主唤醒或映射外部工作区，请在插件配置页填写自己的 `space_root`、`admin_umo` 与 `bot_names`。

### 2. 常用指令与交互
- **双轨离线/掉线检测与时间连续性（`v0.14.0`）**：
  - **NapCat 协议端断连/QQ掉线检测**：每 30 秒结合 `aiocqhttp` 反向 WS 连接池、OneBot `get_status()` 与被动心跳/生命周期事件探测，带防抖确认；离线期间拦截自主环向 QQ 的无效发信并转存念头池，重连或收到入站消息瞬时解除；
  - **整机休眠连续性与认知盲区围栏**：通过 30s 存活心跳与停机双锚点识别 >3 分钟的整机停摆休眠（过滤热重载）；苏醒与重连后自动写入 `生活/离线与休眠记录.md` 并在 `Projector` 临时块注入严格认知边界（明确标注休眠起止时长，期间外界一切无从知晓，严禁编造幻觉），同时支持 7 天内回溯提问唤醒。
- **多维关系动力学与主观校准（`v0.15.0`）**：五阶关系（`初见 → 相识 → 熟人 → 挚友 → 偏爱`）与四维内部关系轴（熟稔/暖意/信赖/默契）驱动公私域表达权限、亲密玩笑缓冲、睡眠偏心调制与自主找人排序；支持免休眠罚的 48 小时后温和生疏衰减、冲突修复弧（`strained → repairing → steady`）及 WebUI / `/habitat relation` 主观校准。
- **GM 自维护遥测、造物工坊与 550W/MOSS 顾问终端（`v0.27.1-alpha` 全面升级）**：基于 `Context.tool_loop_agent()` 的 **12 工具** 隔离子智能体（新增 `gm_read_code_lines` 按行读完整函数源码、扩充 `gm_search_plugin_source` 上下文，杜绝只看单行 grep 脑补代码）；覆盖 v0.25 组件物品/批次溯源、药理 PK 与状态卡、光环残留、三层情绪基线/主导方向驻留的**零 Token 确定性硬探针**；去重 `gm_issues` 提案箱支持复发自动重开闭环；`gm_propose_action` 两阶段确认提案（前置参数可执行校验，支持多键 `config_patch`、`forge_component_item` 组件物品+配方造物工坊），确认应用前自动记录旧值快照并支持 **一键回滚（含回滚恢复 `baseline_mood`/主导方向等三层情绪字段）**；`gm_simulate_replay` 基于线上真实参数基线回放并支持三层情绪参数；`WorldCausalDirector` 识别新手作与新组件工坊产物、读 `item_provenance` 原送礼人与天气状态投递生活契机（v0.28 起再增 6 条世界零 Token 硬探针，提案类型扩展至 8 类，钱包提案回滚走账本反向冲正）。
- **真实世界物性容器、分物质代谢与沙盒合成 2.0（`v0.17.0–v0.18.0`）**：SQLite `item_catalog`（预置 25+ 常见食物/饮品/酒品/原料 + 未知物品 GM 一次性推理入库）、严禁毒品/槟榔/香烟烟草、特例支持酒品微醺/醉意、`inedible` 趣味恶搞小物，以及咖啡因/茶氨酸/酒精/糖/辛辣/温热/冰凉差异化半衰期代谢耦合 `BiorhythmEngine`；仿《饥荒》烹饪锅 `culinary_values` 属性继承与 2~4 槽位自由混搭翻车机制。
- **四季昼夜与 Open-Meteo 双模气候引擎（`v0.19.0`）**：默认运行零联网纯函数四季昼夜温差模拟，填入 `weather_city` 自动同步 Open-Meteo 免 Key 实时天气与日出日落，联动小屋光影、寒凉防冻换装与 `Projector`。
- **液态玻璃互动箱庭 WebUI 3.0 与群友图解说明书（`v0.21.0–v0.21.2`）**：高精四时（清晨/白日/黄昏/夜间）海畔阁楼实景箱庭，支持滚轮/触控板缩放拖拽、季节天气粒子、Q 版双形态星澜贴纸跨区走位与持久化摸头冷却、`550W/MOSS` 壁挂摄像头与实物热点/抽屉直连后端交互（该版本时为早期形态，当前已扩展为 10 个室内 `data-obj` 热点、三画布切换、7 个世界抽屉页签与 74 个动作，详见上方 v0.28.0-alpha 条目）；群内支持 **`%互动说明` / `/habitat guide`** 一键发出星澜口吻图文说明书卡片。
- **管理指令**：`/habitat status`、`/habitat mood`、`/habitat bio`、`/habitat presence [status|probe|ack|sim_sleep]`、`/habitat blacklist [list|add|remove]`、`/habitat relation [view|pin|label|calm]`、`/habitat gm [patrol|issues|report|ask|proposals|apply|dismiss|rollback]`、`/habitat browse [full]`、`/habitat world [status|go|home|money|allowance|give|events|portal|trip]`（支持在 QQ 直接问 GM、查看/批/忽略/回滚提案）、`/habitat home`、`/habitat wardrobe [list|sync|change|photo]`、`/habitat craft [list|ingredients|make|render]`、`/habitat game [rules|gomoku|reversi|blackjack]`、`/habitat supply [list|preset|run|toggle|remove]`、`/habitat glance`、`/habitat rebuild`、`/habitat ab on|off`、`/habitat auto on|off`、`/habitat wake`、`/habitat dream`、`/habitat quiet [群号]`、`/habitat guide`（面向群友公开）、`/mail_item <JSON>`
- **自主生活刷群与私聊未读浏览（`v0.27.1-alpha`）**：自主生活环每次唤醒前通过只读归档库（`mode=ro`）或内景高优先级被动缓存，按增量游标读取各活跃群上次看后的新消息，图片/表情包按时间顺序原位保留 `[图片 #Px]` 与多图序号锚点（图文混排与 `[引用]` 不脱节），主模型支持视觉时自动附上精选原图并可在自主回合调用 `view_chat_images` 按需查看其它真实图片；自动标出「提到你/@你」、发言者关系阶段与 `[你刚才在群里说的]`；私聊最后未回复留言单独列「私聊未读待办」（3 分钟宽限期防误标正在回复的消息）；黑名单群严格过滤、静默群标注只可看不宜主动发话。不新增任何前置 LLM 调用，由星澜本体自行决定看完安静结束或调用 `send_message_to_user` 接话；管理员可用 `/habitat browse [full]` 只读预览实际素材（不推进游标、0 LLM），用 `/habitat world` 管理小镇与世界运行。
- **星湾小镇与次元传送门世界拓展、实用物品体系（`v0.28.0-alpha`）**：三层世界（海畔阁楼室内 ↔ 星湾小镇聚落 ↔ 次元传送门真实地理世界）。第四类可实用物品 `utility`（雨伞/保温杯/暖手宝/手电/水壶/鱼竿/野餐垫/望远镜等 14 类）用 `space_interact(action="use")` 主动使用，走耐久/次数与非胃体感状态卡，绝不误食；小镇 8 场所可种菜收菜、浇水、采集（手电筒夜间解锁稀有物）、钓鱼、逛 6 家商店，每天领默认 120 星贝零花钱并卖自制食品/手作/奇物换钱（自买自吃绝不刷赠礼好感）；8 位小镇居民有独立关系与本地模板对话，每日小镇简报与 22 种世界小事件默认全本地模板运行（0 额外模型调用）。次元传送门默认接免费免 Key OSM 地图栈（Nominatim/Overpass/Open-Meteo/维基百科，含离线地标兜底）带她去真实城市，用当地真实天气、吃当地小吃、买纪念品带回窗台、亲手写旅行手账。WebUI 同步新增位置与钱包胶囊、小镇 SVG 地图与传送门画布视图及 7 个世界抽屉页签。详见 `docs/world_expansion_and_utility_design.md`。
- **自我边界与反击能力升级（`v0.28.2-alpha`）**：保留温和善意底色不变，补齐对冒犯/纠缠的边界与止损能力——关系引擎新增反感/边界压力轴 `boundary_strain`（越界与多次冒犯累积、扣好感信任并记入印象、20 小时半衰期自然淡忘；`strained` 删除「语气收着等台阶」并按责任方向区分，防旧「延续互怼」stance 对冲），评估器去善意偏置区分单向欺凌与双向互损；新增**全方位冷静屏蔽**（工具 `inner_thought_manage` 的 `cooldown_user/resume_user/list_cooldown`、管理员命令 `/habitat avoid|unavoid`：群聊/私聊入站、刷群新消息、私聊未读、自主外发同步隔离，0 模型 token，到期自动解除，管理员 100% 豁免），`space_interact` 回执包装防念系统 ID。
- **稳定性与体验维护包（`v0.28.1-alpha`）**：① 自主刷群防重复回复与防翻旧账——发言位置对齐游标，已回复或已聊过冷话题不再当「新消息」催回，上下文旧 `@` 去标签、`chat_browse_reply_window_minutes` 控制新鲜接话窗口（实测历史回放已回复混入由 38.5% 降至 0.6%）；② WebUI 顶栏改为两行结构化布局，视图切换器收进顶栏第二行、副标题单行省略带完整悬停提示，抽屉与提示气泡动态避让顶栏下缘；③ 单元测试使用 `tests/unit/__init__.py` 完整纯 Python 宿主桩彻底隔离真实 AstrBot（`scripts/run_tests.py` 统一入口），标定消融与生物钟脚本支持 `--check` 跨机可复现校验。
- **主动工具集（11 项）**：`space_interact`（含 `use` 实用物品）、`world_explore`（外出小镇/次元门真实旅行/采集垂钓/NPC 对话/写旅行手记）、`world_market`（种植菜畦/逛店买卖/出售寄卖/小钱包账本）、`home_action`、`wardrobe_action`、`take_wardrobe_photo`（当前穿搭自拍/生活近照专用，外景自动带当地背景）、`craft_item`、`play_board_game`、`space_write_trace`、`inner_thought_manage`、`recall_peer_context`
- **日常互动指令**：`%互动说明` / `%星澜说明书` / `%怎么玩`（发送星澜图文互动说明书）、`%喂 <物品>`、`%递 <物品>`、`%送 <礼物/摆件>`、`%摸头`、`%用 <实用物品>`、`%去哪了`（公开位置查询）、`%囤 [份数] <物品>`、`%囤原料 [份数] <物品>`、`%仓库`、`%图鉴`、`%垃圾桶`、`%开窗`/`%关窗`/`%透气`、`%空调 [自动|制热|制冷|关闭] [温度]`、`%五子棋 [角色|普通|进阶|大师|摆擂|应战|状态|提示|重开]`、`%下棋 [坐标|提示|状态]`、`%黑白棋 [角色|摆擂|应战|坐标|提示|状态|重开]`、`%21点 [单挑|多人|抽庄|上桌|发牌|要牌|停牌|开牌|状态|提示|重开]`、`%棋牌状态`、`%棋牌历史`、`%游戏规则`、`%送信 <内容>`、`%空间`、`%寄 <JSON>`
- **自然语言互动**：在私聊中直接表达，或在群聊中 `@机器人` / 呼唤配置的 `bot_names` 描述投喂、放桌、摸头等具体动作（例如 `@星澜 给你端来一碗热白饭，放桌上啦`），或直接发食物/摸头表情包。
- **WebUI 控制台**：在 AstrBot WebUI 插件扩展页打开「**星澜内景与空间台**」（全屏液态玻璃海畔箱庭 + 室内热点与小镇/传送门三画布切换 + 7 个世界页签）。

---

## 生物钟联动与外部伴随插件兼容说明

| 外部伴随插件 | 联动契约与职责 | 未安装时的兜底 |
|---|---|---|
| **`astrbot_plugin_quiet_hours`** | 同步分群/用户/节假日与管理员宵禁规则 | 回退按内置 `sleep_start_hour`..`sleep_end_hour` 判定 |
| **`astrbot_plugin_livingmemory`** | 深睡做梦整理夜间调用，检索严格 `mode=ro` 隔离 | 跳过外部记忆库读写，仅执行内置做梦归档 |
| **`astrbot_plugin_image_generation`** | 衣柜底模/穿搭同步与穿搭自拍生成 | 跳过外部生图，纯文本穿搭正常生效 |
| **`astrbot_plugin_attention_gate`** | 在 `on_message@10` 读取 `_habitat_threshold_offset`（钳位 `[-0.30, +1.80]`，下限 `0.60`）与 `_habitat_biorhythm_phase` 动态调幅主动插话阈值 | 本地 `sleep_behavior_mode` 控管睡眠打扰 |
| **`astrbot_plugin_reply_budget`** | 在 `on_llm_request` 读取 `_habitat_budget_scale` 与 `_habitat_sleep_silence_nudge` 缩放 `casual`/`direct` 篇幅（`task` 任务豁免） | `Projector` 说话节奏自然语言提示 |
| **`astrbot_plugin_suanle_bushuo`** | 读取 `_habitat_sleep_silence_nudge`（`strong`/`mild`）与 `_habitat_sleep_silence_reason`，非 `must_reply` 时引导 `keep_silent` | `deep_rest_gate` 睡中直接本地挂起非紧急闲聊 |

---

## 仓库目录结构

```text
astrbot_plugin_inner_habitat/
├── main.py                      # Star 生命周期、事件钩子、LLM 工具与管理指令入口
├── metadata.yaml                # 插件元数据与 AstrBot 4.30+ views 声明
├── _conf_schema.json            # WebUI 配置项 Schema（84 键，零私人配置出厂默认，仅暴露真实生效配置）
├── service_compat.py            # 插件间服务契约兼容层（AstrBot 4.30.4+ requires_services 降级适配）
├── service_protocol.py          # 跨插件 HabitatStateService 接口契约定义
├── core/
│   ├── models.py             # 数据契约（SpaceEvent / TurnEvidence / AppraisalResult / DynamicsParams）
│   ├── config_utils.py       # 配置读取与 functional_provider_id 启动自检回退
│   ├── memory_field.py       # SQLite WAL SSOT、CAS 顺序提交、会话分寸隔离与关系物证
│   ├── space_gm.py           # 空间因果结算、时间线追加与幂等衍生投影重建
│   ├── projector.py          # 去数值暴露体感渲染（含 mention_policy 控制）与 temp TextPart 注入
│   ├── cot_extractor.py      # 本轮切片提取、三阶段因果 ToM 与证据加权显著萃取器
│   ├── affect_engine.py      # 双尺度张力动力学、内感受负荷 L_allo、EFE 四策略调节与做梦重评缓解
│   ├── quiet_resolver.py     # 精准对齐 astrbot_plugin_quiet_hours 的分群/分用户/管理员静默门控
│   ├── circadian.py          # 昼夜生物钟耦合、夜间做梦整理、日记归档与 LivingMemory 夜间联动
│   ├── biorhythm.py          # Borbély 双过程 (S/C/W) + 社交电量与躯体调制核（v0.9.0）
│   ├── home_space.py         # 五角落家感居家拓扑、动态天气光影、摆件溯源与整洁度引擎（v0.10.0）
│   ├── multimodal_interaction.py # 图片/表情包/QQ商城表情多模态空间互动（Tier 0 + VLM）（v0.10.0）
│   ├── supply_scheduler.py   # 多份茶水角补货、每日/周期/低生理兜底定时补给引擎（v0.10.0）
│   ├── wardrobe.py           # 衣柜穿搭预设、生物钟换装与 astrbot_plugin_image_generation 联动（v0.11.0）
│   ├── crafting.py           # 原料储物箱、具名配方+标签自由合成工坊与成品效果图渲染（v0.12.0）
│   ├── game_corner.py        # 互动游戏角：五子棋/黑白棋/21点权威状态机、Pillow绘盘与明文规则（v0.13.0）
│   ├── continuity_monitor.py # NapCat 协议端离线探测、整机休眠双锚点与认知盲区围栏（v0.14.0）
│   ├── relationship_engine.py # 五阶多维关系动力学、免休眠衰减、修复弧与主观校准（v0.15.0）
│   ├── item_catalog.py       # GM 物性辞典、违禁品拦截与分物质药代动力学代谢引擎（v0.17.0）
│   ├── weather_engine.py     # 季节昼夜纯函数模拟与 Open-Meteo 免 Key 双模气候引擎（v0.19.0）
│   ├── gm_sandbox.py         # What-If 真实参数回放沙盒与升级世界因果导演（含原送礼人/新工坊溯源，v0.26.0）
│   ├── gm_observer.py        # GM 零Token全系统硬探针（组件溯源/光环/PK/三层情绪）、Issue 复验闭环与观察日志
│   ├── gm_advisor.py         # 基于 Context.tool_loop_agent 的 12 工具 GM 顾问、源码精读与受控造物/回滚提案子智能体
│   ├── nl_interaction.py     # 平台身份锚定、引用剥离、L1/L2 自然语言解析、违禁品拦截与冷却限流
│   ├── autonomous_loop.py    # 隔离 autonomous_cid 管理、background_task 唤醒与防洪保护
│   ├── boundary_cooldown.py  # 全方位冷静屏蔽名单（0 Token 隔离、管理员豁免）
│   ├── chat_browse.py        # 自主刷群浏览与图像保真（归档/内置被动缓存、增量游标、#P 锚点与按需看图工具）
│   ├── flavor_model.py       # 风味 / 面点 / 酿酒 / 调酒纯计算模型（纯 Python，零网络、零 LLM、零外部依赖）
│   ├── geo_travel.py         # 次元传送门免费 OSM 地理栈（Nominatim/Overpass/Open-Meteo/维基百科、缓存节流与 18 离线地标）
│   ├── item_bridge.py        # 组件物品桥接（物化 stack_json、FIFO item_provenance、Curios/光环/repair 与 GM 造物工坊）
│   ├── item_components.py    # MC Data Components 核心模型（ItemStack 物化、48 内置组件校验、stack_hash 与不可变更新）
│   ├── item_equip.py         # 纯 Python 穿戴（Curios 模式）与展示槽光环聚合模块（零网络、零 LLM、零 astrbot 依赖）
│   ├── item_recipes.py       # MC 1.20.5+ / 1.21 Data Components 纯 Python 配方引擎（纯 Python 配方与标签匹配）
│   ├── storage_engine.py     # 多容器存储引擎（桌面/冰箱/原料箱/次元仓库/信箱/垃圾桶与随身包治理）
│   ├── utility_items.py      # 第四类实用物品 utility（14 类内置目录与 `use` 非胃耐久/次数结算）
│   ├── world_engine.py       # 外部世界引擎（三层空间状态机、移动倒计时、菜畦种植、6 店星贝经济、本地简报与世界事件）
│   ├── world_farm_shop.py    # 小镇作物/货架/采集池/世界小事件与风物池的本地模板数据与估价纯函数
│   ├── world_npc_dialog.py   # 8 位小镇 NPC 本地模板对话引擎（多意图/关系档/防复读队列与独立关系结算）
│   ├── world_trip.py         # 真实地理旅行实例、周边 POI、29 城特色小吃与纪念品、双天气隔离与旅行手账
├── assets/
│   └── xinglan_guide_card.png   # 预渲染星澜口吻群友互动说明书长图（%互动说明 / /habitat guide）
├── data/
│   └── item_components/             # 内置 MC 组件化数据包（8 个物品定义 JSON 共 328 个物品、106 条配方、标签与槽位配置）
├── tools/
│   ├── habitat_tools.py             # 11 项常驻 LLM 工具的 SpaceToolsService 业务门面
│   └── build_food_component_pack.py # 组件物品与配方数据包离线确定性生成脚本
├── plugin_api/
│   └── web_api.py                   # 控制台后端接口（74 个 execute_action 动作 + 8 个只读 GET 路由，parity 测试锁定）
├── scripts/
│   ├── run_tests.py                 # 规范测试入口（unit 纯桩隔离运行 / integration 真实宿主 / --count-only 计数）
│   ├── eval_calibration_ablation.py # 81 组参数网格标定、四组消融与可复现基准回放评测脚本（支持 --check）
│   └── eval_biorhythm.py            # 48h 双过程生物钟曲线仿真与基线分布评测脚本（支持 --check）
├── views/
│   └── habitatConsole/          # AstrBot 4.30+ WebUI 3.0（液态玻璃海畔箱庭 / charts.js / 四时美术资产）
├── docs/                        # 完整设计、证据、运维手册、标定消融报告与实测留档
└── tests/
    ├── unit/                    # 纯标准库单元测试（488 项，内置完整宿主桩，零真实 AstrBot 依赖）
    └── integration/             # 宿主 SDK 联合集成测试（11 项，需 AstrBot >=4.30 真实环境）
```

---

## 文档导航（完整证据链与运行手册）

- **完整运行与运维手册**：[docs/operations_manual.md](docs/operations_manual.md)（部署、配置表、指令/工具速查、WebUI 使用、排障与回滚）
- **模块化子系统架构与演进路线图**：[docs/subsystem_architecture_and_roadmap.md](docs/subsystem_architecture_and_roadmap.md)（`S0`–`S9` 十个子系统完整模块归属、跨域依赖约束、已落地里程碑复盘与后续演进路线及架构树）
- **外部气象感知 × 室内微气候调控耦合方案**：[docs/weather_and_indoor_climate_design.md](docs/weather_and_indoor_climate_design.md)（室外湿度/云量 + 室内 HVAC/窗控 RC 热平衡 + 服装热阻 `clo` 联动）
- **统一物品、合成、食物、挂件与图鉴管理系统方案**：[docs/unified_item_management_design.md](docs/unified_item_management_design.md)（五分域入库防刷 + 堆叠配额治理 + 挂件加成 + `item_codex` 图鉴）
- **仿生物钟与多维体感调研及设计方案**：[docs/biorhythm_survey_and_design.md](docs/biorhythm_survey_and_design.md)（Borbély 双过程/TPMA 理论基线、24h 实机作息采样与四插件耦合设计）
- **家感虚拟生活空间升级方案（v0.10.0）**：[docs/home_living_space_survey_and_design.md](docs/home_living_space_survey_and_design.md)（MOOLLM/Sims/Unpacking/Spirit City 调研、5 角落居家拓扑、多份茶水角、定时补给与图片互动设计）
- **进阶升级规划（衣柜生图 × 合成工坊 × Pillow 游戏角）**：[docs/home_advanced_upgrade_design.md](docs/home_advanced_upgrade_design.md)（WebUI 整合、衣柜换装联动、原料合成与效果图分享、实时棋盘渲染方案）
- **参数标定、对照实验与消融评测报告**：[docs/calibration_and_ablation_report.md](docs/calibration_and_ablation_report.md)（81 组网格寻优与并列最高分口径、4 组消融对照、当前代码重测同步指标、120 轮内置确定性基准回放与 `--check` 可复现验证；v0.6.0 早期 72 轮数据作历史留档标注）
- **关系动力学调研与设计方案**：[docs/relationship_dynamics_survey_and_design.md](docs/relationship_dynamics_survey_and_design.md)（五阶关系、四维关系轴与冲突修复弧设计）
- **GM 观测与 550W/MOSS 顾问终端设计方案**：[docs/gm_observability_and_copilot_design.md](docs/gm_observability_and_copilot_design.md)（GM 观测巡检与提案机制演进设计）
- **星海湾世界拓展与实用物品体系完整设计稿（`v0.28.0-alpha`）**：[docs/world_expansion_and_utility_design.md](docs/world_expansion_and_utility_design.md)（三层空间、实用物品 `use`、小镇种植/商店/星贝经济、NPC 本地模板、免费 OSM 次元传送门与 WebUI 世界页签定稿设计及实施验收记录）
- **插件架构设计方案（v0.2 复核定稿 · 历史立项快照）**：[docs/architecture_v0.2.md](docs/architecture_v0.2.md)（早期立项基线留档，非当前最新模块状态；当前架构请见上方子系统架构文档）
- **开源项目、学术文献与实机运行时证据库**：[docs/evidence_and_literature_survey.md](docs/evidence_and_literature_survey.md)
- **开发实录、真实阻碍与实测数据留档**：[docs/dev_log_and_blockers.md](docs/dev_log_and_blockers.md)
- **版本更新日志**：[CHANGELOG.md](CHANGELOG.md)

---

## 测试与验证

仓库将**纯标准库单元测试**与**宿主 SDK 集成测试**严格分离，推荐统一使用仓库自带的规范测试入口 `scripts/run_tests.py`：

- **单元测试（`tests/unit/`）**：由 `tests/unit/__init__.py` 提供完整的纯 Python AstrBot 宿主桩（装饰器、`Star`/`StarTools`、`ProviderRequest`、唤醒值对象等），并阻断真实 `astrbot` 包查找，因此**不需要安装 AstrBot** 即可运行；测试后自动断言无任何真实宿主 `astrbot.core.*` 内部模块混入，且全程禁止非回环网络连接。图像渲染相关用例在未安装 `Pillow` 的纯裸 Python 环境会自动跳过（安装 `requirements.txt` 的 `Pillow` 后全量执行）。
  **注意**：若绕过 `scripts/run_tests.py` 直接用 `unittest` 命令，必须加 **`-t .`**（指定 `top_level_dir` 为仓库根）让 unittest 先导入 `tests.unit` 包执行 `__init__.py` 装桩；不带 `-t .` 的 `python -m unittest discover -s tests/unit` 会跳过桩文件，或测试文件提前把真实宿主塞进 `sys.modules` 从而绕过桩。
- **集成测试（`tests/integration/`）**：直接依赖真实 AstrBot `>=4.30` SDK（`PluginServiceRegistry`、`ToolSet`、`CommandFilter` 等），必须在装有 AstrBot 的 Python 环境运行。

```bash
# 1. 离线单元测试（481 项；纯标准库宿主桩运行，零真实 AstrBot 依赖）
python scripts/run_tests.py unit
# 手动用 unittest 的等价正确写法（必须带 -t .）：
# python -m unittest discover -s tests/unit -t . -p "test_*.py"

# 2. 宿主 SDK 集成测试（11 项；需 AstrBot >=4.30 环境 Python）
python scripts/run_tests.py integration --python <AstrBot环境python路径>
# 可选 --plugins-dir <AstrBot插件目录> 指定伴随插件用于联动冒烟测试（缺省找不到时该项跳过）

# 一次跑完单测 + 集成：
python scripts/run_tests.py all --python <AstrBot环境python路径>
# 只查看两侧测试数量（不执行测试）：
python scripts/run_tests.py --count-only

# 3. 标定、消融与生物钟可复现评测（纯本地计算，零模型 API、零外网）
# 直接运行会按确定性基准重算并刷新对应 docs/*.json；--check 只读比对归档是否一致（不一致退出码 1，不写文件）
python scripts/eval_calibration_ablation.py
python scripts/eval_calibration_ablation.py --check
python scripts/eval_biorhythm.py
python scripts/eval_biorhythm.py --check
# 如需用本机真实评估日志或群消息间隔做附加回放，显式传入路径（默认只打印结果、不覆盖仓库基准 JSON）：
# python scripts/eval_calibration_ablation.py --digests <判断摘要.jsonl路径> --qq-journal <journal.jsonl路径>
```

---

## v0.25.3-alpha 组件与食物扩展说明（仅自用 `xinglan` 分支）

> 说明：以下小节记录该特性的组件模型与用法背景；该物品组件与扩展药理食物体系现已默认全自动运行，早期的手动灰测面板已在后续版本移除。

本版在自用分支灰测 **Minecraft 1.20.5+ / 1.21 Data Components 风格物品系统**（通用 `main` 分支暂不包含）：

- **数据模型**：`ItemStack(item_id, count, patch)` + `ItemDefinition.default_components` 稀疏合并解析（`patch` 中 `None` 表示移除组件），组件不可变更新（`frozen` dataclass + `with_component` / `without_component` / `split` / `merge` 全部返回新对象）。内置 **48 个 `ihh:*` 核心组件**（另支持经校验注册的扩展组件如 `ihh:utility`），通过映射表兼容 `mc:*` 与 `minecraft:*` 命名空间（如 `mc:food`、`minecraft:food` → `ihh:food`）。
- **物化防漂移**：物品入库前一律 `materialize()` 把全量解析组件快照写进 `items_state.stack_json`；热重载修改默认配方或默认组件后，老物品的组件快照与 `stack_hash` **绝不漂移**。
- **堆叠与溯源分离**：合并键严格为 `(item_id, stack_hash)`——自定义名称（`custom_name`）、风味手账/赠言（`lore`）、附魔（`enchantments`）、药理载荷（`pharma`）不同绝不误合并。送礼者、赠送时间**绝不写进组件**（保留字段硬拦截），改存 **`item_provenance` 批次表按 `(received_at, prov_id)` FIFO 结算**：合并堆叠被吃掉时按最早送礼批次先扣减并给对应原送礼人计一次心意（仍受日/周赠礼上限约束，管理员不豁免）；原先的 ` / +名字` 字符串拼接已彻底移除。
- **穿戴（Curios 模式）**：统一走 `equippable.slot`——`wardrobe:` 前缀走**衣橱叠穿层**（管 `clo` 保暖、防水 `waterproof` 与 `exclusive_group` 叠穿互斥），裸标识符（`hairpin` 发卡、`necklace` 项链、`thigh_ring` 腿环、`whale_tail` 鲸尾装饰等 10 种槽，支持 `size` 多格与 `size` 对应数量的 `cosmetic` **美容位**）走 **Curios 饰品槽**。衣橱与饰品**互不排斥**，美容位纯外观（不加功能属性/保暖），穿戴只移动 `stack_uid` 引用与状态（**零物品复制**）。叠穿保暖与饰物点缀同步桥接状态卡系统。
- **展示槽光环与摆放**：`mood_aura` 组件只在物品**正式摆入展示槽（`placed_slot` 非空且未收进仓库/冰箱）**时开启，**同 `group` 取 strength 最大者**不无限叠加；收进仓库或垃圾桶立即关闭。光环通过 `direct_apply` 状态卡直接桥接现有状态评估系统。
- **回收站与配方数据包**：回收站（垃圾桶撤回缓冲）保存完整物化组件栈 JSON，撤销恢复不丢自定义名/附魔/耐久/药理载荷；配方改为数据包 JSON（`data/item_components/recipes/`），支持 **`shapeless` / `special` / `smithing_transform`** 三类（兼容 `minecraft:crafting_shapeless` 等标准 MC `type` 写法），原料用物品标签（如 `food:sweet`、`food:tonic`、`food:yeast`）匹配；支持厨具耐久损耗与损坏、smithing 继承自定义名/附魔与耐久比例、`repair` 修理。`special` 内置经典烹饪（六维风味与火候美拉德）、面点烘焙（死面/烫面/发面/酒曲酵母）、果酒/啤酒/黄酒/烈酒发酵截停与吧台鸡尾酒调配（**酒饮 ABV 按份量折算纯酒精 mL 直接进入现有 PK 酒精双室代谢与微醺/宿醉系统**）。
- **食物与家居内容扩展**：内置 JSON 数据包提供 **328 个**组件化物品定义（食材药材、中式菜肴与药膳汤糖水、中西面点烘焙、自酿果酒/精酿/米酒与鸡尾酒、Curios 饰品、衣橱叠穿衣物、展示槽光环家具、厨具工具）与 **106 条**配方（`tools/build_food_component_pack.py` 可离线确定性重新生成）。

### 怎么灰测
1. **对话工具（0 额外工具数，复用现有工具）**：
   - `craft_item`：`action=list_pack` 查组件配方包（`recipe_id` 可传关键词），`action=craft_pack` 按 `recipe_id` 合成，支持可选 `custom_name`（自定义菜名/物品名组件）与 `custom_lore`（赠言手账 lore 组件）和 `craft_times`。
   - `space_interact`：新增 `action=equip`（`target_surface` 填槽名 `hairpin`/`necklace`/`wardrobe:outer`，加 `:cosmetic` 进美容位）、`unequip`（脱下）、`display`（`target_surface` 填 `shelf`/`windowsill`/`desk` 或 `display:shelf_0` 正式摆上展示槽）。原有 `place` 仍是普通摆放（不开光环），`store`/`move_vault`/`store_pantry` 收进仓库自动关光环。
2. **日常自动运行**：无需手动操作面板，投喂、合并、食用、光环与溯源都在日常空间管道中自动结算；角色也可在对话或自主回合中通过上述工具自主使用扩展配方与穿戴/展示动作。

### 参考与致谢
- 物品组件、堆叠合并与 `smithing_transform` / `shapeless` 数据包格式参考 **Minecraft Java 1.20.5+ / 1.21 Data Components** 与 **Curios API**（槽位 `size` 与 cosmetic 美容位模式）。
- 食物、六维风味、药膳调料、面点工艺与酒曲酵母、酿酒与鸡尾酒的内容灵感与部分静态数值参考自 **《喵喵乐事》(agy-kitchen)**、**《麦香乐事》(agy-wheat)**、**《狄奥尼索斯乐事》(agy-dionysus)**，原作者：**洛烟晚和他的猫猫 Gemini**。本项目将其风味/发酵/面点算法用 Python 独立重写为组件化数据模型与数据包，未打包其 UI/SVG/二进制资产。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

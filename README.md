# astrbot_plugin_inner_habitat

<div align="center">

**面向 AstrBot `v4.30.2+` 的「内生情感与虚拟生活空间」复合功能插件**

![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.30.2-4e73df?style=flat-square)
![Version](https://img.shields.io/badge/version-0.23.1--beta.2-22a06b?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Unit Tests](https://img.shields.io/badge/unit%20tests-114%20passing-22a06b?style=flat-square)
![Integration Tests](https://img.shields.io/badge/integration%20tests-6%20passing-4e73df?style=flat-square)

> **公开发行分支说明（`main` vs `xinglan`）**：
> - **`main` 分支（当前 `v0.23.1-beta.2`，公开通用发行版）**：面向任意 **原版 AstrBot v4.30.2+** 用户开箱即用！全量支持 **外部气象 × 室内微气候（HVAC/窗控/雨露/热舒适）**、**MC 风格统一物品解析/6 容器储物/次元仓库/永久图鉴**、**双室药代动力学（PK）× MC 状态效果体系（PD）**，内置 **零依赖原生 WebGL 3D 沙盒/箱庭控制台**（含室外街景、鲜明四季、天穹日月星、软边缘体积云、严格室外雨雪与 10 处交互家具锚点）；零硬编码角色名/私人外观、零内置 SVG 房间贴图、严格遵守 AstrBot 插件市场审查规范；
> - **`xinglan` 分支（`-alpha` 系列）**：作者自用私人定制分支。

</div>

---

## 项目自述：我们做了什么，以及没做什么

`astrbot_plugin_inner_habitat` 是为 **AstrBot `v4.30.2+`** 编写的一个人格内生状态与虚拟生活空间插件（`requirements.txt` 仅声明 `Pillow>=10.0.0` 用于棋盘绘图与动态互动说明书海报，开箱即用）。

我们试图回答一个具体的问题：**能不能不靠“好感度 0–100 数值表 + 定时整点群发问候”，让一个 AI 角色拥有持续的时间流、跨轮的情绪余韵与可自主打理的“房间”？**

### 我们实际做实了哪些工程设计
1. **零前缀缓存破坏的上下文注入**：不在 `system_prompt` 塞实时状态，而是通过 `TextPart(...).mark_as_temp()` 将极简状态作为临时块随请求挂出（`sys_len` 与 `sys_h` 经 `cache_diag` 实测恒定），避免击穿 DeepSeek / Gemini 等前段提示词缓存。
2. **CoT / 语境双轨捕捉与异步顺序提交**：在原生 `on_agent_begin` 锚定本轮切片起点、在 `on_llm_response` 抢在静默插件清空之前留存思考文本，再提取结构化摘要并做 **Digest-Only 落盘**（`判断摘要.jsonl` 只存显著锚点、三阶段 ToM 与 SHA1 摘要，不存完整裸思维链）；后台异步写入通过单调 `turn_seq` + SQLite CAS 事务拦截迟到乱序覆盖。
3. **对主模型零数字暴露的连续张力场与昼夜节律**：底层以标定后的双时间尺度（快场 1.0h / 慢场 36.0h + 二阶动量）保持持续性与正负张力共存，但**对主模型与人物档案零数字暴露情绪门槛**；可预测内感受负荷 $L_{\text{allo}}$ 与 Gross 4 策略选型只在日间期望对齐、消费空间物件或夜间耦合 `quiet_hours` 的「做梦认知重评循环」中随真实动作因果缓解，并在睡眠期安全联动 `LivingMemory` 做夜间整理。
4. **SSOT 与可毁重建的生活空间**：所有投喂、互动与物件冷热腐坏由 SQLite WAL 事件账本维护，目录内的 `GLANCE.md`、`桌面.md`、`人.json` 等均是可随时删掉重建的投影，而角色自己的 `EXTRA_PROMPT.md`、`skills/` 与日记完全归属 Agent 自主权。

### 我们坦诚交代的边界与局限
- **不是完整的学术算法复现**：三阶段因果 ToM、证据加权显著萃取与期望自由能选型借鉴了 *HitEmotion*、*AppraiSal* 与 *Caria & Pezzulo (2026)* 的结构思想，但**未在本地训练微调或求解连续微分方程**；底层虽已完成 81 组网格标定、4 组消融对照及 72 轮真实日志回放（见 [标定与消融报告](docs/calibration_and_ablation_report.md)），本质上仍是一套面向工程落地的**低维解析近似系统**。
- **强绑定 AstrBot `v4.30+` 架构**：依赖新版 `AgentWakeupEvent`、`ViewSpec`、`astrbot.api.web` 与 `TextPart.mark_as_temp()`；已完成纯净 Python 核心单测分离及主流消息适配器（OneBot/`aiocqhttp`、Telegram、Discord、飞书、钉钉、企微、Satori、KOOK、Slack、WebChat 等）连通/组件适配，跨月长程多端运行仍持续积累验证。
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
   AstrBot 原生 Runner + 9 项自主工具 ──────────────┘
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

安装后在 AstrBot WebUI「插件管理」重载或启用本插件（仅依赖 `requirements.txt` 中的 `Pillow>=10.0.0`）：
- **开箱安全默认**：首次启动自动读取宿主 `PersonaManager` 默认人格名，将账本建在 `data/plugin_data/astrbot_plugin_inner_habitat/habitat.db`，空间目录建在 `.../space/`，管理员鉴权默认跟随宿主 `event.is_admin()`；支持在插件配置页覆盖 `persona_name`、`world_name`、`theme_id`、`space_root` 与 `admin_umo`。

### 2. 核心系统与常用指令
- **外部气象 × 室内微气候（HVAC / 窗控）× 沙盒体感耦合**：
  - 默认运行零联网纯函数四季昼夜温差/湿度/云量模拟，填入 `weather_city` 后自动通过异步 `aiohttp` 同步 Open-Meteo 免 Key 实时气象与日出日落（区分 `partly_cloudy` 多云与 `cloudy` 阴天，15 分钟自动节流，支持 WebUI 手动即时同步）；
  - 室内搭载一阶 RC 热力学与湿度平衡模型：支持 `auto / heat / cool / off` 空调控温（`16~30°C`）与 `closed / cracked_vent / open` 三档窗扇调控；实时计算雨露湿气积聚/烘干、穿堂风告警、冷热饮食体核偏移、服装 `thermal_clo` 保暖换衣联动，以及室温×容器腐坏倍率。
- **沙盒化统一物品、6 容器储物、合成与永久图鉴**：
  - 统一 `ItemResolver`（MC 式 `namespace:id` 与 `#tags`），支持违禁品/爆炸物拦截与基于 `PersonaProfile` 的角色自名防递归投喂；
  - 落地 6 大容器（客厅桌面 / 茶水角小冰箱 / 次元仓库 / 五角落摆件 / 空间信箱 / 垃圾桶 5 格防误删撤销缓冲），支持同名栈自动堆叠、趣味奇物（`curio:*`）隔离收纳、跨容器合成检索、摆件拆解回收（`salvage_decor`）与消耗/清理后永久保留的 `item_codex` 图鉴；
  - 仿《饥荒》烹饪锅 `culinary_values` 属性继承与 2~4 槽位自由混搭翻车机制，新增 `star_sand_night_lamp` 配方。
- **双室药代动力学（PK）× Minecraft 状态效果体系（PD）**：
  - 完整落地 `gut_depot -> plasma` 双室吸收与 4 类校准消除动力学：酒精肝脏 ADH **零级线性消除（`8.5 ml/h`）**、咖啡因（`t½=4.5h` / MEC `12mg`）与茶氨酸（`t½=2.5h` / MEC `6mg`）截断、糖分（`t½=0.75h` / `4g`）双相脉冲、辛辣/暖胃/冰凉 TRP 瞬时通道（`0.45~0.55h` / `0.20`），消除无意义指数拖尾；
  - 上线 12 种带等级（`I`/`II`）、倒计时条、双相后劲（`宿醉微恙` / `糖晕犯困`）与真实解毒拮抗的 `StatusEffectInstance` 状态效果（`get_physiology(now=...)` 实时惰性推进），联动 `BiorhythmEngine` 与 WebUI MC 效果栏卡片。
- **双轨离线/掉线检测与时间连续性**：
  - **全协议端断连/掉线检测**：每 30 秒通过 `PlatformManager` 统一巡检已启用的外部协议端（对 `aiocqhttp`/OneBot 执行反向 WS + `get_status()` 深度探测；对 Telegram / Discord / 飞书 / 钉钉 / 企微 / Satori / KOOK / QQ 官方等适配器探测 `Platform.status` 与客户端活跃信号；纯 WebChat 环境自动静默兼容），带防抖确认；离线期间拦截自主环向离线通道的无效外发并转存念头池，重连或收到任意外部入站消息瞬时解除；
  - **整机休眠连续性与认知盲区围栏**：通过 30s 存活心跳与停机双锚点识别 >3 分钟的整机停摆休眠（过滤热重载）；苏醒与重连后自动写入 `生活/离线与休眠记录.md` 并在 `Projector` 临时块注入严格认知边界（明确标注休眠起止时长，期间外界一切无从知晓，严禁编造幻觉），同时支持 7 天内回溯提问唤醒。
- **多维关系动力学与主观校准**：五阶关系（`初见 → 相识 → 熟人 → 挚友 → 偏爱`）与四维内部关系轴（熟稔/暖意/信赖/默契）驱动公私域表达权限、亲密玩笑缓冲、睡眠偏心调制与自主找人排序；支持免休眠罚的 48 小时后温和生疏衰减、冲突修复弧（`strained → repairing → steady`、48h 冷却）、陌生人隔离与 WebUI / `/habitat relation` 主观校准。
- **GM 自维护遥测与空间观测终端**：零 Token 24h 遥测探针（注入截断率、情感方向占比、CAS 丢弃率、日志错误扫描）、去重 `gm_issues` 提案箱、存放于 `plugin_data/GM运行观察.md` 的隔离观察日志、基于 `Context.tool_loop_agent()` 的 **11 工具** 独立诊断与反事实沙盒模拟器（`gm_propose_action` 受控确认提案 + `gm_simulate_replay` What-If 历史参数回放 + `WorldCausalDirector` 因果串联 + 可配 `gm_max_steps` 与 Agent 级对话轮次导航）。
- **零依赖原生 WebGL 3D 沙盒/箱庭控制台与动态图解说明书**：
  - 移除内置 2D SVG 房间与角色贴图（`views/` 总体积约 `293 KB`，保留用户自装 2D 图片主题包 `bridge_media` 回退兼容），使用纯原生 WebGL1/2 实时渲染等轴测 3D 浮空阁楼与 **完整室外沿海街景**（人行道、车道与斑马线、夜间路灯、3 栋坡顶邻里小屋与炊烟、长椅、邮筒、栅栏、海湾帆船与旋转光束灯塔）；
  - **程序化 Sky Dome + 鲜明四季 + 软体积云 + 严格室外雨雪**：内置太阳（多层日冕+光芒）、无缝新月与星空；春樱/夏绿/秋枫/冬雪四季鲜明；6 档 Fresnel 羽化体积云量梯度（晴 `8%` / 多云 `35%` / 阴 `74%` / 雪 `82%` / 雨 `90%` / 雷 `98%` 含连续 3D 分叉闪电）；停用 3D 模式下全屏 2D 天气叠层并严格裁剪室内柱体，**彻底杜绝雨雪落入室内**；
  - 支持鼠标左键拖拽旋转、滚轮缩放、视角复位、10 处 3D→2D 投影交互家具抽屉（含独立 **次元仓库** 与 **气候/HVAC 窗控** 面板）、自适应日/夜明暗的 **MC 状态效果栏卡片** 与 **61 项后端动作**；群内支持 **`%互动说明` / `/habitat guide`** 按当前人格名实时渲染并发送图文说明书。
- **管理指令**：`/habitat status`、`/habitat mood`、`/habitat bio`、`/habitat presence [status|probe|ack|sim_sleep]`、`/habitat blacklist [list|add|remove]`、`/habitat relation [view|pin|label|calm]`、`/habitat gm [patrol|issues|report]`、`/habitat home`、`/habitat wardrobe [list|sync|change|photo]`、`/habitat craft [list|ingredients|make|render]`、`/habitat game [rules|status|history|gomoku|reversi|blackjack]`、`/habitat supply [list|preset|run|toggle|remove]`、`/habitat glance`、`/habitat rebuild`、`/habitat ab on|off`、`/habitat auto on|off`、`/habitat wake`、`/habitat dream`、`/habitat quiet [群号]`、`/habitat guide`（面向群友公开）、`/mail_item <JSON>`
- **主动工具集（9 项）**：`space_interact`（含 `move_fridge / move_vault / trash / salvage / cleanup_stale`）、`home_action`（含 `set_hvac / set_window`）、`wardrobe_action`、`take_wardrobe_photo`（当前穿搭自拍/生活近照专用）、`craft_item`、`play_board_game`、`space_write_trace`、`inner_thought_manage`、`recall_peer_context`
- **日常互动指令**：`%互动说明` / `%怎么玩`（发送动态人格互动说明书）、`%喂 <物品>`、`%递 <物品>`、`%送 <物品>`、`%摸头`、`%囤 [份数] <物品>`、`%囤原料 [份数] <物品>`、`%仓库` / `%次元仓库`、`%图鉴`、`%垃圾桶`、`%开窗` / `%关窗` / `%透气`、`%空调 [自动|制热|制冷|关闭] [温度]`、`%五子棋 [角色|普通|进阶|大师|摆擂|应战|状态|提示|重开]`、`%下棋 [坐标|提示|状态]`、`%黑白棋 [角色|摆擂|应战|坐标|提示|状态|重开]`、`%21点 [单挑|多人|抽庄|上桌|发牌|要牌|停牌|开牌|状态|提示|重开]`、`%棋牌状态`、`%棋牌历史`、`%游戏规则 [五子棋|黑白棋|21点]`、`%送信 <内容>`、`%空间`、`%寄 <JSON>`
- **自然语言互动**：在私聊中直接表达，或在群聊中 `@机器人` / 呼唤配置的 `bot_names` 描述投喂、放桌、摸头等具体动作（例如 `@机器人 给你端来一碗热白饭，放桌上啦`），或直接发食物/摸头表情包。
- **WebUI 控制台**：在 AstrBot WebUI 插件扩展页打开「**内景与生活空间台**」（全屏 WebGL 3D 沙盒箱庭 + 10 处实物功能抽屉；含 `🧩 宿主能力探测矩阵` 实时显示伴随插件与服务契约兼容状态）。

---

## 生物钟联动与外部伴随插件兼容说明

通用发行版在设计上采用 **「零硬依赖内建闭环 + 可选生态插件事件总线桥接」** 双层架构：即使只安装本插件，仿生物钟与睡眠门控也能完整生效；若额外装有兼容的伴随插件，可通过 `event.extra` 契约无侵入联动。

### 1. 纯内置自足模式（无需安装任何外部插件）
- **生理与节律演化（`core/biorhythm.py` + `core/circadian.py`）**：每轮对话与定时轮询推进 Borbély 双过程睡眠压力 $S(t)$、双谐波昼夜节律 $C(t)$、起床惯性 $W(t)$、社交电量 $E_{\text{social}}(t)$ 与 7 维度物质代谢，计算连续相态（`deep_sleep / wind_down / wake_inertia / morning_clear / afternoon_dip / evening_bright / dark_phase_rest`）、`reply_desire`、`budget_scale`、`attention_threshold_offset` 与 `silence_tendency`。
- **内置门控与体感引导（`core/integrations.py` + `core/projector.py` + `main.py`）**：
  - `Projector` 通过临时 `TextPart.mark_as_temp()` 自动注入去数字化的身体节律与说话节奏提示；
  - `sleep_behavior_mode="deep_rest_gate"` 时，深睡被唤醒 1 次后的非紧急闲聊由本插件本地挂起（`event.stop_event()`），紧急/任务类请求始终豁免；
  - `QuietHoursResolver` 在未安装 `astrbot_plugin_quiet_hours` 时，自动回退按配置的 `sleep_start_hour`～`sleep_end_hour` 判定夜间宵禁。
- **启动期自检矩阵（`core/capabilities.py`）**：启动及 `on_plugin_loaded` 时通过 `CapabilityMatrix.probe(context)` 检测宿主能力与 6 个伴随插件，并在 WebUI「⚡ 墙面电闸 → 宿主能力探测矩阵」显示实际启用的桥接或降级策略。

### 2. 可选外部伴随插件兼容矩阵与 AstrBot 4.30.5 官方服务契约（由配置 `bridge_companion_plugins` 控制，默认 `true`）

> 本插件在 AstrBot `4.30.5+` 环境中优先通过 `context.service` 官方插件间服务协作（附 `contract/habitat-state/__init__.pyi` 类型存根与 `service_compat.py` 兼容层），在旧版本或伴随插件缺失时均自动无感回退至旧版/内置闭环：
> - **声明消费**：`quiet-status`（`acceleratoryue/astrbot_plugin_quiet_hours`）、`special-days`（`acceleratoryue/astrbot_plugin_special_days`）、`image-generation`（`railgun19457/astrbot_plugin_image_generation`）；
> - **事件总线**：同时兼容 `event.extra` 跨插件调制信号。

| 外部伴随插件 | 联动方式与作用域 | 缺失 / 关闭时的内置兜底 |
|---|---|---|
| **`astrbot_plugin_quiet_hours`** | 同步分群白名单、工作日豁免与管理员规则；`Projector` / 自主外发 / 做梦窗口对齐宿主宵禁状态 | 回退按内置 `sleep_start_hour`..`sleep_end_hour` 判定 |
| **`astrbot_plugin_livingmemory`** | 深睡期做梦循环顺带触发每日记忆整理；`recall_peer_context` 以只读 `mode=ro` 严格按群/私聊隔离检索记忆 | 跳过外部记忆库读写，仅运行内置做梦重评与日记归档 |
| **`astrbot_plugin_image_generation`** | `wardrobe_sync` 写入换装底模与穿搭预设；`take_wardrobe_photo` 自动携带当前穿搭与空间景物生成居家照 | 跳过外部生图调用，衣柜系统纯文本正常运行 |
| **`astrbot_plugin_attention_gate`** | 在 `on_message(priority=10)` 读取 `_habitat_threshold_offset`（安全钳位 `[-0.30, +1.80]`，阈值下限 `0.60`）与 `_habitat_biorhythm_phase`，动态抬高/放宽群聊主动插话门槛（明确点名/调用 Bot 豁免） | 无主动插话插件时由内置体感与 `sleep_behavior_mode` 控制回应倾向 |
| **`astrbot_plugin_reply_budget`** | 在 `on_llm_request` 读取 `_habitat_budget_scale` 与 `_habitat_sleep_silence_nudge`，仅缩放 `casual`/`direct` 软预算（**`task` 任务模式绝不缩水**） | 通过 `Projector` 的「说话节奏」自然语言提示引导篇幅 |
| **`astrbot_plugin_suanle_bushuo`** | 在 `on_llm_request` 读取 `_habitat_sleep_silence_nudge`（`strong`/`mild`）与 `_habitat_sleep_silence_reason`，非 `must_reply` 时在 `<suanle_silence_policy>` 强化 `keep_silent` 闭眼休息引导 | 依靠内置 `sleep_behavior_mode`（`adaptive` / `deep_rest_gate`）门控 |

### 3. 标准 `event.extra` 跨插件契约（供外部插件适配）

- **Hook 优先级时序**：
  - `on_message(priority=10)`（早于 `attention_gate` 的 `-2`）：写入 `_habitat_biorhythm_phase`、`_habitat_reply_desire`、`_habitat_threshold_offset`、`_habitat_budget_scale`、`_habitat_is_emergency_or_task`（受 `bridge_companion_plugins` 开关控制；**注意**：`on_message` 会跳过黑名单、显式命令与部分交互路径，若某路径未写则消费方按默认值零影响降级）；
  - `on_llm_request(priority=5000)`（早于 `suanle_bushuo` 与 `reply_budget` 的 `-100000`）：补写上述 5 项，并按 `sleep_behavior_mode != "soft_only"` 与非紧急/非亲密豁免写入 `_habitat_sleep_silence_nudge`（`"strong"` / `"mild"`）及 `_habitat_sleep_silence_reason`（中文原由）。
- **紧急 / 任务保护原则**：命中紧急/代码排障/指令请求时，强制 `_habitat_threshold_offset = 0.0`、`_habitat_budget_scale = 1.0` 且不写入沉默引导，保证正事响应不被生物钟拖慢或截短。

---

## 仓库目录结构

```text
astrbot_plugin_inner_habitat/
├── main.py                      # Star 生命周期、事件钩子、LLM 工具与管理指令入口
├── metadata.yaml                # 插件元数据与 AstrBot 4.30+ views 声明
├── _conf_schema.json            # WebUI 配置项 Schema（零私人配置出厂默认）
├── contract/habitat-state/      # AstrBot 4.30.5+ 官方服务契约类型存根 (__init__.pyi)
├── service_compat.py            # 官方插件间服务兼容层（缺失/旧宿主无感回退）
├── core/
│   ├── models.py                # 数据契约（SpaceEvent / HomeState 微气候 / StatusEffectInstance / gut_depot）
│   ├── config_utils.py          # 配置读取与 functional_provider_id 启动自检回退
│   ├── memory_field.py          # SQLite WAL SSOT（SCHEMA_VERSION=10）、item_codex、CAS 提交与 6 容器存储
│   ├── space_gm.py              # 空间因果结算、垃圾桶/拆解回收、时间线追加与幂等衍生投影重建
│   ├── projector.py             # 去数值暴露体感渲染（含 mention_policy 控制）与 temp TextPart 注入
│   ├── cot_extractor.py         # 本轮切片提取、三阶段因果 ToM 与证据加权显著萃取器
│   ├── affect_engine.py         # 双尺度张力动力学、内感受负荷 L_allo、EFE 四策略调节与做梦重评缓解
│   ├── quiet_resolver.py        # 优先消费 quiet-status 服务并回退精确对齐分群/分用户/管理员静默门控
│   ├── circadian.py             # 昼夜生物钟耦合、夜间做梦整理、日记归档与 LivingMemory 夜间联动
│   ├── biorhythm.py             # Borbély 双过程 (S/C/W)、微气候/天候调制、社交电量与躯体代谢核
│   ├── home_space.py            # 五角落拓扑、RC 室内微气候（HVAC/窗控/雨露/穿堂风）、热舒适与腐坏倍率
│   ├── storage_engine.py        # 6 容器统一储物（桌面/冰箱/次元仓库/角落/信箱/垃圾桶）、栈堆叠与防误删缓冲
│   ├── multimodal_interaction.py # 图片/表情包/QQ商城表情多模态空间互动（Tier 0 + VLM）
│   ├── supply_scheduler.py      # 多份茶水角补货、每日/周期/低生理兜底定时补给引擎
│   ├── wardrobe.py              # 衣柜穿搭预设、thermal_clo/waterproof 联动换衣与 image-generation 服务同步
│   ├── crafting.py              # 跨容器原料检索、具名配方+标签混搭合成、星砂夜灯与 salvage_decor 拆解回收
│   ├── game_corner.py           # 互动游戏角：五子棋/黑白棋/21点权威状态机、Pillow绘盘与明文规则
│   ├── capabilities.py          # 宿主与伴随插件能力探测矩阵（零补丁原版自动降级与内建替代）
│   ├── profile.py               # PersonaProfile 4 级解析（宿主人格/配置/档案/默认）与全提示词去硬编码
│   ├── lexicon.py               # 外置自然语言动作词库、违禁品/爆炸物正则与称谓术语表
│   ├── integrations.py          # 伴随插件 Ports & Adapters（BuiltinAttention 等内建门控 + 可选桥接开关）
│   ├── guide_card.py            # 按当前 PersonaProfile 实时渲染群友互动说明书长图（%互动说明 / /habitat guide）
│   ├── theme_manager.py         # WebUI Theme Pack 引擎（默认 webgl3d + 用户自定义 2D 主题包安全媒体通道）
│   ├── continuity_monitor.py    # 全协议端在线探测（OneBot/Telegram/Discord/飞书/Satori等）、整机休眠与认知盲区围栏
│   ├── relationship_engine.py   # 五阶多维关系动力学、免休眠衰减、修复弧（48h 冷却）与主观校准
│   ├── item_catalog.py          # 统一 ItemResolver、双室 PK 动力学、12 种 MC 状态效果（PD）与解毒拮抗
│   ├── weather_engine.py        # 含湿度/云量的四季昼夜模拟与 Open-Meteo 免 Key 双模气候引擎
│   ├── gm_sandbox.py            # Phase 4 What-If 参数沙盒回放模拟器与世界因果导演
│   ├── gm_observer.py           # GM 24h 零Token遥测、去重Issue提案箱与plugin_data观察日志
│   ├── gm_advisor.py            # 基于 Context.tool_loop_agent 的 11 工具 GM 顾问与受控提案子智能体
│   ├── nl_interaction.py        # 平台身份锚定、引用剥离、突发限流、L1/L2 自然语言解析与 % 快捷指令
│   └── autonomous_loop.py       # 隔离 autonomous_cid 管理、special-days 联动、wake_main_agent 唤醒与防洪保护
├── tools/
│   └── habitat_tools.py         # 9 项 Agent 自主工具（含 HVAC/窗控、分容器转移、拆解回收与垃圾桶清理）
├── plugin_api/
│   └── web_api.py               # AstrBot 4.30+ astrbot.api.web 控制台后端接口（/theme + 61 项交互动作）
├── scripts/
│   └── eval_calibration_ablation.py  # 参数网格标定、四组消融对照与线上日志回放评测脚本
├── views/
│   └── habitatConsole/          # 原生 WebGL 3D 沙盒/箱庭控制台（scene3d.js 室外街景/天穹/软体积云 + charts.js MC效果卡）
├── docs/                        # 完整设计、证据、运维手册、标定消融报告与实测留档
└── tests/
    ├── unit/                    # 纯单元测试（113 项纯标准库 + 1 项服务契约 test_service_contracts = 114 项）
    └── integration/             # 宿主 SDK 联合集成测试（6 项，需 AstrBot >=4.30 环境）
```

---

## 文档导航（完整证据链与运行手册）

- **完整运行与运维手册**：[docs/operations_manual.md](docs/operations_manual.md)（部署、配置表、指令/工具速查、WebUI 使用、排障与回滚）
- **模块化子系统架构与演进路线图**：[docs/subsystem_architecture_and_roadmap.md](docs/subsystem_architecture_and_roadmap.md)（`S0` 内核 + `S1`–`S8` 八大业务域边界与架构树）
- **外部气象感知 × 室内微气候调控耦合方案**：[docs/weather_and_indoor_climate_design.md](docs/weather_and_indoor_climate_design.md)（室外湿度/云量 + 室内 HVAC/窗控 RC 热平衡 + 服装热阻 `clo` 联动）
- **统一物品、合成、食物、挂件与图鉴管理系统方案**：[docs/unified_item_management_design.md](docs/unified_item_management_design.md)（五分域入库防刷 + 堆叠配额治理 + 挂件加成 + `item_codex` 图鉴）
- **仿生物钟与多维体感调研及设计方案**：[docs/biorhythm_survey_and_design.md](docs/biorhythm_survey_and_design.md)（Borbély 双过程/TPMA 理论基线、24h 实机作息采样与四插件耦合设计）
- **家感虚拟生活空间升级方案（v0.10.0）**：[docs/home_living_space_survey_and_design.md](docs/home_living_space_survey_and_design.md)（MOOLLM/Sims/Unpacking/Spirit City 调研、5 角落居家拓扑、多份茶水角、定时补给与图片互动设计）
- **进阶升级规划（衣柜生图 × 合成工坊 × Pillow 游戏角）**：[docs/home_advanced_upgrade_design.md](docs/home_advanced_upgrade_design.md)（WebUI 整合、衣柜换装联动、原料合成与效果图分享、实时棋盘渲染方案）
- **参数标定、对照实验与消融评测报告**：[docs/calibration_and_ablation_report.md](docs/calibration_and_ablation_report.md)（81 组网格寻优、4 组消融实验、72 轮实测回放与理论去标签化声明）
- **插件架构设计方案（v0.2 复核定稿）**：[docs/architecture_v0.2.md](docs/architecture_v0.2.md)
- **开源项目、学术文献与实机运行时证据库**：[docs/evidence_and_literature_survey.md](docs/evidence_and_literature_survey.md)
- **开发实录、真实阻碍与实测数据留档**：[docs/dev_log_and_blockers.md](docs/dev_log_and_blockers.md)
- **版本更新日志**：[CHANGELOG.md](CHANGELOG.md)

---

## 测试与验证

仓库已将**纯标准库单元测试**与**宿主 SDK 集成测试**严格分离：

```bash
# 1. 纯单元测试（113 项纯标准库 + 1 项服务契约测试 test_service_contracts.py，共 114 项；画图测试需 Pillow>=10.0.0）
python -m unittest discover -s tests/unit -p "test_*.py" -v

# 2. 宿主 SDK 集成测试（需在 AstrBot >=4.30 运行环境 Python 下执行，共 6 项）
python -m unittest discover -s tests/integration -p "test_*.py" -v

# 3. 标定与消融可复现评测脚本
python scripts/eval_calibration_ablation.py
python scripts/eval_biorhythm.py
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

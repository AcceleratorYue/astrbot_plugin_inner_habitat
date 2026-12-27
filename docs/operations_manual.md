# `astrbot_plugin_inner_habitat` 完整运行与运维手册

- **适用版本**：`v0.28.0-alpha`（`xinglan` 自用分支；公开通用分支 `main` 独立维护在 `v0.24.0-beta.2`，不自动跟随本分支），数据库 `SCHEMA_VERSION = 11`。
- **宿主兼容要求**：AstrBot `>=4.30.2,<5`（见 `metadata.yaml`），需支持 `views/` Plugin Page 扩展（`window.AstrBotPluginView`）、`TextPart.mark_as_temp()` 与插件间服务注册（`service_compat.py` 对旧宿主自动降级）。
- **数据与工作区默认根**：
  - 数据库与运行数据根（下文记为 `<数据根>`）：`<AstrBot 数据目录>/plugin_data/astrbot_plugin_inner_habitat/`（通用默认即 `data/plugin_data/astrbot_plugin_inner_habitat/`，数据库为 `<数据根>/habitat.db`）。
  - 空间工作区根（下文统称 `<space_root>`）：配置键 `space_root` 留空（默认 `""`）时落 `<数据根>/space/`（即 `plugin_data/astrbot_plugin_inner_habitat/space/`）。`D:\XingLan_Space` 只是**作者自用示例路径**（作者曾把 `space_root` 配成该值），通用用户留空 `space_root=""` 用默认目录即可，无需创建该路径。
- **架构与子系统拆解**：请参阅 [subsystem_architecture_and_roadmap.md](subsystem_architecture_and_roadmap.md)。

---

## 一、环境前置与安装部署

### 1. 宿主前置要求与模型配置原则
- **AstrBot 版本**：`>=4.30.2`（`metadata.yaml` 声明 `>=4.30.2,<5`）。核心注入依赖 `TextPart.mark_as_temp()` 临时部件能力，确保内景块不污染宿主系统前缀缓存。
- **辅助评估模型（付费安全默认）**：当前代码通过 `core/config_utils.py` 的 `resolve_extraction_provider_strict(config, context)` 决定情绪评估是否调用模型：
  - 显式填写 `extractor_provider_id`：若宿主存在该 Provider 则使用；若填错/未加载则标记不可用（`explicit_extractor_provider_not_found`），**绝不静默回退到宿主昂贵主模型**。
  - 留空 `extractor_provider_id`（默认）且 `allow_host_model_for_extraction=false`（默认）：**走零费用本地规则兜底评估**（`local_fallback_appraisal`），物理事件、家感、生物钟、小镇世界与内景功能照常运行。
  - 留空 `extractor_provider_id` 但显式把 `allow_host_model_for_extraction` 设为 `true`：才借用宿主 `functional_provider_id` 做评估（只借 `functional_provider_id`，不借任意主聊天模型，受 `appraisal_max_per_hour`/`appraisal_max_per_day` 预算保护）。
- **GM 模型（550W / MOSS）与零 Token 运维**：`gm_provider_id` 显式指定最稳妥；未填时仅在 `extractor_provider_id` 已显式配置或 `allow_host_model_for_extraction=true` 时才复用可用评估模型，否则标记 `blocked_host_fallback` 阻止偷借宿主模型。无论 GM 模型是否可用，`GMObserver` 的**硬探针巡检、24h 遥测统计、WebUI 面板与本地 Issue 去重记录**均为纯本地计算（0 Token）。`gm_auto_llm_summary` 与 `dream_lm_maintenance_enabled` 默认均为 `false`，避免后台静默产生付费调用。
- **工作区补丁（C14，仅作者本机历史定制）**：作者本机自用宿主曾打过 C14 补丁，使 `<space_root>`（作者本机示例 `D:\XingLan_Space`）做工作区根映射（管理员私聊落根目录，群聊与非管理员私聊落 `member_workspace/`）。**该段为本机作者自用宿主定制说明，通用开源版无需也不应依赖 C14 补丁**。通用用户只需在插件配置中按需填写 `space_root`，或直接留空使用默认 `<数据根>/space/` 路径即可完整运行全部功能。

### 2. 部署与热更新步骤（通用占位写法）
以下命令中所有路径均使用占位符，请在执行前替换成你自己的环境路径（在 Windows Git Bash / MSYS 或 Linux/macOS bash 下执行）：
- `PY`：用于运行离线单测的 Python 解释器（纯标准库单测无需安装 AstrBot）；
- `SRC`：本插件源码仓库根目录；
- `DST`：`<AstrBot 运行根目录>/data/plugins/astrbot_plugin_inner_habitat`（即目标实例的插件部署目录）。

```bash
PY="<你的Python解释器路径>"
SRC="<插件源码仓库目录>"
DST="<AstrBot 运行根目录>/data/plugins/astrbot_plugin_inner_habitat"

# 1. 语法编译检查与纯标准库离线单测（单测由 tests/unit/__init__.py 提供宿主桩，零网络）
cd "$SRC"
"$PY" -B -m py_compile main.py service_compat.py service_protocol.py core/*.py tools/*.py plugin_api/*.py
"$PY" -B scripts/run_tests.py unit

# 2. 同步运行必需文件到插件目录（不拷贝 .git / tests / 本地运行 data）
mkdir -p "$DST/core" "$DST/tools" "$DST/plugin_api" \
         "$DST/views/habitatConsole" "$DST/data/item_components" "$DST/assets"
for f in main.py service_compat.py service_protocol.py metadata.yaml _conf_schema.json \
         requirements.txt README.md CHANGELOG.md LICENSE; do
  cp "$SRC/$f" "$DST/$f"
done
cp "$SRC"/core/*.py "$DST/core/"
cp "$SRC"/tools/*.py "$DST/tools/"
cp "$SRC"/plugin_api/*.py "$DST/plugin_api/"
# 递归同步前端（含 themes/ 与 assets/ 子目录）
cp -r "$SRC"/views/habitatConsole/. "$DST/views/habitatConsole/"
# 同步物品数据包（definitions/tags/recipes/curios）与说明书静态卡片
cp -r "$SRC"/data/item_components/. "$DST/data/item_components/"
cp "$SRC"/assets/xinglan_guide_card.png "$DST/assets/"
```
> **同步易漏项提醒**：`service_compat.py` 与 `service_protocol.py` 位于插件根目录，`main.py` 顶层直接导入；`data/item_components/` 承载 328 个数据包物品定义、Tag、3 组配方 JSON 和 Curios 槽位配置 `curios/slots.json`；`views/habitatConsole/themes/` 内含主题资源。只拷 `main.py` 和 `core/*.py` 会导致启动报错或数据包物品/前端样式缺失。

随后在**你自己管理的实例**上操作热加载（本文档编写过程不执行任何重启或重载）：在 AstrBot WebUI「插件管理」点击重载，或对本地实例调用 `POST http://127.0.0.1:6185/api/v1/plugins/astrbot_plugin_inner_habitat/reload`（注意：不要调用 `/api/v1/plugins/reload` 传 `{"name": ...}`，该接口要求 `plugin_id` 键）。

---

## 二、空间目录与三层数据所有权（重要）

以下所有 `<space_root>` 均指配置的工作区根目录（默认 `<数据根>/space/`），严格遵守三层边界，**绝不覆盖角色自有创作和既有工作区数据**：

| 层级 | 目录 / 文件（相对于 `<space_root>`，另注明的除外） | 所有权与维护规则 |
|---|---|---|
| **层 1：唯一事实源（SSOT）与只追加日志** | `<数据根>/habitat.db`（SQLite WAL，含 13 张 `world_*` 表）<br>`生活/时间线/YYYY-MM.jsonl` | 数据库以 `BEGIN IMMEDIATE` 事务写入；`生活/时间线/YYYY-MM.jsonl` 由 `SpaceGM.append_timeline_event` 纯追加（append-only）且不被 `rebuild_projections` 清空，严禁人为直接编辑消费态。 |
| **层 2：幂等衍生投影（可删重建）** | `GLANCE.md`<br>`生活/桌面.md`、`生活/房间总览.md`、`生活/身体与节律.json`<br>`生活/信箱/*.md`、`生活/物件/*.json`<br>`生活/游戏角规则.md`、`生活/离线与休眠记录.md`<br>`内景/人.json`、`内景/念头池.md` | 完全由 `SpaceGM.rebuild_projections` 从 SQLite SSOT 派生（重建时会先清理 `生活/物件/*.json` 和 `生活/信箱/*.md` 再按当前有效数据重写）。误删或内容异常时，在 QQ 执行 `/habitat rebuild` 或在 WebUI 点击「重建投影」（`rebuild_projections`）即可恢复。 |
| **层 3：角色自主主权区与只追加留痕（永不覆盖）** | `EXTRA_PROMPT.md`（宿主/角色自管，插件不创建不修改）<br>`skills/<名>/SKILL.md`（角色自管技能，插件不创建不修改）<br>`生活/日记/YYYY-MM-DD.md`（`space_write_trace(diary)` 只追加段落）<br>`内景/刻痕.jsonl`（缺失时建空文件，之后只追加行）<br>`内景/判断摘要.jsonl`（缺失时建空文件，只追加 `cot_sha1` 与短锚点摘要，绝无完整裸 CoT）<br>`生活/旅行手账/<YYYY-MM-DD>_<地点>.md`（`write_travel_note` 以 `"a"` 模式只追加 `## HH:MM` 段落，绝不覆盖；正文全文以此文件为准，`world_travel_notes` 表仅存前 120 字摘要与文件路径） | 插件只在文件缺失时创建空的 `.jsonl` 占位或追加新行，**永不整文件覆盖**。`rebuild_projections` 也**不会**清理日记、刻痕、判断摘要或旅行手账。因此**不要手删 `生活/旅行手账/`**，其全文不从 `world_travel_notes` 重建。既有工作区其它目录（如 `data/`、`scripts/`、`outputs/`、`member_workspace/`）零触碰。 |

---

## 三、完整配置说明（`_conf_schema.json` 全量核对）

`_conf_schema.json` 当前共定义 **84 个配置键**，下表已按键域分组 **100% 全量列出**（默认值均直接读取自 `_conf_schema.json` 的 `default` 字段，非手抄）。可在 AstrBot WebUI 插件设置页可视化修改；带「**付费**」「**LLM**」提示的开关修改前请确认模型 Provider 已正确配置。

### 3.1 基础开关、工作区目录与主模型注入预算

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `enable` | `true` | bool | 启用内生情感与虚拟生活空间插件<br>关闭后所有钩子、注入与自主时钟静默放行。 |
| `inject_enabled` | `true` | bool | 启用对主对话的临时体感注入（A/B 对照开关）<br>A/B 对照开关；关闭时仍记录物理事件与评估，但不注入 `<inner_habitat_context>` 临时块。可用 `/habitat ab on\|off` 热切。 |
| `inject_minimal_when_neutral` | `false` | bool | 中性静默态时是否注入极简空间锚点<br>中性平稳、无其他体感信号且在家时是否注入极简空间锚点；日常建议 `false` 省 Token。 |
| `space_root` | `""` | string | 虚拟生活空间根目录（留空则自动使用插件数据目录下的 space/）<br>留空默认落 `<AstrBot 数据目录>/plugin_data/astrbot_plugin_inner_habitat/space/`。作者本机自用示例曾配置为 `D:\XingLan_Space`（仅为作者环境示例，通用部署请留空或填自己的通用路径）。 |
| `admin_qq` | `""` | string | 可选附加管理员账号（留空时仅信任宿主 event.is_admin()）<br>与宿主 `event.is_admin()` 叠加识别管理员；不填则只信宿主管理员判定。 |
| `admin_umo` | `""` | string | M3 自主环隔离会话归属 UMO（如 napcat:FriendMessage:你的QQ；留空则不唤醒跨端自主回合）<br>M3 跨端自主唤醒的目标会话 UMO；留空时不自动唤醒跨端自主回合（手动 `/habitat wake` 按代码路径执行）。 |
| `max_inject_chars` | `680` | int | 单轮临时体感注入最大字符数（建议 680，兼顾关系氛围、空间体感与念头池不触发裁剪）<br>默认 `680`（与 `_conf_schema.json` 及 `Projector(max_chars=680)` 一致）。超出预算时按优先级裁剪可选项，保留心情余韵与核心挂念。 |
| `session_blacklist` | `[]` | list | 会话黑名单（填完整 UMO 如 napcat:GroupMessage:123456，或直接填群号/QQ号；命中后插件对该会话完全静默透明：不注入体感、不评估情绪、不记录档案也不自主外发）<br>支持完整 UMO、`group:群号`、`user:QQ号` 或纯群/QQ 数字；命中后不注入、不评估、不记录档案也不自主外发。可用 `/habitat blacklist` 管理。 |
| `web_owner_usernames` | `[]` | list | 额外允许在 WebUI 触发付费模型/做梦/唤醒的登录用户名列表（留空仅用宿主 dashboard 管理员用户名）<br>控制除宿主 dashboard 管理员外，哪些 WebUI 登录账号可触发付费模型、手动做梦或唤醒动作。 |
| `debug_log` | `true` | bool | 输出详细调试日志<br>排查注入与物性问题时开启；若在意日志体积可在稳定后关闭。 |

### 3.2 辅助评估模型、CoT 抽取与防失控预算

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `extraction_mode` | `"significant_only"` | string（`significant_only` / `every_turn` / `every_n_turns`） | M1 情绪评估抽取频率<br>`significant_only` 跳过普通水群闲聊以省 Token；`every_turn` 逐轮评估；`every_n_turns` 配合 `extraction_every_n` 每 N 轮抽取。 |
| `extraction_every_n` | `1` | int | 当 extraction_mode 为 every_n_turns 时的间隔轮数 |
| `extractor_provider_id` | `""` | string | 辅助评估模型 Provider ID（留空默认走零费用本地规则兜底，不自动借宿主模型）<br>显式指定的评估模型 Provider ID。当前代码 `resolve_extraction_provider_strict` 严格执行：填了但宿主不存在该 Provider 时返回不可用而不偷换模型；留空时默认走零费用本地规则兜底（见 `allow_host_model_for_extraction`）。 |
| `allow_host_model_for_extraction` | `false` | bool | 允许情绪抽取在抽取模型留空时回退宿主功能模型（烧钱风险开关）<br>**付费风险开关**：默认 `false`，`extractor_provider_id` 留空时拒绝借用宿主付费模型（也不回退到任意聊天主模型）；设为 `true` 且 `extractor_provider_id` 留空时才允许借用宿主 `functional_provider_id`（受 `appraisal_max_per_hour` / `appraisal_max_per_day` 预算约束）。 |
| `appraisal_include_cot` | `true` | bool | 模型评估时纳入本轮思考片段（仅在配置/允许抽取模型时生效，本地零费用兜底不外发 CoT）<br>允许评估器读取本轮思考片段；仅在评估器模型实际启用（显式配置或显式允许宿主模型）时生效，本地规则兜底不外发 CoT。 |
| `appraisal_max_per_hour` | `400` | int | 每小时抽取评估防失控兜底上限（默认 400，正常聊天不会触顶麻木）<br>评估器小时级预算护栏；超顶后暂停 LLM 抽取走本地兜底，防止死循环刷爆账单。 |
| `appraisal_max_per_day` | `3000` | int | 每日抽取评估防失控兜底上限（默认 3000，正常聊天不会触顶麻木）<br>评估器日级预算护栏，与小时上限独立生效。 |
| `evaluate_autonomous_turns` | `true` | bool | 自主生活环回合是否也触发回合后 LLM 情绪抽取<br>关闭后自主生活回合不再触发回合后 LLM 情绪抽取，可显著减少后台模型消耗。 |

### 3.3 自然语言投喂、触摸关系与多模态互动

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `nl_interaction_enabled` | `true` | bool | M2 自然语言投喂与空间动作解析开关<br>关闭后自然语言投喂识别停用，`%` 快捷指令与管理员指令按各自路径仍可用。 |
| `nl_cooldown_seconds` | `60` | int | 同用户触发自然语言/快捷空间互动的冷却秒数 |
| `nl_group_hourly_limit` | `30` | int | 单群每小时自然语言/快捷空间互动次数上限 |
| `nl_confidence_threshold` | `0.8` | float | L2 自然语言动作确认最低置信度<br>L2 语义器需同时通过非转述、非越权冒充、确实面向角色且置信度达标才落物理事件。 |
| `bot_names` | `[]` | list | 群聊自然语言互动识别用的角色呼唤名（留空时仍支持 @机器人 与 *动作* 触发） |
| `nl_llm_hourly_cap` | `300` | int | 单用户单群每小时自然语言 L2 LLM 判定高顶（防死循环，正常连送不丢弃，在飞自动排队）<br>仅约束自然语言 L2 模型判定频率，纯本地规则与快捷指令不占此配额。 |
| `touch_credit_cooldown_sec` | `12.0` | float | 摸头顺滑曲线冷却秒数（冷却内仍给 25% 温柔反馈，不归零）<br>冷却内仍保留部分温柔反馈（不归零），防连点刷好感同时不扫兴。 |
| `touch_annoyance_threshold` | `15` | int | 10 分钟内连续摸头达到此次数才触发短暂俏皮偏头躲（日常连摸不受影响）<br>10 分钟窗口内累计触发；与冷却曲线共同作用。 |
| `touch_annoyance_duration_sec` | `90.0` | float | 偏头躲小插曲持续秒数（90s 短暂停顿，期间仍有 15% 好感互动）<br>持续时间内好感增益进一步降低但不归零，过后自动恢复。 |
| `relationship_stage_min_hold_hours` | `24.0` | float | 关系升阶最短驻留小时数（阶段滞回防震荡）<br>关系升阶最短驻留（滞回保护），防止一句话升级、下一句掉级的震荡。 |
| `visual_interaction_enabled` | `true` | bool | 启用图片、表情包与 QQ 商城表情的多模态空间互动识别 |
| `visual_group_policy` | `"directed_only"` | string（`directed_only` / `off`） | 群聊图片/表情包触发规则<br>directed_only=群内仅@机器人、呼唤星澜或伴随互动文本时识别（防止刷屏斗图与游戏截图误判）；off=仅私聊识别图片 |
| `visual_llm_hourly_cap` | `300` | int | 单用户单群每小时视觉 VLM 判定高顶（防死循环，正常连发自动排队） |
| `photo_tool_cooldown_sec` | `120.0` | float | 非管理员调用角色拍照工具的最小冷却秒数<br>非管理员调用 `take_wardrobe_photo` 的最小冷却，防群友刷生图费用。 |

### 3.4 自主生活环、夜间做梦与自主刷群看图

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `autonomous_enabled` | `false` | bool | M3 内生自由自主环开关（支持 /habitat auto on\|off 随时切换）<br>默认 `false`（开箱不自动跑后台自主生活）。需正确配置 `admin_umo` 后用 `/habitat auto on` 开启定时轮询。 |
| `autonomous_poll_minutes` | `15` | int | 内生时钟轮询间隔（分钟）<br>每次轮询做物理解衰、家用微气候推进、世界引擎结算与内生冲动评估。 |
| `autonomous_min_interval_minutes` | `45` | int | 连续两次自发唤醒之间的最小技术防抖间隔（分钟） |
| `autonomous_idle_guard_seconds` | `180` | int | 管理员发言后多久空闲才允许启动自主回合（秒，防抢锁） |
| `autonomous_max_turns_per_cid` | `24` | int | 单个隔离自主会话轮转上限（防上下文无限膨胀） |
| `dream_cycle_enabled` | `true` | bool | 夜间睡眠时段自动执行做梦整理与 LivingMemory 夜间联动<br>做梦认领日期原子防重；产出 `生活/做梦/YYYY-MM-DD.md` 并消解部分挂念。 |
| `dream_lm_maintenance_enabled` | `false` | bool | 做梦时联动触发外部 LivingMemory 私有整理器（含其付费 LLM）<br>**付费 LLM 联动开关**：默认 `false`，只做内景本地做梦整理，不调用外部 `LivingMemory` 私有整理器；设为 `true` 才会联动触发（可能消耗其配置的付费模型）。 |
| `dream_force_cooldown_sec` | `1800.0` | float | 手动强制重做梦（force）的最小冷却秒数<br>手动 `/habitat dream` 强制重做梦的最小冷却间隔（`run_manual_dream_guarded`）。 |
| `autonomous_chat_browse_enabled` | `true` | bool | 自主生活回合刷群/私聊未读浏览开关（本地只读取聊天，不新增 LLM 调用，由星澜本体决定是否接话）<br>只读本地 SQL 收集素材（0 LLM），仅当素材非空时拼入自主唤醒提示词由角色决定是否接话。 |
| `chat_browse_source` | `"auto"` | string（`auto` / `archive` / `builtin`） | 刷群消息来源：auto=优先 LivingArchive archive.db 只读、缺失用内景被动缓存；archive=强制归档库；builtin=内景高优先级被动缓存<br>`archive` 强制只读 LivingArchive（缺失则本轮无归档素材）；`builtin` 强制读内景 `passive_chat_log` 环形表（首次写入时懒建表，默认保留 3000 条）。 |
| `chat_browse_max_sessions` | `6` | int | 每次自主唤醒最多带进几个活跃群（提到她的群优先排前）<br>提到角色的活跃群优先排序。 |
| `chat_browse_max_messages_per_session` | `24` | int | 每个会话最多带多少条新消息（超出保留最新部分） |
| `chat_browse_reply_window_minutes` | `15` | int | 刷群真正作为「可接新消息」的新鲜窗口（分钟，3–45）。更早话题与她上次在群里发言之前已聊过/已回过的普通消息仅作背景（背景区会带上她自己刚说过的回复以明确她已答过）不催回；被 `reply_to` 引用回答、或其后 5 分钟内有她发言的 `@` 一律剔除（按时间跨度而非插入行数判定），防止重接与翻旧账。自主回合另强制私聊容器与群外发场景边界，防止串台。 |
| `chat_browse_total_char_budget` | `8000` | int | 刷群+私聊未读素材块总字符预算（按完整行取舍不截半句话）<br>控制刷群素材块的提示词体积上限。 |
| `chat_browse_freshness_minutes` | `90` | int | 只刷最近 N 分钟内活跃过的群（防拿陈年旧消息当新话题）<br>防止把几小时前的旧话题当成刚发生的新消息。 |
| `chat_browse_wake_on_new_chat` | `true` | bool | 屋里无其他动因时，群里自上次看后有新消息也可作为内源唤醒动因<br>开启时新群消息可成为自主唤醒的内源动因之一（仍受自主最小间隔与空闲保护约束）。 |
| `chat_browse_include_private_unread` | `true` | bool | 单独附「私聊未读待办」小节（不混进刷群块，3分钟宽限期内正在回复的不算未读）<br>附「私聊未读待办」小节；3 分钟宽限期内正在回复的消息不计入未读。 |
| `chat_browse_auto_attach_images` | `true` | bool | 自主刷群首回合直接附上精选原图（仅当当前主模型支持视觉 image 时；其余图片可用 view_chat_images 按需看）<br>仅当当前主模型支持视觉 `image` 输入时生效；首回合直接附上精选原图。 |
| `chat_browse_auto_images` | `6` | int | 自主刷群首回合最多直接附几张精选图（提到你的图/带文字语境图优先，0 为关闭首回合自动附图）<br>设为 `0` 关闭首回合自动附图，模型仍可通过 `view_chat_images` 按需查看。 |
| `chat_browse_tool_max_images` | `4` | int | view_chat_images 单次最多查看几张真实图片（按需看图工具一次调用上限）<br>`view_chat_images` 只在有浏览图片素材的自主回合动态挂载（不占常驻工具数），此键限制单次调用看图上限。 |

### 3.5 生物钟与睡眠静默行为

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `biorhythm_enabled` | `true` | bool | 启用 Borbély 双过程生物钟、社交电量与躯体行为调制 |
| `sleep_start_hour` | `0` | int | 生物钟睡眠起点小时（0-23，配合 quiet_hours 夜间宵禁） |
| `sleep_end_hour` | `6` | int | 生物钟苏醒小时（0-23） |
| `sleep_behavior_mode` | `"adaptive"` | string（`adaptive` / `soft_only` / `deep_rest_gate`） | 睡眠期非紧急来信响应模式（含管理员与豁免会话）<br>`adaptive` 首次迷糊短答后引导 `keep_silent`、正事照常唤醒；`soft_only` 仅缩篇幅；`deep_rest_gate` 睡中闲聊直接本地挂起。同时耦合 `quiet_hours` 配置。 |

### 3.6 家感空间、衣橱生图、物品组件、补给与游戏角

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `home_space_enabled` | `true` | bool | 启用 5 角落家感虚拟空间、物品溯源摆件与光影天气<br>控制五角落家感交互与投影；室内微气候物理状态仍保留在存储快照中。 |
| `wardrobe_image_sync` | `true` | bool | 启用衣柜与生图插件同步（同步星澜_换装底模与穿搭预设，供 take_wardrobe_photo / wardrobe_action 显式拍照使用，不再被动拦截改写通用 generate_image）<br>开启后同步「星澜_换装底模」到外部 `astrbot_plugin_image_generation`；**不会被动拦截改写通用 `generate_image`**，只在显式拍照工具/动作中组合穿搭现场。 |
| `supply_scheduler_enabled` | `true` | bool | 启用定时补给、茶水角多份储物与缺水缺食兜底补给 |
| `item_components_enabled` | `true` | bool | MC Data Components 组件化物品与扩展配方灰测开关（堆叠哈希、批次溯源 FIFO、Curios 饰品/衣橱叠穿与展示槽光环）<br>开启堆叠哈希合并、批次 FIFO 溯源、Curios 饰品/衣橱叠穿槽与展示槽光环聚合。 |
| `item_profile_llm_enabled` | `true` | bool | 新入库陌生物品调用 GM/专用评估模型自动推断物性卡片（只调已显式配置的模型，不偷借宿主模型）<br>陌生新物品调用物性推断时只使用已显式配置的 GM/评估模型（`gm_provider_id` 或允许使用的评估模型），不偷借宿主主聊天模型；未配置可用模型时走本地启发式兜底。 |
| `game_use_light_model` | `true` | bool | 游戏角对战回合默认改用轻量小模型以降低多回合开销（不与主模型或评估模型绑定）<br>游戏回合的轻量模型选择与 `game_provider_id` 独立，避免给主聊天加延迟。 |
| `game_provider_id` | `""` | string | 游戏专用轻量模型 Provider ID（独立设置项；留空自动挑选宿主中可用的 flash-lite / flash 等轻量模型）<br>留空时自动挑选宿主可用轻量模型（如 flash-lite / flash 命名）；若找不到则回退本地 AI 计算，不影响下棋核心规则。 |
| `game_default_gomoku_difficulty` | `"hard"` | string（`normal` / `hard` / `master`） | 五子棋 PVE 默认 AI 难度档位<br>normal=基础稳健防守档；hard=进攻连击+2步预判；master=Alpha-Beta 3步深算 |
| `game_llm_commentary_on_percent` | `true` | bool | 群内/私聊发送 %下棋 / %黑白棋 / %21点 时附带轻量小模型心境短吐槽<br>关闭后 `%` 下棋只返回棋盘与规则结果，不附带模型短吐槽。 |
| `game_gomoku_llm_on_percent` | `true` | bool | %五子棋 是否让 LLM 选点<br>开启时 `%五子棋` 可由模型选点，本地 alpha-beta AI 兜底。 |

### 3.7 家用气象与室内微气候

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `weather_mode` | `"auto"` | string（`auto` / `pure_sim`） | 气候天气系统模式（auto=填写城市/经纬度后同步 Open-Meteo 实时天气，否则运行纯函数四季昼夜温差模拟；pure_sim=强制纯模拟）<br>`auto` 在填写 `weather_city` 或经纬度时拉取 Open-Meteo 免 Key 实时天气（缓存 ≤60 分钟），否则跑纯函数季节昼夜模拟；`pure_sim` 强制纯模拟。 |
| `weather_city` | `""` | string | 实时天气城市名（默认留空跑纯函数四季模拟；填入如 Beijing / Tokyo / Shanghai 即同步 Open-Meteo 免 Key 实时天气）<br>这是**家用/阁楼天气**来源；次元传送门目的地天气单独存于 `world_state.weather_json` / `world_trips.weather_json`，两套天气物理隔离。 |
| `weather_lat` | `0.0` | float | 可选精确纬度（留 0 则根据 weather_city 自动解析） |
| `weather_lon` | `0.0` | float | 可选精确经度（留 0 则根据 weather_city 自动解析） |

### 3.8 NapCat 在线探测与掉线休眠盲区

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `presence_monitor_enabled` | `true` | bool | 启用掉线与休眠检测（监测 NapCat 协议端断连/QQ离线 + 整机停摆休眠连续性及防幻觉盲区）<br>配合 `napcat_probe_interval_seconds` 与 `hibernation_min_gap_seconds` 生成 `blackout_windows` 防幻觉盲区边界。 |
| `napcat_probe_interval_seconds` | `30` | int | NapCat 协议端在线探测与存活心跳写入间隔（秒，建议 20-60） |
| `hibernation_min_gap_seconds` | `180` | int | 整机停摆多久以上判定为「休眠」（秒；默认 180 秒，过滤常规插件热重载） |
| `blackout_surface_hours` | `2` | int | 休眠苏醒或掉线重连后，主动向认知临时块注入盲区边界的最长持续小时数<br>掉线重连/休眠苏醒后向临时体感注入「这段盲区你没经历」防幻觉提醒的最长小时数。 |
| `blackout_surface_min_turns` | `3` | int | 休眠苏醒或掉线重连后，至少保留盲区防幻觉提醒的对话轮数<br>与 `blackout_surface_hours` 取并集：至少保留满 N 轮提醒后再淡出。 |
| `napcat_offline_block_outbound` | `true` | bool | NapCat 离线期间拦截自主环向 QQ 发送外发消息，改为记入念头池 |

### 3.9 GM 运维巡检与顾问模型（550W / MOSS）

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `gm_provider_id` | `""` | string | GM 巡检与顾问子智能体专用模型 ID（留空时自动复用 extractor_provider_id 或宿主功能模型）<br>**GM LLM 严格门禁**：显式 `gm_provider_id` 优先；未填时可复用显式/获准的评估模型。当 `allow_host_model_for_extraction=false`（默认）且 `gm_provider_id` 与 `extractor_provider_id` 均未显式配置时，代码阻止 GM 借用宿主模型（状态 `blocked_host_fallback`）。**注意：GM 零 Token 硬探针、遥测面板与本地 Issue 生成不依赖此模型，照常工作**。 |
| `gm_patrol_enabled` | `true` | bool | 是否启用 GM 定期系统健康巡检、观察日志与自动去重 Issue 提案<br>定时巡检硬探针与遥测是本地 SQL/Python 计算，0 Token；只有开启 `gm_auto_llm_summary` 或手动与 MOSS 对话时才调用 GM 模型。 |
| `gm_patrol_hour` | `23` | int | GM 每日例行健康体检总结的本地小时（0~23，默认 23 点） |
| `gm_max_steps` | `16` | int | 内置 GM 子智能体单轮最大工具调用步数上限（默认 16，建议 8~32；也可在 MOSS 终端窗口内实时调整）<br>单轮 MOSS 顾问最大工具调用步数；MOSS 窗口内可实时切换并保存。 |
| `gm_tool_call_timeout` | `30` | int | 内置 GM 子智能体单次工具调用超时秒数（默认 30，建议 15~90）<br>保护顾问不被慢读取卡死，超时后返回错误摘要供模型换路。 |
| `gm_auto_llm_summary` | `false` | bool | GM 定时自动巡检是否调用 LLM 总结<br>默认 `false` 避免每日定时巡检偷花付费 Token；开启后每日定点总结会调用 GM 模型。 |

### 3.10 外部世界与星湾小镇（v0.28 新增 5 键）

| 配置项 | 默认值 | 类型 / 可选值 | 说明与运维调优建议 |
|---|---|---|---|
| `economy_daily_allowance` | `120` | int | 星湾小镇每日零花钱津贴额度（星贝，允许累积储蓄，跨天自动发放一次）<br>每日跨天按 `last_allowance_date` 幂等发放一次（允许储蓄累积）。`WorldEngine` 读取时做整数下限保护（`max(1, ...)`），引擎默认常量同为 120。 |
| `portal_from_home` | `true` | bool | 是否允许在阁楼室内直接开启次元传送门（默认 `true`；设为 `false` 时需先 `go_to` 到海湾小广场 `vil:plaza` 才能开启；凌晨 1–5 点宵禁始终生效）。 |

> **代码层可选覆盖键（不在 `_conf_schema.json` 表单中，供进阶/脚本调用参考）**：`ChatBrowseService` 支持 `cfg_get(self.config, "chat_browse_archive_db", "")` 显式指定 LivingArchive 数据库路径；留空时默认按 `<数据根>` 的同级目录查找 `../astrbot_plugin_livingarchive/archive.db`，并以 `mode=ro` 只读打开。

---

## 四、指令与交互协议速查

### 1. 管理员管控指令（`/` 开头）
`/habitat` 指令组在 `main.py` 中共注册 24 个子命令（`status`、`mood`、`glance`、`rebuild`、`ab`、`auto`、`wake`、`dream`、`quiet`、`presence`、`blacklist`、`relation`、`gm`、`world`、`browse`、`bio`、`home`、`wardrobe`、`craft`、`game`、`supply`、`test_event`、`guide`、`说明书`），外加 `/mail_item`：

- **总览与状态**：
  - `/habitat status`：查看插件版本（当前 `0.28.0-alpha`）、开关、辅助评估器 Provider 与熔断器状态、双轨 `cot / overt / cas_rejected` 统计与当前 `state_version`。
  - `/habitat mood`：查看当前非数值化心境余韵、活跃关切切面、未了挂念、当前会话 ToM/分寸与异稳态调节状态。
  - `/habitat bio`：查看实时睡眠压力 $S$、昼夜节律 $C$、起床惯性 $W$、社交电量、`reply_desire`、篇幅缩放与当前睡眠模式。
  - `/habitat home`：查看当前所在角落、窗外家用天气光影、室内温湿度/HVAC/窗控、屋子整洁度、摆件溯源与茶水角多份储备。
  - `/habitat glance`：查看 `<space_root>/GLANCE.md` 实时缩略总览（外出时含当前外景位置行）。
  - `/habitat rebuild`：从 SQLite SSOT 立即重建全部层 2 衍生投影文件（不动层 3 主权区）。
- **外部世界与星湾小镇（v0.28 新增，`[Admin]`）**：
  - `/habitat world [status|go|home|portal|trip|money|allowance|give|events]`（对应 `main.py` 中 `cmd_world`）：
    - `status`（默认）：查看当前所在层/地点（`home`/`village`/`portal_real`）、移动倒计时、小钱包余额、菜畦与活跃事件概况。
    - `go <场所名或ID>`：前往小镇场所（如 `/habitat world go 月汐海滩` 或 `/habitat world go vil:park`，8 大场所 ID 为 `vil:plaza`、`vil:park`、`vil:beach`、`vil:farm`、`vil:market`、`vil:teahouse`、`vil:woods`、`vil:pier`），按路程进入移动倒计时。
    - `home`：发起回海畔阁楼的倒计时返程。
    - `portal <地名>`：通过次元传送门前往真实城市或景点（如 `/habitat world portal 杭州西湖`；留空随机热门目的地）。若处于移动倒计时中或本地时间 01:00–05:00 深夜会被拒绝并说明原因。
    - `trip`：查看当前次元旅行行程、目的地天气与周边真实 POI；无进行中的旅行时给出提示。
    - `money`（亦接受 `wallet` 及中文别名 `钱包`/`账`）：查看小钱包星贝余额、每日津贴额度、今日津贴是否已到账与最近账目。
    - `allowance <星贝整数>`：设置每日零花钱津贴额度（如 `/habitat world allowance 150`）。
    - `give <星贝整数> [理由]`：管理员手动调整/奖励星贝并记录账本流水（如 `/habitat world give 50 辛苦啦`），走 `adjust_wallet` 流水可追溯，不删旧账。
    - `events`：查看当前活跃小镇事件（`open`/`active`）与近期已结束/过期事件。
    - **中文别名**：支持 `状态`、`去`/`前往`、`回家`/`回阁楼`、`钱包`/`账`、`零花钱`/`津贴`、`奖励`/`给钱`、`事件`、`传送门`、`旅行`/`旅途`/`行程` 作为子命令别名。
- **衣橱、合成、游戏与补给**：
  - `/habitat wardrobe [list|sync|change <名>|photo]`：查看/切换当前穿搭、同步「星澜_换装底模」至 `astrbot_plugin_image_generation`，或拍一张带当前穿搭与屋景的照片。
  - `/habitat craft [list|ingredients|make <id>|render <id>]`：查看原料储物格与配方、手动执行合成，或合成并调用生图渲染效果图。
  - `/habitat game [rules|gomoku|reversi|blackjack] [坐标]`：查看明文游戏规则或直接开局/落子试玩五子棋、黑白棋、21 点。
  - `/habitat supply [list|preset|run|toggle|remove]`：管理定时补给排班规则（`preset` 一键导入早晚补水/点心/低水位兜底预设）。
- **评估注入、自主环与做梦**：
  - `/habitat ab on|off`：在线热切临时体感注入（A/B 对照）。
  - `/habitat auto on|off`：在线启停 M3 自由自主生活环轮询。
  - `/habitat wake`：手动触发一次隔离会话 `background_task` 自主生活回合（不设强制发言，由角色自由选择整理空间、外出或跨窗说话）。
  - `/habitat dream`：手动触发一次做梦重评整理（受 `dream_force_cooldown_sec` 冷却约束；生成 `生活/做梦/YYYY-MM-DD.md`，`dream_lm_maintenance_enabled=true` 时才联动外部 LivingMemory 整理器）。
  - `/habitat quiet [群号或UMO]`：精确诊断指定目标当前的静默规则命中情况（区分 `quiet_hours` 逐条规则、夜间时段、星期豁免与管理员豁免）及当前生物钟阶段。
  - `/habitat test_event [物品名]`：写入一条以当前管理员身份为来源的可控物理投喂测试事件（默认物品名为「热腾腾的白米饭」）并刷新投影。
- **关系、黑名单、在线连续性、GM 与刷群诊断**：
  - `/habitat relation [view <QQ>|pin <QQ> <阶段>|label <QQ> <标签>|calm <QQ>]`：查看人物多维关系轴或进行主观校准、标签设定与破冰抚平。
  - `/habitat blacklist [list|add|remove] [UMO或群号]`：管理会话黑名单（不填目标时默认作用于当前所在会话）。
  - `/habitat presence [status|probe|ack|sim_sleep <分钟>]`：查看 NapCat 在线状态与休眠盲区记录、手动探测一次、清除盲区提醒或注入模拟休眠做验收测试。
  - `/habitat gm [patrol|issues|report <issue_id>]`：查看 GM 活跃 Issue 提案箱、立即触发 GM 体检或导出指定 Issue 的开发者简报。
  - `/habitat browse [full]`：自主刷群素材**只读预览**（`collect_preview(commit=False)`，不推进游标、0 LLM；加 `full` 显示完整素材正文，默认显示摘要统计与预览片段）。
- **说明书与结构化投寄**：
  - `/habitat guide`（或 `/habitat 说明书`）：发送预渲染的互动说明书图片 `assets/xinglan_guide_card.png`。
  - `/mail_item <JSON>`（对应 `%寄` / `%mail_item`）：结构化投寄包裹（兼容物品草案格式，自动剥离预设情绪台词，只保留物理特征与可供性；优先投入 `mailbox` 信箱）。

### 2. 群友 / 日常快捷指令（`%` 开头，不吞无关 `%` 命令）
以下 `%` 指令均由 `core/nl_interaction.py`（`handle_percent_command` / `parse_game_percent_command`）与 `main.py` 入口识别：

- **说明与位置查询**：
  - `%互动说明`（别名 `%星澜说明书` / `%怎么玩` / `%空间说明` / `%说明书`）：发送预渲染高清说明书卡片 `assets/xinglan_guide_card.png`。
  - `%去哪了`（别名 `%星澜在哪`）：只读公开位置查询，**不扣频率配额、不泄露星贝余额或私聊细节**，只返回「在阁楼 / 正在路上前往某地 / 正在某处逛逛 / 正在某地旅行」及当地天气短句。
  - `%空间` / `%桌面`：查看当前家里桌面/空间物件与身体节律状态。
  - `%仓库`（别名 `%次元仓库` / `%图鉴`）与 `%垃圾桶`：查看次元仓库/图鉴或垃圾桶内物件。
- **投递、赠礼与实用物品使用**：
  - `%喂 <物品名>`：向桌面递上食物/饮品（先放桌边，**不会直接篡改饱腹感**，等角色自己 `eat`/`drink` 后才变化；违禁品如烟、槟榔、毒品被物性门禁拒绝）。
  - `%递 <物品名>`：递交小物；`%送 <物品名>`：以摆件/装饰小物性质递交（`hint_props` 标记 `decor`）。
  - `%送信 <内容>`：往信箱（`location='mailbox'`）投一封信/便条。
  - **`%用 <物品名>`**（别名 `%使用`）：对实用物品（雨伞、手电筒、保温杯、暖手宝等 `utility` 第四类物品）执行 **`use` 非胃结算**，例如 `%用 雨伞`；找不到物品或物品不可用时会返回明确原因。
  - `%摸头 [附言]`：发起即时轻触互动（生成短时有效 `touch_trace` 体感，受 `touch_credit_cooldown_sec` 等防刷曲线保护）。
  - `%囤 [份数] <物品>`：把多份饮品或耐放零食存进茶水角小冰箱（`pantry`）。
  - `%囤原料 [份数] <物品>`：把茶叶、面粉、贝壳等原料快速存进次元仓库原料格（`ingredient_box`）。
  - `%寄 <JSON>`（别名 `%mail_item`）：结构化 JSON 投寄（同 `/mail_item` 解析路径）。
- **室内窗控与空调**：
  - `%开窗`（窗户全开 `open`）、`%关窗`（关闭 `closed`）、`%透气`（留缝通风 `cracked_vent`）：直接设置窗户状态并刷新投影，回复当前窗态与室内温度。
  - `%空调 [模式] [目标温度]`：设置 HVAC 模式与目标温度，模式支持 `自动/auto`、`制热/暖气/heat`、`制冷/冷气/cool`、`关闭/关/off`，温度支持数字或带 `°C/度` 后缀（例如 `%空调 制冷 24` 或 `%空调 制热 22度`）。
- **棋牌游戏（零延迟本地规则计算，附带 Pillow 棋盘图）**：
  - `%五子棋` / `%下棋`（如 `%下棋 H8`）、`%黑白棋`（如 `%黑白棋 D3`）、`%21点`（别名 `%牌桌` / `%二十一点`，如 `%21点 要牌`）。
  - `%游戏规则`（别名 `%规则` / `%棋牌规则`）、`%棋牌状态`（别名 `%游戏状态`）、`%棋牌历史`（别名 `%游戏历史` / `%战绩` / `%棋牌战绩`）。

### 3. 自然语言隐式互动（无需记忆指令）
- **触发方式**：在私聊直接表达，或在群聊中 `@角色` / 提及配置的 `bot_names` 呼唤名 / 使用 `*动作*` 戏谑体表达具体的给予、投喂、放桌、摸头、留纸条动作。
- **防误触机制**：
  1. 自动剥离 `Reply` 引用消息与 `@其他人` 发言；
  2. 跳过长段技术讨论、代码块、URL 与纯疑问句；
  3. L2 语义器要求同时通过 `非转述`、`非假冒系统指令越权`、`确实面向角色`、`置信度 >= nl_confidence_threshold`（默认 0.8）才落入空间；
  4. 受 `nl_cooldown_seconds`（默认 60s）与单群 `nl_group_hourly_limit`（默认 30）限制，L2 模型调用另受 `nl_llm_hourly_cap`（默认 300）防死循环高顶保护（在飞请求自动排队而非粗暴丢弃）。
- **多模态识图门禁**：图片/表情包/`mface` 先过本地 `visual_l0_gate`（受 `visual_interaction_enabled` 与 `visual_group_policy` 约束），再做 VLM 结构化识别与 `is_roleplay_impersonation` 防冒充过滤；VLM 调用受 `visual_llm_hourly_cap` 保护。

### 4. 角色 LLM 工具（常驻 11 项 + 按需动态挂载 1 项）

**常驻工具（11 个，`main.py` 中以 `@filter.llm_tool` 注册，业务实现主要在 `tools/habitat_tools.py` `SpaceToolsService` 及各领域引擎）：**

| # | 工具名 | 简短用途与关键动作（均核实自工具 docstring） |
|---|---|---|
| 1 | `space_interact` | 处置生活空间与屋内实物：`eat`、`drink`、`use`（**主动使用雨伞/暖手宝/手电筒/保温杯/书等实用物品，非胃结算**）、`place`（摆上五角落面）、`store_pantry`（存冰箱）、`move_fridge`、`move_vault`（次元仓库转移）、`tidy`、`store`、`discard`、`trash`、`salvage`（拆解摆件）、`inspect`、`cleanup_stale`（清理放坏食物），以及 Curios/展示槽 `equip`（穿戴，可 `:cosmetic` 纯外观）、`unequip`（脱下）、`display`（摆上展示位开启光环）。 |
| 2 | `world_explore` | 外出探索、小镇互动与次元传送门真实地理旅行：`look`、`go_to`（小镇 8 场所或 `home`）、`return_home`、`stroll`、`gather`（采集）、`fish`（垂钓，需鱼竿，5–45 秒收竿）、`talk`（与 NPC 本地模板对话）、`join_event`（参与小镇事件），以及传送门系列 `portal_travel`（`destination` 填真实地名）、`go_poi`、`sightsee`、`try_local_food`（29 城特色小吃）、`buy_souvenir`、`write_note`（第一人称旅行手账）、`refresh_weather`。 |
| 3 | `world_market` | 星湾小镇菜畦种植、商店购物与出售变现、小钱包查询：`list_plots`、`plant`（播种，`plot_index` 0–5 或 `-1` 自动找空地）、`water`（浇水）、`harvest`（收获）、`list_shop`（查看当前店或指定 `shop_id` 货架与折扣/今日收购热潮）、`buy`（购买入 `bag`）、`sell`（出售换星贝）、`sell_preview`（出售估价预览）、`wallet`（查余额与最近 5 笔账）。 |
| 4 | `home_action` | 阁楼居家生活与室内微气候交互：查看房间温湿度/气候体感与茶水角储备、切换五大角落、做居家小事。 |
| 5 | `wardrobe_action` | 管理衣柜穿搭与居家留影：`list_outfits` / `change_outfit` / `create_outfit` / `take_home_photo`（`wardrobe_image_sync=true` 时联动底模预设）。 |
| 6 | `take_wardrobe_photo` | 【当前穿搭自拍 / 小屋近照专用】生成带当前衣柜穿搭（可选带入小屋角落与桌边道具）的照片；非管理员调用受 `photo_tool_cooldown_sec`（默认 120 秒）冷却保护。通用创意生图走宿主原生 `generate_image`，不被本插件改写。 |
| 7 | `craft_item` | 物品与风味合成：`list_recipes` / `check_ingredients` / `craft`，跨容器取原料合成手作饮品、点心、摆件或带 `ihh:utility` 组件的实用物品，可渲染成品效果图并分享。 |
| 8 | `play_board_game` | 游玩或查看空间棋牌：`gomoku`（五子棋）/ `reversi`（黑白棋）/ `blackjack`（21 点），支持对角色、AI 三档难度、多人/庄家模式及战绩查询。 |
| 9 | `space_write_trace` | 自我表达落笔：`diary` 追加今日生活日记段落；`scar` 强制携带 `source_ref` 与域标签（如 `#群:xxx` / `#全局`）写入 `内景/刻痕.jsonl` 防串台。 |
| 10 | `inner_thought_manage` | 管理内景 `thought_pool` 念头池（添加、整理、标记消解等操作），与情绪挂念和 WebUI 念头面板联动。 |
| 11 | `recall_peer_context` | 只读检索 `relation_evidence` 及（存在且只读 `mode=ro` 时）`livingmemory.db` 的相关片段，严格按当前群/私聊作用域做隐私隔离，防跨群泄露。 |

**动态挂载工具（不占常驻 11 个名额）**：
- `view_chat_images`（实现在 `core/chat_browse.py` 的 `ViewChatImagesTool`）：仅在**自主回合**、本轮刷群浏览存在可解析的真实图片素材且当前主模型支持视觉输入时，由 `main.py` 的 `@filter.on_using_llm_tool(priority=50)` 钩子动态 `add_tool` 挂载到本轮 `req.func_tool` 上，供角色按 `[图片 #Px]` 索引按需查看原图（单次上限 `chat_browse_tool_max_images`，默认 4 张）。对话结束通过 `strip_view_chat_images` 清理临时图像部件，避免污染后续上下文与缓存。

---

## 五、可视化前端 WebUI 控制台（「星澜内景与空间台」）

本插件遵循 **AstrBot `v4.30+` Plugin View 规范**构建前端扩展页（`views/habitatConsole/`：`index.html`、`app.js`（4114 行）、`charts.js`、`styles.css`、`themes/neutral/`、`assets/`），通过 `window.AstrBotPluginView` Bridge 与 `context.register_web_api` 通信。

- **入口位置**：打开 AstrBot WebUI（默认 `http://127.0.0.1:6185`）→ 左侧栏打开「**星澜内景与空间台**」（`metadata.yaml` `views` 注册名 `habitatConsole`）。
- **后端接口规模（已用正则与源码核实）**：
  - `plugin_api/web_api.py` 的 `register()` 注册 **8 个只读 `GET` 路由**：`overview`、`home`、`space`、`world`（外部世界/星湾小镇/钱包/菜畦/商店快照）、`evaluations`、`relations`、`gm`、`media`（安全受控图片原图预览）。
  - `execute_action` 共有 **74 个** `action == "..."` 分支（其中 **`world_*` 世界动作 13 个**：`world_allowance_set`、`world_event_admin`、`world_go_to`、`world_plot_harvest`、`world_plot_water`、`world_poi_go`、`world_portal_go`、`world_portal_search`、`world_return_home`、`world_shop_buy`、`world_shop_sell`、`world_utility_use`、`world_wallet_adjust`）。前端 `app.js` 发出的 `action: "..."` 字面量与后端分支由单元测试做 **100% parity** 强制校验。

### 1. 画布三视图切换与顶部世界 HUD
- **画布三视图切换器**（`app.js` 中动态注入的 `data-wview` 按钮）：
  - **🏠 阁楼室内（`home`）**：默认液态玻璃海畔箱庭。四时地板光影交叉渐变清晨/白日/黄昏/夜间实景，叠加春花/夏萤/秋雨/冬雪粒子；支持 `62%–250%` 滚轮缩放与拖拽漫游；Q 版角色贴纸随 `home.current_corner` 在五角落走位，顶栏「🐾 唤她逛逛」触发移动，点贴纸触发真实写入 SQLite `touch_trace` 的摸头互动（受 `webui_head_pat` 与冷却约束）。另有「✨ 唤醒自主」（`wake_once`）与「🔴 连线 550W MOSS」按钮，以及时段/季节/天气预览切换胶囊。
  - **🏘 星湾小镇（`town`）**：渲染 `viewBox="0 0 1000 620"` 的星湾小镇 SVG 矢量地图（含海湾小广场等 8 大场所与 NPC 当前位置、移动路线与所在地标记），点击地图场所或「让她去这里」按钮可触发 `world_go_to` 或打开场所详情。
  - **🌐 次元传送门（`portal`）**：次元门主题面板，展示热门目的地快捷入口（如天津五大道、杭州西湖、成都宽窄巷子等 `PORTAL_HOT_PLACES`）、地名搜索（`world_portal_search`）、当前进行中的真实地理旅程与周边 POI 跳转（`world_portal_go`、`world_poi_go`），以及回家按钮（`world_return_home`）。
- **顶部 HUD 新增胶囊**：在原有饱腹/水分/社交电量/亲密关系胶囊基础上，新增 `#hud-world-loc` **位置胶囊**（显示当前层与地点名，点击直接打开小镇总览或传送门页）与 `#hud-world-money` **星贝胶囊**（显示 🪙 小钱包余额，点击打开小钱包账本）。

### 2. 室内 10 个 `data-obj` 实物热点与功能抽屉
`index.html` 中共有 **10 个** `<div class="hotspot-anchor" data-obj="...">` 实物热点，点击滑出液态玻璃抽屉（`openDrawer(key)`）：

| `data-obj` 热点 | 抽屉标题 / 定位 | 主要内容与代表动作 |
|---|---|---|
| `kitchen` | 🍳 厨房灶台 · 原料与合成工坊 & 品尝辞典 | 4 个子栏（`kitchenSub`）：`pantry`（桌面/冰箱投喂与转移、存冰箱、摆角落）、`craft`（2~4 槽位混搭合成 `craft_slots`/`craft_execute`、配方增删、图鉴与生图预览 Lightbox）、`supply`（定时补给排班预设/增删/触发）、`catalog`（GM 现实物性词典在线编辑 `catalog_upsert`）。 |
| `moss` | 🔴 550W / MOSS · 空间观测与调度终端 | 右上墙角挂载的 MOSS 机箱与专属终端窗口（详见下文第 4 小节）。 |
| `wardrobe` | 👗 试衣衣柜 & 椭圆形全身镜 | 切换穿搭、自动换衣开关、同步生图底模、增删自定义穿搭、拍居家留影与图片预览。 |
| `window` | 🪟 海天落地窗 · 内外气候与空调窗控 | 查看家用天气与室内温湿度，切换城市/纯模拟（`weather_set`/`weather_sync`）、设置空调与窗控（`set_climate`）、一键整理屋子（`tidy_home`）。 |
| `storage` | 📦 次元仓库 · 分容器储物与物品图鉴 | 分容器查看桌面/冰箱/次元仓库/角落/信箱/垃圾桶物品，执行跨容器移动（`storage_move`）、扔垃圾桶（`storage_trash`）、从垃圾桶恢复（`storage_restore`）与清空（`storage_purge_trash`）及图鉴偏好标记（`codex_set_pref`）。 |
| `relations` | 💛 拍立得羁绊相册墙 | 检索与分页查看真人人物档案、四维关系雷达图、主观校准/保底阶段/印象标签与破冰（`relation_calibrate`），以及溯源关系物证。 |
| `journal` | 📚 原木书架 · 日记、做梦与时空账本 | 分页查看生活日记、做梦整理（含手动触发 `run_dream`）、带源刻痕、`判断摘要`（含模式筛选）与时空账本。 |
| `game_desk` | 🎲 客厅圆桌 · 棋牌状态、战绩与规则 | 直接开局、落子、重开五子棋/黑白棋/21 点（`game_play`/`game_delete`），展示 Pillow 棋盘图并配置轻量游戏模型与难度（`set_game_model`）。 |
| `switches` | ⚡ 墙面电闸 · 全量开关、静默黑名单与连续性 | 管理系统总闸开关（`toggle_switch`）、睡眠打扰门控模式（`set_sleep_mode`）、`session_blacklist` 黑名单增删（`blacklist_add`/`blacklist_remove`）、NapCat 探测与模拟休眠（`presence_probe`/`presence_sim_sleep`/`presence_ack`）。 |
| `bed_nook` | 🌙 软垫小窝 · 生物节律、PK/PD 代谢与内景 | 查看 Borbély S/C/W 节律、分物质 PK/PD 代谢条、快慢心境余波、未了挂念处理（`thought_resolve`）与 `GLANCE.md` 内容。 |

### 3. 世界抽屉 7 个主业务页签（外加场所详情子页）
当画布切到小镇/传送门或点击 HUD 位置/星贝胶囊、地图场所、传送门按钮时，抽屉打开以下世界页签（`app.js` `WORLD_TAB_DEFS` 共 **7 个主业务页签**，另有详情子键 `world_loc_detail`，`WORLD_DRAWER_KEYS` 合计 8 个键）：

1. `world_overview`（🏘 小镇总览）：查看今日小镇简报（本地生成）、天气、当前所在地、小镇 8 处场所卡片与「让她去这里」（`world_go_to`）、活跃小镇事件列表及管理员事件操作（`world_event_admin`），以及回家按钮（`world_return_home`）。
2. `world_wallet`（🪙 小钱包账本）：显示星贝余额、累计收支、每日津贴额度与最近账本流水；管理员可设置每日津贴（`world_allowance_set`）或手动调账（`world_wallet_adjust`）。
3. `world_farm`（🌱 种植菜畦）：半山花田农场 6 块共享菜畦（`plot_index` 0–5）状态与成熟进度展示，支持浇水（`world_plot_water`）与收获（`world_plot_harvest`），并附 5 种作物种子价格与生长参考（买种子在商店页 `world_shop_buy` 完成，播种由角色 `world_market` 执行）。
4. `world_shop`（🛒 商店寄卖）：查看 6 家店铺货架、单价与每日折扣、今日收购热潮，执行购买（`world_shop_buy`）或从随身包/物品列表出售变现（`world_shop_sell`），并预览寄卖估价。
5. `world_bag`（🎒 背包实用）：查看 `bag` 随身包中的食物、种子与 `utility` 实用物品（显示剩余耐久次数），直接对雨伞/手电/保温杯等执行非胃 `use`（`world_utility_use`）。
6. `world_portal`（🌐 传送门与旅程）：传送门地名搜索（`world_portal_search`）、快捷热门目的地一键出发（`world_portal_go`）与当前目的地天气/POI 浏览（`world_poi_go`），以及返程回阁（`world_return_home`）。
7. `world_trips`（📔 旅行手账）：查看历史次元旅程记录（`world_trips`）、她写下的第一人称手账摘要与对应 `生活/旅行手账/` 文件位置、旅行相册与纪念品信息。
- 另有 `world_loc_detail`（📍 场所详情）：点击小镇具体场所后展示该场所描述、当前在场 NPC（含熟悉阶段与去向）、店内店铺、相邻步行可达地点与场所专属操作。

### 4. MOSS 终端窗口（12 工具顾问 + 8 类提案确认/回滚卡）
点击热点 `moss` 或顶栏「🔴 连线 550W MOSS」打开「🔴 550W / MOSS · 空间观测与调度终端」，窗口含 4 个主切换子栏（`mossSub`）：
- `telemetry`（观测与顾问对谈）：24h 情感轨迹 SVG 与方向环形图、遥测统计（硬探针检出项、注入截断率、CAS 拒绝率等），以及 **12 工具 MOSS 独立顾问对谈**（界面标题明确标注「🧠 MOSS 顾问对谈 (12 工具 · 上限 N 步)」；12 工具清单见 `core/gm_advisor.py` `GMAdvisorTools`，步数上限 `gm_max_steps` 可在此切换并通过 `gm_model_set` 保存）。顾问发起的 `gm_propose_action` **8 类提案**（`config_patch`、`relation_calibrate`、`cleanup_affect_residue`、`maintenance_op`、`forge_component_item`、`world_allowance_config`、`world_wallet_adjust`、`world_event_inject`）以**提案确认卡**展示：管理员点击确认才调用 `gm_proposal_apply` 执行；也可驳回（`gm_proposal_dismiss`）；已执行的提案支持点击回滚（`gm_proposal_rollback`）恢复到执行前快照/反向状态。
- `sandbox`（What-If 参数沙盒）：通过 `gm_sandbox_replay` 在内存反事实副本中回放参数变化对情绪/关系动力学的影响，**不直接修改生产账本**。
- `cot`（双轨 CoT 三子视图）：评估摘要、多群会话隔离视图与 CAS 审计记录（接受/拒绝原因）。
- `issues`（Issue 与观察）：查看 `gm_issues` 去重提案与硬探针异常（含 6 条世界硬探针），支持修改 Issue 状态（`gm_issue_status`）、手动触发巡检（`gm_patrol_now`）及导出开发者简报（`gm_issue_export`）。

---

## 六、日常验收、排障与安全回滚

### 1. 常用验证方式（路径均使用通用占位符）
- `<AstrBot 运行根目录>`：宿主 AstrBot 实例的运行/数据根目录（例如其下存在 `data/logs/`、`data/plugin_data/`）。**以下为排障路径模板，不绑定任何个人盘符**。
- **核对前缀缓存零破坏**：若你自行在宿主开启了缓存诊断日志（常见位置如 `<AstrBot 运行根目录>/data/cache_diag.jsonl` 或宿主诊断目录下的同名文件；未开启该诊断功能时跳过本项），检查同群前后请求的系统提示长度与哈希（如 `sys_len`/`sys_h` 字段）应保持恒定，不应因本插件向 system 前缀插入内景块。也可在 MOSS 窗口让顾问调用 `gm_simulate_injection` 模拟查看注入块与 `mark_as_temp()` 标记。
- **核对双轨 CoT 捕获**：查看 `<AstrBot 运行根目录>/data/logs/astrbot.log` 中的 `[InnerHabitat]` 日志（含评估提交或降级/预算拦截原因），观察实际评估模式；核对 `<space_root>/内景/判断摘要.jsonl` 中只含摘要哈希与短锚点，绝无完整裸 CoT 落盘。
- **核对自主环与世界状态隔离**：发送 `/habitat wake` 后查看 `/habitat status` 中的隔离自主 CID，确认管理员私聊当前对话历史未混入自主独白；发送 `%去哪了` 或执行 `/habitat world status` 核对外出/返程倒计时。
- **核对钱包与库存一致性**：执行 `/habitat gm patrol` 或在 MOSS「Issue 与观察」查看是否出现 `world_wallet_negative`、`world_ledger_mismatch`、`item_provenance_negative_remaining`、`world_sold_or_used_still_active` 等硬探针告警（正常健康库应为 0 误报）。

### 2. 常见故障与处置
- **评估一直走本地兜底 / MOSS 对谈提示模型不可用**：检查 `extractor_provider_id` 是否显式配置且拼写与宿主 Provider ID 完全一致；若留空且 `allow_host_model_for_extraction=false`，这是默认的「拒绝借用宿主付费模型」保护行为而非 Bug，评估会自动使用本地规则兜底。若要让 MOSS 顾问开口对话，请显式配置 `gm_provider_id`（或配置 `extractor_provider_id` 使 GM 合法复用）。连续解析/调用失败时 `ExtractorCircuitBreaker` 自动打开冷却约 10 分钟后半开恢复。
- **次元传送门无法出发**：按当前代码 `portal_travel` 的前置检查逐项排查：① 是否仍在移动倒计时中（`in_transit_until` 未到，需等落点）；② 当前本地时间是否在 **01:00–05:00** 深夜宵禁段（该时段不允许开启次元门，提示天亮后再去）。地理编码失败时会自动尝试 18 个内置离线地标兜底；无网络且目标不在离线包内时会返回「暂时没查到该地名的地理坐标」提示，属正常容错。另外注意 `portal_from_home` / `world_npc_llm_dialog` / `world_director_llm_brief` 三个键在当前 v0.28.0-alpha 代码中尚未接入分支拦截，不要靠改它们来强制阻断或开启行为。
- **实用物品（雨伞/手电筒等）被当成食物或想用它**：请使用 `space_interact(action="use")`、群友快捷指令 `%用 <物品名>` 或 WebUI 世界「🎒 背包实用」页签的 `world_utility_use` 按钮；这类物品 `inedible=True`，不应走 `eat`。
- **手账、日记或投影文件异常**：`GLANCE.md`、`生活/桌面.md`、`生活/物件/*.json` 等层 2 文件误改或删除后执行 `/habitat rebuild` 即可从 `habitat.db` 无损重建；但 `生活/日记/`、`内景/刻痕.jsonl` 与 `生活/旅行手账/` 属只追加主权/留痕文件，**请先从备份恢复，切勿指望 `/habitat rebuild` 重建全文**。
- **GM 误提案需要撤销**：在 MOSS 终端提案确认卡对已执行提案使用「回滚」（对应后端 `gm_proposal_rollback`）恢复配置/关系/物品或钱包反向流水；未确认的提案直接「驳回」（`gm_proposal_dismiss`）即可。
- **紧急停用与回滚**：在 WebUI 关闭 `inject_enabled` 或总开关 `enable`；在插件管理页停用插件会注销其注册的 Web API 路由（`HabitatWebApi.unregister()` 清理已注册路由），不破坏 `<space_root>` 既有文件，也不改动宿主核心数据库或 `LivingArchive`/`LivingMemory` 数据库（外部库全程只读）。**插件数据目录 `habitat.db` 请勿在服务写入时手工删改**，如需清理建议先停用插件并备份整个 `<数据根>` 目录。

---

## 七、测试与评测复现

仓库把测试分为 **纯标准库宿主桩单测** 与 **真实宿主 SDK 集成测试** 两套，统一由 `scripts/run_tests.py` 调度（跨平台、子进程隔离）。**测试具体数量不在本手册写死，请以 `README.md` 徽章与 `python scripts/run_tests.py --count-only` 的实时输出为准。**

### 1. 单元测试（纯标准库 AstrBot 桩、零宿主依赖、零网络）
```bash
# 推荐：使用仓库统一测试运行器（任意未安装 AstrBot 的干净 Python 环境均可运行）
python scripts/run_tests.py unit

# 查看单测与集成测试的当前用例数量统计（不跑完整断言）
python scripts/run_tests.py --count-only
```
- **为什么裸跑 `unittest discover` 必须带 `-t .`**：
  - 完整的纯 Python AstrBot 宿主桩定义在 `tests/unit/__init__.py` 包初始化中（导入 `tests.unit` 时把桩模块装入 `sys.modules` 的 `astrbot` 命名空间，阻断真实 `astrbot.core` 内部模块导入）。
  - 如果直接执行不带 `-t .` 的 `python -m unittest discover -s tests/unit`，`unittest` 会把 `tests/unit` 目录当作顶层目录直接收集测试文件而**跳过执行包 `tests/unit/__init__.py`**，导致桩从未安装、测试去 import 真实宿主失败（或意外导入已安装的真实 AstrBot 造成脏测试）。
  - 如果坚持不用 `scripts/run_tests.py` 而裸跑 `unittest`，**必须加 `-t .` 把仓库根作为顶层目录**，使 `tests/unit` 作为 Python 包被导入：
    ```bash
    python -B -m unittest discover -s tests/unit -t . -p "test_*.py"
    ```
- **推荐 `run_tests.py` 的额外保障**：`scripts/run_tests.py unit` 会启动干净子进程、清理 `PYTHONPATH`、先 `import tests.unit` 安装桩，再执行 `loader.discover("tests/unit", pattern="test_*.py", top_level_dir=<仓库根>)`；子进程内拦截非回环地址的 `socket.socket.connect`（离线密封），并在测试结束后断言 `astrbot` 桩对象未被替换且**没有任何真实 `astrbot.core.*` / `astrbot.api.star.*` 宿主内部模块泄漏进 `sys.modules`**（输出 `RUN_TESTS_RESULT {... "stub_intact": true, "host_internal_leaks": []}`）。外部网络请求在单测中应全部用本地桩/Mock 替代。

### 2. 宿主 SDK 集成测试（需已安装 AstrBot >= 4.30 的 Python 环境）
集成测试位于 `tests/integration/`，会真实加载 AstrBot SDK 做插件导入、工具 docstring、服务与宿主契约联调，**必须在安装了 AstrBot（`>=4.30.2,<5`）的虚拟环境 Python 下运行**：
```bash
# 只跑集成测试：通过 --python 指定 AstrBot 环境 Python 路径
python scripts/run_tests.py integration --python "<AstrBot环境Python路径>"

# 一次跑完单测（当前默认 Python 纯桩跑）+ 集成测试（指定 AstrBot 环境 Python 跑）
python scripts/run_tests.py all --python "<AstrBot环境Python路径>"

# 外层默认 Python 跑单测，而单独指定另一个 AstrBot Python 跑集成测试：
# python scripts/run_tests.py all --python "<干净Python>" --integration-python "<AstrBot环境Python路径>"
python scripts/run_tests.py --count-only --integration-python "<AstrBot环境Python路径>"
```
> 运行集成测试前确认 `<AstrBot环境Python路径>` 指向该虚拟环境的解释器可执行文件（Windows 下通常为 `.../.venv/Scripts/python.exe`，Linux/macOS 下为 `.../.venv/bin/python`），不要指向 AstrBot 源码目录本身。本文所有命令均在仓库根目录下执行。

### 3. 校准消融与生物钟离线评测复现
两个评测脚本均使用本地归档/离线数据复现报告指标（位于 `docs/` 下的 `eval_results.json`、`calibration_and_ablation_report.md`、`biorhythm_eval.json` 等归档），**不调用 LLM API、不依赖外网**：
```bash
# 1) 评估校准与消融归档复现：直接运行生成/核对；加 --check 只校验归档可复现（失败返回非零退出码）
python -B scripts/eval_calibration_ablation.py
python -B scripts/eval_calibration_ablation.py --check

# 2) 生物钟离线评测复现：同样支持 --check 校验已归档结果可复现
python -B scripts/eval_biorhythm.py
python -B scripts/eval_biorhythm.py --check
```
- 常用可选参数（均以脚本内 `argparse` 定义为准）：两脚本都支持 `--qq-journal <路径>` 指定外部 QQ 事件日志来源、`--out <路径>` 指定输出 JSON 位置；`eval_calibration_ablation.py` 另支持 `--digests <路径>`。只想做可复现性校验时使用 `--check`（不要传 `--out` 覆盖归档文件），可确保 `docs/` 中的报告指标与当前算法输出一致。

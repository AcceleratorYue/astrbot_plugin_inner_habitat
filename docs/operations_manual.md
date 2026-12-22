# `astrbot_plugin_inner_habitat` 完整运行与运维手册

- **适用版本**：`v0.23.1-beta.1`（`main` 公开通用发行分支，原版 AstrBot `>= 4.30.2` 零补丁开箱即用）
- **开源默认数据根**：`data/plugin_data/astrbot_plugin_inner_habitat/habitat.db`（`SCHEMA_VERSION = 10`，含 `item_codex` 图鉴与双室 PK/状态效果字段）与 `.../space/`（默认内置零依赖原生 **WebGL 3D 沙盒箱庭**，支持配置 `persona_name` / `theme_id` / 自定义 2D `themes/<id>/`）

---

## 一、环境前置与安装部署

### 1. 宿主前置要求
- **AstrBot 版本**：**原版 `>= 4.30.2` 开箱即用（零核心补丁硬依赖）**。
- **辅助评估模型**：留空 `extractor_provider_id` 时自动读取宿主聊天 Provider 链并带 `call_llm_with_safe_fallback` 串行回退；亦可显式指定轻量高速模型。若彻底无可用模型，插件安全降级为“仅记录空间物理事件、停用辅助评估”，不影响主聊天。
- **数据落盘**：默认存储于 `StarTools.get_data_dir()`（`data/plugin_data/astrbot_plugin_inner_habitat/`）；如需映射至独立工作区目录可填 `space_root`。

### 2. 部署与校验步骤
```bash
# 安装至 AstrBot data/plugins/ 后运行全套离线与集成测试：
python -m unittest discover -s tests/unit -p "test_*.py" -v
python -m unittest discover -s tests/integration -p "test_*.py" -v
```

---

## 二、空间目录与三层数据所有权（重要）

默认数据根目录位于 `data/plugin_data/astrbot_plugin_inner_habitat/`（如配置了 `space_root` 则工作区落盘在指定目录），严格遵守以下三层边界，**绝不覆盖角色既有工作区数据与用户创作**：

| 层级 | 目录 / 文件 | 所有权与维护规则 |
|---|---|---|
| **层 1：唯一事实源（SSOT）** | `data/plugin_data/astrbot_plugin_inner_habitat/habitat.db`<br>`<space_root>/生活/时间线/YYYY-MM.jsonl` | 数据库以 SQLite WAL 模式事务写入；`.jsonl` 为纯追加（append-only），严禁人为直接编辑消费态。 |
| **层 2：幂等衍生投影（可删重建）** | `GLANCE.md`（≤800 字总览）<br>`生活/桌面.md`、`生活/身体与节律.json`<br>`生活/信箱/*.md`、`生活/物件/*.json`<br>`内景/人.json`、`内景/念头池.md` | 完全由 SSOT 派生。即使误删整批层 2 文件，执行 `/habitat rebuild` 或在 WebUI 点击「重建投影」即可 100% 恢复。 |
| **层 3：角色自主主权区（永不覆盖）** | `EXTRA_PROMPT.md`（AstrBot 原生读入）<br>`skills/<名>/SKILL.md`（AstrBot 原生加载）<br>`生活/日记/YYYY-MM-DD.md`<br>`内景/刻痕.jsonl`、`内景/判断摘要.jsonl` | 插件只在缺失时建立空文件或按工具指令追加行，**永远不会覆盖**已有内容。既有业务目录零触碰。 |

---

## 三、完整配置说明（`_conf_schema.json`）

可在 AstrBot WebUI 插件设置页可视化修改：

| 配置项 | 默认值 | 说明与调优建议 |
|---|---|---|
| `enable` | `true` | 插件总开关；关闭后所有钩子、注入、时钟均静默放行。 |
| `inject_enabled` | `true` | A/B 对照开关；关闭时仅记录事件与评估，不向主模型注入 `<inner_habitat_context>`。可用 `/habitat ab on|off` 热切。 |
| `inject_minimal_when_neutral` | `false` | 中性平稳且桌面为空时是否注入极简占位；日常建议 `false` 省 token，测缓存一致性时可开 `true`。 |
| `persona_name` / `world_name` | `""` / `""` | 自定义人格称谓与空间屋名（留空时自动从宿主 `PersonaManager` 读取默认人格）。 |
| `theme_id` | `"neutral"` | WebUI 主题包 ID；内置 `neutral` 默认使用 **原生 WebGL 3D 沙盒/箱庭**（`scene3d.js`，零 SVG 房间贴图），也可在 `plugin_data/.../themes/<id>/` 放入自定义 2D 图片主题包。 |
| `bridge_companion_plugins` | `true` | 向可选生态伴随插件（`attention_gate` / `reply_budget` / `suanle_bushuo`）在 `on_message` 广播生物钟调制信号；在 AstrBot 4.30.5+ 中同时优先通过官方插件间服务协作（`quiet-status` / `special-days` / `image-generation`）。 |
| `space_root` | `""` | 留空自动落盘于 `plugin_data/astrbot_plugin_inner_habitat/space/`；若宿主启用了工作区映射可填自定义路径。 |
| `admin_qq` / `admin_umo` | `""` / `""` | 留空时仅信任宿主 `event.is_admin()` 且不唤醒跨端自主回合；启用 M3 时填入管理员个人会话 UMO（兼容任意平台前缀）。 |
| `max_inject_chars` | `680` | 每轮临时注入上限字数；采用 `core > spatial > trim` 三级裁剪，优先保障心情余韵、未了挂念、饮食状态效果与微气候体感不被截断。 |
| `extraction_mode` | `significant_only` | `significant_only`（推荐默认，省去普通水群闲聊辅模型调用）/ `every_turn`（逐轮全量评估）/ `every_n_turns`（每 N 轮）。 |
| `extraction_every_n` | `1` | `every_n_turns` 模式下的步长。 |
| `extractor_provider_id` | `""` | 留空自动复用宿主 `functional_provider_id`（支持 `select_provider` 下拉选择）；升级丢失 C2/C4 时可手填备用 Provider ID。 |
| `nl_interaction_enabled` | `true` | 开启群聊/私聊自然语言投喂与动作解析（L1 本地预筛 + L2 四否决确认）。 |
| `nl_cooldown_seconds` | `60` | 同一普通成员触发空间互动的冷却秒数（管理员不受限）。 |
| `nl_group_hourly_limit` | `30` | 单群每小时自然语言/快捷空间互动上限（防刷技术护栏）。 |
| `nl_confidence_threshold` | `0.80` | L2 动作确认最低置信度门槛。 |
| `bot_names` | `[]` | 群聊自然语言互动识别用的角色呼唤名（留空仍支持 `@机器人` 与 `*动作*` 触发）。 |
| `autonomous_enabled` | `false` | M3 自由自主生活环定时轮询开关（可用 `/habitat auto on|off` 热切）。 |
| `autonomous_poll_minutes` | `15` | 内生时钟检查物理解衰与内生冲动的周期（分钟）。 |
| `autonomous_min_interval_minutes` | `45` | 两次自动唤醒间的最小技术防抖间隔（分钟）。 |
| `autonomous_idle_guard_seconds` | `180` | 管理员刚发完消息多少秒内不抢跑自主回合（防锁竞争）。 |
| `autonomous_max_turns_per_cid` | `24` | 单个隔离自主会话轮数上限，达到后自动轮转至新 `autonomous_cid`。 |
| `dream_cycle_enabled` | `true` | 夜间睡眠时段自动运行做梦重评整理与 `LivingMemory` 联动。 |
| `sleep_start_hour` / `sleep_end_hour` | `0` / `6` | 生物钟默认夜间睡眠区间（同时耦合 `quiet_hours` 夜间宵禁方案）。 |
| `biorhythm_enabled` | `true` | 开启 Borbély 双过程生物钟、社交电量与多插件行为调制闭环。 |
| `sleep_behavior_mode` | `adaptive` | 睡眠期非紧急来信响应模式：`adaptive`（首次迷糊短答后引导 `keep_silent`，正事照常唤醒）/ `soft_only`（仅缩篇幅）/ `deep_rest_gate`（睡中再次闲聊直接本地挂起）。 |
| `home_space_enabled` | `true` | 开启五角落家感拓扑、物品溯源摆件与动态天气光影。 |
| `wardrobe_image_sync` | `true` | 开启衣柜穿搭与 `astrbot_plugin_image_generation` 联动（同步换装底模并自动补全居家生图现场）。 |
| `game_use_light_model` | `true` | 游戏回合默认改用轻量小模型降低多回合开销。 |
| `game_provider_id` | `""` | 游戏专用模型（**独立设置，不与评估模型绑定**；留空自动挑选宿主轻量模型）。 |
| `game_default_gomoku_difficulty` | `"hard"` | 五子棋 PVE 默认难度档位：`normal` / `hard` / `master`。 |
| `presence_monitor_enabled` | `true` | 开启全协议端（OneBot/NapCat、Telegram、Discord、飞书、钉钉、企微、Satori、KOOK、QQ官方、WebChat 等）断连探测与整机休眠连续性检测。 |
| `hibernation_min_gap_seconds` | `180` | 整机停摆超过多少秒计为“休眠”（默认 180s 过滤常规热重载）。 |
| `napcat_offline_block_outbound` | `true` | 外部协议端离线期间拦截自主环向对应离线通道外发并转入念头池（配置键保持向后兼容）。 |
| `gm_provider_id` | `""` | GM 巡检与顾问子智能体专用模型 ID（留空时复用 `extractor_provider_id`）。 |
| `gm_patrol_enabled` | `true` | 开启 GM 定期遥测健康巡检与去重 Issue 提案。 |
| `gm_patrol_hour` | `23` | GM 每日例行健康体检总结的本地小时（0~23）。 |
| `gm_max_steps` / `gm_tool_call_timeout` | `16` / `30` | GM 顾问单轮最大工具调用步数（`4~40`）与单步超时秒数（可在 WebUI 终端实时调节）。 |
| `weather_mode` | `"auto"` | 气候天气模式：`auto`（填入城市即走 Open-Meteo 实时天气，留空纯模拟）/ `pure_sim`（强制纯函数四季昼夜温差模拟）。 |
| `weather_city` | `""` | 实时天气城市名（默认留空跑纯函数四季昼夜模拟；填入城市名即同步 Open-Meteo 免 Key 气象）。 |
| `weather_lat` / `weather_lon` | `0.0` / `0.0` | 可选精确经纬度（留 0 时自动根据 `weather_city` 解析）。 |
| `session_blacklist` | `[]` | 会话黑名单列表（支持完整 UMO / `group:群号` / `user:QQ号` / 纯群号），命中后彻底隔离不注入不评估不外发。 |
| `visual_interaction_enabled` | `true` | 开启图片、表情包与 `mface` 多模态空间互动识别。 |
| `visual_group_policy` | `directed_only` | `directed_only`（群聊仅 `@Bot`、点名或带互动语境时识图）/ `off`（仅私聊识图）。 |
| `supply_scheduler_enabled` | `true` | 开启定时空间补给、茶水角多份储物与缺水缺食兜底补给。 |
| `debug_log` | `true` | 输出评估提交、NL 落盘与注入摘要日志。 |

---

## 四、指令与交互协议速查

### 1. 管理员管控指令（`/` 开头）
- `/habitat status`：查看插件版本、开关、辅助模型状态、熔断器、双轨 `cot / overt / cas_rejected` 统计与当前 `state_version`。
- `/habitat mood`：查看当前非数值化心境余韵、活跃关切切面、未了挂念、当前会话 ToM/分寸与异稳态调节状态。
- `/habitat bio`：查看实时睡眠压力 $S$、昼夜节律 $C$、起床惯性 $W$、社交电量、`reply_desire`、篇幅缩放、群插话阈值偏移与当前睡眠模式。
- `/habitat home`：查看当前所在角落、窗外天气光影、屋子整洁度、摆件溯源与茶水角多份储备。
- `/habitat wardrobe [list|sync|change <名>|photo]`：查看/切换当前穿搭、向 `astrbot_plugin_image_generation` 同步换装底模与预设，或现场拍一张带穿搭与屋景的自拍。
- `/habitat craft [list|ingredients|make <id>|render <id>]`：查看原料储物箱与合成配方、手动合成，或合成并渲染成品效果图。
- `/habitat game [rules|status|history|gomoku|reversi|blackjack] [参数]`：查看空间明文游戏规则、当前牌面状态、战绩历史或直接开局/落子试玩。
- `/habitat presence [status|probe|ack|sim_sleep <分钟>]`：查看多协议端在线状态与休眠记录、手动探测一次、清除盲区提醒或注入模拟休眠做测试。
- `/habitat blacklist [list|add|remove] [UMO或群号]`：管理会话黑名单（不填目标时默认作用于当前所在会话）。
- `/habitat relation [view <QQ>|pin <QQ> <阶段>|label <QQ> <标签>|calm <QQ>]`：查看人物多维关系轴或进行主观校准/抚平裂痕。
- `/habitat gm [patrol|issues|report <issue_id>]`：查看 GM 活跃 Issue 提案箱、立即触发 GM 体检或导出指定 Issue 的开发者简报。
- `/habitat guide`（或 `/habitat 说明书`）：**面向所有群友开放**，按当前 `PersonaProfile` 实时绘制并发送互动说明书海报图。
- `%囤原料 [份数] <物品>`：快速把茶叶、鲜奶、面粉、贝壳、丝带等原料存进原料储物箱。
- `%五子棋 [角色|普通|进阶|大师|摆擂|应战|状态|提示]` / `%黑白棋 [角色|摆擂|应战|坐标|状态|提示]` / `%21点 [单挑|多人|抽庄|上桌|发牌|要牌|停牌|开牌|状态]` / `%棋牌状态` / `%棋牌历史` / `%游戏规则`：零延迟直接在群内或私聊游玩并接收 Pillow 渲染图。
- `/habitat supply [list|preset|run|toggle|remove]`：管理定时补给排班规则（`/habitat supply preset` 可一键导入四条常用早晚补水/点心/低水位兜底预设）。
- `%囤 [份数] <物品>`：快速把多份饮品或耐放零食存进茶水角小冰箱。
- `/habitat glance`：查看当前 `space/生活/GLANCE.md` 实时缩略总览。
- `/habitat rebuild`：从 SQLite SSOT 立即重建全部衍生投影文件。
- `/habitat ab on|off`：在线切换临时体感注入（A/B 对照）。
- `/habitat auto on|off`：在线启停 M3 自由自主生活环。
- `/habitat wake`：手动触发一次隔离会话 `background_task` 自主生活回合（不设强制发言，由她自由选择整理空间或跨窗说话）。
- `/habitat dream`：手动触发一次夜间做梦重评整理（生成 `生活/做梦/YYYY-MM-DD.md`、因果消解可重评债务并联动 `LivingMemory` 每日整理）。
- `/habitat quiet [群号或UMO]`：精确诊断指定群组及管理员当前的静默规则命中情况（区分白名单群、工作日豁免群及管理员全豁免）与昼夜生物钟阶段。
- `/habitat test_event [物品名]`：写入一条可控物理投喂测试事件并刷新投影。
- `/mail_item <JSON>`（或 `%寄 <JSON>`）：管理员结构化投寄包裹（兼容物品草案格式，自动剥离预设情绪台词，只留物理特征与可供性）。

### 2. 群友/日常快捷指令（`%` 开头，不吞无关 `%` 命令）
- `%互动说明`（别名 `%怎么玩` / `%空间说明` / `%说明书`）：零延迟发送按当前人设实时渲染的**《群友互动说明书》**海报图。
- `%喂 <物品名>`：向桌面递上食物/饮品（经统一 `ItemResolver` 解析 `namespace:id` 与 `#tags`，奇物自动隔离进次元仓库，**不会直接篡改饱腹感**，等她自己 `eat`/`drink` 后才变化；严禁毒品、槟榔、香烟/电子烟及危险爆炸物）。
- `%递 <物品名>` / `%送 <物品名>`：递交小物或摆件（`%送` 优先识别为可陈列摆件）。
- `%仓库` / `%次元仓库`：查看 6 容器储物总览（桌面/冰箱/次元仓库/角落/信箱/垃圾桶与图鉴计数）。
- `%图鉴`：查看永久保留的 `item_codex` 物品收集图鉴（含累计收到/消耗与投喂达人）。
- `%垃圾桶`：查看近期清理防误删缓冲列表（5 格上限，支持 WebUI 一键撤回恢复）。
- `%开窗` / `%关窗` / `%透气`：调节小屋窗扇三档状态，联动室内 RC 热力学与湿气交换。
- `%空调 [自动|制热|制冷|关闭] [目标温度]`：调控室内 HVAC 模式与目标温度（`16~30°C`）。
- `%摸头 [附言]`：发起即时轻触互动（生成短时有效 `touch_trace` 体感）。
- `%送信 <内容>`：往 `生活/信箱/` 留一封便条。
- `%空间` / `%桌面`：查看当前桌面上摆着的东西、室内外温度与客观躯体节律。

### 3. 自然语言隐式互动（无需记忆指令）
- **触发方式**：在私聊直接表达，或在群聊中 `@机器人` / 提及配置中的 `persona_name` 或 `persona_aliases` / 使用 `*动作*` 戏谑体表达具体的给予、投喂、放桌、摸头、留纸条动作（如 `“@机器人 给你带了盒草莓大福，放桌角啦”`）。
- **防误触机制**：
  1. 自动剥离 `Reply` 引用消息与 `@其他人` 发言（群友转述昨天喂饭、或者对别人说的话一律忽略）；
  2. 跳过长段技术讨论、代码块、URL 与纯疑问句；
  3. L2 语义器要求同时通过 `非转述`、`非假冒指令越权`、`确实面向角色`、`置信度 >= 0.80` 才落入空间；
  4. 与主回复同时触发时短等最多 `800ms`，L2 落地后当轮立即可见。

### 4. 自主工具（LLM Tools）
- `space_interact(action, target_event_id, target_surface, portions, note)`：`eat / drink / place / store_pantry / move_fridge / move_vault / tidy / store / discard / trash / salvage / inspect / cleanup_stale`，带动作觉察校验；`eat/drink` 时才真实更新饱腹度、水分与双室 PK/状态效果。
- `home_action(action, corner, activity, hvac_mode, hvac_target_c, window_state)`：`check_room / check_pantry / move_corner / do_ritual / set_hvac / set_window`，切换小屋五大角落、查看室内微气候或开关空调窗户。
- `wardrobe_action(action, outfit_name, outfit_prompt, preset, extra_prompt)`：`list_outfits / change_outfit / create_outfit / take_home_photo` 管理衣柜穿搭。
- `take_wardrobe_photo(extra_prompt, include_home_scene, include_desk_props, outfit_name, preset, aspect_ratio)`：【当前穿搭自拍 / 小屋近照专用】显式生成带当前衣柜穿搭（可选是否带入小屋角落与桌边小道具）的自拍或生活照；通用创意/参考图生图直走原生 `generate_image`。
- `craft_item(action, recipe_id, render_image, share_in_reply)`：`list_recipes / check_ingredients / craft`，跨容器（含原料储物箱与次元仓库）检索并消耗原料制作手作饮品/点心/摆件/衣物，支持直接渲染效果图与分享。
- `play_board_game(action, game_type, move, mode, difficulty)`：游玩或查看空间 `gomoku / reversi / blackjack`（支持与当前角色对战、`vs_bot` 三档难度、`pvp` 擂台、`solo_1v1`、角色坐庄多人桌与荷官抽庄多人桌）。
- `space_write_trace(content, trace_type, source_ref, scope_tag)`：`diary` 写入今日生活日记；`scar` 强制携带 `source_ref` 与域标签（`#群:xxx` / `#全局`）写入 `刻痕.jsonl`。
- `inner_thought_manage(op, content, urge_reason, thought_id)`：管理 `念头池`。
- `recall_peer_context(target_query, limit)`：只读检索 `relation_evidence` 及 `livingmemory.db`（严格按 `mode=ro` 与群/私聊作用域隐私隔离）。

---

## 五、可视化前端 WebUI 控制台（「内景与生活空间台」WebGL 3D 沙盒箱庭）

本插件严格遵循 **AstrBot `v4.30+` Plugin View 规范**构建前端扩展页（`views/habitatConsole/`，通过 `window.AstrBotPluginView` Bridge 与 `context.register_web_api` 通信，支持 **61 项**后端动作全量联动）：
- **入口位置**：打开 AstrBot WebUI（默认 `http://127.0.0.1:6185`）→ 左侧栏打开「**内景与生活空间台**」。
- **零依赖原生 WebGL 3D 沙盒/箱庭体验（`scene3d.js`）**：
  - **完整室内 + 室外街景 + 天穹日月星**：移除内置 2D SVG 房间与角色贴图（仍保留用户自装 2D 图片主题包 `bridge_media` 回退兼容）；实时渲染浮空阁楼木屋及四周沿海街景（人行道、车道与斑马线、夜间路灯、3 栋坡顶邻里小屋与炊烟、长椅、邮筒、白栅栏、海湾帆船与旋转光束灯塔），内置解析级太阳/无缝新月/星空天穹 Shader；
  - **鲜明四季 × 软体积云 × 零雨雪入室**：春樱/夏绿/秋枫/冬雪四季鲜明；6 档 Fresnel 羽化体积云量梯度（晴 `8%` / 多云 `35%` / 阴 `74%` / 雪 `82%` / 雨 `90%` / 雷 `98%` 含室外 3D 分叉闪电）；WebGL 3D 模式下自动停用全屏 2D 天气叠层，雨雪花瓣落叶严格裁剪在室外区域，绝不落入室内；
  - **交互式 3D 视角与伴侣角色**：支持左键拖拽旋转 3D 视角、滚轮缩放、视角复位；3D 伴侣随 `home.current_corner` 在屋内五个角落间平滑走位，**直接点击角色**可触发摸头跳跃/爱心动画、真实写入 `touch_trace` 并执行 `60s` 持久化防刷冷却。
- **3D 投影直连的 10 大功能抽屉（点击屋内对应家具即滑出）**：
  1. **🍳 厨房灶台 & 冰蓝小冰箱**：四个子栏覆盖 **投喂与冰箱**（`eat`/`drink`/存冰箱/摆到五角落/投喂测试）、**工坊与配方**（`2~4` 槽位仿饥荒混搭合成、星砂夜灯、物性继承与翻车、图鉴增删与生图 Lightbox）、**定时补给排班**（预设导入/增删改/触发）以及 **GM 现实物性词典**（`25+` 条目点击可在线编辑 `catalog_upsert`）。
  2. **📦 次元仓库 · 分容器储物与图鉴**：管理 6 大容器（客厅桌面 `8` / 小冰箱 `16` / 次元仓库 `64` / 五角落摆件 `20` / 空间信箱 `12` / 垃圾桶撤销缓冲 `5`）与永久 `item_codex` 图鉴；支持一键清过期/清奇物、跨容器转移、摆件拆解回收（`salvage_decor`）、撤回恢复与偏好标记。
  3. **🔴 右上墙角 GM 观测终端**：内含 **观测与对话**（24h 情感轨迹、方向环形图、11 工具 GM 独立顾问对谈与 Agent 级轮次定位 rail、可配 `gm_max_steps` 与 Phase 3 提案确认卡）、**What-If 参数沙盒**（内存反事实历史回放）、**双轨 CoT 三子视图**（评估摘要 / 多群隔离 / CAS 审计）及 **Issue 与观察**（支持导出开发者简报）。
  4. **👗 试衣衣柜 & 椭圆形全身镜**：切换穿搭（含 `thermal_clo` 保暖系数联动自动换衣）、节奏随换开关、通过 `image-generation` 服务同步换装底模、增删自定义穿搭、站到镜前拍居家留影及 Lightbox 原图预览。
  5. **🪟 晴风拱形落地窗（室外气候 + HVAC/窗控）**：查看当前四季/Open-Meteo 实时温湿度与云量、手动即时同步、切换城市或强制纯模拟模式，并直接调控室内空调模式（`auto / heat / cool / off`）、目标温度（`16~30°C`）与窗扇三档（`closed / cracked_vent / open`），联动 3D 开窗动画与空调气流。
  6. **📚 原木大书架**：分页查看 `生活日记`、`做梦整理`（含手动触发做梦）、`带源刻痕` 与带月份/类型筛选的 `时空账本`。
  7. **💛 拍立得羁绊相册墙**：检索与分页查看人物档案、每行内嵌四维关系雷达图，以及「主观校准」（保底阶段、主观标签、印象笔记与 `reset_arc` 破冰）。
  8. **🎲 客厅圆桌棋牌观察台**：三栏展示 **当前牌桌与累计战绩**（缩略图放大预览、清理存档与轻量模型路由配置）、**历史战绩** 与 **规范化 `%` 游戏指令与规则书**。
  9. **🌙 软垫小窝**：查看 Borbély 睡眠压力 S/C/W、**12 种 MC 风格状态效果栏卡片**（自适应明暗对比、等级与倒计时条）、**双室 PK 吸收/代谢条**（`gut_depot -> plasma`）、快慢心境余波、未了挂念与 `GLANCE.md`。
  10. **⚡ 墙面电闸控制箱**：管理全量 **13 项系统总闸开关**（含 `bridge_companion_plugins` 伴随桥接与 Theme Pack 换肤）、**宿主能力探测矩阵**（6 项伴随插件与宿主 API 实时状态）、夜间睡眠打扰门控模式（`adaptive` / `deep_rest_gate`）、`session_blacklist` 黑名单与 `quiet_hours` 逐条拉黑，以及多协议端连通 / 整机休眠连续性探测与模拟。

---

## 六、生物钟联动原理与外部伴随插件兼容手册

### 1. 通用版内在闭环（零外部依赖也可独立生效）
1. **核心算子（`core/biorhythm.py`）**：每轮对话或定时轮询根据时间差推进稳态睡眠压 $S(t)$、昼夜节律 $C(t)$、起床惯性 $W(t)$ 与社交电量 $E_{\text{social}}(t)$，叠合 `ItemCatalog` 7 维度物质代谢后输出 7 态相态、`reply_desire`、`budget_scale`、`attention_threshold_offset` 与 `silence_tendency`。
2. **原生行为控制**：
   - **体感注入（`Projector`）**：在 `<inner_habitat_context>` 临时块渲染当前身体节律与说话节奏提示，零数值暴露；
   - **睡眠挂起门控（`sleep_behavior_mode`）**：`deep_rest_gate` 下熟睡期被吵醒 1 次后的非紧急闲聊直接 `event.stop_event()` 本地静默；`adaptive` 下与伴随插件配合温和引导休息；`soft_only` 仅保留软性语气/篇幅调节；
   - **内置夜间宵禁（`QuietHoursResolver`）**：未装 `astrbot_plugin_quiet_hours` 时自动按 `sleep_start_hour`..`sleep_end_hour` 认定夜间安静时段；
   - **夜间整理循环（`circadian.py`）**：到点自动归档当日前期流水日记、执行梦境重评并清理可重评情绪债务。

### 2. 外部生态插件兼容矩阵与 `event.extra` 契约

在 AstrBot 中通过 `CapabilityMatrix.probe(context)` 自动识别可选伴随插件，并在 `bridge_companion_plugins=true` 时经由 `event.set_extra(...)` 广播以下信号：

| Extra 键名 | 写入阶段与优先级 | 类型与范围 | 消费插件与行为规范 |
|---|---|---|---|
| `_habitat_biorhythm_phase` | `on_message@10`<br>`on_llm_request@5000` | `str`（7 相态） | `attention_gate`（写入诊断日志/详情）；观测调试 |
| `_habitat_reply_desire` | `on_message@10`<br>`on_llm_request@5000` | `float` `[0.05, 1.0]` | 综合回复欲望基准（供扩展消费方参考） |
| `_habitat_threshold_offset` | `on_message@10`<br>`on_llm_request@5000` | `float` `[-0.15, +1.50]`（紧急为 `0.0`） | **`astrbot_plugin_attention_gate`**：在 `_thresholds_for_state` 读取并钳位 `[-0.30, +1.80]`，作用于 `reply_value`/`question_reply_value`/`continuation_reply_value`/`impulse_reply_value`（下限 `0.60`，点名 Bot 豁免） |
| `_habitat_budget_scale` | `on_message@10`<br>`on_llm_request@5000` | `float` `[0.35, 1.20]`（紧急为 `1.0`） | **`astrbot_plugin_reply_budget`**：缩放 `casual` 与 `direct` 目标/上限字数（`[0.35, 1.30]` 钳位，**`task` 任务模式豁免**） |
| `_habitat_is_emergency_or_task` | `on_message@10`<br>`on_llm_request@5000` | `bool` | 标记正事/故障/指令保护 |
| `_habitat_sleep_silence_nudge` | `on_llm_request@5000` | `""` / `"mild"` / `"strong"` | **`astrbot_plugin_suanle_bushuo`**（`not must_reply` 时拼入 `<suanle_silence_policy>`）与 **`reply_budget`**（`strong` + 非 `task` 强化 `keep_silent` 提示） |
| `_habitat_sleep_silence_reason` | `on_llm_request@5000` | `str`（中文说明） | **`astrbot_plugin_suanle_bushuo`** 拼入睡意/暗面休息语境 |

- **其它伴随插件说明**：
  - `astrbot_plugin_quiet_hours`：实时读取或文件兜底其分群白名单、工作日规则与管理员全豁免；
  - `astrbot_plugin_livingmemory`：夜间深睡整理期可调用其每日归纳，检索 tool 严格走只读 `mode=ro` + 会话域隔离；
  - `astrbot_plugin_image_generation`：衣柜支持一键写入换装底模/穿搭预设，`take_wardrobe_photo` 自动注入当前服装与屋景。
- **零侵入边界**：任何外部伴随插件均可独立安装或卸载；若被卸载、禁用或配置不开启耦合，双方插件均自动回落至默认独立行为，不会报错中断对话。

---

## 七、日常验收、排障与安全回滚

### 1. 常用验证方式
- **核对前缀缓存零破坏**：开启 `inject_minimal_when_neutral` 后对比同会话前后请求 `system_prompt` 与上下文长度，确认注入只以 `TextPart.mark_as_temp()` 挂载而不污染系统前缀。
- **核对双轨 CoT 捕获**：查看 `astrbot.log` 中的 `[InnerHabitat] 评估提交成功`，观测 `mode=cot` 与 `mode=overt_appraisal` 比例；核对 `<space_root>/内景/判断摘要.jsonl` 仅存 `cot_sha1` 与短锚点，绝无完整裸 CoT 落盘。
- **核对自主环与伴随插件状态**：打开 WebUI「⚡ 墙面电闸 → 宿主能力探测矩阵」确认当前伴随插件识别情况；执行 `/habitat bio` 查看实时 `reply_desire`、`budget_scale` 与 `threshold_offset`；执行 `/habitat wake` 与 `/habitat status` 确认 `隔离自主CID` 与管理员主对话严格隔离。

### 2. 常见故障与处置
- **辅助评估报不可用**：确认 `cmd_config.json` 中模型配置与 `functional_provider_id` 可达，或在插件配置页指定 `extractor_provider_id`；连续 3 次失败熔断后会在 10 分钟后自动半开探测恢复。
- **桌面物件卡住或衍生文件被误改**：删除错误投影后执行 `/habitat rebuild` 即可由 `habitat.db` 无损重建。
- **紧急停用与回滚**：在 WebUI 关闭 `inject_enabled`、`bridge_companion_plugins` 或总开关 `enable`；卸载或停用插件会立刻反注册全部路由与定时任务，不破坏既有工作区或伴随插件数据库。

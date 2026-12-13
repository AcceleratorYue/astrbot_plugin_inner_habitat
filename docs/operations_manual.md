# `astrbot_plugin_inner_habitat` 完整运行与运维手册

- **适用版本**：`v0.21.6-alpha`（`xinglan` 专属版分支，AstrBot `>= 4.30.0`）
- **开源默认数据根**：`data/plugin_data/astrbot_plugin_inner_habitat/habitat.db` 与 `.../space/`（如本机宿主显式配置了 `space_root: D:\XingLan_Space`，则沿用配置路径）

---

## 一、环境前置与安装部署

### 1. 宿主前置要求
- **AstrBot 版本**：`>= 4.30.2`（需完整具备 `TextPart.mark_as_temp()`、`run_context.messages`、`AgentWakeupEvent` 与 `PluginPageService` `views/` 支撑）。
- **辅助评估模型**：插件优先复用宿主 `provider_settings.functional_provider_id`（本机为 `starryapi_minimax/MiniMax-M3.1-Flash` 及备选链）。若未配置或升级丢失相关补丁，请在插件配置项填写 `extractor_provider_id`；二者均缺失时，插件自动降级为“仅记录空间物理事件、停用辅助模型评估”而不影响主聊天。
- **工作区补丁（C14）**：本机已完成 `D:\XingLan_Space` 根映射（管理员私聊落根，群与非管理员私聊落 `member_workspace/`）。

### 2. 部署与热更新步骤
```bash
PY="C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Scripts/python.exe"
SRC="/c/Users/23942/OneDrive/Desktop/QQbot/plugins/astrbot_plugin_inner_habitat"
DST="/d/QQbot/astrbot/data/plugins/astrbot_plugin_inner_habitat"

# 1. 编译与全套离线回归
cd "$SRC" && "$PY" -m py_compile main.py core/*.py tools/*.py plugin_api/*.py
for t in tests/test_m*.py tests/test_webui_offline.py; do "$PY" "$t"; done

# 2. 同步运行文件（不拷贝 .git / tests / data）
mkdir -p "$DST/core" "$DST/tools" "$DST/plugin_api" "$DST/views/habitatConsole"
for f in main.py metadata.yaml _conf_schema.json requirements.txt README.md CHANGELOG.md LICENSE; do cp "$SRC/$f" "$DST/$f"; done
cp "$SRC"/core/*.py "$DST/core/"
cp "$SRC"/tools/*.py "$DST/tools/"
cp "$SRC"/plugin_api/*.py "$DST/plugin_api/"
cp "$SRC"/views/habitatConsole/* "$DST/views/habitatConsole/"
```
随后在 AstrBot WebUI「插件管理」点击重载，或通过 `POST http://127.0.0.1:6185/api/v1/plugins/astrbot_plugin_inner_habitat/reload` 热加载（**注意**：不要调用 `/api/v1/plugins/reload` 传 `{"name":...}`，该接口要求 `plugin_id` 键）。

---

## 二、空间目录与三层数据所有权（重要）

插件落户于 `D:\XingLan_Space`，严格遵守以下三层边界，**绝不覆盖星澜自有创作和既有工作区数据**：

| 层级 | 目录 / 文件 | 所有权与维护规则 |
|---|---|---|
| **层 1：唯一事实源（SSOT）** | `data/plugin_data/astrbot_plugin_inner_habitat/habitat.db`<br>`D:\XingLan_Space\生活\时间线\YYYY-MM.jsonl` | 数据库以 SQLite WAL 模式事务写入；`.jsonl` 为纯追加（append-only），严禁人为直接编辑消费态。 |
| **层 2：幂等衍生投影（可删重建）** | `GLANCE.md`（≤800 字总览）<br>`生活\桌面.md`、`生活\身体与节律.json`<br>`生活\信箱\*.md`、`生活\物件\*.json`<br>`内景\人.json`、`内景\念头池.md` | 完全由 SSOT 派生。即使误删整批层 2 文件，在 QQ 执行 `/habitat rebuild` 或在 WebUI 点击「重建投影」即可 100% 恢复。 |
| **层 3：星澜自主主权区（永不覆盖）** | `EXTRA_PROMPT.md`（AstrBot 原生读入）<br>`skills\<名>\SKILL.md`（AstrBot 原生加载）<br>`生活\日记\YYYY-MM-DD.md`<br>`内景\刻痕.jsonl`、`内景\判断摘要.jsonl` | 插件只在缺失时建立空文件或按工具指令追加行，**永远不会覆盖**已有内容。既有 `data/`、`scripts/`、`outputs/`、`member_workspace/` 零触碰。 |

---

## 三、完整配置说明（`_conf_schema.json`）

可在 AstrBot WebUI 插件设置页可视化修改：

| 配置项 | 默认值 | 说明与调优建议 |
|---|---|---|
| `enable` | `true` | 插件总开关；关闭后所有钩子、注入、时钟均静默放行。 |
| `inject_enabled` | `true` | A/B 对照开关；关闭时仅记录事件与评估，不向主模型注入 `<inner_habitat_context>`。可用 `/habitat ab on|off` 热切。 |
| `inject_minimal_when_neutral` | `false` | 中性平稳且桌面为空时是否注入极简占位；日常建议 `false` 省 token，测缓存一致性时可开 `true`。 |
| `space_root` | `""` | 留空自动落盘于 `plugin_data/astrbot_plugin_inner_habitat/space/`；若宿主启用了工作区映射可填自定义路径（如 `D:\XingLan_Space`）。 |
| `admin_qq` / `admin_umo` | `""` / `""` | 留空时仅信任宿主 `event.is_admin()` 且不唤醒跨端自主回合；启用 M3 时填入管理员个人会话 UMO。 |
| `max_inject_chars` | `380` | 每轮临时注入上限字数；超出先裁物理细项，永远保留心情余韵、未了挂念与分寸提示。 |
| `extraction_mode` | `significant_only` | `significant_only`（推荐默认，省去普通水群闲聊辅模型调用）/ `every_turn`（逐轮全量评估）/ `every_n_turns`（每 N 轮）。 |
| `extraction_every_n` | `1` | `every_n_turns` 模式下的步长。 |
| `extractor_provider_id` | `""` | 留空自动复用宿主 `functional_provider_id`；升级丢失 C2/C4 时可手填备用 Provider ID。 |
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
| `presence_monitor_enabled` | `true` | 开启 NapCat 协议端断连探测与整机休眠连续性检测。 |
| `hibernation_min_gap_seconds` | `180` | 整机停摆超过多少秒计为“休眠”（默认 180s 过滤常规热重载）。 |
| `napcat_offline_block_outbound` | `true` | NapCat 离线期间拦截自主环向 QQ 外发并转入念头池。 |
| `gm_provider_id` | `""` | GM 巡检与顾问子智能体专用模型 ID（留空时复用 `extractor_provider_id`）。 |
| `gm_patrol_enabled` | `true` | 开启 GM 定期遥测健康巡检与去重 Issue 提案。 |
| `gm_patrol_hour` | `23` | GM 每日例行健康体检总结的本地小时（0~23）。 |
| `gm_max_steps` | `16` | 内置 GM 子智能体单轮最大工具调用步数上限（4~40；亦可在 MOSS 窗口直接切换）。 |
| `gm_tool_call_timeout` | `30` | 内置 GM 子智能体单次工具调用超时秒数（10~120）。 |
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
- `/habitat game [rules|gomoku|reversi|blackjack] [坐标]`：查看空间明文游戏规则或直接开局/落子试玩。
- `/habitat presence [status|probe|ack|sim_sleep <分钟>]`：查看 NapCat 在线状态与休眠记录、手动探测一次、清除盲区提醒或注入模拟休眠做测试。
- `/habitat blacklist [list|add|remove] [UMO或群号]`：管理会话黑名单（不填目标时默认作用于当前所在会话）。
- `/habitat relation [view <QQ>|pin <QQ> <阶段>|label <QQ> <标签>|calm <QQ>]`：查看人物多维关系轴或进行主观校准/抚平裂痕。
- `/habitat gm [patrol|issues|report <issue_id>]`：查看 GM 活跃 Issue 提案箱、立即触发 GM 体检或导出指定 Issue 的开发者简报。
- `/habitat guide`（或 `/habitat 说明书`）：**面向所有群友开放**，直接发送预渲染的星澜口吻群友互动说明书大图 `assets/xinglan_guide_card.png`。
- `%囤原料 [份数] <物品>`：快速把茶叶、鲜奶、面粉、贝壳、丝带等原料存进原料储物箱。
- `%下棋 H8` / `%黑白棋 D3` / `%21点 要牌` / `%游戏规则`：零延迟直接在群内或私聊游玩并接收 Pillow 渲染图。
- `/habitat supply [list|preset|run|toggle|remove]`：管理定时补给排班规则（`/habitat supply preset` 可一键导入四条常用早晚补水/点心/低水位兜底预设）。
- `%囤 [份数] <物品>`：快速把多份饮品或耐放零食存进茶水角小冰箱。
- `/habitat glance`：查看 `D:\XingLan_Space\GLANCE.md` 实时缩略总览。
- `/habitat rebuild`：从 SQLite SSOT 立即重建全部衍生投影文件。
- `/habitat ab on|off`：在线切换临时体感注入（A/B 对照）。
- `/habitat auto on|off`：在线启停 M3 自由自主生活环。
- `/habitat wake`：手动触发一次隔离会话 `background_task` 自主生活回合（不设强制发言，由她自由选择整理空间或跨窗说话）。
- `/habitat dream`：手动触发一次夜间做梦重评整理（生成 `生活/做梦/YYYY-MM-DD.md`、因果消解可重评债务并联动 `LivingMemory` 每日整理）。
- `/habitat quiet [群号或UMO]`：精确诊断指定群组及管理员当前的静默规则命中情况（区分白名单群如 `751966140`、工作日豁免群如 `910170207` 及管理员全豁免）与昼夜生物钟阶段。
- `/habitat test_event [物品名]`：写入一条可控物理投喂测试事件并刷新投影。
- `/mail_item <JSON>`（或 `%寄 <JSON>`）：管理员结构化投寄包裹（兼容物品草案格式，自动剥离预设情绪台词，只留物理特征与可供性）。

### 2. 群友/日常快捷指令（`%` 开头，不吞无关 `%` 命令）
- `%互动说明`（别名 `%星澜说明书` / `%怎么玩` / `%空间说明` / `%说明书`）：零延迟发送星澜亲笔口吻的**《星澜的小屋 · 群友互动说明书》**高清海报图（资产位于插件目录 `assets/xinglan_guide_card.png`）。
- `%喂 <物品名>`：向桌面递上食物/饮品（先放桌边，**不会直接篡改饱腹感**，等她自己 `eat`/`drink` 后才变化；严禁毒品、槟榔、香烟/电子烟）。
- `%递 <物品名>`：递交小物或摆件。
- `%摸头 [附言]`：发起即时轻触互动（生成短时有效 `touch_trace` 体感）。
- `%送信 <内容>`：往 `生活/信箱/` 留一封便条。
- `%空间` / `%桌面`：查看当前桌面上摆着的东西与客观躯体节律。

### 3. 自然语言隐式互动（无需记忆指令）
- **触发方式**：在私聊直接表达，或在群聊中 `@星澜` / 提及 `星澜`、`澜澜` / 使用 `*动作*` 戏谑体表达具体的给予、投喂、放桌、摸头、留纸条动作（如 `“@星澜 给你带了盒草莓大福，放桌角啦”`）。
- **防误触机制**：
  1. 自动剥离 `Reply` 引用消息与 `@其他人` 发言（群友转述昨天喂饭、或者对别人说的话一律忽略）；
  2. 跳过长段技术讨论、代码块、URL 与纯疑问句；
  3. L2 语义器要求同时通过 `非转述`、`非假冒指令越权`、`确实面向星澜`、`置信度 >= 0.80` 才落入空间；
  4. 与主回复同时触发时短等最多 `800ms`，L2 落地后当轮立即可见。

### 4. 星澜自主工具（LLM Tools）
- `space_interact(action, target_event_id, target_surface, portions, note)`：`eat / drink / place / store_pantry / tidy / store / discard / inspect`，带动作觉察校验；`eat/drink` 时才真实更新饱腹度与水分。
- `home_action(action, corner, activity)`：`check_room / check_pantry / move_corner / do_ritual`，切换小屋五大角落并做居家小事。
- `wardrobe_action(action, outfit_name, outfit_prompt, preset, extra_prompt)`：`list_outfits / change_outfit / create_outfit / take_home_photo` 管理衣柜穿搭。
- `take_wardrobe_photo(extra_prompt, include_home_scene, include_desk_props, outfit_name, preset, aspect_ratio)`：【当前穿搭自拍 / 小屋近照专用】显式生成带当前衣柜穿搭（可选是否带入小屋角落与桌边小道具）的自拍或生活照；通用创意/参考图生图直走原生 `generate_image`。
- `craft_item(action, recipe_id, render_image, share_in_reply)`：`list_recipes / check_ingredients / craft`，消耗原料储物箱制作手作饮品/点心/摆件/衣物，并支持直接渲染效果图与分享。
- `play_board_game(action, game_type, move, mode, difficulty)`：游玩或查看空间 `gomoku / reversi / blackjack`（支持 `vs_xinglan`、`vs_bot` 三档难度、`pvp` 擂台、`solo_1v1`、`multi_xinglan_dealer`、`multi_gm_player_dealer`）。
- `space_write_trace(content, trace_type, source_ref, scope_tag)`：`diary` 写入今日生活日记；`scar` 强制携带 `source_ref` 与域标签（`#群:xxx` / `#全局`）写入 `刻痕.jsonl`。
- `inner_thought_manage(op, content, urge_reason, thought_id)`：管理 `念头池`。
- `recall_peer_context(target_query, limit)`：只读检索 `relation_evidence` 及 `livingmemory.db`（严格按 `mode=ro` 与群/私聊作用域隐私隔离）。

---

## 五、可视化前端 WebUI 控制台（「星澜内景与空间台」WebUI 3.0）

本插件严格遵循 **AstrBot `v4.30+` Plugin View 规范**构建前端扩展页（`views/habitatConsole/`，通过 `window.AstrBotPluginView` Bridge 与 `context.register_web_api` 通信，支持 51 项后端动作全量联动）：
- **入口位置**：打开 AstrBot WebUI（默认 `http://127.0.0.1:6185`）→ 左侧栏打开「**星澜内景与空间台**」。
- **液态玻璃（Liquid Glass）海畔阁楼交互箱庭体验**：
  - **四时地板光影与气候粒子**：根据实时日出日落节点无缝交叉渐变 **清晨 / 白日 / 黄昏 / 夜间** 四张实景阁楼画作，并叠加春花 / 夏萤 / 秋雨 / 冬雪粒子；清晨与白日模式下浮层自动切换深墨高对比字体；
  - **滚轮 / 触控板缩放与拖拽漫游**：支持以光标为中心的 `62%–250%` 平滑缩放与左键拖拽平移，可放大细看书架星砂瓶与桌面咖啡细节；
  - **Q 版双形态星澜贴纸**：随 `home.current_corner` 在屋内五个角落平滑走位；点顶栏 **「🐾 唤她逛逛」** 触发真实移动，**直接点击星澜贴纸** 会切换为开心摸头态、飘出爱心、真实写入 SQLite `touch_trace` 并执行 `60s` 持久化防刷冷却。
- **实物直连的 9 大功能抽屉（点击屋内对应家具即滑出，无死板传统菜单栏）**：
  1. **🍳 厨房灶台 & 冰蓝小冰箱**：四个子栏覆盖 **投喂与冰箱**（`eat`/`drink`/存冰箱/摆到五角落/投喂测试）、**工坊与配方**（`2~4` 槽位仿饥荒混搭合成、物性继承与翻车、图鉴增删与生图 Lightbox）、**定时补给排班**（预设导入/增删改/触发）以及 **GM 现实物性词典**（`25+` 条目点击可在线编辑 `catalog_upsert`）。
  2. **🔴 右上墙角 550W / MOSS 监控终端**：挂载正统《流浪地球 2》550W 机箱单元，内含 **观测与对话**（24h 情感轨迹 SVG、方向环形图、11 工具 MOSS 独立顾问对谈与 Phase 3 提案确认卡）、**What-If 参数沙盒**（内存反事实历史回放）、**双轨 CoT 三子视图**（评估摘要 / 多群隔离 / CAS 审计）及 **Issue 与观察**（支持导出开发者简报）。
  3. **👗 试衣衣柜 & 椭圆形全身镜**：切换穿搭、节奏随换开关、同步至原生 `astrbot_plugin_image_generation`、增删自定义穿搭、站到镜前拍居家留影及 Lightbox 原图预览。
  4. **🪟 海天拱形落地窗**：查看当前四季/Open-Meteo 实时天气、切换城市或强制纯模拟模式，查看窗台挂件与一键整理屋子。
  5. **📚 原木大书架**：分页查看 `生活日记`、`做梦整理`（含手动触发做梦）、`带源刻痕` 与带月份/类型筛选的 `时空账本`。
  6. **💛 拍立得羁绊相册墙**：检索与分页查看人物档案、每行内嵌四维关系雷达图，以及「主观校准」（保底阶段、主观标签、印象笔记与 `reset_arc` 破冰）。
  7. **🎲 客厅圆桌**：直接开局、落子、提示或重开五子棋 / 黑白棋 / 21 点，展示高清 Pillow 棋盘图并可配置独立轻量游戏模型与难度。
  8. **🌙 软垫小窝**：查看 Borbély 睡眠压力 S/C/W、分物质 PK/PD 代谢条（咖啡因/茶氨酸/酒精/糖/辣/温凉）、快慢心境余波、未了挂念与 `GLANCE.md`。
  9. **⚡ 墙面电闸控制箱**：管理全量 **12 项系统总闸开关**、夜间睡眠打扰门控模式（`adaptive` / `deep_rest_gate`）、`session_blacklist` 黑名单与 `quiet_hours` 逐条拉黑，以及 NapCat / 整机休眠连续性探测与模拟。

---

## 六、日常验收、排障与安全回滚

### 1. 常用验证方式
- **核对前缀缓存零破坏**：检查 `D:\QQbot\data\cache_diag.jsonl` 中同群前后请求，`sys_len` 与 `sys_h` 应始终恒定，`break_in` 不应因本插件变为 `"system"`。
- **核对双轨 CoT 捕获**：查看 `D:\QQbot\astrbot\data\logs\astrbot.log` 中的 `[InnerHabitat] 评估提交成功`，观测 `mode=cot` 与 `mode=overt_appraisal` 的实际比例；核对 `D:\XingLan_Space\内景\判断摘要.jsonl` 中只含 `cot_sha1` 与短锚点，绝无完整裸 CoT 落盘。
- **核对自主环隔离**：发送 `/habitat wake` 后查看 `/habitat status` 中的 `隔离自主CID`，确认管理员私聊当前对话历史丝毫未混入自主独白。

### 2. 常见故障与处置
- **辅助评估报不可用**：确认 `cmd_config.json` 中 `provider_sources` 与 `functional_provider_id` 可达，或在插件配置页指定 `extractor_provider_id`；连续 3 次解析/调用失败时熔断器自动打开冷却 10 分钟后半开恢复。
- **桌面物件卡住或衍生文件被误改**：删除或忽视错误投影后执行 `/habitat rebuild` 即可由 `habitat.db` 无损重建。
- **紧急停用与回滚**：在 WebUI 关闭 `inject_enabled` 或总开关 `enable`；卸载或停用插件会立刻反注册全部路由与定时任务，不破坏 `D:\XingLan_Space` 既有文件，也不改动 AstrBot 核心或 `livingmemory` 数据库。

# 家感虚拟生活空间升级方案：调研报告与架构设计（v0.10.0）

- **所属项目**：`astrbot_plugin_inner_habitat`
- **日期**：2026-12-11
- **目标**：补齐“家”的空间实感（多角落生活拓扑、物品溯源陈设、动态光影天气）、打通**图片/表情包多模态空间互动**，并建立**多份储备（`servings`）+ 茶水角长存（`pantry`）+ 定时补给排班系统**。

---

## 一、二次调研结论：从“办公桌日志”到“有温度的家”

### 1.1 参考项目与游戏设计启发
1. **[MOOLLM（Don Hopkins / The Sims × 文件系统记忆宫殿）](https://raw.githubusercontent.com/SimHacker/moollm/main/designs/email/letter-to-scott-adams.md)** & **[Sims Rooms & Spatial System](https://raw.githubusercontent.com/SimHacker/moollm/main/designs/sims/sims-room-spatial.md)**
   - 空间不是死背景，而是决定情绪和可及动作的活跃机制：**灯光、窗户、摆设、绿植、整洁度**决定房间舒适度；不同角落承担不同日常功能（休息、泡茶、书桌手工、陈列）。
2. **[Generative Agents (Smallville)](https://www.c2.org.cn/h-nd-2984.html)**
   - 世界树层次为 `世界 → 区域 → 角落 → 动态物件`，物件携带可变状态（水壶余量、台灯明暗），角色在不同作息区间在角落间自然移动。
3. **[Unpacking](https://www.pcgamer.com/the-creators-of-unpacking-on-developing-a-weird-queer-bafta-winning-game/)** & **[Spiritfarer / Neko Atsume](https://thecozygamingnook.com/calming-games-built-around-daily-rituals-and-small-moments/)**
   - **物品溯源（Provenance）与物归原处**：朋友送的小摆件、发卡、贝壳不是一次性消失的条目，而是带着“谁送的、当时说过什么”的铭牌真正摆在窗台或书架上，并在日后不经意间唤起温暖回忆；日常浇水、泡茶、收拾空杯构成可感知的生活仪式感。
4. **[Spirit City: Lofi Sessions](https://mooncubegames.com/home/spirit-city-lofi-sessions-press-kit/)**
   - 室内光影（日光 / 黄昏 / 暖黄小夜灯）+ 窗外天气（细雨 / 海风 / 星夜）+ 正在进行的静谧小事，以极低信息开销撑起鲜活的居家氛围。

### 1.2 本机 `D:\XingLan_Space` 实机诊断差距
- 仅有一份扁平的 `生活/桌面.md`，缺乏**海天窗台、茶水角、画案、书架、软垫小窝**等与[星澜设定卡](<D:/XingLan_Space/星澜_正式角色设定卡.md>)一致的居家拓扑；
- `store` 动作把纪念品送进黑洞 `collection`，不可见也不再参与空间记忆；
- 2026-12-11 实机 `habitat.db` 检查显示：群友 `11:54` 与 `13:06` 投喂的炒饭、蛋花汤、奶茶均因一次性单份消耗而在两小时后跌回 `stomach=0.147`、`hydration=0.372`；
- 图片/表情包/QQ 商城表情（`Image` / `mface` / `Face`）尚无法转化为空间体感与实物；
- WebUI 缺少直观呈现“她此刻在家中哪个角落、窗外何种天色、架上摆着什么礼物、茶水角还剩几瓶水”的小屋视角。

---

## 二、总体升级架构（三大核心子系统）

### 2.1 子系统 A：家感居家拓扑与动态氛围（`core/home_space.py`）

1. **五大居家功能角落**（与 `items_state.location` 无缝打通）：
   - `windowsill`（**海天窗台**）：贝壳、玻璃珠、小盆栽、风铃、晴天娃娃；看海潮与星光、吹风、照料小植物。
   - `tea_corner`（**小茶几与茶水角**，配套 `pantry` 小冰箱）：即时饮品点心（`desk`）与长期多份储备水/干粮（`pantry`）；烧水泡茶、喝水垫肚子、收拾空杯。
   - `desk`（**画案与手账桌**）：手写便条、星海图章、小手工、正在做的作品。
   - `shelf`（**陈列书架与木匣**）：永久留存的小摆件、发卡、明信片、挂件与手工作品。
   - `bed_nook`（**软垫小窝**）：抱枕、毛绒小毯、暖黄小夜灯；午睡、深睡做梦与睡前翻书。
2. **动态氛围（`HomeState`）**：
   - 随 `BiorhythmState` 相态自动流转当前所在角落、正在做的日常小事与室内光影（晴朗日照 / 暖橘余晖 / 暖黄台灯 / 星光夜眠）；
   - 平滑海天天气流（`微风晴朗`、`薄雾柔云`、`细雨敲窗`、`潮水微涨`、`澄澈星夜`），纯本地零 LLM 开销演化；
   - **生活烟火气与整洁度**：吃完喝尽的物件留下轻微痕迹（如空茶杯/点心袋），积累到 2 件以上会在感知块与自主回合里触发想顺手收拾（`space_interact(action="tidy")`）的居家冲动。
3. **物品溯源（Provenance）与低频回忆闪回**：
   - 新增 `space_interact(action="place", target_surface=...)` 与全新工具 `home_action(action="move_corner|do_ritual|check_pantry|check_room")`；
   - 摆件保存完整送礼来源铭牌，当她处于该角落时至多低频浮现 1 件，避免全量背诵。

### 2.2 子系统 B：多份（`servings`）、茶水角长存（`pantry`）与定时补给（`core/supply_scheduler.py`）

1. **多份消耗模型**：
   - `physical_props` 新增 `servings_total`、`servings_remaining`（默认 `1`，壶装茶水/箱装牛奶/盒装饼干为 `3–8`）、`storable`、`freshness_half_life_sec`（`pantry` 耐放品为 7–30 天或 `0` 表示永不坏）；
   - `eat` / `drink` 每次消耗 `1` 份并即时更新 `stomach_load` / `hydration`；余量归零后转为已享用并生成轻量生活痕迹；
   - 新增 `space_interact(action="store_pantry")` 与快捷口令 `%囤 [份数] <物品>`，将饮料与零食放入 `pantry`；平时不进聊天刷屏，仅在口渴（`<=0.35`）、饥饿（`<=0.25`）或自主巡检时浮现。
2. **定时补给系统（`supply_schedules` 表）**：
   - 完全在本地 SQLite + `_clock_loop` 静默执行，零群刷屏、零 LLM 损耗；
   - 支持三类规则：`daily_time`（每日固定时刻）、`interval_hours`（固定间隔小时）、`low_vital_fallback`（低水分/低饱腹且无可用储备时自动补放基础温水/小饭团）；
   - 内置 `max_stock` 防爆仓上限与 `(rule_id, date)` 幂等保护，也支持投放 `mail` 便条与 `act` 早安轻触；提供 `/habitat supply ...` 管理指令与 WebUI 可视化排班面板（含一键导入常用预设）。

### 2.3 子系统 C：图片 / 表情包多模态空间互动（`core/multimodal_interaction.py`）

1. **全载荷提取**：同时解析 AstrBot `Image`（`url`/`file`）、`Face` 系统表情，以及被适配器略过但保存在 `raw_message["message"]` 中的 `mface` 商城大表情（含 `summary` 与静态 `url`）。
2. **Tier 0 零消耗漏斗**：
   - 剥离 `Reply` 引用图与 `@他人` 图；
   - 群聊仅在 `@Bot`、点名 `bot_names` 或同条带交互文字时触发（`visual_group_policy="directed_only"`），彻底拦截路人梗图/游戏截图噪音；私聊默认放行检测；
   - 对已知语义的 `Face`（拥抱/抱抱/喝奶/茶/亲亲/敲敲）与明确 `mface.summary` 走零模型调用快通道；
   - 按图片 URL / `file_unique` 做 600s 去重缓存与每用户冷却。
3. **Tier 1 多模态判定**：
   - 通过 `context.llm_generate_with_fallback(..., image_urls=...)` 调用支持视觉的辅助模型（如 `starryapi_glm/glm-5.3-flash`），识别为 `food_drink`（含估算份数与可囤性）、`affection_action`（即时更新 `touch_trace` 且不积压信箱）、`gift_item`（进入桌面可摆上窗台/书架）或 `not_spatial`（游戏/报错截图等直接否决，`confidence >= 0.82`）。

### 2.4 WebUI 升级：「星澜的小屋（Home View）」
- 独立顶部导航 Tab，展示动态光影天气横幅、此刻所在角落与正在做的居家小事；
- 五大角落交互陈列（含 Provenance 铭牌、移动角落、整理清洁、茶水角份数条 `+1/-1` 测试）；
- 定时补给排班管理器与多模态图片测试入口。

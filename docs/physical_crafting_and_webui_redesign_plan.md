# InnerHabitat 物理世界合成升级、WebUI 2.0 重构与图标视觉整体策划（v0.17.0+ 演进蓝图）

> 本文档结合沙盒游戏合成机制调研、药代动力学剂量曲线、现代轻量仪表盘视觉工程，与 [GM 自维护与顾问子智能体架构设计](./gm_observability_and_copilot_design.md) 共同构成插件下一阶段的完整实施路线（当前阶段仅完成策划与步骤落盘，待评审确认后分步开发）。

---

## 一、沙盒游戏合成与真实物性系统调研及融合设计

### 1. 经典沙盒机制调研启发
- **《饥荒》烹饪锅（[Don't Starve Crock Pot](<https://dontstarve.wiki.fextralife.com/index.php?title=Crock_Pot_Recipes&diff=prev&oldid=2938#6>)）**：
  - 不强绑死板原料名称，而是给每件现实食材赋予 **属性权重向量**（如 `fruit` 鲜果值、`dairy` 乳品值、`sweetener` 甜度、`caffeine_source` 提神基底、`inedible` 非食用品）、**腐坏/保鲜时长**、**热力学温变（升温/降温）** 与 **高优先级配方优先命中**；既支持精准名菜，也能在自由混搭时按属性向量自然涌现合理成品（或低匹配时出现趣味小翻车）。
- **《Minecraft》标签注册表（Tag Registry）**：
  - 分层语义标签（如 `#drink_base`、`#caffeine`、`#citrus`、`#artisan_decor`），允许不同现实物料无痛互替。
- **《星露谷物语》增益机制（[Stardew Valley Buffs](<https://teemo.dev/game-design/stardew-valley/systems/cooking-recipes-reference/#3>)）**：
  - 严格区分 **食物增益槽 (`food_buff`)**、**饮品增益槽 (`drink_buff`)** 与 **居家摆件光环 (`decor_aura`)**，每类物品带明确的作用强度、持续时间与情绪偏向，避免同质化数值覆盖。
- **药代动力学与认知表现研究（[Caffeine & Cognition, 2024](<https://www.tandfonline.com/doi/full/10.1080/1463922X.2024.2323547?scroll=top&needAccess=true#3>) / [Sleep + PK/PD, 2024](<https://academic.oup.com/sleep/advance-article-pdf/doi/10.1093/sleep/zsae195/59036237/zsae195.pdf?__cf_chl_tk=bLxqnv8GmqERpqcWED.8cnmEaBQY1Ei2U71YRjzqwrU-1778218447-1.0.1.1-DJIsSz_JDXISNc.rWheTRoBzz3W7i8fG4IO4PQSrtFc#1#1#1>)）**：
  - 咖啡因等活性物质具备 **一级半衰期衰减** 与 **倒 U 形剂量-效应曲线**：少量提神、适量专注愉悦、短时过量则诱发心悸/焦虑/夜间入睡困难与睡眠碎片化。

---

### 2. GM 维护的「现实世界物性字典容器」（`item_catalog` 表）

不再用写死的 `10` 条正则去猜物品属性，而是在 SQLite 建立一张由 **GM 模型主动维护的共享物性表 `item_catalog`**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `item_key` | `TEXT PRIMARY KEY` | 标准化物品键（如 `iced_americano`、`matcha_powder`、`shell_windchime`） |
| `display_aliases_json` | `TEXT` | 中文常见别名列表（`["冰美式", "黑咖啡", "美式咖啡"]`） |
| `category` | `TEXT` | `ingredient` / `food` / `drink` / `decor` / `keepsake` / `outfit` |
| `culinary_values_json` | `TEXT` | 仿饥荒属性向量：`{"tea_coffee": 1.0, "hydration": 0.6, "sweetener": 0.0, "dairy": 0.0, ...}` |
| `phys_effects_json` | `TEXT` | 物理与药代属性：`{"caffeine_mg": 95, "theanine_mg": 0, "sugar_g": 0, "spice_tier": 0, "thermal": "cold", "satiety": 0.05, "hydration": 0.25, "half_life_h": 5.0}` |
| `mood_effects_json` | `TEXT` | 心理与情绪涟漪：`{"focus_boost": 0.3, "calm": 0.0, "comfort": 0.1, "approach_delta": 0.04, "care_delta": 0.0}` |
| `craft_role` | `TEXT` | `base` / `flavor` / `sweetener` / `binder` / `craft_material` / `finished` |
| `shelf_life_hours` | `REAL` | 物理保鲜时长（鲜奶 `72h`、现煮咖啡 `4h`、蜂蜜 `4320h`、手工摆件 `永久`） |
| `source` | `TEXT` | `builtin` / `gm_inferred` / `admin_edited` |
| `gm_reasoning` | `TEXT` | GM 当初推定该物性时的简短依据（如 *"黑咖啡含高咖啡因与微苦碱，无糖无奶，寒凉易利尿提神"*） |
| `updated_at` | `REAL` | 更新时间戳 |

#### 运转机制（一次性推定 + 永久复用 + WebUI 可校对）
1. **查表优先（零额外 Token）**：无论从 QQ 投喂、`%囤原料` 还是控制台放入常见物品，先查 `item_catalog` 别名/正则精确命中，**0 API 消耗**直接读出全套物性；
2. **新物品 GM 动态推理**：遇到字典里没有的真实世界物品（例如群友投喂 `"一杯手冲瑰夏冰美式"` 或 `"两盒川贝枇杷膏"`），由后台 GM 异步调用一次轻量推理，按现实物理常识推定其 `culinary_values`、`phys_effects`（含活性成分半衰期）与 `mood_effects` 并存入 `item_catalog`，**此后永久复用**；
3. **管理员可修订**：WebUI「物性图鉴容器」中支持随时查看 GM 写下的每条物品属性，并能手动微调数值或修正误判（`source="admin_edited"` 后永不被覆盖）。

---

### 3. 合成工坊 2.0：物理驱动的真实合成引擎

1. **输入层（2~4 槽位属性求和）**：
   - 不再局限于单一 `tag:1` 凑数；投入的每份现实原料按其 `culinary_values_json` 贡献对应属性值（如 `牛奶=dairy:1.0`、`蜂蜜=sweetener:1.0`、`黑咖啡=tea_coffee:1.0 + bitter:0.8`）。
2. **配方解析层（优先级匹配 + 物理属性继承）**：
   - **具名高优先级配方**：如“生椰拿铁”要求 `coffee >= 1.0, dairy_or_coconut >= 1.0`；
   - **物理属性继承与化学混合**：成品不仅继承原料里的活性成分（例如 **用浓茶做奶茶会保留 `caffeine` 和 `theanine`；多加蜂蜜会叠加 `sugar_g` 与 `comfort`；做热饮自带 `thermal="hot"` 暖胃值**），而且还会受制作者/心意加护：
     - **手工品与摆件的情绪反馈**：成功合成曲奇、贝壳风铃或手织围巾后，成品自带 `crafted_warmth` 与成就感，放进房间或送人/自用时会切实安抚 `irritated`/`guard`、温和抬升 `care`/`approach`；
   - **真实翻车容错（黑暗料理）**：如果胡乱把不相容的东西混在一起（如过量辣酱 + 牛奶 + 贝壳），合成会产出“有点微妙的实验产物”并给出搞笑/略微难受的物理体验（而不是静默失败）。
3. **消费层（体内负荷账本 & 倒 U 形三档生理反馈）**：
   - `state_physiology` 新增 `substance_load_json`（按各活性成分各自的半衰期随真实时钟指数衰减）与 `active_buffs_json`（食物/饮品双槽实时状态）；
   - **三档体感投影（严格无数字注入 `Projector`）**：
     - **少量**：*“刚抿了几口热红茶，嘴里温温的，思绪稍微清晰了些”*；
     - **适量（黄金区间）**：*“咖啡因刚好在起效，整个人清醒又轻快，专注力很足”*；
     - **过量（倒 U 下行风险）**：*“今天咖啡喝得太多了，心跳有点快、指尖微微发抖，到了夜里脑子还是清醒得睡不着、胃里也有些发紧”*——并真实推高 `sleep_fragmentation`、延缓 `deep_sleep` 入睡。

---

## 二、WebUI 2.0 全面重构与精美视觉/图表设计

### 1. 设计目标：从“后台监视器”升级为“星澜世界控制台”
当前 `views/habitatConsole/` 仍沿用 `v0.5` 起步的纯单页 `2100+` 行扁平拼装架构，卡片密度高、缺乏数据可视化趋势且操作与状态混排。重构目标为 **模块化、高审美、可观测与可操作并重** 的现代双主题工作台：

1. **视觉与排版系统升级（Oceanic Glass & Precision Console）**：
   - 紧扣星澜“深海星海 / 柔雾光影”视觉意象，自动适配 AstrBot 宿主浅色/深色主题；
   - 确立统一色彩语义：**正情绪/暖意（琥珀珊瑚暖金）**、**探索/好奇（星海靛蓝）**、**防备/紧张（冷灰紫/警戒红）**、**物理健康（翠绿/冰青）**；
   - 左侧导航 + 顶部精炼状态条（实时展示 **当前季节/气候温度 + 所在角落穿搭 + 生物钟节律 + NapCat 在线状态** 4 枚微胶囊）。

2. **六大重构工作区（前端拆分为 `components/` + `charts.js` + `api.js` 模块化 JS）**：
   - **① 世界状态总览（Overview Studio）**：
     - 首屏三栏：星澜此刻立体状态卡（小屋/穿搭/天气/生理双条 + 体内活性物质 Buff 胶囊）、实时情绪张力与 24h 趋势图、快捷控台（A/B 开关、静默门控与黑名单管理）。
   - **② 物理工坊与物性容器（Physical Craft & Item Catalog）**：
     - 上半区为「星露谷/饥荒风可视化合成台」：**2~4 槽位点击选材 + 实时预览合成后预计产出的物理与情绪效果**；
     - 下半区为「GM 现实物性字典图鉴」：展示 GM 已推理收录的所有物品卡片，支持搜索、一键投喂测试与管理员修正属性。
   - **③ 空间、衣柜与游戏角（Living Space, Wardrobe & Games）**：
     - 空间五角落平面拓扑卡（标出每处摆件与实时气候光影氛围）；
     - 立体衣柜画廊（一键换装 + 拍生活照 + Lightbox 原图预览）；
     - 棋牌桌（保留五子棋/黑白棋/21点直观交互与模式选择）。
   - **④ 关系星图与情绪档案（Relations & Affect）**：
     - 人物卡片支持展开 **4 维关系雷达图** + 一键打开「主观关系校准」抽屉；
     - 双轨评估与 CoT 审计保留极速分页搜索与分寸隔离视图。
   - **⑤ 时空账本（Timeline & Journal）**：
     - 按日/月轴串联生活事件、日记、梦境、带源刻痕与停机盲区窗口。
   - **⑥ GM 运维中心与顾问台（GM Copilot & Diagnostics）**：
     - 24h 遥测走势图 + 去重 Issue 提案箱（含 Phase 3 确认执行卡片槽位）+ 独立子智能体对话框。

3. **内嵌精美纯 SVG/Canvas 数据可视化图表库（零外部 CDN 依赖，断网秒开）**：
   - **图表 A · 情绪张力与生物钟 24h 双轴曲线图**：叠加展示近 24 小时快慢情绪走势、Borbély 睡眠压力 $S$ 与昼夜节律 $C$ 波动，以及咖啡因等活性负荷代谢曲线；
   - **图表 B · 四维关系雷达图（SVG Radar）**：在「人物关系档案」直观绘制每位联系人的 `熟稔 / 暖意 / 信赖 / 默契` 四维面积轮廓；
   - **图表 C · 近 24h/7d 情感方向环形分布图（Donut） & 截断/CAS 健康条形图**：在「GM 运维中心」一眼看出正负情绪均衡度与注入预算水位。

4. **专属插件精美图标（`logo.png`）**：
   - 根据 AstrBot 核心 `star_manager.py`（`self.logo_fname = "logo.png"`）规范，在插件根目录绘制/生成一张 **`512×512` 精美高质感图标 `logo.png`**（融入星澜标志性的深海蓝紫渐变、双子星芒与温暖微光小屋轮廓），在 AstrBot 插件市场/管理页与控制台拥有高辨识度品牌形象。

---

## 三、完整分阶段推进路线（Phase 3 & Phase 4 细化拆解）

为了保证每一步改动都可测试、可回滚、零破坏现有聊天体验，后续按 **4 个小步迭代** 扎实推进：

| 迭代阶段 | 版本建议 | 核心交付内容 | 前置依赖与验收指标 |
|---|---|---|---|
| **Step 1（Phase 3A）：GM 物性容器 + 物理剂量生理耦合** | `v0.17.0` | 新增 `item_catalog` 表（内置 30+ 常见食物/饮品/原料初始库 + 未知新物品 GM 一次性推理入库）；扩展 `state_physiology.substance_load_json` 与 `active_buffs_json`；实现咖啡因/茶氨酸/糖分/辛辣/温热的一级半衰期代谢与 **少量/适量/过量倒 U 形体感投影**，耦合 `BiorhythmEngine`；手工品/摆件触发真实正向情绪涟漪。 | 全套单测覆盖过量心悸、失眠碎片化上升、半衰期归零与已知物品 0 Token 命中。 |
| **Step 2（Phase 3B）：沙盒物理合成 2.0 + GM 受控运维动作** | `v0.18.0` | `core/crafting.py` 升级为属性向量（`culinary_values`）+ 优先级配方匹配 + 成品物理属性动态继承（含自由实验翻车产物）；同步落地 GM Phase 3 **「提案 → WebUI 确认卡片 → 执行闭环」**（`gm_propose_action`）及标准诊断简报导出。 | 合成产出的咖啡/甜点携带正确化学属性；GM 提案必须经管理员点击确认才改配置。 |
| **Step 3（Phase 4A）：真实气候 / 纯函数双模天气引擎** | `v0.19.0` | 新增 `core/weather_engine.py`（支持 Open-Meteo 免 Key 真实气象同步与断网自动降级 `pure_seasonal_sim` 四季昼夜温差模拟）；驱动小屋氛围、衣柜应季换装建议与身心体感。 | 离线纯模拟与在线 Open-Meteo 缓存解析测试全过，断网下零阻塞。 |
| **Step 4（Phase 4B）：WebUI 2.0 架构重构 + 纯 SVG 图表 + `logo.png` + 沙盒回放** | `v0.20.0` | 将 `views/habitatConsole/` 拆分为模块化组件并引入零依赖 SVG 图表套件（24h 曲线、四维关系雷达、遥测环形图）与多槽位交互合成台；生成精美 `logo.png` 插件图标；补齐 Phase 4「What-If」历史参数回放模拟器与世界因果导演。 | Playwright 全页签暗/亮双主题巡检 `PLAYWRIGHT_ERRORS: []`，SVG 图表渲染清晰无溢出，AstrBot 插件页正常显示 `logo.png`。 |

---

## 四、当前等待确认的策划细节

请审阅上述整体策划，开工前可以顺手拍板这 3 个偏手感细节：
1. **GM 推理未知物品时的策略**：当遇到字典里没有的全新物品，允许自动调用一次 `gm_provider_id` 推理并永久入库（估算每月新增常见物品仅几十次极低耗时调用）；遇到实在非现实/抽象恶搞文本（如“一坨代码”），是否让 GM 标为 `inedible`（不可食用纪念品/趣味杂物）？
2. **气候城市默认策略**：接入 `Open-Meteo` 时，默认配置一个城市/经纬度（或留空则直接跑纯函数四季昼夜模拟，填城市名即自动同步当地真实天气）？
3. **WebUI 2.0 重构节奏**：是按上面 `Step 1 → Step 2 → Step 3 → Step 4` 先把底层物理合成与气候引擎扎扎实实做好、最后用 WebUI 2.0 一次性漂亮收口，还是优先先做 `logo.png` 与 WebUI 2.0 骨架再往里填新模块？

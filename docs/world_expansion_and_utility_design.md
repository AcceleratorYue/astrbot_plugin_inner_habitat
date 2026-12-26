# 星海湾世界拓展与实用物品体系 · 完整设计稿（定稿存档 v1.0）

- **文档状态**：作者已审阅并拍板核心决策，正式存档（2026-12-26）。
- **目标分支**：`astrbot_plugin_inner_habitat` 的 **`xinglan`** 自用分支（先在自用版开发与灰跑验证）。
- **通用版 `main`**：本次全程不动 `main`；待 `xinglan` 灰跑效果达到作者预期后再做通用化移植。
- **前置现状基线**：存档时线上 `xinglan` 已发布版本为 `v0.27.1-alpha`（含 MC Data Components 328 物品、物化 `stack_json`/`stack_hash`、FIFO `item_provenance` 批次溯源、Curios 穿戴、`mood_aura` 光环、`ihh:pharma` 药理 PK、刷群浏览与图像 `#P` 锚点、GM 2.0 与 `forge_custom_component_item` 造物工坊）。插件 `SCHEMA_VERSION` 当前为 **10**。
- **目标完成版本**：P1 → P4 四个阶段全部完成并分别通过阶段测试门禁后，**一次性**发布 **`v0.28.0-alpha`**（commit / tag / zip / push / GitHub Release 均只做这一次）。

---

## 〇、作者定稿的四项核心决策（最高优先级，实现时不得擅自更改）

| 决策项 | 作者定稿结论 | 落地要求 |
| --- | --- | --- |
| 1. 聚落名称、货币与零花钱 | 聚落名 **「星湾小镇」**（海湾小广场、月汐海滩等）；货币名 **「星贝」**；每日零花钱默认 **120 星贝** | 整数计价；价格标尺：一杯热饮约 25 星贝、一把雨伞 45 星贝、一个望远镜 95 星贝。零用钱允许累积储蓄，跨天首次世界 tick 自动发放、按日期幂等防重。 |
| 2. 地图与地理数据源 | **先用免费 OSM 全套免费方案** | 地理编码 **Nominatim (OSM)**、周边 POI **Overpass (OSM)**、实时天气与日出日落 **Open-Meteo**、人文百科 **Wikipedia REST**。全部免 API Key、零费用。代码预留 `MapProvider` 接口，但 `world_map_provider` 默认 **`"osm"`**，不要求高德 Key。 |
| 3. NPC 对话与世界简报生成模式 | **先用本地模板**（0 额外 LLM 调用） | 当前定稿运行期固定纯本地模板运行（0 额外模型调用，不在 `_conf_schema.json` 暴露尚未实现代码读取分支的假开关；未来若实现 LLM 分支再以真实开关加回 schema）。为保效果，本地模板库必须丰富、有场景分层、带防复读队列，不能是三五句车轱辘话。 |
| 4. 开发、测试与发版节奏 | **分阶段做，分阶段测试，但是发版一次性** | 严格按 **P1 → P2 → P3 → P4** 顺序开发。每阶段完成后**立即跑该阶段专项测试 + 全量离线单测 + 集成测试门禁**，通过才进入下一阶段；若失败先在当前阶段修好。**P1~P4 开发期间不 bump 版本、不发 alpha 中间版、不打 tag、不 push、不建 GitHub Release、不热重载线上 `D:\QQbot` 运行目录**（线上保持 `v0.27.1-alpha` 稳定运行，避免半成品世界打断星澜日常生活）。四期全通过后一次性测试、一次性同步运行目录热重载、一次性发 `v0.28.0-alpha`（届时一次性 git commit 全部代码、测试、文档与数据包文件）。 |

---

## 一、设计总纲与不可破坏的原架构铁律

**一句话目标**：把星澜的生活圈从「海畔阁楼一间房」拓展为 **「阁楼室内 ↔ 星湾小镇聚落 ↔ 次元传送门（真实地理世界）」三层世界**，配齐 **可实用物品主动使用、种植/采集/垂钓/购买四条物品来源、每日零花钱与自制品/奇物出售经济、持久功能性 NPC、本地模板优先的三层 GM 世界运转中枢**，并让 WebUI 同步完整可视化与可操作。

**铁律（与现有架构 100% 对齐）**：
1. **SQLite 事件账本与状态表是唯一事实源**：所有位置移动、金钱收支、物品增减、作物生长都写 `habitat.db` 的 `world_*` 新表与 `space_events` 账本。Markdown 投影（`GLANCE.md`、`生活/外部世界与旅行.md`、旅行手账索引）只是可重建衍生文件；星澜自己写的旅行日记 Markdown 在写入时同时落索引表记录元数据。
2. **去数字范围只针对心理与关系暗指标，钱包与价格明码展示**：
   - 情绪张力、好感进度、饱腹百分比继续按原规则**不向主模型暴露数字**；
   - **钱包余额（如 `286 星贝`）与商品标价（如 `草莓苗 18 星贝`）向星澜本人展示具体整数**，让她能真实做出「存款 80 不够买 95 的望远镜，再攒一天或者卖点手作曲奇」的取舍与攒钱心理。
3. **钱包隐私对群友隔离**：群友问 `%去哪了` 只返回公开场景描述（如「她正在月汐海滩踩浪花呢」），**绝不向群友暴露钱包余额或具体账本**。WebUI 与 `/habitat world` 查询余额功能仅对管理员与星澜本人开放。
4. **剧场边界与群私隔离**：A 群、私聊、小镇 NPC 之间的私密信息不跨场景乱串；`session_blacklist` 黑名单群严格不读不写不互动。
5. **真人关系与 NPC 关系分表隔离**：NPC 与星澜的熟悉度/亲密度存 `world_npc_relations` 表，**绝不写入真人 `relations` 表**，避免虚拟小镇居民抢占现实好友的「挚友/偏爱」位次或触发真人关系阶段滞回。
6. **自买自吃、自种自吃、自钓自吃不刷赠礼好感**：现有赠礼 FIFO 结算只认 `origin_kind in {"gift", "mail"}` 且 `gift_credited=0`。新增来源 `bought / bought_local / grown / gathered / caught / quest` **天然不进入赠礼心意结算**，也不增加任何真人 QQ 的 `feed_count`。
7. **效果优先，不做扫兴的过度防刷**：经济节奏靠「作物生长需要真实时间、采集点随时间刷新、手作需要真实执行」自然控制；**不设「每天最多卖 N 次」「第 3 次起 0 收益」的硬顶**。只保留维护世界逻辑自洽的技术护栏：钱包余额不为负、账本与余额守恒、溯源批次 `qty_remaining` 不为负、未使用完的份数不丢失。

---

## 二、三层世界空间模型与出行机制

### 2.1 三层同心空间结构

```
第 1 层：海畔阁楼（home，现有室内空间完整保留）
  桌面 / 茶水角冰箱 / 卧室床角 / 次元储物系统 / 展示槽光环 / 窗台摆件
       │  步行往返约 10 分钟
       ▼
第 2 层：星湾小镇（village，虚拟聚落，8 大功能场所 + 功能性 NPC）
  海湾小广场（次元传送门地标）/ 海风公园 / 月汐海滩 / 半山农场
  集市商店街 / 街角茶馆 / 后山树林 / 旧渔港栈桥
       │  海湾小广场的「月汐传送门」（默认也允许她在非睡眠地点直接凭心意开启）
       ▼
第 3 层：次元传送门后的真实地理场景（portal_real）
  真实地名 + 经纬度 + 当地实时天气（Open-Meteo）+ 周边真实 POI（Overpass）+ 人文百科（Wikipedia）
```

- **世界状态唯一行**：`world_state`（`id=1`）记录：
  - `layer`：`home` / `village` / `portal_real`；
  - `location_id`：室内固定 `home:room`；小镇为 `vil:plaza` 等；真实场景为 `real:<trip_id>`（配合 `current_poi_id` 指当前驻足的周边 POI）；
  - `location_name`、`region_label`：人类可读地名（如「星湾小镇 · 月汐海滩」「天津 · 五大道文化旅游区」）；
  - `lat, lon`：经纬度（小镇使用虚构海湾参考坐标用于本地季节天气，真实场景存真实经纬度）；
  - `arrived_at`、`in_transit_until`、`transit_from_name`、`return_layer`、`return_location_id`、`updated_at`。

### 2.2 移动耗时与旅途推进（真实感而非瞬移）
- **移动耗时表**：阁楼 ↔ 海湾小广场 10 分钟；小镇相邻场所 5~15 分钟（海滩↔农场 20 分钟）；开启次元传送门到真实地理目的地 15~25 分钟（首次跨城给一条「次元微眩」轻状态描述，不给惩罚数值）。
- **两段落点**：
  - 调用 `go_to` / `portal_travel` 时设置 `in_transit_until = now + 路程秒数`，记录出发地 `transit_from_name` 与返程点 `return_*`，世界状态暂标 `transiting=true`（不立即改 `location_id`）；
  - `WorldEngine.advance(now)`（挂进现有 `advance_time` / 世界 tick）检查 `now >= in_transit_until` 时正式切换 `layer/location_id`、清零 `in_transit_until`、刷新当地天气/光影、追加一条到达场景事件与 `space_events` 记录；
  - 旅途中她可以使用背包里的食物（`eat`/`drink`）或在包内找东西，避免「在路上什么也干不了」。

### 2.3 随身小背包 `bag` 与回家归位
- `items_state.location` 扩展合法位置 **`bag`**（随身背包，软容量 12 件；非硬报错阻断，满包时提示放不进或建议先寄存，优先存基础货）。先用 `PRAGMA table_info(items_state)` 确认无 SQL CHECK 约束；代码侧位置白名单常量（`SpaceGM` / `StorageEngine`）同步加入 `"bag"` 与中文标签「随身小包」。
- 外出时商店购买、采集、钓鱼、当地小吃默认先落入 `bag`；回到阁楼后支持一键「把包里食物放进冰箱 / 纪念品摆上窗台架子」（复用 `store_pantry` / `place` 定位 `bag` 内物品），也支持小镇邮局「次元物流寄回阁楼」（邮费 2 星贝，走钱包扣费，仪式感小设计）。
- 她在外出时收到群友 `%喂` 或礼物：若 `layer != "home"` 且背包未满，默认落到 `bag`（她在外面就能当场拆开吃投喂），满包则落回阁楼桌面并在场景提示里说明「有一份礼物先帮你送回了阁楼桌上」。

### 2.4 回家保护与生物钟耦合
- `sleeping_dream` 深睡期与夜间宵禁生效时**禁止出门**（`world_explore` 返回「这会儿困得厉害/夜深人静，还是先好好睡觉吧」）。
- 距常规入睡时间不足 1.5 小时而她仍在户外/真实场景：自主环内源动因置顶「时间不早了，得回家了」，建议 `return_home`；回阁楼后正常进入原有睡眠与做梦循环（`run_dream_consolidation_cycle` 不受影响）。

---

## 三、可实用物品（Utility Items）完整体系

### 3.1 四类别边界（根治「雨伞只能摆、手电筒能吃」）

| 类别 | 典型例子 | 触发动作 | 生效机制 | 消耗与循环 |
| --- | --- | --- | --- | --- |
| 食物/饮品 `food`/`drink` | 奶茶、红烧肉、药膳汤 | `eat` / `drink` | **双室胃排空 PK（`gut_depot` → 血浆 `substance_load` 半衰期代谢）** + `pharma` 状态卡 | 按份消耗 `servings_remaining`；吃下后 FIFO 给原送礼人计心意 |
| 穿戴件 `equip` | 羽绒服、遮阳帽、发簪 | `equip` / `unequip` | 穿戴期间改外观、保暖桥接与穿戴状态卡 | 不消耗，可脱下 |
| 光环摆件 / 奇物 | 香薰蜡烛、小暖盆、星砂瓶 | `display` / `place` | **被动持续**：摆在展示位挂 `aura_` 卡，撤走即关 | 不消耗（陈列） |
| **实用物品 `utility`** | 雨伞、手电筒、保温杯、暖手宝、水壶、书、鱼竿、野餐垫 | **`use`（主动使用）** | **一次主动操作触发直接环境/体感变化 + 有时效短期状态卡**（**不进胃、不走胃 PK**） | **次数或耐久**：用一次扣一次，耗尽进垃圾桶/空壳 |

**判定口诀**：进嘴代谢的是食物；穿在身上的是穿戴；摆着持续生效的是光环；**要拿出来主动操作一下才生效、有次数或耐久消耗的是实用物品**。
特例厘清：
- **保温杯**：空杯本身是耐用 `utility`（可装热水/暖手；装热水后 `use` 喝一口自备热饮补少量水分与暖意，喝的是杯里的水但不需每次生成新杯）。简化实现：保温杯 `use` 在背包有饮品时优先消耗 1 份饮品并附赠暖感/杯具保温加成，没有饮品时直接 `use` 需先用「装热水」动作或提示无水喝（默认规则：**保温杯 `use` 自带一次温水饮用效果**，每日内置余水量随装水补充，首版实现用「保温杯水囊余量 `drink_charges` 5 口、在家 `use` 或 `refill` 装满」简单清楚，外出喝一口热水不占胃大餐 PK 只走微水量与暖意）。
- **清凉油/风油精**：外用涂抹为 `utility`——**绝不产生胃内 `alcohol`/`sugar` 负荷、绝不写 `taste_trace`（味觉）**，只写清凉醒神状态卡与 `touch_trace` 局部凉感。

### 3.2 四层判别规则（接入 `resolve_incoming_item`）
1. **显式组件或显式字段（最高优先）**：
   - 栈组件含 `ihh:utility` 或 `props["utility_profile"]` 存在；
   - 统一归类字段：`category = "utility"`、`inedible = True`、`is_curio = False`、`namespace_id = "util:<item_key>"`（**严禁 `curio:` 或 `decor:` 前缀**）；
   - **同步修改 `resolve_incoming_item` 的 `is_curio` 逻辑**：把 `"utility"` 加进排除集合（原 `prof.inedible and prof.category not in {"ingredient","decor","outfit","keepsake"}` 会把 utility 误打为 curio，必须加 `"utility"`）；
   - `affordances = ["use", "inspect", "place", "store", "trash"]`（不给 `eat`/`drink`/`store_pantry`）；
   - `preferred_container` 默认 `desk`（外出获得则落 `bag`）。
2. **内置实用物品目录 `UTILITY_ITEM_CATALOG`（零 LLM 秒判）**：收录 12 类常见日用品，自带 `utility_profile` 与商店基准价（见 3.4 表）。
3. **GM 物性审查扩展（仅对非内置陌生物；遵守现有失败兜底不入库规则）**：
   - `item_catalog` 现有表不删列，新增属性存 `physical_props` 或词典缓存扩展；GM 输出 JSON 允许 `item_category: "utility"` 与 `use_profile`，落库时写 `category="utility"`, `inedible=1`；只有真实 `gm_inferred` 才入库，失败兜底照旧丢弃不入库。
4. **启发式兜底纠偏（修 `heuristic_fallback_profile` 默认食物 bug）**：
   - 先匹配食用线索词根（饭/面/汤/茶/糖/果/肉/糕/奶/酒/菜/粥/饼/蛋/薯/豆/蜜/糖/咖啡/可可/果汁等）→ 给食物/饮品卡；
   - 命中实用物词根（伞/灯/扇/手电/暖手/眼罩/水壶/保温杯/书/笔/纸/剪/工具/电池/充电/相机/镜/梳/贴/膏/清凉油/风油精/鱼竿/钓竿/野餐垫/除草/铁锹/扫帚/拖把/抹布/防晒）→ 返回 **`category="utility", inedible=True, item_key="util_auto_..."`** 的保守实用卡（基础 `general_use` 场景，无饱腹糖分水分），后台异步交 GM 精细补卡；
   - 仍不命中的抽象小物才走原 `curio` 分支。

### 3.3 `ihh:utility` 组件定义（接入 Data Components 校验器与造物工坊）
- 在 `BUILTIN_COMPONENT_SPECS` / `validate_component_value` 注册 `"ihh:utility"`（类型 `dict`），并在 `forge` 校验白名单（48 个内置键 + 官方键机制）中自动可用。
- 结构 Schema：
```json
{
  "kind": "rain_shield | warm_pack | light | vacuum_flask | watering_can | fishing_rod | picnic_mat | reading | cleaning | cooling | ointment | sun_guard | outdoor_view",
  "uses_total": 20,
  "consumable_type": "durability | count | none",
  "durability_cost": 1,
  "cooldown_sec": 120,
  "scene_tags": ["rain", "snow", "cold", "heat", "dark", "clutter", "leisure", "fishing"],
  "outdoor_only": false,
  "effects_on_fit": {
    "physio_cues": {"wetness_delta": -30, "warm_cue": 0.4},
    "status_card": {"suffix": "dry_umbrella", "duration_sec": 2700, "name": "干爽避雨", "cue_text": "伞面把雨点挡在外面，身上干干爽爽"},
    "mood_nudge": {"direction": "care", "strength": 0.08},
    "special_unlock": "rain_comfort"
  },
  "effects_on_miss": {
    "trace_text": "在屋里把伞撑开转了一圈，又赶紧收了起来。"
  }
}
```
- **耐久映射**：`consumable_type == "durability"` 时同步维护 `ihh:max_damage` 与 `ihh:damage`（`uses_total = max_damage - 起始 damage`），写回 `stack_json` 与 `physical_props_json` 保持一致；含不同 `damage` 的工具 `stack_hash` 不同 → **磨损过的工具不和全新工具混堆**（符合 MC 组件一致规则），且天然兼容已有 `repair` 修理机制。
- **次数消耗型**：`uses_total` 存于 `utility_profile.uses_remaining`（组件 `ihh:consumable` 或 `physical_props` 同步记录），随 `item_provenance` 批次 `qty_remaining` 扣减保持一致（对包装内多份暖手宝按物品份数扣 `servings_remaining`，`use` 一次消耗 1 件）。
- **`use` 绝不触发赠礼 `gift_credited` 或真人 `feed_count`**：工具是用来用的，不是替送礼人刷好感。

### 3.4 14 类内置实用物品参数、室内外效果与商店价目（代码目录 `UTILITY_ITEM_CATALOG` 实际为 14 项）

| 物品（建议 `item_key`） | `kind` | 室内 `use` 表现 | 小镇/真实户外 `use` 价值效果 | 次数/耐久与冷却 | 商店基准价（星贝） | 默认商店 |
| --- | --- | --- | --- | --- | --- | --- |
| 折叠雨伞 `umbrella` | `rain_shield` | 调侃「屋里没下雨」（不扣耐久） | 雨雪天：防淋湿（`wetness` 不增/下降），挂 45 分钟「干爽避雨」卡；晴天海滩可遮阳 | 耐久 20，冷却 5 分钟 | **45** | `shop_daily` |
| 保温杯 `thermos_cup` | `vacuum_flask` | 装温水/喝一口温水 | 户外冷天喝一口热茶：补少量水分、暖意卡 1h；在外省去买 25 星贝热饮的钱 | 水囊 5 口（在家免费补满温水），外壳耐久 40 | **55** | `shop_daily` |
| 暖手宝 `hand_warmer` | `warm_pack` | 轻暖手小舒服 | 温度 <10°C 或 `chilly/freezing`：挂 2h「手心暖融融」卡，抵消部分冬日冷意 | 5 次（或按份），冷却 10 分钟 | **28** | `shop_daily` |
| 手电筒 `flashlight` | `light` | 照墙角小光斑 | **夜晚/暗林**：开启 30 分钟照明，**解锁夜间稀有采集**（荧光蘑菇、萤火虫观察、夜光贝壳） | 耐久 30，冷却 2 分钟 | **50** | `shop_daily` |
| 园艺水壶 `watering_can` | `watering_can` | 浇窗台绿植 | **农场**：给指定菜畦浇水（保湿 + 缩短剩余生长 15%、品质 +0.1） | 耐久 50，每畦每阶段最多有效加速 2 次（防无限秒熟） | **30** | `shop_seed` |
| 园艺铲 `garden_trowel` | `garden_trowel` | 松松盆栽土 | **农场**：播种必带/清杂草、翻土提质（播种时背包有园艺铲则作物初始品质 +0.05） | 耐久 60 | **25** | `shop_seed` |
| 鱼竿 `fishing_rod` | `fishing_rod` | 拿着比划两下 | **海滩/渔港/溪边**：开启两阶段 `fish` 垂钓——**无鱼竿不能钓鱼** | 耐久 40，每次垂钓扣 1 | **75** | `shop_daily`（或渔港 `shop_fishery` 同价） |
| 野餐垫 `picnic_mat` | `picnic_mat` | 铺地毯看书 | **公园/海滩/山顶草地**：铺开解锁「户外野餐」状态 2h——野餐期间吃自制食物额外心情满足提升，可邀请在场 NPC 分享 | 耐用无消耗（只收放） | **40** | `shop_daily` |
| 望远镜 `binoculars` | `outdoor_view` | 从窗户看远处海面 | **海滩/后山/城市地标**：`use` 远眺获得专属景观见闻文本与一张「远眺心情开阔」轻卡，提升偶遇观景事件概率 | 耐久 30 | **95**（攒钱大件目标） | `shop_curio` |
| 蒸汽眼罩 `steam_eye_mask` | `warm_pack`（眼罩版） | 睡前敷眼放松：降困意烦躁、给温暖小憩卡 | 旅途劳顿/长椅休息时同样有效（室内户外通用） | 1 次 | **12** | `shop_daily` |
| 外用清凉油 `cooling_balm` | `ointment` | 困乏涂太阳穴：清凉醒神卡 45m，**零酒精零味觉** | 夏季户外防蚊叮清爽感 + 醒神卡 | 15 次 | **16** | `shop_daily` |
| 抹布 `cleaning_cloth` | `cleaning` | **清理 1 件 `clutter_items` 杂物、整洁度提升** | 清理农场工具杂物 | 20 次 | **10** | `shop_daily` |
| 防晒霜 `sunscreen` | `sun_guard` | 香香润润 | **晴天正午户外/海滩**：预防「晒得脸发烫」小不适卡 3h | 20 次 | **25** | `shop_daily` |

### 3.5 触发与事务结算细节
1. **主通路 `space_interact(action="use", target_event_id=..., portions=1, note="")`**：
   - `tools/habitat_tools.py` `valid` 集合加入 `"use"`；`main.py` `tool_space_interact` docstring 的 `action` 说明同步加入 `use`（同步更新若有测试断言动作字符串集合）。
   - `SpaceGM.consume_item_via_actor` 增加 `elif act == "use":` 分支调用 `store.use_utility_item(...)`（在 `memory_field.py` 新增事务方法 `_use_utility_item_locked`，全程 `with self._lock` + `BEGIN IMMEDIATE`）：
     - 查找目标（支持 `bag` 随身包、桌面、收纳位置；优先精确 `event_id` 或物品 ID，否则按名称模糊匹配最近一件存活实用品）；
     - 校验 `utility_profile` / `ihh:utility` 存在；次数 >0；不在同件冷却内（冷却写 `props["next_use_ts"]`）；
     - **场景判定**：构造 `scene_context`（`is_outdoor = layer != "home"`、`weather_kind`（当前所在地天气，非家庭天气）、`temp_c`、`hour`、是否雨雪、`is_dark`（日落后或室内暗光）、`clutter_count`、当前湿度 `wetness`）；
       - `outdoor_only` 物品在室内触发 `effects_on_miss` 文案；有对应 `scene_tags` 命中当前场景或通用 `leisure`/`reading` 类 → `fit = True` 走 `effects_on_fit`；未命中标签走 `effects_on_miss`（耐用物不扣耐久，消耗物照扣 1 次）。
     - **效果落库**：
       - 环境物理：`wetness_delta` 作用于当前场所湿度/体感痕迹（室内影响 `state_home.wetness` 或 `state_physiology` 雨湿痕迹）；
       - `status_card`：写入 `active_effects_json`，`effect_id = "util_" + suffix`（独立 `util_` 前缀，不与 `aura_` 或药理卡冲突）、`managed_by="utility_item"`、`source_item_id=行 item_id`、`expires_at=now+duration_sec`——**复用现有按 `expires_at` 到期清理机制**（注意核对现有清理逻辑是否只清特定 `managed_by`：实施时确认 `advance_time` 或 `consume_event` 对 `active_effects` 过期清理是无差别按 `expires_at` 过期剔除，若有白名单则把 `"utility_item"` 纳入）；
       - 禁止字段断言（测试强制）：`stomach_load` 不因 `use` 增加、`gut_depot_json` 不写入、`substance_load_json` 不增加 `alcohol/sugar/caffeine`、`taste_trace` 不写入；
       - 扣耐久（`ihh:damage` + `damage` 同步 `stack_json`）或扣次数/份数（同步 `item_provenance` FIFO `qty_remaining` 扣减但 `origin_kind` 非 gift 不入账好感）；耗尽时标 `status="consumed"`, `event_consumption` 标 `consumed_action="used_up"`，并调用 `resolve_matching_thoughts(source_event_id=...)` 结清关联念头；
     - 写 `space_events`（`kind="self"`, `payload={"action":"use","item_name":...,"fit":fit}`）并重建投影。
     - 返回 LLM 的文本：**纯非数字第一人称体感句**（由 `trace_text` 模板 + 场景变量拼装），不含百分比/具体点数。
2. **场景提示与自主内源动因**：下雨且雨伞在 `bag`/桌面 → 物件行尾加 `（外面正下雨，可 use 撑伞）`；手冷/天冷有暖手宝、暗林有手电筒、菜畦干燥有水壶同理。并加入 `detect_endogenous_impulses`。
3. **群友/管理员触发**：
   - 新指令 **`%用 <物品>`**（沿用 `%喂` 权限与频率检查框架）；
   - NL 解析增加 `act_kind="use"`（正则/词组识别「撑伞/撑开伞/用一下/用上/敷上/打开手电/照一照/泡杯热水」+ 现存实用品名），走真实 `use` 结算；
   - `%喂` 喂到 utility 物品返回专属俏皮文案：「「{name}」是用来用的，不是吃的啦～想看我用它可以说『用一下{name}』或直接 `%用 {name}`」，替换原硬邦邦的「扔垃圾桶」提示。

---

## 四、星湾小镇（虚拟聚落）空间与功能场所

### 4.1 八大场所明细

| `location_id` | 名称 | 主要功能与可交互 | 可采集 / 产出 | 专属联动 | 常驻 NPC（位置基准） |
| --- | --- | --- | --- | --- | --- |
| `vil:plaza` | **海湾小广场** | 交通枢纽、公告栏（每日简报/事件）、**次元传送门实体地标**、邮差信箱 | 广场喂鸽子小场景（可花 3 星贝买鸽粮，也可免费看鸽群） | 传送门 `portal_travel` 地标所在处 | 小满（邮差）、阿澈（白天常在广场画画） |
| `vil:park` | **海风公园** | 散步、长椅阅读（`use` 书）、野餐（`use` 野餐垫）、逗猫 | 蒲公英/野花/四叶草/松果（秋季）、春季浆果 | 野餐垫铺开解锁野餐共享 | 老周（园丁）、爱猫婆婆（上午/下午） |
| `vil:beach` | **月汐海滩** | 踏浪、堆沙、看日出日落、垂钓 | 贝壳、海螺、海玻璃、漂流瓶（含手写信/小线索）、退潮稀有贝壳 | 防晒霜防晒、遮阳、望远镜远眺海平线 | 海伯（上午/下午在海滩或栈桥） |
| `vil:farm` | **半山花田农场** | **6 块共享菜畦种植**、浇水、收获、种子铺 | 种植的蔬菜/草莓/薄荷/花材 | 园艺水壶浇水加速、园艺铲提质 | 禾婶（农场主） |
| `vil:market` | **集市商店街** | **杂货食材铺、实用百货铺、奇物寄卖行**（逛街购物与出售变现） | 商店商品购买、二手奇物淘换 | 商店街事件（集市小摊、折扣） | 林姐（食材杂货）、旧物先生（寄卖行） |
| `vil:teahouse` | **街角茶馆咖啡屋** | 店内点热饮即饮、外带热饮、歇脚听雨 | 购买热可可 25 / 桂花乌龙 22 / 热美式 20 / 手冲拿铁 28（星贝），即买即饮或外带打包 | 保温杯外带热茶（外带时把饮品或温暖装入保温杯） | 苏姨（老板娘） |
| `vil:woods` | **后山树林与溪边** | 远足、听鸟叫、溪边散步、夜探萤火虫 | 野果、蘑菇（带食毒成分卡）、树枝/干柴（手作原料）；**夜间且手电照明时解锁荧光蘑菇与萤火虫观察** | 手电筒夜间必带、清凉油防虫 | 守林人（白天巡山，夜间不在场） |
| `vil:pier` | **旧渔港栈桥** | 看渔船、海钓 | **钓鱼产出鲜鱼**（鲫鱼/海鲈/小杂鱼/意外铁盒奇物） | 鱼竿必需（`use` 或随身包内有鱼竿即可抛竿） | 海伯（傍晚常在渔港）、渔市摊主 |

### 4.2 场所状态组成（模板 + 实时变量，0 LLM）
每个场所 `get_location_view(location_id, now)` 返回给工具/LLM 的场景块由本地状态拼装（无模型调用）：
- 场所静态一句核心氛围描述；
- 当前该场所天气与光线（小镇统一用小镇海湾天气 `weather_engine` 结果；真实场景用 `world_trips` 当地天气）；
- 当前正在发生的 1 句风物细节（来自当日小镇简报 `location_flavors[location_id]`）；
- 当前在场 NPC（名字与一句可见动作状态，如「老周正蹲在月季圃边剪枝」）；
- 进行中的世界小事件（`world_events` 中 `location_id` 匹配且 `status in ("open","active")`）；
- 当前可采集资源提示与附近可去的相邻场所 ID 列表。

**小镇相邻距离图（用于计算路程秒数与 SVG 地图连线）**：
- `plaza` 为中心：距 `park` 8 分钟、`market` 6 分钟、`teahouse` 5 分钟、`beach` 12 分钟；
- `beach` ↔ `pier` 6 分钟；`beach` ↔ `park` 10 分钟；
- `farm` ↔ `park` 12 分钟、`farm` ↔ `market` 14 分钟、`farm` ↔ `woods` 15 分钟；
- `woods` ↔ `park` 15 分钟、`pier` ↔ `woods` 22 分钟；其余跨对角路径按图上最短路径（BFS/Dijkstra 静态权重）算分钟数。

---

## 五、功能性 NPC 与高质量本地模板对话引擎（当前定稿：纯本地模板）

### 5.1 8 位核心 NPC 人设表

| `npc_id` | 名字 | 身份与主场所 | 性格与说话风格 | 喜好标签（`favorite_tags`） | 与经济/世界连接 |
| --- | --- | --- | --- | --- | --- |
| `npc_laozhou` | 老周 | 海风公园园丁 | 温和慢吞吞、说话爱带花草比喻、慈祥 | 花、茶、园艺、书 | 种子园艺咨询、花苗交易与小镇花艺 |
| `npc_heshen` | 禾婶 | 半山农场主 | 爽利大嗓门、热心肠、直来直去 | 新鲜蔬菜、谷物、乡土点心 | 种子铺老板、收购农产品与她种的菜 |
| `npc_linjie` | 林姐 | 集市杂货食材铺老板 | 精明爽快、会做生意、爱给熟客留好货 | 零食甜点、实惠好物 | 食材杂货铺，收手作食品与自制点心 |
| `npc_jiuwu` | 旧物先生 | 奇物寄卖行老板 | 儒雅神秘、慢条斯理、爱给旧物讲故事 | 奇物、贝壳、手作摆件、旧书 | 奇物寄卖行，**收购奇物与手作工艺品** |
| `npc_haibo` | 海伯 | 月汐海滩/旧渔港老渔夫 | 豪迈爽朗、嗓门亮、爱讲海上的老故事 | 鲜鱼、烈一点的热汤、贝壳 | 收鲜鱼渔获、讲潮汐与钓鱼技巧 |
| `npc_suyi` | 苏姨 | 街角茶馆咖啡屋老板娘 | 温柔细致、轻声细语、记性极好 | 茶饮、咖啡、精致甜点 | 茶馆饮品销售，外带与热饮心意 |
| `npc_xiaoman` | 小满 | 海湾广场邮差少女 | 活泼叽叽喳喳、好奇心强、爱分享八卦 | 糖果、漂亮小玩意、旅行见闻 | 传递小镇新闻、公告事件线索、广场引导 |
| `npc_ache` | 阿澈 | 广场画画青年 / 传送门引路人 | 文艺随性、温和浪漫、向往远方 | 画册、风景、特色小吃 | **次元传送门灵感推荐与导览** |

### 5.2 NPC 数据表（与真人关系严格隔离）
- `world_npcs`：`npc_id PK, name, role_title, location_id, personality_md, speech_style, favorite_tags_json, work_hours_json, shop_id, enabled`（初始化幂等 seed 8 条，`INSERT OR IGNORE` 不覆盖用户后续修改的人设）；
- `world_npc_relations`：`npc_id PK, familiarity REAL DEFAULT 0, warmth REAL DEFAULT 0, chat_count INTEGER DEFAULT 0, last_talk_summary TEXT, known_facts_json TEXT, recent_line_keys_json TEXT DEFAULT '[]', updated_at REAL`；
  - `familiarity`/`warmth` 范围 0~1（仅供本地引擎判定「初识 / 熟络 / 投缘」三档称呼与语气，**不向星澜暴露数字**，给她描述「老周已经很熟悉你来了」或「你们还不太熟」）；
  - **NPC 赠送星澜的物品**：`origin_kind` 记为 **`"quest"`**、`origin_actor_id = "npc:<npc_id>"`、`origin_name = NPC名`，**绝不记 `"gift"`**——这样 NPC 送礼不会挤占或污染真人 QQ 好友的赠礼心意账本与周上限。

### 5.3 本地模板对话引擎 `core/world_npc_dialog.py`（0 LLM、效果优先、有记忆感不车轱辘）

由于作者定稿 `world_npc_llm_dialog = false`，NPC 对话**绝不能只是 3 句静态复读**。本地模板引擎采用「**意图识别 + 多维度标签匹配 + 分关系阶段措辞 + 上下文槽位插值 + 近期台词防复读队列**」架构：

1. **玩家消息意图分类（纯规则，覆盖 12 类意图）**：
   - `greet`（打招呼/问好：「你好」「早」「嗨」+ 直接点名 call）；
   - `ask_shop`（问商品/价格/推荐：「有什么」「多少钱」「买点」「卖什么」「推荐」）；
   - `ask_direction`（问路/问地方/问传送门：「怎么去」「在哪」「传送门」「海边怎么走」）；
   - `ask_advice`（请教技巧：「怎么种」「怎么钓」「怎么做」「什么好吃」）；
   - `chat_weather`（聊天气/风景：「天气」「下雨」「冷」「海」「风景」）；
   - `chat_town_event`（聊当前小镇事件/公告：提及当前 `world_events` 关键词或「活动」「发生什么事」）；
   - `give_gift`（星澜送礼给 NPC：当动作同时携带赠送物品时优先走赠送结算）；
   - `ask_about_self` / `ask_about_bot`（问 NPC 自己的事：「你是谁」「你叫什么」「你喜欢什么」「你在这干嘛」）；
   - `farewell`（道别：「拜拜」「我先走」「再见」「下次聊」）；
   - `thanks`（感谢：「谢谢」「多谢」）；
   - `joke_casual`（闲聊/开玩笑/普通寒暄兜底）。
2. **回应模板池的多维组织**：每位 NPC 按 `(意图类别 × 关系档位[初识 stranger / 熟络 familiar / 投缘 close] × 语气变体 4~8 条)` 建立模板池——**8 位 NPC × 12 意图 × 3 关系档 × 平均 4 条 ≈ 1100+ 句本地化自然台词**（实现时可结构化为 8 个基础人设风格变换器 + 公共场景语料 + 每位专属 60~100 句个性签名台词，保证不同 NPC 声口差异鲜明，不千人一面）。
   - 每个意图的回应包含**声口外壳 + 实质内容插槽**：例如问商品时，内容插槽插入该 NPC 店里**当日真实货架**（挑 2 样今日特价或招牌商品 + 真实价格「林姐家今天刚到的草莓苗 18 星贝，想做点心的黄油也新鲜」）；聊天气插槽插入**当前真实天气标签与体感**；聊小镇事件插槽引用**真实存在的当日 `world_events` 标题与线索**——**本地模板说出来也是和现实状态严丝合缝的，绝不空泛**。
   - 关系档位语气差异：初识礼貌客气略带生疏（「你好呀，是第一次来集市吧？」）；熟络自然热络（「是你呀，今天又来逛啦？」）；投缘亲近带调侃与惦记（「我就猜你今天得来，刚给你留了份新鲜的！」）。
3. **防复读队列**：每次选出候选台词后，过滤掉 `recent_line_keys` 里最近 8 次已说过的模板键；选中后把该键 push 进队列并截断保留最近 8 个，持久化到 `world_npc_relations.recent_line_keys_json`。同一个会话连续聊 10 句也不会重复同一句话。
4. **确定性种子随机**：随机选择使用 `random.Random(f"{npc_id}:{int(now // 60)}:{intent}:{chat_count}")`——单条请求内稳定，同一分钟内重放可复现，不同分钟与交互次数自然变化。
5. **实质性交互结算（不只说话）**：NPC 对话过程中若涉及买卖或帮助，由工具引导星澜用 `world_market` 真实成交；送礼给 NPC（`world_explore(action="give_npc", npc_id=..., target_event_id=...)` 或在 `talk` 参数带 `gift_event_id` 可选扩展）走真实物品扣减与 `world_npc_relations` 增减（喜欢标签 +0.05 暖意、一般 +0.02，上限 1.0），返回 NPC 收到礼物时的专属惊喜台词。
6. **预留 LLM 开关**：保留 `world_npc_llm_dialog` 配置项（默认 `false`）；未来若设为 `true`，走 `gm_provider_id` 调一次结构化 JSON 扮演，由本地规则引擎核验折扣与赠礼上下限后入账。本阶段默认完全不走这条分支。

---

## 六、次元传送门与真实地理世界（全免费 OSM 栈）

### 6.1 入口与规则
- 海湾小广场有实体地标「月汐传送门」；默认配置 `portal_from_home = true`，星澜在阁楼或小镇任意非睡眠、非黑名单场景均可直接开启次元门出发（省得必须每次先走到广场太繁琐，广场作为它的实体地标景观与首次介绍点）。
- 返程 `return_home`：从任意真实地理场景开启回程门，计 15~20 分钟回程耗时，落回阁楼（或海湾小广场可选）。

### 6.2 免费 API 适配层 `core/geo_travel.py`（默认 `world_map_provider = "osm"`）

| 能力 | API 端点与参数 | 超时与节流 | 缓存与降级 |
| --- | --- | --- | --- |
| **地理编码（地名→坐标）** | `GET https://nominatim.openstreetmap.org/search?q=<地名>&format=jsonv2&limit=5&accept-language=zh-CN`，Header 带合规 `User-Agent: InnerHabitat-StarryBay-World/1.0 (https://github.com/AcceleratorYue/astrbot_plugin_inner_habitat)` | `timeout=8.0`；进程内串行锁保证相邻请求间隔 ≥1.1 秒（遵守 Nominatim 公共使用政策） | `world_geocache` 表缓存 30 天（键 = 小写去空白归一化查询串）；未命中且超时/失败 → 先查 `world_geocache` 历史记录 → 再查内置离线地标模糊匹配 → 都不中返回清晰错误文案「暂时没查到这个地方的坐标，可以换个更具体的名称试试」 |
| **周边真实 POI 检索** | `POST https://overpass-api.de/api/interpreter`（或 `GET` data 参数）Overpass QL：查以 `(lat,lon)` 半径 `1500m` 内 `nwr["leisure"="park"]`、`["natural"="beach"]`、`["amenity"~"^(cafe|restaurant|fast_food|bakery)$"]`、`["tourism"~"^(attraction|viewpoint|museum)$"]`、`["shop"~"^(bakery|deli|confectionery|supermarket)$"]` 前 25 个 `out center tags;` | `timeout=8.0` | 结果存 `world_trips.pois_json`（本次旅行实例级缓存，不重复打 Overpass）；超时/不可达返回 `[]` 并标 `poi_source="fallback_template"`，用内置区域场所模板（如「滨海步道」「老街早餐铺」「街角公园」）兜底，不卡死旅行 |
| **目的地实时天气/体感/日出日落** | **直接复用现有 `core/weather_engine.py` 的 Open-Meteo 拉取逻辑**：传 `lat, lon`（Open-Meteo 全球免费免 Key，支持返回 `temperature_2m, apparent_temperature, precipitation, weather_code, wind_speed_10m, sunrise, sunset`） | `timeout=10.0`；按 `(round(lat,2), round(lon,2), 20分钟桶)` 缓存 | 存到 `world_trips.weather_json` 与 `world_state` 外景天气键；**与家里 `weather_cache_json` 完全分离（双天气隔离）**：她去哈尔滨下雪时天津家里照常晴天。失败退回现有 `simulate_seasonal_weather`（明确标注为模拟天气） |
| **地理人文知识（地名简介）** | `GET https://zh.wikipedia.org/api/rest_v1/page/summary/<quote(词条)>`（Header 带 `User-Agent`，只读摘要 `extract` 字段） | `timeout=6.0` | 随 `world_geocache` 一起缓存 30 天；超时/404 返回空摘要，人文描述降级为基于真实坐标、行政区划 `display_name` 与 POI 标签的事实性导览，**不编造假历史典故** |

**HTTP 客户端统一规范**：使用 `httpx.Client(trust_env=False, timeout=...)`（本机线上已验证 `trust_env=False` 避开代理路由假 IP 问题），同步阻塞请求通过 `asyncio.to_thread` 包裹，绝不卡 AstrBot 主事件循环。

### 6.3 离线内置真实地标兜底包（代码实现 18 个，自带真实经纬度与预置风土简介）

即使外部 Nominatim/Wikipedia 全断网，也能凭内置表直接出发（天气尝试 Open-Meteo，断网退回季节模拟）：

| 内置 `slug` | 地名 | 坐标 (lat, lon) | 风土标签（用于本地小吃与纪念品匹配） |
| --- | --- | --- | --- |
| `tj_wudadao` | 天津·五大道文化旅游区 | 39.1130, 117.1990 | `tj, north, historic` |
| `tj_haihe` | 天津·海河风景区（天津之眼） | 39.1536, 117.1800 | `tj, river, night_view` |
| `bj_gugong` | 北京·故宫/景山 | 39.9163, 116.3972 | `bj, historic` |
| `sh_waitan` | 上海·外滩 | 31.2400, 121.4900 | `sh, river, modern` |
| `hz_xihu` | 杭州·西湖 | 30.2425, 120.1488 | `hz, lake, tea` |
| `cd_kuanzhai` | 成都·宽窄巷子 | 30.6630, 104.0550 | `cd, sichuan, spicy` |
| `cs_taiping` | 长沙·太平老街/湘江 | 28.1920, 112.9760 | `cs, hunan, spicy` |
| `xa_dayanta` | 西安·大雁塔/大唐不夜城 | 34.2186, 108.9640 | `xa, northwest, noodle` |
| `nj_fuzimiao` | 南京·夫子庙秦淮风光带 | 32.0205, 118.7880 | `nj, river, snack` |
| `wh_jiangtan` | 武汉·江汉路/江滩 | 30.5850, 114.2950 | `wh, hubu, noodle` |
| `xm_gulangyu` | 厦门·鼓浪屿 | 24.4467, 118.0670 | `xm, sea, fujian` |
| `sy_yalong` | 三亚·亚龙湾海滩 | 18.2140, 109.6410 | `sy, beach, tropical` |
| `qd_zhanqiao` | 青岛·栈桥/八大关 | 36.0586, 120.3200 | `qd, sea, beer` |
| `hrb_zhongyang` | 哈尔滨·中央大街/松花江畔 | 45.7710, 126.6180 | `hrb, snow, northeast` |
| 以及世界 4 点 | 东京·浅草寺（35.7148, 139.7967）、大理·洱海（25.8000, 100.1900）、重庆·洪崖洞（29.5625, 106.5780）、香港·维多利亚港（22.2940, 114.1690） | 见左 | 各自标签 |

### 6.4 地方特色小吃与纪念品（**本地预置映射表 + 真实店名冠名，0 LLM 也有地道风味**）

因为 NPC/世界简报默认纯本地模板，**地方特色小吃不能依赖 LLM 临时编**——内置一份 `LOCAL_SPECIALTIES` 数据表（预置 **30+ 城市/地区**的风味食物组件参数与纪念品文案，未预置城市用真实拉到的餐饮 POI 名称现场冠名）：

- **结构**：`tag_or_city_match -> list[{"name", "price", "components": {"ihh:food": {...}, "ihh:pharma": {"pk": {...}}, "ihh:lore": ..., "ihh:tags": [...]}}]`。组件参数直接用真实合理的饱腹、糖、辣、咖啡因、酒精、暖意数值（例如天津锅巴菜：`satiety:0.24, warm_comfort:0.5`；长沙糖油粑粑：`satiety:0.18, sugar:22`；成都冰粉：`hydration:0.18, sugar:18, cold_shock:0.3`；哈尔滨红肠：`satiety:0.28, salt/spice`；云南鲜花饼：`satiety:0.15, sugar:18` 等），写入物品后**吃它完全走现有真实食物 PK 与药理结算**。
- **预置城市清单（首批 ≥28 城/地区）**：天津（煎饼果子/锅巴菜/熟梨糕）、北京（炸酱面/糖葫芦/驴打滚）、上海（生煎包/小笼包/葱油拌面）、杭州（定胜糕/龙井茶酥/片儿川）、成都（冰粉/担担面/红糖糍粑）、重庆（山城小面/红糖冰汤圆）、长沙（糖油粑粑/臭豆腐/茶颜风味奶茶）、西安（肉夹馍/凉皮/甑糕）、南京（鸭血粉丝汤/盐水鸭/梅花糕）、武汉（热干面/三鲜豆皮/面窝）、广州（虾饺/双皮奶/肠粉）、厦门（沙茶面/海蛎煎/花生汤）、三亚（清补凉/椰子饭）、青岛（鲅鱼水饺/海鲜疙瘩汤）、哈尔滨（红肠/锅包肉/马迭尔冰棍）、大连（海鲜焖子）、苏州（生煎馒头/桂花糖藕）、昆明（过桥米线/鲜花饼）、大理（乳扇/喜洲粑粑/鲜花饼）、拉萨（酥油茶/青稞饼）、乌鲁木齐（烤包子/手抓饭）、兰州（牛肉面/甜醅子）、香港（港式丝袜奶茶/菠萝包/鸡蛋仔）、东京（鲷鱼烧/抹茶团子/拉面）、首尔（辣炒年糕/鱼饼汤）、曼谷（芒果糯米饭/泰式奶茶）、巴黎（可颂/法式可丽饼）、瑞士小镇（热可可配芝士面包）、冰岛（肉桂卷/热羊肉汤）、通用海滨城市（炭烤鱿鱼/椰子水）。
- **未预置城市兜底**：用真实拉到的周边餐饮 POI（Overpass `amenity=restaurant/cafe` 返回的真实店名，如「老李家牛肉面馆」）组合生成「<店名> · 招牌热汤面 / 招牌饮品」组件食物（按店名是否含「面/粉/粥/茶/咖啡/糕/饼/汤/锅/串」匹配食物形态 PK 模板）——**用真实世界店名给食物命名，真实感极强且零模型调用**。
- **旅行纪念品表 `SOUVENIR_TEMPLATES`**：按风土标签生成（海滨→「XX 海岸的贝壳冰箱贴 / 手工海玻璃挂饰」；历史古城→「XX 古城手绘明信片 / 砖瓦纹样书签」；北方雪城→「雪花水晶球摆件」；茶园城市→「当地茶香小茶罐」），生成带 `origin_story`（具体购买地点名与日期）的奇物组件物品（`inedible=True`、非光环或带轻微纪念品温暖 `mood` 收藏说明，摆窗台展示）。
- 生成方式：用内置/现场拼装好的标准 `ItemDefinition` 直接注册/写进世界商店或背包物品（地方小吃是消耗品，只在对应旅行实例或商店上架时物化，写 `origin_kind="bought_local"`, `origin_actor_id="trip:<trip_id>"`；纪念品带 `lore` 记录旅行出处）。不强制把每个城市的每个小吃都写进官方 328 目录——通过 `ComponentItemRegistry` 运行时动态注册会话内定义 + `physical_props.item_profile` 内嵌卡双保险（**保证即使重载后物品也能按 `props.item_profile` 吃到原 PK 参数**，这是现有 `_lookup_item_profile_locked` 内嵌卡优先机制天然支持的！）。

### 6.5 旅行记录、拍照与她自己的手账
- `world_trips` 记录一次旅行的完整档案；`world_travel_notes` 记录见闻片段（种类 `sight / food / poi / npc / souvenir / photo`）。
- 拍照：扩展 `take_wardrobe_photo`——当 `world_state.layer == "portal_real"`（或 `village`）时，生图 prompt 自动融入当前地名、当地天气光线、当前 POI 类型与周边地标元素；照片保存到 `plugin_data/astrbot_plugin_inner_habitat/travel_media/<trip_id>/<ts>.png` 并写 `world_travel_notes(kind="photo", photo_path=...)`；同时可在工作区 `生活/旅行手账/` 留引用。**拍照生图仅在她主动调用拍照或管理员点按钮时触发**（沿用现有生图开关与 `wardrobe_image_sync` 习惯，绝不自动每步生图）。
- 旅行手账：
  - 她自己写：扩展 `space_write_trace` 或在 `world_explore` 加 `write_note` 动作——她以**自己的第一人称口吻**写一段旅行手记，工具将其追加到工作区 `生活/旅行手账/YYYY-MM-DD_<目的地slug>.md`，并在 `world_travel_notes` 记一条索引。GM/本地规则绝不替她写第一人称正文；
  - 本地规则给她提供「客观素材提示」：当她在某地结束游览准备返程时，工具返回里附上「本次旅途中你经历了：在 X 吃了一碗 Y、在 Z 买到了 W、看到了…」的客观清单，方便她自己写进日记时参考不漏事。

---

## 七、物品获取闭环：种植 / 采集 / 垂钓 / 购买

### 7.1 农场种植（6 块共享菜畦，`world_plots` 表）

**作物参数表**（产出的 `item_def_id` 在实施 P2 时先从 `data/item_components/definitions` 查找真实存在的草莓/番茄/薄荷/青菜等 `ihh:` 定义 ID；若某作物不存在则内置一个标准 `ItemDefinition` 注册并保证 `%` 名称匹配与 `craft_pack` 标签可识别）：

| 作物 | 种子名 | 种子店售价（星贝） | 基础生长时长（真实小时） | 收获份数 | 产物用途 |
| --- | --- | --- | --- | --- | --- |
| 小白菜 | 小白菜种子 | 8 | 3.0 h | 4 份 | 炒菜/汤食材、可卖 |
| 薄荷 | 薄荷种子 | 12 | 4.0 h | 4 份 | 薄荷茶/莫吉托类调饮、凉拌，也可卖 |
| 番茄 | 番茄苗 | 15 | 7.0 h | 5 份 | 番茄炒蛋/意面/沙拉，可卖 |
| 草莓 | 草莓苗 | 18 | 10.0 h | 4 份 | 直接吃、草莓果酱/蛋糕烘焙，也可卖 |
| 向日葵 | 向日葵种子 | 14 | 8.0 h | 3 支花 + 1 份葵花籽概念（首版简化为花材/摆件奇物 3 支「向日葵花束」可摆可卖） | 摆件/送礼/出售 |

- **生长阶段计算**（纯函数按 `now - effective_start_ts` 比例计算，不靠后台频繁写库）：`p < 0.2` 为 `seed`，`0.2 ≤ p < 0.55` 为 `sprout`，`0.55 ≤ p < 1.0` 为 `grow`，`p ≥ 1.0` 为 `ripe`；每次读菜畦或世界 tick 时重算并持久化最新 `stage` 与 `ready_at`。
- **浇水加成**：每次浇水把 `water_boost_sec` 累加（每阶段最多有效 2 次，每次缩短基础时长 10%，合计最多 20%，同时 `quality` +0.05 上限 1.2）——**没浇水不枯死、不减产惩罚，浇水只是正向奖励**。
- **收获事务**：`harvest(plot_index)` 在 `ripe` 状态执行：原子清空菜畦为 `empty`（同事务）→ 创建 `收获份数` 的对应食材物品（放 `bag` 或农场手边 `desk` 提示带回，`origin_kind="grown"`, `origin_actor_id="self"`, `origin_name="星澜亲手种的"`）→ 写批次溯源（无赠礼入账）→ 返回非数字丰收体感描述。

### 7.2 采集与垂钓

- **采集 `gather`**：
  - 每个野外场所配置资源表 `(item_key_or_def_id, weight, season_tags, weather_tags, need_light)`；
  - 每次采集推进虚拟时间 **10 分钟**（写 `in_transit_until` 式场景耗时或直接改世界时钟锚点——**推荐世界时钟不直接跳 `time.time()`，而是扣体力/精力并记下次可再采集冷却 15 分钟场景冷却 `gather_ready_at`**：因为不能改真实系统时间，消耗场景时间通过「这次采集花费 10 分钟」体现在场景文本与角色精力小消耗上，并让同一采集点进入 15 分钟刷新冷却（写 `runtime_meta` `gather_cd:<location_id>`），自然避免一秒连刷 100 次）。
  - 光照解锁：夜间（`is_dark` 为真）后山树林若当前有生效中的「照明」实用状态卡（`util_` 前缀的 flashlight 卡）→ 资源池加入夜光蘑菇与萤火虫观察条目；无照明则只有零星野果或提示「林子里黑漆漆的，看不太清地上的东西（要是有手电筒就好了）」。
  - 蘑菇类自带 `food`/`pharma` 卡：普通香菇美味安全，极稀有「见手青」或「迷幻菌子」带轻微迷幻/奇特状态卡描述（趣味彩蛋，无害或短期小效果，走 `suspicious_stew_effects` 或自定义 `status_card`）。

- **垂钓 `fish`（两阶段不阻塞 LLM）**：
  - 前置：当前场所在 `{vil:beach, vil:pier, 溪边}` 且 `bag`/随身或当前场所可用物品中有鱼竿；
  - 第一次 `fish`（未在钓鱼状态）：校验鱼竿存在 → 写 `runtime_meta` `active_fishing` = `{"cast_ts": now, "spot": location_id, "rod_item_id": ...}` → 返回「你把鱼线远远抛了出去，浮漂在水面轻轻晃着，等鱼上钩吧……（过一会儿再调 fish 收竿）」；
  - 第二次 `fish`（已在钓鱼状态）= 收竿：`dt = now - cast_ts`：
    - `dt < 5s`：太早拉竿，鱼惊跑（「浮漂还没站稳就被你拽了上来，水花溅了一脸，鱼儿早跑啦」）；
    - `5s ≤ dt ≤ 45s`：最佳窗口，按当日天气水情加权随机出鱼（常见鲫鱼/小杂鱼 65%、较好的鲈鱼/海鱼 25%、漂流瓶或旧铁盒惊喜奇物 10%）；
    - `dt > 45s`：鱼吃完饵跑了（「等你半天没来，鱼把饵叼走啦，浮漂空荡荡的」）；
    - 每次收竿（非空跑提示）给鱼竿扣 1 点耐久（`ihh:damage` 同步 `stack_json`），清掉 `active_fishing`；鱼获物品 `origin_kind="caught"`, `origin_actor_id="self"`。

### 7.3 商店与货架价目（内置确定性货架 + 每日特价缓存）

五家店铺表 `world_shops`（自动 seed）：
| `shop_id` | 名称 | 所在场所 | `shop_kind` | 老板 NPC | 收购物品方向 |
| --- | --- | --- | --- | --- | --- |
| `shop_grocery` | 林姐杂货食材铺 | `vil:market` | `grocery` | 林姐 | 自制食品/饮品、农产品、食材 |
| `shop_seed` | 禾婶种子园艺铺 | `vil:farm` | `seed` | 禾婶 | 种子、农场收获作物 |
| `shop_daily` | 日用百货小铺 | `vil:market` | `daily` | 林姐（兼任） | 实用工具、二手日用品 |
| `shop_curio` | 旧物寄卖行 | `vil:market` | `curio` | 旧物先生 | **奇物、手作摆件、贝壳海玻璃、收藏纪念品** |
| `shop_fishery` | 海伯水产摊 | `vil:pier` | `fishery` | 海伯 | 鱼竿配件、收购鲜鱼 |

- 货架条目 `world_shop_stock` 预置（实施时列出完整 SKU 初始化清单 JSON）：
  - 食材铺：大米/面粉/鸡蛋/黄油/牛奶/白糖/草莓酱原料/柠檬/苹果/香蕉/咖啡豆/茶叶/巧克力等常见食材（指向现有 `ihh:` 组件食材或内置食物卡），价格 8~28 星贝；
  - 种子铺：5 种作物种子 + 园艺水壶、园艺铲；
  - 百货铺：3.4 表中全部实用物品（雨伞、保温杯、暖手宝、手电筒、野餐垫、望远镜、蒸汽眼罩、清凉油、抹布、防晒霜、鱼竿）；
  - 寄卖行：6~8 款轮换现货小摆件/奇物（带 `lore`），以及每日 1~2 款「孤品旧物」；
  - 茶馆饮品（在 `vil:teahouse` 单独当货架 `shop_teahouse` 或并入 `shop_grocery` 子货架——建议把茶馆独立为 `shop_teahouse` 第 6 家轻店铺，立点立得饮品到手上）。
- 基础常备 SKU `stock = -1`；每日限量/孤品 SKU `stock` 为正整数；每日特价与折扣写入 `discount`。

---

## 八、简单经济系统（零花钱 + 出售变现）

### 8.1 钱包与每日零花钱（`world_wallet` 单行 + `world_ledger` 流水）
- 初始状态（首次 seed）：`balance = 120`（初始送 120 星贝作为启动零钱），`allowance_daily = 120`（读配置 `economy_daily_allowance` 默认 120），`last_allowance_date` 记为当天（避免 seed 当天重复领）。
- **跨天发放**：`WorldEngine.advance(now)` 计算本地时区 `today = YYYY-MM-DD`：
  - 若 `today != last_allowance_date` → 在同一事务里 `balance += allowance_daily`、写 `world_ledger(kind="allowance", delta=allowance_daily, balance_after=新余额, note="每日零花钱")`、更新 `last_allowance_date = today`；
  - 每次世界 tick 与 `wallet` 查询前都会先跑该幂等检查，确保跨天后及时到账。
- **金钱展示**：给星澜与管理员显示整数余额与最近账目（如「小钱包里还有 286 星贝」）；群友不可见。

### 8.2 出售变现（物品范围、估价与成交）

- **谁收什么**：
  - 食材铺/种子铺/水产摊：收自制食品饮品（`origin_kind="craft"`）、种植产物（`grown`）、采集食用物（`gathered` 且可食）、渔获（`caught`）；
  - 奇物寄卖行：收**奇物/纪念品/采集非食用小物（贝壳、海玻璃、漂流瓶等 `gathered` 或 `curio:`/`decor:` 类别）**与**自制手工艺品/摆件（`origin_kind="craft"` 且非食用）**、闲置 bought 物品。
- **心意物件分寸**：真人赠礼（`origin_kind in {"gift","mail"}`）标为「别人送的心意」——默认估价列表过滤掉或排到末尾标注「（朋友送的礼物）」，她自己或管理员明确指定 `target_event_id` 出售时才允许卖（保留自由但默认不主动撺掇她卖朋友心意）。
- **收购价确定性公式（0 LLM）**：
  `unit_buy_price = max(1, floor(base_price * quality_mult * demand_mult))`：
  - `base_price`：
    - 自制食品/饮品：根据 `nutrition/satiety` 与配方复杂度给 12~32 星贝（例如一份自制曲奇 14 星贝、一碗精致药膳汤 24 星贝、一壶特调果酒 28 星贝——种草莓成本约 4.5 星贝/颗苗折合，做成草莓酱后卖出有清晰的加工增值！）；
    - 种植食材：原料基础价约商店售价的 45%~60%（例如草莓商店卖 10 星贝/份，收购价 6 星贝/份；种一棵草莓苗 18 星贝收 4 份卖 24 星贝或做成草莓酱卖更高）；
    - 自制品手作/奇物摆件：25~65 星贝；
    - 普通贝壳/海玻璃/野花：4~10 星贝；稀有夜光蘑菇/特殊矿石/漂流瓶奇物：25~70 星贝；
  - `quality_mult`：带 `custom_lore` 手写故事/赠言、或高品质作物（浇水加成）为 `1.1~1.3`；
  - `demand_mult`：**每日收购热潮系数**（当日简报本地模板生成 1~2 类热销标签，如「今日手作曲奇与甜点热销：收购价 ×1.2」「今日贝壳与玻璃工艺走俏：×1.2」「今日农家鲜蔬走俏：×1.15」）；
- **售出事务**（后端原子事务）：
  1. 校验物品可卖且份数足够（`portions` ≤ `servings_remaining`）；
  2. 扣物品份数与 `item_provenance` 批次 `qty_remaining`（FIFO 顺序扣但**不触发任何 `gift_credited` 或 `feed_count` 结算**；扣完最后一份标 `status="consumed"`, `consumed_action="sold"`）；
  3. 钱包 `balance += total_price`、`total_earned += total_price`；写 `world_ledger(kind="sell", delta=+total_price, balance_after=..., item_name=..., counterparty=shop_id, note=单价×数量说明)`；
  4. 物品完全卖完时 `resolve_matching_thoughts(source_event_id=...)`；
  5. 返回非数字交易反馈 + 明码金钱（例：「你把 2 罐亲手做的草莓果酱递给林姐，林姐尝了一口夸你熬得浓稠，爽快地数给你 56 星贝。小钱包里现在有 342 星贝。」）。

---

## 九、三层 GM 世界运转架构（当前定稿：世界导演层纯本地模板，0 LLM）

```
1. 世界规则 GM（WorldEngine / SpaceGM，纯确定性本地代码）
   ├─ 世界时钟推进、移动倒计时落点、回家保护
   ├─ 小镇天气与真实目的地天气（双天气独立）
   ├─ 作物生长阶段计算、采集冷却与权重池 RNG、垂钓时机与鱼获 RNG
   ├─ 钱包/账本守恒（津贴幂等发放、买卖与出售扣账、冲正流水）
   ├─ 实用物品 use 事务（次数/耐久/非胃效果/到期清理）
   └─ 原则：任何数值与状态变更只能由本层执行，LLM（未来若开）只能提建议、不能直接改账

2. 世界导演层（当前定稿：本地模板导演 WorldDirectorLocal）
   ├─ 每日小镇简报本地生成器（0 LLM，日期种子确定性，整天不变）
   ├─ 世界小事件生成与结算模板引擎（本地事件库 + 条件触发）
   ├─ NPC 本地对话引擎（第五节，多意图×多关系档×防复读队列）
   └─ 保留接口预留：world_director_llm_brief / world_npc_llm_dialog 开关（默认均 false）

3. 运维 GM（现有 GMObserver + GMAdvisor 550W MOSS）
   ├─ 保持现有全部功能不变，继续负责健康巡检与管理员对话
   └─ 新增 6 条世界零 Token 硬探针 + 3 类世界提案（含回滚/冲正）
```

### 9.1 本地每日小镇简报生成器（`build_daily_brief_local(date_str, weather, npcs, shops, recent_events)`）
- **日期种子确定性**：`rng = random.Random(f"starry_bay_brief:{date_str}")`——同一天无论重载多少次、查多少次，生成的当日简报完全一致（不会每次刷新页面小镇特价就变一次，那样世界就不可信了！）。
- 生成内容存 `world_daily_brief`（`brief_date PK, theme_text, summary_json, created_at, llm_used=0`）：
  - `theme_text`：从 20+ 条时令/天气主题模板选一条并填入真实天气与日期（如「冬日暖阳照进海湾的日子，风比昨天小了些，适合去海滩走走或者晒晒太阳」）；
  - `location_flavors`：8 个场所各配一句今日细节（从各场所 15~25 条带季节/天气插槽的风物描写池抽取，插值天气/时段/作物状态）；
  - `shop_deals`：按权重随机选 2 个 SKU 设 `discount = 0.8`（8 折）或 `0.85`（85 折），写入 `world_shop_stock.discount`（每天只初始化一次，之后当天不变）；茶馆每日一款「今日特调」；
  - `buy_interest`：选 1 个收购类别标签（`homemade_sweet` 自制甜点 / `fresh_veg` 新鲜蔬菜 / `shell_craft` 贝壳海物 / `fish` 鲜鱼 / `curio` 奇物）并给对应类别 `demand_mult = 1.2`（在 `summary_json` 存标签和说明文字，出售估价时读取）；
  - `npc_notes`：为 8 位 NPC 各抽一句今日小状态（如「老周今天心情不错，在哼小曲」「禾婶上午在菜地忙，午后才来店里」）；
  - `story_seeds`：从本地事件库挑选 1~2 个符合今日天气/季节的候选小事件模板 id，写入待触发队列。

### 9.2 本地世界小事件引擎（`world_events`）
- **事件库 `LOCAL_WORLD_EVENTS`（预置 ≥16 个完整事件模板）**，每个包含：标题、触发场所（或 `any_outdoor`）、场景叙事文本模板、可参与方式与本地判定奖励规则、持续时长与过期文案。示例：
  1. **遗落的速写本**（公园/广场）：发现阿澈遗失的画本 → 选择 `join_event` 归还 → 阿澈记下你这份情（NPC 熟悉度+）+ 阿澈送你一枚手绘书签奇物（`quest` 溯源）；
  2. **海滩漂流瓶来信**（海滩）：拾到一只塞着手绘信的漂流瓶 → 阅读获得一段陌生人的温暖短句素材（写进 `world_travel_notes`/见闻）+ 贝壳小物；
  3. **禾婶的求助**（农场）：禾婶一个人忙不过来菜地 → `join_event` 帮忙浇水照料 → 菜畦集体获一次免费浇水加成 + 禾婶送你一包当季种子作为谢礼；
  4. **海伯的渔获分享**（渔港）：海伯今天一网丰收 → 场所在场即可花半价买条新鲜海鱼，或聊聊天听段海上奇遇（触发 NPC 小故事文本池）；
  5. **集市手作小擂台**（集市）：小满撺掇大家拿手作来摆摊展示 → 若背包里有自制手作/食品可参与 → 获得一笔 `quest_reward` 展示奖金（40~70 星贝，走账本）与小镇见闻（**这是活动奖励不是职业打工，符合不设职业要求**）；
  6. **雨后蘑菇圈**（后山/公园，需雨后或湿度高触发）：发现一圈新鲜菌子 → 采集获得 2~3 份蘑菇食材；
  7. **夜光萤火虫林**（后山，夜间 + 带手电照明触发）：看到林间流萤 → 获得「夏夜流萤」轻记忆状态卡与一份特别的见闻记录；
  8. **邮局包裹到站**（广场）：小满喊住你有一个寄给「星澜」的远方小样包裹（食物/小玩意）→ 领取免费小礼物（`quest`）。
- **触发节奏**：每天简报预选 2 个放进广场公告（可见但需去对应场所 `join_event` 或到场触发）；此外她在 `look`/`stroll`/`gather` 时有小概率激活一个未触发且未过期的候选事件（每日自动投放总数上限 3~4 个由世界 tick 控制，保持清爽不刷屏）。所有奖励事务均走账本/溯源，无 LLM 幻觉数字。

### 9.3 世界造物与 GM 造物的位置（当前定稿怎么用 `forge_custom_component_item`）
- 当前默认无 LLM 模式下，商店常规货架和预置 30 城地方小吃/纪念品**全部由本地预置模板直接构造标准 `ItemDefinition`** 并物化进物品行（无需每次都写 `definitions/custom/` 文件）；
- 仅当未来管理员在 GM 对话框（550W MOSS）主动让 GM 设计新物品，或开启 LLM 导演时，才走已有的 `forge_component_item` 提案确认与回滚通道（保持造物工坊受控能力，不在日常无 LLM 循环里自动写 JSON 文件）。

### 9.4 运维 GM 新增探针与提案
- 6 条零 Token 硬探针（接入 `gm_observer.py`）：
  - `world_wallet_negative`（`balance < 0`，severity `bug`）；
  - `world_ledger_mismatch`（`world_wallet.balance` 与账本基准不一致，默认检查最近 500 笔流水滚动一致性，`warn`）；
  - `world_travel_overdue`（`in_transit_until > 0` 且已过期超过 1800 秒仍未落点，`warn`）；
  - `world_plot_invalid_stage`（`stage` 不在合法枚举或成熟时间异常，`warn`）；
  - `world_sold_item_still_active`（`consumed_action='sold'` 但 `items_state.status` 仍为活跃未消费，`warn`）；
  - `world_outdoor_after_curfew`（深夜过 `sleep_start_hour` 后仍在户外未归，`info`）。
- 3 类新提案（`gm_propose_action` 预校验 + `rollback_snapshot`）：
  - `world_allowance_config`（修改 `economy_daily_allowance` 配置，走配置快照回滚）；
  - `world_wallet_adjust`（修正钱包差额：写一笔反向冲正流水回滚，账本永不删改）；
  - `world_event_inject`（向指定场所投放一个指定标题与内容的小镇事件，回滚将其 `status` 标为 `expired`）。

---

## 十、数据库 Schema 设计（`SCHEMA_VERSION` 10 → 11）

在 `MemoryFieldStore.ensure_schema()` 内以 `CREATE TABLE IF NOT EXISTS` 幂等创建全部新表（在现有 DDL 块之后集中添加），最后 `INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('schema_version', '11')`（更新顶部 `SCHEMA_VERSION = 11`）。所有写事务统一使用 `self._lock` + `BEGIN IMMEDIATE` 与现有事务助手一致。

### 10.1 完整建表 DDL 字段规范

```sql
CREATE TABLE IF NOT EXISTS world_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    layer TEXT NOT NULL DEFAULT 'home',
    location_id TEXT NOT NULL DEFAULT 'home:room',
    location_name TEXT NOT NULL DEFAULT '海畔阁楼',
    region_label TEXT NOT NULL DEFAULT '星海湾',
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    timezone_offset_min INTEGER NOT NULL DEFAULT 480,
    arrived_at REAL NOT NULL DEFAULT 0.0,
    in_transit_until REAL NOT NULL DEFAULT 0.0,
    transit_from_name TEXT NOT NULL DEFAULT '',
    transit_target_json TEXT NOT NULL DEFAULT '{}',
    return_layer TEXT NOT NULL DEFAULT 'home',
    return_location_id TEXT NOT NULL DEFAULT 'home:room',
    weather_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_wallet (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    balance INTEGER NOT NULL DEFAULT 0,
    allowance_daily INTEGER NOT NULL DEFAULT 120,
    last_allowance_date TEXT NOT NULL DEFAULT '',
    total_earned INTEGER NOT NULL DEFAULT 0,
    total_spent INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    delta INTEGER NOT NULL,
    kind TEXT NOT NULL,
    item_id TEXT NOT NULL DEFAULT '',
    item_name TEXT NOT NULL DEFAULT '',
    counterparty TEXT NOT NULL DEFAULT '',
    balance_after INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_world_ledger_ts ON world_ledger (ts DESC);

CREATE TABLE IF NOT EXISTS world_plots (
    plot_index INTEGER PRIMARY KEY,
    seed_item_id TEXT NOT NULL DEFAULT '',
    crop_item_id TEXT NOT NULL DEFAULT '',
    crop_name TEXT NOT NULL DEFAULT '',
    planted_at REAL NOT NULL DEFAULT 0.0,
    stage TEXT NOT NULL DEFAULT 'empty',
    watered_at REAL NOT NULL DEFAULT 0.0,
    water_boost_sec REAL NOT NULL DEFAULT 0.0,
    water_count_stage INTEGER NOT NULL DEFAULT 0,
    quality REAL NOT NULL DEFAULT 1.0,
    ready_at REAL NOT NULL DEFAULT 0.0,
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_npcs (
    npc_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    location_id TEXT NOT NULL,
    personality_md TEXT NOT NULL DEFAULT '',
    speech_style TEXT NOT NULL DEFAULT '',
    favorite_tags_json TEXT NOT NULL DEFAULT '[]',
    work_hours_json TEXT NOT NULL DEFAULT '{}',
    shop_id TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS world_npc_relations (
    npc_id TEXT PRIMARY KEY,
    familiarity REAL NOT NULL DEFAULT 0.0,
    warmth REAL NOT NULL DEFAULT 0.0,
    chat_count INTEGER NOT NULL DEFAULT 0,
    last_talk_summary TEXT NOT NULL DEFAULT '',
    known_facts_json TEXT NOT NULL DEFAULT '[]',
    recent_line_keys_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS world_shops (
    shop_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    location_id TEXT NOT NULL,
    shop_kind TEXT NOT NULL,
    npc_owner_id TEXT NOT NULL DEFAULT '',
    restock_hour INTEGER NOT NULL DEFAULT 6
);

CREATE TABLE IF NOT EXISTS world_shop_stock (
    shop_id TEXT NOT NULL,
    sku TEXT NOT NULL,
    item_def_id TEXT NOT NULL DEFAULT '',
    custom_spec_json TEXT NOT NULL DEFAULT '{}',
    display_name TEXT NOT NULL,
    unit_price INTEGER NOT NULL,
    stock INTEGER NOT NULL DEFAULT -1,
    max_stock INTEGER NOT NULL DEFAULT -1,
    discount REAL NOT NULL DEFAULT 1.0,
    category TEXT NOT NULL DEFAULT 'general',
    updated_at REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (shop_id, sku)
);

CREATE TABLE IF NOT EXISTS world_daily_brief (
    brief_date TEXT PRIMARY KEY,
    theme_text TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL DEFAULT 0.0,
    llm_used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS world_events (
    event_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'flavor',
    location_id TEXT NOT NULL DEFAULT '',
    narrative_md TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    choices_json TEXT NOT NULL DEFAULT '{}',
    reward_rule_json TEXT NOT NULL DEFAULT '{}',
    started_at REAL NOT NULL DEFAULT 0.0,
    expires_at REAL NOT NULL DEFAULT 0.0,
    resolved_at REAL NOT NULL DEFAULT 0.0,
    resolution_note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'local_director'
);
CREATE INDEX IF NOT EXISTS idx_world_events_status ON world_events (status, expires_at);

CREATE TABLE IF NOT EXISTS world_trips (
    trip_id TEXT PRIMARY KEY,
    destination_input TEXT NOT NULL DEFAULT '',
    destination_name TEXT NOT NULL,
    address_label TEXT NOT NULL DEFAULT '',
    country_code TEXT NOT NULL DEFAULT '',
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    timezone TEXT NOT NULL DEFAULT '',
    utc_offset_sec INTEGER NOT NULL DEFAULT 28800,
    map_source TEXT NOT NULL DEFAULT 'osm',
    weather_json TEXT NOT NULL DEFAULT '{}',
    cultural_json TEXT NOT NULL DEFAULT '{}',
    pois_json TEXT NOT NULL DEFAULT '[]',
    current_poi_id TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL DEFAULT 0.0,
    ended_at REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'active',
    highlights_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_world_trips_status ON world_trips (status, started_at DESC);

CREATE TABLE IF NOT EXISTS world_geocache (
    query_key TEXT PRIMARY KEY,
    place_name TEXT NOT NULL,
    lat REAL NOT NULL DEFAULT 0.0,
    lon REAL NOT NULL DEFAULT 0.0,
    address_label TEXT NOT NULL DEFAULT '',
    cultural_json TEXT NOT NULL DEFAULT '{}',
    raw_json TEXT NOT NULL DEFAULT '[]',
    cached_at REAL NOT NULL DEFAULT 0.0,
    ttl_sec REAL NOT NULL DEFAULT 2592000
);

CREATE TABLE IF NOT EXISTS world_travel_notes (
    note_id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL DEFAULT '',
    location_id TEXT NOT NULL DEFAULT '',
    location_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'sight',
    summary TEXT NOT NULL DEFAULT '',
    photo_path TEXT NOT NULL DEFAULT '',
    journal_file TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_world_travel_notes_trip ON world_travel_notes (trip_id, ts DESC);
```

**seed 与初始化时机**：在 `ensure_schema()` 提交 DDL 后调用本地初始化（或首次 `WorldEngine` 访问时幂等 seed）：
- 若 `world_state` 无 `id=1` → 插入默认 `home/home:room/海畔阁楼`；
- 若 `world_wallet` 无 `id=1` → 插入 `balance=120, allowance_daily=<配置默认 120>`；
- 若 `world_plots` 无记录 → 插入 `plot_index 0..5` 六块空畦；
- `world_npcs` 与 `world_shops` 用 `INSERT OR IGNORE` seed 内置 8 NPC 与 5~6 家店铺；`world_shop_stock` 仅当对应店铺完全无 SKU 时填充初始货架（避免覆盖后续每日折扣库存状态）。

---

## 十一、LLM 工具、Projector、自主环与 QQ 指令接入

### 11.1 常驻工具扩展（插件常驻工具 9 → 11）
1. **现有 `space_interact` 增加动作 `use`**（`tools/habitat_tools.py` 的 `valid` 集合、`main.py` `tool_space_interact` docstring、参数说明同步加 `use`）。`inspect` 对实用物品显示「剩余次数/耐久、适用场景标签」。
2. **新增工具 1：`world_explore`（移动、传送、探索、采集、垂钓、与 NPC/事件互动）**
   - 签名参数：`action: str, location_id: str = "", destination: str = "", npc_id: str = "", message: str = "", event_id: str = "", poi_name: str = "", gift_event_id: str = "", text: str = ""`；
   - 动作枚举（docstring 精炼清楚）：
     - `go_to`（去小镇场所，`location_id` ∈ `vil:plaza, vil:park, vil:beach, vil:farm, vil:market, vil:teahouse, vil:woods, vil:pier`）；
     - `portal_travel`（开启次元传送门前往真实地理地点，`destination` 为真实地名，如 `"天津五大道"`、`"杭州西湖"`；留空则从预设热门或书签灵感选）；
     - `go_poi`（在真实地理场景内前往周边某个真实 POI 或街区点，`poi_name` 填名称或 POI 序号）；
     - `return_home`（返回海畔阁楼）；
     - `look`（查看当前所在地天气、场景、周围可交互物、在场 NPC、进行中的世界小事件与可去方向）；
     - `stroll`（散步漫游，可能触发小事件）；
     - `gather`（采集当前场所资源）；
     - `fish`（抛竿或收竿，需要有鱼竿）；
     - `talk`（与当前场所某 NPC 说话，`npc_id` 与 `message`；可选 `gift_event_id` 顺手赠送一件自己的物品给 TA）；
     - `join_event`（参与当前场所的某个世界小事件，`event_id`）；
     - `try_local_food`（在真实地理场景品尝当地特色小吃，扣星贝直接到手边可吃）；
     - `buy_souvenir`（在真实地理场景购买当地特色纪念品带回）；
     - `write_note`（以自己的第一人称口吻写一段旅行/外出手记，`text` 为正文，写入工作区旅行手账并记索引）。
3. **新增工具 2：`world_market`（菜畦、商店、出售与钱包）**
   - 签名参数：`action: str, plot_index: int = -1, seed_name: str = "", shop_id: str = "", sku: str = "", target_event_id: str = "", portions: int = 1, item_name: str = ""`；
   - 动作枚举：
     - `list_plots`（看 6 块菜畦状态）、`plant`（`plot_index` + `seed_name`）、`water`（`plot_index`）、`harvest`（`plot_index`）；
     - `list_shop`（看当前所在场所可逛店铺的货架价格与今日折扣/收购热潮）、`buy`（`sku` + `portions` 购买）、`sell`（`target_event_id` + `portions` 出售物品）；
     - `wallet`（查小钱包余额、今日津贴到账状态与最近 5 笔账目）。
4. **现有 `take_wardrobe_photo`**：外景下自动拼入当前外景/真实地点描述。
5. **测试同步**：将所有断言插件工具总数为 `9` 的测试更新为 `11`（如 `test_v21_diorama_webui_and_pat`、`test_astrbot_host_sdk` 等，实施时全局 `grep` 精确核对），并在工具清单断言中加入 `world_explore`、`world_market`。

### 11.2 `GLANCE.md` 与 Projector 日常注入
- **GLANCE 投影**：`layer == "home"` 完全沿用原室内格式；非 `home` 时顶部新增 `## 此刻所在外景`（所在层/场所、天气与光线、当前在做什么、附近可去地点、返程提示），下方仍附简版「家里情况」段。
- **Projector 日常对话注入**：
  - `layer == "home"`：**不新增任何字、预算零增量**；
  - `layer != "home"`：在 Projector 的非数字场景段中**用一句 60~120 字的外出位置背景替换部分室内陈设细节**（不额外叠加突破预算），例如「此刻你正在月汐海滩的栈桥边吹风，细雨刚停，海风湿湿凉凉，你的随身小包里还装着自己早上烤的小饼干。」总块仍严格 ≤ `max_inject_chars`。

### 11.3 自主生活环外出与回家
- `detect_endogenous_impulses` 增补外部动因（在已有内源动因之后追加，保持原本家用优先级不丢）：
  - 菜畦有 `ripe` 作物 → 收菜动因；
  - `now - last_outdoor_ts >= 6h` 且清醒白天 `social_energy >= 0.35` 且天气晴/多云 → 「今天天气不错，可以出门去小镇公园或海边散散步」；
  - 想做手作但原料箱缺食材且钱包 ≥80 星贝 → 「原料不太够了，去集市逛逛买点新鲜食材吧」；
  - 钱包 ≥350 星贝且很久没购物 → 「攒了不少零钱了，要不要去店里挑个喜欢的小玩意，或者开传送门去新地方看看」；
  - 当前在外且距入睡 <1.5h → 最高优先级「该收拾东西回家了」。
- 自主 prompt：在家时保持原 prompt 并在末尾加一行极短提示（可去小镇 `world_explore`、看菜畦钱包 `world_market`）；在外时把场景块切换为当前外部场所简报（含所在天气、在场 NPC、进行中的事件、随身包里的物品、钱包余额与出门可用工具列表），提醒「你在外面可以直接吃喝随身包里的东西或使用实用物品，不用回屋里吃饭；玩累或天黑用 `return_home` 回阁楼」。

### 11.4 QQ 指令设计
- **管理员 `/habitat world [sub] [arg]`**（`PermissionType.ADMIN`）：
  - 默认/`status`：所在位置、当地天气、钱包余额、今日津贴状态、成熟菜畦数、活跃世界事件列表；
  - `go <场所名或id>`：让她去小镇某场所（如 `/habitat world go 月汐海滩`）；
  - `home`：让她返回阁楼；
  - `portal <真实地名>`：让她开传送门去某地；
  - `money`：查钱包余额与最近 10 条账本；
  - `allowance <星贝整数>`：修改每日零花钱额度并保存配置；
  - `give <星贝整数> [理由]`：管理员奖励一笔零花钱（账本 `admin_adjust`/`quest_reward` 记清理由）；
  - `events`：查看世界事件列表与状态。
- **群友只读指令 `%去哪了` / `%星澜在哪`**：返回一句公开位置描述（不含钱包/私人细节）。

---

## 十二、WebUI 同步升级完整方案

严格沿用现有 `views/habitatConsole/`（`index.html` 箱庭 `island-stage`、`app.js` 的 `renderDrawer` 抽屉、`runAction` POST、`hud-vitals` 胶囊与现有 `glass-*` 液态玻璃样式）体系，保持画风一致。

### 12.1 顶部 HUD 与画布三层切换器
- HUD 在 `hud-vitals` 区追加两枚胶囊：
  - `<span class="glass-pill" id="hud-world-loc">📍 —</span>`：显示「🏠 海畔阁楼」/「🏖 星湾小镇·月汐海滩」/「🌍 天津·五大道」；旅途中显示「🚶 前往 XX 路上」；点击打开小镇总览抽屉；
  - `<span class="glass-pill" id="hud-world-money">🪙 —</span>`：显示 `🪙 286 星贝`（**仅管理员页面显示**），点击打开小钱包抽屉。
- 画布右上角加视图切换按钮组（玻璃圆角分段按钮）：
  - `🏠 阁楼室内`（默认视图；室内原 11 个 `data-obj` 热点与 16 张四时背景完全不动）；
  - `🏘 星湾小镇`（渲染小镇地图层）；
  - `🌐 次元传送门`（渲染传送门与真实旅行层）。
- 支持 `auto_follow_actor_layer`（配置默认 `true`）：星澜移动到某层时，WebUI 若处于自动跟随则自动切换对应视图并高亮顶部胶囊小圆点；管理员手动点切换后本次手动优先，下次刷新遵循或提供锁定开关。

### 12.2 「🏘 星湾小镇」地图层实现
- **矢量 SVG 地图优先**（清晰、轻量、无需生成大插画资产即可融合现有天气滤镜）：
  - 背景：一张浅海蓝到沙滩米色的渐变海湾地形 SVG（左侧海湾海岸线、沙滩弧线、右上农场梯田方块、中间小镇广场星形广场与放射状道路、左上公园绿地、上方树林、右下渔港栈桥延伸入海）；
  - 复用现有全屏天气粒子 `weather-canvas` 与晨昏色罩，使小镇与阁楼有同样的雨雪、云雾、昼夜光影；
  - 8 个场所节点 `<g class="vil-node" data-loc="vil:beach">` 绝对定位于 SVG 视图坐标（固定坐标常量写进设计：广场 `(48%,52%)`、公园 `(24%,28%)`、海滩 `(30%,74%)`、农场 `(74%,26%)`、集市 `(62%,54%)`、茶馆 `(44%,36%)`、树林 `(78%,10%)`（微调至图内上方如 `(72%,14%)`）、渔港 `(76%,78%)`，用贝塞尔/折线道路连接相邻场所）；
  - **星澜 Q 版立绘（`./assets/xinglan_chibi_idle.png`）**：按 `world_state.location_id` 平滑移动到对应节点旁坐标；若旅途中，朝 `transit_target` 插值位置移动并显示脚下虚线进度；
  - **NPC 小名牌**：每个场所节点下方显示当前在场 NPC 名字胶囊（最多 3 个）；成熟菜畦时农场节点右上角挂 `🍓` 闪光角标；场所有 `open` 事件挂琥珀色 `!` 角标；
  - 点击场所节点 → 打开该场所详情抽屉（场所简介、天气光影、当前 NPC、当前事件、可采集提示与「让她去这里」按钮 `runAction({ action: "world_go_to", ... })`）。

### 12.3 「🌐 次元传送门」视图实现
- 左侧面板：搜索输入框 + 「查找地点」（调 `runAction({ action: "world_portal_search", ... })`——只查缓存与免费 OSM 地理编码、返回候选列表不移动她）→ 候选结果卡片（地名、地址、经纬度、天气）；下方快捷推荐 chips（天津五大道、天津之眼、杭州西湖、成都宽窄巷子、大理洱海、哈尔滨中央大街、厦门鼓浪屿、东京浅草）点击直接填入搜索；底部「让她开启传送门去这里」（`world_portal_go`）与「让她回家」（`world_return_home`）。
- 右侧「当前旅程实况」面板：当前 `active` 旅行卡（目的地、地址、当地时区时间、当地天气温度/体感/日出日落、当前所在 POI），真实维基百科简介折叠块，周边真实 POI 分类列表（公园/美食/咖啡/海滩/景点），以及本次旅程的见闻时间线、当地美食与纪念品卡片。

### 12.4 抽屉新增世界子页签（设计 6 个，实施扩展为 7 个主业务页签 + 1 个场所详情子页）
在 `renderDrawer` 的抽屉导航中新增子页签入口（`world_overview` / `world_wallet` / `world_farm` / `world_shop` / `world_bag` / `world_trips`）：
1. **小镇总览**：今日小镇简报卡（主题、今日特价、收购热潮说明）、活跃世界小事件卡片（标题、地点、叙事、有效期、状态徽标）与最近完结事件记录；
2. **小钱包与账本**：大号余额卡、今日津贴已领/未领状态、累计收入支出、每日津贴修改输入框（`world_allowance_set`）、最近 50 条流水表（时间、事项、+/-金额着色、余额）；
3. **种植菜畦**：6 格菜畦卡片（阶段图标与进度条、作物名、预计成熟剩余分钟、浇水次数），支持浇水（`world_plot_water`）/收获（`world_plot_harvest`）按钮；
4. **商店与寄卖**：店铺切换 tab，货架卡（名称、现价、折扣标、库存、「帮她买一份」`world_shop_buy`）；下方「寄卖估价」面板列出当前可出售物品列表（物品名、来源标签、剩余份数、参考单价与今日热潮标记，管理员可点「代卖 1 份」`world_shop_sell`）；
5. **背包与实用物品**：随身包 `bag` 与实用物品卡（图标、名称、剩余次数/耐久进度条、适用场景 tag、「让她使用」按钮 `runAction({ action: "world_utility_use", ... })`）与「放回冰箱/摆上架子」辅助按钮；
6. **旅行手账与相册**：历史旅行卡片列表（目的地、日期、天气标签、状态），展开显示见闻片段列表、美食/纪念品标签、照片缩略图画廊（点击查看大图，走安全只读媒体路由）以及她自己写的旅行日记 Markdown 正文（预格式化文本展示或简单安全渲染，避免 XSS 直接转义 HTML）。

### 12.5 Web API 接口与前后端 Parity 严格清单
- **只读 GET**：新增 `GET .../world`（处理函数 `get_world`），支持查询参数 `section` 可选；返回字段包含 `state, wallet, recent_ledger(50), plots, npcs, npc_relations, shops, shop_stock, daily_brief, active_events, recent_events(20), active_trip, recent_trips(20), travel_notes(50), bag_items(50), utility_items(50)`。图片预览通过新增只读 `GET` 媒体路由或 base64 安全 URL（确保限制在 `travel_media` 目录内）。
- **POST 写动作（`execute_action`）与 parity 对齐**：以下每一个 `action == "..."` 都必须在 `app.js` 中以字面量 `action: "..."` 出现在 `runAction({ ... })` 调用里（绝不动态拼接 `"action"` 字符串绕过或误撞正则）：
  1. `world_go_to`
  2. `world_return_home`
  3. `world_portal_search`（只读搜索语义无副作用，但走 action 便于统一结果提示；返回 JSON 候选）
  4. `world_portal_go`
  5. `world_poi_go`
  6. `world_plot_water`
  7. `world_plot_harvest`
  8. `world_shop_buy`
  9. `world_shop_sell`
  10. `world_utility_use`
  11. `world_allowance_set`
  12. `world_wallet_adjust`（管理员调整差额，写冲正账本）
  13. `world_event_admin`（管理员投放小镇事件）

---

## 十三、P1 → P4 分阶段开发计划与「发版一次性」纪律

### 13.1 严格工程纪律（作者定稿）
1. **开发期间不动线上运行目录**：P1~P4 开发全部只在仓库工作区 `C:/Users/23942/OneDrive/Desktop/QQbot/plugins/astrbot_plugin_inner_habitat` 和临时测试目录进行；**严禁在 P1~P3 中途复制文件到 `D:\QQbot\astrbot\data\plugins\...` 或调用 `/reload` 热重载**（保持线上 `v0.27.1-alpha` 稳定运行）。
2. **每阶段测试门禁（不通过绝不进入下一阶段）**：
   - 用仓库 venv Python（`C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Scripts/python.exe -B`，`-B` + 清 `__pycache__` 杜绝旧 `.pyc` 干扰）在**子进程**运行测试（socket 拦截非回环连接，预 import 真实 `astrbot` 与 `astrbot.core.star.plugin_service`）；
   - 每阶段运行：本阶段新增专项测试（必须 100% OK）+ **全量 `tests/unit` 与 `tests/integration`**（全绿，且工具数/动作 parity/前后端契约等测试同步更新通过）；
   - 每阶段通过后 `py_compile` 全部改动模块，检查 `git status --short` 无意外文件、无测试临时残留。
3. **中途不发版**：四期全做完前**不改 `metadata.yaml`/`main.py` VERSION 等版本号、不打 tag、不 push、不发 GitHub Release、不 commit**（所有改动保留在工作区，最后一次性 commit；新增文件放对目录保证最后 `git add` 一次全收，`data/item_components/**` 若有新增文件注意仓库 `.gitignore` 忽略 `data/` 需 `git add -f`）。
4. **一次性发版（P4 全部验收通过后执行一次）**：
   - bump `0.27.1-alpha` → **`0.28.0-alpha`**（`metadata.yaml`, `main.py VERSION`, `plugin_api/web_api.py` 回退版本、`tests/integration/test_astrbot_host_sdk.py` 版本断言、README 版本字样）；
   - 写 `CHANGELOG.md` `0.28.0-alpha` 汇总条目与 README 完整说明；
   - 终极全量测试（隔离子进程 socket 拦截）通过后，把所有非测试改动文件与新增源码一次性同步到 `D:\QQbot` 运行目录，清理 `__pycache__`，调 API `/reload` 热重载一次并确认 overview `version == "0.28.0-alpha"`、数据库自动迁移到 v11 成功、插件无报错；
   - 一次性 `git commit`（包含本设计文档）、打附注 tag `v0.28.0-alpha`、从 tag `git archive` 打 zip、`push origin xinglan` 与 tag（`main` 不动，仍为 `v0.24.0-beta.2`）、调 GitHub API 建唯一一个 Release `v0.28.0-alpha` 并上传 zip 资产、回下载验证 zip 内容；
   - 清理临时发版脚本，确认 `git status --short` 干净。

### 13.2 P1：可实用物品 + 世界骨架状态层（第 1 阶段）
**开发内容**：
- `ihh:utility` 组件注册与校验（`core/item_components.py`、`core/item_bridge.py` 造物校验兼容）；
- 新建 `core/utility_items.py`：12 类内置 `UTILITY_ITEM_CATALOG`、`utility_profile` 与道具组件转换、词根判别辅助；
- 修改 `core/item_catalog.py`：`is_curio` 排除 `"utility"`、`namespace_id` `util:` 规则、`affordances` 生成、修复 `heuristic_fallback_profile` 实用词根误给食物的问题；
- `tools/habitat_tools.py` 与 `main.py`：`space_interact` 加 `use`；`core/space_gm.py` 与 `core/memory_field.py` 实现 `use_utility_item` 完整事务（次数/耐久写 `stack_json`、非胃效果、`util_` 状态卡与过期清理兼容、写 `space_events`、不进赠礼结算）；实现 `%用` 指令与 `%喂` 对实用品专属拒绝文案；
- 建立全部 `world_*` 新表 DDL（v11 完整建好一次到位）+ 初始 seed（wallet 120 星贝、6 空菜畦、8 NPC 与商店档案），实现 `core/world_engine.py` 基础世界状态机（`world_state` 读写、移动倒计时 `in_transit_until`、推进落点 `advance_world_time`、随身包 `bag` 位置白名单、回家保护基础函数）；
- `GLANCE` 与 `Projector` 支持位置背景（在家 0 增量断言、在外 ≤120 字断言）；
- 测试文件 `tests/unit/test_v28_p1_utility_and_world_base.py`。

**P1 测试门禁**：专项测试（判别不含 `eat`、`%喂` 拒绝、雨天/冷天 `use` 效果与耐久扣减、外用药油血浆酒精不增、状态卡到期消失、回收站与 `stack_json` 一致、v10→v11 迁移幂等、Projector 预算）+ 全量 unit + integration 全绿后，才进入 P2。

### 13.3 P2：星湾小镇 + 种植/采集/垂钓 + 商店/零花钱经济 + 基础工具接入（第 2 阶段）
**开发内容**：
- `core/world_engine.py` 扩展小镇 8 场所地图（相邻最短路径分钟数）、天气联动、场所场景生成；
- 种植（5 种作物参数、生长阶段计算、浇水加成上限、收获食材组件物化入包）、采集（资源池、15 分钟刷新冷却、夜间手电照明解锁稀有池）、两阶段垂钓（抛竿/收竿、时机窗口、扣鱼竿耐久）；
- 6 家店铺货架初始化、每日津贴幂等发放、买入事务、出售估价与售出事务（账本与批次对账、自买自吃零好感）、每日收购热潮本地规则；
- 本地 NPC 对话引擎 `core/world_npc_dialog.py`（12 意图 × 3 关系档模板池 + 真实货架/天气/事件插槽 + 防复读队列 + 送礼结算到独立 NPC 关系表），`world_npc_llm_dialog` 默认 False；
- 本地世界事件模板库（首批 ≥16 个事件）与基础参与结算；
- 新增 LLM 工具 `world_explore`、`world_market`（工具数 9→11，更新相关测试断言）与 Projector 在外场景提示；自主环内源动因（收菜、出门散步、买食材、回家优先）与外出 prompt；
- WebUI 本阶段界面：顶部 HUD「📍 位置」「🪙 星贝」胶囊、视图切换按钮与「🏘 星湾小镇」SVG 地图层（场所节点、Q 版立绘位置与移动、NPC 标签、角标）、抽屉 5 个子页签（小镇总览 / 小钱包账本 / 种植菜畦 / 商店寄卖 / 背包实用物品）及对应全部 Web action（parity 100%）；
- 管理员 `/habitat world` 指令与群友 `%去哪了` / `%用`；
- 测试文件 `tests/unit/test_v28_p2_town_economy_farm.py`、`tests/unit/test_v28_p2_webui_parity.py`。

**P2 测试门禁**：经济 500 步随机压力守恒测试（余额 ≥0、账本对账、批次 ≥0、自吃零好感）、作物全周期与浇水上限、采集冷却与手电夜光解锁、垂钓三时段窗口、出售估价与心意物件保护、本地 NPC 对话 30 轮无连续复读与真实货架插值、WebUI parity 与 SVG 地图元素断言 + 全量 unit + integration 全绿后，才进入 P3。

### 13.4 P3：次元传送门与真实地理世界（免费 OSM 栈 + 手账相册）（第 3 阶段）
**开发内容**：
- 新建 `core/geo_travel.py`：`MapProvider` 接口与 `OSMMapProvider`（Nominatim 地理编码 30 天缓存 + 1.1s 节流、Overpass POI 8s 超时与降级、Open-Meteo 按坐标取目的地天气与日出日落、Wikipedia 摘要缓存）+ 18 个内置真实地标离线包；
- `core/world_trip.py`（或并入 `world_engine.py`）：次元传送门开启/旅途推进/抵达真实场景实例 `world_trips`、`go_poi` 切周边真实 POI、`sightsee` 见闻生成、`try_local_food` 当地特色小吃（预置 28+ 城市/地区特色表 + 真实餐饮 POI 冠名兜底，组件食物 PK 参数）、`buy_souvenir` 带地名出处纪念物、双天气隔离、回程门与旅行结算；
- 拍照外景提示词联动、工作区 `生活/旅行手账/` 她自己写的手账（`write_note`）与 `world_travel_notes` 索引；
- WebUI「🌐 次元传送门」视图（搜索框、候选卡、热门 chips、当地天气与人文卡、真实 POI 列表、当前旅程时间线）与抽屉第 6 子页签「旅行手账与相册」（照片画廊、安全只读图片路由、手账正文展示）；
- 测试文件 `tests/unit/test_v28_p3_portal_geo_and_journal.py`（全部外部 HTTP 用 mock，零真网付费、零 LLM；另做一个可选手动只读连通脚本仅打免费的 Open-Meteo 验证线上坐标天气字段解析）。

**P3 测试门禁**：mock Nominatim/Overpass/Open-Meteo/Wikipedia 解析与超时降级全对、缓存命中 0 重复请求、节流验证、内置离线包无网可用、双天气互不污染、地方小吃真实 PK 可吃、纪念品 `origin_story` 与 `bought_local` 溯源正确、手账与图片路由防路径穿越、Web parity + 全量 unit + integration 全绿后，才进入 P4。

### 13.5 P4：完整世界运转打磨、运维 GM 探针与终极验收发版（第 4 阶段）
**开发内容**：
- 每日小镇简报本地生成器完整打磨（日期种子确定性、重载不变性、每日特价落库与收购热潮标签接入估价、各场所风物池 ≥20 条/场所）；
- 世界事件与出行/睡觉/做梦深度耦合（跨天简报切换、事件过期自然收尾写小镇纪事、她在外野餐/随身物品/NPC 分享细节丰富、回家送礼/展示联动）；
- `WorldCausalDirector` 对接外部世界见闻（她在外买到喜欢的东西/遇到有趣的事生成合适的生活素材入 `thought_pool`，去数字不刷屏）；
- 运维 GM（`gm_observer.py` / `gm_advisor.py` / `web_api.py` / `app.js`）新增 6 条世界硬探针与 3 类世界提案（含钱包冲正回滚与事件注入回滚），工具/提案 parity 全对齐；
- WebUI 全部 6 个子页签与 3 个画布视图交互细节、错误 toast、刷新同步、图片画廊体验打磨；
- 执行**四期一次性发版 `v0.28.0-alpha`** 的全部流程（版本号统一 bump、CHANGELOG、终极全量离线测试门禁、一次性同步运行目录热重载、线上只读验证迁移与 API、一次性 commit/tag/archive/push、建唯一 GitHub Release 并回下载校验资产）。
- 测试文件 `tests/unit/test_v28_p4_director_gm_and_soak.py`（含 24~72h 模拟时间推进 + 随机外出/回家/种植/传送/买卖的长程浸泡测试）。

**最终发版门禁**：全量 unit（预计 ~420+ 项）与 integration（6 项）在隔离子进程 100% 通过；线上热重载后 `version == "0.28.0-alpha"`、DB `schema_version == "11"`、GM 接口正常、WebUI 拉到的 HTML/JS/CSS 与 `/world` 接口真实 HTTP 200 且数据完整、GitHub Release `v0.28.0-alpha` 资产下载校验通过、远端 `main` 未变、本地 git 干净、临时脚本清理干净。

---

## 十四、关键风险与规避备忘（写给实现者）

1. **`is_curio` 与 `namespace_id.startswith(...)` 隐性陷阱**：除 `resolve_incoming_item` 外，实施时全局 `grep -rn '"curio:"\|startswith("decor:")' core/ tools/` 把所有把非食用物一律当奇物处理的判断过一遍，确保 `util:` 物品能正常 `use`、不被 `equip` 误判、不进奇物专属槽逻辑。
2. **动作集合与工具计数测试**：本项目测试多处硬编码插件工具数（9）、`space_interact` 动作集合或工具清单（如 `test_v24_*`、`test_service_contracts`、`test_v21_*`、`test_astrbot_host_sdk.py`）。每次增删动作/工具先在 `tests/` 全局 grep 对应数字/名称，同步更新预期，不靠删断言蒙混。
3. **`active_effects` 过期清理逻辑核对**：在写 `util_` 状态卡前读 `memory_field.py` 对 `active_effects_json` 的清理代码——若清理只针对特定来源（如 `pharma` 或 `aura`），务必把 `managed_by="utility_item"` 纳入到期过期剔除，否则会出现状态卡永不消失 bug。
4. **合并与耐久一致性**：改过 `physical_props_json` 里的 `uses_remaining` 或 `ihh:damage` 后，**必须同步更新 `stack_json` 与 `stack_hash`**（调 `bridge.prepare_row_component_fields` 或 bridge 的同步函数），否则会出现物化堆叠哈希漂移或合并吞掉磨损的问题。工具磨损重的与全新的不混堆。
5. **SQLite 外部只读连接**：访问 `LivingArchive` 等外部库永远 `mode=ro` + `contextlib.closing(conn)`（注意 `with sqlite3.connect()` 不关闭连接，必须显式 close）；访问本插件 store 连接一律 `with self.store._lock` 内操作。
6. **后端事务一致性**：钱包扣钱与物品入库/出库、菜畦收获清空与物品发放，必须包在**同一个 SQLite 事务**（`BEGIN IMMEDIATE` … `COMMIT`）里，任一步失败整体 `ROLLBACK`，绝不留「扣了钱没收到东西」或「收了菜畦没给菜」的中间态。
7. **UTF-8 与换行/字节码**：本仓库文件多为 LF，编辑时保留原 CRLF/LF 风格；每次跑测试前用 `python -B` 并清理 `__pycache__`，避免同一秒修改后加载旧 `.pyc`。
8. **字符预算与本地图片路径**：给星澜的任何文本里绝不直接写 `D:\...` 图片路径（用 `#P` 占位与工具编号代替）；图片路由检查 `resolve().is_relative_to(travel_media_root.resolve())`。

---

## 十五、实施与验收记录（v0.28.0-alpha，2026-12-26 一次性发版）

四个阶段严格按本设计稿在 `xinglan` 分支开发工作区完成，中途未修改线上 `D:\QQbot` 运行目录、未 bump 版本、未 commit 或发中间 Release，四期分别通过阶段门禁后一次性发版：

- **P1 门禁**：专项 15/15、全量单测 373/373、集成 6/6 通过；落实 `ihh:utility` 组件、14 类内置实用目录、`util:` 命名空间与词根防误食、`use` 非胃事务与 `%用`、13 张 `world_*` 新表与 `SCHEMA_VERSION=11`、随身包与 Projector/GLANCE 位置层。
- **P2 门禁**：合并专项 49/49、全量单测 407/407、集成 6/6 通过；落实小镇 8 场所移动、种植采集垂钓、6 店货架与 120 星贝零花钱/出售账本、本地 NPC 对话与世界事件、`world_explore`/`world_market`（插件常驻工具 9→11）、WebUI 小镇 SVG 地图与 5 个世界抽屉面板、`/habitat world` 与 `%去哪了`。另经真实跨模块（不 mock engine）E2E 验证通过，并修正了 P2 工具测试里一个 `now` 与 `time.time()` 基准不一致的时钟敏感用例。
- **P3 门禁**：合并专项 73/73、全量单测 431/431、集成 6/6 通过；落实免费 OSM 栈（Nominatim/Overpass/Open-Meteo/Wikipedia）、18 离线真实坐标地标、29 城地方特色小吃与真实 POI 冠名、纪念品出处故事、双天气隔离、手账相册与 WebUI 第三画布和两个新页签（世界 POST action 达设计 13 个，parity 100%）。经仅在 `httpx.Client` 传输边界打假的内部全栈 E2E 冒烟验证通过。
- **P4 门禁与终极验收**：P1–P4 全部专项 **86/86**、全量单测 **444/444**、集成 **6/6** 通过；72 小时模拟浸泡（144 个 30 分钟步长随机生活动作）钱包账本守恒、批次非负、自吃零赠礼入账与世界见闻共享原日上限全部逐步断言通过。发版前用线上真实 `habitat.db` 只读在线备份副本完成 v10→v11 迁移演练（150 件物品、184 条关系零丢失、世界硬探针零误报），并对免费 Open-Meteo 与 Nominatim 做了真实只读连通拉取验证。
- 实施小注：第 10 章 SQL DDL 实际共 **13 张** `world_*` 新表（正文个别处口语称「14 张」系计数笔误，以 13 条建表 DDL 为准）；`LOCAL_SPECIALTIES` 小吃单价按明细表实数（12~42 星贝区间）执行。


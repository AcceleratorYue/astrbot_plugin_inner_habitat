# `[S6]` 统一物品、合成、食物、挂件与图鉴管理系统设计方案

> 状态：**全新设计（待验收后分步开工）** ｜ 归属子系统：**`[S6]` 统一物品、合成与补给**（联动 `[S2]` 准入门禁、`[S5]` 角落槽位、`[S7]` 自主工具、`[S8]` WebUI）

---

## 一、生产事故回溯与痛点证据（2026-12-14 中午 `habitat.db` 实测）

2026-12-14 12:47–13:08 期间，多名群友连续通过 `%喂` 集中向空间投递大量非食物/玩梗物品，直接暴露出当前物品系统的 4 处结构性短板（以下取自 `D:/QQbot/astrbot/data/plugin_data/astrbot_plugin_inner_habitat/habitat.db` 实测数据）：

1. **`%喂` / `%递` 旁路绕过物性辞典与合理性门禁**：
   - 当日共新增 26 件物品，其中出现了 `维C的手机权限`、`星澜的家`、`维C的电脑权限`、`量子之海`、`碧蓝档案`、`泰伯利亚矿`、`虚数之树`、`核弹` 等抽象词/梗词。
   - 由于 `core/nl_interaction.py` 的 `handle_percent_command` 直接写死 `item_key="quick_feed"`、`affordances=["eat", "store_pantry", "leave_on_desk"]` 并跳过 `item_catalog`，导致这些不可食用梗物全部混入正常饮食桌面，甚至被角色在 `space_interact` 中直接“吃掉”（`status='consumed'`）。
2. **无同质堆叠与容器配额治理**：
   - `冰块`、`冰饼`、`冰冰冰`、`冰水` 等各自独立占用一条记录；目前 `items_state` 中暂无硬容量上限、无同类合并累加、也无针对群聊刷屏轰炸的突发流控（Burst Guard）。
3. **四类资产生命周期割裂**：
   - 食物/饮品（`desk`/`pantry`）、工坊原料（`ingredient_box`）、实体挂件（`placed_items`）、趣味整活物（`inedible`）与信件（`mail`）共用扁平 `items_state` 表，但各自靠零散 JSON 键维护；**挂件（Decor）摆放后仅有轮播文案，缺乏物理槽位容量、空间氛围加成与拆解回收路径**。
4. **消耗即消失、缺少图鉴沉淀**：
   - 食物吃完（`consumed`）或丢弃后只沉底在 `archived` 表中，无法汇总“累计收到哪些好物/奇物、谁送得最多、角色自己对各物品的偏好倾向”。

---

## 二、核心架构设计：五分域入库管线 × 容量治理 × 合成挂件图鉴闭环

### 1. 统一五分域物品模型（`ItemDomain`）
任何来源的物品（`%喂` / `%递` / `%囤` / `%囤原料` / 自然语言 L2 / 图片表情包识图 / WebUI 投喂 / 定时补给 / 工坊合成产出）**必须经过唯一入口 `ItemIntakePipeline`** 完成定性归域，严禁绕路直插：

| 域枚举 `domain` | 适用对象 | 默认落点容器 | 允许可供性 (`affordances`) | 核心行为特征 |
|---|---|---|---|---|
| **`consumable`** | 真实食物、茶饮、咖啡、酒类、药品糖果 | `desk`（单份即食）或 `pantry`（多份/耐储进冰箱） | `eat` / `drink` / `store_pantry` / `discard` | 触发 PK/PD 7 物质代谢 + 饱腹/水分；半衰期过期转 `stale` |
| **`ingredient`** | 茶叶、鲜奶、面粉、黄油、果蔬、贝壳、丝带、星砂等 | `ingredient_box`（绝不进桌面和冰箱） | `craft` / `inspect` / `discard` | 自动绑定 `tags` 与 `culinary_values`；**同名/同 `item_key` 强制原位堆叠累加** |
| **`decor`** | 实体挂件与纪念品（风铃、星砂瓶、发卡、玩偶、明信片、花束） | `desk`（待拆看）→ `placed` 至五角落挂件槽位 | `place` / `inspect` / `salvage` / `store` | 占据对应角落槽位；激活 `decor_aura` 常驻氛围加成；支持拆解回收原料 |
| **`curio`** | **无害抽象整活 / 不可食用奇物**（代码、赛博空气、电脑权限、泰伯利亚矿、摸鱼券等） | **`curio_box`（独立奇物收容箱，彻底隔离于饮食桌面外！）** | `inspect` / `place` / `discard`（**硬锁禁止 `eat`/`drink`!**） | 最多容纳 6 件，超限自动 LRU 顶出最旧奇物；绝不混入饥渴提示或喂食池 |
| **`mail_note`** | 便条、书信、留言卡 | `desk` / `mailbox` | `read` / `store` / `discard` | 读后自动归档至信件留档，不再长期占桌面位置 |

> **安全边界与违禁拦截**：`contraband`（毒品、槟榔、香烟/电子烟）与可选高危攻击性违禁品（如真实武器/爆炸物“核弹”等，新增 `strict_curio_safety_gate` 配置）在 `ItemIntakePipeline` 第一步即刻拦截拒收并给出自然吐槽回复，绝不落库。

### 2. 三道入口防刷屏与统一分类规则（彻底根治群友轰炸）
1. **堵死 `%` 指令旁路漏洞**：
   - `%喂 <物品>` 定位为「食物/饮品投喂」，若经 `item_catalog` 或轻量/启发式分类识别为**非食物**（如 `手机权限`、`泰伯利亚矿`、`家`、`星澜` 自己名字等）：
     - 若属实体摆件/礼物，引导并自动改分流为 `decor` 礼物；
     - 若属抽象整活词，直接归入 `curio` 奇物箱（带上限自动淘汰），或给出轻量吐槽 *“这东西没法往嘴里塞呀，给你收进角落奇物盒啦”*；
     - 若命中高危/禁用词或套娃人名自身（如 `%喂 <角色名>` / `%喂 自己`），直接礼貌拒收不入库。
   - 新增 **`%送 <礼物/摆件>`**（显式面向 `decor` 挂件与赠礼），与 `%喂`（饮食）、`%囤`（冰箱）、`%囤原料`（工坊）职责正交。
2. **双层限流与群聊突发风暴保护（Burst Guard）**：
   - 保留单人冷却（默认 `60s`）外，新增 **群聊短时集体投喂熔断**：若同一群在 `180s` 内连续收到超过 `N` 次（默认 `5` 次）非管理员群友投喂，第 6 次起自动拒绝入库并提示 *“桌边一下摆太满啦，等消化一会儿再来投喂吧～”*。
3. **快速分类查表链（零高额 Token 开销）**：
   - `Builtin ItemCatalog`（扩充常见食物/饮品/原料/摆件/抽象梗词特征库）→ **命中即零 LLM 调用毫秒级定域**；
   - 未命中时优先走本地规则启发式（`%囤原料` → `ingredient`；不可食用名词/后缀如“权限/之海/宇宙/代码/矿” → `curio`）；仅对未知真实饮食且配置开启 `item_catalog_llm_enabled` 时异步调一次轻量模型补全物性辞典并永久缓存至 SQLite，后续永久命中零开销！

### 3. 容器配额、原位堆叠与自动清理器（`InventoryGovernor`）
- **分区硬配额（可通过配置或 WebUI 微调）**：
  - `desk`（即时桌面）：最多 **8** 件；超出时优先自动清理 `seen` 的过期/低优先条目或归档旧信件；
  - `pantry`（茶水角小冰箱）：最多 **16** 种（每种按份数堆叠）；
  - `ingredient_box`（原料储物箱）：最多 **24** 种（同 `item_key`/规范名自动堆叠合并 `servings_remaining` 与 `servings_total`，上限 99 份）；
  - `curio_box`（趣味奇物盒）：最多 **6** 件（FIFO/LRU 自动淘汰最旧）；
  - `decor`（五大角落挂件槽位）：`windowsill(4)` / `shelf(6)` / `desk(4)` / `tea_corner(3)` / `bed_nook(3)`，共计 20 个精装展示位。
- **后台周期巡检清理**：`autonomous_loop` 每次时钟 tick 自动执行 `InventoryGovernor.reconcile(store, now)`——自动清理 `stale` 超 24 小时的腐坏食物（留一条简要日志，如“收拾了放坏的牛奶”）、合并重复堆叠、执行 LRU 容量裁剪，保证 `桌面.md` 与 `GLANCE.md` 永远清爽！

### 4. 合成 × 挂件 × 回收 × 图鉴闭环
1. **挂件（Decor）真实空间能力 (`decor_aura`)**：
   - 每个 `decor` 携带轻量化 `aura` 标签（例如：`wind_chime` → 窗台听风微舒缓；`star_bottle` → 软垫/书架夜光安心感；`friend_keepsake` → 想起某位好友时微增亲近暖意）；
   - 角落卡片可一键 **上架 / 更换 / 收回仓库 / 拆解 (`salvage`)**；`take_wardrobe_photo` 自拍自动携带当前角落已摆挂件入镜。
2. **合成工坊 3.0（食物 + 饮品 + 摆件 + 拆解回收）**：
   - 扩充内置摆件/手工配方（如：`贝壳风铃`、`干花书签`、`星砂夜灯`、`暖织杯垫`）；
   - 支持 **`salvage` 拆解冗余/不需要的手作摆件**，返还 1 份基础材料进 `ingredient_box`；
   - **菜谱/产物自动规范入域**：做出的奶茶/曲奇进 `consumable`，做出的风铃/摆件直接进 `decor` 并占槽位或入盒。
3. **物品图鉴与偏好账本 (`item_codex`)**：
   - 在 SQLite 新增轻量化 `item_codex` 表（`item_key PRIMARY KEY, display_name, domain, total_received, total_consumed, top_sender_id, top_sender_name, preference_tag, last_seen_at`）；
   - 无论食物吃完归档还是奇物被顶出，**图鉴永久保留累计次数、头号投喂人与偏好标签（`最爱 / 喜欢 / 普通 / 有趣整活 / 拒收`）**，并在 WebUI 独立一栏展示收集进度！

### 5. WebUI「储物、工坊与图鉴」一体化面板升级（`[S8]` 联动）
- 将「厨房灶台 & 小冰箱」升级为清晰的 6 子栏物品中心：**即食桌面 (`desk`)** / **小冰箱 (`pantry`)** / **原料箱 (`ingredients` · 支持原位堆叠显示)** / **奇物盒 (`curios`)** / **工坊与合成 (`craft` · 含摆件拆解)** / **物品图鉴 (`codex`)**；
- 顶部提供 **「🧹 一键清理过期/奇物」**（支持按桶一键清空冗余刷屏物，管理员一秒复原整洁桌面！）。

---

## 三、分步实施计划（Step-by-Step）

| 阶段 | 任务内容 | 涉及文件 | 验收标准 |
|---|---|---|---|
| **Phase B1** | 建立 `ItemDomain` 枚举与 `ItemIntakePipeline` 统一入口；堵死 `%喂`/`%递` 旁路并拦截抽象梗物/套娃自身词 | `core/models.py`, `core/item_catalog.py`, `core/lexicon.py`, `core/nl_interaction.py` | `%喂 核弹`/`%喂 维C的手机权限` 不再进入 `eat` 可供性；同群突发刷屏 3 分钟超限熔断 |
| **Phase B2** | 实现 `InventoryGovernor`（同质堆叠合并、5 大容器硬配额、LRU 奇物顶出、`stale` 自动清理）与 SQLite `item_codex` 账本 | `core/inventory_governor.py` (新), `core/memory_field.py`, `core/autonomous_loop.py` | 连送 5 次相同原料自动合并为 `×N 份`；奇物超 6 件自动顶出旧项；图鉴记录永久留存 |
| **Phase B3** | 升级挂件角落槽位、`decor_aura` 投影加成、`Crafting 3.0` 摆件配方与 `salvage` 拆解 | `core/crafting.py`, `core/home_space.py`, `core/space_gm.py`, `tools/habitat_tools.py` | 五角落展示挂件槽位与氛围标签；可合成摆件也可拆解回收材料；桌面/GLANCE 保持精简 |
| **Phase B4** | 升级 WebUI 物品/储物/图鉴面板、一键批量清理接口，补齐单元测试并在 `xinglan` 与 `main` 验收发布 | `plugin_api/web_api.py`, `views/habitatConsole/app.js`, `tests/unit/` | Playwright 实测一键清理奇物与图鉴展示无报错；全套单元测试 & 集成测试通过 |

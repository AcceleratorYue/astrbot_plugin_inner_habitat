# `[S6]` 统一物品系统设计方案：命名空间注册 × 分空间独立存储 × 合成与消耗解耦（v2 沙盒架构版）

> 状态：**全新沙盒化设计（待你验收后分阶段实施）**  
> 归属子系统：**`[S6]` 物品、存储、合成与补给**（横向联动 `[S2]` 准入门禁、`[S5]` 温度腐坏与角落槽位、`[S7]` Agent 工具、`[S8]` 独立储物 WebUI 面板与资产）

---

## 一、核心设计思想（对标 MC / 星露谷 / 饥荒）

吸取 **2026-12-14 中午 `habitat.db` 被群友大量投喂“维C的手机权限 / 量子之海 / 泰伯利亚矿 / 核弹”** 暴露的问题，**不再用“储存域（domain）”去强行切分物品种类**，而是采用经过 Minecraft、星露谷物语与饥荒验证的成熟沙盒游戏范式：

1. **物品归物品（`ItemRegistry` + `namespace:id` + `Tags`）**：用 **命名空间 ID** 唯一标识物品身份（`food:*` / `ingredient:*` / `decor:*` / `curio:*` / `outfit:*` / `mail:*`），用 **Tags（标签组）** 表达物品能干嘛（`#edible` / `#drinkable` / `#ingredient:tea` / `#placable` / `#perishable` / `#thermal:hot` / `#trashable`）。同一件物品可同时带多个标签（如 `ingredient:strawberry` 同时有 `#edible` 和 `#ingredient:fruit`），**扩展分类只需打标签，无需在存储层硬编码切分！**
2. **存储归存储（`StorageEngine` + 分空间独立容器 `Container`）**：彻底把 **储存、合成、消耗** 划清为三个正交子模块：
   - **存储只管容器、槽位、堆叠合并 (`ItemStack`)、保鲜系数与垃圾桶销毁**；
   - **消耗只检验 `#edible` / `#drinkable` / `#wearable` 并驱动代谢或穿戴**；
   - **合成只读取跨容器材料标签与配方表并产出新 `ItemStack` 存入容器**！
3. **彻底解决群友轰炸与界面耦合**：
   - 新增 **「次元仓库 (`dimension_vault`)」** 作为大容量（64 槽位、自动堆叠、近零腐坏）的通用储物容器，默认承接非饮食/大宗/整活摆件与溢出的日常物品；
   - 将 **「📦 储物管理系统」从厨房抽屉独立提取出来**，成为屋内独立实体节点与 WebUI 一级控制台面板（规划可借助图像生成模型为 `xinglan` 版生成专属「次元储物终端/魔法储物箱」贴图，通用 `neutral` 版同步配绘轻量矢量 SVG）；
   - 新增 **「🗑️ 垃圾桶 (`trash`)」** 机制，**让模型（LLM 工具）与管理员都能主动清理腐坏食物、多余杂物与无用整活梗物**。

---

## 二、五大正交模块架构（`S6.1 ~ S6.5`）

```text
  外部投递 / 补给 / 合成产出
              │
              ▼
   [S6.1] ItemRegistry (命名空间 ID + Tags + 物性/代谢定义 + 永久图鉴 Codex)
              │
              ▼  统一准入路由 (不再有 %喂 旁路！)
   [S6.2] StorageEngine (统一分空间容器 × ItemStack 堆叠 × 保鲜系数 × 垃圾桶)
     ├── desk             (桌面 · 8 槽 · 室温 1.0x 腐坏 · 即食与拆封展示)
     ├── fridge           (冰箱 · 16 槽 · 低温 0.25x 保鲜 · 饮料/生鲜/奶果)
     ├── dimension_vault  (次元仓库 · 64 槽 · 0.05x 极慢腐坏 · 原料/摆件/奇物/大宗溢出)
     ├── corners          (五角落展示位 · 合计 20 格 · 摆件实体化 + decor_aura 加成)
     ├── mailbox          (信箱 · 12 槽 · 书信与便条)
     └── trash            (垃圾桶 · 临时 5 格缓冲防误删 / 永久销毁)
              │                      │                       │
              ▼                      ▼                       ▼
   [S6.3] CraftingEngine   [S6.4] ConsumptionEngine  [S6.5] SupplyScheduler
   (跨容器取料合成+拆解)     (验 Tag 后食用/穿戴/代谢)  (定时/低水位投递进容器)
```

### 1. `[S6.1]` 命名空间注册表与标签系统 (`ItemRegistry` & `Tags`)
- **标准命名空间约定**：
  - `food:<key>`（`#edible` / `#drinkable` / `#perishable` / 可选 `#thermal:hot|cold`）
  - `ingredient:<key>`（`#ingredient:<type>` / 可选 `#edible` / `#stack:99`）
  - `decor:<key>`（`#placable` / `#salvageable` / `#decor_aura:<aura>`）
  - `curio:<key>`（**仅 `#curio` + `#placable` + `#trashable`，硬隔离禁止 `#edible`/`#drinkable`**！群友送的 `量子之海`、`电脑权限`、`泰伯利亚矿` 全部归为此命名空间）
  - `outfit:<key>`（`#wearable`）
  - `mail:<key>`（`#readable`）
- **统一准入门禁（堵死今天中午 `%喂` 旁路）**：
  - 全部 `%喂` / `%递` / `%送` / `%囤` / `%囤原料` / L2 / 多模态 / WebUI 共用同一条 `ItemResolver.resolve(raw_name)` 管线；
  - 第一关：**违禁/高危硬拦截**（毒品、槟榔、香烟/烟草 + 可选防暴词如“核弹”与套娃人名自身如 `%喂 星澜` 直接拒收不落库）；
  - 第二关：**快速查表 + 启发式定命名空间**（内置常见饮食/原料/摆件词典零 LLM 命中；明显抽象词如 `*权限 / *之海 / *宇宙 / *矿 / 代码` 直接判 `curio:*` 并路由进 `dimension_vault` 或触发吐槽拒当食物；未知真实食物仅在开启开关时调用轻量 LLM 一次性补全辞典并缓存）；
  - 第三关：**群聊突发风暴保护（Burst Guard）**：同群 3 分钟内累计非管理员投喂超过阈值（默认 5 次）自动触发冷却提醒，防止刷爆桌面。
- **永久物品图鉴 (`item_codex` 表)**：
  - 按 `item_id` 永久记录累计收到次数、累计消耗次数、头号投喂人及角色喜好标记（`favorite / liked / normal / gag_curio`），食物吃完、丢进垃圾桶后图鉴仍永远留存。

### 2. `[S6.2]` 统一分空间容器存储 (`StorageEngine`)
所有容器共用一套 `ItemStack` 模型：
`ItemStack(stack_id, container, item_id, display_name, count, max_stack, freshness, origin, received_at, metadata)`
- **同质原位堆叠**：存入容器时若已存在同 `item_id`（且同保鲜桶/未过期）的槽位且未满 `max_stack`（食物 `16`、原料/日常耗材 `99`、摆件 `1`、奇物 `1`），直接 **`count += n` 原位合并**！彻底杜绝送 10 次矿泉水或冰块出现 10 行重复记录。
- **各空间职责与容量上限**：
  - **`desk`（8 槽）**：只放即食点心、刚递来的单份饮品与待查看的新礼物；受 `[S5]` 室温影响正常计时保鲜（`stale` 超时可由模型或系统扔进垃圾桶）。
  - **`fridge`（16 槽）**：低温 `0.25x` 保鲜；优先收纳饮品、牛奶、果蔬、蛋糕、冰品。
  - **`dimension_vault`（次元仓库 · 64 槽，新增！）**：`0.05x` 近乎停滞保鲜；**统一收容所有工坊原料、闲置摆件、溢出常规食物以及群友送的 `curio:*` 趣味整活奇物**（`curio:*` 在次元仓库内独立设置 LRU 上限 e.g. 12 件，超限自动顶出最旧的，完全不影响正常桌面与食材）。
  - **`corners`（5 角落展示槽位 · 共 20 格）**：从 `desk` 或 `dimension_vault` 将 `#placable` 物品 `place` 摆上 `windowsill(4) / shelf(6) / desk_decor(4) / tea_corner(3) / bed_nook(3)`，生效 `decor_aura` 常驻环境加护，并在 `take_wardrobe_photo` 自拍可选入镜。
  - **`mailbox`（12 槽）**：存 `mail:*`，读后自动归档。
- **🗑️ 垃圾桶与清理权（`trash` 容器 + 模型主动清理工具）**：
  - 单独暴露 **`trash` 销毁流**（支持最近 5 条“临时废纸篓”防手滑撤销，或直接 `purge` 彻底销毁）；
  - 为 LLM 暴露显式操作（在 `space_interact` 或新拆的 `storage_manage` 工具）：
    - `trash(stack_id, count, reason)`：**模型可以在自主回合或对话中自己把放坏的牛奶、占地方的奇葩整活物、重复空盒扔进垃圾桶**（同时留下一句符合性格的吐槽，如“桌上这堆奇奇怪怪的东西趁没人注意偷偷扫进垃圾桶了”）；
    - `move_stack(stack_id, to_container)`：整理房间时把桌上的牛奶挪进冰箱、把原料收进次元仓库、把喜欢的风铃挂到窗台；
    - `cleanup_stale()`：一键清理全屋已腐坏食物。

### 3. `[S6.3]` 合成与拆解工坊（解耦存储后如《星露谷》般丝滑）
- **跨容器联动取料（Workbench + Fridge + Dimension Vault）**：
  - `CraftingEngine` 不再受限于单一 `ingredient_box`！做菜或手工时自动扫描 `desk` + `fridge` + `dimension_vault` 中的 `#ingredient:*` 堆栈按需扣除；
  - 新增 **摆件配方**（如干花书签、贝壳风铃、星砂夜灯）与 **摆件拆解 (`salvage`)**：把不再摆放的旧摆件拆成基础原料放回次元仓库。

### 4. `[S6.4]` 消耗与代谢引擎（严格验 Tag + 温度双向联动）
- **标签硬门禁**：只有带 `#edible` / `#drinkable` 的堆栈才允许执行 `eat` / `drink`；`curio:*` 与 `decor:*` 从源头彻底无法被误食；
- 消耗后扣减 `ItemStack.count`（归零则释放槽位并写回图鉴统计），并将 `#thermal:hot|cold` 反馈给 `[S5]` 室内外体感。

### 5. `[S8]` WebUI 独立「储物管理系统」抽屉 & 箱庭新贴图
- **从厨房剥离储物**：WebUI 厨房抽屉专注「投喂品尝、菜谱合成、2~4 槽烹饪与物性辞典」；
- **新增独立热点「📦 次元仓库 · 储物管理系统」**：
  - 在小屋箱庭内新增一个实体 **「次元储物终端 / 收纳箱」** 热点与贴图（待批准开工后：`xinglan` 分支可通过图像生成模型生一张融合小屋透视与蓝紫风格的新储物柜/次元终端贴图，通用 `neutral` 版同步绘制专属 SVG）；
  - WebUI 抽屉面板提供 **全容器视图切换（桌面 / 冰箱 / 次元仓库 / 角落挂件 / 信箱 / 垃圾桶）+ 物品图鉴（Codex）+ 跨容器一键移动 + 「🧹 一键清理腐坏/奇物」**！

---

## 三、分步推进步骤（待你验收后启动）

| 步骤 | 任务内容 | 涉及文件 | 验收标准 |
|---|---|---|---|
| **Step B1** | 搭建命名空间 `ItemDefinition`、`Tag` 体系、`ItemRegistry` 与统一 `ItemResolver`；彻底堵死 `%喂`/`%递` 旁路并增加同群突发风暴保护 | `core/models.py`, `core/item_catalog.py`, `core/lexicon.py`, `core/nl_interaction.py` | `%喂 核弹`/`%喂 电脑权限` 归入 `curio:*` 且无法被食用；同群连刷超限自动拦截 |
| **Step B2** | 实现 `StorageEngine`（6 大独立容器、同质堆叠、`fridge`/`dimension_vault` 分级保鲜、`trash` 垃圾桶与自动撤销缓冲）与 SQLite `item_codex` 图鉴 + 兼容迁移 | `core/storage_engine.py` (新), `core/memory_field.py` | 旧 `items_state` 无损迁移至分容器堆栈；同名原料自动合并为 `×N` |
| **Step B3** | 升级 `CraftingEngine` 跨容器取料 + `salvage` 拆解；升级 Agent 工具支持整理、扔垃圾桶、挂件与图鉴查询 | `core/crafting.py`, `core/home_space.py`, `core/space_gm.py`, `tools/habitat_tools.py`, `main.py` | 模型可主动调用工具清理垃圾桶与整理次元仓库；桌面与 `GLANCE.md` 清爽 |
| **Step B4** | 拆出 WebUI 独立「储物管理系统 / 次元仓库」面板、集成新储物系统贴图、补全单测与实机 Playwright 验收 | `plugin_api/web_api.py`, `views/habitatConsole/`, `tests/unit/` | WebUI 清晰管理全容器与一键清空垃圾/奇物；全套测试 & 浏览器零报错 |

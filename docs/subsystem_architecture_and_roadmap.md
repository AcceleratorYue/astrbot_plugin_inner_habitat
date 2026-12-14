# InnerHabitat 模块化子系统架构归档与推进路线图

> 文档定位：将 `astrbot_plugin_inner_habitat` 现有 30+ 代码文件归纳为 **1 个内核底座 (`S0`) + 8 个正交业务子系统 (`S1`–`S8`)**，明确各子系统职责边界与后续分系统演进顺序。

![InnerHabitat 分支子系统与模块化架构树](assets/system_architecture.svg)

---

## 一、九大子系统架构划分与模块归属

| 编号 | 子系统名称 | 包含模块 | 核心职责与唯一所有权 | 状态 |
|---|---|---|---|---|
| **`S0`** | **内核底座与宿主适配层** | `main.py`, `core/models.py`, `core/memory_field.py`, `core/capabilities.py`, `core/config_utils.py`, `core/integrations.py` | 生命周期钩子、SQLite WAL 唯一事实源 (SSOT)、CAS 提交、能力矩阵探测、三段式模型回退、伴随插件 Ports & Adapters | 稳定运行 |
| **`S1`** | **认知评估与情绪动力学** | `core/cot_extractor.py`, `core/affect_engine.py`, `core/projector.py` | 双轨 CoT/语境萃取、3 阶段因果 ToM、快慢双场连续张力与异稳态调节、零前缀缓存破坏的 `mark_as_temp()` 临时内景注入 | 稳定运行 |
| **`S2`** | **社会关系与互动门禁** | `core/relationship_engine.py`, `core/nl_interaction.py`, `core/multimodal_interaction.py`, `core/lexicon.py` | 五阶关系演进/四维轴/冲突修复弧、平台身份锚定、引用与旁观剥离、L1/L2 自然语言与多模态图片/表情包互动识别 | 稳定运行 |
| **`S3`** | **人格、衣橱与自我表达** | `core/profile.py`, `core/wardrobe.py`, `core/guide_card.py` | `PersonaProfile` 4 级解析（宿主人格/配置/档案/默认）、节律与温度穿搭引擎、换装生图底模联动、运行时动态互动说明书海报 | 通用解耦完成 |
| **`S4`** | **生理节律与睡眠重评** | `core/biorhythm.py`, `core/circadian.py`, `core/quiet_resolver.py` | Borbély 双过程睡眠压力/昼夜节律 (S/C/W)、社交电量调幅、夜间做梦认知重评与日记归档、静默规则解析 | 稳定运行 |
| **`S5`** | **微气候与虚拟生活空间** | `core/weather_engine.py`, `core/home_space.py`, `core/space_gm.py`, `core/continuity_monitor.py` | 季节昼夜模拟 & 异步 Open-Meteo 气象、5 角落空间状态、Concordia 衍生投影 (`GLANCE`/`桌面`/`日记`/`刻痕`)、NapCat 断线与休眠盲区围栏 | **Phase A · 已批 HVAC 耦合** |
| **`S6`** | **统一物品、合成与补给** | `core/item_catalog.py`, `core/crafting.py`, `core/supply_scheduler.py` *(拟增 `core/inventory_governor.py`)* | 物性辞典、7 物质 PK/PD 代谢、仿饥荒配方与槽位合成、定时补给排班；将升级五分域入库管线、堆叠/配额治理、挂件加成与物品图鉴 | **Phase B · 待审重构设计** |
| **`S7`** | **自主生活环与棋牌游戏角** | `core/autonomous_loop.py`, `core/game_corner.py`, `tools/habitat_tools.py` | `wake_main_agent` 隔离自主回合、防洪保护、五子棋/黑白棋/21 点绘盘与战绩、9 项 Agent 自主工具 | 规范已升级 |
| **`S8`** | **GM 观测调度与可换肤箱庭** | `core/gm_observer.py`, `core/gm_advisor.py`, `core/gm_sandbox.py`, `core/theme_manager.py`, `plugin_api/web_api.py`, `views/habitatConsole/` | 零 Token 24h 遥测、11 工具 GM 独立顾问、What-If 沙盒回放、Theme Pack 主题包换肤与 9 抽屉 52 动作液态玻璃 WebUI | 视图已精绘 |

---

## 二、跨子系统依赖与解耦约束

为防止后续“改一个点牵动全仓”，各子系统遵循以下单向依赖准则：
1. **数据落地统一收口到 `[S0]`**：业务子系统 (`S1`–`S8`) 不私建分散数据库或私改对方状态，所有持久化经由 `MemoryFieldStore` 事务接口完成；后续可把 3,400+ 行的 `core/memory_field.py` 内部按子系统拆分为 Repository Mixin（`ItemRepo`、`GameRepo`、`AffectRepo` 等）而对外保持同一门面类不变。
2. **主对话上下文出口统一收口到 `[S1] Projector`**：`[S3]` 衣橱、`[S4]` 节律、`[S5]` 微气候、`[S6]` 桌面物品/挂件只向 `Projector` 贡献 <= 1 行的**非数值化自然体感摘要**，受 `max_inject_chars` 统一预算裁剪。
3. **入口安全校验统一前置到 `[S2]`**：所有外部输入（无论 `%` 快捷指令、自然语言还是图片/表情包）都先经 `PlatformIdentity` + 黑名单 + 冷却限流 + 违禁拦截后，才投递给 `[S6]` 或 `[S7]`。

---

## 三、分系统后续推进路线图（Roadmap）

1. **Phase A（已审批 · `[S5]` 优先）**：落地 **[外部气象 × 室内微气候（HVAC/窗控）× 服装热阻耦合方案](weather_and_indoor_climate_design.md)**——打通室外温湿度与室内空调/开窗热平衡，赋能角色自主调温与穿衣体感。
2. **Phase B（待审定 · `[S6]` 核心治理）**：落地 **[统一物品、合成、食物、挂件与图鉴管理系统方案](unified_item_management_design.md)**——根治 `%喂` 旁路、抽象梗物污染饮食池与群聊刷屏轰炸，打通 `原料 → 合成 → 挂件加成 → 拆解 → 图鉴` 完整闭环。
3. **Phase C（`[S0]` 内部重构 · 结构健壮化）**：按子系统将 `core/memory_field.py`（3,400+ 行）与 `views/habitatConsole/app.js`（2,100+ 行）拆分为多文件 Repository 与 ES 模块（如 `drawers/kitchen.js`、`drawers/gm.js`），零功能变化提升长期可维护性。
4. **Phase D（双分支同步发版节奏）**：先在 `xinglan`（`-alpha`）实机验证完整周期，稳定后合流清理私人资产并同步至 `main`（`-beta.x` / 正式版 `v0.22.0`）。

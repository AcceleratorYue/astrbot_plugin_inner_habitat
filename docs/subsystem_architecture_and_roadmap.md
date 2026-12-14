# InnerHabitat 模块化子系统架构归档与推进路线图

> 文档定位：将 `astrbot_plugin_inner_habitat` 全仓模块归纳整理为 **1 个内核底座 (`S0`) + 8 个相对独立业务子系统 (`S1`–`S8`)**，明确各子系统职责边界与后续分系统演进顺序。

![InnerHabitat 分支子系统与模块化架构树](assets/system_architecture.svg)

---

## 一、九大子系统架构划分与模块归属

| 编号 | 子系统名称 | 包含模块 | 核心职责与唯一所有权 | 当前阶段 |
|---|---|---|---|---|
| **`S0`** | **内核底座与宿主适配层** | `main.py`, `core/models.py`, `core/memory_field.py`, `core/capabilities.py`, `core/config_utils.py`, `core/integrations.py` | 生命周期钩子、SQLite WAL 唯一事实源 (SSOT)、CAS 提交、能力矩阵探测、三段式模型回退、伴随插件 Ports & Adapters | 稳定运行 |
| **`S1`** | **认知评估与情绪动力学** | `core/cot_extractor.py`, `core/affect_engine.py`, `core/projector.py` | 双轨 CoT/语境萃取、3 阶因果 ToM、快慢双场连续张力与异稳态调节、零前缀缓存破坏 `mark_as_temp()` 内景注入 | 稳定运行 |
| **`S2`** | **社会关系与互动门禁** | `core/relationship_engine.py`, `core/nl_interaction.py`, `core/multimodal_interaction.py`, `core/lexicon.py` | 五阶关系演进/四维轴/冲突修复弧、平台身份锚定、引用与旁观剥离、L1/L2 自然语言与多模态图片/表情包防误触 | 稳定运行 |
| **`S3`** | **人格、衣橱与自我表达** | `core/profile.py`, `core/wardrobe.py`, `core/guide_card.py` | `PersonaProfile` 4 级解析（宿主人格/配置/档案/默认）、节律与温度穿搭引擎、换装底模生图、动态互动说明书海报 | 已通用解耦 |
| **`S4`** | **生理节律与睡眠重评** | `core/biorhythm.py`, `core/circadian.py`, `core/quiet_resolver.py` | Borbély 双过程睡眠压力/昼夜节律 (S/C/W)、社交电量调幅、夜间做梦认知重评与日记归档、静默时段解析 | 稳定运行 |
| **`S5`** | **微气候与虚拟生活空间** | `core/weather_engine.py`, `core/home_space.py`, `core/space_gm.py`, `core/continuity_monitor.py` | Open-Meteo 异步气象 & 季节模拟、5 角落空间状态、衍生投影、NapCat 断线盲区；待建室内热平衡(HVAC/窗控)与《饥荒》式干湿/冷热适应体感 | **Phase A · 已批待建** |
| **`S6`** | **物品、存储、合成与补给** | `core/item_catalog.py`, `core/crafting.py`, `core/supply_scheduler.py` *(拟增 `core/storage_engine.py`)* | 对标 MC/星露谷/饥荒：命名空间 + Tag 物品注册与图鉴、分空间容器（桌面/冰箱/次元仓库/角落/信箱/垃圾桶）、跨容器取料合成、验证 Tag 后消耗代谢 | **Phase B · 沙盒化重构设计** |
| **`S7`** | **自主生活环与棋牌游戏角** | `core/autonomous_loop.py`, `core/game_corner.py`, `tools/habitat_tools.py` | `wake_main_agent` 隔离自主回合、防洪保护、五子棋/黑白棋/21 点绘盘与战绩历史、9 项 Agent 自主工具 | 规范已升级 |
| **`S8`** | **GM 观测台与可换肤箱庭** | `core/gm_observer.py`, `core/gm_advisor.py`, `core/gm_sandbox.py`, `core/theme_manager.py`, `plugin_api/web_api.py`, `views/habitatConsole/` | 零 Token 24h 遥测、11 工具 GM 独立顾问、What-If 沙盒、Theme Pack 换肤、9 处实物抽屉 52 项交互（将拆出独立储物面板与新贴图） | 视图已精绘 |

---

## 二、跨子系统依赖与解耦约束

1. **持久化唯一收口至 `[S0]`**：所有业务子系统不私建表或绕过接口直写 SQL，统一走 `MemoryFieldStore`（后续 Phase C 将其内部拆分为按子系统归属的 Repository Mixin）。
2. **输入安全与定性前置到 `[S2]` → `[S6.1]`**：外部文本/指令/图片全部先经过平台身份锚定、黑名单、流控和命名空间注册定性，再落入容器堆栈，彻底禁止旁路直塞。
3. **主模型上下文出口统一收口到 `[S1] Projector`**：`[S3]` 衣橱、`[S4]` 节律、`[S5]` 微气候/雨露体感、`[S6]` 桌面物品/挂件只向 `Projector` 输出精炼的非数值化自然语言体感（受 `max_inject_chars` 严格预算限制）。

---

## 三、分系统推进路线图（待验收后依次推进）

1. **Phase A（`[S5]` 微气候深度耦合 — 方案已批）**：参见 [docs/weather_and_indoor_climate_design.md](weather_and_indoor_climate_design.md)（室外湿度云量 + 室内 HVAC/窗控 RC 热平衡 + 《饥荒》雨露干湿 + 《Cold Sweat》气候适应 + 食物温度腐坏耦合）。
2. **Phase B（`[S6]` 沙盒化统一物品/存储/合成系统 — 方案待审）**：参见 [docs/unified_item_management_design.md](unified_item_management_design.md)（MC 命名空间与 Tag 体系 + 独立 6 容器存储含「次元仓库」与「垃圾桶」+ 跨容器合成拆解 + 物品图鉴 + WebUI 独立储物面板与新贴图）。
3. **Phase C（`[S0]` & `[S8]` 代码可维护性拆分）**：把 3,400+ 行的 `core/memory_field.py` 与 2,100+ 行的 `views/habitatConsole/app.js` 按上述 8 个子系统拆分为模块化 Repository 与 ES 模块。
4. **Phase D（双分支发布同步）**：每个阶段先在 `xinglan`（`-alpha`）实机验证完整周期，稳定后剥离重资产同步至 `main`（`-beta.x` / `v0.22.0`）。

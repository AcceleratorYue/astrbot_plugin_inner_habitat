# InnerHabitat 模块化子系统架构归档与推进路线图（通用发行版 `v0.21.7-beta.1`）

> 文档定位：将 `astrbot_plugin_inner_habitat` 公开通用发行版（`main` 分支）归纳整理为 **1 个内核底座 (`S0`) + 8 个相对独立业务子系统 (`S1`–`S8`)**，明确各子系统职责边界与后续演进方向。

![InnerHabitat 通用发行版模块化架构树](assets/system_architecture.svg)

---

## 一、九大子系统架构划分与模块归属

| 编号 | 子系统名称 | 包含模块 | 核心职责与唯一所有权 | 当前阶段 |
|---|---|---|---|---|
| **`S0`** | **内核底座与全宿主兼容层** | `main.py`, `core/models.py`, `core/memory_field.py`, `core/capabilities.py`, `core/config_utils.py`, `core/integrations.py` | 生命周期钩子、SQLite WAL 唯一事实源 (SSOT)、CAS 提交、能力矩阵探测、三段式模型回退、伴随插件 Ports & Adapters | 稳定运行 |
| **`S1`** | **认知评估与情绪动力学** | `core/cot_extractor.py`, `core/affect_engine.py`, `core/projector.py` | 双轨 CoT/语境萃取、3 阶因果 ToM、快慢双场连续张力与异稳态调节、零前缀缓存破坏 `mark_as_temp()` 内景注入 | 稳定运行 |
| **`S2`** | **社会关系与多端门禁** | `core/relationship_engine.py`, `core/nl_interaction.py`, `core/multimodal_interaction.py`, `core/lexicon.py` | 五阶关系演进/四维轴/冲突修复弧、全平台身份与 `@`/`Image` 组件适配、引用剥离、L1/L2 自然语言与识图防误触 | 全平台兼容 |
| **`S3`** | **人格、衣橱与自我表达** | `core/profile.py`, `core/wardrobe.py`, `core/guide_card.py` | `PersonaProfile` 4 级解析（宿主人格/配置/档案/默认）、节律与温度穿搭引擎、换装底模生图、动态互动说明书海报 | 已通用解耦 |
| **`S4`** | **生理节律与睡眠重评** | `core/biorhythm.py`, `core/circadian.py`, `core/quiet_resolver.py` | Borbély 双过程睡眠压力/昼夜节律 (S/C/W)、社交电量调幅、夜间做梦认知重评与日记归档、多群/频道静默解析 | 稳定运行 |
| **`S5`** | **气象、空间与连续性守卫** | `core/weather_engine.py`, `core/home_space.py`, `core/space_gm.py`, `core/continuity_monitor.py` | Open-Meteo 异步 `aiohttp` 气象 & 季节模拟、5 角落空间、衍生投影、**18+ 协议端在线/离线探测**与整机休眠防幻觉盲区 | **`v0.21.6-beta.4` 全协议适配** |
| **`S6`** | **物性代谢、合成与补给** | `core/item_catalog.py`, `core/crafting.py`, `core/supply_scheduler.py` | 违禁品拦截、GM 物性辞典与 7 物质 PK/PD 半衰期代谢、仿饥荒配方与 2~4 槽位属性继承合成、定时补给排班 | 稳定运行 |
| **`S7`** | **自主生活环与棋牌游戏角** | `core/autonomous_loop.py`, `core/game_corner.py`, `tools/habitat_tools.py` | `wake_main_agent` 隔离自主回合（离线外发转存念头池）、防洪保护、五子棋/黑白棋/21 点绘盘与战绩历史、9 项 Agent 工具 | 规范已升级 |
| **`S8`** | **GM 观测台与可换肤箱庭** | `core/gm_observer.py`, `core/gm_advisor.py`, `core/gm_sandbox.py`, `core/theme_manager.py`, `plugin_api/web_api.py`, `views/habitatConsole/` | 零 Token 24h 遥测、11 工具 GM 独立顾问、What-If 沙盒、Theme Pack 换肤（精绘 `neutral` SVG）、9 处实物抽屉与棋牌观察台 | 视图已精绘 |

---

## 二、跨子系统依赖与解耦约束

1. **持久化唯一收口至 `[S0]`**：所有业务子系统不私建表或绕过接口直写 SQL，统一走 `MemoryFieldStore`。
2. **输入安全与跨平台适配收口至 `[S2]`**：不同适配器（`aiocqhttp` / Telegram / Discord / 飞书 / Satori 等）的 `@`、图片、群/频道标识在 `[S2]` 归一化后再进入空间事件。
3. **主模型上下文出口统一收口到 `[S1] Projector`**：`[S3]` 衣橱、`[S4]` 节律、`[S5]` 气象与休眠/离线盲区只向 `Projector` 输出精炼的非数值化自然语言体感（受 `max_inject_chars` 严格预算限制）。
4. **插件市场规范基线**：全仓统一使用 `from astrbot.api import logger` 与原生异步 `aiohttp`，零阻塞网络与核心补丁硬依赖。

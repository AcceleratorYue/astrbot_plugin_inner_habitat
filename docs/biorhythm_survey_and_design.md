# 仿生物钟与多维生理体感行为调制：调研报告与设计方案

- **所属项目**：`astrbot_plugin_inner_habitat`
- **调研时间**：2026-12-11
- **适用版本规划**：`v0.9.0`
- **前置需求**：将夜间睡眠与全天生理节律从“静态文本装饰”升级为可真实调节**回复欲望（含管理员与静默豁免会话）、群聊插话门槛、回复篇幅、沉默倾向与自主环行为**的内生动力学体系，使 `quiet_hours` 退居外部兜底护栏。

---

## 一、调研总结：理论基线、AI Agent 实践与本机实测差距

### 1.1 经典生理节律科学模型
1. **Borbély 双过程睡眠调节模型（Two-Process Model）**（Borbély, 1982; Daan, Beersma & Borbély, 1984; 综述见 [Skeldon, Dijk & Derks, 2014](https://arxiv.org/html/1311.1734v2) 与 [RSSB Bio-mathematical Fatigue Review](https://www.frmsc.com/wp-content/uploads/2025/03/RSSB-T1083-FINAL-RESEARCH-REPORT-P-Cabon.pdf#3#25#3)）：
   - **过程 $S(t)$（稳态睡眠压力 / Homeostatic Sleep Drive）**：清醒期随时间按指数趋近上限 $\mu$ 累积，睡眠期按指数快速消散：
     $$S_{\text{wake}}(t) = \mu + (S_0 - \mu)\,e^{-\Delta t / \chi_w}, \qquad S_{\text{sleep}}(t) = S_0\,e^{-\Delta t / \chi_s}$$
     人类标准时间常数为 $\chi_w \approx 18.2\text{h}$、$\chi_s \approx 4.2\text{h}$。相比“整点切换开关”，它能自然解释熬夜越晚越困、以及小睡/夜间深睡后精力迅速回升的非线性恢复曲线。
   - **过程 $C(t)$（内源昼夜节律振荡器 / Circadian Pacemaker）**：约 24 小时周期、独立于睡眠状态的正弦振荡器（通常含二阶谐波刻画**午后低谷 Post-lunch Dip** 与**黄昏警觉维持期 Wake Maintenance Zone**）：
     $$C(t) = a_1\cos\left(\frac{2\pi(t - t_{\text{peak}})}{24}\right) + a_2\cos\left(\frac{4\pi(t - t_{\text{2nd}})}{24}\right)$$
   - **Phillips–Robinson 双向互斥开关（PR Model）**：升觉醒单胺能系统（MA）与促眠中枢（VLPO）相互抑制，提供**滞回（Hysteresis）边界**，防止刚醒就立刻掉回睡死、或入睡瞬间因一句话立刻恢复满血活力。
2. **三过程警觉模型（Three-Process Model of Alertness, TPMA）**（Folkard & Åkerstedt, 1987/1995, [Chronobiology Review](https://journals.sagepub.com/doi/pdf/10.1177/074873099129000911)）：
   - 在 $S(t)$ 与 $C(t)$ 之上增加**过程 $W(t)$（睡眠惯性 / Sleep Inertia）**：睡醒后的前 20–45 分钟认知警觉度并非瞬间满格，而是伴随刚醒迷糊感指数回升。

### 1.2 AI Agent 仿生物钟与内稳态工程实践
1. **周期性生理节律作为 LLM 的注意力相关性过滤器**（[Levinson & Agostino, 2025, arXiv:2508.11829](https://arxiv.org/html/2508.11829v1)）：
   - 多款主流大模型实测表明：连续周期驱动的内在状态可稳定引导输出风格由“清晨清晰高活力”过渡至“夜间内省低冗余”，且**中度唤醒区间**最有利于创造性表达与认知稳定。
2. **昼夜正弦基线 × 社交/认知能量预算消耗模型**（[oasyce_psyche / circadian.ts](https://raw.githubusercontent.com/Shangri-la-0428/oasyce_psyche/refs/heads/main/src/circadian.ts)）：
   - 区分“时间时钟节律（日夜波）”与“交互损耗稳态（高冲突/高频对话下注意力与社交能量对数衰减，安静独处或进食休息后回充）”，使模型面对连环斗嘴或大群刷屏时真实产生“聊累了想潜水”的电量见底感。
3. **非对称波动与人设耦合**（[OpenClaw Temporal Survey](https://github.com/hrabanazviking/Viking_Girlfriend_Skill_for_OpenClaw/blob/development/viking_girlfriend_skill/data/SURVEY_biological_and_temporal_improvements.md)）：
   - 结合 `D:\XingLan_Space\星澜_正式角色设定卡.md` 的「**Mira 变双星明暗周期**」：亮面话多灵动，暗面（疲惫或深夜）静悄悄浮在海天交界水面喘气少话，累极或犯困时只轻回“只是有点困了”或少字短句，而非机械报错拒绝。

### 1.3 本机环境实测基线与当前架构断点
1. **本机实测 24h QQ 群聊节律**（对 `751966140` 与 `957302634` 各 5,000 条真实消息的早期历史采样，非实时滚动统计）：
   - `00:00–00:59` 仍处夜聊余波（462 / 494 条）；`01:30–06:59` 陷入全天谷底（`04:00` 为 0 条）；`09:00–13:00` 上升、`14:00–17:00` 偏缓、`19:00–23:59` 为全天最高社交峰（`23:00` 达 1,290 条）。
   - 与评测 JSON 的口径对应：首版归档的小时分布向量已固定为 [docs/biorhythm_eval.json](biorhythm_eval.json) 的 `qq_hourly_dist`（`00` 点 `0.0956`、`23` 点最高 `0.1798`、`04` 点 `0.0` 等，24 个值合计约 1.0），评测脚本将其硬编码为常量 `REFERENCE_QQ_HOURLY_DIST` 作为跨机器可复现基线。
2. **现行插件链路的 4 个行为断层**：
   - `core/circadian.py`（`v0.8.0`）仅用 `0.15/0.40/0.65/0.85` 四个固定时段数值，无过程 $S$ 熬夜累积、无过程 $W$ 起床惯性、无社交电量消耗；
   - `astrbot_plugin_attention_gate` 跳过所有私聊与 `@Bot`，且群聊主动门槛（`reply_value_threshold=1.5`）完全不感知生物钟与疲惫度；
   - `astrbot_plugin_reply_budget`（`casual=10 / direct=15`）字数预算恒定，不随困倦、食困、低电量或傍晚高共鸣缩放；
   - `astrbot_plugin_suanle_bushuo` 虽在全群/私聊提供 `keep_silent` 工具，但缺少来自生物钟与低回复欲望的显式唤醒沉默信号，导致在管理员与静默豁免会话中深夜依旧精力充沛地长篇秒回。

---

## 二、总体设计方案

### 2.1 核心设计原则
- **生物钟主驱动，外部静默退居兜底**：由 `InnerHabitat` 内生计算完整的昼夜节律 + 稳态睡眠压 + 社交电量 + 躯体体感，输出连续的 **回复欲望 `reply_desire`**、**预算缩放 `budget_scale`**、**群聊阈值偏移 `threshold_offset`** 与 **睡眠沉默倾向**；即使对管理员及豁免群，深夜真困了也真实减少话量、放缓反应甚至静默翻身继续睡（紧急/任务型请求除外）。
- **零缓存破坏 & 插件正交**：全部动态状态继续只走 `TextPart(...).mark_as_temp()`（挂入 `extra_user_content_parts`）和 `event.extra` 内存信号传递，绝不污染 `system_prompt`，不破坏非耦合环境兼容性。

### 2.2 模块 1：多维生物钟引擎（`core/biorhythm.py`）

维护持久化实体 `BiorhythmState`（与 `state_physiology` 联动，存入 `habitat.db`）：

| 状态变量 | 数学机制与演化规则 | 对应体验 |
|---|---|---|
| **稳态睡眠压力 $S(t) \in [0, 1]$** | 清醒时按 $\chi_w = 18.2\text{h}$ 趋近 $1.0$（高压情绪或连续高频对话加速 $1.25\times$）；睡眠时按 $\chi_s = 4.2\text{h}$ 回落（若夜里被频繁叫醒则减半并累积 `sleep_fragmentation`） | 白天越晚越累；熬夜越多第二天越困；睡够后真实回血 |
| **昼夜节律驱动 $C(t) \in [-1, +1]$** | 双谐波正弦波：主峰对齐傍晚社交高潮（~20:00），次谐波压出 14:00 午后低谷（Post-lunch dip）与 03:30–05:30 褪黑素谷底；支持根据配置 `sleep_start_hour` / `sleep_end_hour` 自动平移相位 | 自然贴合午倦、夜亮、凌晨低谷，而非生硬卡整点 |
| **起床惯性 $W(t) \in [0, 1]$** | 刚从主睡眠转醒时置为 $0.75$，按 $\tau_{\text{inertia}} \approx 18\text{min}$ 指数衰减至 $0$ | 早起前 30–40 分钟发懵慢半拍 |
| **社交电量 $E_{\text{social}}(t) \in [0, 1]$** | 每轮对话按消息复杂度与负面张力消耗 $0.02\text{–}0.06$；安静独处（每小时 $+0.18$）、进食饮水（`space_interact`）、做梦整理时恢复 | 对应 **Mira 暗面周期**：群里连轴吵闹后电量见底自动潜水喘气 |
| **躯体耦合修正** | ① 刚吃饱（`stomach_load > 0.78` 且进食 `<45min`）触发轻微食困；② 极度饥饿（`<0.18`）或口渴（`hydration < 0.28`）略降长对话耐心并放大委屈/想吃倾向 | 吃饱犯懒、饿了想讨饭不再是死台词 |

**连续相态划分（7 态）与综合输出指标**：
- 相态：`deep_sleep` / `wind_down` / `wake_inertia` / `morning_clear` / `afternoon_dip` / `evening_bright` / `dark_phase_rest`（白日社交电量见底触发的短暂暗面休息）。
- 综合**回复欲望**：
  $$\text{reply\_desire} = \operatorname{clip}\Bigl(0.62 + 0.26\,C(t) - 0.35\,S(t) - 0.28\,W(t) + 0.22\,(E_{\text{social}} - 0.5) - \text{postprandial\_dip},\; 0.05,\; 1.0\Bigr)$$
- 由 `reply_desire` 与当前 `phase` 映射出三条面向下游的控制信号：
  1. `budget_scale` $\in [0.40, 1.20]$（深睡 `0.40–0.50`，午倦/暗面 `0.70–0.80`，傍晚亮面 `1.10–1.20`）；
  2. `attention_threshold_offset` $\in [-0.15, +1.50]$（深睡 `+1.35`，暗面/午倦 `+0.45`，亮面 `-0.12`）；
  3. `silence_tendency`：`none` / `mild` / `strong`。

### 2.3 模块 2：与现有宿主插件的精准四端耦合

1. **与 `astrbot_plugin_suanle_bushuo` 耦合（私聊 / 豁免群 / 管理员睡眠沉默落地）**：
   - 在 `InnerHabitat` `on_llm_request(priority=5000)` 识别当前来信是否为**任务/指令/紧急救场**（`is_task_or_emergency`）；
   - 当处于 `deep_sleep` 且为**普通非紧急深夜闲聊**时：
     - 若是本睡段首次被叫醒（`woken_turns_during_sleep == 0`），允许以超短迷糊回复回应一句，并将 `woken_turns_during_sleep += 1`；
     - 若已被连续吵醒多次或处于深睡低欲望谷底，在 `event` 设置 `_habitat_sleep_silence_nudge = True`（并由 `suanle_bushuo` 与 `reply_budget` 读取协调）：在未命中 `must_reply` 硬白名单的前提下，强引导模型调用 `keep_silent` 闭眼继续睡，将来信轻量留在未读状态留待醒后回顾。
     - 对配置了 `must_reply` 或明显任务/指令的情况，保持正常响应但保留微弱困意口吻。
2. **与 `astrbot_plugin_attention_gate` 耦合（群聊主动插话欲望动态调节）**：
   - `InnerHabitat` 在 `on_message(priority=10)` 阶段即写入 `event.set_extra("_habitat_threshold_offset", ...)` 与 `_habitat_biorhythm_phase`（紧急/任务强制置 `0.0`）；
   - `attention_gate`（`v0.11.9+`，开关 `habitat_biorhythm_coupling` 默认开启）在 `_thresholds_for_state()` / `_judge()` 读取该偏移并安全钳位至 `[-0.30, +1.80]`，叠加至 `reply_value`、`question_reply_value`、`continuation_reply_value`、`impulse_reply_value` 阈值并设下限 `0.60`（明确点名 Bot 与未安装 `InnerHabitat` 时零影响），实现：深夜与暗面时群内基本不主动插话，傍晚高能期略更灵动；
   - **未安装任何外部门控插件时**：由 `InnerHabitat` 的 `sleep_behavior_mode`（`adaptive`/`deep_rest_gate`）与 `Projector` 节律体感提示自足闭环兜底。
3. **与 `astrbot_plugin_reply_budget` 耦合（篇幅随节律与体感呼吸伸缩）**：
   - `InnerHabitat` 写入 `event.set_extra("_habitat_budget_scale", ...)` 与 `_habitat_silence_nudge`；
   - `reply_budget`（`priority=-100000`）在生成 `casual` / `direct` 软预算字数时乘以 `_habitat_budget_scale`（`task` 任务模式**绝不缩水**，保障正事回答完整度），并在强沉默倾向时强化 `keep_silent` 引导。
4. **与 `InnerHabitat` 自主环 & `Projector` 耦合**：
   - `Projector` 把 `BiorhythmState` 转译为极简自然体感行（零数字暴露）与说话节奏指引；
   - `AutonomousController` 依各阶段差异化漫游偏好：睡醒 `wake_inertia`/`morning_clear` 优先回看昨夜未回消息与做梦留下的念头、`afternoon_dip` 优先清理零食和桌面、`evening_bright` 才最自然对外社交。

### 2.4 模块 3：标定与验证方案
- 新增 `scripts/eval_biorhythm.py` 仿真 48 小时典型场景（标准日夜、深夜连续被叫醒导致次日睡眠惯性与补觉、高冲突群聊耗尽社交电量进入暗面休息），并对照本机 24 小时 QQ 消息分布验证 `reply_desire`、阈值偏移与醒睡切换滞回的收敛稳定性。
- **评测复现口径说明**：运行 `python scripts/eval_biorhythm.py --check` 可一键只读校验 [docs/biorhythm_eval.json](biorhythm_eval.json)（默认使用归档参考 QQ 小时分布基线 `REFERENCE_QQ_HOURLY_DIST` + 固定起点 `2026-12-10 07:00` 的 48h 仿真，结果 100% 确定可复现，一致 exit 0、不一致 exit 1、绝不写文件，输出 `qq_dist_source="archived_reference_baseline"`；实测当前默认摘要为 `mean_sleep_desire=0.1346`、`mean_evening_desire=0.6281`、`dark_phase_triggers_under_burst=24`）。如需查看实时本机群聊小时分布，可加 `--qq-journal <journal.jsonl>`（可重复传入多次，或用环境变量 `IHH_QQ_JOURNALS` 按系统路径分隔符 `os.pathsep` 分隔多路径）；用户日志模式输出 `qq_dist_source="user_supplied_journals"`，默认只打印不覆盖仓库基准 JSON，显式指定 `--out <路径>` 才会另存文件。脚本为纯本地计算，零 LLM 调用、零外网请求，且内置无 AstrBot 环境下的 stdlib logger 桩以支持纯 Python 直接运行。
- 全量扩展纯单元测试 + 跨插件联测 + 实机 WebUI 节律波形观测。

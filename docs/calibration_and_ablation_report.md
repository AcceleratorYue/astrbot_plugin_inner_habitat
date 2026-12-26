# 参数标定、对照实验与消融评测报告（当前版本重测同步版）

> **适用说明**：本报告首版发布于 `v0.6.0`；现已在当前代码版本（`metadata.yaml`：`0.28.0-alpha`）上用 [scripts/eval_calibration_ablation.py](../scripts/eval_calibration_ablation.py) **重新实跑并同步全部数值**，原始结果归档于 [docs/eval_results.json](eval_results.json)。仓库内任何人执行 `python scripts/eval_calibration_ablation.py --check` 均可一键只读验证归档结果可复现（一致退出码 `0`，不一致退出码 `1`，绝不写文件）。
>
> **为什么与 `v0.6.0` 旧表数值不同**（未为复现旧数字改动任何 `core/` 运行代码）：
> 1. **后续版本 `AffectEngine` 衰减与策略触发逻辑演进**：正向快张力衰减使用 `fast_half_life_sec × 1.5`（`care` 在 `fast_hl=1.0h` 下有效半衰期为 1.5h），正向慢心境衰减使用 `slow_half_life_sec × 1.25`（`slow_hl=36h` 下有效半衰期为 45h），且 `slow_mood.levels` 的内部上限钳位是 `1.4` 而非 `1.0`。因此默认参数下 `fast_at_3h` 从旧版 `0.1572` 变为当前实测 `0.3572`、`slow_at_12h` 从 `0.4134` 变为 `1.1637`，P2 首次策略触发轮次 `policy_trigger_turn` 从 `2` 变为 `3`。同时 `sep_score` 对 `fast_at_3h <= 0.40` 与 `slow_at_12h >= 0.35` 均给满分并封顶，因此头部组合的 `pareto_score` 仍为 `0.8814`。
> 2. **早期 72 轮线上日志回放不可跨机器原样重放**：首版回放直接读取作者本机的 `判断摘要.jsonl` 与群聊 `journal.jsonl`。这些文件在本机持续增长（同一机器后来已涨到 3,017 轮），而在无该私有路径的其他机器上只能回放 `0` 轮。现默认回放改为仓库内置固定种子基准语料（120 轮，见 §四），个人本机真实日志需显式通过参数或环境变量传入。

> <small>**历史留档说明（v0.6.0 快照，非当前实测值）**：v0.6.0 首版曾记录本机 **72 轮**线上评估回放（`cot=60` / `overt=12`，预期分布 `aligned=35, none=18, mild_gap=16, sharp_gap=3`），当时实测 `max_allostatic_load=0.7627`、共触发 **2 次**策略（`cognitive_reappraisal` 与 `situation_retreat` 各 1 次），旧预修复引擎对照曾为误触发 59 次（81.9%）、最高负荷 `1.6394`。旧网格快照中默认 `(1.0h, 36h, 0.35, 0.55)` 的指标为 `fast_at_3h=0.1572`、`slow_at_12h=0.4134`、`policy_trigger_turn=2.0`、`pareto_score=0.8814`；消融 B/C 的旧 `post_dream_strain` 分别为 `0.8107 / 0.7529`、`recovery_ratio` 为 `42.1% / 46.2%`。这些数字仅代表当时引擎版本与当时本机日志切片的历史快照，不再作为当前版本断言。（另注：`core/models.py` 中 `DynamicsParams` docstring 里的 `0.157 / 0.413` 注释同为该历史注释，默认参数值本身未变。）</small>

---

## 一、理论归因诚实声明（去标签化）

| 参考工作 | 本插件实际落地机制（精确界定，不夸大） | 与原论文完整训练态系统的差异 |
|---|---|---|
| **HitEmotion** (Luo et al., 2026) | 在 `cot_extractor.py` 中强制要求 `stage1_observation`（可核验事实观察）→ `stage2_mental_state`（二阶 ToM 归因）→ `stage3`（显著关切与分寸）三段因果链，并在 Python 校验器中强校验非中性回合的 Stage1/Stage2 因果完整性。 | 未运行原论文的多阶段 RL/GRPO 模型微调，采用结构化零样本推理链 + 代码强约束。 |
| **AppraiSal** (Xu et al., EMNLP 2026) | 只选取少数被真实激活的显著维度（1–3 项），并结合证据来源类型（`explicit_cot` / `clear_utterance` / `behavioral_cue`）与排序衰减计算加权驱动脉冲。 | 未构建原论文基于逆规划的隐式贝叶斯分类器，采用显式证据锚点约束与来源加权。 |
| **Caria & Pezzulo** (2026) | **废除了原 `new_levels[d] * 0.82` 的无依据数值缩放。** 改为显式计算可预测内感受负荷 $L_{\text{allo}}(t)$，在超越阈值后对 4 种 Gross 情绪调节策略（认知重评、注意转移、情境撤退、表达调节）估算期望自由能 $G(\pi)$ 选出调节意图；**内部张力与情绪债务仅在“夜间做梦重评”“昼间期望对齐”或“空间物品消费”等真实因果动作发生后才按比例缓解**。 | 用低维解析自由能近似与离散策略选型替代连续微分方程最优控制求解。 |

> 评测纯本地性声明：本报告全部数据由纯 Python 数学仿真与状态机回放产生，**零 LLM/模型 API 调用、零外网请求**。

---

## 二、真实内感受负荷与标定模型

### 1. 内感受预测误差（Allostatic Load）
$$L_{\text{allo}}(t) = w_s \cdot \max\bigl(0,\, E_{\text{strain}}(t) - \hat{E}_{\text{setpoint}}\bigr) + w_f \cdot \text{fatigue}(t) + w_d \cdot \min\bigl(1.5, \sum_i w_i^{\text{debt}}\bigr)$$
其中群聊常态轻度防备 `guard` 以 `0.60x` 计入 $E_{\text{strain}}$（对应 `STRAIN_DIRECTION_WEIGHT`），避免把正常的群聊边界感误判为高负荷应急状态；当对话出现 `prev_check == "aligned"` 时，历史预期落差债务按 `0.55x` 自然缓解（见 `affect_engine.py` 中 `align_factor = 0.55 if prev_check == "aligned" else 1.0`）。

### 2. 81 组参数网格标定（5 项协议联合帕累托寻优）
在 `(fast_hl ∈ {1.0h, 2.5h, 4.0h}) × (slow_hl ∈ {8h, 18h, 36h}) × (slow_alpha ∈ {0.12, 0.22, 0.35}) × (momentum_beta ∈ {0.35, 0.55, 0.75})` 共 **81 组**参数组合上测试 5 项基准（脚本 `run_benchmark_suite`）：
- **P1 噪声抑制 vs 持续响应**：单轮孤立 `irritated/fleeting`（`behavioral_cue`）噪音刺探后的慢场峰值 `noise_peak_slow` 不越过 `0.50` 滞回线，而连续 4 轮 `curious/lingering` 刺激应被慢场捕获（`level >= 0.25` 计 1 次命中，`sustained_hits` 满分 `4/4`）；
- **P2 持续高压 + 夜间做梦恢复**：连续 12 轮 `irritated` + `guard` 且带 `sharp_gap` 预期落差刺激（第 8 轮起 `fatigue_level` 从 `0.20` 升至 `0.45`，第 10 轮起进入睡前收束），记录 `pre_dream_strain`（负向慢场最大 level）、首次触发策略轮次 `policy_trigger_turn` 与债务总量；随后推进 6 小时睡眠并执行 `apply_dream_reappraisal`（非完整模型对照组 `enable_dream=False` 则只做同等 6h 被动 `evolve_snapshot`），计算睡后残余 `post_dream_strain`、恢复率 `recovery_ratio = (pre - post) / pre` 与债务消解率 `debt_clearance`；
- **P3 混合矛盾张力保留**：8 轮交替 `approach` 与 `guard` 刺激下，双快张力同时 `>= 0.25` 的轮次 `ambivalence_turns`（满分 `7`）；
- **P5 跨小时双时间尺度分离**：先给 6 轮间隔 300s 的 `care`（`persistence="deep"`、`explicit_cot`）刺激，随后转入中性回合；
  - `fast_at_3h`：第 6 轮刺激后 **+3.5 小时**的快张力 `care` level（代码字段名沿用历史命名 `_3h`）；
  - `slow_at_12h`：第 6 轮刺激后 **+12 小时**的慢心境 `slow_mood.levels["care"]` 原始 level。**注意它不是按 1.0 截断的 0–1 百分比**：`AffectEngine` 对慢心境 level 的内部钳位上限是 `1.4`，且正向慢场衰减按 `slow_half_life_sec × 1.25` 计算，因此 `slow_at_12h` 可以大于 `1.0`（默认参数实测 `1.1637`）；
  - `sep_score` 精确定义：`0.5 × (fast_term + min(1.0, slow_at_12h / 0.35))`，其中 `fast_term = 1.0`（若 `fast_at_3h <= 0.40`）否则 `max(0.0, 1.0 - (fast_at_3h - 0.40))`。即慢场项在 `slow_at_12h >= 0.35` 时即封顶为 `1.0`，快场项在 `fast_at_3h <= 0.40` 时得满分、超过 `0.40` 后线性扣分；
- **综合 `pareto_score`**：P1 噪声项 `0.20 × (1 - min(1, noise_peak_slow / 0.35))` + P1 持续命中 `0.20 × (sustained_hits / 4)` + P3 共存 `0.20 × (ambivalence_turns / 7)` + P2 恢复与消债均值 `0.20 × clip(0.5×recovery_ratio + 0.5×debt_clearance, 0, 1)` + `0.20 × sep_score`（注意 `policy_trigger_turn` 是过程诊断指标，不直接计入 `pareto_score`）。

#### 标定前后对比表（当前代码实测，数字直接取自 `docs/eval_results.json`）

标定前取 `v0.5.0` 手调配置 `(2.5h, 18h, 0.22, 0.55)`（JSON `manual_baseline`），标定后取当前默认参数 `(1.0h, 36.0h, 0.35, 0.55)`（JSON `selected_default` / `selected_default_params`）：

| 参数 / 指标 | 原手调配置 (`2.5h, 18h, 0.22, 0.55`) | 当前默认配置 (`1.0h, 36h, 0.35, 0.55`) | 当前口径下的客观含义 |
|---|---:|---:|---|
| 单轮噪音慢场峰值 `noise_peak_slow` | `0.0624` | `0.0993` | 两者都远低于 `0.50` 滞回阈值；默认配置慢场对刺激更敏感，噪音峰值略升但仍充足抗抖动 |
| 4 轮持续信号捕获 `sustained_hits` | `3 / 4` | **`4 / 4`** | 持续互动信号能被全部 4 轮捕获（手调配置漏 1 轮） |
| 首次策略触发轮 `policy_trigger_turn` | `3.0`（第 3 轮） | `3.0`（第 3 轮） | 两者均在持续高压第 3 轮首次触发异稳态调节策略（过程指标） |
| +3.5h 快场残余 `fast_at_3h` | `0.9426` | **`0.3572`** | 正向快场按 `1.5 × fast_hl` 衰减：手调配置残余仍高（>0.40 扣分线），默认配置残余降至 `0.40` 满分线以内（并非“完全消退到 0.15”） |
| +12h 慢场连续性 `slow_at_12h` | `0.9673` | **`1.1637`** | 原始慢场 level（内部上限 `1.4`），两者均高于 `0.35` 满分线；默认配置隔夜慢心境底色保留更强 |
| 时间尺度分离得分 `sep_score` | `0.7287` | **`1.0000`**（JSON 值 `1.0`） | 默认配置两项时间尺度判据均达满分；手调配置因 `fast_at_3h=0.9426` 快场项被扣至约 `0.4574` |
| 综合帕累托得分 `pareto_score` | `0.7982` | **`0.8814`** | 默认配置通过 P1 持续捕获与 P5 分离满分抵消了噪音峰值略升的损失，综合得分更高 |

#### 网格最高分并列关系与次级排序说明（务必如实阅读）

- 当前 81 组网格的 **`pareto_score` 最高值为 `0.8814`，共有 3 组并列第一**（见 JSON `grid_summary.max_pareto_tied_params`）：
  1. `[1.0, 8.0, 0.35, 0.55]`：`fast_at_3h=0.3572`、`slow_at_12h=0.6094`、`sep_score=1.0`；
  2. `[1.0, 18.0, 0.35, 0.55]`：`fast_at_3h=0.3572`、`slow_at_12h=0.9673`、`sep_score=1.0`；
  3. `[1.0, 36.0, 0.35, 0.55]`：`fast_at_3h=0.3572`、`slow_at_12h=1.1637`、`sep_score=1.0`。
- **为什么并列**：三组的 `fast_hl`、`slow_alpha`、`momentum_beta` 相同，P1/P2/P3 指标完全一致；`sep_score` 又因为慢场 `min(1.0, slow_at_12h / 0.35)` 封顶（三组的 `slow_at_12h` 均 `>= 0.35`）而同为 `1.0`，所以 `pareto_score` 全部打平。次级指标 `sep_score` 无法再区分这三组，真正拉开差距的是未归一化慢场保留量 `slow_at_12h`（`0.6094 / 0.9673 / 1.1637`）。
- **脚本的确定性排序规则**：排序键为 `(-pareto_score, -sep_score, fast_hl_h, slow_hl_h, slow_alpha, momentum_beta)`（`pareto_score` 降序、`sep_score` 降序、参数元组升序），完全确定性、无随机并列抖动。因此 `top_calibration[0]` 在并列组中稳定排为 `[1.0, 8.0, 0.35, 0.55]`（`slow_hl` 最小者在前）。当前运行时默认参数 `(1.0, 36.0, 0.35, 0.55)` 仍是**并列最优组之一**，选择最长的 `36h` 慢半衰期对应这三者中最强的跨日慢心境连续性（`slow_at_12h=1.1637`）；若更偏好温和慢底色，`8h` 或 `18h` 并列项同样满分。紧随其后的第二梯队是 `beta=0.35` 的三组（`pareto_score=0.8779`，`noise_peak_slow=0.1053`）。

---

## 三、四组消融实验（Ablation Study）

固定当前标定参数 `(1.0h, 36h, 0.35, 0.55)`（A 组按脚本定义将 `fast_hl`/`slow_hl` 置为 `1.0` 秒、`slow_alpha=0`、`use_momentum=False`、`use_allostasis=False`），在完全相同的 P1–P5 刺激序列上运行四组对照模型。以下各列严格取自 `docs/eval_results.json` 的 `ablation` 字段（`0.588` 等按四位小数位展示为 `0.5880`）：

| 对照模型 | `sustained_hits` | `ambivalence` | `policy_trigger_turn` | `post_dream_strain` | `recovery_ratio` | `debt_clearance` | `fast_at_3h` | `pareto_score` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **A. Stateless 基线（无记忆状态）** | `0 / 4` | `0 / 7` | `0.0`（未触发） | `0.0000` | `0.0%` | `22.9%` | `0.0000` | `0.3229` |
| **B. 仅一阶 EMA（无动量、无异稳态/做梦）** | `3 / 4` | `7 / 7` | `0.0`（未触发） | `1.2473` | `10.9%` | `22.9%` | `0.3572` | `0.7348` |
| **C. 二阶动量（无异稳态与做梦重评）** | `4 / 4` | `7 / 7` | `0.0`（未触发） | `1.2473` | `10.9%` | `22.9%` | `0.3572` | `0.7771` |
| **D. 完整模型（EFE 异稳态 + 做梦重评）** | **`4 / 4`** | **`7 / 7`** | **`3.0`（第 3 轮）** | **`0.5880`** | **`58.0%`** | **`80.1%`** | `0.3572` | **`0.8814`** |

（补充：四组的 `pre_dream_strain` 除 A 组为 `0.0` 外均为 `1.4`；四组的 `ambivalence` 在 B/C/D 上虽同为 `7/7`，但 B/C 的 `post_dream_strain` 与恢复率完全相同，说明仅靠二阶动量而不引入主动调节并不能改善过夜恢复。）

**实验结论（与当前数值对齐）**：
1. 去掉跨轮状态（A）无法捕获持续慢信号（`0/4`），也无法维持矛盾张力共存（`0/7`）；A 组因 `slow_at_12h=0` 得不到慢场分离分，`sep_score` 仅为 `0.5`，综合得分最低（`0.3229`）。
2. 无异稳态策略与做梦重评（B/C）：高压连击后 `pre_dream_strain=1.4`，6 小时睡眠只能依靠自然半衰期被动衰减，残余高压仍高达 **`1.2473`**、恢复率仅 **`10.9%`**；债务消解率停留在 **`22.9%`**（数学上恰好等于单次 6 小时被动债务指数衰减 `1 - 0.5^(6h/16h) ≈ 0.2289`，其中 `debt_half_life_sec=16h`，说明 B/C 没有任何主动消债动作，剩余约 **77.1%** 的预期债务被带进第二天）。加入动量（C）能把信号捕获从 `3/4` 补到 `4/4` 并把 `pareto_score` 从 `0.7348` 提到 `0.7771`，但对过夜恢复毫无帮助。
3. 完整模型（D）在没有人为 `* 0.82` 硬缩放的前提下，于 P2 第 `3` 轮触发异稳态调节策略，并通过夜间做梦认知重评（`apply_dream_reappraisal` 消解关联情绪债务）将睡后残余高压从 `1.2473` 压低至 **`0.5880`**（恢复率 `10.9% → 58.0%`），债务消解率从 **`22.9%` 提升至 `80.1%`**，综合 `pareto_score` 达到四组最高的 **`0.8814`**。

---

## 四、确定性基准回放校验（120 轮内置固定语料）

为保证跨机器、跨时间 100% 可复现，脚本默认回放不再读取任何私有本机文件，而是使用提交在仓库中的固定基准语料 [scripts/fixtures/replay_judge_digests_fixture.json](../scripts/fixtures/replay_judge_digests_fixture.json)。该文件与脚本内 `build_builtin_fixture_digests(seed=20261210)` 的纯确定性生成结果逐字段完全一致（也可在文件缺失时回退由该函数内存生成），语料特征如下：

- **规模与模式分布**：共 **120 轮**；`evidence_mode` 为 `cot` **100 轮（83.3%）**、`overt_appraisal` **20 轮（16.7%）**（对应 `cot_turns=100`、`overt_turns=20`）。其中非情感中性回合 106 轮，纯中性无关切回合 **14 轮**（`is_emotionally_neutral=true`）。
- **预期校验分布（`prev_check` 精确配额，固定种子 `20261210` 打乱顺序）**：`aligned=48`（40.0%）、`none=36`（30.0%）、`mild_gap=24`（20.0%）、`sharp_gap=12`（10.0%）。
- **时间戳与群聊节奏**：每条摘要都写入显式固定 epoch 时间戳（首条 `ts=1796800000.0`），相邻轮间隔确定性地取自 `{60, 120, 180, 300, 600}` 秒；回放初始 `updated_at = 首轮 ts - 120s`，绝不回退读取系统当前时间 `time.time()`。`qq_interval_samples=40` 记录前 40 个间隔样本的长度（间隔样本同时写入 `live_replay.qq_interval_samples`）。

### 当前代码实测回放结果（`docs/eval_results.json` → `live_replay`）

| 指标 | 实测值 |
|---|---|
| `replay_source` | `"builtin_deterministic_fixture"` |
| `replayed_turns` | `120` |
| `cot_turns` / `overt_turns` | `100` / `20` |
| `max_allostatic_load` | **`1.0276`** |
| 触发策略总次数（`policies_triggered` 长度） | **`10` 次**（占 120 轮的 `8.3%`） |
| 策略触发次数统计（`policy_trigger_counts`） | **`cognitive_reappraisal` 7 次，`situation_retreat` 3 次**（其余两种策略 `attentional_deployment`、`expression_modulation` 本次回放未触发） |
| `prev_check_distribution` | `{"aligned": 48, "mild_gap": 24, "none": 36, "sharp_gap": 12}`（JSON 按键名排序） |
| 末轮心境摘要 `final_mood` | `心里同时在拉扯：一方面想亲近搭话，另一方面又心里微存防备` |

> 指标口径说明：`policies_triggered` 按轮次顺序记录每个出现非空 `snap.allostatic_policy` 的回合对应的策略名（因此它是长度 `10` 的列表，同名策略可出现多次）；`policy_trigger_counts` 是对该列表的频次汇总。旧版 §四 的“59 次误触发 vs 2 次精准触发”是 v0.6.0 预修复引擎与修复后引擎在当年 72 轮私有切片上的对照快照（见文首历史留档），当前脚本未内置历史旧引擎，故不伪造该旧对照的新数值。

---

## 五、一键复现与本机真实日志附加回放

### 1. 只读复现校验（CI / 单元测试推荐）

```bash
python scripts/eval_calibration_ablation.py --check
```

在内存中完整跑完 81 组网格 + 四组消融 + 120 轮内置基准回放（纯本地计算，通常数秒内完成），与 `docs/eval_results.json` 做深度字段比对：一致则打印 `[OK]` 并退出码 `0`，不一致打印差异路径并退出码 `1`，**绝不写入任何文件**。不带 `--check` 直接运行 `python scripts/eval_calibration_ablation.py` 则会在默认基准模式下重新生成 `docs/eval_results.json`（UTF-8、LF、`ensure_ascii=False`、`indent=2`）。

### 2. 指定你自己的本机日志做附加真实回放

```bash
python scripts/eval_calibration_ablation.py --digests <你的判断摘要.jsonl> --qq-journal <你的journal.jsonl>
```

- `--digests` 与 `--qq-journal` 也支持用环境变量 `IHH_EVAL_DIGESTS` 和 `IHH_EVAL_QQ_JOURNAL` 提供默认路径；代码中**不含任何 `D:\` 或 `C:\Users` 硬编码私人路径**。
- 只要传入了 `--digests`（含通过环境变量 `IHH_EVAL_DIGESTS` 传入），`live_replay.replay_source` 即标记为 `"user_supplied_logs"`，并同样附带 `policy_trigger_counts`、`prev_check_distribution`、`digest_sample`（前 3 条摘要样例）等审计字段。
- **防污染默认行为**：真实日志模式下脚本**默认只打印完整结果 JSON 到 stdout，不覆盖仓库归档的 `docs/eval_results.json`**；只有当你同时显式传入 `--out <自定义输出路径.json>` 时才会写文件（例如 `--digests <...> --out ./my_local_replay.json`）。若只想改归档文件存放位置，也可在默认模式下使用 `--out <路径>`。

### 3. 无 AstrBot 宿主环境的独立运行

两个评测脚本在导入 `core.*` 前会执行 `_ensure_standalone_logger_stub()`：仅当当前环境找不到已安装的 `astrbot` 包（`importlib.util.find_spec("astrbot") is None`）且尚无带 `logger` 的 `astrbot.api` 模块时，才向 `sys.modules` 注入一个把 `logger` 指向标准库 `logging.getLogger("astrbot")` 的轻量桩；在装有 AstrBot 的环境或测试桩环境中则完全不动原有模块。因此两个 `--check` 在纯标准库 Python 与 AstrBot 运行 Python 下均可直接执行。

# InnerHabitat 关系阶段与主观校准系统：调研综述与架构设计（v0.15.0）

## 一、现状问题回顾

在 `v0.14.3` 及之前，`relation_evidence` 表仅承担“记录交互/投喂次数、展示 3 档静态阶梯（`初见 -> 相识 -> 熟人`）”的被动日志角色，存在明显断裂：
1. **阶段封顶且缺乏质量区分**：`interact_count >= 10` 后永远卡在「熟人」，129 次深度互动与 30 次投喂仍写着 `熟人`；
2. **输出端几乎零调制**：`Projector` 只往临时上下文塞入 `眼前是xxx（熟人）` 几个字，既不区分公私域话语权限，也不调制情绪容错、自表露深度、睡眠/唤醒偏心与主动搭话优先级；
3. **字段空转与缺少时间衰减**：`judged_count`、`note` 仅用于展示，缺乏“久未联系导致淡淡生疏”与“高信任防误伤/真实冲突需修复”的时间动力学；
4. **缺少主观校准入口**：对现实中早已建立深厚定位的人（如管理员或特定老友），系统没有手动锚定保底阶梯、关系称谓与主观印象评语的通道。

---

## 二、文献与同类开源伴侣项目调研

1. **社会渗透理论（Social Penetration Theory）与阶段感知认知支架**
   - [“Just Listening Was Enough—Until It Wasn't”: Relationship-Stage-Aware Cognitive Scaffolding in AI Companions (ACM, 2026)](<https://dl.acm.org/doi/10.1145/3772363.3798512#1>)
   - [Impact of Companion Agent's Self-Disclosure Levels on User Perception (ACM IVA, 2026)](<https://dl.acm.org/doi/10.1145/3806774.3827968#3>)
   - **核心启发**：真实亲密关系不能永远用同一副“永远客气迎合或永远端着”的腔调。伴随阶段从 Exploratory（探索期）向 Affective / Stable（情感/稳定期）演进，Agent 的 **自我表露深度（Self-Disclosure）**、**建设性斗嘴/吐槽权限** 与 **亲昵度** 必须呈阶梯开放，且适度匹配的自我表露最能引发双向真实感。

2. **多维关系轴与阶段非纯次数跃迁**
   - [Beyond the Honeymoon Phase: Ordered Stages and Divergent Trajectories in Human-Agent Relationships (ACM, 2026)](<https://dl.acm.org/doi/pdf/10.1145/3772363.3798762?download=true&__cf_chl_tk=.7sr1SnuKKlwOC9KetVI1DL0CNw18QhfUsExO5D5p7E-1786240642-1.0.1.1-TR77RayjKbtrYWiVvDACWo2uDYkx_soUpQapLXEiyOA#1#2#1>)
   - [20 - Relationship Continuity and Bond Modeling for AI Companions (coolvikingstuff)](<https://github.com/hrabanazviking/coolvikingstuff/blob/development/research_data/20_relationship_continuity_and_bond_model.md>)
   - **核心启发**：关系不是单一好感度数字，需拆分 **熟稔度 (`familiarity`)**、**亲近暖意 (`warmth`)**、**信赖感 (`trust`)**、**互损默契 (`playfulness`)** 与 **关系弧状态 (`bond_arc`)**；阶段跃迁同时考察频次、时间连续性与正向互动质量。

3. **冲突、冷落衰减与修复弧（Rupture & Repair）**
   - [Through Every Update: Rupture, Repair, and Relational Engineering in Human-AI Bonds (Relational AI Lab, 2026)](<https://zenodo.org/records/21067186/files/Through%20Every%20Update%20-%20Rupture,%20Repair,%20and%20Relational%20Engineering%20in%20Human-AI%20Bonds.pdf?download=1#1#2#1>)
   - [溪语 AI · 冲突与和好弧设计 `CONFLICT_ARC.md` (xiyuailove/xiyuai)](<https://github.com/xiyuailove/xiyuai/blob/main/docs/CONFLICT_ARC.md>)
   - **核心启发**：区分“事件性受伤（`strained` / `repairing`）”与“失联生疏（`estranged`）”；伤痕需要连续暖意/道歉台阶逐步修复，而非瞬间翻篇；而对高默契对象开启 **玩笑豁免**，避免把亲密打趣错判为恶意冒犯。

---

## 三、架构设计（`v0.15.0`）

### 1. 多维个人关系模型 (`RelationshipBond`)
在 `relation_evidence` 表扩展持久化列：
- **四维连续轴（`0.0 ~ 1.0`，纯内部计算，绝不向主模型暴露数字）**：
  - `familiarity`：熟稔度（同日边际递减，防刷水）
  - `warmth`：亲近暖意（由 `approach`/`care`、投喂、赠礼、陪玩推进）
  - `trust`：信赖与安全感（增长更稳重，由兑现 `open_loops` 约定与深聊推动）
  - `playfulness`：互损默契度（专门表征“能开玩笑/傲娇互损而不伤感情”的阈值）
- **五阶主关系阶梯 + 临时关系弧**：
  - 主阶梯：**`初见` → `相识` → `熟人` → `挚友` → `偏爱`**
  - 临时弧 (`bond_arc`)：**`steady`（常态） | `strained`（别扭/伤心） | `repairing`（缓和修复中） | `estranged`（久未联系的淡淡生疏）**
- **历史底座 `peak_stage`**：回落重逢后按 `0.75x` 门槛更快找回昔日默契。

### 2. 时间衰减与休眠免罚
- **48 小时免衰期**：正常 1–2 天不聊不掉关系；
- **超 48 小时温和衰减**：`familiarity`（半衰期 21 天）、`warmth`/`playfulness`（半衰期 10 天）缓慢下降，超 5 天无互动且原阶梯 `>= 熟人` 时标为 `estranged`（久违重逢感）；
- **休眠/断网免疫**：从失联时长中自动扣除 `blackout_windows`（整机休眠与 NapCat 断线时段），防止系统关机导致“反怪用户冷落”。

### 3. 四重显性认知与行为调制
1. **表达权限与公私域分寸分化（`Projector`）**：
   - `初见/相识`：轻巧礼貌，保留距离，不主动倒私人烦恼；
   - `熟人`：轻松接梗，私人软话保留三分；
   - `挚友`：放松坦率，愿意顺手互损、分享小屋生活；
   - `偏爱`：**私聊区**放开依赖、直白偏心与撒娇（不必端着）；**群聊区**保留公开体面但眼底天然偏着他、护短容错高。
2. **情绪评估与玩笑缓冲（`AffectEngine` & `cot_extractor`）**：
   - 对 `挚友`/`偏爱` 或高 `playfulness` 对象，轻度打趣、嘴硬反讽获得玩笑缓冲，削弱瞬时 `irritated` 冲击；仅严重伤心或屡次踩雷才触发 `strained`。
3. **生物钟与睡眠偏好调制（`main.py`）**：
   - 深夜熟睡或社交电量见底时，对 `偏爱`/`挚友` 软化拒绝强度（保留“虽然困但如果是你叫我，迷糊也会回一句”的偏心）。
4. **自主生活环优先惦记（`autonomous_loop.py`）**：
   - 主动找人聊天、分享刚拍的穿搭自拍或合成的小饼干时，优先考虑 `偏爱`/`挚友` 及久违重逢/正在修复的对象。

### 4. 三重主观校准（WebUI + Agent 周期印象沉淀）
- **WebUI「主观校准」面板**：支持手动设定 **`pinned_min_stage`（保底阶梯，如锁定最低为 `偏爱`）**、**`relationship_label`（关系标签，如 `最偏爱的主人`）**、**`note`（长期主观印象）**、手动微调 4 维关系轴，以及 **`一键抚平别扭裂痕`** 运维保险丝；
- **周期主观评语沉淀 (`judged_count`)**：启用原先空转的 `judged_count`，每 10 轮有效评估在无人工锁定时用轻量评估流提炼更新一条 `note`；
- **配置精度优化**：删除此前空转的 `hibernation_notify_admin_on_resume`；将 `max_inject_chars` 默认从 `380` 提至 `550`，保证“关系氛围 + 小屋状态”同屏共存不互相挤掉。

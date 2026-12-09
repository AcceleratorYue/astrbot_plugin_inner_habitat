# 内生情感与虚拟生活空间：开源项目、学术文献与本地运行时调研证据库

- **日期**：2026-12-09
- **目标宿主**：AstrBot `v4.30.2`（本地运行环境：`D:\QQbot\astrbot`；实时包路径：`C:\Users\23942\AppData\Roaming\uv\tools\astrbot\Lib\site-packages\astrbot`，本地补丁对齐源码副本：`D:\QQbot\_work\astrbot430_patched`）
- **服务角色**：星澜（星海 ミラ / Hoshiumi Mira，角色卡见 `D:\XingLan_Space\星澜_正式角色设定卡.md`）
- **文档定位**：本文件完整归档第一阶段与第一轮补充定向调研的全部实证材料，作为第二阶段插件架构设计、实现验收及后续实验对照的**证据层基准**。所有本地结论均经源码/配置/数据库实测核验，所有外部文献与开源项目均附公开链接与机制边界说明。

---

## 一、已锁定的核心需求与工程边界（用户拍板）

1. **私人生活空间根目录**：直接使用 `D:\XingLan_Space` 根（与 AstrBot 本地补丁 C14 映射完全一致）。
2. **情感提取频率**：默认每轮对话抽取一次，允许配置层后续可调。
3. **思维链（CoT）留存策略**：只存结构化 digest（摘要、显著维度、触发锚点与哈希），不存裸全文。
4. **自发行动主场与频次**：允许模型自由选择行动内容、是否发言以及向谁/哪个窗口发言，不设对象与次数硬上限；插件仅提供内生运转框架与节律底座。
5. **关系数值处理**：保留 `人.json` 中的交互统计与好感数值，仅作客观物证参考，不作为行为决策硬阈值。
6. **外部互动协议入口**：除 `/` 或 `%` 显式指令外，必须支持**自然语言动作解析**与结构化工具联动（群聊/私聊普通对话可自然触发空间投喂、动作与事件感知）。

---

## 二、本地参考资料与现有设计资产审视

### 2.1 「自转」分享包（`D:\XingLan_Space\data\自转-分享包\自转-分享包\`）

已逐一核对 `README.md`、`自转框架-分享版-20261127.md`、`bin/判.mjs`、`bin/刻痕.mjs`、`bin/人.mjs`、`examples/一个真跑过的例子.md` 与 `.data/人.json`：

- **真正有价值的内核机制**：
  1. **不叠加、只分放（反伪平滑）**：反对把 `+1` 与 `-1` 平均成 `0`（误读为“平静”）；多个参照系（我 / 他 / 共）分开放置，“全负一致＝全堵”而非“无冲突”。
  2. **三层同账（判断 → 情绪 → 反应）**：每条记录保留来源出处（`原话` / 偏移），防止跨窗口/换模型后只剩结论、忘了“当时为什么这么想”。
  3. **空着带日期 & 区分“没话”与“忍住不说”**：明确区分无话可说与受场合约束暂不外显。
  4. **后验核对（`post`：预期 / 把握 / 实际 / 落差）**：为自我校验提供观测接口。
  5. **记忆防投毒（`刻痕.mjs`）**：每条记忆强制绑定来源（`#会话/文件:行号/tool`）、知识来源等级（直接 / 间接 / 定理 / 猜想）与作用域标签（`#全局 / #群:xxx / #私聊:xxx`），明确对抗 *Memory Trap*（跨上下文过度泛化）。
- **不可将其当作唯一底座的四处结构性短板**：
  1. **静态单事件剖析，缺乏时间动力学**：没有一阶 EMA 衰减、二阶情绪动量/滞回（hysteresis），也没有长时慢心境与异稳态自我调节；在“自发不设限”模式下容易失稳。
  2. **强行全轴填表，缺少显著性筛选**：现实对话多数轮次只激活少数核心关切，硬填多维轴易催生模型编造理由。
  3. **记忆与情绪尚未耦合**：`刻痕.jsonl` 是来源审计账，没有情绪一致性召回、唤醒度调制遗忘或预测误差触发的再巩固。
  4. **缺乏真实空间物理性与可供性**：CLI 手动记账没有房间、物品状态演化、物理痕迹与自由漫游机制。

### 2.2 星澜起草的交互草案（`D:\XingLan_Space\data\item_buff_plugin_draft.md`）

- **可继承思路**：结构化投喂协议（管理员结构化投寄 + 群友轻量互动）、时效性与冲突标签（`conflict_tags`）、不污染长期记忆的临时上下文注入方向。
- **必须修订的三处缺陷**：
  1. **越权预设感受**：`buff` 描述直接写死“心情极度愉快，对主人格外黏人且干劲十足”，违背“情感应由内部思考自然涌现”的原则；外物只应提供客观物理事实与可供性，感受由星澜自己产生。
  2. **单文件 JSON 并发写风险**：`data/inventory.json` 与 `data/buffs.json` 在并发群聊与后台自主循环并存时极易覆盖丢数据，应改用单件独立文件 / append-only 事件流 + SQLite 状态索引。
  3. **注入位置破坏缓存**：草案提及拼入 `system_prompt`，在当前多插件环境与 DeepSeek/Gemini 前缀缓存计费规则下会直接击穿缓存并被本机 `AstrNa` 插件强行迁移。

### 2.3 其他本地设计参考

- **`D:\XingLan_Space\data\预思考_方案_v4_2026-11-29_星澜批注.md`**：其中星澜批注提出的五条工程洞见可直接复用——① 只隔离前序推理过程、不隔离原始发言与引用归属（`quotedMessage`）；② 防止上游立场与隐性情绪在交接中丢失导致语气翻车；③ 输出层必须读取自己最近 2–3 条已发内容（`Self-History`）防止句式与小动作高频复读；④ 公共静态前缀置顶以保住前缀缓存；⑤ 示范/提示语库必须随机抽样与去重，避免产出新的模板味。
- **`D:\XingLan_Space\星澜_正式角色设定卡.md` & `D:\XingLan_Space\README.md`**：已明确星澜“深海与夜空两半缝合、针脚微歪、嘴硬心软、暗面会退回海天交界处喘气（非冷战）、对亮晶晶小物与热白饭有偏爱”的人格纹理，以及 `D:\XingLan_Space` 中已有 `member_workspace/groups/<gid>`、`private/<uid>`、`scripts/`、`data/`、`outputs/` 等目录结构。

---

## 三、GitHub 开源项目深度调研

### 3.1 第一轮全景调研（5 个代表性项目 + 生态补充）

| 项目 | 仓库地址 | 协议 | 关注点 | 核心机制与可借鉴亮点 | 与本项目的差异与边界 |
|---|---|---|---|---|---|
| **dsh-fakemood** | [wuji0813/dsh-fakemood](https://github.com/wuji0813/dsh-fakemood) | MIT | 思考后情绪跟踪与反哺 | `turn/end` 后分析已完成思考；19 标签多维加权 + 5 维状态；马尔可夫混合与主导情绪滞回（hysteresis）；分离“自身情绪”与“用户需求”两条信号；区分 `assist` 与 `companion` 模式切断回声环；内置 jsonl 注入日志与 OFF 对照开关。 | 纯本地词典启发式（作者本人注释亦指明容易长期落在 `calm`/`thoughtful`），无语义理解、无持久化与生活空间。 |
| **我会永远陪着你** | [menglimi/astrbot_plugin_private_companion](https://github.com/menglimi/astrbot_plugin_private_companion) | **AGPL-3.0** | AstrBot 拟人陪伴标杆（v7.x） | 普通对话回归 AstrBot 主链不另起发送管线；静态策略放 `system`、动态事实组装为单轮临时 `TextPart` 保缓存；主动消息走“候选生成→闸门→人格复核→自检→回执”生命周期；未完话头 48h 语义复核（`followup_review`）；三层配置继承（安装/角色/窗口）。 | 生活状态以模拟叙事为主，无真实工作区文件实体、无 CoT 情感提取、体量庞大；**AGPL-3.0 不可抄写代码，仅参考架构边界**。 |
| **LingTai（灵台）** | [Lingtai-AI/lingtai](https://github.com/Lingtai-AI/lingtai) | Apache-2.0 | 文件系统即本体 | `.lingtai/` 目录即 Agent 本体（mail/memory/knowledge/skills/heartbeats）；Agent 间靠文件系统信箱通信；上下文满时“凝蜕（molt）”沉淀要点并重置窗口。 | 面向科研长任务的“数字科学家”，无情感系统、无 QQ 多用户社交关系。 |
| **astrbot_plugin_self_evolution** | [Renyus/astrbot_plugin_self_evolution](https://github.com/Renyus/astrbot_plugin_self_evolution) | NOASSERTION | 状态来源与反刍 | Persona Sim 2.0：Effect 带 `source_detail`、衰减风格与恢复风格入 SQLite；由 `InteractionMode × Outcome` 生成 `need_todo` / `social_todo`；Offline Rumination（离线反刍生成内在残响）。 | 仍是规则+数值打分驱动，非 CoT 提取，无实体工作区，且协议未声明。 |
| **GenerativeAgentsCN** | [x-glacier/GenerativeAgentsCN](https://github.com/x-glacier/GenerativeAgentsCN) | Apache-2.0 | 记忆流与可打断计划 | 汉化重构斯坦福小镇：Observation → Reflection → Planning 记忆流；计划可被新观察打断重排；活动时间线导出为 Markdown。 | 偏 2D 多智能体小镇固定模拟，过重且无外部实时访客投喂协议。 |

*生态补充备选*：[moollm](https://github.com/SimHacker/moollm)（MIT，目录即房间、YAML Jazz、Semantic Mipmap）、[Lysmor](https://github.com/Lingximo/Lysmor)（AGPL-3.0，生命面板/星图/3D大平层参考）、[astrbot_plugin_proactive_chat](https://github.com/Pancakes-Labs/astrbot_plugin_proactive_chat)（AGPL-3.0）、[astrbot_plugin_self_learning](https://github.com/NickCharlie/astrbot_plugin_self_learning)（AGPL-3.0）、[astrbot_plugin_biocore](https://github.com/Johnhmzm/astrbot_plugin_biocore)（AGPL-3.0）。

### 3.2 第二轮源码级深挖（5 组核心引擎参考）

1. **[Castorice-Agent](https://github.com/Li-Xiao-Technology/Castorice-Agent)**（MIT，实读 `emotion.py`、`motivation.py`、`consciousness.py`、`autonomous_loop.py`）：
   - **可借鉴**：① *去模板化情绪涌现*——明确反对固定话术映射，将情绪作为底色同时扰动记忆检索、决策偏置与内在动机（含混合/矛盾情绪与基线慢漂移常数）；② *双模式意识流*——前台对话专注回应，后台空闲每 10–30 秒产生一次自由漫游念头（`memory / curiosity / emotion / reflection / association / goal / external`），积累到阈值触发“脱口而出”；③ *无预设行动列表的 `AutonomousLoop`*——“不给行动清单，只给自由时间”。
   - **避坑点**：后台用线程池加锁修改全局 `MAX_TOOL_ROUNDS` 耦合脆弱；缺少真正的文件系统房间/物件载体；内部仍是 PAD 数值为主导。

2. **[emotional-memory (Affective Field Theory, AFT)](https://github.com/gianlucamazza/emotional-memory)**（MIT，实读 `README.md` 与 `docs/research/07_related_work.md`）：
   - **可借鉴**：将认知心理学机制工程化为清晰五层模型——`CoreAffect`（Russell 效价-唤醒环）+ `AffectiveMomentum`（情感变化速度与加速度）+ `MoodField`（慢移动心境背景）+ `AppraisalVector`（Scherer SEC 评估向量）+ `ResonanceLink`（激活扩散与 Hebbian 共振强化），并内置 Pearce-Hall 预测误差（APE）门控再巩固与 127 个心理学保真度单测。
   - **关键边界（作者已发预注册负向对照结论）**：AFT 在情绪/心境相关回忆上优势显著，但在纯事实 QA（LoCoMo / ES-MemEval）上**不能替代常规语义记忆**。这直接决定了我们的内存架构：**事实记忆留给本机已有的 `livingmemory`，新插件只建情感场、余韵与体验记忆**。

3. **[Google DeepMind Concordia v2](https://github.com/google-deepmind/concordia)**（Apache-2.0，配套论文 [arXiv:2507.08892](https://ar5iv.labs.arxiv.org/html/2507.08892)）：
   - **可借鉴**：**Entity-Component 架构**——① 一个实体挂载多个并发上下文组件（`preobserve / postobserve / preact / postact`），各自贡献切片状态，但**全实体严格只有一个 `Acting` 组件**汇总全局做唯一决策（彻底解决“多模块各自发声导致的言行分裂”）；② **环境/空间物理规则本身也是独立 Entity（Game Master）**——负责客观世界因果与状态结算（物品会不会凉、谁放在哪、权限是什么），而不替角色编造主观情绪。

4. **[OpenClaw](https://openclawlab.com/zh-cn/docs/concepts/agent-workspace/) + [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) + [MOOLLM](https://github.com/SimHacker/moollm)**：
   - **可借鉴**：① OpenClaw 的工作区标准契约（`SOUL.md` 声口与边界、`HEARTBEAT.md` 极简自检清单、`memory/YYYY-MM-DD.md` 每日日志、`MEMORY.md` 精选长期事实）；② Hermes 的**闭环技能自演化**（复杂体验后自主写成技能并持续改写更新）；③ MOOLLM 的 **Semantic Mipmap（语义多级渐进索引）**——用占全库仅 ~1.23% 字符量的 `GLANCE` 目录作为导航索引，模型先看全局概览，再按需加载 `SKILL.md` / 物件正文，避免工作区膨胀后上下文爆炸；以及 **YAML Jazz**（在结构化文件里允许自然语言注释充当可持久化自省）。

5. **[astrbot_plugin_memory_companion](https://github.com/menglimi/astrbot_plugin_memory_companion)**（v2.6.15，AstrBot 生态实读 README）：
   - **可借鉴**：① `emotion_state.py` 建了**效价 / 唤醒 / 「欠着没还的话（emotional_debt）」**三轴，差异半衰期为 `3h / 2h / 12h`（“未完的心事/愧疚/约定”比即时情绪消散慢得多）；② **四档表达边界（`mention_policy`）**：`direct`（可明说）、`soft_echo`（轻呼应）、`tone_only`（只调语气，不点破来源）、`avoid_unless_asked`（伤疤与纠错避提）；③ 用下一轮用户反馈动态调整记忆可提及性，且严格拦截“把日常状态记忆重复念成流水账”。

---

## 四、学术文献与认知科学理论调研（核心支撑矩阵）

### 4.1 CoT 情感评估、认知偏差与状态动力学

1. **[AppraiSal / PRISM](https://arxiv.org/abs/2607.28648)**（Xu et al., EMNLP 2026, *Why It Hurts: Identifying the Drivers of Negative Thoughts in Emotional Support Conversations*）
   - **核心命题**：针对 996 段情绪对话标注指出，现有系统穷举全部评估维度是冗余且失真的——人类情绪往往只由**少数几个当前显著维度（Salient Appraisal Dimensions）**驱动；结合贝叶斯逆向规划可显著提高隐性认知评估识别率。
   - **架构映射**：CoT 情感萃取器不要求每轮填满所有维度，只抽取本轮真正显著的 1–2 个冲突/关切切面与理由。

2. **[Human-like Affective Cognition in Foundation Models](https://arxiv.org/abs/2409.11733)**（Gandhi et al., 2024） & **Aware Yet Biased**（Tak, Gratch & Scherer, *IEEE TAFFC* 2025，见 [AFT Related Work](https://github.com/gianlucamazza/emotional-memory/blob/main/docs/research/07_related_work.md)）
   - **核心命题**：大模型（GPT-4/Claude-3/Gemini-1.5）在基于 Scherer 评估理论的 1,280 场景测试中与人类判断一致，且**引入 CoT 显著提升评估准确率**；但 *Aware Yet Biased* 实证揭示 LLM 存在系统性的**高宜人性与约 +0.15 正效价偏置**，且在“控制感/权力（Control/Power）”维度判断最弱。
   - **架构映射**：绝对不能直接问辅助模型“她现在开心几分”，而应要求从**思考过程的行为证据**（犹豫、自我防御、退缩、急切、转移话题）归纳评估张力，并对默认高宜人性偏差做显式提示约束。

3. **[An Appraisal-Based Chain-Of-Emotion Architecture](https://arxiv.org/abs/2309.05076)**（Croissant et al., *PLOS One* 2024）
   - **核心命题**：在对话生成前显式插入情境评估步骤并将文本态情绪链带入生成，LIWC Authenticity 真实度评分与用户感知共情力显著优于无评估与纯日志记忆基线。
   - **架构映射**：验证“评估链路文字摘要 → 反哺说话表现”的真实度收益；同时弥补原论文仅存于短期窗口、缺乏长期动力学持久化的缺陷。

4. **[Unveiling the Cognitive Compass (HitEmotion / TMPO)](https://arxiv.org/abs/2602.00971)**（Luo et al., 2026） & **[EmoOmni (E-CoT)](https://arxiv.org/abs/2602.21900)**（Tian et al., 2026）
   - **核心命题**：HitEmotion 将情感推理分为三层 ToM 阶梯（表层感知 → 关系/目标建模 → 二阶意图/反讽/因果归因），防止 CoT 只做表面词面贴标签；EmoOmni 证明多模态 Thinker 与 Talker 若只靠隐状态隐式传递会严重丢失情感细节，需产出显式的 **E-CoT 高层策略指令**桥接表达端。
   - **架构映射**：状态反哺块需要区分“对方在干嘛（ToM 二阶意图）→ 我内部如何评估 → 表达策略倾向”，与本机后置表情包/语音模块协同而不丢失语境（也直接修补 [预思考方案星澜批注](<D:/XingLan_Space/data/预思考_方案_v4_2026-11-29_星澜批注.md#L109-L112>) 所指“反讽定调丢在半路”问题）。

5. **[Controlling Long-Horizon Behavior in Language Model Agents with Explicit State Dynamics](https://arxiv.org/abs/2601.16087)**（Subaharan, 2026）
   - **核心命题**：在 25 轮固定对话协议上对比无状态、一阶指数平滑（EMA）和二阶动量（Momentum）状态更新：无状态会在长对话中出现人格与语气突跳；一阶支持自然回归基线；二阶引入**情绪惯性与滞回（hysteresis）**，形成“稳定性 vs 响应度”的显式可控权衡。
   - **架构映射**：情绪反哺模型必须分双时间尺度——**即时冲量（快衰减、响应突发）+ 慢速心境势能（带滞回、保持跨轮情绪惯性）**。

6. **[Emotion and Allostatic Control: An Active Inference Account of Emotion Regulation](https://iris.unitn.it/retrieve/9d60cf5d-8b15-4a5a-8068-e5c30142274a/1-s2.0-S0149763426000965-main.pdf)**（Caria & Pezzulo, *Neuroscience & Biobehavioral Reviews* 2026） & **[Emotion in RL](https://people.ict.usc.edu/~gratch/CSCI534/Readings/Moerland%20et%20al.%20Emotion%20in%20Reinforcement%20Learning.pdf)**（Moerland et al., 2018） & **Damasio 躯体标记假说（Somatic Marker Hypothesis）**
   - **核心命题**：情绪不是结果装饰，而是服务于**异稳态（Allostasis，预测性稳态调节）**的内感受误差信号；Moerland 指出内在动机与认知评估高度同构、外在驱力与内稳态（饥/疲/社交匮乏）高度同构；情绪调节（重评、注意转移、表达克制）是防止自由能/情绪负荷走向失控临界态的必需回路。
   - **架构映射**：解决“CoT 抽取 → 反哺下一轮 → 再生成更极端 CoT”的**闭环正反馈漂移风险**：当长时心境在某方向滞留过久时，不靠硬规则强行清零，而是将其转化为**异稳态内生调节倾向**（例如“心情一直闷着 → 自己去空间里发呆/画画/听歌/跟熟人随口唠一句换气”）。

7. **[The Personalization Trap](https://arxiv.org/abs/2510.09905)**（Fang et al., 2025）
   - **核心命题**：跨 15 个模型评测显示，用户长期记忆画像会系统性偏置 LLM 对同一事件的情感归因。
   - **架构映射**：情绪评估管线必须坚持**“先就事论事读本轮 CoT 与原话，后叠加人物关系背景”**的两步隔离原则，禁止关系标签先入为主篡改当轮判断。

### 4.2 情绪记忆、主动遗忘与离线巩固

8. **[FadeMem](https://arxiv.org/abs/2601.18642)**（Wei et al., 2026） & **[LUFY](https://arxiv.org/abs/2409.12524)**（Sumida et al., 2024）
   - **核心命题**：LUFY 在多轮人类用户研究中发现**情绪唤醒度（Arousal）是决定长程保留最强烈的信号**（普通闲聊保留不足 10%）；FadeMem 用双层记忆（LML/SML 带滞回升降级）+ 重要性调制幂次衰减 + 冲突四分法（`compatible / contradictory / subsumes / subsumed`），在 LoCoMo 上以 55% 存储超过 Mem0。
   - **架构映射**：为“日常投喂/闲聊随时间自然变淡、高唤醒记忆或承诺形成慢衰减底限、矛盾事件覆盖合并”提供完整数学骨架。

9. **[In Prospect and Retrospect: Reflective Memory Management](https://arxiv.org/abs/2503.08026)**（Tan et al., 2025）
   - **核心命题**：将记忆更新拆成前瞻性反思（面向未来预期与未了事项）与回顾性反思（回看过去修正认知），大幅提升跨长会话的时间一致性。
   - **架构映射**：自然替代手写 `post` 字段的单一回填，使未了事项与预期落差直接驱动空闲期的自我反思。

### 4.3 无预设自主、并行认知控制器与睡眠计算

10. **[CoALA: Cognitive Architectures for Language Agents](https://ar5iv.labs.arxiv.org/html/2309.02427)**（Sumers et al., 2023/2024）
    - **核心命题**：把语言智能体抽象为“工作记忆 + 情景/语义/程序性长期记忆”，动作空间严格划分为**内部动作（检索/推理/学习改写记忆）**与**外部动作（环境工具/外部发言）**。
    - **架构映射**：确立自主周期的等价动作模型——星澜被唤醒后更新日记、写小脚本（`skills/`）、整理房间物件，与向用户发消息是完全平等的决策选项。

11. **[Proactive Conversational Agents with Inner Thoughts](https://arxiv.org/html/2501.00383v2)**（Liu et al., **CHI 2025**）
    - **核心命题**：在 MPC 多人聊天语料上，95% 发言属于自发抢话（self-selection），基于上下文预测下一发言者几乎等于随机猜测（GPT-4o 仅 0.121）；提出并行运行**直觉（System 1）+ 深思（System 2）的隐性念头流（Inner Thoughts）**，再按 **8 类内在表达动机**（相关性、信息缺口、预期影响、紧迫性、连贯性、原创性、社交平衡、对话动态）决定“吐出”还是“暂留脑内”。用户偏好实验中击败传统基线达 82%+。
    - **架构映射**：**“不设硬上限自发主动”的核心决策引擎**——用“隐性念头池 + 内在表达动机”取代定时群发脚本；没冲动就留在心里或自己记一笔，想开口才真正出声。

12. **[Project Sid / PIANO](https://ar5iv.labs.arxiv.org/html/2411.00114v1)**（Altera, 2024）
    - **核心命题**：多认知流并发时若无单一仲裁瓶颈，Agent 会言行分裂（嘴上说给工具、行动却去干别的）；PIANO 通过**单一认知控制器（Cognitive Controller）**汇总各模块读写后的共享状态并统一决策广播，同时引入**动作觉察（Action Awareness：对比预期输出与实际反馈）**消除单 Agent 幻觉循环。
    - **架构映射**：在自主自由运行中，不把“决定去哪说话”和“说话/改文件执行”拆给两个互不知情的模型调用，所有决策由同一主 Agent 经统一动作觉察后执行。

13. **[Sleep-time Compute](https://arxiv.org/html/2504.13171v1)**（Lin et al., Letta & UC Berkeley, 2025）
    - **核心命题**：在空闲期对已有状态/经历进行离线预推理重表征 `S(c) -> c'`，实测可将在线交互思考负载降低约 5× 并跨多轮摊薄，且越连贯可预期的语境收益越大。
    - **架构映射**：空闲心跳不等于“一定要找人聊天”，它更是低延迟、高连续性的**潜意识梳理与空间整理时段**。

### 4.4 文件系统栖居、痕协同与具身可供性

14. **[From Ants to Democracy](https://zenodo.org/records/18727349)**（2026） & **[Quine: POSIX as Process Habitat](https://www.nichele.eu/ALIFE-Agentic/2.Ke.pdf)**（ALIFE）
    - **核心命题**：多实例模型在共享 Windows 文件系统上无任何中央调度即自发从**痕协同（Stigmergy：通过在环境留下可被后续实例读取的物理痕迹间接协调）**演化到规范治理；Quine 将操作系统文件系统与进程本身视为物理世界基底而非玩具网格。
    - **架构映射**：外部投喂/互动的“非静默体感”在工程上就是**在 `D:\XingLan_Space` 写入物理痕迹**（信箱来信、桌面物件描述、事件时间线），星澜靠自己读写文件“亲眼看见”，而不依赖后台静默塞数字。

15. **[AffordHarness](https://arxiv.org/html/2612.07823)**（Yang et al., 2026） & **Gibson 可供性理论**
    - **核心命题**：具身动作应先锚定对象的**可供性（Affordances：能拿、能吃、能放、能拆、可过期状态）**与效果预测，由 Agent 自主选择交互方式。
    - **架构映射**：全面升级 `item_buff_plugin_draft.md`——道具与互动事件只定义物理特征与可供性集合，不写死情绪后果；星澜可通过工具主动吃掉、收进收藏盒、摆在桌面、或嫌苦搁着。

---

## 五、本地 AstrBot 4.30.2 运行时与现有 35 插件实测核验（不可忽视的现实约束）

本节全部结论均来自对本机实际运行代码、配置与数据库的直接检查，是方案落地的硬前提：

### 5.1 实机运行路径与核心补丁基线

- **真实运行时源码**：`C:\Users\23942\AppData\Roaming\uv\tools\astrbot\Lib\site-packages\astrbot\`（已打本地补丁 **C1–C19**，详见 [AstrBot_4.30.2_本地补丁总账.md](<D:/QQbot/docs/AstrBot_4.30.2_本地补丁总账.md>) 与 [Gemini思考链泄露根因与修复_20261209.md](<D:/QQbot/docs/Gemini思考链泄露根因与修复_20261209.md>)）。
- **模型配置实况**（[cmd_config.json](<D:/QQbot/astrbot/data/cmd_config.json>)）：
  - 主对话模型：`starryapi_gemini/gemini-4-hydrogen`（备选：`starryapi_glm/glm-5.3-flash`、`deepseek_source/deepseek-flash`）；
  - 功能模型（C2/C3 补丁）：`functional_provider_id = starryapi_minimax/MiniMax-M3.1-Flash`（备选 `xiaoyiapi_glm/glm-5.3-flash`、`deepseek_source/deepseek-flash`），可直接在插件内通过 `context.llm_generate` / `llm_generate_with_fallback` 复用，无需另配一套重型辅助模型池；
  - 9 个配置 Provider Source 的适配器类型全部为 `openai_chat_completion`。

### 5.2 重大实测发现 1：CoT 在本地实跑中的真实分布与钩子盲区

1. **`on_llm_response` 漏掉全部工具调用轮次的 CoT**：
   - 核对 [tool_loop_agent_runner.py:212-217](<D:/QQbot/_work/astrbot430_patched/core/agent/runners/tool_loop_agent_runner.py#L212-L217>) 与 [1428-1444](<D:/QQbot/_work/astrbot430_patched/core/agent/runners/tool_loop_agent_runner.py#L1428-L1444>)：`on_llm_response` **只在最终无工具调用的纯回复分支调用**。星澜调用文件工具、执行 Python 或调用 `keep_silent` 时的中间思考，均以 `ThinkPart(think=..., encrypted=...)`（[message.py:94-103](<D:/QQbot/_work/astrbot430_patched/core/agent/message.py#L94-L103>)）追加进 `run_context.messages`（[run_context.py:15](<D:/QQbot/_work/astrbot430_patched/core/agent/run_context.py#L15>)），**不触发 `on_llm_response`**。
   - 且本机 `astrbot_plugin_suanle_bushuo` 在 `on_llm_response(priority=90)` 与 `on_agent_done(priority=90)`（[main.py:530,545,736](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_suanle_bushuo/main.py#L545>)）会清空 `resp.reasoning_content = ""`；因 `star_handler.py:26` 按 `-priority` 降序执行（数值大先跑），`priority < 90` 均会在 `resp` 被清空后才运行。而 `ThinkPart` 在此之前的第 212 行已写入 `run_context.messages`。因此**主提取钩子必须设在 `on_agent_done`，且以 `run_context.messages` 中的 `ThinkPart.think` 为主数据源**（同时兼容 `response is None` 的异常/取消退出，过滤仅含 `encrypted` 密文签名而 `think` 为空的块）。
2. **实库 `data_v4.db` 验证：`ThinkPart.think` 实际为低频间歇可用（约 7% 明文），不可假定每轮必有**：
   - 复核对 `D:\QQbot\astrbot\data\data_v4.db`（只读查询）近 500 条 `conversation_events` 及最新 100 条 `assistant` 消息抽样核验：
     - 近 500 条事件含 433 条 `message.appended`，仅 4 条含 `type="think"`；近 30 条窗口曾出现 `0/30`，而在最新 100 条 `assistant` 回复窗口中实测 **`non_empty_think = 7`（`gemini-4-hydrogen` 6 条、`glm-5.3-flash` 1 条，`enc_only = 0`）**，均以明文 `{"type": "think", "think": "...", "encrypted": null}` 形式落盘（并非 `reasoning_content` 顶层键，前期若仅按 `reasoning_content` 或窄时间窗抽样易低估）。
   - 同时对照 `D:\QQbot\astrbot\data\logs\astrbot.log` 与 [Gemini思考链泄露根因与修复_20261209.md](<D:/QQbot/docs/Gemini思考链泄露根因与修复_20261209.md>)：约 93% 常规轮次上游 `starryapi` 网关不返回结构化思考块，偶发将英文思考摘要混入 `content` 并在 `tool_loop_agent_runner.py:1430` 被本地补丁 **C19**（`strip_thought_leak`）原地覆盖剥除——**纯插件在不修改核心的前提下无法读取 C19 已剥离的摘要**。
   - **对设计的硬性修正**：
     - **轨 A（主证据）**：在 `on_agent_done` 读取 `run_context.messages` 中所有非空 `ThinkPart.think`（跳过仅有 `encrypted` 签名的密文块）及尚未被清空时的 `response.reasoning_content`；
     - **轨 B（C19 剥离摘要）**：需要修改核心才能旁路透传，**不纳入纯插件初版范围**（标记 `leaked_summary=unavailable`）；
     - **轨 C（兜底评估）**：占 ~93% 的无 CoT 轮次，平滑降级为“触发消息 + 上下文窗口 + 实际回复/沉默选择 + 工具动作”的隐式评估推断，并在 digest 中显式标记 `evidence_mode: cot | overt_appraisal`。

### 5.3 重大实测发现 2：自由自主唤醒的唯一正确运行时入口与隔离边界

- 核对 [internal.py:79](<D:/QQbot/_work/astrbot430_patched/core/pipeline/process_stage/method/agent_sub_stages/internal.py#L79>)、[message_tools.py:247-263,390](<D:/QQbot/_work/astrbot430_patched/core/astr_agent_runtime/tools/message_tools.py#L247-L263>) 与 [core/star/context.py:884](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/star/context.py#L884>)：
  - `wake_main_agent`（位于 [core/agent_wakeup.py:17](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/agent_wakeup.py#L17>)）以 `source="plugin"` 唤醒时，`emit_output = True`；只有 **`source="background_task"`**（或 `"cron"`）时 `emit_output = False`（默认静默工作不发消息），且 `AgentWakeupEvent.__init__` 硬编码 `enable_streaming=False`（自主回合不走流式），同时允许调用 `send_message_to_user` 向任意目标会话发话。
  - **关键跨窗发送事实**：`SendMessageToUserTool` 底层直接调用 `context.send_message(target_session, message_chain)`（`platform.send_by_session`），**完全绕过 AstrBot 入站/装饰管线（即不经过 `quiet_hours`、`attention_gate`、`reply_budget`、`smart_reply_tag`）**。因此自主外发必须自建轻量安全护栏（冷却/防洪峰/目标时段感知）。
  - **历史隔离与防抢锁实测**：
    - `runtime.py:242` 要求 `agent_session` 指向的 `Conversation` 必须事先存在且 `conversation.umo == umo`；
    - 而 `conversation_mgr.py:279-314` 的 `new_conversation()` 会把 `sel_conv_id` 切走（劫持管理员当前对话）！必须直接调用 `manager.db.create_conversation(...)` 建一条专用的 `autonomous_cid`（不动 `sel_conv_id`），再通过 `AgentSessionRef("astrbot", autonomous_cid)` 传入 `wake_main_agent(umo=管理员UMO, role="admin", source="background_task")`——既能享受 C14 的 `D:\XingLan_Space` 根目录主权与 `quiet_hours._is_admin` 豁免，又彻底隔离管理员私聊历史。
    - 同时因 `session.py:70,116` 仍会对 `self.umo` 加主会话执行锁并短暂写入 `_active_main[umo]`，自主回合需采用**空闲优先 + 短步数上限 + `stop_signal` 让路机制**，避免阻塞管理员即时私聊。
- 现有插件对 `AgentWakeupEvent` 的真实联动：
  - [livingmemory/core/astrbot_compat.py:111](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_livingmemory/core/astrbot_compat.py#L111>) 与 [livingarchive/main.py:245](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_livingarchive/main.py#L245>) 在**写入侧（`conversation_manager.py:151` / `memory_reflection.py:265`）**会跳过 `event_kind == "agent_wakeup"`；但 `livingmemory` 的**召回侧 `handle_memory_recall`（`memory_recall.py:103`）并未跳过**，只是它按事件当前 `umo`（管理员私聊）做召回。因此当星澜在自主回合打算联系其他群或群友时，仍需插件主动提供只读跨对象背景摘要（`sqlite3 mode=ro` 查 `livingmemory.db` + `人.json`）；
  - [quiet_hours/main.py:1369-1375,1660,1697](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_quiet_hours/main.py#L1369-L1375>) 会对非管理员按 `is_at_or_wake_command` 拦截，但对 `self._is_admin(event)` 显式放行；
  - [attention_gate/send_gate/request_kind.py:84](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_attention_gate/send_gate/request_kind.py#L84>) 识别 `_send_gate_internal=True` 为 `INTERNAL` 请求：自主 `AgentWakeupEvent` 构造时附带 `_send_gate_internal=True` 即可避免被 `send_gate` 误归类为 `CHAT_PRIVATE` 外部来信而进入窗口等待。

### 5.4 重大实测发现 3：空间、工具与 35 个已装插件的共存格局

- **原生工作区与技能底座已就绪**：
  - [workspace.py:65-95](<D:/QQbot/_work/astrbot430_patched/core/workspace.py#L65-L95>)（C14）：管理员私聊 `2394211873` 映射至 `D:\XingLan_Space` 根；群聊映射至 `member_workspace/groups/<gid>`；非管理员私聊映射至 `member_workspace/private/<uid>`；
  - [main_agent/workspace.py:40](<D:/QQbot/_work/astrbot430_patched/core/astr_agent_runtime/main_agent/workspace.py#L40>)：原生自动读取 `<workspace>/EXTRA_PROMPT.md` 注入系统提示；
  - [skill_manager.py:460](<D:/QQbot/_work/astrbot430_patched/core/skills/skill_manager.py#L460>)：原生自动扫描 `<workspace>/skills/<name>/SKILL.md` 作为会话级技能；
  - [cmd_config.json](<D:/QQbot/astrbot/data/cmd_config.json>) 已开启 `computer_use_runtime = "local"`（Windows AppContainer + C15 配额），管理员下具备 `host` + `execution` + `network`，普通成员受限于 `workspace` 沙箱与 `20 次/分` 配额。
- **本机 34 个已装插件（33 个 `astrbot_plugin_*` + `meme_manager`，目录另含 `data/`）的钩子占位与冲突红线**：
  1. **绝不直接改 `req.system_prompt`**：[AstrNa/dynamic_system_prompt.py:98,222](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_AstrNa/astrna/modules/dynamic_system_prompt.py#L98>) 会包装其他插件的 `on_llm_request` 并把动态 `system_prompt` 增量迁走；本机 `livingmemory`、`lm_scope`、`context_aware`、`reply_budget`、`smart_reply_tag` 等 **14 个插件**已形成事实共识——统一向 `req.extra_user_content_parts` 追加 `TextPart(...).mark_as_temp()`（[message.py:68](<D:/QQbot/_work/astrbot430_patched/core/agent/message.py#L68>)），不写数据库历史、不击穿前缀缓存。
  2. **优先级避让区间**：`-10` 已被 `context_aware`（[main.py:3639](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_context_aware/main.py#L3639>)）和 `lm_scope` 双占；`90000` / `100000` / `900000` 已被 `smart_reply_tag`、`reasoning_guard`、`attention_gate` 占用；`reply_budget` 在 `-100000`（[main.py:415](<D:/QQbot/astrbot/data/plugins/astrbot_plugin_reply_budget/main.py#L415>)）。新插件注入优先级应选在 **`5000`** 左右（晚于硬门控和清洗插件、早于 `AstrNa(1000)` 和后置预算/记忆桥），并参考 `lm_scope` 在注入前清理自身旧标记防重复。
  3. **职责正交不抢活**：
     - 事实与对话摘要检索交给 `livingmemory` + `livingarchive`（本插件如需查阅，只走 `mode=ro` 只读连接）；
     - 发言权与沉默工具已有 `attention_gate`、`reply_budget` 与 `suanle_bushuo`（`keep_silent`）；
     - 戳一戳响应已有 `poke_to_llm`；
     - 表情包与语音表达已有 `meme_manager`（5.5.1）与 `voice_reply`（1.8.1）；
     - 新插件定位非常纯粹：**内生情感状态机与动力学引擎 + 真实空间事件/可供性层 + 无硬上限自主内生循环**。

---

## 六、进入第二阶段（架构设计）的多源融合基准表

| 子系统 | 学术理论与文献依据 | 开源项目借鉴来源 | 本地材料与运行时耦合点 |
|---|---|---|---|
| **情感萃取与评估引擎** | AppraiSal（显著维度提取）、HitEmotion（ToM 三层归因）、EmoOmni（E-CoT 策略桥接）、Gandhi/Tak（纠偏高宜人性偏差） | `dsh-fakemood`（轮末采样、分离自身情绪与用户需求）、`Castorice`（去固定模板涌现） | `on_agent_done` 读 `run_context.messages` 的 `ThinkPart.think` + `overt_appraisal` 双轨；复用 C2/C3 `functional_provider_id`（加启动自检与插件配置回退）；继承自转“多角度不叠均值、出处锚定” |
| **情感动力学与内生记忆** | Explicit State Dynamics（一阶 EMA + 二阶动量滞回）、AFT（MoodField + 情绪一致召回 + APE 再巩固）、FadeMem（双层遗忘 + 冲突消解）、Caria & Pezzulo（异稳态防正反馈失控） | `emotional-memory`（五层模型与可复用接口）、`memory_companion`（`emotional_debt` 慢半衰期与四档 `mention_policy`） | 保留自转 `post` 预测落差与 `刻痕` 来源防投毒；保留 `人.json` 作客观物证；与 `livingmemory` 正交分工 |
| **虚拟生活空间与互动协议** | Stigmergy（*From Ants to Democracy* 环境痕协同）、Quine（POSIX 即物理栖居）、Gibson/AffordHarness（可供性而非写死效果） | `MOOLLM`（Semantic Mipmap `GLANCE` + 房间/物件原型）、`OpenClaw` / `Hermes`（工作区契约 + 技能自演化）、`Concordia`（GM 环境因果结算与 Actor 决策分离） | 落在 `D:\XingLan_Space` 根，复用 AstrBot 原生 `EXTRA_PROMPT.md` 与 `<workspace>/skills/`；改造 `item_buff_plugin_draft.md` 并新增自然语言动作/投喂解析通道 |
| **无硬上限自主引擎** | Inner Thoughts（CHI 2025 隐性念头池 + 8 维动机）、PIANO（单认知控制器 + 动作觉察）、CoALA（内部动作 vs 外部动作等价）、Sleep-time Compute（空闲离线重表征） | `Castorice`（无预设清单自由时间）、`Letta`（后台睡眠整理） | `wake_main_agent(..., source="background_task", agent_session=...)` 配合独立自主 `Conversation` + `send_message_to_user`；自发选择说话对象、时机或纯空间内省 |

### 第二阶段需同步建立的可验证指标（证据闭环）

1. **CoT 可得率与降级分布**：生产环境记录 `evidence_mode`（`cot` / `overt_appraisal`）占比，验证实际 `ThinkPart.think` 命中率与降级评估质量。
2. **缓存安全验证**：通过已安装的 `astrbot_plugin_cache_diag` 检查新插件启用前后公共前缀长度（`common_prefix`）与 `cached_tokens` 命中率是否保持不变。
3. **非静默体感与自然语言解析**：验证普通对话中的投喂/动作描述在冷却/防误触门控下能准确沉淀为空间物理痕迹，并在后续轮次与自主回合被星澜主动感知。
4. **异稳态稳定性**：多轮连续压力互动及无人干预连续运行中，情感与自发频率既能产生真实延续与记忆回响，又不陷入单一情绪锁死或高频刷屏。

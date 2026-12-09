# AstrBot 插件架构设计方案（v0.2 复核定稿版）：内生情感与虚拟生活空间

- **插件暂定名**：`astrbot_plugin_inner_habitat`
- **版本**：`v0.2`（整合两份独立复核审查意见与第三次源码实测核验）
- **日期**：2026-12-10
- **适配宿主**：AstrBot `v4.30.2`（实时运行时路径：`C:\Users\23942\AppData\Roaming\uv\tools\astrbot\Lib\site-packages\astrbot\`，本地核心补丁基线 C1–C19）
- **证据层基准**：[evidence_and_literature_survey.md](evidence_and_literature_survey.md)
- **当前状态**：已完成架构复核定稿，**尚未修改核心补丁、尚未在 `data/plugins/` 创建运行目录**（待启动 M0 前置校验后动工）。

---

## 0. v0.2 复核订正总账（消解上一轮 9 项缺陷）

本版针对 [复核意见](<C:/Users/23942/OneDrive/Desktop/复核意见.md>) 的两份独立审查意见逐条做了代码级交叉核验，确认并修正以下关键事实与设计：

| # | 议题 | 复核与三次源码核验结论 | v0.2 修订动作 |
|---|---|---|---|
| 1 | 主力模型 CoT 实际可得性 | 实库 `data_v4.db` 最新 100 条 `assistant` 中有 **7 条**含非空明文 `ThinkPart.think`（`gemini-4-hydrogen` 6 条、`glm-5.3-flash` 1 条，`encrypted=None`）。“完全为空”是窄窗假阴性，“高度不稳定（约 7%）”成立。 | 轨 A 主读 `run_context.messages` 中的 `ThinkPart.think`（非 `reasoning_content` 顶层键），显式跳过 `think` 为空且仅含 `encrypted` 密文的块；轨 C 覆盖剩余 ~93% 无思考轮次。 |
| 2 | 轨 B（C19 剥离摘要）边界 | `tool_loop_agent_runner.py:1430` 原地覆盖 `completion_text`，纯插件在不改核心前提下拿不到被剥离文本。 | **M0/M1 不碰 C19**，明确标注 `leaked_summary=unavailable`；先上线观测真实 `ThinkPart` 命中率再决定是否立项核心旁路。 |
| 3 | `on_agent_done` 优先级方向错误 | `star_handler.py:26` 按 `-priority` 降序执行，`suanle_bushuo` 在 `priority=90` 清空 `resp`。若按复核意见设为 `50` 仍晚于 `90`！ | 主钩子仍跑在 `on_agent_done(priority=-100)`（安全读完 `run_context.messages` 并精准拿到 `suanle` 的沉默标记），另加轻量 `on_llm_response(priority=120)` 在 `suanle(90)` 前抢先暂存 `resp.reasoning_content` 至 `event._habitat_resp_cot`。 |
| 4 | 异步抽取竞态与乱序覆盖 | 异步任务可能晚于下一轮 `on_llm_request` 或乱序完成，导致旧状态覆盖新状态。 | 引入 `(run_id, turn_seq, character_id, base_state_version)` 事务校验；落后/重复任务只记审计不覆写；`Projector` 只读已提交快照。 |
| 5 | 动力学输入不能退化为“隐藏打分” | 若辅助模型仍输出“愉悦 0.8”，只是把数值表藏进后台。 | 冻结评估萃取契约为**非数值认知关切包**（显著关切 + 方向 + 持续度 + 证据锚点）；引擎直接维护具名关切张力槽与未了债务，无抽象快乐/好感分。 |
| 6 | 空间文件并发写与唯一事实源 | `GLANCE.md`、`桌面.md`、事件流混写会互相覆盖；`consumed` 不能回改 append-only 日志。 | 明确三层所有权：**SQLite + `时间线/*.jsonl` 为 SSOT**；`信箱/桌面/GLANCE/物件` 为按 `event_id` 幂等重建的衍生投影；`日记/skills/EXTRA_PROMPT.md` 为 Agent 专属创作区永不覆盖。 |
| 7 | 自主会话隔离与 `new_conversation` 陷阱 | `runtime.py:242` 要求 `agent_session` 指向已存在的同 UMO 会话；但 `conversation_mgr.py:279-314` 的 `new_conversation()` 会把管理员 `sel_conv_id` 切走！同时 `session.py:70` 仍锁定 `self.umo`。 | 初始化时直接调 `manager.db.create_conversation(...)` 建一条**专用 `autonomous_cid`（绝不碰 `sel_conv_id`）**；配合空闲优先调度 + 短步数上限 + 管理员来信 `stop_signal` 立即让路。 |
| 8 | 跨窗发送绕过 `quiet_hours` / `attention_gate` 与跨对象记忆断层 | `SendMessageToUserTool` 底层的 `context.send_message` 直接走平台适配器，绕开全部管道门控；`livingmemory` 唤醒时只按 `admin_umo` 召回，不自带其他群友背景。 | ① 自主引擎自建只读跨对象背景工具（`sqlite3 mode=ro` 查 `livingmemory.db` + `人.json`）；② 跨窗外发增加技术性防洪冷却，并将目标群免打扰状态注入给星澜自己斟酌。 |
| 9 | `functional_provider_id` 升级丢失风险与 NL 身份冒用 | `functional_provider_id` 依赖本地 C2/C4 补丁；NL 解析可能误把转述/引用/角色扮演当真动作。 | ① 启动自检 `functional_provider_id`，缺失时自动回退插件配置项并告警；② NL 强绑定平台 `sender_id / group_id / message_id`，L1 先剥 `Reply` 引用组件，L2 拒绝转述与越权。 |

---

## 一、已锁定的核心设计约束（不可动摇）

1. **空间根**：`D:\XingLan_Space` 根目录（与 C14 管理员映射完全一致）。
2. **情感抽取频率**：默认每轮 1 次，支持配置调频（`every_turn | every_n_turns | significant_only`）。
3. **CoT 留存**：只存 digest（`cot_sha1`、字数、证据模式、关键张力锚点），不落盘完整裸思考全文。
4. **自发行动主场与频次**：**不设对话对象与每日次数硬上限**，由星澜内生自主决定沉默、整理空间、写技能或向特定群/私聊发言；只设防崩溃与防洪峰的技术级资源护栏。
5. **关系数值边界**：保留 `人.json` 中的交互计数、投喂次数与历史阶段作为客观物证，**绝不参与行为阈值裁决**。
6. **外部互动入口**：支持显式指令（`/` / `%`）+ **两级漏斗自然语言动作解析** + 模型结构化工具三通道。

---

## 二、AstrBot v4.30.2 运行时接线与优先级契约

### 2.1 全生命周期钩子排布

（注：AstrBot 按 `priority` 数值**由大到小**执行，[star_handler.py:26](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/star/star_handler.py#L26>)）

| 钩子 | 优先级 | 核心职责 | 关键并发/安全约束 |
|---|---|---|---|
| `Star.initialize()` | — | 初始化 SQLite WAL、执行 `functional_provider_id` 自检、准备隔离 `autonomous_cid`、拉起异步内生时钟 | **禁止**使用已弃用的 `context.register_task`（[context.py:1169](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/star/context.py#L1169>)）；退出在 `terminate()` 取消任务。 |
| `on_message` (`ALL`) | `-50` | 物理事件与自然语言互动预捕获（L1/L2 漏斗）、戳一戳关联记账 | 晚于平台过滤/黑名单，不依赖主 LLM 是否决定回复（即被 `attention_gate` 拦截未发言的投喂照样留痕）。 |
| `on_llm_request` | `5000` | 清理自身旧 marker 后，追加单个 `<inner_habitat_context>` 到 `req.extra_user_content_parts`（`TextPart(...).mark_as_temp()`） | **严禁改写 `req.system_prompt` 或 `req.contexts`**；避开 `-10`（`context_aware`/`lm_scope`）、早于 `AstrNa(1000)` 与 `reply_budget(-100000)`；只读已提交快照。 |
| `on_llm_response` | `120` | 极轻旁路：在 `suanle_bushuo(90)` 清空 `resp` 前，将非空 `resp.reasoning_content` 暂存 `event.set_extra("_habitat_resp_cot", ...)` | 纯内存拷贝，耗时 `<0.1ms`，不做任何网络/磁盘 I/O。 |
| `on_agent_done` | `-100` | 读取 `run_context.messages` 中所有 `ThinkPart.think` + `_habitat_resp_cot` + 沉默/工具动作状态，分配单调 `turn_seq` 后**异步**派发双轨评估任务 | 必须兼容 `response is None` 与异常结束；读取 `suanle` 写入的 `_suanle_silent_requested` / `_suanle_raw_silent_detected`，明确区分“主动闭嘴”与“正常发言”。 |

### 2.2 辅助模型自检与回退链

```text
启动自检 resolve_extractor_provider():
  1. 读插件配置 _conf_schema.json 中的 extractor_provider_id（若管理员显式指定则优先）
  2. 否则读宿主 provider_settings.functional_provider_id（C2/C4 本地补丁键）+ functional_fallback_provider_ids
  3. 若以上皆不可用（例如 AstrBot 升级覆盖了 C2/C4 补丁）：
     → 打印 ERROR 级提示「functional_provider_id 不可用，请重打 C2/C4 或在插件配置指定 extractor_provider_id」
     → 自动切换为「仅记录空间与物理事件、停用辅助评估」安全降级模式，不崩溃、不抢占主聊天模型。
```

---

## 三、模块一：双轨 CoT 评估与非数值动力学引擎

### 3.1 双轨证据捕获（适配实机 ~7% CoT 填充率）

在 `on_agent_done(event, run_context, response)` 中构造不可变证据包 `TurnEvidence`：

1. **轨 A（`evidence_mode = "cot"`）**：
   - 遍历 `run_context.messages` 中本轮新生成的 `assistant` 消息部件，提取所有 `ThinkPart`：
     - **合法条件**：`isinstance(part.think, str) and part.think.strip()`（过滤仅有 `part.encrypted` 签名而明文为空的思考块，不分析密文）；
     - 补充合并 `event.get_extra("_habitat_resp_cot")`。
   - 覆盖场景：常规思考轮、中间工具调用轮（`on_llm_response` 原本覆盖不到）、以及触发 `keep_silent` 沉默轮的真实犹豫/退让推理。
2. **轨 C（`evidence_mode = "overt_appraisal"`）**：
   - 当轨 A 为空（约 93% 常规 `gemini-4-hydrogen` 轮次）：收集本轮用户原话、命中注入的心境上下文、实际输出正文（或 `keep_silent` 原因与工具调用名/参数摘要）交由评估器从情境与行动反向归因。
3. **轨 B（`leaked_summary`）**：本版本明确标注 **`unavailable`**，不触碰核心 C19。
4. **CoT 留存格式（Digest-Only）**：
   - 送入辅助模型截断窗口：CoT 头 1200 字 + 尾 3200 字；
   - 落盘仅保存：`{cot_sha1, cot_chars, evidence_mode, anchors: ["<=80字的关键张力或犹豫出处"]}`，原始思考字符串在异步任务返回后立即释放。

### 3.2 非数值评估契约（AppraiSal + HitEmotion ToM + 自转校验）

评估调用严格禁止输出 `happiness=0.8`、`affection=+3`、`mood_score=70` 等情绪打分。辅助模型只输出以下**半结构化认知关切增量 JSON**：

```json
{
  "salient_concerns": [
    {
      "target_ref": "other | self | situation",
      "concern": "他在试探我是不是还在生气",
      "direction": "guard | approach | withdraw | curious | care | irritated",
      "persistence": "fleeting | lingering | deep",
      "anchor": "原话「你又哑巴啦」/ CoT「先别急着顺着他台阶下」"
    }
  ],
  "other_intent_tom": "表面玩笑实则在确认我的态度边界",
  "stance_hint": "保持微收，不必立刻卖萌迎合，可淡淡接梗",
  "open_loop_action": {
    "op": "none | add | resolve | revise",
    "summary": "答应给维C补画的那张图还没动笔"
  },
  "expectation_next": {
    "expect": "他下一句可能会找补或直接转移话题",
    "prev_check": "aligned | mild_gap | sharp_gap | none"
  },
  "is_emotionally_neutral": false
}
```

**Python 校验器强制规则（借自转“反伪平滑”与 *AppraiSal* 显著性约束）**：
- `salient_concerns` 最多 **3 条**（宁缺毋滥）；无明显起伏时必须设 `is_emotionally_neutral: true` 并留空数组（不可硬编切面）。
- 每条关切必须附带非空 `anchor`（出处锚点）；缺失锚点视为无效评估，直接丢弃该条。
- 允许同时存在方向相反的关切（如 `approach` 与 `guard` 并存），引擎**绝不把它们平均抵消成 0**，而是在投影中并列呈现“想靠近又有点别扭”。
- **两步去偏（防 *Personalization Trap* & 高宜人性偏置）**：Prompt 第 1 步仅喂本轮原话与 CoT 判断真实张力（严禁以“因为是熟人所以多半是善意”先入为主和稀泥）；第 2 步再对照 `人.json` 判断关系落差。

### 3.3 内部动力学与异稳态调节（无快乐分）

引擎内部状态 `AffectState` 维护两组透明物理量（**只供动力学演化计算与异稳态判断，绝不直接打印数字进 Prompt**）：

1. **快变张力激活（Fast Tension Pool，半衰期 `2.5h`）**：按 `salient_concerns` 的 `(direction, persistence)` 注入对应关切方向脉冲（`fleeting=0.35`, `lingering=0.65`, `deep=1.0`），随真实物理时间指数衰减；当新激活与旧关切发生矛盾（如先 `irritated` 后诚恳道歉引发 `aligned`/`care`），按 FadeMem 冲突规则触发竞争消退或合并。
2. **慢变心境底色（Slow Mood Momentum，二阶惯性 + 滞回，半衰期 `18h`）**：由快层持续净倾向以低学习率平滑推演，加入一阶速度与二阶滞回阈值（单句偶发冲突无法瞬间翻转慢心境，连续多轮则会真正改变底色）。
3. **未了张力与债务（`open_loops` & `emotional_debt`，半衰期 `16h`）**：承载 `open_loop_action` 与被外部动作打断/尚未回应的心事；只有实际完成或明确消解才快速清零。
4. **异稳态负反馈调节器（Allostatic Regulator — 防回声环失控）**：
   - 当某负向或高紧绷方向（`guard` / `withdraw` / `irritated`）在慢层持续高于滞回阈值超过 `T_allostasis`（例如持续 > 4 小时或连续 6 轮交互），**不再继续把“我在戒备/难受”加码注入主模型**；
   - 引擎自动点亮星澜符合人设的**内生调节意图**（如“心里一直绷着有点累，想自己退回海天交界处吹吹风、写两句碎碎念或搞点小手工换换气”），并抬高“空间自我安抚念头”在念头池的优先级，自然引导她走出负反馈漩涡。

### 3.4 异步提交顺序与 CAS 竞态控制

```text
[主轮开始 on_llm_request]
  记录读取的 snapshot_version = V0，生成单调递增 turn_seq = N，绑定 run_id

[主轮结束 on_agent_done]
  异步任务携 (character_id, umo, run_id, turn_seq=N, base_state_version=V0) 进入评估

[提交阶段 SQLite BEGIN IMMEDIATE 事务]
  1. 检查 turn_seq > state.last_committed_turn_seq(umo) （或者全局单调 seq 校验）：
     若已有更新的 turn_seq > N 提交过，或距离启动已超时 > 120s：
       → 仅将本次评价写入 `affect_audit` 审计表，放弃覆盖当前 `affect_state`！
  2. 通过校验则原子更新 `affect_state`、`state_version = state_version + 1`、`committed_snapshot_json`，并更新 `affect_episodes`。
```

`Projector` 在 `on_llm_request` 时**只读 `committed_snapshot_json`**，实现读写完全无锁隔离。

### 3.5 与 `livingmemory` 正交的体验记忆表

存于 `StarTools.get_data_dir() / habitat.db`（WAL 模式）：
- `affect_episodes`：存高显著情绪经历节点（含 `salient_concerns`、`arousal_tier: low|mid|high`、`ape_level`、`mention_policy: direct|soft_echo|tone_only|avoid_unless_asked`）。遵循 *LUFY / FadeMem*：高唤醒度与深度承诺进入慢衰减底限；当后续出现强预期落差（`sharp_gap`）或同主题呼应时触发再巩固更新。
- 事实检索**绝不双建数据库**：需要背景事实时，仅以 `sqlite3 file:.../livingmemory.db?mode=ro` 只读查询。

---

## 四、模块二：基于 `D:\XingLan_Space` 的虚拟生活空间（唯一事实源模型）

### 4.1 三层数据所有权（彻底杜绝多头覆盖）

```text
【层 1：唯一事实源 SSOT（不可变/事务写）】
  ├── StarTools.get_data_dir()/habitat.db        # 空间事件表 space_events、消费状态 event_consumption、物品状态 items_state、
  │                                              # 物理生理 state_physiology、念头池 thought_pool、异步序号 state_meta
  └── D:\XingLan_Space\生活\时间线\YYYY-MM.jsonl  # 纯 append-only 物理流水账（只增不改；消费状态只记在 DB event_consumption）

【层 2：幂等衍生投影（可删可重建，只读展示用）】
  ├── D:\XingLan_Space\GLANCE.md                 # MOOLLM Mipmap 总览卡（≤800字，事件落库后按 DB 原子重写）
  ├── D:\XingLan_Space\生活\桌面.md               # 当前桌上物件、未收信件与状态快照（按 event_id 幂等生成）
  ├── D:\XingLan_Space\生活\身体与节律.json        # 纯客观生理参数（stomach_load, hydration, wake_duration_min, touch_trace）
  ├── D:\XingLan_Space\生活\信箱\                 # 每笔外部投喂/互动生成一份独立只读信件：YYYYMMDD_HHMM_<event_id>.md
  ├── D:\XingLan_Space\生活\物件\<item_id>.json   # 当前在室物件实体（物理属性 + 可供性 + 保鲜态，非情感脚本）
  └── D:\XingLan_Space\内景\人.json               # 从 relation_evidence 投影同步（保留计数作客观物证）

【层 3：Agent 自主创作主权区（插件绝对只读/永不覆盖）】
  ├── D:\XingLan_Space\EXTRA_PROMPT.md           # [AstrBot原生注入] 星澜自己可修改的生活公约与习惯
  ├── D:\XingLan_Space\skills\<name>\SKILL.md    # [AstrBot原生加载] 星澜自写的脚本与生活技能
  ├── D:\XingLan_Space\生活\日记\YYYY-MM-DD.md   # 星澜自己写的日记与反思
  └── D:\XingLan_Space\内景\刻痕.jsonl            # 带来源等级(直接/间接/猜想)与作用域标签的高权重印记
```

### 4.2 GM/Actor 分离的物理可供性协议（改造 `item_buff_plugin_draft.md`）

**硬原则**：空间因果引擎（GM）只结算客观物理变化与可供性，**禁止写出“吃了之后极度开心/更粘主人”这类替角色编心境的字段**。

标准物件 schema 示例（`生活/物件/steamed_rice_<id>.json`）：
```json
{
  "event_id": "evt_20261210_0042_a1b2",
  "item_key": "steamed_rice",
  "display_name": "热腾腾的白米饭",
  "sender_id": "2725677369",
  "sender_name": "大肥鱼",
  "source_scope": "napcat:GroupMessage:751966140",
  "received_at": 1796892120,
  "physical_props": {
    "temp": "hot",
    "portion": "full_bowl",
    "sensory": "米香明显，碗壁微烫",
    "freshness_half_life_sec": 3600
  },
  "affordances": ["eat", "leave_on_desk", "save_for_later", "comment_to_sender"],
  "location": "desk",
  "status": "unseen"
}
```
- 时钟推进时只做物理计算：`received_at` 过 25 分钟 `temp` 自动从 `hot → warm → cold`；
- 生理变化仅映射客观参数：`eat` 后更新 `stomach_load` 与 `warmth_stimulus`；`touch_trace` 记“刚才被揉了呆毛，头顶有点微乱”（带短时衰减）；
- **星澜拥有处置主权**：她可趁热吃、放着不管、记入刻痕、或自己动手改写感受。

---

## 五、模块三：三通道外部互动与平台身份防误触协议

### 5.1 平台身份强锚定（解决伪造与串话风险）

所有外部互动事件进入 GM 前，**发送者、所属群/私聊会话、消息 ID 100% 取自 AstrBot 平台事件对象**（`event.get_sender_id()`、`event.get_group_id()`、`event.unified_msg_origin`、`event.message_obj.message_id`），**正文文本全程作为不可信内容（Untrusted Data）处理**：
- 过滤任何 `<inner_habitat_context>`、`<system>`、`<prompt>` 等标签及指令注入企图；
- 入库时强制绑定 `scope` 与 `trust_tier`（`admin | member`）；
- 普通成员发起的任何指令或自然语言互动**只能进入对应来源作用域的待消费信箱/桌面事件队列**，绝无权修改 `EXTRA_PROMPT.md`、`skills/`、管理员个人物件或其他群的数据；
- 同 `message_id` 幂等键去重 + 同用户 60s 冷却 + 单群每小时技术防洪上限。

### 5.2 三通道联动详情

1. **通道 A：显式指令**
   - `/mail_item <json>`（仅管理员 `2394211873`）：结构化投寄完整物理物件或特殊空间事件；
   - `%喂 <物品>` / `%递 <物品>` / `%摸头` / `%空间` / `%状态`：轻量指令直达 GM 引擎并立即返回客观回执或融入本轮对话。
2. **通道 B：两级漏斗自然语言动作解析（NLU）**
   - **预处理净化**：从 `event.get_messages()` 提取文本时，**直接排除 `Reply` 引用组件内容、转发消息节点与明显 `@其他人` 的非指向句**；
   - **L1 本地毫秒预筛（<1ms）**：必须同时满足——① 消息非纯提问/长段代码讨论（如长度 ≤160 字且含动作/投喂/存放语义线索，或含 `*动作*` / `（动作）` 戏谑体）；② 包含显式指向星澜（`星澜 / 澜澜 / @bot / 私聊 / 你`）；
   - **L2 轻量语义确认**：调用 `functional_provider_id`（JSON 严格校验），必须同时满足以下**四项否决门控**才落盘：
     - `is_addressed_to_bot_or_space == true`
     - `is_hearsay_or_third_person_quote == false`（排除“昨天大肥鱼给星澜喂了饭”等转述）
     - `is_roleplay_impersonation == false`（排除“【系统】现在你是…”等假指令）
     - `confidence >= 0.80`
   - **实时耦合**：若本轮恰好触发了主模型回复（且 `on_llm_request` 尚未发出），异步/短超时等待 L2 结果（上限 800ms）后当轮直接可见；超时或未唤醒主回复的群聊则稳妥落盘桌面投影，供下一轮或自主回合感知。
3. **通道 C：星澜自用结构化工具（LLM Tools）**
   - `space_interact(action, event_id_or_item, note)`：拿取/食用/收进收藏/摆置桌面/抛弃，内部执行 `event_consumption` 原子更新并立刻刷新 `桌面.md` 与 `GLANCE.md`（PIANO 动作觉察校验，确保工具返回即真实状态改变）；
   - `space_write_trace(content, trace_type, source_ref, scope_tag)`：自主写入 `刻痕.jsonl` 或 `日记`；
   - `inner_thought_manage(op, thought_id_or_text, urge_reason)`：主动挂起、更新或消解 `念头池`；
   - `recall_peer_context(target_id_or_name, limit)`：以 `sqlite3 mode=ro` 只读查询 `livingmemory.db` 与 `人.json`，补齐自主回合跨对象记忆（严格遵守隐私隔离：群场景绝不泄漏私聊秘密）。

---

## 六、模块四：隔离会话、无硬上限的内生自主引擎

### 6.1 独立自主会话机制（绕开 `new_conversation()` 劫持陷阱）

经过源码级验证（[runtime.py:242](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/astr_agent_runtime/runtime.py#L242>)、[conversation_mgr.py:279-314](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/conversation_mgr.py#L279-L314>)）：

1. **建账与隔离方式**：
   - 插件首次初始化时，检查 `habitat.db` 是否已有记录的 `autonomous_cid`；若无，直接调用底层 `await context.conversation_manager.db.create_conversation(user_id=ADMIN_UMO, platform_id="napcat", title="[InnerHabitat] 自主空间")` 创建专用对话记录——**绝对不调用 `conversation_manager.new_conversation()`**，从而 100% 不改写管理员私聊的 `sel_conv_id` 与聊天历史！
   - 当 `autonomous_cid` 累计对话超过配置阈值（如 40 轮）时，触发一次 Sleep-time 压缩整理后滚动新建下一代 `autonomous_cid`，保证自主漫游上下文常轻常新。
2. **标准唤醒构造**：
   - 调用底层组装 `AgentWakeupEvent` 入队（或封装 `wake_main_agent`）：
     - `umo = "napcat:FriendMessage:2394211873"`（命中 C14 `D:\XingLan_Space` 根目录）
     - `role = "admin"`（通过 `quiet_hours._is_admin` 豁免夜间整理，具备合法跨会话发送权限与完整工作区工具）
     - `source = "background_task"`（`emit_output = False`，不强制对管理员说话；且 `enable_streaming=False` 非流式）
     - `agent_session = AgentSessionRef(runtime="astrbot", session_id=autonomous_cid)`（独立历史，不混入管理员私聊）
     - `event.set_extra("_send_gate_internal", True)`（绕过 `attention_gate` 外部来信窗口）
     - `stop_signal = asyncio.Event()`
3. **主会话锁让路机制**：
   - 因 `session.py:70` 在 `is_main=True` 时仍以 `self.umo` 加锁，为防止自主思考卡住主人发来的即时私聊：
     - 仅在 `runtime.active_turn(ADMIN_UMO) is None` 且距管理员最后一次发言超过空闲保护窗（如 60s）时才触发自主唤醒；
     - 自主回合通过独立提示/步数约束保持短平快（建议 `max_steps <= 10`，超时 60s）；
     - 若自主回合运行中途在 `on_message` 检测到管理员私聊来信，立即触发 `stop_signal.set()` 提前收口让出锁权。

### 6.2 自由自主时钟与“自由选择”材料包

异步时钟每 `N` 分钟（默认 5 分钟，纯 Python 零模型调用）运行：
- 推进物理温度/生理衰减、`affect_state` 自然回落与异稳态检测；
- 扫描 `unseen` 空间来信/物件与即将过期的挂起念头；
- 当存在任一**内生冲动信号**（未消费空间事件 / 高 `emotional_debt` / 触发异稳态自我调节 / 积攒的自主念头 / 满足空闲间隔的睡眠记忆重整 / 自由漫游时段）且通过防雪崩防抖后，启动一次 `background_task` 自主回合。

**注入给自主回合的材料包（仅客观材料，无“必须找谁”命令）**：
- 当前真实时刻与时段感（如“凌晨两点二十，大家多半在休息” / 各活跃群当前是否处于 `quiet_hours`）；
- `GLANCE.md` + `桌面.md` 未消费外部事件列表；
- 当前非数值心境体感、身体节律与 `念头池`；
- 近期活跃熟人/群简表（附带各自最后互动距今时长，供她自由决定是否调用 `recall_peer_context` 了解近况后发起沟通）。

**她做出的决定完全自由**：
- **选择内省独处**：吃掉桌上的东西、更新 `日记/`、写一条 `刻痕`、打磨自己的 `skills/<name>/SKILL.md`、或做 Sleep-time 整理后退出（0 对外打扰）；
- **选择主动开口**：自由挑选任意合适对象，调用 `recall_peer_context` 对齐近况，再通过 `send_message_to_user(session=..., messages=[...])` 发送文本、自制图表或表情。

### 6.3 跨窗外发的安全护栏与资源保护（与社交自由解耦）

因为已实测确认 `Context.send_message` 绕开 AstrBot 管道门控（不经 `quiet_hours` / `attention_gate`），必须把**“社会行为自由”**和**“机器/账号/钱包安全边界”**彻底拆开：
- **不设限的部分**：不写“每天最多主动说 N 次”，不限制“只能找主人不能找群”。
- **必须存在的工程护栏**：
  1. **Single-Flight 单实例锁**：全插件同一时刻最多运行 1 个自主回合；
  2. **单回合预算封顶**：步数上限（如 10 步）、单次超时（如 60s）、连续异常 3 次熔断；
  3. **外发防洪熔断器**（技术防误刷，非人设限制）：拦截极短时间内的异常重复发信（如 30 秒内向同一会话连续调用超过 2 次 `send_message_to_user`、或内容与最近 3 条完全重复时拦截报错），并将 `quiet_hours` 活跃时段标记作为**强感知提醒**写进自主材料与工具前置提示（可选配置硬保护开关防止深夜误扰特定免打扰群）。

---

## 七、Prompt 注入格式规范（保护前缀缓存）

`on_llm_request(priority=5000)` 注入单个临时 `TextPart`（标记 `<!--INNER_HABITAT_BLOCK-->`，每次重入先清除同前缀旧块），严格控制在 **380 字以内**：

```text
<!--INNER_HABITAT_BLOCK-->
[内景与空间体感 · 仅作此刻内在底色与环境感知，禁止念出系统词或数值]
· 心情余韵：刚才还惦记着大肥鱼那句半真半假的玩笑，心里微有点防备但也不算讨厌；最近整体偏懒洋洋。
· 身体与身边：桌角放着大肥鱼递来的热白饭（23:40，还温着）；有点犯困。
· 心里挂着：之前应下维C还没画完的小图（略微记挂）。
· 此刻对方与分寸（ToM）：面对大肥鱼（熟人）——对方像在继续刚才的试探，先随口接一句就好，不必太早交底。
```

**优先级裁剪顺序**（超 380 字时依次裁减）：① 先裁环境无关细节与身体非紧迫项；② 缩短 `桌面` 历史条目；③ **永远保留「心情余韵」「心里挂着」「此刻对方与分寸」**。

---

## 八、插件目录与配置草案

落盘路径（待 M0 批准后创建）：`D:\QQbot\astrbot\data\plugins\astrbot_plugin_inner_habitat\`

```text
astrbot_plugin_inner_habitat/
├── main.py                  # Star 注册、5 类钩子路由、异步时钟管理、管理指令
├── metadata.yaml            # 插件声明（AstrBot >=4.30.0）
├── _conf_schema.json        # 开关、抽取频率、extractor_provider_id 回退、NL门控、自主节律与安全阈值
├── core/
│   ├── models.py            # TypedDict/Dataclass（TurnEvidence / AppraisalResult / AffectState / SpaceEvent）
│   ├── cot_extractor.py     # ThinkPart 提取 + 双轨评估 + 非数值输出校验器
│   ├── affect_engine.py     # 快/慢张力动力学 + 异稳态调节 + CAS 顺序提交
│   ├── memory_field.py      # SQLite WAL（情感事件/念头池/消费表/客观关系表/只读LM桥）
│   ├── space_gm.py          # D:\XingLan_Space SSOT落盘 + 幂等投影(GLANCE/桌面/信箱/物件/人.json)
│   ├── nl_interaction.py    # 显式指令 + 平台身份锚定 + L1/L2自然语言解析 + 冷却去重
│   ├── projector.py         # 去数值化渲染 + Marker 清理 + 预算裁剪
│   └── autonomous_loop.py   # 异步时钟 + 隔离 autonomous_cid 管理 + background_task 唤醒 + 让路控制
└── tools/
    └── habitat_tools.py     # space_interact / space_write_trace / inner_thought_manage / recall_peer_context
```

---

## 九、分阶段实施与可验证验收标准（M0–M3）

在创建任何运行代码前，明确每阶段“做完即停、拿数据验收”的硬门禁：

| 阶段 | 范围与动作 | 硬性验收指标 |
|---|---|---|
| **M0：空间 SSOT 与零破坏注入** | 创建 `space_gm.py`、`memory_field.py`（SQLite WAL）、`projector.py`、`GLANCE.md` 与 `D:\XingLan_Space` 子目录；**先不启用评估大模型调用与自主唤醒** | ① `cache_diag.jsonl` 对比启用前后，`system_prompt` 公共前缀长度变化 **= 0**，且 `AstrNa` 不产生迁移日志；② 删除全部衍生投影（`GLANCE.md`/`桌面.md`）后可由数据库 100% 重建；③ 管理员正常对话历史不受任何污染。 |
| **M1：双轨 CoT 评估与非数值闭环** | 上线 `cot_extractor.py`、`affect_engine.py`、`on_llm_response(120)` + `on_agent_done(-100)` + CAS 提交 | ① 日志实测记录 `evidence_mode`（`cot` / `overt_appraisal`）分布，确认 `ThinkPart.think` 命中且 `encrypted` 密文不被误解析；② 连续注入负面情绪场景下，慢心境出现滞回并能触发异稳态自我调节（不陷入无限负循环）；③ 模拟并发乱序任务，低 `turn_seq` 任务被事务丢弃不覆盖新快照；④ 落盘 `判断摘要.jsonl` 确认无裸 CoT 原文。 |
| **M2：三通道空间交互与工具落地** | 上线 `nl_interaction.py`、显式指令与 `habitat_tools.py` | ① 群聊/私聊自然语言投喂通过平台身份锚定准确落入 `信箱/` 与 `桌面.md`，转述与 `Reply` 引用文本误触发率受控；② Prompt Injection 文本无法改写 `EXTRA_PROMPT.md`、`skills/` 或跨群越权；③ 星澜能自主调用 `space_interact` 处置物件并更新消费表与物理状态。 |
| **M3：隔离会话自由自主引擎** | 上线 `autonomous_loop.py`、`autonomous_cid`（`db.create_conversation`）、`background_task` 唤醒、只读跨窗回忆与防洪护栏 | ① 管理员 `sel_conv_id` 与聊天历史 0 污染，自主独白与空间文件整理只在 `autonomous_cid` 内完成；② 管理员中途发言时 `stop_signal` 能及时让路，不长时阻塞主私聊；③ 自主决定跨群/跨私聊调用 `send_message_to_user` 时能通过 `recall_peer_context` 想起对方近况并自然发出，无重复刷屏，且不被 `attention_gate` 误拦截或被 `livingmemory` 误记水账。 |

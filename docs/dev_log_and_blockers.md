# 开发实录、真实阻碍与测试数据留档 (`astrbot_plugin_inner_habitat`)

本文档忠实记录从环境核查、M0 搭建、离线回归到实机部署期间遇到的**真实工程阻碍、代码层修正依据以及完整实测数据**，供后续 M1–M3 演进与复查使用。

---

## 一、遇到的真实阻碍与已定位坑位

### 阻碍 1：本地 GitHub 工具链与凭据助手隔离（DSH 沙箱 vs Windows 本机 Git）
- **现象**：运行 `gh auth status` 报 `gh: command not found`；运行默认路径下的 `git credential fill`（DSH 内置 `winuxcmd/opt/niugit`）报 `fatal: could not read Username for 'https://github.com'`。
- **根因**：Windows 凭据管理器中已存有 `AcceleratorYue` 的凭据（`cmdkey /list` 可见 `git:https://github.com` 与 `gh:github.com:AcceleratorYue`），但 DSH 子壳默认优先调用自带精简版 `niugit`，未挂接本机 `Git Credential Manager`。
- **解法**：显式使用本机安装的 `"C:/Program Files/Git/cmd/git.exe"`（配合 `GIT_TERMINAL_PROMPT=0`）调用 Windows 凭据管理器与 GitHub REST API 建库及推送，全程不在命令历史或文件中落盘明文 Token。

### 阻碍 2：`data_v4.db` 思维链结构与填充率认知修正
- **现象**：初始按 30 条窄窗口及顶层键检索得出 `non_empty_think = 0`，误以为主力模型 `starryapi_gemini/gemini-4-hydrogen` 完全不回传思考过程。
- **复核实测（2026-12-10，对 `D:\QQbot\astrbot\data\data_v4.db` 只读核查）**：
  - 最新 100 条 `assistant` 消息中：`non_empty_think = 7`（`gemini-4-hydrogen` 6 条、`glm-5.3-flash` 1 条，`enc_only = 0`），均以明文 `{"type": "think", "think": "...", "encrypted": null}` 存放在 `ThinkPart` 中（并非顶层 `reasoning_content`）。
  - **结论修正**：主力模型具备明文 CoT，但填充率低且具间歇突发性（约 7%）。因此 v0.2 确定为 **轨 A（主读 `run_context.messages` 的 `ThinkPart.think`，过滤仅含 `encrypted` 密文的块）+ 轨 C（约 93% 常规轮次由对话与行为上下文反推评估）**；C19 旁路（轨 B）涉及修改核心，暂不纳入纯插件范围。

### 阻碍 3：`suanle_bushuo` 与 `star_handler` 优先级反向风险
- **现象**：独立复核意见一建议把 `on_agent_done` 设在 `priority=50` 以早于 `suanle_bushuo(90)` 读取 `resp.reasoning_content`。
- **源码核验**：[star_handler.py:26](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/star/star_handler.py#L26>) 排序为 `key=lambda h: -h.extras_configs["priority"]`，**数值越大越先执行**。`50 < 90` 实际仍会在 `suanle_bushuo` 清空 `resp` 之后才执行！
- **解法**：v0.2 改为两段协同——`on_llm_response(priority=120)` 抢先暂存未清空的 `resp.reasoning_content`；`on_agent_done(priority=-100)` 则读取早在 `tool_loop_agent_runner.py:212` 写入的 `run_context.messages` `ThinkPart.think`，并精准拿到 `suanle` 写入的沉默标志。

### 阻碍 4：`conversation_mgr.new_conversation()` 劫持管理员当前对话陷阱
- **现象**：为隔离自主内心独白而尝试为 `AgentWakeupEvent` 提供独立 `agent_session` 时，发现 `runtime.py:242` 强校验目标 `Conversation` 必须事先存在且 `conversation.umo == umo`。
- **源码核验**：[conversation_mgr.py:279-314](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/conversation_mgr.py#L279-L314>) 的 `new_conversation()` 在建库后会直接覆盖 `self.session_conversations[umo]` 和 `sel_conv_id`，导致管理员私聊会话被切走！
- **解法**：M3 建自主会话时**禁止调用 `new_conversation()`**，改为直接调底层 `manager.db.create_conversation(...)` 建 `autonomous_cid`；同时因 `session.py:70` 仍锁 `self.umo`，设计空闲优先调度与 `stop_signal` 让路机制。

### 阻碍 5：`Context.send_message` 绕开 AstrBot 全部管道门控
- **源码核验**：[message_tools.py:390](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/astr_agent_runtime/tools/message_tools.py#L390>) 调用 [context.py:884](<C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Lib/site-packages/astrbot/core/star/context.py#L884>) `send_message()`，直达 `platform.send_by_session()`，不走 `quiet_hours` 与 `attention_gate`。因此自由自主环必须把“社交无硬上限”与“单实例/防洪峰技术保护”分离。

### 阻碍 6：M0 编码实踩 —— Python `sqlite3.executescript()` 隐式提交事务
- **现象**：M0 首次运行 `tests/test_m0_offline.py` 全部 6 条用例报 `sqlite3.OperationalError: cannot commit - no transaction is active`，随后 Windows 下未释放连接导致临时目录清理报 `PermissionError: [WinError 32]`。
- **根因**：Python 标准库 `sqlite3.Connection.executescript()` 在执行 DDL 前会自动触发隐式 `COMMIT` 并清空之前手开的 `BEGIN IMMEDIATE` 事务。
- **修复**：在 `core/memory_field.py` 的 `ensure_schema()` 中先执行 `executescript()` 建表，再显式开启 `BEGIN IMMEDIATE` 执行幂等种子行写入，并对 `COMMIT`/`ROLLBACK` 增加 `conn.in_transaction` 守卫。

### 阻碍 7：`import astrbot` 在非宿主工作目录下自动生成默认 `data/` 污染源码树
- **现象**：首次在插件仓库根运行 `tests/test_m0_offline.py`（其中 `test_07` 导入了 `astrbot.core.provider.entities`）后，AstrBot 引导逻辑自动在当前工作目录下生成了 `data/cmd_config.json`（空模板）与 `data/t2i_templates/`。
- **解法**：① 将 `test_07` 整段包进 `os.chdir(tmp_dir)` 并在 `finally` 还原目录；② 在 `.gitignore` 加入 `data/` 与 `_fallback_data/`；③ 清理误入的自动生成 `data/` 并重置初始提交以保持仓库干净。

### 阻碍 8：AstrBot 4.30.2 插件重载接口请求体字段名差异
- **现象**：首次调用 `POST http://127.0.0.1:6185/api/v1/plugins/reload` 传入 `{"name": "astrbot_plugin_inner_habitat"}` 时返回 `HTTP 422`（`missing body.plugin_id`）。
- **根因**：`dashboard/api/plugins.py:853` 的 `/plugins/reload` 路由绑定了 `PluginByIdRequest`，要求键名为 `plugin_id`；而同文件第 1103 行的 `/plugins/{plugin_id}/reload` 直接以路径参数接收插件名。
- **解法**：改用 `POST http://127.0.0.1:6185/api/v1/plugins/astrbot_plugin_inner_habitat/reload`（请求体 `{}`），一次返回 `HTTP 200`（`{"status":"ok","message":"重载成功。"}`）。

### 阻碍 9：M0 实机测试暴露跨群物件重复提示问题
- **现象**：在 `10:49:54` 注入测试物件 `热白饭` 后，后续在无关群（`957302634`、`910170207`）与原群（`910878640`）连续 4 轮都触发 `surfaced=1`，导致 `seen_count` 升至 4。
- **解法**：M1 在 `MemoryFieldStore.get_active_items()` 联表带出 `seen_count`，并在 `Projector` 加入 `max_cross_group_seen=3` 上限——同一未消费物件在无关群提示满 3 次后自动退出群聊提示，仍完整保留在 `桌面.md` 与 `GLANCE.md` 中；同时在 `Projector` 内接入 `advance_time()` 120s 惰性推进，保证冷热状态实时准确。

### 阻碍 10：`run_context.messages` 含历史上下文，不能全量遍历提取 CoT
- **源码核验**：`tool_loop_agent_runner.py:446` 初始化 `self.run_context.messages = messages` 时包含了历史会话及系统消息，而不仅限于本轮产物。
- **解法**：在 `@filter.on_agent_begin(priority=100)` 记录 `len(run_context.messages)` 作为 `_habitat_msg_start_idx`（并保留“最后一条 `role=='user'` 之后”作为兜底切片），确保 `on_agent_done` 只提取**当前这一轮**的 `ThinkPart.think` 与工具动作。

---

## 二、M0 实机测试与 M1 验证数据

### 2.1 离线单测与 AstrBot SDK / `cache_diag` 联合验证（2026-12-10）
- **运行环境**：`C:/Users/23942/AppData/Roaming/uv/tools/astrbot/Scripts/python.exe`（Python 3.12.13）
- **测试脚本**：`tests/test_m0_offline.py`（7 项全过，耗时 `2.886s`）：
  1. `test_01_ssot_idempotency_and_agent_sovereignty`: `OK`（重复 `idempotency_key` 零重复入库；`EXTRA_PROMPT.md` / `日记` / `刻痕` / 既有目录完全不受影响；信箱内 `<!--INNER_HABITAT_BLOCK-->` 与 `<system>` 注入标签被清除）。
  2. `test_02_delete_all_projections_and_rebuild_100pct`: `OK`（删除全部衍生文件 `GLANCE.md`、`桌面.md`、`身体与节律.json`、`人.json`、`念头池.md`、`物件/*.json`、`信箱/*.md` 后调用 `rebuild_projections()`，100% 字节级一致恢复，`GLANCE.md` 长度 `<= 800`）。
  3. `test_03_thermal_decay_and_consumption`: `OK`（`hot` → `+1500s warm` → `+3700s cold` → `+6100s stale/expired` 确定性演化）。
  4. `test_04_zero_cache_break_and_non_numeric_injection`: `OK`（`system_prompt` 与 `contexts` 零改动；临时 `TextPart._no_save == True`；注入长度 `<= 380`；连续注入自动清理旧 marker 不叠加；零小数打分外泄）。
  5. `test_05_cas_rejects_out_of_order_turn_seq`: `OK`（`turn_seq=5` 提交后，迟到的 `turn_seq=3` 被拒绝写入 `affect_audit(accepted=0, reject_reason="stale_turn_seq:3<=5")`，状态快照不被覆盖）。
  6. `test_06_functional_provider_self_check`: `OK`（验证正常读取 `functional_provider_id`、缺失告警降级与 `extractor_provider_id` 覆盖）。
  7. `test_07_real_astrbot_sdk_and_cache_diag_invariance`: `OK`（直连本机 `astrbot` 4.30.2 的 `ProviderRequest` / `TextPart`，并加载本机实装 `astrbot_plugin_cache_diag` 与 `astrbot_plugin_AstrNa` 的 `detect_system_prompt_diff`，证实公共前缀完全覆盖 `system_prompt` 且 `AstrNa` diff 返回 `None`）。

### 2.2 实机缓存基线记录（`D:\QQbot\data\cache_diag.jsonl`）
M0 上线前，本机 `cache_diag` 记录到的现网群聊 `napcat:GroupMessage:751966140` 基线如下（供上线后对照）：
- `sys_len = 16281`, `sys_h = "47f75026bef2"`, `break_in = "history"`（未破坏系统前缀缓存）。

### 2.3 实机部署与 API 热加载实证（2026-12-10 01:22:37）
- **部署路径**：`D:\QQbot\astrbot\data\plugins\astrbot_plugin_inner_habitat`（14 个运行文件，不含测试与 `.git`）
- **热重载 API 回执**：`POST http://127.0.0.1:6185/api/v1/plugins/astrbot_plugin_inner_habitat/reload` → `HTTP 200`（`{"status":"ok","message":"重载成功。"}`）
- **插件列表校验**：`GET /api/v1/plugins` 返回 `name="astrbot_plugin_inner_habitat"`、`version="0.1.0"`、`activated=true`、`failed=false`，全局 `ANY_FAILED_PLUGINS = []`。
- **实机运行日志**（`D:\QQbot\astrbot\data\logs\astrbot.log:49817`）：
  `[InnerHabitat] v0.1.0 就绪 | data=D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_inner_habitat | space=D:\XingLan_Space | extractor=starryapi_minimax/MiniMax-M3.1-Flash (host_functional_provider)`
- **实机落盘产物核验**：
  - `D:\XingLan_Space\GLANCE.md`（445 字节）、`生活\桌面.md`（300 字节）、`生活\身体与节律.json`（219 字节）与 `内景\{人.json, 念头池.md, 判断摘要.jsonl, 刻痕.jsonl}` 均已按规范落盘；既有 `README.md`、`请先读README`、`星澜_正式角色设定卡.md`、`data\`、`member_workspace\` 零改动；
  - `D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_inner_habitat\habitat.db` 已以 SQLite WAL 模式创建成功（`-wal`/`-shm` 伴生文件就位）。

### 2.4 M0 实机 QQ 群聊实测留档（2026-12-10 10:48–10:58）
- **指令实测**：
  - `10:48:53` 管理员执行 `/habitat status`、`/habitat glance` 返回正常。
  - `10:49:54` 管理员执行 `/habitat test_event 热白饭` → 落盘 `evt_20261210_104954_e396a0` 与 `item_20261210_104954_4cd671`，同步写入 `生活\信箱\`、`生活\物件\`、`生活\桌面.md`、`生活\时间线\2026-12.jsonl` 与 `内景\人.json`。
- **对话感知与共存验证**：
  - `10:52:43`（群 `910878640`）：`L-Ascorbic acid` 问“澜宝，有没有感觉自己有一些变化？” → 插件成功注入 `surfaced=1`，星澜自然回应：`“唔…… 总觉得周围变真切了些，桌边的白饭还热着呢~”`。
  - `10:54:53`（群 `910878640`）：`@星澜 摸摸头~` → 插件与 `AstrNa`、`livingmemory`、`context_aware`、`reply_budget`、`attention_gate`、`smart_reply_tag`、`smart_segment` 全程无冲突共存，回复：`“唔…… 呆毛都要被揉乱了，不过再摸一下也不是不行~”`。
- **前缀缓存零破坏实测（`D:\QQbot\data\cache_diag.jsonl`）**：
  - `10:52:43`（群 `910878640`）：`sys_len=16281`, `sys_h=1a514ff963e0`, `extra_n=2`
  - `10:54:53`（群 `910878640`）：`sys_len=16281`, `sys_h=1a514ff963e0`, `extra_n=2`, `common_prefix=16618`, `break_in="history"`（`system_prompt` 哈希与长度零漂移，未触发 `AstrNa` 迁移告警，全程 0 ERROR / 0 Traceback）。

---

## 三、M1 测试与实机部署数据（v0.2.0，2026-12-10 11:09）

### 3.1 离线全量回归（`py_compile` + `test_m0_offline.py` + `test_m1_offline.py`）
- **M0 7 项 + M1 7 项，共 14 项测试全部通过**（`test_m0_offline.py` `4.089s`，`test_m1_offline.py` `0.142s`）：
  1. `test_01_turn_slicing_tool_thinkpart_and_encrypted_skip`：验证只切片当前轮 `run_context.messages`（不漏不重抽历史轮）、成功抓取工具中间轮及 `keep_silent` 沉默轮明文 `ThinkPart.think`，并严格跳过仅有 `encrypted` 密文的思考块。
  2. `test_02_validator_rejects_numeric_and_missing_anchors`：验证拒绝任何数值打分键、丢弃无 `anchor` 切面、保留正负反向张力并存不平均。
  3. `test_03_extractor_retry_and_circuit_breaker`：验证 JSON 校验失败自动重试 1 次成功、3 次连败触发熔断及冷却后半开恢复。
  4. `test_04_dynamics_coexisting_tensions_and_allostasis`：验证矛盾张力渲染保留“拉扯”语义且无小数外泄；连续负向刺激触发 `allostatic_drive` 异稳态负反馈；`sharp_gap` 触发 `emotional_debt`。
  5. `test_05_digest_only_and_persistent_turn_seq`：验证 `判断摘要.jsonl` 绝不落盘原始 CoT 字符串；`turn_seq` 跨数据库重连单调递增。
  6. `test_06_cross_group_desk_item_seen_cap`：验证未消费物件跨群连续提示 3 次后退出无关群提示，仍保留在 `桌面.md`。
  7. `test_07_hook_priority_sort_order`：按 `star_handler.py:26` 的 `-priority` 规则核验 3 组钩子排位准确无误。

### 3.2 实机热重载校验（2026-12-10 11:09:40）
- **热重载回执**：`POST /api/v1/plugins/astrbot_plugin_inner_habitat/reload` → `HTTP 200`（仅卸载重载本插件，未惊动其余 34 个插件与 NapCat 会话）。
- **版本校验**：`GET /api/v1/plugins` → `version="0.2.0"`, `activated=true`, `failed=false`, `ANY_FAILED=[]`；`cmp main.py` 与开发库完全一致。
- **日志确认**（`astrbot.log:56525`）：
  `[InnerHabitat] v0.2.0 就绪 | data=D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_inner_habitat | space=D:\XingLan_Space | extractor=starryapi_minimax/MiniMax-M3.1-Flash (host_functional_provider)`

### 3.3 M1 首笔实机群聊评估落盘（2026-12-10 11:11:15）
- 群 `957302634` 对话在 `11:11:08` 发出回复后，异步评估任务于 `11:11:15`（耗时 ~6s、对主回复零延迟阻塞）自动完成提交：
  - `astrbot.log:56585`：`[InnerHabitat] 评估提交成功 v1 | seq=2 mode=overt_appraisal cot_chars=0 concerns=1 ape=none neutral=False`
  - `D:\XingLan_Space\内景\判断摘要.jsonl` 实写摘要：`concern="对一百刀被卖到一千二的离谱定价感到恼火"`, `direction="irritated"`, `persistence="fleeting"`, `anchor="一百刀敢卖一千二，抢钱呢。"`, `other_intent_tom="对方在追问突发状况，可能也被报价震惊"`，零数值打分、零裸 CoT 堆积。
- **实机多群并发下的新观察（M1.1 优化项）**：
  - 实测发现星澜同时活跃于多个 QQ 群，**自身内生情绪底色（`fast_tensions` / `slow_mood` / `open_loops` / `allostatic_drive`）应归属全局星澜本人**（实现跨场景情绪延续），但 **`other_intent_tom`、`stance_hint` 与 `last_expectation` 应按会话/对象（`umo` / `actor_id`）隔离**，避免 A 群的对话分寸提示串入 B 群下一轮对话（已于 v0.3.0 M1.1 补丁中通过 `session_peer_context` 表完成隔离）。

### 阻碍 11：AstrBot `@filter.llm_tool` 拒绝 `"integer"` 参数类型注解
- **现象**：M2 首次运行 `test_05_plugin_import_and_llm_tool_docstrings_valid` 导入 `main.py` 时抛出 `ValueError: LLM 函数工具 recall_peer_context 不支持的参数类型：integer`。
- **根因**：`core/star/register/star_handler.py:648,702` 的工具 docstring 解析器仅支持 `string / number / object / array / boolean` 枚举（Python `int` 可映射为 `number`，但 docstring 内直接写 `(integer)` 会被拦截）。
- **解法**：将 `recall_peer_context` docstring 参数标注修正为 `limit(number)` 并在函数内 `max(1, int(limit))` 强转；再次导入验证 `space_interact`、`space_write_trace`、`inner_thought_manage`、`recall_peer_context` 全部成功注册。

### 阻碍 12：`LivingMemory` 实际库表名为 `documents` 而非 `memories`
- **现象**：在实现 `recall_peer_context` 只读桥接前实机核验 `livingmemory.db` schema，发现文档型长期记忆主表名为 `documents`（含 `doc_id, text, metadata`）与 `livingmemory_memories_fts`。
- **解法**：以 `sqlite3` `mode=ro` 查询 `documents` 表并解析 `metadata.source_session_id` 做群聊/私聊隐私边界隔离。

---

## 四、M1.1 + M2 测试与部署数据（v0.3.0，2026-12-10）

### 4.1 全量离线回归（`test_m0_offline.py` + `test_m1_offline.py` + `test_m2_offline.py`）
- **19 项测试全部通过**（M0 7 项 `3.20s` + M1 7 项 `0.15s` + M2 5 项 `3.04s`）：
  1. `test_01_m1_1_per_peer_stance_scoping`：验证同群同对象读取 `stance_hint`、跨群仅继承全球情绪底色而不串话。
  2. `test_02_identity_anchoring_reply_strip_and_l1_l2`：验证自动剥离 `Reply` 引用、屏蔽 `@他人`、拦截 L2 转述(`hearsay`)与低置信度(`0.65`)。
  3. `test_03_gm_actor_separation_and_percent_commands`：验证无关 `%` 不吞指令、非管理员 `%寄` 鉴权拦截、非管理员 60s 冷却拦截、投喂到桌不提前加饱腹度、管理员 `/mail_item` 自动剥离强制情绪脚本。
  4. `test_04_tools_action_awareness_scars_thoughts_and_privacy`：验证 `space_interact` 动作觉察（吃完后 `stomach_load` 上升并清理桌面、二次吃报未找到）、无源 `scar` 被拒、念头池同步 `念头池.md`、以及 `recall_peer_context` 在群聊严格隔离私聊记忆。
  5. `test_05_plugin_import_and_llm_tool_docstrings_valid`：直连 AstrBot 4.30.2 核心模块导入 `main.py` 验证 4 个 `@filter.llm_tool` 工具零报错注册。

### 4.2 实机热重载校验（2026-12-10 11:31:12）
- `POST /api/v1/plugins/astrbot_plugin_inner_habitat/reload` → `HTTP 200`，日志确认 `space_interact`、`space_write_trace`、`inner_thought_manage`、`recall_peer_context` 全部注册成功。
- 热重载前实机记录显示：M1 已连续提交到 `v5`（`seq=6 mode=cot cot_chars=1008 concerns=1 ape=aligned`），其中 60%（`seq=4/5/6`）真实命中共 `1008–2690` 字 `ThinkPart.think` 明文推理。

---

## 五、M3 隔离会话自由自主环测试与部署（v0.4.0，2026-12-10 11:34）

### 5.1 M3 离线回归（`tests/test_m3_offline.py` 4 项全过，全库累计 23/23 通过）
1. `test_01_isolated_cid_creation_and_rotation_without_hijack`：验证直接调用 `db.create_conversation` 创建 `autonomous_cid`（绝不触发 `new_conversation()`），管理员 `sel_conv_id` 纹丝不动；满轮数后干净轮转至下一代 `cid`。
2. `test_02_real_agent_wakeup_event_and_admin_preemption`：构造真实 `AgentWakeupEvent(source="background_task", role="admin", agent_session=...)`，验证 `enable_streaming=False`、`_send_gate_internal=True` 及管理员活动立即触发 `stop_signal.set()` 让路。
3. `test_03_outbound_flood_guard_technical_only`：验证对同目标 `<30s` 连续发信或重复文本触发技术防洪保护，同时不限制跨不同对象的正常交流。
4. `test_04_impulses_and_non_numeric_autonomous_prompt`：验证桌面物件、异稳态驱动、念头池、空闲时间唤醒动因与纯客观材料 Prompt 渲染（零预设剧本、零数值分数）。

### 5.2 实机热重载与配置状态（2026-12-10 11:34:58）
- **热重载回执**：`POST /api/v1/plugins/astrbot_plugin_inner_habitat/reload` → `HTTP 200`；`GET /api/v1/plugins` → `version="0.4.0"`, `activated=true`, `failed=false`, `ANY_FAILED=[]`。
- **实机日志**（`astrbot.log:57199`）：
  `[InnerHabitat] v0.4.0 就绪 | data=D:\QQbot\astrbot\data\plugin_data\astrbot_plugin_inner_habitat | space=D:\XingLan_Space | extractor=starryapi_minimax/MiniMax-M3.1-Flash (host_functional_provider) | auto=False`
- **默认安全策略**：M3 自主环默认开关保持 `auto=False`，可通过 `/habitat wake` 单次安全验证或 `/habitat auto on` 开启全自动内生时钟节律。

---

## 六、AstrBot 4.30+ WebUI 控制台与手册规范化（v0.5.0，2026-12-10）

### 6.1 遵循的 AstrBot 4.30.2 Plugin View 最新标准
- **目录与元数据**：在 `metadata.yaml` 中按 `ViewSpec`（`core/message/interactive_ui.py:25`）声明 `views: [{name: habitatConsole, title: "星澜内景与空间台", target: "plugin_page"}]`（`target="plugin_page"` 禁止声明 `actions`，走插件自建 Web API）；前端资源放置于 4.30.2 优先目录 `views/habitatConsole/`。
- **前端桥接与主题自适应**：通过 `PluginPageService.process_plugin_page_html()` 自动注入 `/api/plugin/page/bridge-sdk.js`，前端调用 `window.AstrBotPluginView.ready()` 与 `onContext()` 自动继承宿主亮暗主题变量（`--astrbot-color-*`）。
- **后端 Web API**：采用 `astrbot.api.web`（`json_response` / `error_response` / `request`）通过 `context.register_web_api()` 注册 5 组 `/astrbot_plugin_inner_habitat/{overview,space,evaluations,relations,action}` 路由，并在 `terminate()` 卸载清理，避免热重载留下僵尸路由。

### 6.2 WebUI 离线测试与真机 HTTP 全链路验收
- **离线测试**（`tests/test_webui_offline.py` `3/3 OK`，全库 `26/26 OK`）：`ViewSpec.model_validate` 校验通过、5 组 Web API 注册/反注册与投喂/消费/开关行为全过、`node --check views/habitatConsole/app.js` 零语法错误。
- **真机 HTTP 验收（`http://127.0.0.1:6185`，2026-12-10 11:53）**：
  - `POST /api/v1/plugins/astrbot_plugin_inner_habitat/reload` → `HTTP 200`；`GET /api/v1/plugins` → `version="0.5.0"`, `views=[{name: "habitatConsole", title: "星澜内景与空间台"}]`。
  - `GET /api/v1/plugins/astrbot_plugin_inner_habitat/views/habitatConsole` → 返回带 `asset_token` 的 `content_path`。
  - `index.html` → `HTTP 200 (text/html; charset=utf-8, HAS_BRIDGE=True)`；`app.js` → `HTTP 200 (text/javascript; charset=utf-8, 19562B)`；`styles.css` → `HTTP 200 (text/css; charset=utf-8, 8048B)`。
  - `/plugins/extensions/astrbot_plugin_inner_habitat/{overview,space,evaluations,relations}` 全部返回 `HTTP 200 status=ok` 与真实实时数据（累计 `state_version=6`, `cot_ok=4`, `overt_ok=2`, `cas_rejected=1`）。

### 阻碍 13：WebUI 页面首次打开报 `AstrBot Plugin Bridge 未就绪`（脚本加载顺序竞态）
- **现象**：用户打开「星澜内景与空间台」时界面布局渲染正常，但顶部报错 `AstrBot Plugin Bridge 未就绪`，左侧显示 `v—`。
- **根因**：`PluginPageService.process_plugin_page_html()` 在 HTML 未显式包含 `/api/plugin/page/bridge-sdk.js` 时，会把 `<script src="/api/plugin/page/bridge-sdk.js?..."></script>` 插入在 `</body>` 紧前方；而原 `index.html` 使用普通同步 `<script src="./app.js"></script>` 且位于 `</body>` 之前，导致 `app.js` 在 `bridge-sdk.js` 加载前执行，顶层捕获 `window.AstrBotPluginView` 为 `undefined`。
- **解法**：① 在 `views/habitatConsole/index.html` 显式将 `<script src="/api/plugin/page/bridge-sdk.js"></script>` 置于 `<script type="module" src="./app.js"></script>` 之前（让 `PluginPageService` 原地替换 `?asset_token=` 参数，并利用 `type="module"` 延后执行）；② `app.js` 改为动态函数 `getBridge()` 获取桥接对象；③ 在 `test_webui_offline.py` 增设静态顺序断言防止回退；④ 经 Playwright 无头 Chromium 实测打开 `#/plugin-view/astrbot_plugin_inner_habitat/habitatConsole` 确认全部 5 个页签及实时数据（`v7 / seq=8 / 5 CoT + 2 overt`）正常渲染且 `ERRORS=[]`，并顺手给 `.btn` / `.tag` 补上 `white-space: nowrap` 修复按钮换行问题。

### 阻碍 14：`astrbot_plugin_quiet_hours` 节假日缓存与运行态结构差异
- **现象**：首次执行 `test_m3_offline.py` 接入 `QuietHoursResolver` 时抛出 `AttributeError: 'list' object has no attribute 'items'`。
- **根因**：实机查证 `holidays_cache.json` 的 `days` 字段为三元组列表 `[["2025-01-01", "元旦", true], ...]`，且运行态 `_holidays` 为 `dict[date, tuple[str, bool]]`（`False` 表示调休上班日）。
- **解法**：`core/quiet_resolver.py` 兼容解析元组列表/字典及实机内存 `_holidays`/`_exempt_groups`/`_temp_silences`，准确处理法定休假日跳过与调休上班日生效规则。

---

## 七、v0.6.0 精准静默耦合、夜间做梦循环与参数标定/消融重构（2026-12-10）

- **精准静默门控**：完成 `core/quiet_resolver.py`（100% 复现 `鱼群静默` 白名单、`工作日高峰` 豁免、`夜间宵禁` 与 `bypass_admins`），并在 `on_using_llm_tool` 阻断自主外发穿透非豁免静默群，同时保证管理员私聊与在群发言全时段豁免。
- **昼夜生物钟与做梦循环**：完成 `core/circadian.py`，在夜间睡眠时段暂停常规自主冒泡，每晚执行 1 次做梦整理写 `生活/做梦/YYYY-MM-DD.md` + `生活/日记/YYYY-MM-DD.md`、因果消解重评债务、并在安全锁下联动 `LivingMemory` 的 `consolidation_manager.maybe_run("daily")` 与 `atom_lifecycle_manager.run_maintenance()`。
- **动力学实证重构**：彻底废除 `new_levels[d] * 0.82`，落地 `L_allo` + Gross EFE 4 策略选择 + 因果缓解 + HitEmotion 三阶段 ToM 校验；经 81 组网格寻优、4 组消融对照及本机 72 轮真实 `判断摘要.jsonl` 回放验证，详细数据归档于 `docs/calibration_and_ablation_report.md`。
- **全库测试**：`M0 (7) + M1 (7) + M2 (5) + M3 (4) + WebUI (3) + v0.6 (3)` = **29 / 29 全部通过**。

### 阻碍 15：`SpaceGM._render_glance` 改造静态参数后遗漏 `space_root` 传参
- **现象**：P0 清理硬编码路径后首次执行全套 `tests/unit/`，暴露 `NameError: name 'self' is not defined`（`@staticmethod def _render_glance` 内引用了 `self.root`）。
- **解法**：显式为 `_render_glance` 增加 `space_root: Path` 形参并由 `rebuild_projections()` 传入 `self.root`。

---

## 八、v0.7.0 外部审查复盘落地（P0 公共配置清零 + P1 死逻辑与测试分层，2026-12-10）

- **P0 公共默认清零**：彻底清理源码与 `_conf_schema.json` 中作者私人 QQ（`2394211873`）、群号、工作区路径（`D:\XingLan_Space`）与本机绝对路径（`D:\QQbot\...`）；`admin_qq`/`admin_umo`/`space_root`/`bot_names` 默认为空，鉴权优先信任宿主 `event.is_admin()`，`extraction_mode` 默认改为省流模式 `significant_only`；本机实机已持久化的 `astrbot_plugin_inner_habitat_config.json` 保留原独立配置不受影响。
- **P1 死逻辑修复与闭环**：修正 `core/affect_engine.py` `_derive_mention_policy()` 原先高唤醒与默认均返回 `"soft_echo"` 的死分支，补齐 `"tone_only"` / `"explicit_share"` / `"soft_echo"` 三态并接入 `CommittedSnapshot` 与 `Projector` 注入；抽取跨平台 `detect_poke_to_self()`。
- **P1 测试严格分层**：拆分为 `tests/unit/`（30 项，在通过 `sys.meta_path` 主动阻断 `import astrbot` 的裸 Python 环境中实测 30/30 全过，耗时 1.17s）与 `tests/integration/test_astrbot_host_sdk.py`（5 项宿主 SDK 联测 5/5 全过，总计 **35 / 35**）。
- **规范自述同步**：于 `README.md` 新增《项目自述：我们做了什么，以及没做什么》，客观界定零数字暴露连续张力场与学术原型的边界。

---

## 九、v0.7.1 WebUI 分版块独立滑动与真后端分页升级（2026-12-10）

- **单屏视口与分版块独立滚动**：桌面端改为 `100vh` 锁定外框，总览各卡片启用独立 `.scroll-pane` 有界滑动与 `.table-scroll` 吸顶表头，消除随日志积累造成的整页无限变长。
- **子页签拆分 + 真后端分页/筛选**：`桌面与生活空间` 拆为 `物件与念头 / 日记 / 做梦 / 刻痕` 四子页；`双轨评估与CoT` 拆为 `评估摘要 / 分寸隔离 / CAS审计` 三子页；`plugin_api/web_api.py` 新增 `page / page_size / digest_mode / timeline_month / timeline_kind / q` 真分页检索参数。
- **实机验证**：纯单元测试（30 项）+ 集成测试（5 项）全部通过，热重载至 `0.7.1` 并经 Playwright 无头浏览器实地验证分版块滑动与分页切换零报错。

---

## 十、v0.8.0 全天 255 轮实机日志复盘与深度修复（2026-12-11 00:07）

### 10.1 2026-12-10 全天运行数据复盘发现的真实问题
对 `2026-12-10` 截至 `23:31` 的实机日志、`habitat.db`、`data_v4.db` 与 `D:\XingLan_Space` 进行全量体检，实证发现 5 类问题：
1. **自然语言实物投递 0/4 命中**：`channel="nl"` 仅触发了 4 条 `act`（摸摸头/抱抱），而口语实物（如 `19:52` 私聊`先给你一杯可乐～`、`23:16` 群聊`@星澜 喝牛奶`）被 `_ACTION_CUE_RE` 漏杀；同时 `23:15` 发生过 `0.8s` 等待超时后发入账（`23:15:09.006` 注入，`.970` 才写入）；且 `kind="act"` 在 `信箱/` 永久堆积 `unseen` 待办。
2. **CAS 跨群误伤率高达 40%（`affect_audit` 最近 20 条弃 8 条）**：因 `turn_seq` 在 `on_llm_request` 预先分配且全局校验单调，耗时长的深度思考（CoT）回合常被其他群 2 秒水聊的更大 `turn_seq` 覆盖丢弃。
3. **`open_loops` 全局串联与跨窗消耗**：私聊斗嘴约定漏进无关群注入；同时在 `23:18:16` 出现与 B 对话时顺手喝掉 A 送的 `热牛奶` 的体验割裂。
4. **自主环与旧 Cron 混跑导致 45 分钟流水账日记**：全天写满 18 段（10.8KB）重复报时日记，另有 `每日空间整理`（23:30）等 10 条旧 `cron_jobs` 在 `data_v4.db` 中并行运行。
5. **`刻痕.jsonl` 全天 0 字节**。

### 10.2 v0.8.0 落地修复与夜间日记归档升级
- 扩充口语 L1 正则、`on_message` 提权至 `priority=10` 抢跑在 `attention_gate` 等待窗口前、L2 等待放宽至 `2.2s`、`kind="act"` 自动标为 `sensed` 不积压信箱。
- `turn_seq` 移至 `on_agent_done` 分配，CAS 改按同 `umo` 单调。
- `session_peer_context` 增加 `open_loops_json` 实现按 `(umo, actor_id)` 隔离；`Projector` 优先呈现当前会话递来物品。
- 夜间做梦循环新增**日终日记归档**（原始流水备份至 `生活/日记/.raw/YYYY-MM-DD.raw.md`，合成连贯散文写回 `生活/日记/YYYY-MM-DD.md`）并同步沉淀 `scar_candidates` 至 `刻痕.jsonl`。
- 全库纯单测（33 项）+ 集成测试（5 项）共 **38 / 38 全部通过**。
- **实机联调与凌晨归档实证（2026-12-11 00:29–00:41）**：
  - `GLANCE.md` `未处理来信` 从 5 条误滞留 `act` 清理归零；
  - `LivingMemory` 于 `00:01–00:03` 首次在睡梦周期触发完整每日整理（`candidates=120, groups=5, merged=86, archived=86`）；
  - `00:41:13` 触发 `v0.8.0` 做梦归档周期，`starryapi_glm/glm-5.3-flash` 生成 228 字梦境存入 `生活/做梦/2026-12-11.md`，将 `2026-12-10` 11.6KB 18 段流水账备份至 `生活/日记/.raw/2026-12-10.raw.md` 并重写为 401 字连贯日终散文（`<!-- ARCHIVED_DIARY -->`），同步向 `内景/刻痕.jsonl` 沉淀 2 条带源事实刻痕，CAS 提交 `v213`。

---

## 十一、v0.9.0 仿生物钟调研落地与跨插件行为调制闭环（2026-12-11 01:45）

- **调研与设计归档**：完成 [biorhythm_survey_and_design.md](biorhythm_survey_and_design.md)（Borbély Two-Process $S/C/W$、TPMA 睡眠惯性、`arXiv:2508.11829`、`oasyce_psyche` 社交电量与本机 24h QQ 作息采样分析）。
- **核心引擎与 48h 仿真验证（`core/biorhythm.py`, `scripts/eval_biorhythm.py`）**：实测 `mean_sleep_desire=0.1346` vs `mean_evening_desire=0.6281`；高强度群聊冲击精准触发 `dark_phase_rest`（24 个步长）；夜间多次惊醒在次晨真实诱发睡眠惯性 $W=0.48 \to 0.09$ 渐消与睡眠碎片累积。
- **四插件零硬依赖软协同**：
  - `astrbot_plugin_attention_gate`（114/114 全过）接入 `_habitat_threshold_offset`；
  - `astrbot_plugin_reply_budget` 接入 `_habitat_budget_scale` 与强睡眠沉默提醒（`task` 任务模式保留完整）；
  - `astrbot_plugin_suanle_bushuo` 接入 `_habitat_sleep_silence_nudge`，使 `keep_silent` 自然覆盖管理员与静默豁免会话的深夜非紧急闲聊（`quiet_hours` 退居外部兜底）。
- **测试与 WebUI**：纯单测扩至 37 项（拦截 `astrbot` 隔离跑通）+ 集成测试 6 项（含跨插件联测），WebUI `v0.9.0` 实机截图确认四通道生物钟指标与 `sleep_behavior_mode` 切换正常，控制台 0 报错。

---

## 十二、v0.10.0 家感虚拟生活空间、多模态图互动与定时多份补给（2026-12-11 17:00）

- **调研归档**：完成 [home_living_space_survey_and_design.md](home_living_space_survey_and_design.md)（综合 MOOLLM/Sims、Smallville、Unpacking、Spirit City 设计原则与 `habitat.db` 实机消耗诊断）。
- **核心落地**：
  1. `core/home_space.py` + `SpaceGM` + `tools/habitat_tools.py`：实现海天窗台/茶水角/画案/书架/软垫小窝 5 角落拓扑、动态海天天气与光影、礼物溯源铭牌（`place`）、桌面整洁度与 `tidy`、新增 `home_action` 工具；
  2. `core/memory_field.py` + `core/nl_interaction.py` + `core/supply_scheduler.py`：实现 `servings` 多份部分消耗、茶水角 `pantry` 长效存储（仅饥渴或自主巡检时呈递防止刷屏）、`%囤` 指令以及零 LLM/零刷群的 `supply_schedules`（每日定时/间隔小时/低水位兜底 + `max_stock` 防爆仓）；
  3. `core/multimodal_interaction.py`：打通 `Image`、`Face` 与 NapCat `mface` 提取，构建 Tier 0 群聊防噪音漏斗与 600s 哈希去重，Tier 1 视觉判定支持食物多份、摸头表情包体感与礼物赠与；
  4. WebUI 新增 **「星澜的小屋」** 完整交互面板与定时补给排班。
- **验证**：纯单测（41 项）+ 宿主集成测试（6 项）全部通过，Playwright 实机渲染「星澜的小屋」并通过截图验收，全量同步文档与 GitHub。

---

## 十三、v0.10.1 包 1：WebUI 空间页面整合与快投逻辑修复（2026-12-11 17:40）

- **进阶调研落盘**：完成 [home_advanced_upgrade_design.md](home_advanced_upgrade_design.md)（含衣柜×生图联动、原料合成与效果图渲染分享、Pillow 实时游戏角 4 包规划）。
- **UI 统一整合**：将原分脑的「星澜的小屋」与「桌面与生活空间」整合为 5 栏结构中的 **「生活空间与小屋」**（下设 `小屋与桌面`、`定时补给排班`、`日记与梦境`、`带源刻痕` 四子版块），桌面物件同步展示剩余份数、温度与 `存茶水角`/`摆窗台`/`摆书架`/`喝一口`/`吃一份` 操作。
- **智能快投修复**：`_infer_feed_specs` 修复原 `send_test_feed` 默认硬编码 `hot` 与 `servings=1` 的问题，自动识别量词（`一箱/一提/一壶`）与液体/常温物品，全库 47 项单测与集成测试全部通过。

---

## 十四、v0.11.0 包 2：衣柜系统与 `astrbot_plugin_image_generation` 生图联动（2026-12-11 18:05）

- **核心交付**：新增 `core/wardrobe.py`（4 套预设穿搭、节律自动换装 + 手动换装 6h 锁定、无固定服装的 `星澜_换装底模` 与 `穿搭·*` 预设同步）、`wardrobe_action` 工具、`on_using_llm_tool` 增强原生 `generate_image`、`on_decorating_result` 本地生图同气泡附带发送、`/habitat wardrobe` 指令及 WebUI「衣柜与影像」子版块。
- **验证**：纯单测（43 项）+ 集成测试（6 项）全部通过；实机调用 `wardrobe_sync` 成功向 `astrbot_plugin_image_generation/settings.json` 安全写入 `星澜_换装底模` 与 4 套穿搭预设（原 `星澜` 人设完好保留）；Playwright 实机渲染「衣柜与影像」面板零报错。

---

## 十五、v0.12.0 包 3：原料储物箱、双层合成工坊与成品效果图渲染（2026-12-11 18:15）

- **核心交付**：新增 `core/crafting.py`（6 套基础配方 + 标签自由混搭）、`ingredient_box` 原料位置与原子扣减、`%囤原料` 与 `craft_item` 工具（支持 `render_image` + `share_in_reply`）、`/habitat craft` 指令、自主生活闲暇制作冲动，以及 WebUI「原料与合成工坊」子版块。
- **验证**：纯单测（46 项）+ 集成测试（6 项）全部通过（52/52 OK）；Playwright 实机渲染「原料与合成工坊」零报错。

---

## 十六、v0.13.0 包 4：互动游戏角、Pillow 实时绘盘与明文规则存档（2026-12-11 19:25）

- **核心交付**：新增 `core/game_corner.py`（五子棋/黑白棋/21点引擎 + Pillow 实时高对比度渲染）、`game_sessions` 账本与胜负反馈、空间明文 `生活/游戏角规则.md` 同步投影、`play_board_game` 工具、`%下棋 / %黑白棋 / %21点 / %游戏规则` 与 `/habitat game` 指令，以及 WebUI「游戏角与规则」子版块。
- **验证**：全库纯单测（49 项）+ 集成测试（6 项）**55 / 55 全过**；Playwright 实机在「游戏角与规则」开局试玩五子棋 `H8` 并截图验收棋盘 PNG 渲染与规则查看，控制台 0 报错。

---

## 十七、v0.13.1 游戏角进阶扩展与独立轻量模型路由（2026-12-11 20:00）

- **核心交付**：五子棋升级为 **PVP 擂台（星澜裁判+提示）+ PVE 三档难度（普通/进阶/大师 Alpha-Beta）**；21 点升级为 **多人星澜坐庄 + 荷官 GM 抽群友坐庄 + 公平护栏小互动**；新增 **独立于评估模型的 `game_provider_id` / `game_use_light_model`**，在对话游戏回合自动通过 `selected_provider` 切至轻量模型降本，并在 WebUI「游戏角与规则」支持手动选型与难度切换。
- **验证**：全库纯单测（52 项）+ 集成测试（6 项）**58 / 58 全过**；实机热重载至 `0.13.1` 并在 Playwright 控制台验证独立游戏模型选择器（自动识别宿主 `starryapi_gemini/gemini-3.5-flash-lite`）与五子棋大师档 / 21点抽庄功能正常，0 JS 报错。

---

## 十八、v0.13.2 游戏模式拆分、原料清单对照与居家相册放大预览修复（2026-12-11 20:20）

- **核心交付**：五子棋精确拆分 `vs_xinglan` / `vs_bot(normal|hard|master)` / `pvp`，黑白棋拆分 `vs_xinglan` / `pvp`，21点拆分 `solo_1v1` / `multi_xinglan_dealer` / `multi_gm_player_dealer`；工坊补充 10 类原料对照表与一键填入胶囊；定时补给支持 `ingredient_box`；修复单卡网格过宽与 `object-fit:cover` 裁切问题，新增 `GET /media` 原图 Lightbox 弹窗放大查看与相册移出功能，同时对游戏模式选择器、定时补给表单与相册按钮排布做了易用性打磨。
- **验证**：全库纯单测（54 项）+ 集成测试（6 项）**60 / 60 全过**；Playwright 实机验证居家相册完整构图 + 点击弹窗看原图、原料对照表、定时补给原料下拉与按游戏联动模式框，0 控制台报错。

---

## 十九、v0.14.0 掉线/离线检测与整机休眠连续性（2026-12-12 11:45）

- **核心交付**：新增 `core/continuity_monitor.py`（NapCat WS 断连 + OneBot `get_status()` QQ 离线双层防抖探测、30s 存活心跳 + 停机双锚点休眠判定、`blackout_windows` 账本、工作区 `生活/离线与休眠记录.md` 投影、自主环断线拦发转念头池、`Projector` 认知盲区围栏及 7 天回溯追问唤醒）、`/habitat presence` 指令与 WebUI「掉线与休眠连续性监测」面板。
- **验证**：全库纯单测（58 项）+ 集成测试（6 项）**64 / 64 全过**；实机热重载至 `v0.14.0` 并执行实时 NapCat 探测与 Playwright 面板渲染（`PLAYWRIGHT_ERRORS: []`）。

---

## 二十、v0.14.1 会话黑名单全链路隔离（2026-12-12 19:15）

- **核心交付**：新增 `session_blacklist` 配置与多模式匹配（精确 UMO、`group:`、`user:`、前缀通配与纯 ID），全面屏蔽 `on_message` / `on_llm_request` / `on_agent_done` / 全部 8 个插件工具 / `autonomous_loop` 提示词及自主外发；新增 `/habitat blacklist` 管理指令与 WebUI 一键拉黑/解除面板。
- **验证**：全库纯单测（60 项）+ 集成测试（6 项）**66 / 66 全过**；实机热重载至 `v0.14.1` 并通过 Playwright 验证 WebUI 黑名单卡片渲染及增删闭环（`PLAYWRIGHT_ERRORS: []`）。

---

## 二十一、v0.14.2 正负情绪再平衡与伪防备存量清理（2026-12-12 19:25）

- **根因诊断**：线上统计 `guard` 达 424 次（全库第一），大量源于群内 `keep_silent` 旁观沉默与礼貌分寸被标成 `guard`，叠加 `0.72` 交叉削减与 `tone_only` 门控锁死，导致 `approach`/`care` 跌破 `0.08` 阈值被抹除、负向连击滚雪球。
- **落地修复**：更新 `core/cot_extractor.py` 规则与确定性过滤 `sanitize_bystander_appraisal`、重构 `core/affect_engine.py` 解耦与 `warm_express` 策略、`core/projector.py` 正向体感显化，并清理线上 `habitat.db` 中伪 `guard` / `withdraw` / `negative_streak_turns` 残留。
- **验证**：全库纯单测（62 项）+ 集成测试（6 项）**68 / 68 全过**；实机注入模拟验证管理员私聊/群聊体感恢复清爽，无任何 JS 报错。

---

## 二十二、v0.14.3 关系档案别名去污与 WebUI 物资来源修正（2026-12-12 20:15）

- **修复内容**：拦截 `System`、`WebUI控制台`、纯数字 ID 及合成群号碰撞事件污染 `relation_evidence.aliases_json` 或伪建人物行；修正 `send_test_feed` 物资来源为 `主人（维C）`；清理线上 `habitat.db` 存量 `System`/`WebUI控制台` 历史别名、4 条伪 `System` 行与旧物件溯源。
- **验证**：全库纯单测（63 项）+ 集成测试（6 项）**69 / 69 全过**；Playwright 实机验证人物档案与空间来源显示清爽无误。

---

## 二十三、v0.15.0 多维关系动力学、免休眠衰减与主观校准（2026-12-12 20:45）

- **归档**：新增调研与架构设计文档 [relationship_dynamics_survey_and_design.md](<./relationship_dynamics_survey_and_design.md>)；清理空转配置项 `hibernation_notify_admin_on_resume`，将 `max_inject_chars` 默认由 `380` 调优至 `550`。
- **核心交付**：新增 `core/relationship_engine.py`（5 阶关系 + 4 维连续轴 + 48h 后免休眠/断网惩罚衰减 + 冲突修复弧 + 公私域差异化投影引导），完成 `relation_evidence` 非破坏迁移与回填、高信任玩笑缓冲、睡眠偏好调制、`/habitat relation` 及 WebUI「主观校准」面板。
- **验证**：全库纯单测（66 项）+ 集成测试（6 项）**72 / 72 全过**；线上库平滑迁移后管理员 `2394211873` 自动晋升至 `偏爱` 阶段，Playwright 实机渲染关系轴与主观校准面板零报错。

---

## 二十四、v0.16.0 GM 自维护遥测（Phase 1）与独立顾问子智能体（Phase 2）（2026-12-12 22:48）

- **归档**：新增全四阶段架构与调研归档文档 [gm_observability_and_copilot_design.md](<./gm_observability_and_copilot_design.md>)（含 Phase 3 受控确认执行与 Phase 4 沙盒回放/因果导演完整方案）。
- **核心交付**：`core/gm_observer.py`（24h 遥测探针 + 指纹去重 `gm_issues` + `plugin_data/GM运行观察.md`）、`core/gm_advisor.py`（AstrBot 原生 `Context.tool_loop_agent()` 7 工具独立顾问 + 独立可选 `gm_provider_id`）、WebUI「GM 顾问与自检」页签与 `/habitat gm` 指令。
- **验证**：全库纯单测（69 项）+ 集成测试（6 项）**75 / 75 全过**；AstrBot `v4.30.2` OpenAI & Gemini ToolSet 导出校验通过，Playwright 实机渲染 GM 控制台与零 Token 遥测闭环零报错。

---

## 二十五、v0.16.1 参考图生图提示词覆盖 Bug 修复（2026-12-12 23:05）

- **问题根因**：`main.py` 在 `on_using_llm_tool("generate_image")` 中未检查 `use_context_images`/`reference_images` 与显式服装/背景词，导致带引用参考图并显式要求“深蓝紫星空裙装 + 白色珍珠画框”的生图也被强行切换为 `星澜_换装底模` 并追加 `软绵海盐睡衣` + `卧室角落 + 鲜果乌龙茶`。
- **修复方案**：新增 `analyze_generate_image_enrichment()` 与三开关解耦版 `build_scene_prompt()`，参考图/改图直接跳过全量保留原人设与提示词，外部创意场景绝不强塞居家角落与桌边食物。
- **验证**：全库纯单测（71 项）+ 集成测试（6 项）**77 / 77 全过**；热重载至 `v0.16.1`。

---

## 二十六、v0.16.2 移除被动拦截，独立显式工具 `take_wardrobe_photo`（2026-12-12 23:20）

- **架构修正**：被动关键词拦截仍存在漏判风险，故彻底删除 `on_using_llm_tool` 对通用 `generate_image` 的任何改写；新设独立专用工具 `take_wardrobe_photo`（显式参数 `include_home_scene` / `include_desk_props` / `aspect_ratio`），与通用 `generate_image` 职责完全正交。
- **验证**：全库纯单测（70 项）+ 集成测试（6 项）**76 / 76 全过**；热重载至 `v0.16.2` 并确认 `take_wardrobe_photo` 成功注册到宿主工具箱。

---

## 二十七、v0.16.3 修复 GM 子智能体 Pydantic 事件校验并归档食物物理效应与气候规划（2026-12-12 23:32）

- **问题根因**：`_GMReadOnlyEvent` 原先是鸭子类型桩对象，而 AstrBot `v4.30.2` 的 `AstrAgentContext` 使用 Pydantic dataclass 对 `event` 强校验 `isinstance(event, AstrMessageEvent)`，导致实机调用 `tool_loop_agent` 触发 `ValidationError`。
- **修复与归档**：令 `_GMReadOnlyEvent` 真正继承 `AstrMessageEvent`（覆盖 `send()` 保持零外发），修正 `.gm-msg` CSS `flex-shrink: 0`；在 `docs/gm_observability_and_copilot_design.md` 中将「实物/饮品/手工品的倒 U 形剂量曲线物理与情绪效应」与「季节昼夜温差 + Open-Meteo 免 Key / 纯函数双模天气系统」并入 Phase 3 / Phase 4 正式归档。
- **验证**：全库纯单测（70 项）+ 集成测试（6 项，含真实 `AstrAgentContext` Pydantic 校验）**76 / 76 全过**；清理上一条失败测试占位对话并热重载至 `v0.16.3`。

---

## 二十八、v0.16.4 GM 顾问全栈感知工具升级与运维手册同步（2026-12-12 23:55）

- **问题根因**：用户在 GM 对话框询问「原料与合成工坊」新增配方方法时，因 `docs/operations_manual.md` 停留在旧版五视图说明且 `gm_read_config_and_docs` 未检索 `README.md`/`CHANGELOG.md` 与代码/WebUI 前端，导致 GM 误判“当前版本无合成工坊”。
- **修复内容**：为 GM 顾问新增 `gm_inspect_space_modules` 与 `gm_search_plugin_source`（扩充至 9 个工具），在 `gm_get_system_snapshot` 附带 `subsystems_inventory` 目录并扩充 `gm_read_config_and_docs` 检索范围；同步更新 `docs/operations_manual.md` 补全「原料与合成工坊」新增配方字段与示例。
- **验证**：全库 **76 / 76** 测试通过（9 工具 OpenAI/Gemini Schema 校验通过）；热重载至 `v0.16.4`。

---

## 二十九、v0.17.0 GM 物性容器、违禁品拦截与分物质药代代谢（Step 1 / Phase 3A）（2026-12-13 00:35）

- **核心交付**：`core/item_catalog.py` + `SCHEMA_VERSION = 8`（`item_catalog` 表 + `state_physiology.substance_load_json`/`active_buffs_json`）、毒品/槟榔/香烟硬拦截、酒品微醺/醉意/宿醉特例、`inedible` 趣味恶搞物兼容、放宽 L1 与 L2 兜底，以及分物质半衰期代谢耦合 `BiorhythmEngine` 与 `AffectState`。
- **验证**：全库纯单测（73 项）+ 集成测试（6 项）**79 / 79 全过**；热重载至 `v0.17.0` 并确认线上 `item_catalog` 自动建表初始化完毕。

---

## 三十、v0.18.0 沙盒物理合成 2.0 与 GM 两阶段确认操作（Step 2 / Phase 3B）（2026-12-13 00:45）

- **核心交付**：`core/crafting.py` 升级为属性向量匹配 + 物理属性动态继承 + 槽位混搭/趣味翻车产物（`craft_from_slots`），补齐 `gm_propose_action` 第 10 工具、白名单强护栏与 WebUI「确认应用 / 暂不执行」卡片闭环。
- **验证**：全库纯单测（75 项）+ 集成测试（6 项）**81 / 81 全过**；热重载至 `v0.18.0` 且 Playwright 控制台无任何报错。

---

## 三十一、v0.19.0 四季昼夜与 Open-Meteo 双模气候引擎（Step 3 / Phase 4A）（2026-12-13 00:55）

- **核心交付**：`core/weather_engine.py`（默认空城市跑纯函数四季昼夜温差模拟，填入 `weather_city` 自动同步 Open-Meteo 免 Key 实时天气），全面耦合小屋光影、应季衣柜换装防冻与 `Projector` 非数值季节冷暖体感。
- **验证**：全库纯单测（78 项）+ 集成测试（6 项）**84 / 84 全过**；热重载至 `v0.19.0` 验证实机气候输出正常。

---

## 三十二、v0.20.0 WebUI 2.0、纯 SVG 可视化、logo.png 与 Phase 4 沙盒导演（Step 4 / Phase 4B）（2026-12-13 01:10）

- **核心交付**：生成 512×512 精美插件图标 `logo.png`；新增 `views/habitatConsole/charts.js`（情感轨迹波形、24h 方向环形图、物质代谢条、四维关系雷达）、顶部 World Pulse 脉冲栏、2~4 槽位自由合成台、物性字典图鉴与气候切换 UI；新增 `core/gm_sandbox.py`（What-If 反事实沙盒回放 + 第 11 工具 `gm_simulate_replay` + `WorldCausalDirector` 因果导演）。
- **验证**：全库纯单测（81 项）+ 集成测试（6 项）**87 / 87 全过**；Node 语法检查双端 JS 通过；Playwright 全页签暗/亮双主题渲染及 SVG 图表巡检 `PLAYWRIGHT_ERRORS: []`。

---

## 三十三、v0.21.0 液态玻璃海畔阁楼实景箱庭 WebUI 3.0 正式接入（2026-12-13 02:20）

- **核心交付**：正式将验收通过的高精四时（清晨/白日/黄昏/夜间）海畔阁楼箱庭、双形态 Q 版星澜贴纸（跨区走位 + 后端持久化 `60s` 冷却 `webui_head_pat`）、《流浪地球2》550W MOSS 壁挂监控终端、鼠标滚轮/触控板缩放拖拽、亮/暗自适应液态玻璃与 9 处实物功能抽屉完整接入 `views/habitatConsole/` 与 `plugin_api/web_api.py`。
- **验证**：全库纯单测（83 项）+ 集成测试（6 项）**89 / 89 全过**；热重载至 `v0.21.0` 后，在 AstrBot 真实 Dashboard iframe 内使用 Playwright 实测所有 7 张静态 PNG 资源均 200 加载（`naturalWidth > 0`）、滚轮缩放与贴纸防卡死拖拽、摸头入账、MOSS/厨房抽屉及明暗切换全部通过且 `PLAYWRIGHT_ERRORS: []`。

---

## 三十四、v0.21.1 前后端 51/51 动作全量对齐与缺失配置补全（2026-12-13 02:40）

- **问题核查**：对比旧版前端与 `plugin_api/web_api.py` 发现：新版前端把 `game_play`/`supply_preset`/`supply_run` 误写为不存在的动作名，且遗漏了 `store_pantry`、`place_item`、`craft_recipe_add/delete`、`catalog_upsert`、`wardrobe_add/delete/sync/photo_delete`、`set_game_model`、`set_sleep_mode`、`presence_sim_sleep`、`presence_ack`、`reset_arc` 与 6 项系统总闸开关（其中 `gm_patrol_enabled` 在后端 `toggle_switch` 中也缺分支）。
- **修复与加固**：补全后端 `gm_patrol_enabled` 开关分支，重构前端 9 大实体抽屉补全 100% 功能与全部分页控件，并在 `test_v21_diorama_webui_and_pat.py` 增加自动化正则契约测试 `test_03_frontend_has_100_percent_backend_action_parity` 杜绝再次掉映射；全库 **90 / 90 测试通过**。

---

## 三十五、v0.21.2 文档梳理更新与群友互动说明书指令（2026-12-13 14:55）

- **核心交付**：预渲染并固化 `assets/xinglan_guide_card.png`（1080×1520 星澜口吻群友互动图文指南），新增公开 `%互动说明` / `%星澜说明书` / `%怎么玩` 与 `/habitat guide`（`/habitat 说明书`）零开销发图指令；全面梳理更新 `README.md`、`docs/operations_manual.md` 与 `CHANGELOG.md` 对齐最新架构与 WebUI 3.0。
- **验证**：全库纯单测（86 项）+ 集成测试（6 项）**92 / 92 全过**；部署同步 `assets/xinglan_guide_card.png` 并热重载至 `v0.21.2`。

---

## 三十六、v0.21.3 全量数据结构键名核查与空面板修复（2026-12-13 16:08）

- **问题核查**：用户实机反馈 MOSS `双轨 CoT` 页签显示 `(0)` 为空。逐接口比对 `plugin_api/web_api.py` 后定位 4 处键名错配：`ev.digests.items` / `ev.peers` / `ev.audits.items`（实际为顶层数组 `ev.digests`、`ev.peer_contexts`、`ev.audits` + `ev.pagination`）、`hm.ingredients`（实际为 `hm.ingredient_items`）、`hm.placed_items`（实际嵌套于 `hm.corners[i].placed_items`）及 `o.date_str`（实际为 `o.ts_str`），同时补齐 `念头池` 与 `自写技能` 展示。
- **验证**：新增 `test_04_frontend_payload_keys_match_backend_schemas`，全库 **93 / 93** 测试通过；Playwright 实机点击 `双轨 CoT`（摘要/多群/CAS）、`Issue 与观察`、`工坊与配方`、`海天窗台` 与 `软垫小窝` 全部验证非空零 `"undefined"` 且零报错。

---

## 三十七、v0.21.4 顶栏防重叠、天气全文展示与专属 Logo 图标修复（2026-12-13 17:52）

- **问题核查**：用户实机截图标注顶栏存在 3 处排版缺陷：① `.brand-cluster` 固定 `max-width: 340px` 且子元素溢出未包裹，导致 `同步时间` 与 `饱腹` 胶囊碰撞重叠；② `#top-subtitle` 单行 `ellipsis` 加上长好感昵称挤占，使天气文案在 `多...` 处被截断；③ 顶栏图标仍显示占位「星」字而非专属 `logo.png`。
- **修复与验证**：将 `logo.png` 引入 `views/habitatConsole/assets/logo.png` 并渲染为头像图标，重构 `.hud-float-top` 弹性防重叠布局与完整天气副标题显示，精简顶栏好感昵称；Playwright 实测验证 `brand-logo-img` 正常加载、`sync-pill` 与 `hud-vitals` 零几何重叠、`top-subtitle` 零裁剪溢出，全库 **93 / 93** 通过后热重载上线至 `v0.21.4`。

---

## 三十八、v0.21.4-alpha 双分支规范落地与 Batch-1 隐患加固（2026-12-13 20:30）

- **分支策略确立**：新建 `xinglan` 分支承载自用完整专属版本（统一标注 `-alpha`）；保留 `main` 分支后续承接去定制化通用发行版（统一标注 `-beta.x`）。
- **隐患修复**：① `config_utils.py` 新增原生宿主对话模型三级自动兜底与真实串行备选重试 `call_llm_with_safe_fallback`（接入全 7 处 LLM 调用点）；② 补全 `requirements.txt`（`Pillow>=10.0.0`）与 Linux/Docker CJK 字体兼容；③ `autonomous_loop.py` 优先使用官方 `context.get_db()`；④ `main.py` 改为多步工具回合累加留存 `reasoning_content`；⑤ `quiet_resolver.py` 加一次性告警防刷保护，箱庭舞台比例锁定 `1100×703.6`。
- **验证与发布**：全库 **97 / 97** 测试通过（91 单元 + 6 集成），热重载实机 `v0.21.4-alpha` Playwright 零错通过，推送 `xinglan` 分支及 `v0.21.4-alpha` GitHub Release。

---

## 三十九、v0.21.5-alpha 冷启动评估器自愈与头像在线点语义解耦（2026-12-13 23:58）

- **问题根因**：用户发现 QQ 在线时顶栏头像却亮红点。实机查 `astrbot.log` 确认 AstrBot 在 `23:00:58` 先加载插件、后加载供应商，导致启动瞬间的 `get_provider_by_id` 返回 `None` 并使 `_extractor_health` 永久卡死在 `unavailable`，同时前端把评估器状态直接画成头像“离线红点”。
- **修复与验证**：新增 `on_plugin_loaded` 与 10 秒节流自愈 `_refresh_extractor_health()`（直接静默查 `inst_map` 防刷警告），并将头像角标 `#health-dot` 解耦回真实的 NapCat 协议在线态、评估器状态移交底栏独立提示；全库 **98 / 98** 通过，热重载实机确认 `extractor.available=true` 与头像绿点回归。

---

## 四十、v0.21.6-alpha GM 单轮步数可配与对话窗口 Agent 化升级（2026-12-14 00:25）

- **问题回答与优化**：查明原先 `GMAdvisor` 硬编码 `max_steps=8, tool_call_timeout=20`；现将 `gm_max_steps`（默认提高至 `16`，支持 `4~40`）与 `gm_tool_call_timeout`（默认 `30s`）接入配置表与 MOSS 终端快捷下拉。同时重做 MOSS 对话窗：默认滚动置底最新轮次，新增轮次分组、顶部轮次跳转框/上下步进、右侧竖向定位轨（带 Scroll-Spy）与悬浮「↓ 回到底端」按钮。
- **验证与发布**：全库 **101 / 101**（95 单元 + 6 集成）通过，Playwright 实机验证默认置底与控件正常，热重载并发布 `v0.21.6-alpha` Pre-Release。

---

## 四十一、v0.21.7-alpha 16 张实景大背景、5 种天气特效与实时天气同步修复（2026-12-14 10:20）

- **问题根因**：纯 CSS 渐变背景单调；且原 `app.js` 把季节与天气混为 4 个桶（导致如天津实测冬季晴朗仍飘雪花），同时 `Open-Meteo` 仅在自主环每 45 分钟轮询一次，且 `advance_home_state` 漏传 `config` 导致同步不及时。
- **核心交付**：基于 `gpt-image-2.6-sunburst` 锁定透视生成 `4季节 × 4时段` 共 16 张 WebP 海湾实景大背景（约 4.4MB）；新增 `weather_kind`（`clear/cloudy/rain/thunder/snow`）及启动/WebUI 15 分钟节流与 `weather_sync` 同步动作；前端实装白天阳光/夜晚月光、阴天压暗蒙版、雨天水花、雷阵雨随机分支闪电与雪天特效，底栏改为时段×季节×天气三轴独立控制。
- **验证与发布**：全库 **104 / 104**（98 单元 + 6 集成）通过；Playwright 实机验证 WebP 大背景 200 加载与天象切换正常，热重载上线并发布 `v0.21.7-alpha` Pre-Release。

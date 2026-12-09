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

---

## 二、M0 测试与实机验证数据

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

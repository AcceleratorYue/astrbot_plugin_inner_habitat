# astrbot_plugin_inner_habitat

面向 **AstrBot `v4.30.2+`** 的**“内生情感与虚拟生活空间”**复合功能插件。

## 核心设计理念

1. **CoT / 语境双轨评估 + 非数值动力学**：不依赖固定好感度表或单一词典匹配，结合 *AppraiSal* 显著切面提取、*HitEmotion* ToM 归因、*Explicit State Dynamics* 双尺度惯性/滞回以及异稳态负反馈调节。
2. **真实生活空间与 GM/Actor 分离**：以 `D:\XingLan_Space` 为栖居根目录，SQLite 事件账本为唯一事实源（SSOT），`GLANCE.md`、`生活/桌面.md`、`生活/信箱/`、`生活/物件/` 为可删除重建的衍生投影；外部投喂与动作仅结算客观物理事实与可供性（Affordances），绝不替角色预设感受。
3. **无预设剧本的内生自主环（M3）**：基于 *CHI 2025 Inner Thoughts* + *PIANO* + *Sleep-time Compute*，经由独立隔离会话的 `wake_main_agent(..., source="background_task")` 自由决定独处整理还是跨窗交流。
4. **严格保护前缀缓存与多插件共存**：`on_llm_request` 仅向 `extra_user_content_parts` 追加 `TextPart(...).mark_as_temp()`，不改动 `system_prompt` 与 `contexts`。

## 文档与证据链

- 调研与学术文献/实机核验证据库：[docs/evidence_and_literature_survey.md](docs/evidence_and_literature_survey.md)
- 完整架构设计方案（v0.2 复核定稿）：[docs/architecture_v0.2.md](docs/architecture_v0.2.md)
- 开发实录、真实阻碍与实测数据留档：[docs/dev_log_and_blockers.md](docs/dev_log_and_blockers.md)

## 当前进度

- **M0（`0.1.0` 已验证）**：空间 SSOT、幂等衍生投影重建、`functional_provider_id` 自检、零缓存破坏临时注入与管理指令（`/habitat status|glance|rebuild|ab|test_event`）。
- **M1（`0.2.0` 已验证）**：双轨 `ThinkPart.think` + 语境评估萃取器、非数值张力动力学与异稳态调节、异步 `turn_seq` CAS 提交、Digest-only 落盘与 `/habitat mood` 指令。
- **M2（`0.3.0` 已验证）**：M1.1 多群 ToM/分寸隔离 + 显式 `%`/`/mail_item` 指令 + 平台身份锚定两级漏斗自然语言动作解析 + `space_interact` / `space_write_trace` / `inner_thought_manage` / `recall_peer_context` 4 项工具。
- **M3（当前 `0.4.0`）**：独立 `autonomous_cid` 隔离（`db.create_conversation`）+ `background_task` 自由自主环 + 管理员来信 `stop_signal` 让路 + `OutboundFloodGuard` + `/habitat auto|wake`。

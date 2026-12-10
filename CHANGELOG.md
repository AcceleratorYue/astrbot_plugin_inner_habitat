# Changelog

## 0.2.0 (2026-12-10)
M1 双轨 CoT 评估、非数值动力学与异步 CAS 闭环上线。

### 变更记录
- 新增 `core/cot_extractor.py`：在 `on_agent_begin(100)` 标定本轮消息切片起点，在 `on_llm_response(120)` 抢先暂存 `reasoning_content`（早于 `suanle_bushuo(90)`），并在 `on_agent_done(-100)` 从 `run_context.messages` 本轮切片中采集明文 `ThinkPart.think`（跳过仅含 `encrypted` 密文块），形成 `cot` + `overt_appraisal` 双轨采集。
- 新增基于 *AppraiSal* + *HitEmotion ToM* + *Gandhi/Tak* 去偏的评估萃取与校验器：强制非数值关切增量、出处锚点校验、禁止平均抵消张力、失败自动重试 1 次及 3 连败熔断器。
- 新增 `core/affect_engine.py`：双时间尺度（快 EMA 2.5h + 慢动量滞回 18h）张力场、未了债务（16h）、*FadeMem* 冲突竞争、*APE* 预测误差再巩固与 *Caria & Pezzulo* 异稳态负反馈调节器（防止负向回声环失控）。
- 完善 `core/memory_field.py`、`core/space_gm.py`、`core/projector.py` 与 `main.py`：持久化单调 `turn_seq` CAS 提交、Digest-only 落盘（`内景/判断摘要.jsonl` 绝不存裸 CoT）、跨群物件提示上限（`max_cross_group_seen=3`），并新增 `/habitat mood` 指令。
- 补全 `tests/test_m1_offline.py` 7 项离线回归，与 M0 共 14 项全过。

## 0.1.0 (2026-12-10)
M0 基础设施与零破坏注入底座上线。

### 变更记录
- 初始化仓库并同步项目证据层（`docs/evidence_and_literature_survey.md`）与架构设计方案（`docs/architecture_v0.2.md`）。
- 实现 SQLite WAL 唯一事实源（`core/memory_field.py`）：覆盖空间事件、消费状态表、物件实体、生理节律、双尺度情绪状态（含单调 `turn_seq` CAS 预留）、体验记忆与客观人物物证表。
- 实现 `D:\XingLan_Space` 空间管理器（`core/space_gm.py`）：安全隔离现有资料，幂等生成并可完全重建 `GLANCE.md`、`生活/桌面.md`、`生活/身体与节律.json`、`生活/信箱/`、`生活/物件/`、`内景/人.json` 与 `内景/念头池.md`。
- 实现零缓存破坏投影器（`core/projector.py`）：仅通过 `extra_user_content_parts` + `TextPart(...).mark_as_temp()` 注入 `<=380` 字去数值化内景块，绝不修改 `system_prompt` 或 `contexts`。
- 实现 `functional_provider_id` 启动自检与回退链解析（`core/config_utils.py`）。
- 补全 M0 离线单测与投影重建/缓存不变性验证，记录实机障碍与实测数据（`docs/dev_log_and_blockers.md`）。

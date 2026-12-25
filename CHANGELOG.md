# Changelog

## 0.24.0-beta.2 (2026-12-25)
设定忠实度复核修正版（`main` 公开通用发行版）：恢复被上一版误收窄的原插件设计设定（保留真实的烧钱防护与防刷修复），并补齐防刷覆盖盲区。

### 纠正上一版误改的设定（对照设计文档与操作手册核对）
- **`recall_peer_context` 恢复原「跨对象熟人近况回忆」设定**（依据 `docs/architecture_v0.2.md:242`「补齐自主回合跨对象记忆（群场景绝不泄漏私聊秘密）」与 `docs/operations_manual.md:150` 群/私域隔离）：私聊与自主跨窗查询仍可跨会话检索关于目标熟人的记忆，群聊非主人仍严格限定当前群且排除私有记忆；同时**保留 SQL 层群会话与可见性条件下推**（放在 `LIMIT` 之前），解决旧版先全库取前 N 条再 Python 过滤导致群聊经常被最新私聊挤空、捞不到本群记忆的真实技术 bug。
- **恢复空间互动冷却的管理员豁免**：`InteractionRateLimiter` 默认 `exempt_admin=True`（对齐 `docs/operations_manual.md:65`「普通成员冷却（管理员不受限）」）；而**好感/摸头/赠礼硬防刷仍保持管理员不豁免**（走独立的 store 级持久化防刷函数，不接收 admin 参数）。
- **保留 CoT 双轨评估原特色**：`appraisal_include_cot` 默认恢复 `True`——仅在配置了可用抽取模型（或显式允许借用宿主功能模型）时按原设计进行 CoT 双轨评估；未配置抽取模型走本地零费用兜底时仍完全不外发 CoT、零付费调用。
- **离线本地兜底不冻结日常陪伴熟稔度**：本地零费用兜底回合在 CAS 提交成功后仍正常入账一次基础聊天互动（`touch_relation_on_chat`），不再让未配置抽取模型的用户日常聊天关系计数彻底停走；关系轴精评（`judged_count`）仍只对真实 LLM 评估执行。
- **恢复「兑现约定推动信任」机制**：原先为防谎报把所有 `resolve` 一律不给 `trust`，现改为**真实核对本轮前已有 `open_loops` 匹配上后才传 `verified_loop_resolution=True`**（模型空口谎报 `resolve` 不给信任，真兑现约定照常奖励）。
- **恢复 L2 实时耦合等待**：还原 `on_llm_request` 对后台 L2 的 2.2s `shield` 等待（设计文档写明让本轮空间互动结果直接可见；烧钱放大已在上游由先扣限流与 single-flight 闸根治）。
- **恢复轻量游戏模型默认开启**：`game_llm_commentary_on_percent` 与 `game_gomoku_llm_on_percent` 默认恢复 `True`（保留轻量游戏台词/选点乐趣），但沿用 60s 冷却与 `call_llm_with_safe_fallback` 单次请求硬顶（绝不跨模型链放大）。
- **GM 物性推断默认保留 + 模型借用硬门禁**：`item_profile_llm_enabled` 默认恢复 `True`，同时在 `_refresh_gm_provider` 加严守卫——未显式配置 `gm_provider_id` 且未允许借用宿主模型时，GM 不会偷偷回退借宿主功能/主模型链，而是安全跳过 LLM 使用本地启发式物性卡（`heuristic_fallback_profile`）。
- **关系 `peak_stage` 重逢折扣按文档精确恢复**：恢复「回落重逢找回昔日默契」的折扣，但**严格只在当前阶段低于历史峰值阶段（`in_reunion`）且不超过原峰值时生效**（初次冲上峰值或已在峰值绝不打折），仍受最短驻留与有效互动活跃秒数门控。
- **`estranged`（久别生疏）与 `strained`（受伤别扭）区分恢复**：按 `relationship_dynamics_survey_and_design.md` 恢复 `estranged` 在真实非触摸重逢对话时自然解冻为 `steady`（`test_v15` 恢复原断言）；同时保留防刷——**摸头/身体触摸绝不解冻 `estranged` 也绝不给 `strained` 加修复进度**，受伤弧仍只能靠真诚语言道歉与暖意台阶修复。`trust` 半衰期慢衰减、阶段双阈值防震荡与载荷活跃门槛保留。

### 防刷覆盖盲区补完
- **自然语言摸头不再绕过摸烦防刷**：非标准 `item_key` 的摸头/揉脑袋/轻拍/顺毛等自然语言触摸动作（按 `display_name` 关键词与动作类型识别）同样进入持久化摸头信用冷却与「10 分钟 ≥4 次摸烦躲开」判定。
- **非食用心意小物「收下」也计入赠礼，且每件物品只入一次账**：贝壳风铃、手作饰品等 `inedible` 心意小物在被摆放/收进储藏或收藏（`place` / `store_pantry` / `store` / `collect`）时，视同「收下」给原送礼人计一次赠礼心意，同样受每日/每周满额与口味矩阵上限约束；在 `physical_props_json` 原子持久化 `gift_credited` 标记，同一份多份食物分几次吃、或同一件摆件反复挪动位置都**只入一次账**，彻底堵死刷次数。

## 0.24.0-beta.1 (2026-12-25)
稳定性与费用安全专项修复版（`main` 公开通用发行版；纯 bug 修复与旧逻辑校正，无内核重写；数据库自动增量补列、向前兼容，无需手动迁移）。

### 后台付费 API 防偷烧与预算笼子（重点修复）
- **杜绝空抽取模型偷用宿主付费模型**：新增 `allow_host_model_for_extraction`（默认 `False`），`extractor_provider_id` 留空时不再借用宿主 functional/主聊天付费模型，改走零费用本地规则评估兜底（`local_fallback_appraisal_result`）；即使旧配置为 `extraction_mode=every_turn` 也不会偷烧付费 API；显式打开 `allow_host_model_for_extraction=True` 或填写专用轻量 `extractor_provider_id` 才走模型评估。
- **单次评估调用硬上限（消灭 6 次放大）**：`call_llm_with_safe_fallback` 改为逐候选单次调用（禁止把 `fallback_provider_ids` 交给宿主跨链盲重试），401/403/402/400/额度不足等不可重试错误立即失败不换家，`429`/超时最多换 1 家；`run_appraisal_extraction` 仅在「返回文本但 JSON 解析/Schema 校验失败」时最多纠偏 1 次（共享请求预算硬顶 `max_total_requests≤2`，网络/鉴权错误绝不重试）。
- **持久化预算与冷却**：新增小时/日抽取额度（`appraisal_max_per_hour=30`、`appraisal_max_per_day=120`）落盘到 `runtime_meta`；`ProviderCooldownGuard` 对 401/403 冷却 30 分钟、429 冷却 5 分钟并持久化到 SQLite（重启仍有效）；`evaluate_autonomous_turns=False` 默认自主环回合不触发回合后付费评估，`appraisal_include_cot=False` 默认不外发整段裸 CoT。
- **L2 自然语言 / 视觉先扣限流再调模型**：修复原来「先调 LLM/VLM 后 `check_and_consume`」导致并发 10 条全过闸只入账 1 条白烧 9 次的漏洞；接入 `LocalActionRateGuard`（同会话同用户 single-flight 在飞闸 + 小时配额原子预扣，重启持久化，非缓存快路径失败退回额度）与提前执行的 `InteractionRateLimiter`（默认不再豁免 admin 频率冷却）；`on_llm_request` 等待后台 L2 任务从 `shield 2.2s` 降为不阻塞主模型的非 shield `0.35s` 短等。
- **真 CAS 与关系计数后入账**：修复 `commit_affect_cas` 从不比较 `base_state_version`、`now - updated_at` 只测计算后几毫秒导致过期判断永不触发的问题——新增 `task_started_at` 真实任务起点过期判断（默认开启跨会话旧基线 rebase 合并避免互相覆盖情绪字段，另支持 `strict_version`）；`touch_relation_on_chat` 和关系轴评估从「调 LLM 前预加」移到「LLM 评估成功且 CAS 提交成功之后」，本地兜底不乱加关系好感。
- **做梦与外部 LivingMemory 隐藏付费链治理**：`run_dream_consolidation_cycle` 改为先占位幂等 + 先完成核心 DB 提交再写文件投影（文件写失败只告警不重跑 LLM，CAS 失败不写文件/念头/刻痕；异常释放占位）；手动 `force` 做梦新增持久化冷却（`dream_force_cooldown_sec=1800`、命令与 WebUI 共用 `run_manual_dream_guarded` 且锁忙不占冷却）；默认关闭外部 LivingMemory 私有维护器联动（`dream_lm_maintenance_enabled=False`，阻止外部记忆插件在其内部偷偷调用付费 LLM），手动显式开启也限 20h 最小间隔。
- **修复做梦读取 LivingMemory 时间类型与跨会话泄漏**：原 SQL 将 epoch 浮点秒直接与 ISO 文本 `created_at` 比较导致全库历史都被误判为「最近 24 小时」——改为统一 epoch 数值提取比较并排除已删除/私有跨会话记录，限制条数。
- **GM 巡检默认纯本地模板**：`gm_auto_llm_summary=False` 默认定时巡检 0 LLM；开启后仅高优严重度异常（排除纯 `info` 提示）且异常指纹变化时才总结；手动 `force_llm` 限 ≤1 次请求并有 60 秒冷却与显式模型校验。新物品物性推断 LLM（`item_profile_llm_enabled`）默认关闭；`%`游戏 LLM 吐槽（`game_llm_commentary_on_percent`）与 LLM 五子棋选点（`game_gomoku_llm_on_percent`）默认走本地算法/模板，显式开启也加 60s 冷却、禁宿主跨链 fallback 且游戏 `%` 指令加防刷屏频率上限。
- **视觉 L2 缓存投毒修复**：视觉缓存区分「上下文键（图+发送者+会话+@）」与「物性键」，跨用户/跨群命中物性缓存时不再继承他人的「已投喂接受」结论（按当前消息本地意图重算，防止别人缓存结果替他人送礼入账）。

### 状态系统：合并 Bug、`managed_by` 双轨分离与离线真实结算
- **`_upsert_effect` 不可变 copy-on-write 与 MC 合并规则**：入口深拷贝卡片对象，绝不原地改调用方列表或卡片字段；合并身份改为 `(effect_id, managed_by)`——**高等级覆盖新等级与时长、同等级到期取 `max`、低等级直接忽略不续命**（彻底删除旧版低等级把高等级剩余时间拉长一半的错误公式）。
- **`managed_by` 双轨不打架**：区分 `pk_concentration`（血药浓度分档驱动）与 `direct_apply`（直接时间 Buff / 派生后劲 / 饱腹卡）；PK 浓度同步只管理 PK 浓度卡，**绝不删除或覆盖同名的直接时间 Buff**（喝一口直接触发的心悸不会被浓度同步立刻抹掉，同名两轨可独立并存互不影响）。
- **浓度分档持续同步 + 阈值单一真源 `BAND_SPECS`**：PK 浓度卡在浓度仍处档位时按当前负荷持续续租/升降档（不再固定 5400s 到点消失而血浆仍超标）；`ingest_with_effects`、`step_pk_and_effects` 与 `evaluate_effects` 共用同一套浓度分档阈值（修复旧 `tipsy 6~19`、`sugar 45`、`spice 2.2`、`cold 1.6` 阈值漂移）；`evaluate_effects` 拆分 direct 与 PK 来源叠加（彻底去掉 `if live_effs` 因身上有无无关卡如「满足饱腹」导致效果跳变的逻辑）；茶氨酸缓冲/冷刺激解辣写入**持久化拮抗抑制窗**（防下一轮浓度同步把降下去的卡等级立刻拉回去）。
- **离线真实跨阈结算（`peak_tracker` 持久化）**：按 0.15h 物理积分小片精确记录跨阈时刻 `t_cross` 与周期峰值 `_cycle_peak_*` / 历史峰值 `peak_*`，宿醉 `hangover`（`t_alc_cross + 7200s`）与糖晕 `sugar_crash`（`t_sugar_cross + 3600s`）按真实跨阈时刻生成并在窗口内保留、窗口结束后自然消失——离线 10 小时回来宿醉早在几小时前结束就绝不「早上一醒来才新长 2 小时宿醉」，10h 大步与 600×1 分钟小步一致，峰值与抑制窗持久化到 `runtime_meta.pk_peak_tracker_json` 重启不丢。
- **生理小修复**：`extra_hydration_drain` 按实际 `dt_hours` 积分（不再只扣 `min(1, dt_hours)` 一小时量）；纯喝水不再刷新 `last_feed_at` 触发「刚吃饱」错觉；吃喝份数按剩余可食用份数 `min(requested, remaining)` 夹紧（剩 1 份不再算 20 份药量）；`thermal_body_offset` 状态热偏移以幂等差额法接入体感体温（暖胃/辣意/冰爽真正有温度手感）；`mood_effects["comfort"]` 字段接入心情涟漪并在写回时递增 `state_version`。

### 情绪场与人物关系：三层情绪优化、四维衰减/双阈值与硬防刷
- **三层情绪（Sims 4 Moodlets × RimWorld Thoughts 思想）**：底层 12h 慢滑底色 `baseline_mood`（`security`/`sleep_debt`/`comfort` EMA 回归基线）→ 中层 `fast_tensions` Moodlet 卡权重（支持生理异常通过 `physio_bias` 只偏置已有紧张度与底色，**不重复生成额外焦虑卡**；`show_icon=False` 内隐项只参与内部计算不在可见卡列表弹出）→ 表层主导情绪（软上限平滑压缩 + 正负极性竞争 + **3 分钟最短驻留 + 双阈值迟滞 gap** 防每分钟横跳）+ **非致死情绪过载保护**（过载时削减恶性堆叠并温和收敛表达为 `tone_only`）。
- **情绪动力学局部 bug 修复**：中性 appraisal（`is_emotionally_neutral=True`）不再因 `prev_check="sharp_gap"` 凭空生情绪债务；`revise` 无匹配时不再覆盖 `open_loops[0]`，命中时保留 `original_summary`/`created_at` 并追加 `revisions` 版本链；废除「共享 7 个连续汉字就判重复」改整体相似度+长度比阈值；`project_decayed_view` 衰减后重算 `allostatic_load` 并清除过期调节文案；简报批露改为固定排序 + `mood_brief_max_chars=300`（220–360）**整句装箱**（绝不半句硬切）且绝不动 `system_prompt`。
- **四维关系与阶段双阈值**：`trust` 补上慢速半衰期衰减（28 天，受宽限期与 blackout 豁免及保底约束）；删除 `peak_stage>=挚友` 后阈值永久打 `0.78` 折的自我加速 bug，新增 `evaluate_stage_hysteresis`（单步晋升、低阶 6h/高阶 24h 最短驻留、`T_down=0.86*T_up` 降阶迟滞、本阶有效互动活跃时长门槛、历史 `pinned_min_stage` 保底，新增 `stage_since`/`active_seconds_in_stage`/`last_active_day_key` 增量列持久化）；游戏/手作互动同步刷新 `last_seen_ms`；修复 `estranged` 一次聊天立即洗白为需累计 4 次真实非触摸互动才恢复；模型口头 `open_loop_action.op="resolve"` 未经实际核实匹配不再白加 `trust`。
- **硬防刷（全部持久化，管理员身份一律不豁免）**：
  - **送礼/投喂「实际吃下才入账」**：投递/邮件到达只建溯源档案行（`feed_count=0`、好感轴零增长），真正在 `consume_event` 被吃下/喝下时才把好感结算给**原送礼人 `sender_id`**；应用口味标签矩阵与同款递减、每日满额 1 次（后续部分递减）与每周满额 2 次上限（同周第 3 次起 0 收益），冷却不跨群重置。
  - **摸头持久化信用冷却与「被摸烦了躲开」**：90s 信用冷却、2h 窗口递减曲线、每日 8 次计信用上限；**10 分钟内原始摸头尝试 ≥4 次**立即触发持久化「被摸烦躲开」（默认 20 分钟内摸头 0 好感收益，体温 `touch_trace` 提示躲开护头），重启后冷却与厌烦状态仍在；**管理员 QQ 同样受限不豁免**。
  - **摸头绝不算道歉**：从 `_APOLOGY_WORDS` 移除 `"摸摸头"`/`"抱抱"`/`"哄"` 身体动作词，动作/触摸类事件永不置 `is_apology`、永不加 `repair_progress`，道歉弧只能靠真诚语言道歉积累。
- **Gossip 与隐私/权限正交**：内置 MC 风格 `can_propagate_gossip`/`relay_gossip_step`（**先检查 `never_gossip` 与同群 `scope_id` 边界再做随机掷骰**——拒绝路径 RNG 调用数为 0；最多 3 跳、随跳数与时间衰减、只影响话题权重不改长期信任）；修复 Projector 把全局 `emotional_debt` 私聊冲突摘要泄漏到群友/陌生尾块的问题（加 `allow_global_loops` 守卫）、群聊隐藏宿主协议端/设备掉线细节；深睡「亲近豁免」仅限私聊，好感/阶段再高也不授予 MEMBER 管理权限。
- **工具隐私与注入防护**：`recall_peer_context` 修复非管理员**私聊**也能跨会话检索他人 LivingMemory 私聊记忆的漏洞（非 OWNER 私聊一律 SQL+内存双保险限定当前 `scope`）；`inner_thought_manage` 对非私聊管理员调用者改为 `source="external_request"` 绑定来源（杜绝群友输入伪装成角色自身 `self` 念头回流主人私聊的提示注入，且访客不能划掉角色私人念头/查看全量私人念头）；生图工具尊重 `wardrobe_image_sync` 开关，外部透传 `is_admin` 改为严格宿主 `event.is_admin()`，LLM 工具调用非管理员有默认 120s 冷却。
- **WebUI 安全**：`post_action` 对 `run_dream`、`wake_once` 和带 LLM 的 `gm_patrol_now` 强制校验 Dashboard JWT `username`（OWNER 白名单），非 OWNER 返回 403；Web 手动 GM LLM 巡检 `force_llm` 默认改为 `False`（纯本地 0 API）。

## 0.23.1-beta.2 (2026-12-22)
**插件市场日志规范合规修复**（`service_compat.py` + 全仓合规测试覆盖扩展）：
- **修复 `service_compat.py` 使用内置 `logging` 模块问题**：移除 `import logging` 与 `logging.getLogger("astrbot")`，严格改为 `from astrbot.api import logger`，并将 4 处日志调用改为 f-string 格式以与 AstrBot 宿主 logger 一致。
- **扩大自动化合规检查范围 (`tests/unit/test_v21_6_beta_generic.py`)**：将 `import logging` / `from logging` / `logging.getLogger` / `urllib.request` / `requests` 扫描扩展到根目录全部业务 `.py` 文件（含 `service_compat.py`、`service_protocol.py`），避免后续新增顶层模块漏检。

## 0.23.1-beta.1 (2026-12-22)
**WebGL 3D 沙盒箱庭室外实景与天穹重磅升级**（彻底解决雨雪漏进室内、季节表现偏弱、云层敷衍与背景空洞问题；保持零外部依赖、零 SVG、零私有配置）：
- **修复雨雪穿透室内与 2D 叠层遮挡 (`views/habitatConsole/scene3d.js`, `app.js`, `styles.css`)**：
  - WebGL 3D 模式下停用覆盖全屏的 2D `#weather-canvas` 与 `.weather-fx-overlay`，所有天象、云层、雨雪与雷电统一走 3D 渲染管线；
  - 新增 `ROOM_EXCLUSION_XZ`（`-4.40..4.40 × -3.35..3.65`）严格室外裁剪柱，雨滴、雪花、春樱花瓣与秋枫落叶仅分布在室外街道、屋顶、庭院与远处坡地上，**彻底杜绝雨雪落入室内或遮挡家具与角色**。
- **程序化 WebGL 天穹 + 3D 太阳 / 月亮 / 星空 (`views/habitatConsole/scene3d.js`)**：
  - 新增独立全屏 WebGL Sky Dome Shader，随视角旋转呈现四时段天顶→地平线渐变、大气散射光晕、阴雨雾霭压暗及夜间闪烁星空；
  - 实模化 3D 太阳（多层光晕 + 晴朗/多云旋转光芒）与 3D 月亮（带环形山明暗与月牙阴影弧、冷银光晕），并联动海面波光与远景山峦。
- **室外街景模型与鲜明四季场景 (`views/habitatConsole/scene3d.js`)**：
  - 围绕小屋扩建完整沿海街景：石板人行道、沥青车道（虚线+斑马线，雨天高光湿润反光与水洼涟漪）、自动夜间亮灯的路灯、带三角坡顶/遮阳棚/亮灯窗与袅袅炊烟的 3 栋邻里小屋、木长椅、红邮筒、白栅栏、窗外四季花箱、海湾帆船与旋转光束小灯塔；
  - 四季外观鲜明区分：**春**（粉樱树冠+花坛+室外飘樱）、**夏**（浓绿树荫+黄花+帆船碧海）、**秋**（橙红金枫树+落叶环+南瓜堆+飘枫）、**冬**（积雪松树+屋顶/窗台/人行道/邮筒/远山雪冠+雪堆）。
- **雕塑级多层 3D 体积云与分天候真实云量 (`views/habitatConsole/scene3d.js`)**：
  - 每朵云由 7~10 个高低错落球团组成，配合底部平坦暗面与顶部受光高光，并随清晨/黄昏/夜间动态染霞；
  - 6 种天气云量严格拉开梯度：`晴`（1 朵远景薄云，`8%`）< `多云`（4 朵蓬松白云，`35%`）< `阴天`（8 层厚重灰云，`74%`）< `雪天`（9 层银灰雪云，`82%`）< `雨天`（10 层暗蓝雨云，`90%`）< `雷阵雨`（13 层黑沉积雨云，`98%`，含室外 3D 分叉闪电）。
- **视角适配与单文件预览升级**：
  - 调整默认全景机位（`yaw=-0.46, pitch=0.28, dist=22.0`），兼顾室内家具操作与室外街景/天象完整视野；抽屉打开时沿相机水平右轴平移。

## 0.23.0-beta.1 (2026-12-22)
**公开通用版功能全面对齐自用版 `v0.23.x` + 全新零依赖原生 WebGL 3D 沙盒/箱庭控制台上线**（保持完全通用化，零硬编码角色名/私人配置）：
- **外部气象 × 室内微气候（HVAC/窗控）× 沙盒体感耦合 (`core/home_space.py`, `core/weather_engine.py`, `core/wardrobe.py`, `tools/habitat_tools.py`)**：
  - Open-Meteo 气象快照与四季模拟新增 `humidity_pct` / `cloud_cover_pct`；室内引入一阶 RC 热力学/湿度平衡模型，支持 `auto / heat / cool / off` 空调控温（`16~30°C`）与 `closed / cracked_vent / open` 三档窗扇调控；
  - 实装雨露湿气积聚/烘干、穿堂风告警、饮食冷热体核偏移（热食暖身/冷饮降温）、服装 `thermal_clo` 保暖系数联动自动换衣、以及室温×容器腐坏倍率。
- **沙盒化统一物品、6 容器储物与永久图鉴系统 (`core/storage_engine.py`, `core/item_catalog.py`, `core/memory_field.py`, `core/crafting.py`)**：
  - 统一 `ItemResolver`（MC 式 `namespace:id` 与 `#tags`），扩展违禁爆炸物拦截与角色自名防递归投喂；
  - 完整落地 6 大容器（`desk` / `fridge(pantry)` / `dimension_vault` / `corners` / `mailbox` / `trash` 5 格撤销缓冲）、同名栈自动堆叠、奇物隔离收纳、跨容器合成检索、摆件拆解回收（`salvage_decor`）、永久 `item_codex` 图鉴与 `%仓库` / `%图鉴` / `%垃圾桶` / `%开窗` / `%关窗` / `%透气` / `%空调` 指令。
- **双室药代动力学（PK）× Minecraft 状态效果体系（PD）(`core/models.py`, `core/item_catalog.py`, `core/biorhythm.py`)**：
  - 完整同步 `gut_depot -> plasma` 双室吸收、4 类消除动力学（酒精零级线性 `8.5ml/h`、咖啡因/茶氨酸 MEC 截止、糖分双相脉冲、TRP 瞬时通道）；
  - 上线 12 种带等级（`I`/`II`）、倒计时进度条、双相后劲（`宿醉微恙` / `糖晕犯困`）与真实解毒拮抗的 `StatusEffectInstance` 状态效果；顶栏胶囊与软垫小窝抽屉同步升级为 MC 效果栏卡片 + 双室 PK 条。
- **全新 WebGL 3D 沙盒/箱庭控制台 (`views/habitatConsole/scene3d.js`, `index.html`, `styles.css`, `app.js`)**：
  - 移除内置 2D SVG 房间与角色贴图，使用 **零外部依赖纯原生 WebGL1/2** 构建等轴测 3D 浮空阁楼箱庭：含木地板、开窗动画、空调出风与 LED、厨房/冰箱/炖锅、次元仓库宝箱、书架、拍立得墙、电闸、GM 观测终端脉冲灯、衣柜全身镜、棋牌圆桌、软垫小窝与床头暖灯、以及会在 5 角落间平滑走动、摸头跳起挥手的 3D 伴侣角色；
  - 支持左键拖拽 3D 旋转视角、滚轮缩放、视角复位、4 时段 × 4 季节 × 6 天气实时 3D 光影与雨/雪/多云/阴天/闪电粒子，以及全部 10 个家具锚点精准 3D→2D 屏幕空间投影交互（保留 `bridge_media` 用户自定义 2D 主题包兼容回退）。

## 0.21.9-beta.1 (2026-12-17)

- 适配 AstrBot 4.30.5 官方插件间服务（`context.service`）：在 `initialize()` 发布 `habitat-state` 只读服务（`status` / `modulations`）及 `contract/habitat-state/__init__.pyi` 类型存根；
- 挂载独立协作组件并在核心调用处优先走官方服务（均保留完整旧版兜底）：`quiet_resolver` 消费 `quiet_hours:quiet-status`，`autonomous_loop` 消费 `special_days:special-days`，`wardrobe` / `habitat_tools` / `web_api` 消费 `image_generation:image-generation`（模板同步与生图渲染）；
- `_conf_schema.json` 为 `extractor_provider_id`、`game_provider_id`、`gm_provider_id` 增加 `select_provider` 下拉选择器。

## 0.21.8-beta.1 (2026-12-15)
**专项修复「物质半衰期代谢一直清不完」与时间同步缺失 Bug**（按通用版路线暂不合入自用版全套 MC 状态效果系统，保持轻量化稳定体验）：
- **修复单一指数拖尾“一直代谢不完”（`core/item_catalog.py`）**：
  - 酒精改用现实肝脏 ADH **零级线性消除（`8.5 ml/h`）**，小酌果酒约 1.6h 彻底清零，告别指数长尾拖 15+ 小时；
  - 引入 **最低有效感知阈值（MEC）截断** 与校准半衰期（咖啡因 `t½=4.5h` / MEC `12mg`、茶氨酸 `2.5h` / `6mg`、糖分 `0.75h` / `4g`、辛辣/暖胃/冰凉 TRP 瞬时通道 `0.45~0.55h` / `0.20`），不再让微不足道的残余值拖上 7~36 小时；
- **修复进食前未先衰减与静态读库陈旧 Bug（`core/memory_field.py`）**：
  - `consume_event` 在叠加新摄入食物之前，先按 `(now - updated_at)` 推进旧有饱腹/水分/物质残留；
  - `get_physiology(now=...)` 增加只读实时惰性投影，且 WebUI 与 `Projector` 显式传入当前时间戳；启动迁移自动清理历史 `< MEC` 残渣；
- **修复 WebUI 展示下限 & 打开抽屉竞态（`views/habitatConsole/charts.js`, `app.js`）**：
  - 代谢条按各物质 MEC 感知阈值过滤，不再为 1mg 残渣占满进度条；修复首次加载未完成前点击物件导致抽屉不刷新的问题。

## 0.21.7-beta.1 (2026-12-15)
全面排查并统一修复「念头池 (`thought_pool`)」与「情绪动力学 / 关系 / 待看消息」链路的多处失效与漂移问题（**仅合入 Bug 修复，不含自用版新气候与储物系统**）：
- **念头池（`thought_pool`）真实 TTL、精准对话影响与自动结账闭环**：
  - `get_thought_pool` 与 `advance_time` 正式按 `ttl_at` 执行过期过滤与 `status='expired'` 状态迁移，消除超期数天的死念头残留；
  - 为 `thought_pool` 增量新增 `target_actor_id` / `target_umo` / `source_event_id` 锚点字段：`Projector` 现在会在命中目标对象/会话时把顺口惦记（附 `thought_id`）精准带入日常真实对话（同时严格防跨群串场）；
  - 双轨评估提交后（`on_agent_done`）以及 `space_interact` 吃完/丢弃对应物件时，通过 `resolve_matching_thoughts` 自动将已聊到或已消耗的念头划掉结账；WebUI「软垫小窝 → 念头池」同步新增 **剩余有效期标签** 与 **「× 划掉」** 快捷按钮；
  - `WorldCausalDirector` 改为按 `source_event_id` 全状态幂等去重，不再对已划掉的旧手作重复投递分享念头；
- **修复「待看消息」被原料箱与定时补给占用 (`core/memory_field.py`, `core/supply_scheduler.py`)**：
  - `get_unconsumed_events` 排除 `ingredient_box` 原料与 `space:supply` 常备补给入库事件，防止常备原料反复假冒未读来信触发自主唤醒；
- **全面修复情绪动力学 & 关系链路 (`core/affect_engine.py`, `core/relationship_engine.py`, `main.py`)**：
  - **`open_loops` 防重复堆积与全局消解打通**：引入 `72h` 过期与二元组 Jaccard 相似度 + 7 字共享核心尾句合并，修复日常聊天 `resolve` 无法划掉全局 `open_loops`、以及群聊旁观者把全局追查塞进个人 `peer_loops` 的 Bug；做梦重评同步整理过期/重复 `open_loops`；
  - **`slow_mood` 防中性回合自激励与实时时间投影**：中性无刺激回合只允许 `slow_mood` 自然衰减而不再拿残留 `fast_tensions` 重复推高；新增 `AffectEngine.project_decayed_view()` 在 `Projector` 注入前先按实际离线/睡眠时间惰性衰减情绪，并抑制对初见/`tone_only` 场景泛化输出“想靠近他”底色；
  - **旁观沉默防误涨关系次数 & `strained` 长期平稳冷却**：群聊旁观静默不再无效累加 `interact_count`；`strained` 关系经过 48h+ 平稳互动后可自然过渡至 `repairing -> steady`。

## 0.21.6-beta.5 (2026-12-14) — 问题修复
仅同步关键问题修复至公开通用版（暂不合入自用版新气候与储物系统）：
- **修复 WebUI「Issue 提案 → 导出简报」点击无效问题 (`views/habitatConsole/app.js`)**：
  - 修复 `apiPost()` 在 AstrBot 宿主桥接层解包 `.data` 时导致 `res?.data?.brief` 取值为空（及沙盒回放、摸头反馈等读取异常）的问题，统一归一化 `{ status, message, data }` 信封结构；
  - 将导出的「📋 开发者诊断简报」直接内嵌展开在对应 Issue 卡片下，新增 **「复制内容」**（含剪贴板 API + iframe `execCommand` 兜底）与 **「收起」** 按钮及 Toast 反馈；
- **升级「GM 运行观察」为简洁可点击详情条目**：
  - 修复列表错读不存在字段 `mode` / `status` / `summary` 导致整页只剩空白 `· ·` 的问题，改用真实字段 `trigger_kind` / `health_level` / `summary_md` / `metrics`；
  - 列表默认只展示简洁时间、触发源与健康徽章，**点击条目即可展开完整摘要、关键要点、24h 遥测详情、协议端状态与异常信息**，告别长文省略号；
- **修复 `Projector` 核心体感被 `"…"` 硬截断与旧版探测工单自愈 (`core/projector.py`, `core/gm_observer.py`)**：
  - 拆分 `此刻空间：` 等为独立 **`spatial`** 优先级层（`core > spatial > trim`），超预算时先裁 `trim` 再裁 `spatial`，避免核心情绪、分寸与认知边界被省略号截断；
  - 评估模型就绪恢复后自动将旧版 `extractor_unavailable_no_error` 工单标为 `resolved`。

## 0.21.6-beta.4 (2026-12-14) — 兼容性更新
**全协议端连通探测与跨平台适配器兼容性更新（OneBot/NapCat、Telegram、Discord、飞书、钉钉、企微、Satori、KOOK、Slack、QQ官方、WebChat 等全面适配）**：
- **多协议端在线/离线连续性监测 (`core/continuity_monitor.py`)**：
  - 将原先仅识别 `aiocqhttp`/`napcat` 的探针全面升级为 **`probe_platforms()`**：通过 AstrBot `PlatformManager` 遍历全部已启用的外部协议端，对 OneBot (`aiocqhttp`/`napcat`/`llonebot`/`lagrange`) 保留深层反向 WS 连接池 + `get_status()` RPC 探测，同时对 **Telegram、Discord、飞书、钉钉、企微、Satori、KOOK、Slack、QQ 官方、LINE、Mattermost、微信** 等 17+ 官方适配器读取 `Platform.status` / `last_error` 与客户端连接信号；纯 WebChat 部署自动平稳识别为在线，不再误报无适配器；
  - 新增通用 **`notify_inbound_message()`**：任意非 `webchat:` / `space:` 外部入站消息即时解除对应协议端离线窗；自主外发拦截与提示文案全面去 NapCat/QQ 硬编码。
- **跨平台交互组件与细节兼容修补**：
  - `core/nl_interaction.py`：`At` 组件提取支持 `qq` / `user_id` / `id` 多属性兼容，`extract_platform_identity` 支持无 `is_private_chat()` 的适配器按 `get_message_type()` 判断群/频道域；
  - `core/multimodal_interaction.py`：`Image` 组件支持 `url` / `file` / `path` 三属性回退解析；
  - `core/quiet_resolver.py`：`_parse_umo_parts` 识别 `group` / `channel` / `guild` / `supergroup`（适配 Discord/KOOK/Slack/Telegram 群组频道）；
  - `main.py`：`/habitat quiet` 支持自动沿用当前会话平台前缀，`/habitat presence` 与 WebUI 顶栏绿点修复（正确识别 `ws_disconnected` / `qq_offline` / `adapter_error` 并切换红灯）；`metadata.yaml` 补全 `support_platforms`（11 大主流适配器）与 `_conf_schema.json` 全协议端说明；
- **通用版模块化架构树 SVG**：重绘并内置严格对应 `main` 通用发行版结构（`v0.21.6-beta.4` 9 大正交子系统 `S0`–`S8`）的 [`docs/assets/system_architecture.svg`](docs/assets/system_architecture.svg) 并内联嵌入 `README.md`。

## 0.21.6-beta.3 (2026-12-14)
AstrBot 插件市场全面合规整改、通用 `neutral` 等轴测 SVG 箱庭精细重绘、游戏角规范升级与自拍重复入库修复：
- **AstrBot 插件市场合规性全改**：
  - 彻底移除全插件代码（`core/`、`tools/`、`plugin_api/`、`main.py`）内全部 `import logging` 与 `logging.getLogger` 回退分支（11 处），严格统一使用 `from astrbot.api import logger`（单元测试零侵入由 `tests/unit/__init__.py` 纯净桩提供）；
  - `core/weather_engine.py` 改用原生异步 **`aiohttp.ClientSession`** 发起 Open-Meteo 气象请求，消除阻塞网络库；`metadata.yaml` 补全 `category: ai_context` 与引号合规 `version` / `astrbot_version`；
- **WebUI 游戏角升级为「棋牌状态、战绩与规则观察台」& 指令规范化**：
  - 新增 `record_game_history` / `list_game_history` 持久化对局战绩与 PVP 完结计数；WebUI 客厅圆桌抽屉拆分为「当前牌桌 / 历史战绩 / 规则与指令」三栏，聚焦查看牌面、战绩与清档/轻量模型配置，消除旧版 WebUI 映射错位；
  - 规范 `%五子棋` / `%黑白棋` / `%21点` 与 `/habitat game` 模式触发指令，新增 **`%棋牌状态`**、**`%棋牌历史`** 与 **`/habitat game status|history`**；顺手修复 `GameCornerEngine.get_hint` 模式判断遗漏 `vs_xinglan` 的问题；
- **通用版 `neutral` 等轴测 SVG 主题包精绘升级**：重绘 `dawn`/`day`/`dusk`/`night` 建筑细节（木地板拼接线、护墙板、窗外灯塔云海波纹、绑带窗帘与吊挂风铃、复古小冰箱与铜锅、绿萝书架与星砂瓶、彩灯照片墙、椭圆鎏金全身镜、波斯纹圆毯与棋茶桌、月亮床头灯）与全新 Q 版动漫比例精绘 SVG 角色；
- **修复试衣镜自拍重复保存两次 Bug**：移除 `plugin_api/web_api.py` `wardrobe_photo` 冗余重复写入，并在 `MemoryFieldStore.record_wardrobe_photo` 增加按 `path` 去重；同步修补 `autonomous_loop.py` `advance_wardrobe_state` 漏传实况天气及文档仓库清理。

## 0.21.6-beta.2 (2026-12-14)
天气蒙版图层隔离与箱庭热区交互微调：
- **实时天气蒙版与天象粒子严格隔离在背景层**：调整 `.weather-fx-overlay`（`z-index: 3`）与 `#weather-canvas`（`z-index: 4`）至小屋箱庭视口 `.pan-zoom-viewport`（`z-index: 10`）之后，使阴天压暗云翳、晴天光束、雨雪粒子与雷暴闪电仅作用于天空背景，彻底避免遮蔽或压暗室内家具图层；
- **提高家具交互锚点层级**：`.hotspot-anchor` 提升至 `z-index: 22`，角色立绘恰好站在对应角落旁时仍可无阻点击触发家具抽屉。

## 0.21.6-beta.1 (2026-12-14)
**公开通用发行版首次合流上线（原版 AstrBot v4.30.2+ 零补丁开箱可用 + 角色解耦 + 轻量主题包架构，并同步合入 v0.21.5 / v0.21.6 全量修复）**：
- **原生 AstrBot 零补丁兼容性（第一批）**：
  - `providers.py` 自动回退至宿主可用聊天 Provider 链，并内置 `call_llm_with_safe_fallback` 串行回退重试；
  - 新增 `requirements.txt`（`Pillow>=10.0.0`）与跨平台中文字体查找（Linux `NotoSansCJK`/`WenQuanYi`/macOS/Windows/Pillow 默认兜底）；
  - 优先采用 `Context.get_db()`，保留多步工具回合 `reasoning_content` 接力累计；
  - 新增 `core/capabilities.py`（`CapabilityMatrix` 运行时能力探测）与 `core/integrations.py`（Ports & Adapters：`BuiltinAttentionModulator`、`SafeImageGenBridge`、内置睡眠门控 + 可选 `bridge_companion_plugins` 开关，零伴随插件也能自足闭环）。
- **角色人格与词库全抽离（第二批）**：
  - 新增 `core/profile.py`（`PersonaProfile` 4 级解析：自动读取宿主 `persona_manager` 默认人格 → 插件配置 `persona_name`/`world_name`/`appearance_anchor` → `profiles/default.json` → 通用默认「星伴」）；
  - 新增 `core/lexicon.py` 外置动作与边界词库，`core/guide_card.py` 按当前人格与世界观运行时动态渲染 `%互动说明` / `/habitat guide` 海报图；
  - 全部 7 组提示词、空间投影标题、游戏角裁决/棋盘图片、衣柜底模与生图同步全面解除固定角色与外貌硬编码。
- **轻量 `neutral` 主题包与完整换肤引擎（第三批）**：
  - 主仓库彻底剥离 ~17 MB 私人插画及特定 IP 资产，打包体积缩小至极轻量化；
  - 新增 `core/theme_manager.py` 与 `/theme`、`theme_set` 接口，内置 `views/habitatConsole/themes/neutral/` 等轴测建筑 SVG 四时光影套件，并支持用户在 `plugin_data/astrbot_plugin_inner_habitat/themes/<id>/` 放入自定义 `theme.json` 主题包（经 `bridge.apiGet("media")` 安全 `data_url` 通道穿透沙盒 iframe 加载）；
  - 保留全部 9 处家具抽屉、52 项后端动作与 5 大天象物理特效层（晴天阳光/月光、阴天云雾、雨天涟漪、雷阵雨闪电、雪天飘雪）。
- **同步合入 `v0.21.5` & `v0.21.6` 关键优化修复**：
  - 冷启动时序自愈（`_refresh_extractor_health` + `on_plugin_loaded` 异步补刷 + 静默 `inst_map` 检查）；顶栏健康绿点与 CoT 状态徽标解耦；
  - 新增可配 `gm_max_steps`（默认 `16`，上限 `40`）与 `gm_tool_call_timeout`（默认 `30s`），上线 Agent 级 GM 顾问对话视图（默认自动置底、轮次导航轨、浮动「↓ 回到底端」按钮），并修复 Open-Meteo 实时天气 15 分钟自动与 `weather_sync` 手动同步。

## 0.21.4 (2026-12-13)
修复顶栏视觉重叠与天气状态被截断问题：
- 顶栏图标正式替换为专属设计的 `logo.png`（复制至 `views/habitatConsole/assets/logo.png`，消除纯文字「星」字头像）；
- 取消 `.brand-cluster` 固定窄宽度限制，改用弹性换行布局；`#top-subtitle` 放开完整展示昼夜、温度、天气、穿搭与当前所在角落，不再因窄空间出现省略号；
- 自动精简顶栏最偏爱对象长昵称并在 `hover` 悬浮展示全称，杜绝 `同步时间戳` 与 `饱腹` 胶囊发生水平重叠。

## 0.21.3 (2026-12-13)
全量字段级前后端映射核查与空面板修复：
- 修复 **550W MOSS → 双轨 CoT**（`评估摘要` / `多群隔离` / `CAS 审计`）因错误读取 `ev.digests.items` / `ev.peers` / `ev.audits.items` 导致全部显示 `(0)` 的问题，正确对齐为后端扁平数组 `ev.digests`、`ev.peer_contexts`、`ev.audits`、`ev.pagination` 与 `overt_appraisal` 过滤；
- 修复 **厨房 → 工坊与配方**（`hm.ingredients` → `hm.ingredient_items`）原料芯片为空的问题；
- 修复 **海天窗台 / 书架**（`hm.placed_items` → 从 `hm.corners` 读取对应角落 `placed_items`）摆件不显示的问题；
- 修复 **MOSS → Issue 与观察** 时间戳字段（`o.date_str` → `o.ts_str`），并在 **软垫小窝 / 书架** 补齐 `念头池 (thoughts)`、`待看消息` 与 `自写技能` 展示；
- 新增契约单测 `test_04_frontend_payload_keys_match_backend_schemas` 与 Playwright 实机非空断言（全库 **93 / 93** 通过）。

## 0.21.2 (2026-12-13)
- **新增群友互动图文说明书指令（`%互动说明` / `%星澜说明书` / `%怎么玩` / `/habitat guide`）**：
  - 在插件目录预渲染并固化 `assets/xinglan_guide_card.png`（1080×1520 液态玻璃海畔阁楼海报，由星澜亲笔口吻向群友介绍自然语言投喂、违禁品边界、摸头与表情包识别、客厅棋牌角玩法及作息秘密）；触发指令后零模型开销直接发出图解与问候。
- **文档全面梳理与同步**：全面更新 `README.md`、`docs/operations_manual.md` 与 `docs/dev_log_and_blockers.md` 至最新 `v0.21.2`（补充物性词典、沙盒 2.0、双模天气、550W MOSS 11 工具、WebUI 3.0 实景箱庭与 9 处实物抽屉全量说明）。
- 全库纯单测扩充至 86 项 + 集成测试 6 项，总计 **92 / 92 通过**。

## 0.21.1 (2026-12-13)
全量比对旧版前端与后端接口后，完成 **51/51 全后端动作 100% 映射补全与零遗漏回归验证**：
- 修复 `game_desk`（对齐为 `game_play` / `game_delete` / `set_game_model`）与 `supply`（对齐为 `supply_preset` / `supply_run` / `supply_add` / `supply_toggle` / `supply_delete`）动作名称偏差；
- 为后端 `toggle_switch` 补全 `gm_patrol_enabled` 分支，并在「墙面电闸」抽屉完整暴露全部 **12 项总闸开关**、睡眠打扰模式 `set_sleep_mode`、黑名单 & `quiet_hours` 逐条拉黑，以及休眠探测/模拟/逐条确认；
- 在「厨房灶台」「试衣衣柜」「书架」「拍立得墙」「MOSS 终端」补全 `store_pantry`、`place_item`、`craft_recipe_add/delete`、`catalog_upsert` 物性修订、`wardrobe_add/delete/sync/photo_delete`、`reset_arc`、全量分页控件及 CoT 三子视图。

## 0.21.0 (2026-12-13)
上线 **WebUI 3.0：液态玻璃（Liquid Glass）高精海畔阁楼实景交互箱庭**，全功能无缝接入后端闭环！

### 变更记录
- **高精四时实景箱庭与动态天气光影（`views/habitatConsole/assets/`, `index.html`, `styles.css`, `app.js`）**：
  - 正式合入 `gpt-image-2.6-sunburst-transparent` 精绘海畔双层阁楼箱庭，包含锁定相同透视结构的 **🌅 清晨 / ☀️ 白日 / 🌇 黄昏 / 🌙 夜间** 四套地板光影与窗景画作，支持随真实生物钟日出日落无缝渐变及手动预览；
  - 独立搭配四季天气粒子层（春花 / 夏萤 / 秋雨 / 冬雪），全界面采用随昼夜明暗自动反转对比度的 **自适应液态玻璃（Liquid Glass）**；
  - 新增以光标为中心的 **鼠标滚轮/触控板缩放（62%–250%）+ 左键拖拽漫游**（带 `draggable=false` 与 `buttons` 校验防贴纸拖放锁死）。
- **实物直连功能抽屉（取消独立死板侧边栏）**：
  - 全屋 **9 处实体家具** 直连全部后端 API：海天窗台（气候控制）、厨房灶台与小冰箱（投喂/2~4槽位混搭/补给/物性词典）、试衣衣柜（换装/镜前拍照画廊）、书架（日记/做梦/刻痕/时间线）、拍立得羁绊墙（雷达图/主观校准）、客厅圆桌（可玩五子棋/黑白棋/21点）、软垫小窝（生物钟/PK/PD 代谢条/GLANCE）、墙面电闸（总闸开关/黑名单/NapCat 连续性）、以及 **《流浪地球2》正统 550W/MOSS 壁挂监控终端**（24h SVG 曲线/11工具顾问/提案卡/What-If 沙盒）。
- **Q 版双形态贴纸跨区走位 + WebUI 持久化摸头（`plugin_api/web_api.py`）**：
  - 依据官方人设图生成 `idle` 与 `pat` 双形态透明贴纸，随 `home.current_corner` 平滑跨区移动；
  - 新增 `webui_head_pat` 后端接口：在 WebUI 点击星澜贴纸会真实写入 `touch_trace` 与时空账本，切换摸头开心贴纸飘出爱心并触发持久化的 `60s` 冷却防刷保护。
- 全库纯单测扩充至 83 项 + 集成测试 6 项，总计 **89 / 89 通过**。

## 0.20.0 (2026-12-13)
完成 **Step 4 (Phase 4B) 全栈闭环收口**：WebUI 2.0 控制台重构 + 零 CDN 纯 SVG 数据可视化图表 + 精美插件图标 `logo.png` + 反事实沙盒回放与世界因果导演。

### 变更记录
- **WebUI 2.0 模块化重设计与零依赖 SVG 可视化套件（`views/habitatConsole/charts.js`, `app.js`, `styles.css`, `index.html`）**：
  - 顶部常驻 **World Pulse 世界脉搏条**（实时气候温度、角落穿搭、生物钟电量、NapCat 状态）；
  - 新增 `charts.js` 纯内联 SVG 图表：**24h 正负情感轨迹波形图**、**24h 情绪方向环形图**、**分物质 PK/PD 活性代谢条**、**四维关系轴雷达图**；
  - 「原料与合成工坊」新增 **2~4 槽位自由混搭台 (`craft_slots`)** 与 **GM 现实世界物性字典容器**卡片流；「总览」新增 **气候双模切换卡片 (`weather_set`)**；
  - 新增专属 512×512 插件图标 `logo.png`（深海星海小屋与鲸尾星芒主题）。
- **Phase 4 沙盒回放与因果导演（`core/gm_sandbox.py`, `core/gm_advisor.py`, `core/autonomous_loop.py`）**：
  - `CounterfactualSandbox` 支持在不修改线上库的前提下，用候选半衰期与滞回阈值重放历史评估数据（同时接入 WebUI「沙盒对比」与 GM 第 11 个工具 `gm_simulate_replay`）；
  - `WorldCausalDirector` 后台低频串联手作/照片成果与高阶梯关系（投递分享念头与周度自主习惯催化）。
- 全库纯单测扩充至 81 项 + 集成测试 6 项，总计 **87 / 87 通过**。

## 0.19.0 (2026-12-13)
上线 **Step 3 (Phase 4A)：真实气候 / 四季昼夜纯函数双模天气系统**。

### 变更记录
- **双模气候引擎（`core/weather_engine.py`, `_conf_schema.json`）**：
  - 默认 `weather_city` 留空，运行零联网依赖的 **四季 × 昼夜正弦温差 × 4小时节律气象** 纯函数模型（春夏秋冬、凌晨谷值/午后峰值、春雨/夏雷阵雨/秋爽/冬雪）；
  - 当填入 `weather_city`（或 `weather_lat`/`weather_lon`）且 `weather_mode="auto"` 时，后台每 45 分钟静默同步一次 **Open-Meteo 免 API Key 真实气象**（含自动城市解析与日出日落时间，断网秒级自动降级至纯模拟）。
- **空间/衣柜/体感深度耦合（`core/home_space.py`, `core/wardrobe.py`, `core/projector.py`, `core/memory_field.py`）**：
  - 小屋环境光影与天气随季节与日落实时切换；寒凉天气自动避开夏日海风轻裙穿搭；`Projector` 自然融入季节与非数值冷暖体感（不泄露裸数字温度）；WebUI 支持 `weather_set` 切换城市与模式。
- 全库纯单测扩充至 78 项 + 集成测试 6 项，总计 **84 / 84 通过**。

## 0.18.0 (2026-12-13)
上线 **Step 2 (Phase 3B)：沙盒物理合成 2.0 + GM 两阶段受控确认操作**。

### 变更记录
- **沙盒物理合成 2.0（`core/crafting.py`, `core/memory_field.py`, `tools/habitat_tools.py`）**：
  - 引入仿饥荒烹饪锅属性向量匹配（`min_values` / `forbidden_values` / `priority`）与新增高优先特色配方（`安神蜂蜜热牛奶`、`果香微醺蜜桃酒饮`、`手冲蜂蜜暖拿铁`），并自动向存量配方合并；
  - 合成成品自动继承输入原料的物理/活性成分（`compute_inherited_profile`，如黑咖啡+鲜奶+蜂蜜做出暖拿铁后饮用真会产生咖啡因与甜暖代谢）；
  - 新增 2~4 槽位自由合成入口 `craft_from_slots`（含 `craft_slots` WebUI 动作）与非食/冲突混搭趣味翻车产物。
- **GM Phase 3 受控协同运维（`core/gm_advisor.py`, `plugin_api/web_api.py`, `views/habitatConsole/app.js`）**：
  - 新增第 10 个 GM 工具 `gm_propose_action`：支持对安全白名单配置、`relation_calibrate`、`cleanup_affect_residue` 与 `maintenance_op` 生成「待确认提案卡片」，严禁触碰高危锚点；
  - WebUI「GM 顾问与自检」新增「GM 受控操作提案确认区」，必须经管理员点击「确认应用」才执行并留痕。
- 全库纯单测扩充至 75 项 + 集成测试 6 项，总计 **81 / 81 通过**。

## 0.17.0 (2026-12-13)
上线 **Step 1 (Phase 3A)：GM 现实物性字典容器与多物质差异化药代代谢系统**。

### 变更记录
- **GM 维护的现实世界物性容器（`core/item_catalog.py`, `core/memory_field.py`）**：
  - `SCHEMA_VERSION = 8` 新增 `item_catalog` 表并预置 24 类常见饮品/甜点/热食/辛辣/酒品/手工艺原料物理档案；
  - 遇到字典未收录的全新现实物品时，异步调用 GM 进行一次性真实世界物性推理并永久缓存复用（支持 WebUI `catalog_upsert` 修订）。
- **绝对违禁品拦截 + 酒品特殊态 + 抽象恶搞物兼容（`core/nl_interaction.py`, `core/space_gm.py`）**：
  - 严禁 **毒品、槟榔、香烟/电子烟/烟草制品** 入库与食用（L1/L2/`%喂`/WebUI 全链路硬拦截）；
  - **酒品特例允许**：`alcohol`（半衰期 2.5h）触发专属 **微醺**（脸颊微热、卸下防备、提升亲近）→ **醉意** → **宿醉/断片** 体感；
  - 无害抽象玩笑物品（如“一坨代码”）以 `inedible` 趣味摆件入库，禁止食用但可摆放欣赏；适度放宽 L1 触发词交由 L2 GM 兜底裁定。
- **分物质差异化半衰期代谢 & 生物钟/情绪耦合（`core/models.py`, `core/biorhythm.py`, `tools/habitat_tools.py`）**：
  - 独立追踪 `caffeine`（5h）、`theanine`（3h）、`alcohol`（2.5h）、`sugar`（1.5h）、`spice`（2h）、`warm_comfort`（2h）、`cold_shock`（1h）代谢负荷及倒 U 形效应（如过量咖啡因心悸难眠并推高睡眠碎片化，茶氨酸安神平衡手抖，辛辣过量额外扣水）；
  - 制作手工品与享用舒心食物同步产生温和的正向 `approach`/`care` 情绪涟漪。
- 全库纯单测扩充至 73 项 + 集成测试 6 项，总计 **79 / 79 通过**。

## 0.16.4 (2026-12-12)
补全 GM 顾问的跨模块知识与源码查证能力，避免仅因某篇文档滞后而误判已有子系统不存在。

### 变更记录
- **GM 顾问全栈感知工具升级（`core/gm_advisor.py`：7 工具 → 9 工具）**：
  - 新增 **`gm_inspect_space_modules`**：直接查询实时的原料与合成工坊（全部配方、10 类原料语义标签及新增自定义配方格式 `craft_recipe_add`）、衣柜、游戏角、定时补给与小屋数据；
  - 新增 **`gm_search_plugin_source`**：只读检索插件源码（`core/`、`tools/`、`plugin_api/`、`main.py`）、WebUI 前端（`views/habitatConsole/`）及文档；
  - 扩充 `gm_read_config_and_docs` 覆盖 `README.md`、`CHANGELOG.md` 与全部 `docs/*.md`；`gm_get_system_snapshot` 附带完整 `subsystems_inventory` 子系统目录清单；更新系统提示词禁止仅凭单篇文档未命中就断言功能不存在。
- **运维手册全面同步至 `v0.16.4`（`docs/operations_manual.md`）**：补全「原料与合成工坊」自定义配方示例、6 大 WebUI 控制台页签及 9 个 LLM 工具说明。
- 全库 **76 / 76** 测试通过（验证 9 工具 OpenAI & Gemini Schema 与源码/工坊模块查询）。

## 0.16.3 (2026-12-12)
修复 GM 子智能体 `AstrAgentContext` Pydantic 类型校验异常，并补充完善 Phase 3/4 规划归档。

### 变更记录
- **修复 GM 子智能体运行时校验异常（`core/gm_advisor.py`, `views/habitatConsole/styles.css`）**：
  - 将 `_GMReadOnlyEvent` 改写为严格继承 `astrbot.api.event.AstrMessageEvent` 的真实隔离子类（含空实现 `async send()` 防外发与 `_api_key_allow_admin_role=True` 管理员权限），彻底修复 `AstrAgentContext` 对 `event` 字段 `is_instance_of AstrMessageEvent` 的 Pydantic 校验报错；
  - 修复 `.gm-msg` 在容器内可能被纵向压缩的 CSS 细节（补上 `flex-shrink: 0`）。
- **Phase 3 & Phase 4 演进规划落盘（`docs/gm_observability_and_copilot_design.md`）**：
  - Phase 3 纳入 **食物/饮品/手工品的物理药代动力学剂量曲线（少量/适量/过量倒 U 形效应）与手作心情增益**；
  - Phase 4 纳入 **季节/昼夜温差与 Open-Meteo 免 Key 真实天气 + 纯函数降级双模气候系统**。
- 在宿主集成测试中补全真实 `AstrAgentContext(event=_GMReadOnlyEvent())` 校验，全库 **76 / 76** 测试通过。

## 0.16.2 (2026-12-12)
采纳显式工具隔离原则：**彻底移除对通用 `generate_image` 的被动拦截改写，拆出专用工具 `take_wardrobe_photo`**。

### 变更记录
- **彻底取消对 `generate_image` 的被动拦截改写（`main.py`, `core/wardrobe.py`）**：
  - 移除 `on_using_llm_tool` 对 `generate_image` 参数的任何自动篡改与关键词启发式猜测，让参考图、改图、指定服装与自由创意绘图 100% 原封不动直通执行；
- **新增独立显式自拍/生活近照专用工具 `take_wardrobe_photo`（`main.py`, `tools/habitat_tools.py`）**：
  - 明确分工：日常当前穿搭自拍或小屋生活照由 LLM 显式调用 `take_wardrobe_photo`（支持 `include_home_scene`、`include_desk_props`、`outfit_name`、`preset`、`aspect_ratio`），与通用 `generate_image` 职责完全正交；原有 `wardrobe_action(action="take_home_photo")` 亦继续兼容。
- 全库纯单测 70 项 + 集成测试 6 项，总计 **76 / 76 通过**。

## 0.16.1 (2026-12-12)
修复生图联动（`wardrobe_image_sync`）在参考图/改图与显式服装场景下强行覆盖睡衣和卧室背景的问题。

### 变更记录
- **精细化生图增强守卫（`core/wardrobe.py`, `main.py`）**：
  - 新增 `analyze_generate_image_enrichment()`：当 `generate_image` 携带 `use_context_images=True`、`reference_images`、参考图/改图关键词（如 `参考`/`引用图`/`去掉`）、或专用预设（`设定图`/`头像`/`Q版`）时，**完整保留原 `persona`（如 `星澜` 原设星空裙）与原 `prompt`，不做任何睡衣/卧室覆盖**；
  - 将服装 (`include_outfit`)、居家场景 (`include_scene`) 与桌边物件 (`include_props`) 解耦：只有日常自拍/居家近照且未显式指定外部场景（如海边/雪地/画框背景）时才注入当前角落与桌边物件；若指定了外部场景仅按需同步穿搭，若指定了服装则保留原服装。
- 全库纯单测扩充至 71 项 + 集成测试 6 项，总计 **77 / 77 通过**。

## 0.16.0 (2026-12-12)
上线 **GM 自维护遥测系统（Phase 1）与独立 GM 顾问子智能体（Phase 2）**，并同步归档完整 Phase 1–4 规划设计文档（`docs/gm_observability_and_copilot_design.md`）。

### 变更记录
- **Phase 1：零 Token 确定性遥测、Issue 提案箱与隔离观察日志（`core/gm_observer.py`, `core/memory_field.py`）**：
  - `SCHEMA_VERSION = 7` 新增 `gm_observations`、`gm_issues`、`gm_dialog_history` 与 24h 注入遥测环（实时监控截断率、情感占比、CAS 丢弃率、熔断状态、关系弧滞留与 `astrbot.log` 报错）；
  - 按 `fingerprint` 指纹去重生成 `gm_issues`，支持一键导出「标准开发者诊断简报」；
  - 人类可读日志写往 `plugin_data/astrbot_plugin_inner_habitat/GM运行观察.md`，**严格不放入星澜工作区**，保持剧场物理隔离。
- **Phase 2：基于 AstrBot `Context.tool_loop_agent()` 的 GM 顾问子智能体（`core/gm_advisor.py`）**：
  - 支持配置独立 `gm_provider_id`（留空默认复用 `extractor_provider_id` / 宿主功能模型）；
  - 装配 7 个专用只读诊断与 Issue 留档工具（`gm_get_system_snapshot` / `gm_inspect_recent_turns` / `gm_simulate_injection` / `gm_search_relations` / `gm_tail_error_logs` / `gm_read_config_and_docs` / `gm_manage_issue`），带 `send_to_user=False` 安全隔离运行并记录工具调用轨迹；
  - 新增 WebUI **「GM 顾问与自检」** 页签及 `/habitat gm [patrol | issues | report <id>]` 管理指令。
- 全库纯单测扩充至 69 项 + 集成测试 6 项，总计 **75 / 75 通过**（含真实 AstrBot v4.30.2 OpenAI/Gemini 工具 Schema 校验）。

## 0.15.0 (2026-12-12)
上线 **多维关系动力学与主观校准系统**（完整调研与架构设计归档于 `docs/relationship_dynamics_survey_and_design.md`）。

### 变更记录
- **多维关系轴与五阶跃迁（`core/relationship_engine.py`, `core/memory_field.py`）**：
  - 将原先停在「熟人」封顶的静态计次标签升级为 **五阶关系（`初见 → 相识 → 熟人 → 挚友 → 偏爱`）** + **四维连续关系轴（`familiarity` / `warmth` / `trust` / `playfulness`）** + **关系弧（`steady | strained | repairing | estranged`）**；
  - 对 `relation_evidence` 表做非破坏性结构迁移并自动按历史交互/投喂/评估数据回填四维轴与阶段（线上老用户与管理员立即合理晋升）。
- **四重显性认知与行为调制（`core/projector.py`, `core/affect_engine.py`, `core/autonomous_loop.py`, `main.py`）**：
  - `Projector` 针对不同阶段及**群聊 vs 私聊**生成差异化话语权限与分寸引导（`偏爱` 在私聊放开依赖与撒娇，在群聊保留默契体面）；
  - `AffectEngine` 与 `RelationshipEngine` 为高信任/高默契对象启用玩笑缓冲，防止熟人互损斗嘴误触发负向连击；深睡/暗面期对 `偏爱`/`挚友` 保留轻度回复偏心；自主生活环优先考虑高阶梯及久违/修复中对象；
  - `judged_count` 每 10 轮自动提炼更新主客观印象 `note`。
- **免休眠惩罚的时间衰减与主观校准**：
  - 48 小时宽限期后随真实时间温和回落，并自动扣除 `blackout_windows` 整机休眠与 NapCat 掉线时长；
  - 新增 WebUI **「主观校准」** 面板与 **`/habitat relation`** 指令（支持设置保底阶段 `pinned_min_stage`、主观标签、印象评语、四维轴微调与「抚平别扭裂痕」保险丝）。
- **配置精度优化**：移除空转开关 `hibernation_notify_admin_on_resume`，将 `max_inject_chars` 默认提高至 `550` 并保留小屋核心行锚点。
- 全库纯单测扩充至 66 项 + 集成测试 6 项，总计 **72 / 72 通过**。

## 0.14.3 (2026-12-12)
修复关系档案「曾用别名」混入 `System`/`WebUI控制台`/纯数字 ID 及修正 WebUI 投喂物资来源标示。

### 变更记录
- **防别名污染与虚拟群号误建人（`core/memory_field.py`, `main.py`）**：
  - `_touch_relation_locked` 过滤 `System`、`WebUI控制台`、`空间小补给`、`小空间补给站`、纯数字 `actor_id` 及 `主人（...）` 等非真实昵称，禁止写入 `display_name` 或 `aliases_json`；拦截 `space_supply`/`webui_admin`/`self` 及群号碰撞事件建档。
- **WebUI 直接投喂来源统一标记为 `主人（维C）`（`plugin_api/web_api.py`）**：
  - 区分定时补给（`空间小补给`）与管理员从控制台直接投喂（`主人（维C）`），同时不污染管理员自身人物档案昵称/别名；同步清理线上 `habitat.db` 历史脏别名与 4 条误建的 `System` 伪人物及 `space_supply` 伪人行。
- 全库纯单测扩充至 63 项 + 集成测试 6 项，总计 **69 / 69 通过**。

## 0.14.2 (2026-12-12)
**正负情绪动力学再平衡 + 线上伪防备存量清理**：解决群聊正常沉默被误判 `guard`、正面情绪被交叉打折及 `tone_only` 一刀切压制正面表达的问题。

### 变更记录
- **剥离旁观沉默与误判娇嗔（`core/cot_extractor.py`）**：
  - 优化三阶段评估 Prompt 严格区分「正常旁观不插话 / 公开礼貌分寸」与「真实冒犯防备」、区分「熟人撒娇娇嗔 / 玩梗斗嘴」与「真生气」；
  - 新增 `sanitize_bystander_appraisal` 确定性纠偏：自动过滤 `keep_silent` 期间纯旁观词生成的伪 `guard`/`withdraw`，并将无真实恶意的瞬时 `佯嗔/撒娇` 纠正为 `approach`。
- **正负情绪解耦与正心境显化（`core/affect_engine.py`, `core/projector.py`）**：
  - 取消 `guard` / `withdraw` 对 `approach` / `care` 的 `0.72` 交叉削减，改为正情绪主动安抚残留张力（`0.78`）并享有 `1.5x` 快变半衰期与 `1.25x` 慢心境保护；
  - 新增 `warm_express` 外显策略，只要正向情绪占主导且无强 `irritated`，即使在群聊带边界感时也不再锁死 `tone_only`，并在 `Projector` 显性写出暖意与愉悦引导。
- **线上存量残留清理**：清除 `habitat.db` 中因旁观误判累积的伪 `guard=1.09`、`withdraw=0.177` 与 `12` 连负计数残留，保留全部事件、物品、关系与记忆。
- 全库纯单测扩充至 62 项 + 集成测试 6 项，总计 **68 / 68 通过**。

## 0.14.1 (2026-12-12)
新增 **会话黑名单（`session_blacklist`）** 全链路隔离机制。

### 变更记录
- **多格式黑名单匹配（`core/config_utils.py`, `_conf_schema.json`）**：
  - 支持完整 UMO（如 `napcat:GroupMessage:123456` / `napcat:FriendMessage:789`）、前缀通配（`webchat:*`）、`group:群号`、`user:QQ号` 及纯数字群号/私聊 ID。
- **全钩子透明零污染隔离（`main.py`, `core/autonomous_loop.py`）**：
  - 命中黑名单的会话在 `on_message`、`on_llm_request`、`on_agent_begin`/`on_agent_done`、`on_using_llm_tool` 及 8 个插件工具中全面跳过——**不注入内景体感、不覆盖轻量模型、不解析图片/自然语言/快捷指令、不提交情绪评估与关系档案、不触发自主外发**，同时保持 AstrBot 本体对话和管理员 `/habitat blacklist` 命令照常响应。
- **指令与 WebUI 管理面板（`plugin_api/web_api.py`, `views/habitatConsole/app.js`）**：
  - 新增 `/habitat blacklist [list | add [UMO或群号] | remove [UMO或群号]]`（留空默认操作当前会话）；
  - WebUI「总览与内景」新增「会话黑名单」卡片，支持手动添加/移出，并在活跃会话列表中提供一键「拉黑此会话 / 解除拉黑」。
- 全库纯单测扩充至 60 项 + 集成测试 6 项，总计 **66 / 66 通过**。

## 0.14.0 (2026-12-12)
上线 **掉线 / 离线检测与时间连续性（休眠机制 & 防幻觉认知盲区围栏）**。

### 变更记录
- **NapCat 协议端断连 / QQ 掉线实时探测与隔离（`core/continuity_monitor.py`, `core/autonomous_loop.py`, `main.py`）**：
  - 30s 轻量后台循环结合 `aiocqhttp` 反向 WS 客户端池 (`_wsr_api_clients` / `_wsr_event_clients`)、OneBot v11 `get_status()` RPC 及被动心跳/生命周期事件进行防抖探测，精准区分 `ws_disconnected`（协议端断连）与 `qq_offline`（QQ 号离线）；
  - 协议端离线期间保留全部内在生活机能（节律、小屋、工坊、日记照常运行），并在 `on_using_llm_tool` 中拦下自主环向 QQ 的 `send_message_to_user` 无效外发、转存入念头池待重连后由星澜自己决定；收到任何 `napcat:` 入站消息即刻秒级解除掉线状态。
- **整机停摆「休眠」双锚点与认知盲区防幻觉围栏（`core/memory_field.py`, `core/projector.py`, `core/space_gm.py`）**：
  - 通过每 30 秒 `last_alive_at` 脉冲 + `terminate()` 停机锚点 `clean_shutdown_at` 在开机时比对停摆时长：过滤 `< 3 分钟`（180s）的热重载与短重启；超过 3 分钟即记录 `hibernation`（区分正常关机 `graceful_stop` 与断电/崩溃 `unexpected_halt`）；
  - 自动投影至工作区 [离线与休眠记录.md](生活/离线与休眠记录.md) 并在 `GLANCE.md` 挂出索引；
  - `Projector` 在苏醒/重连后的 `2 小时 / 至少 3 轮` 窗口内注入「认知盲区边界」（写明进入休眠/掉线的起止时间、持续时长及**期间外界一切无从知晓、严禁猜测编造**），同时支持 7 天内回溯追问关键词自动检索历史盲区（严格不读取外部录屏目录）。
- **管理指令与 WebUI 监控卡片**：新增 `/habitat presence [status|probe|ack|sim_sleep]` 与 WebUI「掉线与休眠连续性监测」面板（支持实时探测、模拟 2 小时休眠验证、标记已知晓与切换监测/外发拦截开关）。
- 全库纯单测扩充至 58 项 + 集成测试 6 项，总计 **64 / 64 通过**。

## 0.13.2 (2026-12-11)
易用性修复与游戏模式精细拆分：

### 变更记录
- **游戏角模式精确拆分为独立玩法（`core/game_corner.py`, `tools/habitat_tools.py`, `main.py`）**：
  - **五子棋 3 种模式**：`vs_xinglan`（**和星澜对战**，由轻量模型结合高价值候选点亲自落子并配心境吐槽）、`vs_bot`（**和脚本对战**，支持普通/进阶/大师三档算法）与 `pvp`（**和群友对战**，星澜裁判与战术提示）；
  - **黑白棋 2 种模式**：`vs_xinglan`（与星澜对战）与 `pvp`（与群友对战）；
  - **21 点 3 种模式**：`solo_1v1`（**和星澜 1v1 对战**，禁止他人插队上桌）、`multi_xinglan_dealer`（**星澜坐庄的多人对战**）与 `multi_gm_player_dealer`（**星澜发牌抽庄的多人对战**）；
  - 同步更新空间明文规则 [游戏角规则.md](生活/游戏角规则.md) 与 WebUI 按游戏类型动态联动的模式下拉框。
- **可选原料清单对照表 & 定时投放支持原料（`core/crafting.py`, `core/supply_scheduler.py`, WebUI）**：
  - 在「原料与合成工坊」新增 **10 类可选原料清单与语义标签对照表**及一键填入胶囊，无需盲猜原料命名；
  - 定时补给排班新增 **`放入原料箱 (ingredient_box)`** 目标位，自动带入合成标签并支持触发类型联动输入框提示。
- **居家相册完整预览、原图 Lightbox 放大与网格比例修复（`plugin_api/web_api.py`, `views/habitatConsole/*`）**：
  - 修复 `.home-corners-grid` 单卡全宽拉伸及 `object-fit:cover` 裁切头脚的问题，改用 `auto-fill` 栅格与 `object-fit:contain` 完整展示人物全身/半身；
  - 新增受控鉴权 **`GET /media`** 原图接口与前端 **点击查看大图 Lightbox 弹窗**（支持居留影相册、手作效果图与实时棋盘大图预览，ESC/点击遮罩关闭）及相册单张移出功能。
- 全库纯单测扩充至 54 项 + 集成测试 6 项，总计 **60 / 60 通过**。

## 0.13.1 (2026-12-11)
**游戏角全面进阶**：扩展五子棋 PVP/三档 PVE、多人 21 点（星澜坐庄 + 荷官 GM 抽庄）、牌桌微互动与独立游戏轻量模型路由。

### 变更记录
- **五子棋三档 PVE + 群友 PVP 擂台 + 心境提示（`core/game_corner.py`, `tools/habitat_tools.py`）**：
  - 保留原 `gomoku_bot.py` 基础稳健脚本作为 **`normal` 普通档**，新增 **`hard` 进阶档**（双三/冲四活三组合算子 + 2 步前瞻）与 **`master` 大师档**（3 步 Alpha-Beta 剪枝深算 + 必杀/防杀拦截）；
  - 新增 **PVP 群友擂台**（`%五子棋 摆擂` → `%五子棋 应战`，黑白棋同步支持 PVP），严格按 `actor_id` 与轮次锁定棋手，星澜全程担任裁判、绘盘并在旁边提供结合心境与局势的战术提示（`%下棋 提示`）。
- **多人 21 点双模式 + 公平边界内 GM 小动作**：
  - **星澜坐庄多人桌**（`%21点 多人` → `%21点 上桌` → `%21点 发牌`，最多 5 位群友同桌结算）；
  - **星澜做 GM 发牌 · 抽一位群友坐庄**（`%21点 抽庄` → 随机抽取庄家，其余群友当闲家，庄家最后要牌/停牌结算）；
  - 加入有公平护栏的荷官互动（每局至多 1 次“偷瞄牌顶悄悄给模糊眼神”或“发牌前顺手切顶两张牌”，绝不改动已发手牌或注入作弊牌）。
- **独立游戏轻量模型设置与自动省钱路由（`core/config_utils.py`, `main.py`, WebUI）**：
  - 新增完全独立于 `extractor_provider_id`（辅助评估模型）的配置项 `game_use_light_model`、`game_provider_id` 与 `game_default_gomoku_difficulty`；
  - 默认自动优先选用宿主内轻量小模型（如 `flash-lite` / `flash`）处理游戏对话回合（通过 `selected_provider` 动态覆盖）及 `%` 快捷玩牌的短吐槽，显著降低多回合棋牌 token 开销，且可在 WebUI「游戏角与规则」或插件配置中随时手动切换。
- 全库纯单测扩充至 52 项 + 集成测试 6 项，总计 **58 / 58 通过**。

## 0.13.0 (2026-12-11)
上线 **包 4：互动「游戏角」× Pillow 实时棋牌渲染 × 空间明文规则存档**（至此四包进阶升级全部收官）。

### 变更记录
- **确定性棋牌引擎 + Pillow 实时可视化渲染（`core/game_corner.py`, `core/memory_field.py`）**：
  - 内置 3 款轻量高互动小游戏：**星海五子棋 (`15×15`)**（复用 `gomoku_bot.py` 棋型启发式 + 连五红线高亮）、**星海黑白棋 (`8×8`)**（含金圈合法落点提示与自动 Pass）、**茶水角 21 点牌桌**（暗牌隐藏 + 庄家 17 点规则）；
  - SQLite 新增 `game_sessions` 按会话隔离保存多群对局进度与 `game_stats` 胜负统计；每次落子/开局由 `Pillow` 毫秒级绘制高对比度棋盘/牌桌 PNG，并通过 `on_decorating_result` 自动随星澜对话同气泡发出；输给对方时会在 `session_peer_context` 生成轻胜负欲挂念。
- **空间明文规则存档与全入口对战（`core/space_gm.py`, `tools/habitat_tools.py`, `main.py`）**：
  - 自动在空间维护 **`生活/游戏角规则.md`** 并在 `GLANCE.md` 索引，方便星澜和群友随时翻阅；
  - 新增 **`play_board_game`** LLM 工具、**`/habitat game`** 管理指令，以及免 LLM 秒响应快捷指令：`%五子棋` / `%下棋 [坐标]`、`%黑白棋 [坐标]`、`%21点 [要牌|停牌|新局]`、`%游戏规则 [游戏名]`。
- **WebUI 新增「游戏角与规则」子版块**：展示对局胜负统计、各会话实时棋盘缩略图、控制台开局/落子/重开试玩与明文规则全文浏览。
- 全库纯单测扩充至 49 项 + 集成测试 6 项，总计 **55 / 55 通过**。

## 0.12.0 (2026-12-11)
上线 **包 3：原料储物箱 × 双层合成工坊 × 成品生图渲染分享**。

### 变更记录
- **原料储物箱与防刷屏隔离（`core/memory_field.py`, `core/projector.py`, `core/nl_interaction.py`）**：
  - 新增 `ingredient_box` 原料存储位置与 `deduct_ingredient_allocations` 原子扣减事务，自动提取茶叶、乳品、面粉、黄油、海盐、水果、贝壳、丝带、星砂等语义标签；支持 `%囤原料 [份数] <物品>` 与控制台快投智能入箱，且平时不向对话 Prompt 刷屏。
- **双层合成工坊 & 成品效果图渲染（`core/crafting.py`, `tools/habitat_tools.py`, `main.py`）**：
  - 内置 6 套居家与手工配方（`现煮暖香奶茶`、`海盐星星小曲奇`、`手调果香冰爽茶`、`星海贝壳风铃`、`星砂许愿玻璃瓶`、`手作星贝丝带礼服`），并支持对未命中具名配方的可食原料走 `try_tag_free_craft` 标签自由混搭；
  - 摆件成品自动落位对应角落并永久保留贡献者溯源铭牌，服饰配方成品同步解锁衣柜新穿搭；
  - 新增 **`craft_item`** LLM 工具与 **`/habitat craft`** 管理指令，支持 `render_image=true` 调用 `astrbot_plugin_image_generation` 渲染成品效果图并支持可选同气泡分享；自主生活环检测到材料齐备时自然涌现制作冲动。
- **WebUI 新增「原料与合成工坊」子版块**：可查看原料标签余量、一键投入原料、触发合成或「合成并渲染图」、为已合成物品补渲效果图、查看手作图鉴并增删自定义配方。
- 全库纯单测扩充至 46 项 + 集成测试 6 项，总计 **52 / 52 通过**。

## 0.11.0 (2026-12-11)
上线 **包 2：衣柜系统（`Wardrobe`）× `astrbot_plugin_image_generation` 生图插件深度联动**。

### 变更记录
- **衣柜与节律换装引擎（`core/wardrobe.py`, `core/memory_field.py`）**：
  - 内置 4 套贴合人设的穿搭预设（`星海常服`、`软绵海盐睡衣`、`午后软针织开衫`、`海风贝壳轻裙`），支持在 WebUI 或对话工具新增、切换与删除自定义穿搭（含英文描述与可选参考图）；
  - 默认随 Borbély 生物钟自动切换（夜间换睡衣、午休/暗面换针织开衫、清晨回常服），主动换装则锁定 6 小时避免被立刻覆写，并通过 `Projector` 以零数字短句融入感知。
- **与 `astrbot_plugin_image_generation` 双通道协同（`tools/habitat_tools.py`, `main.py`）**：
  - **底模解耦同步**：向生图插件安全同步不写死服装的 `星澜_换装底模`（保留原 `星澜` 设定图参考与外貌特征，不动原预设）与 `穿搭·<名>` 预设；
  - **新增 `wardrobe_action` 工具 + `/habitat wardrobe` 指令**：支持 `list_outfits` / `change_outfit` / `create_outfit` / `take_home_photo`（经 `image_generation.public_api` 遵守完整安全审核与额度，成图通过 `on_decorating_result` 自动附进同气泡发送）；
  - **增强原生 `generate_image` 调用**：`on_using_llm_tool(priority=50)` 拦截指向星澜的自拍/立绘调用，自动替换为换装底模并补入此刻穿搭、所在小屋角落、窗外天气光影与手边摆件。
- **WebUI 新增「衣柜与影像」子版块**：支持可视化换装、开关随节律换装、一键同步底模预设、添加新穿搭、触发拍一张居家留影与查看缩略图相册。
- 全库纯单测扩充至 43 项 + 集成测试 6 项，总计 **49 / 49 通过**。

## 0.10.1 (2026-12-11)
包 1 UI 整合优化与快速投喂修复（并落盘进阶四包设计方案 `docs/home_advanced_upgrade_design.md`）。

### 变更记录
- **WebUI 导航整合（5 主栏统一架构）**：将「星澜的小屋」与「桌面与生活空间」合并为统一主栏 **「生活空间与小屋」**，内设 `小屋与桌面` / `定时补给排班` / `日记与梦境` / `带源刻痕` 四个子版块，消灭旧版扁平物件卡片与新空间卡片的分脑重复；桌面物件卡片同步支持份数（`余 X/Y 份`）、温度、饮用/食用智能动词、`存茶水角` 与 `摆窗台/书架` 操作。
- **修复快捷投喂逻辑错配（`plugin_api/web_api.py`, `app.js`）**：`send_test_feed` 新增 `_infer_feed_specs` 智能识别量词与冷热（如输入“一提矿泉水”“一箱海盐小饼干”自动识别为 6 份耐放常温补给并默认放进茶水角，不再误记为 `hot` 单份桌面件），同时前端新增 `品类 / 份数 / 温度` 快捷选择器。

## 0.10.0 (2026-12-11)
上线 **「家感虚拟生活空间 × 图片表情包多模态互动 × 多份长存茶水角 × 定时补给排班」** 全面升级。

### 变更记录
- **五大角落居家拓扑与动态氛围（`core/home_space.py`, `core/space_gm.py`, `core/projector.py`）**：
  - 将扁平桌面扩展为 **海天窗台 (`windowsill`) / 茶水角与小冰箱 (`tea_corner` + `pantry`) / 画案与手账桌 (`desk`) / 陈列书架 (`shelf`) / 软垫小窝 (`bed_nook`)**；
  - 随生物钟和海天天气/室内光影自然迁移所在角落与正在做的日常小事（生成 `生活/房间总览.md`），并在 `Projector` 浓缩融入 1 句空间现状与低频角落摆件溯源闪回（`Provenance` 铭牌永久记录送礼人与日期）；
  - 吃喝完结会留下极轻量的生活痕迹（空杯子/餐盒），累积后可在自主回合或 WebUI `tidy` 收拾干净；新增 `home_action` LLM 工具与 `space_interact` 的 `place` / `store_pantry` / `tidy` 支持。
- **多份储备（`servings`）与茶水角长期存储（`core/memory_field.py`, `core/nl_interaction.py`）**：
  - 一壶茶、一箱矿泉水、一盒饼干等可携带 `servings_total / servings_remaining`（3–8 份）与 `storable=true`，每次 `eat/drink` 只消耗 1 份，余量在茶水角保留多日；
  - 茶水角储备平时不向聊天刷屏，只在真渴了/饿了或自主巡检时自然提示；支持 `%囤 [份数] <物品>` 快捷入冰箱与 `/mail_item` `servings`/`location` 字段。
- **图片 / 表情包 / QQ 商城表情多模态空间互动（`core/multimodal_interaction.py`, `main.py`）**：
  - 完整解析 `Image`、`Face` 与 NapCat `mface`（忽略 `Reply` 引用图）；
  - Tier 0 零开销漏斗（群内仅 `@Bot`/点名/明确互动句触发，对 `Face` 与 `mface.summary` 走零模型快通道，URL/哈希 600s 去重缓存）；
  - Tier 1 调用支持图像模态的辅助模型识别食物/饮品（自动估算多份）、摸头/抱抱表情包（直接转温暖体感不积压信箱）与实体礼物，并严格否决游戏截图、报错截图和梗图噪音。
- **定时空间补给与缺水缺食兜底（`core/supply_scheduler.py`, `_clock_loop`）**：
  - 支持 `daily_time`、`interval_hours` 与 `low_vital_fallback`（缺水/饿极自动兜底温水饭团），含 `max_stock` 防爆仓上限与每日幂等键；零群刷屏、零额外 LLM 调用；新增 `/habitat supply` 与 `/habitat home` 指令。
- **WebUI 新增「星澜的小屋」主视角（`views/habitatConsole/`, `plugin_api/web_api.py`）**：
  - 展示动态天色氛围、五角落摆件溯源卡片（支持切换角落与摆放摆件）、茶水角余量进度条（支持一键 `-1份` 或囤货）、定时补给排班管理（含一键导入推荐预设）。
- 全库纯单测扩充至 41 项（无 `astrbot` 隔离环境跑通）+ 集成测试 6 项，全部通过。

## 0.9.0 (2026-12-11)
上线完整 **Borbély 双过程仿生物钟 + 社交电量 + 跨插件行为调制闭环**（使 `quiet_hours` 退居外部兜底）。

### 变更记录
- **多维仿生物钟引擎（`core/biorhythm.py`, `scripts/eval_biorhythm.py`）**：
  - 实现 Borbély Two-Process ($S(t)$ 稳态睡眠压力 $\tau_w=18.2\text{h}/\tau_s=4.2\text{h}$ + 双谐波昼夜节律 $C(t)$)、Åkerstedt TPMA 起床惯性 $W(t)$、Phillips–Robinson 醒睡滞回切换，以及对齐星澜人设「Mira 明暗周期」的 `social_energy` 社交电量耗竭/恢复模型与饱腹食困/饥渴躯体反馈；
  - 演化出 `deep_sleep / wind_down / wake_inertia / morning_clear / afternoon_dip / daytime_steady / evening_bright / dark_phase_rest` 连续相态，统一输出回复欲望 `reply_desire`、`budget_scale`、`attention_threshold_offset` 与 `silence_tendency`（对主模型严格零数字暴露）。
- **夜间睡眠真实降温（涵盖管理员与静默豁免会话）**：
  - 区分普通闲聊与任务/报错/急事（`_is_emergency_or_task`）：技术正事照常唤醒处理；非紧急深夜闲聊支持三种模式（`adaptive` 先迷糊短回一句再强引导 `keep_silent`、`soft_only` 仅缩小篇幅、`deep_rest_gate` 睡中连续闲聊直接安静挂起）。
- **四插件零硬依赖软协同（`attention_gate`, `reply_budget`, `suanle_bushuo`）**：
  - `attention_gate` 读取 `_habitat_threshold_offset` 动态升降群聊主动插话门槛（深睡 `+1.40`、暗面 `+0.60`、傍晚亮面 `-0.12`）；
  - `reply_budget` 读取 `_habitat_budget_scale` 动态伸缩非任务对话字数（深睡 `0.35–0.42x`、午后犯懒 `0.80x`、傍晚 `1.15x`），`task` 任务模式不缩水；
  - `suanle_bushuo` 读取 `_habitat_sleep_silence_nudge` 强化夜间/暗面 `keep_silent` 沉默引导。
- 新增 `/habitat bio` 指令与 WebUI 首页「仿生物钟与生理调制」四通道进度条与睡眠模式切换开关；全库纯单测（37 项）+ 集成测试（6 项）全部通过。

## 0.8.0 (2026-12-11)
基于 2026-12-10 全天 255 轮实机日志复盘，完成 6 项核心链路修复与夜间「做梦+日记归档」升级。

### 变更记录
- **修复自然语言投递漏杀、抢跑与信箱滞留（`core/nl_interaction.py`, `core/memory_field.py`, `main.py`）**：
  - 扩展 `_ACTION_CUE_RE` 覆盖常见中文口语投喂（如“先给你一杯可乐”“喝牛奶~”“给你买了/泡了…”），并加强 `L2_NL_SYSTEM_PROMPT` 对实物 `feed` 与躯体轻触 `act` 的区分；
  - 将 `on_message` 优先级提前至 `10`（先于 `attention_gate` 合并窗口，与合并等待并行跑 L2），`on_llm_request` 短等放宽至 `2.2s` 并在调试日志中明确记录 L1/L2 放行或拒收原因；
  - 将 `kind="act"`（摸头/抱抱）标记为即时体感消费（不再在 `生活/信箱/` 永久堆积 `unseen` 待办），清理已有历史积压。
- **修复跨群并行导致的 CAS 40% 评估丢弃率（`core/memory_field.py`, `main.py`）**：
  - `turn_seq` 分配从 `on_llm_request` 移至 `on_agent_done` 完成时刻，并将 CAS 顺序校验改为**按 `umo` 会话内严格单调**，防止别的群一句 2 秒水聊作废本窗耗时 30 秒的高 CoT 长评估。
- **隔离对象专属未了挂念 `open_loops` & 防跨窗偷吃（`core/memory_field.py`, `core/projector.py`, `core/affect_engine.py`）**：
  - `session_peer_context` 新增 `open_loops_json` 按 `(umo, actor_id)` 隔离对话约定/斗嘴事项；`Projector` 优先呈现当前窗口递来的物品。
- **治理自主环 45 分钟流水账日记并上线夜间「做梦 + 日记归档」（`core/autonomous_loop.py`, `core/circadian.py`, `tools/habitat_tools.py`）**：
  - 空闲唤醒阈值上调至 3.5h，新增 3 小时写日记冷却引导；
  - 夜间做梦循环新增**自动归档日终日记**：先将白天的零散时间流水完整备份到 `生活/日记/.raw/YYYY-MM-DD.raw.md`，再合成一篇连贯完整的散文体个人日记写回 `生活/日记/YYYY-MM-DD.md`（附 `<!-- ARCHIVED_DIARY -->` 标记防重），并同步筛选 `scar_candidates` 激活 `刻痕.jsonl` 沉淀。
- 单元测试扩充至 33 项（全部在无 `astrbot` 隔离环境通过）+ 集成测试 5 项，总计 **38 / 38 通过**。

## 0.7.1 (2026-12-10)
WebUI 分版块独立滑动 + 真后端分页与检索重构。

### 变更记录
- **WebUI 视口锁定与分版块独立滚动（`views/habitatConsole/styles.css`, `app.js`）**：
  - 桌面端锁定 `.shell` / `.sidebar` / `.main` 为单屏 `100vh` 布局，修复内容积累后整页无限拉长的问题；
  - 总览页各核心卡片（「快变显著关切张力」「未了挂念与情绪余波」「控制台」「GLANCE」「精准静默门控」）均采用独立 `.scroll-pane` 有界滑动容器，并配吸顶表头 `.table-scroll`。
- **子页签拆分与真后端分页/筛选（`plugin_api/web_api.py`）**：
  - `桌面与生活空间` 拆分为 `桌面物件与念头 / 生活日记 / 夜间做梦 / 带源刻痕` 四个子页签；`双轨评估与CoT` 拆分为 `评估摘要 / 多群分寸隔离 / CAS 并发审计` 三个子页签；
  - `get_space`、`get_evaluations`、`get_relations` 全量支持真后端分页参数（`page / page_size`）、`cot / overt` 模式过滤、人物档案关键词检索与按月/类型时间线过滤。

## 0.7.0 (2026-12-10)
完成 P0 公共发行默认配置清零与 P1 死逻辑闭环修复、跨平台事件解耦、纯单测/集成测试分离与《项目自述》重构。

### 变更记录
- **P0 公共配置清零与安全开箱**：
  - `_conf_schema.json` 与 `core/config_utils.py` 移除所有作者私人默认值：`admin_qq`、`admin_umo`、`space_root` 均默认为空（`space_root` 留空自动落入 `plugin_data/.../space/`），`bot_names` 默认为 `[]`，`extraction_mode` 默认改为省流模式 `significant_only`（既有本机已持久化配置不受影响）。
  - `extract_platform_identity()` 默认仅信任宿主 `event.is_admin()`（非空 `admin_qq` 时追加比对），杜绝陌生人撞号越权；`core/quiet_resolver.py` 与 `main.py` 移除本机绝对路径硬编码，改为由 `data_dir` 动态推导；未配置 `admin_umo` 时 `wake_once` 安全跳过。
- **P1 修复 `_derive_mention_policy()` 死逻辑并接通表达闭环**：
  - 修复 `affect_engine.py` 原两分支同返回 `"soft_echo"` 的死逻辑，真正区分 `tone_only`（收敛克制）、`explicit_share`（高唤醒正向关切可自然提起）与 `soft_echo`，同步写入 `CommittedSnapshot.mention_policy` 并由 `projector.py` 在临时块中实际落实分寸引导。
  - 抽离平台专属 `detect_poke_to_self()`（跨平台无 `raw_message` 适配器安全降级）。
- **P1 严格分离纯单元测试与宿主集成测试**：
  - 重组为 `tests/unit/`（6 个文件 30 项，在主动拦截 `import astrbot` 的纯标准库 Python 下全部通过）与 `tests/integration/test_astrbot_host_sdk.py`（5 项宿主 SDK 集成验证）；更新 `README.md` 纳入《项目自述》与真实分层测试指令。

## 0.6.0 (2026-12-10)
完成分群/分用户精准静默耦合、夜间生物钟“睡眠/做梦”循环与 `LivingMemory` 联动、主动推断异稳态真实落地与全套参数标定/消融实证。

### 变更记录
- **精准静默判定（`core/quiet_resolver.py`）**：完整对齐 `astrbot_plugin_quiet_hours` 的群/私聊匹配算法（优先读取运行中插件实时内存状态，兜底读配置/临时状态/节假日缓存）：准确区分“鱼群静默只作用于 `735668721` / `751966140`”、“`910170207` 等群在工作日高峰豁免”以及“管理员对所有静默全时段豁免”；并在 `on_using_llm_tool` 阻止自主外发穿透非豁免静默群。
- **生物钟与夜间做梦循环（`core/circadian.py`）**：耦合 `夜间宵禁`（00:00–06:00），睡眠时段自动暂停常规自主冒泡，每晚执行 1 次做梦整理（写 `生活/做梦/YYYY-MM-DD.md` 与睡前日记）、通过认知重评真实消解部分 `emotional_debt`，并在安全锁保护下联动 `astrbot_plugin_livingmemory` 执行 `consolidation_manager.maybe_run("daily")` 与 `atom_lifecycle_manager.run_maintenance()`。
- **真实主动推断异稳态与三阶段 ToM（`core/affect_engine.py`, `core/cot_extractor.py`）**：
  - **废除 `new_levels[d] * 0.82` 快捷数值缩减**；改为显式计算可预测内感受负荷 $L_{\text{allo}}$ 并通过期望自由能 $G(\pi)$ 在 4 类 Gross 策略（认知重评、注意转移、情境撤退、表达调节）间选型，张力仅在真实调节行为执行（做梦重评、日间预期对齐、消费空间物件）时因果缓解。
  - 在 `cot_extractor.py` 强制校验 HitEmotion 式三阶段因果 ToM（`stage1_observation -> stage2_mental_state -> stage3`）与 AppraiSal 风格证据类型权重（`explicit_cot / clear_utterance / behavioral_cue`）。
- **可复现标定与消融实验（`scripts/eval_calibration_ablation.py`, `docs/calibration_and_ablation_report.md`）**：完成 81 组参数网格标定（选定 `1.0h / 36.0h / alpha=0.35 / beta=0.55`，综合得分从 `0.8242` 升至 `0.8814`）、4 组消融实验及基于本机真实 72 轮 `判断摘要.jsonl` 的回放校验（误触发率从 81.9% 降至 2.8%）。
- 新增 `/habitat quiet [群号或UMO]` 与 `/habitat dream` 指令，并在 WebUI 增设精准静默状态面板与做梦整理入口；全库 29 项离线与 SDK 测试全过。

## 0.5.0 (2026-12-10)
新增 AstrBot `v4.30+` 原生扩展 WebUI 控制台、完整运行手册与规范化仓库整理。

### 变更记录
- **AstrBot 4.30+ 扩展 WebUI（`views/habitatConsole/` + `plugin_api/web_api.py`）**：
  - 在 `metadata.yaml` 声明 `views: habitatConsole`（`target: plugin_page`），采用 `views/` 规范目录与 `window.AstrBotPluginView` Bridge SDK，自动继承宿主亮暗主题变量。
  - 基于 `astrbot.api.web` 注册 `overview / space / evaluations / relations / action` 5 组后端接口（并在 `terminate()` 卸载清理防僵尸路由），支持总览内景、桌面物件调试、CoT/语境评估账本、人物物证、时间线审计与开关/唤醒操作。
- **文档与仓库整理**：新增完整运维与用户手册 `docs/operations_manual.md`，规范化重构 `README.md` 并附完整文档导航链接。
- 新增 `tests/test_webui_offline.py`，校验证件 `ViewSpec` 模型校验、`HabitatWebApi` 5 组路由与操作、前端 JS 语法（`node --check`）。

## 0.4.0 (2026-12-10)
M3 隔离会话自由自主环与技术防洪保护上线（M0–M3 完整闭环）。

### 变更记录
- 新增 `core/autonomous_loop.py`：
  - `AutonomousSessionManager` 通过 `db.create_conversation()` 创建并轮转隔离 `autonomous_cid`，绝不调用 `new_conversation()` 劫持管理员当前对话。
  - `AutonomousController` 基于 `AgentWakeupEvent(source="background_task", role="admin", agent_session=...)` 与 `_send_gate_internal=True` 唤醒，支持空闲优先守卫、管理员来信 `stop_signal` 立即让路、`quiet_hours` 客观时段感知、以及无每日次数/对象硬上限的纯材料注入。
  - `OutboundFloodGuard` 通过 `@filter.on_using_llm_tool(priority=50)` 拦截自主回合对 `send_message_to_user` 的短时间高频重复刷屏，把机器防洪与角色社交自由解耦。
- `main.py` 修复自主回合不误增管理员个人 `relation_evidence` 与 `session_peer_context` 的边界，新增 `/habitat auto on|off` 与 `/habitat wake` 管理指令。
- 新增 `tests/test_m3_offline.py` 4 项测试，全库 23 项回归全部通过。

## 0.3.0 (2026-12-10)
M1.1 多群分寸隔离补丁 + M2 三通道空间交互与工具落地。

### 变更记录
- **M1.1 修复**：新增 `session_peer_context` 表按 `(umo, actor_id)` 隔离 `other_intent_tom`、`stance_hint` 与 `last_expectation`（带 TTL 过期），防止 A 群的对话分寸提示和预期误差串入 B 群；全局 `affect_state` 仍保留跨群连续心境底色。
- **M2 通道 A/B（`core/nl_interaction.py`）**：新增平台身份强锚定与 `Reply` 引用/他向 `@` 剥离；实现 L1 毫秒预筛 + L2 轻量模型四项否决门控（非当前动作/非面向星澜/转述引用/角色扮演越权）两级自然语言互动解析（支持同轮 800ms 短等即刻可见）；支持 `%喂 / %递 / %摸头 / %送信 / %空间 / %寄` 与管理员 `/mail_item <json>`（剥离预设情绪台词，只留物理可供性），并同步接入戳一戳物理感知。
- **M2 通道 C（`tools/habitat_tools.py`）**：注册 `space_interact`（动作觉察校验+仅在食用/饮用时变更饱腹与水分）、`space_write_trace`（日记与带源带域刻痕）、`inner_thought_manage`（念头池）与 `recall_peer_context`（基于 `mode=ro` 的隐私隔离记忆桥）4 项 LLM 工具。
- 补全 `tests/test_m2_offline.py` 5 项测试，全库 19 项回归全部通过。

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

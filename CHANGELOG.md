## 0.29.0-alpha (2026-12-28) — 移除灰测自主刷群发言链，保留内生情感/节律与做梦整理

- **移除灰测功能**：内嵌的「独立自主刷群并发言」功能（M3 自主发言环）经线上灰测效果不佳，整条剔除：
  - 删除 `AutonomousController.wake_once` 发言投递方法、`_clock_loop` 中的内生冲动/刷群唤醒分支，从此任何代码都不会再自动或手动发起绕过外部门控的 `AgentWakeupEvent` 自主回合；
  - 移除插件管线中为自主回合特设的钩子（`strip_external_chat_scene_for_autonomous`、`guard_autonomous_outbound_tool`、`_attach_autonomous_browse_images`）与 `/habitat wake`、`/habitat auto` 命令；
  - `_conf_schema.json` 清理纯自主发言开关参数（`autonomous_enabled` 等 8 项）；WebUI `wake_once` 动作返回明确的已移除提示；`_is_auto_enabled()` 恒为 `False`。
- **完整保留**：内生情感/生理/心情系统与正常回复时的状态注入（`on_llm_request` 正常链路）、`habitat-state` 服务（`status`/`modulations` 照常提供心情 `mood`、节律阶段 `bio_phase`、回复欲望 `reply_desire`）、内生时钟后台维护（空间补给、天气、关系与家园推进）与夜间做梦整理（`dream_cycle`）。
- **测试基线调整**：移除对应已删功能测试；修复跨插件冒烟测试 `exec_module` 时临时加入被测模块目录的导入问题；README 版本徽标与测试计数徽标同步至 481 unit / 5 integration。

# Changelog

## 0.28.3-alpha (2026-12-28)
`xinglan` 分支模型语义边界裁判与主人「无视/忽略」指令联动升级（本版仅提交到 `xinglan` 分支，不打 tag、不发 GitHub Release；`main` 保持不动）。

### 新增与优化
- **语义边界裁判合并进现有每轮评估调用（0 新增模型请求）**：`AppraisalResult` 增加 `interaction_boundary`（`friendly`/`unclear`/`violation`）与 `boundary_reason` 可选字段，`cot_extractor` 在现有 `kimi-k3.2-flash` 评估提示词中请模型语义判定「双方自愿玩闹 / 一般模糊 / 单方面越界侵犯（强行 RP 暴力、恶意 baiting、逼迫服从、反复纠缠）」。本地严格保守处理：缺失或非法字段一律归为 `unclear`，本地规则兜底 `local_fallback_appraisal` 恒为 `unclear`；仅当模型明确判为 `violation` 时，`sanitize_bystander_appraisal` 关闭「含玩笑/嘴硬字样就洗白成 `approach`」及旁观丢弃逻辑，并驱动关系 `boundary_strain` 累积（映射档位由本地常量决定，不由模型输出数值）。
- **主人「无视/别理/拉黑」自然语言指令联动**：新增纯本地意图解析 `parse_ignore_intent`（支持常见中文表达与时长如「半小时/两小时/30分钟」，排除「别理我」自指、「不用无视他」取消句与旁白叙事；区分取消屏蔽 `cancel`）。仅对管理员生效：明确 QQ / `@` / 引用回复对象立即本地写入全方位冷静屏蔽（默认 120 分钟，5~180 可调）或解除；**指代不明时**后台发起**至多 1 次**轻量 GM 模型调用（`gm_provider_id`，`max_provider_attempts=1`）从该会话最近发言候选者中解析目标，严格校验「目标在候选内、非管理员、非 Bot 自己、`confidence >= 0.8`」才执行，结果记入 `runtime_meta.last_gm_ignore_resolution_json` 供审计。
- **GM 子智能体（550W MOSS）新增第 9 类受控提案 `boundary_cooldown_adjust`**：通过 `gm_propose_action` 提出 `action=set|clear`、`actor_id`、`minutes`（5~180）的冷静屏蔽提案，**必须经管理员在 WebUI 点「确认应用」后才执行**，参数硬校验拒绝管理员 QQ，`rollback_snapshot` 记录提案前屏蔽表快照并支持一键回滚。

## 0.28.2-alpha (2026-12-28)
`xinglan` 自用分支维护版：在保留星澜温和善意人格底色不变的前提下，系统性补齐对骚扰、越界与无理纠缠的拒绝、反击与自主止损能力（配套全栈提示词冲突清理与外部插件边界对齐）。

### 自我边界与反击核心（本版新增）
- **关系反感/边界压力轴 `boundary_strain`**：存储于 `relation_evidence.axes_json`（向后兼容默认 0，不改 schema 版本），对肢体推搡击打、贬低挑衅、强行逼迫等越界信号与 `irritated/guard/withdraw` 信号累积（已有反感时再次冒犯加速累积），真实扣减 `warmth`/`trust` 并把「爱动手挑衅/说话让人不舒服」写进关系 `note`，纠正过去「越骚扰好感与信任反而上升」的问题；20 小时半衰期自然衰减（不受好感 48h 宽限限制）。
- **`strained` 去受气包文案与按责任分方向**：删除统一「语气收着等台阶」；区分「对方理亏惹我」（不主动递台阶、不必讨好，对方再阴阳怪气就冷脸顶回或不搭理）与「自己理亏」（温和翻篇）；`render_projector_cue` 仅在 `boundary_strain ≥ 0.35` 时输出边界提醒、`≥ 0.65` 时输出自我边界与反击提示（日常低值零对抗提示，防矫枉过正），并明确反激将（不回「谁跑了/谁怕了」自证）、拒绝不道歉、`keep_silent` 正当止损、不拿喊主人当求救盾牌。`projector` 在 `boundary_strain ≥ 0.35` 时不再喂旧 `延续互怼` 类 stance。
- **评估器去善意偏置（`cot_extractor.py`）**：区分「双方乐在其中互损」与「一方持续单方面进攻/贬低/动手/激将」，后者即使包裹玩笑或星澜嘴硬也如实标 `guard`/`irritated`，禁止 `stance_hint` 写「延续互怼」。
- **全方位冷静屏蔽（`core/boundary_cooldown.py`）**：持久化于 `runtime_meta`（5–180 分钟，默认 45 分钟，过期自动失效）。四面同步隔离：① 高优先级入站钩子 `priority=2000000` 对命中对象**群聊与私聊统一 `event.stop_event()`**（0 模型调用）；② `chat_browse` 刷群新消息与私聊未读同步过滤冷静对象；③ 自主外发 `send_message_to_user` 拦截私聊发冷静对象及群内 `@` 冷静对象；④ 自主 prompt 明确列出当前冷静回避名单。**管理员/主人 100% 豁免**。提供 `inner_thought_manage` 新增 `cooldown_user`/`resume_user`/`list_cooldown` 操作（不增加常驻工具总数）与管理员命令 `/habitat avoid [QQ] [分钟]`、`/habitat unavoid <QQ>`。
- **`space_interact` 工具回执防念 ID**：返回给模型的执行结果包入 `<system_receipt>` 明确标注「仅供知晓结果，禁止把 ev_ 编号或『已放入』流水原样念出来」，减少系统流水台词外泄。
### 同日早些时候的自主环防重发与刷群热修（随本版一同正式纳入）
- **自主环唤醒「回复过一轮又再回一轮」全场景根治（私聊主人/其他私聊/群聊通用）**：从宿主 `conversation_events` 持久化的自主容器跨轮历史（`autonomous_cid`）中完整取出模型当轮输入和思维链对账，查明三个叠加真因：① **外部插件注入旧私聊 ID 清单与「禁静默」指令**：`【最近消息 ID】` 只列对方旧消息（如 19:35 的「拉钩」id、07:22 贴贴图 id）不列她已回的答复，模型误判 `We didn't reply to that yet` 用 `[quote:...]` 重答；`<reply_budget>` 注入「正常任务别调 keep_silent」与 `<conversation_scene>`「System 在直接和你交流，接着聊就行」诱导她硬找话交差。② **内景自主 prompt 把「陈旧情绪余韵 / 心里挂着」当未完成任务喂入**：21:09 月盈问关系已答过，21:18 `当前心境余韵` 仍写「想给月盈明确亲近的关系定位」导致 10 分钟后又表白一遍；22:03:09 群里刚回过 Fenger 梗，22:03:59 余韵「想下场拱火」又推她 50 秒内重发同梗。③ **自主容器 `req.contexts` 跨轮堆积几十轮旧 prompt**（内含过去十几小时的旧「新消息」片段）。
- **根治「自己已回过的梗被隐去、隔十几分钟重答已撤回旧话题」**：追查 `traces.db` 中 12:39:40 自主回合模型实际收到的 8232 字提示词原文发现三处叠加成因：① `@` 救援只看「后 5 行非 bot 消息」，快刷屏群里她被插话 11 行后才在 2 分多钟后回复，导致已答 `@` 被误判成未答塞进新消息；② 新消息区过滤掉所有 `assistant` 行，而 `前情背景` 只取新消息最小 `id` 之前的行，导致**她自己 12:28~12:29 已经复述过的 5 条回复在模型视野里完全消失**，只看到「你复述一下」指令于是重答；③ 自主回合绑定管理员私聊容器，模型把私聊待办/对话语境带到群里发话（同轮自白「回应维C…私聊保持安静」）。
- **历史回放验证与回归测试**：过去 24 小时 29 次真实刷群冻结快照回放，展示为「新消息」的已回复用户发言为 **0 / 817（0.00%）**，其中 12:39:40 轮新消息区完全不含荤段子与「你复述一下」，背景区完整呈现她 12:28–12:29 的复述原话；新增 2 项真实事故现场回归测试（含 11 条插话间隔的已答 `@` + 她后续发言可见性断言、自主 prompt 场景边界断言），更新相关测试与 README 单测计数。

## 0.28.1-alpha (2026-12-27)
汇总 `v0.28.0-alpha` 之后的稳定性与质量维护包（先在 `xinglan` 自用分支发布）：自主刷群防重复回复与防翻旧账、WebUI 顶栏重叠修复、单测桩与宿主集成彻底分离、评测脚本跨机可复现化与全仓文档/README 一致性校准。
### 日志

- **自主刷群重复回复与翻旧账根因修复（实测回放验证）**：排查过去 36 小时 38 次真实刷群冻结快照发现，原版有 **76% 的轮次**把「她已经在群里回复过的用户消息」再次当作 `自你上次看后有 N 条新消息` 喂给模型（占展示消息的 **38.5%，701/1820 条**；例如 09:40 刚回过的话，09:41 又被当新消息带上 `⚑ 提到你/@你` 标签置顶催回），且 `fresh_since` 90 分钟窗口与上下文旧 `@` 标签诱发 `10:11` 接 09:57「雷霆大思考」旧梗、重复接自己 09:55「后半句」等翻旧账。现修复：① 新消息区只收**她最后一次群内发言之后新来的、且在新鲜回复窗口内**的消息（发言位置对齐游标，已回复的普通旧话不再当新消息）；② 她发言前的普通群话只进 `前情背景`（上下文永不加 `⚑ 提到你/@你` 标签，标题明示勿回旧话），仅对「无 `reply_to` 引用回复、且其后 5 行/5 分钟内无她紧跟回复」的真未答 `@` 做保留救援；③ 新增真实生效配置 `chat_browse_reply_window_minutes`（默认 15 分钟），超龄冷话题不进可接新消息区；④ 所有 SQL 增加 `timestamp <= now` 严格上界，未被预算选中的群游标不再被静默推前；⑤ `compute_browse_impulse` 内源唤醒动因改用同一套已过滤口径（只统计她发言后真正未接的新消息与用户点名，不再因已回复旧 `@` 或她自己话里带名字误催醒）；⑥ 提示词顶部明确「前情背景勿回、留意几分钟前时效防翻旧账、别重复接自己刚说过的梗」。经 38 个历史真实快照回放验证：已回复混入率由 **38.5% 降至 0.60%**，仍有 **35/38** 轮保留新鲜未接群聊素材；新增 6 项防重复专项测试。

- **顶栏 UI 重叠修复**：将顶部 HUD 从单行多弹性块硬挤改为上下两行结构化流布局（`.hud-top-line` / `.hud-bottom-line`）。修复「星湾小镇 / 次元传送门」视图切换器原先以 `position: fixed; top: 88px` 悬在顶栏下方、顶栏换行变高后按钮被遮且玻璃底板从下方露出的问题——现已将切换器收进顶栏第二行右侧与操作按钮并排；副标题固定单行省略显示并附完整 `title` 悬停提示（不再折行冒出半句「小窝」），状态与好感胶囊限制最大宽度、胶囊间保持正常间距；在 1920/1525/1366/1200/1017/900/768 七档浏览器宽度下经真实 Chromium 引擎矩形测量验证 0 重叠、0 顶栏外露。

- **单测桩与宿主集成彻底分离（修复「单测绕过 stub」）**：补全 `tests/unit/__init__.py` 为完整的纯标准库 AstrBot 宿主桩（`filter` 全套装饰器、`Star`/`StarTools`、`ProviderRequest`、`Image`/`Plain`、`GreedyStr`、自主唤醒值对象与 `astrbot.api.web`），桩包 `__path__ = []` 阻断真实 `astrbot` 从 site-packages 泄漏；`scripts/run_tests.py unit` 在干净子进程中**先导入 `tests.unit` 安装桩、再带 `top_level_dir` 发现测试**（裸跑 `unittest discover -s tests/unit` 不带 `-t .` 会跳过 `__init__.py` 的问题在文档与运行脚本中明确说明并统一规避），并在测试后断言桩未被替换且无任何带真实 `__file__` 的 `astrbot.core.*` / `astrbot.api.star.*` 模块泄漏。将直接依赖宿主内部类的用例（`PluginServiceRegistry`/`CommandFilter`/`ToolSet`/`ProviderRequest`/真实 `llm_tools` 与 `docstring_parser`）无损拆入 `tests/integration/`（`test_service_contracts.py` 迁入集成目录，新增 `tests/integration/test_main_host_coupling.py`）。实测纯桩单测在**完全未安装 AstrBot**的裸 Python 下也能 0 失败运行。

- **清除硬编码私人路径**：移除测试与评测脚本中的本机绝对路径（如 `D:\QQbot\...`、`D:\XingLan_Space` 与 `C:\Users\...` 私人绝对链接）。测试与脚本改用仓库相对路径、CLI 参数或环境变量（`--plugins-dir` / `IHH_TEST_COMPANION_PLUGINS_DIR`），Pillow/`httpx` 未装时可选项优雅跳过。

- **评测脚本可复现化与数值重同步**：`eval_calibration_ablation.py` 与 `eval_biorhythm.py` 增加 `--out`、`--check`（只读比对，不通过退出码 1）与本地真实日志参数 `--digests`/`--qq-journal`（传真实日志默认只打印到 stdout、绝不污染仓库基准 JSON）。消融默认回放改用固定种子生成的 120 轮基准语料（归档于 `scripts/fixtures/replay_judge_digests_fixture.json`），生物钟默认 `qq_hourly_dist` 固定用归档参考基线向量；修复 `print("\\n")` 字面反斜杠与 Windows UTF-8 stdout。重生成 `eval_results.json` 与 `biorhythm_eval.json`，`calibration_and_ablation_report.md` 主表更新为当前代码真实输出（保留 v0.6.0 旧值小字历史说明，消除并列最高分被隐藏的误导并写明 `slow_at_12h` 口径），同步修正 `DynamicsParams` 过时数值注释。

- **架构路线图、SVG、运维手册与 README 全面校准**：重写 `docs/subsystem_architecture_and_roadmap.md`（扩展为 S0–S9 十个子系统完整模块归属、跨子系统约束、已完成里程碑复盘与真实未落地后续路线），同步更新 `system_architecture.svg`（补 S9 卡片、修正 11/12 工具与交互数），历史设计文档加版本快照 banner 并去除本机绝对链接。`operations_manual.md` 配置表与 `_conf_schema.json` 对齐，补部署清单漏项、纠正 `max_inject_chars` 默认值与成本门禁说明。清理 `_conf_schema.json` 中 3 个尚未实现代码读取分支的死开关（`world_npc_llm_dialog`、`world_director_llm_brief`、`world_map_provider`），把 `portal_from_home`（`false` 时需先去海湾小广场开启）真实接入 `portal_travel` 门禁。




## 0.28.0-alpha (2026-12-26)
全新三层世界拓展：在保留海畔阁楼室内的基础上，加入星湾小镇聚落、通往真实地理世界的次元传送门、可主动使用的实用物品体系，以及配套的种植采集、零花钱与自制品出售经济和同步 WebUI。本版本在 `xinglan` 自用分支一次性发布（P1–P4 分阶段开发与分阶段全量门禁验收）。

### 日志
- **可实用物品第四类 `utility` 与主动使用动作 `use`**：新增组件 `ihh:utility`（注册进校验器与 GM 造物工坊白名单）和内置 14 类实用物品目录（雨伞、保温杯、暖手宝、蒸汽眼罩、手电筒、园艺水壶、园艺铲、鱼竿、野餐垫、望远镜、外用清凉油、清洁抹布、防晒霜、闲书）；彻底修复「雨伞只能当装饰摆、手电筒/暖手宝被启发式误判成食物吃」的问题（`is_curio` 排除 `utility`、`namespace_id = util:*`、词根误判纠偏）。`space_interact` 新增 `use` 动作，走独立非胃结算：耐用度/次数扣减同步物化 `stack_json` 与 `stack_hash`，产生有时效的 `util_*` 状态卡（接入 `apply_direct_effects` 按 `expires_at` 自动过期），**不增加胃内食物负荷、不走胃 PK、不写味觉残留**；磨耐用具磨损改变 `stack_hash` 不误混堆；户外契合场景全额生效、错场景温和吐槽。新增 `%用 <物品>` 指令与 `%喂` 对实用物品的引导拒绝文案。
- **三层世界空间与随身小包 `bag`**：`home`（阁楼）↔ `village`（星湾小镇）↔ `portal_real`（真实地理场景）由 `world_state` 统一记录；移动带步行/次元跨越倒计时（`in_transit_until` 到点由 `advance_time` 自动落点），支持随身背包 `bag` 与回阁楼摆放；深夜到点回家保护生物钟。`Projector` 与 `GLANCE.md` 在她在户外时注入非数字当前外景位置提示（在家时注入零增量；修复「心情中性早退」导致在外时丢失位置提示的边界问题）。
- **星湾小镇 8 大场所与种植/采集/垂钓**：海湾小广场（含月汐传送门地标）、海风公园、月汐海滩、半山花田农场、集市商店街、街角茶馆咖啡屋、后山树林与溪边、旧渔港栈桥；最短路径步行耗时。6 块菜畦种植 5 种作物（真实生长阶段、浇水加成上限 20%、收获物化为对应数据包食材组件，溯源 `grown`）；分场所采集池（15 分钟资源刷新冷却、夜间后山需手电筒照明解锁夜光稀有采集）；海滩/渔港/溪边两阶段抛竿收竿垂钓（需带鱼竿、扣竿耐久、时机窗口判定渔获与惊喜奇物）。以上自产/自钓来源均为非 `gift/mail`，自吃绝不给任何人刷赠礼好感。
- **简单经济与零花钱账本（星贝）**：货币「星贝」，每日零花钱默认 **120 星贝**（`economy_daily_allowance` 可调），跨天首次推进按日期幂等发放、允许累积储蓄；6 家实体店货架（食材杂货、种子园艺、日用百货、旧物寄卖、水产、茶咖）每日日期种子特价（当天折扣不重复叠加）与收购热潮标签；购买扣钱记 `world_ledger` 发物入包（失败自动反向退款），出售自制品/农产品/奇物按品质与当日热潮折价变现；钱包与账本同事务更新、批次 FIFO 扣减不为负，不设每日出售次数硬顶。
- **8 位功能性 NPC 与本地模板对话/世界事件（0 额外模型调用）**：老周、禾婶、林姐、旧物先生、海伯、苏姨、小满、阿澈各有固定人设与独立 NPC 关系表 `world_npc_relations`（与真人关系表完全隔离）。默认 `world_npc_llm_dialog=false` 走多意图 × 多关系档 × 防复读队列的本地模板对话引擎（带真实货架价格/天气/事件插槽）；每日小镇简报默认本地日期种子确定性生成（`world_director_llm_brief=false`，同一天重载不漂移）。预置 22 个本地世界小事件，可参与领奖/完成任务，过期事件自动生成自然收尾写入小镇纪事 `recent_events`；`WorldCausalDirector` 在原有每日上限预算内把近期外部生活见闻转成她的生活素材念头（去数字、不自动外发）。
- **次元传送门与真实地理世界（免费 OSM 栈，免 Key）**：`geo_travel.py` 默认 `world_map_provider="osm"` 使用 Nominatim 地理编码（30 天 `world_geocache` 缓存 + ≥1.1s 节流与合规 User-Agent）、Overpass 周边真实 POI、Open-Meteo 目的地实时天气与日出日落、Wikipedia 人文百科摘要；18 个内置离线真实坐标地标断网可去。真实场景内可 `go_poi` 去周边真实店和公园、`sightsee` 观景记录见闻、`try_local_food` 买预置 29 城地方特色小吃（走真实胃 PK，预置外城市用真实餐饮 POI 店名冠名）、`buy_souvenir` 买带地名与日期出处故事的纪念品带回家摆窗台；**目的地天气与家里天气完全隔离**；她可用 `write_note` 以第一人称亲手写旅行手账（原样存入 `生活/旅行手账/` Markdown，不代写）并在旅途拍照自动带上当地天气外景提示与存入旅行相册。
- **插件常驻工具 9 → 11**：新增 `world_explore` 与 `world_market` 两个聚合工具（`space_interact` 扩 `use`），日常外出/旅行/种植/买卖/聊天工具面精炼；`Projector` 仍严格受原注入字符预算约束。
- **WebUI 同步升级（三画布视图 + 七世界页签 + HUD 胶囊）**：顶部新增 📍 当前位置胶囊与 🪙 星贝钱包胶囊；画布视图切换新增「🏘 星湾小镇」（SVG 海湾小镇地图、道路连线、场所节点状态角标与在场 NPC 名牌、Q 版立绘位置与旅途插值移动、点击场所看详情）与「🌐 次元传送门」（发光门环动画、当前真实目的地与天气卡、搜索候选与热门出发）以及「🗺 小镇面板」直达按钮；抽屉新增 7 个液态玻璃世界页签（小镇总览与小镇纪事、小钱包与账本流水、种植菜畦、商店与寄卖估价、背包与实用物品、传送门与当前旅程含真实 POI 与百科、旅行手账与相册含安全越界防护缩略图和她自己写的手账全文）。新增只读 `GET .../world` 快照接口与 13 个 POST 动作，前后端 `action` parity 100%。
- **管理指令与群友轻互动**：新增管理员 `/habitat world`（`status/go/home/money/allowance/give/events/portal/trip`）；群友可用 `%去哪了`（只显示公开位置描述，绝不泄露钱包余额）。
- **运维 GM 世界巡检与提案扩展（工具数仍 12）**：新增 `collect_world_hard_probes` 6 条零 Token 世界硬探针（钱包负余额、账本不一致、旅途超时未落点、菜畦阶段非法、已售/用尽物品仍活跃、深夜未归）并入现有指纹去重/重开/闭环巡检，遥测新增 `world` 小节；`gm_propose_action` 支持 8 类提案（原 5 类 + `world_allowance_config`、`world_wallet_adjust`、`world_event_inject`），带前置校验与回滚（钱包回滚走反向冲正账本流水，绝不删旧账；事件回滚标过期归档）。
- **数据库与配置**：`SCHEMA_VERSION` 从 10 升级到 **11**，新增 13 张 `world_*` 表，建表与初始化 seed 全部幂等（已在真实线上库只读备份副本上演练 v10→v11 迁移：物品与关系行数零丢失、探针零误报）。新增配置 `economy_daily_allowance`（120）、`world_map_provider`（`"osm"`）、`world_npc_llm_dialog`（false）、`world_director_llm_brief`（false）、`portal_from_home`（true）。新增离线测试覆盖 P1–P4 全部边界、500 步经济压力守恒与 72 小时随机生活长程浸泡。


## 0.27.1-alpha (2026-12-25)
修正自主刷群中「纯图片/表情折叠成计数」造成的信息失真：很多时候图片本身就是话题原点、文字讨论围绕图片展开，现在让星澜真正能看到图。

- **图像按原时间顺序原位保留锚点，不再折叠丢弃**：取消纯图片剔除计数逻辑，图片行在消息流中显示为 `[图片 #Px]`；同一条消息连发多张图时标注 `[第1张 #P2] [第2张 #P3] …`（群友说「第四张」时能精确对到编号）；`image+text` 图文混排把行内本地路径替换为编号并保留真人文字与 `[引用]` 上下文，图与话题零脱节。
  - 仅索引 LivingArchive 归档 `media/` 目录内真实存在、后缀合法的图片文件（拒绝越界路径与系统文件）；本地文件已过期或不可读的行显示 `[图片（原图已过期/暂不可读）]`，绝不分配假编号、不泄露本机路径。
- **首回合自动附上精选原图（多模态，仅视觉模型时启用）**：按纯本地规则挑选「提到她的图 / 带文字讨论语境的图 / 亲友近期图」（`chat_browse_auto_images` 默认最多 6 张，设 0 或关闭 `chat_browse_auto_attach_images` 可关），在 `main.py` 的 `on_llm_request` 里对 `is_auto` 自主回合用 PIL（GIF 取首帧、EXIF 方向校正、缩放至 ≤1024 JPEG）编码成 `data:image/jpeg;base64,...` 放入 `req.image_urls` 随原请求直接发给本体模型，并在提示词末尾按顺序标明编号对应关系。**仅当当前模型 `provider_config.modalities` 支持 `image`（或未声明限制）时注入**，纯文本模型绝不硬塞图片触发接口 400。
- **只在自主回合动态挂载的按需看图工具 `view_chat_images`**：在 `on_llm_request` 里通过 `req.func_tool.add_tool(...)` 只给本轮自主回合挂载 `FunctionTool`（实现自定义 `call()`，宿主执行器直接调用），**日常聊天的常驻 9 个插件工具列表完全不变**。工具只接受本轮索引中的 `#P` 编号（兼容 `P1`/`#P1` 写法），拒绝外部路径或 URL，每次最多看 `chat_browse_tool_max_images`（默认 4）张；返回宿主原生支持的 MCP `CallToolResult`（`TextContent` + `ImageContent` JPEG base64），非视觉模型调用时返回明确文字提示不硬看图。
- **历史图片防膨胀**：参照本机 `context_aware` 的 `strip_tool_images` 做法，在 `on_llm_request` 中把历史上下文里属于 `view_chat_images` 的旧图像部分剥离替换成文字提示（不触碰用户真实图片与其它工具图片），避免自主会话 24 轮内反复携带旧图。
- **新增配置**：`chat_browse_auto_attach_images`（默认 true）、`chat_browse_auto_images`（默认 6）、`chat_browse_tool_max_images`（默认 4）。



## 0.27.0-alpha (2026-12-25)
自主生活环新增「模拟人刷群聊天」感知层：每次自主生活触发前读取各活跃会话近期新消息，由星澜本体自行判断是否有兴趣并用 `send_message_to_user` 接话。

- **新增 `core/chat_browse.py`**（纯本地 SQL，0 LLM 预处理、0 额外模型调用）：
  - **主数据源**：以 `mode=ro` 只读方式桥接 `LivingArchive` 的 `archive.db`（实时秒级落盘，含完整 `[引用:…]` 与 `[At:QQ]` 文本和 `role='assistant'` 星澜本人发言），能看到内景原先 `priority=10` 监听器因其他插件 `stop_event` 而看不到的日常群聊（那些没 @ 她、没触发她评估的纯闲聊群也能读到）。
  - **通用降级源（`builtin`）**：内景新增 `priority=maxsize-3` 纯被动监听钩子与环形表 `passive_chat_log`（不 `stop_event`、不写大库、仅 3000 行环形），当未安装归档插件或配置 `chat_browse_source=builtin` 时自动使用，为后续移植通用 `main` 留好后路。
  - **增量未读游标防复读**：游标持久化在 `runtime_meta` `chat_browse_cursors_json`，**仅在本轮自主回合正常完成（未被管理员来信打断）后提交**（`commit_browse_cursors_if_done`）；预览命令不推进游标，游标推进取会话 `MAX(id)` 一次性越过刷屏段，绝不把同一句话反复当新话题。
  - **消息清洗与兴趣锚点**：严格过滤 `session_blacklist` 黑名单群、过滤超过新鲜期（默认 90 分钟）的老群；纯图片/表情/转发折叠计数不带本地路径，保留引用上下文；星澜自己的发言标为 `[你刚才在群里说的]` 防跨群精分；标出 `⚑ 提到你/@你`（识别 `bot_names` 与 `[At:QQ]`）、发言者关系阶段（如 `熟人/挚友`），把提到她的群排在前面；前情背景与「上次看后的新消息」分小节标明。
  - **私聊未读单独成节 `[私聊未读待办]`**：只列最后一条是对方发的、超过 3 分钟宽限期（避免误标正在回复中的消息）、12 小时内的私聊，不混进刷群块；排除 `webchat` 会话。
  - **静默与隐私边界**：标出静默群「只可看不宜主动发话」，提示词明确禁止跨群/私串台；外发仍受原有黑名单、NapCat 离线转存念头池、精准静默与防洪四道闸约束。
  - **唤醒联动**：`chat_browse_wake_on_new_chat=true` 时，屋里无其他动因但群里有新动态也可触发一次刷群唤醒（仍受 45 分钟最小间隔、生物钟与管理员避让约束）。
- **配置项**：新增 `autonomous_chat_browse_enabled`、`chat_browse_source`、`chat_browse_max_sessions`、`chat_browse_max_messages_per_session`、`chat_browse_total_char_budget`、`chat_browse_freshness_minutes`、`chat_browse_wake_on_new_chat`、`chat_browse_include_private_unread` 共 8 项 schema 与默认值。
- **新管理员指令**：`/habitat browse [full]` 实时只读预览下一次会喂给星澜的刷群与私聊未读文本块（显示来源/群数/新消息数/字符数，不推进游标、0 LLM）。



## 0.26.0-alpha (2026-12-25)
内置 GM（550W MOSS）2.0 四包全量升级：源码精读与三层情绪提案回滚、v0.25 零 Token 硬探针与 Issue 复验闭环、认识送礼人与新工坊的世界生活导演与 GM 造物工坊、真实基线回放沙盒与 QQ 内 GM 交互。GM 模型保持现有配置不变；设计原则为**效果优先**。

- **A · 诊断准确性与受控提案闭环（工具 11 → 12）**
  - 新增 `gm_read_code_lines` 按行号读取完整函数源码（单次最多 250 行、仅限插件内源码/文档白名单路径），`gm_search_plugin_source` 增加 `context_lines` 上下文扩窗与返回预算；系统提示词要求下代码结论/Issue 前必须读函数体核实，杜绝单行 grep 脑补。
  - `gm_inspect_space_modules` 新增 `item_components`（数据包组件/物化/批次溯源 FIFO）、`pharma`/`physiology`（双室 PK 与药理状态卡）、`mood`（三层情绪基线/主导方向滞回）、`relationship`（新互动曲线与阶段滞回）、`weather`、`autonomous` 模块指南。
  - `gm_propose_action` 支持 5 类提案并在**落库前做强可执行校验**：`config_patch`（新增多键 `patches` 批量修改、白名单扩充至安全体验键）、`maintenance_op`（限定 `rebuild_projections`/`reload_component_pack`/`reconcile_auras`）、`relation_calibrate`（预检人物存在）、`cleanup_affect_residue`（同步清理 `baseline_mood` 与新主导方向字段）、`forge_component_item`（GM 造物组件+配方预检）。死提案不再落库。
  - **一键回滚**：`apply_gm_proposal` / `dismiss_gm_proposal` / `rollback_gm_proposal` 抽为模块级共用函数，应用前记录 `rollback_snapshot` 旧值快照；新增 Web API `gm_proposal_rollback` 与 WebUI「↩ 回滚」按钮，可恢复配置、`ihh:custom_` 锻造物品与配方、三层情绪字段。
- **B · v0.25 零 Token 硬探针与 Issue 复验闭环**
  - 遥测快照新增 `components`、`pharma`、`mood_layers`、`cooldowns` 结构化区块；新增 6 组确定性硬探针：批次剩余负值（`bug`）、孤儿溯源批次、存活物品未物化 `stack_json`、光环/过期状态卡残留、药理负荷 NaN/异常负值、主导方向超 72h 卡滞且与近 24h 评估方向脱节。
  - **Issue 自动复验**：复验期内已标 `resolved` 的问题若探针再次命中自动重开为 `open` 并记录复验说明；错误日志类问题 24h 错误归零自动确认闭环。巡检 LLM 触发补充「超 12h 未做 LLM 分析」周期触发（保留指纹变化触发，不误开新烧钱链）。
- **C · 世界生活导演升级与 GM 造物工坊**
  - 修掉 `craft_pack` 事件 ID 切片把 `evpack_` 前缀切掉的 bug（统一用 `make_id("evpack")`）；`WorldCausalDirector` 同时识别 `craft_`/`evpack_` 新组件工坊产物。
  - 导演新增**收礼回响契机**（读 `item_provenance` 原送礼人 `origin_name`/`origin_actor_id` 生成自然挂念念头并锚定目标人），亲友目标按阶段与近期互动轮换，每天最多 2 条不重复生活契机 + 按 ISO 周去重的自省素材。
  - **GM 造物**：`forge_component_item` 确认后写入 `data/item_components/definitions/custom/` 与 `recipes/custom/`（标准格式被 `load_directory` 与共享 mtime 名称匹配自动识别），`reload_datapacks()` 后立刻支持 `%` 投喂匹配与 `craft_pack` 制作；回滚仅删 `ihh:custom_` 文件，绝不碰官方物品。
- **D · 真实参数回放与 QQ 内 GM 交互**
  - `CounterfactualSandbox.replay_recent` 基线改用线上真实生效 `DynamicsParams`，支持新三层情绪参数（`baseline_half_life_hours`、`min_dominant_dwell_sec`、`dominant_hysteresis_gap`、`soft_cap_fast_level`、`overload_threshold` 等）对比，输出主导切换次数、过载轮数、基线情绪与 `diff_summary`。
  - `/habitat gm` 新增 `ask <问题>`（QQ 直接对话 GM 子智能体，带工具取证摘要）、`proposals`（查看提案列表）、`apply <id>` / `dismiss <id>` / `rollback <id>`，与 WebUI 共用同一套执行逻辑。



## 0.25.5-alpha (2026-12-25)
**效果优先，开销其次**专项回调版：去除上一阶段以「防烧钱/防刷」为名过度阉割互动效果与日常体验的设计，改用「柔和递减与有温度的曲线」保证正常互动好玩、有反馈，同时保留防失控高顶。

- **摸头不再 4 次就冷战 20 分钟**：默认信用冷却从 90s 降到 **12s** 且冷却内仍给 **25%** 温柔系数；2h 窗口曲线改为 `(1.0, 0.8, 0.6, 0.45, 0.35, 0.25, 0.2, 0.15, 0.1)`（不再跌成 0）；日上限从 8 放宽至 **60** 且超出后仍有 **0.05** 小额柔尾。极端密集狂点（默认 10 分钟内 ≥15 次）才触发**轻快偏头躲**小插曲（文案改为「被摸得头顶痒痒的，笑着偏头躲开了一点，发梢都蹭乱了」），只持续 **90s**（原 1200s），且期间仍给 **15%** 好感互动收益。普通连摸 4 下完全不会躲开。
- **送礼心意不再「同周第 3 次起 0 收益」**：取消同周第 3 次硬归零公式，改为周递减曲线 `1.0 → 0.65 → 0.35 → 0.12`（保底仍有心意）与日递减 `1.0 → 0.5 → 0.2` 叠加口味矩阵与同款重复衰减；每件物品/批次只入一次账与阶段驻留/活跃时长门槛继续防刷，但任何一次真心投喂被吃下都有回应。管理员同样享受顺滑曲线而非被特殊排除或一刀切。
- **L2 自然语言/视觉不再「连送两条只进一条」**：同用户同会话存在在飞 L2 任务时改为**异步排队等待槽位释放**（默认最多等 4.5s，间隔 0.25s 重试）而非直接以 `inflight_busy` 丢弃真实投喂/投喂图；`nl_llm_hourly_cap` 与 `visual_llm_hourly_cap` 默认从 20 提升到 **300**（仅防失控循环，不影响正常连送）。
- **情绪与承诺奖励不被限额掐麻**：`appraisal_max_per_hour` 与 `appraisal_max_per_day` 的新默认放宽为 **400 / 3000**（仅防失控兜底高顶，避免普通聊天超 120/天或 30/小时后跌入本地中性兜底造成情绪麻木）；`evaluate_autonomous_turns` 新默认恢复 **True**（角色自主生活的吃饭/玩耍/相遇也做情绪演化）；`open_loops` 约定兑现信任奖励增加 4 字重叠匹配，真心兑现不容易漏发 `trust`。



## 0.25.4-alpha (2026-12-25)
GM 物性审查链修复与可观测性补齐（处理 GM 自检简报的实锤部分，剔除与防烧钱/原设定冲突的误报建议）。

- **防止失败兜底污染物性词典（核心 bug 修复）**：旧 `infer_item_profile_via_gm` 在超时、401/额度错误、provider 不可用或 JSON 解析失败时会吞掉异常返回本地启发卡（`source="builtin"`、`item_key="auto_*"`），而 `_ensure_item_catalog_profile` 不检查来源就无条件 `upsert_item_profile` 并打「已收录」日志——导致一次失败兜底写进全局 `item_catalog` 词典，后续同名物品命中词典永不重审。现改为：**只有 `prof.source == "gm_inferred"` 的真实 GM 模型结果才写入词典**；失败回退不污染词典并打 `WARNING` 说明原因，同名物品后续可正常重审。
- **审查模型调用严格单次化与防并发重复**：
  - `infer_item_profile_via_gm` 内部 `call_llm_with_safe_fallback` 固定 `max_provider_attempts=1`、`fallback_provider_ids=[]`、`forbid_host_default_fallback=True`——单次物性审查底层最多 1 次模型请求，绝不跨 provider 链放大；
  - 新增同名物品**在飞去重集合**（审查未完成的同名并发请求直接跳过）与 `INFO/WARNING` **按物品+原因 10 分钟节流**日志，防止群内多人连送同种陌生物同时打多份审查模型或刷爆日志。
- **避免重复/无意义付费审查**：已带权威物性内嵌卡（`component_pack` / `gm_inferred` / `admin_edited`）或已匹配数据包组件物性卡（`ihh:food`/`pharma`/`brew`）的物品跳过 GM 审查（数据包卡已直接驱动进食 PK，GM 重猜存进旧表也不会被采用，纯属白烧）；已在旧 SQL 物性词典命中或功能开关关闭时也按节流 `INFO` 明确记录跳过原因。
- **可观测性日志与物性来源可见**：
  - 收录成功日志改为**无条件 `INFO`**（不再被 `debug_log=False` 隐藏）；跳过、模型未就绪、同名在飞跳过均为带物品名的节流 `INFO`，未产出模型卡与代码异常为带物品名与原因的 `WARNING`。
  - `infer_item_profile_via_gm` 回退时把真实失败类型与摘要写入 `gm_reasoning` 传给调用方日志。
  - 新增 `MemoryFieldStore.describe_effective_profile_source()` 区分当前生效物性来源（`component_pack` 组件物性卡 / `embedded_snapshot` 物品内嵌快照 / `dictionary` 物性词典·GM/手改/内置 / `heuristic_fallback` 本地启发兜底），并在 `space_interact(action="inspect")` 末尾显示「物性来源=…」，同时清理了 inspect 句子拼接的 `。，` 双标点。
- **核对后不采纳的简报建议**：
  - 简报称「启发式卡写进了 `physical_props.item_profile` 快照导致食用永不更新」——核对源码：普通启发式物品并不会在 `physical_props` 写 `item_profile`（仅数据包组件物品或手作自定义卡写入），`consume_event` 消费时 `_lookup_item_profile_locked` 本来就实时查 SQL `item_catalog` 词典，GM 成功收录后立即生效；内嵌卡优先级仅保留给组件数据包物化卡与手作专属卡（设计本意，不推翻）。
  - 「NL 口头投喂被低置信度/冷却拦截后未进入物性审查」——属插件**防烧钱与防刷设计本身**：未生成空间物品的闲聊不触发后台审查模型，保持不变（仅把入库后的审查原因打清楚）。



## 0.25.3-alpha (2026-12-25)
清理手动灰测面板：删除控制台「MC 组件灰测」悬浮抽屉及其专属 Web API 动作，保留物品组件与扩展食物在自用版的**全自动运行**与 LLM 工具入口。

- **前端彻底移除**：从 `views/habitatConsole/app.js` 移除 `mountComponentGreybox` 函数与 `init()` 中的调用，控制台页面不再注入任何灰测悬浮按钮或浮层（新增单元测试断言代码中无任何残留标识符）。
- **后端同步清理**：移除仅为面板手动测试提供的那 8 个 Web API 分支（`reload_component_pack` / `list_component_stacks` / `merge_component_stacks` / `list_component_recipes` / `craft_component_recipe` / `equip_component_item` / `unequip_component_item` / `display_component_item`），使插件前后端动作 parity 测试继续 100% 通过。
- **自动灰跑与工具入口保留**：`item_provenance` 批次 FIFO、物化防漂移、自然投喂数据包食物自动 `pharma`/PK、Curios/衣橱状态桥接、展示槽光环同步与自动幂等回填全部继续在日常管道自动运行；LLM 工具 `craft_item(list_pack/craft_pack)` 与 `space_interact(equip/unequip/display)` 保留供角色自主调用。



## 0.25.2-alpha (2026-12-25)
自用版**全自动开跑**修正版：数据组件物品与扩展食物/药理/光环/溯源不再依赖手动点按钮，直接在日常投喂、进食、合成与自主生活中运行。

- **自然投喂自动解析新数据包食物**：`resolve_incoming_item` 在**未命中**老内置物性表、且非显式原料/自定义卡时，自动按名称匹配内置组件数据包（328 个物品定义，支持量词剥离与长度差/比例防误匹配守卫），生成带 `pharma`/`food`/`mood_effects` 的 `component_pack` `ItemProfile` 与 `item_def_id` 物化堆叠——QQ 用户日常 `%喂` 或自然语言送的「陈皮红豆沙」「当归羊肉汤」「菠萝包」「青梅果酒」等会直接携带真实组件药理卡进入现有双室 PK 与状态系统。老内置食物保持原卡不变。
- **物化快照与溯源批次自动全覆盖**：`MemoryFieldStore` 启动时自动运行一次幂等 `backfill_component_storage()`，`advance_time` 每 60 秒节流兜底补齐——为所有存活物品（含插件上线前已存在的旧物品）自动物化持久化 `stack_json`/`stack_hash` 并补齐缺失的 `item_provenance` 批次行，绝不重复插批次。合并键 `(item_id, stack_hash)`、FIFO 批次消耗与赠礼心意、Curios/衣橱状态桥接、`mood_aura` 光环同步在 `consume_event` / `try_merge_item_stack` / `advance_time` / 回收站中全部自动运行。
- **角色自主发现新配方**：角色常用的 `craft_item(action='list_recipes')` 输出末尾自动附一行扩展组件配方提示，模型在对话或自主回合中可自然选择 `list_pack` / `craft_pack` 制作药膳、面点、果酒与特调，以及 `space_interact` 的 `equip`/`display` 自主搭配穿戴与摆件。
- **名称匹配防误伤**：子串匹配收紧为「长度差 ≤2 或长度比 ≥0.55 且较短长度 ≥2 字」，避免原料「草莓」误配成长串的「草莓气泡莫克泰」，并保护 `gm_inferred`/`admin_edited` 手改物性卡不被自动升级覆盖。
- 原「MC 组件灰测」悬浮抽屉保留为可选调试工具，改为**默认折叠**不占屏幕（日常自动运行完全不需要点它）。



## 0.25.1-alpha (2026-12-25)
热修复灰测面板入口未挂载的问题（纯前端挂载修复，物品组件与食物内核不变）。

- **补上 `mountComponentGreybox()` 的实际函数调用**：`0.25.0-alpha` 在 `app.js` 内定义了灰测悬浮抽屉函数但漏写了调用语句，导致面板从未被创建（`grep` 仅有函数定义无调用行）。现已在 `init()` 主初始化流程中显式调用并加单元测试断言「存在独立调用语句」（防止只有定义不执行再次漏检）。
- **默认可直接看见**：「🧩 MC 组件灰测面板」按钮改为高对比蓝紫渐变带亮蓝边框样式，面板默认展开（可点击按钮折叠），`z-index` 提至顶层避免被 3D 画布或 HUD 浮层遮挡。



## 0.25.0-alpha (2026-12-25)
自用分支（`xinglan`）专属灰测版：**MC 1.20.5+/1.21 Data Components 物品组件系统** + Curios 饰品/衣橱叠穿 + 展示槽光环 + 配方数据包与三包风味食物大扩展（通用 `main` 分支暂不包含本版内核）。

### 物品组件模型与 48 个内置组件
- 新增 `core/item_components.py`：`ItemStack(item_id, count, patch)` + `ItemDefinition.default_components` 稀疏合并解析（`patch` 中 `None` 为移除组件），`ItemStack` 为 `frozen` 不可变对象，`with_component` / `without_component` / `with_count` / `split` / `merge` 全部返回新实例、绝不原地改输入。
- 内置 **48 个 `ihh:*` 组件**（含 `max_stack_size`、`max_damage`、`damage`、`custom_name`、`lore`、`enchantments`、`attribute_modifiers`、`repairable`、`equippable`、`food`、`consumable`、`pharma` 药理载荷、`mood_aura`、`placed_slot`、`flavor_profile`、`dough`、`brew`、`tool` 等），通过映射表兼容 `mc:*` 与 `minecraft:*`（如 `mc:food`/`minecraft:food` → `ihh:food`）。
- **物化防漂移**：所有入库物品调用 `materialize()` 将解析后的全量组件快照写入 `items_state.stack_json`（新增 `stack_json`、`stack_hash`、`placed_slot` 三列自动迁移补列），热重载修改默认配方/默认组件后老物品组件快照与 `stack_hash` 绝不漂移。

### 堆叠与溯源分离（`item_provenance` 批次 FIFO）
- 合并键改为 **`(item_id, stack_hash)`**：自定义名、风味手账/赠言 `lore`、附魔、药理载荷不同的物品绝不误合并；修正 `try_merge_item_stack` 沙盒入箱合并逻辑按 `stack_hash` 判同。
- 送礼者、赠送时间**不进组件**（组件层硬拦截 `sender_id`/`provenance`/`received_at` 等保留字段，含 `custom_data`/`gift_wrap` 嵌套扫描），统一存入 **`item_provenance` 批次表**：记录原送礼人 ID/昵称/来源类别（gift/mail/craft/supply）/会话/时间/批次剩余数量。
- **FIFO 结算**：多送礼人合并成同一堆叠被吃掉时，按 `(received_at, prov_id)` 先扣最早送礼批次，并给实际被消耗到的各原送礼人批次计一次赠礼心意（仍走每日/每周赠礼上限防刷，管理员不豁免；自制品 `craft` 与自动补给 `supply` 批次不吃出送礼好感）。彻底移除旧的 `provenance` 拼接 ` / +某人` 脏字符串代码，多来源汇总串按剩余批次实时派生。

### 穿戴（Curios 模式）与展示槽光环
- 新增 `core/item_equip.py` 与 `data/item_components/curios/slots.json`：统一读取 `equippable.slot`——`wardrobe:` 前缀走**衣橱叠穿层**（`clo` 保暖求和、`waterproof` 外衣取最大值、`exclusive_group`/部件叠穿互斥规则），裸标识符走 **Curios 饰品槽**（内置 `hairpin` size 2、`necklace`、`earring`、`ring` size 4、`bracelet`、`thigh_ring`、`anklet`、`whale_tail`、`brooch`、`headband` 共 10 种槽，各自支持 `size` 多格与 `cosmetic_size` **美容位**）。
- 衣橱与 Curios 饰品**互不排斥**；美容位纯外观（不计入保暖与功能属性）；同一 `stack_uid` 全局防重复装备，换装原子替换；**穿戴零物品复制**（`items_state` 行只改 `status/location/equipped_slot_key` 不增删物品行，脱下恢复原存放位置与状态）。
- 叠穿 `clo` 与饰物点缀桥接为 `wardrobe_warmth`、`curio_adornment` 状态卡进入现有状态评估系统。
- **光环与摆放**：`mood_aura` 组件只在物品**正式摆在 `placed_slot` 展示槽**且未收进仓库/冰箱/储藏时才生效（普通 `place` 桌面/书架摆放不自动触发），同 `group` 按 `strength` 取最大值不叠加；调用 `display` 正式摆上展示槽开启光环，收进仓库（`store`）或丢弃自动关闭并移除光环卡，光环通过 `apply_direct_effects` 直接桥接 `active_effects` 状态系统。

### 回收站与数据包配方引擎
- 回收站 `move_item_to_trash` 在 `trash_bin_json` 中保存完整物化 `ItemStack` 快照与 `physical_props` 快照，`restore_item_from_trash` 完整还原自定义名、lore、附魔、耐久、药理组件与 `stack_hash`，不丢属性。
- 新增 `core/item_recipes.py`：支持 **`shapeless` / `special` / `smithing_transform`** 三类数据包配方（兼容 `minecraft:crafting_shapeless`、`minecraft:crafting_special_*`、`minecraft:smithing_transform` 标准 MC `type`），原料支持具体 `item` 或 **`tag` 物品标签匹配**（如 `food:sweet`、`food:tonic`、`food:yeast`）。
- 工具 `ihh:tool` 参与配方不消耗本体而按 `durability_cost` 扣 `ihh:damage`，耐久归零自动报废移除；`smithing_transform` 继承 base 的自定义名、`lore`、附魔与耐久比例；`repair` 支持双工具对合并（按 MC 剩余耐久相加 +5% 奖励并封顶修正）与单工具+材料修补两种模式，全程在单 SQLite 事务内原子执行、失败零扣材料。

### 食物/药膳/面点/酿酒/调酒与家居内容大扩展（参考 agy 三包）
- 新增 `core/flavor_model.py`：独立 Python 重写非线性六维风味（韦伯-费希纳饱和、谷氨酸×肌苷酸鲜味协同、糖盐酸甜平衡、去腥、15 种烹饪技法美拉德/火候/时长曲线、`pet_emotion` 烫嘴/辣哭情绪提示与感官手账 `sensory_prompt`）；五大面团工艺（死面/烫面/发面/半发面/布里欧修）与酒曲酵母（含甜酒曲、WB-06、US-05、修道院、Brett 野生酸种）醒发与口感六维；果酒/啤酒/米酒/烈酒发酵截停（60–75% 提前截停更甜低度）与橡木桶陈酿；吧台鸡尾酒稀释/泡沫/辅料（莫克泰零酒精、浓缩咖啡辅料含咖啡因）。
- **直接接入现有 PK 与状态系统**：`ihh:pharma.pk` 映射进 `SubstanceMetabolismEngine` 双室 PK（酒精按 ABV 与品饮份量折算纯酒精 mL 驱动微醺/醉酒/宿醉，热汤 `warm_comfort≥0.4` 暖胃解寒舒缓宿醉，茶氨酸解咖啡因），`pharma.direct_effects`（药膳温补、安神助眠、润肺清润等温和状态卡）与 `mood_effects` 直接写入现有状态卡与心情涟漪。
- **规模**：内置 JSON 数据包提供 **328 个 `ihh:*` 组件物品定义**（138 食材药膳/茶咖/面粉酵母、33 种调料、42 道菜肴与药膳甜汤（含猫薄荷鲜鱼沙拉彩蛋）、22 种中西面点、21 种自酿酒与基酒、8 款鸡尾酒/莫克泰与 22 种调酒辅料、13 件 Curios 饰品、8 件衣橱叠穿衣物、7 件展示槽光环家具、9 件厨具材料与薄荷糖）、83 个标签条目、**106 个数据包配方**（另有 25 个内置配方合并共 131 个）。`tools/build_food_component_pack.py` 可离线确定性重新生成全部 JSON。

### 灰测入口与开关
- 配置新增 `item_components_enabled`（默认 `True`，仅灰测工具入口开关）。
- 复用现有 LLM 工具（工具总数不变）：
  - `craft_item` 新增 `action=list_pack`（查配方包，`recipe_id` 传筛选关键词）与 `action=craft_pack`（按组件配方合成），新增可选参数 `custom_name`（自定义名称组件）、`custom_lore`（赠言手账 lore 组件）与 `craft_times`。
  - `space_interact` 新增 `action=equip`（`target_surface` 填槽名，加 `:cosmetic` 进美容位）、`unequip`（脱下）、`display`（正式摆上展示槽），`inspect` 显示组件风味/药理/槽位/光环信息。
- Web API `action` 新增 8 个纯本地动作（`reload_component_pack`、`list_component_stacks`、`merge_component_stacks`、`list_component_recipes`、`craft_component_recipe`、`equip_component_item`、`unequip_component_item`、`display_component_item`），前端自用控制台右下角新增「MC 组件灰测」悬浮抽屉（前后端动作 parity 校验通过），全部 0 付费 LLM。

### 参考与署名
- 物品组件与配方格式参考 **Minecraft Java 1.20.5+ / 1.21 Data Components** 与 **Curios API**（槽位 `size` 与 `cosmetic` 模式）。
- 食材药材、调料、菜谱、六维风味、面点工艺与酒曲酵母、酿酒发酵与鸡尾酒的内容灵感与部分静态数值参考自 **《喵喵乐事》(agy-kitchen)**、**《麦香乐事》(agy-wheat)**、**《狄奥尼索斯乐事》(agy-dionysus)**，原作者：**洛烟晚和他的猫猫 Gemini**。算法已用 Python 独立重写并物化为组件数据，未复制其 UI/SVG/二进制资产。
- 测试：离线全量单测 **299 项通过**（原 190 + 新增 109 项组件/穿戴/配方/风味/存储桥接测试），宿主 SDK 集成测试 **6 项通过**，全程拦截外部网络请求、零付费 API 调用。



## 0.24.1-alpha (2026-12-25)
设定忠实度复核修正版：恢复被上一版误收窄的原插件设计设定（保留真实的烧钱防护与防刷修复），并补齐防刷覆盖盲区。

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



## 0.24.0-alpha (2026-12-25)
稳定性与费用安全专项修复版（纯 bug 修复与旧逻辑校正，无内核重写；数据库自动增量补列、向前兼容，无需手动迁移）。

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



## 0.23.1-alpha (2026-12-17)

- 适配 AstrBot 4.30.5 官方插件间服务（`context.service`）：在 `initialize()` 发布 `habitat-state` 只读服务（`status` / `modulations`）及 `contract/habitat-state/__init__.pyi` 类型存根；
- 挂载独立协作组件并在核心调用处优先走官方服务（均保留完整旧版兜底）：`quiet_resolver` 消费 `quiet_hours:quiet-status`，`autonomous_loop` 消费 `special_days:special-days`，`wardrobe` / `habitat_tools` / `web_api` 消费 `image_generation:image-generation`（模板同步与生图渲染）；
- `_conf_schema.json` 为 `extractor_provider_id`、`game_provider_id`、`gm_provider_id` 增加 `select_provider` 下拉选择器。

## 0.23.0-alpha (2026-12-15)
**分型药代动力学 (2-Compartment PK) × Minecraft 式饮食状态效果体系 (`StatusEffectInstance`) 重构上线**（彻底解决原单一半衰期模型「喝两壶茶/吃碗粥拖十几个甚至三十多小时代谢不完」的痛点）：
- **第一层 · 双室吸收 + 4 类差异化清除 + 最低有效阈值 (MEC) 干净归零 (`core/item_catalog.py`, `core/memory_field.py`)**：
  - **进食前先结算时间差**：修复 `consume_event` 在摄入新食物前未先按 `now - updated_at` 衰减旧残留的 Bug；`get_physiology(now=...)` 支持只读实时惰性推进；
  - **双室口服吸收 (`gut_depot` -> `plasma`)**：喝入/吃下的活性物质按液体/固体吸收曲线释放达峰（空腹吸收酒精更快，饱腹略缓）；
  - **按真实物理分类采用 4 套消除机制**：
    - **酒精 (`alcohol`)**：改用现实肝脏 ADH **零级线性消除（`8.5 ml/h`）**，小酌青梅酒约 1.6h 彻底清醒归 `0.0`，不再指数拖尾 15 小时；过量醉酒清零时自动派生定时「宿醉微恙」；
    - **咖啡因 (`caffeine`, $t_{1/2}=4.5\text{h}$, MEC `12mg`) & 茶氨酸 (`theanine`, $t_{1/2}=2.5\text{h}$, MEC `6mg`)**：低于感知阈值即彻底清零退出展示，不再拖着 1mg 残渣展示 36 小时；
    - **糖分 (`sugar`, $t_{1/2}=0.75\text{h}$, MEC `4g`)**：双相血糖脉冲，高糖回落后自动派生定时「糖晕犯困」；
    - **辛辣 / 暖胃 / 冰凉 (TRP 感官瞬时通道)**：半衰期调回真实物理尺度 `27~33 分钟`、阈值 `0.20`，一碗热粥暖胃约 1.3h 自然消退（告别此前拖 7 小时的假象）。
- **第二层 · 12 种 MC 式 `StatusEffectInstance` 状态效果与解毒拮抗联动 (`core/models.py`, `core/item_catalog.py`, `core/biorhythm.py`)**：
  - 替换原占位 `active_buffs`，实装 12 种带等级（`I`/`II`/`III`）、增减益标签、来源食品、精准生物钟/体征修正与剩余倒计时的结构化状态效果（`清醒提神`、`咖啡因心悸`、`茶香宁神`、`微醺飘然`、`醉意醺沉`、`宿醉微恙`、`甜蜜轻快`、`糖晕犯困`、`暖胃安抚`、`辣意发汗`、`冰爽激灵`、`满足饱腹`）；
  - **同类升阶刷新 & 真实拮抗化解（MC 牛奶解毒玩法）**：喝热茶/茶氨酸缓冲降级`咖啡因心悸`；喝温水/热汤/蜂蜜水立刻驱散`冰爽激灵`并减半`宿醉微恙`；吃冰镇饮品解辣`辣意发汗`；白天喝黑咖啡驱散`糖晕犯困`。
- **第三层 · WebUI 顶栏胶囊 + 软垫小窝 MC 状态栏升级 (`views/habitatConsole/`)**：
  - 顶栏胶囊实时显示最高优先级的饮食状态徽章与倒计时（如 `🍵 茶香宁神 I (58m)`）；软垫小窝抽屉新增「🧪 饮食状态效果 (MC 效果栏)」倒计时进度卡片与隐藏无感微残渣的「🔬 体内活性物质实时动力学 (PK)」条；启动迁移自动清理历史微痕残留。

## 0.22.2-alpha (2026-12-15)
全面排查并统一修复「念头池 (`thought_pool`)」与「情绪动力学 / 关系 / 待看消息」链路的多处失效与漂移问题：
- **念头池（`thought_pool`）真实 TTL、精准对话影响与自动结账闭环**：
  - `get_thought_pool` 与 `advance_time` 正式按 `ttl_at` 执行过期过滤与 `status='expired'` 状态迁移，消除超期数天的死念头残留；
  - 为 `thought_pool` 增量新增 `target_actor_id` / `target_umo` / `source_event_id` 锚点字段：`Projector` 现在会在命中目标对象/会话时把顺口惦记（附 `thought_id`）精准带入日常真实对话（同时严格防跨群串场）；
  - 双轨评估提交后（`on_agent_done`）以及 `space_interact` 吃完/丢弃对应物件时，通过 `resolve_matching_thoughts` 自动将已聊到或已消耗的念头划掉结账；WebUI「软垫小窝 → 念头池」同步新增 **剩余有效期标签** 与 **「× 划掉」** 快捷按钮；
  - `WorldCausalDirector` 改为按 `source_event_id` 全状态幂等去重，不再对已划掉的旧手作重复投递分享念头；
- **修复「待看消息」被原料箱与例行定时补给占用 (`core/memory_field.py`, `core/supply_scheduler.py`)**：
  - `get_unconsumed_events` 排除 `ingredient_box` 原料与 `space:supply` 常备补给入库事件，防止海盐/鲜果/乌龙茶反复假冒未读来信触发自主唤醒；
- **全面修复情绪动力学 & 关系链路 (`core/affect_engine.py`, `core/relationship_engine.py`, `main.py`)**：
  - **`open_loops` 防重复堆积与全局消解打通**：引入 `72h` 过期与二元组 Jaccard 相似度（`≥0.45`）原位合并，修复日常聊天 `resolve` 无法划掉全局 `open_loops`、以及群聊旁观者把全局追查塞进个人 `peer_loops` 的 Bug；做梦重评同步整理过期/重复 `open_loops`；
  - **`slow_mood` 防中性回合自激励与实时时间投影**：中性无刺激回合只允许 `slow_mood` 自然衰减而不再拿残留 `fast_tensions` 重复推高；新增 `AffectEngine.project_decayed_view()` 在 `Projector` 注入前先按实际离线/睡眠时间惰性衰减情绪，并抑制对初见/`tone_only` 场景泛化输出“想靠近他”底色；
  - **旁观沉默防误涨关系次数 & `strained` 长期平稳冷却**：群聊旁观静默不再无效累加 `interact_count`；`strained` 关系经过 48h+ 平稳互动后可自然过渡至 `repairing -> steady`。

## 0.22.1-alpha (2026-12-14)
GM 控制台 Issue 简报导出修复、运行观察改为可点击条目以及 `Projector` 核心体感分级防截断：
- **修复 WebUI「Issue 提案 → 导出简报」点击无反馈问题 (`views/habitatConsole/app.js`)**：
  - 修复 `apiPost()` 在真实 AstrBot 宿主桥接自动解包 `.data` 时导致 `res?.data?.brief` 取值为空及 `sandboxResult`/`head_pat` 字段读取异常的问题，统一归一化 `{ status, message, data }` 返回结构；
  - 将导出的「📋 开发者诊断简报」直接内嵌展开于对应 Issue 卡片下方，新增 **「复制内容」**（含剪贴板 API + iframe `execCommand` 兜底）与 **「收起」** 按钮，并附带 Toast 提示；
- **升级「GM 运行观察」为简洁可点击详情条目**：
  - 修复原列表错读不存在字段 `o.mode` / `o.status` / `o.summary` 导致满屏空白 `· ·` 省略的问题，改用真实字段 `trigger_kind` / `health_level` / `summary_md` / `metrics`；
  - 列表默认只展示简洁时间、触发来源与健康状态徽章，**点击任意条目即可就地展开完整摘要、关键要点、24h 遥测指标、协议端状态与异常详情**，消除冗长省略号；
- **修复 `Projector` 核心体感被 `"…"` 硬截断与过时探测 Issue 自愈 (`core/projector.py`, `core/gm_observer.py`)**：
  - 将 `home_lines` 的 `此刻空间：` 等拆分为独立 **`spatial`** 优先级层（`core > spatial > trim`），超预算时先裁 `trim`、再优雅降级 `spatial`，保护核心心情/分寸/抗幻觉边界不被半句省略号硬截断；
  - 评估模型恢复可用后，`GMObserver.run_patrol()` 自动将历史遗留 `extractor_unavailable_no_error` 旧工单标记为 `resolved`。

## 0.22.0-alpha (2026-12-14)
**Phase A (`[S5]` 微气候 × 饥荒/Cold Sweat 体感耦合) + Phase B (`[S6]` 沙盒化统一物品、分空间存储、合成与图鉴体系) 全面上线**：
- **Phase A (`[S5]` 外部气象 × 室内微气候 × 服装/生理/节律耦合)**：
  - Open-Meteo 同步与四季模拟新增室外湿度（`humidity_pct`）与云量（`cloud_cover_pct`）；
  - `HomeState` 新增一阶 RC 室内微气候物理模型（`indoor_temp_c`、`indoor_humidity`、`hvac_mode: auto/heat/cool/off`、`hvac_target_c`、`window_state: closed/cracked_vent/open`），吸纳 **《饥荒》雨露值 (`wetness`) / 冷热饮食双向调温 / 室温食物腐坏倍率（冰箱 `0.25x`、次元仓库 `0.05x`、桌面 `0.75x~1.35x`）** 与 **《Cold Sweat》服装热阻 (`thermal_clo`) / 长期气候适应 (`acclimation_bias_c`)**；
  - 新增 `home_action` 的 `set_hvac` / `set_window` 自主能力、`%开窗` / `%关窗` / `%透气` / `%空调 [模式] [温度]` 指令、`autonomous_loop` 气候内生冲动以及 WebUI「海天落地窗」室内外双显温控面板。
- **Phase B (`[S6]` MC 命名空间 & Tag × 分空间独立容器 × 合成/消耗/清理正交解耦)**：
  - 引入 **`resolve_incoming_item`** 命名空间注册表（`food:*` / `ingredient:*` / `decor:*` / `curio:*` / `mail:*`）与能力标签（`#edible` / `#drinkable` / `#ingredient` / `#placable` / `#salvageable` / `#curio` / `#trashable`）；彻底封堵 `%喂`/`%递` 旁路（抽象整活物自动隔离入次元仓库奇物格且硬锁禁止食用，武器/爆炸物/自身套娃词直接门禁拦截），并新增 **同群突发投喂风暴保护（Burst Guard）**；
  - 新建 **`core/storage_engine.py`** 管理 6 大正交容器：**客厅桌面 (`desk` 8槽)**、**茶水角冰箱 (`pantry` 16槽)**、**次元仓库 (`dimension_vault` 64槽，含原位同质堆叠与奇物 LRU)**、**五角落展示位 (`corners` 20槽)**、**空间信箱 (`mailbox` 12槽)** 与 **垃圾桶 (`trash` 5格防误删缓冲 + `restore` + `purge`)**；
  - 新增 SQLite **`item_codex` 永久物品图鉴**、跨容器取料合成与 **`salvage` 摆件拆解回收**，以及赋予模型主动扔垃圾桶清理权限（`space_interact` 支持 `trash` / `cleanup_stale` / `salvage` / `move_vault` / `move_fridge`）；
- **WebUI 箱庭新实体「📦 次元仓库 · 储物与图鉴」**：
  - 通过 `gpt-image-2.6-sunburst` 新绘透明底等轴测 **次元储物终端 (`storage_vault.png`)** 挂载在左前甲板，独立拆出 7 子栏储物中心（桌面/冰箱/次元仓库/角落/信箱/垃圾桶/图鉴）及 **「🧹 一键全清过期与奇物」**，厨房抽屉聚焦饮食与合成工坊。

## 0.21.7-alpha (2026-12-14)
16 张实景海湾大背景 + 5 种物理天象视觉特效 + 实时气象同步彻底修复：
- **16 张锁定视角实景全景大背景（`4 季节 × 4 时段` WebP，共 ~4.4MB）**：使用 `gpt-image-2.6-sunburst` 以「春·白日」海岸石栏灯塔全景母图锁定透视生成 `spring / summer / autumn / winter × dawn / day / dusk / night` 全部 16 张高清实景背景，彻底替代单调渐变填充；
- **5 大独立天象物理特效层**：
  - ☀️ **晴天**：白天投射动态丁达尔金色阳光光束 + 光尘；夜晚切换银蓝清辉月光照射束与星芒；
  - ☁️ **阴天**：全屏冷灰阴沉云翳压暗蒙版与雾气，展现真实阴沉感；
  - 🌧️ **雨天**：斜向双层雨丝 + 落点水花涟漪；
  - ⛈️ **雷阵雨**：暴风急雨 + 随机全屏分支闪电电弧与双重瞬闪高光；
  - ❄️ **雪天**：景深双速飘雪；
- **修复实时天气同步与三轴分离控制**：`WeatherSnapshot` 新增结构化 `weather_kind`；修复 `advance_home_state` 未传配置与只在自主环轮询导致同步迟滞的问题（启动、`on_plugin_loaded` 与 WebUI 均支持 15 分钟节流同步及 `weather_sync` 手动触发，轮询由 45 分缩短至 15 分）；底栏升级为 **时段 × 季节 × 天气** 三组独立控制与 `实时` 自动跟随。

## 0.21.6-alpha (2026-12-14)
MOSS 子智能体步数上限配置化与 Agent 对话框专业级交互升级：
- **单轮工具调用步数可配（`gm_max_steps` / `gm_tool_call_timeout`）**：
  - 原先 `GMAdvisor` 写死单轮上限 `8` 步（超时 `20s`）；现已在插件配置 `_conf_schema.json` 与 `DEFAULTS` 开放 **`gm_max_steps`**（默认提升至 **`16`**，可设 `4~40`）与 **`gm_tool_call_timeout`**（默认 **`30`s**），并支持在 **550W MOSS 对谈窗内直接下拉切换上限并即时保存**（`gm_model_set`）；触发步数上限时也会明确提示调节入口；
- **MOSS 对话窗口 Agent 级导航与自动置底**：
  - 对话列表默认**自动定位并展示最新一轮对话**，不再每次从最顶部翻起（history 展示容量由 30 条扩至 60 条，并带工具调用步数摘要角标）；
  - 新增 **顶栏轮次步进器 + 下拉定位栏（`↑` / `第 K/N 轮 ▾` / `↓` / `↓ 最新`）**、**右侧竖向轮次定位导航轨**（带实时 Scroll-Spy 高亮与悬浮问题预览），以及上滑浏览旧记录时浮现的 **「↓ 回到底端」悬浮按钮**。

## 0.21.5-alpha (2026-12-13)
修复冷启动插件先于 Provider 初始化导致评估器卡在红点降级的问题，并彻底解耦顶栏「在线绿点」与「CoT 评估模型状态」展示：
- **冷启动延迟就绪自愈（[main.py](main.py) + [config_utils.py](core/config_utils.py)）**：
  - AstrBot 启动时插件往往早于 `ProviderManager.inst_map` 实例化，原先 `_extractor_health` 在启动瞬间判为不可用后便永久缓存停用；现新增 `on_plugin_loaded` 钩子自动刷新，且在 NL 判定、`on_agent_done`、`/overview` 等入口增加 10 秒节流自愈刷新，模型就绪后立即恢复并日志记录；
  - `_provider_exists` 优先直接探测 `provider_manager.inst_map`，避免启动期触发宿主 `Provider was not found` 告警刷屏。
- **状态指示点语义解耦（[views/habitatConsole/app.js](views/habitatConsole/app.js)）**：
  - 头像角标 `#health-dot` 改为真实反映 **QQ/NapCat 协议端在线状态**（在线=绿点，断连=红点，悬浮提示同时列出协议与评估状态），不再因 CoT 模型状态误显示为机器人离线；
  - 底部状态栏 `#extractor-label` 独立显示 **CoT 评估器健康度**（正常显示模型名，降级高亮 `⚠️ CoT未就绪` 与具体原因）。

## 0.21.4-alpha (2026-12-13)
确立双轨发版分支策略（`xinglan` 自用专属分支 `-alpha` vs `main` 公共通用分支 `-beta.x`），并优先落地第一批基础设施与兼容性隐患加固：
- **原版 AstrBot 零补丁兼容**：`resolve_extractor_provider` 增加宿主对话模型三级自动兜底（不再因缺少 C2/C4 补丁的 `functional_provider_id` 而使辅助评估静默停用）；新增 `call_llm_with_safe_fallback` 自动识别宿主 `llm_generate` 签名，对不支持 `fallback_provider_ids` 的原生宿主改为真实串行备选重试（覆盖全部 7 处 LLM 调用点）；
- **跨平台字体与依赖声明**：`requirements.txt` 正式声明 `Pillow>=10.0.0`；`game_corner.py` `_load_font` 补充 Linux/macOS CJK 字体路径与安全兜底；
- **多步工具回合 CoT 完整留存**：`on_llm_response(priority=120)` 改为按块去重累积 `_habitat_resp_cot_chunks`，防止连续调用工具时后一次回复覆盖前一次思维链；
- **官方数据库入口 & 探测保护**：`AutonomousSessionManager` 优先使用公开 `context.get_db()`；`quiet_resolver` 增加一次性结构异常告警防刷日志；`styles.css` 对齐 `1100×703.6` 精准画幅比例。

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

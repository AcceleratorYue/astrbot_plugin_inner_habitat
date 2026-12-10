# astrbot_plugin_inner_habitat

<div align="center">

**面向 AstrBot `v4.30.2+` 的「内生情感与虚拟生活空间」复合功能插件**

![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.30.2-4e73df?style=flat-square)
![Version](https://img.shields.io/badge/version-0.6.0-22a06b?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)
![Tests](https://img.shields.io/badge/offline%20tests-29%20passing-22a06b?style=flat-square)

</div>

---

## 项目简介

`astrbot_plugin_inner_habitat` 摒弃传统聊天机器人“好感度数值表 + 死板定时问候”的伪拟人路线，在 AstrBot 原生运行时与独立工作区之上构建了一条完整耦合的内生认知闭环：

1. **CoT / 语境双轨评估与非数值动力学**：从本轮思维链（`ThinkPart.think`）及行为上下文抽取显著认知关切与二阶 ToM 归因，经双时间尺度（快 EMA 2.5h + 慢滞回 18h）张力场、*APE* 预测误差再巩固与异稳态负反馈调节持久化演化，并将**去数值化的体感底色**通过 `TextPart(...).mark_as_temp()` 反哺下一轮对话——**绝不改写 `system_prompt`，零破坏前缀缓存**。
2. **基于 `D:\XingLan_Space` 的虚拟生活空间（GM / Actor 分离）**：以 SQLite WAL（`habitat.db`）和追加式时间线为唯一事实源（SSOT），将 `GLANCE.md`、`生活/桌面.md`、`生活/信箱/`、`生活/物件/` 作为可删可重建的衍生投影；外部投喂与物理动作只结算客观属性与**可供性（Affordances）**，由角色自己通过工具决定是否吃掉、收起、写进日记或写成个人技能。
3. **三通道外部互动与平台身份强锚定**：同时支持 `/` / `%` 显式指令、**两级漏斗自然语言动作解析**（剥离引用与 `@他人` + 四项否决门控），以及 4 项结构化 LLM 工具（`space_interact`、`space_write_trace`、`inner_thought_manage`、`recall_peer_context`）。
4. **隔离会话的无硬上限自由自主环**：直接以 `db.create_conversation()` 维护隔离的 `autonomous_cid`（不劫持管理员当前对话），通过 `AgentWakeupEvent(source="background_task", role="admin")` 静默驱动自主漫游、空间整理或跨会话表达，并配合技术防洪保护与管理员即时来信让路机制。
5. **AstrBot `v4.30+` 原生扩展 WebUI**：基于 `views/` + `window.AstrBotPluginView` Bridge SDK + `astrbot.api.web` 构建「星澜内景与空间台」，支持亮暗主题自动跟随与实时全链路观测。

---

## 整体架构

```text
  用户消息 / 显式指令(/ %) / 自然语言动作解析 (L1 预筛 + L2 四否决)
                 │                                  │
                 ▼                                  ▼
   on_llm_request(5000)                  SpaceGM (D:\XingLan_Space)
   · 注入 temp TextPart                  · SQLite WAL + 时间线 SSOT
   · 不改 system_prompt (零毁缓存)        · 幂等投影: GLANCE/桌面/信箱/物件
                 │                                  ▲
                 ▼                                  │ 工具写回 / 消费
   AstrBot 原生 Runner + 4 项空间工具 ──────────────┘
                 │
   on_agent_begin(100) + on_llm_response(120) + on_agent_done(-100)
                 │
                 ▼
   双轨评估萃取器 (ThinkPart.think / 语境兜底) → 非数值动力学 + 异稳态调节
   → 单调 turn_seq CAS 原子提交 → Digest-Only 落盘 (内景/判断摘要.jsonl)
                 │
                 ▼
   异步内生时钟 → 隔离 autonomous_cid + background_task 自由自主生活回合
```

---

## 快速开始

### 1. 安装与部署
将仓库克隆或同步至 AstrBot 插件目录 `data/plugins/astrbot_plugin_inner_habitat`：

```bash
cd /path/to/AstrBot/data/plugins
git clone https://github.com/AcceleratorYue/astrbot_plugin_inner_habitat.git
```

安装后在 AstrBot WebUI「插件管理」重载或启用本插件（无额外第三方 pip 依赖）。首次启动会在 `data/plugin_data/astrbot_plugin_inner_habitat/habitat.db` 初始化账本，并在配置的 `space_root`（默认 `D:\XingLan_Space`）初始化空间投影，**不覆盖任何已有工作区文件与角色设定**。

### 2. 常用指令与交互
- **管理指令**：`/habitat status`、`/habitat mood`、`/habitat glance`、`/habitat rebuild`、`/habitat ab on|off`、`/habitat auto on|off`、`/habitat wake`、`/habitat dream`、`/habitat quiet [群号]`、`/mail_item <JSON>`
- **日常互动指令**：`%喂 <物品>`、`%递 <物品>`、`%摸头`、`%送信 <内容>`、`%空间`、`%寄 <JSON>`
- **自然语言互动**：在私聊中直接表达，或在群聊中 `@星澜` / 呼唤角色名描述投喂、放桌、摸头等具体动作（例如 `@星澜 给你端来一碗热白饭，放桌上啦`）。
- **WebUI 控制台**：在 AstrBot WebUI 插件扩展页打开「**星澜内景与空间台**」。

---

## 仓库目录结构

```text
astrbot_plugin_inner_habitat/
├── main.py                      # Star 生命周期、事件钩子、LLM 工具与管理指令入口
├── metadata.yaml                # 插件元数据与 AstrBot 4.30+ views 声明
├── _conf_schema.json            # WebUI 配置项 Schema
├── core/
│   ├── models.py                # 数据契约（SpaceEvent / TurnEvidence / AppraisalResult / Snapshot）
│   ├── config_utils.py          # 配置读取与 functional_provider_id 启动自检回退
│   ├── memory_field.py          # SQLite WAL SSOT、CAS 顺序提交、会话分寸隔离与关系物证
│   ├── space_gm.py              # D:\XingLan_Space 空间因果、时间线追加与幂等衍生投影重建
│   ├── projector.py             # 去数值化体感渲染与 temp TextPart 零缓存破坏注入
│   ├── cot_extractor.py         # 本轮切片提取、ThinkPart/语境双轨评估与熔断器
│   ├── affect_engine.py         # 双尺度张力动力学、内感受负荷 L_allo、EFE 四策略调节与做梦重评缓解
│   ├── cot_extractor.py         # 本轮切片提取、三阶段因果 ToM 与证据加权显著萃取器
│   ├── quiet_resolver.py        # 精准对齐 astrbot_plugin_quiet_hours 的分群/分用户/管理员静默门控
│   ├── circadian.py             # 昼夜生物钟、夜间做梦整理循环与 LivingMemory 夜间联动
│   ├── nl_interaction.py        # 平台身份锚定、引用剥离、L1/L2 自然语言解析与冷却限流
│   └── autonomous_loop.py       # 隔离 autonomous_cid 管理、background_task 唤醒与防洪保护
├── tools/
│   └── habitat_tools.py         # space_interact / space_write_trace / inner_thought_manage / recall_peer_context
├── plugin_api/
│   └── web_api.py               # AstrBot 4.30+ astrbot.api.web 控制台后端接口
├── scripts/
│   └── eval_calibration_ablation.py  # 参数网格标定、四组消融对照与线上日志回放评测脚本
├── views/
│   └── habitatConsole/          # AstrBot 4.30+ Plugin View 前端（index.html / styles.css / app.js）
├── docs/                        # 完整设计、证据、运维手册、标定消融报告与实测留档
└── tests/                       # M0 / M1 / M2 / M3 / WebUI / v0.6 离线与 SDK 回归套件
```

---

## 文档导航（完整证据链与运行手册）

- **完整运行与运维手册**：[docs/operations_manual.md](docs/operations_manual.md)（部署、配置表、指令/工具速查、WebUI 使用、排障与回滚）
- **参数标定、对照实验与消融评测报告**：[docs/calibration_and_ablation_report.md](docs/calibration_and_ablation_report.md)（81 组网格寻优、4 组消融实验、72 轮实测回放与理论去标签化声明）
- **插件架构设计方案（v0.2 复核定稿）**：[docs/architecture_v0.2.md](docs/architecture_v0.2.md)
- **开源项目、学术文献与实机运行时证据库**：[docs/evidence_and_literature_survey.md](docs/evidence_and_literature_survey.md)
- **开发实录、真实阻碍与实测数据留档**：[docs/dev_log_and_blockers.md](docs/dev_log_and_blockers.md)
- **版本更新日志**：[CHANGELOG.md](CHANGELOG.md)

---

## 测试与验证

使用 AstrBot 环境 Python 运行全量离线与宿主 SDK 联合回归：

```bash
python -m py_compile main.py core/*.py tools/*.py plugin_api/*.py
python tests/test_m0_offline.py
python tests/test_m1_offline.py
python tests/test_m2_offline.py
python tests/test_m3_offline.py
python tests/test_webui_offline.py
python tests/test_v060_circadian_allostasis_calibration.py
python scripts/eval_calibration_ablation.py
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

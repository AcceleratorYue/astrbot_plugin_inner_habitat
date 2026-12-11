# 星澜生活空间进阶升级方案：衣柜生图联动、原料合成工坊与 Pillow 游戏角

- **所属项目**：`astrbot_plugin_inner_habitat`
- **日期**：2026-12-11
- **规划版本**：`v0.10.1`（包 1：UI 整合与修复）→ `v0.11.0+`（包 2–4 进阶功能）

---

## 一、本地插件联动与游戏设计调研汇总

### 1.1 `桌面与生活空间` 现有界面与投喂逻辑核查
对实机 `v0.10.0` 截图与 `plugin_api/web_api.py` 审计发现两处待整合体验问题：
1. **界面分脑**：侧边栏同时保留了新加的 `星澜的小屋` 与旧版 `桌面与生活空间`（旧桌面卡片仍沿用老的扁平列表、缺少份数 `servings` 展示、缺少 `存茶水角` 与 `摆窗台/书架` 交互）。
2. **快捷投喂错配**：`send_test_feed` 旧版表单固定传 `temp="hot"`、`servings=1`、`location="desk"`，导致在控制台输入“一提矿泉水”“一箱海盐小饼干”“一箱苹果”时被误记为“热的、仅 1 份、放桌面”。

### 1.2 本地 `astrbot_plugin_image_generation` 联动能力核查
实地核查 `D:\QQbot\astrbot\data\plugins\astrbot_plugin_image_generation\` 与其配置 `settings.json`：
- **官方跨插件 API**：已暴露 `plugin.public_api`（`ImageGenerationPublicAPI`），支持 `submit_generation_task(...)` 与 `generate_image_files(...)`，可传入 `presets`、`personas`、`reference_image_sources`、`unified_msg_origin`、`sender_id`、`group_id` 与 `caller_type="user"`（完整沿用安全审核与额度体系）。
- **现有人设的服装耦合冲突**：主人物人设 `星澜` 目前在 `persona_prompt` 中硬编码了默认露腰星空短裙（`"Outfit: bare-midriff deep blue-violet starry mini dress..."`）。若要让衣柜换装真正生效，需单独维护不写死服装的换装底模（保留双色瞳、蓝紫鲸尾、发卡与 `星澜设定图` 参考锚点），并在生图时叠加当前穿搭与房间场景。

### 1.3 游戏角 & 合成系统设计参考
1. **确定性棋盘状态机 + Pillow 实时渲染**（参考 [LLM Grid-Based Game Evaluation, arXiv:2407.07796](https://ar5iv.labs.arxiv.org/html/2407.07796) 与 [Eslams Arena 封装](https://pypi.org/project/eslams-core/0.7.0/)）：
   - 纯文本让 LLM 自己画 $15\times 15$ 棋盘极易出现坐标漂移与非法落子；必须由插件后端维护权威状态、校验合法落子并利用本机已安装的 `Pillow 13.0.0` + `msyh.ttc`/`NotoSansSC` 瞬间渲染 PNG 棋盘图，借助 AstrBot `on_decorating_result` 把实时棋盘图随对话同气泡发出；
   - 五子棋 AI 辅助可复用星澜空间现有的 `D:\XingLan_Space\scripts\gomoku_bot.py` 启发式评分逻辑。
2. **双层合成工坊**（参考 *Stardew Valley* / [Moonlight Meadow Tag-based Crafting](https://diposit.ub.edu/bitstreams/3fe932e6-189a-4cad-8c01-2824475a89ad/download)）：
   - 结合**具名精确配方**与**原料标签自由合成（Tag-based Cooking）**，让原料不死板卡死；并且支持将**自主合成的成品通过生图插件渲染出实物效果图**，作为可选分享内容发给主人或朋友。
3. **连续场景生图沉浸**（参考 [Kissable AI Roleplay With Images, 2026](https://kissable.app/blog/ai-roleplay-with-images)）：
   - 把“此刻衣柜穿搭 + 当前居家角落 + 窗外光影天气 + 手边新物件”自动注入生图提示词，使生图不再脱离对话现场。

---

## 二、四包分步实施架构

### 包 1：WebUI 整合与交互修复（`v0.10.1`，本轮立即落地）
- **侧边栏收口为 5 大清晰主栏**：合并 `星澜的小屋` 与 `桌面与生活空间` 为统一主视角 **「生活空间与小屋」**，内部拆为 4 个干净子版块：
  1. `小屋与桌面`（动态天气光影氛围 + 五大角落陈列溯源 + 茶水角多份进度条 + 升级版桌面物件操作 + 念头池与技能）；
  2. `定时补给排班`（规则增删启停、一键预设与巡检）；
  3. `生活日记与夜间梦境`；
  4. `带源刻痕账本`。
- **智能快投逻辑修复**：`send_test_feed` 增加 `auto` 智能推断与前端份数/品类/温度选项——识别 `一提/一箱/一壶/一罐/一盒` 自动设为多份与 `storable=true` 存入茶水角，识别液体与常温和风物不再错标为 `hot`。

### 包 2：衣柜系统（`Wardrobe`）× `astrbot_plugin_image_generation` 联动
- 新建 `core/wardrobe.py`，持久化管理穿搭预设（常服 / 海盐居家睡衣 / 针织开衫 / 夏日海滨轻裙等，支持新增与解锁服装/参考图）；
- 自动向 `astrbot_plugin_image_generation` 同步无固定服装的 `星澜_换装底模` 与穿搭预设；
- 提供 `wardrobe_and_photo` 工具（换装 / 拍当前居家自拍）并增强原生 `generate_image` 调用（自动补入此刻穿搭、角落、窗外光影与手边物件）。

### 包 3：原料储物箱 × 双层合成工坊 × 成品图渲染分享
- 扩展原料存储类别（`ingredient_box`，如茶叶、鲜奶、面粉、黄油、海盐、贝壳、银丝带）；
- 新建 `core/crafting.py` 与 `craft_item` 工具：支持具名配方与标签兜底合成，产出可入茶水角的多份食物/饮品或带溯源铭牌的居家装饰（如“星澜用小鱼送的贝壳亲手串的风铃”）；
- **合成成品生图渲染**：合成结束后支持通过 `image_generation.public_api` 生成该手作实物（海盐小曲奇罐、贝壳风铃、热果茶等）的高清效果图，挂载为可选分享图片（在自主回合或对话中可主动晒给主人/熟人看）。

### 包 4：互动「游戏角」× Pillow 实时可视化渲染
- 新建 `core/game_corner.py`，维护按 `(umo, game_type)` 隔离的棋牌状态机与合法性校验；
- 首批支持 **五子棋（15×15，融合 `gomoku_bot.py` 启发式引擎）**、**黑白棋/井字棋（标出合法落子提示圈）** 与 **21 点轻量牌桌**；
- `Pillow` 毫秒级渲染星海木纹棋盘/绒面牌桌 PNG，并通过 `on_decorating_result` 钩子将最新对局画面与星澜吐槽在同一气泡发出；对局胜负余波自然流入 `AffectEngine` 与日记。

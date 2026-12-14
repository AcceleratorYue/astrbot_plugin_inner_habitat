# `[S5]` 外部气象感知 × 室内微气候调控 × 全系统深度耦合方案

> 状态：**方案已通过（待开工实施）** ｜ 归属子系统：**`[S5]` 微气候与虚拟生活空间**（联动 `[S3]` 衣橱、`[S4]` 节律代谢、`[S1]` 内景投影、`[S8]` WebUI）

---

## 一、现状诊断与工程缺口

当前 `core/weather_engine.py` 已实现双模气象（季节昼夜纯函数模拟 + 异步 `aiohttp` Open-Meteo 实况拉取，输出 `temp_c`、`apparent_temp_c`、`weather_kind`、`precip_mm`、`wind_kmh`、`sunrise_hour`/`sunset_hour`），但存在三处明显断层：

1. **室外与室内无温差隔离**：`HomeSpaceEngine` 仅把室外天气描述成一句话（如 `晴朗，柔和日光`），缺少室内温度/湿度及空调、暖气、开窗通风状态——无法体现“窗外 -5°C 下雪、屋里开着 23°C 暖气暖烘烘”或“夏日闷热忘开空调”的生活真实感。
2. **衣着保暖度未参与舒适度闭环**：`WardrobeEngine` 只有一条 `<14°C 不自动穿海风裙` 硬条件，缺乏每套穿搭的热阻（`clo`）概念，也没有冷热不适触发“自主换厚睡衣 / 开空调 / 喝热饮”的因果链路。
3. **气象与生理/情绪/自主行为未真实耦合**：温度、降水、湿度未对 `hydration`（干燥/闷热加速口渴）、热饮/冷饮满意度、精神困倦度（阴雨沉思 / 午后闷倦）或自主环决策产生实质影响。

---

## 二、四层闭环进阶设计

### Layer 1 · 室外实况气象扩展（零额外 API 调用）
- 在现有 Open-Meteo `forecast` 请求中顺带拉取 `relative_humidity_2m` 与 `cloud_cover`（同一条免费 GET 请求，零额外耗时与费用）：
  - `WeatherSnapshot` 扩展字段：`humidity_pct: float = 55.0`、`cloud_cover_pct: float = 25.0`。
  - 纯函数模拟模式 `simulate_seasonal_weather()` 根据季节与降水状态同步合成合理的室外湿度（如雨雪天 `82%~92%`，晴冬 `35%~45%`）。

### Layer 2 · 室内微气候热平衡模型 `IndoorClimateState`
在 `HomeState`（序列化存于 `runtime_meta["home_state_json"]`，零 SQLite 主键变更）新增室内微气候字段：

| 字段 | 默认值 | 含义与取值 |
|---|---|---|
| `indoor_temp_c` | `22.0` | 当前室内温度（°C），按时间步连续推进 |
| `indoor_humidity` | `50.0` | 当前室内相对湿度（%） |
| `hvac_mode` | `"auto"` | `off`（关闭）/ `cool`（制冷）/ `heat`（制热）/ `auto`（恒温舒适自动） |
| `hvac_target_c` | `22.5` | 空调/暖气设定目标温度（`16.0°C ~ 30.0°C`） |
| `window_state` | `"closed"` | `closed`（闭窗）/ `cracked_vent`（留缝透气）/ `open`（大开窗） |
| `climate_comfort` | `"comfortable"` | 非数值舒适度枚举：`freezing` / `chilly` / `comfortable` / `warm` / `muggy` |

**一阶 RC 热交换推进方程**（在 `HomeSpaceEngine.advance(prev, now=..., weather_snap=...)` 内按 $\Delta t$ 确定性更新）：
1. 计算窗体通风漏热权重：
   - `open`：强对流交换（时间常数 $\tau_{open} \approx 25\text{ min}$），室内温湿度快速向室外 `temp_c` / `humidity_pct` 靠拢；若室外正在 `rain` / `thunder` / `snow` 或 `wind_kmh >= 22`，记录瞬时体感提示 `draft_alert`（飘雨斜风/冷风灌屋）。
   - `cracked_vent`：温和透气（$\tau_{vent} \approx 90\text{ min}$）。
   - `closed`：墙体慢漏热（$\tau_{wall} \approx 360\text{ min}$）。
2. 计算 HVAC 调控项：
   - 当 `hvac_mode == "heat"` 且 `indoor_temp_c < hvac_target_c`：以 $\tau_{hvac} \approx 20\text{ min}$ 向 `hvac_target_c` 升温，并略降室内相对湿度；
   - 当 `hvac_mode == "cool"` 且 `indoor_temp_c > hvac_target_c`：向 `hvac_target_c` 降温除湿；
   - 当 `hvac_mode == "auto"`：仅在室内超出 `[hvac_target_c - 2.0, hvac_target_c + 2.0]` 舒适死区且 `window_state != "open"` 时自动开启温和调节（避免一边大开窗一边空转空调）。

### Layer 3 · 服装热阻（`clo`）× 热舒适评估 × 生理情绪多维耦合
参考 ASHRAE 55 简化的个人热舒适模型：
1. **`OutfitPreset` 新增 `thermal_clo: float`**（默认 `0.65`）：
   - 轻薄夏裙 `~0.35`｜日常常服 `~0.60`｜软针织开衫/居家服 `~0.85`｜加绒厚睡衣/冬衣 `~1.10`。
   - 等效热平衡偏差：
     $$\Delta T_{\text{comfort}} = T_{\text{eff}} - (25.5 - 5.2 \times \text{clo})$$
     （其中 $T_{\text{eff}}$ 为闭窗时 `indoor_temp_c`，大开窗或窗台吹风时掺入 `35%` 室外体感温度 `apparent_temp_c`。）
   - 映射为纯非数值体感标签（绝不把温度数字强塞进僵硬口癖，保留真实感受）：
     - $\Delta T < -4.5$：`瑟缩发冷（穿薄了/屋里冷）`
     - $-4.5 \le \Delta T < -1.8$：`微凉清冽`
     - $-1.8 \le \Delta T \le +2.0$：`温度刚刚好`
     - $+2.0 < \Delta T \le +4.5$：`偏热微闷`
     - $\Delta T > +4.5$：`燥热冒汗`
2. **真实跨系统生理与行为联动**：
   - **水分消耗 (`[S4]` 代谢)**：室内燥热（`>27°C`）或开暖气低湿（`<35%`）时，每小时额外小幅提升 `hydration` 消耗，喝凉饮/温水回血收益提升；
   - **饮食温冷偏好 (`[S6]` 物品)**：偏冷时享用 `hot`/`warm` 饮品/食物带来额外 `warm_comfort` 舒缓加权；偏热时 `cold` 饮品体感解压更明显；
   - **节律与情绪微调 (`[S1]`/`[S4]`)**：阴雨/雷阵雨天微幅增大静谧内倾与 `afternoon_dip` 困意；晴朗日光微幅提高清醒活力与 `morning_clear` 活跃度；
   - **自主响应 (`[S7]` 自主环)**：在 `autonomous_loop` 内检测热舒适不适时，生成温和内生冲动（如“屋里冷了想关窗开制热/换上软针织开衫”、“晴天想开缝透透气”），由角色自己决定调用 `home_action` 或 `wardrobe_action`；
   - **内景注入 (`[S1]` Projector)**：仅占原本空间的 1 行描述（零额外 token 暴涨），同时呈现 **室外天气 + 室内环境 + 穿衣冷暖体感**，例如：
     `· 此刻空间：窗外冬晴微寒(-4°C)，屋里关窗开着暖气(22°C)暖融融的，穿「午后软针织开衫」待在书桌前正好。`

### Layer 4 · 三端闭环交互入口
1. **Agent 工具扩展 (`tools/habitat_tools.py` → `home_action`)**：
   - 新增动作：`set_hvac(hvac_mode, hvac_target_c)`、`set_window(window_state)`，使角色在对话或自主回合中能自己“去把窗户关上 / 把空调调暖一点 / 开窗透风”。
2. **WebUI 晴风落地窗抽屉升级 (`[S8]` `views/habitatConsole/`)**：
   - 在 `[data-obj="window"]` 抽屉展示 **「室外实时气象」vs「屋内微气候」双显卡片**；
   - 增加空调模式切换（`自动舒适 / 制热 / 制冷 / 关闭`）、目标温度调节（`16~30°C`）与窗户开关（`关窗 / 透气 / 全开`），开窗遇雨雪显示提醒徽标。
3. **群聊 / 管理员指令**：
   - 新增 `%开窗` / `%关窗` / `%透气` / `%空调 [自动|制热|制冷|关闭] [温度]` 与 `/habitat home hvac ...` 快捷调试指令。

---

## 三、分步推进计划（Step-by-Step）

| 阶段 | 任务内容 | 涉及文件 | 验收标准 |
|---|---|---|---|
| **Step 1** | 扩展 `WeatherSnapshot`（湿度/云量）与 `IndoorClimateState` 数据模型及一阶 RC 热平衡推进器 | `core/weather_engine.py`, `core/models.py`, `core/home_space.py` | 闭窗开暖气 20m 半衰期趋近目标温；大开窗雨天触发凉风告警 |
| **Step 2** | 扩展 `OutfitPreset.thermal_clo` 与 `WardrobeEngine` 冷热舒适度评估，接入 `Biorhythm` 饮水消耗与 `Projector` 1 行内外景对比渲染 | `core/wardrobe.py`, `core/biorhythm.py`, `core/projector.py`, `core/memory_field.py` | 低温穿夏裙触发微凉体感与换衣冲动；`max_inject_chars` 不超标 |
| **Step 3** | 扩展 `home_action` 工具、`%` 指令与 `autonomous_loop` 内生气候冲动 | `tools/habitat_tools.py`, `core/nl_interaction.py`, `core/autonomous_loop.py`, `main.py` | Agent 可自主开关窗/调空调；`%空调 制热 24` 与 `%关窗` 零模型开销即时生效 |
| **Step 4** | 升级 WebUI 落地窗抽屉控制与新增单元测试（双分支同步） | `plugin_api/web_api.py`, `views/habitatConsole/app.js`, `tests/unit/` | 单元测试全过 + Playwright 实机验证 WebUI 室内外双卡调温无报错 |

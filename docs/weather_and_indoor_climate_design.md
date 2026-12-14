# `[S5]` 外部气象 × 室内微气候（HVAC/窗控）× 沙盒体感耦合方案（v2 完善版）

> 状态：**方案基线已通过 · 已吸纳《饥荒》与 MC《Cold Sweat》机制完善（待开工实施）**  
> 归属子系统：**`[S5]` 微气候与虚拟生活空间**（横向耦合 `[S3]` 衣橱、`[S4]` 节律、`[S6]` 食物腐坏与冷热餐饮、`[S1]` 内景投影、`[S8]` WebUI）

---

## 一、设计演进与沙盒灵感来源

在现有 `core/weather_engine.py`（季节昼夜纯模拟 + 异步 `aiohttp` Open-Meteo 实况）的基础上，借鉴 **《饥荒 (Don't Starve)》** 的温度/雨露值/冷热饮食/季节腐败速率与 **Minecraft《Cold Sweat / Tough As Nails》** 的隔热服装 `clo`、室内调节器及气候长期适应机制，彻底打通“天气 → 小屋物理环境 → 角色体感生理 → 饮食/穿搭/开关窗主动行为”的真实闭环：

1. **室外与室内分离**：区分室外实时气象与室内温湿度，支持空调制热/制冷、关窗/透气/全开窗及厨房炉灶余温。
2. **干湿 / 雨露值 (`Wetness`)**：引用《饥荒》经典雨露值，雨雪天大开窗或未防雨出门会攒湿气，加快散热发冷，靠闭窗/暖气烘干。
3. **气候适应 (`Acclimation`)**：参考《Cold Sweat》，连续多天在冬季/盛夏生活后，宜居舒适区间会自然略微偏移适应。
4. **食物保质期环境耦合**：参考《饥荒》季节腐败系数（`0.75x` 冬 / `1.25x` 夏），把室温直接接入 `[S6]` 存储系统的食物腐坏推进！

---

## 二、五层闭环架构设计

### Layer 1 · 室外实况气象扩展（零额外 API 调用）
- 在现有 Open-Meteo `forecast` 请求顺带读取 `relative_humidity_2m` 与 `cloud_cover`（同一条免费 GET 请求，零额外耗时与费用）：
  - `WeatherSnapshot` 扩充 `humidity_pct: float`（默认 `55.0`）、`cloud_cover_pct: float`（默认 `25.0`）。
  - 纯函数模拟模式 `simulate_seasonal_weather()` 随季节与降水自动合成对应湿度与云量。

### Layer 2 · 室内微气候热平衡模型 `IndoorClimateState`
在 `HomeState`（序列化落于 `runtime_meta["home_state_json"]`，零 SQLite 主键变动）扩展室内环境字段：

| 字段 | 默认值 | 说明 |
|---|---|---|
| `indoor_temp_c` | `22.0` | 室内温度（°C），按 $\Delta t$ 连续 RC 热平衡推进 |
| `indoor_humidity` | `50.0` | 室内相对湿度（%） |
| `hvac_mode` | `"auto"` | `off`（关）/ `cool`（制冷）/ `heat`（制热）/ `auto`（恒温死区自动） |
| `hvac_target_c` | `22.5` | 设定目标温度（`16.0°C ~ 30.0°C`） |
| `window_state` | `"closed"` | `closed`（闭窗）/ `cracked_vent`（留缝通风）/ `open`（大开窗） |
| `wetness` | `0.0` | **《饥荒》雨露值 `[0.0, 100.0]`**：开窗淋雨/高湿吹风上升，闭窗暖气烘干回落 |
| `body_temp_offset` | `0.0` | 相对理想舒适体感温度的漂移量（带热惯性滞后，参考 *Don't Starve* / *Cold Sweat*） |
| `acclimation_bias_c` | `0.0` | 长期季节适应偏移 `[-3.0, +3.0]°C`（冬天久了更抗冻，夏天久了耐热微增） |

**物理推进方程**：
- **窗体对流**：`open`（$\tau \approx 25\text{ min}$ 强趋近室外，雨雪/大风时灌入冷风与雨露湿气）、`cracked_vent`（$\tau \approx 90\text{ min}$ 温和换气）、`closed`（墙体慢漏热 $\tau \approx 360\text{ min}$）。
- **HVAC 调控**：`heat`/`cool` 以 $\tau \approx 20\text{ min}$ 向 `hvac_target_c` 收敛并附带除湿/烘干增益；`auto` 在 `window_state != "open"` 且偏离 `[target - 2.0, target + 2.0]` 时启动。

### Layer 3 · 服装热阻 × 干湿体感 × 饮食腐坏联动
1. **穿搭热阻与防水标签（`[S3]` 联动）**：
   - `OutfitPreset` 新增 `thermal_clo: float`（夏裙 `0.35` / 常服 `0.60` / 针织开衫 `0.85` / 加绒睡衣 `1.10`）与 `waterproof: bool`。
   - 结合 `indoor_temp_c`（窗台/开窗时混入 `35%` 室外体感）、`wetness` 蒸发降温惩罚（$-0.06 \times \text{wetness} °C$）与 `acclimation_bias_c`，输出纯非数值舒适区标签：
     - `瑟缩发冷（太冷或衣服濡湿）` / `微凉清冽` / `舒爽正好` / `偏热微闷` / `燥热冒汗`。
2. **饮食双向热能反馈 & 储物腐坏速率联动（`[S6]` 联动）**：
   - 享用 `#thermal:hot` 热茶/热食瞬时提升 `body_temp_offset` 驱寒暖身；享用 `#thermal:cold` 冰饮降温解暑（类似《饥荒》热食与冰块机制）。
   - `[S6]` 统一存储容器 `desk` 的食品腐坏速率按室温动态缩放（`>26°C` 加速至 `1.35x`，`<10°C` 放缓至 `0.75x`；而 `fridge` 恒定 `0.25x`、`dimension_vault` 超长保鲜 `0.05x`）。
3. **生理、节律与 `Projector` 注入（`[S1]`/`[S4]` 联动）**：
   - 燥热/暖气低湿加速 `hydration` 消耗；阴雨/高湿微幅增静谧感与 `afternoon_dip` 困意；晴朗日光微增清醒活力；
   - `Projector` 在原有空间一行内自然融合呈现：**室外实况 + 屋内微气候 + 雨露干湿/穿衣冷暖体感**（零额外 token 膨胀）。

### Layer 4 · 自主冲动与三端控制闭环
- **Agent 主动调节**：`home_action` 新增 `set_hvac(mode, target_c)` 与 `set_window(state)`；`autonomous_loop` 在体感偏冷/偏热/淋湿时生成温和冲动，让角色自己决定去关窗、调空调、换厚睡衣或煮热茶。
- **WebUI 落地窗抽屉 (`[S8]`)**：升级为「室外实况 vs 屋内微气候双卡」，展示室温/湿度/雨露干爽度/穿搭保暖适配度，提供空调模式/目标温/窗户状态快捷控制。
- **快捷指令**：新增 `%开窗` / `%关窗` / `%透气` / `%空调 [自动|制热|制冷|关闭] [温度]`。

---

## 三、分步推进步骤

| 步骤 | 任务内容 | 涉及文件 | 验收标准 |
|---|---|---|---|
| **Step A1** | `WeatherSnapshot` 增补湿度云量；新增 `IndoorClimateState`、`wetness` 与一阶 RC 热平衡引擎 | `core/weather_engine.py`, `core/models.py`, `core/home_space.py` | 闭窗开暖气稳步升温烘干雨露；大开窗遇雨积累 `wetness` |
| **Step A2** | 接入 `OutfitPreset.thermal_clo`、冷热饮食体感回馈、`Biorhythm` 耗水耦合与 `Projector` 1 行渲染 | `core/wardrobe.py`, `core/biorhythm.py`, `core/projector.py`, `core/memory_field.py` | 低温穿薄裙/濡湿触发发冷体感；热茶驱寒、冷饮解暑可观测 |
| **Step A3** | `home_action` 扩充 `set_hvac`/`set_window`、自主气候冲动、`%空调/%开窗/%关窗` 指令 | `tools/habitat_tools.py`, `core/nl_interaction.py`, `core/autonomous_loop.py`, `main.py` | Agent 可主动调温关窗；快捷指令零模型开销生效 |
| **Step A4** | 升级 WebUI 落地窗气候双显面板与单测验证（同步 `xinglan` 与 `main`） | `plugin_api/web_api.py`, `views/habitatConsole/app.js`, `tests/unit/` | Playwright 实测双卡调节无报错，单元测试 100% 通过 |

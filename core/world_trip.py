"""P3 dimensional portal travel, real POI visits, local specialties, souvenirs and travel journals.

Zero-LLM and zero-blocking-event-loop design:
- All external HTTP fetches run through injected `OSMMapProvider` callables inside `asyncio.to_thread`.
- Wallet deduction + ledger row + item issuance happen inside ONE SQLite `BEGIN IMMEDIATE` transaction
  via `WorldEngine._insert_item_conn` (which never touches `feed_count` / `relation_evidence` gift credit).
- Local food/souvenir provenance `origin_kind` is always `'bought_local'`, never `'gift'` or `'mail'`.
- Local weather is stored in `world_trips.weather_json` and `world_state.weather_json` only; home
  `runtime_meta['weather_cache_json']` is never read or written here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .geo_travel import (
    GEOCACHE_TTL_SEC,
    OFFLINE_LANDMARKS,
    estimate_utc_offset_sec,
    find_offline_landmark,
    landmark_to_candidate,
    match_offline_landmarks,
    norm_query,
    normalize_weather_dict,
)
from .models import make_id

WEATHER_CACHE_SEC = 1200.0
WEATHER_FALLBACK_LABEL = "当地气候（天气源暂时未连接）"


def _spec(name: str, price: int, category: str, phys: dict[str, Any], lore: str, thermal: str = "warm") -> dict[str, Any]:
    pe = dict(phys)
    pe.setdefault("thermal", thermal)
    return {"name": name, "price": int(price), "category": str(category), "phys_effects": pe, "lore": str(lore)}


# Preset local specialties for 29 cities/regions (keys = canonical city names).
LOCAL_SPECIALTIES: dict[str, list[dict[str, Any]]] = {
    "天津": [
        _spec("煎饼果子", 26, "food", {"satiety": 0.28, "warm_comfort": 0.4}, "绿豆面饼裹着酥脆薄脆和甜面酱，热乎乎咬下去满口麦香。", "warm"),
        _spec("锅巴菜", 22, "food", {"satiety": 0.24, "warm_comfort": 0.5}, "绿豆锅巴浸在咸香卤汁里，拌上麻酱腐乳趁热吃，是地道的津门早点。", "hot"),
        _spec("熟梨糕", 15, "food", {"satiety": 0.15, "sugar": 14}, "大米面小糕蒸得松软微甜，顶端点一抹果酱，是街头记忆里的清甜。", "warm"),
    ],
    "北京": [
        _spec("炸酱面", 28, "food", {"satiety": 0.32}, "手擀面拌上油润的炸酱与清爽菜码，酱香浓郁特别顶饱。", "warm"),
        _spec("糖葫芦", 16, "food", {"sugar": 22, "hydration": 0.03}, "红果裹上薄薄一层晶莹糖壳，咬开酸甜脆亮。", "none"),
        _spec("驴打滚", 18, "food", {"sugar": 16, "satiety": 0.2}, "糯米卷裹着香甜豆沙，外头滚满黄豆面，软糯绵密。", "warm"),
    ],
    "上海": [
        _spec("生煎包", 24, "food", {"satiety": 0.28}, "底部煎得焦脆金黄，咬开薄皮里汤汁鲜烫，肉香满溢。", "hot"),
        _spec("葱油拌面", 22, "food", {"satiety": 0.3}, "熬得焦香的葱油拌进细面里，简简单单却香气扑鼻。", "warm"),
        _spec("小笼包", 26, "food", {"satiety": 0.25}, "薄皮捏出细细褶子，先轻轻吸一口鲜汤，再吃软嫩肉馅。", "hot"),
    ],
    "杭州": [
        _spec("片儿川", 24, "food", {"satiety": 0.28, "hydration": 0.06}, "雪菜、笋片与瘦肉煮进热汤面里，汤鲜笋脆，清爽落胃。", "hot"),
        _spec("龙井茶酥", 20, "food", {"satiety": 0.14, "sugar": 12}, "酥皮层层分明，内馅透着淡淡龙井茶香，微甜不腻。", "warm"),
        _spec("定胜糕", 16, "food", {"sugar": 14, "satiety": 0.16}, "粉嫩的粳米糕松软绵密，豆沙馅温甜，带着江南点心的秀气。", "warm"),
    ],
    "成都": [
        _spec("担担面", 24, "food", {"satiety": 0.28, "spice": 12}, "细面挑进红油辣子里，肉臊子酥香，麻辣鲜香一口上头。", "hot"),
        _spec("冰粉", 16, "food", {"sugar": 18, "hydration": 0.2, "cold_shock": 0.4}, "手搓冰粉滑溜溜地入口，红糖香甜配上碎冰凉意，解辣又清爽。", "cold"),
        _spec("红糖糍粑", 18, "food", {"sugar": 18, "satiety": 0.2}, "外脆里糯的热糍粑淋上浓稠红糖，撒一把黄豆粉甜香软糯。", "warm"),
    ],
    "重庆": [
        _spec("山城小面", 22, "food", {"satiety": 0.28, "spice": 16}, "红油鲜亮、花椒麻香，一碗小面热辣滚烫，吃得额头微微冒汗。", "hot"),
        _spec("红糖冰汤圆", 18, "food", {"sugar": 18, "hydration": 0.16, "cold_shock": 0.3}, "软糯小汤圆浸在冰红糖水里，冰甜软糯刚好压住山城的热辣。", "cold"),
    ],
    "长沙": [
        _spec("糖油粑粑", 16, "food", {"sugar": 20, "satiety": 0.2}, "糯米饼在糖油里煎得焦糖色，外脆里糯，香甜烫口。", "warm"),
        _spec("臭豆腐", 18, "food", {"satiety": 0.18, "spice": 10}, "黑亮的臭豆腐炸得外酥内空，浇上辣椒蒜水，闻着冲吃着香。", "hot"),
        _spec("茶颜风味奶茶", 22, "drink", {"hydration": 0.2, "sugar": 16, "caffeine": 20}, "清新茶底兑上绵密奶香，顶上一点奶油与坚果碎，清甜不腻。", "cold"),
    ],
    "西安": [
        _spec("肉夹馍", 22, "food", {"satiety": 0.3}, "酥脆白吉馍夹着炖到酥烂的卤肉，肉汁浸透馍心，越嚼越香。", "warm"),
        _spec("凉皮", 20, "food", {"satiety": 0.24, "spice": 8}, "米皮筋道滑爽，浇上油泼辣子和香醋，酸辣开胃。", "cold"),
        _spec("甑糕", 16, "food", {"sugar": 16, "satiety": 0.22}, "糯米、红枣与芸豆层层蒸透，枣香浓郁，软糯拉丝。", "warm"),
    ],
    "南京": [
        _spec("鸭血粉丝汤", 26, "food", {"satiety": 0.28, "hydration": 0.1}, "鲜醇鸭汤里粉丝爽滑、鸭血细嫩，撒一把香菜热热乎乎。", "hot"),
        _spec("盐水鸭", 32, "food", {"satiety": 0.3}, "皮白肉嫩的盐水鸭咸鲜清爽，肉质紧实却不柴。", "none"),
        _spec("梅花糕", 16, "food", {"sugar": 14, "satiety": 0.12}, "梅花形小糕外脆里糯，顶上小圆子与果仁香甜可口。", "warm"),
    ],
    "武汉": [
        _spec("热干面", 20, "food", {"satiety": 0.3}, "碱水面拌满浓稠芝麻酱与辣萝卜丁，干香筋道，满嘴芝麻香。", "warm"),
        _spec("三鲜豆皮", 22, "food", {"satiety": 0.28}, "金黄豆皮裹着糯米、香菇与鲜肉丁，外皮焦香内里软糯。", "warm"),
        _spec("面窝", 12, "food", {"satiety": 0.16, "sugar": 4}, "米浆面窝炸得边厚心软、中间酥脆，越嚼越香。", "warm"),
    ],
    "广州": [
        _spec("虾饺", 30, "food", {"satiety": 0.26}, "水晶皮薄而透亮，里头整只虾仁爽脆鲜甜，一笼早茶好滋味。", "hot"),
        _spec("双皮奶", 20, "food", {"sugar": 16, "satiety": 0.14}, "水牛奶炖出厚厚奶皮，入口滑嫩奶香浓郁，甜得温柔。", "warm"),
        _spec("肠粉", 18, "food", {"satiety": 0.24}, "米浆拉成薄滑粉皮，淋上鲜甜豉油，软滑顺喉。", "warm"),
    ],
    "厦门": [
        _spec("沙茶面", 26, "food", {"satiety": 0.28, "spice": 6}, "沙茶汤头浓鲜微辣带花生香，配上豆干与海鲜配料特别满足。", "hot"),
        _spec("海蛎煎", 26, "food", {"satiety": 0.24}, "新鲜海蛎裹上地瓜粉浆煎得外酥里嫩，蘸甜辣酱鲜甜弹牙。", "hot"),
        _spec("花生汤", 16, "drink", {"sugar": 16, "hydration": 0.12}, "花生炖得酥烂融进甜汤里，奶白温润，入口即化。", "warm"),
    ],
    "三亚": [
        _spec("清补凉", 20, "food", {"sugar": 18, "hydration": 0.26, "cold_shock": 0.4}, "椰奶冰底里满满都是红豆、薏米、西瓜与芋圆，清甜消暑。", "cold"),
        _spec("椰子水", 15, "drink", {"hydration": 0.3, "sugar": 8}, "现开青椰清冽甘甜，带着淡淡椰香，海风里喝一口透心凉。", "cold"),
        _spec("椰子饭", 22, "food", {"satiety": 0.24, "sugar": 6}, "糯米装进椰壳蒸透，吸足椰汁清香，米香与椰香交融。", "warm"),
    ],
    "青岛": [
        _spec("鲅鱼水饺", 28, "food", {"satiety": 0.32}, "饺子皮薄馅大，鲅鱼肉馅鲜细嫩滑，咬开一包鲜汁。", "hot"),
        _spec("海鲜疙瘩汤", 24, "food", {"satiety": 0.26, "hydration": 0.1}, "面疙瘩煮得软滑，蛤蜊与虾仁把汤底吊得极鲜，热乎暖胃。", "hot"),
    ],
    "哈尔滨": [
        _spec("红肠", 26, "food", {"satiety": 0.3, "spice": 4}, "果木熏烤的肠衣带着微微蒜香，肉质紧实有嚼劲，咸香扎实。", "none"),
        _spec("锅包肉", 32, "food", {"satiety": 0.3, "sugar": 10}, "猪里脊裹糊炸得金黄酥脆，浇上酸甜糖醋汁，外酥里嫩。", "hot"),
        _spec("马迭尔冰棍", 14, "food", {"sugar": 16, "cold_shock": 0.7}, "奶香浓郁的方糕冰棍，在零下寒风里吃一口奶香与冰凉交织，是冰城独有的乐趣。", "cold"),
    ],
    "大连": [
        _spec("海鲜焖子", 22, "food", {"satiety": 0.24, "spice": 3}, "地瓜淀粉焖子煎得外脆内软，浇上麻酱与鲜虾汤，鲜香Q弹。", "warm"),
        _spec("咸鱼饼子", 24, "food", {"satiety": 0.28}, "海鱼干咸香紧实，配上贴着锅边烤得焦香的玉米饼子，渔家风味十足。", "warm"),
    ],
    "苏州": [
        _spec("生煎馒头", 22, "food", {"satiety": 0.28}, "苏州生煎底脆面软，芝麻与葱花香气扑鼻，肉馅带着微甜。", "hot"),
        _spec("桂花糖藕", 20, "food", {"sugar": 16}, "粉糯莲藕里塞满糯米，淋上桂花糖汁，花香与藕香清甜交织。", "none"),
    ],
    "昆明": [
        _spec("过桥米线", 28, "food", {"satiety": 0.32, "hydration": 0.12}, "滚烫鸡汤端上桌，依次烫熟肉片、蔬菜与爽滑米线，鲜掉眉毛。", "hot"),
        _spec("鲜花饼", 16, "food", {"sugar": 14, "satiety": 0.14}, "酥皮一碰就掉渣，内馅是清甜玫瑰花瓣，满口花香。", "warm"),
    ],
    "大理": [
        _spec("乳扇", 22, "food", {"sugar": 12, "satiety": 0.18}, "牛奶制成的薄乳扇烤得微微起泡，抹上玫瑰糖，奶香浓郁微酸清甜。", "warm"),
        _spec("喜洲粑粑", 18, "food", {"sugar": 10, "satiety": 0.24}, "炭火烤出的麦面粑粑外酥内软，甜口的玫瑰红糖馅或咸口的葱花肉末都很香。", "warm"),
        _spec("鲜花饼", 16, "food", {"sugar": 14, "satiety": 0.14}, "大理花田里采下的玫瑰做馅，酥皮点心香甜不腻。", "warm"),
    ],
    "拉萨": [
        _spec("酥油茶", 22, "drink", {"hydration": 0.16, "warm_comfort": 0.8}, "酥油与浓茶在木桶里打匀，咸香醇厚，一口下去寒气都散了。", "hot"),
        _spec("青稞饼", 16, "food", {"satiety": 0.24, "warm_comfort": 0.2}, "青稞面烙成的饼带着粗粮的焦香与麦甜味，越嚼越有滋味。", "warm"),
    ],
    "兰州": [
        _spec("牛肉面", 24, "food", {"satiety": 0.32, "spice": 6}, "一清二白三红四绿五黄，汤清肉香，辣子红亮香而不燥。", "hot"),
        _spec("甜醅子", 15, "food", {"sugar": 14, "hydration": 0.1}, "青稞发酵出的甜醅子酸甜带酒香，汁水清甜解暑解腻。", "cold"),
    ],
    "乌鲁木齐": [
        _spec("烤包子", 22, "food", {"satiety": 0.28}, "馕坑里烤得金黄酥脆的薄皮包子，咬开羊肉洋葱馅汁水四溢。", "hot"),
        _spec("手抓饭", 30, "food", {"satiety": 0.35}, "羊油把胡萝卜的甜润焖进粒粒分明的米饭里，羊肉软烂喷香。", "hot"),
    ],
    "香港": [
        _spec("港式丝袜奶茶", 24, "drink", {"caffeine": 35, "sugar": 14, "hydration": 0.18}, "锡兰红茶撞进浓滑淡奶里，茶味醇厚奶香丝滑，茶餐厅招牌。", "hot"),
        _spec("菠萝包", 18, "food", {"sugar": 12, "satiety": 0.2}, "金黄酥皮一碰就掉渣，面包体松软热乎，夹一片冰凉黄油更地道。", "warm"),
        _spec("鸡蛋仔", 20, "food", {"sugar": 16, "satiety": 0.18}, "现烤鸡蛋仔一格一格金黄脆壳，内里软嫩，满街蛋奶香。", "warm"),
    ],
    "东京": [
        _spec("鲷鱼烧", 18, "food", {"sugar": 16, "satiety": 0.18}, "小鱼形薄脆外壳里填着热乎乎的细腻红豆馅，甜味朴实温柔。", "warm"),
        _spec("抹茶大福", 20, "food", {"sugar": 16, "cold_shock": 0.2}, "软糯外皮裹着清香微苦的抹茶奶油，冰凉柔滑。", "cold"),
        _spec("豚骨拉面", 34, "food", {"satiety": 0.34, "warm_comfort": 0.5}, "乳白豚骨汤浓醇挂唇，叉烧软嫩，面条吸足骨汤鲜香。", "hot"),
    ],
    "首尔": [
        _spec("辣炒年糕", 24, "food", {"satiety": 0.28, "spice": 14}, "红亮甜辣酱煮进软糯年糕条里，年糕吸足酱汁又糯又弹。", "hot"),
        _spec("鱼饼汤", 20, "food", {"hydration": 0.18, "warm_comfort": 0.5}, "清鲜昆布汤底里鱼饼串吸满鲜味，热汤下肚浑身暖洋洋。", "hot"),
    ],
    "曼谷": [
        _spec("芒果糯米饭", 26, "food", {"sugar": 22, "satiety": 0.26}, "金黄芒果香甜多汁，椰浆糯米饭软糯咸甜交织，热带风味拉满。", "warm"),
        _spec("泰式奶茶", 22, "drink", {"sugar": 20, "caffeine": 25, "hydration": 0.18}, "橘红泰茶浓郁香甜，浇上淡奶与碎冰，冰甜丝滑。", "cold"),
    ],
    "巴黎": [
        _spec("黄油可颂", 22, "food", {"satiety": 0.22, "sugar": 8}, "层层酥皮一咬簌簌掉渣，黄油香气浓郁，外酥里软。", "warm"),
        _spec("法式可丽饼", 24, "food", {"sugar": 18, "satiety": 0.2}, "薄薄煎饼柔软带着微焦边，抹上榛子巧克力酱，香甜柔软。", "warm"),
    ],
    "瑞士": [
        _spec("热可可", 26, "drink", {"sugar": 18, "hydration": 0.18, "warm_comfort": 0.8}, "浓稠黑巧融进热牛奶里，捧在手心喝一口，暖意从胃里散开。", "hot"),
        _spec("芝士面包暖碗", 34, "food", {"satiety": 0.34, "warm_comfort": 0.7}, "硬面包蘸进咕嘟冒泡的融芝士锅里，奶香浓郁咸香拉丝。", "hot"),
    ],
    "冰岛": [
        _spec("肉桂卷", 24, "food", {"sugar": 18, "satiety": 0.24, "warm_comfort": 0.5}, "刚出炉的肉桂卷螺旋里满是肉桂糖香，松软温热，配寒风刚刚好。", "warm"),
        _spec("热羊肉汤", 32, "food", {"satiety": 0.28, "warm_comfort": 0.8, "hydration": 0.14}, "北欧清汤里炖着软烂羊肉与根茎蔬菜，汤鲜清甜，寒地里喝一碗从头暖到脚。", "hot"),
    ],
}

CITY_MATCH_KEYWORDS: dict[str, list[str]] = {
    "天津": ["天津", "五大道", "海河", "tj_wudadao", "tj_haihe"],
    "北京": ["北京", "故宫", "景山", "紫禁城", "bj_gugong"],
    "上海": ["上海", "外滩", "陆家嘴", "sh_waitan"],
    "杭州": ["杭州", "西湖", "龙井", "hz_xihu"],
    "成都": ["成都", "宽窄巷子", "锦里", "cd_kuanzhai"],
    "重庆": ["重庆", "洪崖洞", "解放碑", "cq_hongyadong"],
    "长沙": ["长沙", "太平老街", "湘江", "橘子洲", "cs_taiping"],
    "西安": ["西安", "大雁塔", "回民街", "大唐不夜城", "xa_dayanta"],
    "南京": ["南京", "夫子庙", "秦淮河", "nj_fuzimiao"],
    "武汉": ["武汉", "江汉路", "汉口江滩", "户部巷", "wh_jiangtan"],
    "广州": ["广州", "珠江新城", "上下九", "gz_"],
    "厦门": ["厦门", "鼓浪屿", "xm_gulangyu"],
    "三亚": ["三亚", "亚龙湾", "海棠湾", "sy_yalong"],
    "青岛": ["青岛", "栈桥", "八大关", "qd_zhanqiao"],
    "哈尔滨": ["哈尔滨", "中央大街", "松花江", "冰雪大世界", "hrb_"],
    "大连": ["大连", "星海广场", "金石滩"],
    "苏州": ["苏州", "平江路", "拙政园"],
    "昆明": ["昆明", "滇池", "翠湖"],
    "大理": ["大理", "洱海", "苍山", "喜洲", "dali_erhai"],
    "拉萨": ["拉萨", "布达拉宫", "八廓街"],
    "兰州": ["兰州", "中山桥", "黄河铁桥"],
    "乌鲁木齐": ["乌鲁木齐", "大巴扎"],
    "香港": ["香港", "维多利亚港", "维港", "尖沙咀", "hk_"],
    "东京": ["东京", "浅草", "浅草寺", "tokyo", "雷门"],
    "首尔": ["首尔", "明洞", "景福宫", "seoul"],
    "曼谷": ["曼谷", "大皇宫", "湄南河", "bangkok"],
    "巴黎": ["巴黎", "埃菲尔", "卢浮宫", "塞纳河", "paris"],
    "瑞士": ["瑞士", "苏黎世", "日内瓦", "因特拉肯", "阿尔卑斯", "zurich", "swiss"],
    "冰岛": ["冰岛", "雷克雅未克", "iceland", "reykjavik"],
}


def match_specialty_city(destination_name: str, address_label: str = "", tags: list[str] | None = None) -> str | None:
    text = f"{destination_name} {address_label} {' '.join(tags or [])}".lower()
    # Prefer longer specific keywords first so 哈尔滨/大理 etc. win cleanly over generic substrings.
    candidates: list[tuple[int, str]] = []
    for city, kws in CITY_MATCH_KEYWORDS.items():
        best = 0
        for kw in kws:
            if kw.lower() in text:
                best = max(best, len(kw))
        if best > 0:
            candidates.append((best, city))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def infer_trip_tags(destination_name: str, address_label: str = "", pois: list[dict[str, Any]] | None = None) -> list[str]:
    tags: list[str] = []
    lm = find_offline_landmark(destination_name) if destination_name else None
    if lm:
        tags.extend(str(t) for t in (lm.get("tags") or []))
    text = f"{destination_name} {address_label}".lower()
    for t in ("海", "岛", "湾", "滩", "sea", "beach"):
        if t in text and "sea" not in tags:
            tags.append("sea")
            break
    if ("雪" in text or "哈尔滨" in text) and "snow" not in tags:
        tags.append("snow")
    if any(k in text for k in ("古", "寺", "故宫", "老街", "城", "historic")) and "historic" not in tags:
        tags.append("historic")
    if any(k in text for k in ("茶", "龙井", "tea")) and "tea" not in tags:
        tags.append("tea")
    kinds = {str(p.get("kind") or "") for p in (pois or []) if isinstance(p, dict)}
    if "beach" in kinds and "sea" not in tags:
        tags.append("sea")
    if "museum" in kinds and "historic" not in tags:
        tags.append("historic")
    city = match_specialty_city(destination_name, address_label, tags)
    if city and city not in tags:
        tags.append(city)
    return list(dict.fromkeys(tags))


POI_KIND_LABELS: dict[str, str] = {
    "park": "公园绿地",
    "beach": "海滩沙滩",
    "cafe": "咖啡茶饮店",
    "food": "美食餐馆",
    "bakery": "烘焙点心铺",
    "attraction": "热门景点",
    "viewpoint": "观景平台",
    "museum": "博物馆展馆",
    "landmark": "地标街角",
}

POI_QUERY_KIND_MAP: dict[str, tuple[str, ...]] = {
    "公园": ("park",),
    "绿地": ("park",),
    "海滩": ("beach",),
    "沙滩": ("beach",),
    "海边": ("beach",),
    "咖啡": ("cafe",),
    "奶茶": ("cafe",),
    "茶店": ("cafe",),
    "美食": ("food", "bakery"),
    "餐厅": ("food",),
    "餐馆": ("food",),
    "小吃": ("food", "bakery"),
    "吃饭": ("food",),
    "烘": ("bakery",),
    "景点": ("attraction", "landmark", "viewpoint"),
    "地标": ("landmark", "attraction"),
    "博物馆": ("museum",),
    "展馆": ("museum",),
    "展览": ("museum",),
    "观景": ("viewpoint", "attraction"),
}


def _short_place_label(destination_name: str) -> str:
    name = str(destination_name or "").strip()
    lm = find_offline_landmark(name)
    if lm and lm.get("aliases"):
        # Pick shortest alias that is at least 2 chars and still represents the landmark itself
        aliases = sorted([str(a) for a in lm["aliases"] if len(str(a)) >= 2], key=len)
        for al in aliases:
            if al in name or len(al) <= 5:
                return al
        return aliases[0]
    for part in re.split(r"[·/（(]", name):
        p = part.strip()
        if 2 <= len(p) <= 12:
            return p
    return name[:12] or "目的地"


def make_fallback_pois(destination_name: str, lat: float, lon: float, tags: list[str]) -> list[dict[str, Any]]:
    short = _short_place_label(destination_name)
    tag_set = set(tags or [])
    if {"beach", "sea", "harbor"} & tag_set or any(c in destination_name for c in ("海", "岛", "湾", "滩")):
        tpl = [
            ("海滨沙滩漫步区", "beach"),
            ("滨海观景栈道", "viewpoint"),
            ("老街海鲜风味小馆", "food"),
            ("海风街角咖啡屋", "cafe"),
            ("市民滨海公园", "park"),
            ("地方海洋风物展馆", "museum"),
        ]
    elif "snow" in tag_set:
        tpl = [
            ("雪韵风情步行街", "landmark"),
            ("老街手作面包铺", "bakery"),
            ("老城热汤美食小馆", "food"),
            ("街心白雪公园", "park"),
            ("江畔雪景观景台", "viewpoint"),
            ("城市冰雪历史展馆", "museum"),
        ]
    else:
        tpl = [
            ("老街漫步街区", "attraction"),
            ("街心绿荫公园", "park"),
            ("老巷风味美食铺", "food"),
            ("转角慢时光咖啡屋", "cafe"),
            ("城市人文小博物馆", "museum"),
            ("河畔高地观景角", "viewpoint"),
        ]
    out: list[dict[str, Any]] = []
    for i, (label, kind) in enumerate(tpl):
        out.append({
            "poi_id": f"fallback_{i + 1}",
            "name": f"{short} · {label}",
            "kind": kind,
            "lat": round(float(lat) + 0.0004 * i, 6),
            "lon": round(float(lon) + 0.0003 * i, 6),
        })
    return out


def _souvenir_templates_for(destination_name: str, tags: list[str]) -> list[tuple[str, int, str]]:
    short = _short_place_label(destination_name)
    tset = set(tags or [])
    if "snow" in tset:
        return [
            (f"{short}雪花水晶球", 36, "轻轻一晃就有细细雪花在球里慢慢落下，底座刻着旅行地的名字。"),
            ("暖冬手绘雪乡明信片", 24, "画着尖顶屋檐与路灯积雪的明信片，背面可以写下旅途心情。"),
        ]
    if ({"sea", "beach", "harbor"} & tset) or any(c in destination_name for c in ("海", "岛", "湾", "滩")):
        return [
            (f"{short}贝壳冰箱贴", 26, "天然小贝壳拼成海岸纹样的冰箱贴，带回家贴在冰箱上就能想起海风。"),
            (f"{short}海玻璃挂饰", 38, "被海浪磨得圆钝透亮的彩色海玻璃，串成一枚清透挂饰，阳光下像一小片海。"),
        ]
    if "tea" in tset:
        return [
            (f"{short}茶香小茶罐", 34, "小巧密封茶罐里装着当地清香茶叶，罐身绘着茶园山水纹，打开还有淡淡茶香。"),
            (f"{short}茶叶纹书签", 22, "印着茶树嫩芽纹样的细金属书签，夹在书里都是清清淡淡的茶香。"),
        ]
    if "historic" in tset or "museum" in tset:
        return [
            (f"{short}手绘明信片", 24, "画师手绘的老街与屋檐风景明信片，纸面厚实，带着当地小店的印章。"),
            (f"{short}砖瓦纹样书签", 32, "把老建筑花砖纹样做成的小书签，纹路细腻，很适合夹在旅途中读的书里。"),
        ]
    return [
        (f"{short}纪念徽章", 28, "刻着城市天际线与地名的小金属徽章，背面别针亮亮的，适合别在包上留念。"),
        (f"{short}风景明信片", 22, "印着当地街景与山水的明信片套装，装着一路走来的明亮片段。"),
    ]


class PortalTravelService:
    """Implements the P3 dimensional portal & real-world trip behaviors for one `WorldEngine`."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.store = engine.store

    @property
    def provider(self) -> Any:
        return self.engine.geo_provider

    # ------------------------------------------------------------------
    # Directory & small helpers
    # ------------------------------------------------------------------

    def journal_dir(self) -> Path:
        cfg = getattr(self.engine, "config", None)
        if not isinstance(cfg, dict):
            cfg = {}
        space_root = str(cfg.get("space_root") or "").strip()
        if not space_root:
            scfg = getattr(self.store, "guard_config", None)
            if isinstance(scfg, dict):
                space_root = str(scfg.get("space_root") or "").strip()
        if space_root:
            try:
                p = Path(space_root).expanduser() / "生活" / "旅行手账"
                p.mkdir(parents=True, exist_ok=True)
                return p
            except Exception:
                pass
        fallback = Path(str(self.store.db_path)).parent / "travel_journals"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return fallback

    @staticmethod
    def _loads_json(raw: Any, default: Any) -> Any:
        if isinstance(raw, (dict, list)):
            return raw
        try:
            val = json.loads(str(raw or ""))
            return val if val is not None else default
        except Exception:
            return default

    @classmethod
    def _trip_row_to_dict(cls, row: Any) -> dict[str, Any]:
        d = dict(row)
        for key, default in (
            ("weather_json", {}),
            ("cultural_json", {}),
            ("pois_json", []),
            ("highlights_json", []),
        ):
            val = cls._loads_json(d.get(key), default)
            if key in ("weather_json", "cultural_json") and not isinstance(val, dict):
                val = default
            if key in ("pois_json", "highlights_json") and not isinstance(val, list):
                val = default
            d[key] = val
        return d

    def _fetch_trip_row(self, trip_id: str = "", *, active_only: bool = False) -> dict[str, Any] | None:
        tid = str(trip_id or "").strip()
        with self.store._lock:
            conn = self.store._connect()
            if tid:
                r = conn.execute("SELECT * FROM world_trips WHERE trip_id=?", (tid,)).fetchone()
                if r is None and active_only:
                    return None
                return self._trip_row_to_dict(r) if r is not None else None
            if active_only:
                r = conn.execute(
                    "SELECT * FROM world_trips WHERE status='active' ORDER BY started_at DESC, rowid DESC LIMIT 1"
                ).fetchone()
            else:
                r = conn.execute("SELECT * FROM world_trips ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return self._trip_row_to_dict(r) if r is not None else None

    def _current_trip_for_state(self, st: dict[str, Any], *, active_only: bool = False) -> dict[str, Any] | None:
        lid = str(st.get("location_id") or "")
        if lid.startswith("real:"):
            tid = lid.split(":", 1)[1].strip()
            if tid:
                row = self._fetch_trip_row(tid)
                if row is not None and (not active_only or row.get("status") == "active"):
                    return row
        tj = self._loads_json(st.get("transit_target_json"), {})
        if isinstance(tj, dict) and tj.get("trip_id"):
            row = self._fetch_trip_row(str(tj["trip_id"]))
            if row is not None and (not active_only or row.get("status") == "active"):
                return row
        return self._fetch_trip_row("", active_only=active_only)

    def _insert_travel_note_conn(
        self,
        conn: Any,
        *,
        now_ts: float,
        trip_id: str,
        location_id: str,
        location_name: str,
        kind: str,
        summary: str,
        journal_file: str = "",
    ) -> str:
        note_id = make_id("note")
        conn.execute(
            """INSERT INTO world_travel_notes
               (note_id, trip_id, location_id, location_name, kind, summary, photo_path, journal_file, ts)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                note_id, str(trip_id or ""), str(location_id or ""), str(location_name or ""),
                str(kind or "sight"), str(summary or ""), "", str(journal_file or ""), float(now_ts),
            ),
        )
        return note_id

    @staticmethod
    def _temp_feel_zh(temp_c: float) -> str:
        t = float(temp_c)
        if t <= 0.0:
            return "严寒刺骨"
        if t <= 10.0:
            return "寒冷清凉"
        if t <= 18.0:
            return "微凉清爽"
        if t <= 25.0:
            return "温暖宜人"
        if t <= 31.0:
            return "暖热偏燥"
        return "热浪滚滚"

    def _weather_of_trip(self, trip: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
        w = trip.get("weather_json") if isinstance(trip, dict) else None
        if not isinstance(w, dict) or not w:
            try:
                w2 = json.loads(str(st.get("weather_json") or "{}"))
                if isinstance(w2, dict):
                    w = w2
            except Exception:
                pass
        return w if isinstance(w, dict) and w else {"temp_c": 20.0, "weather_label": "天气平稳", "kind": "clear"}

    def _safe_pois(self, lat: float, lon: float) -> list[dict[str, Any]]:
        try:
            pois = self.provider.nearby_pois(lat, lon, radius_m=1500, limit=20)
            if not isinstance(pois, list):
                return []
            out: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for i, p in enumerate(pois[:20]):
                if not isinstance(p, dict):
                    continue
                nm = str(p.get("name") or "").strip()
                if not nm:
                    continue
                kind = str(p.get("kind") or "landmark").strip() or "landmark"
                if kind not in POI_KIND_LABELS:
                    kind = "landmark"
                pid = str(p.get("poi_id") or f"poi_{i + 1}").strip() or f"poi_{i + 1}"
                if pid in seen_ids:
                    pid = f"{pid}_{i}"
                seen_ids.add(pid)
                try:
                    plat = float(p.get("lat", lat))
                    plon = float(p.get("lon", lon))
                except Exception:
                    plat, plon = float(lat), float(lon)
                out.append({"poi_id": pid, "name": nm, "kind": kind, "lat": plat, "lon": plon})
            return out
        except Exception:
            return []

    def _safe_cultural(self, title: str, query_key: str, lm: dict[str, Any] | None, dest_name: str) -> dict[str, Any]:
        try:
            got = self.provider.fetch_wikipedia_summary(title, query_key=query_key)
            if isinstance(got, dict) and str(got.get("summary") or "").strip():
                return {"title": str(got.get("title") or title), "summary": str(got["summary"])[:300]}
        except Exception:
            pass
        if lm and str(lm.get("cultural_summary") or "").strip():
            return {"title": str(lm.get("place_name") or dest_name), "summary": str(lm["cultural_summary"])[:300]}
        return {}

    def _safe_weather(self, lat: float, lon: float, city_label: str, now_ts: float) -> tuple[dict[str, Any], bool]:
        """Returns (weather_dict, is_fallback)."""
        try:
            raw = self.provider.fetch_weather(lat, lon, city_label=city_label, now=now_ts)
            norm = normalize_weather_dict(raw, now=now_ts)
            if norm:
                return norm, False
        except Exception:
            pass
        return {
            "temp_c": 20.0,
            "weather_label": WEATHER_FALLBACK_LABEL,
            "kind": "clear",
            "_fetched_at": float(now_ts),
        }, True

    # ------------------------------------------------------------------
    # Destination resolution
    # ------------------------------------------------------------------

    def _row_from_geocache_dict(self, row: dict[str, Any], q: str, *, map_source: str = "osm") -> dict[str, Any] | None:
        try:
            raw_list = self._loads_json(row.get("raw_json"), [])
            first = raw_list[0] if isinstance(raw_list, list) and raw_list and isinstance(raw_list[0], dict) else {}
            place_name = str(row.get("place_name") or first.get("place_name") or q).strip()
            if not place_name:
                return None
            lat = float(row.get("lat") if row.get("lat") is not None else first.get("lat"))
            lon = float(row.get("lon") if row.get("lon") is not None else first.get("lon"))
            addr = str(row.get("address_label") or first.get("address_label") or place_name)
            cc = str(first.get("country_code") or "").lower()
            cult = self._loads_json(row.get("cultural_json"), {})
            return {
                "destination_name": place_name,
                "address_label": addr,
                "lat": lat,
                "lon": lon,
                "country_code": cc,
                "map_source": map_source,
                "lm": None,
                "cached_cultural": cult if isinstance(cult, dict) and cult.get("summary") else None,
            }
        except Exception:
            return None

    async def _resolve_destination(self, destination: str, now_ts: float) -> dict[str, Any] | None:
        raw_input = str(destination or "")
        q = raw_input.strip()
        if not q:
            # Empty destination: deterministic daily pick from built-in offline landmarks
            day_key = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
            seed = int(hashlib.md5(day_key.encode("utf-8")).hexdigest()[:8], 16)
            lm = OFFLINE_LANDMARKS[seed % len(OFFLINE_LANDMARKS)]
            return {
                "destination_name": str(lm["place_name"]),
                "address_label": str(lm["address_label"]),
                "lat": float(lm["lat"]),
                "lon": float(lm["lon"]),
                "country_code": str(lm.get("country_code") or "cn"),
                "map_source": "builtin_offline",
                "lm": lm,
                "cached_cultural": None,
                "destination_input": raw_input,
                "query_key": norm_query(str(lm["place_name"])),
            }

        key = norm_query(q)
        # 1) Valid geocache hit (no Nominatim HTTP)
        try:
            cached_row = self.provider.read_geocache(key, now=now_ts)
            if cached_row is not None:
                got = self._row_from_geocache_dict(cached_row, q, map_source="osm")
                if got is not None:
                    got["destination_input"] = raw_input
                    got["query_key"] = key
                    return got
        except Exception:
            pass

        # 2) Built-in offline 18 landmarks fuzzy match
        lm = find_offline_landmark(q)
        if lm is not None:
            return {
                "destination_name": str(lm["place_name"]),
                "address_label": str(lm["address_label"]),
                "lat": float(lm["lat"]),
                "lon": float(lm["lon"]),
                "country_code": str(lm.get("country_code") or "cn"),
                "map_source": "builtin_offline",
                "lm": lm,
                "cached_cultural": None,
                "destination_input": raw_input,
                "query_key": key,
            }

        # 3) Nominatim realtime geocode (cached 30 days by provider.geocode)
        results: list[dict[str, Any]] = []
        try:
            got = await asyncio.to_thread(self.provider.geocode, q, 5)
            if isinstance(got, list):
                results = [x for x in got if isinstance(x, dict)]
        except Exception:
            results = []
        if results:
            r0 = results[0]
            try:
                lat = float(r0["lat"])
                lon = float(r0["lon"])
            except Exception:
                lat = lon = None
            if lat is not None and lon is not None:
                return {
                    "destination_name": str(r0.get("place_name") or q),
                    "address_label": str(r0.get("address_label") or r0.get("place_name") or q),
                    "lat": lat,
                    "lon": lon,
                    "country_code": str(r0.get("country_code") or "").lower(),
                    "map_source": "osm",
                    "lm": find_offline_landmark(str(r0.get("place_name") or q)),
                    "cached_cultural": None,
                    "destination_input": raw_input,
                    "query_key": key,
                }

        # 3b) Graceful stale-cache fallback after live geocode failed (design doc 6.2)
        try:
            stale = self.provider.read_geocache(key, now=now_ts, ignore_ttl=True)
            if stale is not None:
                got = self._row_from_geocache_dict(stale, q, map_source="osm")
                if got is not None:
                    got["destination_input"] = raw_input
                    got["query_key"] = key
                    return got
        except Exception:
            pass

        # 4) Nothing found
        return None

    # ------------------------------------------------------------------
    # Async P3 contract methods
    # ------------------------------------------------------------------

    async def portal_travel(self, destination: str = "", now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        self.engine._settle_if_due(now_ts)
        st = self.engine._state_dict()
        iu = float(st.get("in_transit_until") or 0.0)
        if iu > now_ts:
            rem_m = max(1, int(math.ceil((iu - now_ts) / 60.0)))
            tname = "目的地"
            try:
                tj = json.loads(str(st.get("transit_target_json") or "{}"))
                tname = str(tj.get("location_name") or tname)
            except Exception:
                pass
            return False, f"你还在路上前往{tname}呢，次元通道的光影还在流动，大约还要 {rem_m} 分钟才到；等到了地方站稳后再开新的传送门吧。"

        hour = datetime.fromtimestamp(now_ts).hour
        if 1 <= hour < 5:
            return False, "现在已经凌晨一两点到五点的深夜时段啦，月光都倦了，该好好休息睡觉养精神；明天天亮之后再开次元传送门去远方吧。"

        # Honor `portal_from_home` config gate (default True; when False must depart from town plaza)
        allow_from_home = True
        try:
            cfg_dict = getattr(self.engine, "config", None) or (getattr(self.engine.store, "guard_config", None) or {})
            if isinstance(cfg_dict, dict) and "portal_from_home" in cfg_dict:
                val_pfh = cfg_dict.get("portal_from_home")
                allow_from_home = (val_pfh.lower() not in {"false", "0", "no", "off"}) if isinstance(val_pfh, str) else bool(val_pfh)
        except Exception:
            allow_from_home = True
        if not allow_from_home and str(st.get("layer") or "home") == "home":
            return False, "当前配置关闭了在阁楼室内直接开启次元传送门（portal_from_home=false）——请先 `go_to` 去星湾小镇的海湾小广场（vil:plaza），走到那扇月汐传送门地标前再开启吧。"

        resolved = await self._resolve_destination(destination, now_ts)
        if resolved is None:
            q_disp = str(destination or "").strip()
            return False, f"暂时没查到「{q_disp}」的地理坐标，换个更具体的地名再试一次吧"

        dest_name = str(resolved["destination_name"])
        addr = str(resolved["address_label"])
        lat = float(resolved["lat"])
        lon = float(resolved["lon"])
        lm = resolved.get("lm") if isinstance(resolved.get("lm"), dict) else None
        query_key = str(resolved.get("query_key") or norm_query(destination))

        # Parallel-ish independent external fetches via threads (all fault-tolerant)
        pois_task = asyncio.to_thread(self._safe_pois, lat, lon)
        if resolved.get("cached_cultural"):
            cultural_task = asyncio.sleep(0, result=resolved["cached_cultural"])
        else:
            wiki_title = str(lm.get("wiki_title") or lm.get("place_name")) if lm else dest_name
            cultural_task = asyncio.to_thread(self._safe_cultural, wiki_title, query_key, lm, dest_name)
        weather_task = asyncio.to_thread(self._safe_weather, lat, lon, dest_name, now_ts)
        pois_raw, cultural, weather_res = await asyncio.gather(pois_task, cultural_task, weather_task, return_exceptions=True)
        pois = pois_raw if isinstance(pois_raw, list) else []
        if not isinstance(cultural, dict):
            cultural = {"title": dest_name, "summary": str(lm.get("cultural_summary") or "")[:300]} if lm else {}
        weather, weather_fallback = weather_res if isinstance(weather_res, tuple) else (self._fallback_weather(now_ts), True)

        tags = infer_trip_tags(dest_name, addr, pois)
        if lm and lm.get("tags"):
            tags = list(dict.fromkeys([*lm["tags"], *tags]))
        if not pois:
            pois = make_fallback_pois(dest_name, lat, lon, tags)

        current_poi_id = str(pois[0]["poi_id"]) if pois else ""
        first_poi_name = str(pois[0]["name"]) if pois else dest_name
        trip_id = make_id("trip")
        country_code = str(resolved.get("country_code") or "").lower()
        utc_offset_sec = int(weather.get("utc_offset_sec") or (32400 if country_code == "jp" else estimate_utc_offset_sec(lon)))
        if country_code == "cn" or (country_code == "hk" and utc_offset_sec == 28800):
            utc_offset_sec = int(weather.get("utc_offset_sec") or 28800)
        tz_name = str(weather.get("timezone") or ("Asia/Tokyo" if utc_offset_sec == 32400 else ("Asia/Shanghai" if utc_offset_sec == 28800 else "")))

        map_source = str(resolved.get("map_source") or "osm")
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """INSERT INTO world_trips
                       (trip_id, destination_input, destination_name, address_label, country_code, lat, lon,
                        timezone, utc_offset_sec, map_source, weather_json, cultural_json, pois_json,
                        current_poi_id, started_at, ended_at, status, highlights_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        trip_id, str(resolved.get("destination_input") if resolved.get("destination_input") is not None else destination or ""),
                        dest_name, addr, country_code, lat, lon, tz_name, utc_offset_sec, map_source,
                        json.dumps(weather, ensure_ascii=False), json.dumps(cultural, ensure_ascii=False),
                        json.dumps(pois, ensure_ascii=False), current_poi_id, now_ts, 0.0, "active", "[]",
                    ),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        self.engine.begin_transit(
            "portal_real",
            f"real:{trip_id}",
            f"{dest_name} · {first_poi_name}",
            minutes=18,
            region_label=dest_name,
            lat=lat,
            lon=lon,
            weather_json=weather,
            trip_id=trip_id,
            extra_target={"trip_id": trip_id, "poi_id": current_poi_id},
            now=now_ts,
        )

        # Highlight sentence (cultural summary or warm local flavor line, zero LLM)
        if isinstance(cultural.get("summary"), str) and cultural["summary"].strip():
            hl = cultural["summary"].strip()[:80].rstrip("。 ")
            hl_line = f"那里的人文风物：{hl}"
        elif "snow" in tags:
            hl_line = "那里冬日的街景与热腾腾的烟火气正等着你慢慢去看"
        elif "sea" in tags or "beach" in tags:
            hl_line = "那里的海岸微风与街巷小店正等着你慢慢去逛"
        else:
            hl_line = f"那里有{first_poi_name}等真实街角和地道小吃正等着你慢慢探索"
        weather_note = "（当地天气源刚刚没连上，先按温和气候兜底，到了地方后可以用 refresh_weather 稍后刷新实时天气）" if weather_fallback else f"当地此刻天气：{weather.get('weather_label', '')}。"
        msg = (
            f"月汐传送门已经泛起微光，次元门通往{dest_name}（{addr}）的大门打开啦！"
            f"你踏进光芒里出发，大约 18 分钟后就能抵达首站「{first_poi_name}」。"
            f"{hl_line}。{weather_note}"
        )
        return True, msg

    @staticmethod
    def _fallback_weather(now_ts: float) -> dict[str, Any]:
        return {"temp_c": 20.0, "weather_label": WEATHER_FALLBACK_LABEL, "kind": "clear", "_fetched_at": float(now_ts)}

    async def refresh_trip_weather(self, trip_id: str = "", now: float | None = None) -> dict:
        now_ts = float(now if now is not None else time.time())
        trip = self._fetch_trip_row(trip_id) if str(trip_id or "").strip() else self._fetch_trip_row("", active_only=True)
        if trip is None:
            return {}
        old_w = trip.get("weather_json") if isinstance(trip.get("weather_json"), dict) else {}
        fa = old_w.get("_fetched_at") if old_w else None
        try:
            fa_f = float(fa) if fa is not None else 0.0
        except Exception:
            fa_f = 0.0
        if old_w and fa_f > 0 and (now_ts - fa_f) < WEATHER_CACHE_SEC:
            return old_w

        new_w, is_fallback = self._safe_weather(float(trip["lat"]), float(trip["lon"]), str(trip["destination_name"]), now_ts)
        if is_fallback:
            # Keep previous real weather on refresh failure if available; only use fallback when we had nothing
            out_w = old_w if old_w else new_w
        else:
            out_w = new_w

        tid = str(trip["trip_id"])
        w_json = json.dumps(out_w, ensure_ascii=False)
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute("UPDATE world_trips SET weather_json=? WHERE trip_id=?", (w_json, tid))
                st = conn.execute("SELECT layer, location_id, transit_target_json FROM world_state WHERE id=1").fetchone()
                if st is not None and str(st["layer"] or "") == "portal_real":
                    lid = str(st["location_id"] or "")
                    sync_world = (lid == f"real:{tid}")
                    if not sync_world:
                        try:
                            tj = json.loads(str(st["transit_target_json"] or "{}"))
                            sync_world = str(tj.get("trip_id") or "") == tid
                        except Exception:
                            pass
                    if sync_world:
                        conn.execute("UPDATE world_state SET weather_json=?, updated_at=? WHERE id=1", (w_json, now_ts))
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return out_w

    def _match_poi(self, pois: list[dict[str, Any]], poi_name: str) -> dict[str, Any] | None:
        q = str(poi_name or "").strip()
        if not q or not pois:
            return None
        if re.fullmatch(r"\d+", q):
            idx = int(q) - 1
            if 0 <= idx < len(pois):
                return pois[idx]
            return None
        ql = q.lower()
        for p in pois:
            if str(p.get("poi_id") or "").strip() and str(p.get("poi_id") or "").strip() == q:
                return p
        for p in pois:
            if str(p.get("name") or "").strip().lower() == ql:
                return p
        for p in pois:
            nm = str(p.get("name") or "").strip().lower()
            if ql in nm or nm in ql:
                return p
        for alias_kw, kinds in POI_QUERY_KIND_MAP.items():
            if alias_kw in q:
                for p in pois:
                    if str(p.get("kind") or "") in kinds:
                        return p
        return None

    async def go_poi(self, poi_name: str, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        self.engine._settle_if_due(now_ts)
        st = self.engine._state_dict()
        layer = str(st.get("layer") or "home")
        iu = float(st.get("in_transit_until") or 0.0)
        if layer != "portal_real":
            return False, "你现在还没在次元门后的真实地理场景里呢，先用 portal_travel 开启传送门去一个真实地方，到了再挑周边去处逛街区吧。"
        if iu > now_ts:
            rem_m = max(1, int(math.ceil((iu - now_ts) / 60.0)))
            return False, f"你还在次元旅途的路上，离抵达目的地大约还要 {rem_m} 分钟；等落地站稳后再挑周边 POI 去逛吧。"

        trip = self._current_trip_for_state(st, active_only=True) or self._current_trip_for_state(st, active_only=False)
        if trip is None:
            return False, "虽然身处外景，但暂时没找到对应的旅行档案；重新开启一次次元传送门就能正常逛周边啦。"
        pois = trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else []
        pois = [p for p in pois if isinstance(p, dict)]
        chosen = self._match_poi(pois, poi_name)
        if chosen is None:
            opts = "、".join(f"{i + 1}.{p['name']}" for i, p in enumerate(pois[:6]))
            return False, f"在{trip['destination_name']}周边暂时没找到「{poi_name}」。附近可以去的去处有：{opts or '暂无列表'}；也可以说「公园」「海滩」「咖啡」「美食」「景点」「博物馆」让我带你去对应的地方。"

        dest_name = str(trip["destination_name"])
        poi_label = str(chosen["name"])
        new_loc_name = f"{dest_name} · {poi_label}"
        tid = str(trip["trip_id"])
        pid = str(chosen.get("poi_id") or "")
        kind_zh = POI_KIND_LABELS.get(str(chosen.get("kind") or ""), "特色去处")
        scene_summary = f"来到{dest_name}的{poi_label}（{kind_zh}），放慢脚步看当地街巷日常。"

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute("UPDATE world_trips SET current_poi_id=? WHERE trip_id=?", (pid, tid))
                conn.execute("UPDATE world_state SET location_name=?, updated_at=? WHERE id=1", (new_loc_name, now_ts))
                self._insert_travel_note_conn(
                    conn, now_ts=now_ts, trip_id=tid,
                    location_id=str(st.get("location_id") or f"real:{tid}"),
                    location_name=new_loc_name, kind="poi", summary=scene_summary,
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        fresh_w = await self.refresh_trip_weather(tid, now=now_ts)
        w = fresh_w if fresh_w else self._weather_of_trip(trip, st)
        w_label = str(w.get("weather_label") or "天色柔和")
        feel = self._temp_feel_zh(float(w.get("temp_c", 20.0) or 20.0))
        kind_hints = {
            "park": "树影在脚边轻轻摇晃，草地与长椅都很适合停一停。",
            "beach": "水天相接的风迎面吹来，空气里都是湿润清爽的味道。",
            "cafe": "玻璃橱窗里透出暖色灯光，空气里飘着淡淡的咖啡与奶香。",
            "food": "街边小店的锅气与香气一阵阵飘过来，让人忍不住想尝尝看。",
            "bakery": "刚出炉的面包香气混着黄油甜香，把胃口都唤醒了。",
            "museum": "展厅里安静而明亮，老物件与光影静静讲着这座城市的故事。",
            "viewpoint": "视野一下子开阔起来，远处的屋顶与天际线尽收眼底。",
        }.get(str(chosen.get("kind") or ""), "街角人来人往，风土人情就在眼前慢慢展开。")
        text = f"你循着街区慢慢走到了「{poi_label}」（{kind_zh}）。{kind_hints}此刻当地是{w_label}，体感{feel}，不急着赶路，正好在这里多看一会儿风景。"
        return True, text

    # ------------------------------------------------------------------
    # Sync P3 contract methods
    # ------------------------------------------------------------------

    def sightsee(self, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        self.engine._settle_if_due(now_ts)
        st = self.engine._state_dict()
        layer = str(st.get("layer") or "home")
        if layer != "portal_real":
            return False, "次元传送门这会儿还没开启呢，先用 portal_travel 去到真实地理场景，才能在那里看风景写见闻哦。"
        iu = float(st.get("in_transit_until") or 0.0)
        if iu > now_ts:
            return False, "还在次元旅途的光影里赶路呢，等抵达目的地后再停下来好好看风景吧。"

        trip = self._current_trip_for_state(st, active_only=True) or self._current_trip_for_state(st, active_only=False)
        if trip is None:
            return False, "暂时没找到当前旅行的档案，重新开启一次次元门旅行再来逛逛吧。"

        dest_name = str(trip["destination_name"])
        pois = trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else []
        pois = [p for p in pois if isinstance(p, dict)]
        cur_pid = str(trip.get("current_poi_id") or "")
        cur_poi = next((p for p in pois if str(p.get("poi_id")) == cur_pid), pois[0] if pois else None)
        poi_name = str(cur_poi.get("name")) if cur_poi else str(st.get("location_name") or dest_name)
        kind_zh = POI_KIND_LABELS.get(str(cur_poi.get("kind") or ""), "街区街角") if cur_poi else "街区街角"
        w = self._weather_of_trip(trip, st)
        w_label = str(w.get("weather_label") or "微风拂面")
        temp_c = float(w.get("temp_c", 20.0) or 20.0)
        feel = self._temp_feel_zh(temp_c)
        tags = infer_trip_tags(dest_name, str(trip.get("address_label") or ""), pois)

        utc_off = int(trip.get("utc_offset_sec") or 28800)
        city_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc) + timedelta(seconds=utc_off)
        hf = city_dt.hour + city_dt.minute / 60.0
        if 5.0 <= hf < 8.5:
            time_light = "清晨的天光刚刚漫过街檐，街道还带着一点晨起的安静"
        elif 8.5 <= hf < 12.0:
            time_light = "上午的光线明亮干净，行人慢慢多起来，街面透着生活的热气"
        elif 12.0 <= hf < 16.5:
            time_light = "午后的阳光斜斜铺在墙角与橱窗上，时间仿佛也跟着放慢了脚步"
        elif 16.5 <= hf < 19.5:
            time_light = "黄昏把天边染成温柔的暖橙色，街灯一盏接一盏地亮了起来"
        else:
            time_light = "夜色把远处的轮廓衬得柔和，沿途的灯火与橱窗亮着暖暖的光"

        local_color = "街道两旁的枝叶与小店招牌"
        if "sea" in tags or "beach" in tags:
            local_color = "远处的水光与带着潮气的海风"
        elif "snow" in tags:
            local_color = "屋檐与树梢积着的薄薄白雪"
        elif "historic" in tags:
            local_color = "老墙斑驳的砖纹与飞檐翘角"
        elif "tea" in tags:
            local_color = "远山淡淡的茶色轮廓与清香茶烟"

        openers = [
            f"在{dest_name}的「{poi_name}」一带慢慢走着，这处{kind_zh}比想象中更有味道。",
            f"你在{poi_name}附近停下了脚步，这里是{dest_name}很有代表性的{kind_zh}。",
            f"沿着{poi_name}周边的小径缓缓踱步，眼前是{dest_name}寻常又鲜活的{kind_zh}日常。",
            f"把脚步交给{poi_name}所在的街巷，这处{kind_zh}藏着{dest_name}最自然的生活气息。",
        ]
        weathers = [
            f"头顶正是{w_label}，空气里透着{feel}的感觉，呼吸间特别真切。",
            f"当地这会儿{w_label}，体感{feel}，风从身边掠过时带着真实的温度。",
            f"天色映着{w_label}的光景，周围{feel}，让人不由得裹紧或放松了一点衣角。",
        ]
        details = [
            f"{time_light}，{local_color}在眼前连成一幅不用滤镜的画。",
            f"耳边传来脚步声、车铃声和隐约的说笑声，{time_light}，{local_color}显得格外生动。",
            f"{local_color}在{w_label}里显出细腻的层次，{time_light}，随手看哪一处都觉得新鲜。",
            f"你顺着街角望过去，{local_color}和远处的天际线接在一起，{time_light}。",
        ]

        recent: set[str] = set()
        with self.store._lock:
            rows = self.store._connect().execute(
                "SELECT summary FROM world_travel_notes WHERE trip_id=? AND kind='sight' ORDER BY ts DESC, rowid DESC LIMIT 8",
                (str(trip["trip_id"]),),
            ).fetchall()
            for r in rows:
                recent.add(str(r[0] or ""))

        base_seed = int(hashlib.md5(f"{now_ts}:{trip['trip_id']}:{cur_pid}:{len(recent)}".encode("utf-8")).hexdigest()[:8], 16)
        text = ""
        for attempt in range(36):
            cand = openers[(base_seed + attempt) % len(openers)] + weathers[(base_seed // 3 + attempt) % len(weathers)] + details[(base_seed // 7 + attempt) % len(details)]
            if cand not in recent:
                text = cand
                break
        if not text:
            text = openers[0] + weathers[0] + details[0]

        highlights = trip.get("highlights_json") if isinstance(trip.get("highlights_json"), list) else []
        new_highlights = [*highlights, text][-50:]
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._insert_travel_note_conn(
                    conn, now_ts=now_ts, trip_id=str(trip["trip_id"]),
                    location_id=str(st.get("location_id") or f"real:{trip['trip_id']}"),
                    location_name=str(st.get("location_name") or poi_name), kind="sight", summary=text,
                )
                conn.execute(
                    "UPDATE world_trips SET highlights_json=? WHERE trip_id=?",
                    (json.dumps(new_highlights, ensure_ascii=False), str(trip["trip_id"])),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, text

    def _food_menu_for_trip(self, trip: dict[str, Any], tags: list[str]) -> list[dict[str, Any]]:
        dest_name = str(trip["destination_name"])
        addr = str(trip.get("address_label") or "")
        city = match_specialty_city(dest_name, addr, tags)
        if city and LOCAL_SPECIALTIES.get(city):
            return list(LOCAL_SPECIALTIES[city])

        pois = trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else []
        pois = [p for p in pois if isinstance(p, dict)]
        food_pois = [p for p in pois if str(p.get("kind") or "") in ("food", "cafe", "bakery") and str(p.get("name") or "").strip()]
        menu: list[dict[str, Any]] = []
        if food_pois:
            for p in food_pois[:6]:
                shop = str(p["name"]).strip()
                kind = str(p.get("kind") or "food")
                if kind == "cafe" or any(k in shop for k in ("咖啡", "茶", "饮")):
                    menu.append(_spec(
                        f"{shop} · 特调饮品", 26, "drink",
                        {"hydration": 0.22, "sugar": 10, "caffeine": 16, "warm_comfort": 0.35},
                        "在这家街边小店里点的一杯特调饮品，杯壁温热或沁凉，带着当地街头的悠闲气息。", "warm",
                    ))
                else:
                    menu.append(_spec(
                        f"{shop} · 招牌热食", 26, "food",
                        {"satiety": 0.28, "hydration": 0.06, "warm_comfort": 0.4},
                        "这家真实街边小店端出来的招牌热食，锅气十足，是最接地气的当地滋味。", "hot",
                    ))
            return menu

        # No POI or non-preset city fallback: coastal / high-latitude northern / generic old-street food
        lat = float(trip.get("lat") or 0.0)
        if ({"sea", "beach", "harbor"} & set(tags)) or any(c in dest_name for c in ("海", "岛", "湾", "滩")):
            return [
                _spec("炭烤鱿鱼", 28, "food", {"satiety": 0.24, "spice": 4}, "海边炭火现烤的鱿鱼，刷上微辣酱汁，带着淡淡炭香与海味。", "hot"),
                _spec("椰子水", 20, "drink", {"hydration": 0.3, "sugar": 8}, "冰凉的清甜椰子水，一口喝下去满是海边的清爽。", "cold"),
                _spec("当地老街海鲜面", 30, "food", {"satiety": 0.3, "hydration": 0.12}, "当地老街面馆里热腾腾的海鲜汤面，汤头鲜甜，面条吸足鲜味。", "hot"),
            ]
        if lat > 40.0 or "north" in set(tags):
            return [
                _spec("北方炖菜暖碗", 30, "food", {"satiety": 0.32, "warm_comfort": 0.6}, "大锅慢炖的热乎炖菜，汤汁浓鲜，吃完整个人都暖和起来。", "hot"),
                _spec("当地老街热汤面", 26, "food", {"satiety": 0.3, "warm_comfort": 0.5}, "当地老街小馆的热汤面，面条筋道，热汤下肚驱散寒意。", "hot"),
            ]
        short = _short_place_label(dest_name)
        return [
            _spec(f"当地老街 · {short}招牌热食", 26, "food", {"satiety": 0.28, "warm_comfort": 0.4}, f"在{short}的老街巷小店里点的一份招牌热食，家常味道热气腾腾。", "hot"),
            _spec(f"当地老街 · {short}甜香小点心", 20, "food", {"satiety": 0.14, "sugar": 14}, f"{short}街头小摊上刚出锅的甜香小点心，带着朴实的手作香气。", "warm"),
        ]

    def _active_portal_trip(self, now_ts: float) -> tuple[dict[str, Any] | None, dict[str, Any], tuple[bool, str] | None]:
        self.engine._settle_if_due(now_ts)
        st = self.engine._state_dict()
        layer = str(st.get("layer") or "home")
        iu = float(st.get("in_transit_until") or 0.0)
        if layer != "portal_real":
            return None, st, (False, "得先通过次元传送门抵达真实旅行目的地（当前还在家里或小镇），才能在这里品尝小吃和买纪念品哦。")
        if iu > now_ts:
            return None, st, (False, "还在次元旅途的路上呢，等抵达目的地落地后再去逛吃逛买吧。")
        trip = self._current_trip_for_state(st, active_only=True)
        if trip is None:
            return None, st, (False, "当前没有正在进行中的旅行档案，先开启一次新的次元门旅程吧。")
        return trip, st, None

    @staticmethod
    def _apply_lore_to_stack(conn: Any, item_id: str, lore_lines: list[str]) -> None:
        try:
            from .item_components import ItemStack

            r = conn.execute("SELECT stack_json FROM items_state WHERE item_id=?", (item_id,)).fetchone()
            if r is None or not r[0]:
                return
            st = ItemStack.from_dict(json.loads(str(r[0])))
            st2 = st.with_component("ihh:lore", [str(x) for x in lore_lines if str(x).strip()]).materialize_empty()
            conn.execute(
                "UPDATE items_state SET stack_json=?, stack_hash=? WHERE item_id=?",
                (json.dumps(st2.to_dict(), ensure_ascii=False), st2.stack_hash(), str(item_id)),
            )
        except Exception:
            pass

    def try_local_food(self, food_choice: str = "", now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        trip, st, err = self._active_portal_trip(now_ts)
        if err is not None or trip is None:
            return err if err is not None else (False, "当前不在可品尝小吃的真实旅行场景。")
        self.get_wallet_safe(now_ts)

        tags = infer_trip_tags(str(trip["destination_name"]), str(trip.get("address_label") or ""), trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else [])
        menu = self._food_menu_for_trip(trip, tags)
        if not menu:
            return False, "这会儿附近还没找到合适的小吃摊，稍后再来尝尝吧。"

        q_choice = str(food_choice or "").strip().lower()
        chosen: dict[str, Any] | None = None
        if q_choice:
            for m in menu:
                nm = str(m["name"]).lower()
                if q_choice in nm or nm in q_choice:
                    chosen = m
                    break
            if chosen is None:
                # Also match core dish words ignoring suffix after `·`
                for m in menu:
                    core = str(m["name"]).split("·")[-1].strip().lower()
                    if q_choice in core or core in q_choice:
                        chosen = m
                        break

        if chosen is None:
            with self.store._lock:
                cnt_row = self.store._connect().execute(
                    "SELECT COUNT(*) FROM world_travel_notes WHERE trip_id=? AND kind='food'",
                    (str(trip["trip_id"]),),
                ).fetchone()
            cnt = int(cnt_row[0] or 0) if cnt_row is not None else 0
            chosen = menu[cnt % len(menu)]

        name = str(chosen["name"])
        price = max(1, int(chosen["price"]))
        category = str(chosen.get("category") or "food")
        phys = dict(chosen.get("phys_effects") or {"satiety": 0.2})
        lore = str(chosen.get("lore") or "带着当地风土滋味的一份小吃。")
        dest_name = str(trip["destination_name"])
        tid = str(trip["trip_id"])
        is_drink = category == "drink"

        try:
            from .item_catalog import ItemProfile
            prof = ItemProfile(
                item_key=f"local_food_{hashlib.md5(name.encode('utf-8')).hexdigest()[:10]}",
                display_aliases=[name],
                category="drink" if is_drink else "food",
                phys_effects=dict(phys),
                mood_effects={"comfort": 0.08},
                shelf_life_hours=36.0 if is_drink else 48.0,
                inedible=False,
                forbidden=False,
                source="builtin",
                gm_reasoning=f"{dest_name}当地特色{'饮品' if is_drink else '小吃'}",
                updated_at=now_ts,
            ).to_dict()
        except Exception:
            prof = None

        props: dict[str, Any] = {
            "tags": ["当地小吃", "旅途风味", dest_name],
            "source_kind": "bought_local",
            "origin_kind": "bought_local",
            "buy_price": price,
            "lore": lore,
            "trip_id": tid,
            "category": "drink" if is_drink else "food",
        }
        if prof is not None:
            props["item_profile"] = prof
        aff = ["drink", "inspect", "place", "store", "discard"] if is_drink else ["eat", "inspect", "place", "store", "discard"]
        key_prefix = "drink" if is_drink else "food"

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                wrow = conn.execute("SELECT balance, total_spent FROM world_wallet WHERE id=1").fetchone()
                bal = int(wrow["balance"] or 0) if wrow else 0
                spent = int(wrow["total_spent"] or 0) if wrow else 0
                if bal < price:
                    conn.execute("ROLLBACK;")
                    return False, f"小钱包里的星贝不太够买这份小吃了，还差 {price - bal} 星贝……可以先回小镇种种菜、钓钓鱼或卖掉手作攒够星贝，再来尝「{name}」。"

                new_bal = bal - price
                conn.execute(
                    "UPDATE world_wallet SET balance=?, total_spent=?, updated_at=? WHERE id=1",
                    (new_bal, spent + price, now_ts),
                )
                item_id, event_id = self.engine._insert_item_conn(
                    conn, now_ts,
                    display_name=name,
                    item_key=f"localtrip_{key_prefix}_{hashlib.md5(name.encode('utf-8')).hexdigest()[:8]}",
                    item_def_id="",
                    props=props,
                    affordances=aff,
                    servings=1,
                    origin_kind="bought_local",
                    origin_actor_id=f"trip:{tid}",
                    origin_name=dest_name,
                    location="bag",
                    category="drink" if is_drink else "food",
                    inedible=False,
                    namespace_id=f"{key_prefix}:localtrip_{hashlib.md5(name.encode('utf-8')).hexdigest()[:8]}",
                    item_profile_override=prof,
                    phys_effects=dict(phys),
                    lore=lore,
                )
                conn.execute(
                    "UPDATE item_provenance SET origin_kind=?, origin_actor_id=?, origin_name=? WHERE stack_uid=?",
                    ("bought_local", f"trip:{tid}", dest_name, item_id),
                )
                self._apply_lore_to_stack(conn, item_id, [lore])
                self.add_ledger_local(conn, now_ts, -price, "buy", name, balance_after=new_bal, counterparty="local_food", item_id=item_id, note=f"在{dest_name}购买地方小吃「{name}」")
                self._insert_travel_note_conn(
                    conn, now_ts=now_ts, trip_id=tid,
                    location_id=str(st.get("location_id") or f"real:{tid}"),
                    location_name=str(st.get("location_name") or dest_name), kind="food",
                    summary=f"在{dest_name}买到了{name}，尝到了当地风味。",
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        act_word = "drink" if is_drink else "eat"
        verb_word = "喝掉" if is_drink else "吃掉"
        kind_label = "饮品" if is_drink else "小吃"
        msg = (
            f"你在{dest_name}的老街小店里买到了当地特色{kind_label}「{name}」！"
            f"地道风味：{lore}这份{name}已经放进你的随身小包（bag，物品编号 {event_id}），"
            f"可以用 space_interact(action='{act_word}', target_event_id='{event_id}') 把它{verb_word}，"
            f"真实走胃里的消化与暖意代谢哦。小钱包里现在剩 {new_bal} 星贝。"
        )
        return True, msg

    def buy_souvenir(self, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        trip, st, err = self._active_portal_trip(now_ts)
        if err is not None or trip is None:
            return err if err is not None else (False, "当前不在可买纪念品的真实旅行场景。")
        self.get_wallet_safe(now_ts)

        dest_name = str(trip["destination_name"])
        addr = str(trip.get("address_label") or "")
        tid = str(trip["trip_id"])
        pois = trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else []
        tags = infer_trip_tags(dest_name, addr, pois)
        templates = _souvenir_templates_for(dest_name, tags)
        with self.store._lock:
            cnt_row = self.store._connect().execute(
                "SELECT COUNT(*) FROM world_travel_notes WHERE trip_id=? AND kind='souvenir'",
                (tid,),
            ).fetchone()
        cnt = int(cnt_row[0] or 0) if cnt_row is not None else 0
        sname, price, slore = templates[cnt % len(templates)]
        price = int(max(20, min(50, int(price))))

        date_str = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
        place_part = f"{dest_name}（{addr}）" if addr and addr not in dest_name else dest_name
        origin_story = f"在 {place_part} 的旅行纪念小店挑到的手信（{date_str}）"

        try:
            from .item_catalog import ItemProfile
            prof = ItemProfile(
                item_key=f"souvenir_{hashlib.md5(sname.encode('utf-8')).hexdigest()[:10]}",
                display_aliases=[sname],
                category="keepsake",
                phys_effects={},
                mood_effects={"comfort": 0.06},
                shelf_life_hours=87600.0,
                inedible=True,
                forbidden=False,
                source="builtin",
                gm_reasoning="旅途地方纪念品奇物（非食用，可带回家摆放收藏）",
                updated_at=now_ts,
            ).to_dict()
        except Exception:
            prof = None

        props: dict[str, Any] = {
            "tags": ["纪念品", "旅行手信", dest_name, "摆件"],
            "source_kind": "bought_local",
            "origin_kind": "bought_local",
            "buy_price": price,
            "origin_story": origin_story,
            "lore": [origin_story, slore],
            "trip_id": tid,
            "curio": True,
            "category": "keepsake",
        }
        if prof is not None:
            props["item_profile"] = prof

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                wrow = conn.execute("SELECT balance, total_spent FROM world_wallet WHERE id=1").fetchone()
                bal = int(wrow["balance"] or 0) if wrow else 0
                spent = int(wrow["total_spent"] or 0) if wrow else 0
                if bal < price:
                    conn.execute("ROLLBACK;")
                    return False, f"小钱包里的星贝不太够买这份纪念品了，还差 {price - bal} 星贝……等攒够了星贝再来把「{sname}」带回家吧。"

                new_bal = bal - price
                conn.execute(
                    "UPDATE world_wallet SET balance=?, total_spent=?, updated_at=? WHERE id=1",
                    (new_bal, spent + price, now_ts),
                )
                item_id, event_id = self.engine._insert_item_conn(
                    conn, now_ts,
                    display_name=sname,
                    item_key=f"localtrip_souvenir_{hashlib.md5(sname.encode('utf-8')).hexdigest()[:8]}",
                    item_def_id="",
                    props=props,
                    affordances=["place", "display", "inspect", "store", "trash"],
                    servings=1,
                    origin_kind="bought_local",
                    origin_actor_id=f"trip:{tid}",
                    origin_name=dest_name,
                    location="bag",
                    category="keepsake",
                    inedible=True,
                    namespace_id=f"curio:souvenir_{hashlib.md5(sname.encode('utf-8')).hexdigest()[:10]}",
                    item_profile_override=prof,
                    lore=origin_story,
                )
                conn.execute(
                    "UPDATE item_provenance SET origin_kind=?, origin_actor_id=?, origin_name=? WHERE stack_uid=?",
                    ("bought_local", f"trip:{tid}", dest_name, item_id),
                )
                self._apply_lore_to_stack(conn, item_id, [origin_story, slore])
                self.add_ledger_local(conn, now_ts, -price, "buy", sname, balance_after=new_bal, counterparty="local_souvenir", item_id=item_id, note=f"在{dest_name}购买旅行纪念品「{sname}」")
                self._insert_travel_note_conn(
                    conn, now_ts=now_ts, trip_id=tid,
                    location_id=str(st.get("location_id") or f"real:{tid}"),
                    location_name=str(st.get("location_name") or dest_name), kind="souvenir",
                    summary=f"在{dest_name}买到了纪念品「{sname}」：{origin_story}",
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        msg = (
            f"你在旅途的纪念小店里挑到了「{sname}」（{slore}）。"
            f"它的来历故事是：{origin_story}。这件小奇物已经放进你的随身小包（bag，物品编号 {event_id}），"
            f"不能吃但很适合收藏；回到海畔阁楼后可以用 place 把它摆在窗台（windowsill）或书架上留念。"
            f"小钱包里现在剩 {new_bal} 星贝。"
        )
        return True, msg

    def get_wallet_safe(self, now_ts: float) -> dict[str, Any]:
        try:
            return self.engine.get_wallet(now=now_ts)
        except Exception:
            return {}

    def add_ledger_local(self, conn: Any, now_ts: float, delta: int, kind: str, item_name: str, *, balance_after: int, counterparty: str, item_id: str = "", note: str = "") -> None:
        self.engine.add_ledger_entry_conn(
            conn, now_ts, int(delta), kind, item_name,
            balance_after=int(balance_after), counterparty=counterparty, note=note, item_id=item_id,
        )

    def write_travel_note(self, text: str, now: float | None = None) -> tuple[bool, str]:
        body = str(text or "").strip()
        if not body:
            return False, "手记正文还是空的呢，想一段旅途中看到的风景或心情再记下来吧。"
        now_ts = float(now if now is not None else time.time())
        st = self.engine._state_dict()
        trip = self._current_trip_for_state(st, active_only=False)
        place_label = str(trip["destination_name"]) if trip and st.get("layer") == "portal_real" else str(st.get("location_name") or (trip["destination_name"] if trip else "旅途"))
        if not place_label.strip():
            place_label = "旅途"

        dt = datetime.fromtimestamp(now_ts)
        date_str = dt.strftime("%Y-%m-%d")
        hm_str = dt.strftime("%H:%M")
        slug = re.sub(r'[\\/:*?"<>|\x00-\x1f\r\n\t]+', "", place_label).strip()[:24]
        if not slug:
            slug = "旅途"

        jdir = self.journal_dir()
        file_path = jdir / f"{date_str}_{slug}.md"
        header_needed = not file_path.exists() or file_path.stat().st_size == 0
        loc_name = str(st.get("location_name") or place_label)
        parts = []
        if header_needed:
            parts.append(f"# {date_str} · {place_label} 旅行手账\n\n")
        parts.append(f"## {hm_str} · {loc_name}\n\n{body}\n\n")
        with open(str(file_path), "a", encoding="utf-8", newline="") as fh:
            fh.write("".join(parts))

        tid = str(trip["trip_id"]) if trip else ""
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._insert_travel_note_conn(
                    conn, now_ts=now_ts, trip_id=tid,
                    location_id=str(st.get("location_id") or ""), location_name=loc_name,
                    kind="journal", summary=body[:120], journal_file=str(file_path),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, "这段旅途手记已经原样收进你的旅行手账啦。"

    def search_places(self, query: str, limit: int = 5, now: float | None = None) -> list[dict[str, Any]]:
        try:
            lim = int(limit)
        except Exception:
            lim = 5
        if lim <= 0:
            return []
        lim = min(50, lim)
        q = str(query or "").strip()
        if not q:
            return []
        try:
            now_ts = float(now if now is not None else time.time())
        except Exception:
            now_ts = time.time()

        out: list[dict[str, Any]] = []
        seen_coords: set[tuple[float, float]] = set()

        def add_cand(c: dict[str, Any]) -> None:
            if len(out) >= lim:
                return
            try:
                lat_f = float(c["lat"])
                lon_f = float(c["lon"])
            except Exception:
                return
            k = (round(lat_f, 4), round(lon_f, 4))
            if k in seen_coords:
                return
            seen_coords.add(k)
            out.append({
                "place_name": str(c.get("place_name") or q),
                "address_label": str(c.get("address_label") or c.get("place_name") or q),
                "lat": lat_f,
                "lon": lon_f,
                "source": str(c.get("source") or "builtin_offline"),
            })

        # 1) Built-in 18 landmarks first
        for lm in match_offline_landmarks(q):
            add_cand(landmark_to_candidate(lm))

        # 2) Cached geocodes next
        if len(out) < lim:
            try:
                like = f"%{q.lower()}%"
                with self.store._lock:
                    rows = self.store._connect().execute(
                        "SELECT * FROM world_geocache WHERE LOWER(query_key) LIKE ? OR LOWER(place_name) LIKE ? ORDER BY cached_at DESC LIMIT 20",
                        (like, like),
                    ).fetchall()
                for row in rows:
                    if len(out) >= lim:
                        break
                    d = dict(row)
                    raw_list = self._loads_json(d.get("raw_json"), [])
                    items_added = 0
                    if isinstance(raw_list, list):
                        for it in raw_list:
                            if not isinstance(it, dict):
                                continue
                            before_n = len(out)
                            add_cand({
                                "place_name": str(it.get("place_name") or d.get("place_name") or q),
                                "address_label": str(it.get("address_label") or d.get("address_label") or q),
                                "lat": it.get("lat", d.get("lat")),
                                "lon": it.get("lon", d.get("lon")),
                                "source": "cache",
                            })
                            if len(out) > before_n:
                                items_added += 1
                            if len(out) >= lim:
                                break
                    if items_added == 0:
                        add_cand({
                            "place_name": str(d.get("place_name") or q),
                            "address_label": str(d.get("address_label") or q),
                            "lat": d.get("lat"),
                            "lon": d.get("lon"),
                            "source": "cache",
                        })
            except Exception:
                pass

        # 3) Live Nominatim top-up (never raises on network errors/timeouts)
        if len(out) < lim:
            try:
                live = self.provider.geocode(q, limit=max(lim, 5))
                if isinstance(live, list):
                    for r in live:
                        if len(out) >= lim:
                            break
                        if isinstance(r, dict):
                            add_cand({
                                "place_name": str(r.get("place_name") or q),
                                "address_label": str(r.get("address_label") or r.get("place_name") or q),
                                "lat": r.get("lat"),
                                "lon": r.get("lon"),
                                "source": "nominatim",
                            })
            except Exception:
                pass

        return out

    def get_active_trip(self) -> dict | None:
        with self.store._lock:
            r = self.store._connect().execute(
                "SELECT * FROM world_trips WHERE status='active' ORDER BY started_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return self._trip_row_to_dict(r) if r is not None else None

    def get_travel_snapshot(self, limit: int = 20) -> dict:
        try:
            lim = max(0, min(200, int(limit)))
        except Exception:
            lim = 20
        active = self.get_active_trip()
        with self.store._lock:
            conn = self.store._connect()
            if lim > 0:
                rows = conn.execute(
                    "SELECT * FROM world_trips ORDER BY started_at DESC, rowid DESC LIMIT ?", (lim,)
                ).fetchall()
            else:
                rows = []
            nrows = conn.execute(
                "SELECT * FROM world_travel_notes ORDER BY ts DESC, rowid DESC LIMIT 50"
            ).fetchall()
        return {
            "active_trip": active,
            "recent_trips": [self._trip_row_to_dict(r) for r in rows],
            "travel_notes": [dict(r) for r in nrows],
            "journal_dir": str(self.journal_dir()),
        }

    # ------------------------------------------------------------------
    # Portal real scene description (used by WorldEngine.describe_current_place)
    # ------------------------------------------------------------------

    def describe_real_place(self, st: dict[str, Any], now_ts: float) -> str:
        trip = self._current_trip_for_state(st, active_only=True) or self._current_trip_for_state(st, active_only=False)
        if trip is None:
            return (
                f"你此刻位于次元门后的真实地理场景（{st.get('location_name') or '未知地点'}），但本地旅行档案暂时缺失。"
                "可以用 portal_travel 重新校准目的地坐标，或用 world_explore(action='return_home') 回海畔阁楼。"
            )
        dest_name = str(trip["destination_name"])
        addr = str(trip.get("address_label") or dest_name)
        loc_name = str(st.get("location_name") or dest_name)
        pois = trip.get("pois_json") if isinstance(trip.get("pois_json"), list) else []
        pois = [p for p in pois if isinstance(p, dict)]
        cur_pid = str(trip.get("current_poi_id") or "")
        cur_poi = next((p for p in pois if str(p.get("poi_id")) == cur_pid), pois[0] if pois else None)
        poi_line = f"当前驻足点：{cur_poi['name']}（{POI_KIND_LABELS.get(str(cur_poi.get('kind') or ''), '特色街区')}）" if cur_poi else f"当前所在位置：{loc_name}"

        w = self._weather_of_trip(trip, st)
        try:
            temp_c = float(w.get("temp_c", 20.0))
        except Exception:
            temp_c = 20.0
        temp_int = int(round(temp_c))
        temp_disp = f"零下 {abs(temp_int)}°C（{int(round(temp_c))}°C）" if temp_c < 0 else f"{temp_c:g}°C"
        w_label = str(w.get("weather_label") or "微风拂面")
        feel = self._temp_feel_zh(temp_c)
        weather_line = f"当地天气：{w_label}，气温 {temp_disp}，体感{feel}（这是真实地理目的地天气，与星海湾家里的天气互不影响）。"

        cult = trip.get("cultural_json") if isinstance(trip.get("cultural_json"), dict) else {}
        summary = str(cult.get("summary") or "").strip()
        cult_line = f"人文导览：{summary[:120]}" + ("……" if len(summary) > 120 else "") if summary else f"地址信息：{addr}（沿真实街区慢慢看也能发现当地风物）。"

        poi_names = "、".join(f"{i + 1}.{p['name']}" for i, p in enumerate(pois[:6]))
        poi_line_all = f"周边真实 POI（可填序号或名称去 go_poi）：{poi_names or '暂无周边列表'}"

        tid = str(trip["trip_id"])
        with self.store._lock:
            conn = self.store._connect()
            food_rows = conn.execute(
                "SELECT summary, location_name, ts FROM world_travel_notes WHERE trip_id=? AND kind='food' ORDER BY ts DESC, rowid DESC LIMIT 5",
                (tid,),
            ).fetchall()
            souv_rows = conn.execute(
                "SELECT summary, location_name, ts FROM world_travel_notes WHERE trip_id=? AND kind='souvenir' ORDER BY ts DESC, rowid DESC LIMIT 5",
                (tid,),
            ).fetchall()
        food_zh = "；".join(str(r["summary"] or "") for r in food_rows) if food_rows else "这趟还没尝当地小吃"
        souv_zh = "；".join(str(r["summary"] or "") for r in souv_rows) if souv_rows else "这趟还没挑纪念品"
        harvest_line = f"本次旅途已尝美食：{food_zh}\n本次旅途已买纪念品：{souv_zh}"

        actions_line = (
            "可用动作提示：go_poi(poi_name 填序号或 POI 名) 去周边逛点 / sightsee 看眼前风景见闻 / "
            "try_local_food(food_choice) 尝地方特色小吃 / buy_souvenir 买旅行纪念品 / "
            "write_note(写你的手记，用自己的第一人称写旅途心情) / world_explore(action='return_home') 或 go_to('home') 回家。"
        )
        return (
            f"你正在真实地理世界旅行：{dest_name}（{addr}）。\n"
            f"当前所在位置：{loc_name}\n"
            f"{poi_line}\n"
            f"{weather_line}\n"
            f"{cult_line}\n"
            f"{poi_line_all}\n"
            f"{harvest_line}\n"
            f"{actions_line}"
        )

"""Starry Bay P2 pure data & pure helpers (zero I/O, zero LLM, zero network).

Shared by `WorldEngine` and the local NPC dialogue engine:
- Crop table (5 crops) and per-shop stock seed specifications (6 shops)
- Gather pools (day / night-rare) and fishing outcome tables
- Map coordinates, compass helpers and deterministic NPC location schedules
- Deterministic daily brief builder and local world event template library (18)
- Deterministic sell-price estimation with daily demand interest multiplier
"""
from __future__ import annotations

import math
import random
from datetime import datetime
from typing import Any

# ---------------------------------------------------------------------------
# Crops & farming
# ---------------------------------------------------------------------------

CROPS: list[dict[str, Any]] = [
    {
        "crop_key": "cabbage",
        "name": "小白菜",
        "seed_sku": "seed_cabbage",
        "seed_name": "小白菜种子",
        "grow_hours": 3.0,
        "yield_count": 4,
        "seed_price": 8,
        "harvest_item_def_id": "ihh:napa_cabbage",
        "harvest_name": "小白菜",
        "aliases": ["小白菜", "青菜", "白菜", "小白菜苗", "cabbage"],
        "base_price": 4,
        "tags": ["蔬菜", "青菜", "叶菜"],
    },
    {
        "crop_key": "mint",
        "name": "薄荷",
        "seed_sku": "seed_mint",
        "seed_name": "薄荷种子",
        "grow_hours": 4.0,
        "yield_count": 4,
        "seed_price": 12,
        "harvest_item_def_id": "ihh:mint",
        "harvest_name": "薄荷叶",
        "aliases": ["薄荷", "薄荷叶", "薄荷苗", "mint"],
        "base_price": 6,
        "tags": ["香草", "薄荷", "茶饮"],
    },
    {
        "crop_key": "tomato",
        "name": "番茄",
        "seed_sku": "seed_tomato",
        "seed_name": "番茄苗种子",
        "grow_hours": 7.0,
        "yield_count": 5,
        "seed_price": 15,
        "harvest_item_def_id": "ihh:tomato",
        "harvest_name": "番茄",
        "aliases": ["番茄", "西红柿", "番茄苗", "番茄种子", "tomato"],
        "base_price": 5,
        "tags": ["蔬菜", "番茄", "酸甜"],
    },
    {
        "crop_key": "strawberry",
        "name": "草莓",
        "seed_sku": "seed_strawberry",
        "seed_name": "草莓苗种子",
        "grow_hours": 10.0,
        "yield_count": 4,
        "seed_price": 18,
        "harvest_item_def_id": "ihh:strawberry",
        "harvest_name": "草莓",
        "aliases": ["草莓", "草莓苗", "草莓种子", "strawberry"],
        "base_price": 9,
        "tags": ["水果", "草莓", "甜"],
    },
    {
        "crop_key": "sunflower",
        "name": "向日葵",
        "seed_sku": "seed_sunflower",
        "seed_name": "向日葵种子",
        "grow_hours": 8.0,
        "yield_count": 3,
        "seed_price": 14,
        "harvest_item_def_id": "",
        "harvest_name": "向日葵花束",
        "aliases": ["向日葵", "葵花", "太阳花", "向日葵苗", "sunflower"],
        "base_price": 18,
        "tags": ["花", "向日葵", "摆件"],
    },
]

CROP_MAP: dict[str, dict[str, Any]] = {c["crop_key"]: c for c in CROPS}


def resolve_crop_ref(text: str) -> dict[str, Any] | None:
    """Resolve crop_key / SKU / Chinese seed or crop name to a crop dict (pure)."""
    s = str(text or "").strip().lower()
    if not s:
        return None
    if s in CROP_MAP:
        return CROP_MAP[s]
    for c in CROPS:
        if s == c["seed_sku"].lower() or s == c["seed_name"].lower():
            return c
    # Longest alias first to prefer precise matches
    pairs: list[tuple[str, dict[str, Any]]] = []
    for c in CROPS:
        for al in [c["name"], c["harvest_name"], c["seed_name"], *c["aliases"]]:
            if str(al).strip():
                pairs.append((str(al).lower(), c))
    pairs.sort(key=lambda x: -len(x[0]))
    for alias, c in pairs:
        if s == alias or alias in s:
            return c
    return None


def plot_stage_for_ratio(p: float) -> str:
    if p >= 1.0:
        return "ripe"
    if p >= 0.55:
        return "grow"
    if p >= 0.2:
        return "sprout"
    return "seed"


# ---------------------------------------------------------------------------
# Shop shelf seed specifications
# ---------------------------------------------------------------------------

DAILY_UTILITY_ITEMS: list[tuple[str, str, int]] = [
    ("umbrella", "折叠雨伞", 45),
    ("thermos_cup", "保温杯", 55),
    ("hand_warmer", "暖手宝", 28),
    ("flashlight", "手电筒", 50),
    ("fishing_rod", "鱼竿", 75),
    ("picnic_mat", "野餐垫", 40),
    ("steam_eye_mask", "蒸汽眼罩", 12),
    ("cooling_balm", "外用清凉油", 16),
    ("cleaning_cloth", "清洁抹布", 10),
    ("sunscreen", "防晒霜", 25),
]

GROCERY_ITEMS: list[tuple[str, str, int]] = [
    ("ihh:egg", "土鸡蛋", 8),
    ("ihh:milk", "鲜牛奶", 12),
    ("ihh:apple", "红富士苹果", 12),
    ("ihh:seas_butter", "发酵黄油", 22),
    ("ihh:seas_sugar", "白砂糖", 10),
    ("ihh:brown_sugar", "红糖", 12),
    ("ihh:lemon_fruit", "黄柠檬", 10),
    ("ihh:coffee_beans", "咖啡豆", 24),
    ("ihh:black_tea_leaves", "祁门红茶叶", 22),
    ("ihh:strawberry", "丹东草莓", 16),
    ("ihh:tomato", "新鲜番茄", 9),
    ("ihh:napa_cabbage", "小白菜", 7),
]

PRODUCE_BASE_PRICE_BY_DEF: dict[str, int] = {
    "ihh:napa_cabbage": 4,
    "ihh:mint": 6,
    "ihh:tomato": 5,
    "ihh:strawberry": 9,
    "ihh:shiitake": 7,
    "ihh:egg": 4,
    "ihh:milk": 6,
    "ihh:apple": 6,
    "ihh:seas_butter": 11,
    "ihh:seas_sugar": 5,
    "ihh:brown_sugar": 6,
    "ihh:lemon_fruit": 5,
    "ihh:coffee_beans": 12,
    "ihh:black_tea_leaves": 11,
    "ihh:sea_bass": 16,
    "ihh:cod": 8,
    "ihh:hot_cocoa_milk_drink": 14,
}

CURIO_CATALOG_ITEMS: list[tuple[str, str, int, str]] = [
    ("curio_shell_chime", "贝壳风铃小挂件", 28, "把白贝壳串在细麻绳上，海风一吹就叮叮当当地响。"),
    ("curio_seaglass_bookmark", "旧海玻璃书签", 18, "被海水磨圆了棱角的蓝绿色海玻璃，阳光底下像一小块凝固的海。"),
    ("curio_clay_cat", "陶土小猫摆件", 35, "手捏的粗陶小猫，眯着眼睛蹲在窗台上晒太阳，憨态可掬。"),
    ("curio_postcard", "手绘海湾明信片", 12, "画着月汐海滩落日与栈桥的明信片，背面空着，等着写一句话。"),
]


def shop_stock_seed_rows(shop_id: str) -> list[dict[str, Any]]:
    """Return seed rows for `world_shop_stock` (pure dicts; custom_spec is a dict here)."""
    out: list[dict[str, Any]] = []
    if shop_id == "shop_seed":
        for c in CROPS:
            out.append({
                "sku": c["seed_sku"], "item_def_id": "",
                "display_name": c["seed_name"], "unit_price": int(c["seed_price"]),
                "stock": -1, "max_stock": -1, "category": "seed",
                "custom_spec": {"kind": "seed", "crop_key": c["crop_key"]},
            })
        for key, name, price in [("watering_can", "园艺水壶", 30), ("garden_trowel", "园艺铲", 25)]:
            out.append({
                "sku": f"util_{key}", "item_def_id": "", "display_name": name,
                "unit_price": price, "stock": -1, "max_stock": -1, "category": "utility",
                "custom_spec": {"kind": "utility", "item_key": key},
            })
    elif shop_id == "shop_daily":
        for key, name, price in DAILY_UTILITY_ITEMS:
            out.append({
                "sku": f"util_{key}", "item_def_id": "", "display_name": name,
                "unit_price": price, "stock": -1, "max_stock": -1, "category": "utility",
                "custom_spec": {"kind": "utility", "item_key": key},
            })
    elif shop_id == "shop_grocery":
        for def_id, name, price in GROCERY_ITEMS:
            short_key = def_id.split(":", 1)[1]
            out.append({
                "sku": f"food_{short_key}", "item_def_id": def_id, "display_name": name,
                "unit_price": price, "stock": -1, "max_stock": -1, "category": "food",
                "custom_spec": {},
            })
    elif shop_id == "shop_teahouse":
        out.append({
            "sku": "tea_hot_cocoa", "item_def_id": "ihh:hot_cocoa_milk_drink", "display_name": "热可可牛奶",
            "unit_price": 25, "stock": -1, "max_stock": -1, "category": "drink",
            "custom_spec": {},
        })
        tea_items = [
            ("tea_osmanthus_oolong", "桂花乌龙", 22, {"hydration": 0.22, "warm_comfort": 0.2}, ["茶饮", "乌龙", "热饮"]),
            ("tea_americano", "热美式", 20, {"caffeine": 45.0, "hydration": 0.2}, ["咖啡", "热饮"]),
            ("tea_latte", "热拿铁", 28, {"caffeine": 35.0, "hydration": 0.22, "satiety": 0.05}, ["咖啡", "奶香", "热饮"]),
        ]
        for sku, name, price, phys, tags in tea_items:
            out.append({
                "sku": sku, "item_def_id": "", "display_name": name,
                "unit_price": price, "stock": -1, "max_stock": -1, "category": "drink",
                "custom_spec": {"kind": "local_food", "name": name, "category": "drink", "phys_effects": phys, "tags": tags},
            })
    elif shop_id == "shop_curio":
        out.append({
            "sku": "util_binoculars", "item_def_id": "", "display_name": "望远镜",
            "unit_price": 95, "stock": -1, "max_stock": -1, "category": "utility",
            "custom_spec": {"kind": "utility", "item_key": "binoculars"},
        })
        for sku, name, price, lore in CURIO_CATALOG_ITEMS:
            out.append({
                "sku": sku, "item_def_id": "", "display_name": name,
                "unit_price": price, "stock": -1, "max_stock": -1, "category": "curio",
                "custom_spec": {"kind": "curio", "name": name, "price": price, "lore": lore},
            })
    elif shop_id == "shop_fishery":
        out.append({
            "sku": "fish_cod", "item_def_id": "ihh:cod", "display_name": "银鳕鱼",
            "unit_price": 14, "stock": -1, "max_stock": -1, "category": "food",
            "custom_spec": {},
        })
        out.append({
            "sku": "fish_sea_bass", "item_def_id": "ihh:sea_bass", "display_name": "海鲈鱼",
            "unit_price": 28, "stock": -1, "max_stock": -1, "category": "food",
            "custom_spec": {},
        })
    return out


# ---------------------------------------------------------------------------
# Map positions, compass & NPC schedules
# ---------------------------------------------------------------------------

LOCATION_MAP_POS: dict[str, tuple[float, float]] = {
    "vil:plaza": (48.0, 52.0),
    "vil:park": (24.0, 28.0),
    "vil:beach": (30.0, 74.0),
    "vil:farm": (74.0, 26.0),
    "vil:market": (62.0, 54.0),
    "vil:teahouse": (44.0, 36.0),
    "vil:woods": (72.0, 14.0),
    "vil:pier": (76.0, 78.0),
}

LOCATION_FULL_NAMES: dict[str, str] = {
    "vil:plaza": "海湾小广场",
    "vil:park": "海风公园",
    "vil:beach": "月汐海滩",
    "vil:farm": "半山花田农场",
    "vil:market": "集市商店街",
    "vil:teahouse": "街角茶馆咖啡屋",
    "vil:woods": "后山树林与溪边",
    "vil:pier": "旧渔港栈桥",
}


def compass_between(src_lid: str, dst_lid: str) -> str:
    p0 = LOCATION_MAP_POS.get(src_lid, (48.0, 52.0))
    p1 = LOCATION_MAP_POS.get(dst_lid, (48.0, 52.0))
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    if abs(dx) < 3 and abs(dy) < 3:
        return "原地附近"
    horiz = "东" if dx > 0 else "西"
    vert = "北" if dy < 0 else "南"
    if abs(dx) >= 12 and abs(dy) >= 10:
        return f"{vert}{horiz}方向"
    if abs(dx) >= abs(dy):
        return f"{horiz}边（偏{vert}）"
    return f"{vert}边（偏{horiz}）"


def npc_location_at(npc_id: str, base_location_id: str, now_ts: float, work_hours_json: str | dict[str, Any] | None = None) -> str:
    """Deterministic small NPC location flow by local hour (consistent for reads & talk checks)."""
    import json as _json

    dt = datetime.fromtimestamp(now_ts)
    hour = dt.hour + dt.minute / 60.0
    wh: dict[str, Any] = {}
    if isinstance(work_hours_json, str) and work_hours_json.strip() not in ("", "{}"):
        try:
            v = _json.loads(work_hours_json)
            if isinstance(v, dict):
                wh = v
        except Exception:
            wh = {}
    elif isinstance(work_hours_json, dict):
        wh = work_hours_json

    # Explicit simple schedule overrides if present: {"slots": [{"start": h, "end": h, "location_id": ...}]}
    slots = wh.get("slots")
    if isinstance(slots, list):
        for sl in slots:
            if not isinstance(sl, dict):
                continue
            try:
                s, e = float(sl.get("start")), float(sl.get("end"))
                lid = str(sl.get("location_id") or "")
                if lid and (s <= hour < e if s <= e else (hour >= s or hour < e)):
                    return lid
            except Exception:
                continue

    if npc_id == "npc_haibo":
        # Morning on beach casting net, afternoon & early evening at pier
        if 13.0 <= hour < 19.0:
            return "vil:pier"
        return base_location_id or "vil:beach"
    if npc_id == "npc_laozhou":
        # Short mid-afternoon stroll to farm flower beds, rest of day in park
        if 14.2 <= hour < 14.8:
            return "vil:farm"
        return base_location_id or "vil:park"
    if npc_id == "npc_xiaoman":
        # Brief late-morning letter run through market street
        if 11.2 <= hour < 11.8:
            return "vil:market"
        return base_location_id or "vil:plaza"
    # npc_ache (daytime at plaza), shopkeepers stay at their base locations
    return base_location_id


# ---------------------------------------------------------------------------
# Gather & fishing pools (pure data)
# ---------------------------------------------------------------------------

# kind="curio" -> non-edible keepsake; kind="food" -> edible (item_def_id or local food card)
GATHER_POOLS: dict[str, list[dict[str, Any]]] = {
    "vil:park": [
        {"key": "dandelion", "name": "绒球蒲公英", "kind": "curio", "base_price": 6, "weight": 24, "tags": ["花", "野花", "植物"], "lore": "一吹就漫天飞的小白绒伞。"},
        {"key": "wildflower_bunch", "name": "公园小野花束", "kind": "curio", "base_price": 12, "weight": 18, "tags": ["花", "野花", "摆件"], "lore": "路边小野花扎成的一小把，颜色嫩嫩的。"},
        {"key": "pine_cone", "name": "松果", "kind": "curio", "base_price": 7, "weight": 20, "tags": ["植物", "干果", "手作材料"], "lore": "沉甸甸的褐色松果，鳞片张得整整齐齐。"},
        {"key": "clover_leaf", "name": "四叶草标本", "kind": "curio", "base_price": 14, "weight": 10, "tags": ["幸运", "植物", "小玩意"], "lore": "藏在三叶草堆里的一枚四叶草。"},
        {"key": "wild_berry", "name": "酸甜小野莓", "kind": "food", "base_price": 7, "satiety": 0.11, "hydration": 0.05, "weight": 22, "tags": ["野果", "水果", "酸甜"]},
        {"key": "wild_greens", "name": "鲜嫩野菜尖", "kind": "food", "base_price": 6, "satiety": 0.09, "hydration": 0.04, "weight": 16, "tags": ["野菜", "蔬菜"]},
    ],
    "vil:beach": [
        {"key": "moon_shell", "name": "月牙白贝壳", "kind": "curio", "base_price": 8, "weight": 28, "tags": ["贝壳", "海物", "收藏"], "lore": "弯弯的像一弯小月亮，边缘磨得光滑。"},
        {"key": "spiral_conch", "name": "螺旋海螺", "kind": "curio", "base_price": 10, "weight": 24, "tags": ["贝壳", "海螺", "海物"], "lore": "贴在耳边能听见呼呼的海风声。"},
        {"key": "sea_glass", "name": "海玻璃碎片", "kind": "curio", "base_price": 12, "weight": 22, "tags": ["海玻璃", "贝壳", "玻璃", "奇物"], "lore": "海浪把碎玻璃磨成了温润的磨砂宝石。"},
        {"key": "tide_starfish", "name": "干海星小摆件", "kind": "curio", "base_price": 15, "weight": 10, "tags": ["海星", "贝壳", "摆件"], "lore": "五角的海星，像一枚小海星印章。"},
        {"key": "drift_bottle_small", "name": "小漂流瓶", "kind": "curio", "base_price": 28, "weight": 6, "tags": ["漂流瓶", "贝壳", "奇物", "海物"], "lore": "瓶塞紧紧的，里面卷着一张画着小船的纸条。"},
        {"key": "beach_crab_apple", "name": "海边酸甜野果", "kind": "food", "base_price": 6, "satiety": 0.1, "hydration": 0.06, "weight": 12, "tags": ["野果", "水果"]},
    ],
    "vil:woods": [
        {"key": "shiitake", "name": "鲜香菇", "kind": "food", "item_def_id": "ihh:shiitake", "base_price": 8, "weight": 26, "tags": ["蘑菇", "食材", "山货"]},
        {"key": "wood_wild_fruit", "name": "溪边野果", "kind": "food", "base_price": 8, "satiety": 0.14, "hydration": 0.06, "weight": 24, "tags": ["野果", "水果", "山货"]},
        {"key": "wood_fern_greens", "name": "山涧野菜", "kind": "food", "base_price": 7, "satiety": 0.12, "hydration": 0.05, "weight": 20, "tags": ["野菜", "蔬菜"]},
        {"key": "pine_resin_stone", "name": "琥珀色松脂石", "kind": "curio", "base_price": 14, "weight": 16, "tags": ["松脂", "矿石", "奇物"], "lore": "阳光透过去金黄金黄的，里面像封着一小粒时光。"},
        {"key": "pretty_branch", "name": "造型小枯枝", "kind": "curio", "base_price": 5, "weight": 14, "tags": ["树枝", "手作材料", "植物"], "lore": "被溪水洗得很干净的弯树枝，适合挂小挂饰。"},
    ],
    "vil:farm": [
        {"key": "farm_wild_greens", "name": "田埂鲜野菜", "kind": "food", "base_price": 6, "satiety": 0.1, "hydration": 0.04, "weight": 28, "tags": ["野菜", "蔬菜"]},
        {"key": "farm_berry", "name": "田边小野果", "kind": "food", "base_price": 7, "satiety": 0.12, "hydration": 0.05, "weight": 24, "tags": ["野果", "水果"]},
        {"key": "farm_daisy", "name": "花田小雏菊", "kind": "curio", "base_price": 8, "weight": 24, "tags": ["花", "野花", "摆件"], "lore": "白色花瓣围着一圈金黄花心，看着就心情好。"},
        {"key": "farm_clay_pebble", "name": "花田彩石", "kind": "curio", "base_price": 6, "weight": 18, "tags": ["石头", "小玩意", "收藏"], "lore": "纹路像小山一样的小石头。"},
    ],
}

NIGHT_WOODS_RARE_POOL: list[dict[str, Any]] = [
    {"key": "glow_mushroom", "name": "荧光蘑菇", "kind": "food", "base_price": 32, "satiety": 0.12, "hydration": 0.06, "tags": ["蘑菇", "夜光", "稀罕", "食材"], "lore": "菌盖泛着淡淡的青绿色荧光，像把一小片星空摘进了手心。"},
    {"key": "glow_shell_woods", "name": "夜光贝壳", "kind": "curio", "base_price": 38, "weight": 30, "tags": ["贝壳", "夜光", "稀罕", "奇物"], "lore": "夜里会发出柔和珍珠光的溪边小贝壳，稀罕得很。"},
    {"key": "firefly_amber", "name": "流萤小琥珀瓶", "kind": "curio", "base_price": 45, "tags": ["萤火虫", "夜光", "奇物", "摆件"], "lore": "一小点萤光被封在透亮的琥珀色树脂里，微光一闪一闪。"},
]

FISH_COMMON_POOL: list[dict[str, Any]] = [
    {"item_def_id": "ihh:cod", "name": "银鳕鱼", "satiety": 0.13, "base_price": 8},
    {"item_def_id": "", "name": "小鲫鱼", "satiety": 0.11, "base_price": 8},
    {"item_def_id": "ihh:cod", "name": "小海鱼（银鳕鱼）", "satiety": 0.13, "base_price": 9},
]


# ---------------------------------------------------------------------------
# Daily brief local deterministic generator (0 LLM)
# ---------------------------------------------------------------------------

BRIEF_THEME_TEMPLATES: list[str] = [
    "{weather}的风掠过海湾，阳光在鹅卵石路上跳着细碎的舞步，今天适合出门走走。",
    "今天小镇的天气是{weather}，海风带着一点点咸味，街角面包房的烟囱早早就冒起了白烟。",
    "清晨的{weather}刚漫过屋顶，小广场上已经有了最早的一班鸽群，日子慢悠悠地展开了。",
    "海平线上云影轻轻移动，今日天气{weather}，是个适合把口袋装满贝壳和新鲜事的日子。",
    "湾里的潮水一圈圈拍上岸，伴着{weather}的天气，连时间都好像走得比往常从容了些。",
    "今日小镇{weather}，窗台上的绿植舒展开叶子，集市上的叫卖声隔着街道轻轻传来。",
    "晨雾散开后的海湾亮晶晶的，天气{weather}，邮差自行车的铃铛声从街角一路响到广场。",
    "日光透过薄云洒在海面上，今日{weather}，适合去农场的田埂上看看新冒出的嫩芽。",
    "海风卷起一点点浪沫，今天{weather}，老街茶馆的玻璃窗上又浮起了薄薄的水汽。",
    "小鸟在后山树梢上叫得正欢，今日天气{weather}，镇民们的脚步也显得轻快了许多。",
    "天光清清亮亮地铺在屋顶上，今日{weather}，好像连空气里都藏着一点小小的期待。",
    "远山轮廓在晨光里格外分明，今日{weather}，适合带上一壶热水去海边坐坐。",
    "星湾的晨钟敲过三下，天气{weather}，今天的公告栏前围了好几个看热闹的身影。",
    "微风把晾晒的帆布吹得鼓鼓的，今日{weather}，港口的老船长们都在谈论今天的潮汐。",
    "今天{weather}，阳光和云影轮流做客，小镇的猫儿也挑了块暖和的墙头打盹。",
    "清晨的花田沾着晶莹的露水，今日{weather}，泥土和青草的气息混在一起格外好闻。",
    "海湾上空掠过一群白鸥，今日{weather}，把平凡的一天也衬得有了点诗意。",
    "街角面包香混着咖啡香飘了半条街，今日{weather}，是属于小镇居民的惬意一天。",
    "天边的云像刚揉开的棉花糖，今日{weather}，微风不燥，正适合慢慢散步。",
    "今晨海湾宁静得像一面镜子，今日{weather}，连远处的栈桥木桩都透着股安稳劲儿。",
    "薄云滤过的阳光柔柔地落下来，今日{weather}，小镇的每一扇窗都亮着温暖的光。",
    "今日小镇{weather}，公告栏换了新纸，茶屋的热水壶正咕嘟咕嘟地冒着热气。",
    "{season}季的晨光漫过海湾，今日{weather}，小镇的故事像刚翻开的新书一样清新。",
    "{season}季的海湾藏着不一样的温柔，恰逢{weather}，连浪花都拍打得格外轻快。",
    "又到了{season}季，今天小镇{weather}，沿着海岸线慢慢走能捡到不少小欢喜。",
    "小镇的{season}季总有许多小惊喜，今日{weather}，去街角和公园逛逛准没错。",
]

BUY_INTEREST_OPTIONS: list[dict[str, Any]] = [
    {"tag": "homemade_sweet", "label": "今日手作点心与自制甜食热销，烘焙坊与杂货铺都在收，收购价 ×1.2", "mult": 1.2},
    {"tag": "fresh_veg", "label": "今日农场鲜蔬瓜果走俏，自种小白菜番茄草莓都抢手，收购价 ×1.2", "mult": 1.2},
    {"tag": "shell", "label": "今日贝壳与海玻璃小物走俏，海边拾来的小珍藏很受欢迎，收购价 ×1.2", "mult": 1.2},
    {"tag": "fish", "label": "今日鲜鱼渔获收购热潮，刚钓上来的鲜鱼水产都要加价，收购价 ×1.2", "mult": 1.2},
    {"tag": "curio", "label": "今日奇物与小摆件寄卖火爆，手作摆件与趣味收藏都好出手，收购价 ×1.2", "mult": 1.2},
]

LOCATION_FLAVOR_POOLS: dict[str, list[str]] = {
    "vil:plaza": [
        "广场中央的小喷泉被阳光照出一道小彩虹，鸽群踱着步子抢面包屑。",
        "公告栏前围了两三个人，有人在抄今天集市上的特价单。",
        "月汐传送门的光纹比平日柔和，像水面上一圈慢慢散开的涟漪。",
        "小满的信包塞得鼓鼓的，靠在喷泉边小歇，正跟路人比划着新到的包裹。",
        "广场边的长椅上落了几片叶子，风一吹就打着旋儿滑到石板缝边。",
        "几只白鸽落在传送门的石阶上晒太阳，歪着脑袋打量来往的行人。",
        "有人在广场角落摆了个小小的旧书摊，风翻动着书页哗啦啦响。",
        "石板路被晨露洗得干干净净，光脚踩上去凉丝丝的。",
        "广场上的风铃随着海风的节奏叮当作响，路过的孩子仰头看了好久。",
        "公告栏角落贴了一张手绘的寻猫小启事，画上的小橘猫胖乎乎的。",
        "广场东侧的桂花树落了一地细碎的金黄，踩上去有一股淡淡的甜香。",
        "今天广场格外热闹，连平日懒洋洋的流浪猫都蹲在高处看人来人往。",
        "{weather}的日子，广场喷泉溅起的水珠亮晶晶的，小满蹲在池边给鸽子撒了一把谷粒。",
        "{season}季的风穿过传送门石环，吹得公告栏上的便签纸一页页翻动起来。",
        "今日{weather}，广场上晒着几床花被子，空气里都是太阳晒过棉布暖烘烘的味道。",
        "{season}季的黄昏来得正好，广场边的路灯一盏盏亮起，暖黄光晕里飞蛾打着转。",
        "喷泉池底沉着几枚亮闪闪的小石子，趁着{weather}的好天色，有孩子趴在池沿许愿。",
        "{weather}的日子，广场边支起了几个旧书摊，风翻动着书页发出哗啦啦的轻响。",
        "{season}季的空气清冽又干净，广场石板上的落叶像铺了层软软的地毯。",
        "今天{weather}，几位老人搬出竹椅坐在广场边上晒太阳、下象棋，棋子落得啪啪响。",
        "公告栏上多了一张手写的诗抄，墨迹还没干透，被{season}季的风吹得微微卷起一角。",
        "广场角落新开了一丛{season}季的小花，嫩黄的花瓣引得蜜蜂绕来绕去不肯走。",
        "远处钟声敲过两下，{weather}的天光落在钟楼顶，广场上的鸽群忽然一齐振翅飞起。",
        "石板缝隙里钻出几棵倔强的小草，在{season}季的微风里轻轻摇晃着脑袋。",
    ],
    "vil:park": [
        "公园花坛里的月季开了好几朵，空气里浮着淡淡的甜香。",
        "老周刚修剪过的灌木丛整整齐齐，碎草叶散落在草地上像绿色的碎星。",
        "长椅边蹲着一只橘猫，眯着眼看蝴蝶在蒲公英上方飞来飞去。",
        "树荫把阳光筛成一枚枚金色小圆片，落在草地上轻轻晃动。",
        "微风穿过树叶沙沙作响，像是在哼一首很慢很慢的曲子。",
        "公园小径边的雏菊迎着风点头，引来两只翅膀半透明的小粉蝶。",
        "晨跑的人刚跑过去，留下一串轻快的脚步声和一点青草香。",
        "秋千架上落了一只小麻雀，歪着脑袋啄了啄绳子又扑棱棱飞走了。",
        "公园的凉亭里有人忘了一把竹扇，风一吹扇子轻轻摇了摇。",
        "墙头的猫伸了个长长的懒腰，翻身露出了软乎乎的肚皮。",
        "花坛边新插了小木牌，上面写着手写的植物名字，字迹工工整整。",
        "午后阳光暖洋洋的，公园每个角落都安安静静的，特别适合打个小盹。",
        "{weather}的日子，公园草坪上滚着细碎的露珠，老周提着洒水壶沿着花圃慢慢走。",
        "{season}季的公园落叶多了起来，踩上去沙沙作响，像是谁在耳边轻轻翻书。",
        "今日{weather}，长椅上的小猫把身子蜷成一个圆球，肚皮随着呼吸一起一伏。",
        "花坛里的花苞沾着水汽，{season}季特有的清香混着泥土味在鼻尖打转。",
        "今天{weather}，树枝间的光影斑驳晃动，地上像铺了一张会流动的碎花桌布。",
        "{season}季的老槐树撑起枝叶，树下的石桌棋盘上落着两枚干枯的豆荚。",
        "{weather}的日子，风掠过树梢时满园的叶子哗啦啦地响，惊起两只扑棱棱的山雀。",
        "{season}季的蒲公英白绒绒一片，风一吹，小伞兵们便打着旋儿飞向半空。",
        "今日{weather}，鹅卵石小径旁的苔藓绿得发亮，细看还顶着几粒细小的嫩芽。",
        "几位放学的少年追着纸飞机跑过草坪，笑声融进了{season}季的微风里。",
        "今日{weather}，公园深处的竹林沙沙摇曳，一只小鸟停在溪边的青竹上。",
        "{season}季的第一缕暖阳照进凉亭，亭柱上的旧漆映着光，连时光都慢了下来。",
    ],
    "vil:beach": [
        "退潮后的沙滩上留着一道道细密的波纹，几个小沙蟹匆匆忙忙地钻进洞里。",
        "海浪一遍遍把雪白的泡沫推上岸，又悄悄退回去，发出沙沙的声响。",
        "远处的海平线和天连在一起，几只海鸥贴着水面一掠而过。",
        "礁石上晒着太阳的小海螺密密麻麻，仔细看才发现它们在悄悄挪动。",
        "海风把咸味送到鼻尖，赤脚踩在温热的沙子上舒服得让人想叹气。",
        "沙滩上有人用树枝画了一颗大大的爱心，正被慢慢漫上来的潮水一点点抹平。",
        "潮间带的小水洼里映着蓝天白云，蹲下来能看清里面游动的小虾米。",
        "一条旧渔船系在浅水浮标上轻轻摇晃，船舷被海水洗得发白。",
        "今天的浪花看起来格外温柔，一层接一层地舔着脚边的细沙。",
        "海滩尽头立着一块旧木牌，被海风吹得斑斑驳驳，写着手绘的潮汐时刻。",
        "碎贝壳和细沙混在一起在阳光下闪闪发亮，随手一捡就是一小捧。",
        "海风吹乱了额前的头发，耳边只剩下海浪的声音，心里一下子变得很静。",
        "{weather}的日子，退潮后的沙滩露出大片平缓的水洼，像一面面碎掉的镜子映着天光。",
        "{season}季的海风比平日多了几分温柔，咸湿的水汽扑在脸上凉丝丝的。",
        "今日{weather}，一只小沙蟹举着钳子横着跑过沙滩，留下一串细密的小脚印。",
        "海浪把一大块浮木推到了岸边，木纹被海水泡得发白，上面还停着一只海鸥。",
        "{season}季的晚霞把海面染成了橘子汽水的颜色，浪花一层层镶着金边。",
        "今天{weather}，潮间带的礁石缝里藏着小海葵，一碰就害羞地缩成一团。",
        "{weather}的日子，沙滩上有人在捡贝壳，竹篮里已经装了小半篮奶白色的月牙贝。",
        "远处的渔船拉着低沉的汽笛慢慢回港，{season}季的海平线显得格外辽阔。",
        "潮水退下去又涨上来，{season}季的细沙被冲得平平整整，像一张铺开的宣纸。",
        "今日{weather}，海风吹动岸边的茅草哗哗作响，几只白鸥逆风悬停在半空。",
        "{weather}的好光景里，连沙滩上的鹅卵石都被晒得暖洋洋的，摸上去温温的。",
        "海滩尽头的木栈道吱呀轻响，{season}季的阳光穿过栏杆在地上画出一道道金线。",
    ],
    "vil:farm": [
        "菜畦里的泥土刚翻过，松软潮湿，散发着清甜的泥土气息。",
        "田边的篱笆上爬满了牵牛花，紫色的小喇叭对着太阳张开着。",
        "禾婶的草帽挂在农具棚的木桩上，旁边靠着两把擦干净的锄头。",
        "几只花蝴蝶在菜苗上方打转，蜜蜂在花田里嗡嗡地忙碌。",
        "山坡上的风吹过梯田，绿色叶子像波浪一样一层层起伏。",
        "灌溉的小水渠里流着清亮的水，倒映着蓝蓝的天和白云。",
        "农场门口的木牌上写着‘今日鲜苗’四个字，旁边画了个圆滚滚的番茄。",
        "阳光洒在菜畦上，刚冒头的小嫩芽顶着两片子叶，嫩得让人舍不得碰。",
        "稻草人在田中央轻轻晃着袖子，把几只馋嘴的麻雀赶得远远儿的。",
        "菜畦边放着一篮刚摘下的新鲜蔬菜，叶片上还挂着亮晶晶的水珠。",
        "远处的花田连成一片暖色，风一吹就像一块会流动的花布。",
        "农场篱笆边的野薄荷长得正旺，掐一片叶子指尖就留满了清凉香气。",
        "{weather}的日子，菜畦里的新苗顶着水珠摇头晃脑，禾婶在田埂上笑开了花。",
        "{season}季的花田开得热热闹闹，远远望去像给山坡铺了一块彩色花毯。",
        "今日{weather}，灌溉水渠里传来哗哗的流水声，几只小青蛙蹲在渠边呱呱叫。",
        "禾婶把刚拔下的萝卜堆在竹筐里，泥乎乎的萝卜缨子翠绿得喜人。",
        "{season}季的阳光斜照在草棚顶上，几串晒干的玉米挂在檐下金灿灿的。",
        "今天{weather}，菜园边的竹篱笆上停满了麻雀，一有风吹草动就轰地飞起。",
        "{weather}的日子里，泥土松软得像刚蒸好的发糕，翻开来全是清新的气息。",
        "几只大肥鹅摇摇摆摆地从田埂走过，身后的水田里映着{season}季的天空。",
        "农场堆肥角旁边长出了一丛野生的小蘑菇，圆滚滚的菌盖看着就让人欢喜。",
        "今日{weather}，山坡上的野花随风起伏，花香顺着风一直飘到农场木牌边。",
        "老旧的木制独轮车停在田头，车斗里放着半袋{season}季新收的谷物种子。",
        "{season}季的傍晚，农场炊烟袅袅升起，禾婶又开始张罗着给大家做热乎饭了。",
    ],
    "vil:market": [
        "商店街石板路被行人踩得发亮，各家铺子的招牌在风里轻轻摇晃。",
        "林姐的食材铺门口码着一筐筐新鲜蔬菜，水珠顺着菜叶往下滴。",
        "旧物寄卖行的橱窗里摆着一只铜制小八音盒，映着街对面红花布的影子。",
        "集市上飘来烤面包和香料的混合香气，勾得人肚子咕咕叫。",
        "几个镇民拎着竹篮在摊位间讨价还价，笑声一串接一串。",
        "百货小铺门口挂出一串彩色风铃，阳光照得玻璃吊坠闪闪发亮。",
        "街角支起了遮阳棚，棚下摆着几把竹椅供逛累的人歇脚。",
        "店铺的木门开合间带出一阵阵叮铃铃的门铃声，清脆好听。",
        "水果摊前的橘子堆成了小金字塔，个个油光水亮招人馋。",
        "旧物店的黑板写着今日新到的杂货，粉笔字末还画了个小笑脸。",
        "几只麻雀落在糕点铺窗台外，眼巴巴地瞅着里面金黄的点心。",
        "集市快散市的钟声响了一下，摊主们笑着互道辛苦，准备收摊。",
        "{weather}的日子，商店街各家的遮阳棚下都坐满了歇脚聊天的街坊邻居。",
        "{season}季的集市新货上市，竹筐里的鲜果亮晶晶的，看着就让人想挑两样。",
        "今日{weather}，旧物寄卖行门口挂出了一串老铜铃，风一吹叮叮咚咚响个不停。",
        "杂货铺门口的磅秤吱呀一响，林姐麻利地往袋子里又多塞了一把青菜。",
        "{season}季的暖阳斜照进商店的橱窗，货架上的瓶瓶罐罐都泛着柔光。",
        "今天{weather}，几个孩子围着卖糖人的小摊不肯走，眼睛直勾勾盯着糖兔子。",
        "{weather}的午后，集市上的叫卖声此起彼伏，热闹得像一首欢快的歌。",
        "旧物店的木桌上摆着几只刚修好的旧座钟，滴答滴答地走着各自的节奏。",
        "干货铺里飘来海米和干香菇的浓香，{season}季的香味格外勾人食欲。",
        "今日{weather}，商店街的石板路上落了几片花瓣，扫街的阿姨笑着把它们拢成一小堆。",
        "街口新贴了一张手写的求购启事，墨迹工整，写着想收一罐{season}季的蜂蜜。",
        "各家的门帘被{season}季的穿堂风吹得轻轻掀起，店里店外都是暖融融的人气。",
    ],
    "vil:teahouse": [
        "茶咖屋的玻璃窗上蒙着一层薄薄的白雾，里面暖灯把桌椅照得黄澄澄的。",
        "苏姨正在吧台后擦拭瓷杯，杯沿碰在一起发出清脆的轻响。",
        "门口的招牌黑板上用粉笔写着今日特调，旁边画了一朵小小的桂花。",
        "茶香和咖啡香混在一起从门缝里飘出来，路过的人都忍不住放慢脚步。",
        "窗边靠垫晒足了太阳，松松软软，坐上去就像陷进了云朵里。",
        "吧台上的玻璃罐里装着金黄桂花和干花，在暖灯下像一罐罐小星星。",
        "角落里放着一台老式唱片机，针尖落下，流淌出轻轻的钢琴旋律。",
        "茶壶嘴冒出的白汽袅袅上升，在灯下打着旋儿散开。",
        "门口的风铃轻轻一响，又一位客人带着一身凉风推门进来。",
        "木桌上的小花瓶里插着一枝新换的满天星，配着干净的蓝格子桌布。",
        "茶屋里的猫爬架最顶层空着，一只三花猫正蜷在靠窗的高脚凳上打呼。",
        "苏姨把刚出炉的小饼干摆进瓷盘，奶香味一下子在屋里散开。",
        "{weather}的日子，茶咖屋玻璃窗上蒙着薄薄水汽，用手抹开一小块就能看见街景。",
        "{season}季的新茶在壶里舒展叶片，琥珀色的茶汤映着窗外的天光。",
        "今日{weather}，茶屋里的暖气开得正好，推门进去就像扑进了一个温暖的怀抱。",
        "吧台边坐着两位老茶客，捧着热茶杯低声聊着{season}季的花事和渔汛。",
        "{season}季的第一缕桂花香飘进屋里，苏姨笑着说今年要做桂花糖了。",
        "今天{weather}，唱片机里放着舒缓的旧曲子，茶杯里升起一缕袅袅白汽。",
        "{weather}的午后，阳光斜斜照进茶咖屋，地板上的光影里浮着细小的尘埃。",
        "苏姨新换了一方亚麻桌布，浅米色的布面上绣着几枝小小的{season}季花草。",
        "门口的伞桶里斜靠着两把长柄伞，伞尖还在往下滴着{season}季的水珠。",
        "今日{weather}，茶屋角落的书架上多了一本翻旧了的海湾植物图鉴，任人取阅。",
        "瓷壶嘴冒出细细的白烟，在{weather}的安静午后打着旋儿慢慢散开。",
        "{season}季的黄昏来得早，茶咖屋早早亮起了暖灯，窗玻璃上映着街对面的灯火。",
    ],
    "vil:woods": [
        "后山的树叶层层叠叠，阳光只能漏下细碎的光斑，走在林子里凉丝丝的。",
        "小溪在石头间淙淙地流着，水底鹅卵石被磨得圆圆滑滑。",
        "树根旁的青苔长得厚厚的，像铺了一层深绿色的绒毯。",
        "几只松鼠抱着松果窜上树干，尾巴一抖就消失在枝叶间。",
        "林间挂着薄薄的雾气，空气湿湿润润的，满是松针和泥土的味道。",
        "倒下的枯木上长出一排排小木耳，深褐色的菌褶在微光里格外好看。",
        "鸟鸣声从林子深处传来，一声接一声，清亮得像山泉水滴在石上。",
        "溪边的野花开得星星点点，风一吹，草叶上的露珠就滚落下来。",
        "一块平坦的大青石上晒着太阳，坐上去温温的，适合看远处的云。",
        "竹林边的风一过就响起一阵沙沙声，惊起两只白羽的小鸟。",
        "落叶在脚下发出清脆的咔嚓声，偶尔能捡到纹路漂亮的树叶。",
        "越往里走光线越柔和，高大的树冠像一把把撑开的绿伞。",
        "{weather}的日子，后山林间的空气格外清新，深吸一口全是松针和泥土的香气。",
        "{season}季的溪流涨了一点水，撞在圆石头上溅起一蓬蓬亮晶晶的小水花。",
        "今日{weather}，溪边的蕨类植物舒展开卷曲的嫩叶，背面藏着星星点点的孢子。",
        "几只松鼠在树干间跳来跳去，怀里抱着{season}季新落下的饱满松果。",
        "斑驳的树影洒在林间小路上，{season}季的阳光从叶缝里漏下来像碎金子。",
        "今天{weather}，树根下的枯叶堆里露出一角圆润的木化石，纹路像小小的年轮。",
        "{weather}的日子，林子里静得能听见自己的脚步声，偶尔传来一声远远的鸟鸣。",
        "一棵倒下的老树干上长满了毛茸茸的苔藓，像给木头披上了一件绿绒袄。",
        "溪水潺潺流过浅滩，几条透明的小溪鱼在清亮的水里摆着尾巴游得飞快。",
        "今日{weather}，山风穿过密密的树冠吹下来，带着{season}季山野特有的清甜味。",
        "竹林深处有一条被人踩出来的小径，两侧笋尖破土而出，顶着褐黄的笋壳。",
        "{season}季的林边开着几簇不知名的小野花，蓝紫色的小花在绿叶间格外显眼。",
    ],
    "vil:pier": [
        "栈桥的木桩被海水泡得深色发亮，几只海鸥站在桩顶梳理羽毛。",
        "渔船随着涌浪一起一伏，船头的红灯笼在水面上投下晃动的倒影。",
        "空气里混着淡淡的鱼腥和海水咸味，老渔民正往船舱里搬冰鲜箱。",
        "栈桥木板踩上去吱呀作响，缝隙间能看见下面碧绿的海水。",
        "渔民补网用的梭子在粗麻线间穿梭，动作麻利得像变戏法。",
        "远处的灯塔安静地立在岬角上，海雾中轮廓若隐若现。",
        "几只螃蟹横着从浮桶后面溜过去，一眨眼就钻进了石缝。",
        "落日把渔港染成一片暖橘色，归港的渔船拉响了长长的汽笛。",
        "铁锚上缠着一小段旧麻绳，旁边散落着几枚光滑的鹅卵石。",
        "海风比岸上更急一些，吹得系船缆绳绷得紧紧的。",
        "水面上浮着一层碎金般的波光，让人看久了有点移不开眼。",
        "收网的渔民笑着往岸上抬鱼篓，银色的鱼尾在篓子里噼啪乱跳。",
        "{weather}的日子，栈桥下的海水碧绿清澈，能看清水下轻轻摆动的海带和小鱼群。",
        "{season}季的早潮涨得满满当当，渔船几乎与栈桥面齐平，船帮轻轻蹭着木桩。",
        "今日{weather}，海伯蹲在船头补渔网，粗大的手指穿针引线却出奇地灵巧。",
        "几只海鸥落在栈桥栏杆上排成一排，歪着头看渔民卸下一筐筐鲜亮的鱼。",
        "{season}季的晚霞染红了港湾水面，归港的渔船桅杆上亮起一盏盏暖灯。",
        "今天{weather}，栈桥木板的缝隙里长着几丛顽强的小海葵，随着浪水轻轻摇摆。",
        "咸腥的海风吹来，{weather}的天光下，晾晒的渔网像一面面巨大的灰纱帐。",
        "系船用的铁环被磨得锃亮，上面缠着一圈圈粗麻绳，记录着出海人的岁月。",
        "几只螃蟹从船舱角落横着逃出来，被渔民哈哈笑着一把抓回了鱼篓。",
        "今日{weather}，远处的灯塔闪了一下，白茫茫的航标灯柱静静立在海天之间。",
        "{season}季的海水泛着深沉的蓝绿色，涌浪拍着木桩发出扑通扑通的闷响。",
        "渔民们坐在码头边分刚捞上来的海虾，活蹦乱跳的虾壳在{weather}的天光下透亮发光。",
    ],
}

NPC_NOTE_POOLS: dict[str, list[str]] = {
    "npc_laozhou": [
        "老周今天心情不错，一边给月季剪枝一边哼着不成调的小曲。",
        "老周念叨着中午的太阳太晒，把几盆喜阴的兰草挪到了廊下。",
        "老周口袋里揣着一小包炒瓜子，说是修剪完树篱坐下来慢慢嗑。",
        "老周今天在给花苗换盆，手指甲缝里沾了泥土也浑不在意。",
        "老周看见喜鹊落在枝头，乐呵呵地说今天肯定有好事发生。",
        "老周翻出了一本旧园艺手册，坐在长椅上看得入了神。",
        "老周念叨着今年冬天要提早给月季裹草绳，嘴里一边嘟囔一边比划绳子的长短。",
        "老周发现花坛角落的紫苏冒了新芽，蹲在那儿看了半天，连有人叫他都差点没听见。",
        "老周把养在窗台的几盆兰草挨个转了半圈朝向，说这样每片叶子都能晒到匀匀的日头。",
        "老周对着新开的小雏菊直点头，念叨着花草跟人一样，得顺着性子慢慢养才精神。",
    ],
    "npc_heshen": [
        "禾婶上午在菜地忙活得风风火火，围裙兜里装满了刚摘的豆角。",
        "禾婶大嗓门地吆喝邻居来尝新摘的黄瓜，爽朗的笑声传出半里地。",
        "禾婶今天跟种子袋上的标签较劲，非要把每一包都摆得整整齐齐。",
        "禾婶刚煮了一大锅玉米糊糊，正招呼田里的人歇口气喝点热的。",
        "禾婶盘算着下午把后坡那块地翻一翻，干劲十足。",
        "禾婶今天戴上了一副新的帆布手套，干起活来格外顺手。",
        "禾婶逢人就夸刚冒出来的菜苗齐整壮实，说照这长势再过几天就能掐嫩叶下面条了。",
        "禾婶拎着一筐刚摘的青菜挨摊送人，大嗓门隔着半条田埂都能听见她的笑声。",
        "禾婶嫌菜畦边的草长得比苗还快，蹲在地头利索地薅了一中午草也不觉得累。",
        "禾婶翻着种子袋盘算哪几畦该轮作了，说土地跟人一样也得换换口味歇口气。",
    ],
    "npc_linjie": [
        "林姐一早把最新鲜的草莓摆在了最显眼的竹筐里，红彤彤的特别招人。",
        "林姐拿着小算盘噼里啪啦地算账，嘴角挂着志在必得的小微笑。",
        "林姐今天跟批发商讨了趟好价钱，正琢磨着给熟客留点实惠。",
        "林姐用湿布把货架擦得一尘不染，连标签都摆成了一条直线。",
        "林姐正跟隔壁水果摊主打趣，说自己店里的鸡蛋个个新鲜顶好。",
        "林姐留了半盘刚出炉的小饼干在柜台后头，说是招待帮忙的熟客。",
        "林姐翻着进货单子盘算新货，琢磨着再进一批酥脆的小饼干和甜滋滋的果脯试试看。",
        "林姐听说邻镇新到了一批手工果酱，正拿笔记在账本上准备下次进货时捎几瓶。",
        "林姐把刚到的新货摆在门口最打眼的位置，还特意系了一条红绸带招徕顾客。",
        "林姐悄悄给常来买东西的老主顾留了两包最好的干货，笑着说好货得先想着熟人。",
    ],
    "npc_jiuwu": [
        "旧物先生今天戴着老花镜，正拿软布细细擦拭一只旧铜怀表。",
        "旧物先生面前摊着一本线装旧书，翻一页就停下来沉吟半晌。",
        "旧物先生今天收了一只古怪的木头匣子，宝贝得不得了，谁来也不轻易卖。",
        "旧物先生泡了一壶酽茶，坐在竹椅上跟进店的人讲几十年前的海贸故事。",
        "旧物先生把店里的贝壳摆件重新排了一遍，按大小像列队的士兵。",
        "旧物先生今天兴致高，给每件小摆件都写了一张小纸条讲它的来历。",
        "旧物先生戴着老花镜擦一把旧铜壶，擦得壶身锃亮发光，嘴里还念叨着铜器的包浆。",
        "旧物先生正用细毛刷清理一座旧座钟的齿轮缝，动作轻得像怕惊扰了睡着的时光。",
        "旧物先生淘到一枚刻着海浪纹的老银胸针，拿绒布垫着看了又看，舍不得马上摆出来。",
        "旧物先生把一盏旧铜壶的壶嘴擦得干干净净，说老物件只要有人疼惜就还能用很多年。",
    ],
    "npc_haibo": [
        "海伯天不亮就出海转了一圈，回来嗓门比轮船汽笛还亮。",
        "海伯正坐在码头边抽着旱烟袋，眯眼望着海平线判断风向。",
        "海伯今天一网捞了不少银亮的海鱼，笑得脸上的皱纹都舒展开了。",
        "海伯把渔网摊在礁石上晾晒，嘴里哼着古老的水手号子。",
        "海伯跟几个后生吹嘘年轻时的风暴经历，讲得眉飞色舞。",
        "海伯煮了一锅鲜掉眉毛的鱼汤，香味顺着海风飘出老远。",
        "海伯蹲在岸边盯着潮水看潮汛，伸手蘸了蘸海水尝了尝咸淡，点头说今天潮水旺。",
        "海伯看了看天边云走的方向，掐着手指算潮汛时辰，说傍晚那阵潮水准能满上来。",
        "海伯把记潮汛的旧铅笔头别在耳朵后头，乐呵呵地给后生讲涨潮和落潮的讲究。",
        "海伯瞧见远处海面白浪翻花，说那是鱼群在赶小鱼，明早出海下网准有不错的收成。",
    ],
    "npc_suyi": [
        "苏姨今天把茶屋的玻璃擦得透亮，连窗台的绿萝都擦了擦叶子。",
        "苏姨试了一款新拼配的果茶，正温柔地请大家提提意见。",
        "苏姨记得常来客人爱喝的甜度，杯杯都调得恰到好处。",
        "苏姨在收银台旁摆了一小束刚剪下的满天星，说看着就温柔。",
        "苏姨下午烤了一炉杏仁小饼，满屋子都是甜甜的奶香气。",
        "苏姨一边收拾茶盘一边轻声哼唱，神情恬静又专注。",
        "苏姨用小火慢慢煮一壶新茶，茶香刚飘出来她就先给熟客倒上了一小杯尝尝鲜。",
        "苏姨试着把干桂花加进红茶里一起煮，满屋子都是甜丝丝的香气，她笑得眉眼弯弯。",
        "苏姨煮新茶时特意守着炉火看汤色，说水滚得太急反而糟蹋了茶叶的清香味儿。",
        "苏姨把煮好的新茶分装进小瓷壶保温，轻声叮嘱伙计别烫着来喝茶的客人。",
    ],
    "npc_xiaoman": [
        "小满今天送信跑得飞快，马尾辫在脑后一甩一甩的。",
        "小满邮包里掉出来一张画着猫咪的明信片，她正小心地拍掉上面的灰。",
        "小满从隔壁镇捎回了一盒水果糖，说是要分给帮她指路的人。",
        "小满今天打听到一则新八卦，正憋得满脸通红想找人分享。",
        "小满骑自行车冲过广场斜坡，车铃按得叮叮当当响成一片。",
        "小满蹲在地上给广场的小猫喂小鱼干，嘴里念念叨叨跟猫说话。",
        "小满今天跑腿送信一口气跑了七八条街，额头冒汗也不歇脚，说答应人家的信不能晚。",
        "小满把一封贴着邮票的信小心揣在怀里，一路小跑到广场找收信的老爷爷。",
        "小满送完包裹顺路帮邻居捎回了牛奶，邮包瘪下去一半，她脚步也轻快了一倍。",
        "小满一边按车铃一边喊「借过借过」，把一封画着小星星的信准时塞进了信筒。",
    ],
    "npc_ache": [
        "阿澈今天换了块新画布，说想画下傍晚时分海平线上的那一抹粉紫色。",
        "阿澈坐在传送门旁画画，颜料盒摊了一地也毫不在意。",
        "阿澈刚收到远方朋友寄来的画册，宝贝地抱在怀里翻了一上午。",
        "阿澈一边画画一边跟路人聊大海另一边的城市，眼睛亮晶晶的。",
        "阿澈把掉在画纸上的花瓣夹进了速写本，说这样春天就留住了。",
        "阿澈今天画了一只路过的邮差小肥猫，画得惟妙惟肖。",
        "阿澈坐在广场石阶上构思远方画稿，铅笔在纸上轻轻勾出一座雪山和一片海。",
        "阿澈翻着朋友寄来的远方画册发呆，说想把那边没见过的高山草原都画进稿子里。",
        "阿澈对着草稿纸改了好几版构图，说这次要把故乡海湾和远方的星光画在一起。",
        "阿澈用炭条勾勒着远方城市的街角轮廓，眼睛里满是对下一段旅途的期待。",
    ],
}


def _season_char_from_date(date_str: str) -> str:
    try:
        m = int(str(date_str or "").split("-")[1])
    except Exception:
        m = 1
    if 3 <= m <= 5:
        return "春"
    if 6 <= m <= 8:
        return "夏"
    if 9 <= m <= 11:
        return "秋"
    return "冬"


def build_daily_brief_local(date_str: str, weather_label: str = "", season_zh: str = "") -> tuple[str, dict[str, Any]]:
    """Pure date-seeded deterministic daily brief (never calls LLM or network)."""
    rng = random.Random(f"starry_bay_brief:{date_str}")
    w_label = str(weather_label or "微风轻拂").strip() or "微风轻拂"
    s_raw = str(season_zh or "").strip()
    season_txt = s_raw[:1] if s_raw[:1] in ("春", "夏", "秋", "冬") else _season_char_from_date(date_str)
    theme_text = str(rng.choice(BRIEF_THEME_TEMPLATES)).replace("{weather}", w_label).replace("{season}", season_txt)

    interest = dict(rng.choice(BUY_INTEREST_OPTIONS))

    # All real seed SKUs across 6 shops
    candidates: list[tuple[str, str]] = []
    for sid in ("shop_grocery", "shop_seed", "shop_daily", "shop_curio", "shop_fishery", "shop_teahouse"):
        for r in shop_stock_seed_rows(sid):
            candidates.append((sid, r["sku"]))
    chosen_pairs = rng.sample(candidates, 2)
    deals = [
        {"shop_id": sid, "sku": sku, "discount": rng.choice([0.8, 0.85])}
        for sid, sku in chosen_pairs
    ]

    location_flavors: dict[str, str] = {}
    for lid in (
        "vil:plaza", "vil:park", "vil:beach", "vil:farm",
        "vil:market", "vil:teahouse", "vil:woods", "vil:pier",
    ):
        pool = LOCATION_FLAVOR_POOLS[lid]
        tpl_f = rng.choice(pool)
        location_flavors[lid] = str(tpl_f).replace("{weather}", w_label).replace("{season}", season_txt)

    npc_notes: dict[str, str] = {}
    for nid in (
        "npc_laozhou", "npc_heshen", "npc_linjie", "npc_jiuwu",
        "npc_haibo", "npc_suyi", "npc_xiaoman", "npc_ache",
    ):
        npc_notes[nid] = rng.choice(NPC_NOTE_POOLS[nid])

    event_pool = list(LOCAL_WORLD_EVENTS)
    picked_events = rng.sample(event_pool, 3)
    story_seeds = [e["tpl_id"] for e in picked_events]

    summary: dict[str, Any] = {
        "buy_interest": interest,
        "deals": deals,
        "shop_deals": deals,
        "location_flavors": location_flavors,
        "npc_notes": npc_notes,
        "story_seeds": story_seeds,
        "season_zh": str(season_zh or season_txt),
        "weather_label": w_label,
    }
    return theme_text, summary


# ---------------------------------------------------------------------------
# Local world event templates (22 prebuilt; expire notes in _EVENT_EXPIRE_NOTES)
# ---------------------------------------------------------------------------

LOCAL_WORLD_EVENTS: list[dict[str, Any]] = [
    {
        "tpl_id": "sketchbook", "title": "遗落的速写本", "kind": "quest", "location_id": "vil:plaza",
        "narrative_md": "广场喷泉边掉着一本牛皮纸速写本，翻开来里面画满了小镇的屋檐和海鸥——像是阿澈不小心落下的。把它送回去或者在这里帮忙看管好失物吧。",
        "reward_rule": {"coins": 20, "npc_id": "npc_ache", "familiarity": 0.06, "warmth": 0.05, "items": [{"name": "手绘海湾书签", "count": 1, "kind": "curio", "base_price": 16}]},
    },
    {
        "tpl_id": "drift_bottle_letter", "title": "海滩漂流瓶来信", "kind": "flavor", "location_id": "vil:beach",
        "narrative_md": "潮水推上来一只软木塞玻璃瓶，里面卷着一张微微泛黄的信纸，写着陌生人从远方海湾寄来的祝福短句，读完让人心里暖暖的。",
        "reward_rule": {"coins": 14, "items": [{"name": "漂流的月光小瓶", "count": 1, "kind": "curio", "base_price": 22}]},
    },
    {
        "tpl_id": "heshen_help", "title": "禾婶的求助", "kind": "help", "location_id": "vil:farm",
        "narrative_md": "禾婶一个人忙着给半山坡的菜畦间苗浇水，额头全是汗珠。搭把手帮她照料一下菜地吧，她一定记着这份热心肠。",
        "reward_rule": {"coins": 18, "water_plots": True, "npc_id": "npc_heshen", "familiarity": 0.06, "items": [{"name": "草莓苗种子", "count": 1, "kind": "seed", "crop_key": "strawberry"}]},
    },
    {
        "tpl_id": "haibo_share", "title": "海伯的渔获分享", "kind": "market", "location_id": "vil:pier",
        "narrative_md": "海伯今天出海大获丰收，正站在栈桥上招呼路过的邻居分一分刚上岸的鲜鱼，顺便听他讲一段惊险的海上见闻。",
        "reward_rule": {"coins": 15, "items": [{"item_def_id": "ihh:cod", "name": "银鳕鱼", "count": 1, "kind": "food"}]},
    },
    {
        "tpl_id": "market_craft_stage", "title": "集市手作小擂台", "kind": "market", "location_id": "vil:market",
        "narrative_md": "小满在集市口搭了个热热闹闹的展示台，撺掇大家把手作点心和小玩意儿摆出来比一比，围观的人越多奖金越丰厚！",
        "reward_rule": {"coins": 55},
    },
    {
        "tpl_id": "mushroom_ring", "title": "雨后蘑菇圈", "kind": "flavor", "location_id": "vil:woods",
        "narrative_md": "后山潮湿的腐叶土上冒出了一圈圆滚滚的新鲜菌菇，还有几朵肥厚的香菇躲在树根背阴处，正好采回去做菜。",
        "reward_rule": {"coins": 12, "items": [{"item_def_id": "ihh:shiitake", "name": "鲜香菇", "count": 2, "kind": "food"}]},
    },
    {
        "tpl_id": "firefly_grove", "title": "林间流萤奇遇", "kind": "flavor", "location_id": "vil:woods",
        "narrative_md": "后山溪边的草丛深处闪烁着点点微光，像是星星不小心落进了树叶之间。你屏住呼吸静静看了许久，把这份温柔的景象收进了心里。",
        "reward_rule": {"coins": 22, "items": [{"name": "流萤微光琥珀瓶", "count": 1, "kind": "curio", "base_price": 30}]},
    },
    {
        "tpl_id": "post_office_parcel", "title": "邮局包裹到站", "kind": "quest", "location_id": "vil:plaza",
        "narrative_md": "小满背着鼓鼓囊囊的邮包喊住你：「有你的远方小样包裹！」原来是海岛另一头的朋友寄来的新鲜水果和一小包心意。",
        "reward_rule": {"coins": 15, "items": [{"item_def_id": "ihh:apple", "name": "红富士苹果", "count": 2, "kind": "food"}]},
    },
    {
        "tpl_id": "suyi_new_blend", "title": "苏姨的新茶试饮会", "kind": "flavor", "location_id": "vil:teahouse",
        "narrative_md": "苏姨茶咖屋的小黑板写着「今日试饮小会」——苏姨新调了一款热可可与桂花香气交融的暖饮，请路过的朋友进来尝尝味道。",
        "reward_rule": {"coins": 14, "npc_id": "npc_suyi", "familiarity": 0.05, "items": [{"item_def_id": "ihh:hot_cocoa_milk_drink", "name": "热可可牛奶", "count": 1, "kind": "drink"}]},
    },
    {
        "tpl_id": "linjie_stock_tidy", "title": "林姐理货小帮手", "kind": "help", "location_id": "vil:market",
        "narrative_md": "林姐刚到了两大车食材杂货，正愁没人搭把手搬到货架上。你帮她把箱子码得整整齐齐，她爽快地塞给你一份辛苦费。",
        "reward_rule": {"coins": 38, "npc_id": "npc_linjie", "familiarity": 0.05},
    },
    {
        "tpl_id": "laozhou_pruning", "title": "老周的剪枝茶歇", "kind": "flavor", "location_id": "vil:park",
        "narrative_md": "老周刚修剪完一排薄荷绿篱，清清凉凉的薄荷香飘了一路。他笑呵呵地招呼你坐下喝口花茶，还包了几枝新鲜薄荷叶给你。",
        "reward_rule": {"coins": 14, "npc_id": "npc_laozhou", "familiarity": 0.05, "items": [{"item_def_id": "ihh:mint", "name": "薄荷叶", "count": 2, "kind": "food"}]},
    },
    {
        "tpl_id": "cat_on_wall", "title": "墙头猫咪晒太阳", "kind": "flavor", "location_id": "vil:park",
        "narrative_md": "公园矮墙上趴着一只胖橘猫，晒得浑身暖洋洋。你蹲下来挠了挠它的下巴，它舒服得呼噜噜响，还在你袖口蹭了一枚小梅花爪印。",
        "reward_rule": {"coins": 12},
    },
    {
        "tpl_id": "seaglass_tide", "title": "退潮后的海玻璃滩", "kind": "flavor", "location_id": "vil:beach",
        "narrative_md": "今天退潮退得格外远，沙滩露出了平日里藏在水下的碎石带，里面混着好些被海浪磨得温润透亮的彩色海玻璃。",
        "reward_rule": {"coins": 16, "items": [{"name": "彩色海玻璃", "count": 1, "kind": "curio", "base_price": 14}]},
    },
    {
        "tpl_id": "sunset_sketch", "title": "海湾落日共赏时刻", "kind": "flavor", "location_id": "",
        "narrative_md": "整个星湾小镇都被一层温柔的金粉色晚霞笼罩了——不管此刻你在哪里，抬头就能看见这场盛大的海湾日落，路边的人们都不约而同停下了脚步。",
        "reward_rule": {"coins": 25, "items": [{"name": "落日色明信片", "count": 1, "kind": "curio", "base_price": 15}]},
    },
    {
        "tpl_id": "teahouse_window_song", "title": "茶咖屋窗边的老唱片", "kind": "flavor", "location_id": "vil:teahouse",
        "narrative_md": "茶咖屋的老唱机里放起了一张几十年前的老唱片，旋律慵懒又温柔，连外面的风都好像跟着慢了下来。苏姨笑着多给你倒了一杯热饮。",
        "reward_rule": {"coins": 18},
    },
    {
        "tpl_id": "pier_morning_lantern", "title": "渔港清晨的灯影", "kind": "flavor", "location_id": "vil:pier",
        "narrative_md": "早潮时分渔船排着队回港，船头挂的灯影在粼粼水面上连成一串。帮忙收缆绳的邻居分给你一条活蹦乱跳的大鲈鱼。",
        "reward_rule": {"coins": 24, "items": [{"item_def_id": "ihh:sea_bass", "name": "海鲈鱼", "count": 1, "kind": "food"}]},
    },
    {
        "tpl_id": "farm_bumper_blossom", "title": "花田里的早开花朵", "kind": "flavor", "location_id": "vil:farm",
        "narrative_md": "花田角落的向日葵比往年开得早了一些，金灿灿的花盘迎着太阳昂着头。花农摘了几支包成小花束送给你带回家。",
        "reward_rule": {"coins": 16, "items": [{"name": "向日葵花束", "count": 1, "kind": "curio", "base_price": 20}]},
    },
    {
        "tpl_id": "town_flea_market", "title": "广场旧物交换小市集", "kind": "market", "location_id": "vil:plaza",
        "narrative_md": "广场一角临时支起了几顶彩色小帐篷，镇民们把家里闲置的小玩意儿拿出来以物易物、聊聊天，热闹得像过节一样。",
        "reward_rule": {"coins": 35, "items": [{"name": "旧市集小铜铃", "count": 1, "kind": "curio", "base_price": 18}]},
    },
    {
        "tpl_id": "tea_leaf_rush", "title": "苏姨新茶原料小帮手", "kind": "help", "location_id": "vil:teahouse",
        "narrative_md": "茶咖屋新进了一箱茶叶和香草原料要分拣装罐，苏姨一个人忙不过来，笑着招呼路过的你进来搭把手，顺手泡一壶热茶犒劳大家。",
        "reward_rule": {"coins": 24, "npc_id": "npc_suyi", "familiarity": 0.05, "items": [{"item_def_id": "ihh:black_tea_leaves", "name": "祁门红茶叶", "count": 1, "kind": "food"}]},
        "expire_note": "那箱茶叶原料都分装进了干净的茶罐，茶咖屋柜台上飘出一整天醇厚的红茶香气。",
    },
    {
        "tpl_id": "beach_sandcastle", "title": "海滩沙堡创意小赛", "kind": "flavor", "location_id": "vil:beach",
        "narrative_md": "几个镇民在月汐海滩堆起了造型各异的沙堡，还插上了捡来的贝壳当小旗子，招呼你也来堆一座属于自己的海湾小城堡。",
        "reward_rule": {"coins": 20, "items": [{"name": "贝壳小奖章", "count": 1, "kind": "curio", "base_price": 15}]},
        "expire_note": "潮水慢慢漫上了沙滩，那些歪歪扭扭的沙堡悄悄融进了海浪里，只剩贝壳小旗被收进了口袋。",
    },
    {
        "tpl_id": "pier_net_mend", "title": "渔港补网小帮手", "kind": "help", "location_id": "vil:pier",
        "narrative_md": "昨夜的渔网被礁石刮破了好几个口子，海伯正坐在栈桥上穿针引线补网，嗓门洪亮地招呼你过去帮忙递梭子和线团。",
        "reward_rule": {"coins": 32, "npc_id": "npc_haibo", "familiarity": 0.05},
        "expire_note": "破了的渔网都补好了晾在船舷上，海伯满意地拍拍网面，说下次出海准能再满满地捞上一船。",
    },
    {
        "tpl_id": "woods_stream_gems", "title": "后山溪边彩石滩", "kind": "flavor", "location_id": "vil:woods",
        "narrative_md": "后山溪流昨夜冲下来一片浅浅的彩石滩，阳光一照，水底的鹅卵石像一颗颗裹着花纹的糖果，正等你来挑几颗好看的。",
        "reward_rule": {"coins": 16, "items": [{"name": "溪水润彩石", "count": 2, "kind": "curio", "base_price": 14}]},
        "expire_note": "溪水依旧哗哗地淌过那片彩石滩，好看的石头被水流磨得愈发圆润，静静等着下一位有缘人。",
    },
]

_EVENT_EXPIRE_NOTES: dict[str, str] = {
    "sketchbook": "那本遗落的牛皮纸速写本后来被路过的园丁交到了广场失物招领处，阿澈领回时宝贝地抱在怀里，还画了一只小猫道谢。",
    "drift_bottle_letter": "漂流瓶里的远方来信被大家传阅了一遍，后来连同几枚贝壳又被轻轻放回海里，继续替陌生人去远方漂流了。",
    "heshen_help": "半山坡的菜畦终于浇完了最后一遍水，禾婶擦着汗在田埂上摆了壶凉茶水，逢人就夸今天帮工的人手脚勤快。",
    "haibo_share": "栈桥上的鲜鱼没多久就分完了，海伯把最后两条鱼装进木桶留给值夜的船员，哼着号子收起渔网回了家。",
    "market_craft_stage": "手作小擂台评选出了最受欢迎的几样点心和小摆件，散场时围观的人还意犹未尽地争论哪家的手艺更巧。",
    "mushroom_ring": "那圈冒头的新鲜菌子被采得七七八八，剩下的几朵小菇留在腐叶土里，继续晒着后山温暖的太阳。",
    "firefly_grove": "夜风一吹，溪边草丛里的点点萤光慢慢散进了更深的树林，像一场安安静静做完的美梦。",
    "post_office_parcel": "小满的邮包终于卸空了最后一格，那个远道而来的包裹也找到了主人，广场上只留下邮差自行车清脆的铃铛声。",
    "suyi_new_blend": "试饮小会散场后，苏姨把大家提的意见一笔一画记在小本子上，黑板上新添了一行「桂花可可暖饮·下周返场」。",
    "linjie_stock_tidy": "两大车杂货都被码上了货架，林姐把纸箱叠好捆扎整齐，顺手在门口挂出了理货完毕的小木牌。",
    "laozhou_pruning": "剪下的薄荷枝叶分给了路过的街坊，老周把茶具洗净收回竹篮，绿篱在晚风里散发着清清凉凉的香气。",
    "cat_on_wall": "晒够了太阳的胖橘猫伸了个懒腰跳下矮墙，只留下墙头一块暖烘烘的凹痕和几根细软的猫毛。",
    "seaglass_tide": "潮水慢慢涨回了碎石带，没捡完的海玻璃又被海水温柔地盖了起来，静静等着下一次退潮再见。",
    "sunset_sketch": "最后一抹金粉色晚霞沉进了海平线，街边的路灯次第亮起，小镇又把这片刻的好看悄悄藏进了夜色里。",
    "teahouse_window_song": "那张老唱片转到末尾轻轻咔哒了一声，苏姨笑着换上一张新碟，窗边的人端着茶杯又续了半杯暖意。",
    "pier_morning_lantern": "早潮回港的渔船都卸完了货，船头的灯影一盏盏熄灭，港湾水面重新恢复了清晨的宁静。",
    "farm_bumper_blossom": "那几支早开的向日葵被领回了家，插在清水玻璃瓶里，花田角落的空茎旁又悄悄冒出了新芽。",
    "town_flea_market": "彩色小帐篷一顶顶收了起来，闲置的小玩意儿也都换了新主人，广场石板地上只留下几圈压过的浅印子。",
}

for _ev_tpl in LOCAL_WORLD_EVENTS:
    _tid_cur = str(_ev_tpl.get("tpl_id") or "")
    if not _ev_tpl.get("expire_note"):
        _ev_tpl["expire_note"] = _EVENT_EXPIRE_NOTES.get(_tid_cur, "")


def expire_note_for_event(title: str, event_id: str = "") -> str:
    """Pure lookup of a natural post-event ending note (non-empty fallback) for an expired event."""
    t = str(title or "").strip()
    eid = str(event_id or "").strip()
    for tpl in LOCAL_WORLD_EVENTS:
        tid = str(tpl.get("tpl_id") or "")
        if (t and str(tpl.get("title") or "") == t) or (tid and eid.endswith(f"_{tid}")):
            note = str(tpl.get("expire_note") or _EVENT_EXPIRE_NOTES.get(tid, "") or "").strip()
            if note:
                return note
    if t:
        return f"「{t}」的热潮渐渐过去，成了街坊闲聊里的一段小事。"
    return "这场小镇小热闹的热潮渐渐过去，成了街坊闲聊里的一段小事。"


# ---------------------------------------------------------------------------
# Sell-price pure estimator
# ---------------------------------------------------------------------------

_SW_FALLBACK_MAP = {
    "homemade_sweet": ("自制手作点心与甜食", ["甜", "糖", "曲奇", "饼干", "蛋糕", "糕", "点心", "果酱", "草莓", "巧克力", "可可", "布丁", "蜂蜜", "甜品"]),
    "fresh_veg": ("农场鲜蔬瓜果", ["菜", "蔬", "果", "草莓", "番茄", "西红柿", "薄荷", "白菜", "青", "瓜", "菇"]),
    "shell": ("贝壳海玻璃小物", ["贝壳", "海螺", "海玻璃", "漂流瓶", "海星", "潮"]),
    "fish": ("鲜鱼渔获", ["鱼", "鲈", "鳕", "鲫", "虾", "蟹"]),
    "curio": ("奇物与小摆件", ["摆件", "挂件", "书签", "明信片", "奇物", "收藏", "标本", "琥珀", "石头", "风铃", "陶"]),
}


def item_interest_match(tag: str, display_name: str, item_key: str, props: dict[str, Any], origin_kind: str, inedible: bool, category: str, tags: list[str]) -> bool:
    hay = " ".join([str(display_name or ""), str(item_key or ""), str(category or ""), " ".join(str(t) for t in tags)]).lower()
    if tag == "homemade_sweet":
        if origin_kind == "craft" and not inedible:
            return True
        return any(w in hay for w in _SW_FALLBACK_MAP["homemade_sweet"][1])
    if tag == "fresh_veg":
        if origin_kind == "grown" and not inedible:
            return True
        return any(w in hay for w in _SW_FALLBACK_MAP["fresh_veg"][1])
    if tag == "shell":
        if origin_kind == "gathered" and inedible:
            return True
        return any(w in hay for w in _SW_FALLBACK_MAP["shell"][1])
    if tag == "fish":
        if origin_kind == "caught" and not inedible:
            return True
        return any(w in hay for w in _SW_FALLBACK_MAP["fish"][1])
    if tag == "curio":
        if inedible and category in {"curio", "keepsake", "decor", "general"} and not props.get("is_seed"):
            return True
        return any(w in hay for w in _SW_FALLBACK_MAP["curio"][1])
    return False


def estimate_unit_sell_price(
    *,
    display_name: str,
    item_key: str,
    props: dict[str, Any],
    origin_kind: str,
    buy_interest: dict[str, Any] | None,
    item_profile: dict[str, Any] | None = None,
) -> tuple[int, str, str, bool]:
    """Pure unit buy-back price in 星贝. Returns (unit_price, reason, source_kind, is_gift_item)."""
    ip = item_profile if isinstance(item_profile, dict) else (props.get("item_profile") if isinstance(props.get("item_profile"), dict) else {})
    inedible = bool(ip.get("inedible", props.get("inedible", False)))
    category = str(ip.get("category") or props.get("category") or "").strip().lower()
    phys = ip.get("phys_effects") if isinstance(ip.get("phys_effects"), dict) else {}
    satiety = float(phys.get("satiety", 0.0) or 0.0)
    hydration = float(phys.get("hydration", 0.0) or 0.0)
    tags = [str(t) for t in (props.get("tags") or ip.get("tags") or [])]
    src_kind = str(props.get("source_kind") or origin_kind or "").strip() or str(origin_kind or "")

    is_gift = origin_kind in {"gift", "mail"}
    if is_gift:
        unit = max(2, int(props.get("buy_price") or (8 + round(satiety * 40))))
        return min(unit, 30), "朋友送的心意（默认排在最后，只在明确指定时才出售）", origin_kind, True

    # Seeds half-price return
    seed_crop = str(props.get("seed_crop") or "")
    if props.get("is_seed") or (category == "ingredient" and seed_crop):
        seed_p = CROP_MAP[seed_crop]["seed_price"] if seed_crop in CROP_MAP else int(props.get("buy_price") or 10)
        return max(1, int(seed_p // 2)), "种子铺半价回收未用完的种子", src_kind or "bought", False

    name = str(display_name or "")
    item_def_id = str(props.get("item_def_id") or (item_key if str(item_key).startswith("ihh:") else "") or "")

    if origin_kind == "bought" and props.get("buy_price"):
        bp = max(1, int(props.get("buy_price") or 5))
        base = max(2, int(round(bp * (0.6 if not inedible else 0.55))))
        reason = "商店买来的闲置小物，按成色折价回收"
    elif origin_kind == "grown":
        base = PRODUCE_BASE_PRICE_BY_DEF.get(item_def_id, 0) or int(props.get("base_price") or 0)
        if base <= 0:
            base = 6 if not inedible else 10
        reason = "亲手种出来的新鲜收获，农场和集市都乐意收"
    elif origin_kind == "caught":
        base = PRODUCE_BASE_PRICE_BY_DEF.get(item_def_id, 0) or int(props.get("base_price") or 0)
        if base <= 0:
            base = 16 if "鲈" in name else (26 if inedible else 9)
        reason = "亲手钓上来的新鲜渔获（或意外惊喜）"
    elif origin_kind == "gathered":
        base = int(props.get("base_price") or 0)
        if base <= 0:
            base = 7 if inedible else 8
        reason = "野外采集的稀罕小物" if inedible else "野外采摘的新鲜食材"
    elif origin_kind == "quest":
        base = int(props.get("base_price") or props.get("buy_price") or (14 if not inedible else 18))
        base = max(4, min(40, base))
        reason = "小镇活动得来的纪念品或特产，可以寄卖"
    elif origin_kind == "craft" or category in {"curio", "keepsake", "decor"} and inedible and not props.get("buy_price"):
        if not inedible:
            base = int(round(12 + satiety * 95 + min(8.0, hydration * 20)))
            base = max(12, min(32, base))
            reason = "亲手制作的食物饮品，手艺和心意都算进价钱里"
        else:
            base = int(props.get("base_price") or props.get("buy_price") or 28)
            base = max(20, min(65, base))
            reason = "亲手做的手作小摆件，奇物寄卖行很欣赏"
    else:
        if inedible:
            base = int(props.get("base_price") or props.get("buy_price") or 10)
            base = max(3, min(50, base))
            reason = "闲置的小摆件或纪念品，按品相估价"
        else:
            base = int(round(10 + satiety * 70 + hydration * 15))
            base = max(6, min(28, base))
            reason = "闲置的食物食材，按新鲜程度折价回收"

    # Quality & custom lore bonus
    q = float(props.get("quality", 1.0) or 1.0)
    q_mult = max(1.0, min(1.35, q if q >= 1.0 else 1.0 + q * 0.2))
    if props.get("custom_lore") or props.get("lore_note") or props.get("handwritten_note"):
        q_mult += 0.1

    demand_mult = 1.0
    interest_tag = ""
    if buy_interest and isinstance(buy_interest, dict):
        interest_tag = str(buy_interest.get("tag") or "")
        if interest_tag and item_interest_match(interest_tag, name, item_key, props, origin_kind, inedible, category, tags):
            try:
                demand_mult = float(buy_interest.get("mult", 1.2) or 1.2)
            except Exception:
                demand_mult = 1.2

    unit = max(1, int(math.floor(max(1.0, base) * q_mult * demand_mult)))
    if demand_mult > 1.0:
        reason += "，正赶上今日收购热潮加价"
    return unit, reason, src_kind, False

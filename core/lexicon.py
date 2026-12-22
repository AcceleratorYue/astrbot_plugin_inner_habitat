"""Externalized natural-language cues, safety filters, and display lexicons."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# Default corner metadata keys (generic, theme/profile may override display labels)
DEFAULT_CORNER_LABELS: dict[str, tuple[str, str]] = {
    "windowsill": ("海天窗台", "放着晴风与窗台小摆件的地方"),
    "tea_corner": ("厨房茶水角", "放着小冰箱、杯盏和点心原料的角落"),
    "desk": ("靠窗书桌", "平时翻书、画画、摆点心和棋盘的桌边"),
    "shelf": ("靠墙书架", "陈列着心意纪念品、日记和藏书"),
    "bed_nook": ("软垫小窝", "靠窗铺着抱枕与毯子的惬意休息区"),
}

DEFAULT_STAGE_LABELS: tuple[str, ...] = ("初见", "相识", "熟人", "挚友", "偏爱")

DEFAULT_DIRECTION_LABELS: dict[str, str] = {
    "approach": "想亲近搭话",
    "care": "挂念在意",
    "curious": "好奇探索",
    "guard": "微存防备",
    "withdraw": "想静一静退开",
    "irritated": "微带别扭烦躁",
}

# L1 action cues (kept generic without hardcoded character names)
ACTION_CUES_BASE: tuple[str, ...] = (
    "投喂", "喂你", "给你吃", "喂给", "端来", "端过来", "端上",
    "递给", "递来", "递过来", "送你", "送来", "带了", "带来",
    "给你一", "请你吃", "请你喝", "请吃", "请喝", "快吃", "快喝",
    "摸摸头", "摸头", "揉揉头", "揉头", "顺毛", "拍拍头", "抱抱", "贴贴", "戳一戳",
    "放桌上", "放你桌上", "放桌边", "寄给你", "写封信", "留个言", "给你留了",
    "放冰箱", "囤点", "塞进冰箱",
)

# Contraband hard filter (drugs / betel nut / cigarettes; alcohol permitted with PK/PD modeling)
CONTRABAND_TERMS: tuple[str, ...] = (
    "冰毒", "海洛因", "可卡因", "大麻", "鸦片", "摇头丸", "K粉", "氯胺酮", "麻古",
    "芬太尼", "致幻剂", "LSD", "毒品", "违禁品",
    "槟榔",
    "香烟", "香煙", "抽烟", "点烟", "烟草", "烤烟", "雪茄", "电子烟", "烟弹", "烟油", "尼古丁",
    "中华烟", "芙蓉王", "万宝路",
    "核弹", "原子弹", "氢弹", "手榴弹", "炸弹", "炸药", "TNT", "C4", "毒药", "砒霜", "氰化物",
)

WHIMSICAL_INEDIBLE_TERMS: tuple[str, ...] = (
    "一坨代码", "代码", "bug", "空气", "赛博", "电子", "段子", "表情包", "摸鱼", "回忆", "梦境", "星光", "月光", "愿望",
)

BYSTANDER_QUOTE_TERMS: tuple[str, ...] = (
    "刚才有人", "昨天有人", "之前有人", "他说", "她说", "别人喂", "群友喂", "听说", "转述", "截图里",
)

GENUINE_NEG_WORDS: tuple[str, ...] = (
    "烦死", "讨厌", "闭嘴", "滚", "别理", "无语", "冒犯", "过分", "生气", "不爽", "难受", "刺耳", "敷衍",
)

NEUTRAL_BYSTANDER_WORDS: tuple[str, ...] = (
    "旁观", "插不上", "没搭话", "不接", "安静", "潜水", "观望", "路过", "无关",
)

PLAYFUL_BANTER_WORDS: tuple[str, ...] = (
    "玩笑", "调侃", "斗嘴", "打趣", "互损", "接梗", "吐槽", "逗", "哄", "撒娇", "起哄",
)


def load_lexicon_overrides(data_dir: Path | None) -> dict[str, Any]:
    if data_dir is None:
        return {}
    p = Path(data_dir) / "lexicon_extra.json"
    if not p.is_file():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def build_contraband_regex(extra: list[str] | None = None) -> re.Pattern[str]:
    terms = list(CONTRABAND_TERMS) + [str(x).strip() for x in (extra or []) if str(x).strip()]
    escaped = "|".join(re.escape(t) for t in terms if t)
    return re.compile(f"(?:{escaped})", re.I)

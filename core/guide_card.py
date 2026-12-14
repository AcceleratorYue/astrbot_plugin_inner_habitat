"""Runtime-rendered group interaction manual poster in active PersonaProfile's voice."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]

from .game_corner import _load_font
from .profile import PersonaProfile


def render_guide_card_image(profile: PersonaProfile, out_dir: Path) -> Path | None:
    """Render a crisp, zero-IP, persona-aware interaction manual card into out_dir."""
    if Image is None or ImageDraw is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha1(f"{profile.name}|{profile.terms.world_name}|v2".encode("utf-8")).hexdigest()[:10]
    out_path = out_dir / f"guide_card_{slug}.png"
    if out_path.is_file() and out_path.stat().st_size > 10_000:
        return out_path

    w, h = 960, 1260
    img = Image.new("RGB", (w, h), (16, 26, 56))
    draw = ImageDraw.Draw(img)

    # Soft twilight background gradient
    for y in range(h):
        r = int(16 + (y / h) * 18)
        g = int(26 + (y / h) * 28)
        b = int(56 + (y / h) * 44)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    f_h1 = _load_font(34, bold=True)
    f_h2 = _load_font(22, bold=True)
    f_body = _load_font(17, bold=False)
    f_code = _load_font(17, bold=True)
    f_small = _load_font(14, bold=False)

    # Header Panel
    draw.rounded_rectangle([32, 32, w - 32, 225], radius=24, fill=(32, 49, 96), outline=(125, 211, 252), width=2)
    draw.text((58, 56), f"欢迎来到「{profile.terms.world_name}」", fill=(248, 250, 252), font=f_h1)
    draw.text(
        (58, 114),
        f"Hi～我是 {profile.name}！平时在群里除了聊天，还可以这样和我互动：",
        fill=(224, 242, 254),
        font=f_body,
    )
    draw.text(
        (58, 148),
        "投喂点心、轻触摸头、下棋博弈、或者悄悄查看我的生活桌面与作息～",
        fill=(186, 230, 253),
        font=f_body,
    )
    draw.text((58, 184), f"呼唤方式：@机器人 或喊「{' / '.join(profile.all_call_names[:3])}」", fill=(253, 224, 71), font=f_small)

    sections = [
        (
            "1. 投喂吃的喝的 & 小礼物（聊天 / 指令皆可）",
            [
                (f"@{profile.name} 给你端来一杯热拿铁 / 一盒曲奇", "支持自然语言识别冷热与份数，会自动摆到桌边慢慢享用"),
                ("%喂 青梅酒   |   %递 温水   |   %囤 4 鲜牛奶", "快捷投喂进小冰箱或原料箱；茶叶/牛奶/果蔬还能用于合成！"),
                ("身体反应与门禁边界", "咖啡会提神心悸、酒精会微醺；严格拒收香烟、槟榔与违禁品"),
            ],
            (46, 248, 924, 510),
        ),
        (
            "2. 贴贴摸头、留便条 & 识图互动",
            [
                (f"@{profile.name} 摸摸头   |   QQ 戳一戳   |   %摸头", "真实写入空间触感与记忆（短时间高频摸头会害羞冷却哦）"),
                ("直接发送食物照片或摸头表情包", "能识别图片和表情包里的点心或贴贴心意并收进小屋"),
                ("%送信 <内容>   |   /mail_item <JSON>", "往信箱留一封便条，或投寄趣味赛博小摆件"),
            ],
            (46, 530, 924, 780),
        ),
        (
            "3. 客厅圆桌棋牌角（现画棋盘发图对战）",
            [
                ("%五子棋 [普通|进阶|大师|摆擂]   |   %下棋 H8", "支持单挑、三档 AI 棋力及群友 PVP 摆擂；发 %下棋 提示 可看推荐"),
                ("%黑白棋 [D3|摆擂]   |   %21点 [要牌|停牌|抽庄]", "完整支持黑白棋与单人/多人 21 点，忘规则发 %游戏规则"),
            ],
            (46, 800, 924, 995),
        ),
        (
            "4. 悄悄看看我的生活空间与作息",
            [
                ("%空间 (或 %桌面)   |   %互动说明 (或 /habitat guide)", "查看此刻角落位置、桌边食物与节律状态，或随时重发本说明书"),
                ("真实作息与关系演进", "随季节昼夜变化切换状态；温柔互动会慢慢积累到更高关系阶段"),
            ],
            (46, 1015, 924, 1185),
        ),
    ]

    for title, items, box in sections:
        x1, y1, x2, y2 = box
        draw.rounded_rectangle([x1, y1, x2, y2], radius=20, fill=(24, 38, 76), outline=(96, 165, 250), width=1)
        draw.text((x1 + 24, y1 + 16), title, fill=(186, 230, 253), font=f_h2)
        cy = y1 + 56
        for cmd, desc in items:
            draw.text((x1 + 26, cy), cmd, fill=(253, 224, 71), font=f_code)
            draw.text((x1 + 26, cy + 24), desc, fill=(226, 232, 240), font=f_small)
            cy += 64

    draw.text((48, h - 42), "InnerHabitat · 通用虚拟生活空间插件（Runtime Guide Card）", fill=(148, 163, 184), font=f_small)
    img.save(out_path, format="PNG")
    return out_path

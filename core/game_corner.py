from __future__ import annotations

import hashlib
import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]

try:
    from astrbot.api import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("inner_habitat.game")


# ---------------------------------------------------------------------------
# Gomoku Pattern Heuristic (aligned with D:\XingLan_Space\scripts\gomoku_bot.py)
# ---------------------------------------------------------------------------
GOMOKU_SIZE = 15
GOMOKU_COLS = "ABCDEFGHIJKLMNO"
EMPTY, PLAYER_STONE, BOT_STONE = 0, 1, 2

_GOMOKU_PATTERNS = [
    ("11111", 10_000_000),
    ("011110", 1_000_000),
    ("11110", 100_000),
    ("01111", 100_000),
    ("11011", 100_000),
    ("10111", 100_000),
    ("11101", 100_000),
    ("01110", 10_000),
    ("010110", 10_000),
    ("011010", 10_000),
    ("11100", 1_000),
    ("00111", 1_000),
    ("11010", 1_000),
    ("01011", 1_000),
    ("10110", 1_000),
    ("01101", 1_000),
    ("0110", 100),
    ("01010", 100),
    ("00110", 100),
    ("01100", 100),
    ("1100", 10),
    ("0011", 10),
    ("1010", 10),
    ("0101", 10),
    ("0100", 1),
    ("0010", 1),
]
_DIRS = ((1, 0), (0, 1), (1, 1), (1, -1))

REVERSI_SIZE = 8
REVERSI_COLS = "ABCDEFGH"
_REVERSI_WEIGHTS = [
    [120, -20, 20, 5, 5, 20, -20, 120],
    [-20, -40, -5, -5, -5, -5, -40, -20],
    [20, -5, 15, 3, 3, 15, -5, 20],
    [5, -5, 3, 3, 3, 3, -5, 5],
    [5, -5, 3, 3, 3, 3, -5, 5],
    [20, -5, 15, 3, 3, 15, -5, 20],
    [-20, -40, -5, -5, -5, -5, -40, -20],
    [120, -20, 20, 5, 5, 20, -20, 120],
]

_COORD_RE = re.compile(r"^\s*([A-Oa-o])\s*([1-9]|1[0-5])\s*$")


GAME_RULES_MARKDOWN = """# 星澜游戏角 · 明文规则与操作指南

> 本文件由 `InnerHabitat` 空间引擎自动同步维护，供星澜与群友随时查阅或通过 `%游戏规则` 查询。

---

## 一、快速开局与指令一览

| 游戏 | 快捷指令（免LLM秒响应） | 自然语言玩法 |
|---|---|---|
| **星海五子棋 (15×15)** | `%五子棋` / `%下棋 H8` / `%五子棋 重开` | 直接对星澜说「玩五子棋，我下H8」 |
| **星海黑白棋 (8×8)** | `%黑白棋` / `%黑白棋 D3` / `%黑白棋 重开` | 直接对星澜说「来盘黑白棋，我落D3」 |
| **茶水角 21 点牌桌** | `%21点` / `%21点 要牌` / `%21点 停牌` / `%21点 新局` | 直接对星澜说「来一局21点 / 再要一张」 |
| **查看本规则** | `%游戏规则`（或 `%游戏规则 五子棋`） | 询问星澜游戏规则 |

---

## 二、各游戏详细规则

### 1. 星海五子棋 (`gomoku`)
- **棋盘规格**：`15 × 15`，列坐标为 `A`–`O`（从左到右），行坐标为 `1`–`15`（从上到下）。
- **执子与先手**：挑战者固定执 **暖金色星子（先手）**，星澜执 **深海蓝紫星子（后手）**。
- **行棋方式**：报出 `列字母+行号`（例如 `H8`、`G7`，大小写均可）；你落子后引擎会即时校验合法性，随后星澜立即回手并渲染最新高清棋盘图。
- **胜负判定**：横、竖、正斜、反斜任意方向率先连成 **5 子及以上** 即获胜（棋盘图会高亮红线标出连五位置）；棋盘下满无人连五则和棋。

### 2. 星海黑白棋 (`reversi`)
- **棋盘规格**：`8 × 8`，列坐标 `A`–`H`，行坐标 `1`–`8`。初始中心 4 格交错摆放双色棋子。
- **合法落子**：必须在能**夹住**（横、竖、斜方向）对方至少一枚棋子的空位落子，被夹住的棋子会全部翻转为己方颜色。
- **贴心辅助**：实时渲染的棋盘图会用 **虚线小圆圈** 标出当前轮所有合法落子坐标，看不清也能轻松选点！
- **无子可下 & 胜负**：若一方无合法落子则自动跳过回合（Pass）；双方均无子可下或棋盘放满时结算子数，子多者胜。

### 3. 茶水角 21 点牌桌 (`blackjack`)
- **牌堆与点数**：标准 52 张扑克牌（无大小王）。`2–10` 按牌面计点，`J/Q/K` 计 `10` 点，`A` 可灵活计为 `1` 或 `11` 点（爆牌风险时自动降为 `1` 点）。
- **回合流程**：
  1. 开局各发 2 张牌：挑战者手牌全明牌，星澜 **1 明 1 暗（`?`）**；
  2. 挑战者可选择 **`要牌` (`hit`)** 补一张，或 **`停牌` (`stand`)** 结束补牌；若点数超过 `21` 立即爆牌判负；
  3. 挑战者停牌后，星澜翻开暗牌并遵循庄家固定规则：**点数 `< 17` 必须继续补牌，达到 `>= 17` 停止**；
  4. 未爆牌且点数更高者获胜，点数相同则平局（Push）。
"""


def get_rules_text(game_type: str = "") -> str:
    gt = (game_type or "").strip().lower()
    if gt in {"gomoku", "五子棋"}:
        return "【星海五子棋规则】15×15 棋盘，列 A-O、行 1-15（如 H8）。你执暖金棋先手，星澜执深海蓝紫棋；先在横/竖/斜连成 5 子者胜。指令：`%下棋 H8` / `%五子棋 重开`。"
    if gt in {"reversi", "黑白棋"}:
        return "【星海黑白棋规则】8×8 棋盘，列 A-H、行 1-8（如 D3）。落子必须横/竖/斜夹住对方棋子并全部翻转，图上虚线圆圈为合法落点；无子可下自动跳过，终局子多者胜。指令：`%黑白棋 D3` / `%黑白棋 重开`。"
    if gt in {"blackjack", "21点", "二十一点"}:
        return "【茶水角21点规则】2-10计面值，J/Q/K计10，A可作1或11。开局各2张（星澜盖1张暗牌），可用 `%21点 要牌` 补牌或 `%21点 停牌` 开牌结算（星澜<17必补牌）；超21爆牌判负，点数大者胜。"
    return (
        "【星澜游戏角总览】支持三款视觉互动小游戏：\n"
        "1. 五子棋：`%下棋 H8` / `%五子棋 重开`\n"
        "2. 黑白棋：`%黑白棋 D3` / `%黑白棋 重开`\n"
        "3. 21点牌桌：`%21点 要牌` / `%21点 停牌` / `%21点 新局`\n"
        "完整明文规则已存档在空间 `生活/游戏角规则.md`，也可发送 `%游戏规则 五子棋|黑白棋|21点` 查看细则。"
    )


def _parse_coord(move: str, max_size: int) -> tuple[int, int] | None:
    m = _COORD_RE.match(move or "")
    if not m:
        return None
    col_ch = m.group(1).upper()
    row_num = int(m.group(2))
    x = ord(col_ch) - ord("A")
    y = row_num - 1
    if 0 <= x < max_size and 0 <= y < max_size:
        return x, y
    return None


def _fmt_coord(x: int, y: int) -> str:
    return f"{chr(ord('A') + x)}{y + 1}"


# ---------------------------------------------------------------------------
# Gomoku Pure Logic
# ---------------------------------------------------------------------------
def _gomoku_score_line(line: str) -> int:
    best = 0
    for pat, sc in _GOMOKU_PATTERNS:
        if sc <= best:
            continue
        start = 0
        while True:
            idx = line.find(pat, start)
            if idx == -1:
                break
            if idx <= 4 < idx + len(pat):
                best = sc
                break
            start = idx + 1
    return best


def _gomoku_point_score(board: list[list[int]], x: int, y: int, color: int) -> int:
    tot = 0
    for dx, dy in _DIRS:
        chars = []
        for k in range(-4, 5):
            nx, ny = x + dx * k, y + dy * k
            if not (0 <= nx < GOMOKU_SIZE and 0 <= ny < GOMOKU_SIZE):
                chars.append("2")
            elif k == 0:
                chars.append("1")
            else:
                v = board[ny][nx]
                chars.append("0" if v == EMPTY else ("1" if v == color else "2"))
        tot += _gomoku_score_line("".join(chars))
    return tot


def _gomoku_ai_pick(board: list[list[int]]) -> tuple[int, int]:
    occupied = [(x, y) for y in range(GOMOKU_SIZE) for x in range(GOMOKU_SIZE) if board[y][x] != EMPTY]
    if not occupied:
        return 7, 7
    cands: set[tuple[int, int]] = set()
    for ox, oy in occupied:
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                nx, ny = ox + dx, oy + dy
                if 0 <= nx < GOMOKU_SIZE and 0 <= ny < GOMOKU_SIZE and board[ny][nx] == EMPTY:
                    cands.add((nx, ny))
    if not cands:
        for y in range(GOMOKU_SIZE):
            for x in range(GOMOKU_SIZE):
                if board[y][x] == EMPTY:
                    cands.add((x, y))
                    break

    best_pt = (7, 7)
    best_val = -1.0
    for cx, cy in cands:
        atk = _gomoku_point_score(board, cx, cy, BOT_STONE)
        dfn = _gomoku_point_score(board, cx, cy, PLAYER_STONE)
        if atk >= 10_000_000:
            return cx, cy
        center_bonus = 10.0 - (abs(cx - 7) + abs(cy - 7)) * 0.5
        val = atk * 1.05 + dfn * 0.98 + center_bonus
        if val > best_val:
            best_val = val
            best_pt = (cx, cy)
    return best_pt


def _gomoku_check_win(board: list[list[int]], x: int, y: int, color: int) -> list[list[int]] | None:
    for dx, dy in _DIRS:
        pts = [[x, y]]
        for sign in (-1, 1):
            k = 1
            while True:
                nx, ny = x + dx * k * sign, y + dy * k * sign
                if 0 <= nx < GOMOKU_SIZE and 0 <= ny < GOMOKU_SIZE and board[ny][nx] == color:
                    pts.append([nx, ny])
                    k += 1
                else:
                    break
        if len(pts) >= 5:
            pts.sort()
            return pts[:5]
    return None


# ---------------------------------------------------------------------------
# Reversi Pure Logic
# ---------------------------------------------------------------------------
def _reversi_flips(board: list[list[int]], x: int, y: int, color: int) -> list[tuple[int, int]]:
    if board[y][x] != EMPTY:
        return []
    opp = BOT_STONE if color == PLAYER_STONE else PLAYER_STONE
    flips: list[tuple[int, int]] = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            line: list[tuple[int, int]] = []
            nx, ny = x + dx, y + dy
            while 0 <= nx < REVERSI_SIZE and 0 <= ny < REVERSI_SIZE and board[ny][nx] == opp:
                line.append((nx, ny))
                nx += dx
                ny += dy
            if line and 0 <= nx < REVERSI_SIZE and 0 <= ny < REVERSI_SIZE and board[ny][nx] == color:
                flips.extend(line)
    return flips


def _reversi_legal_moves(board: list[list[int]], color: int) -> list[tuple[int, int]]:
    return [
        (x, y)
        for y in range(REVERSI_SIZE)
        for x in range(REVERSI_SIZE)
        if _reversi_flips(board, x, y, color)
    ]


def _reversi_ai_pick(board: list[list[int]]) -> tuple[int, int] | None:
    moves = _reversi_legal_moves(board, BOT_STONE)
    if not moves:
        return None
    best = moves[0]
    best_sc = -999999
    for x, y in moves:
        flips = len(_reversi_flips(board, x, y, BOT_STONE))
        sc = _REVERSI_WEIGHTS[y][x] * 3 + flips
        if sc > best_sc:
            best_sc = sc
            best = (x, y)
    return best


# ---------------------------------------------------------------------------
# Blackjack Pure Logic
# ---------------------------------------------------------------------------
_SUITS = ("♠", "♥", "♣", "♦")
_RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")


def _new_deck() -> list[str]:
    deck = [f"{s}{r}" for s in _SUITS for r in _RANKS]
    random.shuffle(deck)
    return deck


def _hand_value(cards: list[str]) -> int:
    tot = 0
    aces = 0
    for c in cards:
        r = c[1:]
        if r == "A":
            aces += 1
            tot += 11
        elif r in {"J", "Q", "K"}:
            tot += 10
        else:
            tot += int(r)
    while tot > 21 and aces > 0:
        tot -= 10
        aces -= 1
    return tot


# ---------------------------------------------------------------------------
# Unified GameSession State & Pillow Visualizer
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class GameSession:
    session_key: str
    umo: str
    game_type: str  # gomoku | reversi | blackjack
    opponent_id: str
    opponent_name: str
    status: str  # playing | player_win | bot_win | draw
    state: dict[str, Any] = field(default_factory=dict)
    last_image_path: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_key": self.session_key,
            "umo": self.umo,
            "game_type": self.game_type,
            "opponent_id": self.opponent_id,
            "opponent_name": self.opponent_name,
            "status": self.status,
            "state": self.state,
            "last_image_path": self.last_image_path,
            "updated_at": self.updated_at,
        }


def _load_font(size: int, bold: bool = False):
    if ImageFont is None:
        return None
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_game_board(session: GameSession, out_dir: Path) -> str:
    """Render high-contrast, cozy board/table PNG using Pillow."""
    if Image is None or ImageDraw is None:
        return ""
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha1(session.session_key.encode("utf-8")).hexdigest()[:12]
    out_path = out_dir / f"{session.game_type}_{slug}.png"

    font_title = _load_font(22, bold=True)
    font_sub = _load_font(15, bold=False)
    font_coord = _load_font(14, bold=True)
    font_card = _load_font(20, bold=True)

    status_zh = {
        "playing": "对局进行中",
        "player_win": f"{session.opponent_name} 获胜！",
        "bot_win": "星澜 获胜！",
        "draw": "棋逢对手 · 平局",
    }.get(session.status, session.status)

    if session.game_type == "gomoku":
        w, h = 640, 720
        img = Image.new("RGB", (w, h), (22, 26, 44))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 66], fill=(30, 35, 62))
        draw.text((22, 12), "星澜游戏角 · 星海五子棋 (15×15)", fill=(240, 244, 255), font=font_title)
        draw.text((22, 42), f"暖金(先手): {session.opponent_name}   蓝紫: 星澜   |   {status_zh}", fill=(182, 198, 236), font=font_sub)

        margin_x, margin_y = 54, 96
        cell = 38
        board_w = cell * (GOMOKU_SIZE - 1)
        draw.rounded_rectangle([margin_x - 24, margin_y - 24, margin_x + board_w + 24, margin_y + board_w + 24], radius=12, fill=(214, 178, 124), outline=(148, 112, 66), width=3)

        for i in range(GOMOKU_SIZE):
            px = margin_x + i * cell
            py = margin_y + i * cell
            draw.line([(px, margin_y), (px, margin_y + board_w)], fill=(86, 62, 34), width=1)
            draw.line([(margin_x, py), (margin_x + board_w, py)], fill=(86, 62, 34), width=1)
            draw.text((px - 5, margin_y - 22), GOMOKU_COLS[i], fill=(60, 42, 20), font=font_coord)
            draw.text((margin_x - 22, py - 8), f"{i + 1:2d}", fill=(60, 42, 20), font=font_coord)

        for sx, sy in ((3, 3), (11, 3), (7, 7), (3, 11), (11, 11)):
            cx, cy = margin_x + sx * cell, margin_y + sy * cell
            draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=(70, 50, 25))

        board = session.state.get("board") or []
        last_mv = session.state.get("last_move")
        win_line = session.state.get("win_line") or []
        for y in range(min(GOMOKU_SIZE, len(board))):
            for x in range(min(GOMOKU_SIZE, len(board[y]))):
                v = board[y][x]
                if v == EMPTY:
                    continue
                cx, cy = margin_x + x * cell, margin_y + y * cell
                r = 15
                if v == PLAYER_STONE:
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(248, 206, 112), outline=(150, 108, 36), width=2)
                    draw.ellipse([cx - 6, cy - 6, cx - 1, cy - 1], fill=(255, 245, 210))
                else:
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(54, 48, 128), outline=(28, 22, 74), width=2)
                    draw.ellipse([cx - 6, cy - 6, cx - 1, cy - 1], fill=(140, 150, 245))
                if last_mv == [x, y]:
                    draw.rectangle([cx - 5, cy - 5, cx + 5, cy + 5], outline=(235, 65, 65), width=2)
        if len(win_line) >= 2:
            p0 = (margin_x + win_line[0][0] * cell, margin_y + win_line[0][1] * cell)
            p1 = (margin_x + win_line[-1][0] * cell, margin_y + win_line[-1][1] * cell)
            draw.line([p0, p1], fill=(235, 52, 52), width=4)

        footer = session.state.get("last_note") or "发送 `%下棋 坐标`（如 `%下棋 H8`）即可落子"
        draw.text((22, h - 42), footer[:56], fill=(210, 220, 245), font=font_sub)

    elif session.game_type == "reversi":
        w, h = 580, 660
        img = Image.new("RGB", (w, h), (22, 26, 44))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 66], fill=(30, 35, 62))
        board = session.state.get("board") or []
        p_cnt = sum(1 for row in board for v in row if v == PLAYER_STONE)
        b_cnt = sum(1 for row in board for v in row if v == BOT_STONE)
        draw.text((22, 12), "星澜游戏角 · 星海黑白棋 (8×8)", fill=(240, 244, 255), font=font_title)
        draw.text((22, 42), f"金子({session.opponent_name}): {p_cnt}  蓝紫(星澜): {b_cnt}  |  {status_zh}", fill=(182, 198, 236), font=font_sub)

        margin_x, margin_y = 58, 96
        cell = 58
        board_w = cell * REVERSI_SIZE
        draw.rounded_rectangle([margin_x - 16, margin_y - 16, margin_x + board_w + 16, margin_y + board_w + 16], radius=10, fill=(32, 98, 72), outline=(22, 64, 48), width=3)

        legal = set(tuple(pt) for pt in _reversi_legal_moves(board, PLAYER_STONE)) if session.status == "playing" else set()
        last_mv = session.state.get("last_move")
        for i in range(REVERSI_SIZE + 1):
            px = margin_x + i * cell
            py = margin_y + i * cell
            draw.line([(px, margin_y), (px, margin_y + board_w)], fill=(18, 56, 40), width=2)
            draw.line([(margin_x, py), (margin_x + board_w, py)], fill=(18, 56, 40), width=2)
            if i < REVERSI_SIZE:
                draw.text((px + cell // 2 - 5, margin_y - 20), REVERSI_COLS[i], fill=(220, 235, 225), font=font_coord)
                draw.text((margin_x - 20, py + cell // 2 - 8), f"{i + 1}", fill=(220, 235, 225), font=font_coord)

        for y in range(min(REVERSI_SIZE, len(board))):
            for x in range(min(REVERSI_SIZE, len(board[y]))):
                cx = margin_x + x * cell + cell // 2
                cy = margin_y + y * cell + cell // 2
                v = board[y][x]
                if v == EMPTY:
                    if (x, y) in legal:
                        draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=(248, 218, 120), width=2)
                    continue
                r = 21
                if v == PLAYER_STONE:
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(248, 206, 112), outline=(145, 102, 32), width=2)
                else:
                    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(54, 48, 128), outline=(26, 20, 74), width=2)
                if last_mv == [x, y]:
                    draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(235, 65, 65))

        footer = session.state.get("last_note") or "金圈为可落点，发送 `%黑白棋 坐标`（如 `%黑白棋 D3`）"
        draw.text((22, h - 42), footer[:52], fill=(210, 220, 245), font=font_sub)

    else:  # blackjack
        w, h = 620, 440
        img = Image.new("RGB", (w, h), (18, 68, 48))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 62], fill=(24, 34, 52))
        draw.text((22, 10), "星澜游戏角 · 茶水角 21 点牌桌", fill=(240, 244, 255), font=font_title)
        draw.text((22, 38), f"挑战者: {session.opponent_name}   |   {status_zh}", fill=(182, 198, 236), font=font_sub)

        p_cards = session.state.get("player_cards") or []
        b_cards = session.state.get("bot_cards") or []
        reveal = session.status != "playing"

        b_shown = b_cards if reveal else (b_cards[:1] + ["??"] * max(0, len(b_cards) - 1))
        b_val = _hand_value(b_cards) if reveal else _hand_value(b_cards[:1])
        p_val = _hand_value(p_cards)

        draw.text((30, 82), f"星澜手牌 ({b_val if reveal else f'{b_val}+?' }点)：", fill=(225, 245, 232), font=font_sub)
        for idx, c in enumerate(b_shown):
            x0, y0 = 30 + idx * 96, 110
            is_hidden = c == "??"
            draw.rounded_rectangle([x0, y0, x0 + 82, y0 + 112], radius=8, fill=(66, 72, 138) if is_hidden else (252, 250, 245), outline=(220, 220, 230), width=2)
            txt = "?" if is_hidden else c
            col = (225, 230, 255) if is_hidden else ((205, 42, 52) if c[:1] in {"♥", "♦"} else (28, 32, 48))
            draw.text((x0 + 16, y0 + 40), txt, fill=col, font=font_card)

        draw.text((30, 242), f"{session.opponent_name}手牌 ({p_val}点)：", fill=(255, 238, 190), font=font_sub)
        for idx, c in enumerate(p_cards):
            x0, y0 = 30 + idx * 96, 270
            draw.rounded_rectangle([x0, y0, x0 + 82, y0 + 112], radius=8, fill=(252, 250, 245), outline=(245, 205, 115), width=2)
            col = (205, 42, 52) if c[:1] in {"♥", "♦"} else (28, 32, 48)
            draw.text((x0 + 16, y0 + 40), c, fill=col, font=font_card)

        footer = session.state.get("last_note") or "发送 `%21点 要牌` / `%21点 停牌` / `%21点 新局`"
        draw.text((22, h - 38), footer[:56], fill=(215, 238, 224), font=font_sub)

    img.save(str(out_path), format="PNG")
    return str(out_path)


class GameCornerEngine:
    """Authoritative board & card game state machine with Pillow rendering."""

    @staticmethod
    def start_game(
        *,
        umo: str,
        game_type: str,
        opponent_id: str,
        opponent_name: str,
        render_dir: Path,
    ) -> tuple[GameSession, str]:
        gt = (game_type or "gomoku").strip().lower()
        if gt in {"五子棋", "gomoku"}:
            gt = "gomoku"
            board = [[EMPTY for _ in range(GOMOKU_SIZE)] for _ in range(GOMOKU_SIZE)]
            state = {"board": board, "ply": 0, "last_move": None, "win_line": [], "last_note": "开局！你执暖金棋先手，输入 H8 试试。"}
            msg = "星海五子棋开局啦！你执暖金棋先手，发送 `%下棋 H8` 或在对话里直接说落子坐标。"
        elif gt in {"黑白棋", "reversi", "othello"}:
            gt = "reversi"
            board = [[EMPTY for _ in range(REVERSI_SIZE)] for _ in range(REVERSI_SIZE)]
            board[3][3] = BOT_STONE
            board[3][4] = PLAYER_STONE
            board[4][3] = PLAYER_STONE
            board[4][4] = BOT_STONE
            state = {"board": board, "ply": 0, "last_move": None, "last_note": "黑白棋开局！金圈为合法落点。"}
            msg = "星海黑白棋开局啦！图上金色虚线圈是可落点，发送 `%黑白棋 D3` 即可落子。"
        elif gt in {"21点", "二十一点", "blackjack", "牌桌"}:
            gt = "blackjack"
            deck = _new_deck()
            p_cards = [deck.pop(), deck.pop()]
            b_cards = [deck.pop(), deck.pop()]
            p_val = _hand_value(p_cards)
            status = "player_win" if p_val == 21 else "playing"
            note = "天胡 BlackJack 21点！" if status == "player_win" else "发牌完成！发送 `%21点 要牌` 或 `%21点 停牌`。"
            state = {"deck": deck, "player_cards": p_cards, "bot_cards": b_cards, "last_note": note}
            sess = GameSession(
                session_key=f"{umo}:{gt}",
                umo=umo,
                game_type=gt,
                opponent_id=opponent_id,
                opponent_name=opponent_name,
                status=status,
                state=state,
                updated_at=time.time(),
            )
            png = render_game_board(sess, render_dir)
            sess.last_image_path = png
            return sess, note
        else:
            gt = "gomoku"
            board = [[EMPTY for _ in range(GOMOKU_SIZE)] for _ in range(GOMOKU_SIZE)]
            state = {"board": board, "ply": 0, "last_move": None, "win_line": [], "last_note": "开局！"}
            msg = "已开启星海五子棋对局！"

        sess = GameSession(
            session_key=f"{umo}:{gt}",
            umo=umo,
            game_type=gt,
            opponent_id=opponent_id,
            opponent_name=opponent_name,
            status="playing",
            state=state,
            updated_at=time.time(),
        )
        sess.last_image_path = render_game_board(sess, render_dir)
        return sess, msg

    @staticmethod
    def apply_move(
        sess: GameSession,
        *,
        move: str,
        render_dir: Path,
    ) -> tuple[bool, str, GameSession]:
        if sess.status != "playing":
            return False, "本局已经分出胜负了，发送「重开 / 新局」可以再开一局~", sess

        gt = sess.game_type
        mv = (move or "").strip()

        if gt == "gomoku":
            pt = _parse_coord(mv, GOMOKU_SIZE)
            if pt is None:
                return False, "坐标格式无效，请用 A1~O15（例如 H8）。", sess
            x, y = pt
            board = sess.state["board"]
            if board[y][x] != EMPTY:
                return False, f"{_fmt_coord(x, y)} 已经有棋子啦，换个空位吧。", sess
            board[y][x] = PLAYER_STONE
            sess.state["ply"] = int(sess.state.get("ply", 0)) + 1
            sess.state["last_move"] = [x, y]
            win_line = _gomoku_check_win(board, x, y, PLAYER_STONE)
            if win_line:
                sess.status = "player_win"
                sess.state["win_line"] = win_line
                sess.state["last_note"] = f"{sess.opponent_name} 落子 {_fmt_coord(x, y)} 连五获胜！"
                sess.updated_at = time.time()
                sess.last_image_path = render_game_board(sess, render_dir)
                return True, f"你在 {_fmt_coord(x, y)} 连成五子赢了星澜！", sess

            if sess.state["ply"] >= GOMOKU_SIZE * GOMOKU_SIZE:
                sess.status = "draw"
                sess.state["last_note"] = "棋盘已满，本局和棋！"
                sess.updated_at = time.time()
                sess.last_image_path = render_game_board(sess, render_dir)
                return True, "棋盘满啦，这局算和棋！", sess

            bx, by = _gomoku_ai_pick(board)
            board[by][bx] = BOT_STONE
            sess.state["ply"] += 1
            sess.state["last_move"] = [bx, by]
            bot_win = _gomoku_check_win(board, bx, by, BOT_STONE)
            if bot_win:
                sess.status = "bot_win"
                sess.state["win_line"] = bot_win
                sess.state["last_note"] = f"星澜落子 {_fmt_coord(bx, by)} 连五获胜！"
                msg = f"你落子 {_fmt_coord(x, y)}；星澜落在 {_fmt_coord(bx, by)} 连成五子啦~"
            else:
                sess.state["last_note"] = f"你落 {_fmt_coord(x, y)} → 星澜应 {_fmt_coord(bx, by)}"
                msg = f"你落子 {_fmt_coord(x, y)}，星澜回手落在 {_fmt_coord(bx, by)}，轮到你啦。"
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, msg, sess

        if gt == "reversi":
            pt = _parse_coord(mv, REVERSI_SIZE)
            if pt is None:
                return False, "坐标格式无效，请用 A1~H8（例如 D3）。", sess
            x, y = pt
            board = sess.state["board"]
            flips = _reversi_flips(board, x, y, PLAYER_STONE)
            if not flips:
                return False, f"{_fmt_coord(x, y)} 不能夹住任何棋子，请挑图上金色圆圈标出的合法位置。", sess
            board[y][x] = PLAYER_STONE
            for fx, fy in flips:
                board[fy][fx] = PLAYER_STONE
            sess.state["last_move"] = [x, y]

            notes = [f"你落 {_fmt_coord(x, y)}(翻{len(flips)}子)"]
            # Bot turn (loop while player has no legal move)
            while True:
                bm = _reversi_ai_pick(board)
                if bm is not None:
                    bx, by = bm
                    bflips = _reversi_flips(board, bx, by, BOT_STONE)
                    board[by][bx] = BOT_STONE
                    for fx, fy in bflips:
                        board[fy][fx] = BOT_STONE
                    sess.state["last_move"] = [bx, by]
                    notes.append(f"星澜落 {_fmt_coord(bx, by)}(翻{len(bflips)}子)")
                    if _reversi_legal_moves(board, PLAYER_STONE):
                        break
                    if not _reversi_legal_moves(board, BOT_STONE):
                        break
                    notes.append("你暂无合法落点自动跳过")
                else:
                    if not _reversi_legal_moves(board, PLAYER_STONE):
                        break
                    notes.append("星澜无子可下跳过")
                    break

            p_legal = _reversi_legal_moves(board, PLAYER_STONE)
            b_legal = _reversi_legal_moves(board, BOT_STONE)
            p_cnt = sum(1 for r in board for v in r if v == PLAYER_STONE)
            b_cnt = sum(1 for r in board for v in r if v == BOT_STONE)
            if not p_legal and not b_legal:
                sess.status = "player_win" if p_cnt > b_cnt else ("bot_win" if b_cnt > p_cnt else "draw")
                notes.append(f"终局 {p_cnt}:{b_cnt}")
            sess.state["last_note"] = " | ".join(notes[-2:])
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, f"{sess.state['last_note']}（当前比分 金{p_cnt}:紫{b_cnt}）", sess

        # blackjack
        low = mv.lower()
        deck = sess.state.get("deck") or _new_deck()
        p_cards = sess.state.get("player_cards") or []
        b_cards = sess.state.get("bot_cards") or []
        if low in {"hit", "要牌", "要", "摸牌", "h"}:
            if not deck:
                deck = _new_deck()
            card = deck.pop()
            p_cards.append(card)
            pv = _hand_value(p_cards)
            if pv > 21:
                sess.status = "bot_win"
                sess.state["last_note"] = f"摸到 {card} 共 {pv} 点爆牌了！星澜胜。"
            elif pv == 21:
                sess.state["last_note"] = f"摸到 {card} 刚好 21 点！请 `%21点 停牌` 开牌。"
            else:
                sess.state["last_note"] = f"摸到 {card}，当前 {pv} 点（继续 要牌 或 停牌）。"
            sess.state["deck"] = deck
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, sess.state["last_note"], sess

        if low in {"stand", "停牌", "停", "开牌", "s"}:
            while _hand_value(b_cards) < 17:
                if not deck:
                    deck = _new_deck()
                b_cards.append(deck.pop())
            pv = _hand_value(p_cards)
            bv = _hand_value(b_cards)
            if bv > 21 or pv > bv:
                sess.status = "player_win"
                res_txt = f"你 {pv} 点 vs 星澜 {bv} 点{'(爆牌)' if bv > 21 else ''} → 你赢了！"
            elif bv > pv:
                sess.status = "bot_win"
                res_txt = f"你 {pv} 点 vs 星澜 {bv} 点 → 星澜赢啦~"
            else:
                sess.status = "draw"
                res_txt = f"双方都是 {pv} 点 → 平局 Push！"
            sess.state["deck"] = deck
            sess.state["last_note"] = res_txt
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, res_txt, sess

        return False, "21点指令请用 `要牌` (hit) 或 `停牌` (stand)。", sess

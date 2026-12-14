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

from astrbot.api import logger


# ---------------------------------------------------------------------------
# Gomoku Pattern Heuristic & Multi-Tier Search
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


def render_game_rules_md(persona_name: str = "星伴") -> str:
    pname = (persona_name or "星伴").strip()
    return f"""# {pname}游戏角 · 明文规则与操作指南

> 本文件由 `InnerHabitat` 空间引擎自动同步维护，供{pname}与群友随时查阅或通过 `%游戏规则` 查询。

---

## 一、快速开局与模式总览

| 游戏 | 支持模式 | 快捷指令（免主模型开销） | 自然语言玩法 |
|---|---|---|---|
| **五子棋 (15×15)** | ① **和{pname}对战**（{pname}亲手下并伴聊）<br>② **和脚本对战**（普通/进阶/大师三档）<br>③ **和群友对战**（PVP擂台，{pname}裁判） | `%五子棋 角色`<br>`%五子棋 脚本 [普通\\|进阶\\|大师]`<br>`%五子棋 摆擂` → `%五子棋 应战`<br>`%下棋 H8` / `%下棋 提示` | 「{pname}来下五子棋，你亲自下」<br>「开一盘大师脚本五子棋」<br>「我和某某下五子棋，{pname}裁判」 |
| **黑白棋 (8×8)** | ① **与{pname}对战**<br>② **与群友对战**（PVP擂台） | `%黑白棋` / `%黑白棋 D3`<br>`%黑白棋 摆擂` → `%黑白棋 应战` | 「来盘黑白棋，我落D3」 |
| **21 点牌桌** | ① **和{pname} 1v1 对战**<br>② **{pname}坐庄的多人对战**<br>③ **{pname}做GM发牌抽庄的多人对战** | `%21点`（1v1）<br>`%21点 多人` → `%21点 上桌` → `%21点 发牌`<br>`%21点 抽庄` → `%21点 上桌` → `%21点 发牌` | 「来局1v1 21点」<br>「开一桌{pname}坐庄的多人21点」<br>「开一局抽庄21点，{pname}发牌」 |
| **规则与查询** | 全游戏规范指令速查 | `%游戏规则 [五子棋\\|黑白棋\\|21点]`<br>`%棋牌状态` / `%棋牌历史` | 「{pname}，游戏角怎么玩？」 |

---

## 二、各游戏详细规则

### 1. 五子棋 (`gomoku`, 15×15)
- **坐标规则**：列 `A`–`O`（从左到右），行 `1`–`15`（从上到下），如 `H8`。先手执暖金棋子，后手执蓝紫棋子。
- **三种模式**：
  1. **和{pname}对战 (`vs_companion`)**：{pname}由轻量游戏模型结合盘面局势亲自选子（并随手带出心情反应），适合聊天斗趣；
  2. **和脚本对战 (`vs_bot`)**：分 **`normal`（普通）** / **`hard`（进阶双三预判）** / **`master`（大师 3 步 Alpha-Beta 深算）** 三档硬核脚本，{pname}在旁裁判解说；
  3. **和群友对战 (`pvp`)**：发起者 `%五子棋 摆擂`，另一位群友 `%五子棋 应战`，按账号与轮次严格锁子防误触。
- **求助提示 (`%下棋 提示`)**：任何模式下皆可求助，{pname}结合局势威胁与当前心情给出走法建议。

### 2. 黑白棋 (`reversi`, 8×8)
- **两种模式**：**与{pname}对战 (`vs_companion`)** 与 **与群友对战 (`pvp`)**。
- **落子与辅佐**：坐标 `A`–`H / 1`–`8`，必须夹住对方至少一枚棋子；棋盘图会以 **金色虚线圈** 标出全部合法落点；无子可下自动跳过，终局子多者胜。

### 3. 茶水角 21 点牌桌 (`blackjack`)
- **点数规则**：`2–10` 按面值，`J/Q/K` 计 `10` 点，`A` 可作 `1` 或 `11` 点，超 `21` 爆牌。
- **三种模式**：
  1. **和{pname} 1v1 对战 (`solo_1v1`)**：纯粹单挑庄家{pname}，不接受外人上桌插队；
  2. **{pname}坐庄的多人对战 (`multi_companion_dealer`)**：最多 5 位群友同桌各自要牌/停牌，全部结束后{pname}亮暗牌按 `<17` 补牌统一结算全场；
  3. **{pname}发牌的多人对战 (`multi_gm_player_dealer`)**：至少 2 人上桌后发牌，随机抽 1 位群友坐庄，{pname}专职做荷官 GM 发牌、互动并维持每局最多 1 次的公平护栏微动作（偷瞄牌顶给暗示或发牌前切顶两张牌，绝不篡改已发手牌）。
"""


GAME_RULES_MARKDOWN = render_game_rules_md()


def get_rules_text(game_type: str = "", persona_name: str = "星伴") -> str:
    pname = (persona_name or "星伴").strip()
    gt = (game_type or "").strip().lower()
    if gt in {"gomoku", "五子棋"}:
        return (
            f"【五子棋规则（3种模式）】15×15（A-O / 1-15）：\n"
            f"① 和{pname}对战：`%五子棋 角色`（{pname}本人落子陪聊）\n"
            f"② 和脚本对战：`%五子棋 脚本 普通|进阶|大师`（三档强度脚本）\n"
            f"③ 和群友对战：`%五子棋 摆擂` → 另一位群友 `%五子棋 应战`\n"
            f"落子与求助：`%下棋 H8`、`%下棋 提示`、`%五子棋 重开`。"
        )
    if gt in {"reversi", "黑白棋"}:
        return (
            f"【黑白棋规则（2种模式）】8×8（A-H / 1-8）：\n"
            f"① 与{pname}对战：`%黑白棋` → `%黑白棋 D3`\n"
            f"② 与群友对战：`%黑白棋 摆擂` → 另一位群友 `%黑白棋 应战`\n"
            f"落子须夹住对方棋子并全部翻转，图上金圈为合法落点，终局子多者胜。"
        )
    if gt in {"blackjack", "21点", "二十一点", "牌桌"}:
        return (
            f"【茶水角21点规则（3种模式）】2-10面值，J/Q/K=10，A=1或11，>21爆牌：\n"
            f"① 和{pname} 1v1 对战：`%21点` → `%21点 要牌` / `%21点 停牌`\n"
            f"② {pname}坐庄多人桌：`%21点 多人` → 群友 `%21点 上桌` → `%21点 发牌`\n"
            f"③ {pname}发牌抽庄多人桌：`%21点 抽庄` → 至少2人 `%21点 上桌` → `%21点 发牌`"
        )
    return (
        f"【{pname}游戏角规范指令总览】\n"
        f"1. 五子棋：`%五子棋 角色` / `%五子棋 [普通|进阶|大师]` / `%五子棋 摆擂` → `%五子棋 应战` / `%下棋 H8` / `%下棋 提示`\n"
        f"2. 黑白棋：`%黑白棋 角色` / `%黑白棋 摆擂` → `%黑白棋 应战` / `%黑白棋 D3` / `%黑白棋 提示`\n"
        f"3. 21点：`%21点 单挑` / `%21点 多人` / `%21点 抽庄` → `%21点 上桌` → `%21点 发牌` → `要牌|停牌|开牌`\n"
        f"4. 查询与管理：`%棋牌状态`、`%棋牌历史`、`%游戏规则 [五子棋|黑白棋|21点]`（规则已同步至 `生活/游戏角规则.md`）。"
    )


def _parse_coord(move: str, max_size: int) -> tuple[int, int] | None:
    m = _COORD_RE.match(move or "")
    if not m:
        return None
    x = ord(m.group(1).upper()) - ord("A")
    y = int(m.group(2)) - 1
    if 0 <= x < max_size and 0 <= y < max_size:
        return x, y
    return None


def _fmt_coord(x: int, y: int) -> str:
    return f"{chr(ord('A') + x)}{y + 1}"


# ---------------------------------------------------------------------------
# Gomoku 3-Tier Engine (normal | hard | master)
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


def _gomoku_point_detail(board: list[list[int]], x: int, y: int, color: int) -> tuple[int, int, int]:
    """Return (total_score, open3_count, four_count) across 4 axes."""
    tot = 0
    open3 = 0
    four = 0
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
        sc = _gomoku_score_line("".join(chars))
        tot += sc
        if sc >= 100_000:
            four += 1
        elif sc >= 10_000:
            open3 += 1
    return tot, open3, four


def _gomoku_combo_point_score(board: list[list[int]], x: int, y: int, color: int) -> int:
    tot, open3, four = _gomoku_point_detail(board, x, y, color)
    # Fork / combo bonuses: double-3, four+open3, double-4
    if four >= 2 or (four >= 1 and open3 >= 1):
        tot += 650_000
    elif open3 >= 2:
        tot += 280_000
    return tot


def _gomoku_candidates(board: list[list[int]], radius: int = 2) -> list[tuple[int, int]]:
    occupied = [(x, y) for y in range(GOMOKU_SIZE) for x in range(GOMOKU_SIZE) if board[y][x] != EMPTY]
    if not occupied:
        return [(7, 7)]
    cands: set[tuple[int, int]] = set()
    for ox, oy in occupied:
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                nx, ny = ox + dx, oy + dy
                if 0 <= nx < GOMOKU_SIZE and 0 <= ny < GOMOKU_SIZE and board[ny][nx] == EMPTY:
                    cands.add((nx, ny))
    if not cands:
        for y in range(GOMOKU_SIZE):
            for x in range(GOMOKU_SIZE):
                if board[y][x] == EMPTY:
                    return [(x, y)]
    return list(cands)


def _gomoku_eval_board(board: list[list[int]], my_color: int) -> float:
    opp = PLAYER_STONE if my_color == BOT_STONE else BOT_STONE
    cands = _gomoku_candidates(board, radius=1)
    my_best = 0.0
    opp_best = 0.0
    my_sum = 0.0
    opp_sum = 0.0
    for x, y in cands[:18]:
        ms = _gomoku_combo_point_score(board, x, y, my_color)
        os = _gomoku_combo_point_score(board, x, y, opp)
        if ms > my_best:
            my_best = ms
        if os > opp_best:
            opp_best = os
        my_sum += ms * 0.15
        opp_sum += os * 0.14
    return (my_best * 1.1 + my_sum) - (opp_best * 1.05 + opp_sum)


def _gomoku_alphabeta(
    board: list[list[int]],
    depth: int,
    alpha: float,
    beta: float,
    maximizing: bool,
    ai_color: int,
) -> float:
    opp = PLAYER_STONE if ai_color == BOT_STONE else BOT_STONE
    cur = ai_color if maximizing else opp
    cands = _gomoku_candidates(board, radius=2)
    if depth <= 0 or not cands:
        return _gomoku_eval_board(board, ai_color)

    scored = sorted(
        cands,
        key=lambda pt: (
            _gomoku_combo_point_score(board, pt[0], pt[1], cur) * 1.25
            + _gomoku_combo_point_score(board, pt[0], pt[1], ai_color if cur == opp else opp)
        ),
        reverse=True,
    )[:9]

    if maximizing:
        val = -1e15
        for x, y in scored:
            board[y][x] = cur
            if _gomoku_check_win(board, x, y, cur):
                board[y][x] = EMPTY
                return 1e12 + depth
            val = max(val, _gomoku_alphabeta(board, depth - 1, alpha, beta, False, ai_color))
            board[y][x] = EMPTY
            alpha = max(alpha, val)
            if alpha >= beta:
                break
        return val
    else:
        val = 1e15
        for x, y in scored:
            board[y][x] = cur
            if _gomoku_check_win(board, x, y, cur):
                board[y][x] = EMPTY
                return -1e12 - depth
            val = min(val, _gomoku_alphabeta(board, depth - 1, alpha, beta, True, ai_color))
            board[y][x] = EMPTY
            beta = min(beta, val)
            if alpha >= beta:
                break
        return val


def _gomoku_ai_pick(
    board: list[list[int]],
    *,
    difficulty: str = "hard",
    ai_color: int = BOT_STONE,
) -> tuple[int, int]:
    cands = _gomoku_candidates(board, radius=2)
    if len(cands) == 1:
        return cands[0]
    opp = PLAYER_STONE if ai_color == BOT_STONE else BOT_STONE
    diff = (difficulty or "hard").strip().lower()

    # Immediate win / forced block / open-4 check across all tiers
    for x, y in cands:
        if _gomoku_point_detail(board, x, y, ai_color)[0] >= 10_000_000:
            return x, y
    for x, y in cands:
        if _gomoku_point_detail(board, x, y, opp)[0] >= 10_000_000:
            return x, y

    if diff == "normal":
        # Tier 1: baseline gomoku_bot.py heuristic (defensive/balanced, zero lookahead)
        best_pt, best_val = cands[0], -1.0
        for cx, cy in cands:
            atk = _gomoku_point_detail(board, cx, cy, ai_color)[0]
            dfn = _gomoku_point_detail(board, cx, cy, opp)[0]
            center_bonus = 10.0 - (abs(cx - 7) + abs(cy - 7)) * 0.5
            val = atk * 1.05 + dfn * 0.98 + center_bonus
            if val > best_val:
                best_val = val
                best_pt = (cx, cy)
        return best_pt

    # Tier 2 (hard) & Tier 3 (master): immediate open-4 / fork shortcuts + lookahead search
    for x, y in cands:
        if _gomoku_combo_point_score(board, x, y, ai_color) >= 1_000_000:
            return x, y

    ranked = sorted(
        cands,
        key=lambda pt: (
            _gomoku_combo_point_score(board, pt[0], pt[1], ai_color) * 1.38
            + _gomoku_combo_point_score(board, pt[0], pt[1], opp) * 1.04
            + (10.0 - (abs(pt[0] - 7) + abs(pt[1] - 7)) * 0.5)
        ),
        reverse=True,
    )

    search_depth = 1 if diff == "hard" else 2  # +1 root move = 2-ply for hard, 3-ply for master
    top_k = ranked[: (8 if diff == "hard" else 10)]
    best_pt = top_k[0]
    best_val = -1e16
    for cx, cy in top_k:
        board[cy][cx] = ai_color
        sc = _gomoku_alphabeta(board, search_depth, -1e15, 1e15, False, ai_color)
        board[cy][cx] = EMPTY
        # Tie-break toward offensive combo value
        sc += _gomoku_combo_point_score(board, cx, cy, ai_color) * 0.02
        if sc > best_val:
            best_val = sc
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
# Reversi Logic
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


def _reversi_ai_pick(board: list[list[int]], color: int = BOT_STONE) -> tuple[int, int] | None:
    moves = _reversi_legal_moves(board, color)
    if not moves:
        return None
    best = moves[0]
    best_sc = -999999
    for x, y in moves:
        flips = len(_reversi_flips(board, x, y, color))
        sc = _REVERSI_WEIGHTS[y][x] * 3 + flips
        if sc > best_sc:
            best_sc = sc
            best = (x, y)
    return best


# ---------------------------------------------------------------------------
# Blackjack Logic & Fair GM Micro-Tricks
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


def _maybe_apply_fair_gm_trick(
    state: dict[str, Any],
    *,
    deck: list[str],
    actor_cards: list[str],
    mood_summary: str = "",
) -> str:
    """
    Playful bounded GM micro-actions during Blackjack:
    - Strictly capped at <= 1 trick per round (`tricks_used < 1`).
    - Preserves full 52-card uniform fairness (never injects impossible cards or alters already-dealt cards!).
    """
    pname = str(state.get("persona_name") or "星伴")
    if int(state.get("tricks_used", 0) or 0) >= 1 or len(deck) < 4:
        return ""
    pv = _hand_value(actor_cards)
    playful_boost = 0.12 if any(w in mood_summary for w in ("调侃", "坏笑", "胜负", "别扭", "开心")) else 0.0
    roll = random.random()
    if pv in range(12, 18) and roll < (0.30 + playful_boost):
        state["tricks_used"] = 1
        top_card = deck[-1]
        r = top_card[1:]
        val_approx = 10 if r in {"10", "J", "Q", "K"} else (11 if r == "A" else int(r))
        if val_approx >= 8:
            return f"荷官{pname}偷瞄了一眼牌堆顶，坏笑着轻哼：『下一张牌面可不小哦，自己掂量着点~』"
        return f"荷官{pname}瞄了一眼牌堆顶，轻轻朝你眨了下眼：『看着还挺温和的，要摸摸看吗？』"
    if roll < (0.48 + playful_boost):
        state["tricks_used"] = 1
        # Fair top-2 deck cut before drawing
        deck[-1], deck[-2] = deck[-2], deck[-1]
        return f"荷官{pname}指尖在牌堆顶顺手悄悄切了一张牌，装作若无其事地咳了一声。"
    return ""


# ---------------------------------------------------------------------------
# Unified GameSession & Pillow Visualizer
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class GameSession:
    session_key: str
    umo: str
    game_type: str  # gomoku | reversi | blackjack
    opponent_id: str
    opponent_name: str
    status: str  # lobby | waiting_p2 | playing | player_win | bot_win | draw | finished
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
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_game_board(session: GameSession, out_dir: Path, *, persona_name: str = "") -> str:
    """Render high-contrast board/multiplayer card table PNG using Pillow."""
    if Image is None or ImageDraw is None:
        return ""
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha1(session.session_key.encode("utf-8")).hexdigest()[:12]
    out_path = out_dir / f"{session.game_type}_{slug}.png"

    font_title = _load_font(21, bold=True)
    font_sub = _load_font(14, bold=False)
    font_coord = _load_font(14, bold=True)
    font_card = _load_font(18, bold=True)

    st = session.state or {}
    pname = (persona_name or str(st.get("persona_name") or "星伴")).strip()
    mode = str(st.get("mode") or "pve")

    if session.game_type == "gomoku":
        w, h = 640, 725
        img = Image.new("RGB", (w, h), (22, 26, 44))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 68], fill=(30, 35, 62))
        diff_zh = {"normal": "普通档", "hard": "进阶档", "master": "大师档"}.get(str(st.get("difficulty") or "hard"), "进阶档")
        if mode == "pvp":
            mode_tag = f"和群友对战 · PVP (裁判:{pname})"
        elif mode in {"vs_xinglan", "vs_companion"}:
            mode_tag = f"和{pname}对战"
        else:
            mode_tag = f"和脚本对战 · {diff_zh}"
        p1_name = str(st.get("p1_name") or session.opponent_name)
        p2_name = str(st.get("p2_name") or ("待应战" if session.status == "waiting_p2" else ("博弈脚本" if mode == "vs_bot" else pname)))
        turn_side = int(st.get("turn_side", 1) or 1)
        turn_label = (
            "等待群友应战"
            if session.status == "waiting_p2"
            else (
                f"当前行棋: {'暖金·'+p1_name if turn_side == 1 else '蓝紫·'+p2_name}"
                if session.status == "playing"
                else f"终局 ({session.status})"
            )
        )
        draw.text((22, 10), f"{pname}游戏角 · 五子棋 [{mode_tag}]", fill=(240, 244, 255), font=font_title)
        draw.text((22, 40), f"金: {p1_name}  vs  紫: {p2_name}  |  {turn_label}", fill=(182, 198, 236), font=font_sub)

        margin_x, margin_y = 54, 98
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

        board = st.get("board") or []
        last_mv = st.get("last_move")
        win_line = st.get("win_line") or []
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

        footer = st.get("last_note") or "发送 `%下棋 坐标`（如 `%下棋 H8`）或 `%下棋 提示`"
        draw.text((22, h - 42), footer[:60], fill=(210, 220, 245), font=font_sub)

    elif session.game_type == "reversi":
        w, h = 580, 665
        img = Image.new("RGB", (w, h), (22, 26, 44))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 68], fill=(30, 35, 62))
        board = st.get("board") or []
        p_cnt = sum(1 for row in board for v in row if v == PLAYER_STONE)
        b_cnt = sum(1 for row in board for v in row if v == BOT_STONE)
        p1_name = str(st.get("p1_name") or session.opponent_name)
        p2_name = str(st.get("p2_name") or ("待应战" if session.status == "waiting_p2" else pname))
        turn_side = int(st.get("turn_side", 1) or 1)
        draw.text((22, 10), f"{pname}游戏角 · 黑白棋 [{'与群友对战' if mode == 'pvp' else f'与{pname}对战'}]", fill=(240, 244, 255), font=font_title)
        draw.text((22, 40), f"金({p1_name}): {p_cnt}  紫({p2_name}): {b_cnt}  |  {session.status}", fill=(182, 198, 236), font=font_sub)

        margin_x, margin_y = 58, 98
        cell = 58
        board_w = cell * REVERSI_SIZE
        draw.rounded_rectangle([margin_x - 16, margin_y - 16, margin_x + board_w + 16, margin_y + board_w + 16], radius=10, fill=(32, 98, 72), outline=(22, 64, 48), width=3)

        legal_color = PLAYER_STONE if (mode == "pve" or turn_side == 1) else BOT_STONE
        legal = set(tuple(pt) for pt in _reversi_legal_moves(board, legal_color)) if session.status == "playing" else set()
        last_mv = st.get("last_move")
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

        footer = st.get("last_note") or "金圈为可落点，发送 `%黑白棋 坐标`"
        draw.text((22, h - 42), footer[:56], fill=(210, 220, 245), font=font_sub)

    else:  # multiplayer or solo blackjack
        players = list(st.get("players") or [])
        bj_mode = str(st.get("bj_mode") or "xinglan_dealer")
        bot_cards = list(st.get("bot_cards") or [])
        reveal = session.status not in {"playing", "lobby"}

        # Separate dealer row vs non-dealer seats
        dealer_name = f"{pname} (庄家)"
        dealer_cards = bot_cards
        seats = players
        if bj_mode == "gm_player_dealer":
            d_seat = next((p for p in players if p.get("is_dealer")), None)
            if d_seat is not None:
                dealer_name = f"{d_seat.get('name', '?')} (抽中坐庄 · 荷官GM:{pname})"
                dealer_cards = list(d_seat.get("cards") or [])
                seats = [p for p in players if not p.get("is_dealer")]
            else:
                dealer_name = f"等待抽庄中（荷官GM: {pname}）"
                dealer_cards = []

        rows_needed = 1 + max(1, (len(seats) + 1) // 2)
        w = 720
        h = max(440, 175 + rows_needed * 140)
        img = Image.new("RGB", (w, h), (18, 68, 48))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, 64], fill=(24, 34, 52))
        mode_zh = (
            f"{pname}发牌抽庄多人桌"
            if bj_mode in {"gm_player_dealer", "multi_gm_player_dealer"}
            else (f"{pname}坐庄多人桌" if bool(st.get("allow_multi_join", True)) else f"和{pname} 1v1 对战")
        )
        draw.text((22, 10), f"{pname}游戏角 · 茶水角 21 点 [{mode_zh}]", fill=(240, 244, 255), font=font_title)
        draw.text((22, 38), f"在座人数: {len(players)}   |   状态: {session.status}", fill=(182, 198, 236), font=font_sub)

        # Draw Dealer Section
        if dealer_cards:
            shown_d = dealer_cards if reveal else (dealer_cards[:1] + ["??"] * max(0, len(dealer_cards) - 1))
            dv = _hand_value(dealer_cards) if reveal else _hand_value(dealer_cards[:1])
            draw.text((26, 78), f"庄家 · {dealer_name} ({dv if reveal else f'{dv}+?'}点)", fill=(225, 248, 234), font=font_sub)
            for idx, c in enumerate(shown_d[:6]):
                x0, y0 = 26 + idx * 78, 104
                is_hid = c == "??"
                draw.rounded_rectangle([x0, y0, x0 + 68, y0 + 96], radius=7, fill=(66, 72, 138) if is_hid else (252, 250, 245), outline=(220, 220, 230), width=2)
                txt = "?" if is_hid else c
                col = (225, 230, 255) if is_hid else ((205, 42, 52) if c[:1] in {"♥", "♦"} else (28, 32, 48))
                draw.text((x0 + 12, y0 + 34), txt, fill=col, font=font_card)
        else:
            draw.text((26, 94), f"牌桌准备中：{dealer_name}（发送 `%21点 上桌` 加入，满2人发 `%21点 发牌`）", fill=(225, 248, 234), font=font_sub)

        # Draw Seated Players (2 columns)
        base_y = 220
        for idx, p in enumerate(seats[:6]):
            col_i = idx % 2
            row_i = idx // 2
            sx = 26 + col_i * 345
            sy = base_y + row_i * 140
            cards = list(p.get("cards") or [])
            pv = _hand_value(cards) if cards else 0
            st_p = str(p.get("status") or "playing")
            res_p = str(p.get("result") or "")
            tag = res_p or st_p
            draw.text((sx, sy), f"{p.get('name', '?')} ({pv}点) [{tag}]", fill=(255, 238, 190), font=font_sub)
            for ci, c in enumerate(cards[:5]):
                x0, y0 = sx + ci * 64, sy + 24
                draw.rounded_rectangle([x0, y0, x0 + 56, y0 + 84], radius=6, fill=(252, 250, 245), outline=(245, 205, 115), width=2)
                col = (205, 42, 52) if c[:1] in {"♥", "♦"} else (28, 32, 48)
                draw.text((x0 + 8, y0 + 28), c, fill=col, font=font_card)

        gm_note = str(st.get("gm_note") or "")
        footer = gm_note or str(st.get("last_note") or "发送 `%21点 要牌` / `%21点 停牌` / `%21点 上桌`")
        draw.text((22, h - 38), footer[:64], fill=(215, 238, 224), font=font_sub)

    img.save(str(out_path), format="PNG")
    return str(out_path)


class GameCornerEngine:
    """Authoritative multi-mode board & card game state machine."""

    @staticmethod
    def start_game(
        *,
        umo: str,
        game_type: str,
        opponent_id: str,
        opponent_name: str,
        render_dir: Path,
        mode: str = "pve",
        difficulty: str = "hard",
        bj_mode: str = "xinglan_dealer",
        player2_id: str = "",
        player2_name: str = "",
        lobby_only: bool = False,
        persona_name: str = "星伴",
    ) -> tuple[GameSession, str]:
        pname = (persona_name or "星伴").strip()
        gt = (game_type or "gomoku").strip().lower()
        if gt in {"五子棋", "gomoku"}:
            gt = "gomoku"
            raw_m = (mode or "vs_xinglan").strip().lower()
            m = "pvp" if raw_m == "pvp" else ("vs_bot" if raw_m in {"vs_bot", "bot", "script", "pve"} else "vs_xinglan")
            diff = difficulty if difficulty in {"normal", "hard", "master"} else "hard"
            board = [[EMPTY for _ in range(GOMOKU_SIZE)] for _ in range(GOMOKU_SIZE)]
            if m == "pvp" and not player2_id:
                status = "waiting_p2"
                note = f"{opponent_name} 摆下了五子棋擂台！发送 `%五子棋 应战` 即可接招。"
                msg = note
            else:
                status = "playing"
                p2n = player2_name if m == "pvp" else (f"脚本({diff})" if m == "vs_bot" else pname)
                note = f"开局！{opponent_name}(暖金) 先手 vs {p2n}(蓝紫)"
                msg = f"五子棋开局啦（{note}）！发送 `%下棋 H8` 落子，随时可 `%下棋 提示` 求助。"
            state = {
                "persona_name": pname,
                "mode": m,
                "difficulty": diff,
                "p1_id": opponent_id,
                "p1_name": opponent_name,
                "p2_id": player2_id if m == "pvp" else ("bot_script" if m == "vs_bot" else "bot_companion"),
                "p2_name": player2_name if m == "pvp" else (f"脚本({diff})" if m == "vs_bot" else pname),
                "turn_side": 1,
                "board": board,
                "ply": 0,
                "last_move": None,
                "win_line": [],
                "last_note": note,
            }
        elif gt in {"黑白棋", "reversi", "othello"}:
            gt = "reversi"
            m = "pvp" if mode == "pvp" else "vs_xinglan"
            board = [[EMPTY for _ in range(REVERSI_SIZE)] for _ in range(REVERSI_SIZE)]
            board[3][3] = BOT_STONE
            board[3][4] = PLAYER_STONE
            board[4][3] = PLAYER_STONE
            board[4][4] = BOT_STONE
            if m == "pvp" and not player2_id:
                status = "waiting_p2"
                note = f"{opponent_name} 发起了黑白棋擂台！发送 `%黑白棋 应战` 接招。"
                msg = note
            else:
                status = "playing"
                note = "黑白棋开局！金圈为合法落点。"
                msg = "黑白棋开局啦！图上金色虚线圈是可落点，发送 `%黑白棋 D3` 即可落子。"
            state = {
                "persona_name": pname,
                "mode": m,
                "p1_id": opponent_id,
                "p1_name": opponent_name,
                "p2_id": player2_id if m == "pvp" else "bot_companion",
                "p2_name": player2_name if m == "pvp" else pname,
                "turn_side": 1,
                "board": board,
                "ply": 0,
                "last_move": None,
                "last_note": note,
            }
        else:
            gt = "blackjack"
            raw_bm = (bj_mode or "solo_1v1").strip().lower()
            if raw_bm in {"gm_player_dealer", "multi_gm_player_dealer"}:
                bm = "gm_player_dealer"
                allow_multi = True
                lobby_only = True
            elif raw_bm in {"multi_xinglan_dealer", "xinglan_dealer", "multi_companion_dealer", "companion_dealer"} and lobby_only:
                bm = "xinglan_dealer"
                allow_multi = True
            elif raw_bm in {"multi_xinglan_dealer", "multi_companion_dealer"}:
                bm = "xinglan_dealer"
                allow_multi = True
                lobby_only = True
            else:
                # Strict 1v1 duel vs companion
                bm = "xinglan_dealer"
                allow_multi = False
                lobby_only = False

            if lobby_only:
                status = "lobby"
                players = [
                    {
                        "id": opponent_id,
                        "name": opponent_name,
                        "cards": [],
                        "status": "wait_join",
                        "is_dealer": False,
                        "result": "",
                    }
                ]
                mode_zh = f"{pname}GM发牌·抽群友坐庄" if bm == "gm_player_dealer" else f"{pname}坐庄·多人同桌"
                note = f"{opponent_name} 开启了 21 点[{mode_zh}]！群友发 `%21点 上桌` 加入，够人后发 `%21点 发牌`。"
                state = {
                    "persona_name": pname,
                    "mode": "multi",
                    "bj_mode": bm,
                    "allow_multi_join": allow_multi,
                    "deck": _new_deck(),
                    "players": players,
                    "bot_cards": [],
                    "tricks_used": 0,
                    "gm_note": "",
                    "last_note": note,
                }
                msg = note
            else:
                # 1v1 instant start vs XingLan
                deck = _new_deck()
                p_cards = [deck.pop(), deck.pop()]
                b_cards = [deck.pop(), deck.pop()]
                pv = _hand_value(p_cards)
                p_stat = "blackjack" if pv == 21 else "playing"
                status = "playing"
                players = [
                    {
                        "id": opponent_id,
                        "name": opponent_name,
                        "cards": p_cards,
                        "status": p_stat,
                        "is_dealer": False,
                        "result": "",
                    }
                ]
                note = "1v1 牌局发牌完成！发送 `%21点 要牌` / `%21点 停牌`。"
                if pv == 21:
                    _, r_msg, r_sess = GameCornerEngine._resolve_blackjack_table(
                        GameSession(
                            session_key=f"{umo}:blackjack",
                            umo=umo,
                            game_type="blackjack",
                            opponent_id=opponent_id,
                            opponent_name=opponent_name,
                            status="playing",
                            state={
                                "mode": "solo_1v1",
                                "bj_mode": "xinglan_dealer",
                                "allow_multi_join": False,
                                "deck": deck,
                                "players": players,
                                "bot_cards": b_cards,
                                "tricks_used": 0,
                                "gm_note": "",
                                "last_note": note,
                            },
                            updated_at=time.time(),
                        ),
                        render_dir=render_dir,
                    )
                    return r_sess, r_msg
                state = {
                    "mode": "solo_1v1",
                    "bj_mode": "xinglan_dealer",
                    "allow_multi_join": False,
                    "deck": deck,
                    "players": players,
                    "bot_cards": b_cards,
                    "tricks_used": 0,
                    "gm_note": "",
                    "last_note": note,
                }
                msg = note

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
        sess.last_image_path = render_game_board(sess, render_dir)
        return sess, msg

    @staticmethod
    def join_pvp_or_table(
        sess: GameSession,
        *,
        actor_id: str,
        actor_name: str,
        render_dir: Path,
    ) -> tuple[bool, str, GameSession]:
        st = sess.state
        if sess.game_type in {"gomoku", "reversi"}:
            if sess.status != "waiting_p2":
                return False, "当前这局不需要再应战啦。", sess
            if actor_id == str(st.get("p1_id") or ""):
                return False, "不能自己跟自己应战哦，等另一位群友发送 `应战` 吧~", sess
            st["p2_id"] = actor_id
            st["p2_name"] = actor_name
            st["turn_side"] = 1
            sess.status = "playing"
            st["last_note"] = f"{actor_name} 应战成功！由暖金({st.get('p1_name')})先手落子。"
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, st["last_note"], sess

        # blackjack join seat
        pname = str(st.get("persona_name") or "星伴")
        if not bool(st.get("allow_multi_join", True)):
            return False, f"这一局是「和{pname} 1v1 对战」专场哦，想要多人同桌请另开 `%21点 多人` 或 `%21点 抽庄`~", sess
        players: list[dict[str, Any]] = list(st.get("players") or [])
        if any(str(p.get("id")) == actor_id for p in players):
            return False, f"{actor_name} 已经在牌桌上了~", sess
        if len(players) >= 5:
            return False, "牌桌已经坐满 5 个人啦，等下一局吧~", sess
        if sess.status == "lobby":
            players.append({"id": actor_id, "name": actor_name, "cards": [], "status": "wait_join", "is_dealer": False, "result": ""})
            st["players"] = players
            st["last_note"] = f"{actor_name} 上桌了（共 {len(players)} 人）；发 `%21点 发牌` 即可开局！"
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, st["last_note"], sess
        if sess.status == "playing" and st.get("bj_mode") == "xinglan_dealer":
            deck = st.get("deck") or _new_deck()
            cards = [deck.pop(), deck.pop()]
            pv = _hand_value(cards)
            players.append({"id": actor_id, "name": actor_name, "cards": cards, "status": "blackjack" if pv == 21 else "playing", "is_dealer": False, "result": ""})
            st["deck"] = deck
            st["players"] = players
            st["last_note"] = f"{actor_name} 顺势上桌摸了两张牌（{pv}点）！"
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, st["last_note"], sess
        return False, "当前对局已进入结算阶段，发送 `%21点 新局` 开启新桌吧。", sess

    @staticmethod
    def deal_blackjack_table(
        sess: GameSession,
        *,
        render_dir: Path,
        mood_summary: str = "",
    ) -> tuple[bool, str, GameSession]:
        if sess.game_type != "blackjack":
            return False, "只有 21 点需要发牌。", sess
        st = sess.state
        players: list[dict[str, Any]] = list(st.get("players") or [])
        bm = str(st.get("bj_mode") or "xinglan_dealer")
        if bm == "gm_player_dealer" and len(players) < 2:
            return False, "GM 抽庄模式至少需要 2 位玩家上桌（请先发送 `%21点 上桌`）！", sess

        deck = _new_deck()
        pname = str(st.get("persona_name") or "星伴")
        dealer_name = pname
        if bm == "gm_player_dealer":
            chosen = random.randrange(len(players))
            for i, p in enumerate(players):
                p["is_dealer"] = i == chosen
                p["cards"] = [deck.pop(), deck.pop()]
                pv = _hand_value(p["cards"])
                p["status"] = "dealer_wait" if p["is_dealer"] else ("blackjack" if pv == 21 else "playing")
                p["result"] = ""
            dealer_name = str(players[chosen]["name"])
            bot_cards: list[str] = []
        else:
            for p in players:
                p["is_dealer"] = False
                p["cards"] = [deck.pop(), deck.pop()]
                pv = _hand_value(p["cards"])
                p["status"] = "blackjack" if pv == 21 else "playing"
                p["result"] = ""
            bot_cards = [deck.pop(), deck.pop()]

        st["deck"] = deck
        st["players"] = players
        st["bot_cards"] = bot_cards
        st["tricks_used"] = 0
        gm_msg = ""
        if bm == "gm_player_dealer" and random.random() < 0.25:
            st["tricks_used"] = 1
            deck[-1], deck[-2] = deck[-2], deck[-1]
            gm_msg = f"荷官{pname}发完首轮牌后轻轻切了下牌底，嘴角勾了勾~"
        st["gm_note"] = gm_msg
        st["last_note"] = (
            f"发牌完成！本局由【{dealer_name}】坐庄，闲家请发 `%21点 要牌` / `%21点 停牌`。"
        )
        sess.status = "playing"
        sess.updated_at = time.time()
        # Check if everyone already finished (e.g. all natural blackjacks)
        if not any(p["status"] == "playing" for p in players):
            if bm == "xinglan_dealer":
                return GameCornerEngine._resolve_blackjack_table(sess, render_dir=render_dir)
            d_seat = next((p for p in players if p.get("is_dealer")), None)
            if d_seat is not None:
                d_seat["status"] = "playing"
                st["last_note"] = f"闲家全部停牌！现在轮到庄家【{dealer_name}】决策 `%21点 要牌` / `%21点 停牌`。"
        sess.last_image_path = render_game_board(sess, render_dir)
        return True, st["last_note"] + (f" ({gm_msg})" if gm_msg else ""), sess

    @staticmethod
    def _resolve_blackjack_table(sess: GameSession, *, render_dir: Path) -> tuple[bool, str, GameSession]:
        st = sess.state
        bm = str(st.get("bj_mode") or "xinglan_dealer")
        players: list[dict[str, Any]] = list(st.get("players") or [])
        deck = st.get("deck") or _new_deck()

        if bm == "gm_player_dealer":
            d_seat = next((p for p in players if p.get("is_dealer")), None)
            dv = _hand_value(d_seat["cards"]) if d_seat else 0
            dealer_name = str(d_seat["name"]) if d_seat else "庄家"
            d_bust = dv > 21
        else:
            b_cards = list(st.get("bot_cards") or [])
            while _hand_value(b_cards) < 17:
                if not deck:
                    deck = _new_deck()
                b_cards.append(deck.pop())
            st["bot_cards"] = b_cards
            dv = _hand_value(b_cards)
            dealer_name = str(st.get("persona_name") or "星伴")
            d_bust = dv > 21

        summary_bits: list[str] = []
        wins_p = 0
        wins_d = 0
        for p in players:
            if p.get("is_dealer"):
                p["result"] = f"庄家({dv}点{'爆' if d_bust else ''})"
                continue
            pv = _hand_value(p.get("cards") or [])
            if pv > 21:
                p["result"] = "爆牌负"
                wins_d += 1
            elif d_bust or pv > dv:
                p["result"] = "胜"
                wins_p += 1
            elif pv < dv:
                p["result"] = "负"
                wins_d += 1
            else:
                p["result"] = "平局"
            summary_bits.append(f"{p['name']}({pv}点:{p['result']})")

        if bm == "xinglan_dealer":
            sess.status = "player_win" if wins_p > wins_d else ("bot_win" if wins_d > wins_p else "draw")
        else:
            sess.status = "player_win" if wins_p >= wins_d else "bot_win"

        res_txt = f"开牌结算！庄家 {dealer_name}({dv}点{'爆牌' if d_bust else ''}) ｜ " + "、".join(summary_bits)
        st["deck"] = deck
        st["last_note"] = res_txt
        sess.updated_at = time.time()
        sess.last_image_path = render_game_board(sess, render_dir)
        return True, res_txt, sess

    @staticmethod
    def get_hint(
        sess: GameSession,
        *,
        mood_summary: str = "",
        slow_dirs: list[str] | None = None,
    ) -> str:
        """Compute board hint colored subtly by XingLan's current emotional mood."""
        gt = sess.game_type
        st = sess.state
        dirs = set(slow_dirs or [])
        playful_tease = "irritated" in dirs or "别扭" in mood_summary

        if gt == "gomoku":
            board = st.get("board") or []
            side = int(st.get("turn_side", 1) or 1)
            opp = BOT_STONE if side == PLAYER_STONE else PLAYER_STONE
            pt = _gomoku_ai_pick(board, difficulty="master", ai_color=side)
            coord = _fmt_coord(pt[0], pt[1])
            _, _, _ = _gomoku_point_detail(board, pt[0], pt[1], opp)
            danger = _gomoku_combo_point_score(board, pt[0], pt[1], opp) >= 10_000
            if playful_tease and st.get("mode") in {"pve", "vs_xinglan", "vs_companion"}:
                return f"哼，明明在跟我对弈还要问提示呀……呐，{coord} 那边看着挺关键的，自己决定下不下哦。"
            if danger:
                return f"盯紧一点！对面在 {coord} 附近已经攒出威胁棋型了，建议先落 {coord} 守住或反先~"
            return f"看这盘面的话，{coord} 的气口和延伸位最舒服，可以试试往 {coord} 落子。"

        if gt == "reversi":
            board = st.get("board") or []
            side = int(st.get("turn_side", 1) or 1)
            pt = _reversi_ai_pick(board, color=side)
            if pt is None:
                return "这手已经没有合法落点啦，会自动跳过回合~"
            coord = _fmt_coord(pt[0], pt[1])
            return f"按角落和边路权重来看，这步走 {coord} 最划算。"

        # blackjack
        players = list(st.get("players") or [])
        cur = next((p for p in players if p.get("status") == "playing"), None)
        if cur is None:
            return "牌桌还没开牌或已停牌，看看是否要发牌或新开一局~"
        pv = _hand_value(cur.get("cards") or [])
        if pv <= 11:
            return f"{cur.get('name')} 现在才 {pv} 点，绝对不会爆，放心要一张牌吧！"
        if pv >= 17:
            return f"{cur.get('name')} 已经有 {pv} 点了，停牌比较稳妥哦。"
        return f"{cur.get('name')} 目前 {pv} 点卡在中间区，想拼一把可以再要一张，保守就直接停牌。"

    @staticmethod
    def gomoku_top_candidates(board: list[list[int]], *, ai_color: int = BOT_STONE, limit: int = 6) -> list[str]:
        """Expose top tactical candidate coordinates so XingLan LLM (vs_xinglan) can pick cleanly."""
        cands = _gomoku_candidates(board, radius=2)
        opp = PLAYER_STONE if ai_color == BOT_STONE else BOT_STONE
        ranked = sorted(
            cands,
            key=lambda pt: (
                _gomoku_combo_point_score(board, pt[0], pt[1], ai_color) * 1.35
                + _gomoku_combo_point_score(board, pt[0], pt[1], opp) * 1.15
                + (10.0 - (abs(pt[0] - 7) + abs(pt[1] - 7)) * 0.5)
            ),
            reverse=True,
        )
        return [_fmt_coord(x, y) for x, y in ranked[:limit]]

    @staticmethod
    def apply_move(
        sess: GameSession,
        *,
        move: str,
        actor_id: str = "",
        actor_name: str = "朋友",
        render_dir: Path,
        mood_summary: str = "",
        bot_override_coord: str = "",
    ) -> tuple[bool, str, GameSession]:
        mv = (move or "").strip()
        low = mv.lower()

        if low in {"应战", "接招", "加入", "上桌", "join"}:
            return GameCornerEngine.join_pvp_or_table(
                sess, actor_id=actor_id or "guest", actor_name=actor_name or "朋友", render_dir=render_dir
            )

        if sess.game_type == "blackjack":
            st = sess.state
            if low in {"发牌", "开牌发牌", "抽庄", "deal"} and sess.status == "lobby":
                return GameCornerEngine.deal_blackjack_table(sess, render_dir=render_dir, mood_summary=mood_summary)
            if sess.status == "lobby":
                return False, "牌桌还在等大家 `%21点 上桌` 呢，坐齐后发 `%21点 发牌` 就能开始！", sess
            if sess.status != "playing":
                return False, "这局 21 点已经结算啦，发 `%21点 新局` 或 `%21点 抽庄` 开新桌~", sess

            players: list[dict[str, Any]] = list(st.get("players") or [])
            bm = str(st.get("bj_mode") or "xinglan_dealer")
            if low in {"开牌", "全部开牌", "showdown"}:
                return GameCornerEngine._resolve_blackjack_table(sess, render_dir=render_dir)

            # Find target player by actor_id (fallback to first playing seat if single player)
            seat = next((p for p in players if str(p.get("id")) == actor_id), None)
            if seat is None and len(players) == 1:
                seat = players[0]
            if seat is None:
                return False, f"{actor_name} 你还没坐在这桌上呢，可发 `%21点 上桌` 加入！", sess

            # In gm_player_dealer mode, non-dealers act before dealer acts
            if bm == "gm_player_dealer" and seat.get("is_dealer"):
                still_idle = [p for p in players if not p.get("is_dealer") and p.get("status") == "playing"]
                if still_idle:
                    return False, f"还没轮到庄家呢，先等闲家（{still_idle[0]['name']}）要完或停牌吧。", sess
            if seat.get("status") not in {"playing", "dealer_wait"}:
                return False, f"{seat.get('name')} 你这手已经 {seat.get('status')} 啦，等其他玩家结束~", sess

            deck = st.get("deck") or _new_deck()
            gm_whisper = ""
            if low in {"hit", "要牌", "要", "摸牌", "h"}:
                gm_whisper = _maybe_apply_fair_gm_trick(
                    st, deck=deck, actor_cards=seat["cards"], mood_summary=mood_summary
                )
                if not deck:
                    deck = _new_deck()
                card = deck.pop()
                seat["cards"].append(card)
                pv = _hand_value(seat["cards"])
                if pv > 21:
                    seat["status"] = "bust"
                    note = f"{seat['name']} 摸到 {card} 共 {pv} 点爆牌了！"
                elif pv == 21:
                    seat["status"] = "stand"
                    note = f"{seat['name']} 摸到 {card} 刚好 21 点自动停牌！"
                else:
                    note = f"{seat['name']} 摸到 {card}（当前 {pv} 点）。"
                st["deck"] = deck
                st["gm_note"] = gm_whisper
                st["last_note"] = note
            elif low in {"stand", "停牌", "停", "s"}:
                seat["status"] = "stand"
                pv = _hand_value(seat["cards"])
                note = f"{seat['name']} 选择停牌（{pv}点）。"
                st["last_note"] = note
            else:
                return False, "21点指令请用 `上桌` / `发牌` / `要牌` / `停牌` / `开牌`。", sess

            # Check table progression
            if bm == "xinglan_dealer":
                if not any(p.get("status") == "playing" for p in players):
                    return GameCornerEngine._resolve_blackjack_table(sess, render_dir=render_dir)
            else:
                non_dealers_left = [p for p in players if not p.get("is_dealer") and p.get("status") == "playing"]
                d_seat = next((p for p in players if p.get("is_dealer")), None)
                if not non_dealers_left:
                    if d_seat is not None and d_seat.get("status") == "dealer_wait":
                        d_seat["status"] = "playing"
                        st["last_note"] += f" 闲家全部结束，现在轮到庄家【{d_seat['name']}】要牌或停牌！"
                    elif d_seat is not None and d_seat.get("status") in {"stand", "bust"}:
                        return GameCornerEngine._resolve_blackjack_table(sess, render_dir=render_dir)

            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            out_msg = st["last_note"] + (f"\n{gm_whisper}" if gm_whisper else "")
            return True, out_msg, sess

        # Gomoku & Reversi
        if sess.status == "waiting_p2":
            return False, "这盘擂台还在等第二位玩家发送 `应战` 呢！", sess
        if sess.status != "playing":
            return False, "本局已经分出胜负了，发送「重开 / 新局」可以再开一局~", sess

        st = sess.state
        mode = str(st.get("mode") or "pve")
        turn_side = int(st.get("turn_side", 1) or 1)
        if mode == "pvp" and actor_id:
            expected_id = str(st.get("p1_id") if turn_side == 1 else st.get("p2_id"))
            expected_name = str(st.get("p1_name") if turn_side == 1 else st.get("p2_name"))
            if actor_id != expected_id:
                return False, f"现在轮到 {expected_name} 落子哦，旁观的小伙伴稍安勿躁~", sess

        if sess.game_type == "gomoku":
            pt = _parse_coord(mv, GOMOKU_SIZE)
            if pt is None:
                return False, "坐标格式无效，请用 A1~O15（例如 H8）。", sess
            x, y = pt
            board = st["board"]
            if board[y][x] != EMPTY:
                return False, f"{_fmt_coord(x, y)} 已经有棋子啦，换个空位吧。", sess
            cur_color = PLAYER_STONE if turn_side == 1 else BOT_STONE
            board[y][x] = cur_color
            st["ply"] = int(st.get("ply", 0)) + 1
            st["last_move"] = [x, y]

            win_line = _gomoku_check_win(board, x, y, cur_color)
            if win_line:
                st["win_line"] = win_line
                if mode == "pvp":
                    winner_n = st.get("p1_name") if turn_side == 1 else st.get("p2_name")
                    sess.status = "finished"
                    st["last_note"] = f"恭喜 {winner_n} 落子 {_fmt_coord(x, y)} 连五获胜！"
                else:
                    sess.status = "player_win"
                    st["last_note"] = f"{sess.opponent_name} 落子 {_fmt_coord(x, y)} 连五获胜！"
                sess.updated_at = time.time()
                sess.last_image_path = render_game_board(sess, render_dir)
                return True, st["last_note"], sess

            if st["ply"] >= GOMOKU_SIZE * GOMOKU_SIZE:
                sess.status = "draw"
                st["last_note"] = "棋盘已满，本局和棋！"
                sess.updated_at = time.time()
                sess.last_image_path = render_game_board(sess, render_dir)
                return True, st["last_note"], sess

            if mode == "pvp":
                st["turn_side"] = 2 if turn_side == 1 else 1
                nxt_name = st.get("p1_name") if st["turn_side"] == 1 else st.get("p2_name")
                mover = st.get("p1_name") if turn_side == 1 else st.get("p2_name")
                st["last_note"] = f"{mover} 落 {_fmt_coord(x, y)} → 轮到 {nxt_name}"
                sess.updated_at = time.time()
                sess.last_image_path = render_game_board(sess, render_dir)
                return True, st["last_note"], sess

            # AI or XingLan response
            if mode == "vs_xinglan":
                bx, by = None, None
                if bot_override_coord:
                    parsed_ov = _parse_coord(bot_override_coord, GOMOKU_SIZE)
                    if parsed_ov is not None and board[parsed_ov[1]][parsed_ov[0]] == EMPTY:
                        bx, by = parsed_ov
                if bx is None or by is None:
                    bx, by = _gomoku_ai_pick(board, difficulty="hard", ai_color=BOT_STONE)
                actor_tag = str(st.get("persona_name") or "星伴")
            else:
                diff = str(st.get("difficulty") or "hard")
                bx, by = _gomoku_ai_pick(board, difficulty=diff, ai_color=BOT_STONE)
                actor_tag = f"脚本({diff})"
            board[by][bx] = BOT_STONE
            st["ply"] += 1
            st["last_move"] = [bx, by]
            bot_win = _gomoku_check_win(board, bx, by, BOT_STONE)
            if bot_win:
                sess.status = "bot_win"
                st["win_line"] = bot_win
                st["last_note"] = f"{actor_tag}落子 {_fmt_coord(bx, by)} 连五获胜！"
                msg = f"你落子 {_fmt_coord(x, y)}；{actor_tag}落在 {_fmt_coord(bx, by)} 连成五子啦~"
            else:
                st["last_note"] = f"你落 {_fmt_coord(x, y)} → {actor_tag}应 {_fmt_coord(bx, by)}"
                msg = f"你落子 {_fmt_coord(x, y)}，{actor_tag}回手落在 {_fmt_coord(bx, by)}，轮到你啦。"
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, msg, sess

        # Reversi
        pt = _parse_coord(mv, REVERSI_SIZE)
        if pt is None:
            return False, "坐标格式无效，请用 A1~H8（例如 D3）。", sess
        x, y = pt
        board = st["board"]
        cur_color = PLAYER_STONE if turn_side == 1 else BOT_STONE
        flips = _reversi_flips(board, x, y, cur_color)
        if not flips:
            return False, f"{_fmt_coord(x, y)} 不能夹住任何棋子，请挑图上金色圆圈标出的合法位置。", sess
        board[y][x] = cur_color
        for fx, fy in flips:
            board[fy][fx] = cur_color
        st["last_move"] = [x, y]

        if mode == "pvp":
            other = 2 if turn_side == 1 else 1
            other_col = BOT_STONE if other == 2 else PLAYER_STONE
            if _reversi_legal_moves(board, other_col):
                st["turn_side"] = other
                nxt_n = st.get("p1_name") if other == 1 else st.get("p2_name")
                note = f"落子 {_fmt_coord(x, y)} 翻{len(flips)}子 → 轮到 {nxt_n}"
            elif _reversi_legal_moves(board, cur_color):
                cur_n = st.get("p1_name") if turn_side == 1 else st.get("p2_name")
                note = f"落子 {_fmt_coord(x, y)}，对方无子可下继续由 {cur_n} 落子"
            else:
                p_cnt = sum(1 for r in board for v in r if v == PLAYER_STONE)
                b_cnt = sum(1 for r in board for v in r if v == BOT_STONE)
                sess.status = "finished"
                note = f"终局 金{p_cnt}:紫{b_cnt}！"
            st["last_note"] = note
            sess.updated_at = time.time()
            sess.last_image_path = render_game_board(sess, render_dir)
            return True, note, sess

        pname = str(st.get("persona_name") or "星伴")
        notes = [f"你落 {_fmt_coord(x, y)}(翻{len(flips)}子)"]
        while True:
            bm = _reversi_ai_pick(board, color=BOT_STONE)
            if bm is not None:
                bx, by = bm
                bflips = _reversi_flips(board, bx, by, BOT_STONE)
                board[by][bx] = BOT_STONE
                for fx, fy in bflips:
                    board[fy][fx] = BOT_STONE
                st["last_move"] = [bx, by]
                notes.append(f"{pname}落 {_fmt_coord(bx, by)}(翻{len(bflips)}子)")
                if _reversi_legal_moves(board, PLAYER_STONE) or not _reversi_legal_moves(board, BOT_STONE):
                    break
                notes.append("你暂无合法落点自动跳过")
            else:
                if not _reversi_legal_moves(board, PLAYER_STONE):
                    break
                notes.append(f"{pname}无子可下跳过")
                break

        p_cnt = sum(1 for r in board for v in r if v == PLAYER_STONE)
        b_cnt = sum(1 for r in board for v in r if v == BOT_STONE)
        if not _reversi_legal_moves(board, PLAYER_STONE) and not _reversi_legal_moves(board, BOT_STONE):
            sess.status = "player_win" if p_cnt > b_cnt else ("bot_win" if b_cnt > p_cnt else "draw")
            notes.append(f"终局 {p_cnt}:{b_cnt}")
        st["last_note"] = " | ".join(notes[-2:])
        sess.updated_at = time.time()
        sess.last_image_path = render_game_board(sess, render_dir)
        return True, f"{st['last_note']}（当前比分 金{p_cnt}:紫{b_cnt}）", sess

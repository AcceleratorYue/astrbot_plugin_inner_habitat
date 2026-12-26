from __future__ import annotations

import sys
import tempfile
import unittest
try:
    from PIL import Image as _PILImg
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import resolve_extractor_provider, resolve_game_provider  # noqa: E402
from core.game_corner import (  # noqa: E402
    BOT_STONE,
    GAME_RULES_MARKDOWN,
    PLAYER_STONE,
    GameCornerEngine,
    _gomoku_ai_pick,
    _gomoku_check_win,
    _reversi_legal_moves,
    get_rules_text,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.nl_interaction import parse_game_percent_command  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV13GameCorner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.gm.rebuild_projections()
        self.tools = SpaceToolsService(self.store, self.gm)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_plain_text_rules_file_and_percent_commands(self) -> None:
        self.assertTrue(self.gm.game_rules_file.is_file())
        rules_md = self.gm.game_rules_file.read_text(encoding="utf-8")
        self.assertIn("星海五子棋", rules_md)
        self.assertIn("星海黑白棋", rules_md)
        self.assertIn("21 点", rules_md)
        self.assertIn("游戏角规则.md", self.gm.glance_file.read_text(encoding="utf-8"))

        self.assertEqual(parse_game_percent_command("%下棋 H8"), ("start_or_move", "gomoku", "H8"))
        self.assertEqual(parse_game_percent_command("%黑白棋 D3"), ("start_or_move", "reversi", "D3"))
        self.assertEqual(parse_game_percent_command("%21点 要牌"), ("start_or_move", "blackjack", "要牌"))
        self.assertEqual(parse_game_percent_command("%游戏规则 五子棋"), ("rules", "五子棋", ""))
        self.assertIn("15×15", get_rules_text("gomoku"))

    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_02_gomoku_play_win_render_and_projector(self) -> None:
        class _FakeEv:
            def __init__(self) -> None:
                self._ex = {}

            def get_extra(self, k, d=None):
                return self._ex.get(k, d)

            def set_extra(self, k, v):
                self._ex[k] = v

        ev = _FakeEv()
        umo = "napcat:GroupMessage:751966"
        ok, msg, img_p = self.tools.play_board_game(
            action="start_or_move",
            game_type="gomoku",
            move="H8",
            umo=umo,
            actor_id="u_fish",
            actor_name="小鱼",
            event=ev,
        )
        self.assertTrue(ok, msg)
        self.assertTrue(Path(img_p).is_file())
        self.assertEqual(Path(img_p).read_bytes()[:4], b"\x89PNG")
        self.assertEqual(ev.get_extra("_habitat_pending_images"), [img_p])

        # Reject duplicate stone on H8
        ok_dup, msg_dup, _ = self.tools.play_board_game(
            action="move", game_type="gomoku", move="H8", umo=umo, actor_id="u_fish", actor_name="小鱼"
        )
        self.assertFalse(ok_dup)
        self.assertIn("已经有棋子", msg_dup)

        # Projector reminds XingLan that an active board game is on the table in this umo
        proj = Projector(self.store, max_chars=460)
        ctx_txt, _ = proj.build_context_text(
            actor_id="u_fish", actor_name="小鱼", is_group=True, current_umo=umo
        )
        self.assertIn("眼前棋桌", ctx_txt)
        self.assertIn("五子棋", ctx_txt)

        # Seed 4-in-a-row and complete 5-in-a-row win -> updates game_stats & peer open_loop!
        sess = self.store.get_game_session(umo, "gomoku")
        assert sess is not None
        for col in range(4):
            sess.state["board"][0][col] = PLAYER_STONE
        sess.state["board"][0][4] = 0
        self.store.save_game_session(sess)
        ok_win, msg_win, win_img = self.tools.play_board_game(
            action="move", game_type="gomoku", move="E1", umo=umo, actor_id="u_fish", actor_name="小鱼"
        )
        self.assertTrue(ok_win, msg_win)
        self.assertIn("连五获胜", msg_win)
        self.assertTrue(Path(win_img).is_file())
        self.assertEqual(self.store.get_game_stats()["player_wins"], 1)
        peer = self.store.get_peer_context(umo, "u_fish")
        self.assertTrue(any("五子棋" in lp["summary"] for lp in (peer or {}).get("open_loops", [])))

    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_03_reversi_and_blackjack_engines(self) -> None:
        # 1. Reversi legal move & stone flipping + Pillow PNG
        umo = "napcat:FriendMessage:10001"
        ok_r, msg_r, img_r = self.tools.play_board_game(
            action="start_or_move", game_type="reversi", move="D3", umo=umo, actor_id="10001", actor_name="主人"
        )
        self.assertTrue(ok_r, msg_r)
        self.assertTrue(Path(img_r).is_file())
        self.assertEqual(Path(img_r).read_bytes()[:4], b"\x89PNG")

        # 2. Blackjack start -> hit / stand -> finishes cleanly & renders PNG
        import random as _rnd

        _rnd.seed(2026)
        ok_b, msg_b, img_b = self.tools.play_board_game(
            action="start", game_type="blackjack", umo=umo, actor_id="10001", actor_name="主人"
        )
        self.assertTrue(ok_b, msg_b)
        self.assertTrue(Path(img_b).is_file())
        if "已经结算" not in msg_b and "直接拿下" not in msg_b and "胜" not in msg_b and "平局" not in msg_b:
            ok_s, msg_s, img_s = self.tools.play_board_game(
                action="move", game_type="blackjack", move="停牌", umo=umo, actor_id="10001", actor_name="主人"
            )
            self.assertTrue(ok_s, msg_s)
            self.assertTrue(Path(img_s).is_file())
        self.assertGreaterEqual(self.store.get_game_stats()["played"], 1)

    def test_04_gomoku_pvp_lock_three_tier_pve_and_hint(self) -> None:
        # 1. All 3 Gomoku difficulty tiers solve an urgent double-3 / win without error
        b = [[0 for _ in range(15)] for _ in range(15)]
        b[7][6] = PLAYER_STONE
        b[7][7] = PLAYER_STONE
        b[7][8] = PLAYER_STONE
        for diff in ("normal", "hard", "master"):
            px, py = _gomoku_ai_pick([row[:] for row in b], difficulty=diff)
            self.assertIn((px, py), {(5, 7), (9, 7)})

        # 2. PvP challenge -> self-accept blocked -> player2 accepts -> spectator blocked -> player1 wins
        umo = "napcat:GroupMessage:888999"
        ok_p1, msg_p1, _ = self.tools.play_board_game(
            action="start", game_type="gomoku", mode="pvp", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_p1, msg_p1)
        self.assertIn("摆下了五子棋擂台", msg_p1)

        ok_self, _, _ = self.tools.play_board_game(
            action="move", game_type="gomoku", move="应战", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertFalse(ok_self)

        ok_p2, msg_p2, _ = self.tools.play_board_game(
            action="move", game_type="gomoku", move="应战", umo=umo, actor_id="u2", actor_name="阿哲"
        )
        self.assertTrue(ok_p2, msg_p2)

        # Spectator cannot hijack turn
        ok_sp, msg_sp, _ = self.tools.play_board_game(
            action="move", game_type="gomoku", move="H8", umo=umo, actor_id="u_spec", actor_name="路人"
        )
        self.assertFalse(ok_sp)
        self.assertIn("轮到 小鱼", msg_sp)

        # Hint works during PvP/PvE
        ok_h, msg_h, _ = self.tools.play_board_game(
            action="hint", game_type="gomoku", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_h)
        self.assertTrue(len(msg_h) > 6)

    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_05_multiplayer_blackjack_gm_player_dealer(self) -> None:
        umo = "napcat:GroupMessage:bj_multi"
        ok_open, msg_open, img_open = self.tools.play_board_game(
            action="start", game_type="blackjack", bj_mode="gm_player_dealer", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_open, msg_open)
        self.assertIn("GM发牌", msg_open)
        self.assertTrue(Path(img_open).is_file())

        # Needs >= 2 players before dealing
        ok_early, _, _ = self.tools.play_board_game(
            action="move", game_type="blackjack", move="发牌", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertFalse(ok_early)

        # Second & third players join, then deal -> draws 1 player as dealer!
        self.tools.play_board_game(action="move", game_type="blackjack", move="上桌", umo=umo, actor_id="u2", actor_name="阿哲")
        self.tools.play_board_game(action="move", game_type="blackjack", move="上桌", umo=umo, actor_id="u3", actor_name="雪球")
        ok_deal, msg_deal, img_deal = self.tools.play_board_game(
            action="move", game_type="blackjack", move="发牌", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_deal, msg_deal)
        self.assertTrue(Path(img_deal).is_file())

        sess = self.store.get_game_session(umo, "blackjack")
        assert sess is not None
        dealers = [p for p in sess.state["players"] if p.get("is_dealer")]
        self.assertEqual(len(dealers), 1)
        # Every non-dealer stands, then showdown settles cleanly
        for p in sess.state["players"]:
            if not p.get("is_dealer"):
                self.tools.play_board_game(
                    action="move", game_type="blackjack", move="停牌", umo=umo, actor_id=p["id"], actor_name=p["name"]
                )
        ok_show, msg_show, _ = self.tools.play_board_game(
            action="move", game_type="blackjack", move="开牌", umo=umo, actor_id=dealers[0]["id"], actor_name=dealers[0]["name"]
        )
        self.assertTrue(ok_show, msg_show)
        self.assertIn("开牌结算", msg_show)

    def test_06_independent_game_lightweight_model_resolution(self) -> None:
        providers = {
            "big_pro": object(),
            "starryapi_gemini/gemini-3.5-flash-lite": object(),
            "starryapi_glm/glm-5.3-flash": object(),
        }
        ctx = type(
            "Ctx",
            (),
            {
                "get_config": lambda _s: {
                    "provider_settings": {"functional_provider_id": "starryapi_glm/glm-5.3-flash"},
                    "provider": [
                        {"id": "big_pro", "enable": True},
                        {"id": "starryapi_gemini/gemini-3.5-flash-lite", "enable": True},
                        {"id": "starryapi_glm/glm-5.3-flash", "enable": True},
                    ],
                },
                "get_provider_by_id": lambda _s, pid: providers.get(pid),
            },
        )()
        cfg = {"extractor_provider_id": "starryapi_glm/glm-5.3-flash", "game_provider_id": ""}
        ext_h = resolve_extractor_provider(ctx, cfg)
        game_h = resolve_game_provider(ctx, cfg)
        self.assertEqual(ext_h.provider_id, "starryapi_glm/glm-5.3-flash")
        # Independent auto lightweight picker picks flash-lite over flash/pro!
        self.assertEqual(game_h.provider_id, "starryapi_gemini/gemini-3.5-flash-lite")

        # Explicit game_provider_id overrides independently without affecting extractor!
        cfg2 = {"extractor_provider_id": "starryapi_glm/glm-5.3-flash", "game_provider_id": "big_pro"}
        self.assertEqual(resolve_game_provider(ctx, cfg2).provider_id, "big_pro")
        self.assertEqual(resolve_extractor_provider(ctx, cfg2).provider_id, "starryapi_glm/glm-5.3-flash")

    def test_07_explicit_modes_split_vs_xinglan_vs_bot_and_bj_1v1_lock(self) -> None:
        # 1. Gomoku vs_xinglan respects bot_override_coord & renders [和星澜对战]; vs_bot renders [和脚本对战]
        umo = "napcat:GroupMessage:modes_split"
        ok_xl, msg_xl, _ = self.tools.play_board_game(
            action="start_or_move",
            game_type="gomoku",
            mode="vs_xinglan",
            move="H8",
            bot_override_coord="G8",
            umo=umo,
            actor_id="u1",
            actor_name="小鱼",
        )
        self.assertTrue(ok_xl, msg_xl)
        self.assertIn("星澜回手落在 G8", msg_xl)
        s_xl = self.store.get_game_session(umo, "gomoku")
        assert s_xl is not None
        self.assertEqual(s_xl.state["mode"], "vs_xinglan")

        ok_bot, msg_bot, _ = self.tools.play_board_game(
            action="restart",
            game_type="gomoku",
            mode="vs_bot",
            difficulty="master",
            umo=umo,
            actor_id="u1",
            actor_name="小鱼",
        )
        self.assertTrue(ok_bot, msg_bot)
        self.assertIn("脚本(master)", msg_bot)

        # 2. Blackjack 1v1 blocks extra players from joining, while multi_xinglan_dealer allows joining
        ok_1v1, msg_1v1, _ = self.tools.play_board_game(
            action="start", game_type="blackjack", bj_mode="solo_1v1", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_1v1, msg_1v1)
        ok_intrude, msg_intrude, _ = self.tools.play_board_game(
            action="move", game_type="blackjack", move="上桌", umo=umo, actor_id="u2", actor_name="路人"
        )
        self.assertFalse(ok_intrude)
        self.assertIn("1v1", msg_intrude)

        ok_m, msg_m, _ = self.tools.play_board_game(
            action="start", game_type="blackjack", bj_mode="multi_xinglan_dealer", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_m, msg_m)
        ok_j, _, _ = self.tools.play_board_game(
            action="move", game_type="blackjack", move="上桌", umo=umo, actor_id="u2", actor_name="阿哲"
        )
        self.assertTrue(ok_j)
        ok_d, msg_d, _ = self.tools.play_board_game(
            action="move", game_type="blackjack", move="发牌", umo=umo, actor_id="u1", actor_name="小鱼"
        )
        self.assertTrue(ok_d, msg_d)


if __name__ == "__main__":
    unittest.main(verbosity=2)

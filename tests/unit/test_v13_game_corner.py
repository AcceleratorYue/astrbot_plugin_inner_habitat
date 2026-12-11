from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.game_corner import (  # noqa: E402
    BOT_STONE,
    GAME_RULES_MARKDOWN,
    PLAYER_STONE,
    GameCornerEngine,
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
        self.assertIn("赢了星澜", msg_win)
        self.assertTrue(Path(win_img).is_file())
        self.assertEqual(self.store.get_game_stats()["player_wins"], 1)
        peer = self.store.get_peer_context(umo, "u_fish")
        self.assertTrue(any("五子棋" in lp["summary"] for lp in (peer or {}).get("open_loops", [])))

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
        ok_b, msg_b, img_b = self.tools.play_board_game(
            action="start", game_type="blackjack", umo=umo, actor_id="10001", actor_name="主人"
        )
        self.assertTrue(ok_b, msg_b)
        self.assertTrue(Path(img_b).is_file())
        ok_s, msg_s, img_s = self.tools.play_board_game(
            action="move", game_type="blackjack", move="停牌", umo=umo, actor_id="10001", actor_name="主人"
        )
        self.assertTrue(ok_s, msg_s)
        self.assertTrue(Path(img_s).is_file())
        self.assertGreaterEqual(self.store.get_game_stats()["played"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.guide_card import render_guide_card_image  # noqa: E402
from core.profile import PersonaProfile, WorldTerms  # noqa: E402


class TestV212GuideAssetAndCommands(unittest.TestCase):
    def test_01_runtime_guide_card_renders_for_any_persona(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prof = PersonaProfile(name="小橘", aliases=("小橘",), terms=WorldTerms(world_name="橘子海屋"))
            guide = render_guide_card_image(prof, Path(td))
            self.assertIsNotNone(guide)
            assert guide is not None
            self.assertTrue(guide.is_file(), f"Missing {guide}")
            raw = guide.read_bytes()
            self.assertGreater(len(raw), 15_000)
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
            w, h = struct.unpack(">II", raw[16:24])
            self.assertEqual((w, h), (960, 1260))

    def test_02_main_wires_percent_and_slash_guide_commands(self) -> None:
        src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("%互动说明", src)
        self.assertIn("%怎么玩", src)
        self.assertIn('@habitat.command("guide")', src)
        self.assertIn('@habitat.command("说明书")', src)
        self.assertIn("render_guide_card_image", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)


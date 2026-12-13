from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))


class TestV212GuideAssetAndCommands(unittest.TestCase):
    def test_01_guide_card_png_exists_and_valid_dimensions(self) -> None:
        guide = PLUGIN_ROOT / "assets" / "xinglan_guide_card.png"
        self.assertTrue(guide.is_file(), f"Missing {guide}")
        raw = guide.read_bytes()
        self.assertGreater(len(raw), 200_000)
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", raw[16:24])
        self.assertEqual((w, h), (1080, 1520))

    def test_02_main_wires_percent_and_slash_guide_commands(self) -> None:
        src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("%互动说明", src)
        self.assertIn("%星澜说明书", src)
        self.assertIn("%怎么玩", src)
        self.assertIn('@habitat.command("guide")', src)
        self.assertIn('@habitat.command("说明书")', src)
        self.assertIn("xinglan_guide_card.png", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.biorhythm import BiorhythmState  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import HomeState  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.wardrobe import (  # noqa: E402
    WARDROBE_BASE_PERSONA_NAME,
    WARDROBE_PRESET_PREFIX,
    OutfitPreset,
    WardrobeEngine,
    WardrobeState,
)
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV11Wardrobe(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.root / "space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.tools = SpaceToolsService(self.store, self.gm)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_wardrobe_rhythm_switch_manual_pin_and_projector(self) -> None:
        now = datetime(2026, 12, 11, 2, 0).timestamp()
        bio_sleep = BiorhythmState(is_sleeping=True, phase="deep_sleep", updated_at=now)
        w = WardrobeEngine.advance(WardrobeState(), now=now, bio=bio_sleep)
        self.assertEqual(w.current_outfit_id, "cozy_sea_salt_pajamas")

        # Manual change pins outfit for 6h so biorhythm doesn't overwrite immediately
        ok, msg, _ = self.store.change_wardrobe_outfit("贝壳", pin_hours=6.0, now=now)
        self.assertTrue(ok, msg)
        w_after = WardrobeEngine.advance(self.store.get_wardrobe_state(), now=now + 600, bio=bio_sleep)
        self.assertEqual(w_after.current_outfit_id, "summer_shell_dress")

        # Projector renders current outfit concisely without raw floats
        home = HomeState(current_corner="windowsill", weather="澄澈星夜", lighting="星光夜色", activity="吹风")
        proj = Projector(self.store, max_chars=460)
        txt, _ = proj.build_context_text(
            actor_id="10001",
            actor_name="主人",
            is_group=False,
            home=home,
            wardrobe=w_after,
            now=now,
        )
        self.assertIn("穿着海风贝壳轻裙", txt)

    def test_02_sync_to_mock_image_generation_and_take_home_photo(self) -> None:
        saved_cfg: dict = {}

        class _FakeCfgMgr:
            def __init__(self) -> None:
                self.personas = {"星澜": object()}
                self.presets = {"自拍": object()}
                self._full = {
                    "prompt_templates": {
                        "personas": [
                            {
                                "__template_key": "persona",
                                "persona_name": "星澜",
                                "persona_prompt": "hardcoded dress...",
                                "persona_image": ["files/prompt_templates/personas/persona_image/ref.png"],
                            }
                        ],
                        "preset_templates": [
                            {"__template_key": "preset", "preset_name": "自拍", "preset_prompt": "selfie"}
                        ],
                    }
                }

            def export_full_config(self):
                return self._full

            def save_full_config(self, incoming):
                saved_cfg["cfg"] = incoming
                self._full = incoming
                self.personas = {
                    p["persona_name"]: object()
                    for p in incoming["prompt_templates"]["personas"]
                }
                self.presets = {
                    p["preset_name"]: object()
                    for p in incoming["prompt_templates"]["preset_templates"]
                }

        fake_img = self.root / "gen_test.png"
        fake_img.write_bytes(b"\x89PNG\r\n\x1a\n")
        captured_calls: list[dict] = []

        class _FakePublicApi:
            async def generate_image_files(self, **kw):
                captured_calls.append(kw)
                return type("Res", (), {"ok": True, "paths": [str(fake_img)], "error": ""})()

        fake_img_star = type(
            "ImgStar",
            (),
            {"config_manager": _FakeCfgMgr(), "public_api": _FakePublicApi()},
        )()
        fake_ctx = type(
            "Ctx",
            (),
            {
                "get_registered_star": lambda _s, name: (
                    type("Meta", (), {"activated": True, "star_cls": fake_img_star})()
                    if name == "astrbot_plugin_image_generation"
                    else None
                )
            },
        )()

        # 1. Create custom outfit & switch into it
        msg_add = self.tools.wardrobe_action(
            action="create_outfit",
            outfit_name="海盐围裙",
            outfit_prompt="cute pastel blue baking apron over cream sweater",
        )
        self.assertIn("海盐围裙", msg_add)

        # 2. Sync to image_generation preserves original '星澜' & adds '星澜_换装底模' + `穿搭·海盐围裙`
        ok_sync, msg_sync = WardrobeEngine.sync_to_image_generation(fake_ctx, self.store.get_wardrobe_state())
        self.assertTrue(ok_sync, msg_sync)
        persona_names = [p["persona_name"] for p in saved_cfg["cfg"]["prompt_templates"]["personas"]]
        preset_names = [p["preset_name"] for p in saved_cfg["cfg"]["prompt_templates"]["preset_templates"]]
        self.assertIn("星澜", persona_names)
        self.assertIn(WARDROBE_BASE_PERSONA_NAME, persona_names)
        self.assertIn(f"{WARDROBE_PRESET_PREFIX}海盐围裙", preset_names)

        # 3. Take home photo passes dress-free base persona + outfit + scene + appends pending image on event
        class _FakeEv:
            def __init__(self) -> None:
                self._ex = {}

            def get_extra(self, k, d=None):
                return self._ex.get(k, d)

            def set_extra(self, k, v):
                self._ex[k] = v

        ev = _FakeEv()
        ok_ph, msg_ph, paths = asyncio.run(
            self.tools.take_home_photo(
                context=fake_ctx,
                event=ev,
                extra_prompt="smiling softly with warm tea",
                unified_msg_origin="napcat:FriendMessage:10001",
                sender_id="10001",
                is_admin=True,
                caller_type="user",
            )
        )
        self.assertTrue(ok_ph, msg_ph)
        self.assertEqual(paths, [str(fake_img)])
        self.assertEqual(ev.get_extra("_habitat_pending_images"), [str(fake_img)])
        self.assertEqual(captured_calls[0]["personas"], WARDROBE_BASE_PERSONA_NAME)
        self.assertIn("pastel blue baking apron", captured_calls[0]["prompt"])
        self.assertEqual(len(self.store.get_wardrobe_state().recent_photos), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

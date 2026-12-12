from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import HomeState, SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.wardrobe import WardrobeEngine, WardrobeState  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV162ExplicitPhotoToolAndZeroHijack(unittest.TestCase):
    def test_01_explicit_take_home_photo_respects_scene_props_and_aspect_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            tools = SpaceToolsService(store, gm)
            try:
                store.record_space_event(
                    SpaceEvent(
                        event_id="e_tea",
                        ts=1000.0,
                        kind="feed",
                        actor_id="1",
                        actor_name="A",
                        source_umo="u1",
                        trust_tier="admin",
                        item_key="tea",
                        display_name="热乌龙茶",
                        idempotency_key="k1",
                    ),
                    create_item={"physical_props": {"servings_total": 1, "servings_remaining": 1}, "location": "desk"},
                )
                captured: list[dict] = []
                fake_img = root / "out.png"
                fake_img.write_bytes(b"\x89PNG\r\n\x1a\n")

                class _CfgMgr:
                    personas = {"星澜": object(), "星澜_换装底模": object()}
                    presets = {"自拍": object()}

                    def export_full_config(self):
                        return {"prompt_templates": {"personas": [], "preset_templates": []}}

                    def save_full_config(self, cfg):
                        pass

                class _Api:
                    async def generate_image_files(self, **kw):
                        captured.append(kw)
                        return type("Res", (), {"ok": True, "paths": [str(fake_img)], "error": ""})()

                img_star = type("Img", (), {"config_manager": _CfgMgr(), "public_api": _Api()})()
                ctx = type(
                    "Ctx",
                    (),
                    {
                        "get_registered_star": lambda _s, n: (
                            type("Meta", (), {"activated": True, "star_cls": img_star})()
                            if n == "astrbot_plugin_image_generation"
                            else None
                        )
                    },
                )()

                # 1. Explicit home selfie with home scene + props
                ok1, _, _ = asyncio.run(
                    tools.take_home_photo(
                        context=ctx,
                        extra_prompt="smiling gently",
                        include_home_scene=True,
                        include_desk_props=True,
                        aspect_ratio="3:4",
                    )
                )
                self.assertTrue(ok1)
                self.assertIn("Wearing:", captured[0]["prompt"])
                self.assertIn("Scene:", captured[0]["prompt"])
                self.assertIn("热乌龙茶", captured[0]["prompt"])
                self.assertEqual(captured[0]["aspect_ratio"], "3:4")

                # 2. Explicit outfit photo with include_home_scene=False -> NO bedroom scene or desk props!
                ok2, _, _ = asyncio.run(
                    tools.take_home_photo(
                        context=ctx,
                        extra_prompt="standing under sakura trees",
                        include_home_scene=False,
                        include_desk_props=True,
                        aspect_ratio="16:9",
                    )
                )
                self.assertTrue(ok2)
                self.assertIn("Wearing:", captured[1]["prompt"])
                self.assertNotIn("Scene:", captured[1]["prompt"])
                self.assertNotIn("Props nearby:", captured[1]["prompt"])
                self.assertEqual(captured[1]["aspect_ratio"], "16:9")

                # Verify default WardrobeState helper
                ward = WardrobeState()
                home = HomeState(current_corner="bed_nook", lighting="warm_lamp", weather="clear_night")
                only_outfit = WardrobeEngine.build_scene_prompt(
                    wardrobe=ward, home=home, include_outfit=True, include_scene=False, include_props=False
                )
                self.assertIn("Wearing:", only_outfit)
                self.assertNotIn("Scene:", only_outfit)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

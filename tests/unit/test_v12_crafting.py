from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import build_autonomous_prompt, detect_endogenous_impulses  # noqa: E402
from core.crafting import (  # noqa: E402
    INGREDIENT_CATALOG_GUIDE,
    CraftingEngine,
    CraftRecipe,
    infer_ingredient_tags,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SupplyRule  # noqa: E402
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
    handle_percent_command,
)
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.supply_scheduler import SupplyScheduler  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV12Crafting(unittest.TestCase):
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

    def _ident(self, name: str = "小鱼", aid: str = "u_fish", idx: int = 1) -> PlatformIdentity:
        return PlatformIdentity(
            actor_id=aid,
            actor_name=name,
            group_id="",
            source_umo=f"napcat:FriendMessage:{aid}",
            message_id=f"m_ing_{idx}",
            is_group=False,
            is_admin=False,
            trust_tier="member",
        )

    def test_01_ingredient_storage_tag_inference_and_zero_desk_leakage(self) -> None:
        self.assertIn("tea", infer_ingredient_tags("一罐乌龙茶叶"))
        self.assertIn("shell", infer_ingredient_tags("发光的漂流贝壳"))

        ok, msg = handle_percent_command(
            "%囤原料 5 一罐红茶",
            identity=self._ident("主人", "10001", 1),
            space_gm=self.gm,
            limiter=InteractionRateLimiter(),
        )
        self.assertTrue(ok, msg)
        self.assertIn("原料储物箱", msg)
        ings = self.store.get_ingredient_items()
        self.assertEqual(len(ings), 1)
        self.assertEqual(ings[0].servings_remaining, 5)

        # Raw ingredients in ingredient_box NEVER spam regular chat prompts
        proj = Projector(self.store, max_chars=420, inject_minimal_when_neutral=False)
        txt, _ = proj.build_context_text(actor_id="10001", actor_name="主人", is_group=False)
        self.assertNotIn("一罐红茶", txt)

    def test_02_exact_decor_recipe_with_provenance_and_render_sharing(self) -> None:
        lim = InteractionRateLimiter()
        handle_percent_command("%囤原料 3 漂流贝壳", identity=self._ident("小鱼", "u1", 1), space_gm=self.gm, limiter=lim)
        handle_percent_command("%囤原料 2 银丝带", identity=self._ident("主人", "10001", 2), space_gm=self.gm, limiter=lim)

        # Autonomous impulse & prompt should see craftable shell_windchime
        imps = detect_endogenous_impulses(self.store, last_wake_at=10**12)
        self.assertTrue(any("星海贝壳风铃" in i for i in imps))
        auto_p = build_autonomous_prompt(self.store, self.gm, impulses=imps)
        self.assertIn("原料储物箱", auto_p)
        self.assertIn("星海贝壳风铃", auto_p)

        # Mock astrbot_plugin_image_generation for optional rendered craft share
        fake_craft_png = self.root / "windchime.png"
        fake_craft_png.write_bytes(b"\x89PNG\r\n\x1a\n")

        class _FakePublicApi:
            async def generate_image_files(self, **kw):
                return type("Res", (), {"ok": True, "paths": [str(fake_craft_png)], "error": ""})()

        fake_img_star = type("ImgStar", (), {"public_api": _FakePublicApi()})()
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

        class _FakeEv:
            def __init__(self) -> None:
                self._ex = {}

            def get_extra(self, k, d=None):
                return self._ex.get(k, d)

            def set_extra(self, k, v):
                self._ex[k] = v

        ev = _FakeEv()
        ok, msg, detail = asyncio.run(
            self.tools.craft_and_optionally_render(
                recipe_id="shell_windchime",
                render_image=True,
                share_in_reply=True,
                context=fake_ctx,
                event=ev,
                caller_type="user",
            )
        )
        self.assertTrue(ok, msg)
        self.assertEqual(detail["craft_image_path"], str(fake_craft_png))
        self.assertEqual(ev.get_extra("_habitat_pending_images"), [str(fake_craft_png)])

        # Decor is automatically placed onto windowsill with provenance citing contributors!
        placed = self.store.get_placed_items("windowsill")
        self.assertEqual(len(placed), 1)
        self.assertEqual(placed[0].display_name, "星海贝壳风铃")
        self.assertIn("小鱼", placed[0].provenance)
        self.assertIn("主人", placed[0].provenance)

        # Remaining ingredients deducted: 3-2=1 shell, 2-1=1 ribbon
        rem_map = {it.display_name: it.servings_remaining for it in self.store.get_ingredient_items()}
        self.assertEqual(rem_map["漂流贝壳"], 1)
        self.assertEqual(rem_map["银丝带"], 1)

    def test_03_tag_free_craft_and_outfit_unlock(self) -> None:
        lim = InteractionRateLimiter(cooldown_sec=0)
        # 1. Free tag mix: 草莓 (fruit) + 炼乳 (dairy) without matching exact fruit+tea recipe -> 手调草莓炼乳特饮!
        handle_percent_command("%囤原料 2 新鲜草莓", identity=self._ident("友A", "u2", 1), space_gm=self.gm, limiter=lim)
        handle_percent_command("%囤原料 2 甜炼乳", identity=self._ident("友B", "u3", 2), space_gm=self.gm, limiter=lim)
        ok_mix, msg_mix, _ = asyncio.run(
            self.tools.craft_and_optionally_render(recipe_id="auto")
        )
        self.assertTrue(ok_mix, msg_mix)
        self.assertIn("特饮", msg_mix)

        # 2. Outfit crafting unlocks wearable preset in Wardrobe!
        handle_percent_command("%囤原料 1 银丝带", identity=self._ident("友A", "u2", 3), space_gm=self.gm, limiter=lim)
        handle_percent_command("%囤原料 1 漂流贝壳", identity=self._ident("友B", "u3", 4), space_gm=self.gm, limiter=lim)
        ok_out, msg_out, _ = asyncio.run(
            self.tools.craft_and_optionally_render(recipe_id="shell_ribbon_hairwear")
        )
        self.assertTrue(ok_out, msg_out)
        w = self.store.get_wardrobe_state()
        self.assertTrue(any(o.outfit_id == "craft_shell_ribbon_hairwear" for o in w.outfits))

    def test_04_ingredient_catalog_and_scheduled_ingredient_supply(self) -> None:
        self.assertGreaterEqual(len(INGREDIENT_CATALOG_GUIDE), 10)
        rule = SupplyRule(
            rule_id="sup_ing_tea",
            title="每日下午茶原料",
            trigger_type="daily_time",
            trigger_value="15:00",
            kind="feed",
            item_key="sup_tea",
            display_name="一罐红茶",
            servings=5,
            storable=True,
            location="ingredient_box",
            max_stock=8,
            sender_name="空间补给站",
        )
        self.store.create_supply_rule(rule)
        sched = SupplyScheduler(self.store, self.gm)
        ok, msg = sched.fire_rule(rule, force=True)
        self.assertTrue(ok, msg)
        self.assertIn("ingredient_box", msg)
        ings = self.store.get_ingredient_items()
        self.assertEqual(len(ings), 1)
        self.assertEqual(ings[0].display_name, "一罐红茶")
        self.assertEqual(ings[0].servings_remaining, 5)
        self.assertIn("tea", (ings[0].physical_props or {}).get("tags", []))


if __name__ == "__main__":
    unittest.main(verbosity=2)

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.home_space import HOME_CORNERS, HomeSpaceEngine  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import ExtractorHealth, PhysiologyState, SupplyRule  # noqa: E402
from core.multimodal_interaction import (  # noqa: E402
    VisualDedupCache,
    VisualMediaPayload,
    extract_visual_payload,
    record_visual_interaction,
    run_visual_l2_extraction,
    validate_visual_l2_json,
    visual_l0_gate,
)
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    PlatformIdentity,
    handle_percent_command,
    l1_prescreen,
)
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.supply_scheduler import SupplyScheduler, preset_supply_rules  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class _Comp:
    def __init__(self, ctype: str, **kw) -> None:
        self.type = ctype
        for k, v in kw.items():
            setattr(self, k, v)


class _MsgObj:
    def __init__(self, message_id: str, raw_message: dict | None = None) -> None:
        self.message_id = message_id
        self.raw_message = raw_message or {}


class _FakeVisualEvent:
    def __init__(
        self,
        *,
        sender_id: str = "10002",
        sender_name: str = "访客",
        umo: str = "napcat:FriendMessage:10002",
        is_group: bool = False,
        comps: list | None = None,
        raw_segs: list | None = None,
        msg_id: str = "m_vis_1",
    ) -> None:
        self._sender_id = sender_id
        self._sender_name = sender_name
        self.unified_msg_origin = umo
        self._is_group = is_group
        self._comps = comps or []
        self.message_obj = _MsgObj(msg_id, {"message": raw_segs or []})

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_sender_name(self) -> str:
        return self._sender_name

    def get_group_id(self) -> str:
        return "751966140" if self._is_group else ""

    def is_private_chat(self) -> bool:
        return not self._is_group

    def get_self_id(self) -> str:
        return "bot_self"

    def get_messages(self) -> list:
        return self._comps


class TestV10HomeMultimodalSupply(unittest.TestCase):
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

    def test_01_home_topology_keepsake_provenance_clutter_and_tidy(self) -> None:
        now = datetime(2026, 12, 11, 15, 0).timestamp()
        ident = PlatformIdentity(
            actor_id="u_gift",
            actor_name="小鱼",
            group_id="",
            source_umo="napcat:FriendMessage:u_gift",
            message_id="msg_shell",
            is_group=False,
            is_admin=False,
            trust_tier="member",
        )
        # Send a keepsake shell via percent command
        ok_cmd, _ = handle_percent_command(
            "%递 亮晶晶的星形小贝壳",
            identity=ident,
            space_gm=self.gm,
            limiter=InteractionRateLimiter(),
        )
        self.assertTrue(ok_cmd)
        # Place it on windowsill with provenance
        out_place = self.tools.space_interact(
            action="place",
            target_event_id="星形小贝壳",
            target_surface="windowsill",
            note="放在海风吹得到的地方",
        )
        self.assertIn("海天窗台", out_place)
        placed = self.store.get_placed_items("windowsill")
        self.assertEqual(len(placed), 1)
        self.assertIn("小鱼", placed[0].provenance)
        self.assertEqual(len(self.store.get_active_items()), 0)  # no longer pending on desk!

        # Move to windowsill & check room + ambient projector spark
        mv = self.tools.home_action(action="move_corner", corner="windowsill", activity="听着风吹贝壳发呆")
        self.assertIn("海天窗台", mv)
        room_txt = self.tools.home_action(action="check_room")
        self.assertIn("星形小贝壳", room_txt)
        self.assertIn("小鱼", room_txt)

        home_state = self.store.get_home_state()
        proj = Projector(self.store, max_chars=460)
        ctx_txt, _ = proj.build_context_text(
            actor_id="u_gift",
            actor_name="小鱼",
            is_group=False,
            current_umo="napcat:FriendMessage:u_gift",
            home=home_state,
            now=now,
        )
        self.assertIn("此刻空间", ctx_txt)
        self.assertIn("星形小贝壳", ctx_txt)

        # Clutter & tidy flow
        self.store.add_home_clutter("空牛奶杯", now=now)
        self.store.add_home_clutter("点心包装袋", now=now + 60)
        home_messy = self.store.get_home_state()
        self.assertEqual(len(home_messy.clutter_items), 2)
        tidy_msg = self.tools.space_interact(action="tidy")
        self.assertIn("整洁清爽", tidy_msg)
        self.assertEqual(len(self.store.get_home_state().clutter_items), 0)

    def test_02_multi_portion_pantry_and_zero_spam_projection(self) -> None:
        ident = PlatformIdentity(
            actor_id="10001",
            actor_name="主人",
            group_id="",
            source_umo="napcat:FriendMessage:10001",
            message_id="m_stock",
            is_group=False,
            is_admin=True,
            trust_tier="admin",
        )
        ok_p, msg_p = handle_percent_command(
            "%囤 5 瓶装矿泉水",
            identity=ident,
            space_gm=self.gm,
            limiter=InteractionRateLimiter(),
        )
        self.assertTrue(ok_p)
        self.assertIn("×5份", msg_p)
        pantry = self.store.get_pantry_items()
        self.assertEqual(len(pantry), 1)
        self.assertEqual(pantry[0].servings_total, 5)
        self.assertEqual(pantry[0].servings_remaining, 5)

        # When hydration is normal (0.65), pantry must NOT spam regular chat prompts
        home = self.store.advance_home_state(now=time.time())
        proj = Projector(self.store, max_chars=420)
        txt_hydrated, _ = proj.build_context_text(
            actor_id="10001", actor_name="主人", is_group=False, home=home
        )
        self.assertNotIn("茶水角备着", txt_hydrated)

        # When thirsty (hydration <= 0.35), pantry surfaces naturally!
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("UPDATE state_physiology SET hydration = 0.20 WHERE id = 1")
            conn.execute("COMMIT;")
        txt_thirsty, _ = proj.build_context_text(
            actor_id="10001", actor_name="主人", is_group=False, home=home
        )
        self.assertIn("茶水角备着", txt_thirsty)
        self.assertIn("瓶装矿泉水", txt_thirsty)

        # Drink 1 portion -> drops from 5 -> 4, hydration rises, item remains available!
        d_msg = self.tools.space_interact(action="drink", target_event_id="矿泉水", portions=1)
        self.assertIn("还剩 4/5 份", d_msg)
        self.assertEqual(self.store.get_pantry_items()[0].servings_remaining, 4)
        self.assertGreater(self.store.get_physiology().hydration, 0.40)

    def test_03_supply_scheduler_daily_interval_fallback_and_max_stock(self) -> None:
        sched = SupplyScheduler(self.store, self.gm)
        presets = preset_supply_rules()
        for r in presets:
            self.store.create_supply_rule(r)
        self.assertEqual(len(self.store.list_supply_rules()), 4)

        # Morning 08:10 -> fires morning_water + 12h interval mineral_water_pack (since last_fired_at=0)
        t_0810 = datetime(2026, 12, 11, 8, 10).timestamp()
        fired = sched.tick(now=t_0810)
        self.assertTrue(any("早间温水" in m for m in fired))
        self.assertTrue(any("矿泉水" in m for m in fired))

        # Immediate second tick same day -> idempotent & max_stock skip (0 fired)
        self.assertEqual(sched.tick(now=t_0810 + 300), [])

        # Simulate severe thirst (hydration=0.15) with max_stock already capped vs low stock
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("UPDATE state_physiology SET hydration = 0.15 WHERE id = 1")
            conn.execute("COMMIT;")
        fired_fb = sched.tick(now=t_0810 + 600)
        self.assertTrue(any("严重口渴" in m for m in fired_fb))
        # Calling again within 3h respects fallback cooldown
        self.assertEqual(sched.tick(now=t_0810 + 900), [])

    def test_04_multimodal_tier0_gate_fast_face_and_mocked_vlm(self) -> None:
        # 1. Group random meme photo WITHOUT @Bot or cue -> blocked at Tier 0 (0 VLM cost!)
        ev_noise = _FakeVisualEvent(
            is_group=True,
            comps=[_Comp("Image", url="https://example.com/game_gacha.png")],
        )
        p_noise = extract_visual_payload(ev_noise)
        self.assertTrue(p_noise.has_any)
        self.assertFalse(
            visual_l0_gate(
                p_noise,
                clean_text="哈哈哈哈",
                is_group=True,
                at_bot=False,
                has_foreign_at=False,
                bot_names=["星澜"],
                group_policy="directed_only",
            )
        )

        # 2. Quoted Reply image must be ignored completely!
        ev_quote = _FakeVisualEvent(
            is_group=False,
            comps=[_Comp("Reply", id="999"), _Comp("Plain", text="看上一句")],
        )
        self.assertFalse(extract_visual_payload(ev_quote).has_any)

        # 3. MarketFace [摸摸头] -> zero-LLM fast path settles as instant 'act'
        ev_mface = _FakeVisualEvent(
            is_group=False,
            raw_segs=[{"type": "mface", "data": {"summary": "[摸摸头]", "url": "https://ex/m.png"}}],
        )
        pm = extract_visual_payload(ev_mface)
        self.assertTrue(visual_l0_gate(pm, clean_text="", is_group=False, at_bot=False, has_foreign_at=False, bot_names=[]))
        res_fast = asyncio.run(
            run_visual_l2_extraction(
                context=None,
                health=ExtractorHealth(available=False, source="none"),
                payload=pm,
                clean_text="",
                actor_name="朋友",
                is_group=False,
                at_bot=False,
            )
        )
        self.assertTrue(res_fast.accepted)
        self.assertEqual(res_fast.act_kind, "act")

        # 4. Food photo + VLM JSON -> creates real multi-portion item & caches repeat URL; screenshot rejected!
        cache = VisualDedupCache()
        calls = {"n": 0}

        async def _fake_llm(**kw):
            calls["n"] += 1
            url = (kw.get("image_urls") or [""])[0]
            if "ramen" in url:
                return type(
                    "Resp",
                    (),
                    {
                        "completion_text": json.dumps(
                            {
                                "is_spatial_act": True,
                                "is_screenshot_or_meme_noise": False,
                                "is_roleplay_impersonation": False,
                                "confidence": 0.93,
                                "category": "food_drink",
                                "item_or_action": "一壶热果茶",
                                "item_key": "fruit_tea_pot",
                                "servings": 4,
                                "storable": True,
                                "temp": "hot",
                                "sensory": "飘着果香的玻璃茶壶",
                                "physiology_hint": "hydration",
                                "reason": "清晰投喂茶壶照片",
                            },
                            ensure_ascii=False,
                        )
                    },
                )()
            return type(
                "Resp",
                (),
                {
                    "completion_text": json.dumps(
                        {
                            "is_spatial_act": False,
                            "is_screenshot_or_meme_noise": True,
                            "is_roleplay_impersonation": False,
                            "confidence": 0.95,
                            "category": "not_spatial",
                            "reason": "游戏战绩截图",
                        },
                        ensure_ascii=False,
                    )
                },
            )()

        fake_ctx = type("Ctx", (), {"llm_generate_with_fallback": lambda _s, **kw: _fake_llm(**kw)})()
        health = ExtractorHealth(available=True, source="mock", provider_id="mock")

        p_tea = extract_visual_payload(
            _FakeVisualEvent(is_group=False, comps=[_Comp("Image", url="https://img.example/ramen_tea.jpg?auth=1")])
        )
        res_tea = asyncio.run(
            run_visual_l2_extraction(
                context=fake_ctx,
                health=health,
                payload=p_tea,
                clean_text="",
                actor_name="主人",
                is_group=False,
                at_bot=False,
                dedup_cache=cache,
            )
        )
        self.assertTrue(res_tea.accepted)
        self.assertEqual(res_tea.physical_props["servings_total"], 4)
        self.assertTrue(res_tea.physical_props["storable"])

        # Same photo URL with different auth query hits cache -> calls["n"] remains 1!
        p_tea2 = extract_visual_payload(
            _FakeVisualEvent(is_group=False, comps=[_Comp("Image", url="https://img.example/ramen_tea.jpg?auth=999")])
        )
        res_cached = asyncio.run(
            run_visual_l2_extraction(
                context=fake_ctx,
                health=health,
                payload=p_tea2,
                clean_text="",
                actor_name="主人",
                is_group=False,
                at_bot=False,
                dedup_cache=cache,
            )
        )
        self.assertTrue(res_cached.accepted)
        self.assertEqual(calls["n"], 1)

        ident = PlatformIdentity(
            actor_id="10001",
            actor_name="主人",
            group_id="",
            source_umo="napcat:FriendMessage:10001",
            message_id="m_img_tea",
            is_group=False,
            is_admin=True,
            trust_tier="admin",
        )
        ok_rec, _ = record_visual_interaction(self.gm, identity=ident, parsed=res_tea, raw_text="")
        self.assertTrue(ok_rec)
        pantry = self.store.get_pantry_items()
        self.assertEqual(len(pantry), 1)
        self.assertEqual(pantry[0].display_name, "一壶热果茶")
        self.assertEqual(pantry[0].servings_remaining, 4)

        # Screenshot is rejected cleanly
        p_scr = extract_visual_payload(
            _FakeVisualEvent(is_group=True, comps=[_Comp("Image", url="https://img.example/score_screen.png")])
        )
        res_scr = asyncio.run(
            run_visual_l2_extraction(
                context=fake_ctx,
                health=health,
                payload=p_scr,
                clean_text="@星澜 看图",
                actor_name="群友",
                is_group=True,
                at_bot=True,
                dedup_cache=cache,
            )
        )
        self.assertFalse(res_scr.accepted)
        self.assertEqual(res_scr.reason, "游戏战绩截图")

        # Validate multi-portion L1 text cue matches "一提/一壶/一箱"
        self.assertTrue(l1_prescreen("给你买了一提矿泉水", is_group=False, bot_names=[], at_bot=False, has_foreign_at=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)

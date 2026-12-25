"""Offline tests for GM item profile review anti-poisoning, dedupe and observability (v0.25.4-alpha)."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from astrbot.core.star.plugin_service import PluginServiceRegistry

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core.item_catalog import (  # type: ignore
    heuristic_fallback_profile,
    infer_item_profile_via_gm,
    match_catalog_profile,
)
from astrbot_plugin_inner_habitat.core.models import ExtractorHealth, SpaceEvent  # type: ignore

# Re-export ItemProfile from item_catalog (where it is defined)
from astrbot_plugin_inner_habitat.core.item_catalog import ItemProfile as CatalogItemProfile  # type: ignore


class _Ctx:
    def __init__(self):
        self.service = PluginServiceRegistry()
        self.llm_calls: list[dict] = []

    def get_config(self, umo=None):
        return {"provider_settings": {"fallback_chat_models": []}}

    def register_web_api(self, *a, **k):
        pass

    def unregister_web_api(self, *a, **k):
        pass

    def get_all_stars(self):
        return []

    def get_all_providers(self):
        return []


def _valid_gm_profile(key: str = "gm_test_item", aliases: list[str] | None = None) -> CatalogItemProfile:
    return CatalogItemProfile(
        item_key=key,
        display_aliases=list(aliases or ["神秘果"]),
        category="food",
        phys_effects={"satiety": 0.25, "sugar": 12.0, "hydration": 0.1},
        mood_effects={"comfort": 0.2},
        craft_role="finished",
        shelf_life_hours=48.0,
        inedible=False,
        source="gm_inferred",
        gm_reasoning="mock GM review card",
    )


class TestGMProfileReviewFixes(unittest.IsolatedAsyncioTestCase):
    async def _make_plugin(self, extra_cfg: dict | None = None):
        ctx = _Ctx()
        cfg = {
            "enable_autonomous_loop": False,
            "presence_monitor_enabled": False,
            "gm_patrol_enabled": False,
            "item_profile_llm_enabled": True,
        }
        cfg.update(extra_cfg or {})
        td = tempfile.TemporaryDirectory(prefix="ihh_v25_gmrev_")
        self.addCleanup(td.cleanup)
        with patch.object(ih_main.StarTools, "get_data_dir", return_value=Path(td.name)):
            plugin = ih_main.InnerHabitatPlugin(ctx, cfg)
            await plugin.initialize()
        self.addAsyncCleanup(plugin.terminate)
        plugin._gm_health = ExtractorHealth(available=True, source="test", provider_id="test/gm_prov")
        plugin._refresh_gm_provider = lambda: plugin._gm_health
        return plugin, ctx

    async def test_01_failed_gm_fallback_never_written_to_dictionary_and_warns(self):
        plugin, _ = await self._make_plugin()
        store = plugin._store
        before_keys = {p.item_key for p in store.list_item_catalog()}

        fb = heuristic_fallback_profile("神秘果", act_kind="feed")
        fb.gm_reasoning = "GM 推理失败: TimeoutError: simulated read timeout"
        with patch.object(ih_main, "infer_item_profile_via_gm", return_value=fb) as m_inf, \
             patch.object(ih_main.logger, "warning") as m_warn, \
             patch.object(ih_main.logger, "info") as m_info:
            await plugin._ensure_item_catalog_profile("神秘果", act_kind="feed")

        self.assertEqual(m_inf.call_count, 1)
        after_keys = {p.item_key for p in store.list_item_catalog()}
        self.assertEqual(before_keys, after_keys, "Failed heuristic fallback must NEVER be upserted into item_catalog dictionary!")
        self.assertIsNone(match_catalog_profile("神秘果", store.list_item_catalog()))
        warn_msgs = [str(c.args[0]) for c in m_warn.call_args_list]
        self.assertTrue(any("神秘果" in m and "未产出有效模型卡" in m and "TimeoutError" in m for m in warn_msgs),
                        f"Expected WARNING with item name & failure reason, got {warn_msgs}")
        # No false success INFO log
        info_msgs = [str(c.args[0]) for c in m_info.call_args_list]
        self.assertFalse(any("已收录进词典" in m for m in info_msgs))

    async def test_02_gm_success_upserts_and_logs_info_even_when_debug_log_false(self):
        plugin, _ = await self._make_plugin({"debug_log": False})
        store = plugin._store
        with patch.object(ih_main, "infer_item_profile_via_gm", return_value=_valid_gm_profile("mystery_fruit")) as m_inf, \
             patch.object(ih_main.logger, "info") as m_info:
            await plugin._ensure_item_catalog_profile("神秘果", act_kind="feed")

        self.assertEqual(m_inf.call_count, 1)
        prof = store.lookup_item_profile("神秘果")
        self.assertEqual(prof.item_key, "mystery_fruit")
        self.assertAlmostEqual(float(prof.phys_effects.get("satiety", 0.0)), 0.25)
        info_msgs = [str(c.args[0]) for c in m_info.call_args_list]
        self.assertTrue(any("GM 物性审查已收录进词典" in m and "神秘果" in m for m in info_msgs),
                        f"Expected INFO success log regardless of debug_log=False, got {info_msgs}")

    async def test_03_concurrent_duplicate_reviews_call_gm_only_once(self):
        plugin, _ = await self._make_plugin()
        calls = {"n": 0}

        async def slow_infer(*args, **kwargs):
            calls["n"] += 1
            await asyncio.sleep(0.05)
            return _valid_gm_profile("concurrent_item", ["并发测试果"])

        with patch.object(ih_main, "infer_item_profile_via_gm", side_effect=slow_infer), \
             patch.object(ih_main.logger, "info"):
            await asyncio.gather(*[
                plugin._ensure_item_catalog_profile("并发测试果", act_kind="feed")
                for _ in range(5)
            ])
        self.assertEqual(calls["n"], 1, f"In-flight dedupe must allow only 1 GM call for 5 concurrent reviews, got {calls['n']}")

    async def test_04_datapack_component_food_skips_gm_review_llm_completely(self):
        from astrbot_plugin_inner_habitat.core.item_components import get_shared_datapack_registry  # type: ignore

        plugin, _ = await self._make_plugin()
        reg = get_shared_datapack_registry()
        from astrbot_plugin_inner_habitat.core.item_catalog import BUILTIN_ITEM_CATALOG  # type: ignore
        cand = None
        for d in reg.definitions():
            nm = str(d.default_components.get("ihh:item_name") or "")
            if d.default_components.get("ihh:food") and nm and match_catalog_profile(nm, BUILTIN_ITEM_CATALOG) is None and len(nm) >= 4:
                cand = (d.item_id, nm)
                break
        self.assertIsNotNone(cand, "Expected at least one datapack food item not in legacy builtin catalog")
        item_id, nm = cand

        with patch.object(ih_main, "infer_item_profile_via_gm") as m_inf, \
             patch.object(ih_main.logger, "info") as m_info:
            await plugin._ensure_item_catalog_profile(nm, act_kind="feed", physical_props={"item_def_id": item_id})
        self.assertEqual(m_inf.call_count, 0, "Datapack items already have authoritative component cards: 0 GM LLM calls!")
        info_msgs = [str(c.args[0]) for c in m_info.call_args_list]
        self.assertTrue(any("数据包组件物性卡" in m and nm in m for m in info_msgs))

    async def test_05_infer_timeout_makes_at_most_one_request_and_keeps_reason(self):
        pid = f"gm_timeout_{uuid.uuid4().hex[:10]}"

        class _TimeoutCtx:
            def __init__(self):
                self.calls: list[str] = []

            async def llm_generate(self, **kw):
                self.calls.append(str(kw.get("chat_provider_id")))
                raise TimeoutError("simulated socket timeout")

            async def llm_generate_with_fallback(self, **kw):
                self.calls.append(str(kw.get("chat_provider_id")))
                raise TimeoutError("simulated socket timeout")

            def get_all_providers(self):
                return []

        ctx = _TimeoutCtx()
        h = ExtractorHealth(
            available=True, source="test", provider_id=pid,
            fallback_ids=["fallback/should_not_be_called_1", "fallback/should_not_be_called_2"],
        )
        prof = await infer_item_profile_via_gm(ctx, h, "超时测试未知食物", act_kind="feed")
        self.assertNotEqual(prof.source, "gm_inferred")
        self.assertEqual(len(ctx.calls), 1, f"Item profile review must make at most 1 LLM request (no cross fallback chain), got {ctx.calls}")
        self.assertIn("失败", prof.gm_reasoning)
        self.assertIn("TimeoutError", prof.gm_reasoning)

    async def test_06_effective_profile_source_classification_and_inspect_display(self):
        plugin, _ = await self._make_plugin()
        store = plugin._store
        from astrbot_plugin_inner_habitat.core.models import SpaceEvent  # type: ignore

        # 1. Heuristic fallback item (no embedded item_profile, not in catalog)
        ev_h = SpaceEvent(event_id="ev_src_h", ts=1000.0, kind="feed", actor_id="u1", actor_name="测试甲", source_umo="s", trust_tier="member", item_key="unknown_herb_x", display_name="完全不存在的雾中野草", payload={}, idempotency_key="id_src_h")
        store.record_space_event(ev_h, create_item={"physical_props": {"servings_total": 1, "servings_remaining": 1}, "location": "desk"})
        info_h = store.describe_effective_profile_source("完全不存在的雾中野草", {})
        self.assertEqual(info_h["source_kind"], "heuristic_fallback")

        # Inspect via SpaceGM includes effective profile source label
        gm = ih_main.SpaceGM(store.db_path.parent / "space", store)
        ok_i, msg_i = gm.consume_item_via_actor(action="inspect", target_event_id="ev_src_h")
        self.assertTrue(ok_i, msg_i)
        self.assertIn("物性来源=", msg_i)
        self.assertIn("本地启发兜底", msg_i)

        # 2. Dictionary item (after GM upsert)
        store.upsert_item_profile(_valid_gm_profile("dict_herb", ["雾中野草"]))
        info_d = store.describe_effective_profile_source("雾中野草", {})
        self.assertEqual(info_d["source_kind"], "dictionary")
        self.assertIn("GM审查", info_d["label_zh"])

        # 3. Embedded snapshot item
        info_e = store.describe_effective_profile_source("定制糕", {"item_profile": _valid_gm_profile("custom_cake", ["定制糕"]).to_dict()})
        self.assertEqual(info_e["source_kind"], "embedded_snapshot")

        # 4. Component datapack item (physical_props item_profile with source='component_pack')
        comp_dict = _valid_gm_profile("ihh:milk", ["鲜牛奶"]).to_dict()
        comp_dict["source"] = "component_pack"
        info_c = store.describe_effective_profile_source("鲜牛奶", {"item_profile": comp_dict})
        self.assertEqual(info_c["source_kind"], "component_pack")



if __name__ == "__main__":
    unittest.main()

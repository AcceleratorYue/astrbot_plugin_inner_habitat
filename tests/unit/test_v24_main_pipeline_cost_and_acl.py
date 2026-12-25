"""Pipeline-level offline tests for cost-cage, post-CAS relation credit & Web OWNER ACL (zero external HTTP)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from astrbot.core.star.plugin_service import PluginServiceRegistry

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core.models import TurnEvidence  # type: ignore
from astrbot_plugin_inner_habitat.plugin_api import web_api as ih_web  # type: ignore

_VALID_APPRAISAL_JSON = (
    '{"is_emotionally_neutral": false, "stage1_observation": "对方温和问候", '
    '"stage2_mental_state": "感到轻松", "concerns": [{"target_ref": "other", "concern": "温和交流", '
    '"direction": "care", "persistence": "fleeting", "anchor": "问候", "evidence_type": "clear_utterance"}], '
    '"open_loop_action": {"op": "none", "summary": ""}, "expectation_next": {"expect": "", "prev_check": "none"}}'
)


class _SpyLLMContext:
    def __init__(self, completion: str = _VALID_APPRAISAL_JSON, providers: dict | None = None) -> None:
        self.service = PluginServiceRegistry()
        self.calls: list[dict] = []
        self.completion = completion
        self._providers = providers or {}

    def get_config(self, umo=None):
        return {"provider_settings": {"fallback_chat_models": []}, "dashboard": {"username": "astrbot_admin"}}

    def register_web_api(self, *a, **k):
        pass

    def unregister_web_api(self, *a, **k):
        pass

    def get_all_stars(self):
        return []

    def get_all_providers(self):
        return list(self._providers.values())

    def get_provider_by_id(self, pid):
        return self._providers.get(pid)

    async def llm_generate(self, **kwargs):
        self.calls.append({"method": "llm_generate", **kwargs})

        class _R:
            completion_text = self.completion

        return _R()

    async def llm_generate_with_fallback(self, **kwargs):
        self.calls.append({"method": "llm_generate_with_fallback", **kwargs})

        class _R:
            completion_text = self.completion

        return _R()


class TestMainPipelineCostAndACL(unittest.IsolatedAsyncioTestCase):
    async def _make_plugin(self, ctx: _SpyLLMContext, extra_cfg: dict | None = None):
        cfg = {"enable_autonomous_loop": False, "presence_monitor_enabled": False}
        cfg.update(extra_cfg or {})
        td = tempfile.TemporaryDirectory(prefix="ihh_v24_main_")
        self.addCleanup(td.cleanup)
        with patch.object(ih_main.StarTools, "get_data_dir", return_value=Path(td.name)):
            plugin = ih_main.InnerHabitatPlugin(ctx, cfg)
            await plugin.initialize()
        self.addAsyncCleanup(plugin.terminate)
        return plugin

    def _make_ev(self, seq: int = 1) -> TurnEvidence:
        return TurnEvidence(
            run_id=f"run_test_{seq}",
            umo="napcat:FriendMessage:2394211873",
            turn_seq=seq,
            base_state_version=0,
            actor_id="2394211873",
            actor_name="维C",
            is_group=False,
            user_text="今天工作好累，刚下班回来",
            cot_window_text="",
            cot_sha1="",
            cot_chars=0,
            evidence_mode="overt_appraisal",
            assistant_text="辛苦啦，快来歇一会儿～",
        )

    async def test_01_every_turn_with_empty_model_never_calls_host_paid_llm(self):
        ctx = _SpyLLMContext(providers={"host/paid-main": object()})
        plugin = await self._make_plugin(ctx, {
            "extraction_mode": "every_turn",
            "extractor_provider_id": "",
            "allow_host_model_for_extraction": False,
        })
        self.assertFalse(plugin._extractor_health.available)
        await plugin._process_turn_appraisal(self._make_ev(1))
        self.assertEqual(len(ctx.calls), 0, "Empty extraction model with flag off must make ZERO LLM requests even in every_turn mode!")
        # Local fallback still evolves emotion state via CAS (neutral local fallback may not bump debt)
        snap = plugin._store.get_committed_snapshot()
        self.assertIsNotNone(snap)
        bond = plugin._store.get_relation_bond("2394211873")
        self.assertIsNotNone(bond)
        self.assertEqual(int(bond.interact_count), 1, "After CAS commit, basic chat familiarity still updates once (no LLM cost)!")

    async def test_02_cas_reject_no_relation_preinflation_and_success_commits_once(self):
        class _Prov:
            pass

        ctx = _SpyLLMContext(providers={"cheap/extract": _Prov()})
        plugin = await self._make_plugin(ctx, {
            "extraction_mode": "every_turn",
            "extractor_provider_id": "cheap/extract",
            "allow_host_model_for_extraction": False,
        })
        self.assertTrue(plugin._extractor_health.available, f"Expected strict explicit provider available, got {plugin._extractor_health}")
        plugin._refresh_extractor_health = lambda force=False: plugin._extractor_health

        ev1 = self._make_ev(1)
        orig_cas = plugin._store.commit_affect_cas
        # Force CAS rejection: relation counter must NOT have been pre-credited before LLM or on failure!
        with patch.object(plugin._store, "commit_affect_cas", return_value=(False, 0, "expired_async_task")):
            await plugin._process_turn_appraisal(ev1)
        bond_after_fail = plugin._store.get_relation_bond("2394211873")
        self.assertTrue(bond_after_fail is None or int(bond_after_fail.interact_count) == 0,
                        f"Rejected CAS must not credit relation count! got {bond_after_fail}")

        self.assertGreaterEqual(len(ctx.calls), 1, "Explicit extractor model must actually be called on non-cooldown turn")
        # Now allow CAS to succeed: relation touch happens AFTER commit exactly once
        calls_before_ok = len(ctx.calls)
        await plugin._process_turn_appraisal(ev1)
        self.assertGreater(len(ctx.calls), calls_before_ok, "LLM extraction ran on explicit model path")
        self.assertLessEqual(len(ctx.calls) - calls_before_ok, 2)
        bond_ok = plugin._store.get_relation_bond("2394211873")
        self.assertIsNotNone(bond_ok)
        self.assertEqual(int(bond_ok.interact_count), 1, "Relation interact_count credited exactly once after CAS commit!")

    async def test_03_budget_exhaustion_stops_llm_and_uses_local_fallback(self):
        class _Prov:
            pass

        ctx = _SpyLLMContext(providers={"cheap/extract": _Prov()})
        plugin = await self._make_plugin(ctx, {
            "extraction_mode": "every_turn",
            "extractor_provider_id": "cheap/extract",
            "appraisal_max_per_hour": 1,
            "appraisal_max_per_day": 5,
        })
        plugin._refresh_extractor_health = lambda force=False: plugin._extractor_health
        # Pre-fill hourly budget to 1/1 in runtime_meta
        plugin._store.set_runtime_meta("llm_budget_counters_json", "")
        from astrbot_plugin_inner_habitat.core.config_utils import check_llm_budget_allowance
        import json
        ok_b, _, counters = check_llm_budget_allowance({}, now=time.time(), max_per_hour=1, max_per_day=5, key="appraisal")
        plugin._store.set_runtime_meta("llm_budget_counters_json", json.dumps(counters))

        await plugin._process_turn_appraisal(self._make_ev(9))
        self.assertEqual(len(ctx.calls), 0, "Exhausted hourly budget must prevent any LLM call and use local fallback!")

    async def test_04_web_costly_action_requires_owner_username(self):
        ctx = _SpyLLMContext()
        plugin = await self._make_plugin(ctx, {})
        api = ih_web.HabitatWebApi.__new__(ih_web.HabitatWebApi)
        api.plugin = plugin

        executed: list[dict] = []

        async def fake_exec(payload):
            executed.append(payload)
            return True, "ok", {}

        with patch.object(api, "execute_action", side_effect=fake_exec), \
             patch.object(ih_web.astrbot_web, "error_response", side_effect=lambda msg, status_code=400, data=None: {"err": msg, "status": status_code}), \
             patch.object(ih_web.astrbot_web, "json_response", side_effect=lambda d: d):

            class _Req:
                username = "intruder_guest"
                async def json(self, default=None):
                    return {"action": "run_dream"}

            with patch.object(ih_web.astrbot_web, "request", _Req()):
                res_bad = await api.post_action()
            self.assertEqual(res_bad.get("status"), 403)
            self.assertEqual(executed, [], "Non-owner must not execute run_dream")

            _Req.username = "astrbot_admin"  # matches FakeCtx dashboard.username
            with patch.object(ih_web.astrbot_web, "request", _Req()):
                res_ok = await api.post_action()
            self.assertEqual(len(executed), 1)


    async def test_05_l2_slot_queue_waits_for_inflight_instead_of_dropping(self):
        from astrbot_plugin_inner_habitat.core.nl_interaction import LocalActionRateGuard
        import asyncio as _aio

        plugin = await self._make_plugin(_SpyLLMContext(), {"enable_autonomous_loop": False})
        lg = LocalActionRateGuard(hourly_cap=300, cooldown_sec=0.0)
        # Occupy actor/scope slot with an in-flight lease
        ok1, _ = lg.try_begin_llm("u_queue", "scope_q", now=1000.0, hourly_cap=300)
        self.assertTrue(ok1)

        async def release_soon():
            await _aio.sleep(0.4)
            lg.end_llm("u_queue", "scope_q", success_or_consume=True, now=1000.5)

        task_rel = _aio.create_task(release_soon())
        # Patch time.time in slot helper? Helper uses real time.time for lease & monotonic for deadline — consistent.
        ok2, why = await plugin._acquire_l2_llm_slot(lg, "u_queue", "scope_q", hourly_cap=300, max_wait_sec=2.5)
        await task_rel
        self.assertTrue(ok2, f"Second genuine action should queue and get slot after inflight finishes, not dropped! why={why}")

if __name__ == "__main__":
    unittest.main()

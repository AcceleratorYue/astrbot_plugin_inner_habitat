from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.gm_advisor import GM_ADVISOR_SYSTEM_PROMPT, GMAdvisorTools  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from plugin_api.web_api import (  # noqa: E402
    apply_gm_proposal,
    dismiss_gm_proposal,
    rollback_gm_proposal,
)


class _FakeSpaceGM:
    def __init__(self) -> None:
        self.rebuild_calls = 0

    def rebuild_projections(self, *args, **kwargs) -> None:
        self.rebuild_calls += 1


class _FakePlugin:
    def __init__(self, store: MemoryFieldStore) -> None:
        self._store = store
        self._config = {
            "enable": True,
            "admin_qq": "10001",
            "max_inject_chars": 550,
            "extraction_every_n": 1,
            "nl_cooldown_seconds": 60,
            "nl_confidence_threshold": 0.8,
        }
        self._space_gm = _FakeSpaceGM()
        self.context = None
        self.saved_calls: list[tuple[str, object]] = []

    def _ensure_ready(self) -> None:
        return None

    def _save_cfg_value(self, key: str, value) -> None:
        self._config[key] = value
        self.saved_calls.append((key, value))


class TestGMUpAPackAdvisorAndProposals(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.plugin = _FakePlugin(self.store)
        self.svc = GMAdvisorTools(
            plugin_root=PLUGIN_ROOT,
            store=self.store,
            config=self.plugin._config,
            space_gm=self.plugin._space_gm,
            version="0.25.5-alpha-test",
        )

    def tearDown(self) -> None:
        self.store.close()
        self.td.cleanup()

    def _propose(self, action_type: str, params: dict, title: str = "测试提案") -> dict:
        res = self.svc.gm_propose_action(action_type, title, "单元测试生成", json.dumps(params, ensure_ascii=False))
        parsed = json.loads(res)
        self.assertTrue(parsed.get("proposal_created"), f"提案未创建：{res}")
        return parsed["proposal"]

    def test_01_read_code_search_and_inspect_modules(self) -> None:
        # 12 tools total including gm_read_code_lines
        toolset = self.svc.build_toolset([])
        self.assertEqual(len(toolset.tools), 12)
        names = [t.name for t in toolset.tools]
        self.assertIn("gm_read_code_lines", names)
        self.assertIn("gm_propose_action", names)
        self.assertIn("gm_read_code_lines", GM_ADVISOR_SYSTEM_PROMPT)
        self.assertIn("gm_search_plugin_source", GM_ADVISOR_SYSTEM_PROMPT)

        # Real line numbers match
        src_lines = (PLUGIN_ROOT / "core/gm_advisor.py").read_text(encoding="utf-8").splitlines()
        target_idx = next(i for i, ln in enumerate(src_lines, 1) if "SAFE_CONFIG_PATCH_KEYS = {" in ln)
        out = self.svc.gm_read_code_lines("core/gm_advisor.py", start_line=target_idx, end_line=target_idx + 5)
        self.assertIn(f"(文件共 {len(src_lines)} 行，本次显示第 {target_idx}-{target_idx + 5} 行)", out)
        self.assertIn(f"{target_idx}: {src_lines[target_idx - 1]}", out)

        # >250 line span truncates to start+250 and notes truncation
        out_long = self.svc.gm_read_code_lines("core/gm_advisor.py", start_line=1, end_line=600)
        self.assertIn(f"(文件共 {len(src_lines)} 行，本次显示第 1-251 行)", out_long)
        self.assertIn("截断", out_long)
        self.assertIn("\n251: ", out_long)
        self.assertNotIn("\n252: ", out_long)

        # Escape & forbidden dirs / secrets / extensions rejected
        for bad in ("../_conf_schema.json", "../../main.py", ".git/config", "data/item_components/definitions/food_shapeless.json", "plugin_data/x.json"):
            r = self.svc.gm_read_code_lines(bad, 1, 5)
            self.assertIn("安全拒绝", r, f"应拒绝 {bad}，实际返回：{r[:120]}")
        r_secret = self.svc.gm_read_code_lines("core/api_token.json", 1, 5)
        self.assertIn("安全拒绝", r_secret)
        r_ext = self.svc.gm_read_code_lines("views/habitatConsole/style.css", 1, 5)
        self.assertIn("安全拒绝", r_ext)
        # Allowed .json config inside root works
        r_cfg = self.svc.gm_read_code_lines("_conf_schema.json", 1, 5)
        self.assertIn("1: ", r_cfg)

        # Search includes context lines and 8000 char cap
        s_out = self.svc.gm_search_plugin_source("SAFE_CONFIG_PATCH_KEYS = {", scope="backend", context_lines=1)
        self.assertIn(f"* {target_idx}: ", s_out.replace(f"*{target_idx}:", f"* {target_idx}:"))
        self.assertIn(f" {target_idx - 1}: ", s_out)
        self.assertIn(f" {target_idx + 1}: ", s_out)
        self.assertLessEqual(len(s_out), 8000)
        # Default context_lines=1 also includes neighbor lines
        s_def = self.svc.gm_search_plugin_source("SAFE_CONFIG_PATCH_KEYS = {", scope="backend")
        self.assertIn(f"{target_idx - 1}: ", s_def)
        # Regression: webui hits still reachable
        self.assertIn("app.js", self.svc.gm_search_plugin_source("原料与合成工坊"))

        # Module inspections & aliases all return complete valid JSON
        m_comp = json.loads(self.svc.gm_inspect_space_modules("item_components"))
        self.assertIn("item_components", m_comp)
        self.assertIn("components", json.dumps(m_comp, ensure_ascii=False))
        self.assertEqual(self.svc.gm_inspect_space_modules("components"), json.dumps(m_comp, ensure_ascii=False, indent=2))
        m_ph = json.loads(self.svc.gm_inspect_space_modules("pharma"))
        self.assertIn("pharma", m_ph)
        self.assertIn("pharma", json.loads(self.svc.gm_inspect_space_modules("physiology")))
        for m_key in ("mood", "relationship", "weather", "autonomous"):
            parsed = json.loads(self.svc.gm_inspect_space_modules(m_key))
            self.assertIn(m_key, parsed)

        all_parsed = json.loads(self.svc.gm_inspect_space_modules("all"))
        for k in ("item_components", "pharma", "mood", "relationship", "weather", "autonomous", "crafting", "home"):
            self.assertIn(k, all_parsed)
        self.assertIn("baseline_mood", json.dumps(all_parsed["mood"], ensure_ascii=False))
        self.assertIn("substance_load_json", json.dumps(all_parsed["pharma"], ensure_ascii=False))

        craft_txt = self.svc.gm_inspect_space_modules("craft")
        json.loads(craft_txt)
        self.assertIn("craft_recipe_add", craft_txt)
        self.assertIn("star_sand", craft_txt)

    def test_02_propose_action_validation_and_safe_keys(self) -> None:
        schema = json.loads((PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        expected_new = {
            "nl_confidence_threshold", "touch_credit_cooldown_sec", "touch_annoyance_threshold",
            "touch_annoyance_duration_sec", "gm_auto_llm_summary", "item_profile_llm_enabled",
            "appraisal_max_per_hour", "appraisal_max_per_day",
        }
        self.assertTrue(expected_new.issubset(GMAdvisorTools.SAFE_CONFIG_PATCH_KEYS))
        self.assertTrue(set(GMAdvisorTools.SAFE_CONFIG_PATCH_KEYS).issubset(set(schema.keys())))
        for k in ("admin_qq", "admin_umo", "space_root", "enable"):
            self.assertNotIn(k, GMAdvisorTools.SAFE_CONFIG_PATCH_KEYS)

        n0 = len(self.store.list_gm_proposals())
        # Invalid maintenance_op rejected without persisting
        for bad_op in ("drop_database", "", "delete_all"):
            r = self.svc.gm_propose_action("maintenance_op", "非法维护", "测试", json.dumps({"op": bad_op}))
            self.assertIn("校验失败", r)
            self.assertEqual(len(self.store.list_gm_proposals()), n0)
        r_no_op = self.svc.gm_propose_action("maintenance_op", "缺op", "测试", "{}")
        self.assertIn("校验失败", r_no_op)
        self.assertEqual(len(self.store.list_gm_proposals()), n0)

        # Non-existent relation actor & invalid stage rejected
        r_bad_actor = self.svc.gm_propose_action("relation_calibrate", "校准", "测试", json.dumps({"actor_id": "nonexistent_99999"}))
        self.assertIn("校验失败", r_bad_actor)
        self.assertEqual(len(self.store.list_gm_proposals()), n0)

        self.store.touch_relation_on_chat(actor_id="12345678", actor_name="小明", ts=time.time())
        r_bad_stage = self.svc.gm_propose_action(
            "relation_calibrate", "校准", "测试", json.dumps({"actor_id": "12345678", "pinned_min_stage": "百年知己"})
        )
        self.assertIn("校验失败", r_bad_stage)
        self.assertEqual(len(self.store.list_gm_proposals()), n0)

        ok_rel = self._propose("relation_calibrate", {"actor_id": "12345678", "pinned_min_stage": "熟人"})
        self.assertEqual(ok_rel["status"], "pending")

        # Multi-key patches accepted; dangerous & wrong types rejected
        prop = self._propose("config_patch", {"patches": {"max_inject_chars": 700, "nl_confidence_threshold": 0.75}})
        self.assertEqual(prop["params"]["patches"], {"max_inject_chars": 700, "nl_confidence_threshold": 0.75})
        self.assertTrue(prop["summary"])

        cnt_before_bad = len(self.store.list_gm_proposals())
        for bad_cfg in ({"key": "admin_qq", "value": "999"}, {"key": "enable", "value": False}, {"key": "max_inject_chars", "value": "abc"}, {"key": "extraction_mode", "value": "bogus"}):
            r = self.svc.gm_propose_action("config_patch", "改配置", "测试", json.dumps(bad_cfg))
            self.assertTrue("安全拒绝" in r or "校验失败" in r, r)
        self.assertEqual(len(self.store.list_gm_proposals()), cnt_before_bad)

        # cleanup_affect_residue directions validation & default
        self.assertIn("校验失败", self.svc.gm_propose_action("cleanup_affect_residue", "清", "测", json.dumps({"directions": []})))
        self.assertIn("校验失败", self.svc.gm_propose_action("cleanup_affect_residue", "清", "测", json.dumps({"directions": ["bad"]})))
        p_def = self._propose("cleanup_affect_residue", {})
        self.assertEqual(p_def["params"]["directions"], ["guard", "withdraw"])

        # forge proposal rejected cleanly by validator on bad component (no dead proposal)
        cnt_pre_forge_bad = len(self.store.list_gm_proposals())
        bridge = self.store.component_bridge()
        if hasattr(bridge, "validate_custom_component_spec"):
            r_bad_forge = self.svc.gm_propose_action(
                "forge_component_item", "坏造物", "测试", json.dumps({"item_id": "ihh:custom_bad", "display_name": "坏", "components": {"ihh:nonexistent_comp": {}}})
            )
            self.assertIn("校验未通过", r_bad_forge)
            self.assertEqual(len(self.store.list_gm_proposals()), cnt_pre_forge_bad)

    def test_03_config_patch_apply_and_rollback(self) -> None:
        prop = self._propose(
            "config_patch",
            {"patches": {"max_inject_chars": 720, "nl_cooldown_seconds": 45}},
            title="多键配置调整",
        )
        pid = prop["proposal_id"]

        ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertTrue(ok, msg)
        self.assertEqual(self.plugin._config["max_inject_chars"], 720)
        self.assertEqual(self.plugin._config["nl_cooldown_seconds"], 45)
        self.assertEqual(self.store.guard_config["max_inject_chars"], 720)
        self.assertEqual(len(self.plugin.saved_calls), 2)

        stored = self.store.get_gm_proposal(pid)
        self.assertEqual(stored["status"], "applied")
        self.assertEqual(
            stored["rollback_snapshot"]["patches_before"],
            {"max_inject_chars": 550, "nl_cooldown_seconds": 60},
        )

        ok_again, _ = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertFalse(ok_again)

        ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertTrue(ok_rb, msg_rb)
        self.assertEqual(self.plugin._config["max_inject_chars"], 550)
        self.assertEqual(self.plugin._config["nl_cooldown_seconds"], 60)
        self.assertEqual(self.store.guard_config["max_inject_chars"], 550)
        self.assertEqual(self.store.get_gm_proposal(pid)["status"], "rolled_back")

        ok_rb2, _ = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertFalse(ok_rb2)

        # Single key/value shape also applies & rolls back
        p_single = self._propose("config_patch", {"key": "extraction_every_n", "value": 3})
        pid_s = p_single["proposal_id"]
        ok_s, msg_s = asyncio.run(apply_gm_proposal(self.plugin, pid_s))
        self.assertTrue(ok_s, msg_s)
        self.assertEqual(self.plugin._config["extraction_every_n"], 3)
        ok_srb, _ = asyncio.run(rollback_gm_proposal(self.plugin, pid_s))
        self.assertTrue(ok_srb)
        self.assertEqual(self.plugin._config["extraction_every_n"], 1)

    def test_04_cleanup_affect_residue_clears_baseline_and_dominant_and_rolls_back(self) -> None:
        snap = self.store.get_committed_snapshot()
        snap.fast_tensions = {"irritated": {"level": 0.5}, "guard": {"level": 0.4}, "care": {"level": 0.2}}
        snap.slow_mood = {"levels": {"irritated": 0.35, "guard": 0.2, "care": 0.1}, "velocity": {}}
        snap.baseline_mood = {"irritated": 0.3, "care": 0.2}
        snap.dominant_direction = "irritated"
        snap.dominant_strength = 0.5
        snap.dominant_since = time.time() - 600
        ok_seed, _ver, rsn = self.store.commit_affect_cas(
            run_id="test_seed_cas",
            umo="gm:console",
            turn_seq=self.store.next_turn_seq(),
            base_state_version=snap.state_version,
            evidence_mode="test_seed",
            new_snapshot=snap,
            audit_payload={"seed": True},
            task_started_at=time.time(),
            strict_version=True,
        )
        self.assertTrue(ok_seed, rsn)

        prop = self._propose("cleanup_affect_residue", {"directions": ["irritated"]}, title="清理烦躁残留")
        pid = prop["proposal_id"]
        ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertTrue(ok, msg)

        after = self.store.get_committed_snapshot()
        self.assertNotIn("irritated", after.baseline_mood)
        self.assertEqual(after.baseline_mood.get("care"), 0.2)
        self.assertEqual(after.dominant_direction, "")
        self.assertEqual(after.dominant_strength, 0.0)
        self.assertNotIn("irritated", after.fast_tensions)
        self.assertNotIn("irritated", (after.slow_mood or {}).get("levels") or {})
        self.assertIn("guard", after.fast_tensions)
        self.assertGreater(self.plugin._space_gm.rebuild_calls, 0)

        ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertTrue(ok_rb, msg_rb)
        restored = self.store.get_committed_snapshot()
        self.assertEqual(restored.baseline_mood.get("irritated"), 0.3)
        self.assertEqual(restored.baseline_mood.get("care"), 0.2)
        self.assertEqual(restored.dominant_direction, "irritated")
        self.assertAlmostEqual(restored.dominant_strength, 0.5, places=5)
        self.assertIn("irritated", restored.fast_tensions)
        self.assertEqual(restored.slow_mood["levels"].get("irritated"), 0.35)

    def test_05_maintenance_ops_dismiss_and_relation_rollback(self) -> None:
        for op in ("reload_component_pack", "reconcile_auras", "rebuild_projections"):
            p = self._propose("maintenance_op", {"op": op}, title=f"维护 {op}")
            ok, msg = asyncio.run(apply_gm_proposal(self.plugin, p["proposal_id"]))
            self.assertTrue(ok, f"{op} 失败：{msg}")
            ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, p["proposal_id"]))
            self.assertTrue(ok_rb, msg_rb)

        # Dismiss rules
        p_d = self._propose("maintenance_op", {"op": "rebuild_projections"})
        ok_d, msg_d = asyncio.run(dismiss_gm_proposal(self.plugin, p_d["proposal_id"]))
        self.assertTrue(ok_d, msg_d)
        self.assertEqual(self.store.get_gm_proposal(p_d["proposal_id"])["status"], "dismissed")
        ok_d2, _ = asyncio.run(dismiss_gm_proposal(self.plugin, p_d["proposal_id"]))
        self.assertFalse(ok_d2)

        # Relation calibrate apply + best-effort rollback of backed-up fields
        self.store.touch_relation_on_chat(actor_id="556677", actor_name="阿星", ts=time.time())
        before_rel = self.store.get_all_relations()["556677"]
        p_r = self._propose("relation_calibrate", {"actor_id": "556677", "pinned_min_stage": "偏爱", "relationship_label": "挚友兼饭搭", "note": "GM校准备注"})
        ok_r, msg_r = asyncio.run(apply_gm_proposal(self.plugin, p_r["proposal_id"]))
        self.assertTrue(ok_r, msg_r)
        mid_rel = self.store.get_all_relations()["556677"]
        self.assertEqual(mid_rel["保底阶段"], "偏爱")
        self.assertEqual(mid_rel["主观标签"], "挚友兼饭搭")

        ok_rr, msg_rr = asyncio.run(rollback_gm_proposal(self.plugin, p_r["proposal_id"]))
        self.assertTrue(ok_rr, msg_rr)
        after_rel = self.store.get_all_relations()["556677"]
        self.assertEqual(after_rel["保底阶段"], str(before_rel.get("保底阶段") or ""))
        self.assertEqual(after_rel["主观标签"], before_rel.get("主观标签"))

    def test_06_frontend_backend_action_parity(self) -> None:
        web_py = (PLUGIN_ROOT / "plugin_api" / "web_api.py").read_text(encoding="utf-8")
        app_js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        backend_actions = set(re.findall(r'action == "([^"]+)"', web_py))
        frontend_actions = set(re.findall(r'action:\s*"([^"]+)"', app_js))
        self.assertEqual(backend_actions - frontend_actions, set())
        self.assertIn("gm_proposal_rollback", backend_actions)
        self.assertIn("gm_proposal_rollback", frontend_actions)
        self.assertIn('data-gm-prop-rb="${esc(pr.proposal_id)}"', app_js)
        self.assertIn("↩ 回滚", app_js)
        self.assertIn("(12 工具", app_js)

    def test_07_forge_component_item_apply_and_rollback_integration(self) -> None:
        bridge = self.store.component_bridge()
        item_id = "ihh:custom_test_gm_porridge"
        if not (hasattr(bridge, "validate_custom_component_spec") and hasattr(bridge, "forge_custom_component_item") and hasattr(bridge, "remove_custom_component_item")):
            self.skipTest("Agent C custom component forge bridge methods not yet available")

        from core.item_bridge import DATA_PACK_DIR

        def _custom_files_for(target_id: str) -> list[Path]:
            found: list[Path] = []
            for sub in ("definitions/custom", "recipes/custom"):
                d = DATA_PACK_DIR / sub
                if d.is_dir():
                    for f in d.glob("*.json"):
                        if target_id in f.read_text(encoding="utf-8", errors="ignore"):
                            found.append(f)
            return found

        try:
            # Pre-clean any leftover from an interrupted prior run
            bridge.remove_custom_component_item(item_id)
            bridge.reload_datapacks()

            params = {
                "item_id": item_id,
                "display_name": "GM测试药膳粥",
                "components": {
                    "ihh:food": {"nutrition": 1.5, "saturation": 1.0},
                    "ihh:pharma": {"pk": {"satiety": 0.1, "warm_comfort": 0.4}},
                },
            }
            prop = self._propose("forge_component_item", params, title="锻造测试药膳粥")
            self.assertIn("药膳粥", self.store.get_gm_proposal(prop["proposal_id"])["summary"])
            pid = prop["proposal_id"]

            ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
            self.assertTrue(ok, msg)
            self.assertIn("已锻造自定义组件物品「GM测试药膳粥」", msg)
            self.assertIsNotNone(bridge.get_registry().get(item_id), "锻造后注册表中应存在该物品")
            files = _custom_files_for(item_id)
            self.assertTrue(files, "自定义 definitions JSON 文件应存在")
            self.assertTrue(all("custom" in f.parent.parts for f in files))

            ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
            self.assertTrue(ok_rb, msg_rb)
            self.assertIsNone(bridge.get_registry().get(item_id), "回滚后注册表中物品应消失")
            self.assertEqual(_custom_files_for(item_id), [], "回滚后自定义 JSON 文件应被删除")
            self.assertEqual(self.store.get_gm_proposal(pid)["status"], "rolled_back")

            # Also test recipe branch + rollback removing recipe JSON
            params_rec = dict(params)
            params_rec["recipe"] = {
                "type": "shapeless",
                "ingredients": [{"tag": "food:grain", "count": 1}],
                "result_count": 1,
            }
            prop2 = self._propose("forge_component_item", params_rec, title="锻造带配方的药膳粥")
            pid2 = prop2["proposal_id"]
            ok2, msg2 = asyncio.run(apply_gm_proposal(self.plugin, pid2))
            self.assertTrue(ok2, msg2)
            self.assertIn("并注册配方", msg2)
            files2 = _custom_files_for(item_id)
            self.assertTrue(any("recipes" in str(f) and "custom" in f.parent.parts for f in files2), "配方 custom JSON 应存在")
            ok_rb2, msg_rb2 = asyncio.run(rollback_gm_proposal(self.plugin, pid2))
            self.assertTrue(ok_rb2, msg_rb2)
            self.assertIsNone(bridge.get_registry().get(item_id))
            self.assertEqual(_custom_files_for(item_id), [], "回滚后物品与配方 JSON 均应被删除")
        finally:
            bridge.remove_custom_component_item("ihh:custom_test_gm_porridge")
            bridge.reload_datapacks()

    def test_08_chat_degraded_fallback_and_webapi_dispatch(self) -> None:
        from unittest.mock import patch
        from core.gm_advisor import GMAdvisor
        from core.models import ExtractorHealth
        from plugin_api.web_api import HabitatWebApi

        health = ExtractorHealth(available=True, source="test", provider_id="gm_test_model")

        class _FakeAgentCtx:
            def __init__(self, **kwargs):
                pass

        # 1) Tool loop raises -> degraded_fallback True (offline, mocked tool_loop_agent)
        class _CtxToolErr:
            async def tool_loop_agent(self, **kwargs):
                raise RuntimeError("simulated tool loop failure")

        with patch("core.gm_advisor._AstrAgentContext", _FakeAgentCtx):
            r_tl = asyncio.run(GMAdvisor.chat(
                context=_CtxToolErr(), gm_health=health, tools_svc=self.svc,
                store=self.store, user_message="测试工具循环异常",
            ))
        self.assertTrue(r_tl["ok"])
        self.assertTrue(r_tl["degraded_fallback"])

        # 2) Fallback branch (no tool_loop_agent) raises -> degraded_fallback True
        class _CtxSingle:
            pass

        async def _boom(*args, **kwargs):
            raise RuntimeError("simulated llm failure")

        with patch("core.gm_advisor.call_llm_with_safe_fallback", _boom):
            r_fb = asyncio.run(GMAdvisor.chat(
                context=_CtxSingle(), gm_health=health, tools_svc=self.svc,
                store=self.store, user_message="测试单轮回退异常",
            ))
        self.assertTrue(r_fb["ok"])
        self.assertTrue(r_fb["degraded_fallback"])

        # 3) Normal tool loop -> degraded_fallback False
        class _Resp:
            completion_text = "正常回复"

        class _CtxToolOk:
            async def tool_loop_agent(self, **kwargs):
                return _Resp()

        with patch("core.gm_advisor._AstrAgentContext", _FakeAgentCtx):
            r_ok = asyncio.run(GMAdvisor.chat(
                context=_CtxToolOk(), gm_health=health, tools_svc=self.svc,
                store=self.store, user_message="正常工具循环",
            ))
        self.assertFalse(r_ok["degraded_fallback"])

        # 4) Web API action wiring for apply / rollback / dismiss
        api = HabitatWebApi(self.plugin)
        p1 = self._propose("config_patch", {"key": "max_inject_chars", "value": 640})
        pid1 = p1["proposal_id"]
        ok1, msg1, d1 = asyncio.run(api.execute_action({"action": "gm_proposal_apply", "proposal_id": pid1}))
        self.assertTrue(ok1, msg1)
        self.assertEqual(d1["proposal_id"], pid1)
        self.assertEqual(d1["result"], msg1)

        ok2, msg2, d2 = asyncio.run(api.execute_action({"action": "gm_proposal_rollback", "proposal_id": pid1}))
        self.assertTrue(ok2, msg2)
        self.assertEqual(d2["result"], msg2)

        p2 = self._propose("maintenance_op", {"op": "rebuild_projections"})
        ok3, msg3, _ = asyncio.run(api.execute_action({"action": "gm_proposal_dismiss", "proposal_id": p2["proposal_id"]}))
        self.assertTrue(ok3, msg3)
        ok4, _, _ = asyncio.run(api.execute_action({"action": "gm_proposal_dismiss", "proposal_id": pid1}))
        self.assertFalse(ok4)


if __name__ == "__main__":
    unittest.main(verbosity=2)

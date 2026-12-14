from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import resolve_gm_provider  # noqa: E402
from core.gm_advisor import GMAdvisor, GMAdvisorTools  # noqa: E402
from core.gm_observer import GMObserver, collect_telemetry_snapshot, export_issue_developer_brief  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import ExtractorHealth  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class _Resp:
    def __init__(self, text: str) -> None:
        self.completion_text = text


class _FakeCtx:
    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.calls = 0

    async def llm_generate_with_fallback(self, **kwargs):
        self.calls += 1
        return _Resp(self.reply_text)


class TestV16GMObserverAndAdvisor(unittest.TestCase):
    def test_01_gm_provider_reuses_extractor_by_default_and_overrides_cleanly(self) -> None:
        ext = ExtractorHealth(available=True, source="host_functional_provider", provider_id="p_ext")
        g1 = resolve_gm_provider(None, {"gm_provider_id": ""}, ext)
        self.assertTrue(g1.available)
        self.assertEqual(g1.provider_id, "p_ext")

        g2 = resolve_gm_provider(None, {"gm_provider_id": "p_custom"}, ext)
        self.assertTrue(g2.available)
        self.assertEqual(g2.provider_id, "p_custom")

    def test_02_phase1_telemetry_dedup_issues_and_plugin_data_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "plugin_data"
            space_dir = root / "xinglan_space"
            data_dir.mkdir(parents=True, exist_ok=True)
            store = MemoryFieldStore(data_dir / "habitat.db")
            gm = SpaceGM(space_dir, store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                # Record 10 telemetry points with 50% trim rate -> triggers projector_trim_rate_high
                for i in range(10):
                    store.record_inject_telemetry(chars=540, trimmed=(i % 2 == 0), hard_cut=False, now=now - i * 60)

                fake_log = root / "astrbot.log"
                fake_log.write_text("[2026-12-12 22:00:00] [ERROR] [InnerHabitat] sample boom\n", encoding="utf-8")

                patrol_json = json.dumps(
                    {
                        "health_level": "attention",
                        "summary_md": "检测到24h内景截断率偏高与1条报错日志。",
                        "highlights": ["截断率 50%"],
                        "issues": [
                            {
                                "fingerprint": "custom_test_hint",
                                "severity": "info",
                                "category": "config",
                                "title": "测试优化提案",
                                "diagnosis": "建议适当放大预算",
                                "suggested_action": {"type": "config_tune", "key": "max_inject_chars", "recommended_value": 650, "reason": "减少截断"},
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                ctx = _FakeCtx(patrol_json)
                obs_md = data_dir / "GM运行观察.md"
                res = asyncio.run(
                    GMObserver.run_patrol(
                        store,
                        {"max_inject_chars": 550},
                        context=ctx,
                        gm_health=ExtractorHealth(available=True, source="gm_config", provider_id="p_gm"),
                        log_path=fake_log,
                        obs_md_path=obs_md,
                        trigger_kind="manual",
                        force_llm=True,
                        now=now,
                    )
                )
                self.assertEqual(res["health_level"], "degraded")
                self.assertTrue(obs_md.is_file())
                # Strict theater isolation: GM运行观察.md MUST NEVER be in XingLan_Space!
                self.assertFalse((space_dir / "GM运行观察.md").exists())
                self.assertFalse((space_dir / "内景" / "GM运行观察.md").exists())

                # Running patrol again deduplicates by fingerprint rather than duplicating issues!
                issues_before, tot_before = store.list_gm_issues(status="all")
                asyncio.run(
                    GMObserver.run_patrol(
                        store,
                        {"max_inject_chars": 550},
                        context=ctx,
                        gm_health=ExtractorHealth(available=True, source="gm_config", provider_id="p_gm"),
                        log_path=fake_log,
                        obs_md_path=obs_md,
                        trigger_kind="anomaly",
                        force_llm=False,
                        now=now + 60,
                    )
                )
                issues_after, tot_after = store.list_gm_issues(status="all")
                self.assertEqual(tot_before, tot_after)
                trim_iss = next(x for x in issues_after if x["fingerprint"] == "projector_trim_rate_high")
                self.assertEqual(trim_iss["occurrences"], 2)

                brief = export_issue_developer_brief(store, trim_iss["issue_id"], config={}, log_path=fake_log, version="0.16.0")
                self.assertIn("开发者诊断简报", brief)
                self.assertIn("sample boom", brief)
            finally:
                store.close()

    def test_03_phase2_gm_7_tools_and_isolated_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="维C", ts=now)
                store.calibrate_relation("2394211873", pinned_min_stage="偏爱", note="调试顾问测试", now=now)
                svc = GMAdvisorTools(
                    plugin_root=PLUGIN_ROOT,
                    store=store,
                    config={"max_inject_chars": 550, "session_blacklist": ["111222"]},
                    space_gm=gm,
                    extractor_health=ExtractorHealth(available=True, source="test", provider_id="ext_m"),
                    gm_health=ExtractorHealth(available=True, source="test", provider_id="gm_m"),
                    version="0.16.4",
                )
                traces: list[dict] = []
                toolset = svc.build_toolset(traces)
                self.assertEqual(len(toolset.tools), 11)

                snap_txt = svc.gm_get_system_snapshot()
                self.assertIn("0.16.4", snap_txt)
                self.assertIn("subsystems_inventory", snap_txt)
                sim_txt = svc.gm_simulate_injection("2394211873", is_group=False)
                self.assertIn("偏爱", sim_txt)
                sim_bl = svc.gm_simulate_injection("u1", is_group=True, umo="napcat:GroupMessage:111222")
                self.assertIn("session_blacklist", sim_bl)
                rel_txt = svc.gm_search_relations("维C")
                self.assertIn("调试顾问测试", rel_txt)
                doc_txt = svc.gm_read_config_and_docs("max_inject_chars")
                self.assertIn("max_inject_chars", doc_txt)
                mod_txt = svc.gm_inspect_space_modules("craft")
                self.assertIn("craft_recipe_add", mod_txt)
                self.assertIn("star_sand", mod_txt)
                src_txt = svc.gm_search_plugin_source("原料与合成工坊")
                self.assertIn("app.js", src_txt)
                iss_res = svc.gm_manage_issue("create", fingerprint="manual_diag_1", title="人工排查建单", diagnosis="确认测试")
                self.assertIn("iss_", iss_res)

                ctx = _FakeCtx("我已查阅系统快照：当前版本 0.16.4 运行正常。")
                chat_res = asyncio.run(
                    GMAdvisor.chat(
                        context=ctx,
                        gm_health=ExtractorHealth(available=True, source="test", provider_id="gm_m"),
                        tools_svc=svc,
                        store=store,
                        user_message="检查现在插件版本和健康情况",
                    )
                )
                self.assertTrue(chat_res["ok"])
                self.assertIn("0.16.4", chat_res["reply"])
                hist = store.get_gm_dialog_history()
                self.assertEqual(len(hist), 2)
                self.assertEqual(store.clear_gm_dialog_history(), 2)
            finally:
                store.close()

    def test_04_tiered_projector_no_hard_cut_and_extractor_self_heal(self) -> None:
        from core.models import HomeState
        from core.projector import Projector

        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "habitat.db")
            try:
                now = time.time()
                # 1. Projector trims spatial/trim lines gracefully before ever hard-cutting core!
                store.upsert_peer_context(
                    umo="napcat:FriendMessage:u1",
                    actor_id="u1",
                    other_intent_tom="刚和对方聊了一轮",
                    stance_hint="自然温和",
                    last_expectation="",
                )
                proj = Projector(store, max_chars=280, inject_minimal_when_neutral=True)
                home = HomeState(current_corner="desk", activity="在画案边整理笔记和写日记本", weather="晴朗")
                txt, _ = proj.build_context_text(
                    actor_id="u1",
                    actor_name="朋友",
                    is_group=False,
                    current_umo="napcat:FriendMessage:u1",
                    home=home,
                    now=now,
                )
                self.assertLessEqual(len(txt), 280)
                self.assertFalse(proj._last_was_hard_cut)

                # 2. Stale extractor_unavailable_no_error auto-resolves when extractor is healthy
                iss_id, _ = store.upsert_gm_issue(
                    fingerprint="extractor_unavailable_no_error",
                    severity="warn",
                    category="extractor",
                    title="抽取器标记不可用",
                    diagnosis="test",
                    now=now - 3600,
                )
                asyncio.run(
                    GMObserver.run_patrol(
                        store,
                        {},
                        extractor_health=ExtractorHealth(available=True, source="test", provider_id="ok_m"),
                        now=now,
                    )
                )
                self.assertEqual(store.get_gm_issue(iss_id)["status"], "resolved")
            finally:
                store.close()

        js = (PLUGIN_ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        self.assertIn("data-gm-obs-toggle", js)
        self.assertIn("trigger_kind", js)
        self.assertIn("btn-gm-brief-copy", js)
        self.assertIn("hasEnvelope", js)


if __name__ == "__main__":
    unittest.main(verbosity=2)

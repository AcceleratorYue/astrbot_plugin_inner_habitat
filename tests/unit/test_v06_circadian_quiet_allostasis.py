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

from core.affect_engine import AffectEngine, select_efe_regulation_policy  # noqa: E402
from core.circadian import compute_circadian_status, run_dream_consolidation_cycle  # noqa: E402
from core.cot_extractor import validate_and_normalize_appraisal  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import AppraisalResult, CommittedSnapshot, DynamicsParams, ExtractorHealth, TurnEvidence  # noqa: E402
from core.quiet_resolver import QuietHoursResolver  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV06CircadianQuietAllostasis(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.root / "Space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.gm.rebuild_projections()

        self.qcfg_path = self.root / "quiet_cfg.json"
        self.qstate_path = self.root / "quiet_state.json"
        self.holiday_path = self.root / "holidays.json"
        self.cmd_cfg_path = self.root / "cmd_cfg.json"
        self.qcfg_path.write_text(
            json.dumps(
                {
                    "enabled": True,
                    "scope": "all",
                    "holiday_enabled": True,
                    "bypass_admins": True,
                    "extra_admin_ids": [],
                    "schemes": [
                        {
                            "name": "工作日高峰",
                            "weekdays": "1,2,3,4,5",
                            "windows": ["09:00-12:00", "14:00-18:00"],
                            "holidays": "skip",
                            "enabled": True,
                            "whitelist": [],
                            "exempt_sessions": ["3001", "910170", "957302"],
                            "session_filter_mode": "exempt",
                        },
                        {
                            "name": "夜间宵禁",
                            "weekdays": "",
                            "windows": ["00:00-06:00"],
                            "holidays": "run",
                            "enabled": True,
                            "whitelist": [],
                            "exempt_sessions": [],
                            "session_filter_mode": "whitelist",
                        },
                        {
                            "name": "鱼群静默",
                            "enabled": True,
                            "weekdays": "",
                            "windows": ["08:00-12:00", "14:00-18:00", "00:00-6:00"],
                            "holidays": "run",
                            "whitelist": ["735668", "751966"],
                            "exempt_sessions": [],
                            "session_filter_mode": "whitelist",
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.qstate_path.write_text(json.dumps({"exempt_groups": [], "temp_silences": {}}), encoding="utf-8")
        self.holiday_path.write_text(
            json.dumps({"days": [["2026-10-01", "国庆节", True]]}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.cmd_cfg_path.write_text(json.dumps({"admins_id": ["10001"]}), encoding="utf-8")
        self.qr = QuietHoursResolver(
            config_path=self.qcfg_path,
            state_path=self.qstate_path,
            holiday_path=self.holiday_path,
            cmd_config_path=self.cmd_cfg_path,
        )

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_quiet_hours_per_group_and_admin_exemption(self) -> None:
        t_0930 = datetime(2026, 12, 10, 9, 30).timestamp()
        st_fish = self.qr.resolve_target(target_umo="napcat:GroupMessage:751966", now=t_0930)
        self.assertTrue(st_fish.active_for_target)
        self.assertIn("鱼群静默", st_fish.matched_schemes)

        st_exempt = self.qr.resolve_target(target_umo="napcat:GroupMessage:910170", now=t_0930)
        self.assertFalse(st_exempt.active_for_target)

        t_0830 = datetime(2026, 12, 10, 8, 30).timestamp()
        self.assertTrue(self.qr.resolve_target(target_umo="napcat:GroupMessage:888888", now=t_0930).active_for_target)
        self.assertFalse(self.qr.resolve_target(target_umo="napcat:GroupMessage:888888", now=t_0830).active_for_target)
        self.assertTrue(self.qr.resolve_target(target_umo="napcat:GroupMessage:751966", now=t_0830).active_for_target)

        # Holiday skip checks tuple list format cleanly
        t_hol = datetime(2026, 10, 1, 9, 30).timestamp()
        self.assertFalse(self.qr.resolve_target(target_umo="napcat:GroupMessage:888888", now=t_hol).active_for_target)

        t_0230 = datetime(2026, 12, 10, 2, 30).timestamp()
        st_night_grp = self.qr.resolve_target(target_umo="napcat:GroupMessage:910170", now=t_0230)
        self.assertTrue(st_night_grp.active_for_target)
        self.assertTrue(st_night_grp.is_nocturnal_curfew)

        st_admin_priv = self.qr.resolve_target(target_umo="napcat:FriendMessage:10001", now=t_0230)
        self.assertTrue(st_admin_priv.admin_exempt)
        self.assertFalse(st_admin_priv.active_for_target)

        st_admin_in_fish = self.qr.resolve_target(
            target_umo="napcat:GroupMessage:751966", caller_actor_id="10001", now=t_0930
        )
        self.assertTrue(st_admin_in_fish.admin_exempt)
        self.assertFalse(st_admin_in_fish.active_for_target)

    def test_02_circadian_dream_cycle_and_livingmemory_linkage(self) -> None:
        from datetime import timedelta

        dt_0230 = datetime.now().replace(hour=2, minute=30, second=0, microsecond=0)
        t_0230 = dt_0230.timestamp()
        y_key = (dt_0230 - timedelta(days=1)).strftime("%Y-%m-%d")
        circ = compute_circadian_status(store=self.store, quiet_resolver=self.qr, now=t_0230)
        self.assertEqual(circ.phase, "sleeping_dream")
        self.assertFalse(circ.allow_social_autonomous)
        self.assertTrue(circ.dream_due_tonight)

        now_real = t_0230 - 600.0
        seq1 = self.store.next_turn_seq()
        snap = CommittedSnapshot(
            state_version=1,
            last_committed_turn_seq=seq1,
            slow_mood={"levels": {"irritated": 0.95}, "velocity": {}},
            emotional_debt=[
                {"summary": "群里突然被呛了一下还没缓过来", "weight": 0.85, "ts": now_real - 3600},
                {"summary": "约定好发的文件一直没回", "weight": 0.65, "ts": now_real - 7200},
            ],
            updated_at=now_real,
        )
        ok_seed, _, _ = self.store.commit_affect_cas(
            run_id="r_pre",
            umo="napcat:GroupMessage:910170",
            turn_seq=seq1,
            base_state_version=0,
            evidence_mode="cot",
            new_snapshot=snap,
            audit_payload={},
            max_stale_age_sec=86400.0,
        )
        self.assertTrue(ok_seed)

        calls = {"consolidation": 0, "maintenance": 0}

        class _FakeCM:
            _last_run_at = 0.0

            async def maybe_run(self, trigger: str):
                calls["consolidation"] += 1
                return {"trigger": trigger, "merged": 2}

        class _FakeAM:
            async def run_maintenance(self):
                calls["maintenance"] += 1
                return {"expired": 1}

        # Seed yesterday's raw fragmented diary when running at 02:30
        yesterday_diary = self.gm.diary_dir / f"{y_key}.md"
        yesterday_diary.write_text(
            f"# 星澜日记 · {y_key}\n\n## 12:17\n肚子空空的吹风。\n\n## 20:40\n收到热白饭和蛋挞吃掉了。\n",
            encoding="utf-8",
        )

        fake_lm_star = type(
            "LMStar",
            (),
            {
                "initializer": type(
                    "Init",
                    (),
                    {
                        "is_initialized": True,
                        "consolidation_manager": _FakeCM(),
                        "atom_lifecycle_manager": _FakeAM(),
                    },
                )()
            },
        )()
        fake_ctx = type(
            "Ctx",
            (),
            {
                "get_registered_star": lambda _self, name: (
                    type("Meta", (), {"activated": True, "star_cls": fake_lm_star})()
                    if name == "astrbot_plugin_livingmemory"
                    else None
                ),
                "llm_generate_with_fallback": lambda _self, **kw: asyncio.sleep(
                    0,
                    result=type(
                        "Resp",
                        (),
                        {
                            "completion_text": json.dumps(
                                {
                                    "dream_narrative": "今晚梦到一片很安静的星海，白天的磕绊都变成气泡浮散了。",
                                    "polished_daily_diary": "今天从中午吹风到晚上吃上热白饭和蛋挞，折腾了一天但最后心里还是暖暖收尾。",
                                    "resolved_debt_indices": [0],
                                    "reappraisal_note": "意识到那只是群里随口插科打诨，不算恶意",
                                    "next_day_thought": "明天再温和问问文件进度",
                                    "scar_candidates": [
                                        {
                                            "text": "约定好晚上按时睡前收尾",
                                            "source_ref": "diary:2026-12-09",
                                            "scope": "#全局",
                                        }
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        },
                    )(),
                ),
            },
        )()

        ok, msg, detail = asyncio.run(
            run_dream_consolidation_cycle(
                context=fake_ctx,
                health=ExtractorHealth(available=True, source="mock", provider_id="mock"),
                store=self.store,
                space_gm=self.gm,
                force=False,
                now=t_0230,
                lm_maintenance_enabled=True,
            )
        )
        self.assertTrue(ok, msg)
        self.assertEqual(calls["consolidation"], 1)
        self.assertEqual(calls["maintenance"], 1)
        self.assertTrue(Path(detail["dream_file"]).is_file())
        self.assertEqual(detail["archived_diary"], f"{y_key}.md")
        self.assertEqual(detail["scars_written"], 1)
        self.assertTrue((self.gm.diary_dir / ".raw" / f"{y_key}.raw.md").is_file())
        archived_txt = yesterday_diary.read_text(encoding="utf-8")
        self.assertIn("<!-- ARCHIVED_DIARY -->", archived_txt)
        self.assertIn("暖暖收尾", archived_txt)
        self.assertIn("约定好晚上按时睡前收尾", self.gm.scars_file.read_text(encoding="utf-8"))
        after = self.store.get_committed_snapshot()
        self.assertEqual(len(after.emotional_debt), 1)
        self.assertLess(after.slow_mood["levels"]["irritated"], 0.95)
        self.assertEqual(len(self.store.get_thought_pool()), 1)

        ok2, _, _ = asyncio.run(
            run_dream_consolidation_cycle(
                context=fake_ctx,
                health=ExtractorHealth(available=True, source="mock", provider_id="mock"),
                store=self.store,
                space_gm=self.gm,
                force=False,
                now=t_0230 + 600,
            )
        )
        self.assertFalse(ok2)

    def test_03_active_inference_allostasis_and_3stage_tom(self) -> None:
        bad = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "stage1_observation": "用户问为什么这么贵",
                    "stage2_mental_state": "",
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "other",
                            "concern": "在犹豫对方态度",
                            "direction": "guard",
                            "persistence": "fleeting",
                            "evidence_type": "clear_utterance",
                            "anchor": "这么贵",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        )
        self.assertFalse(bad.valid)
        self.assertEqual(bad.reject_reason, "missing_stage2_mental_state_for_non_neutral")

        now = time.time()
        snap = CommittedSnapshot(
            slow_mood={"levels": {"irritated": 1.0}, "velocity": {}},
            emotional_debt=[{"summary": "落空", "weight": 0.85, "ts": now - 60}],
            updated_at=now - 60,
        )
        ev = TurnEvidence(
            run_id="r1",
            umo="napcat:GroupMessage:1001",
            turn_seq=1,
            base_state_version=0,
            actor_id="u1",
            actor_name="u1",
            is_group=True,
            user_text="hi",
            evidence_mode="cot",
            cot_window_text="",
            cot_sha1="",
            cot_chars=0,
            assistant_text="",
        )
        out, meta = AffectEngine.evolve_snapshot(
            snap,
            AppraisalResult(is_emotionally_neutral=True),
            ev,
            now=now,
            fatigue_level=0.75,
            items_active_count=0,
        )
        self.assertGreaterEqual(out.allostatic_load, DynamicsParams().allostasis_load_threshold)
        self.assertTrue(out.allostatic_policy in {"situation_retreat", "cognitive_reappraisal"})
        self.assertTrue(bool(meta["allostatic_policy"]))

        pol_att, _ = select_efe_regulation_policy(
            allostatic_load=0.85,
            slow_levels={"irritated": 0.9},
            debt_list=[],
            fatigue_level=0.1,
            items_active_count=2,
            thoughts_active_count=1,
        )
        self.assertEqual(pol_att, "attentional_deployment")

        out_aligned, _ = AffectEngine.evolve_snapshot(
            snap,
            AppraisalResult(
                expectation_next={"expect": "接下来聊得顺", "prev_check": "aligned"},
                is_emotionally_neutral=True,
            ),
            ev,
            now=now,
        )
        self.assertLess(out_aligned.emotional_debt[0]["weight"], 0.85)


if __name__ == "__main__":
    unittest.main(verbosity=2)

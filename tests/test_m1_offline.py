from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.affect_engine import AffectEngine  # noqa: E402
from core.cot_extractor import (  # noqa: E402
    ExtractorCircuitBreaker,
    collect_turn_evidence,
    run_appraisal_extraction,
    validate_and_normalize_appraisal,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, ExtractorHealth, SpaceEvent  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class _FakePart:
    def __init__(self, ptype: str, think: str = "", text: str = "", encrypted: str | None = None) -> None:
        self.type = ptype
        self.think = think
        self.text = text
        self.encrypted = encrypted


class _FakeMsg:
    def __init__(self, role: str, content, tool_calls=None) -> None:
        self.role = role
        self.content = content
        self.tool_calls = tool_calls or []


class _FakeRunCtx:
    def __init__(self, messages, run_end_reason="completed") -> None:
        self.messages = messages
        self.run_end_reason = run_end_reason


class _FakeResp:
    def __init__(self, completion_text: str = "", reasoning_content: str | None = None) -> None:
        self.completion_text = completion_text
        self.reasoning_content = reasoning_content


class _MockContextLLM:
    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls = 0

    async def llm_generate_with_fallback(self, **kwargs):
        self.calls += 1
        txt = self._replies.pop(0) if self._replies else "{}"
        return _FakeResp(completion_text=txt)


class TestM1Offline(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.space_root = self.root / "XingLan_Space"
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.space_root, self.store)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_turn_slicing_tool_thinkpart_and_encrypted_skip(self) -> None:
        # Prior turn has old ThinkPart that MUST NOT be captured again
        prior_msgs = [
            _FakeMsg("user", "昨天的问题"),
            _FakeMsg("assistant", [_FakePart("think", think="OLD_TURN_SECRET_COT"), _FakePart("text", text="旧回复")]),
            _FakeMsg("user", "今天你是不是不高兴了？"),
        ]
        start_idx = len(prior_msgs)
        # Current turn: intermediate tool call with ThinkPart + final reply cleared by suanle_bushuo
        turn_msgs = [
            _FakeMsg(
                "assistant",
                [_FakePart("think", think="他在试探我，先看看桌上记录再决定怎么回")],
                tool_calls=[{"function": {"name": "keep_silent"}}],
            ),
            _FakeMsg("tool", "ok"),
            _FakeMsg("assistant", [_FakePart("think", think="算了，先忍住不呛他")]),
        ]
        ctx = _FakeRunCtx(prior_msgs + turn_msgs)
        # Simulate suanle clearing resp after appending ThinkPart
        cleared_resp = _FakeResp(completion_text="", reasoning_content="")

        ev = collect_turn_evidence(
            run_id="run_t1",
            umo="napcat:GroupMessage:910878640",
            turn_seq=1,
            base_state_version=0,
            actor_id="2725677369",
            actor_name="大肥鱼",
            is_group=True,
            user_text="今天你是不是不高兴了？",
            run_context=ctx,
            response=cleared_resp,
            kept_silent=True,
            silent_reason="不想理这句试探",
            start_msg_idx=start_idx,
        )
        self.assertEqual(ev.evidence_mode, "cot")
        self.assertNotIn("OLD_TURN_SECRET_COT", ev.cot_window_text)
        self.assertIn("他在试探我", ev.cot_window_text)
        self.assertIn("先忍住不呛他", ev.cot_window_text)
        self.assertEqual(ev.tool_calls, ["keep_silent"])
        self.assertIn("选择沉默", ev.assistant_text)

        # Encrypted-only ThinkPart must NOT be analyzed as CoT -> fallback to overt_appraisal
        enc_msgs = [
            _FakeMsg("user", "早安"),
            _FakeMsg("assistant", [_FakePart("think", think="", encrypted="opaque_sig_123"), _FakePart("text", text="早呀")]),
        ]
        ev_enc = collect_turn_evidence(
            run_id="run_enc",
            umo="napcat:FriendMessage:1",
            turn_seq=2,
            base_state_version=0,
            actor_id="1",
            actor_name="A",
            is_group=False,
            user_text="早安",
            run_context=_FakeRunCtx(enc_msgs),
            response=_FakeResp(completion_text="早呀"),
            start_msg_idx=1,
        )
        self.assertEqual(ev_enc.evidence_mode, "overt_appraisal")
        self.assertEqual(ev_enc.cot_chars, 0)
        self.assertEqual(ev_enc.cot_window_text, "")

    def test_02_validator_rejects_numeric_and_missing_anchors(self) -> None:
        bad_num = json.dumps(
            {
                "is_emotionally_neutral": False,
                "happiness": 0.85,
                "salient_concerns": [
                    {
                        "target_ref": "other",
                        "concern": "开心",
                        "direction": "approach",
                        "persistence": "fleeting",
                        "anchor": "他说早安",
                    }
                ],
            },
            ensure_ascii=False,
        )
        r_bad = validate_and_normalize_appraisal(bad_num)
        self.assertFalse(r_bad.valid)
        self.assertIn("forbidden_numeric_keys", r_bad.reject_reason)

        # Missing anchor should drop concern; if all dropped, fail validation
        no_anchor = json.dumps(
            {
                "is_emotionally_neutral": False,
                "salient_concerns": [
                    {
                        "target_ref": "other",
                        "concern": "有点纠结",
                        "direction": "guard",
                        "persistence": "lingering",
                        "anchor": "",
                    }
                ],
            },
            ensure_ascii=False,
        )
        self.assertFalse(validate_and_normalize_appraisal(no_anchor).valid)

        # Valid tension coexistence (approach + guard simultaneously)
        valid_mixed = json.dumps(
            {
                "is_emotionally_neutral": False,
                "salient_concerns": [
                    {
                        "target_ref": "other",
                        "concern": "想顺着他接话",
                        "direction": "approach",
                        "persistence": "lingering",
                        "anchor": "原话：给你留了糖",
                    },
                    {
                        "target_ref": "self",
                        "concern": "又怕刚才闹的别扭还没揭过去",
                        "direction": "guard",
                        "persistence": "lingering",
                        "anchor": "CoT：先别急着松口",
                    },
                ],
                "other_intent_tom": "借送糖来缓和气氛",
                "stance_hint": "领情但不立刻全软下来",
                "open_loop_action": {"op": "add", "summary": "确认一下糖是不是他专门买的"},
                "expectation_next": {"expect": "他会顺势解释刚才的事", "prev_check": "mild_gap"},
            },
            ensure_ascii=False,
        )
        r_ok = validate_and_normalize_appraisal(valid_mixed)
        self.assertTrue(r_ok.valid)
        self.assertEqual(len(r_ok.salient_concerns), 2)

    def test_03_extractor_retry_and_circuit_breaker(self) -> None:
        health = ExtractorHealth(available=True, source="host_functional_provider", provider_id="mini")
        ev = collect_turn_evidence(
            run_id="r1",
            umo="u1",
            turn_seq=1,
            base_state_version=0,
            actor_id="100",
            actor_name="Tester",
            is_group=False,
            user_text="hello",
            run_context=_FakeRunCtx([]),
            response=_FakeResp("hi"),
        )
        good_json = json.dumps({"is_emotionally_neutral": True, "salient_concerns": []})
        mock_ctx = _MockContextLLM(["not-json-at-all", good_json])
        res = asyncio.run(run_appraisal_extraction(mock_ctx, health, ev))
        self.assertTrue(res.valid)
        self.assertEqual(mock_ctx.calls, 2)

        breaker = ExtractorCircuitBreaker(failure_threshold=3, cooldown_sec=60.0)
        self.assertFalse(breaker.record_failure("e1", now=100))
        self.assertFalse(breaker.record_failure("e2", now=101))
        self.assertTrue(breaker.record_failure("e3", now=102))
        self.assertFalse(breaker.allow(now=120))
        self.assertTrue(breaker.allow(now=170))
        breaker.record_success()
        self.assertTrue(breaker.allow(now=171))

    def test_04_dynamics_coexisting_tensions_and_allostasis(self) -> None:
        # Step 1: mixed approach + guard -> mood summary must preserve coexistence
        mixed = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "other",
                            "concern": "想搭理他",
                            "direction": "approach",
                            "persistence": "lingering",
                            "anchor": "原话：给你带了白饭",
                        },
                        {
                            "target_ref": "self",
                            "concern": "还记着刚才的玩笑",
                            "direction": "guard",
                            "persistence": "lingering",
                            "anchor": "CoT：先别全信",
                        },
                    ],
                },
                ensure_ascii=False,
            )
        )
        ev = collect_turn_evidence(
            run_id="r_mix",
            umo="u1",
            turn_seq=1,
            base_state_version=0,
            actor_id="2",
            actor_name="User2",
            is_group=True,
            user_text="给你带了白饭",
            run_context=_FakeRunCtx([]),
            response=_FakeResp("哼，谢谢咯"),
        )
        snap = CommittedSnapshot(updated_at=1000.0)
        snap, _ = AffectEngine.evolve_snapshot(snap, mixed, ev, now=1010.0)
        self.assertIn("拉扯", snap.mood_summary_text)
        self.assertNotIn("0.", snap.mood_summary_text)

        # Step 2: sustained negative guard/irritated across >=6 turns triggers allostatic regulator
        neg = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "other",
                            "concern": "反复被拿尾巴开玩笑",
                            "direction": "irritated",
                            "persistence": "deep",
                            "anchor": "原话：大肥鱼",
                        }
                    ],
                    "expectation_next": {"expect": "他等下还会逗我", "prev_check": "sharp_gap"},
                },
                ensure_ascii=False,
            )
        )
        t = 2000.0
        for seq in range(2, 11):
            ev.turn_seq = seq
            snap, ep_meta = AffectEngine.evolve_snapshot(snap, neg, ev, now=t + seq * 60)
        self.assertTrue(snap.allostatic_drive)
        self.assertTrue(snap.allostatic_policy in {"cognitive_reappraisal", "situation_retreat", "expression_modulation", "attentional_deployment"})
        self.assertGreaterEqual(snap.allostatic_load, 0.72)
        self.assertGreaterEqual(len(snap.emotional_debt), 1)
        self.assertEqual(ep_meta["ape_level"], "sharp_gap")

    def test_05_digest_only_and_persistent_turn_seq(self) -> None:
        raw_secret = "SECRET_RAW_COT_MUST_NEVER_BE_WRITTEN"
        self.gm.append_judge_digest(
            {
                "schema": "inner_habitat.judge_digest/1",
                "turn_seq": 1,
                "evidence_mode": "cot",
                "cot_sha1": "abc123",
                "cot_chars": len(raw_secret),
                "cot_window_text": raw_secret,  # must be stripped!
            }
        )
        digest_txt = self.gm.judge_digest_file.read_text(encoding="utf-8")
        self.assertNotIn(raw_secret, digest_txt)
        self.assertIn("abc123", digest_txt)

        s1 = self.store.next_turn_seq()
        s2 = self.store.next_turn_seq()
        self.assertEqual(s2, s1 + 1)
        self.store.close()
        reopened = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        try:
            s3 = reopened.next_turn_seq()
            self.assertEqual(s3, s2 + 1)
        finally:
            reopened.close()

    def test_06_cross_group_desk_item_seen_cap(self) -> None:
        now = time.time()
        self.gm.record_external_event(
            SpaceEvent(
                event_id="evt_cap_1",
                ts=now,
                kind="feed",
                actor_id="2394211873",
                actor_name="维C",
                source_umo="napcat:GroupMessage:910878640",
                trust_tier="admin",
                item_key="rice",
                display_name="热白饭",
                payload={"raw_text": "test"},
                idempotency_key="cap_k1",
            ),
            create_item={"item_id": "item_cap_1", "physical_props": {"temp": "hot"}},
        )
        proj = Projector(self.store, max_chars=380, inject_minimal_when_neutral=False, max_cross_group_seen=3)
        for _ in range(3):
            txt, surfaced = proj.build_context_text(
                actor_id="999",
                actor_name="路人",
                is_group=True,
                current_umo="napcat:GroupMessage:957302634",
                now=now + 10,
            )
            self.assertEqual(surfaced, ["evt_cap_1"])
            self.assertIn("热白饭", txt)
            self.store.mark_events_seen(surfaced, now=now + 10)

        # 4th time in unrelated group -> suppressed from nagging prompt (still in 桌面.md!)
        txt4, surfaced4 = proj.build_context_text(
            actor_id="999",
            actor_name="路人",
            is_group=True,
            current_umo="napcat:GroupMessage:957302634",
            now=now + 20,
        )
        self.assertEqual(surfaced4, [])
        self.assertEqual(txt4, "")
        self.assertIn("热白饭", self.gm.desk_file.read_text(encoding="utf-8"))

    def test_07_hook_priority_sort_order(self) -> None:
        # Mirror star_handler.py:26 sort key: -priority (larger runs first)
        handlers = [
            ("attention_gate_llm", 900000),
            ("reasoning_guard_llm", 100000),
            ("smart_reply_tag_llm", 90000),
            ("inner_habitat_llm", 5000),
            ("astrna_llm", 1000),
            ("context_aware_llm", -10),
            ("reply_budget_llm", -100000),
        ]
        ordered = [name for name, _ in sorted(handlers, key=lambda x: -x[1])]
        self.assertLess(ordered.index("smart_reply_tag_llm"), ordered.index("inner_habitat_llm"))
        self.assertLess(ordered.index("inner_habitat_llm"), ordered.index("astrna_llm"))

        resp_order = [
            name
            for name, _ in sorted(
                [("inner_habitat_resp", 120), ("suanle_resp", 90)], key=lambda x: -x[1]
            )
        ]
        self.assertEqual(resp_order, ["inner_habitat_resp", "suanle_resp"])

        done_order = [
            name
            for name, _ in sorted(
                [("suanle_done", 90), ("inner_habitat_done", -100)], key=lambda x: -x[1]
            )
        ]
        self.assertEqual(done_order, ["suanle_done", "inner_habitat_done"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

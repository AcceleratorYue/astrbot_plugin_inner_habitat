from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.affect_engine import AffectEngine, _derive_mention_policy  # noqa: E402
from core.cot_extractor import (  # noqa: E402
    collect_turn_evidence,
    sanitize_bystander_appraisal,
    validate_and_normalize_appraisal,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, SalientConcern  # noqa: E402
from core.projector import Projector  # noqa: E402


class _FakeRunCtx:
    def __init__(self, messages: list) -> None:
        self.messages = messages


class _FakeResp:
    def __init__(self, text: str) -> None:
        self.completion_text = text


class TestV142AffectBalance(unittest.TestCase):
    def test_01_bystander_keep_silent_guard_and_playful_teasing_sanitized(self) -> None:
        ev_silent = collect_turn_evidence(
            run_id="r_sil",
            umo="napcat:GroupMessage:910170",
            turn_seq=1,
            base_state_version=0,
            actor_id="u_other",
            actor_name="群友",
            is_group=True,
            user_text="你们看这个攻略",
            run_context=_FakeRunCtx([]),
            response=_FakeResp(""),
            kept_silent=True,
        )
        raw_silent = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "self",
                            "concern": "话题与自己无关，没人在叫我，选择保持旁观不插话",
                            "direction": "guard",
                            "persistence": "fleeting",
                            "anchor": "没人在叫我，也没有插话必要",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        )
        cleaned = sanitize_bystander_appraisal(raw_silent, ev_silent)
        self.assertTrue(cleaned.is_emotionally_neutral)
        self.assertEqual(cleaned.salient_concerns, [])

        # Playful fleeting banter labeled irritated -> downgraded to approach!
        ev_chat = collect_turn_evidence(
            run_id="r_banter",
            umo="napcat:GroupMessage:910170",
            turn_seq=2,
            base_state_version=0,
            actor_id="admin",
            actor_name="维C",
            is_group=True,
            user_text="笨笨鱼",
            run_context=_FakeRunCtx([]),
            response=_FakeResp("谁是笨笨鱼"),
            kept_silent=False,
        )
        raw_banter = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "other",
                            "concern": "被喊笨笨鱼时撒娇佯嗔嘴硬反驳",
                            "direction": "irritated",
                            "persistence": "fleeting",
                            "anchor": "谁是笨笨鱼",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        )
        cleaned_b = sanitize_bystander_appraisal(raw_banter, ev_chat)
        self.assertEqual(cleaned_b.salient_concerns[0].direction, "approach")

    def test_02_guard_does_not_erode_approach_and_positive_policy_surfaces(self) -> None:
        ev = collect_turn_evidence(
            run_id="r_pos",
            umo="napcat:FriendMessage:10001",
            turn_seq=1,
            base_state_version=0,
            actor_id="10001",
            actor_name="主人",
            is_group=False,
            user_text="抱抱你",
            run_context=_FakeRunCtx([]),
            response=_FakeResp("嗯"),
        )
        snap = CommittedSnapshot(
            fast_tensions={
                "approach": {"level": 0.90, "concern": "被他温柔抱住有点开心", "anchor": "抱抱你", "updated_at": 1000.0},
            },
            slow_mood={"levels": {"approach": 0.60}, "velocity": {}},
            updated_at=1000.0,
        )
        # Simulated bystander guard elsewhere MUST NOT slash approach * 0.72 anymore!
        guard_app = validate_and_normalize_appraisal(
            json.dumps(
                {
                    "is_emotionally_neutral": False,
                    "salient_concerns": [
                        {
                            "target_ref": "self",
                            "concern": "群内微存警惕",
                            "direction": "guard",
                            "persistence": "fleeting",
                            "anchor": "保持边界",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        )
        ev.turn_seq = 2
        snap_after, _ = AffectEngine.evolve_snapshot(snap, guard_app, ev, now=1060.0)
        self.assertGreater(snap_after.fast_tensions["approach"]["level"], 0.85)

        # Mixed approach + guard yields warm_express/explicit_share rather than locking into tone_only
        mixed_c = [
            SalientConcern("other", "嘴上抗议心里开心", "approach", "lingering", "a"),
            SalientConcern("self", "公开场合保留点边界", "guard", "fleeting", "b"),
        ]
        pol = _derive_mention_policy(mixed_c, "mid", "")
        self.assertIn(pol, {"warm_express", "explicit_share"})

        with tempfile.TemporaryDirectory() as td:
            store = MemoryFieldStore(Path(td) / "h.db")
            try:
                now_ts = time.time()
                snap_pos = CommittedSnapshot(
                    fast_tensions={
                        "curious": {"level": 1.1, "concern": "对新话题有点好奇", "anchor": "a", "updated_at": now_ts},
                        "approach": {"level": 0.65, "concern": "收到他递来的礼物很开心", "anchor": "b", "updated_at": now_ts},
                    },
                    mention_policy="warm_express",
                    mood_summary_text="因「对新话题有点好奇」而心里勾起了好奇",
                    updated_at=now_ts,
                )
                ok_cas, _, rej = store.commit_affect_cas(
                    run_id="r_p", umo="u1", turn_seq=1, base_state_version=0, evidence_mode="cot", new_snapshot=snap_pos, audit_payload={}
                )
                self.assertTrue(ok_cas, rej)
                proj = Projector(store, max_chars=460)
                txt, _ = proj.build_context_text(actor_id="10001", actor_name="主人", is_group=False, now=now_ts + 10)
                self.assertIn("想亲近搭话", txt)
                self.assertIn("暖意", txt)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

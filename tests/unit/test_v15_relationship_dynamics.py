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

from core.continuity_monitor import BlackoutWindow  # noqa: E402
from core.cot_extractor import collect_turn_evidence, validate_and_normalize_appraisal  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.relationship_engine import RelationshipBond, RelationshipEngine  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class _FakeRunCtx:
    def __init__(self, messages: list) -> None:
        self.messages = messages


class _FakeResp:
    def __init__(self, text: str) -> None:
        self.completion_text = text


class TestV15RelationshipDynamics(unittest.TestCase):
    def test_01_five_stage_backfill_and_public_private_projector_cues(self) -> None:
        axes = RelationshipEngine.backfill_axes_from_counts(
            interact_count=129,
            feed_count=30,
            judged_count=84,
            affection_evidence=30,
            stage="熟人",
        )
        bond = RelationshipBond(
            actor_id="2394211873",
            display_name="维C",
            interact_count=129,
            feed_count=30,
            judged_count=84,
            affection_evidence=30,
            **axes,
        )
        stage, peak = RelationshipEngine.compute_stage(bond)
        self.assertEqual(stage, "偏爱")
        self.assertEqual(peak, "偏爱")
        bond.stage = stage

        priv_cue = RelationshipEngine.render_projector_cue(bond, is_group=False)
        grp_cue = RelationshipEngine.render_projector_cue(bond, is_group=True)
        self.assertIn("偏爱", priv_cue)
        self.assertIn("撒娇", priv_cue)
        self.assertIn("外人", grp_cue)

        stranger_cue = RelationshipEngine.render_projector_cue(
            RelationshipBond(actor_id="999", display_name="路人"), is_group=True
        )
        self.assertIn("初见", stranger_cue)
        self.assertNotIn("撒娇", stranger_cue)

    def test_02_blackout_exempt_neglect_decay_and_estranged_reunion(self) -> None:
        t0 = 1_765_000_000.0
        bond = RelationshipBond(
            actor_id="u1",
            display_name="老友",
            stage="挚友",
            peak_stage="挚友",
            interact_count=45,
            familiarity=0.65,
            warmth=0.62,
            trust=0.58,
            playfulness=0.55,
            last_seen_ms=int(t0 * 1000),
            last_decay_at=t0,
        )
        t_later = t0 + 10 * 86400.0

        # 1. If the entire 10-day gap was host hibernation, ZERO neglect decay occurs!
        hib_win = BlackoutWindow(
            window_id="hib1",
            kind="hibernation",
            sub_reason="graceful_stop",
            scope="all",
            started_at=t0,
            ended_at=t_later,
            duration_sec=10 * 86400.0,
        )
        b_immune = RelationshipBond(
            actor_id="u1",
            display_name="老友",
            stage="挚友",
            peak_stage="挚友",
            interact_count=45,
            familiarity=0.65,
            warmth=0.62,
            trust=0.58,
            playfulness=0.55,
            last_seen_ms=int(t0 * 1000),
            last_decay_at=t0,
        )
        RelationshipEngine.advance_decay(b_immune, now=t_later, blackout_windows=[hib_win])
        self.assertAlmostEqual(b_immune.warmth, 0.62, places=3)
        self.assertEqual(b_immune.bond_arc, "steady")

        # 2. Without blackout, 10 real days idle decays warmth/familiarity & triggers estranged arc
        RelationshipEngine.advance_decay(bond, now=t_later, blackout_windows=[])
        self.assertLess(bond.warmth, 0.62)
        self.assertEqual(bond.bond_arc, "estranged")

        # Fixed anti-abuse arc: returning interaction recovers progressively via genuine non-touch interactions
        # (a single chat no longer instantly wipes a 10-day estranged arc).
        RelationshipEngine.apply_interaction_event(bond, kind="chat", now=t_later + 10)
        self.assertEqual(bond.bond_arc, "estranged")
        for k in range(1, 4):
            RelationshipEngine.apply_interaction_event(bond, kind="chat", now=t_later + 10 + k * 120)
        self.assertEqual(bond.bond_arc, "steady")
        self.assertGreaterEqual(bond.last_seen_ms, int((t_later + 370) * 1000))

    def test_03_rupture_repair_banter_tolerance_and_calibration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                store.touch_relation_on_chat(actor_id="u_fav", actor_name="阿维", ts=now)
                ok, bond = store.calibrate_relation(
                    "u_fav",
                    pinned_min_stage="挚友",
                    relationship_label="嘴硬老友",
                    note="爱互相开玩笑但很靠谱",
                    axes_override={"warmth": 0.70, "trust": 0.72, "playfulness": 0.75},
                    now=now,
                )
                self.assertTrue(ok)
                assert bond is not None
                self.assertEqual(bond.stage, "挚友")

                # 1. Playful fleeting irritation does NOT rupture high-trust bond
                banter = validate_and_normalize_appraisal(
                    json.dumps(
                        {
                            "is_emotionally_neutral": False,
                            "salient_concerns": [
                                {
                                    "target_ref": "other",
                                    "concern": "被喊笨笨鱼嘴硬反驳",
                                    "direction": "irritated",
                                    "persistence": "fleeting",
                                    "anchor": "笨笨鱼",
                                }
                            ],
                        },
                        ensure_ascii=False,
                    )
                )
                ev = collect_turn_evidence(
                    run_id="r1",
                    umo="napcat:GroupMessage:1001",
                    turn_seq=1,
                    base_state_version=0,
                    actor_id="u_fav",
                    actor_name="阿维",
                    is_group=True,
                    user_text="笨笨鱼",
                    run_context=_FakeRunCtx([]),
                    response=_FakeResp("谁是笨笨鱼"),
                )
                b2 = store.update_relation_after_appraisal("u_fav", banter, ev, now=now + 10)
                assert b2 is not None
                self.assertEqual(b2.bond_arc, "steady")
                self.assertGreaterEqual(b2.playfulness, 0.75)

                # 2. Genuine deep hurt ruptures -> apology repairs -> Projector surfaces note & label
                hurt = validate_and_normalize_appraisal(
                    json.dumps(
                        {
                            "is_emotionally_neutral": False,
                            "salient_concerns": [
                                {
                                    "target_ref": "other",
                                    "concern": "说出极伤人的话让人很难过",
                                    "direction": "irritated",
                                    "persistence": "deep",
                                    "anchor": "原话",
                                }
                            ],
                        },
                        ensure_ascii=False,
                    )
                )
                ev_h = collect_turn_evidence(
                    run_id="r2",
                    umo="napcat:FriendMessage:u_fav",
                    turn_seq=2,
                    base_state_version=0,
                    actor_id="u_fav",
                    actor_name="阿维",
                    is_group=False,
                    user_text="真讨厌你",
                    run_context=_FakeRunCtx([]),
                    response=_FakeResp("……"),
                )
                b3 = store.update_relation_after_appraisal("u_fav", hurt, ev_h, now=now + 20)
                assert b3 is not None
                self.assertEqual(b3.bond_arc, "strained")

                proj = Projector(store, max_chars=550)
                txt, _ = proj.build_context_text(
                    actor_id="u_fav", actor_name="阿维", is_group=False, now=now + 30
                )
                self.assertIn("挚友·嘴硬老友", txt)
                self.assertIn("别扭着", txt)
                self.assertIn("爱互相开玩笑", txt)

                # Admin/self calibration reset_arc clears strained cleanly
                ok_c, b4 = store.calibrate_relation("u_fav", reset_arc=True, now=now + 40)
                self.assertTrue(ok_c)
                assert b4 is not None
                self.assertEqual(b4.bond_arc, "steady")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

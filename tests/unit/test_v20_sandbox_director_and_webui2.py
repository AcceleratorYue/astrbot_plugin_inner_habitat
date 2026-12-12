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

from core.gm_advisor import GMAdvisorTools  # noqa: E402
from core.gm_sandbox import CounterfactualSandbox, WorldCausalDirector  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV20SandboxDirectorAndWebUI2(unittest.TestCase):
    def test_01_counterfactual_what_if_replay_does_not_mutate_ssot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            try:
                now = time.time()
                for seq in range(1, 7):
                    snap = CommittedSnapshot(
                        state_version=seq - 1,
                        last_committed_turn_seq=seq - 1,
                        updated_at=now - 2.0,
                    )
                    st.commit_affect_cas(
                        run_id=f"r_{seq}",
                        umo="napcat:FriendMessage:1",
                        turn_seq=seq,
                        base_state_version=seq - 1,
                        evidence_mode="cot",
                        new_snapshot=snap,
                        audit_payload={
                            "salient_concerns": [
                                {
                                    "target_ref": "other",
                                    "concern": "聊得很投缘",
                                    "direction": "approach" if seq % 2 == 1 else "irritated",
                                    "persistence": "lingering",
                                    "anchor": "test",
                                    "evidence_type": "clear_utterance",
                                }
                            ]
                        },
                    )
                before_ver = st.get_committed_snapshot().state_version
                res = CounterfactualSandbox.replay_recent(
                    st,
                    limit=10,
                    fast_half_life_hours=2.0,
                    hysteresis_threshold=0.65,
                )
                self.assertEqual(res["turns_replayed"], 6)
                self.assertIn("baseline", res)
                self.assertIn("candidate", res)
                self.assertEqual(res["candidate_params"]["fast_half_life_h"], 2.0)
                # Strictly read-only: SSOT version unchanged!
                self.assertEqual(st.get_committed_snapshot().state_version, before_ver)
            finally:
                st.close()

    def test_02_world_causal_director_links_recent_craft_to_fav_peer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                st.touch_relation_on_chat(actor_id="2394211873", actor_name="维C", ts=now)
                st.calibrate_relation("2394211873", pinned_min_stage="偏爱", now=now)
                st.record_crafted_artifact(
                    display_name="手冲蜂蜜暖拿铁",
                    craft_kind="drink",
                    servings=2,
                    storable=False,
                    location="desk",
                    provenance="星澜亲手合成",
                    now=now,
                )
                notes = WorldCausalDirector.tick(st, now=now + 60)
                self.assertEqual(len(notes), 1)
                self.assertIn("手冲蜂蜜暖拿铁", notes[0])
                self.assertIn("维C", notes[0])
                # Second call same day deduplicates cleanly
                self.assertEqual(WorldCausalDirector.tick(st, now=now + 120), [])
            finally:
                st.close()

    def test_03_logo_png_and_11_gm_tools_present(self) -> None:
        logo = PLUGIN_ROOT / "logo.png"
        self.assertTrue(logo.is_file())
        self.assertGreater(logo.stat().st_size, 5000)

        with tempfile.TemporaryDirectory() as td:
            st = MemoryFieldStore(Path(td) / "gm.db")
            try:
                svc = GMAdvisorTools(plugin_root=PLUGIN_ROOT, store=st, config={})
                ts = svc.build_toolset([])
                self.assertEqual(len(ts.tools), 11)
                self.assertIn("gm_simulate_replay", [t.name for t in ts.tools])
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

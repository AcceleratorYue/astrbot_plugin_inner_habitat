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

from core.affect_engine import AffectEngine, _update_open_loops  # noqa: E402
from core.autonomous_loop import detect_endogenous_impulses  # noqa: E402
from core.gm_sandbox import WorldCausalDirector  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import (  # noqa: E402
    AppraisalResult,
    CommittedSnapshot,
    SalientConcern,
    SpaceEvent,
    SupplyRule,
    TurnEvidence,
)
from core.projector import Projector  # noqa: E402
from core.relationship_engine import RelationshipBond, RelationshipEngine  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.supply_scheduler import SupplyScheduler  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV222EmotionAndThoughtPool(unittest.TestCase):
    def test_01_thought_pool_ttl_expiry_scoping_director_dedup_and_settlement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                # 1. Expired thought is filtered out of get_thought_pool and transitioned to 'expired' on advance_time
                t_old = store.add_thought(
                    content="三天前到期的旧念头",
                    urge_reason="dream",
                    source="dream",
                    ttl_hours=24.0,
                    now=now - 36 * 3600.0,
                )
                self.assertEqual(store.get_thought_pool(now=now), [])
                res_adv = store.advance_time(now=now)
                self.assertGreaterEqual(res_adv["expired_thoughts"], 1)

                # 2. Target-scoped thought shows ONLY in matching peer's Projector prompt (zero cross-group leak!)
                store.record_space_event(
                    SpaceEvent(
                        event_id="craft_ck_1",
                        ts=now - 1800,
                        kind="feed",
                        actor_id="self",
                        actor_name="星澜",
                        source_umo="space:craft",
                        trust_tier="self",
                        item_key="cookies",
                        display_name="一罐海盐星星曲奇",
                    ),
                    create_item={
                        "item_id": "it_ck_1",
                        "display_name": "一罐海盐星星曲奇",
                        "location": "pantry",
                        "status": "seen",
                    },
                )
                # Mark event_consumption settled as 'stocked' (crafted item sits in pantry, not unread inbox)
                store.consume_event("craft_ck_1", action="stocked", note="crafted")
                # Give peer u_fav 偏爱 stage so WorldCausalDirector generates 1 targeted thought
                for _ in range(65):
                    store.touch_relation_on_chat(actor_id="u_fav", actor_name="维C", ts=now - 1000)
                store.calibrate_relation("u_fav", pinned_min_stage="偏爱")
                notes1 = WorldCausalDirector.tick(store, now=now)
                self.assertEqual(len(notes1), 1)

                # Projector with u_fav surfaces it cleanly with thought_id; unrelated group user u_other sees NOTHING!
                proj = Projector(store, max_chars=700)
                txt_fav, _ = proj.build_context_text(
                    actor_id="u_fav", actor_name="维C", is_group=False, current_umo="napcat:FriendMessage:u_fav", now=now
                )
                self.assertIn("一罐海盐星星曲奇", txt_fav)
                self.assertIn("顺口惦记", txt_fav)

                txt_other, _ = proj.build_context_text(
                    actor_id="u_other", actor_name="路人", is_group=True, current_umo="napcat:GroupMessage:999", now=now
                )
                self.assertNotIn("海盐星星曲奇", txt_other)

                # 3. Auto-settlement when matching user chats about cookies & resolve_thought works cleanly
                settled = store.resolve_matching_thoughts(
                    actor_id="u_fav",
                    umo="napcat:FriendMessage:u_fav",
                    text_hint="顺便尝尝我新烤的一罐海盐星星曲奇吧～",
                    now=now + 60,
                )
                self.assertEqual(len(settled), 1)
                self.assertEqual(store.get_thought_pool(now=now + 60), [])

                # 4. WorldCausalDirector NEVER recreates another thought for the SAME resolved craft_ck_1 even within 48h!
                store.set_runtime_meta("director_last_spark_date", "")
                notes2 = WorldCausalDirector.tick(store, now=now + 3600)
                self.assertEqual(notes2, [])

                # 5. WebUI thought_resolve action works end-to-end
                t_web = store.add_thought(content="一会儿想整理书架", urge_reason="manual", now=now)
                plg = type("P", (), {"_ensure_ready": lambda _s: None, "_store": store, "_space_gm": gm, "_config": {}, "_version": "0.23.0-alpha"})()
                api = HabitatWebApi(plg)
                ok_w, msg_w, _ = asyncio.run(api.execute_action({"action": "thought_resolve", "thought_id": t_web}))
                self.assertTrue(ok_w, msg_w)
                self.assertEqual(store.get_thought_pool(now=now), [])
            finally:
                store.close()

    def test_02_open_loops_dedup_ttl_global_resolve_and_supply_stock_not_unseen(self) -> None:
        now = time.time()
        # 1. Similar rewritten loops merge instead of filling all 6 slots; >72h loops expire
        loops = [
            {"id": "l1", "summary": "已向维C发午间问候，待其考试结束回音", "created_at": now - 80 * 3600, "updated_at": now - 80 * 3600},
            {"id": "l2", "summary": "晚饭问候留念已送达，续挂待维C回音（问候+考试）", "created_at": now - 10 * 3600, "updated_at": now - 10 * 3600},
        ]
        merged = _update_open_loops(
            loops,
            {"op": "add", "summary": "睡前晚安私聊已送达，续挂待维C回音（问候+考试）"},
            now,
        )
        self.assertEqual(len(merged), 1)
        self.assertIn("睡前晚安", merged[0]["summary"])

        # 2. Normal conversation resolve clears global loop via AffectEngine.evolve_snapshot(update_global_loops=False)
        snap = CommittedSnapshot(open_loops=merged, updated_at=now - 1800)
        ev = TurnEvidence(
            run_id="r1", umo="napcat:FriendMessage:u1", turn_seq=1, base_state_version=0,
            actor_id="u1", actor_name="维C", is_group=False, user_text="我考完回来啦",
            cot_window_text="", cot_sha1="", cot_chars=0, evidence_mode="overt_appraisal", assistant_text="太好啦",
        )
        app = AppraisalResult(
            salient_concerns=[SalientConcern("other", "维C终于考完回来报平安了", "care", "lingering", "我考完回来啦")],
            open_loop_action={"op": "resolve", "summary": "待维C回音（问候+考试）"},
            is_emotionally_neutral=False,
            valid=True,
        )
        next_snap, _ = AffectEngine.evolve_snapshot(snap, app, ev, now=now, update_global_loops=False)
        self.assertEqual(next_snap.open_loops, [])

        # 3. Supply scheduler ingredient_box/pantry restock does NOT trigger unread social-message impulses!
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                sched = SupplyScheduler(store, gm)
                ok_s, _ = sched.fire_rule(
                    SupplyRule(
                        rule_id="sup_ing",
                        title="原料海盐",
                        trigger_type="daily_time",
                        trigger_value="06:00",
                        kind="feed",
                        item_key="sea_salt",
                        display_name="海盐",
                        servings=4,
                        storable=True,
                        location="ingredient_box",
                    ),
                    now=now,
                    force=True,
                )
                self.assertTrue(ok_s)
                self.assertEqual(store.get_unconsumed_events(), [])
                imps = detect_endogenous_impulses(store, last_wake_at=now - 100, now=now)
                self.assertFalse(any("待看" in i or "刚到还未看" in i for i in imps))
                self.assertTrue(any(it.display_name == "海盐" for it in store.get_ingredient_items()))
            finally:
                store.close()

    def test_03_neutral_turn_slow_decay_projector_time_projection_and_strained_cooldown(self) -> None:
        now = time.time()
        # 1. Neutral turn lets slow_mood decay instead of re-pumping from stale fast_tensions
        snap = CommittedSnapshot(
            fast_tensions={"approach": {"level": 0.90, "concern": "昨晚开心", "anchor": "a", "updated_at": now - 600}},
            slow_mood={"levels": {"approach": 0.70}, "velocity": {}},
            updated_at=now - 7200,
        )
        neutral_app = AppraisalResult(is_emotionally_neutral=True, valid=True)
        ev = TurnEvidence(
            run_id="r2", umo="napcat:GroupMessage:g1", turn_seq=2, base_state_version=0,
            actor_id="u2", actor_name="路人", is_group=True, user_text="哈哈",
            cot_window_text="", cot_sha1="", cot_chars=0, evidence_mode="overt_appraisal",
            assistant_text="", kept_silent=True,
        )
        next_snap, _ = AffectEngine.evolve_snapshot(snap, neutral_app, ev, now=now)
        self.assertLess(next_snap.slow_mood["levels"]["approach"], 0.70)

        # 2. Projector.project_decayed_view reflects real sleep/idle elapsed time before next LLM evaluation
        decayed = AffectEngine.project_decayed_view(snap, now=now + 6 * 3600.0, allow_slow_bias=False)
        self.assertLess(decayed.fast_tensions.get("approach", {}).get("level", 0.0), 0.15)
        self.assertNotIn("最近整体底色偏向", decayed.mood_summary_text)

        # 3. Strained bond can gradually cool down into repairing -> steady after >=48h peaceful interactions
        bond = RelationshipBond(
            actor_id="u3", display_name="木头", stage="熟人", peak_stage="熟人",
            bond_arc="strained", arc_reason="有点受委屈", arc_updated_at=now - 50 * 3600.0,
        )
        for step in range(2):
            RelationshipEngine.apply_turn_appraisal(
                bond,
                appraisal=AppraisalResult(is_emotionally_neutral=True, valid=True),
                ev=TurnEvidence(
                    run_id=f"rs_{step}", umo="g1", turn_seq=step, base_state_version=0,
                    actor_id="u3", actor_name="木头", is_group=True, user_text="今天天气真好",
                    cot_window_text="", cot_sha1="", cot_chars=0, evidence_mode="overt_appraisal",
                    assistant_text="是呀", kept_silent=False,
                ),
                now=now + step * 60,
            )
        self.assertEqual(bond.bond_arc, "repairing")

    def test_04_projector_slimming_stranger_isolation_and_no_trim(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                now = time.time()
                # Favorite peer with long group nickname & crafted windowsill keepsake
                for _ in range(65):
                    store.touch_relation_on_chat(actor_id="u_fav", actor_name="维C-星野羁绊134/150，kei羁绊50/100", ts=now - 100)
                store.calibrate_relation("u_fav", pinned_min_stage="偏爱", note="喜欢在群里玩梗逗乐")
                store.record_space_event(
                    SpaceEvent(
                        event_id="dec_1", ts=now - 3600, kind="act", actor_id="self", actor_name="星澜",
                        source_umo="space:craft", trust_tier="self", item_key="chime", display_name="星海贝壳风铃",
                    ),
                    create_item={
                        "item_id": "dec_it_1", "display_name": "星海贝壳风铃", "location": "windowsill", "status": "placed",
                        "physical_props": {"category": "decor", "provenance": "由星澜亲手合成（原料：主人（维C）送的漂流贝壳×2、主人（维C）送的银丝带×1）"},
                    },
                )
                store.commit_affect_cas(
                    run_id="r_p1", umo="napcat:FriendMessage:u_fav", turn_seq=1, base_state_version=0,
                    evidence_mode="overt_appraisal",
                    new_snapshot=CommittedSnapshot(
                        state_version=1, last_committed_turn_seq=1,
                        fast_tensions={"approach": {"level": 0.65, "concern": "聊天很投契开心", "anchor": "a", "updated_at": now}},
                        open_loops=[{"id": "l1", "summary": "曲奇之约续挂待兑现", "created_at": now, "updated_at": now}],
                        mention_policy="explicit_share", mood_summary_text="心里轻快，想亲近搭话", updated_at=now,
                    ),
                    audit_payload={},
                )
                proj = Projector(store, max_chars=680)
                txt_fav, _ = proj.build_context_text(
                    actor_id="u_fav", actor_name="维C", is_group=False,
                    current_umo="napcat:FriendMessage:u_fav", home=store.get_home_state(), now=now,
                )
                self.assertIn("眼前是维C（偏爱）", txt_fav)
                self.assertNotIn("羁绊134/150", txt_fav)
                self.assertNotIn("原料：主人", txt_fav)
                self.assertFalse(proj._last_was_trimmed)
                self.assertFalse(proj._last_was_hard_cut)

                # Stranger in group chat must NOT inherit explicit_share warmth or private global loop!
                txt_stranger, _ = proj.build_context_text(
                    actor_id="u_stranger", actor_name="路人甲", is_group=True,
                    current_umo="napcat:GroupMessage:777", home=store.get_home_state(), now=now,
                )
                self.assertNotIn("心里正带着真切的欢喜", txt_stranger)
                self.assertNotIn("曲奇之约续挂待兑现", txt_stranger)
                self.assertNotIn("分寸：分寸：", txt_stranger)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

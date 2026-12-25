"""Lead integration tests for M2 bugfix store wiring (zero network, zero paid LLM API)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from core.item_catalog import SubstanceMetabolismEngine
from core.memory_field import MemoryFieldStore
from core.models import CommittedSnapshot, SpaceEvent


class TestV24StoreWiring(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_v24_store_")
        self.store = MemoryFieldStore(Path(self.td.name) / "ihh.db")

    def tearDown(self) -> None:
        self.store.close()
        self.td.cleanup()

    def _poke(self, actor_id: str, ts: float, key: str) -> None:
        ev = SpaceEvent(
            event_id=f"ev_{key}", ts=ts, kind="act", actor_id=actor_id, actor_name="主人",
            source_umo=f"napcat:FriendMessage:{actor_id}", trust_tier="admin",
            item_key="poke_to_self", display_name="戳一戳",
            payload={"raw_text": "[摸头]"}, idempotency_key=f"idem_{key}",
        )
        self.store.record_space_event(ev, create_item=None, physiology_delta=None)

    def test_01_normal_pats_warm_and_extreme_spam_playful_dodge_persisted(self):
        admin_qq = "2394211873"
        t0 = time.time() - 3600.0
        # 4 normal affectionate pats spaced 20s: warm welcome, NO dodge
        for i, dt in enumerate((0, 20, 40, 60)):
            self._poke(admin_qq, t0 + dt, f"n{i}")
        phys_n = self.store.get_physiology()
        self.assertNotIn("偏头躲", str(phys_n.touch_trace or ""), f"Normal 4 pats must not trigger dodge, got {phys_n.touch_trace}")
        w_norm = float(self.store.get_relation(admin_qq)["axes"]["warmth"])
        self.assertGreater(w_norm, 0.08)

        # Extreme rapid spam: 15 pokes within 30s pushes total attempts in 10min past 15 -> playful dodge trace
        for i in range(15):
            self._poke(admin_qq, t0 + 65.0 + i * 1.0, f"s{i}")
        phys_d = self.store.get_physiology()
        self.assertIn("偏头躲", str(phys_d.touch_trace or ""), f"Expected playful dodge trace, got {phys_d.touch_trace}")

        # Close & reopen store: dodge state & annoyed_until persisted in SQLite
        gj_row = self.store.get_runtime_meta(f"touch_guard_v1:{admin_qq}", "{}")
        self.store.close()
        self.store = MemoryFieldStore(Path(self.td.name) / "ihh.db")
        import json as _j
        gj_after = _j.loads(self.store.get_runtime_meta(f"touch_guard_v1:{admin_qq}", "{}"))
        self.assertAlmostEqual(float(gj_after["annoyed_until"]), float(_j.loads(gj_row)["annoyed_until"]), places=2)
        self.assertGreater(float(gj_after["annoyed_until"]), t0 + 60.0, "Playful dodge expiry must be persisted in simulated timeline across reopen")

        # During dodge still gets a tiny positive warmth feedback (not cold zero)
        w_before = float(self.store.get_relation(admin_qq)["axes"]["warmth"])
        self._poke(admin_qq, t0 + 90.0, "during_dodge")
        w_after = float(self.store.get_relation(admin_qq)["axes"]["warmth"])
        self.assertGreater(w_after, w_before, "During playful dodge still gives tiny warm feedback")
        self.assertLess(w_after - w_before, 0.005, "Dodge feedback stays gentle/bounded")

    def test_02_delivery_zero_credit_eat_credit_weekly_cap_admin_not_exempt(self):
        giver = "2394211873"  # admin QQ explicitly — must NOT be exempt
        t0 = time.time() - 1800.0
        event_ids = []
        for i in range(6):
            eid = f"gift_evt_{i}"
            ev = SpaceEvent(
                event_id=eid, ts=t0 + i, kind="feed", actor_id=giver, actor_name="主人",
                source_umo=f"napcat:FriendMessage:{giver}", trust_tier="admin",
                item_key=f"strawberry_gift_{i}", display_name="草莓蛋糕",
                payload={"tags": ["sweet"]}, idempotency_key=f"feeds_{i}",
            )
            self.store.record_space_event(
                ev, create_item={"physical_props": {"servings_total": 1, "servings_remaining": 1}, "location": "desk"},
            )
            event_ids.append(eid)

        rel_arr = self.store.get_relation(giver)
        self.assertIsNotNone(rel_arr, "Provenance relation row is registered for traceability")
        self.assertEqual(int(rel_arr["feed_count"]), 0, "Delivery arrival must have 0 feed_count before eating!")

        # Consume 1st -> positive gift gain
        self.store.consume_event(event_ids[0], action="eat", now=t0 + 100)
        rel1 = self.store.get_relation(giver)
        self.assertIsNotNone(rel1)
        self.assertEqual(int(rel1["feed_count"]), 1)
        w1 = float(rel1["axes"]["warmth"])

        # Consume 2nd (weekly 2nd still some credit)
        self.store.consume_event(event_ids[1], action="eat", now=t0 + 200)
        rel2 = self.store.get_relation(giver)
        self.assertEqual(int(rel2["feed_count"]), 2)
        w2 = float(rel2["axes"]["warmth"])
        self.assertGreaterEqual(w2, w1)

        # Consume 3rd..6th in same week: smooth diminishing positive warmth (never cold 0), admin not exempt from curve
        for i in range(2, 6):
            self.store.consume_event(event_ids[i], action="eat", now=t0 + 300 + i * 10)
        rel6 = self.store.get_relation(giver)
        w6 = float(rel6["axes"]["warmth"])
        self.assertEqual(int(rel6["feed_count"]), 6)
        self.assertGreater(w6, w2, "Each consumed gift still brings positive warmth")
        self.assertLess(w6 - w2, (w2 - w1) * 0.6, "Later gifts are smoothly diminished compared with first two gifts")

    def test_03_offline_10h_no_wake_up_new_hangover_and_persist_peak(self):
        now = time.time() - 12 * 3600.0
        # High alcohol load in gut + plasma, simulating heavy drinking before a long offline period
        plasma, depot, effs, _ = SubstanceMetabolismEngine.ingest_with_effects(
            {}, {}, [], {"alcohol": 40.0}, item_name="高度白酒", category="drink", portions=1,
            stomach_load=0.2, now=now,
        )
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "UPDATE state_physiology SET substance_load_json=?, gut_depot_json=?, active_effects_json=?, updated_at=? WHERE id=1",
                (json.dumps(plasma), json.dumps(depot), json.dumps([e.to_dict(now=now) for e in effs]), now),
            )
            conn.execute("COMMIT;")

        self.store.advance_time(now=now + 10 * 3600.0)
        phys_after = self.store.get_physiology()
        eff_ids = [e["effect_id"] if isinstance(e, dict) else e.effect_id for e in (phys_after.active_effects or [])]
        # Note: PhysiologyState may name it active_effects or from active_effects_json — verify via dict
        raw_p = self.store.get_runtime_meta("pk_peak_tracker_json", "{}")
        self.assertTrue(raw_p and raw_p != "{}")
        pt = json.loads(raw_p)
        self.assertIn("peak_alcohol", pt)
        # Inspect state_physiology active_effects_json directly for exactness
        conn = self.store._connect()
        row = conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        persisted_effs = json.loads(row[0] or "[]")
        eff_ids = [e["effect_id"] for e in persisted_effs]
        self.assertNotIn("hangover", eff_ids, f"After 10h offline alcohol cleared hours ago, hangover must NOT freshly spawn! Got {eff_ids}")

    def test_04_cas_task_started_staleness_and_rebase_merge_and_strict(self):
        now = time.time()
        s1 = CommittedSnapshot(
            fast_tensions={"care": {"level": 0.6, "concern": "S1关心", "updated_at": now}},
            mood_summary_text="S1温暖", updated_at=now,
        )
        ok1, v1, _ = self.store.commit_affect_cas(
            run_id="r1", umo="sess1", turn_seq=1, base_state_version=0, evidence_mode="cot",
            new_snapshot=s1, audit_payload={},
        )
        self.assertTrue(ok1)

        # Stale task started 200s ago (> max_stale_age_sec 120) must be rejected now!
        s_old = CommittedSnapshot(mood_summary_text="慢任务旧结果", updated_at=now)
        ok_old, _, r_old = self.store.commit_affect_cas(
            run_id="r_old", umo="sess2", turn_seq=2, base_state_version=v1, evidence_mode="cot",
            new_snapshot=s_old, audit_payload={}, task_started_at=now - 200.0, max_stale_age_sec=120.0,
        )
        self.assertFalse(ok_old)
        self.assertIn("expired_async_task", r_old)

        # Real race: while S2 (base_state_version=v1) is running LLM, S_mid commits first and bumps version to v1+1
        s_mid = CommittedSnapshot(
            fast_tensions={"care": {"level": 0.6, "concern": "S_mid关心", "updated_at": now + 0.5}},
            mood_summary_text="中间提交", updated_at=now + 0.5,
        )
        ok_mid, v_mid, _ = self.store.commit_affect_cas(
            run_id="r_mid", umo="sess_mid", turn_seq=2, base_state_version=v1, evidence_mode="cot",
            new_snapshot=s_mid, audit_payload={}, task_started_at=time.time(),
        )
        self.assertTrue(ok_mid)
        self.assertEqual(v_mid, v1 + 1)

        # S2 arrives late carrying older base_state_version=v1 -> rebase merge preserves S_mid's 'care'
        s2_stale = CommittedSnapshot(
            fast_tensions={"approach": {"level": 0.5, "concern": "S2亲近", "updated_at": now + 1}},
            mood_summary_text="S2开心", updated_at=now + 1,
        )
        ok2, v2, _ = self.store.commit_affect_cas(
            run_id="r2", umo="sess2", turn_seq=3, base_state_version=v1, evidence_mode="cot",
            new_snapshot=s2_stale, audit_payload={}, task_started_at=time.time(),
        )
        self.assertTrue(ok2)
        self.assertEqual(v2, v_mid + 1)
        cur = self.store.get_committed_snapshot()
        self.assertIn("care", cur.fast_tensions, "Rebase merge must preserve S1's care tension instead of wiping it!")
        self.assertIn("approach", cur.fast_tensions)

        # strict_version=True rejects mismatched base version
        ok_s, _, r_s = self.store.commit_affect_cas(
            run_id="r3", umo="sess3", turn_seq=3, base_state_version=v1, evidence_mode="cot",
            new_snapshot=CommittedSnapshot(mood_summary_text="strict测试", updated_at=time.time()),
            audit_payload={}, strict_version=True,
        )
        self.assertFalse(ok_s)
        self.assertIn("stale_state_version", r_s)

    def test_05_recall_peer_context_documented_group_private_policy(self):
        from tools.habitat_tools import SpaceToolsService
        import sqlite3 as _sql

        # Build tiny fake LivingMemory db with newer DM rows crowding older group rows
        lm_path = Path(self.td.name) / "lm_test.db"
        c = _sql.connect(str(lm_path))
        c.execute("CREATE TABLE documents (doc_id TEXT PRIMARY KEY, text TEXT, metadata TEXT, updated_at REAL)")
        c.execute("INSERT INTO documents VALUES (?, ?, ?, ?)", ("g1", "【群】小橘 分享过烤红薯秘方", '{"source_session_id":"grp1","visibility":"public"}', 100.0))
        for i in range(40):
            c.execute("INSERT INTO documents VALUES (?, ?, ?, ?)", (f"d{i}", f"别人私聊悄悄说的小秘密 {i}", '{"source_session_id":"dm_other","visibility":"private"}', 200.0 + i))
        c.execute("INSERT INTO documents VALUES (?, ?, ?, ?)", ("g_dm", "小橘 在另一私聊窗口提过喜欢草莓蛋糕", '{"source_session_id":"dm_other"}', 90.0))
        c.commit(); c.close()

        svc = SpaceToolsService(store=self.store, space_gm=None, livingmemory_db_path=lm_path)
        # Group non-admin: sees group memory (SQL pushdown prevents DM crowding), never sees DM secret
        g_out = svc.recall_peer_context(target_query="小橘", current_umo="grp1", is_group=True, is_admin_private=False, limit=3)
        self.assertIn("烤红薯秘方", g_out)
        self.assertNotIn("小秘密", g_out)
        self.assertNotIn("另一私聊窗口", g_out)
        # Non-admin private DM: documented cross-object peer recall allowed (restored old design)
        p_out = svc.recall_peer_context(target_query="小橘", current_umo="dm_me", is_group=False, is_admin_private=False, limit=5)
        self.assertIn("喜欢草莓蛋糕", p_out)
        # Admin private DM: also cross-session recall
        a_out = svc.recall_peer_context(target_query="小橘", current_umo="admin_dm", is_group=False, is_admin_private=True, limit=5)
        self.assertIn("烤红薯秘方", a_out)

    def test_06_nl_touch_keywords_and_curio_receive_single_credit(self):
        giver = "2394211873"
        t0 = time.time() - 600.0
        # 1) NL pat with non-standard item_key & name "揉揉脑袋" goes through touch guard; extreme rapid 15 pats trigger playful head-turn
        for i in range(15):
            ev = SpaceEvent(
                event_id=f"nlt_{i}", ts=t0 + i * 1.5, kind="act", actor_id=giver, actor_name="主人",
                source_umo="napcat:FriendMessage:2394211873", trust_tier="admin",
                item_key="custom_act_99", display_name="揉揉脑袋",
                payload={"raw_text": "揉揉脑袋"}, idempotency_key=f"nlt_{i}",
            )
            self.store.record_space_event(ev, create_item=None, physiology_delta={"touch_trace": "刚才似乎被轻轻揉了一下"})
        self.assertIn("偏头躲", str(self.store.get_physiology().touch_trace or ""))

        # 2) Non-edible keepsake (贝壳风铃) credits on place ("收下"), never double-credits on later store/collect
        eid_keep = "keep_evt_1"
        ev_k = SpaceEvent(
            event_id=eid_keep, ts=t0 + 50, kind="feed", actor_id="keepsake_giver_001", actor_name="阿橘",
            source_umo="napcat:FriendMessage:keepsake_giver_001", trust_tier="member",
            item_key="shell_windchime", display_name="贝壳风铃",
            payload={"item_profile": {"item_key": "shell_windchime", "category": "curio", "inedible": True, "display_aliases": ["贝壳风铃"]}},
            idempotency_key="keep_idem_1",
        )
        self.store.record_space_event(ev_k, create_item={"physical_props": {"servings_total": 1, "servings_remaining": 1}})
        self.assertEqual(int(self.store.get_relation("keepsake_giver_001")["feed_count"]), 0)
        self.store.consume_event(eid_keep, action="place", new_location="shelf", now=t0 + 80)
        r1 = self.store.get_relation("keepsake_giver_001")
        self.assertEqual(int(r1["feed_count"]), 1)
        w1 = float(r1["axes"]["warmth"])
        # Store same keepsake again -> zero extra feed_count or warmth
        self.store.consume_event(eid_keep, action="store", now=t0 + 120)
        r2 = self.store.get_relation("keepsake_giver_001")
        self.assertEqual(int(r2["feed_count"]), 1)
        self.assertAlmostEqual(float(r2["axes"]["warmth"]), w1, places=5)

        # 3) Multi-portion cake partial-eaten twice credits giver only once per item
        eid_cake = "cake_evt_1"
        ev_c = SpaceEvent(
            event_id=eid_cake, ts=t0 + 200, kind="feed", actor_id="keepsake_giver_002", actor_name="小莓",
            source_umo="napcat:FriendMessage:keepsake_giver_002", trust_tier="member",
            item_key="strawberry_cake", display_name="草莓蛋糕",
            payload={"tags": ["sweet"]}, idempotency_key="cake_idem_1",
        )
        self.store.record_space_event(ev_c, create_item={"physical_props": {"servings_total": 5, "servings_remaining": 5}})
        self.store.consume_event(eid_cake, action="eat", portions=1, now=t0 + 210)
        self.store.consume_event(eid_cake, action="eat", portions=1, now=t0 + 260)
        rc = self.store.get_relation("keepsake_giver_002")
        self.assertEqual(int(rc["feed_count"]), 1, "One gift item credited once even if eaten in multiple sittings")


if __name__ == "__main__":
    unittest.main(verbosity=2)

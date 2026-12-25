"""v0.25 内生 GM B 包单元测试：零 Token 确定性硬探针 + Issue 闭环自动核验 + 12h 周期 LLM 归纳节流（全离线）。"""
from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

from core.gm_observer import GMObserver, collect_telemetry_snapshot
from core.item_components import ItemStack
from core.memory_field import MemoryFieldStore
from core.models import CommittedSnapshot, ExtractorHealth, SpaceEvent

BASE_CFG = {
    "visual_interaction_enabled": False,
    "autonomous_enabled": False,
}

NEW_PROBE_FPS = {
    "item_provenance_negative_remaining",
    "item_provenance_orphan_batches",
    "item_stack_json_unmaterialized",
    "aura_or_status_effect_residue",
    "pharma_load_abnormal_value",
    "mood_dominant_direction_stuck",
}


class _FakeResp:
    def __init__(self, text: str) -> None:
        self.completion_text = text


class _FakeCtx:
    """Offline fake LLM context — never touches network or paid APIs."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reply_text = json.dumps(
            {
                "health_level": "attention",
                "summary_md": "GM 周期体检摘要：已复核当前告警指纹。",
                "highlights": ["周期体检摘要已更新"],
                "issues": [],
            },
            ensure_ascii=False,
        )

    async def llm_generate(self, **kwargs):
        self.calls.append(dict(kwargs))
        return _FakeResp(self.reply_text)

    async def llm_generate_with_fallback(self, **kwargs):
        self.calls.append(dict(kwargs))
        return _FakeResp(self.reply_text)


class TestGMUpBProbes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_connect = socket.socket.connect

        def _guard(sock_self, addr):
            if isinstance(addr, tuple) and str(addr[0]) in ("127.0.0.1", "localhost", "::1"):
                return cls._orig_connect(sock_self, addr)
            raise RuntimeError(f"BLOCKED external network in test_gm_up_b_probes: {addr}")

        socket.socket.connect = _guard

    @classmethod
    def tearDownClass(cls) -> None:
        socket.socket.connect = cls._orig_connect

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_gm_b_")
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.store = MemoryFieldStore(self.root / "habitat.db")
        self.addCleanup(self.store.close)
        self._seq = 0

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _conn(self):
        return self.store._connect()

    def _seed_item(self, item_id: str | None = None, *, item_key: str = "test_tea", location: str = "desk") -> str:
        self._seq += 1
        ts = time.time()
        item_id = item_id or f"itm_gb_{self._seq}"
        ev_id = f"ev_gb_{self._seq}"
        ev = SpaceEvent(
            event_id=ev_id,
            ts=ts,
            kind="feed",
            actor_id="friend_a",
            actor_name="阿友",
            source_umo="napcat:FriendMessage:friend_a",
            trust_tier="member",
            item_key=item_key,
            display_name=f"测试物品{self._seq}",
            payload={},
            idempotency_key=f"idem_{ev_id}",
        )
        ok, _ = self.store.record_space_event(
            ev,
            create_item={
                "item_id": item_id,
                "physical_props": {"servings_total": 1, "servings_remaining": 1},
                "location": location,
            },
        )
        self.assertTrue(ok)
        return item_id

    def _fps(self, now: float | None = None, cfg: dict | None = None) -> set[str]:
        tele = collect_telemetry_snapshot(self.store, cfg if cfg is not None else BASE_CFG, now=now)
        return {a["fingerprint"] for a in tele["anomalies"]}

    def _tele(self, now: float | None = None, cfg: dict | None = None) -> dict:
        return collect_telemetry_snapshot(self.store, cfg if cfg is not None else BASE_CFG, now=now)

    def _set_active_effects(self, effs: list[dict]) -> None:
        with self.store._lock:
            self._conn().execute(
                "UPDATE state_physiology SET active_effects_json=?, updated_at=? WHERE id=1",
                (json.dumps(effs, ensure_ascii=False), time.time()),
            )

    def _effect_dict(self, eid: str, expires_at: float) -> dict:
        return {
            "effect_id": eid,
            "name": eid,
            "icon": "✨",
            "category": "positive",
            "amplifier": 0,
            "duration_sec": max(0.0, expires_at - time.time()),
            "max_duration_sec": 3600.0,
            "progress_pct": 50,
            "expires_at": expires_at,
            "source_items": ["测试来源"],
            "ambient": False,
            "cue_text": "",
            "modifiers": {},
            "managed_by": "direct_apply",
        }

    def _add_episode(self, direction: str, ts: float) -> None:
        self._seq += 1
        ep_id = f"ep_gb_{self._seq}"
        concerns = [{"direction": direction, "summary": f"测试{direction}", "salience": 0.7}]
        self._conn().execute(
            """
            INSERT INTO affect_episodes
            (episode_id, ts, umo, actor_id, evidence_mode, cot_sha1, cot_chars,
             salient_concerns_json, arousal_tier, ape_level, mention_policy,
             anchors_json, salience, last_accessed_at, archived)
            VALUES (?, ?, 'umo_test', 'actor_test', 'explicit', '', 0, ?, 'low', 'none', 'soft_echo', '[]', 0.5, ?, 0)
            """,
            (ep_id, ts, json.dumps(concerns, ensure_ascii=False), ts),
        )

    def _commit_dominant(self, *, direction: str, strength: float, since: float) -> None:
        snap = self.store.get_committed_snapshot()
        ns = CommittedSnapshot.from_json(snap.to_json())
        ns.dominant_direction = direction
        ns.dominant_strength = strength
        ns.dominant_since = since
        ns.updated_at = time.time()
        ok, _ver, reason = self.store.commit_affect_cas(
            run_id=f"run_gb_{self._seq}_{time.time_ns()}",
            umo="umo_dom_test",
            turn_seq=int(snap.last_committed_turn_seq or 0) + 1,
            base_state_version=int(snap.state_version or 0),
            evidence_mode="explicit",
            new_snapshot=ns,
            audit_payload={"probe_test": True},
            task_started_at=time.time(),
        )
        self.assertTrue(ok, f"commit_affect_cas rejected: {reason}")

    # ------------------------------------------------------------------
    # 1. Baseline clean store: new summary keys present, none of 6 new anomalies
    # ------------------------------------------------------------------
    def test_01_baseline_clean_store_new_keys_and_no_new_anomalies(self) -> None:
        now = time.time()
        tele = self._tele(now=now)
        for key in ("components", "pharma", "mood_layers", "cooldowns"):
            self.assertIn(key, tele)
        self.assertIsInstance(tele["components"]["active_items"], int)
        self.assertIsInstance(tele["components"]["provenance_batch_rows"], int)
        self.assertIsInstance(tele["components"]["provenance_distinct_stacks"], int)
        self.assertIsInstance(tele["components"]["custom_datapack_items"], int)
        self.assertIn("active_effect_count", tele["pharma"])
        self.assertIn("aura_effect_count", tele["pharma"])
        self.assertIsInstance(tele["pharma"]["plasma_loads"], dict)
        self.assertIsInstance(tele["pharma"]["gut_depot"], dict)
        self.assertEqual(tele["mood_layers"]["dominant_direction"], "")
        self.assertIsInstance(tele["mood_layers"]["baseline_mood"], dict)
        self.assertIsInstance(tele["mood_layers"]["overload_active"], bool)
        self.assertEqual(tele["cooldowns"], {"active_cooldowns": {}, "count": 0})

        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertFalse(NEW_PROBE_FPS & fps, f"Clean store should not fire new probes, got {NEW_PROBE_FPS & fps}")
        self.assertEqual(tele["health_level"], "healthy")

        # Cooldown summary only lists unexpired cooldown_until entries
        self.store.set_runtime_meta(
            "provider_cooldowns_json",
            json.dumps({"prov_live": {"cooldown_until": now + 150}, "prov_dead": {"cooldown_until": now - 50}}),
        )
        tele2 = self._tele(now=now)
        self.assertEqual(tele2["cooldowns"]["count"], 1)
        self.assertIn("prov_live", tele2["cooldowns"]["active_cooldowns"])
        self.assertNotIn("prov_dead", tele2["cooldowns"]["active_cooldowns"])
        self.assertAlmostEqual(tele2["cooldowns"]["active_cooldowns"]["prov_live"], 150.0, delta=1.0)

    # ------------------------------------------------------------------
    # 2. item_provenance_negative_remaining (positive + negative)
    # ------------------------------------------------------------------
    def test_02_provenance_negative_remaining(self) -> None:
        now = time.time()
        iid = self._seed_item()
        # Positive case: healthy batch first -> not triggered
        self.assertNotIn("item_provenance_negative_remaining", self._fps(now))

        cur = self._conn().execute(
            """
            INSERT INTO item_provenance
            (stack_uid, origin_actor_id, origin_name, origin_kind, source_umo, received_at, qty_total, qty_remaining, gift_credited)
            VALUES (?, 'a1', '阿友', 'gift', 'umo1', ?, 2, -1, 0)
            """,
            (iid, now),
        )
        prov_id = int(cur.lastrowid)
        tele = self._tele(now)
        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertIn("item_provenance_negative_remaining", fps)
        anom = next(a for a in tele["anomalies"] if a["fingerprint"] == "item_provenance_negative_remaining")
        self.assertEqual(anom["severity"], "bug")
        self.assertEqual(anom["category"], "runtime_error")
        self.assertIn(iid, anom["diagnosis"])
        self.assertEqual(tele["health_level"], "degraded")
        self.assertEqual(tele["components"]["provenance_batch_rows"], 2)
        self.assertEqual(tele["components"]["provenance_distinct_stacks"], 1)

        # Clean up anomaly -> back to negative
        self._conn().execute("DELETE FROM item_provenance WHERE prov_id=?", (prov_id,))
        self.assertNotIn("item_provenance_negative_remaining", self._fps(now))

    # ------------------------------------------------------------------
    # 3. item_provenance_orphan_batches (positive + negative, trash not orphan)
    # ------------------------------------------------------------------
    def test_03_provenance_orphan_batches(self) -> None:
        now = time.time()
        ghost_uid = "itm_orphan_ghost_001"
        self._conn().execute(
            """
            INSERT INTO item_provenance
            (stack_uid, origin_actor_id, origin_name, origin_kind, source_umo, received_at, qty_total, qty_remaining, gift_credited)
            VALUES (?, 'a1', '阿友', 'gift', 'umo1', ?, 1, 1, 0)
            """,
            (ghost_uid, now),
        )
        self.assertIn("item_provenance_orphan_batches", self._fps(now))
        self.assertNotIn("item_provenance_negative_remaining", self._fps(now))

        # Trash status item still exists in items_state -> must NOT be treated as orphan
        trash_uid = self._seed_item("itm_trash_not_orphan")
        self._conn().execute("UPDATE items_state SET status='trashed' WHERE item_id=?", (trash_uid,))

        # Insert matching items_state row for ghost_uid -> orphan batch resolved
        real_uid = self._seed_item(ghost_uid)
        self.assertEqual(real_uid, ghost_uid)
        tele = self._tele(now)
        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertNotIn("item_provenance_orphan_batches", fps)
        # Sanity: trash item with empty stack_json should also not trip unmaterialized probe
        self._conn().execute("UPDATE items_state SET stack_json='' WHERE item_id=?", (trash_uid,))
        self.assertNotIn("item_stack_json_unmaterialized", self._fps(now))

    # ------------------------------------------------------------------
    # 4. item_stack_json_unmaterialized (positive + negative)
    # ------------------------------------------------------------------
    def test_04_item_stack_json_unmaterialized(self) -> None:
        now = time.time()
        iid = self._seed_item()
        orig_row = self._conn().execute("SELECT stack_json FROM items_state WHERE item_id=?", (iid,)).fetchone()
        orig_sj = str(orig_row["stack_json"] or "")
        self.assertTrue(orig_sj)
        self.assertNotIn("item_stack_json_unmaterialized", self._fps(now))

        self._conn().execute("UPDATE items_state SET stack_json='' WHERE item_id=?", (iid,))
        tele = self._tele(now)
        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertIn("item_stack_json_unmaterialized", fps)
        anom = next(a for a in tele["anomalies"] if a["fingerprint"] == "item_stack_json_unmaterialized")
        self.assertEqual(anom["severity"], "warn")
        self.assertEqual(tele["components"]["materialized_stacks"], 0)
        self.assertEqual(tele["components"]["active_items"], 1)

        # Restore materialized stack_json -> negative again
        self._conn().execute("UPDATE items_state SET stack_json=? WHERE item_id=?", (orig_sj, iid))
        self.assertNotIn("item_stack_json_unmaterialized", self._fps(now))
        self.assertEqual(self._tele(now)["components"]["materialized_stacks"], 1)

    # ------------------------------------------------------------------
    # 5. aura_or_status_effect_residue: expired count, grace window, orphan aura, valid aura
    # ------------------------------------------------------------------
    def test_05_aura_or_status_effect_residue(self) -> None:
        now = time.time()
        # 3 long-expired effects -> triggers
        self._set_active_effects(
            [self._effect_dict(f"expired_probe_{i}", now - 3600.0) for i in range(3)]
        )
        tele = self._tele(now)
        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertIn("aura_or_status_effect_residue", fps)
        self.assertEqual(tele["pharma"]["active_effect_count"], 3)

        # Only 2 expired (below >=3 threshold) -> not triggered
        self._set_active_effects(
            [self._effect_dict(f"expired_probe_{i}", now - 3600.0) for i in range(2)]
        )
        self.assertNotIn("aura_or_status_effect_residue", self._fps(now))

        # 3 expired but within 120s grace window -> not triggered
        self._set_active_effects(
            [self._effect_dict(f"recent_exp_{i}", now - 30.0) for i in range(3)]
        )
        self.assertNotIn("aura_or_status_effect_residue", self._fps(now))

        # 3 future-expiring normal effects -> not triggered
        self._set_active_effects(
            [self._effect_dict(f"future_eff_{i}", now + 1800.0) for i in range(3)]
        )
        self.assertNotIn("aura_or_status_effect_residue", self._fps(now))

        # Orphan unexpired aura_ effect without matching placed furniture -> triggers with effect_id in diagnosis
        self._set_active_effects([self._effect_dict("aura_test_orphan_lamp", now + 1800.0)])
        tele_orphan = self._tele(now)
        anom_fps = {a["fingerprint"] for a in tele_orphan["anomalies"]}
        self.assertIn("aura_or_status_effect_residue", anom_fps)
        anom = next(a for a in tele_orphan["anomalies"] if a["fingerprint"] == "aura_or_status_effect_residue")
        self.assertIn("aura_test_orphan_lamp", anom["diagnosis"])

        # Real placed furniture aura: stack component + placed status/slot -> reconcile -> NOT residual
        self._set_active_effects([])
        iid = self._seed_item("itm_aura_lamp_real")
        row = self._conn().execute("SELECT * FROM items_state WHERE item_id=?", (iid,)).fetchone()
        st = self.store.component_bridge().stack_from_row(row).with_component(
            "ihh:mood_aura",
            {"group": "warm_lamp", "effect_id": "aura_warm_lamp", "strength": 1.0, "duration_sec": 180.0},
        )
        self._conn().execute(
            "UPDATE items_state SET stack_json=?, status='placed', placed_slot='display:shelf_0', location='shelf' WHERE item_id=?",
            (json.dumps(st.to_dict(), ensure_ascii=False), iid),
        )
        rec = self.store.component_bridge().reconcile_auras(now=now)
        self.assertIn("aura_warm_lamp", rec.get("aura_effect_ids", []))
        self.assertNotIn("aura_or_status_effect_residue", self._fps(now))

        # Furniture moved to vault (aura OFF location) without reconcile -> residual aura detected
        self._conn().execute("UPDATE items_state SET location='vault' WHERE item_id=?", (iid,))
        self.assertIn("aura_or_status_effect_residue", self._fps(now))

    # ------------------------------------------------------------------
    # 6. pharma_load_abnormal_value (positive + negative, float tolerance, NaN/Inf)
    # ------------------------------------------------------------------
    def test_06_pharma_load_abnormal_value(self) -> None:
        now = time.time()
        # Normal positive & tiny floating tolerance (-1e-15) -> no anomaly
        self._conn().execute(
            "UPDATE state_physiology SET substance_load_json=?, gut_depot_json=? WHERE id=1",
            (json.dumps({"sugar": 12.5, "caffeine": -1e-15}), json.dumps({"sugar": 3.0})),
        )
        tele_ok = self._tele(now)
        self.assertNotIn("pharma_load_abnormal_value", {a["fingerprint"] for a in tele_ok["anomalies"]})
        self.assertEqual(tele_ok["pharma"]["plasma_loads"]["sugar"], 12.5)

        # Significant negative -> anomaly
        self._conn().execute(
            "UPDATE state_physiology SET substance_load_json=? WHERE id=1",
            (json.dumps({"sugar": -5.0}),),
        )
        tele_neg = self._tele(now)
        self.assertIn("pharma_load_abnormal_value", {a["fingerprint"] for a in tele_neg["anomalies"]})
        anom = next(a for a in tele_neg["anomalies"] if a["fingerprint"] == "pharma_load_abnormal_value")
        self.assertIn("substance_load.sugar", anom["diagnosis"])

        # NaN / Infinity -> anomaly
        self._conn().execute(
            "UPDATE state_physiology SET substance_load_json=?, gut_depot_json=? WHERE id=1",
            (json.dumps({"caffeine": float("nan")}), json.dumps({"alcohol": float("inf")})),
        )
        self.assertIn("pharma_load_abnormal_value", self._fps(now))

        # Restore clean -> negative
        self._conn().execute(
            "UPDATE state_physiology SET substance_load_json='{}', gut_depot_json='{}' WHERE id=1"
        )
        self.assertNotIn("pharma_load_abnormal_value", self._fps(now))

    # ------------------------------------------------------------------
    # 7. mood_dominant_direction_stuck (positive + negative: recent concern or short age)
    # ------------------------------------------------------------------
    def test_07_mood_dominant_direction_stuck(self) -> None:
        now = time.time()
        for i in range(12):
            self._add_episode("approach", now - 3600.0 - i * 10)

        # Positive: withdraw dominant for 100h, strength 0.6, 0 withdraw in last 24h (12 approach)
        self._commit_dominant(direction="withdraw", strength=0.6, since=now - 100 * 3600.0)
        tele = self._tele(now)
        fps = {a["fingerprint"] for a in tele["anomalies"]}
        self.assertIn("mood_dominant_direction_stuck", fps)
        anom = next(a for a in tele["anomalies"] if a["fingerprint"] == "mood_dominant_direction_stuck")
        self.assertEqual(anom["severity"], "info")
        self.assertAlmostEqual(tele["mood_layers"]["dominant_age_hours"], 100.0, delta=0.1)

        # Negative A: recent withdraw concerns present (ratio >= 5%) -> not stuck
        for i in range(2):
            self._add_episode("withdraw", now - 1800.0 - i * 10)
        self.assertNotIn("mood_dominant_direction_stuck", self._fps(now))

        # Negative B: dominant age only 2h despite withdraw absent -> not stuck
        self._conn().execute("DELETE FROM affect_episodes WHERE salient_concerns_json LIKE '%withdraw%'")
        self._commit_dominant(direction="withdraw", strength=0.6, since=now - 2 * 3600.0)
        tele2 = self._tele(now)
        self.assertNotIn("mood_dominant_direction_stuck", {a["fingerprint"] for a in tele2["anomalies"]})
        self.assertAlmostEqual(tele2["mood_layers"]["dominant_age_hours"], 2.0, delta=0.05)

        # Negative C: stale but strength < 0.35 -> not triggered
        self._commit_dominant(direction="withdraw", strength=0.2, since=now - 100 * 3600.0)
        self.assertNotIn("mood_dominant_direction_stuck", self._fps(now))

    # ------------------------------------------------------------------
    # 8. Closed-loop reopen on recurrence within 7d; no reopen once anomaly cleared
    # ------------------------------------------------------------------
    def test_08_patrol_reopens_recurred_resolved_issue_and_clears(self) -> None:
        now = time.time()
        obs_md = self.root / "plugin_data" / "GM运行观察.md"
        iid, is_new = self.store.upsert_gm_issue(
            fingerprint="item_provenance_negative_remaining",
            severity="bug",
            category="runtime_error",
            title="溯源批次剩余数量出现负值",
            diagnosis="历史负剩余批次诊断",
            evidence={"old": True},
            suggested_action={"type": "code_fix", "key": "item_provenance.qty_remaining"},
            now=now - 2000.0,
        )
        self.assertTrue(is_new)
        self.store.update_gm_issue_status(iid, "resolved", now=now - 100.0)
        pre = self.store.get_gm_issue(iid)
        self.assertEqual(pre["status"], "resolved")
        self.assertAlmostEqual(pre["resolved_at"], now - 100.0, delta=0.01)

        # Inject anomaly row
        cur = self._conn().execute(
            """
            INSERT INTO item_provenance
            (stack_uid, origin_actor_id, origin_name, origin_kind, source_umo, received_at, qty_total, qty_remaining, gift_credited)
            VALUES ('uid_reopen_neg', 'a1', '阿友', 'gift', 'umo1', ?, 1, -1, 0)
            """,
            (now,),
        )
        prov_id = int(cur.lastrowid)

        res = asyncio.run(
            GMObserver.run_patrol(
                self.store,
                BASE_CFG,
                context=None,
                gm_health=None,
                force_llm=False,
                now=now,
                obs_md_path=obs_md,
            )
        )
        self.assertFalse(res["llm_analyzed"])
        post = self.store.get_gm_issue(iid)
        self.assertEqual(post["status"], "open")
        self.assertEqual(post["resolved_at"], 0.0)
        self.assertIn("复验未通过：已于 ", post["diagnosis"])
        self.assertIn("标记解决，但在 ", post["diagnosis"])
        self.assertIn("再次命中探针，自动重新打开。", post["diagnosis"])
        self.assertIn(iid, res["reopened_issue_ids"])
        self.assertTrue(any("自动重新打开" in h for h in res["highlights"]))
        self.assertTrue(obs_md.is_file())
        self.assertIn("复验未通过", obs_md.read_text(encoding="utf-8"))

        # Delete anomaly row -> next patrol must NOT reopen again and must NOT auto-close non-log issues
        self._conn().execute("DELETE FROM item_provenance WHERE prov_id=?", (prov_id,))
        res2 = asyncio.run(
            GMObserver.run_patrol(
                self.store,
                BASE_CFG,
                context=None,
                force_llm=False,
                now=now + 300.0,
            )
        )
        self.assertEqual(res2["reopened_issue_ids"], [])
        self.assertEqual(self.store.get_gm_issue(iid)["status"], "open")

    # ------------------------------------------------------------------
    # 9. Auto-close recovered runtime_error_log_recent only; other issues stay open
    # ------------------------------------------------------------------
    def test_09_patrol_auto_closes_recovered_runtime_error_log_issue(self) -> None:
        now = time.time()
        clean_log = self.root / "astrbot_clean.log"
        clean_log.write_text("[INFO] [InnerHabitat] running fine\n", encoding="utf-8")

        log_iid, _ = self.store.upsert_gm_issue(
            fingerprint="runtime_error_log_recent",
            severity="bug",
            category="runtime_error",
            title="运行日志近期出现 InnerHabitat ERROR",
            diagnosis="历史报错日志",
            suggested_action={"type": "code_fix", "key": "astrbot.log", "reason": "日志报错"},
            now=now - 3600.0,
        )
        other_iid, _ = self.store.upsert_gm_issue(
            fingerprint="item_stack_json_unmaterialized",
            severity="warn",
            category="runtime_error",
            title="存活物品存在未物化组件堆叠",
            diagnosis="其它 runtime_error 问题不应被自动关闭",
            suggested_action={"type": "code_fix", "key": "items_state.stack_json"},
            now=now - 3600.0,
        )
        res = asyncio.run(
            GMObserver.run_patrol(
                self.store,
                BASE_CFG,
                context=None,
                force_llm=False,
                log_path=clean_log,
                now=now,
            )
        )
        self.assertEqual(self.store.get_gm_issue(log_iid)["status"], "resolved")
        self.assertGreater(self.store.get_gm_issue(log_iid)["resolved_at"], 0.0)
        self.assertIn(log_iid, res["auto_closed_issue_ids"])
        self.assertTrue(any("错误日志 24h 已无复发" in h for h in res["highlights"]))
        # Non-log issues are left untouched for admin confirmation
        self.assertEqual(self.store.get_gm_issue(other_iid)["status"], "open")

    # ------------------------------------------------------------------
    # 10. LLM auto trigger: fingerprint unchanged <12h skip; >=12h periodic summary allowed
    # ------------------------------------------------------------------
    def test_10_patrol_12h_periodic_llm_summary_and_force_llm(self) -> None:
        now = time.time()
        cfg = dict(BASE_CFG)
        cfg["gm_auto_llm_summary"] = True
        # Persistent warn anomaly (trim rate 100% over 10 injects) -> high_fps non-empty
        for i in range(10):
            self.store.record_inject_telemetry(chars=540, trimmed=True, hard_cut=False, now=now - i * 60)

        ctx = _FakeCtx()
        gh = ExtractorHealth(available=True, source="gm_config", provider_id="gm_pack_b_fake_provider")

        r1 = asyncio.run(
            GMObserver.run_patrol(
                self.store, cfg, context=ctx, gm_health=gh, force_llm=False, now=now, auto_llm_min_interval_sec=0
            )
        )
        self.assertTrue(r1["llm_analyzed"])
        self.assertEqual(len(ctx.calls), 1)
        self.assertEqual(float(self.store.get_runtime_meta("gm_last_llm_analysis_ts", "0")), float(int(now)))

        # 1h later with unchanged fingerprint -> skipped (interval & 12h periodic guard)
        r2 = asyncio.run(
            GMObserver.run_patrol(
                self.store, cfg, context=ctx, gm_health=gh, force_llm=False, now=now + 3600.0, auto_llm_min_interval_sec=0
            )
        )
        self.assertFalse(r2["llm_analyzed"])
        self.assertEqual(r2["llm_skip_reason"], "high_priority_fingerprint_unchanged")
        self.assertEqual(len(ctx.calls), 1)

        # 13h after first analysis -> periodic summary runs even though fingerprint unchanged
        r3 = asyncio.run(
            GMObserver.run_patrol(
                self.store, cfg, context=ctx, gm_health=gh, force_llm=False, now=now + 13 * 3600.0, auto_llm_min_interval_sec=0
            )
        )
        self.assertTrue(r3["llm_analyzed"])
        self.assertEqual(len(ctx.calls), 2)
        self.assertIn("GM 周期体检摘要", r3["summary_md"])

        # force_llm=True still calls LLM regardless of fingerprint timer
        r4 = asyncio.run(
            GMObserver.run_patrol(
                self.store, cfg, context=ctx, gm_health=gh, force_llm=True, now=now + 13 * 3600.0 + 120.0,
                force_llm_min_interval_sec=60.0,
            )
        )
        self.assertTrue(r4["llm_analyzed"])
        self.assertEqual(len(ctx.calls), 3)


if __name__ == "__main__":
    unittest.main()

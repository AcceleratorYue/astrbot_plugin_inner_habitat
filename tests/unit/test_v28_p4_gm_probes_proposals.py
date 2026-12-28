"""v0.28 P4 GM 世界硬探针（6 条零 Token）与 3 类世界受控提案单元测试（全离线，0 模型调用）。"""
from __future__ import annotations

import asyncio
import json
import socket
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.gm_advisor import GM_ADVISOR_SYSTEM_PROMPT, GMAdvisorTools  # noqa: E402
from core.gm_observer import (  # noqa: E402
    GMObserver,
    collect_telemetry_snapshot,
    collect_world_hard_probes,
)
from core.memory_field import MemoryFieldStore  # noqa: E402
from plugin_api.web_api import apply_gm_proposal, rollback_gm_proposal  # noqa: E402

BASE_CFG = {
    "visual_interaction_enabled": False,
    "autonomous_enabled": False,
}

WORLD_PROBE_SEVERITY = {
    "world_wallet_negative": "bug",
    "world_ledger_mismatch": "warn",
    "world_travel_overdue": "warn",
    "world_plot_invalid_stage": "warn",
    "world_sold_or_used_still_active": "warn",
    "world_outdoor_after_curfew": "info",
}

WORLD_PROPOSAL_TYPES = {
    "world_allowance_config",
    "world_wallet_adjust",
    "world_event_inject",
}


class _FakeSpaceGM:
    def rebuild_projections(self, *args, **kwargs) -> None:
        return None


class _FakePlugin:
    def __init__(self, store: MemoryFieldStore) -> None:
        self._store = store
        self._config = {"enable": True, "max_inject_chars": 680, "economy_daily_allowance": 120}
        self._space_gm = _FakeSpaceGM()
        self.context = None

    def _save_cfg_value(self, key: str, value) -> None:
        self._config[key] = value


class TestV28P4GMProbesAndProposals(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_connect = socket.socket.connect

        def _guard(sock_self, addr):
            if isinstance(addr, tuple) and str(addr[0]) in ("127.0.0.1", "localhost", "::1"):
                return cls._orig_connect(sock_self, addr)
            raise RuntimeError(f"BLOCKED external network in P4 GM test: {addr}")

        socket.socket.connect = _guard

    @classmethod
    def tearDownClass(cls) -> None:
        socket.socket.connect = cls._orig_connect

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_p4_gm_")
        self.addCleanup(self.td.cleanup)
        self.store = MemoryFieldStore(Path(self.td.name) / "habitat.db")
        self.addCleanup(self.store.close)
        self.plugin = _FakePlugin(self.store)
        self.svc = GMAdvisorTools(
            plugin_root=PLUGIN_ROOT,
            store=self.store,
            config=self.plugin._config,
            space_gm=self.plugin._space_gm,
            version="0.28.0-alpha-test",
        )
        # Fixed local 12:00 and 02:00 timestamps (independent of machine timezone).
        self.day_ts = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
        self.night_ts = datetime.now().replace(hour=2, minute=0, second=0, microsecond=0).timestamp()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _world_anomalies(self, now: float | None = None) -> dict[str, dict]:
        tele = collect_telemetry_snapshot(self.store, BASE_CFG, now=now if now is not None else self.day_ts)
        fps_all = [a["fingerprint"] for a in tele["anomalies"]]
        self.assertEqual(len(fps_all), len(set(fps_all)), "异常指纹必须全局唯一")
        return {a["fingerprint"]: a for a in tele["anomalies"] if a["fingerprint"] in WORLD_PROBE_SEVERITY}

    def _assert_anomaly_shape(self, anom: dict, expected_sev: str) -> None:
        for field in ("fingerprint", "severity", "category", "title", "diagnosis", "suggested_action"):
            self.assertIn(field, anom, f"探针异常缺少字段 {field}: {anom}")
        self.assertIn(anom["fingerprint"], WORLD_PROBE_SEVERITY)
        self.assertEqual(anom["severity"], expected_sev)
        self.assertEqual(anom["category"], "world")
        self.assertTrue(anom["title"])
        self.assertTrue(anom["diagnosis"])
        sa = anom["suggested_action"]
        self.assertIsInstance(sa, dict)
        self.assertEqual(sa.get("type"), "admin_check")

    def _reset_world_baseline(self) -> None:
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("UPDATE world_wallet SET balance=120, allowance_daily=120 WHERE id=1")
            conn.execute("DELETE FROM world_ledger")
            conn.execute("UPDATE world_state SET layer='home', location_id='home:room', in_transit_until=0 WHERE id=1")
            conn.execute("UPDATE world_plots SET stage='empty'")
            conn.execute("DELETE FROM event_consumption")
            conn.execute("DELETE FROM items_state")
            conn.execute("DELETE FROM space_events")

    def _seed_consumption_row(self, event_id: str, item_id: str, action: str = "sold", item_status: str = "seen") -> None:
        now = time.time()
        with self.store._lock:
            conn = self.store._connect()
            conn.execute(
                "INSERT INTO space_events (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier, item_key, display_name, payload_json, idempotency_key) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (event_id, now, "feed", "u1", "测试友", "test:umo", "friend", "test_food", "测试点心", "{}", f"idem_{event_id}"),
            )
            conn.execute(
                "INSERT INTO items_state (item_id, event_id, item_key, display_name, sender_id, sender_name, source_scope, received_at, physical_props_json, affordances_json, location, status, updated_at, stack_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, event_id, "test_food", "测试点心", "u1", "测试友", "test", now, "{}", "[]", "pantry", item_status, now, "{}"),
            )
            conn.execute(
                "INSERT INTO event_consumption (event_id, status, seen_count, consumed_action) VALUES (?,?,?,?)",
                (event_id, "consumed", 1, action),
            )

    def _propose_ok(self, action_type: str, params: dict, title: str = "P4 测试提案") -> dict:
        res = self.svc.gm_propose_action(action_type, title, "P4 单元测试提案", json.dumps(params, ensure_ascii=False))
        parsed = json.loads(res)
        self.assertTrue(parsed.get("proposal_created"), f"提案应创建成功：{res}")
        return parsed["proposal"]

    def _propose_rejected(self, action_type: str, params: dict) -> None:
        before = len(self.store.list_gm_proposals())
        res = self.svc.gm_propose_action(action_type, "非法提案", "应被拒绝", json.dumps(params, ensure_ascii=False))
        self.assertIn("校验失败", res, f"期望校验失败文本，实际：{res}")
        self.assertEqual(len(self.store.list_gm_proposals()), before, "非法提案不得落库")

    def _wallet_balance(self) -> int:
        with self.store._lock:
            return int(self.store._connect().execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()[0])

    def _allowance_daily(self) -> int:
        with self.store._lock:
            return int(self.store._connect().execute("SELECT allowance_daily FROM world_wallet WHERE id=1").fetchone()[0])

    def _ledger_rows(self) -> list:
        with self.store._lock:
            return self.store._connect().execute(
                "SELECT id, delta, kind, balance_after, note FROM world_ledger ORDER BY id ASC"
            ).fetchall()

    # ------------------------------------------------------------------
    # 1 & 2. Probes: zero false positives, isolated triggers, clearing, no LLM, closed loop
    # ------------------------------------------------------------------
    def test_01_healthy_store_zero_false_positive_and_world_telemetry(self) -> None:
        tele = collect_telemetry_snapshot(self.store, BASE_CFG, now=self.day_ts)
        self.assertIsInstance(tele["anomalies"], list)
        self.assertEqual(set(a["fingerprint"] for a in tele["anomalies"]) & set(WORLD_PROBE_SEVERITY), set())
        self.assertEqual(collect_world_hard_probes(self.store, now=self.day_ts), [])
        wsec = tele.get("world")
        self.assertIsInstance(wsec, dict)
        for key in ("layer", "location_id", "wallet_balance", "ripe_plots", "active_events"):
            self.assertIn(key, wsec)
        self.assertEqual(wsec["layer"], "home")
        self.assertEqual(wsec["location_id"], "home:room")
        self.assertEqual(wsec["wallet_balance"], 120)
        self.assertEqual(wsec["ripe_plots"], 0)
        self.assertIsInstance(wsec["active_events"], int)
        self.assertTrue(tele["health_level"] in {"healthy", "attention"})

    def test_02_six_world_probes_trigger_individually_and_clear_after_fix(self) -> None:
        # (a) world_wallet_negative
        with self.store._lock:
            self.store._connect().execute("UPDATE world_wallet SET balance=-5 WHERE id=1")
        wa = self._world_anomalies()
        self.assertEqual(set(wa), {"world_wallet_negative"}, wa)
        self._assert_anomaly_shape(wa["world_wallet_negative"], "bug")
        self.assertIn("-5", wa["world_wallet_negative"]["diagnosis"])
        self.assertEqual(self._world_anomalies(self.night_ts).get("world_outdoor_after_curfew"), None)
        with self.store._lock:
            self.store._connect().execute("UPDATE world_wallet SET balance=120 WHERE id=1")
        self.assertEqual(self._world_anomalies(), {})

        # (b) world_ledger_mismatch (latest ledger row only, ORDER BY id DESC LIMIT 1)
        with self.store._lock:
            self.store._connect().execute(
                "INSERT INTO world_ledger (ts, delta, kind, item_name, counterparty, balance_after, note) VALUES (?,?,?,?,?,?,?)",
                (self.day_ts - 60, 0, "admin_adjust", "测试", "admin", 120, "旧流水"),
            )
        self.assertEqual(self._world_anomalies(), {})
        with self.store._lock:
            self.store._connect().execute(
                "INSERT INTO world_ledger (ts, delta, kind, item_name, counterparty, balance_after, note) VALUES (?,?,?,?,?,?,?)",
                (self.day_ts, 5, "admin_adjust", "测试", "admin", 118, "末笔流水"),
            )
        wa = self._world_anomalies()
        self.assertEqual(set(wa), {"world_ledger_mismatch"}, wa)
        self._assert_anomaly_shape(wa["world_ledger_mismatch"], "warn")
        self.assertIn("120", wa["world_ledger_mismatch"]["diagnosis"])
        self.assertIn("118", wa["world_ledger_mismatch"]["diagnosis"])
        with self.store._lock:
            self.store._connect().execute("UPDATE world_ledger SET balance_after=120 WHERE balance_after=118")
        self.assertEqual(self._world_anomalies(), {})

        # (c) world_travel_overdue (>1800s threshold, in_transit_until > 0)
        with self.store._lock:
            self.store._connect().execute("UPDATE world_state SET in_transit_until=? WHERE id=1", (self.day_ts - 7200,))
        wa = self._world_anomalies()
        self.assertEqual(set(wa), {"world_travel_overdue"}, wa)
        self._assert_anomaly_shape(wa["world_travel_overdue"], "warn")
        with self.store._lock:
            self.store._connect().execute("UPDATE world_state SET in_transit_until=? WHERE id=1", (self.day_ts - 1700,))
        self.assertEqual(self._world_anomalies(), {})
        with self.store._lock:
            self.store._connect().execute("UPDATE world_state SET in_transit_until=0 WHERE id=1")
        self.assertEqual(self._world_anomalies(), {})

        # (d) world_plot_invalid_stage
        with self.store._lock:
            self.store._connect().execute("UPDATE world_plots SET stage='weird_stage' WHERE plot_index=2")
        wa = self._world_anomalies()
        self.assertEqual(set(wa), {"world_plot_invalid_stage"}, wa)
        self._assert_anomaly_shape(wa["world_plot_invalid_stage"], "warn")
        self.assertIn("weird_stage", wa["world_plot_invalid_stage"]["diagnosis"])
        with self.store._lock:
            self.store._connect().execute("UPDATE world_plots SET stage='ripe' WHERE plot_index=2")
        self.assertEqual(self._world_anomalies(), {})
        tele_ripe = collect_telemetry_snapshot(self.store, BASE_CFG, now=self.day_ts)
        self.assertEqual(tele_ripe["world"]["ripe_plots"], 1)

        # (e) world_sold_or_used_still_active
        self._seed_consumption_row("ev_sold_1", "item_sold_1", action="sold", item_status="seen")
        wa = self._world_anomalies()
        self.assertEqual(set(wa), {"world_sold_or_used_still_active"}, wa)
        self._assert_anomaly_shape(wa["world_sold_or_used_still_active"], "warn")
        with self.store._lock:
            self.store._connect().execute("UPDATE items_state SET status='consumed' WHERE item_id='item_sold_1'")
        self.assertEqual(self._world_anomalies(), {})
        self._seed_consumption_row("ev_used_2", "item_used_2", action="used_up", item_status="unseen")
        wa2 = self._world_anomalies()
        self.assertEqual(set(wa2), {"world_sold_or_used_still_active"})
        self._reset_world_baseline()
        self.assertEqual(self._world_anomalies(), {})

        # (f) world_outdoor_after_curfew (0 <= hour < 5 AND layer != 'home')
        with self.store._lock:
            self.store._connect().execute("UPDATE world_state SET layer='village', location_id='vil:park' WHERE id=1")
        self.assertEqual(self._world_anomalies(self.day_ts), {}, "白天在外不应触发深夜探针")
        hour5_ts = datetime.fromtimestamp(self.day_ts).replace(hour=5, minute=0).timestamp()
        self.assertEqual(self._world_anomalies(hour5_ts), {}, "05:00 不属于 0~5 点深夜区间")
        wa_night = self._world_anomalies(self.night_ts)
        self.assertEqual(set(wa_night), {"world_outdoor_after_curfew"}, wa_night)
        self._assert_anomaly_shape(wa_night["world_outdoor_after_curfew"], "info")
        tele_night = collect_telemetry_snapshot(self.store, BASE_CFG, now=self.night_ts)
        self.assertEqual(tele_night["world"]["layer"], "village")
        self.assertEqual(tele_night["world"]["location_id"], "vil:park")
        with self.store._lock:
            self.store._connect().execute("UPDATE world_state SET layer='home', location_id='home:room' WHERE id=1")
        self.assertEqual(self._world_anomalies(self.night_ts), {})

    def test_03_probes_no_llm_patrol_issue_sync_and_missing_table_isolation(self) -> None:
        now_ts = time.time()
        # Healthy patrol first (force_llm=True but context/gm_health unavailable => 0 LLM)
        with mock.patch("core.gm_observer.call_llm_with_safe_fallback", side_effect=AssertionError("LLM 被调用")) as m_llm:
            tele0 = collect_telemetry_snapshot(self.store, BASE_CFG, now=now_ts)
            self.assertIsInstance(tele0["anomalies"], list)
            out0 = asyncio.run(GMObserver.run_patrol(self.store, BASE_CFG, context=None, force_llm=True, now=now_ts))
            self.assertFalse(out0["llm_analyzed"])
            self.assertEqual(m_llm.call_count, 0)

            # Inject negative wallet balance -> issue upsert, dedup by fingerprint, reopen after manual resolve
            with self.store._lock:
                self.store._connect().execute("UPDATE world_wallet SET balance=-5 WHERE id=1")
            out1 = asyncio.run(GMObserver.run_patrol(self.store, BASE_CFG, context=None, force_llm=True, allow_llm_summary=True, now=now_ts + 1))
            self.assertFalse(out1["llm_analyzed"])
            self.assertIn("world_wallet_negative", {a["fingerprint"] for a in out1["metrics"]["anomalies"]})
            issues, total1 = self.store.list_gm_issues(status="open", limit=100)
            fp_issues = [x for x in issues if x.get("fingerprint") == "world_wallet_negative"]
            self.assertEqual(len(fp_issues), 1)
            self.assertEqual(fp_issues[0]["severity"], "bug")
            self.assertEqual(fp_issues[0]["category"], "world")

            # Second patrol while anomaly persists must NOT create duplicate issue rows for the fingerprint
            asyncio.run(GMObserver.run_patrol(self.store, BASE_CFG, context=None, now=now_ts + 2))
            all_issues, _ = self.store.list_gm_issues(status="all", limit=200)
            self.assertEqual(sum(1 for x in all_issues if x.get("fingerprint") == "world_wallet_negative"), 1)

            # Resolve then re-patrol while anomaly persists -> reopens via fingerprint
            iid = str(fp_issues[0]["issue_id"])
            self.assertTrue(self.store.update_gm_issue_status(iid, "resolved", now=now_ts + 3))
            asyncio.run(GMObserver.run_patrol(self.store, BASE_CFG, context=None, now=now_ts + 4))
            issue_after_reopen = self.store.get_gm_issue(iid)
            self.assertIsNotNone(issue_after_reopen)
            self.assertEqual(str(issue_after_reopen.get("status")), "open")
            reopened_list, _ = self.store.list_gm_issues(status="open", limit=100)
            self.assertIn(iid, {str(x["issue_id"]) for x in reopened_list})

            # Restore healthy balance -> anomaly gone from telemetry, manually resolved issue stays resolved
            with self.store._lock:
                self.store._connect().execute("UPDATE world_wallet SET balance=120 WHERE id=1")
            self.assertTrue(self.store.update_gm_issue_status(iid, "resolved", now=now_ts + 5))
            out_h = asyncio.run(GMObserver.run_patrol(self.store, BASE_CFG, context=None, now=now_ts + 6))
            self.assertNotIn("world_wallet_negative", {a["fingerprint"] for a in out_h["metrics"]["anomalies"]})
            self.assertEqual(m_llm.call_count, 0)

        # Per-probe isolation: missing world_plots table must NOT break other probes or snapshot
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("DROP TABLE world_plots")
            conn.execute("UPDATE world_wallet SET balance=-8 WHERE id=1")
        direct = collect_world_hard_probes(self.store, now=self.day_ts)
        self.assertIn("world_wallet_negative", {a["fingerprint"] for a in direct})
        tele_missing = collect_telemetry_snapshot(self.store, BASE_CFG, now=self.day_ts)
        self.assertIn("world_wallet_negative", {a["fingerprint"] for a in tele_missing["anomalies"]})
        self.assertNotIn("world_plot_invalid_stage", {a["fingerprint"] for a in tele_missing["anomalies"]})
        self.assertEqual(tele_missing["world"]["wallet_balance"], -8)
        self.assertEqual(tele_missing["world"]["ripe_plots"], 0)

    # ------------------------------------------------------------------
    # 3. Proposals: pre-validation, apply + rollback_snapshot, ledger reversal, event expire
    # ------------------------------------------------------------------
    def test_04_world_allowance_config_closed_loop(self) -> None:
        for bad in (0, -5, 99999, 2001, 12.5, "abc", True, None):
            self._propose_rejected("world_allowance_config", {"allowance_daily": bad})
        self.assertEqual(self._allowance_daily(), 120)

        prop = self._propose_ok("world_allowance_config", {"allowance_daily": 150}, title="调整每日零花钱")
        pid = prop["proposal_id"]
        self.assertEqual(prop["status"], "pending")
        self.assertEqual(self.store.get_gm_proposal(pid)["status"], "pending")
        self.assertEqual(self._allowance_daily(), 120, "GM 提案不得直接落账")

        ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertTrue(ok, msg)
        self.assertIn("每日零花钱额度已从 120 星贝调整为 150 星贝", msg)
        self.assertEqual(self._allowance_daily(), 150)
        stored = self.store.get_gm_proposal(pid)
        self.assertEqual(stored["status"], "applied")
        self.assertEqual(stored["rollback_snapshot"]["old_allowance"], 120)

        ok_again, _ = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertFalse(ok_again)

        ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertTrue(ok_rb, msg_rb)
        self.assertIn("已恢复每日零花钱额度为 120", msg_rb)
        self.assertEqual(self._allowance_daily(), 120)
        self.assertEqual(self.store.get_gm_proposal(pid)["status"], "rolled_back")

        # amount alias & integer string compatibility
        prop_alias = self._propose_ok("world_allowance_config", {"amount": "180"})
        self.assertEqual(prop_alias["params"]["allowance_daily"], 180)
        ok_a2, msg_a2 = asyncio.run(apply_gm_proposal(self.plugin, prop_alias["proposal_id"]))
        self.assertTrue(ok_a2, msg_a2)
        self.assertEqual(self._allowance_daily(), 180)

        # Forged pending proposal with illegal param is blocked by apply pre-validation
        forged_pid = "prop_forged_allowance_bad"
        self.store.save_gm_proposal({
            "proposal_id": forged_pid,
            "action_type": "world_allowance_config",
            "title": "伪造非法额度",
            "summary": "test",
            "params": {"allowance_daily": 0},
            "status": "pending",
            "created_at": int(time.time()),
        })
        ok_f, msg_f = asyncio.run(apply_gm_proposal(self.plugin, forged_pid))
        self.assertFalse(ok_f)
        self.assertIn("校验失败", msg_f)
        self.assertEqual(self._allowance_daily(), 180)
        self.assertNotIn("rollback_snapshot", self.store.get_gm_proposal(forged_pid))
        self.assertEqual(self.store.get_gm_proposal(forged_pid)["status"], "pending")

    def test_05_world_wallet_adjust_ledger_reversal_and_insufficient_rollback(self) -> None:
        for bad_delta in (-200, 0, 10001, -10001, 1.25, "x"):
            self._propose_rejected("world_wallet_adjust", {"delta": bad_delta, "reason": "测试补贴"})
        self.assertEqual(self._wallet_balance(), 120)

        prop = self._propose_ok("world_wallet_adjust", {"delta": 30, "reason": "测试补贴"}, title="补贴30星贝")
        pid = prop["proposal_id"]
        self.assertEqual(prop["status"], "pending")
        self.assertEqual(self._wallet_balance(), 120)

        ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertTrue(ok, msg)
        self.assertEqual(self._wallet_balance(), 150)
        self.assertIn("120", msg)
        self.assertIn("150", msg)
        rows_after_apply = self._ledger_rows()
        adj_rows = [r for r in rows_after_apply if r[2] == "admin_adjust" and r[1] == 30 and r[3] == 150]
        self.assertEqual(len(adj_rows), 1, rows_after_apply)
        self.assertIn("GM提案:测试补贴", adj_rows[0][4])
        stored = self.store.get_gm_proposal(pid)
        self.assertEqual(stored["rollback_snapshot"]["balance_before"], 120)
        self.assertEqual(stored["rollback_snapshot"]["delta"], 30)

        # Rollback via reverse ledger entry: row count INCREASES by 1, never deletes old ledger rows
        ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertTrue(ok_rb, msg_rb)
        self.assertEqual(self._wallet_balance(), 120)
        rows_after_rb = self._ledger_rows()
        self.assertEqual(len(rows_after_rb), len(rows_after_apply) + 1)
        self.assertIn(adj_rows[0][0], {r[0] for r in rows_after_rb}, "原账本流水不得删除")
        last = rows_after_rb[-1]
        self.assertEqual((last[1], last[2], last[3]), (-30, "admin_adjust", 120))
        self.assertIn(f"GM提案回滚冲正:{pid}", last[4])
        self.assertEqual(self.store.get_gm_proposal(pid)["status"], "rolled_back")
        self.assertNotIn("world_ledger_mismatch", self._world_anomalies())

        # Forged proposal attempting to overdraw balance is blocked at apply pre-validation
        forged_pid = "prop_forged_wallet_overdraw"
        self.store.save_gm_proposal({
            "proposal_id": forged_pid,
            "action_type": "world_wallet_adjust",
            "title": "超额扣款",
            "summary": "test",
            "params": {"delta": -999},
            "status": "pending",
            "created_at": int(time.time()),
        })
        ok_f, msg_f = asyncio.run(apply_gm_proposal(self.plugin, forged_pid))
        self.assertFalse(ok_f)
        self.assertIn("校验失败", msg_f)
        self.assertEqual(self._wallet_balance(), 120)
        self.assertNotIn("rollback_snapshot", self.store.get_gm_proposal(forged_pid))

        # Insufficient funds during rollback: reverse adjust_wallet(-delta) fails cleanly, stays applied
        prop2 = self._propose_ok("world_wallet_adjust", {"delta": 80, "reason": "大额奖励"})
        pid2 = prop2["proposal_id"]
        ok2, msg2 = asyncio.run(apply_gm_proposal(self.plugin, pid2))
        self.assertTrue(ok2, msg2)
        self.assertEqual(self._wallet_balance(), 200)
        # Spend down balance to 50 via engine so ledger stays consistent
        ok_sp, _ = self.store.world_engine().adjust_wallet(-150, "测试花掉")
        self.assertTrue(ok_sp)
        self.assertEqual(self._wallet_balance(), 50)
        cnt_before_failed_rb = len(self._ledger_rows())
        ok_rb2, msg_rb2 = asyncio.run(rollback_gm_proposal(self.plugin, pid2))
        self.assertFalse(ok_rb2)
        self.assertIn("回滚冲正失败", msg_rb2)
        self.assertIn("当前钱包余额不足", msg_rb2)
        self.assertEqual(self._wallet_balance(), 50)
        self.assertEqual(len(self._ledger_rows()), cnt_before_failed_rb, "失败的冲正不得留下半笔流水")
        self.assertEqual(self.store.get_gm_proposal(pid2)["status"], "applied")

        # Negative delta adjustment with default reason also round-trips through ledger
        prop3 = self._propose_ok("world_wallet_adjust", {"delta": -20})
        self.assertEqual(prop3["params"]["reason"], "GM 世界提案调整")
        ok3, _ = asyncio.run(apply_gm_proposal(self.plugin, prop3["proposal_id"]))
        self.assertTrue(ok3)
        self.assertEqual(self._wallet_balance(), 30)
        ok_rb3, _ = asyncio.run(rollback_gm_proposal(self.plugin, prop3["proposal_id"]))
        self.assertTrue(ok_rb3)
        self.assertEqual(self._wallet_balance(), 50)

    def test_06_world_event_inject_closed_loop(self) -> None:
        for bad_params in (
            {"title": "", "location_id": "vil:park"},
            {"title": "   "},
            {"title": "坏地点", "location_id": "vil:nonexistent"},
            {"title": "坏时长", "duration_hours": 0},
            {"title": "坏时长", "duration_hours": 73},
            {"title": "坏时长", "duration_hours": 1.5},
        ):
            self._propose_rejected("world_event_inject", bad_params)

        with self.store._lock:
            cnt_before = int(self.store._connect().execute("SELECT COUNT(*) FROM world_events").fetchone()[0])

        prop = self._propose_ok(
            "world_event_inject",
            {
                "title": "周末星光夜市",
                "location_id": "vil:park",
                "narrative_md": "广场上挂起了暖黄的小灯串，今晚有手作小摊...",
                "duration_hours": 8,
            },
            title="投放夜市事件",
        )
        pid = prop["proposal_id"]
        self.assertEqual(prop["status"], "pending")
        with self.store._lock:
            cnt_pending = int(self.store._connect().execute("SELECT COUNT(*) FROM world_events").fetchone()[0])
        self.assertEqual(cnt_pending, cnt_before, "pending 提案不得提前写入 world_events")

        ok, msg = asyncio.run(apply_gm_proposal(self.plugin, pid))
        self.assertTrue(ok, msg)
        self.assertIn("周末星光夜市", msg)
        stored = self.store.get_gm_proposal(pid)
        event_id = stored["rollback_snapshot"]["event_id"]
        self.assertTrue(event_id.startswith("wevent"))
        with self.store._lock:
            row = self.store._connect().execute("SELECT * FROM world_events WHERE event_id=?", (event_id,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["title"], "周末星光夜市")
        self.assertEqual(row["location_id"], "vil:park")
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["created_by"], "gm_proposal")
        self.assertAlmostEqual(float(row["expires_at"]) - float(row["started_at"]), 8 * 3600, places=3)
        self.assertIn(event_id, {e["event_id"] for e in self.store.world_engine().get_active_events()})
        tele = collect_telemetry_snapshot(self.store, BASE_CFG, now=time.time())
        self.assertGreaterEqual(tele["world"]["active_events"], 1)

        # Idempotent rollback guard & soft-expire semantics (row NOT deleted)
        ok_rb, msg_rb = asyncio.run(rollback_gm_proposal(self.plugin, pid))
        self.assertTrue(ok_rb, msg_rb)
        self.assertEqual(msg_rb, "已撤回该小镇事件（标记过期归档）")
        with self.store._lock:
            row_rb = self.store._connect().execute("SELECT * FROM world_events WHERE event_id=?", (event_id,)).fetchone()
        self.assertIsNotNone(row_rb)
        self.assertEqual(row_rb["status"], "expired")
        self.assertEqual(row_rb["resolution_note"], "GM提案回滚撤回")
        self.assertGreater(float(row_rb["resolved_at"]), 0)
        self.assertNotIn(event_id, {e["event_id"] for e in self.store.world_engine().get_active_events()})
        self.assertEqual(self.store.get_gm_proposal(pid)["status"], "rolled_back")

        # Defaults & town-wide / empty location fallback to vil:plaza, duration default 6, long text truncation
        prop_def = self._propose_ok("world_event_inject", {"title": "标题" * 40, "narrative_md": "长" * 250})
        self.assertEqual(len(prop_def["params"]["title"]), 40)
        self.assertEqual(len(prop_def["params"]["narrative_md"]), 200)
        self.assertEqual(prop_def["params"]["location_id"], "vil:plaza")
        self.assertEqual(prop_def["params"]["duration_hours"], 6)
        ok_def, _ = asyncio.run(apply_gm_proposal(self.plugin, prop_def["proposal_id"]))
        self.assertTrue(ok_def)
        eid_def = self.store.get_gm_proposal(prop_def["proposal_id"])["rollback_snapshot"]["event_id"]
        with self.store._lock:
            r_def = self.store._connect().execute("SELECT * FROM world_events WHERE event_id=?", (eid_def,)).fetchone()
        self.assertEqual(r_def["location_id"], "vil:plaza")
        self.assertAlmostEqual(float(r_def["expires_at"]) - float(r_def["started_at"]), 6 * 3600, places=3)

    def test_08_apply_exception_compensation_and_allowance_false_abort(self) -> None:
        # (a) set_allowance returning False aborts cleanly without mutating wallet
        p_allow = self._propose_ok("world_allowance_config", {"allowance_daily": 160})
        pid_a = p_allow["proposal_id"]
        engine = self.store.world_engine()
        with mock.patch.object(engine, "set_allowance", return_value=(False, "模拟额度写入失败")):
            ok_a, msg_a = asyncio.run(apply_gm_proposal(self.plugin, pid_a))
        self.assertFalse(ok_a)
        self.assertIn("失败", msg_a)
        self.assertEqual(self._allowance_daily(), 120)

        # (b) wallet adjust succeeds then later step raises -> compensating -delta ledger entry restores balance
        p_adj = self._propose_ok("world_wallet_adjust", {"delta": 45, "reason": "补偿测试"})
        pid_w = p_adj["proposal_id"]
        rows0 = len(self._ledger_rows())
        with mock.patch.object(self.store, "mark_gm_proposal", side_effect=RuntimeError("模拟状态标记异常")):
            ok_w, msg_w = asyncio.run(apply_gm_proposal(self.plugin, pid_w))
        self.assertFalse(ok_w)
        self.assertIn("执行提案异常", msg_w)
        self.assertEqual(self._wallet_balance(), 120, "异常补偿应把钱包余额恢复原值")
        rows1 = self._ledger_rows()
        self.assertEqual(len(rows1), rows0 + 2, "应保留正向流水并追加反向补偿流水而非删行")
        self.assertEqual((rows1[-2][1], rows1[-2][3]), (45, 165))
        self.assertEqual((rows1[-1][1], rows1[-1][3]), (-45, 120))
        self.assertIn("异常补偿冲正", rows1[-1][4])
        self.assertNotIn("world_ledger_mismatch", self._world_anomalies())

    def test_09_twelve_tools_and_proposal_enum_parity(self) -> None:
        ts = self.svc.build_toolset([])
        self.assertEqual(len(ts.tools), 12)
        propose_tool = next(t for t in ts.tools if t.name == "gm_propose_action")
        enum_vals = propose_tool.parameters["properties"]["action_type"]["enum"]
        self.assertEqual(len(enum_vals), 9)
        self.assertEqual(
            set(enum_vals),
            {
                "config_patch", "relation_calibrate", "cleanup_affect_residue", "maintenance_op", "forge_component_item",
                "world_allowance_config", "world_wallet_adjust", "world_event_inject", "boundary_cooldown_adjust",
            },
        )
        self.assertIn("boundary_cooldown_adjust", GM_ADVISOR_SYSTEM_PROMPT)
        for t in WORLD_PROPOSAL_TYPES:
            self.assertIn(t, GM_ADVISOR_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()

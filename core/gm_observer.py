from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .config_utils import call_llm_with_safe_fallback, cfg_bool, cfg_get, cfg_int, normalize_blacklist_entries
from .memory_field import MemoryFieldStore
from .models import ExtractorHealth, make_id

GM_PATROL_SYSTEM_PROMPT = """你是 InnerHabitat（星澜内生情感与虚拟生活空间插件）的幕后世界管家与系统观测员（GM）。
现在你需要审阅过去一段时间的插件运行遥测快照、配置概览与告警日志，输出一份冷静、客观、工程师视角的系统体检报告与隐患提案。

【严格原则】
1. 只陈述有明确遥测数据或日志支撑的事实，严禁凭空猜测或夸大故障。
2. 严禁使用角色扮演口吻或替星澜说话；你是系统架构旁观者与运维参谋。
3. 若各项指标健康，允许 issues 为空数组，只写简明结论即可，不要为了凑数强行找茬。
4. 每个 issue 必须给出稳定的英文 snake_case `fingerprint`（用于去重）、`severity`（info/warn/bug）、具体证据及可执行建议。

【输出 JSON Schema（严格合法 JSON，无多余正文）】
{
  "health_level": "healthy | attention | degraded",
  "summary_md": "100~280字以内分点观察摘要（含关键数字与趋势判断）",
  "highlights": ["<=3条关键短句"],
  "issues": [
    {
      "fingerprint": "stable_snake_case_key",
      "severity": "info | warn | bug",
      "category": "affect | projector | extractor | relation | continuity | config | runtime_error",
      "title": "<=36字标题",
      "diagnosis": "<=160字根因与体验影响分析",
      "suggested_action": {
        "type": "config_tune | code_fix | admin_check",
        "key": "相关配置键或模块名",
        "recommended_value": "建议值（如有）",
        "reason": "一句话理由"
      }
    }
  ]
}"""


def tail_inner_habitat_logs(
    log_path: Path | None,
    *,
    keyword: str = "InnerHabitat",
    level: str = "ALL",
    limit: int = 30,
    max_bytes: int = 512 * 1024,
) -> list[str]:
    """Read tail of astrbot.log safely without loading huge files into RAM."""
    if log_path is None or not log_path.is_file():
        return []
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            chunk = f.read().decode("utf-8", errors="ignore")
    except Exception:
        return []

    kw = (keyword or "").strip().lower()
    lvl = (level or "ALL").strip().upper()
    hits: list[str] = []
    for raw_ln in chunk.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        low = ln.lower()
        if kw and kw not in low and "inner_habitat" not in low:
            continue
        if lvl != "ALL":
            if f"[{lvl}]" not in ln.upper():
                continue
        hits.append(ln[:260])
    return hits[-max(1, min(100, int(limit))) :]


def collect_world_hard_probes(store: MemoryFieldStore, *, now: float | None = None) -> list[dict[str, Any]]:
    """Six zero-token deterministic world hard probes (pure local SQLite, per-probe isolation)."""
    now_ts = float(now if now is not None else time.time())

    def _wallet_negative() -> dict[str, Any] | None:
        with store._lock:
            rows = store._connect().execute(
                "SELECT balance FROM world_wallet WHERE balance < 0 ORDER BY id ASC LIMIT 5"
            ).fetchall()
        if not rows:
            return None
        balances = [int(r[0]) for r in rows]
        b0 = balances[0]
        return {
            "fingerprint": "world_wallet_negative",
            "severity": "bug",
            "category": "world",
            "title": f"世界小钱包余额出现负值（当前 balance={b0} 星贝）",
            "diagnosis": f"world_wallet 表检测到 {len(rows)} 行负余额，当前首行 balance={b0} 星贝（异常余额示例：{balances}）。小钱包账本物理上不应出现负余额，说明可能存在绕过扣款校验或并发写旁路。",
            "suggested_action": {
                "type": "admin_check",
                "key": "world_wallet.balance",
                "recommended_value": "核对近期扣款流水并使用 world_wallet_adjust 提案修正至非负余额",
                "reason": "负余额会破坏零花钱账本不变量并影响后续消费/回滚判定",
            },
        }

    def _ledger_mismatch() -> dict[str, Any] | None:
        with store._lock:
            conn = store._connect()
            wrow = conn.execute("SELECT balance FROM world_wallet WHERE id=1").fetchone()
            lrow = conn.execute(
                "SELECT id, delta, kind, balance_after FROM world_ledger ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if wrow is None or lrow is None:
            return None
        balance = int(wrow[0] or 0)
        balance_after = int(lrow[3] or 0)
        if balance == balance_after:
            return None
        diff = balance - balance_after
        return {
            "fingerprint": "world_ledger_mismatch",
            "severity": "warn",
            "category": "world",
            "title": f"小钱包余额与末笔账本不一致（差 {diff:+d} 星贝）",
            "diagnosis": f"world_wallet.balance={balance} 星贝，但 world_ledger 最新一笔（id={lrow[0]}, kind={lrow[2]}, delta={lrow[1]}, balance_after）balance_after={balance_after} 星贝，差额 delta={diff:+d} 星贝，疑似存在未记账的资金写入旁路。",
            "suggested_action": {
                "type": "admin_check",
                "key": "world_ledger.balance_after",
                "recommended_value": "排查绕过 adjust_wallet/add_ledger_entry_conn 的直接 SQL 改余额路径",
                "reason": "账实不一致会导致回滚与资金审计失去可靠基准",
            },
        }

    def _travel_overdue() -> dict[str, Any] | None:
        with store._lock:
            row = store._connect().execute(
                "SELECT in_transit_until, layer, location_id, transit_from_name FROM world_state WHERE id=1 AND in_transit_until > 0 LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        until_ts = float(row[0] or 0.0)
        overdue_sec = now_ts - until_ts
        if not (until_ts > 0 and overdue_sec > 1800.0):
            return None
        return {
            "fingerprint": "world_travel_overdue",
            "severity": "warn",
            "category": "world",
            "title": f"旅途倒计时已超期 {int(overdue_sec // 60)} 分钟仍未落点",
            "diagnosis": f"world_state.in_transit_until={until_ts:.0f}（出发地 {row[3] or '未知'}，当前 layer={row[1]} / location_id={row[2]}），距截止时间 now-in_transit_until 已超过 {overdue_sec:.0f} 秒（阈值 1800 秒），世界位置仍未推进。",
            "suggested_action": {
                "type": "admin_check",
                "key": "world_state.in_transit_until",
                "recommended_value": "检查世界 tick / 位置结算推进任务是否停滞并触发一次旅途结算",
                "reason": "旅途落点推进卡滞会使角色长时间停留在移动中状态",
            },
        }

    def _plot_invalid_stage() -> dict[str, Any] | None:
        with store._lock:
            row = store._connect().execute(
                "SELECT plot_index, stage FROM world_plots WHERE stage NOT IN ('empty','seed','sprout','grow','ripe') LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return {
            "fingerprint": "world_plot_invalid_stage",
            "severity": "warn",
            "category": "world",
            "title": f"菜畦 #{row[0]} 阶段值非法（stage={row[1]!r}）",
            "diagnosis": f"world_plots 中 plot_index={row[0]} 的 stage='{row[1]}' 不在合法枚举 ('empty','seed','sprout','grow','ripe') 内，可能导致成熟判定、浇水与收获状态机异常。",
            "suggested_action": {
                "type": "admin_check",
                "key": "world_plots.stage",
                "recommended_value": "核对该菜畦种植/收获写入路径并将 stage 修正回合法枚举值",
                "reason": "非法阶段枚举会破坏菜畦生命周期状态机推进",
            },
        }

    def _sold_or_used_still_active() -> dict[str, Any] | None:
        with store._lock:
            rows = store._connect().execute(
                "SELECT i.item_id, i.display_name, i.status, c.consumed_action FROM event_consumption c "
                "JOIN items_state i ON i.event_id = c.event_id "
                "WHERE c.consumed_action IN ('sold','used_up') AND i.status IN ('unseen','seen','stale') LIMIT 5"
            ).fetchall()
        if not rows:
            return None
        samples = [f"{r[0]}({r[1]},status={r[2]},action={r[3]})" for r in rows]
        return {
            "fingerprint": "world_sold_or_used_still_active",
            "severity": "warn",
            "category": "world",
            "title": f"已售出/已用尽的物品仍处于活跃状态（示例 {len(rows)} 件）",
            "diagnosis": f"检测到 event_consumption.consumed_action IN ('sold','used_up') 但 items_state.status 仍为 unseen/seen/stale 的活跃物品，示例：{'; '.join(samples)}（consumed_action={rows[0][3]}，status={rows[0][2]}）。",
            "suggested_action": {
                "type": "admin_check",
                "key": "event_consumption.consumed_action",
                "recommended_value": "核对出售/用尽路径对 items_state.status 与 event_consumption 的事务同步更新",
                "reason": "已售出或用尽物品仍活跃会导致重复出售、重复食用或背包幻影物品",
            },
        }

    def _outdoor_after_curfew() -> dict[str, Any] | None:
        local_hour = datetime.fromtimestamp(now_ts).hour
        if not (0 <= local_hour < 5):
            return None
        with store._lock:
            row = store._connect().execute(
                "SELECT layer, location_id, location_name FROM world_state WHERE id=1 LIMIT 1"
            ).fetchone()
        if row is None or str(row[0] or "home") == "home":
            return None
        return {
            "fingerprint": "world_outdoor_after_curfew",
            "severity": "info",
            "category": "world",
            "title": f"深夜 {local_hour:02d} 时仍未回阁楼（layer={row[0]}）",
            "diagnosis": f"当前本地小时为 {local_hour}（处于 0~5 点深夜门禁时段），但 world_state.layer='{row[0]}'、location_id='{row[1]}'（{row[2]}），星澜仍在户外/外部世界未回阁楼休息。",
            "suggested_action": {
                "type": "admin_check",
                "key": "world_state.layer",
                "recommended_value": "观察夜间作息提醒与回家/睡觉联动是否触发（仅提示，非强制故障）",
                "reason": "深夜在外属于作息提示信号，供管理员关注角色作息规律",
            },
        }

    anomalies: list[dict[str, Any]] = []
    for probe_fn in (
        _wallet_negative,
        _ledger_mismatch,
        _travel_overdue,
        _plot_invalid_stage,
        _sold_or_used_still_active,
        _outdoor_after_curfew,
    ):
        try:
            item = probe_fn()
            if isinstance(item, dict):
                anomalies.append(item)
        except Exception:
            continue
    return anomalies


def _collect_world_telemetry_section(store: MemoryFieldStore, now_ts: float) -> dict[str, Any]:
    section: dict[str, Any] = {
        "layer": "home",
        "location_id": "home:room",
        "wallet_balance": 0,
        "ripe_plots": 0,
        "active_events": 0,
    }
    for key, sql, params in (
        ("state", "SELECT layer, location_id FROM world_state WHERE id=1 LIMIT 1", ()),
        ("wallet", "SELECT balance FROM world_wallet WHERE id=1 LIMIT 1", ()),
        ("ripe", "SELECT COUNT(*) FROM world_plots WHERE stage='ripe'", ()),
        (
            "events",
            "SELECT COUNT(*) FROM (SELECT 1 FROM world_events WHERE status IN ('open','active') "
            "AND (COALESCE(expires_at, 0) <= 0 OR expires_at >= ?) LIMIT 1000)",
            (now_ts,),
        ),
    ):
        try:
            with store._lock:
                row = store._connect().execute(sql, params).fetchone()
            if row is None:
                continue
            if key == "state":
                section["layer"] = str(row[0] or "home")
                section["location_id"] = str(row[1] or "home:room")
            elif key == "wallet":
                section["wallet_balance"] = int(row[0] or 0)
            elif key == "ripe":
                section["ripe_plots"] = int(row[0] or 0)
            elif key == "events":
                section["active_events"] = int(row[0] or 0)
        except Exception:
            continue
    return section


def collect_telemetry_snapshot(
    store: MemoryFieldStore,
    config: Any,
    *,
    extractor_health: ExtractorHealth | None = None,
    breaker_status: dict[str, Any] | None = None,
    protocol_status: dict[str, Any] | None = None,
    log_path: Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Zero-token deterministic telemetry probe over the last 24h."""
    now_ts = float(now if now is not None else time.time())
    since_24h = now_ts - 86400.0

    inject_stats = store.get_inject_telemetry_24h(now=now_ts)
    snap = store.get_committed_snapshot()

    # 1. Affect episodes & CAS audit stats over 24h
    dir_counts: dict[str, int] = Counter()
    eval_total_24h = 0
    kept_silent_24h = 0
    cas_rejected_24h = 0
    with store._lock:
        conn = store._connect()
        ep_rows = conn.execute(
            "SELECT salient_concerns_json FROM affect_episodes WHERE ts >= ?",
            (since_24h,),
        ).fetchall()
        for r in ep_rows:
            for c in json.loads(r["salient_concerns_json"] or "[]"):
                d = str((c or {}).get("direction") or "")
                if d:
                    dir_counts[d] += 1

        au_rows = conn.execute(
            "SELECT accepted, payload_json FROM affect_audit WHERE ts >= ?",
            (since_24h,),
        ).fetchall()
        audit_total_24h = len(au_rows)
        eval_total_24h = max(audit_total_24h, len(ep_rows))
        for r in au_rows:
            if int(r["accepted"] or 0) == 0:
                cas_rejected_24h += 1
            try:
                pl = json.loads(r["payload_json"] or "{}")
                if pl.get("kept_silent"):
                    kept_silent_24h += 1
            except Exception:
                pass

    # 1b. Deterministic SQL probes for provenance, component stacks, physiology effects & auras (read-only)
    with store._lock:
        conn = store._connect()
        neg_prov_cnt = int(
            conn.execute("SELECT COUNT(*) FROM item_provenance WHERE qty_remaining < -0.0001").fetchone()[0]
        )
        neg_prov_samples = [
            f"{r[0]}(rem={r[1]})"
            for r in conn.execute(
                "SELECT stack_uid, qty_remaining FROM item_provenance WHERE qty_remaining < -0.0001 ORDER BY prov_id DESC LIMIT 5"
            ).fetchall()
        ]
        orphan_prov_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM item_provenance p LEFT JOIN items_state i ON i.item_id = p.stack_uid "
                "WHERE i.item_id IS NULL"
            ).fetchone()[0]
        )
        orphan_prov_samples = [
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT p.stack_uid FROM item_provenance p LEFT JOIN items_state i ON i.item_id = p.stack_uid "
                "WHERE i.item_id IS NULL ORDER BY p.stack_uid LIMIT 5"
            ).fetchall()
        ]
        unmat_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM items_state WHERE status NOT IN ('consumed','archived','trashed') "
                "AND (stack_json IS NULL OR TRIM(stack_json) = '')"
            ).fetchone()[0]
        )
        unmat_samples = [
            f"{r[0]}({r[1]})"
            for r in conn.execute(
                "SELECT item_id, display_name FROM items_state WHERE status NOT IN ('consumed','archived','trashed') "
                "AND (stack_json IS NULL OR TRIM(stack_json) = '') ORDER BY updated_at DESC LIMIT 5"
            ).fetchall()
        ]
        comp_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN status NOT IN ('consumed','archived','trashed') THEN 1 ELSE 0 END) AS active_items,
                SUM(CASE WHEN status NOT IN ('consumed','archived','trashed')
                          AND stack_json IS NOT NULL AND TRIM(stack_json) != '' THEN 1 ELSE 0 END) AS materialized_stacks,
                SUM(CASE WHEN item_key LIKE 'ihh:custom_%' OR item_id LIKE 'ihh:custom_%' THEN 1 ELSE 0 END) AS custom_datapack_items
            FROM items_state
            """
        ).fetchone()
        prov_stat_row = conn.execute(
            "SELECT COUNT(*) AS batch_rows, COUNT(DISTINCT stack_uid) AS distinct_stacks FROM item_provenance"
        ).fetchone()
        prows = conn.execute(
            "SELECT * FROM items_state WHERE placed_slot IS NOT NULL AND placed_slot != '' "
            "AND status NOT IN ('trashed','consumed','archived')"
        ).fetchall()
        prow_phys = conn.execute(
            "SELECT substance_load_json, gut_depot_json, active_effects_json FROM state_physiology WHERE id=1"
        ).fetchone()

    def _loads_json(raw: Any, default: Any) -> Any:
        try:
            return json.loads(raw) if raw else default
        except Exception:
            return default

    loads_raw = _loads_json(prow_phys["substance_load_json"] if prow_phys else "{}", {})
    depot_raw = _loads_json(prow_phys["gut_depot_json"] if prow_phys else "{}", {})
    effs_raw = _loads_json(prow_phys["active_effects_json"] if prow_phys else "[]", [])
    loads_dict: dict[str, Any] = dict(loads_raw) if isinstance(loads_raw, dict) else {}
    depot_dict: dict[str, Any] = dict(depot_raw) if isinstance(depot_raw, dict) else {}
    effs_list: list[dict[str, Any]] = [e for e in effs_raw if isinstance(e, dict)] if isinstance(effs_raw, list) else []

    # Expected furniture aura effect_ids from currently placed furniture (same rules as item_bridge._reconcile_auras_conn)
    valid_aura_eids: set[str] = set()
    aura_eval_ok = False
    bridge = None
    recipes_pack_size: int | None = None
    try:
        bridge = store.component_bridge()
    except Exception:
        bridge = None
    if bridge is not None:
        try:
            from .item_bridge import AURA_OFF_LOCATIONS, _safe_slug
            from .item_equip import compute_active_auras

            sources: list[Any] = []
            for r in prows:
                loc = str(r["location"] or "shelf")
                if loc in AURA_OFF_LOCATIONS:
                    continue
                st = bridge.stack_from_row(r)
                sources.append((st, str(r["placed_slot"]), loc, str(r["status"] or "placed")))
            aura_map = compute_active_auras(sources, registry=bridge.get_registry())
            for s in aura_map.values():
                eid_new = str(s.get("effect_id") or "")
                if not eid_new:
                    continue
                if eid_new.startswith("aura_") or eid_new in {"wardrobe_warmth", "curio_adornment"}:
                    valid_aura_eids.add(eid_new)
                else:
                    valid_aura_eids.add(f"aura_{_safe_slug(eid_new, 24)}")
            aura_eval_ok = True
        except Exception:
            aura_eval_ok = False
        try:
            recipes_pack_size = int(len(bridge.get_recipe_book()))
        except Exception:
            recipes_pack_size = None

    active_cooldowns: dict[str, float] = {}
    try:
        cd_raw = json.loads(store.get_runtime_meta("provider_cooldowns_json", "{}") or "{}")
    except Exception:
        cd_raw = {}
    if isinstance(cd_raw, dict):
        for pid, ent in cd_raw.items():
            if not isinstance(ent, dict):
                continue
            try:
                until_v = float(ent.get("cooldown_until") if ent.get("cooldown_until") is not None else ent.get("until") or 0.0)
            except Exception:
                continue
            if math.isfinite(until_v) and until_v > now_ts:
                active_cooldowns[str(pid)] = round(until_v - now_ts, 1)

    total_dirs = sum(dir_counts.values())
    neg_dirs = dir_counts.get("guard", 0) + dir_counts.get("withdraw", 0) + dir_counts.get("irritated", 0)
    pos_dirs = dir_counts.get("approach", 0) + dir_counts.get("care", 0)
    neg_ratio = round(neg_dirs / total_dirs, 4) if total_dirs else 0.0
    pos_ratio = round(pos_dirs / total_dirs, 4) if total_dirs else 0.0
    cas_reject_rate = round(cas_rejected_24h / audit_total_24h, 4) if audit_total_24h else 0.0

    # 2. Long-strained relationships (> 48h)
    strained_peers: list[dict[str, Any]] = []
    all_rels = store.get_all_relations()
    for aid, info in all_rels.items():
        if info.get("关系弧") == "strained":
            strained_peers.append(
                {
                    "actor_id": aid,
                    "name": info.get("称呼"),
                    "stage": info.get("阶段"),
                    "reason": info.get("关系弧说明") or "",
                }
            )

    # 3. Config sanity / dead-condition warnings
    config_warnings: list[dict[str, str]] = []
    if cfg_bool(config, "autonomous_enabled", False) and not str(cfg_get(config, "admin_umo", "") or "").strip():
        config_warnings.append(
            {
                "fingerprint": "config_auto_enabled_missing_admin_umo",
                "title": "开启了自主环但未配置 admin_umo",
                "detail": "autonomous_enabled=true 但 admin_umo 为空，导致隔离自主回合无法唤醒。",
            }
        )
    if (
        cfg_bool(config, "visual_interaction_enabled", True)
        and str(cfg_get(config, "visual_group_policy", "directed_only") or "directed_only") == "directed_only"
        and not (cfg_get(config, "bot_names", []) or [])
    ):
        config_warnings.append(
            {
                "fingerprint": "config_directed_only_empty_bot_names",
                "title": "群聊视觉触发限制 directed_only 但 bot_names 为空",
                "detail": "群内若未显式 @ 机器人，带呼唤词的投喂/图片将无法命中视觉判定。",
            }
        )

    # 4. Log errors & warnings tail
    err_lines = tail_inner_habitat_logs(log_path, keyword="InnerHabitat", level="ERROR", limit=15)
    warn_lines = tail_inner_habitat_logs(log_path, keyword="InnerHabitat", level="WARNING", limit=15)

    # 5. Deterministic anomaly flags
    anomalies: list[dict[str, Any]] = []
    if inject_stats["inject_total_24h"] >= 8 and inject_stats["trim_rate"] >= 0.25:
        anomalies.append(
            {
                "fingerprint": "projector_trim_rate_high",
                "severity": "warn",
                "category": "projector",
                "title": f"近24h内景注入截断率偏高 ({int(inject_stats['trim_rate']*100)}%)",
                "diagnosis": (
                    f"过去24小时共注入 {inject_stats['inject_total_24h']} 轮，其中 {inject_stats['inject_trimmed_24h']} 轮触发了 trim 截断，"
                    f"平均长度 {inject_stats['avg_inject_chars']} 字，可能导致小屋/身体体感行被裁掉。"
                ),
                "suggested_action": {
                    "type": "config_tune",
                    "key": "max_inject_chars",
                    "recommended_value": max(680, cfg_int(config, "max_inject_chars", 680) + 120),
                    "reason": "适当放宽单轮注入字符上限以保留空间体感",
                },
            }
        )
    if inject_stats["inject_hard_cut_24h"] > 0:
        anomalies.append(
            {
                "fingerprint": "projector_hard_cut_detected",
                "severity": "warn",
                "category": "projector",
                "title": f"出现核心体感被省略号硬截断 ({inject_stats['inject_hard_cut_24h']} 次)",
                "diagnosis": "连 core 级行也超出 max_inject_chars 预算被强行尾部截断，可能割裂关系分寸提示。",
                "suggested_action": {
                    "type": "config_tune",
                    "key": "max_inject_chars",
                    "recommended_value": max(720, cfg_int(config, "max_inject_chars", 680) + 120),
                    "reason": "避免 core 级认知边界与关系引导被尾部截断",
                },
            }
        )
    if total_dirs >= 15 and neg_ratio >= 0.55:
        anomalies.append(
            {
                "fingerprint": "affect_negative_ratio_high",
                "severity": "warn",
                "category": "affect",
                "title": f"近24h负向情感占比偏高 ({int(neg_ratio*100)}%)",
                "diagnosis": f"过去24h共采集 {total_dirs} 个显著关切，其中负向占 {neg_dirs} 次（{dict(dir_counts)}），请抽查是否仍有误判。",
                "suggested_action": {
                    "type": "admin_check",
                    "key": "affect_episodes",
                    "recommended_value": "抽查近期评估摘要并检查群会话黑名单",
                    "reason": "防止高噪群聊拉偏全局心境",
                },
            }
        )
    if audit_total_24h >= 10 and cas_reject_rate >= 0.25:
        anomalies.append(
            {
                "fingerprint": "affect_cas_reject_rate_high",
                "severity": "warn",
                "category": "extractor",
                "title": f"CAS并发提交过期丢弃率过高 ({int(cas_reject_rate*100)}%)",
                "diagnosis": f"24h共 {audit_total_24h} 轮评估中 {cas_rejected_24h} 轮因耗时或乱序被丢弃，可能辅助评估模型响应过慢。",
                "suggested_action": {
                    "type": "config_tune",
                    "key": "extractor_provider_id",
                    "recommended_value": "切换至更低延迟的轻量模型",
                    "reason": "缩短单轮萃取耗时降低 CAS 过期率",
                },
            }
        )
    if breaker_status and breaker_status.get("open"):
        anomalies.append(
            {
                "fingerprint": "extractor_breaker_open",
                "severity": "bug",
                "category": "extractor",
                "title": "情绪评估熔断器处于开启状态",
                "diagnosis": f"连续失败 {breaker_status.get('consecutive_failures')} 次触发熔断：{breaker_status.get('last_error', '')}",
                "suggested_action": {
                    "type": "admin_check",
                    "key": "extractor_provider_id",
                    "recommended_value": "核对模型可用性与额度",
                    "reason": "熔断期间情绪与关系评估暂停更新",
                },
            }
        )
    if err_lines:
        anomalies.append(
            {
                "fingerprint": "runtime_error_log_recent",
                "severity": "bug",
                "category": "runtime_error",
                "title": f"运行日志近期出现 {len(err_lines)} 条 InnerHabitat ERROR",
                "diagnosis": err_lines[-1][:180],
                "suggested_action": {
                    "type": "code_fix",
                    "key": "astrbot.log",
                    "recommended_value": "让 GM 检索日志并导出诊断简报给开发者",
                    "reason": "日志出现异常报错堆栈",
                },
            }
        )
    for cw in config_warnings:
        anomalies.append(
            {
                "fingerprint": cw["fingerprint"],
                "severity": "info",
                "category": "config",
                "title": cw["title"],
                "diagnosis": cw["detail"],
                "suggested_action": {
                    "type": "config_tune",
                    "key": cw["fingerprint"],
                    "recommended_value": "按提示补全插件配置",
                    "reason": "消除静默配置冲突",
                },
            }
        )

    # 5b. New v0.25 zero-token hard-invariant probes (deterministic SQL/Python, no LLM guessing)
    if neg_prov_cnt > 0:
        anomalies.append(
            {
                "fingerprint": "item_provenance_negative_remaining",
                "severity": "bug",
                "category": "runtime_error",
                "title": f"溯源批次剩余数量出现负值 ({neg_prov_cnt} 行)",
                "diagnosis": (
                    f"item_provenance 中有 {neg_prov_cnt} 行 qty_remaining < 0，违反 FIFO 消耗批次数量硬不变量。"
                    f"示例 stack_uid：{', '.join(neg_prov_samples[:5])}。"
                ),
                "suggested_action": {
                    "type": "code_fix",
                    "key": "item_provenance.qty_remaining",
                    "recommended_value": "排查超扣路径并将负值批次钳制回 0",
                    "reason": "负剩余批次会导致来源统计与赠礼心意结算失真",
                },
            }
        )

    if orphan_prov_cnt > 0:
        anomalies.append(
            {
                "fingerprint": "item_provenance_orphan_batches",
                "severity": "warn",
                "category": "runtime_error",
                "title": f"溯源批次存在无对应物品的孤儿行 ({orphan_prov_cnt} 行)",
                "diagnosis": (
                    f"item_provenance 中有 {orphan_prov_cnt} 行的 stack_uid 在 items_state 中完全找不到对应 item_id"
                    f"（垃圾桶内物品仍保留在 items_state 中，不计孤儿）。示例 uid：{', '.join(orphan_prov_samples[:5])}。"
                ),
                "suggested_action": {
                    "type": "code_fix",
                    "key": "item_provenance.stack_uid",
                    "recommended_value": "核查物品物理删除/合并路径是否同步清理或转移溯源批次",
                    "reason": "孤儿溯源批次无法再关联到真实堆叠，造成来源追踪悬空",
                },
            }
        )

    if unmat_cnt > 0:
        anomalies.append(
            {
                "fingerprint": "item_stack_json_unmaterialized",
                "severity": "warn",
                "category": "runtime_error",
                "title": f"存活物品存在未物化组件堆叠 ({unmat_cnt} 件)",
                "diagnosis": (
                    f"共 {unmat_cnt} 件存活物品（非 consumed/archived/trashed）的 stack_json 为空或 NULL，"
                    "说明存在绕过组件桥接回填的写入旁路。示例："
                    + ", ".join(unmat_samples[:5])
                    + "。"
                ),
                "suggested_action": {
                    "type": "code_fix",
                    "key": "items_state.stack_json",
                    "recommended_value": "补齐所有 items_state 写入入口的 stack_json/stack_hash 物化并运行回填",
                    "reason": "未物化堆叠会回退到易漂移的动态默认组件，违背组件数据包 SSOT",
                },
            }
        )

    expired_eff_ids: list[str] = []
    residual_aura_ids: list[str] = []
    aura_effect_count = 0
    for ef in effs_list:
        eid = str(ef.get("effect_id") or "unknown")
        is_aura_eid = eid.startswith("aura_") or eid in {"wardrobe_warmth", "curio_adornment"}
        if is_aura_eid:
            aura_effect_count += 1
        exp_raw = ef.get("expires_at") if ef.get("expires_at") is not None else ef.get("ends_at")
        try:
            exp_ts = float(exp_raw or 0.0)
        except Exception:
            exp_ts = 0.0
        if exp_ts > 0 and exp_ts < now_ts - 120.0:
            expired_eff_ids.append(eid)
            continue
        if exp_ts > now_ts and is_aura_eid and aura_eval_ok and eid.startswith("aura_") and eid not in valid_aura_eids:
            residual_aura_ids.append(eid)

    if len(expired_eff_ids) >= 3 or residual_aura_ids:
        sample_eids = list(dict.fromkeys(expired_eff_ids + residual_aura_ids))[:4]
        parts: list[str] = []
        if expired_eff_ids:
            parts.append(f"已过期超 2 分钟仍未清理的效果 {len(expired_eff_ids)} 个（阈值 >=3）")
        if residual_aura_ids:
            parts.append(f"来源家具已不再处于有效摆放状态的光环效果 {len(residual_aura_ids)} 个")
        anomalies.append(
            {
                "fingerprint": "aura_or_status_effect_residue",
                "severity": "warn",
                "category": "extractor",
                "title": f"存在未清理的过期状态效果/残留光环 ({len(expired_eff_ids)}过期/{len(residual_aura_ids)}残光)",
                "diagnosis": (
                    "state_physiology.active_effects_json 异常：" + "；".join(parts)
                    + f"。示例 effect_id：{', '.join(sample_eids[:4])}。"
                ),
                "suggested_action": {
                    "type": "code_fix",
                    "key": "state_physiology.active_effects_json",
                    "recommended_value": "检查代谢清理链路或手动触发一次 reconcile_auras",
                    "reason": "过期效果与撤摆家具残留光环会继续投射体感提示，造成状态与实物不一致",
                },
            }
        )

    pharma_bad_items: list[str] = []
    for ch_name, ch_map in (("substance_load", loads_dict), ("gut_depot", depot_dict)):
        for k, v in ch_map.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                pharma_bad_items.append(f"{ch_name}.{k}={str(v)[:30]}(非数值)")
                continue
            fv = float(v)
            if not math.isfinite(fv) or fv < -0.01:
                pharma_bad_items.append(f"{ch_name}.{k}={v!r}"[:60])
    if pharma_bad_items:
        anomalies.append(
            {
                "fingerprint": "pharma_load_abnormal_value",
                "severity": "warn",
                "category": "extractor",
                "title": f"药理浓度或胃肠残留出现非法数值 ({len(pharma_bad_items)} 项)",
                "diagnosis": (
                    f"substance_load / gut_depot 中出现 NaN/Infinity 或显著负值（<-0.01）的通道值，共 {len(pharma_bad_items)} 项。"
                    f"示例：{', '.join(pharma_bad_items[:5])}。"
                ),
                "suggested_action": {
                    "type": "code_fix",
                    "key": "substance_load_json/gut_depot_json",
                    "recommended_value": "定位产生负值/NaN 的代谢或药理写入并做非负与有限数校验",
                    "reason": "非有限或异常负向药理浓度会污染后续药效评估与体感行",
                },
            }
        )

    dom_dir = str(getattr(snap, "dominant_direction", "") or "")
    dom_strength_val = float(getattr(snap, "dominant_strength", 0.0) or 0.0)
    dom_since_val = float(getattr(snap, "dominant_since", 0.0) or 0.0)
    dom_age_h = max(0.0, (now_ts - dom_since_val) / 3600.0) if dom_since_val > 0 else 0.0
    dom_dir_cnt = int(dir_counts.get(dom_dir, 0)) if dom_dir else 0
    dom_dir_ratio = (dom_dir_cnt / total_dirs) if total_dirs else 0.0
    if (
        dom_dir
        and dom_strength_val >= 0.35
        and dom_age_h >= 72.0
        and total_dirs >= 10
        and (dom_dir_cnt == 0 or dom_dir_ratio < 0.05)
    ):
        anomalies.append(
            {
                "fingerprint": "mood_dominant_direction_stuck",
                "severity": "info",
                "category": "affect",
                "title": f"表层主导方向 {dom_dir} 持续 {dom_age_h:.0f}h 未切换且近24h新刺激已脱钩",
                "diagnosis": (
                    f"dominant_direction={dom_dir} 强度 {dom_strength_val:.2f} 已维持约 {dom_age_h:.1f} 小时，"
                    f"但近 24h 共 {total_dirs} 个关切方向中该方向仅出现 {dom_dir_cnt} 次（{dom_dir_ratio*100:.1f}%），"
                    "提示表层主导方向滞回可能卡在旧方向上，与当前情绪刺激脱节。"
                ),
                "suggested_action": {
                    "type": "admin_check",
                    "key": "dominant_direction",
                    "recommended_value": "抽查 _update_dominant_mood 滞回阈值与 dominant_since 刷新逻辑",
                    "reason": "仅在新刺激方向占比>=10且旧主导强度>=0.35超72h无呼应时提示，供管理员确认",
                },
            }
        )

    anomalies.extend(collect_world_hard_probes(store, now=now_ts))

    health_level = "healthy"
    if any(a["severity"] == "bug" for a in anomalies):
        health_level = "degraded"
    elif anomalies:
        health_level = "attention"

    tele_result: dict[str, Any] = {
        "ts": int(now_ts),
        "ts_str": datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
        "health_level": health_level,
        "inject": inject_stats,
        "components": {
            "active_items": int((comp_row["active_items"] if comp_row else 0) or 0),
            "materialized_stacks": int((comp_row["materialized_stacks"] if comp_row else 0) or 0),
            "provenance_batch_rows": int((prov_stat_row["batch_rows"] if prov_stat_row else 0) or 0),
            "provenance_distinct_stacks": int((prov_stat_row["distinct_stacks"] if prov_stat_row else 0) or 0),
            "custom_datapack_items": int((comp_row["custom_datapack_items"] if comp_row else 0) or 0),
            "recipes_pack_size": recipes_pack_size,
        },
        "pharma": {
            "active_effect_count": len(effs_list),
            "aura_effect_count": aura_effect_count,
            "plasma_loads": loads_dict,
            "gut_depot": depot_dict,
        },
        "mood_layers": {
            "dominant_direction": dom_dir,
            "dominant_strength": round(dom_strength_val, 4),
            "dominant_age_hours": round(dom_age_h, 2),
            "baseline_mood": dict(getattr(snap, "baseline_mood", {}) or {}),
            "overload_active": bool(getattr(snap, "overload_active", False)),
        },
        "cooldowns": {
            "active_cooldowns": active_cooldowns,
            "count": len(active_cooldowns),
        },
        "affect_24h": {
            "eval_total": eval_total_24h,
            "kept_silent": kept_silent_24h,
            "audit_total": audit_total_24h,
            "cas_rejected": cas_rejected_24h,
            "cas_reject_rate": cas_reject_rate,
            "direction_counts": dict(dir_counts),
            "neg_ratio": neg_ratio,
            "pos_ratio": pos_ratio,
            "allostatic_load": round(float(snap.allostatic_load or 0.0), 4),
            "negative_streak_turns": int(snap.negative_streak_turns or 0),
        },
        "relations": {
            "total": len(all_rels),
            "strained": strained_peers,
        },
        "extractor": {
            "available": bool(extractor_health.available) if extractor_health else False,
            "provider_id": extractor_health.provider_id if extractor_health else "",
            "breaker_open": bool(breaker_status.get("open")) if breaker_status else False,
        },
        "protocol": protocol_status or {},
        "logs": {
            "error_count": len(err_lines),
            "warning_count": len(warn_lines),
            "recent_errors": err_lines[-5:],
            "recent_warnings": warn_lines[-5:],
        },
        "blacklist_count": len(normalize_blacklist_entries(cfg_get(config, "session_blacklist", []))),
        "anomalies": anomalies,
    }
    world_section = dict(tele_result.get("world") or {})
    world_section.update(_collect_world_telemetry_section(store, now_ts))
    tele_result["world"] = world_section
    return tele_result


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    txt = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.S)
    if m:
        txt = m.group(1)
    else:
        s = txt.find("{")
        e = txt.rfind("}")
        if s != -1 and e > s:
            txt = txt[s : e + 1]
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def write_gm_observation_markdown(
    store: MemoryFieldStore,
    output_path: Path,
    *,
    now: float | None = None,
) -> Path:
    """
    Write human-readable GM running observation journal strictly inside plugin_data/
    (NEVER inside agent workspace D:\\XingLan_Space to preserve theater isolation).
    """
    now_ts = float(now if now is not None else time.time())
    obs_list, obs_total = store.list_gm_observations(limit=10, offset=0)
    issues, iss_total = store.list_gm_issues(status="active", limit=20, offset=0)

    lines = [
        "# InnerHabitat GM 运行观察日志（仅管理员/开发者可见）",
        "",
        f"> 生成时间：{datetime.fromtimestamp(now_ts).strftime('%Y-%m-%d %H:%M:%S')} | 累计观察记录：{obs_total} 条 | 活跃提案/隐患：{iss_total} 条",
        "> 说明：本文件存放于 `plugin_data`，与星澜自主工作区完全物理隔离。",
        "",
        "## 一、活跃 Issue 提案箱",
        "",
    ]
    if not issues:
        lines.append("- 当前无未处理的异常或优化提案。")
    else:
        for iss in issues:
            lines.append(
                f"- **[{iss['severity'].upper()}] `{iss['issue_id']}` {iss['title']}** "
                f"(category=`{iss['category']}`, 命中 {iss['occurrences']} 次, status=`{iss['status']}`)"
            )
            lines.append(f"  - 诊断：{iss['diagnosis']}")
            sa = iss.get("suggested_action") or {}
            if sa:
                lines.append(f"  - 建议：`{sa.get('type', '')}` · {sa.get('key', '')} -> {sa.get('recommended_value', '')}（{sa.get('reason', '')}）")
    lines.extend(["", "## 二、近期巡检与观察日志", ""])
    if not obs_list:
        lines.append("- 暂无巡检观察记录。")
    else:
        for ob in obs_list:
            dt_s = datetime.fromtimestamp(ob["ts"]).strftime("%Y-%m-%d %H:%M:%S")
            lines.append(
                f"### [{dt_s}] `{ob['obs_id']}` · 触发={ob['trigger_kind']} · 健康={ob['health_level']} · LLM归纳={'是' if ob['llm_analyzed'] else '纯确定性'}"
            )
            lines.append(ob["summary_md"] or "（无摘要）")
            if ob["highlights"]:
                for hl in ob["highlights"]:
                    lines.append(f"- {hl}")
            lines.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def export_issue_developer_brief(
    store: MemoryFieldStore,
    issue_id: str,
    *,
    config: Any = None,
    log_path: Path | None = None,
    version: str = "0.16.0",
) -> str:
    iss = store.get_gm_issue(issue_id)
    if iss is None:
        return f"未找到 Issue: {issue_id}"
    tele = collect_telemetry_snapshot(store, config, log_path=log_path)
    err_tail = tail_inner_habitat_logs(log_path, keyword="InnerHabitat", level="ALL", limit=15)
    lines = [
        f"### InnerHabitat 开发者诊断简报 · `{iss['issue_id']}`",
        f"- **插件版本**：`v{version}` | **严重级别**：`{iss['severity']}` | **分类**：`{iss['category']}` | **命中次数**：{iss['occurrences']}",
        f"- **指纹**：`{iss['fingerprint']}` | **状态**：`{iss['status']}`",
        f"- **标题**：{iss['title']}",
        f"- **诊断详情**：{iss['diagnosis']}",
        f"- **建议动作**：`{json.dumps(iss.get('suggested_action') or {}, ensure_ascii=False)}`",
        f"- **近24h注入与评估指标**：`{json.dumps(tele['inject'], ensure_ascii=False)}` / `{json.dumps(tele['affect_24h'], ensure_ascii=False)}`",
        "- **最近相关日志摘录**：",
        "```text",
        *(err_tail[-8:] or ["(近期日志无匹配行)"]),
        "```",
    ]
    return "\n".join(lines)


class GMObserver:
    """Phase 1: Zero-token deterministic telemetry + throttled GM reflection & deduplicated Issues."""

    @staticmethod
    async def run_patrol(
        store: MemoryFieldStore,
        config: Any,
        *,
        context: Any = None,
        gm_health: ExtractorHealth | None = None,
        extractor_health: ExtractorHealth | None = None,
        breaker_status: dict[str, Any] | None = None,
        protocol_status: dict[str, Any] | None = None,
        log_path: Path | None = None,
        obs_md_path: Path | None = None,
        trigger_kind: str = "manual",
        force_llm: bool = False,
        now: float | None = None,
        allow_llm_summary: bool | None = None,
        force_llm_min_interval_sec: float = 60.0,
        auto_llm_min_interval_sec: float = 3600.0,
    ) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        tele = collect_telemetry_snapshot(
            store,
            config,
            extractor_health=extractor_health,
            breaker_status=breaker_status,
            protocol_status=protocol_status,
            log_path=log_path,
            now=now_ts,
        )

        # Snapshot pre-existing issues BEFORE upsert: upsert_gm_issue auto-resets resolved -> open
        # (and bumps occurrences / last_seen_at) when an anomaly recurs, so capture resolved_at here.
        pre_issues_snapshot, _ = store.list_gm_issues(status="all", limit=200)
        pre_resolved_by_fp: dict[str, dict[str, Any]] = {}
        for _iss in pre_issues_snapshot:
            if str(_iss.get("status") or "") != "resolved":
                continue
            _res_at = float(_iss.get("resolved_at") or 0.0)
            if _res_at > 0.0 and (now_ts - _res_at) <= 7 * 86400.0:
                _fp = str(_iss.get("fingerprint") or "")
                if _fp:
                    pre_resolved_by_fp[_fp] = _iss

        # Upsert deterministic anomaly tickets first (deduplicated by fingerprint)
        active_fps = {a["fingerprint"] for a in tele["anomalies"]}
        if tele["extractor"].get("available") and "extractor_unavailable_no_error" not in active_fps:
            # Self-heal old cold-boot extractor_unavailable ticket once extractor recovered
            open_list, _ = store.list_gm_issues(status="open", limit=30)
            for old_iss in open_list:
                if old_iss.get("fingerprint") == "extractor_unavailable_no_error":
                    store.update_gm_issue_status(str(old_iss["issue_id"]), "resolved", now=now_ts)

        new_issue_ids: list[str] = []
        for anom in tele["anomalies"]:
            iid, is_new = store.upsert_gm_issue(
                fingerprint=anom["fingerprint"],
                severity=anom["severity"],
                category=anom["category"],
                title=anom["title"],
                diagnosis=anom["diagnosis"],
                evidence={"inject": tele["inject"], "affect_24h": tele["affect_24h"]},
                suggested_action=anom.get("suggested_action"),
                source="auto_patrol",
                now=now_ts,
            )
            if is_new or anom["severity"] == "bug":
                new_issue_ids.append(iid)

        # Decide whether an LLM reflection call is justified (cost-guarded):
        # - force_llm=True (OWNER manual trigger): at most ONE LLM request this patrol,
        #   throttled by force_llm_min_interval_sec (default 60s) against button spam.
        # - force_llm=False (scheduled/hourly patrol): auto LLM summary is OFF by default
        #   (gm_auto_llm_summary=False) -> 0 LLM, local template only. Even when explicitly
        #   enabled, requires high-priority issues (critical/error/warn/bug, NEVER pure info)
        #   AND a changed high-priority issue fingerprint set persisted in runtime_meta.
        high_severities = {"critical", "error", "warn", "bug"}
        high_fps = sorted(
            {
                str(a.get("fingerprint") or "")
                for a in tele["anomalies"]
                if str(a.get("severity") or "").strip().lower() in high_severities and str(a.get("fingerprint") or "")
            }
        )
        fp_digest = (
            hashlib.sha1(json.dumps(high_fps, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
            if high_fps
            else ""
        )
        last_fp = store.get_runtime_meta("gm_last_llm_issue_fingerprint", "") or ""
        last_llm_ts = float(store.get_runtime_meta("last_gm_llm_ts", "0") or 0.0)

        base_llm_ready = bool(
            context is not None
            and gm_health is not None
            and gm_health.available
            and gm_health.provider_id
        )
        should_call_llm = False
        llm_skip_reason = ""
        if not base_llm_ready:
            llm_skip_reason = "llm_provider_unavailable"
        elif force_llm:
            if allow_llm_summary is False:
                llm_skip_reason = "disabled_by_caller"
            elif last_llm_ts > 0 and (now_ts - last_llm_ts) < max(0.0, float(force_llm_min_interval_sec)):
                llm_skip_reason = "force_cooldown"
            else:
                should_call_llm = True
        else:
            auto_allowed = (
                bool(allow_llm_summary)
                if allow_llm_summary is not None
                else cfg_bool(config, "gm_auto_llm_summary", False)
            )
            if not auto_allowed:
                llm_skip_reason = "auto_llm_disabled_by_default"
            elif not high_fps:
                llm_skip_reason = "no_high_priority_issues_only_info_or_none"
            else:
                try:
                    last_analysis_ts = float(store.get_runtime_meta("gm_last_llm_analysis_ts", "0") or 0.0)
                except Exception:
                    last_analysis_ts = 0.0
                fp_changed = fp_digest != last_fp
                # Periodic 12h refresh: even when high-priority fingerprints are unchanged, allow a real
                # GM narrative summary rather than permanent local template fallback.
                periodic_summary_due = (now_ts - last_analysis_ts) >= 12 * 3600.0
                if not (fp_changed or periodic_summary_due):
                    llm_skip_reason = "high_priority_fingerprint_unchanged"
                elif last_llm_ts > 0 and (now_ts - last_llm_ts) < max(0.0, float(auto_llm_min_interval_sec)):
                    llm_skip_reason = "auto_llm_interval_guard"
                else:
                    should_call_llm = True

        summary_md = (
            f"近24h注入 {tele['inject']['inject_total_24h']} 轮（截断率 {int(tele['inject']['trim_rate']*100)}%）、"
            f"评估 {tele['affect_24h']['eval_total']} 轮（CAS丢弃 {tele['affect_24h']['cas_rejected']} 轮）、"
            f"错误日志 {tele['logs']['error_count']} 条；系统状态：{tele['health_level']}。"
        )
        highlights = [a["title"] for a in tele["anomalies"][:3]] or ["近24小时各核心链路运行平稳"]
        health_level = tele["health_level"]
        llm_analyzed = False

        if should_call_llm and context is not None:
            # Record attempt timestamp & fingerprint BEFORE calling so a failing provider
            # or repeated hourly patrol cannot burn LLM calls on identical fingerprints.
            store.set_runtime_meta("last_gm_llm_ts", str(int(now_ts)))
            store.set_runtime_meta("gm_last_llm_analysis_ts", str(int(now_ts)))
            store.set_runtime_meta("gm_last_llm_issue_fingerprint", fp_digest)
            try:
                prompt = (
                    "以下是 InnerHabitat 插件最近 24 小时的确定性运行遥测快照，请进行系统级巡检归纳：\n"
                    + json.dumps(tele, ensure_ascii=False, indent=2)
                )
                resp = await call_llm_with_safe_fallback(
                    context,
                    chat_provider_id=gm_health.provider_id,
                    prompt=prompt,
                    system_prompt=GM_PATROL_SYSTEM_PROMPT,
                    fallback_provider_ids=gm_health.fallback_ids or None,
                    max_provider_attempts=1,
                    forbid_host_default_fallback=True,
                )
                parsed = _extract_json_block(str(getattr(resp, "completion_text", "") or ""))
                if parsed:
                    llm_analyzed = True
                    hl_rank = {"healthy": 0, "attention": 1, "degraded": 2}
                    hl_v = str(parsed.get("health_level") or health_level).strip()
                    if hl_v in hl_rank and hl_rank[hl_v] > hl_rank.get(health_level, 0):
                        health_level = hl_v
                    if str(parsed.get("summary_md") or "").strip():
                        summary_md = str(parsed["summary_md"]).strip()[:800]
                    if isinstance(parsed.get("highlights"), list):
                        highlights = [str(x).strip()[:60] for x in parsed["highlights"] if str(x).strip()][:4]
                    for iss in (parsed.get("issues") or [])[:4]:
                        if not isinstance(iss, dict):
                            continue
                        fp = str(iss.get("fingerprint") or "").strip()
                        ttl = str(iss.get("title") or "").strip()
                        diag = str(iss.get("diagnosis") or "").strip()
                        if not fp or not ttl or not diag:
                            continue
                        iid, is_new = store.upsert_gm_issue(
                            fingerprint=fp,
                            severity=str(iss.get("severity") or "info"),
                            category=str(iss.get("category") or "config"),
                            title=ttl,
                            diagnosis=diag,
                            evidence={"ts": tele["ts_str"]},
                            suggested_action=iss.get("suggested_action") if isinstance(iss.get("suggested_action"), dict) else {},
                            source="auto_patrol",
                            now=now_ts,
                        )
                        if is_new and iid not in new_issue_ids:
                            new_issue_ids.append(iid)
            except Exception:
                pass

        # Issue closure verification (pure local, 0 LLM):
        # - Re-verify resolved issues from last 7d: if fingerprint recurs in current anomalies,
        #   ensure status is open (upsert may already have flipped it) and append audit note to diagnosis.
        # - Only auto-resolve runtime_error_log_recent tickets when ERROR logs have been clean for 24h.
        cur_fps = {str(a.get("fingerprint") or "") for a in tele["anomalies"] if str(a.get("fingerprint") or "")}
        cur_issues_all, _ = store.list_gm_issues(status="all", limit=200)
        cur_by_fp = {str(x.get("fingerprint") or ""): x for x in cur_issues_all}
        now_str = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S")
        reopened_issue_ids: list[str] = []
        reopened_fps: list[str] = []
        for fp in sorted(pre_resolved_by_fp):
            if fp not in cur_fps:
                continue
            iss = cur_by_fp.get(fp)
            if not iss:
                continue
            iid = str(iss["issue_id"])
            prev_res_ts = float(pre_resolved_by_fp[fp].get("resolved_at") or 0.0)
            resolved_time_str = datetime.fromtimestamp(prev_res_ts).strftime("%Y-%m-%d %H:%M:%S")
            note = f"复验未通过：已于 {resolved_time_str} 标记解决，但在 {now_str} 再次命中探针，自动重新打开。"
            old_diag = str(iss.get("diagnosis") or "").strip()
            new_diag = old_diag if note in old_diag else (old_diag + "\n" + note)[-600:]
            with store._lock:
                conn = store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "UPDATE gm_issues SET diagnosis=?, status='open', resolved_at=0.0 WHERE issue_id=?",
                        (new_diag, iid),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            reopened_issue_ids.append(iid)
            reopened_fps.append(fp)

        auto_closed_issue_ids: list[str] = []
        if int(tele["logs"].get("error_count") or 0) == 0:
            for iss in cur_issues_all:
                if str(iss.get("status") or "") != "open":
                    continue
                if str(iss.get("fingerprint") or "") != "runtime_error_log_recent":
                    continue
                if "runtime_error_log_recent" in cur_fps:
                    continue
                if str(iss.get("category") or "") != "runtime_error":
                    continue
                sa = iss.get("suggested_action")
                if not isinstance(sa, dict) or str(sa.get("type") or "") != "code_fix":
                    continue
                iid = str(iss["issue_id"])
                if store.update_gm_issue_status(iid, "resolved", now=now_ts):
                    auto_closed_issue_ids.append(iid)

        if reopened_issue_ids:
            highlights.append(
                f"复验未通过：{len(reopened_issue_ids)} 条已解决 Issue 再次命中探针，已自动重新打开（{', '.join(reopened_fps[:3])}）"
            )
        if auto_closed_issue_ids:
            highlights.append(f"错误日志 24h 已无复发，自动闭环 {len(auto_closed_issue_ids)} 条 issue")
        highlights = highlights[:8]

        obs_id = make_id("obs")
        store.insert_gm_observation(
            obs_id=obs_id,
            ts=now_ts,
            trigger_kind=trigger_kind,
            health_level=health_level,
            llm_analyzed=llm_analyzed,
            metrics=tele,
            summary_md=summary_md,
            highlights=highlights,
            new_issue_ids=new_issue_ids,
        )
        store.set_runtime_meta("last_gm_patrol_ts", str(int(now_ts)))
        if trigger_kind == "daily":
            store.set_runtime_meta("last_gm_daily_date", datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d"))

        if obs_md_path is not None:
            write_gm_observation_markdown(store, obs_md_path, now=now_ts)

        return {
            "obs_id": obs_id,
            "trigger_kind": trigger_kind,
            "health_level": health_level,
            "llm_analyzed": llm_analyzed,
            "summary_md": summary_md,
            "highlights": highlights,
            "new_issue_ids": new_issue_ids,
            "reopened_issue_ids": reopened_issue_ids,
            "auto_closed_issue_ids": auto_closed_issue_ids,
            "metrics": tele,
            "llm_skip_reason": "" if should_call_llm else llm_skip_reason,
            "llm_issue_fingerprint": fp_digest,
        }

from __future__ import annotations

import hashlib
import json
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

    health_level = "healthy"
    if any(a["severity"] == "bug" for a in anomalies):
        health_level = "degraded"
    elif anomalies:
        health_level = "attention"

    return {
        "ts": int(now_ts),
        "ts_str": datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
        "health_level": health_level,
        "inject": inject_stats,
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
            elif fp_digest == last_fp:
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
            "metrics": tele,
            "llm_skip_reason": "" if should_call_llm else llm_skip_reason,
            "llm_issue_fingerprint": fp_digest,
        }

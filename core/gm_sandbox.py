from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from collections import Counter
from datetime import datetime
from typing import Any

from .affect_engine import AffectEngine, DEFAULT_PARAMS
from .memory_field import MemoryFieldStore
from .models import AppraisalResult, CommittedSnapshot, DynamicsParams, SalientConcern, TurnEvidence, make_id
from .relationship_engine import STAGE_INDEX


class CounterfactualSandbox:
    """
    Phase 4: In-memory counterfactual 'What-If' replay over historical affect_audit turns.
    Never mutates live SSOT SQLite state!
    """

    _CFG_NESTED_KEYS = ("dynamics_params", "affect_dynamics", "emotion_dynamics", "mood_dynamics", "affect_params")

    @staticmethod
    def _apply_config_overrides(base: DynamicsParams, cfg: Any) -> tuple[DynamicsParams, int]:
        if cfg is None:
            return base, 0
        field_defs = {f.name: f for f in dataclasses.fields(DynamicsParams)}
        overrides: dict[str, Any] = {}

        def _harvest(mapping: Any) -> None:
            getter = getattr(mapping, "get", None) if mapping is not None else None
            if not isinstance(mapping, dict) and not callable(getter):
                return

            def _lookup(k: str, default: Any = None) -> Any:
                try:
                    return mapping.get(k, default)
                except TypeError:
                    return mapping.get(k)

            for name, fd in field_defs.items():
                raw_val = None
                found = False
                v_name = _lookup(name, None)
                if v_name is not None:
                    raw_val = v_name
                    found = True
                elif name.endswith("_sec"):
                    h_key = name[:-4] + "_hours"
                    v_h = _lookup(h_key, None)
                    if v_h is not None:
                        try:
                            overrides[name] = float(v_h) * 3600.0
                        except (TypeError, ValueError):
                            pass
                        continue
                if not found:
                    continue
                cur_default = getattr(base, name)
                try:
                    if isinstance(cur_default, bool):
                        if isinstance(raw_val, str):
                            overrides[name] = raw_val.strip().lower() in {"1", "true", "yes", "on", "是"}
                        else:
                            overrides[name] = bool(raw_val)
                    elif isinstance(cur_default, float):
                        overrides[name] = float(raw_val)
                    else:
                        overrides[name] = int(raw_val)
                except (TypeError, ValueError):
                    continue

        _harvest(cfg)
        for nk in CounterfactualSandbox._CFG_NESTED_KEYS:
            try:
                sub = cfg.get(nk, None)
            except TypeError:
                sub = cfg.get(nk)
            if isinstance(sub, dict):
                _harvest(sub)
        if not overrides:
            return base, 0
        return dataclasses.replace(base, **overrides), len(overrides)

    @staticmethod
    def _resolve_base_params(store: MemoryFieldStore, config: Any) -> tuple[DynamicsParams, str]:
        # Prefer an authoritative repo-level mapper when available (e.g. added by config layer)
        for mod_name in ("affect_engine", "memory_field", "models"):
            try:
                mod = __import__(f"{__package__}.{mod_name}", fromlist=["*"])
            except Exception:
                continue
            for fn_name in ("dynamics_params_from_config", "params_from_config"):
                fn = getattr(mod, fn_name, None)
                if callable(fn) and config is not None:
                    try:
                        p = fn(config)
                        if isinstance(p, DynamicsParams):
                            return p, f"config_mapper:{mod_name}.{fn_name}"
                    except Exception:
                        pass

        eff_cfg = config
        src_label = "config"
        if eff_cfg is None:
            guard_cfg = getattr(store, "guard_config", None)
            if guard_cfg:
                eff_cfg = guard_cfg
                src_label = "store.guard_config"
            else:
                src_label = "DynamicsParams()"

        base = dataclasses.replace(DEFAULT_PARAMS)
        if eff_cfg is not None:
            p, n_ov = CounterfactualSandbox._apply_config_overrides(base, eff_cfg)
            return p, f"{src_label}({n_ov}项覆盖,基于线上默认DynamicsParams)"
        return base, f"{src_label}(线上affect_engine.DEFAULT_PARAMS)"

    @staticmethod
    def replay_recent(
        store: MemoryFieldStore,
        *,
        limit: int = 50,
        fast_half_life_hours: float | None = None,
        slow_half_life_hours: float | None = None,
        hysteresis_threshold: float | None = None,
        slow_alpha: float | None = None,
        baseline_half_life_hours: float | None = None,
        min_dominant_dwell_sec: float | None = None,
        dominant_hysteresis_gap: float | None = None,
        soft_cap_fast_level: float | None = None,
        overload_threshold: float | None = None,
        overload_release_threshold: float | None = None,
        config: Any = None,
    ) -> dict[str, Any]:
        base_params, baseline_source = CounterfactualSandbox._resolve_base_params(store, config)

        overrides: dict[str, Any] = {}
        if fast_half_life_hours is not None:
            overrides["fast_half_life_sec"] = float(fast_half_life_hours) * 3600.0
        if slow_half_life_hours is not None:
            overrides["slow_half_life_sec"] = float(slow_half_life_hours) * 3600.0
        if hysteresis_threshold is not None:
            overrides["hysteresis_threshold"] = float(hysteresis_threshold)
        if slow_alpha is not None:
            overrides["slow_alpha"] = float(slow_alpha)
        if baseline_half_life_hours is not None:
            overrides["baseline_half_life_sec"] = float(baseline_half_life_hours) * 3600.0
        if min_dominant_dwell_sec is not None:
            overrides["min_dominant_dwell_sec"] = float(min_dominant_dwell_sec)
        if dominant_hysteresis_gap is not None:
            overrides["dominant_hysteresis_gap"] = float(dominant_hysteresis_gap)
        if soft_cap_fast_level is not None:
            overrides["soft_cap_fast_level"] = float(soft_cap_fast_level)
        if overload_threshold is not None:
            overrides["overload_threshold"] = float(overload_threshold)
        if overload_release_threshold is not None:
            overrides["overload_release_threshold"] = float(overload_release_threshold)
        cand_params = dataclasses.replace(base_params, **overrides)

        def _params_view(p: DynamicsParams) -> dict[str, Any]:
            d = dataclasses.asdict(p)
            d["fast_half_life_h"] = round(p.fast_half_life_sec / 3600.0, 4)
            d["slow_half_life_h"] = round(p.slow_half_life_sec / 3600.0, 4)
            d["baseline_half_life_h"] = round(p.baseline_half_life_sec / 3600.0, 4)
            return d

        lim = max(5, min(150, int(limit)))
        with store._lock:
            conn = store._connect()
            rows = conn.execute(
                """
                SELECT ts, run_id, umo, turn_seq, accepted, evidence_mode, payload_json
                FROM affect_audit
                WHERE accepted = 1
                ORDER BY id DESC LIMIT ?
                """,
                (lim,),
            ).fetchall()

        if not rows:
            return {
                "turns_replayed": 0,
                "message": "暂无已提交的历史评估记录可供回放。",
                "baseline_source": baseline_source,
                "baseline_params": _params_view(base_params),
                "candidate_params": _params_view(cand_params),
            }

        seq_rows = list(reversed(rows))

        def _run_sim(p: DynamicsParams) -> dict[str, Any]:
            snap = CommittedSnapshot(updated_at=float(seq_rows[0]["ts"]) - 60.0)
            policies: Counter[str] = Counter()
            peak_load = 0.0
            max_neg_streak = 0
            dominant_switches = 0
            overload_turns = 0
            prev_dom = str(snap.dominant_direction or "")
            traj: list[dict[str, Any]] = []

            for r in seq_rows:
                ts = float(r["ts"])
                try:
                    pl = json.loads(r["payload_json"] or "{}")
                except Exception:
                    pl = {}
                concerns: list[SalientConcern] = []
                for rc in pl.get("salient_concerns") or []:
                    if not isinstance(rc, dict):
                        continue
                    d = str(rc.get("direction") or "curious")
                    if d not in {"approach", "guard", "withdraw", "curious", "care", "irritated"}:
                        d = "curious"
                    concerns.append(
                        SalientConcern(
                            target_ref=str(rc.get("target_ref") or "other"),
                            concern=str(rc.get("concern") or ""),
                            direction=d,
                            persistence=str(rc.get("persistence") or "fleeting"),
                            anchor=str(rc.get("anchor") or "replay"),
                            evidence_type=str(rc.get("evidence_type") or "clear_utterance"),
                        )
                    )
                app = AppraisalResult(
                    salient_concerns=concerns,
                    stage1_observation=str(pl.get("stage1_observation") or ""),
                    stage2_mental_state=str(pl.get("stage2_mental_state") or ""),
                    other_intent_tom=str(pl.get("other_intent_tom") or ""),
                    stance_hint=str(pl.get("stance_hint") or ""),
                    open_loop_action=dict(pl.get("open_loop_action") or {"op": "none", "summary": ""}),
                    expectation_next=dict(pl.get("expectation_next") or {"expect": "", "prev_check": "none"}),
                    is_emotionally_neutral=not concerns,
                )
                ev = TurnEvidence(
                    run_id=str(r["run_id"]),
                    umo=str(r["umo"]),
                    turn_seq=int(r["turn_seq"]),
                    base_state_version=snap.state_version,
                    actor_id="replay",
                    actor_name="回放",
                    is_group="GroupMessage" in str(r["umo"]),
                    user_text="",
                    cot_window_text="",
                    cot_sha1=str(pl.get("cot_sha1") or ""),
                    cot_chars=int(pl.get("cot_chars") or 0),
                    evidence_mode=str(r["evidence_mode"] or "cot"),
                    assistant_text="",
                    kept_silent=bool(pl.get("kept_silent", False)),
                )
                snap, _ = AffectEngine.evolve_snapshot(snap, app, ev, now=ts, params=p)
                cur_dom = str(snap.dominant_direction or "")
                if prev_dom and cur_dom and cur_dom != prev_dom:
                    dominant_switches += 1
                if cur_dom:
                    prev_dom = cur_dom
                if bool(snap.overload_active):
                    overload_turns += 1
                policies[snap.allostatic_policy or snap.mention_policy] += 1
                policies[f"mention:{snap.mention_policy}"] += 1
                peak_load = max(peak_load, float(snap.allostatic_load or 0.0))
                max_neg_streak = max(max_neg_streak, int(snap.negative_streak_turns or 0))
                traj.append(
                    {
                        "turn_seq": ev.turn_seq,
                        "load": round(float(snap.allostatic_load or 0.0), 3),
                        "mention": snap.mention_policy,
                    }
                )

            tot = len(seq_rows)
            pos_vis = policies.get("mention:explicit_share", 0) + policies.get("mention:warm_express", 0)
            tone_cnt = policies.get("mention:tone_only", 0)
            return {
                "final_slow_mood": dict((snap.slow_mood or {}).get("levels") or {}),
                "final_baseline_mood": {
                    str(k): round(float(v), 3)
                    for k, v in (snap.baseline_mood or {}).items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                },
                "dominant_switches": int(dominant_switches),
                "overload_turns": int(overload_turns),
                "peak_allostatic_load": round(peak_load, 4),
                "max_neg_streak": max_neg_streak,
                "positive_express_ratio": round(pos_vis / tot, 4) if tot else 0.0,
                "tone_only_ratio": round(tone_cnt / tot, 4) if tot else 0.0,
                "final_summary": snap.mood_summary_text,
                "tail_trajectory": traj[-12:],
            }

        base_res = _run_sim(base_params)
        cand_res = _run_sim(cand_params)
        tot_n = len(seq_rows)
        diff_summary = (
            f"回放 {tot_n} 轮历史评估对比：正向外显率从 {base_res['positive_express_ratio'] * 100:.1f}% "
            f"变为 {cand_res['positive_express_ratio'] * 100:.1f}%，过载轮次 "
            f"{base_res['overload_turns']}→{cand_res['overload_turns']}，主导情绪切换次数 "
            f"{base_res['dominant_switches']}→{cand_res['dominant_switches']}，语气外显率 "
            f"{base_res['tone_only_ratio'] * 100:.1f}%→{cand_res['tone_only_ratio'] * 100:.1f}%，"
            f"峰值负荷 {base_res['peak_allostatic_load']:.3f}→{cand_res['peak_allostatic_load']:.3f}。"
        )
        return {
            "turns_replayed": tot_n,
            "baseline_source": baseline_source,
            "baseline_params": _params_view(base_params),
            "candidate_params": _params_view(cand_params),
            "baseline": base_res,
            "candidate": cand_res,
            "delta": {
                "positive_express_diff": round(cand_res["positive_express_ratio"] - base_res["positive_express_ratio"], 4),
                "tone_only_diff": round(cand_res["tone_only_ratio"] - base_res["tone_only_ratio"], 4),
                "peak_load_diff": round(cand_res["peak_allostatic_load"] - base_res["peak_allostatic_load"], 4),
                "max_neg_streak_diff": cand_res["max_neg_streak"] - base_res["max_neg_streak"],
                "dominant_switches_diff": cand_res["dominant_switches"] - base_res["dominant_switches"],
                "overload_turns_diff": cand_res["overload_turns"] - base_res["overload_turns"],
            },
            "diff_summary": diff_summary,
        }


class WorldCausalDirector:
    """
    Phase 4: Low-frequency background director linking Space artifacts / Weather / Relations
    to thought_pool sparks & weekly sovereignty observations (for EXTRA_PROMPT.md / skills/).
    """

    _SELF_IDS = frozenset({"self", "space_supply", "space_system", "webui_admin", ""})
    _WARM_NAME_HINTS = ("汤", "热茶", "热饮", "暖饮", "热牛奶", "热可可", "姜茶", "酒酿", "红糖", "热粥", "鸡汤", "拿铁", "奶茶", "羹", "温酒")

    @staticmethod
    def _is_valid_relation_peer(store: MemoryFieldStore, aid: str, info: dict[str, Any], rels: dict[str, dict[str, Any]]) -> bool:
        if not aid or aid in WorldCausalDirector._SELF_IDS or str(aid).startswith("group:"):
            return False
        if aid not in rels:
            return False
        name = str(info.get("称呼") or "").strip()
        try:
            if store._is_blocked_relation_name(name, aid):
                return False
        except Exception:
            if not name:
                return False
        if str(info.get("类别") or "") in {"blocked", "blacklist", "黑名单"}:
            return False
        return True

    @staticmethod
    def _pick_rotating_peer(
        peers: list[tuple[str, dict[str, Any]]],
        *,
        now_ts: float,
        seed_text: str,
    ) -> tuple[str, dict[str, Any]] | None:
        if not peers:
            return None
        scored: list[tuple[float, str, dict[str, Any]]] = []
        for aid, info in peers:
            stg = STAGE_INDEX.get(str(info.get("阶段") or "初见"), 0)
            try:
                last_seen_ms = float(info.get("上次") or 0.0)
            except (TypeError, ValueError):
                last_seen_ms = 0.0
            age_sec = max(0.0, now_ts - last_seen_ms / 1000.0) if last_seen_ms > 0 else 999.0 * 86400.0
            rec_bonus = 30.0 if age_sec <= 24 * 3600.0 else (16.0 if age_sec <= 72 * 3600.0 else 0.0)
            try:
                interact = max(0, int(info.get("交互") or 0))
            except (TypeError, ValueError):
                interact = 0
            score = stg * 35.0 + rec_bonus + min(25.0, float(interact) * 0.8)
            scored.append((score, aid, info))
        scored.sort(key=lambda x: -x[0])
        # Rotate deterministically within the top-K quality-ranked close peers (stage + recency first, no fixed [0])
        pool_size = min(3, len(scored))
        h = int(hashlib.sha1(str(seed_text or "").encode("utf-8")).hexdigest()[:8], 16)
        chosen = scored[h % pool_size]
        return chosen[1], chosen[2]

    @staticmethod
    def _build_life_spark_candidates(
        store: MemoryFieldStore,
        *,
        now_ts: float,
        today: str,
        rels: dict[str, dict[str, Any]],
    ) -> dict[str, tuple[str, str, str, str]]:
        candidates: dict[str, tuple[str, str, str, str]] = {}
        active_items: list[Any] = []
        try:
            active_items = store.get_active_items()
        except Exception:
            active_items = []

        # 1. Craft / workshop share spark (recognizes both legacy craft_ and fixed craft_pack evpack_ prefixes)
        recent_crafts = [
            it for it in active_items
            if str(getattr(it, "event_id", "") or "").startswith(("craft_", "evpack_"))
            and (now_ts - float(getattr(it, "received_at", 0.0) or 0.0)) <= 48 * 3600.0
            and not store.has_thought_for_source_event(str(it.event_id))
        ]
        recent_crafts.sort(key=lambda it: float(getattr(it, "received_at", 0.0) or 0.0), reverse=True)

        fav_peers: list[tuple[str, dict[str, Any]]] = []
        for aid, info in rels.items():
            stg = STAGE_INDEX.get(str(info.get("阶段") or "初见"), 0)
            if stg >= 3 and WorldCausalDirector._is_valid_relation_peer(store, aid, info, rels):
                fav_peers.append((aid, info))

        if recent_crafts and fav_peers:
            craft_it = recent_crafts[0]
            picked = WorldCausalDirector._pick_rotating_peer(
                fav_peers,
                now_ts=now_ts,
                seed_text=f"craft:{today}:{craft_it.event_id}",
            )
            if picked is not None:
                fav_aid, p_info = picked
                pname = str(p_info.get("称呼") or "朋友")[:12]
                txt = f"刚亲手做好了「{craft_it.display_name}」，下次和{pname}聊天时可以顺口分享一下"
                candidates["craft_share"] = (txt, fav_aid, str(craft_it.event_id), "世界因果导演：手作分享契机")

        # 2. Gift echo spark using item_provenance batch origin + items_state JOIN
        prov_rows: list[Any] = []
        try:
            with store._lock:
                conn = store._connect()
                prov_rows = conn.execute(
                    """
                    SELECT i.item_id AS stack_uid, i.event_id AS event_id, i.display_name AS display_name,
                           p.origin_actor_id AS origin_actor_id, p.origin_name AS origin_name,
                           p.received_at AS prov_ts
                    FROM item_provenance p
                    JOIN items_state i ON i.item_id = p.stack_uid
                    WHERE p.origin_kind IN ('gift', 'mail')
                      AND p.received_at >= ? AND p.received_at <= ?
                      AND i.status NOT IN ('consumed', 'archived', 'trashed')
                      AND COALESCE(i.location, '') NOT IN ('trash', 'archived')
                    ORDER BY p.received_at DESC, p.prov_id DESC
                    LIMIT 80
                    """,
                    (now_ts - 72 * 3600.0, now_ts + 3600.0),
                ).fetchall()
        except Exception:
            prov_rows = []

        seen_pairs: set[tuple[str, str]] = set()
        for r in prov_rows:
            oid = str(r["origin_actor_id"] or "").strip()
            stack_uid = str(r["stack_uid"] or "").strip()
            pair = (stack_uid, oid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            if oid not in rels:
                continue
            info = rels[oid] or {}
            if not WorldCausalDirector._is_valid_relation_peer(store, oid, info, rels):
                continue
            ev_id = str(r["event_id"] or "").strip()
            if not ev_id or store.has_thought_for_source_event(ev_id):
                continue
            oname = str(r["origin_name"] or "").strip() or str(info.get("称呼") or "朋友").strip() or "朋友"
            dname = str(r["display_name"] or "小礼物").strip() or "小礼物"
            txt = f"{oname}前阵子送来的「{dname}」还在手边，想起这份心意就暖暖的，下次跟{oname}相处时可以自然提一嘴"
            candidates["gift_echo"] = (txt, oid, ev_id, "世界因果导演：收礼回响契机")
            break

        # 3. Cold weather & warmth/state linked cozy life spark (read-only; skip if no stored weather/home state)
        weather_temp: float | None = None
        weather_desc = ""
        city_label = ""
        try:
            raw_weather = store.get_runtime_meta("weather_cache_json", "")
            raw_home = store.get_runtime_meta("home_state_json", "")
            if raw_weather:
                wd = json.loads(raw_weather)
                if isinstance(wd, dict):
                    t_val = wd.get("temp_c", wd.get("temp", wd.get("temperature")))
                    if t_val is not None:
                        weather_temp = float(t_val)
                    weather_desc = str(wd.get("weather_label") or wd.get("condition") or wd.get("weather") or "").strip()
                    city_label = str(wd.get("city_label") or wd.get("city") or "").strip()
            if weather_temp is None and raw_home:
                home = store.get_home_state()
                t_val = getattr(home, "indoor_temp_c", None)
                if t_val is not None:
                    weather_temp = float(t_val)
                weather_desc = str(getattr(home, "weather", "") or weather_desc or "凉意渐浓").strip()
        except Exception:
            weather_temp = None

        if weather_temp is not None and weather_temp < 10.0:
            phys_warm = False
            try:
                phys = store.get_physiology(now=now_ts)
                ws_txt = str(getattr(phys, "warmth_stimulus", "") or "").strip()
                tt_txt = str(getattr(phys, "taste_trace", "") or "").strip()
                if (ws_txt and ws_txt.lower() not in {"none", "无", "清淡"}) or any(k in tt_txt for k in ("热", "暖", "甜暖", "姜")):
                    phys_warm = True
            except Exception:
                pass

            warm_item = None
            for it in active_items:
                try:
                    recv = float(getattr(it, "received_at", 0.0) or 0.0)
                    dname = str(getattr(it, "display_name", "") or "")
                    props = getattr(it, "physical_props", {}) or {}
                    ip = props.get("item_profile") if isinstance(props.get("item_profile"), dict) else {}
                    pe = ip.get("phys_effects") if isinstance(ip.get("phys_effects"), dict) else {}
                    has_warm_pk = float(pe.get("warm_comfort", 0.0) or 0.0) > 0
                    if (now_ts - recv) <= 24 * 3600.0 and (has_warm_pk or any(h in dname for h in WorldCausalDirector._WARM_NAME_HINTS)):
                        warm_item = it
                        break
                except Exception:
                    continue

            mood_calm = False
            try:
                snap = store.get_committed_snapshot()
                dom = str(getattr(snap, "dominant_direction", "") or "").strip()
                load = float(getattr(snap, "allostatic_load", 0.0) or 0.0)
                if load < 0.6 and dom in {"care", "curious", "approach", ""}:
                    mood_calm = True
            except Exception:
                pass

            if phys_warm or warm_item is not None or mood_calm:
                temp_txt = f"{weather_temp:.0f}"
                place_txt = city_label or "窗外"
                w_desc = weather_desc or "冷意十足"
                if warm_item is not None:
                    txt = f"{place_txt}{w_desc}才 {temp_txt}°C，还好手边有「{warm_item.display_name}」暖着，捧一口热乎的心里特别踏实"
                    seid = str(getattr(warm_item, "event_id", "") or "")
                    candidates["weather_warm"] = (txt, "", seid, "世界因果导演：天气与状态联动暖意")
                else:
                    txt = f"{place_txt}{w_desc}降到了 {temp_txt}°C，身上有点凉飕飕的，想煮一碗热汤暖暖胃再窝进软毯子里"
                    candidates["weather_warm"] = (txt, "", "", "世界因果导演：天气与状态联动暖意")

        return candidates

    @staticmethod
    def _build_world_life_spark_candidate(
        store: MemoryFieldStore,
        *,
        now_ts: float,
        today: str,
    ) -> tuple[str, str, str, str] | None:
        """P4: Life-experience thought candidate from her real external travel notes / gathered harvests.

        Pure read-only local queries (0 LLM, 0 network). Returns the same 4-tuple shape as
        `_build_life_spark_candidates` entries: (text, target_actor_id, source_event_id, urge_reason).
        Only present when a fresh external experience actually exists.
        """
        import re

        def _clean_text(raw: Any, max_len: int = 38) -> str:
            s = re.sub(r"[0-9０-９]+", "", str(raw or ""))
            s = re.sub(r"\s+", " ", s).strip().rstrip("。！!～~，,；;：: ")
            return s[:max_len].rstrip("。！!～~，,；;：: ")

        # 1) Recent travel notes (last 48h): food / souvenir / sight / poi
        note_rows: list[Any] = []
        try:
            with store._lock:
                conn = store._connect()
                note_rows = conn.execute(
                    """
                    SELECT note_id, kind, summary, ts
                    FROM world_travel_notes
                    WHERE kind IN ('food', 'souvenir', 'sight', 'poi')
                      AND ts >= ? AND ts <= ?
                      AND TRIM(COALESCE(summary, '')) != ''
                    ORDER BY ts DESC, rowid DESC
                    LIMIT 12
                    """,
                    (now_ts - 48 * 3600.0, now_ts + 3600.0),
                ).fetchall()
        except Exception:
            note_rows = []

        tpl_by_kind: dict[str, list[str]] = {
            "food": [
                "{s}，那股热乎好闻的味道好像还留在嘴边呢，现在回想一下都有点馋了，真想找时间再慢慢尝一回",
                "{s}，那口特别的滋味我到现在还记得清清楚楚，光是想想就觉得心里暖暖的，下次路过还想再去尝一次",
                "{s}，第一口吃到嘴里的惊喜劲儿现在还记得，舌尖好像又泛起那股香味了，真想有机会再去慢慢品尝",
            ],
            "souvenir": [
                "{s}，挑这个小物件的时候看了好久，光是想一想它摆在窗台上的样子就觉得开心，真想赶紧带回家找个好位置放好",
                "{s}，这件带着当地气息的小纪念品真叫人喜欢，看到它就像又看见了那边的街巷和天光，得好好收着它",
            ],
            "sight": [
                "{s}，那片光影和风景还在脑子里慢慢回放呢，安安静静想着就觉得心里软软的，真想把这份好看记久一点",
                "{s}，亲眼看到那片景色的那一刻真说不出的舒坦，风吹过来的温度好像还能感觉到，过阵子再想起来大概也会微笑吧",
            ],
            "poi": [
                "{s}，在陌生的街角慢慢逛过来的那种松弛劲儿真让人怀念，要是下次还有空闲，真想顺着那条路再慢慢走一遍",
                "{s}，那个街角的小店和人声都还留在印象里，边走边看的感觉真好，真想再去发现几个这样的小角落",
            ],
        }

        for r in note_rows:
            note_id = str(r["note_id"] or "").strip()
            if not note_id:
                continue
            seid = f"world_note:{note_id}"
            try:
                if store.has_thought_for_source_event(seid):
                    continue
            except Exception:
                pass
            s_clean = _clean_text(r["summary"], 38)
            if len(s_clean) < 4:
                continue
            kind = str(r["kind"] or "sight").strip()
            tpls = tpl_by_kind.get(kind) or tpl_by_kind["sight"]
            idx = int(hashlib.sha1(f"wl:{today}:{seid}".encode("utf-8")).hexdigest()[:8], 16) % len(tpls)
            txt = tpls[idx].replace("{s}", s_clean)
            txt = re.sub(r"[0-9０-９]+", "", txt).strip()
            if txt and txt not in {str(t.get("content") or "") for t in store.get_thought_pool(limit=20, now=now_ts)}:
                return txt, "", seid, "外部世界生活见闻"

        # 2) Fallback: self-grown / self-gathered item from last 24h
        item_rows: list[Any] = []
        try:
            with store._lock:
                conn = store._connect()
                item_rows = conn.execute(
                    """
                    SELECT i.item_id AS item_id, i.event_id AS event_id, i.display_name AS display_name,
                           p.origin_kind AS origin_kind, p.received_at AS recv_ts
                    FROM item_provenance p
                    JOIN items_state i ON i.item_id = p.stack_uid
                    WHERE p.origin_kind IN ('gathered', 'grown')
                      AND p.qty_remaining > 0
                      AND p.received_at >= ? AND p.received_at <= ?
                      AND COALESCE(i.status, '') NOT IN ('consumed', 'archived', 'trashed')
                    ORDER BY p.received_at DESC, p.prov_id DESC
                    LIMIT 12
                    """,
                    (now_ts - 24 * 3600.0, now_ts + 3600.0),
                ).fetchall()
        except Exception:
            item_rows = []

        for r in item_rows:
            ev_raw = str(r["event_id"] or r["item_id"] or "").strip()
            if not ev_raw:
                continue
            seid = f"world_item:{ev_raw}"
            try:
                if store.has_thought_for_source_event(seid):
                    continue
            except Exception:
                pass
            nm = _clean_text(r["display_name"], 16)
            if not nm:
                continue
            if str(r["origin_kind"] or "") == "grown":
                tpls_g = [
                    f"自己亲手种出来的{nm}，摘下来捧在手心那一下特别有成就感，从一颗小种子养到收获的感觉真踏实，想好好尝尝这份新鲜",
                    f"看着自己种出来的{nm}，就觉得每天去菜畦边浇水松土的功夫都没白费，这份亲手得来的收获让人心里美滋滋的",
                ]
            else:
                tpls_g = [
                    f"前阵子在外面亲手采到的{nm}还收在身边呢，在野外慢慢翻找小宝贝的感觉特别有意思，每次看到它都想起那天的风",
                    f"采到{nm}那一下真是偶遇的小惊喜，蹲在草丛边端详了好久，大自然里藏着这么多好玩的小东西，真想再去逛逛",
                ]
            idx_g = int(hashlib.sha1(f"wlg:{today}:{seid}".encode("utf-8")).hexdigest()[:8], 16) % len(tpls_g)
            txt_g = re.sub(r"[0-9０-９]+", "", tpls_g[idx_g]).strip()
            if txt_g:
                return txt_g, "", seid, "外部世界生活见闻"

        return None

    @staticmethod
    def tick(store: MemoryFieldStore, *, now: float | None = None) -> list[str]:
        now_ts = float(now if now is not None else time.time())
        today = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
        try:
            iso_week = datetime.fromtimestamp(now_ts).strftime("%G-W%V")
        except Exception:
            d_iso = datetime.fromtimestamp(now_ts).date().isocalendar()
            iso_week = f"{d_iso[0]}-W{d_iso[1]:02d}"

        k_count = f"director_spark_count:{today}"
        k_kinds = f"director_spark_kinds:{today}"
        try:
            spark_count = max(0, int(store.get_runtime_meta(k_count, "0") or 0))
        except (TypeError, ValueError):
            spark_count = 0
        try:
            used_kinds = {str(x) for x in (json.loads(store.get_runtime_meta(k_kinds, "[]") or "[]") or [])}
        except Exception:
            used_kinds = set()

        created_notes: list[str] = []
        existing_thoughts = {str(t.get("content") or "") for t in store.get_thought_pool(limit=20, now=now_ts)}

        # Daily world life sparks: 1~2 distinct source kinds per day (director_spark_count:<date> cap = 2)
        if spark_count < 2:
            rels = store.get_all_relations()
            candidates = WorldCausalDirector._build_life_spark_candidates(
                store, now_ts=now_ts, today=today, rels=rels
            )
            order = ["craft_share", "gift_echo", "weather_warm"]
            rot = int(hashlib.sha1(today.encode("utf-8")).hexdigest()[:8], 16) % len(order)
            order = order[rot:] + order[:rot]
            # P4: external world life notes share the exact same daily spark budget (cap 2) and kind dedup;
            # placed after existing candidates with moderate priority and only when fresh experiences exist.
            try:
                wl_cand = WorldCausalDirector._build_world_life_spark_candidate(store, now_ts=now_ts, today=today)
            except Exception:
                wl_cand = None
            if wl_cand is not None:
                candidates["world_life"] = wl_cand
                order.append("world_life")

            for kind in order:
                if spark_count + len(created_notes) >= 2:
                    break
                if kind in used_kinds:
                    continue
                cand = candidates.get(kind)
                if not cand:
                    continue
                txt, target_aid, seid, urge_reason = cand
                if not txt or txt in existing_thoughts:
                    continue
                if seid and store.has_thought_for_source_event(seid):
                    continue
                tid = make_id("th")
                ret_tid = store.add_thought(
                    thought_id=tid,
                    content=txt,
                    urge_reason=urge_reason,
                    source="director",
                    target_actor_id=target_aid,
                    source_event_id=seid,
                    now=now_ts,
                )
                if ret_tid != tid:
                    existing_thoughts.add(txt)
                    continue
                existing_thoughts.add(txt)
                used_kinds.add(kind)
                created_notes.append(txt)

            if created_notes:
                store.set_runtime_meta(k_count, str(spark_count + len(created_notes)))
                store.set_runtime_meta(k_kinds, json.dumps(sorted(used_kinds), ensure_ascii=False))
                store.set_runtime_meta("director_last_spark_date", today)

        # Gentle sovereignty catalyst (secondary priority, once per real ISO week %G-W%V)
        if not created_notes and store.get_runtime_meta("director_last_week_catalyst", "") != iso_week:
            try:
                stats = store.get_game_stats()
                total_g = int(stats.get("total_games", 0) or 0)
            except Exception:
                total_g = 0
            if total_g >= 2:
                txt = f"近期在空间棋牌桌玩过 {total_g} 局游戏，可在自主时间决定要不要记一条心得进自己的小本子"
                if txt not in existing_thoughts:
                    tid = make_id("th")
                    ret_tid = store.add_thought(
                        thought_id=tid,
                        content=txt,
                        urge_reason="自主习惯沉淀素材",
                        source="director",
                        now=now_ts,
                    )
                    if ret_tid == tid:
                        created_notes.append(txt)
                    store.set_runtime_meta("director_last_week_catalyst", iso_week)

        return created_notes

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime
from typing import Any

from .affect_engine import AffectEngine
from .memory_field import MemoryFieldStore
from .models import AppraisalResult, CommittedSnapshot, DynamicsParams, SalientConcern, TurnEvidence, make_id
from .relationship_engine import STAGE_INDEX


class CounterfactualSandbox:
    """
    Phase 4: In-memory counterfactual 'What-If' replay over historical affect_audit turns.
    Never mutates live SSOT SQLite state!
    """

    @staticmethod
    def replay_recent(
        store: MemoryFieldStore,
        *,
        limit: int = 50,
        fast_half_life_hours: float | None = None,
        slow_half_life_hours: float | None = None,
        hysteresis_threshold: float | None = None,
        slow_alpha: float | None = None,
    ) -> dict[str, Any]:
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
            }

        seq_rows = list(reversed(rows))
        base_params = DynamicsParams()
        cand_params = DynamicsParams(
            fast_half_life_sec=(float(fast_half_life_hours) * 3600.0) if fast_half_life_hours is not None else base_params.fast_half_life_sec,
            slow_half_life_sec=(float(slow_half_life_hours) * 3600.0) if slow_half_life_hours is not None else base_params.slow_half_life_sec,
            hysteresis_threshold=float(hysteresis_threshold) if hysteresis_threshold is not None else base_params.hysteresis_threshold,
            slow_alpha=float(slow_alpha) if slow_alpha is not None else base_params.slow_alpha,
        )

        def _run_sim(p: DynamicsParams) -> dict[str, Any]:
            snap = CommittedSnapshot(updated_at=float(seq_rows[0]["ts"]) - 60.0)
            policies: Counter[str] = Counter()
            peak_load = 0.0
            max_neg_streak = 0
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
                "peak_allostatic_load": round(peak_load, 4),
                "max_neg_streak": max_neg_streak,
                "positive_express_ratio": round(pos_vis / tot, 4) if tot else 0.0,
                "tone_only_ratio": round(tone_cnt / tot, 4) if tot else 0.0,
                "final_summary": snap.mood_summary_text,
                "tail_trajectory": traj[-12:],
            }

        base_res = _run_sim(base_params)
        cand_res = _run_sim(cand_params)
        return {
            "turns_replayed": len(seq_rows),
            "baseline_params": {
                "fast_half_life_h": round(base_params.fast_half_life_sec / 3600.0, 2),
                "slow_half_life_h": round(base_params.slow_half_life_sec / 3600.0, 2),
                "hysteresis_threshold": base_params.hysteresis_threshold,
                "slow_alpha": base_params.slow_alpha,
            },
            "candidate_params": {
                "fast_half_life_h": round(cand_params.fast_half_life_sec / 3600.0, 2),
                "slow_half_life_h": round(cand_params.slow_half_life_sec / 3600.0, 2),
                "hysteresis_threshold": cand_params.hysteresis_threshold,
                "slow_alpha": cand_params.slow_alpha,
            },
            "baseline": base_res,
            "candidate": cand_res,
            "delta": {
                "positive_express_diff": round(cand_res["positive_express_ratio"] - base_res["positive_express_ratio"], 4),
                "tone_only_diff": round(cand_res["tone_only_ratio"] - base_res["tone_only_ratio"], 4),
                "peak_load_diff": round(cand_res["peak_allostatic_load"] - base_res["peak_allostatic_load"], 4),
                "max_neg_streak_diff": cand_res["max_neg_streak"] - base_res["max_neg_streak"],
            },
        }


class WorldCausalDirector:
    """
    Phase 4: Low-frequency background director linking Space artifacts / Weather / Relations
    to thought_pool sparks & weekly sovereignty observations (for EXTRA_PROMPT.md / skills/).
    """

    @staticmethod
    def tick(store: MemoryFieldStore, *, now: float | None = None) -> list[str]:
        now_ts = float(now if now is not None else time.time())
        today = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
        last_dir_day = store.get_runtime_meta("director_last_spark_date", "")
        if last_dir_day == today:
            return []

        created_notes: list[str] = []
        existing_thoughts = {str(t.get("content") or "") for t in store.get_thought_pool(limit=20, now=now_ts)}

        # 1. Link recent crafted artifacts or newly taken photos to high-stage bonds (挚友/偏爱)
        rels = store.get_all_relations()
        fav_peers = [
            (aid, info)
            for aid, info in rels.items()
            if STAGE_INDEX.get(str(info.get("阶段") or "初见"), 0) >= 3
        ]
        fav_peers.sort(key=lambda kv: -STAGE_INDEX.get(str(kv[1].get("阶段") or "初见"), 0))
        active_items = store.get_active_items()
        recent_craft = next(
            (
                it for it in active_items
                if str(it.event_id).startswith("craft_")
                and (now_ts - it.received_at) <= 48 * 3600.0
                and not store.has_thought_for_source_event(str(it.event_id))
            ),
            None,
        )
        if recent_craft is not None and fav_peers:
            fav_aid, p_info = fav_peers[0]
            pname = str(p_info.get("称呼") or "朋友")[:12]
            txt = f"刚亲手做好了「{recent_craft.display_name}」，下次和{pname}聊天时可以顺口分享一下"
            if txt not in existing_thoughts:
                store.add_thought(
                    thought_id=make_id("th"),
                    content=txt,
                    urge_reason="世界因果导演：手作分享契机",
                    source="director",
                    target_actor_id=fav_aid,
                    source_event_id=str(recent_craft.event_id),
                    now=now_ts,
                )
                created_notes.append(txt)

        # 2. Gentle sovereignty catalyst: surface weekly interaction patterns for EXTRA_PROMPT / skills
        if not created_notes and store.get_runtime_meta("director_last_week_catalyst", "") != today[:7]:
            stats = store.get_game_stats()
            total_g = int(stats.get("total_games", 0) or 0)
            if total_g >= 2:
                txt = f"近期在空间棋牌桌玩过 {total_g} 局游戏，可在自主时间决定要不要记一条心得进自己的小本子"
                if txt not in existing_thoughts:
                    store.add_thought(
                        thought_id=make_id("th"),
                        content=txt,
                        urge_reason="自主习惯沉淀素材",
                        source="director",
                    )
                    store.set_runtime_meta("director_last_week_catalyst", today[:7])
                    created_notes.append(txt)

        if created_notes:
            store.set_runtime_meta("director_last_spark_date", today)
        return created_notes

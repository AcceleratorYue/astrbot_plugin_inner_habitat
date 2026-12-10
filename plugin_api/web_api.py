from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot.api import logger

try:
    from astrbot.api import web as astrbot_web
except Exception:  # pragma: no cover - bare offline test fallback
    astrbot_web = None  # type: ignore[assignment]

try:
    from ..core.config_utils import cfg_bool, cfg_get
    from ..core.models import SpaceEvent, make_id
    from ..core.space_gm import _age_label, _sanitize_untrusted
except ImportError:  # pragma: no cover
    from core.config_utils import cfg_bool, cfg_get  # type: ignore[no-redef]
    from core.models import SpaceEvent, make_id  # type: ignore[no-redef]
    from core.space_gm import _age_label, _sanitize_untrusted  # type: ignore[no-redef]


def _read_jsonl_tail(path: Path, limit: int = 30) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for raw in reversed(lines[-max(1, limit * 2) :]):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


class HabitatWebApi:
    """Expose overview, space, evaluations, relations, and control actions via AstrBot register_web_api."""

    def __init__(self, plugin: Any, plugin_name: str = "astrbot_plugin_inner_habitat") -> None:
        self.plugin = plugin
        self.plugin_name = plugin_name
        self._routes: list[tuple[str, object, tuple[str, ...]]] = []

    def register(self) -> None:
        reg = getattr(self.plugin.context, "register_web_api", None)
        if not callable(reg) or astrbot_web is None:
            return
        routes = (
            ("overview", self.get_overview, ["GET"], "InnerHabitat 概览与内景状态"),
            ("space", self.get_space, ["GET"], "InnerHabitat 生活空间、桌面物件、日记与刻痕"),
            ("evaluations", self.get_evaluations, ["GET"], "InnerHabitat 双轨评估摘要、CAS审计与会话隔离"),
            ("relations", self.get_relations, ["GET"], "InnerHabitat 客观人物关系物证"),
            ("action", self.post_action, ["POST"], "InnerHabitat 控制台操作与开关"),
        )
        for path, handler, methods, desc in routes:
            route = f"/{self.plugin_name}/{path}"
            try:
                reg(route, handler, methods, desc)
                self._routes.append((route, handler, tuple(methods)))
            except Exception as exc:
                logger.warning(f"[InnerHabitat] 注册 Web API {route} 失败: {exc}")

    def unregister(self) -> None:
        if not self._routes:
            return
        registry = getattr(self.plugin.context, "registered_web_apis", None)
        if isinstance(registry, list):
            owned = set(self._routes)
            registry[:] = [
                item
                for item in registry
                if not (
                    isinstance(item, tuple)
                    and len(item) >= 3
                    and (item[0], item[1], tuple(item[2])) in owned
                )
            ]
        self._routes.clear()

    def build_overview_payload(self) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        gm = self.plugin._space_gm
        now = time.time()
        stats = store.get_stats()
        snap = store.get_committed_snapshot()
        phys = store.get_physiology()
        h = self.plugin._extractor_health
        brk = self.plugin._breaker.status_dict(now=now)
        glance_txt = gm.glance_file.read_text(encoding="utf-8") if gm.glance_file.is_file() else ""

        fast_list = []
        for d, slot in (snap.fast_tensions or {}).items():
            if not isinstance(slot, dict):
                continue
            lvl = float(slot.get("level", 0.0) or 0.0)
            if lvl < 0.08:
                continue
            fast_list.append(
                {
                    "direction": d,
                    "level": round(lvl, 3),
                    "concern": str(slot.get("concern") or ""),
                    "anchor": str(slot.get("anchor") or ""),
                    "age": _age_label(float(slot.get("updated_at", now)), now),
                }
            )
        fast_list.sort(key=lambda x: -x["level"])

        slow_levels = dict((snap.slow_mood or {}).get("levels") or {})
        slow_list = [
            {"direction": k, "level": round(float(v), 3)}
            for k, v in sorted(slow_levels.items(), key=lambda kv: -float(kv[1]))
            if float(v) >= 0.05
        ]

        return {
            "version": getattr(self.plugin, "_version", "0.5.0"),
            "now": int(now),
            "now_str": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
            "space_root": str(gm.root),
            "db_path": str(store.db_path),
            "autonomous_cid": store.get_runtime_meta("autonomous_cid", ""),
            "switches": {
                "enable": cfg_bool(self.plugin._config, "enable", True),
                "inject_enabled": self.plugin._is_inject_enabled(),
                "nl_interaction_enabled": cfg_bool(self.plugin._config, "nl_interaction_enabled", True),
                "autonomous_enabled": self.plugin._is_auto_enabled(),
                "extraction_mode": str(cfg_get(self.plugin._config, "extraction_mode", "every_turn")),
            },
            "extractor": {
                "available": bool(h.available) if h else False,
                "source": h.source if h else "unavailable",
                "provider_id": h.provider_id if h else "",
                "warning": h.warning if h else "",
                "breaker": brk,
            },
            "stats": stats,
            "affect": {
                "state_version": snap.state_version,
                "last_committed_turn_seq": snap.last_committed_turn_seq,
                "mood_summary_text": snap.mood_summary_text,
                "allostatic_drive": snap.allostatic_drive,
                "allostatic_load": snap.allostatic_load,
                "allostatic_policy": snap.allostatic_policy,
                "negative_streak_turns": snap.negative_streak_turns,
                "fast_tensions": fast_list,
                "slow_mood": slow_list,
                "open_loops": snap.open_loops,
                "emotional_debt": snap.emotional_debt,
            },
            "circadian": self._build_circadian_summary(now),
            "quiet_sessions": self._build_quiet_summary(now),
            "physiology": {
                **phys.to_json_dict(),
                "cues": phys.to_descriptive_cues(now),
            },
            "glance_md": glance_txt,
        }

    def _build_circadian_summary(self, now: float) -> dict[str, Any]:
        auto = getattr(self.plugin, "_autonomous", None)
        if auto is None or not callable(getattr(auto, "current_circadian", None)):
            return {"phase": "awake_active", "description": "未初始化", "dream_due_tonight": False, "sleep_pressure": 0.0}
        c = auto.current_circadian(now=now)
        return {
            "phase": c.phase,
            "description": c.description,
            "nocturnal_curfew_active": c.nocturnal_curfew_active,
            "sleep_pressure": c.sleep_pressure,
            "allow_social_autonomous": c.allow_social_autonomous,
            "dream_due_tonight": c.dream_due_tonight,
            "last_dream_date": self.plugin._store.get_runtime_meta("last_dream_date", ""),
        }

    def _build_quiet_summary(self, now: float) -> list[dict[str, Any]]:
        qr = getattr(self.plugin, "_quiet_resolver", None)
        if qr is None:
            return []
        admin_umo = str(cfg_get(self.plugin._config, "admin_umo", "napcat:FriendMessage:2394211873") or "")
        recent = self.plugin._store.get_recent_active_sessions(limit=6)
        umos = [admin_umo] + [str(r["umo"]) for r in recent if str(r.get("umo") or "") != admin_umo]
        for known in ("napcat:GroupMessage:751966140", "napcat:GroupMessage:910170207", "napcat:GroupMessage:957302634"):
            if known not in umos:
                umos.append(known)
        out = []
        for u in umos[:8]:
            if not u:
                continue
            qs = qr.resolve_target(target_umo=u, now=now)
            out.append(
                {
                    "umo": u,
                    "active": qs.active_for_target,
                    "admin_exempt": qs.admin_exempt,
                    "matched_schemes": qs.matched_schemes,
                    "next_open": qs.next_open_str,
                    "reason": qs.reason,
                }
            )
        return out

    def build_space_payload(self) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        gm = self.plugin._space_gm
        now = time.time()

        items = [
            {
                **it.to_json_dict(),
                "age": _age_label(it.received_at, now),
                "seen_count": it.seen_count,
            }
            for it in store.get_active_items()
        ]
        unconsumed = [
            {
                **ev,
                "age": _age_label(float(ev["ts"]), now),
            }
            for ev in store.get_unconsumed_events(limit=30)
        ]
        thoughts = [
            {
                **th,
                "age": _age_label(float(th["updated_at"]), now),
            }
            for th in store.get_thought_pool(limit=20)
        ]

        # Timeline from current month jsonl
        dt_now = datetime.fromtimestamp(now)
        tl_file = gm.timeline_dir / f"{dt_now:%Y-%m}.jsonl"
        timeline = _read_jsonl_tail(tl_file, limit=30)
        for row in timeline:
            if "ts" in row:
                row["time_str"] = datetime.fromtimestamp(float(row["ts"])).strftime("%m-%d %H:%M:%S")

        # Diaries (latest 5 files)
        diaries = []
        if gm.diary_dir.is_dir():
            for p in sorted(gm.diary_dir.glob("*.md"), key=lambda x: x.name, reverse=True)[:5]:
                try:
                    diaries.append(
                        {"name": p.name, "content": p.read_text(encoding="utf-8")[:1500]}
                    )
                except OSError:
                    pass

        scars = _read_jsonl_tail(gm.scars_file, limit=20)
        dreams = []
        dream_dir = gm.life_dir / "做梦"
        if dream_dir.is_dir():
            for p in sorted(dream_dir.glob("*.md"), key=lambda x: x.name, reverse=True)[:5]:
                try:
                    dreams.append({"name": p.name, "content": p.read_text(encoding="utf-8")[:1500]})
                except OSError:
                    pass
        desk_md = gm.desk_file.read_text(encoding="utf-8") if gm.desk_file.is_file() else ""
        skills_list = []
        if gm.skills_dir.is_dir():
            for p in sorted(gm.skills_dir.iterdir(), key=lambda x: x.name.lower()):
                if p.is_dir() and (p / "SKILL.md").is_file():
                    skills_list.append(p.name)

        return {
            "items": items,
            "unconsumed_events": unconsumed,
            "thoughts": thoughts,
            "timeline": timeline,
            "diaries": diaries,
            "dreams": dreams,
            "scars": scars,
            "skills": skills_list,
            "desk_md": desk_md,
        }

    def build_evaluations_payload(self) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        gm = self.plugin._space_gm
        digests = _read_jsonl_tail(gm.judge_digest_file, limit=25)
        for d in digests:
            if "ts" in d:
                d["time_str"] = datetime.fromtimestamp(float(d["ts"])).strftime("%m-%d %H:%M:%S")

        with store._lock:
            conn = store._connect()
            audit_rows = [
                {
                    "id": int(r["id"]),
                    "ts": float(r["ts"]),
                    "time_str": datetime.fromtimestamp(float(r["ts"])).strftime("%m-%d %H:%M:%S"),
                    "umo": str(r["umo"]),
                    "turn_seq": int(r["turn_seq"]),
                    "accepted": bool(r["accepted"]),
                    "reject_reason": str(r["reject_reason"] or ""),
                    "evidence_mode": str(r["evidence_mode"]),
                }
                for r in conn.execute(
                    "SELECT id, ts, umo, turn_seq, accepted, reject_reason, evidence_mode FROM affect_audit ORDER BY id DESC LIMIT 30"
                ).fetchall()
            ]
            peer_rows = [
                {
                    "umo": str(r["umo"]),
                    "actor_id": str(r["actor_id"]),
                    "other_intent_tom": str(r["other_intent_tom"]),
                    "stance_hint": str(r["stance_hint"]),
                    "last_expectation": str(r["last_expectation"]),
                    "time_str": datetime.fromtimestamp(float(r["updated_at"])).strftime("%m-%d %H:%M:%S"),
                }
                for r in conn.execute(
                    "SELECT * FROM session_peer_context ORDER BY updated_at DESC LIMIT 20"
                ).fetchall()
            ]

        return {
            "digests": digests,
            "audits": audit_rows,
            "peer_contexts": peer_rows,
            "stats": store.get_evidence_mode_stats(),
        }

    def build_relations_payload(self) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        rels = store.get_all_relations()
        items = []
        for aid, info in rels.items():
            last_ms = float(info.get("上次") or 0)
            last_str = (
                datetime.fromtimestamp(last_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
                if last_ms > 0
                else "—"
            )
            items.append(
                {
                    "actor_id": aid,
                    "display_name": info.get("称呼", aid),
                    "stage": info.get("阶段", "初见"),
                    "interact_count": info.get("交互", 0),
                    "feed_count": info.get("投喂", 0),
                    "judged_count": info.get("判过", 0),
                    "affection_evidence": info.get("好感", 0),
                    "aliases": info.get("别名", []),
                    "last_seen_str": last_str,
                }
            )
        return {"relations": items}

    async def execute_action(self, payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        self.plugin._ensure_ready()
        action = str(payload.get("action") or "").strip()
        if action == "toggle_switch":
            key = str(payload.get("key") or "").strip()
            val = bool(payload.get("value"))
            if key == "inject_enabled":
                self.plugin._set_inject_enabled(val)
                return True, f"已将临时体感注入切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "autonomous_enabled":
                self.plugin._set_auto_enabled(val)
                return True, f"已将自由自主环切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "nl_interaction_enabled":
                self.plugin._save_cfg_flag("nl_interaction_enabled", val)
                return True, f"已将自然语言动作解析切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            return False, f"不支持的开关项：{key}", {}

        if action == "rebuild_projections":
            res = self.plugin._space_gm.rebuild_projections()
            return True, "已从 SQLite SSOT 幂等重建全部衍生投影。", res

        if action == "wake_once":
            if self.plugin._autonomous is None:
                return False, "自主控制器未初始化", {}
            ok, msg = await self.plugin._autonomous.wake_once(reason="webui_manual_wake", force=True)
            return ok, msg, {}

        if action == "run_dream":
            if self.plugin._autonomous is None:
                return False, "自主控制器未初始化", {}
            ok, msg, detail = await self.plugin._autonomous.trigger_dream_cycle(force=True)
            return ok, msg, detail

        if action == "consume_item":
            eid = str(payload.get("event_id") or "").strip()
            sub = str(payload.get("consume_action") or "eat").strip()
            note = str(payload.get("note") or "WebUI 控制台操作")
            ok, msg = self.plugin._space_gm.consume_item_via_actor(
                action=sub, target_event_id=eid, note=note
            )
            return ok, msg, {}

        if action == "send_test_feed":
            name = _sanitize_untrusted(str(payload.get("item_name") or "热腾腾的白米饭"), 24)
            temp = str(payload.get("temp") or "hot")
            if temp not in {"hot", "warm", "cold"}:
                temp = "warm"
            admin_qq = str(cfg_get(self.plugin._config, "admin_qq", "2394211873") or "2394211873")
            admin_umo = str(cfg_get(self.plugin._config, "admin_umo", "napcat:FriendMessage:2394211873") or "")
            eid = make_id("evt")
            ev = SpaceEvent(
                event_id=eid,
                ts=time.time(),
                kind="feed",
                actor_id=admin_qq,
                actor_name="WebUI控制台",
                source_umo=admin_umo,
                trust_tier="admin",
                item_key="webui_feed",
                display_name=name,
                payload={"raw_text": f"[WebUI投喂] {name}", "channel": "webui"},
                idempotency_key=f"webui:{eid}",
            )
            created, real_eid = self.plugin._space_gm.record_external_event(
                ev,
                create_item={
                    "physical_props": {
                        "temp": temp,
                        "portion": "standard",
                        "sensory": "从控制台轻轻递到了桌角",
                        "freshness_half_life_sec": 3600,
                    },
                    "affordances": ["eat", "leave_on_desk", "save_for_later"],
                    "location": "desk",
                },
                physiology_delta={"warmth_stimulus": f"桌边刚多了{name}"} if temp == "hot" else None,
            )
            return created, f"已向空间投喂「{name}」({real_eid})", {"event_id": real_eid}

        return False, f"未知操作：{action}", {}

    # ------------------------------------------------------------------
    # HTTP Handlers (AstrBot 4.30+ astrbot.api.web)
    # ------------------------------------------------------------------

    async def get_overview(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_overview_payload()})

    async def get_space(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_space_payload()})

    async def get_evaluations(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_evaluations_payload()})

    async def get_relations(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_relations_payload()})

    async def post_action(self):
        payload = await astrbot_web.request.json(default={})
        if not isinstance(payload, dict):
            return astrbot_web.error_response("请求体必须是 JSON 对象", status_code=400)
        ok, msg, data = await self.execute_action(payload)
        if not ok:
            return astrbot_web.error_response(msg, status_code=400, data=data)
        return astrbot_web.json_response({"status": "ok", "message": msg, "data": data})

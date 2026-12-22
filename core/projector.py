from __future__ import annotations

import time
from typing import Any

from .affect_engine import AffectEngine
from .biorhythm import BiorhythmEngine, BiorhythmState
from .continuity_monitor import ContinuityMonitor, ProtocolHealthSnapshot
from .home_space import HomeSpaceEngine
from .memory_field import MemoryFieldStore
from .models import CommittedSnapshot, HomeState, ItemState
from .relationship_engine import RelationshipEngine
from .space_gm import _age_label, _sanitize_untrusted
from .wardrobe import WardrobeState

INNER_HABITAT_MARKER = "<!--INNER_HABITAT_BLOCK-->"

try:
    from astrbot.core.agent.message import TextPart as _AstrTextPart
except Exception:  # pragma: no cover - bare offline test fallback
    _AstrTextPart = None


class _FallbackTempTextPart:
    """Minimal fallback matching TextPart.mark_as_temp() for bare unit tests."""

    def __init__(self, text: str) -> None:
        self.type = "text"
        self.text = text
        self._no_save = False

    def mark_as_temp(self) -> "_FallbackTempTextPart":
        self._no_save = True
        return self


def make_temp_text_part(text: str) -> Any:
    if _AstrTextPart is not None:
        return _AstrTextPart(text=text).mark_as_temp()
    return _FallbackTempTextPart(text=text).mark_as_temp()


def strip_habitat_parts(req: Any) -> int:
    """Remove any prior INNER_HABITAT_BLOCK temp parts on req.extra_user_content_parts."""
    parts = getattr(req, "extra_user_content_parts", None)
    if not isinstance(parts, list):
        return 0
    kept = []
    removed = 0
    for part in parts:
        txt = part.get("text", "") if isinstance(part, dict) else getattr(part, "text", "")
        if isinstance(txt, str) and INNER_HABITAT_MARKER in txt:
            removed += 1
            continue
        kept.append(part)
    if removed:
        req.extra_user_content_parts = kept
    return removed


def _format_desk_item_cue(item: ItemState, now: float, *, same_scope: bool = False) -> str:
    temp = item.physical_props.get("temp")
    temp_map = {"hot": "还热着", "warm": "温温的", "cold": "已经放凉了"}
    temp_txt = f"（{temp_map.get(str(temp), temp)}）" if temp else ""
    sender = _sanitize_untrusted(item.sender_name, 20)
    name = _sanitize_untrusted(item.display_name, 28)
    if same_scope and (now - item.received_at) <= 1800.0:
        return f"刚才{sender}送来的{name}{temp_txt}（可用 space_interact 收下/品尝）"
    return f"{sender}{_age_label(item.received_at, now)}放下的{name}{temp_txt}"


class Projector:
    """Renders non-numeric experiential context solely from committed SSOT snapshots."""

    def __init__(
        self,
        store: MemoryFieldStore,
        *,
        max_chars: int = 680,
        inject_minimal_when_neutral: bool = False,
        max_cross_group_seen: int = 3,
    ) -> None:
        self.store = store
        self.max_chars = max(160, int(max_chars))
        self.inject_minimal_when_neutral = bool(inject_minimal_when_neutral)
        self.max_cross_group_seen = max(1, int(max_cross_group_seen))
        self._last_advance_ts = 0.0
        self._last_was_trimmed = False
        self._last_was_hard_cut = False

    def _select_salient_items(
        self, items: list[ItemState], *, current_umo: str, is_group: bool
    ) -> list[ItemState]:
        """Prioritize items sent in current_umo; cap nagging in unrelated group chats."""
        ordered = sorted(
            items,
            key=lambda it: (
                0 if (current_umo and it.source_scope == current_umo) else 1,
                0 if it.status == "unseen" else 1,
                -it.received_at,
            ),
        )
        selected: list[ItemState] = []
        for it in ordered:
            if current_umo and it.source_scope == current_umo:
                if it.seen_count < self.max_cross_group_seen + 3:
                    selected.append(it)
            elif it.status == "unseen":
                selected.append(it)
            elif not is_group:
                if it.seen_count < self.max_cross_group_seen + 2:
                    selected.append(it)
            elif it.seen_count < self.max_cross_group_seen:
                selected.append(it)
            if len(selected) >= 2:
                break
        return selected

    def build_context_text(
        self,
        *,
        actor_id: str,
        actor_name: str,
        is_group: bool,
        current_umo: str = "",
        user_text: str = "",
        biorhythm: BiorhythmState | None = None,
        home: HomeState | None = None,
        wardrobe: WardrobeState | None = None,
        weather_snap: Any = None,
        protocol_snap: ProtocolHealthSnapshot | None = None,
        blackout_min_turns: int = 3,
        now: float | None = None,
    ) -> tuple[str, list[str]]:
        now = float(now if now is not None else time.time())
        if (now - self._last_advance_ts) >= 120.0:
            self.store.advance_time(now)
            self._last_advance_ts = now

        raw_snap: CommittedSnapshot = self.store.get_committed_snapshot()
        bond = self.store.get_relation_bond(actor_id)
        allow_slow = (bond is not None and bond.stage != "初见" and raw_snap.mention_policy != "tone_only")
        snap: CommittedSnapshot = AffectEngine.project_decayed_view(
            raw_snap,
            now=now,
            allow_slow_bias=allow_slow,
        )
        phys = self.store.get_physiology(now=now)
        all_active = self.store.get_active_items()
        desk_items = [
            it
            for it in all_active
            if it.location in {"desk", "mailbox"}
            and not it.namespace_id.startswith("curio:")
        ]
        pantry_items = [it for it in all_active if it.location == "pantry"]
        placed_items = self.store.get_placed_items()
        salient_items = self._select_salient_items(
            desk_items, current_umo=current_umo, is_group=is_group
        )
        peer_ctx = self.store.get_peer_context(current_umo, actor_id, max_age_sec=1800.0, now=now)
        peer_loop_ctx = (
            peer_ctx
            or self.store.get_peer_context(current_umo, actor_id, max_age_sec=4 * 3600.0, now=now)
        )

        # Select at most 1 scoped active thought relevant to this peer/chat (never leak across unrelated groups!)
        scoped_thought_line = ""
        active_thoughts = self.store.get_thought_pool(limit=10, now=now)
        targeted_th = [
            th
            for th in active_thoughts
            if (actor_id and str(th.get("target_actor_id") or "") == actor_id)
            or (current_umo and str(th.get("target_umo") or "") == current_umo)
        ]
        chosen_th = targeted_th[0] if targeted_th else None
        if chosen_th is None and not is_group and bond is not None and bond.stage in {"挚友", "偏爱"}:
            unbound = [
                th
                for th in active_thoughts
                if not str(th.get("target_actor_id") or "")
                and not str(th.get("target_umo") or "")
                and str(th.get("source") or "") in {"dream", "self"}
            ]
            chosen_th = unbound[0] if unbound else None
        if chosen_th is not None:
            th_txt = _sanitize_untrusted(str(chosen_th.get("content") or ""), 64)
            th_id = str(chosen_th.get("thought_id") or "")
            if th_txt:
                scoped_thought_line = f"· 顺口惦记：{th_txt}（若顺口提起或办完可用 inner_thought_manage 划掉 id={th_id}）"

        surfaced_event_ids = [it.event_id for it in salient_items]

        mood_line = snap.mood_summary_text.strip()
        if not mood_line and snap.allostatic_drive:
            mood_line = snap.allostatic_drive.strip()
        # Surface genuine positive warmth if active in fast/slow mood and not already covered
        if mood_line and ("亲近" not in mood_line and "挂念" not in mood_line):
            pos_fast = [
                (d, slot)
                for d, slot in (snap.fast_tensions or {}).items()
                if d in {"approach", "care"} and isinstance(slot, dict) and float(slot.get("level", 0.0) or 0.0) >= 0.26
            ]
            if pos_fast:
                d_top, s_top = max(pos_fast, key=lambda x: float(x[1].get("level", 0.0) or 0.0))
                p_lbl = "想亲近搭话" if d_top == "approach" else "有点挂念在意"
                con = str(s_top.get("concern") or "").strip()
                mood_line = f"{mood_line}；同时因「{con}」而{p_lbl}" if con else f"{mood_line}；同时心里{p_lbl}"

        # Prefer peer/session-scoped open loops before global self loops; do not leak peer-specific global loops to strangers
        has_social_graph = bool(self.store.get_all_relations()) if bond is None else True
        is_casual_or_stranger = (
            (bond is not None and (bond.stage == "初见" or (is_group and bond.stage == "相识")))
            or (bond is None and has_social_graph)
        )
        allow_global_loops = (not is_casual_or_stranger) and (
            (not is_group) or (bond is None) or (bond.stage in {"挚友", "偏爱"})
        )
        loop_items: list[str] = [
            _sanitize_untrusted(str(lp.get("summary") or ""), 42)
            for lp in ((peer_loop_ctx or {}).get("open_loops") or [])[:2]
            if isinstance(lp, dict) and str(lp.get("summary") or "").strip()
        ]
        if len(loop_items) < 2 and allow_global_loops:
            for lp in (snap.open_loops or [])[:1]:
                g_txt = _sanitize_untrusted(str(lp.get("summary") or ""), 42) if isinstance(lp, dict) else ""
                if g_txt and g_txt not in loop_items:
                    loop_items.append(g_txt)
        for debt in (snap.emotional_debt or [])[:1]:
            d_txt = _sanitize_untrusted(str(debt.get("summary") or ""), 42)
            if d_txt and d_txt not in loop_items:
                loop_items.append(d_txt)
        open_loops_txt = "；".join(loop_items[:2])

        body_parts: list[str] = []
        if salient_items:
            desk_txt = "、".join(
                _format_desk_item_cue(it, now, same_scope=(bool(current_umo) and it.source_scope == current_umo))
                for it in salient_items
            )
            body_parts.append(f"桌边有{desk_txt}")
        body_parts.extend(phys.to_descriptive_cues(now)[:2])
        body_line = "；".join(body_parts)

        peer_bits: list[str] = []
        if bond is not None:
            peer_bits.append(
                RelationshipEngine.render_projector_cue(
                    bond,
                    is_group=is_group,
                    actor_name_fallback=actor_name,
                    now=now,
                )
            )
        p_tom = _sanitize_untrusted(str((peer_ctx or {}).get("other_intent_tom") or "").strip(), 22)
        p_stance = _sanitize_untrusted(str((peer_ctx or {}).get("stance_hint") or "").strip(), 26)
        if p_tom and p_stance:
            peer_bits.append(f"{p_tom}——{p_stance}")
        elif p_stance:
            peer_bits.append(p_stance)

        # Scope mention policy strictly: don't leak global explicit_share warmth onto strangers/casual group members
        eff_mention = snap.mention_policy
        if is_casual_or_stranger and eff_mention in {"explicit_share", "warm_express"}:
            eff_mention = "soft_echo"
        elif bond is not None and bond.stage in {"偏爱", "挚友"} and not is_group and bond.bond_arc != "strained":
            if eff_mention == "tone_only" and "irritated" not in (snap.fast_tensions or {}):
                eff_mention = "warm_express"

        if eff_mention == "tone_only" and mood_line:
            peer_bits.append("分寸：仅保留语气克制与边界感，暂不摊开细节")
        elif eff_mention == "explicit_share" and mood_line:
            if bond is not None and bond.stage in {"偏爱", "挚友"}:
                peer_bits.append("契机：顺口可自然提起这份在意")
            else:
                peer_bits.append("分寸：带着欢喜挂念，语境契合可自然提起这份在意")
        elif eff_mention == "warm_express":
            if bond is not None and bond.stage in {"偏爱", "挚友"}:
                peer_bits.append("契机：带出轻快暖意即可")
            else:
                peer_bits.append("分寸：说话可带出轻快暖意与亲切")
        peer_line = "；".join(peer_bits)

        rhythm_line = ""
        pace_line = ""
        if biorhythm is not None:
            rhythm_line, pace_line = BiorhythmEngine.render_non_numeric_cues(
                biorhythm, phys, now=now
            )
            # Only inject daytime steady rhythm if something notable (non-steady or low energy/sleepy/hungry)
            if biorhythm.phase in {"morning_clear", "daytime_steady"} and "饿" not in rhythm_line and "嗓子" not in rhythm_line and "碎" not in rhythm_line:
                rhythm_line = ""
                pace_line = ""

        home_lines: list[str] = []
        if home is not None:
            outfit_name = wardrobe.current_outfit().name if wardrobe is not None else ""
            home_lines = HomeSpaceEngine.render_projector_lines(
                home,
                placed_items=placed_items,
                pantry_items=pantry_items,
                phys=phys,
                outfit_name=outfit_name,
                weather_snap=weather_snap,
                now=now,
            )
        if current_umo:
            active_game = self.store.get_active_game_for_umo(current_umo)
            if active_game is not None:
                gt_zh = {"gomoku": "五子棋", "reversi": "黑白棋", "blackjack": "21点"}.get(active_game.game_type, active_game.game_type)
                mode_zh = "PVP擂台" if (active_game.state or {}).get("mode") == "pvp" else ("抽庄桌" if (active_game.state or {}).get("bj_mode") == "gm_player_dealer" else "同桌")
                home_lines.append(f"· 眼前棋桌：正开着{gt_zh}({mode_zh}, {active_game.status})（可用 play_board_game 落子/提示/查规则）")

        blackout_lines, surfaced_blk_ids = ContinuityMonitor.render_epistemic_blackout_lines(
            self.store,
            user_text=user_text,
            protocol_snap=protocol_snap,
            surface_min_turns=blackout_min_turns,
            now=now,
        )
        self._last_surfaced_blackout_ids = surfaced_blk_ids

        has_signal = bool(mood_line or open_loops_txt or scoped_thought_line or body_line or peer_line or rhythm_line or home_lines or blackout_lines)
        if not has_signal:
            if not self.inject_minimal_when_neutral:
                return "", []
            text = (
                f"{INNER_HABITAT_MARKER}\n"
                "[内景与空间体感 · 仅作此刻内在感知，禁止念出系统词或数字]\n"
                "· 空间状态：此刻待在自己空间里，手边暂未收到新物件，心绪平稳。"
            )
            return text[: self.max_chars], []

        header = (
            f"{INNER_HABITAT_MARKER}\n"
            "[内景与空间体感 · 仅作内在感知，禁念系统词或数字]"
        )
        optional_lines: list[tuple[str, str]] = []
        for bl in blackout_lines:
            optional_lines.append(("core", bl))
        if mood_line:
            optional_lines.append(("core", f"· 心情余韵：{mood_line}"))
        if rhythm_line:
            optional_lines.append(("core", f"· 身体节律：{rhythm_line}"))
        if pace_line:
            optional_lines.append(("core", f"· 说话节奏：{pace_line}"))
        if open_loops_txt:
            optional_lines.append(("core", f"· 心里挂着：{open_loops_txt}"))
        if scoped_thought_line:
            optional_lines.append(("spatial", scoped_thought_line))
        if peer_line:
            optional_lines.append(("core", f"· 此刻对方与分寸：{peer_line}"))
        if body_line:
            optional_lines.append(("trim", f"· 身体与身边：{body_line}"))
        for hl in home_lines:
            tier = "spatial" if ("此刻空间：" in hl or "茶水角备着" in hl or "屋里杂物" in hl) else "trim"
            optional_lines.append((tier, hl))

        def _assemble(entries: list[tuple[str, str]]) -> str:
            return header + "\n" + "\n".join(line for _, line in entries)

        # Allow epistemic blackout boundary to extend budget safely up to +180 chars so anti-hallucination rules never get cut off
        eff_max = self.max_chars + (180 if blackout_lines else 0)
        rendered = _assemble(optional_lines)
        self._last_was_trimmed = False
        self._last_was_hard_cut = False
        if len(rendered) > eff_max:
            self._last_was_trimmed = True
            # Tiered trim: drop 'trim' lines first, keeping core + spatial if possible
            no_trim = [e for e in optional_lines if e[0] != "trim"]
            rendered = _assemble(no_trim)
            if len(rendered) > eff_max:
                # Next drop 'spatial' lines cleanly before touching 'core'
                core_only = [e for e in optional_lines if e[0] == "core"]
                rendered = _assemble(core_only)
                if len(rendered) > eff_max:
                    self._last_was_hard_cut = True
                    rendered = rendered[: eff_max - 1].rstrip() + "…"

        return rendered, surfaced_event_ids

    def inject_into_request(
        self,
        req: Any,
        *,
        actor_id: str,
        actor_name: str,
        is_group: bool,
        current_umo: str = "",
        user_text: str = "",
        biorhythm: BiorhythmState | None = None,
        home: HomeState | None = None,
        wardrobe: WardrobeState | None = None,
        weather_snap: Any = None,
        protocol_snap: ProtocolHealthSnapshot | None = None,
        blackout_min_turns: int = 3,
        now: float | None = None,
    ) -> list[str]:
        """Inject temp TextPart into req.extra_user_content_parts without touching system_prompt or contexts."""
        strip_habitat_parts(req)
        self._last_surfaced_blackout_ids = []
        text, surfaced_ids = self.build_context_text(
            actor_id=actor_id,
            actor_name=actor_name,
            is_group=is_group,
            current_umo=current_umo,
            user_text=user_text,
            biorhythm=biorhythm,
            home=home,
            wardrobe=wardrobe,
            weather_snap=weather_snap,
            protocol_snap=protocol_snap,
            blackout_min_turns=blackout_min_turns,
            now=now,
        )
        if not text:
            return []
        extra = getattr(req, "extra_user_content_parts", None)
        if not isinstance(extra, list):
            req.extra_user_content_parts = []
            extra = req.extra_user_content_parts
        extra.append(make_temp_text_part(text))
        if getattr(self, "_last_surfaced_blackout_ids", None):
            self.store.bump_blackout_turns_surfaced(self._last_surfaced_blackout_ids)
        try:
            self.store.record_inject_telemetry(
                chars=len(text),
                trimmed=bool(getattr(self, "_last_was_trimmed", False)),
                hard_cut=bool(getattr(self, "_last_was_hard_cut", False)),
                now=now,
            )
        except Exception:
            pass
        return surfaced_ids

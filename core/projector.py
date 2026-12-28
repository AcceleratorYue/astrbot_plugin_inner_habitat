from __future__ import annotations

import time
from typing import Any

from .affect_engine import AffectEngine, DIRECTION_ZH, _show_icon_enabled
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


def _complete_sentences(text: str) -> list[str]:
    """Split mood text into complete Chinese sentences, each ending with 。 (never half-clauses)."""
    raw = str(text or "").replace("\r", " ").replace("\n", "；")
    out: list[str] = []
    for part in raw.replace("。", "；").split("；"):
        s = part.strip().strip("，,；;：:")
        if not s:
            continue
        out.append(s + "。")
    return out


def _baseline_tone_sentence(baseline_mood: dict[str, Any]) -> str:
    b = baseline_mood if isinstance(baseline_mood, dict) else {}
    security = float(b.get("security", 0.5) or 0.5)
    sleep_debt = float(b.get("sleep_debt", 0.0) or 0.0)
    comfort = float(b.get("comfort", 0.5) or 0.5)
    if sleep_debt >= 0.35:
        return "底色上带着点缺觉的疲惫感。"
    if security < 0.40:
        return "安全感底子有点发虚，更想求稳。"
    if comfort >= 0.62 and security >= 0.55:
        return "心里底色安稳松弛，透着暖意。"
    if security >= 0.56:
        return "心里底子还算安稳踏实。"
    return "底色平缓，不冷不淡。"


def _boundary_tone_sentence(mention_policy: str) -> str:
    if mention_policy == "tone_only":
        return "此刻仅保留语气克制与边界感，不摊开细节。"
    if mention_policy == "explicit_share":
        return "语境契合时可自然提起这份在意。"
    if mention_policy == "warm_express":
        return "说话可自然带一点轻快暖意。"
    return "顺其自然接话，不必刻意提起。"


def build_mood_brief(
    snap: CommittedSnapshot,
    mood_line: str,
    *,
    mention_policy: str,
    max_chars: int = 300,
) -> str:
    """Deterministic ordered mood brief, whole-sentence packed into max_chars budget.

    Canonical segment order:
      1) slow baseline mood sentence
      2) current dominant/mixed mood sentences (from mood_line)
      3) visible moodlet cards ONLY (show_icon != False, sorted by -weight then effect_id/dir)
      4) action/expression boundary sentence
    Every emitted unit is a complete sentence ending with 。; units that do not fit are
    skipped whole (never truncated via [:N]). Pure function -> byte-identical per input state.
    """
    budget = max(220, min(360, int(max_chars or 300)))
    ordered: list[str] = [_baseline_tone_sentence(snap.baseline_mood)]

    mood_sents = _complete_sentences(mood_line)
    ordered.extend(mood_sents)

    visible_cards: list[tuple[float, str, str, str]] = []
    for d, slot in (snap.fast_tensions or {}).items():
        if not _show_icon_enabled(slot):
            continue
        try:
            lvl = float(slot.get("level", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if lvl < 0.28:
            continue
        eff_id = str(slot.get("effect_id") or d)
        visible_cards.append((lvl, eff_id, str(d), str(slot.get("concern") or "")))
    visible_cards.sort(key=lambda x: (-round(x[0], 4), x[1], x[2], x[3]))
    if visible_cards:
        labels: list[str] = []
        for _, _, d, _conc in visible_cards[:3]:
            lbl = DIRECTION_ZH.get(d, "")
            if lbl and lbl not in labels:
                labels.append(lbl)
        if labels:
            ordered.append("可见心情：" + "、".join(labels) + "。")

    ordered.append(_boundary_tone_sentence(mention_policy))

    # Pack whole sentences in canonical order; core mood & boundary fit first if budget is tight.
    chosen_indices: set[int] = set()
    core_indices = [i for i, _ in enumerate(ordered) if i in (1, len(ordered) - 1)]
    budget_left = budget
    chosen_text: dict[int, str] = {}
    for pass_indices in (core_indices, list(range(len(ordered)))):
        for i in pass_indices:
            if i in chosen_indices:
                continue
            s = ordered[i]
            # Length of final joined string increases by len(s) since sentences concatenate directly.
            if budget_left >= len(s):
                chosen_indices.add(i)
                chosen_text[i] = s
                budget_left -= len(s)

    out_parts: list[str] = []
    for i in sorted(chosen_indices):
        s = chosen_text[i]
        # Skip exact duplicate sentences (e.g. overload hint repeated in boundary/drive).
        if s in out_parts:
            continue
        out_parts.append(s)
    result = "".join(out_parts)
    return result if len(result) <= budget else ""


class Projector:
    """Renders non-numeric experiential context solely from committed SSOT snapshots."""

    def __init__(
        self,
        store: MemoryFieldStore,
        *,
        max_chars: int = 680,
        inject_minimal_when_neutral: bool = False,
        max_cross_group_seen: int = 3,
        mood_brief_max_chars: int = 300,
    ) -> None:
        self.store = store
        self.max_chars = max(160, int(max_chars))
        self.inject_minimal_when_neutral = bool(inject_minimal_when_neutral)
        self.max_cross_group_seen = max(1, int(max_cross_group_seen))
        self.mood_brief_max_chars = max(220, min(360, int(mood_brief_max_chars or 300)))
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
                if d in {"approach", "care"}
                and _show_icon_enabled(slot)
                and float(slot.get("level", 0.0) or 0.0) >= 0.26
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
        # Privacy guard: private/global emotional_debt raw summaries NEVER leak when allow_global_loops is False.
        if allow_global_loops:
            for debt in (snap.emotional_debt or []):
                if not _show_icon_enabled(debt):
                    continue
                d_txt = _sanitize_untrusted(str(debt.get("summary") or ""), 42)
                if d_txt and d_txt not in loop_items:
                    loop_items.append(d_txt)
                    break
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
        # Guard against unverified vision/reaction conclusions suppressing fresh visual reading:
        # strip imperative "do not over-read / just keep playing along" clauses and label as prior reference.
        for _bad_phrase in ("别过度解读", "不必过度解读", "别多想", "不用多想"):
            if _bad_phrase in p_stance:
                p_stance = ""
        _bs_peer = float(getattr(bond, "boundary_strain", 0.0) or 0.0) if bond is not None else 0.0
        _stale_banter = any(w in (p_tom + p_stance) for w in ("延续互怼", "继续互怼", "接梗对练", "陪他玩", "多聊"))
        if _bs_peer < 0.35 and not (_bs_peer >= 0.2 and _stale_banter):
            if p_tom and p_stance:
                peer_bits.append(f"上轮印象参考（未当定论）：{p_tom}，可留意：{p_stance}")
            elif p_tom:
                peer_bits.append(f"上轮印象参考（未当定论）：{p_tom}")
            elif p_stance:
                peer_bits.append(f"上轮参考分寸（未当定论）：{p_stance}")

        # Scope mention policy strictly: don't leak global explicit_share warmth onto strangers/casual group members
        eff_mention = snap.mention_policy
        if is_casual_or_stranger and eff_mention in {"explicit_share", "warm_express"}:
            eff_mention = "soft_echo"
        elif bond is not None and bond.stage in {"偏爱", "挚友"} and not is_group and bond.bond_arc != "strained":
            if eff_mention == "tone_only" and not snap.overload_active and "irritated" not in (snap.fast_tensions or {}):
                eff_mention = "warm_express"

        # Three-layer mood brief: baseline -> dominant mood -> visible cards -> boundary hint,
        # whole-sentence packed into mood_brief_max_chars (220..360, default 300). Tail-only.
        has_mood_signal = bool(mood_line or snap.allostatic_drive or snap.overload_active)
        mood_brief = (
            build_mood_brief(
                snap,
                mood_line,
                mention_policy=eff_mention,
                max_chars=self.mood_brief_max_chars,
            )
            if has_mood_signal
            else ""
        )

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
        if is_group and blackout_lines:
            # Do not leak master device / NapCat / host hibernation details into group chats.
            blackout_lines = [
                "· 外部通信边界（客观事实）：此前有一段时间未能及时收发外界消息，那段时间里的外界动静无从知晓。"
            ]
            surfaced_blk_ids = []
        self._last_surfaced_blackout_ids = surfaced_blk_ids

        _w_layer = "home"
        _w_loc_name = ""
        try:
            with self.store._lock:
                _wr0 = self.store._connect().execute("SELECT layer, location_name FROM world_state WHERE id=1").fetchone()
            if _wr0:
                _w_layer = str(_wr0[0] or "home")
                _w_loc_name = str(_wr0[1] or "")[:36]
        except Exception:
            pass
        has_signal = bool(mood_brief or mood_line or open_loops_txt or scoped_thought_line or body_line or peer_line or rhythm_line or home_lines or blackout_lines)
        if not has_signal and _w_layer == "home":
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
        if mood_brief:
            optional_lines.append(("core", f"· 心情余韵：{mood_brief}"))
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
        if _w_layer != "home" and _w_loc_name:
            optional_lines.append(("core", f"· 此刻空间：你现在出门在外，人在{_w_loc_name}，不在阁楼屋里"))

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
                    # Whole-line fallback (never slice a sentence in half with [:N]).
                    self._last_was_hard_cut = True
                    packed: list[tuple[str, str]] = []
                    cur_txt = header
                    for entry in core_only:
                        cand = _assemble(packed + [entry])
                        if len(cand) <= eff_max:
                            packed.append(entry)
                            cur_txt = cand
                    rendered = cur_txt or header[:eff_max]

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

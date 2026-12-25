from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

try:
    from ..service_compat import require_service
except ImportError:  # pragma: no cover
    from service_compat import require_service  # type: ignore[no-redef]

try:
    from ..core.crafting import CraftingEngine, CraftRecipe, infer_ingredient_tags
    from ..core.game_corner import GameCornerEngine, get_rules_text
    from ..core.home_space import (
        COMFORT_ZH_MAP,
        HOME_CORNERS,
        HVAC_MODE_ZH,
        PLACEABLE_SURFACES,
        WINDOW_STATE_ZH,
        HomeSpaceEngine,
    )
    from ..core.memory_field import MemoryFieldStore
    from ..core.models import SpaceEvent, make_id
    from ..core.space_gm import SpaceGM, _sanitize_untrusted
    from ..core.wardrobe import (
        WARDROBE_BASE_PERSONA_NAME,
        OutfitPreset,
        WardrobeEngine,
    )
except ImportError:  # pragma: no cover - direct package-root import fallback
    from core.crafting import CraftingEngine, CraftRecipe, infer_ingredient_tags  # type: ignore[no-redef]
    from core.game_corner import GameCornerEngine, get_rules_text  # type: ignore[no-redef]
    from core.home_space import (  # type: ignore[no-redef]
        COMFORT_ZH_MAP,
        HOME_CORNERS,
        HVAC_MODE_ZH,
        PLACEABLE_SURFACES,
        WINDOW_STATE_ZH,
        HomeSpaceEngine,
    )
    from core.memory_field import MemoryFieldStore  # type: ignore[no-redef]
    from core.models import SpaceEvent, make_id  # type: ignore[no-redef]
    from core.space_gm import SpaceGM, _sanitize_untrusted  # type: ignore[no-redef]
    from core.wardrobe import (  # type: ignore[no-redef]
        WARDROBE_BASE_PERSONA_NAME,
        OutfitPreset,
        WardrobeEngine,
    )


class SpaceToolsService:
    """Pure testable backend for Agent self-owned space tools (Channel C)."""

    def __init__(
        self,
        store: MemoryFieldStore,
        space_gm: SpaceGM,
        *,
        livingmemory_db_path: Path | None = None,
        config_getter: Any = None,
    ) -> None:
        self.store = store
        self.space_gm = space_gm
        self.livingmemory_db_path = livingmemory_db_path
        self._config_getter = config_getter
        self._photo_last_by_actor: dict[str, float] = {}

    def _cfg_val(self, key: str, default: Any) -> Any:
        if callable(self._config_getter):
            try:
                return self._config_getter(key, default)
            except Exception:
                return default
        return default

    def space_interact(
        self,
        *,
        action: str,
        target_event_id: str = "",
        target_surface: str = "",
        portions: int = 1,
        note: str = "",
    ) -> str:
        act = (action or "").strip().lower()
        valid = {
            "eat",
            "drink",
            "place",
            "store_pantry",
            "move_fridge",
            "move_vault",
            "tidy",
            "store",
            "discard",
            "trash",
            "salvage",
            "inspect",
            "cleanup_stale",
            "equip",
            "unequip",
            "display",
        }
        if act not in valid:
            return f"不支持的空间动作 `{action}`；可选：{', '.join(sorted(valid))}。"
        ok, msg = self.space_gm.consume_item_via_actor(
            action=act,
            target_event_id=target_event_id,
            target_surface=target_surface,
            portions=max(1, int(portions or 1)),
            note=_sanitize_untrusted(note, 100),
        )
        if ok and target_event_id and act in {"eat", "drink", "discard", "trash", "salvage"}:
            # If the crafted/shared item is now completely consumed/trashed, settle any linked sharing thought
            still_active = any(it.event_id == target_event_id for it in self.store.get_active_items())
            if not still_active:
                self.store.resolve_matching_thoughts(source_event_id=target_event_id)
        return msg

    def home_action(
        self,
        *,
        action: str,
        corner: str = "",
        activity: str = "",
        hvac_mode: str = "",
        hvac_target_c: float | None = None,
        window_state: str = "",
    ) -> str:
        act = (action or "").strip().lower()
        now_ts = time.time()
        home = self.store.advance_home_state(now=now_ts)
        if act == "check_room":
            c_info = HOME_CORNERS.get(home.current_corner, HOME_CORNERS["windowsill"])
            placed = self.store.get_placed_items()
            pantry = self.store.get_pantry_items()
            lines = [
                f"当前位置：{c_info['name']}（{home.activity}）",
                f"窗外天色与光影：{home.weather} · {home.lighting}",
                (
                    f"室内微气候：{home.indoor_temp_c:.1f}°C（湿度 {home.indoor_humidity:.0f}%）｜"
                    f"空调：{HVAC_MODE_ZH.get(home.hvac_mode, home.hvac_mode)}({home.hvac_target_c:.1f}°C)｜"
                    f"窗户：{WINDOW_STATE_ZH.get(home.window_state, home.window_state)}｜"
                    f"体感：{COMFORT_ZH_MAP.get(home.climate_comfort, home.climate_comfort)}"
                    + (f"｜雨露={home.wetness:.0f}%" if home.wetness >= 5.0 else "")
                ),
                f"整洁度：{home.tidiness}"
                + (f"（待收：{'、'.join(home.clutter_items)}）" if home.clutter_items else ""),
                f"角落长期摆件（{len(placed)}）："
                + ("；".join(f"{HOME_CORNERS.get(p.location, {}).get('short', p.location)}·{p.display_name}({p.provenance})" for p in placed[:6]) or "暂无"),
                f"茶水角小冰箱储备（{len(pantry)}种）："
                + ("；".join(f"{p.display_name}(余{p.servings_remaining}/{p.servings_total}份, {p.event_id})" for p in pantry[:6]) or "暂无"),
            ]
            return "\n".join(lines)
        if act == "check_pantry":
            pantry = self.store.get_pantry_items()
            if not pantry:
                return "茶水角小冰箱暂时空空的，没有常备水或小零食。"
            return "\n".join(
                f"- {p.display_name}：还剩 {p.servings_remaining}/{p.servings_total} 份（id={p.event_id}，{p.provenance}）"
                for p in pantry
            )
        if act in {"move_corner", "do_ritual"}:
            c = (corner or home.current_corner).strip().lower()
            if c not in HOME_CORNERS:
                return f"未知角落 `{corner}`；可选：{', '.join(HOME_CORNERS.keys())}。"
            nxt = HomeSpaceEngine.move_corner(home, c, activity=_sanitize_untrusted(activity, 50), now=now_ts)
            self.store.save_home_state(nxt)
            self.space_gm.rebuild_projections(now=now_ts)
            c_name = HOME_CORNERS[c]["name"]
            return f"已走到{c_name}：{nxt.activity}。"
        if act == "set_hvac":
            nxt = HomeSpaceEngine.set_hvac(home, hvac_mode or "auto", hvac_target_c, now=now_ts)
            nxt = self.store.advance_home_state(now=now_ts) if False else nxt
            self.store.save_home_state(nxt)
            nxt2 = self.store.advance_home_state(now=now_ts)
            self.space_gm.rebuild_projections(now=now_ts)
            return f"已把室内空调调为「{HVAC_MODE_ZH.get(nxt2.hvac_mode, nxt2.hvac_mode)}」目标 {nxt2.hvac_target_c:.1f}°C（当前室内 {nxt2.indoor_temp_c:.1f}°C）。"
        if act == "set_window":
            nxt = HomeSpaceEngine.set_window(home, window_state or "closed", now=now_ts)
            self.store.save_home_state(nxt)
            nxt2 = self.store.advance_home_state(now=now_ts)
            self.space_gm.rebuild_projections(now=now_ts)
            return f"已将窗户设为「{WINDOW_STATE_ZH.get(nxt2.window_state, nxt2.window_state)}」（当前室内 {nxt2.indoor_temp_c:.1f}°C）。"
        return f"不支持的家务/角落动作 `{action}`；可选：check_room / check_pantry / move_corner / do_ritual / set_hvac / set_window。"

    def space_write_trace(
        self,
        *,
        content: str,
        trace_type: str = "diary",
        source_ref: str = "",
        scope_tag: str = "",
        scar_kind: str = "事实",
        level: str = "直接",
        default_scope: str = "#全局",
    ) -> str:
        text = (content or "").strip()
        if not text:
            return "写入失败：内容不能为空。"
        kind = (trace_type or "diary").strip().lower()
        if kind == "diary":
            now_ts = time.time()
            p = self.space_gm.append_diary_entry(text, now=now_ts)
            self.store.set_runtime_meta("last_diary_write_ts", str(now_ts))
            self.space_gm.rebuild_projections(now=now_ts)
            return f"已写进今天的生活日记（{p.name}）。"
        if kind == "scar":
            src = (source_ref or "").strip()
            if not src:
                return "写入刻痕失败：必须指明来源出处 `source_ref`（无源不入桶）。"
            scope = (scope_tag or default_scope or "#全局").strip()
            p = self.space_gm.append_scar_entry(
                content=text,
                source_ref=src,
                trace_type=scar_kind or "事实",
                level=level or "直接",
                scope_tag=scope,
            )
            self.space_gm.rebuild_projections()
            return f"已记下一条带源刻痕（域={scope}，出处={src}，文件={p.name}）。"
        return f"未知的记录类型 `{trace_type}`，请填 `diary` 或 `scar`。"

    def inner_thought_manage(
        self,
        *,
        op: str,
        content: str = "",
        urge_reason: str = "",
        thought_id: str = "",
        caller_is_admin: bool = True,
        caller_umo: str = "",
        caller_actor_id: str = "",
    ) -> str:
        action = (op or "").strip().lower()
        if action == "list":
            rows = self.store.get_thought_pool(limit=15)
            if not rows:
                return "当前念头池里空空的。"
            if not caller_is_admin:
                ext = [r for r in rows if str(r.get("source") or "") == "external_request"]
                if not ext:
                    return "现在没有外部转达待整理的诉求（角色私人内心念头仅本人可查看）。"
                return "\n".join(f"- {r['thought_id']}: {r['content']}" for r in ext[:8])
            return "\n".join(
                f"- {r['thought_id']}: {r['content']}（缘由：{r['urge_reason']}）"
                for r in rows
            )
        if action == "add":
            txt = _sanitize_untrusted((content or "").strip(), 120 if not caller_is_admin else 160)
            if not txt:
                return "添加念头失败：content 不能为空。"
            if not caller_is_admin:
                # External requests never masquerade as unbound inner "self" thoughts (anti prompt-injection loop)
                tid = self.store.add_thought(
                    thought_id=make_id("th"),
                    content=txt[:120],
                    urge_reason=f"来自外部会话的转达：{(urge_reason or '想对角色说的话')[:80]}",
                    source="external_request",
                    target_actor_id=str(caller_actor_id or "")[:64],
                    target_umo=str(caller_umo or "")[:120],
                    metadata={"origin_actor_id": str(caller_actor_id or ""), "origin_umo": str(caller_umo or "")},
                )
                self.space_gm.rebuild_projections()
                return f"已把这条想对角色说的话记下来转达（{tid}）。"
            tid = self.store.add_thought(
                thought_id=make_id("th"),
                content=txt[:160],
                urge_reason=(urge_reason or "心里突然冒出的念头")[:120],
                source="self",
            )
            self.space_gm.rebuild_projections()
            return f"已把念头放进念头池（{tid}）。"
        if action == "resolve":
            tid = (thought_id or "").strip()
            if not tid:
                return "消解念头失败：请提供 thought_id。"
            if not caller_is_admin:
                return "访客不能直接划掉角色的念头，请直接对她表达想法～"
            ok = self.store.resolve_thought(tid)
            self.space_gm.rebuild_projections()
            return f"已划掉念头 {tid}。" if ok else f"未找到活跃念头 {tid}。"
        return f"不支持的操作 `{op}`；可选：add / resolve / list。"

    def list_component_pack(self, keyword: str = "") -> str:
        return self.store.component_bridge().list_pack_recipes(keyword=keyword)

    def craft_component_pack(
        self,
        recipe_id: str,
        *,
        custom_name: str = "",
        custom_lore: str = "",
        craft_times: int = 1,
    ) -> str:
        if not bool(self._cfg_val("item_components_enabled", True)):
            return "组件物品灰测系统当前已在配置中关闭（item_components_enabled=False）。"
        ok, msg, meta = self.store.component_bridge().craft_pack(
            recipe_id=recipe_id,
            custom_name=_sanitize_untrusted(custom_name or "", 40),
            custom_lore=_sanitize_untrusted(custom_lore or "", 80),
            craft_times=max(1, min(64, int(craft_times or 1))),
            actor_id="self",
            actor_name="星澜" if not getattr(self, "persona_name", "") else self.persona_name,
        )
        if ok and self.space_gm is not None:
            try:
                self.space_gm.rebuild_projections()
            except Exception:
                pass
        return msg

    def recall_peer_context(
        self,
        *,
        target_query: str,
        current_umo: str,
        is_group: bool,
        is_admin_private: bool,
        limit: int = 5,
    ) -> str:
        q = (target_query or "").strip()
        if not q:
            return "请提供要查询的对方昵称、QQ号或群号。"

        lines: list[str] = []
        # 1. Local objective relation evidence
        rels = self.store.get_all_relations()
        for aid, info in rels.items():
            aliases = " ".join(info.get("别名") or [])
            if q == aid or q in str(info.get("称呼") or "") or q in aliases:
                lines.append(
                    f"[客观档案] {info.get('称呼')}({aid})：阶段={info.get('阶段')}，"
                    f"记录交互={info.get('交互')}次，投喂={info.get('投喂')}次"
                )

        # 2. Optional read-only bridge to LivingMemory (strictly mode=ro, privacy-scoped)
        lm_path = self.livingmemory_db_path
        if lm_path is not None and lm_path.is_file():
            try:
                uri = f"file:{lm_path.as_posix()}?mode=ro"
                con = sqlite3.connect(uri, uri=True, timeout=3.0)
                try:
                    # Documented policy (docs/architecture_v0.2.md:242 & operations_manual.md):
                    # privacy boundary is group-vs-private ("群场景绝不泄漏私聊秘密"); private DMs and
                    # autonomous cross-object lookup intentionally recall peer memories across sessions.
                    if is_group and not is_admin_private:
                        # Push group session + visibility filter into SQL WHERE BEFORE LIMIT so the group
                        # can actually find older matching group memories instead of being starved out by
                        # newer private-DM rows from the global top limit*3.
                        rows = con.execute(
                            """
                            SELECT text, metadata, updated_at
                            FROM documents
                            WHERE text LIKE ?
                              AND (json_extract(metadata, '$.source_session_id') = ?
                                   OR json_extract(metadata, '$.session_id') = ?)
                              AND COALESCE(json_extract(metadata, '$.visibility'), '') != 'private'
                              AND COALESCE(json_extract(metadata, '$.is_private'), 0) != 1
                            ORDER BY updated_at DESC
                            LIMIT ?
                            """,
                            (f"%{q}%", current_umo, current_umo, max(1, min(24, limit * 4))),
                        ).fetchall()
                    else:
                        rows = con.execute(
                            """
                            SELECT text, metadata, updated_at
                            FROM documents
                            WHERE text LIKE ?
                            ORDER BY updated_at DESC
                            LIMIT ?
                            """,
                            (f"%{q}%", max(1, min(24, limit * 4))),
                        ).fetchall()
                finally:
                    con.close()

                matched_lm = 0
                for text_val, meta_raw, _ in rows:
                    if matched_lm >= limit:
                        break
                    try:
                        meta = json.loads(meta_raw or "{}")
                    except Exception:
                        meta = {}
                    src_session = str(meta.get("source_session_id") or meta.get("session_id") or "")
                    # Enforce privacy boundary: in group chats NEVER leak other sessions' or private memories!
                    if is_group and not is_admin_private:
                        if src_session != current_umo:
                            continue
                        if str(meta.get("visibility") or "") == "private" or meta.get("is_private") in (True, 1, "1"):
                            continue
                    snippet = _sanitize_untrusted(str(text_val or ""), 140)
                    if snippet:
                        lines.append(f"[记忆参考] {snippet}")
                        matched_lm += 1
            except Exception as exc:
                lines.append(f"[记忆桥只读提示] 暂未读到外部库：{exc}")

        if not lines:
            return f"暂未找到关于「{q}」的档案或当前作用域允许的记忆线索。"
        return "\n".join(lines)

    def wardrobe_action(
        self,
        *,
        action: str,
        outfit_name: str = "",
        outfit_prompt: str = "",
        preset: str = "",
    ) -> str:
        act = (action or "").strip().lower()
        now_ts = time.time()
        w = self.store.advance_wardrobe_state(now=now_ts)
        cur = w.current_outfit()

        if act == "list_outfits":
            lines = [f"当前穿搭：**{cur.name}** (`{cur.outfit_id}`)"]
            for o in w.outfits:
                if not o.unlocked:
                    continue
                mark = "✓ 当前" if o.outfit_id == cur.outfit_id else "·"
                lines.append(f"{mark} {o.name}（{o.description_zh or o.outfit_prompt[:40]}）")
            return "\n".join(lines)

        if act == "change_outfit":
            if not outfit_name.strip():
                return "请指定要换上的穿搭名称（如：软绵海盐睡衣、星海常服、午后软针织开衫）。"
            ok, msg, _ = self.store.change_wardrobe_outfit(outfit_name, now=now_ts)
            return msg

        if act == "create_outfit":
            name = _sanitize_untrusted(outfit_name, 20)
            prompt_en = _sanitize_untrusted(outfit_prompt, 240)
            if not name or not prompt_en:
                return "新增穿搭失败：需要填写中文名称 outfit_name 与服饰描述 outfit_prompt。"
            preset_obj = OutfitPreset(
                outfit_id=make_id("outfit"),
                name=name,
                description_zh=name,
                outfit_prompt=prompt_en,
                image_gen_preset=(preset or "自拍").strip() or "自拍",
                unlocked=True,
                provenance="星澜自定穿搭",
                created_at=now_ts,
            )
            self.store.add_wardrobe_outfit(preset_obj)
            self.store.change_wardrobe_outfit(preset_obj.outfit_id, now=now_ts)
            return f"已在衣柜新增并换上「{name}」。"

        return f"不支持的衣柜操作 `{action}`；可选：list_outfits / change_outfit / create_outfit / take_home_photo。"

    async def take_home_photo(
        self,
        *,
        context: Any,
        event: Any | None = None,
        extra_prompt: str = "",
        preset: str = "",
        outfit_name: str = "",
        include_home_scene: bool = True,
        include_desk_props: bool = True,
        aspect_ratio: str = "3:4",
        unified_msg_origin: str | None = None,
        sender_id: str | None = None,
        group_id: str | None = None,
        is_admin: bool = False,
        caller_type: str = "user",
        wardrobe_sync_enabled: bool = True,
        cooldown_sec: float | None = 0.0,
    ) -> tuple[bool, str, list[str]]:
        """Render a scene-consistent home photo via official image-generation service or public_api."""
        now_cd = time.time()
        # cooldown_sec=0 (default direct call / WebUI) keeps unthrottled; LLM tool wrapper passes config cooldown explicitly.
        cd_sec = float(cooldown_sec or 0.0)
        if caller_type != "system" and cd_sec > 0:
            cd_key = str(sender_id or unified_msg_origin or "anonymous")
            eff_cd = cd_sec * (0.25 if is_admin else 1.0)
            last_t = self._photo_last_by_actor.get(cd_key, 0.0)
            if now_cd - last_t < eff_cd:
                remain = max(1, int(eff_cd - (now_cd - last_t)))
                return False, f"拍照太频繁啦，请 {remain} 秒后再试～", []
            self._photo_last_by_actor[cd_key] = now_cd
        img_svc = await require_service(
            context, "railgun19457/astrbot_plugin_image_generation", "image-generation", timeout=0
        )
        img_plugin = None
        api = None
        if img_svc is None:
            if context is None or not callable(getattr(context, "get_registered_star", None)):
                return False, "当前宿主不支持生图插件联动。", []
            meta = context.get_registered_star("astrbot_plugin_image_generation")
            if meta is None or not getattr(meta, "activated", False):
                return False, "生图插件 astrbot_plugin_image_generation 未启用。", []
            img_plugin = getattr(meta, "star_cls", None)
            api = getattr(img_plugin, "public_api", None)
            if api is None:
                return False, "生图插件尚未暴露 public_api。", []

        now_ts = time.time()
        wardrobe = self.store.advance_wardrobe_state(now=now_ts)
        override_outfit: OutfitPreset | None = None
        if outfit_name.strip():
            q = outfit_name.strip().lower()
            for o in wardrobe.outfits:
                if o.unlocked and (q == o.outfit_id.lower() or q in o.name.lower()):
                    override_outfit = o
                    break
        outfit = override_outfit or wardrobe.current_outfit()
        home = self.store.advance_home_state(now=now_ts)
        desk_items = [it for it in self.store.get_active_items() if it.location != "pantry"]

        if wardrobe_sync_enabled and bool(self._cfg_val("wardrobe_image_sync", True)):
            await WardrobeEngine.sync_to_image_generation_async(context, wardrobe)
        if img_svc is not None and callable(getattr(img_svc, "list_templates", None)):
            tpl_map = await img_svc.list_templates()
            personas_list = list(tpl_map.get("personas") or [])
            presets_list = list(tpl_map.get("presets") or [])
        else:
            if img_plugin is None and context is not None and callable(getattr(context, "get_registered_star", None)):
                _meta = context.get_registered_star("astrbot_plugin_image_generation")
                img_plugin = getattr(_meta, "star_cls", None) if _meta is not None else None
            cfg_mgr = getattr(img_plugin, "config_manager", None)
            personas_list = list((getattr(cfg_mgr, "personas", {}) or {}).keys())
            presets_list = list((getattr(cfg_mgr, "presets", {}) or {}).keys())

        persona_name = (
            WARDROBE_BASE_PERSONA_NAME
            if WARDROBE_BASE_PERSONA_NAME in personas_list
            else ("星澜" if "星澜" in personas_list else "")
        )
        chosen_preset = (preset or outfit.image_gen_preset or "自拍").strip()
        if chosen_preset and presets_list and chosen_preset not in presets_list:
            chosen_preset = "自拍" if "自拍" in presets_list else ""

        scene_prompt = WardrobeEngine.build_scene_prompt(
            wardrobe=wardrobe,
            home=home if include_home_scene else None,
            extra_prompt=_sanitize_untrusted(extra_prompt, 240),
            desk_items=desk_items if (include_home_scene and include_desk_props) else None,
            override_outfit=outfit,
            include_outfit=True,
            include_scene=bool(include_home_scene),
            include_props=bool(include_home_scene and include_desk_props),
        )
        gen_kw: dict[str, Any] = {
            "prompt": scene_prompt,
            "unified_msg_origin": unified_msg_origin,
            "source": "inner_habitat_wardrobe",
            "image_count": 1,
            "presets": chosen_preset or None,
            "personas": persona_name or None,
            "reference_image_sources": list(outfit.reference_images) if outfit.reference_images else None,
            "is_admin": is_admin,
            "sender_id": sender_id,
            "group_id": group_id,
            "caller_type": caller_type,
            "timeout_seconds": 120.0,
        }
        ar = (aspect_ratio or "").strip()
        if ar and ar != "不指定":
            gen_kw["aspect_ratio"] = ar
        try:
            if img_svc is not None:
                gen_res = await img_svc.generate_image_files(**gen_kw)
                ok_flag = bool(gen_res.get("ok", False))
                paths = [str(p) for p in (gen_res.get("paths") or []) if str(p).strip()]
                err = str(gen_res.get("error") or gen_res.get("message") or "生图失败")
            else:
                gen_res = await api.generate_image_files(**gen_kw)
                ok_flag = bool(getattr(gen_res, "ok", False))
                paths = [str(p) for p in (getattr(gen_res, "paths", None) or []) if str(p).strip()]
                err = str(getattr(gen_res, "error", "") or getattr(gen_res, "message", "生图失败"))
        except Exception as exc:
            return False, f"居家留影生成异常：{exc}", []

        if not ok_flag or not paths:
            return False, f"居家留影未生成成功：{err}", []
        if paths:
            self.store.record_wardrobe_photo(
                {
                    "path": paths[0],
                    "outfit_name": outfit.name,
                    "corner": home.current_corner,
                    "weather": home.weather,
                    "lighting": home.lighting,
                    "prompt_summary": _sanitize_untrusted(extra_prompt or home.activity, 80),
                    "ts": int(now_ts),
                }
            )
            if event is not None and callable(getattr(event, "get_extra", None)):
                pending = list(event.get_extra("_habitat_pending_images", []) or [])
                pending.extend(paths)
                event.set_extra("_habitat_pending_images", pending)

        return (
            True,
            f"已拍好生活照（穿搭：{outfit.name}｜角落：{HOME_CORNERS.get(home.current_corner, {}).get('name', home.current_corner)}｜天气：{home.weather}），图片将在本轮回复一并发送给对方。",
            paths,
        )

    def craft_list_or_check(self, *, action: str) -> str:
        act = (action or "").strip().lower()
        ingredients = self.store.get_ingredient_items()
        recipes = self.store.get_craft_recipes()
        if act == "check_ingredients":
            if not ingredients:
                return "原料储物箱目前空空的，还没有收到茶叶、面粉、贝壳等原料。"
            lines = ["原料储物箱当前存量："]
            for it in ingredients:
                tags = infer_ingredient_tags(it.display_name, (it.physical_props or {}).get("tags"))
                lines.append(
                    f"- {it.display_name}：余 {it.servings_remaining}/{it.servings_total} 份 "
                    f"(标签={','.join(tags)}，{it.provenance}，id={it.event_id})"
                )
            return "\n".join(lines)

        lines = ["当前可用的合成工坊配方："]
        for r in recipes:
            if not r.enabled:
                continue
            ok, _ = CraftingEngine.match_ingredients_for_recipe(r, ingredients)
            req_txt = " + ".join(f"{k}×{v}" for k, v in r.required_tags.items())
            mark = "【可制作】" if ok else "【缺材料】"
            lines.append(f"- {mark} {r.name} (`{r.recipe_id}`)：需要 {req_txt} → {r.output_item_name}")
        if bool(self._cfg_val("item_components_enabled", True)):
            lines.append("（另有扩展配方数据包：菜肴药膳/面点烘焙/自酿酒/鸡尾酒等支持标签原料与自定义菜名，可调用 craft_item(action='list_pack') 浏览、craft_item(action='craft_pack', recipe_id=...) 制作。）")
        return "\n".join(lines)

    async def render_craft_preview(
        self,
        *,
        context: Any,
        prompt_en: str,
        item_name: str,
        unified_msg_origin: str | None = None,
        sender_id: str | None = None,
        group_id: str | None = None,
        is_admin: bool = False,
        caller_type: str = "system",
    ) -> tuple[bool, str, str]:
        img_svc = await require_service(
            context, "railgun19457/astrbot_plugin_image_generation", "image-generation", timeout=0
        )
        api = None
        if img_svc is None:
            if context is None or not callable(getattr(context, "get_registered_star", None)):
                return False, "当前宿主不支持生图插件", ""
            meta = context.get_registered_star("astrbot_plugin_image_generation")
            if meta is None or not getattr(meta, "activated", False):
                return False, "生图插件未启用", ""
            api = getattr(getattr(meta, "star_cls", None), "public_api", None)
            if api is None:
                return False, "生图插件 public_api 未就绪", ""
        prompt = (prompt_en or "").strip() or (
            f"2D anime cozy still-life illustration of handmade {item_name} resting on a warm wooden coastal table, "
            "soft sunlight, clean crisp lineart, no text, no people"
        )
        try:
            gen_kw = {
                "prompt": prompt,
                "unified_msg_origin": unified_msg_origin,
                "source": "inner_habitat_craft",
                "image_count": 1,
                "aspect_ratio": "1:1",
                "is_admin": is_admin,
                "sender_id": sender_id,
                "group_id": group_id,
                "caller_type": caller_type,
                "timeout_seconds": 120.0,
            }
            if img_svc is not None:
                res = await img_svc.generate_image_files(**gen_kw)
                if res.get("ok") and res.get("paths"):
                    return True, "成品效果图已渲染完成", str(res["paths"][0])
                return False, str(res.get("error") or res.get("message") or "渲染失败"), ""
            res = await api.generate_image_files(**gen_kw)
            if getattr(res, "ok", False) and getattr(res, "paths", None):
                return True, "成品效果图已渲染完成", str(res.paths[0])
            return False, getattr(res, "error", "") or getattr(res, "message", "渲染失败"), ""
        except Exception as exc:
            return False, f"渲染异常：{exc}", ""

    async def craft_and_optionally_render(
        self,
        *,
        recipe_id: str = "auto",
        render_image: bool = False,
        share_in_reply: bool = False,
        context: Any = None,
        event: Any | None = None,
        unified_msg_origin: str | None = None,
        sender_id: str | None = None,
        group_id: str | None = None,
        is_admin: bool = False,
        caller_type: str = "system",
    ) -> tuple[bool, str, dict[str, Any]]:
        now_ts = time.time()
        ingredients = self.store.get_ingredient_items()
        recipes = self.store.get_craft_recipes()
        catalog = self.store.list_item_catalog()
        rid = (recipe_id or "auto").strip()

        chosen_recipe: CraftRecipe | None = None
        alloc: list[tuple[Any, int]] = []

        if rid.lower() == "auto":
            craftable = CraftingEngine.find_craftable_recipes(recipes, ingredients, catalog=catalog)
            if craftable:
                chosen_recipe, alloc = craftable[0]
            else:
                dyn = CraftingEngine.try_tag_free_craft(ingredients)
                if dyn is not None:
                    chosen_recipe, alloc = dyn
        else:
            q_low = rid.lower()
            target_r = next(
                (r for r in recipes if r.recipe_id.lower() == q_low or q_low in r.name.lower()),
                None,
            )
            if target_r is None:
                return False, f"未找到配方 `{recipe_id}`，可用 list_recipes 查看全部配方。", {}
            ok_m, alloc = CraftingEngine.match_ingredients_for_recipe(target_r, ingredients, catalog=catalog)
            if not ok_m:
                req_d = target_r.required_tags or target_r.min_values
                req_s = " + ".join(f"{k}×{v}" for k, v in req_d.items())
                return False, f"制作「{target_r.name}」的材料不足（需要：{req_s}）。", {}
            chosen_recipe = target_r

        if chosen_recipe is None or not alloc:
            return False, "当前原料不足以合成任何物品，先往原料储物箱补充些食材或小材料吧。", {}

        inherited_prof = CraftingEngine.compute_inherited_profile(chosen_recipe, alloc, catalog)

        deduct_pairs = [(it.event_id, qty) for it, qty in alloc]
        used_desc = "、".join(
            f"{it.sender_name}送的{it.display_name}×{qty}" for it, qty in alloc
        )
        ok_ded = self.store.deduct_ingredient_allocations(
            deduct_pairs,
            craft_note=f"用于合成 {chosen_recipe.output_item_name}",
            now=now_ts,
        )
        if not ok_ded:
            return False, "扣减原料失败，可能已被消耗。", {}

        img_path = ""
        img_note = ""
        if render_image:
            ok_img, img_msg, img_path = await self.render_craft_preview(
                context=context,
                prompt_en=chosen_recipe.image_prompt_en,
                item_name=chosen_recipe.output_item_name,
                unified_msg_origin=unified_msg_origin,
                sender_id=sender_id,
                group_id=group_id,
                is_admin=is_admin,
                caller_type=caller_type,
            )
            img_note = f"；成品效果图已渲染（{'将随本轮回复可选发出' if (ok_img and share_in_reply and event is not None) else img_msg}）"

        provenance = f"由星澜亲手合成（原料：{used_desc}）"
        ok_rec, eid = self.store.record_crafted_artifact(
            display_name=chosen_recipe.output_item_name,
            craft_kind=chosen_recipe.craft_kind,
            servings=chosen_recipe.output_servings,
            storable=chosen_recipe.output_storable,
            location=chosen_recipe.output_location,
            provenance=provenance,
            craft_image_path=img_path,
            item_profile=inherited_prof,
            now=now_ts,
        )

        # Unlock custom wardrobe outfit if recipe crafts wearable attire
        if ok_rec and chosen_recipe.craft_kind == "outfit" and chosen_recipe.unlock_outfit_prompt:
            new_outfit = OutfitPreset(
                outfit_id=f"craft_{chosen_recipe.recipe_id}",
                name=chosen_recipe.output_item_name,
                description_zh=chosen_recipe.description_zh,
                outfit_prompt=chosen_recipe.unlock_outfit_prompt,
                image_gen_preset="自拍",
                unlocked=True,
                provenance=provenance,
                created_at=now_ts,
            )
            self.store.add_wardrobe_outfit(new_outfit)

        if img_path and share_in_reply and event is not None and callable(getattr(event, "get_extra", None)):
            pending = list(event.get_extra("_habitat_pending_images", []) or [])
            pending.append(img_path)
            event.set_extra("_habitat_pending_images", pending)

        if ok_rec:
            self.store.apply_crafted_mood_ripple(chosen_recipe.output_item_name, inherited_prof, now=now_ts)

        self.space_gm.rebuild_projections(now=now_ts)
        return (
            True,
            f"亲手做好了「{chosen_recipe.output_item_name}」（×{chosen_recipe.output_servings}份 → {chosen_recipe.output_location}，id={eid}），消耗原料：{used_desc}{img_note}。",
            {"event_id": eid, "recipe_id": chosen_recipe.recipe_id, "craft_image_path": img_path, "inherited_profile": inherited_prof.to_dict()},
        )

    def craft_from_slots(
        self,
        *,
        slot_event_ids: list[str],
        now: float | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """Explicit 2~4 slot Don't-Starve style synthesis with physical inheritance."""
        now_ts = float(now if now is not None else time.time())
        if not slot_event_ids or len(slot_event_ids) < 2:
            return False, "请至少投入 2 件材料进行槽位合成。", {}
        ingredients = self.store.get_ingredient_items()
        by_id = {it.event_id: it for it in ingredients if it.servings_remaining > 0}
        counts: dict[str, int] = {}
        for eid in slot_event_ids[:4]:
            counts[eid] = counts.get(eid, 0) + 1
        alloc: list[tuple[Any, int]] = []
        for eid, q in counts.items():
            it = by_id.get(eid)
            if it is None or it.servings_remaining < q:
                return False, f"材料 `{eid}` 数量不足或已耗尽。", {}
            alloc.append((it, q))

        recipes = self.store.get_craft_recipes()
        catalog = self.store.list_item_catalog()
        chosen_recipe, inherited_prof, is_mishap = CraftingEngine.craft_from_slot_items(alloc, recipes, catalog)
        used_desc = "、".join(f"{it.display_name}×{q}" for it, q in alloc)
        ok_ded = self.store.deduct_ingredient_allocations(
            [(it.event_id, q) for it, q in alloc],
            craft_note=f"槽位合成 {chosen_recipe.output_item_name}",
            now=now_ts,
        )
        if not ok_ded:
            return False, "扣减槽位材料失败。", {}
        ok_rec, eid = self.store.record_crafted_artifact(
            display_name=chosen_recipe.output_item_name,
            craft_kind=chosen_recipe.craft_kind,
            servings=chosen_recipe.output_servings,
            storable=chosen_recipe.output_storable,
            location=chosen_recipe.output_location,
            provenance=f"星澜槽位手调（{used_desc}）",
            item_profile=inherited_prof,
            now=now_ts,
        )
        if ok_rec and not is_mishap:
            self.store.apply_crafted_mood_ripple(chosen_recipe.output_item_name, inherited_prof, now=now_ts)
        self.space_gm.rebuild_projections(now=now_ts)
        return (
            True,
            f"{'糟了，实验翻车做出了' if is_mishap else '成功调制出'}「{chosen_recipe.output_item_name}」（{inherited_prof.gm_reasoning}）",
            {"event_id": eid, "is_mishap": is_mishap, "inherited_profile": inherited_prof.to_dict()},
        )

    def play_board_game(
        self,
        *,
        action: str,
        game_type: str = "gomoku",
        move: str = "",
        mode: str = "",
        difficulty: str = "",
        bj_mode: str = "",
        bot_override_coord: str = "",
        player2_id: str = "",
        player2_name: str = "",
        umo: str = "space:local",
        actor_id: str = "10001",
        actor_name: str = "朋友",
        event: Any | None = None,
    ) -> tuple[bool, str, str]:
        """Execute a board/card game action, render Pillow PNG, and optionally attach it to event."""
        act = (action or "start_or_move").strip().lower()
        gt_raw = (game_type or "").strip().lower()
        if act == "rules":
            return True, get_rules_text(gt_raw if game_type else ""), ""
        if act == "history":
            stats = self.store.get_game_stats()
            hist = self.store.list_game_history(limit=8)
            lines = [
                f"【棋牌战绩统计】总计 {stats['played']} 局（玩家胜 {stats['player_wins']} / AI胜 {stats['bot_wins']} / 平 {stats['draws']} / PVP {stats.get('pvp_finished', 0)}）"
            ]
            for h in hist:
                gt_n = {"gomoku": "五子棋", "reversi": "黑白棋", "blackjack": "21点"}.get(h.get("game_type", ""), h.get("game_type", ""))
                lines.append(f"- [{h.get('time_str', '')}] {gt_n} ({h.get('status', '')}) · {h.get('opponent_name', '朋友')} | {h.get('summary', '')}")
            if not hist:
                lines.append("- （暂无已完结的历史对局记录）")
            return True, "\n".join(lines), ""

        gt = (
            "reversi"
            if gt_raw in {"reversi", "othello", "黑白棋"}
            else ("blackjack" if gt_raw in {"blackjack", "21点", "二十一点", "牌桌"} else "gomoku")
        )

        render_dir = self.store.db_path.parent / "game_renders"
        existing = self.store.get_game_session(umo, gt) if game_type else self.store.get_active_game_for_umo(umo)
        if act == "status" and not game_type and existing is not None:
            gt = existing.game_type
        snap = self.store.get_committed_snapshot()
        mood_txt = snap.mood_summary_text or ""
        slow_dirs = [str(x.get("direction") or "") for x in (snap.slow_mood or []) if isinstance(x, dict)]

        mv = (move or "").strip()
        mv_low = mv.lower()

        # Infer mode / difficulty / bj_mode shortcuts from move string for % commands
        eff_mode = (mode or "").strip().lower()
        eff_diff = (difficulty or "hard").strip().lower()
        eff_bj = (bj_mode or "").strip().lower()
        lobby_only = False
        force_restart = act in {"restart", "new"} or mv_low in {"重开", "新局", "重新开始", "new", "restart"}

        if mv_low in {"星澜", "角色", "单人", "ai", "vs_xinglan", "vs_companion"}:
            eff_mode, force_restart, mv = "vs_xinglan", True, ""
        elif mv_low.startswith("脚本"):
            eff_mode, force_restart = "vs_bot", True
            sub_d = mv_low.replace("脚本", "").strip()
            if sub_d in {"普通", "normal"}:
                eff_diff = "normal"
            elif sub_d in {"大师", "master"}:
                eff_diff = "master"
            elif sub_d in {"进阶", "hard"}:
                eff_diff = "hard"
            mv = ""
        elif mv_low in {"普通", "normal"}:
            eff_mode, eff_diff, force_restart, mv = "vs_bot", "normal", True, ""
        elif mv_low in {"进阶", "hard"}:
            eff_mode, eff_diff, force_restart, mv = "vs_bot", "hard", True, ""
        elif mv_low in {"大师", "master"}:
            eff_mode, eff_diff, force_restart, mv = "vs_bot", "master", True, ""
        elif mv_low in {"摆擂", "pvp", "对战", "群友"}:
            eff_mode, force_restart, mv = "pvp", True, ""
        elif mv_low in {"1v1", "单挑", "solo"} and gt == "blackjack":
            eff_bj, lobby_only, force_restart, mv = "solo_1v1", False, True, ""
        elif mv_low in {"多人", "multi", "坐庄", "星澜坐庄"} and gt == "blackjack":
            eff_bj, lobby_only, force_restart, mv = "multi_xinglan_dealer", True, True, ""
        elif mv_low in {"抽庄", "gm", "gm抽庄", "星澜发牌"} and gt == "blackjack":
            eff_bj, lobby_only, force_restart, mv = "multi_gm_player_dealer", True, True, ""
        elif mv_low in {"状态", "status", "盘面", "查看"}:
            act, mv = "status", ""
        elif mv_low in {"历史", "战绩", "history"}:
            return self.play_board_game(action="history", game_type=gt, umo=umo)
        elif act == "start":
            if eff_mode == "pvp" and existing is not None and existing.status == "waiting_p2":
                force_restart = False
            elif gt == "blackjack" and eff_bj and existing is not None and existing.status == "lobby":
                force_restart = False
            else:
                force_restart = True
        elif eff_mode == "pvp" and act == "start_or_move" and not mv and (existing is None or existing.status != "waiting_p2"):
            force_restart = True

        if act == "hint" or mv_low in {"提示", "求助", "hint"}:
            if existing is None or existing.status not in {"playing", "waiting_p2", "lobby"}:
                return False, "当前还没有进行中的对局哦，先开一局再来问提示吧~", ""
            self._attach_game_img(event, existing.last_image_path)
            hint_msg = GameCornerEngine.get_hint(existing, mood_summary=mood_txt, slow_dirs=slow_dirs)
            return True, hint_msg, existing.last_image_path

        default_mode = eff_mode or "vs_xinglan"
        default_bj = eff_bj or "solo_1v1"

        if force_restart:
            sess, msg = GameCornerEngine.start_game(
                umo=umo,
                game_type=gt,
                opponent_id=actor_id,
                opponent_name=_sanitize_untrusted(actor_name, 20) or "朋友",
                render_dir=render_dir,
                mode=default_mode,
                difficulty=eff_diff,
                bj_mode=default_bj,
                player2_id=player2_id,
                player2_name=_sanitize_untrusted(player2_name, 20),
                lobby_only=lobby_only,
            )
            self.store.save_game_session(sess)
            self._attach_game_img(event, sess.last_image_path)
            return True, msg, sess.last_image_path

        if act == "status":
            if existing is None:
                return False, f"当前会话还没有开启的 {gt} 对局，先发送开局吧~", ""
            self._attach_game_img(event, existing.last_image_path)
            return True, f"当前 {gt} 状态：{existing.status}｜{existing.state.get('last_note', '')}", existing.last_image_path

        if existing is None or existing.status not in {"playing", "waiting_p2", "lobby"}:
            sess, start_msg = GameCornerEngine.start_game(
                umo=umo,
                game_type=gt,
                opponent_id=actor_id,
                opponent_name=_sanitize_untrusted(actor_name, 20) or "朋友",
                render_dir=render_dir,
                mode=default_mode,
                difficulty=eff_diff,
                bj_mode=default_bj,
                player2_id=player2_id,
                player2_name=_sanitize_untrusted(player2_name, 20),
                lobby_only=lobby_only,
            )
            if not mv or act == "start":
                self.store.save_game_session(sess)
                self._attach_game_img(event, sess.last_image_path)
                return True, start_msg, sess.last_image_path
            existing = sess

        if not mv:
            self._attach_game_img(event, existing.last_image_path)
            return True, f"对局正在进行中：{existing.state.get('last_note', '')}", existing.last_image_path

        ok_mv, msg_mv, updated = GameCornerEngine.apply_move(
            existing,
            move=mv,
            actor_id=actor_id,
            actor_name=_sanitize_untrusted(actor_name, 20) or "朋友",
            render_dir=render_dir,
            mood_summary=mood_txt,
            bot_override_coord=bot_override_coord,
        )
        self.store.save_game_session(updated)
        self._attach_game_img(event, updated.last_image_path)
        if ok_mv and actor_id and actor_id not in {"webui_player", "guest", "self"}:
            self.store.record_relation_game_or_craft(actor_id, kind="game_play")

        if ok_mv and updated.status in {"player_win", "bot_win", "draw", "finished"}:
            stats = self.store.record_game_outcome(updated.status)
            gt_zh = {"gomoku": "五子棋", "reversi": "黑白棋", "blackjack": "21点"}.get(gt, gt)
            self.store.record_game_history(
                {
                    "game_type": gt,
                    "mode": str((updated.state or {}).get("mode") or (updated.state or {}).get("bj_mode") or ""),
                    "status": updated.status,
                    "opponent_name": updated.opponent_name,
                    "p2_name": str((updated.state or {}).get("p2_name") or ""),
                    "umo": umo,
                    "summary": msg_mv,
                    "ts": time.time(),
                }
            )
            self.space_gm.append_timeline_event(
                SpaceEvent(
                    event_id=make_id("game"),
                    ts=time.time(),
                    kind="self",
                    actor_id=actor_id or "guest",
                    actor_name=actor_name or "朋友",
                    source_umo=umo,
                    trust_tier="member",
                    item_key=f"game_{gt}",
                    display_name=f"{gt_zh}({updated.status})",
                    payload={"raw_text": msg_mv, "stats": stats},
                    idempotency_key=make_id("idem_game"),
                )
            )
            if updated.status == "player_win":
                self.store.upsert_peer_context(
                    umo=umo,
                    actor_id=actor_id,
                    other_intent_tom=f"刚刚在{gt_zh}赢了自己一局",
                    stance_hint="不服气想赢回来，带点傲娇胜负欲",
                    last_expectation="",
                    open_loops=[{"summary": f"刚在{gt_zh}输给{actor_name or '对方'}，下回有机会再讨教一盘"}],
                )
        return ok_mv, msg_mv, updated.last_image_path

    @staticmethod
    def _attach_game_img(event: Any | None, img_path: str) -> None:
        if event is not None and img_path and callable(getattr(event, "get_extra", None)):
            pending = list(event.get_extra("_habitat_pending_images", []) or [])
            if img_path not in pending:
                pending.append(img_path)
            event.set_extra("_habitat_pending_images", pending)

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

try:
    from ..core.home_space import HOME_CORNERS, PLACEABLE_SURFACES, HomeSpaceEngine
    from ..core.memory_field import MemoryFieldStore
    from ..core.models import make_id
    from ..core.space_gm import SpaceGM, _sanitize_untrusted
    from ..core.wardrobe import (
        WARDROBE_BASE_PERSONA_NAME,
        OutfitPreset,
        WardrobeEngine,
    )
except ImportError:  # pragma: no cover - direct package-root import fallback
    from core.home_space import HOME_CORNERS, PLACEABLE_SURFACES, HomeSpaceEngine  # type: ignore[no-redef]
    from core.memory_field import MemoryFieldStore  # type: ignore[no-redef]
    from core.models import make_id  # type: ignore[no-redef]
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
    ) -> None:
        self.store = store
        self.space_gm = space_gm
        self.livingmemory_db_path = livingmemory_db_path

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
        valid = {"eat", "drink", "place", "store_pantry", "tidy", "store", "discard", "inspect"}
        if act not in valid:
            return f"不支持的空间动作 `{action}`；可选：{', '.join(sorted(valid))}。"
        _, msg = self.space_gm.consume_item_via_actor(
            action=act,
            target_event_id=target_event_id,
            target_surface=target_surface,
            portions=max(1, int(portions or 1)),
            note=_sanitize_untrusted(note, 100),
        )
        return msg

    def home_action(
        self,
        *,
        action: str,
        corner: str = "",
        activity: str = "",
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
        return f"不支持的家务/角落动作 `{action}`；可选：check_room / check_pantry / move_corner / do_ritual。"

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
    ) -> str:
        action = (op or "").strip().lower()
        if action == "list":
            rows = self.store.get_thought_pool(limit=15)
            if not rows:
                return "当前念头池里空空的。"
            return "\n".join(
                f"- {r['thought_id']}: {r['content']}（缘由：{r['urge_reason']}）"
                for r in rows
            )
        if action == "add":
            txt = (content or "").strip()
            if not txt:
                return "添加念头失败：content 不能为空。"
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
            ok = self.store.resolve_thought(tid)
            self.space_gm.rebuild_projections()
            return f"已划掉念头 {tid}。" if ok else f"未找到活跃念头 {tid}。"
        return f"不支持的操作 `{op}`；可选：add / resolve / list。"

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
                    rows = con.execute(
                        """
                        SELECT text, metadata, updated_at
                        FROM documents
                        WHERE text LIKE ?
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (f"%{q}%", max(1, min(12, limit * 3))),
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
        unified_msg_origin: str | None = None,
        sender_id: str | None = None,
        group_id: str | None = None,
        is_admin: bool = False,
        caller_type: str = "user",
    ) -> tuple[bool, str, list[str]]:
        """Render a scene-consistent home photo via astrbot_plugin_image_generation.public_api."""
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

        # Ensure dress-free base persona exists when synced; else safely fallback to '星澜'
        WardrobeEngine.sync_to_image_generation(context, wardrobe)
        cfg_mgr = getattr(img_plugin, "config_manager", None)
        personas_map = getattr(cfg_mgr, "personas", {}) if cfg_mgr is not None else {}
        persona_name = (
            WARDROBE_BASE_PERSONA_NAME
            if WARDROBE_BASE_PERSONA_NAME in personas_map
            else ("星澜" if "星澜" in personas_map else "")
        )
        chosen_preset = (preset or outfit.image_gen_preset or "自拍").strip()
        if chosen_preset and getattr(cfg_mgr, "presets", None) and chosen_preset not in cfg_mgr.presets:
            chosen_preset = "自拍" if "自拍" in cfg_mgr.presets else ""

        scene_prompt = WardrobeEngine.build_scene_prompt(
            wardrobe=wardrobe,
            home=home,
            extra_prompt=_sanitize_untrusted(extra_prompt, 200),
            desk_items=desk_items,
            override_outfit=outfit,
        )
        try:
            gen_res = await api.generate_image_files(
                prompt=scene_prompt,
                unified_msg_origin=unified_msg_origin,
                source="inner_habitat_wardrobe",
                image_count=1,
                presets=chosen_preset or None,
                personas=persona_name or None,
                reference_image_sources=list(outfit.reference_images) if outfit.reference_images else None,
                is_admin=is_admin,
                sender_id=sender_id,
                group_id=group_id,
                caller_type=caller_type,
                timeout_seconds=120.0,
            )
        except Exception as exc:
            return False, f"居家留影生成异常：{exc}", []

        if not getattr(gen_res, "ok", False) or not getattr(gen_res, "paths", None):
            err = getattr(gen_res, "error", "") or getattr(gen_res, "message", "生图失败")
            return False, f"居家留影未生成成功：{err}", []

        paths = [str(p) for p in gen_res.paths if str(p).strip()]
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

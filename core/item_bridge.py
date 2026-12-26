"""Data Components 物品系统 SQLite 存储桥接层（自用分支灰测 v0.25.5-alpha）。

核心职责：
- 以现有 SSOT `items_state` 行为物理堆叠（`stack_uid = items_state.item_id`），物化全量组件存 `stack_json`、
  组件规范哈希存 `stack_hash`、正式展示槽存 `placed_slot` 三列（由 `memory_field` 增量迁移自动补列）。
- `item_provenance` 批次表记录送礼者/赠送时间/来源类别，按 `(received_at, prov_id)` FIFO 结算消耗量与赠礼心意；
  溯源永不进组件（`ItemStack` 层硬校验），展示串按剩余批次派生，绝不拼接脏字符串。
- 通过 `compute_gift_credit` 等原防刷纯函数结算赠礼（管理员不豁免），同一批次只入账一次（`gift_credited` 列）。
- Curios 饰品（裸槽 + 美容位）与 `wardrobe:` 衣橱叠穿层统一引用 `stack_uid`（穿戴零物品复制），原子事务持久化 `EquipState`。
- `mood_aura` 光环只统计正式摆在 `placed_slot` 且未收进仓库的家具，同组取最大，桥接 `apply_direct_effects` 写入状态系统。
- 配方数据包（`data/item_components`）与 `RecipeBook` / `plan_craft` 对接：标签匹配、工具耐久、smithing、special 烹饪酿酒。
"""
from __future__ import annotations

import json
import copy
import hashlib
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .item_components import (
    ItemComponentRegistry,
    ItemDefinition,
    ItemStack,
    find_datapack_item_by_name,
    normalize_tag,
)

DATA_PACK_DIR = Path(__file__).resolve().parent.parent / "data" / "item_components"

PROVENANCE_DDL = """
CREATE TABLE IF NOT EXISTS item_provenance (
    prov_id INTEGER PRIMARY KEY AUTOINCREMENT,
    stack_uid TEXT NOT NULL,
    origin_actor_id TEXT NOT NULL DEFAULT '',
    origin_name TEXT NOT NULL DEFAULT '',
    origin_kind TEXT NOT NULL DEFAULT 'gift',
    source_umo TEXT NOT NULL DEFAULT '',
    received_at REAL NOT NULL,
    qty_total INTEGER NOT NULL DEFAULT 1,
    qty_remaining INTEGER NOT NULL DEFAULT 1,
    gift_credited INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_item_prov_stack ON item_provenance(stack_uid, received_at, prov_id);
"""

# 组件改送入仓/非正式位置（光环关闭）
AURA_OFF_LOCATIONS = {"vault", "dimension_vault", "pantry", "fridge", "trash", "archived", "bag", "inventory"}
VALID_DISPLAY_SURFACES = {"windowsill", "shelf", "desk", "tea_corner", "bed_nook"}


def _safe_slug(text: str, limit: int = 40) -> str:
    s = "".join(ch.lower() if (ch.isalnum() and ord(ch) < 128) else "_" for ch in str(text or "")).strip("_")
    while "__" in s:
        s = s.replace("__", "_")
    return (s or "item")[:limit]


def _normalize_forge_recipe_type(raw: Any) -> str:
    from .item_recipes import RECIPE_TYPE_SHAPELESS

    s = str(raw or "").strip().lower()
    if s in {
        "", "shapeless", "craft", "shaped", "crafting",
        "crafting_shapeless", "minecraft:crafting_shapeless", "ihh:shapeless",
    }:
        return RECIPE_TYPE_SHAPELESS
    raise ValueError(f"自定义造物工坊配方暂支持无序合成类型 shapeless（也接受 craft/shaped），不支持 `{raw}`")


def _summarize_custom_components(dc: dict[str, Any]) -> str:
    parts: list[str] = []
    food = dc.get("ihh:food")
    if isinstance(food, dict):
        parts.append(f"可食用（饱腹约 {float(food.get('nutrition', 0.0) or 0.0):.2f}）")
    ph = dc.get("ihh:pharma")
    if isinstance(ph, dict):
        pk = ph.get("pk") if isinstance(ph.get("pk"), dict) else {}
        pk_labels = {
            "satiety": "饱腹", "sugar": "甜暖糖分", "warm_comfort": "温养暖身",
            "hydration": "润喉补水", "caffeine": "咖啡因提神", "alcohol": "微醺酒意",
            "theanine": "茶氨酸宁神", "spice": "辛香暖意",
        }
        pk_txt = "、".join(f"{pk_labels.get(k, k)} {float(v):.2f}" for k, v in list(pk.items())[:4] if isinstance(v, (int, float)))
        parts.append("药理调理（" + (pk_txt or "温和载荷") + "）")
    mood = dc.get("ihh:mood_effects")
    if isinstance(mood, dict) and mood:
        parts.append("情绪涟漪（" + "、".join(str(k) for k in list(mood.keys())[:3]) + "）")
    if dc.get("ihh:brew"):
        parts.append("酒饮风味")
    if dc.get("ihh:mood_aura"):
        parts.append("摆放展示光环")
    if dc.get("ihh:equippable"):
        parts.append("可穿戴配饰")
    if dc.get("ihh:lore"):
        parts.append("附风味手记")
    return " + ".join(parts[:4]) if parts else "基础组件特性已写入"


class ComponentItemBridge:
    """Per-MemoryFieldStore bridge (store._lock is RLock; internal *_conn helpers never open nested transactions)."""

    def __init__(self, store: Any):
        self.store = store
        self._registry: ItemComponentRegistry | None = None
        self._recipe_book: Any = None
        self._slot_config: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Datapack registry / recipes loading (fresh per store instance; reloadable)
    # ------------------------------------------------------------------
    def get_registry(self) -> ItemComponentRegistry:
        if self._registry is None:
            self._registry = self._build_registry()
        return self._registry

    def _build_registry(self) -> ItemComponentRegistry:
        reg = ItemComponentRegistry()
        if DATA_PACK_DIR.is_dir():
            try:
                reg.load_directory(DATA_PACK_DIR)
            except Exception:
                pass
        return reg

    def get_recipe_book(self):
        if self._recipe_book is None:
            from .item_recipes import RecipeBook, builtin_recipe_entries, RecipeEntry

            reg = self.get_registry()
            entries = [RecipeEntry.from_dict(d) for d in builtin_recipe_entries()]
            rb = RecipeBook(recipes=entries, registry=reg)
            rdir = DATA_PACK_DIR / "recipes"
            if rdir.is_dir():
                rb.load_directory(rdir)
            self._recipe_book = rb
        return self._recipe_book

    def get_slot_config(self) -> dict[str, Any]:
        if self._slot_config is None:
            from .item_equip import load_slot_config

            self._slot_config = load_slot_config(DATA_PACK_DIR / "curios" / "slots.json")
        return self._slot_config

    def reload_datapacks(self) -> dict[str, int]:
        self._registry = self._build_registry()
        self._recipe_book = None
        self._slot_config = None
        rb = self.get_recipe_book()
        return {"items": len(self.get_registry().all_ids()), "recipes": len(rb)}

    # ------------------------------------------------------------------
    # Custom component item forge workshop (strictly scoped to ihh:custom_*)
    # ------------------------------------------------------------------
    def normalize_custom_item_id(self, raw: str, fallback_name: str = "") -> str:
        raw_s = str(raw or "").strip()
        fb_s = str(fallback_name or "").strip()
        text = raw_s or fb_s or "item"
        core = text
        if ":" in core and core.split(":", 1)[0].strip().lower() in {"ihh", "mc", "minecraft", "custom"}:
            core = core.split(":", 1)[1]
        core = core.strip()
        if core.lower().startswith("custom_"):
            core_body = core[len("custom_"):].strip()
        else:
            core_body = core

        if core_body and re.fullmatch(r"[a-zA-Z0-9_]+", core_body):
            body_slug = core_body.lower().strip("_") or "item"
        elif core_body and all(ord(ch) < 128 for ch in core_body):
            body_slug = _safe_slug(core_body, limit=48)
        else:
            hash_src = (core_body or text).strip() or "item"
            body_slug = "u" + hashlib.sha1(hash_src.encode("utf-8")).hexdigest()[:10]

        item_id = f"ihh:custom_{body_slug}"
        reg = self.get_registry()
        suffix = 2
        while True:
            existing = reg.get(item_id)
            if existing is not None and not item_id.startswith("ihh:custom_"):
                item_id = f"ihh:custom_{body_slug}_{suffix}"
                suffix += 1
                continue
            break
        return item_id

    def validate_custom_component_spec(self, params: dict[str, Any]) -> tuple[bool, str]:
        from .item_components import (
            BUILTIN_COMPONENT_SPECS,
            ComponentValidationError,
            normalize_component_id,
            validate_components_map,
        )
        from .item_recipes import RecipeEntry

        if not isinstance(params, dict):
            return False, "造物参数必须是字典（dict）。"
        display_name = str(params.get("display_name") or "").strip()
        if not display_name:
            return False, "display_name（物品显示名）不能为空。"
        if len(display_name) > 40:
            return False, f"display_name 过长（{len(display_name)} 字），请控制在 40 字以内。"

        raw_components = params.get("components")
        if not isinstance(raw_components, dict) or not raw_components:
            return False, "components 必须是非空组件字典。"

        reg = self.get_registry()
        allowed_keys = set(BUILTIN_COMPONENT_SPECS.keys())
        allowed_keys.add('ihh:utility')
        for d in reg.definitions():
            if not d.item_id.startswith("ihh:custom_"):
                allowed_keys.update(d.default_components.keys())

        norm_components: dict[str, Any] = {}
        for raw_k, val in raw_components.items():
            try:
                cid = normalize_component_id(str(raw_k))
            except Exception as exc:
                return False, f"组件键 {raw_k!r} 无法规范化：{exc}"
            if cid not in allowed_keys:
                return False, f"不支持的未知组件键 `{raw_k}`（规范名 `{cid}`）；仅允许已注册的合法组件键。"
            if val is None:
                return False, f"组件 `{cid}` 的值不能为 None（自定义物品默认组件须给出具体值）。"
            norm_components[cid] = val

        try:
            validated_map = validate_components_map(norm_components)
            item_id_preview = self.normalize_custom_item_id(str(params.get("item_id") or ""), display_name)
            definition = ItemDefinition(item_id=item_id_preview, default_components=validated_map)
            _stack = ItemStack(item_id=item_id_preview, count=1).materialize(definition)
        except ComponentValidationError as exc:
            return False, f"组件数值或类型不合法：{exc}"
        except Exception as exc:
            return False, f"组件定义校验失败：{exc}"

        recipe = params.get("recipe")
        if recipe is not None:
            if not isinstance(recipe, dict):
                return False, "recipe 若提供必须是字典（dict）。"
            ingredients = recipe.get("ingredients")
            if not isinstance(ingredients, list) or not ingredients:
                return False, "recipe.ingredients 必须是非空原料列表。"
            for idx, ing in enumerate(ingredients):
                if not isinstance(ing, dict):
                    return False, f"第 {idx + 1} 个原料必须是包含 item 或 tag 的字典。"
                item_ref = str(ing.get("item") or "").strip()
                tag_ref = str(ing.get("tag") or "").strip()
                if item_ref and (item_ref.startswith("#") or item_ref.startswith("tag:")):
                    tag_ref = tag_ref or item_ref
                    item_ref = ""
                if not item_ref and not tag_ref:
                    return False, f"第 {idx + 1} 个原料必须提供非空 item 或 tag。"
                cnt = ing.get("count", 1)
                if isinstance(cnt, bool) or not isinstance(cnt, int) or cnt < 1:
                    return False, f"第 {idx + 1} 个原料的 count 必须是 ≥1 的整数。"
                if item_ref:
                    if item_ref == item_id_preview:
                        return False, f"配方不能自引用产物自身 `{item_id_preview}`。"
                    if not item_ref.startswith("ihh:") or reg.get(item_ref) is None:
                        return False, f"配方原料物品 `{item_ref}` 无效：须为 `ihh:` 命名空间且已存在于物品注册表。"
            rc = recipe.get("result_count", 1)
            if isinstance(rc, bool) or not isinstance(rc, int) or not (1 <= rc <= 64):
                return False, "recipe.result_count 必须是 1~64 之间的整数。"
            try:
                rtype = _normalize_forge_recipe_type(recipe.get("type"))
                recipe_id = str(recipe.get("recipe_id") or f"ihh:custom_recipe_{item_id_preview.split(':', 1)[1]}").strip()
                RecipeEntry.from_dict({
                    "recipe_id": recipe_id,
                    "type": rtype,
                    "ingredients": ingredients,
                    "result_item": item_id_preview,
                    "result_count": rc,
                    "name": display_name,
                })
            except Exception as exc:
                return False, f"配方结构解析失败：{exc}"

        return True, f"组件与配方参数校验通过（物品 `{display_name}`，共 {len(validated_map)} 项组件）。"

    def forge_custom_component_item(self, params: dict[str, Any]) -> tuple[bool, str, dict]:
        from .item_recipes import CraftInput, RecipeEntry, plan_craft

        ok_v, reason_v = self.validate_custom_component_spec(params)
        if not ok_v:
            return False, reason_v, {}

        display_name = str(params.get("display_name") or "").strip()
        item_id = self.normalize_custom_item_id(str(params.get("item_id") or ""), display_name)
        slug = item_id.split(":", 1)[1]
        reg = self.get_registry()
        existing_def = reg.get(item_id)
        if existing_def is not None and not item_id.startswith("ihh:custom_"):
            return False, f"拒绝覆盖官方非自定义物品 `{item_id}`。", {}
        if existing_def is not None and params.get("overwrite") is False:
            return False, f"自定义物品 `{item_id}` 已存在，且本次参数指定 overwrite=False，未执行覆盖。", {}

        raw_dc = copy.deepcopy(dict(params.get("components") or {}))
        if "ihh:item_name" not in raw_dc and "item_name" not in raw_dc:
            raw_dc["ihh:item_name"] = display_name
        raw_dc["ihh:item_name"] = display_name
        recipe = params.get("recipe") if isinstance(params.get("recipe"), dict) else None
        if recipe is not None:
            norm_dc_tmp = ItemDefinition(item_id=item_id, default_components=raw_dc).default_components
            if "ihh:tool" not in norm_dc_tmp and "ihh:max_stack_size" not in norm_dc_tmp:
                raw_dc["ihh:max_stack_size"] = 16
        item_def_obj = ItemDefinition(item_id=item_id, default_components=raw_dc)
        dc_final = item_def_obj.default_components

        recipe_dict: dict[str, Any] | None = None
        recipe_id = ""
        if recipe is not None:
            recipe_id = str(recipe.get("recipe_id") or f"ihh:custom_recipe_{slug}").strip()
            recipe_dict = {
                "recipe_id": recipe_id,
                "type": _normalize_forge_recipe_type(recipe.get("type")),
                "ingredients": copy.deepcopy(list(recipe.get("ingredients") or [])),
                "result_item": item_id,
                "result_count": int(recipe.get("result_count", 1) or 1),
                "name": display_name,
            }
            RecipeEntry.from_dict(recipe_dict)

        def_dir = DATA_PACK_DIR / "definitions" / "custom"
        rec_dir = DATA_PACK_DIR / "recipes" / "custom"
        def_path = def_dir / f"{slug}.json"
        rec_path = rec_dir / f"{slug}.json"
        targets = [def_path] + ([rec_path] if recipe_dict is not None else [])
        backups: dict[Path, bytes | None] = {p: (p.read_bytes() if p.exists() else None) for p in targets}

        try:
            def_dir.mkdir(parents=True, exist_ok=True)
            def_path.write_text(
                json.dumps({"definitions": [item_def_obj.to_dict()]}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if recipe_dict is not None:
                rec_dir.mkdir(parents=True, exist_ok=True)
                rec_path.write_text(
                    json.dumps({"recipes": [recipe_dict]}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            self.reload_datapacks()
            reg_after = self.get_registry()
            if reg_after.get(item_id) is None:
                raise RuntimeError("热重载后物品注册表中未找到新写入的定义。")

            if recipe_dict is not None:
                rb_after = self.get_recipe_book()
                loaded_rec = rb_after.get(recipe_id)
                if loaded_rec is None:
                    raise RuntimeError(f"热重载后配方书未找到配方 `{recipe_id}`。")
                check_inputs: list[CraftInput] = []
                for idx, ing in enumerate(loaded_rec.ingredients):
                    cnt = max(1, int(ing.count or 1)) * 2
                    st_ing = None
                    if ing.tag:
                        cand_ids = sorted(reg_after.items_in_tag(ing.tag))
                        if cand_ids:
                            st_ing = reg_after.create_stack(cand_ids[0], count=cnt)
                        else:
                            all_ids = sorted(reg_after.all_ids())
                            if all_ids:
                                st_ing = reg_after.create_stack(all_ids[0], count=cnt).with_component("ihh:tags", [ing.tag])
                    elif ing.item and reg_after.get(ing.item) is not None:
                        st_ing = reg_after.create_stack(ing.item, count=cnt)
                    if st_ing is not None:
                        check_inputs.append(CraftInput(ref=f"forge_check_{idx}", stack=st_ing))
                plan_chk = plan_craft(loaded_rec, check_inputs, reg_after)
                if not plan_chk.ok:
                    raise RuntimeError(f"配方内存预检未通过：{plan_chk.reason}")
        except Exception as exc:
            for p, data in backups.items():
                try:
                    if data is None:
                        if p.exists():
                            p.unlink()
                    else:
                        p.write_bytes(data)
                except Exception:
                    pass
            try:
                self.reload_datapacks()
            except Exception:
                pass
            return False, f"自定义物品锻造失败，已回滚本次文件改动：{exc}", {}

        comp_summary = _summarize_custom_components(dc_final)
        if recipe_dict is not None:
            ing_parts = []
            for el in recipe_dict["ingredients"]:
                if isinstance(el, dict):
                    target = f"#{str(el.get('tag')).lstrip('#')}" if el.get("tag") else str(el.get("item") or "?")
                    cnt = int(el.get("count", 1) or 1)
                    ing_parts.append(f"{target}×{cnt}" if cnt > 1 else target)
            recipe_summary = f"配方「{recipe_id}」原料：{' + '.join(ing_parts)}，每次产出 ×{recipe_dict['result_count']}"
        else:
            recipe_summary = "未附合成配方（可直接作为数据包物品或后续补配方）"
        msg = f"已锻造自定义物品「{display_name}」（`{item_id}`）并热重载生效。效果：{comp_summary}；{recipe_summary}。"
        return True, msg, {
            "item_id": item_id,
            "display_name": display_name,
            "recipe_id": recipe_id,
            "slug": slug,
        }

    def remove_custom_component_item(self, item_id: str) -> tuple[bool, str]:
        raw = str(item_id or "").strip()
        if not raw.lower().startswith("ihh:custom_"):
            return False, "非自定义物品，拒绝删除"
        slug = raw.split(":", 1)[1].strip().lower()
        if not slug or not slug.startswith("custom_") or "/" in slug or "\\" in slug or ".." in slug:
            return False, "非自定义物品，拒绝删除"

        norm_id = f"ihh:{slug}"
        def_dir = DATA_PACK_DIR / "definitions" / "custom"
        rec_dir = DATA_PACK_DIR / "recipes" / "custom"
        def_path = def_dir / f"{slug}.json"
        rec_path = rec_dir / f"{slug}.json"
        try:
            for p in (def_path, rec_path):
                if p.exists() and p.is_file():
                    p.unlink()
            for d in (def_dir, rec_dir):
                try:
                    if d.is_dir() and not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass
            self.reload_datapacks()
        except Exception as exc:
            return False, f"移除自定义物品 `{norm_id}` 失败：{exc}"
        return True, f"已移除自定义物品 `{norm_id}`（定义与配方文件已清理）并热重载数据包。"

    # ------------------------------------------------------------------
    # ItemStack <-> items_state row conversion (materialized)
    # ------------------------------------------------------------------
    def stack_from_row(self, irow: Any, *, count_override: int | None = None) -> ItemStack:
        props = self._props_of(irow)
        cnt = count_override
        if cnt is None:
            if str(irow["status"] or "") == "equipped":
                cnt = max(1, int(props.get("servings_remaining", 1) or 1))
            else:
                cnt = max(1, int(props.get("servings_remaining", props.get("servings_total", 1)) or 1))
        raw_sj = ""
        try:
            raw_sj = str(irow["stack_json"] or "") if "stack_json" in irow.keys() else ""
        except Exception:
            raw_sj = str(props.get("stack_json") or "")
        if raw_sj:
            try:
                st = ItemStack.from_dict(json.loads(raw_sj))
                if not st.is_materialized():
                    st = self.get_registry().materialize(st)
                return st.with_count(cnt)
            except Exception:
                pass
        # Fallback build from legacy / props fields
        st = self._build_stack_for_item(
            item_key=str(irow["item_key"] or "item"),
            display_name=str(irow["display_name"] or "物品"),
            props=props,
            count=cnt,
            item_profile=props.get("item_profile") if isinstance(props.get("item_profile"), dict) else None,
        )
        return st

    @staticmethod
    def _props_of(irow: Any) -> dict[str, Any]:
        try:
            p = json.loads(irow["physical_props_json"] or "{}")
            return p if isinstance(p, dict) else {}
        except Exception:
            return {}

    def _build_stack_for_item(
        self,
        *,
        item_key: str,
        display_name: str,
        props: dict[str, Any],
        count: int,
        item_profile: dict[str, Any] | None = None,
    ) -> ItemStack:
        reg = self.get_registry()
        item_def_id = str(props.get("item_def_id") or "").strip()
        if not item_def_id:
            if reg.get(str(item_key or "")) is not None:
                item_def_id = str(item_key)
            elif reg.get(f"ihh:{item_key}") is not None:
                item_def_id = f"ihh:{item_key}"
            elif str(item_key or "").startswith("ihh:"):
                item_def_id = str(item_key)
            else:
                item_def_id = f"ihh:legacy_{_safe_slug(item_key or display_name)}"
        props["item_def_id"] = item_def_id

        profile_phys: dict[str, Any] = {}
        profile_mood: dict[str, Any] = {}
        prof_inedible = False
        prof_category = "food"
        if not item_profile and not isinstance(props.get("item_profile"), dict):
            try:
                _p_auto = self.store.lookup_item_profile(display_name, props)
                item_profile = _p_auto.to_dict() if _p_auto is not None else None
            except Exception:
                item_profile = None
        if item_profile and isinstance(item_profile, dict):
            profile_phys = dict(item_profile.get("phys_effects") or {})
            profile_mood = dict(item_profile.get("mood_effects") or {})
            prof_inedible = bool(item_profile.get("inedible", False))
            prof_category = str(item_profile.get("category") or "food")
        elif props.get("item_profile") and isinstance(props.get("item_profile"), dict):
            ip = props["item_profile"]
            profile_phys = dict(ip.get("phys_effects") or {})
            profile_mood = dict(ip.get("mood_effects") or {})
            prof_inedible = bool(ip.get("inedible", False))
            prof_category = str(ip.get("category") or "food")

        definition = reg.get(item_def_id)
        tags_extra = [str(t) for t in (props.get("tags") or []) if str(t).strip()]
        if definition is not None:
            patch = dict(props.get("component_patch") or {})
            if tags_extra:
                base_tags = list(definition.default_components.get("ihh:tags") or [])
                merged: list[str] = []
                for tg in list(base_tags) + tags_extra:
                    nt = normalize_tag(tg)
                    if nt and nt not in merged:
                        merged.append(nt)
                patch["ihh:tags"] = merged
            if props.get("custom_name"):
                patch["ihh:custom_name"] = str(props["custom_name"])[:40]
            return reg.create_stack(item_def_id, count=max(1, int(count)), patch=patch, materialize=True)

        # Legacy item component projection (materialized snapshot from known physical profile)
        from .crafting import infer_ingredient_tags

        inferred = infer_ingredient_tags(display_name, tags_extra)
        tag_list: list[str] = []
        for raw_t in list(tags_extra) + list(inferred):
            rt_clean = str(raw_t).lstrip("#").strip()
            if not rt_clean:
                continue
            for cand in (rt_clean, f"food:{rt_clean.lower()}"):
                nt = normalize_tag(cand)
                if nt and nt not in tag_list:
                    tag_list.append(nt)
        if prof_category == "drink" and "drink" not in tag_list:
            tag_list.append("drink")
        patch_l: dict[str, Any] = {
            "ihh:item_name": display_name,
            "ihh:tags": tag_list,
            "ihh:max_stack_size": 16 if not prof_inedible else 8,
        }
        if props.get("custom_name"):
            patch_l["ihh:custom_name"] = str(props["custom_name"])[:40]
        if not prof_inedible:
            patch_l["ihh:food"] = {
                "nutrition": round(float(profile_phys.get("satiety", 0.12) or 0.12), 4),
                "eat_seconds": 2.0,
                "can_always_eat": False,
            }
            clean_phys = {k: v for k, v in profile_phys.items() if k != "direct_effects"}
            direct_l = [x for x in (profile_phys.get("direct_effects") or []) if isinstance(x, dict)]
            patch_l["ihh:pharma"] = {"pk": clean_phys, "direct_effects": direct_l}
        if profile_mood:
            patch_l["ihh:mood_effects"] = profile_mood
        return ItemStack(item_id=item_def_id, count=max(1, int(count)), patch=patch_l).materialize_empty()

    def build_profile_dict_for_datapack(self, stack: ItemStack) -> dict[str, Any] | None:
        return component_profile_dict(stack, self.get_registry())

    def backfill_component_storage(self, min_interval_sec: float = 0.0, now: float | None = None) -> dict[str, Any]:
        """Idempotent backfill of materialized stack_json + item_provenance batches for all live items."""
        now_ts = float(now if now is not None else time.time())
        last_ts = float(getattr(self, "_last_backfill_ts", 0.0) or 0.0)
        if min_interval_sec > 0 and (now_ts - last_ts) < min_interval_sec:
            return {"skipped": True, "interval_throttled": True}

        reg = self.get_registry()
        processed = prov_added = mat_updated = upgraded = 0
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute(
                    "SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed')"
                ).fetchall()
                for r in rows:
                    processed += 1
                    uid = str(r["item_id"])
                    props = self._props_of(r)
                    cnt_exist = int(conn.execute("SELECT COUNT(*) FROM item_provenance WHERE stack_uid=?", (uid,)).fetchone()[0] or 0)
                    if cnt_exist == 0:
                        aid = str(r["sender_id"] or "").strip()
                        loc = str(r["location"] or "")
                        okind = (
                            "supply" if aid in {"space_supply", "space_system"}
                            else ("self" if aid == "self" else ("mail" if loc == "mailbox" else "gift"))
                        )
                        qty = max(1, int(props.get("servings_remaining", props.get("servings_total", 1)) or 1))
                        self.add_provenance_batch_conn(
                            conn,
                            stack_uid=uid,
                            origin_actor_id=aid,
                            origin_name=str(r["sender_name"] or ""),
                            origin_kind=okind,
                            source_umo=str(r["source_scope"] or ""),
                            received_at=float(r["received_at"] or now_ts),
                            qty=qty,
                        )
                        prov_added += 1

                    if not props.get("item_def_id"):
                        cur_ip = props.get("item_profile") if isinstance(props.get("item_profile"), dict) else {}
                        cur_src = str(cur_ip.get("source") or "")
                        if cur_src not in {"gm_inferred", "admin_edited", "component_pack"}:
                            d_dp = find_datapack_item_by_name(str(r["display_name"] or ""), reg)
                            if d_dp is not None:
                                pd = component_profile_dict(reg.create_stack(d_dp.item_id, count=1), reg)
                                if pd is not None and pd.get("category") not in {"decor"} and not pd.get("inedible"):
                                    props["item_def_id"] = str(d_dp.item_id)
                                    props["item_profile"] = pd
                                    upgraded += 1

                    cnt_use = max(1, int(props.get("servings_remaining", 1) or 1))
                    _st, props_new, st_json, st_hash = self.prepare_row_component_fields(
                        conn,
                        item_key=str(r["item_key"] or "item"),
                        display_name=str(r["display_name"] or "物品"),
                        props=props,
                        count=cnt_use,
                    )
                    old_sj = str(r["stack_json"] or "") if "stack_json" in r.keys() else ""
                    conn.execute(
                        "UPDATE items_state SET physical_props_json=?, stack_json=?, stack_hash=? WHERE item_id=?",
                        (json.dumps(props_new, ensure_ascii=False), st_json, st_hash, uid),
                    )
                    if old_sj != st_json:
                        mat_updated += 1
                self.store._guard_put_json_conn(conn, "item_backfill_stats_json", {
                    "last_run_ts": now_ts, "processed": processed, "prov_added": prov_added, "mat_updated": mat_updated, "upgraded": upgraded,
                })
                conn.execute("COMMIT;")
                self._last_backfill_ts = now_ts
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return {"skipped": False, "processed": processed, "provenance_added": prov_added, "materialized_updated": mat_updated, "upgraded_existing": upgraded}

    def prepare_row_component_fields(
        self,
        conn: sqlite3.Connection,
        *,
        item_key: str,
        display_name: str,
        props: dict[str, Any],
        count: int,
    ) -> tuple[ItemStack, dict[str, Any], str, str]:
        """Compute (stack, updated_props, stack_json_str, stack_hash) for an items_state row before INSERT/UPDATE."""
        prof_row = self.store._lookup_item_profile_locked(conn, display_name, props)
        # For datapack definitions, use stack-first default profile then overlay component card
        st = self._build_stack_for_item(
            item_key=item_key,
            display_name=display_name,
            props=props,
            count=count,
            item_profile=props.get("item_profile") if isinstance(props.get("item_profile"), dict) else prof_row.to_dict(),
        )
        comp_prof = self.build_profile_dict_for_datapack(st)
        if comp_prof is not None:
            props["item_profile"] = comp_prof
            props["namespace_id"] = str(props.get("namespace_id") or f"pack:{st.item_id}")
        elif "pharma" in st.patch or "ihh:pharma" in st.components if st.components else False:
            pass
        # Sync generic metadata into props for WebUI / inspect / fallback
        sensory = st.get("ihh:interaction_cue") or {}
        if isinstance(sensory, dict) and sensory.get("sensory_prompt"):
            props.setdefault("sensory", str(sensory["sensory_prompt"])[:80])
        st_json = json.dumps(st.to_dict(), ensure_ascii=False)
        return st, props, st_json, st.stack_hash()

    # ------------------------------------------------------------------
    # Provenance batch FIFO (`item_provenance` 表)
    # ------------------------------------------------------------------
    def candidate_stack_hash(self, item_key: str, display_name: str, props: dict[str, Any], count: int = 1) -> str:
        p_copy = dict(props or {})
        prof = self.store.lookup_item_profile(display_name, p_copy)
        ip = prof.to_dict() if prof is not None else (p_copy.get("item_profile") if isinstance(p_copy.get("item_profile"), dict) else None)
        st = self._build_stack_for_item(item_key=item_key, display_name=display_name, props=p_copy, count=max(1, int(count)), item_profile=ip)
        return st.stack_hash()

    def add_provenance_batch_conn(
        self,
        conn: sqlite3.Connection,
        *,
        stack_uid: str,
        origin_actor_id: str,
        origin_name: str,
        origin_kind: str,
        source_umo: str,
        received_at: float,
        qty: int,
    ) -> int:
        n = max(1, int(qty))
        cur = conn.execute(
            """
            INSERT INTO item_provenance
            (stack_uid, origin_actor_id, origin_name, origin_kind, source_umo, received_at, qty_total, qty_remaining, gift_credited)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (str(stack_uid), str(origin_actor_id or ""), str(origin_name or ""), str(origin_kind or "gift"), str(source_umo or ""), float(received_at), n, n),
        )
        return int(cur.lastrowid or 0)

    def format_provenance_conn(self, conn: sqlite3.Connection, stack_uid: str, fallback_name: str = "朋友") -> str:
        rows = conn.execute(
            "SELECT origin_name, origin_actor_id, SUM(qty_remaining) AS rem FROM item_provenance WHERE stack_uid=? AND qty_remaining > 0 GROUP BY origin_actor_id, origin_name ORDER BY MIN(received_at), MIN(prov_id)",
            (str(stack_uid),),
        ).fetchall()
        names: list[str] = []
        total_rem = 0
        for r in rows:
            nm = str(r["origin_name"] or r["origin_actor_id"] or fallback_name or "朋友").strip() or "朋友"
            if nm not in names:
                names.append(nm)
            total_rem += int(r["rem"] or 0)
        if not names:
            return f"来自 {fallback_name or '朋友'}"
        head = "、".join(names[:2])
        if len(names) > 2:
            head += f" 等{len(names)}人"
        return f"来自 {head}"

    def settle_provenance_quantity_conn(
        self, conn: sqlite3.Connection, stack_uid: str, qty: int, ts: float
    ) -> tuple[list[dict[str, Any]], bool]:
        """Deduct `qty` units FIFO (oldest received_at first) from provenance batches. Returns (touched, had_batches)."""
        rows = conn.execute(
            "SELECT * FROM item_provenance WHERE stack_uid=? ORDER BY received_at ASC, prov_id ASC",
            (str(stack_uid),),
        ).fetchall()
        if not rows:
            return [], False
        need = max(0, int(qty))
        touched: list[dict[str, Any]] = []
        for r in rows:
            if need <= 0:
                break
            cur_rem = max(0, int(r["qty_remaining"] or 0))
            if cur_rem <= 0:
                continue
            take = min(cur_rem, need)
            nxt_rem = cur_rem - take
            conn.execute("UPDATE item_provenance SET qty_remaining=? WHERE prov_id=?", (nxt_rem, int(r["prov_id"])))
            need -= take
            touched.append({
                "prov_id": int(r["prov_id"]),
                "origin_actor_id": str(r["origin_actor_id"] or ""),
                "origin_name": str(r["origin_name"] or ""),
                "origin_kind": str(r["origin_kind"] or "gift"),
                "take": take,
                "gift_credited": int(r["gift_credited"] or 0),
            })
        return touched, True

    def gift_and_provenance_on_consume_conn(
        self,
        conn: sqlite3.Connection,
        *,
        irow: Any,
        props: dict[str, Any],
        prof: Any,
        ts: float,
        portions: int,
        action: str,
        allow_gift_credit: bool,
    ) -> dict[str, Any]:
        """Called inside consume_event transaction: FIFO batch settlement + once-per-batch gift credit."""
        stack_uid = str(irow["item_id"] or "")
        is_eat_drink = action in {"eat", "drink"}
        if is_eat_drink:
            touched, had = self.settle_provenance_quantity_conn(conn, stack_uid, max(1, int(portions)), ts)
        else:
            # Pure placement/collect of keepsake does NOT consume physical batch quantity; only inspect batches
            rows_all = conn.execute(
                "SELECT * FROM item_provenance WHERE stack_uid=? ORDER BY received_at ASC, prov_id ASC",
                (stack_uid,),
            ).fetchall()
            had = len(rows_all) > 0
            touched = [
                {
                    "prov_id": int(r["prov_id"]),
                    "origin_actor_id": str(r["origin_actor_id"] or ""),
                    "origin_name": str(r["origin_name"] or ""),
                    "origin_kind": str(r["origin_kind"] or "gift"),
                    "take": 0,
                    "gift_credited": int(r["gift_credited"] or 0),
                }
                for r in rows_all if int(r["qty_remaining"] or 0) > 0
            ]
        credited_givers = 0
        if had:
            if allow_gift_credit:
                for t in touched:
                    if int(t["gift_credited"]) != 0 or str(t["origin_kind"]) not in {"gift", "mail"}:
                        continue
                    # Mark this provenance gift batch credited once, then run anti-grind credit for its giver
                    conn.execute("UPDATE item_provenance SET gift_credited=1 WHERE prov_id=?", (int(t["prov_id"]),))
                    res = self.store._apply_gift_consumption_credit_locked(
                        conn,
                        irow=irow,
                        props=props,
                        prof=prof,
                        ts=ts,
                        portions=portions,
                        giver_id_override=str(t["origin_actor_id"]),
                        giver_name_override=str(t["origin_name"]),
                        use_props_guard=False,
                    )
                    if res.get("applied"):
                        credited_givers += 1
            # Clean derived provenance string (never concatenated!)
            props.pop("gift_credited", None)
            n_givers = int(conn.execute(
                "SELECT COUNT(DISTINCT origin_actor_id) FROM item_provenance WHERE stack_uid=? AND qty_remaining > 0",
                (stack_uid,),
            ).fetchone()[0] or 0)
            if n_givers > 1:
                props["provenance"] = self.format_provenance_conn(conn, stack_uid, str(irow["sender_name"] or "朋友"))
            return {"credited_batches": credited_givers, "provenance_mode": "item_provenance_fifo", "touched": len(touched)}
        # Fallback legacy path if row was inserted outside record_space_event without provenance rows
        if allow_gift_credit:
            res = self.store._apply_gift_consumption_credit_locked(conn, irow=irow, props=props, prof=prof, ts=ts, portions=portions)
            return {"legacy": True, **res}
        return {"skipped": True}

    def component_direct_effects_for_row(self, irow: Any, props: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        st = self.stack_from_row(irow)
        out: list[dict[str, Any]] = []
        ph = st.get("ihh:pharma") or {}
        if isinstance(ph, dict):
            for x in ph.get("direct_effects") or []:
                if isinstance(x, dict) and x.get("effect_id"):
                    out.append(dict(x))
        stew = st.get("ihh:suspicious_stew_effects") or {}
        if isinstance(stew, dict):
            for ef in stew.get("effects") or []:
                if isinstance(ef, dict) and ef.get("effect_id"):
                    out.append({
                        "effect_id": str(ef["effect_id"]),
                        "amplifier": int(ef.get("amplifier", 0) or 0),
                        "duration_sec": float(ef.get("duration_sec", ef.get("duration", 1800.0)) or 1800.0),
                        "name": str(ef.get("name") or "迷之炖菜效果"),
                        "cue_text": str(ef.get("cue_text") or ef.get("cue") or "迷之炖菜的奇妙回味"),
                    })
        return out

    def consume_cooldown_check_conn(self, conn: sqlite3.Connection, props: dict[str, Any], stack: ItemStack, now: float) -> tuple[bool, str, float, float]:
        """Returns (allowed, cooldown_group, cooldown_sec, expiry_ts)."""
        cd = stack.get("ihh:use_cooldown") or None
        if not isinstance(cd, dict):
            return True, "", 0.0, 0.0
        try:
            sec = float(cd.get("seconds", 0.0) or 0.0)
        except Exception:
            sec = 0.0
        if sec <= 0:
            return True, "", 0.0, 0.0
        grp = str(cd.get("cooldown_group") or stack.item_id or props.get("item_def_id") or "item")
        cd_map = self.store._guard_get_json_conn(conn, "item_use_cooldowns_json")
        expiry = float(cd_map.get(grp, 0.0) or 0.0)
        if expiry > now:
            return False, grp, sec, expiry
        return True, grp, sec, now + sec

    # ------------------------------------------------------------------
    # Row final sync inside consume_event (runs right before COMMIT)
    # ------------------------------------------------------------------
    def sync_row_after_consume_action_conn(
        self,
        conn: sqlite3.Connection,
        *,
        event_id: str,
        action: str,
        props: dict[str, Any],
        now: float,
        placed_slot_override: str | None = None,
    ) -> None:
        row = conn.execute("SELECT * FROM items_state WHERE event_id=?", (event_id,)).fetchone()
        if row is None:
            return
        cur_status = str(row["status"] or "seen")
        cur_loc = str(row["location"] or "desk")
        # Formal display slot management:
        cur_ps = str(row["placed_slot"] or "") if "placed_slot" in row.keys() else ""
        if placed_slot_override is not None:
            ps = placed_slot_override
        elif action in {"store", "store_pantry", "move_vault", "move_fridge", "trash", "discard", "place", "tidy", "cleanup_stale"}:
            # Ordinary placement or storage clears formal display slot -> aura turns off!
            ps = ""
        else:
            ps = cur_ps if cur_status not in {"consumed", "archived", "trashed"} else ""

        rem = max(0, int(props.get("servings_remaining", 1) or 0))
        st = self.stack_from_row(row)
        # placed_slot component reflects current formal slot (not part of dirty string)
        if ps:
            st = st.with_component("ihh:placed_slot", ps)
        else:
            st = st.without_component("ihh:placed_slot")
        if rem > 0:
            st = st.with_count(rem)
        props["item_def_id"] = st.item_id
        # Refresh datapack item_profile satiety/pharma unchanged (snapshot preserved)
        conn.execute(
            """
            UPDATE items_state
            SET physical_props_json=?, stack_json=?, stack_hash=?, placed_slot=?, updated_at=?
            WHERE event_id=?
            """,
            (json.dumps(props, ensure_ascii=False), json.dumps(st.to_dict(), ensure_ascii=False), st.stack_hash(), ps, now, event_id),
        )

    # ------------------------------------------------------------------
    # Target lookup helper (accepts event_id, item_id or display_name fragment)
    # ------------------------------------------------------------------
    def find_row_conn(self, conn: sqlite3.Connection, target: str) -> Any | None:
        t = str(target or "").strip()
        if not t:
            return conn.execute(
                "SELECT * FROM items_state WHERE status IN ('unseen','seen','stale','placed') ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        return conn.execute(
            """
            SELECT * FROM items_state
            WHERE status NOT IN ('consumed','archived','trashed')
              AND (event_id=? OR item_id=? OR ? IN (item_key, display_name) OR instr(display_name, ?) > 0 OR instr(json_extract(physical_props_json, '$.item_profile.display_aliases'), ?) > 0)
            ORDER BY (event_id=? OR item_id=?) DESC, updated_at DESC
            LIMIT 1
            """,
            (t, t, t, t, f"%{t}%", t, t),
        ).fetchone()

    # ------------------------------------------------------------------
    # Curios + wardrobe equip / unequip (zero item copy, atomic SQLite transaction)
    # ------------------------------------------------------------------
    def _load_equip_state_conn(self, conn: sqlite3.Connection):
        from .item_equip import EquipState

        raw = self.store._guard_get_json_conn(conn, "curios_equip_state_json")
        try:
            return EquipState.from_dict(raw) if raw else EquipState()
        except Exception:
            return EquipState()

    def equip_item(self, target: str, *, slot_type: str = "", index: int | None = None, cosmetic: bool = False, now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = self.find_row_conn(conn, target)
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False, "没找到要穿戴的物件（可先放入桌面/房间再穿戴）。"

                from .item_equip import equip_stack

                st = self.stack_from_row(row)
                # Ensure stack count snapshot matches row
                props = self._props_of(row)
                st_uid = str(row["item_id"])
                state = self._load_equip_state_conn(conn)
                existing: dict[str, ItemStack] = {}
                all_live = conn.execute("SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed')").fetchall()
                for r in all_live:
                    existing[str(r["item_id"])] = self.stack_from_row(r)

                res = equip_stack(
                    state,
                    st_uid,
                    st,
                    registry=self.get_registry(),
                    slot_config=self.get_slot_config(),
                    slot_type=slot_type,
                    index=index,
                    cosmetic=cosmetic,
                    now=now_ts,
                    existing_stacks=existing,
                )
                if not res.ok:
                    conn.execute("ROLLBACK;")
                    return False, res.message_zh

                self.store._guard_put_json_conn(conn, "curios_equip_state_json", res.new_state.to_dict())
                for uid in res.changed_uids:
                    r2 = conn.execute("SELECT * FROM items_state WHERE item_id=?", (uid,)).fetchone()
                    if r2 is None:
                        continue
                    p2 = self._props_of(r2)
                    st2 = self.stack_from_row(r2)
                    ref = res.new_state.get_by_uid(uid)
                    if ref is not None:
                        if str(r2["status"] or "") != "equipped":
                            p2["pre_equip_status"] = str(r2["status"] or "seen")
                            p2["pre_equip_location"] = str(r2["location"] or "desk")
                        p2["equipped_slot_key"] = ref.slot_key
                        st2 = st2.without_component("ihh:placed_slot")
                        conn.execute(
                            "UPDATE items_state SET status='equipped', placed_slot='', physical_props_json=?, stack_json=?, stack_hash=?, updated_at=? WHERE item_id=?",
                            (json.dumps(p2, ensure_ascii=False), json.dumps(st2.to_dict(), ensure_ascii=False), st2.stack_hash(), now_ts, uid),
                        )
                    else:
                        prev_st = str(p2.pop("pre_equip_status", "seen") or "seen")
                        prev_loc = str(p2.pop("pre_equip_location", "desk") or "desk")
                        p2.pop("equipped_slot_key", None)
                        conn.execute(
                            "UPDATE items_state SET status=?, location=?, physical_props_json=?, updated_at=? WHERE item_id=?",
                            (prev_st, prev_loc, json.dumps(p2, ensure_ascii=False), now_ts, uid),
                        )
                self._reconcile_auras_conn(conn, now_ts)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, res.message_zh

    def unequip_item(self, target: str = "", *, slot_key: str = "", now: float | None = None) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                from .item_equip import unequip_stack

                state = self._load_equip_state_conn(conn)
                row = self.find_row_conn(conn, target) if target else None
                st_uid = str(row["item_id"]) if row is not None else ""
                sk = slot_key or (target.strip() if not st_uid and target.startswith(("curios:", "curios_cosmetic:", "wardrobe:")) else "")
                res = unequip_stack(state, st_uid, slot_key=sk)
                if not res.ok:
                    conn.execute("ROLLBACK;")
                    return False, res.message_zh

                self.store._guard_put_json_conn(conn, "curios_equip_state_json", res.new_state.to_dict())
                for uid in res.changed_uids:
                    r2 = conn.execute("SELECT * FROM items_state WHERE item_id=?", (uid,)).fetchone()
                    if r2 is None:
                        continue
                    p2 = self._props_of(r2)
                    prev_st = str(p2.pop("pre_equip_status", "seen") or "seen")
                    prev_loc = str(p2.pop("pre_equip_location", "desk") or "desk")
                    p2.pop("equipped_slot_key", None)
                    conn.execute(
                        "UPDATE items_state SET status=?, location=?, physical_props_json=?, updated_at=? WHERE item_id=?",
                        (prev_st, prev_loc, json.dumps(p2, ensure_ascii=False), now_ts, uid),
                    )
                self._reconcile_auras_conn(conn, now_ts)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return True, res.message_zh

    def place_display(self, target: str, display_slot: str = "", now: float | None = None) -> tuple[bool, str]:
        """Formally place item into a display slot (placed_slot non-empty) — required for mood_aura furniture to glow."""
        now_ts = float(now if now is not None else time.time())
        raw_slot = str(display_slot or "").strip()
        if raw_slot.startswith("display:"):
            ps = raw_slot
            surf_key = raw_slot.split(":", 1)[1]
        elif raw_slot and raw_slot.lower() in VALID_DISPLAY_SURFACES:
            surf_key = raw_slot.lower()
            ps = f"display:{surf_key}_0"
        elif raw_slot:
            surf_key = raw_slot
            ps = f"display:{_safe_slug(raw_slot)}"
        else:
            surf_key = "shelf"
            ps = "display:shelf_0"
        # Determine real home surface location
        loc = surf_key.lower() if surf_key.lower() in VALID_DISPLAY_SURFACES else (
            "windowsill" if "window" in surf_key.lower() else ("desk" if "desk" in surf_key.lower() else "shelf")
        )

        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                row = self.find_row_conn(conn, target)
                if row is None:
                    conn.execute("ROLLBACK;")
                    return False, "没找到要摆上展示槽的物品。"
                props = self._props_of(row)
                st = self.stack_from_row(row).with_component("ihh:placed_slot", ps)
                # If item was equipped, remove its ref from EquipState inline (single transaction, zero item copy)
                if str(row["status"] or "") == "equipped":
                    try:
                        from .item_equip import EquipState
                        eq_st = self._load_equip_state_conn(conn)
                        new_refs = {k: v for k, v in eq_st.refs.items() if str(v.stack_uid) != str(row["item_id"])}
                        eq_st.refs = new_refs
                        self.store._guard_put_json_conn(conn, "curios_equip_state_json", eq_st.to_dict())
                    except Exception:
                        pass
                    props.pop("equipped_slot_key", None)
                props["placed_slot_name"] = ps
                props.setdefault("pre_place_location", str(row["location"] or "desk"))
                st = st.with_count(max(1, int(props.get("servings_remaining", st.count) or 1)))
                conn.execute(
                    """
                    UPDATE items_state
                    SET status='placed', location=?, placed_slot=?, physical_props_json=?, stack_json=?, stack_hash=?, updated_at=?
                    WHERE item_id=?
                    """,
                    (loc, ps, json.dumps(props, ensure_ascii=False), json.dumps(st.to_dict(), ensure_ascii=False), st.stack_hash(), now_ts, str(row["item_id"])),
                )
                self._reconcile_auras_conn(conn, now_ts)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        name_disp = str(row["display_name"] or st.item_id)
        aura_hint = "（展示光环已开启）" if st.get("ihh:mood_aura") else ""
        return True, f"已把「{name_disp}」正式摆上展示槽 `{ps}`（位置 {loc}）{aura_hint}。"

    # ------------------------------------------------------------------
    # Aura + wearable status bridge into `state_physiology.active_effects_json`
    # ------------------------------------------------------------------
    def _reconcile_auras_conn(self, conn: sqlite3.Connection, now_ts: float) -> dict[str, Any]:
        from .item_catalog import SubstanceMetabolismEngine
        from .item_equip import compute_active_auras, compute_wearable_stats

        prows = conn.execute(
            "SELECT * FROM items_state WHERE placed_slot IS NOT NULL AND placed_slot != '' AND status NOT IN ('trashed','consumed','archived')"
        ).fetchall()
        sources = []
        for r in prows:
            loc = str(r["location"] or "shelf")
            if loc in AURA_OFF_LOCATIONS:
                continue
            st = self.stack_from_row(r)
            sources.append((st, str(r["placed_slot"]), loc, str(r["status"] or "placed")))
        aura_map = compute_active_auras(sources, registry=self.get_registry())

        state = self._load_equip_state_conn(conn)
        live_rows = conn.execute("SELECT * FROM items_state WHERE status='equipped'").fetchall()
        stack_map = {str(r["item_id"]): self.stack_from_row(r) for r in live_rows}
        wear = compute_wearable_stats(state, stack_map, registry=self.get_registry())

        new_specs: list[dict[str, Any]] = list(aura_map.values())
        clo = float(wear.get("clo", 0.0) or 0.0)
        if clo >= 0.05:
            new_specs.append({
                "effect_id": "wardrobe_warmth",
                "name": "叠穿暖意",
                "icon": "🧥",
                "category": "positive",
                "cue_text": "身上的叠穿把暖意拢住了，后背和手脚都暖融融的",
                "duration_sec": 180.0,
                "modifiers": {"thermal_body_offset": round(min(2.4, clo * 0.55), 4)},
                "sources": wear.get("wardrobe_items") or wear.get("appearance_items") or ["叠穿衣物"],
            })
        n_curio = len(wear.get("curios_items") or [])
        charm_attr = float((wear.get("attributes") or {}).get("charm", 0.0) or 0.0)
        if n_curio > 0:
            new_specs.append({
                "effect_id": "curio_adornment",
                "name": "随身饰物点缀",
                "icon": "✨",
                "category": "positive",
                "cue_text": "身上戴着精致的小饰物，举手投足更添一份轻快心思",
                "duration_sec": 180.0,
                "modifiers": {"social_regen_bonus": round(min(0.06, 0.018 * n_curio + max(0.0, charm_attr) * 0.1), 4)},
                "sources": wear.get("curios_items") or ["随身饰品"],
            })

        prow = conn.execute("SELECT active_effects_json FROM state_physiology WHERE id=1").fetchone()
        raw_effs = json.loads((prow[0] if prow else "[]") or "[]")
        # Track bridge-owned effect ids explicitly so reconciliation never leaves orphan aura cards
        prev_owned = self.store._guard_get_json_conn(conn, "item_bridge_owned_effects_json")
        owned_ids: set[str] = set(prev_owned.get("ids") or []) if isinstance(prev_owned, dict) else set()
        for s in new_specs:
            eid_new = str(s.get("effect_id") or "")
            if eid_new:
                # Only manage dedicated bridge/aura ids; never overwrite PK concentration cards
                if not (eid_new.startswith("aura_") or eid_new in {"wardrobe_warmth", "curio_adornment"}):
                    eid_new = f"aura_{_safe_slug(eid_new, 24)}"
                    s = {**s, "effect_id": eid_new}
                owned_ids.add(eid_new)
                s["effect_id"] = eid_new
        # Rebuild clean new_specs with final ids
        clean_specs: list[dict[str, Any]] = []
        for s in new_specs:
            eid_s = str(s.get("effect_id") or "")
            if eid_s.startswith("aura_") or eid_s in {"wardrobe_warmth", "curio_adornment"}:
                clean_specs.append(s)
                owned_ids.add(eid_s)
        new_specs = clean_specs

        base_live = []
        for ef in raw_effs or []:
            if not isinstance(ef, dict):
                continue
            eid = str(ef.get("effect_id") or "")
            if float(ef.get("expires_at", 0.0) or 0.0) <= now_ts:
                continue
            if eid.startswith("aura_") or eid in {"wardrobe_warmth", "curio_adornment"} or eid in owned_ids:
                continue
            base_live.append(ef)
        self.store._guard_put_json_conn(conn, "item_bridge_owned_effects_json", {"ids": sorted(owned_ids)})

        final_effs = SubstanceMetabolismEngine.apply_direct_effects(
            base_live, new_specs, now=now_ts, item_name="环境光环"
        )
        conn.execute(
            "UPDATE state_physiology SET active_effects_json=?, updated_at=? WHERE id=1",
            (json.dumps([ef.to_dict(now=now_ts) for ef in final_effs], ensure_ascii=False), now_ts),
        )
        return {
            "active_aura_groups": sorted({str(a.get("group") or "") for a in aura_map.values()}),
            "aura_effect_ids": [str(s.get("effect_id")) for s in new_specs if str(s.get("effect_id", "")).startswith("aura_")],
            "wearable_clo": clo,
        }

    def reconcile_auras(self, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                info = self._reconcile_auras_conn(conn, now_ts)
                conn.execute("COMMIT;")
                return info
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # Merge by `(item_id, stack_hash)` + provenance FIFO batch conservation
    # ------------------------------------------------------------------
    def merge_matching_stacks(self, *, location: str = "desk", now: float | None = None) -> dict[str, int]:
        """Merge active non-equipped component stacks sharing (item_id, stack_hash) within `location` and same `count` capacity."""
        now_ts = float(now if now is not None else time.time())
        with self.store._lock:
            conn = self.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute(
                    "SELECT * FROM items_state WHERE location=? AND status IN ('unseen','seen','placed') AND placed_slot = '' ORDER BY received_at ASC, item_id ASC",
                    (location,),
                ).fetchall()
                # Track working stacks in dict by PK
                buckets: dict[tuple[str, str], list[str]] = {}
                stacks_by_uid: dict[str, ItemStack] = {}
                rows_by_uid = {str(r["item_id"]): r for r in rows}
                for r in rows:
                    uid = str(r["item_id"])
                    stacks_by_uid[uid] = self.stack_from_row(r)
                    mk = (stacks_by_uid[uid].item_id, stacks_by_uid[uid].stack_hash())
                    buckets.setdefault(mk, []).append(uid)

                merges = 0
                for mk, uids in buckets.items():
                    if len(uids) < 2:
                        continue
                    survivor_uid = uids[0]
                    for donor_uid in uids[1:]:
                        surv_row = rows_by_uid[survivor_uid]
                        surv_st = stacks_by_uid[survivor_uid]
                        donor_st = stacks_by_uid[donor_uid]
                        # Recompute count from physical_props (stack_json synced already)
                        merged_st = surv_st.merge(donor_st, self.get_registry().get(surv_st.item_id))
                        if merged_st is None:
                            continue
                        d_props = self._props_of(rows_by_uid[donor_uid])
                        # Move donor remaining provenance batches onto survivor
                        p_rows = conn.execute(
                            "SELECT * FROM item_provenance WHERE stack_uid=? AND qty_remaining > 0 ORDER BY received_at ASC, prov_id ASC",
                            (donor_uid,),
                        ).fetchall()
                        for pr in p_rows:
                            self.add_provenance_batch_conn(
                                conn,
                                stack_uid=survivor_uid,
                                origin_actor_id=str(pr["origin_actor_id"] or ""),
                                origin_name=str(pr["origin_name"] or ""),
                                origin_kind=str(pr["origin_kind"] or "gift"),
                                source_umo=str(pr["source_umo"] or ""),
                                received_at=float(pr["received_at"] or now_ts),
                                qty=int(pr["qty_remaining"] or 0),
                            )
                        conn.execute("DELETE FROM item_provenance WHERE stack_uid=?", (donor_uid,))
                        s_props = self._props_of(surv_row)
                        new_cnt = int(merged_st.count)
                        s_props["servings_total"] = max(int(s_props.get("servings_total", 1) or 1) + int(d_props.get("servings_total", 1) or 1), new_cnt)
                        s_props["servings_remaining"] = new_cnt
                        s_props["provenance"] = self.format_provenance_conn(conn, survivor_uid, str(surv_row["sender_name"] or "朋友"))
                        merged_st = merged_st.with_count(new_cnt)
                        stacks_by_uid[survivor_uid] = merged_st
                        conn.execute(
                            """
                            UPDATE items_state
                            SET physical_props_json=?, stack_json=?, stack_hash=?, updated_at=?
                            WHERE item_id=?
                            """,
                            (json.dumps(s_props, ensure_ascii=False), json.dumps(merged_st.to_dict(), ensure_ascii=False), merged_st.stack_hash(), now_ts, survivor_uid),
                        )
                        # Archive donor items_state row cleanly so no ghost duplicate stack exists
                        conn.execute(
                            "UPDATE items_state SET status='consumed', location='archived', updated_at=? WHERE item_id=?",
                            (now_ts, donor_uid),
                        )
                        merges += 1
                self._reconcile_auras_conn(conn, now_ts)
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
        return {"merged_pairs": merges}

    # ------------------------------------------------------------------
    # Data-pack crafting from space/pantry/fridge items (tags, tools, smithing, special)
    # ------------------------------------------------------------------
    def craft_pack(
        self,
        recipe_id: str,
        *,
        craft_times: int = 1,
        custom_name: str = "",
        custom_lore: str = "",
        seasonings: list | None = None,
        heat: str = "medium",
        duration_sec: float | None = None,
        extra_params: dict | None = None,
        actor_id: str = "",
        actor_name: str = "",
        now: float | None = None,
        merge_output: bool = True,
    ) -> tuple[bool, str, dict[str, Any]]:
        from .item_recipes import CraftInput, plan_craft

        now_ts = float(now if now is not None else time.time())
        rid = str(recipe_id or "").strip()
        rb = self.get_recipe_book()
        recipe = rb.get(rid)
        if recipe is None:
            for r in rb.all_recipes():
                if r.name == rid or r.name in rid or rid in r.name:
                    recipe = r
                    break
        if recipe is None:
            return False, f"配方数据包里找不到 `{recipe_id}`（可用 list_pack 查看现有配方）。", {"reason": "recipe_not_found"}

        reg = self.get_registry()
        with self.store._lock:
            rows = conn_rows = self._connect_read_rows()
            inputs: list[CraftInput] = []
            row_by_ref: dict[str, Any] = {}
            for r in rows:
                ref = str(r["item_id"])
                st = self.stack_from_row(r)
                props = self._props_of(r)
                if str(r["status"] or "") == "equipped":
                    continue
                # Tools count=1 even if props portions default weird; non-tool uses remaining portions
                cnt = 1 if st.get("ihh:tool") else max(1, int(props.get("servings_remaining", st.count) or 1))
                st = st.with_count(cnt)
                inputs.append(CraftInput(ref=ref, stack=st))
                row_by_ref[ref] = r

            plan = plan_craft(
                recipe,
                inputs,
                reg,
                craft_times=craft_times,
                custom_name=custom_name,
                custom_lore=custom_lore,
                seasonings=seasonings,
                heat=heat,
                duration_sec=duration_sec,
                extra_params=extra_params,
            )
            if not plan.ok or plan.result is None:
                msg = plan.meta.get("message_zh") or f"材料不足或当前条件不满足该配方（{plan.reason}）。"
                return False, str(msg), {"reason": plan.reason, **dict(plan.meta or {})}

            # Atomic apply to SQLite
            with self.store._lock:
                conn = self.store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    # Re-verify available counts on fresh DB rows inside transaction
                    rem_map: dict[str, int] = {}
                    live_rows = conn.execute(
                        "SELECT * FROM items_state WHERE status NOT IN ('consumed','archived','trashed','equipped') AND location NOT IN ('trash','archived')"
                    ).fetchall()
                    fresh_by_ref = {str(r["item_id"]): r for r in live_rows}
                    for ref, st_in in [(ci.ref, ci.stack) for ci in inputs]:
                        if ref in fresh_by_ref:
                            p_rem = self._props_of(fresh_by_ref[ref]).get("servings_remaining", st_in.count)
                            rem_map[ref] = 1 if st_in.get("ihh:tool") else max(1, int(p_rem or 1))

                    repair_refs = [str(x) for x in (plan.meta.get("repair_pair_refs") or [])] if plan.type == "special" else []
                    skip_consume_refs: set[str] = set()
                    if repair_refs:
                        first_ref = repair_refs[0]
                        ok_refs = first_ref in fresh_by_ref and (len(repair_refs) < 2 or (repair_refs[1] in fresh_by_ref and repair_refs[1] != first_ref))
                        if not ok_refs:
                            conn.execute("ROLLBACK;")
                            return False, "要修理的物品状态刚刚变化了，请重新尝试。", {"reason": "repair_items_changed"}
                        skip_consume_refs.add(first_ref)
                        if len(repair_refs) >= 2:
                            skip_consume_refs.add(repair_refs[1])

                    for ref, n in plan.consumed:
                        if ref in skip_consume_refs:
                            continue
                        avail = rem_map.get(ref, 0)
                        if avail < int(n):
                            conn.execute("ROLLBACK;")
                            return False, "部分材料在合成前被用掉了，本次未消耗任何材料。", {"reason": "race_insufficient"}
                    # All verified -> apply consumption
                    for ref, n in plan.consumed:
                        if ref in skip_consume_refs:
                            continue
                        r2 = fresh_by_ref[ref]
                        p2 = self._props_of(r2)
                        cur_rem = max(1, int(p2.get("servings_remaining", 1) or 1))
                        new_rem = max(0, cur_rem - int(n))
                        p2["servings_remaining"] = new_rem
                        self.settle_provenance_quantity_conn(conn, ref, int(n), now_ts)
                        p2["provenance"] = self.format_provenance_conn(conn, ref, str(r2["sender_name"] or "朋友"))
                        st2 = self.stack_from_row(r2).with_count(max(1, new_rem))
                        st2 = st2.without_component("ihh:placed_slot")
                        conn.execute(
                            """
                            UPDATE items_state
                            SET status=?, location=?, physical_props_json=?, stack_json=?, stack_hash=?, placed_slot='', updated_at=?
                            WHERE item_id=?
                            """,
                            (
                                ("consumed" if new_rem <= 0 else "seen"),
                                ("archived" if new_rem <= 0 else str(r2["location"] or "desk")),
                                json.dumps(p2, ensure_ascii=False),
                                json.dumps(st2.to_dict(), ensure_ascii=False),
                                st2.stack_hash(),
                                now_ts,
                                ref,
                            ),
                        )

                    broken_set = {str(x) for x in plan.broken_tool_refs}
                    for ref, tool_st in plan.tool_deltas:
                        if str(ref) in broken_set:
                            conn.execute(
                                "UPDATE items_state SET status='consumed', location='archived', placed_slot='', updated_at=? WHERE item_id=?",
                                (now_ts, str(ref)),
                            )
                        else:
                            t_st = tool_st if tool_st.is_materialized() else reg.materialize(tool_st)
                            conn.execute(
                                "UPDATE items_state SET stack_json=?, stack_hash=?, updated_at=? WHERE item_id=?",
                                (json.dumps(t_st.to_dict(), ensure_ascii=False), t_st.stack_hash(), now_ts, str(ref)),
                            )

                    out_st = plan.result if plan.result.is_materialized() else reg.materialize(plan.result)
                    out_st = out_st.with_count(max(1, int(out_st.count)))
                    if repair_refs:
                        # Repair recipe: write repaired stack back into first_ref row; only archive second_ref when pair-ref mode (len>=2).
                        # When repair_pair_refs has length 1, material ingredient (e.g. iron_ingot) is consumed normally via plan.consumed.
                        first_ref = repair_refs[0]
                        r_first = fresh_by_ref[first_ref]
                        p_first = self._props_of(r_first)
                        out_for_first = out_st.with_count(1)
                        ip_first = self.build_profile_dict_for_datapack(out_for_first)
                        if ip_first is not None:
                            p_first["item_profile"] = ip_first
                        p_first["servings_remaining"] = 1
                        p_first["servings_total"] = 1
                        loc_first = str(r_first["location"] or "desk")
                        conn.execute(
                            "UPDATE items_state SET physical_props_json=?, stack_json=?, stack_hash=?, status='seen', location=?, placed_slot='', updated_at=? WHERE item_id=?",
                            (json.dumps(p_first, ensure_ascii=False), json.dumps(out_for_first.to_dict(), ensure_ascii=False), out_for_first.stack_hash(), loc_first, now_ts, first_ref),
                        )
                        if len(repair_refs) >= 2:
                            second_ref = repair_refs[1]
                            conn.execute(
                                "UPDATE items_state SET status='consumed', location='archived', placed_slot='', updated_at=? WHERE item_id=?",
                                (now_ts, second_ref),
                            )

                    produced_uid = ""
                    merged_into = ""

                    if repair_refs:
                        produced_uid = repair_refs[0]
                    else:
                        # Try stacking into existing identical (item_id, stack_hash) pile on desk (non-equipped, not formal display)
                        if merge_output and out_st.get("ihh:tool") is None and out_st.max_stack_size(reg.get(out_st.item_id)) > 1:
                            cand_rows = conn.execute(
                                "SELECT * FROM items_state WHERE stack_hash=? AND item_key=? AND location='desk' AND status IN ('seen','unseen') AND placed_slot=''",
                                (out_st.stack_hash(), out_st.item_id),
                            ).fetchall()
                            for cr in cand_rows:
                                c_st = self.stack_from_row(cr)
                                c_props = self._props_of(cr)
                                cap = out_st.max_stack_size(reg.get(out_st.item_id))
                                merged = c_st.merge(out_st, reg.get(out_st.item_id), max_stack=cap)
                                if merged is not None and c_st.count + out_st.count <= cap:
                                    produced_uid = str(cr["item_id"])
                                    c_props["servings_total"] = int(c_props.get("servings_total", 1) or 1) + int(out_st.count)
                                    c_props["servings_remaining"] = int(c_props.get("servings_remaining", 1) or 1) + int(out_st.count)
                                    m_st = merged.with_count(int(c_props["servings_remaining"]))
                                    c_props["item_profile"] = self.build_profile_dict_for_datapack(m_st) or c_props.get("item_profile") or {}
                                    # Provenance batch for this crafted batch
                                    self.add_provenance_batch_conn(
                                        conn, stack_uid=produced_uid, origin_actor_id=str(actor_id or "self"),
                                        origin_name=str(actor_name or "亲手制作"), origin_kind="craft", source_umo="space:craft",
                                        received_at=now_ts, qty=int(out_st.count),
                                    )
                                    c_props["provenance"] = self.format_provenance_conn(conn, produced_uid, "亲手制作")
                                    conn.execute(
                                        "UPDATE items_state SET physical_props_json=?, stack_json=?, stack_hash=?, updated_at=? WHERE item_id=?",
                                        (json.dumps(c_props, ensure_ascii=False), json.dumps(m_st.to_dict(), ensure_ascii=False), m_st.stack_hash(), now_ts, produced_uid),
                                    )
                                    merged_into = produced_uid
                                    break

                        if not merged_into:
                            from .models import make_id
                            ev_id = make_id("evpack")
                            item_pk = make_id("itm")
                            produced_uid = item_pk
                            ip = self.build_profile_dict_for_datapack(out_st)
                            p_new: dict[str, Any] = {
                                "servings_total": int(out_st.count),
                                "servings_remaining": int(out_st.count),
                                "storable": bool(out_st.get("ihh:perishable") is not None),
                                "namespace_id": f"pack:{out_st.item_id}",
                                "item_def_id": out_st.item_id,
                                "tags": list(out_st.get("ihh:tags") or []),
                                "temp": "none",
                            }
                            if ip is not None:
                                p_new["item_profile"] = ip
                            sensory = out_st.get("ihh:interaction_cue") or {}
                            if isinstance(sensory, dict) and sensory.get("sensory_prompt"):
                                p_new["sensory"] = str(sensory["sensory_prompt"])[:90]
                            p_new["provenance"] = f"亲手制作 · {str(actor_name or '').strip()}" if actor_name else "亲手制作"
                            affs = ["inspect", "consume", "place", "store", "leave_on_desk"] if not (ip or {}).get("inedible") else ["inspect", "place", "store", "equip", "leave_on_desk"]
                            if out_st.get("ihh:equippable"):
                                affs.append("equip")
                            conn.execute(
                                """
                                INSERT INTO space_events
                                (event_id, ts, kind, actor_id, actor_name, source_umo, trust_tier,
                                 item_key, display_name, payload_json, idempotency_key)
                                VALUES (?, ?, 'craft', ?, ?, 'space:craft', 'self', ?, ?, ?, ?)
                                """,
                                (ev_id, now_ts, str(actor_id or "self"), str(actor_name or "角色"), out_st.item_id, out_st.display_name(reg.get(out_st.item_id)), json.dumps({"recipe_id": recipe.recipe_id, "component_stack": out_st.to_dict()}, ensure_ascii=False), make_id("idem")),
                            )
                            conn.execute(
                                "INSERT INTO event_consumption (event_id, status, seen_count) VALUES (?, 'unseen', 0)",
                                (ev_id,),
                            )
                            conn.execute(
                                """
                                INSERT INTO items_state
                                (item_id, event_id, item_key, display_name, sender_id, sender_name,
                                 source_scope, received_at, physical_props_json, affordances_json,
                                 location, status, updated_at, stack_json, stack_hash, placed_slot)
                                VALUES (?, ?, ?, ?, ?, ?, 'space:craft', ?, ?, ?, 'desk', 'unseen', ?, ?, ?, '')
                                """,
                                (
                                    item_pk, ev_id, out_st.item_id, out_st.display_name(reg.get(out_st.item_id)),
                                    str(actor_id or "self"), str(actor_name or ""), now_ts,
                                    json.dumps(p_new, ensure_ascii=False), json.dumps(affs, ensure_ascii=False), now_ts,
                                    json.dumps(out_st.to_dict(), ensure_ascii=False), out_st.stack_hash(),
                                ),
                            )
                            self.add_provenance_batch_conn(
                                conn, stack_uid=item_pk, origin_actor_id=str(actor_id or "self"),
                                origin_name=str(actor_name or "亲手制作"), origin_kind="craft", source_umo="space:craft",
                                received_at=now_ts, qty=int(out_st.count),
                            )

                    self._reconcile_auras_conn(conn, now_ts)
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise

        dname = out_st.display_name(reg.get(out_st.item_id))
        extra_sens = (plan.meta or {}).get("sensory_prompt") or ""
        msg = f"按配方「{recipe.name or recipe.recipe_id}」制作完成：得到 **{dname} ×{out_st.count}**" + (f"（已合并进桌面同款堆叠）" if merged_into else "") + "。"
        if extra_sens:
            msg += f"\n手账感官记录：{extra_sens}"
        if plan.broken_tool_refs:
            msg += "\n（有一件工具耐久耗尽损坏了。）"
        return True, msg, {
            "recipe_id": recipe.recipe_id, "type": plan.type, "result_item_id": out_st.item_id,
            "count": out_st.count, "stack_uid": produced_uid, "merged_into": merged_into,
            "stack_hash": out_st.stack_hash(), "meta": dict(plan.meta or {}),
        }

    def _connect_read_rows(self):
        conn = self.store._connect()
        return conn.execute(
            "SELECT * FROM items_state WHERE status IN ('unseen','seen','stale','placed') AND location NOT IN ('trash','archived') ORDER BY received_at ASC"
        ).fetchall()

    def list_pack_recipes(self, keyword: str = "", limit: int = 30) -> str:
        rb = self.get_recipe_book()
        reg = self.get_registry()
        kw = str(keyword or "").strip()
        rows = self._connect_read_rows()
        avail_stacks = [self.stack_from_row(r) for r in rows if str(r["status"] or "") != "equipped"]
        avail_ids = {s.item_id for s in avail_stacks}
        # Check craftability via find_matching
        matches_map = {r.recipe_id: ok for r, ok in rb.find_matching(avail_stacks, reg)}
        out_lines: list[str] = []
        for r in rb.all_recipes():
            if kw and kw not in r.name and kw not in r.recipe_id and kw not in (r.group or ""):
                continue
            can = bool(matches_map.get(r.recipe_id, False))
            reqs = []
            for ing in r.ingredients:
                target = f"#{ing.tag}" if ing.tag else str(ing.item or "?")
                reqs.append(f"{target}×{int(ing.count or 1)}" if int(ing.count or 1) > 1 else target)
            tag_s = f"｜特殊:{r.special_kind}" if r.type == "special" and r.special_kind else ""
            mark = "✓可做" if can else "·缺料"
            out_lines.append(f"- [{mark}] `{r.recipe_id}` {r.name}（{r.type}{tag_s}）：{' + '.join(reqs[:5])} -> {r.result_item}×{r.result_count}")
            if len(out_lines) >= max(1, min(80, int(limit))):
                break
        if not out_lines:
            return f"配方数据包中未找到匹配「{kw or '全部'}」的配方（共加载 {len(rb)} 个配方）。"
        return f"组件配方数据包（共 {len(rb)} 个配方，当前筛选出以下条目）：\n" + "\n".join(out_lines)

    def inspect_component_suffix(self, target: str) -> str:
        with self.store._lock:
            conn = self.store._connect()
            row = self.find_row_conn(conn, target)
            if row is None:
                return ""
            st = self.stack_from_row(row)
            parts: list[str] = []
            cn = st.get("ihh:custom_name")
            if cn and str(cn) != str(row["display_name"]):
                parts.append(f"专属名「{cn}」")
            lore = st.get("ihh:lore") or []
            if lore:
                parts.append("手记：" + " / ".join(str(x) for x in lore[:2])[:70])
            fl = st.get("ihh:flavor_profile") or {}
            if isinstance(fl, dict) and (fl.get("subtitle") or fl.get("score") is not None):
                parts.append(f"风味：{fl.get('subtitle') or '本味'}")
            brew = st.get("ihh:brew") or {}
            if isinstance(brew, dict) and brew.get("abv") is not None:
                notes = "、".join(str(x) for x in (brew.get("aroma_notes") or [])[:3])
                parts.append(f"{float(brew['abv']):.1f}%vol（{notes}）")
            eq = st.get("ihh:equippable") or {}
            if isinstance(eq, dict) and eq.get("slot"):
                parts.append(f"可装备槽：{eq['slot']}")
            if st.get("ihh:mood_aura"):
                ps = str(row["placed_slot"] or "")
                parts.append("展示光环已开启" if ps else "摆入正式展示槽后开启光环")
            dmg = st.get("ihh:damage", 0)
            md = st.get("ihh:max_damage")
            if md:
                parts.append(f"耐久 {int(md) - int(dmg)}/{int(md)}")
            ph = st.get("ihh:pharma") or {}
            pk = (ph.get("pk") or {}) if isinstance(ph, dict) else {}
            hot_c = float(pk.get("caffeine", 0.0) or 0.0)
            alc = float(pk.get("alcohol", 0.0) or 0.0)
            if hot_c > 0 or alc > 0:
                parts.append(f"药理：咖啡因{hot_c:.0f}mg/酒精{alc:.1f}ml")
            if not parts:
                return ""
            return "；组件信息：" + "；".join(parts)[:180]


def component_profile_dict(stack: ItemStack, registry: ItemComponentRegistry) -> dict[str, Any] | None:
    """Build `item_profile` dict from materialized components for datapack items (no store required)."""
    if registry.get(stack.item_id) is None:
        return None
    food_c = stack.get("ihh:food") or None
    brew_c = stack.get("ihh:brew") or None
    consum_c = stack.get("ihh:consumable") or None
    pharma = stack.get("ihh:pharma") or {}
    pk = dict(pharma.get("pk") or {}) if isinstance(pharma, dict) else {}
    direct = list(pharma.get("direct_effects") or []) if isinstance(pharma, dict) else []
    tags = [str(t) for t in (stack.get("ihh:tags") or [])]
    is_drink = (
        bool(brew_c)
        or any(t.startswith("drink:") or t == "drink" for t in tags)
        or (any(float(pk.get(k, 0.0) or 0.0) > 0 for k in ("alcohol", "hydration", "caffeine", "theanine")) and not food_c)
    )
    nutrition = float((food_c or {}).get("nutrition", 0.0) or 0.0)
    if nutrition > 0:
        pk["satiety"] = max(float(pk.get("satiety", 0.0) or 0.0), nutrition)
    if consum_c and "hydration" not in pk and is_drink:
        pk["hydration"] = 0.12
    has_edible_source = bool(food_c) or brew_c is not None or consum_c is not None or any(
        float(pk.get(k, 0.0) or 0.0) > 0 for k in ("satiety", "hydration", "alcohol", "sugar", "caffeine")
    )
    has_utility_comp = isinstance(stack.get("ihh:utility"), dict)
    inedible = True if has_utility_comp else (not has_edible_source)
    phys: dict[str, Any] = dict(pk)
    stew = stack.get("ihh:suspicious_stew_effects") or {}
    if isinstance(stew, dict):
        for ef in stew.get("effects") or []:
            if isinstance(ef, dict) and ef.get("effect_id"):
                direct.append({
                    "effect_id": str(ef["effect_id"]),
                    "amplifier": int(ef.get("amplifier", 0) or 0),
                    "duration_sec": float(ef.get("duration_sec", ef.get("duration", 1800.0)) or 1800.0),
                    "name": str(ef.get("name") or "迷之炖菜效果"),
                    "cue_text": str(ef.get("cue_text") or ef.get("cue") or "吃完迷之炖菜后泛起奇妙感觉"),
                })
    if direct:
        phys["direct_effects"] = direct
    mood = dict(stack.get("ihh:mood_effects") or {})
    category = "utility" if has_utility_comp else ("drink" if (not inedible and is_drink) else ("food" if not inedible else ("decor" if stack.get("ihh:mood_aura") else "keepsake")))
    perish = stack.get("ihh:perishable") or {}
    shelf_h = float(perish.get("shelf_life_hours", 72.0) or 72.0) if isinstance(perish, dict) else 72.0
    return {
        "item_key": stack.item_id,
        "display_aliases": [stack.display_name(registry.get(stack.item_id))],
        "category": category,
        "phys_effects": phys,
        "mood_effects": mood,
        "craft_role": "finished",
        "shelf_life_hours": shelf_h,
        "inedible": inedible,
        "forbidden": False,
        "source": "component_pack",
        "gm_reasoning": "来自 MC Data Components 物化组件卡（food/pharma/flavor 直接驱动）",
        "updated_at": time.time(),
        **({"utility_profile": dict(stack.get("ihh:utility"))} if has_utility_comp else {}),
    }

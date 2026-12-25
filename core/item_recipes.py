"""MC 1.20.5+ / 1.21 Data Components 纯 Python 配方引擎（零网络、零 LLM、零 AstrBot 依赖）。

核心约定
========
1. `IngredientSpec.count` 与 `craft_times`：
   - 单个 spec 的总需求件数为 `need = max(1, ing.count) * clamp(craft_times, 1, 64)`。
   - 非工具堆叠按剩余可用件数 `rem` 逐 spec 递减扣减：同一个 stack 若剩余 `n` 件，可一次满足
     多个 spec 的累计件数需求（例如 sugar stack 有 3 件，spec A 需 1 件、spec B 需 1 件，
     只需同一个 stack 即可同时满足两条 spec，最终 `consumed` 对该 `ref` 合并记 `(ref, 2)`）。
   - `craft_times` 倍乘每条 spec 的需求件数；普通配方结果数量为 `result_count * craft_times`。

2. 工具匹配与耐久损耗（不消耗工具本体）：
   - 工具判定：`ing.is_tool_like(stack)`（`consume is False` 或 stack 含非 None `ihh:tool` 组件）。
   - 例外（smithing_transform）：`base` / `addition` / `template` 核心槽位是“消耗并替换为新物品”的
     锻造槽，即使 base 带有 `ihh:tool` 也按普通物品从 `rem` 扣入 `consumed`（不产 `tool_deltas`），
     不同核心槽位强制占用不同 `ref` stack。
   - 每条 spec 先按 FIFO 匹配非工具堆叠（先 `item` 精确匹配、后 `tag` 标签匹配），不足部分再匹配
     未占用的工具堆叠。非工具堆叠每承担 `u` 件就从 `rem` 减 `u` 并在 `consumed` 累加 `u`。
   - 工具堆叠承担槽位占位：每个工具堆叠被匹配到时承担 `u=1` 件单位，`consumed` 记 0（即不写入），
     耐久损耗累加 `ihh:tool.durability_cost`（默认 1）到该 `ref` 的工具状态，最终生成 `tool_deltas`
     中的新 `ItemStack`（通过 `with_component("ihh:damage", ...)` 返回，绝不修改输入 stack）。
   - 同一 `ref` 的工具在一个 `plan_craft` 中只允许被占用一次（工具槽按不同 stack 实例 / 不同 `ref`
     计，绝不重复借同一把刀充数）。因此两条 `{"item": "ihh:chef_knife"}`（各 count=1）需要输入里
     有 2 个不同的 chef_knife stack（不同 `ref`）。
   - 若工具 `ihh:max_damage > 0` 且非 `ihh:unbreakable`，累计损耗后 `damage >= max_damage` 时该
     `ref` 同时写入 `broken_tool_refs`（仍保留在 `tool_deltas` 供调用方查看最终状态，由调用方决定销毁）。
   - 无耐久工具（如 `consume=False` 的容器碗）只占位不消耗，不产生 `tool_deltas` 数值变化。

3. 纯函数与失败零消耗（copy-on-write）：
   - 任何失败（材料不足、special handler 失败/抛错、未知 special_kind）都返回 `ok=False` 且
     `consumed=()`、`tool_deltas=()`、`broken_tool_refs=()`、`result=None`，绝不产生半成品扣减计划。
   - special_kind 非空且非 `"generic"` 的配方：先校验并匹配材料，再调用 handler 计算动态结果
     （handler 内部惰性导入 `core.flavor_model`），全部成功后才汇总 `consumed` / `tool_deltas`。

4. `repair` 修理特判：
   - handler 从 `matched_stacks` 找 2 个不同 `ref`、相同 `item_id` 且 `max_damage > 0` 的物品，
     按 MC 耐久语义将两件物品剩余耐久相加 +5% 奖励并封顶：`new_damage = max(0, max_damage - min(max_damage, (max_damage-d1)+(max_damage-d2)+int(max_damage*0.05)))`（0 为满耐久），返回 count=1 的结果 stack。
    - `plan_craft` 将 `meta["repair_pair_refs"]` 中列出的物品的 `ref` 从 `consumed` 与 `tool_deltas` /
      `broken_tool_refs` 中剔除：调用方写回时用 `plan.result` 替换 `ref1`（首个 ref）对应的旧 stack，
      并删除 `repair_pair_refs[1:]` 对应的旧 stack（其余非修理对辅料仍按 `consumed` 正常扣减）。
    - 同时兼容“单工具 + 修理材料（如 iron_ingot）”模式：当找不到两件同 item_id 的可修复物品、
      但存在一件带 `max_damage > 0` 的物品时，按 `params.repair_amount`（默认 max_damage 的 25%）
      扣减其 `damage` 产出修复结果，`repair_pair_refs` 只含该工具 `ref`（铁锭等修理材料走 `consumed`
      正常按件扣减，不会被整堆删除）。
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .item_components import (
    ComponentValidationError,
    ItemComponentRegistry,
    ItemDefinition,
    ItemStack,
    normalize_component_id,
    normalize_tag,
)

RECIPE_TYPE_SHAPELESS = "shapeless"
RECIPE_TYPE_SPECIAL = "special"
RECIPE_TYPE_SMITHING = "smithing_transform"

_CORE_SMITHING_ROLES = frozenset({"base", "addition", "template"})


def normalize_recipe_type(raw: str) -> str:
    """Normalize datapack / ihh recipe type strings to shapeless | special | smithing_transform.

    Raises ValueError for unknown recipe types.
    """
    r = str(raw or "").strip().lower()
    if r.startswith("ihh:"):
        r = r[4:]
    elif r.startswith("mc:"):
        r = "minecraft:" + r[3:]

    if r in ("shapeless", "crafting_shapeless", "minecraft:crafting_shapeless"):
        return RECIPE_TYPE_SHAPELESS
    if r in ("special", "crafting_special") or r.startswith("minecraft:crafting_special_") or r.startswith("crafting_special_"):
        return RECIPE_TYPE_SPECIAL
    if r in ("smithing_transform", "minecraft:smithing_transform"):
        return RECIPE_TYPE_SMITHING
    raise ValueError(f"Unknown recipe type: {raw!r}")


def extract_special_kind(raw_type: str, data: dict) -> str:
    """Extract special_kind from explicit field / params, or minecraft:crafting_special_repair type."""
    data = data if isinstance(data, dict) else {}
    sk = data.get("special_kind")
    if not sk and isinstance(data.get("params"), dict):
        sk = data["params"].get("special_kind")
    if sk:
        return str(sk).strip()
    if str(raw_type or "").strip().lower() == "minecraft:crafting_special_repair":
        return "repair"
    return ""


def _stack_matches_tag(stack: ItemStack, tag: str, tag_ids: set[str]) -> bool:
    """Tag match checks registry tag index AND materialized stack's own `ihh:tags` component."""
    from .item_components import normalize_tag as _nt

    if stack.item_id in tag_ids:
        return True
    own = stack.get("ihh:tags") or []
    if isinstance(own, list):
        want = _nt(tag)
        return any(_nt(str(t)) == want for t in own)
    return False


@dataclass(frozen=True, slots=True)
class IngredientSpec:
    """Single ingredient requirement.

    `count` is the number of item units required per craft (multiplied by `craft_times`).
    `consume=False` marks this ingredient as a non-consumed (tool-like) requirement.
    """

    item: str | None = None
    tag: str | None = None
    count: int = 1
    consume: bool = True

    @classmethod
    def from_any(cls, obj: Any) -> "IngredientSpec":
        if isinstance(obj, IngredientSpec):
            return obj
        if isinstance(obj, (list, tuple)):
            if not obj:
                raise ValueError("Empty ingredient alternative list")
            # MC 多选一 JSON 数组形式：[{"item": "a"}, {"item": "b"}] -> 取首个候选
            return cls.from_any(obj[0])
        if isinstance(obj, str):
            s = obj.strip()
            if not s:
                raise ValueError("Empty ingredient string")
            if s.startswith("#") or s.startswith("tag:"):
                return cls(tag=normalize_tag(s), item=None, count=1, consume=True)
            return cls(item=s, tag=None, count=1, consume=True)
        if isinstance(obj, dict):
            item = obj.get("item")
            if item is None and "id" in obj and "tag" not in obj:
                item = obj.get("id")
            tag = obj.get("tag")
            if isinstance(item, str):
                item_s = item.strip()
                if item_s.startswith("#") or item_s.startswith("tag:"):
                    tag = tag or item_s
                    item = None
                else:
                    item = item_s or None
            elif item is not None:
                item = str(item).strip() or None
            if tag is not None:
                tag = normalize_tag(str(tag))
                if not tag:
                    tag = None
            cnt = max(1, int(obj.get("count", 1) if obj.get("count") is not None else 1))
            consume = bool(obj.get("consume", True)) if obj.get("consume") is not None else True
            if item is None and tag is None:
                raise ValueError(f"IngredientSpec requires 'item' or 'tag': {obj!r}")
            return cls(item=item, tag=tag, count=cnt, consume=consume)
        raise TypeError(f"Unsupported IngredientSpec source: {type(obj)!r}")

    def matches(self, stack: ItemStack, registry: ItemComponentRegistry) -> bool:
        if not isinstance(stack, ItemStack):
            return False
        if self.item is not None and stack.item_id != self.item:
            return False
        if self.tag is not None and not _stack_matches_tag(stack, self.tag, registry.items_in_tag(self.tag)):
            return False
        return self.item is not None or self.tag is not None

    def is_tool_like(self, stack: ItemStack) -> bool:
        return self.consume is False or stack.get("ihh:tool") is not None

    def to_dict(self) -> dict[str, Any]:
        return {"item": self.item, "tag": self.tag, "count": int(self.count), "consume": bool(self.consume)}


@dataclass(frozen=True, slots=True)
class RecipeEntry:
    recipe_id: str
    type: str
    ingredients: tuple[IngredientSpec, ...] = ()
    result_item: str = ""
    result_count: int = 1
    result_patch: dict = field(default_factory=dict)
    name: str = ""
    group: str = ""
    category: str = "food"
    special_kind: str = ""
    params: dict = field(default_factory=dict)
    priority: int = 10

    def __post_init__(self) -> None:
        object.__setattr__(self, "ingredients", tuple(IngredientSpec.from_any(i) for i in (self.ingredients or ())))
        object.__setattr__(self, "result_patch", copy.deepcopy(dict(self.result_patch or {})))
        object.__setattr__(self, "params", copy.deepcopy(dict(self.params or {})))

    @classmethod
    def from_dict(cls, data: dict) -> "RecipeEntry":
        if not isinstance(data, dict):
            raise ValueError(f"Recipe data must be dict, got {type(data)!r}")
        recipe_id = str(data.get("recipe_id") or data.get("id") or "").strip()
        if not recipe_id:
            raise ValueError(f"Recipe requires non-empty recipe_id/id: {data!r}")
        raw_type = data.get("type", RECIPE_TYPE_SHAPELESS)
        rtype = normalize_recipe_type(raw_type)
        special_kind = extract_special_kind(raw_type, data)

        params = copy.deepcopy(data.get("params")) if isinstance(data.get("params"), dict) else {}
        raw_ings = data.get("ingredients") or []
        if not isinstance(raw_ings, list):
            raise ValueError(f"ingredients must be list for {recipe_id}")
        explicit_ings = [IngredientSpec.from_any(el) for el in raw_ings]

        roles_in_params = params.get("slot_roles")
        roles_in_data = data.get("slot_roles")
        explicit_roles = roles_in_data if isinstance(roles_in_data, list) else (
            roles_in_params if isinstance(roles_in_params, list) else None
        )

        if rtype == RECIPE_TYPE_SMITHING:
            slot_ings: list[IngredientSpec] = []
            slot_roles: list[str] = []
            for key, role in (("template", "template"), ("base", "base"), ("addition", "addition")):
                val = data.get(key)
                if val is not None and val != {} and val != "":
                    slot_ings.append(IngredientSpec.from_any(val))
                    slot_roles.append(role)
            if slot_ings:
                ings = slot_ings + explicit_ings
                if explicit_roles is not None and len(explicit_roles) == len(ings):
                    final_roles = [str(r) for r in explicit_roles]
                else:
                    final_roles = slot_roles + ["shapeless"] * len(explicit_ings)
            else:
                ings = explicit_ings
                if explicit_roles is not None and len(explicit_roles) == len(ings):
                    final_roles = [str(r) for r in explicit_roles]
                else:
                    positional = ("base", "addition", "template")
                    final_roles = [positional[i] if i < len(positional) else "shapeless" for i in range(len(ings))]
            params["slot_roles"] = list(final_roles)
        else:
            ings = explicit_ings
            if explicit_roles is not None and len(explicit_roles) == len(ings):
                params["slot_roles"] = [str(r) for r in explicit_roles]

        # Result parsing: result dict / string and/or top-level result_item/result_count/result_patch
        patch: dict[str, Any] = {}
        for k, v in (data.get("result_patch") or {}).items():
            patch[normalize_component_id(str(k))] = copy.deepcopy(v)

        result_item = ""
        result_count = data.get("result_count", 1)
        raw_result = data.get("result")
        if isinstance(raw_result, dict):
            result_item = str(raw_result.get("id") or raw_result.get("item_id") or "").strip()
            if "count" in raw_result and raw_result["count"] is not None:
                result_count = raw_result["count"]
            comps = raw_result.get("components")
            if isinstance(comps, dict):
                for k, v in comps.items():
                    patch[normalize_component_id(str(k))] = copy.deepcopy(v)
            rpatch = raw_result.get("patch")
            if isinstance(rpatch, dict):
                for k, v in rpatch.items():
                    patch[normalize_component_id(str(k))] = copy.deepcopy(v)
        elif isinstance(raw_result, str):
            result_item = raw_result.strip()

        if not result_item:
            result_item = str(data.get("result_item") or "").strip()
        try:
            result_count_i = max(1, int(result_count if result_count is not None else 1))
        except (TypeError, ValueError):
            result_count_i = 1

        return cls(
            recipe_id=recipe_id,
            type=rtype,
            ingredients=tuple(ings),
            result_item=result_item,
            result_count=result_count_i,
            result_patch=patch,
            name=str(data.get("name") or ""),
            group=str(data.get("group") or ""),
            category=str(data.get("category") or "food"),
            special_kind=special_kind,
            params=params,
            priority=int(data.get("priority", 10) if data.get("priority") is not None else 10),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "type": self.type,
            "ingredients": [ing.to_dict() for ing in self.ingredients],
            "result_item": self.result_item,
            "result_count": int(self.result_count),
            "result_patch": copy.deepcopy(self.result_patch),
            "name": self.name,
            "group": self.group,
            "category": self.category,
            "special_kind": self.special_kind,
            "params": copy.deepcopy(self.params),
            "priority": int(self.priority),
        }


@dataclass(frozen=True, slots=True)
class CraftInput:
    """Caller input stack wrapper: `ref` is an opaque caller handle (e.g. SQLite stack_uid)."""

    ref: Any
    stack: ItemStack


@dataclass(frozen=True, slots=True)
class CraftPlan:
    ok: bool
    reason: str
    recipe_id: str
    type: str
    consumed: tuple[tuple[Any, int], ...] = ()
    tool_deltas: tuple[tuple[Any, ItemStack], ...] = ()
    broken_tool_refs: tuple[Any, ...] = ()
    result: ItemStack | None = None
    meta: dict = field(default_factory=dict)


@dataclass
class SpecialContext:
    recipe: RecipeEntry
    inputs: list[CraftInput]
    registry: ItemComponentRegistry
    craft_times: int
    custom_name: str
    custom_lore: str
    seasonings: list | None
    heat: str
    duration_sec: float | None
    extra_params: dict
    matched_stacks: list[ItemStack] = field(default_factory=list)
    matched_refs: list[Any] = field(default_factory=list)

    @property
    def params(self) -> dict:
        return {**(self.recipe.params or {}), **(self.extra_params or {})}

    def matched_non_tool_stacks(self) -> list[ItemStack]:
        return [s for s in self.matched_stacks if not _has_tool_component(s, self.registry)]


SPECIAL_HANDLERS: dict[str, Callable[[SpecialContext], tuple[ItemStack | None, str, dict]]] = {}


def register_special_handler(name: str, fn: Callable[[SpecialContext], tuple[ItemStack | None, str, dict]]) -> None:
    key = str(name or "").strip()
    if not key:
        raise ValueError("special handler name must be non-empty")
    SPECIAL_HANDLERS[key] = fn


# ---------------------------------------------------------------------------
# Internal pure helpers
# ---------------------------------------------------------------------------


def _stack_comp(stack: ItemStack, key: str, registry: ItemComponentRegistry | None = None, default: Any = None) -> Any:
    defn = registry.get(stack.item_id) if registry is not None else None
    return stack.get(key, default, definition=defn)


def _has_tool_component(stack: ItemStack, registry: ItemComponentRegistry | None = None) -> bool:
    return _stack_comp(stack, "ihh:tool", registry) is not None


def _is_tool_for_spec(spec: IngredientSpec, stack: ItemStack, registry: ItemComponentRegistry) -> bool:
    return spec.consume is False or _has_tool_component(stack, registry)


def _stack_display_or_name(stack: ItemStack, registry: ItemComponentRegistry) -> str:
    nm = _stack_comp(stack, "ihh:item_name", registry)
    if nm:
        return str(nm)
    return stack.display_name(registry.get(stack.item_id))


def _create_result_stack(
    registry: ItemComponentRegistry,
    item_id: str,
    count: int,
    patch: dict[str, Any],
) -> ItemStack:
    cnt = max(1, int(count))
    if registry.get(item_id) is not None:
        return registry.create_stack(item_id, count=cnt, patch=patch or {}, materialize=True)
    return ItemStack(item_id=item_id, count=cnt, patch=patch or {}).materialize_empty()


def _materialize_result(stack: ItemStack, registry: ItemComponentRegistry) -> ItemStack:
    if not stack.is_materialized():
        return registry.materialize(stack)
    return stack


def _apply_customizations(
    stack: ItemStack,
    custom_name: str,
    custom_lore: str,
) -> ItemStack:
    out = stack
    if custom_name:
        out = out.with_component("ihh:custom_name", custom_name)
    if custom_lore:
        lore = out.get("ihh:lore")
        if isinstance(lore, str):
            lore_list = [lore]
        elif isinstance(lore, (list, tuple)):
            lore_list = [str(x) for x in lore]
        else:
            lore_list = []
        new_lore = lore_list + [str(custom_lore)]
        if not lore_list or lore_list[-1] != str(custom_lore):
            out = out.with_component("ihh:lore", new_lore)
    return out


def _durability_cost_of(stack: ItemStack, registry: ItemComponentRegistry) -> int:
    tcomp = _stack_comp(stack, "ihh:tool", registry)
    if isinstance(tcomp, dict):
        raw = tcomp.get("durability_cost")
        if raw is not None:
            return max(0, int(raw))
    return 1


class _MatchState:
    __slots__ = (
        "ok", "reason", "used_non_tool", "tool_damage", "tool_base_stack", "tool_order",
        "input_order", "matched_stacks", "matched_refs", "role_refs",
    )

    def __init__(self) -> None:
        self.ok = False
        self.reason = "insufficient_materials"
        self.used_non_tool: dict[Any, int] = {}
        self.tool_damage: dict[Any, int] = {}
        self.tool_base_stack: dict[Any, ItemStack] = {}
        self.tool_order: list[Any] = []
        self.input_order: list[Any] = []
        self.matched_stacks: list[ItemStack] = []
        self.matched_refs: list[Any] = []
        self.role_refs: dict[str, Any] = {}


def _match_materials(
    recipe: RecipeEntry,
    inputs: list[CraftInput],
    registry: ItemComponentRegistry,
    times: int,
) -> _MatchState:
    """Pure copy-on-write material matcher. Never mutates `inputs` or any ItemStack."""
    st = _MatchState()
    entries: list[dict[str, Any]] = []
    for ci in inputs:
        if not isinstance(ci.stack, ItemStack):
            continue
        ref = ci.ref
        if ref not in st.input_order:
            st.input_order.append(ref)
        entries.append({"ref": ref, "stack": ci.stack, "rem": int(ci.stack.count), "has_tool": _has_tool_component(ci.stack, registry)})

    ingredients = list(recipe.ingredients or ())
    is_smithing = recipe.type == RECIPE_TYPE_SMITHING
    raw_roles = (recipe.params or {}).get("slot_roles")
    if is_smithing and isinstance(raw_roles, list) and len(raw_roles) == len(ingredients):
        roles = [str(r) for r in raw_roles]
    elif is_smithing:
        positional = ("base", "addition", "template")
        roles = [positional[i] if i < len(positional) else "shapeless" for i in range(len(ingredients))]
    else:
        roles = ["shapeless"] * len(ingredients)

    occupied_tool_refs: set[Any] = set()
    occupied_smithing_refs: set[Any] = set()
    seen_matched_refs: set[Any] = set()
    is_repair = recipe.special_kind == "repair"
    tag_cache: dict[str, set[str]] = {}

    def _record_matched(ref: Any, stack: ItemStack) -> None:
        if ref not in seen_matched_refs:
            seen_matched_refs.add(ref)
            st.matched_refs.append(ref)
            st.matched_stacks.append(stack)

    for idx, ing in enumerate(ingredients):
        need_left = max(1, int(ing.count)) * times
        role = roles[idx]
        core_slot = is_smithing and role in _CORE_SMITHING_ROLES
        blocked_refs = occupied_smithing_refs if core_slot else set()
        tag_items: set[str] = set()
        if ing.tag is not None:
            if ing.tag not in tag_cache:
                tag_cache[ing.tag] = set(registry.items_in_tag(ing.tag))
            tag_items = tag_cache[ing.tag]

        def _eligible(ent: dict, want_item: bool) -> bool:
            if need_left <= 0:
                return False
            ref = ent["ref"]
            s: ItemStack = ent["stack"]
            if ref in blocked_refs:
                return False
            if want_item:
                if not ing.item or s.item_id != ing.item:
                    return False
            else:
                if not ing.tag or not _stack_matches_tag(s, ing.tag, tag_items):
                    return False
            return ing.matches(s, registry)

        # 1) Non-tool passes: exact item first, then tag, FIFO order of inputs.
        # Smithing core slots (base/addition/template) are consumed and replaced by result stack,
        # so they always consume from `rem` into `consumed` even if base carries `ihh:tool`.
        is_tool_flags = [
            False if core_slot else (ent["has_tool"] or ing.consume is False)
            for ent in entries
        ]
        for want_item in ((True, False) if ing.item else (False,)):
            if need_left <= 0:
                break
            for e_idx, ent in enumerate(entries):
                if need_left <= 0:
                    break
                if is_tool_flags[e_idx] or ent["rem"] <= 0:
                    continue
                if not _eligible(ent, want_item):
                    continue
                # Repair and smithing core slots use 1 unit per distinct stack instance (slot ref occupied)
                if is_repair or core_slot:
                    u = min(need_left, 1, ent["rem"])
                else:
                    u = min(need_left, ent["rem"])
                ent["rem"] -= u
                need_left -= u
                st.used_non_tool[ent["ref"]] = st.used_non_tool.get(ent["ref"], 0) + u
                _record_matched(ent["ref"], ent["stack"])
                if core_slot:
                    occupied_smithing_refs.add(ent["ref"])
                    st.role_refs.setdefault(role, ent["ref"])

        # 2) Tool passes: exact item first, then tag; each tool stack occupies 1 slot unit (u=1)
        for want_item in (() if core_slot else ((True, False) if ing.item else (False,))):
            if need_left <= 0:
                break
            for e_idx, ent in enumerate(entries):
                if need_left <= 0:
                    break
                if not (ent["has_tool"] or ing.consume is False):
                    continue
                ref = ent["ref"]
                if ref in occupied_tool_refs or ref in blocked_refs:
                    continue
                if not _eligible(ent, want_item):
                    continue
                u = 1
                need_left -= u
                occupied_tool_refs.add(ref)
                dc = _durability_cost_of(ent["stack"], registry)
                st.tool_damage[ref] = st.tool_damage.get(ref, 0) + dc
                st.tool_base_stack.setdefault(ref, ent["stack"])
                if ref not in st.tool_order:
                    st.tool_order.append(ref)
                _record_matched(ref, ent["stack"])
                if core_slot:
                    occupied_smithing_refs.add(ref)
                    st.role_refs.setdefault(role, ref)

        if need_left > 0:
            st.ok = False
            st.reason = "insufficient_materials"
            return st

    st.ok = True
    st.reason = ""
    return st


def _compute_tool_effects(
    st: _MatchState,
    registry: ItemComponentRegistry,
) -> tuple[tuple[tuple[Any, ItemStack], ...], tuple[Any, ...]]:
    deltas: list[tuple[Any, ItemStack]] = []
    broken: list[Any] = []
    for ref in st.tool_order:
        base_s = st.tool_base_stack[ref]
        delta = st.tool_damage.get(ref, 0)
        if delta <= 0:
            continue
        max_d = _stack_comp(base_s, "ihh:max_damage", registry)
        max_d_i = int(max_d) if max_d is not None else 0
        unbreakable = bool(_stack_comp(base_s, "ihh:unbreakable", registry, False))
        if max_d_i <= 0 or unbreakable:
            continue
        old_d = int(_stack_comp(base_s, "ihh:damage", registry, 0) or 0)
        new_d = min(max_d_i, max(0, old_d + delta))
        new_s = base_s.with_component("ihh:damage", new_d)
        deltas.append((ref, new_s))
        if old_d + delta >= max_d_i and ref not in broken:
            broken.append(ref)
    return tuple(deltas), tuple(broken)


def _consumed_tuple(st: _MatchState) -> tuple[tuple[Any, int], ...]:
    return tuple((ref, int(st.used_non_tool[ref])) for ref in st.input_order if st.used_non_tool.get(ref, 0) > 0)


def _precheck_craftable(recipe: RecipeEntry, stacks: list[ItemStack], registry: ItemComponentRegistry) -> bool:
    times = 1
    inputs = [CraftInput(ref=("__precheck__", i), stack=s) for i, s in enumerate(stacks)]
    st = _match_materials(recipe, inputs, registry, times)
    if not st.ok:
        return False
    if recipe.type == RECIPE_TYPE_SPECIAL and recipe.special_kind not in ("", "generic"):
        if recipe.special_kind not in SPECIAL_HANDLERS:
            return False
        if recipe.special_kind == "repair":
            # Material precheck for repair requires at least one damageable item (or compatible pair)
            mst = [m for m in st.matched_stacks]
            has_durable = any(int(_stack_comp(m, "ihh:max_damage", registry) or 0) > 0 for m in mst)
            return has_durable
    return True


# ---------------------------------------------------------------------------
# RecipeBook
# ---------------------------------------------------------------------------


class RecipeBook:
    def __init__(
        self,
        recipes: list[RecipeEntry] | None = None,
        registry: ItemComponentRegistry | None = None,
    ) -> None:
        self.registry = registry
        self._recipes: dict[str, RecipeEntry] = {}
        for r in recipes or []:
            self.register(r)

    def register(self, recipe: RecipeEntry) -> None:
        if not isinstance(recipe, RecipeEntry):
            raise TypeError(f"Expected RecipeEntry, got {type(recipe)!r}")
        self._recipes[recipe.recipe_id] = recipe

    def get(self, recipe_id: str) -> RecipeEntry | None:
        return self._recipes.get(str(recipe_id or "").strip())

    def all_recipes(self) -> list[RecipeEntry]:
        return list(self._recipes.values())

    def __len__(self) -> int:
        return len(self._recipes)

    def _load_file(self, p: Path) -> int:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        entries: list[Any] = []
        if isinstance(raw, dict) and isinstance(raw.get("recipes"), list):
            entries = raw["recipes"]
        elif isinstance(raw, list):
            entries = raw
        elif isinstance(raw, dict) and "type" in raw and ("result" in raw or "result_item" in raw):
            entries = [raw]
        else:
            return 0
        loaded = 0
        for e in entries:
            if not isinstance(e, dict):
                continue
            try:
                r = RecipeEntry.from_dict(e)
            except Exception:
                continue
            self.register(r)
            loaded += 1
        return loaded

    def load_directory(self, path: str | Path) -> int:
        p = Path(path)
        n = 0
        if p.is_file():
            return self._load_file(p)
        if not p.is_dir():
            return 0
        for f in sorted(p.rglob("*.json")):
            try:
                n += self._load_file(f)
            except Exception:
                continue
        return n

    def find_matching(
        self,
        available_stacks: list[ItemStack],
        registry: ItemComponentRegistry | None = None,
        *,
        recipe_type: str | None = None,
    ) -> list[tuple[RecipeEntry, bool]]:
        reg = registry or self.registry or ItemComponentRegistry()
        rt = normalize_recipe_type(recipe_type) if recipe_type is not None else None
        out: list[tuple[RecipeEntry, bool]] = []
        for r in self.all_recipes():
            if rt is not None and r.type != rt:
                continue
            craftable = _precheck_craftable(r, list(available_stacks or []), reg)
            out.append((r, craftable))
        out.sort(key=lambda pair: (0 if pair[1] else 1, int(pair[0].priority)))
        return out


# ---------------------------------------------------------------------------
# Main pure planning entrypoint
# ---------------------------------------------------------------------------


def plan_craft(
    recipe: RecipeEntry,
    inputs: list[CraftInput],
    registry: ItemComponentRegistry,
    *,
    craft_times: int = 1,
    custom_name: str = "",
    custom_lore: str = "",
    seasonings: list | None = None,
    heat: str = "medium",
    duration_sec: float | None = None,
    extra_params: dict | None = None,
) -> CraftPlan:
    """Pure planning of a craft operation. Never mutates `inputs`, `CraftInput`, or `ItemStack`.

    See module docstring for `IngredientSpec.count` and tool slot conventions.
    """
    rid = recipe.recipe_id if isinstance(recipe, RecipeEntry) else str(getattr(recipe, "recipe_id", "") or "")
    rtype = recipe.type if isinstance(recipe, RecipeEntry) else str(getattr(recipe, "type", "") or "")
    times = min(64, max(1, int(craft_times if craft_times is not None else 1)))

    fail = lambda reason, meta=None: CraftPlan(  # noqa: E731
        ok=False, reason=reason, recipe_id=rid, type=rtype,
        consumed=(), tool_deltas=(), broken_tool_refs=(), result=None, meta=dict(meta or {}),
    )

    if registry is None or not isinstance(recipe, RecipeEntry):
        return fail("invalid_registry_or_recipe")

    # 1) Pure material matching (no consumption committed on any failure)
    st = _match_materials(recipe, list(inputs or []), registry, times)
    if not st.ok:
        return fail(st.reason or "insufficient_materials")

    used_non_tool = dict(st.used_non_tool)
    tool_deltas, broken_refs = _compute_tool_effects(st, registry)
    meta: dict[str, Any] = {}

    # 2) Compute result stack (special handler first when applicable)
    special_kind = str(recipe.special_kind or "").strip()
    if rtype == RECIPE_TYPE_SPECIAL and special_kind and special_kind != "generic":
        fn = SPECIAL_HANDLERS.get(special_kind)
        if fn is None:
            return fail("unknown_special_kind")
        ctx = SpecialContext(
            recipe=recipe,
            inputs=list(inputs or []),
            registry=registry,
            craft_times=times,
            custom_name=str(custom_name or ""),
            custom_lore=str(custom_lore or ""),
            seasonings=seasonings,
            heat=str(heat or "medium"),
            duration_sec=duration_sec,
            extra_params=dict(extra_params or {}),
            matched_stacks=list(st.matched_stacks),
            matched_refs=list(st.matched_refs),
        )
        try:
            res_stack, err_reason, h_meta = fn(ctx)
        except Exception as exc:  # handler failure -> zero consumption plan
            return fail(f"special_handler_error: {exc}")
        meta = dict(h_meta or {})
        if res_stack is None:
            return fail(str(err_reason or "special_handler_failed"), meta)

        # Repair special rule: refs listed in repair_pair_refs are replaced by result, not consumed/damaged
        pair_refs = meta.get("repair_pair_refs")
        if special_kind == "repair" and isinstance(pair_refs, (list, tuple)) and len(pair_refs) >= 1:
            pair_set = set(pair_refs)
            for r in pair_set:
                used_non_tool.pop(r, None)
            tool_deltas = tuple((r, s) for (r, s) in tool_deltas if r not in pair_set)
            broken_refs = tuple(r for r in broken_refs if r not in pair_set)
            meta["repair_pair_refs"] = list(pair_refs)

        res = _materialize_result(res_stack, registry)
        res = _apply_customizations(res, custom_name, custom_lore)
        res = _materialize_result(res, registry)
    else:
        count = max(1, int(recipe.result_count)) * times
        if not recipe.result_item:
            return fail("missing_result_item")
        res = _create_result_stack(registry, recipe.result_item, count, recipe.result_patch)

        if rtype == RECIPE_TYPE_SMITHING:
            base_ref = st.role_refs.get("base")
            base_stack = None
            if base_ref is not None:
                for ci in inputs:
                    if ci.ref == base_ref:
                        base_stack = ci.stack
                        break
            if base_stack is None:
                # Fallback: first matched non-tool stack
                for ref, s in zip(st.matched_refs, st.matched_stacks):
                    if not _has_tool_component(s, registry):
                        base_stack = s
                        break

            if base_stack is not None:
                base_defn = registry.get(base_stack.item_id)
                if not custom_name:
                    b_cn = base_stack.get("ihh:custom_name", None, definition=base_defn)
                    if b_cn:
                        res = res.with_component("ihh:custom_name", b_cn)
                if not custom_lore:
                    b_lore = base_stack.get("ihh:lore", None, definition=base_defn)
                    if b_lore:
                        lore_list = [b_lore] if isinstance(b_lore, str) else [str(x) for x in b_lore]
                        res = res.with_component("ihh:lore", lore_list)
                b_ench = base_stack.get("ihh:enchantments", None, definition=base_defn)
                if b_ench:
                    res = res.with_component("ihh:enchantments", dict(b_ench))

                b_max = base_stack.get("ihh:max_damage", None, definition=base_defn)
                r_max = res.get("ihh:max_damage")
                if b_max is not None and int(b_max) > 0 and r_max is not None and int(r_max) > 0:
                    b_dmg = int(base_stack.get("ihh:damage", 0, definition=base_defn) or 0)
                    ratio_dmg = max(0, min(int(r_max), int(round(int(r_max) * b_dmg / int(b_max)))))
                    res = res.with_component("ihh:damage", ratio_dmg)

        res = _apply_customizations(res, custom_name, custom_lore)
        # Ensure materialized snapshot consistent with full patch overrides
        if registry.get(res.item_id) is not None:
            res = res.materialize(registry.get(res.item_id))
        else:
            res = res.materialize_empty()

    consumed = tuple((ref, int(used_non_tool[ref])) for ref in st.input_order if used_non_tool.get(ref, 0) > 0)
    return CraftPlan(
        ok=True,
        reason="",
        recipe_id=recipe.recipe_id,
        type=recipe.type,
        consumed=consumed,
        tool_deltas=tool_deltas,
        broken_tool_refs=broken_refs,
        result=res,
        meta=meta,
    )


# ---------------------------------------------------------------------------
# Built-in special handlers (lazy import core.flavor_model inside each handler)
# ---------------------------------------------------------------------------


def _stack_flavor_dict(stack: ItemStack, registry: ItemComponentRegistry) -> dict:
    fl = _stack_comp(stack, "ihh:flavor_profile", registry)
    return dict(fl) if isinstance(fl, dict) else {}


def _stack_tags_list(stack: ItemStack, registry: ItemComponentRegistry) -> list[str]:
    tg = _stack_comp(stack, "ihh:tags", registry)
    if isinstance(tg, str):
        return [normalize_tag(tg)]
    if isinstance(tg, (list, tuple, set)):
        return [normalize_tag(str(t)) for t in tg if str(t).strip()]
    return []


def _stack_to_ingredient_profile(stack: ItemStack, registry: ItemComponentRegistry) -> dict[str, Any]:
    name = _stack_comp(stack, "ihh:item_name", registry) or stack.display_name(registry.get(stack.item_id))
    return {
        "id": stack.item_id,
        "name": str(name),
        "flavor": _stack_flavor_dict(stack, registry),
        "tags": _stack_tags_list(stack, registry),
        "count": int(stack.count),
    }


def _handle_repair(ctx: SpecialContext) -> tuple[ItemStack | None, str, dict]:
    pairs: list[tuple[int, int, str, int, int, int]] = []
    n = len(ctx.matched_stacks)
    for i in range(n):
        si = ctx.matched_stacks[i]
        max_di = _stack_comp(si, "ihh:max_damage", ctx.registry)
        if max_di is None or int(max_di) <= 0:
            continue
        ref_i = ctx.matched_refs[i] if i < len(ctx.matched_refs) else ("__idx__", i)
        for j in range(i + 1, n):
            sj = ctx.matched_stacks[j]
            ref_j = ctx.matched_refs[j] if j < len(ctx.matched_refs) else ("__idx__", j)
            if ref_i == ref_j or si.item_id != sj.item_id:
                continue
            max_dj = _stack_comp(sj, "ihh:max_damage", ctx.registry)
            if max_dj is None or int(max_dj) <= 0:
                continue
            d1 = int(_stack_comp(si, "ihh:damage", ctx.registry, 0) or 0)
            d2 = int(_stack_comp(sj, "ihh:damage", ctx.registry, 0) or 0)
            md = min(int(max_di), int(max_dj))
            bonus = int(md * 0.05)
            remaining_sum = (md - d1) + (md - d2) + bonus
            new_damage = max(0, md - min(md, remaining_sum))
            pairs.append((i, j, si.item_id, d1, d2, new_damage))

    if pairs:
        i, j, iid, d1, d2, new_damage = pairs[0]
        s1 = ctx.matched_stacks[i]
        repaired = s1.with_count(1).with_component("ihh:damage", new_damage)
        repaired = _materialize_result(repaired, ctx.registry)
        ref1 = ctx.matched_refs[i] if i < len(ctx.matched_refs) else None
        ref2 = ctx.matched_refs[j] if j < len(ctx.matched_refs) else None
        meta = {
            "repair_pair_refs": [ref1, ref2],
            "repair_mode": "pair",
            "repaired_item_id": iid,
            "damage_before": [d1, d2],
            "damage_after": new_damage,
        }
        return repaired, "", meta

    # Fallback pattern: single tool with durability + repair material(s) (e.g. iron_ingot)
    for idx, s in enumerate(ctx.matched_stacks):
        max_d = _stack_comp(s, "ihh:max_damage", ctx.registry)
        if max_d is None or int(max_d) <= 0:
            continue
        md = int(max_d)
        d1 = int(_stack_comp(s, "ihh:damage", ctx.registry, 0) or 0)
        ra = ctx.params.get("repair_amount")
        if isinstance(ra, (int, float)) and not isinstance(ra, bool) and ra > 0:
            amount = int(round(md * float(ra))) if 0 < float(ra) <= 1.0 else int(ra)
        else:
            amount = max(1, int(md * 0.25))
        new_damage = max(0, d1 - amount)
        repaired = s.with_count(1).with_component("ihh:damage", new_damage)
        repaired = _materialize_result(repaired, ctx.registry)
        ref1 = ctx.matched_refs[idx] if idx < len(ctx.matched_refs) else None
        meta = {
            "repair_pair_refs": [ref1],
            "repair_mode": "material",
            "repaired_item_id": s.item_id,
            "damage_before": [d1],
            "damage_after": new_damage,
            "repair_amount": amount,
        }
        return repaired, "", meta

    return None, "repair_pair_not_found", {}


def _handle_kitchen_cook(ctx: SpecialContext) -> tuple[ItemStack | None, str, dict]:
    from .flavor_model import INGREDIENT_LOOKUP, score_dish  # lazy import by contract

    params = ctx.params
    profiles: list[dict[str, Any]] = []
    preset = params.get("preset_ingredients")
    if preset is None:
        preset = params.get("ingredient_profiles")
    if isinstance(preset, list):
        profiles.extend(copy.deepcopy(preset))
    ing_ids = params.get("ingredient_ids")
    if isinstance(ing_ids, list):
        for iid in ing_ids:
            if iid:
                profiles.append({"id": str(iid)})
    for s in ctx.matched_non_tool_stacks():
        prof = _stack_to_ingredient_profile(s, ctx.registry)
        bare = s.item_id.split(":", 1)[1] if ":" in s.item_id else s.item_id
        if not prof["flavor"] and (s.item_id in INGREDIENT_LOOKUP or bare in INGREDIENT_LOOKUP):
            if s.item_id in INGREDIENT_LOOKUP:
                prof["id"] = s.item_id
            else:
                prof["id"] = bare
        profiles.append(prof)

    if not profiles:
        return None, "no_cook_ingredients", {}

    method = str(params.get("method") or "stir_fry")
    heat = str(ctx.heat or "")
    if (not heat or heat == "medium") and params.get("heat"):
        heat = str(params["heat"])
    if not heat:
        heat = "medium"
    seasonings = ctx.seasonings if ctx.seasonings is not None else params.get("seasonings")
    score_d = score_dish(
        profiles,
        method=method,
        seasonings=seasonings,
        heat=heat,
        duration_sec=ctx.duration_sec if ctx.duration_sec is not None else params.get("duration_sec"),
        custom_name=ctx.custom_name,
    )
    score_d = dict(score_d or {})
    six_flavor = dict(score_d.get("six_flavor") or {})
    pk = dict(score_d.get("pk") or {})
    score_val = float(score_d.get("score", 0.0) or 0.0)
    subtitle = str(score_d.get("subtitle") or "")
    sensory_prompt = str(score_d.get("sensory_prompt") or "")
    temperature_c = score_d.get("temperature_c")
    texture = str(score_d.get("texture") or "")
    method_name = str(score_d.get("method_name") or method)
    mood_effects = score_d.get("mood_effects") or {}

    patch: dict[str, Any] = {
        "ihh:food": {
            "nutrition": round(min(0.5, max(0.05, float(pk.get("satiety", 0.15) or 0.15))), 4),
            "saturation": 0.1,
            "eat_seconds": 3.0,
            "can_always_eat": True,
        },
        "ihh:pharma": {
            "pk": pk,
            "direct_effects": list(params.get("direct_effects") or []),
        },
        "ihh:flavor_profile": {
            **six_flavor,
            "subtitle": subtitle,
            "score": round(score_val, 2),
            "temperature_c": temperature_c,
            "texture": texture,
            "method": method_name,
        },
        "ihh:mood_effects": mood_effects,
        "ihh:interaction_cue": {
            "sensory_prompt": sensory_prompt,
            "on_eat_say": subtitle,
        },
        "ihh:lore": [
            f"{method_name} · {subtitle}",
            f"口感：{texture}（风味分 {round(score_val)}）",
        ] + ([ctx.custom_lore] if ctx.custom_lore else []),
    }
    dish_name = ctx.custom_name or params.get("dish_name") or ctx.recipe.name
    if dish_name:
        patch["ihh:custom_name"] = str(dish_name)

    count = max(1, int(ctx.recipe.result_count or 1)) * ctx.craft_times
    res = _create_result_stack(ctx.registry, ctx.recipe.result_item, count, patch)
    meta = {
        "sensory_prompt": sensory_prompt,
        "subtitle": subtitle,
        "score": score_val,
        "pet_emotion": score_d.get("pet_emotion"),
    }
    return res, "", meta


def _stack_to_brew_material(stack: ItemStack, registry: ItemComponentRegistry) -> dict[str, Any]:
    fl = _stack_flavor_dict(stack, registry)
    sweet = fl.get("sweet", fl.get("sugar", 2.0))
    sweet_f = float(sweet) if isinstance(sweet, (int, float)) else 2.0
    sugar_brix = float(fl.get("sugar_brix", sweet_f * 4.0 if sweet_f <= 5 else sweet_f * 2.0))
    sour = fl.get("sour", fl.get("acid", 1.0))
    acid = float(sour) if isinstance(sour, (int, float)) else 1.0
    bitter_v = fl.get("bitter", 0.5)
    bitter = float(bitter_v) if isinstance(bitter_v, (int, float)) else 0.5
    body_v = fl.get("body", 0.4)
    body = float(body_v) if isinstance(body_v, (int, float)) else 0.4
    note = fl.get("aroma_note") or fl.get("subtitle") or stack.display_name(registry.get(stack.item_id))
    return {
        "name": str(_stack_comp(stack, "ihh:item_name", registry) or stack.display_name(registry.get(stack.item_id))),
        "sugar_brix": round(max(0.0, sugar_brix), 3),
        "acid": round(max(0.0, acid), 3),
        "bitter": round(max(0.0, bitter), 3),
        "body": round(max(0.0, body), 3),
        "aroma_note": str(note),
        "tags": _stack_tags_list(stack, registry),
    }


def _handle_brew_ferment(ctx: SpecialContext) -> tuple[ItemStack | None, str, dict]:
    from .flavor_model import brew_drink_profile  # lazy import

    params = ctx.params
    style = str(params.get("style") or "fruit_wine")
    yeast = str(params.get("yeast") or "wine_yeast")
    vessel = str(params.get("vessel") or "clay_jar")
    duration_ratio = float(params.get("duration_ratio") if params.get("duration_ratio") is not None else 1.0)
    aged_hours = float(params.get("aged_hours") if params.get("aged_hours") is not None else 0.0)

    materials: list[dict[str, Any]] = []
    preset_mats = params.get("materials")
    if isinstance(preset_mats, list):
        for m in preset_mats:
            if isinstance(m, dict):
                materials.append(copy.deepcopy(m))
            else:
                materials.append({
                    "name": str(m), "sugar_brix": 12.0, "acid": 1.0, "bitter": 0.2,
                    "body": 0.4, "aroma_note": str(m), "tags": [],
                })
    matched_mats = [_stack_to_brew_material(s, ctx.registry) for s in ctx.matched_non_tool_stacks()]
    if preset_mats:
        existing_names = {str(m.get("name")) for m in materials}
        for mm in matched_mats:
            if mm["name"] not in existing_names:
                materials.append(mm)
                existing_names.add(mm["name"])
        # 并入匹配材料名到首项 aroma_note（保持参数预设比例优先，同时反映实际投入原料）
        if materials and matched_mats:
            names_str = "、".join(dict.fromkeys(m["name"] for m in matched_mats))
            base_note = str(materials[0].get("aroma_note") or "")
            if names_str and names_str not in base_note:
                materials[0]["aroma_note"] = f"{base_note}、{names_str}" if base_note else names_str
    else:
        materials.extend(matched_mats)

    if not materials:
        return None, "no_brew_materials", {}

    r = brew_drink_profile(
        materials,
        style=style,
        yeast=yeast,
        vessel=vessel,
        duration_ratio=duration_ratio,
        aged_hours=aged_hours,
        custom_name=ctx.custom_name or str(params.get("custom_name") or ""),
    )
    r = dict(r or {})
    abv = float(r.get("abv", 0.0) or 0.0)
    aroma_notes = [str(a) for a in (r.get("aroma_notes") or [])]
    pk = dict(r.get("pk") or {})
    mood_effects = r.get("mood_effects") or {}
    sensory_prompt = str(r.get("sensory_prompt") or "")
    out_vessel = str(r.get("vessel") or vessel)
    out_style = str(r.get("style") or style)

    patch: dict[str, Any] = {
        "ihh:brew": {
            "abv": abv,
            "style": out_style,
            "sweetness": r.get("sweetness"),
            "body": r.get("body"),
            "aroma_notes": aroma_notes,
            "vessel": out_vessel,
            "aged_hours": aged_hours,
        },
        "ihh:pharma": {"pk": pk, "direct_effects": []},
        "ihh:mood_effects": mood_effects,
        "ihh:food": {
            "nutrition": float(pk.get("satiety", 0.03) or 0.03),
            "saturation": 0.05,
            "eat_seconds": 2.0,
            "can_always_eat": True,
        },
        "ihh:interaction_cue": {"sensory_prompt": sensory_prompt, "on_eat_say": sensory_prompt},
        "ihh:lore": [
            f"{abv:.1f}% vol · {' · '.join(aroma_notes[:3])}"
        ] + ([ctx.custom_lore] if ctx.custom_lore else []),
    }
    cname = ctx.custom_name or r.get("name")
    if cname:
        patch["ihh:custom_name"] = str(cname)

    count = max(1, int(ctx.recipe.result_count or 1)) * ctx.craft_times
    res = _create_result_stack(ctx.registry, ctx.recipe.result_item, count, patch)
    meta = {"abv": abv, "aroma_notes": aroma_notes, "sensory_prompt": sensory_prompt, "name": r.get("name")}
    return res, "", meta


def _is_spirit_base(stack: ItemStack, registry: ItemComponentRegistry) -> bool:
    spirits = registry.items_in_tag("drink:spirit")
    if stack.item_id in spirits:
        return True
    brew = _stack_comp(stack, "ihh:brew", registry)
    if isinstance(brew, dict) and float(brew.get("abv") or 0.0) >= 15.0:
        return True
    return False


def _stack_to_spirit_base_profile(stack: ItemStack, registry: ItemComponentRegistry) -> dict[str, Any]:
    brew = _stack_comp(stack, "ihh:brew", registry)
    brew = dict(brew) if isinstance(brew, dict) else {}
    pharma = _stack_comp(stack, "ihh:pharma", registry)
    pk = dict(pharma.get("pk") or {}) if isinstance(pharma, dict) and isinstance(pharma.get("pk"), dict) else {}
    fl = _stack_flavor_dict(stack, registry)

    if brew.get("abv") is not None:
        abv = float(brew["abv"])
    elif pk.get("abv") is not None:
        abv = float(pk["abv"])
    elif pk.get("alcohol") is not None:
        abv = min(95.0, max(0.0, float(pk.get("alcohol") or 0.0) * 100.0))
    else:
        abv = 20.0

    def _f(val: Any, dflt: float) -> float:
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else dflt

    notes = brew.get("aroma_notes") or []
    first_note = str(notes[0]) if isinstance(notes, list) and notes else str(fl.get("subtitle") or stack.display_name())
    name = _stack_comp(stack, "ihh:item_name", registry) or stack.display_name(registry.get(stack.item_id))
    return {
        "name": str(name),
        "abv": round(abv, 3),
        "sweet": round(_f(fl.get("sweet"), 1.0), 3),
        "acid": round(_f(fl.get("sour", fl.get("acid")), 0.5), 3),
        "bitter": round(_f(fl.get("bitter"), 1.0), 3),
        "body": round(_f(brew.get("body"), _f(fl.get("body"), 0.5)), 3),
        "note": first_note,
    }


def _stack_to_mixer_profile(stack: ItemStack, registry: ItemComponentRegistry) -> dict[str, Any]:
    fl = _stack_flavor_dict(stack, registry)

    def _f(val: Any, dflt: float) -> float:
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else dflt

    name = _stack_comp(stack, "ihh:item_name", registry) or stack.display_name(registry.get(stack.item_id))
    note = str(fl.get("aroma_note") or fl.get("subtitle") or name)
    return {
        "name": str(name),
        "sweet": round(_f(fl.get("sweet"), 1.0), 3),
        "acid": round(_f(fl.get("sour", fl.get("acid")), 0.5), 3),
        "bitter": round(_f(fl.get("bitter"), 0.0), 3),
        "fizz": round(_f(fl.get("fizz"), 0.0), 3),
        "body": round(_f(fl.get("body"), 0.3), 3),
        "dilute": 0.3,
        "note": note,
        "foam": round(_f(fl.get("foam"), 0.0), 3),
    }


def _handle_cocktail_mix(ctx: SpecialContext) -> tuple[ItemStack | None, str, dict]:
    from .flavor_model import mix_cocktail  # lazy import

    params = ctx.params
    non_tool = ctx.matched_non_tool_stacks()
    base_profile = params.get("base_profile")
    base_stack = None
    if isinstance(base_profile, dict):
        base_profile = copy.deepcopy(base_profile)
    else:
        base_stack = next((s for s in non_tool if _is_spirit_base(s, ctx.registry)), None)
        if base_stack is None and non_tool:
            base_stack = non_tool[0]
        if base_stack is not None:
            base_profile = _stack_to_spirit_base_profile(base_stack, ctx.registry)
        else:
            base_profile = {"name": "基酒", "abv": 20.0, "sweet": 1.0, "acid": 0.5, "bitter": 1.0, "body": 0.5, "note": "清冽"}

    mixer_profiles = params.get("mixer_profiles")
    if isinstance(mixer_profiles, list):
        mixer_profiles = copy.deepcopy(mixer_profiles)
    else:
        base_id = id(base_stack) if base_stack is not None else None
        rest = [s for s in non_tool if id(s) != base_id]
        mixer_profiles = [_stack_to_mixer_profile(s, ctx.registry) for s in rest]

    technique = str(params.get("technique") or "shake")
    c_custom_name = ctx.custom_name or str(params.get("custom_name") or "")
    r = mix_cocktail(base_profile, mixer_profiles, technique=technique, custom_name=c_custom_name)
    r = dict(r or {})
    abv = float(r.get("abv", 0.0) or 0.0)
    aroma_notes = [str(a) for a in (r.get("aroma_notes") or [])]
    pk = dict(r.get("pk") or {})
    mood_effects = r.get("mood_effects") or {}
    sensory_prompt = str(r.get("sensory_prompt") or "")

    patch: dict[str, Any] = {
        "ihh:brew": {
            "style": "cocktail",
            "abv": abv,
            "sweetness": r.get("sweet"),
            "sweet": r.get("sweet"),
            "acid": r.get("acid"),
            "bitter": r.get("bitter"),
            "body": r.get("body"),
            "fizz": r.get("fizz"),
            "foam": r.get("foam"),
            "aroma_notes": aroma_notes,
        },
        "ihh:pharma": {"pk": pk, "direct_effects": []},
        "ihh:mood_effects": mood_effects,
        "ihh:interaction_cue": {"sensory_prompt": sensory_prompt, "on_eat_say": sensory_prompt},
        "ihh:lore": [
            f"{abv:.1f}% vol · {' · '.join(aroma_notes[:3])}"
        ] + ([ctx.custom_lore] if ctx.custom_lore else []),
    }
    cname = ctx.custom_name or r.get("name")
    if cname:
        patch["ihh:custom_name"] = str(cname)

    count = max(1, int(ctx.recipe.result_count or 1)) * ctx.craft_times
    res = _create_result_stack(ctx.registry, ctx.recipe.result_item, count, patch)
    meta = {"abv": abv, "aroma_notes": aroma_notes, "sensory_prompt": sensory_prompt, "name": r.get("name")}
    return res, "", meta


def _handle_bakery(ctx: SpecialContext) -> tuple[ItemStack | None, str, dict]:
    from .flavor_model import FILLINGS, INGREDIENT_LOOKUP, evaluate_baked_item  # lazy import

    params = ctx.params
    dough_type = str(params.get("dough_type") or "leavened")
    shape = str(params.get("shape") or "mantou")
    flour = str(params.get("flour") or "mid_gluten")
    yeast = str(params.get("yeast") or "dry_yeast")
    dough_color = str(params.get("dough_color") or "plain")
    proof_ratio = float(params.get("proof_ratio") if params.get("proof_ratio") is not None else 1.0)
    cook_method = str(params.get("cook_method") or "steam")

    filling_ids = params.get("filling_ids")
    if filling_ids is not None and not isinstance(filling_ids, list):
        filling_ids = list(filling_ids) if isinstance(filling_ids, (tuple, set)) else [filling_ids]
    if isinstance(filling_ids, list):
        filling_ids = [str(x) for x in filling_ids]
    else:
        flour_ids = ctx.registry.items_in_tag("food:flour")
        yeast_ids = ctx.registry.items_in_tag("food:yeast")
        filling_ids = []
        for s in ctx.matched_non_tool_stacks():
            iid = s.item_id
            iid_l = iid.lower()
            if iid in flour_ids or iid in yeast_ids or "flour" in iid_l or "yeast" in iid_l or "面粉" in iid_l or "酵母" in iid_l:
                continue
            bare = iid.split(":", 1)[1] if ":" in iid else iid
            if iid in FILLINGS or iid in INGREDIENT_LOOKUP:
                cand = iid
            elif bare in FILLINGS or bare in INGREDIENT_LOOKUP:
                cand = bare
            else:
                # Unknown filling: pass readable display name instead of raw namespaced id for clean naming
                cand = _stack_display_or_name(s, ctx.registry)
            if cand and cand not in filling_ids:
                filling_ids.append(cand)

    b_custom_name = ctx.custom_name or str(params.get("custom_name") or "")
    r = evaluate_baked_item(
        dough_type,
        shape,
        filling_ids,
        flour=flour,
        yeast=yeast,
        dough_color=dough_color,
        proof_ratio=proof_ratio,
        cook_method=cook_method,
        custom_name=b_custom_name,
    )
    r = dict(r or {})
    six_texture = dict(r.get("six_texture") or {})
    pk = dict(r.get("pk") or {})
    mood_effects = r.get("mood_effects") or {}
    score_val = float(r.get("score", 0.0) or 0.0)
    sensory_prompt = str(r.get("sensory_prompt") or "")
    dough_info = r.get("dough_info")
    if not isinstance(dough_info, dict):
        dough_info = {
            "dough_type": dough_type, "flour": flour, "yeast": yeast,
            "dough_color": dough_color, "proof_ratio": proof_ratio, "shape": shape,
        }

    nutrition = pk.get("satiety")
    nutrition_f = float(nutrition) if isinstance(nutrition, (int, float)) else 0.2
    # Six base flavor axes alongside texture_axes so consumers always have sour/sweet/... keys
    def _tx_num(keys: tuple[str, ...], dflt: float) -> float:
        for k in keys:
            v = six_texture.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return round(float(v), 3)
        return dflt

    sweet_est = _tx_num(("sweet", "sweetness", "crisp_sweet"), 2.0)
    sour_est = _tx_num(("sour", "acidity"), 0.5)
    salty_est = _tx_num(("salty", "salt"), 0.3)
    umami_est = float(pk.get("umami", 0.5) or 0.5) if isinstance(pk.get("umami"), (int, float)) else 0.5

    patch: dict[str, Any] = {
        "ihh:dough": dough_info,
        "ihh:food": {
            "nutrition": nutrition_f,
            "saturation": 0.1,
            "eat_seconds": 3.0,
            "can_always_eat": True,
        },
        "ihh:pharma": {"pk": pk, "direct_effects": []},
        "ihh:flavor_profile": {
            "texture_axes": six_texture,
            "sour": sour_est,
            "sweet": sweet_est,
            "bitter": 0.2,
            "spicy": 0.0,
            "salty": salty_est,
            "umami": round(umami_est, 3),
            "score": round(score_val, 2),
        },
        "ihh:mood_effects": mood_effects,
        "ihh:interaction_cue": {"sensory_prompt": sensory_prompt, "on_eat_say": sensory_prompt},
        "ihh:custom_name": str(ctx.custom_name or params.get("custom_name") or r.get("name") or ctx.recipe.name or "烘焙面点"),
        "ihh:lore": [
            "口感：" + (" · ".join(f"{k} {v}" for k, v in list(six_texture.items())[:4]) if six_texture else sensory_prompt or "松软可口")
        ] + ([ctx.custom_lore] if ctx.custom_lore else []),
    }
    if not patch["ihh:lore"][0] or patch["ihh:lore"][0] == "口感：":
        patch["ihh:lore"] = ["松软可口 · 烘焙出品"] + ([ctx.custom_lore] if ctx.custom_lore else [])

    count = max(1, int(ctx.recipe.result_count or 1)) * ctx.craft_times
    res = _create_result_stack(ctx.registry, ctx.recipe.result_item, count, patch)
    meta = {"six_texture": six_texture, "score": score_val, "sensory_prompt": sensory_prompt, "name": r.get("name")}
    return res, "", meta


# Default built-in registrations (module bottom as specified)
register_special_handler("repair", _handle_repair)
register_special_handler("kitchen_cook", _handle_kitchen_cook)
register_special_handler("brew_ferment", _handle_brew_ferment)
register_special_handler("cocktail_mix", _handle_cocktail_mix)
register_special_handler("bakery", _handle_bakery)


# ---------------------------------------------------------------------------
# Built-in datapack-free recipe entries (pure dicts)
# ---------------------------------------------------------------------------


def builtin_recipe_entries() -> list[dict[str, Any]]:
    """Return >=24 built-in recipe dicts covering shapeless, special (5 kinds) and smithing_transform.

    Tags referenced (register via `registry.add_tag(...)` or item `ihh:tags`):
    `food:sweet`, `food:tea`, `food:dairy`, `food:flour`, `food:fruit`, `food:meat`,
    `food:vegetable`, `drink:spirit`, `tool:kitchen`.
    """
    raw: list[dict[str, Any]] = [
        # --- 10 shapeless recipes ---
        {
            "recipe_id": "ihh:shapeless_honey_milk",
            "type": "shapeless",
            "name": "蜂蜜牛奶",
            "category": "drink",
            "group": "milk",
            "priority": 5,
            "ingredients": [{"tag": "food:sweet"}, {"tag": "food:dairy"}],
            "result": {"id": "ihh:honey_milk", "count": 1},
        },
        {
            "recipe_id": "ihh:shapeless_fruit_tea",
            "type": "minecraft:crafting_shapeless",
            "name": "鲜果热茶",
            "category": "drink",
            "group": "tea",
            "ingredients": [{"tag": "food:fruit"}, {"tag": "food:tea"}],
            "result_item": "ihh:fruit_tea",
            "result_count": 1,
            "result_patch": {"mc:lore": ["果香与茶香在杯口相遇"]},
        },
        {
            "recipe_id": "ihh:shapeless_strawberry_milkshake",
            "type": "ihh:shapeless",
            "name": "草莓奶昔",
            "category": "drink",
            "group": "milkshake",
            "ingredients": [
                {"item": "ihh:strawberry", "count": 2},
                {"tag": "food:dairy"},
                {"tag": "food:sweet"},
            ],
            "result": "ihh:strawberry_milkshake",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:shapeless_sweet_milk_tea",
            "type": "shapeless",
            "name": "甜奶茶",
            "category": "drink",
            "ingredients": [{"tag": "food:tea"}, {"tag": "food:dairy"}, {"tag": "food:sweet"}],
            "result_item": "ihh:milk_tea",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:shapeless_dough_knead",
            "type": "shapeless",
            "name": "手工面团",
            "category": "ingredient",
            "ingredients": [{"tag": "food:flour", "count": 2}, {"item": "ihh:water_cup"}],
            "result": {"id": "ihh:dough_raw", "count": 1},
        },
        {
            "recipe_id": "ihh:shapeless_berry_jam",
            "type": "shapeless",
            "name": "莓果果酱",
            "category": "food",
            "ingredients": [{"tag": "food:sweet"}, {"item": "ihh:berry", "count": 2}],
            "result": {"id": "ihh:berry_jam", "count": 2},
        },
        {
            "recipe_id": "ihh:shapeless_spirit_syrup",
            "type": "shapeless",
            "name": "甜酒糖浆基底",
            "category": "drink",
            "ingredients": [{"tag": "drink:spirit"}, {"tag": "food:sweet", "count": 2}],
            "result_item": "ihh:spirit_syrup",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:shapeless_pancake_batter",
            "type": "shapeless",
            "name": "松饼面糊",
            "category": "ingredient",
            "ingredients": [{"tag": "food:flour"}, {"tag": "food:dairy"}, {"item": "ihh:egg"}],
            "result_item": "ihh:pancake_batter",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:shapeless_honey_lemon_tea",
            "type": "shapeless",
            "name": "蜂蜜柠檬茶",
            "category": "drink",
            "ingredients": [
                {"tag": "food:tea"},
                {"item": "ihh:lemon"},
                {"tag": "food:sweet"},
            ],
            "result_item": "ihh:honey_lemon_tea",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:shapeless_warm_cocoa",
            "type": "shapeless",
            "name": "热可可",
            "category": "drink",
            "ingredients": [{"item": "ihh:cocoa_powder"}, {"tag": "food:dairy"}, {"tag": "food:sweet"}],
            "result_item": "ihh:hot_cocoa",
            "result_count": 1,
        },
        # --- 12 special recipes: 1 repair + 3 kitchen_cook + 3 brew_ferment + 2 cocktail_mix + 3 bakery ---
        {
            "recipe_id": "ihh:special_repair_kitchen_tool",
            "type": "special",
            "special_kind": "repair",
            "name": "厨具修理",
            "category": "tool",
            "ingredients": [{"tag": "tool:kitchen", "count": 2}],
            "result_item": "ihh:repaired_kitchen_tool",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:special_cook_home_stir_fry",
            "type": "special",
            "special_kind": "kitchen_cook",
            "name": "家常小炒",
            "category": "food",
            "ingredients": [{"tag": "food:vegetable", "count": 2}, {"tag": "food:meat"}],
            "result_item": "ihh:home_stir_fry",
            "params": {"method": "stir_fry", "dish_name": "家常小炒"},
        },
        {
            "recipe_id": "ihh:special_cook_sweet_stir_fry",
            "type": "special",
            "special_kind": "kitchen_cook",
            "name": "蜜汁时蔬",
            "category": "food",
            "ingredients": [{"tag": "food:vegetable"}, {"tag": "food:sweet"}],
            "result_item": "ihh:honey_glazed_veggie",
            "params": {"method": "stir_fry"},
        },
        {
            "recipe_id": "ihh:special_cook_fruit_saute",
            "type": "special",
            "special_kind": "kitchen_cook",
            "name": "果香热炒",
            "category": "food",
            "ingredients": [{"tag": "food:fruit", "count": 2}, {"item": "ihh: butter_cup"}],
            "result_item": "ihh:fruit_saute",
            "params": {"method": "stir_fry", "preset_ingredients": [{"id": "ihh:butter", "name": "黄油", "flavor": {"sweet": 1.5, "umami": 2.0}, "tags": ["food:dairy"]}]},
        },
        {
            "recipe_id": "ihh:special_brew_fruit_wine",
            "type": "minecraft:crafting_special_ferment",
            "special_kind": "brew_ferment",
            "name": "陶坛果酒",
            "category": "drink",
            "ingredients": [{"tag": "food:fruit", "count": 3}],
            "result_item": "ihh:fruit_wine",
            "params": {"style": "fruit_wine", "yeast": "wine_yeast", "vessel": "clay_jar"},
        },
        {
            "recipe_id": "ihh:special_brew_sweet_fruit_wine",
            "type": "special",
            "special_kind": "brew_ferment",
            "name": "蜜酿甜果酒",
            "category": "drink",
            "ingredients": [{"tag": "food:fruit", "count": 2}, {"tag": "food:sweet"}],
            "result_item": "ihh:sweet_fruit_wine",
            "params": {"style": "fruit_wine", "aged_hours": 12.0},
        },
        {
            "recipe_id": "ihh:special_brew_berry_wine",
            "type": "special",
            "special_kind": "brew_ferment",
            "name": "莓子发酵酒",
            "category": "drink",
            "ingredients": [{"item": "ihh:berry", "count": 3}, {"tag": "food:sweet"}],
            "result_item": "ihh:berry_wine",
            "params": {"style": "fruit_wine"},
        },
        {
            "recipe_id": "ihh:special_cocktail_shake",
            "type": "special",
            "special_kind": "cocktail_mix",
            "name": "摇和果香鸡尾酒",
            "category": "drink",
            "ingredients": [{"tag": "drink:spirit"}, {"tag": "food:fruit"}],
            "result_item": "ihh:fruit_cocktail",
            "params": {"technique": "shake"},
        },
        {
            "recipe_id": "ihh:special_cocktail_sweet",
            "type": "special",
            "special_kind": "cocktail_mix",
            "name": "微醺甜酒特调",
            "category": "drink",
            "ingredients": [{"tag": "drink:spirit"}, {"tag": "food:sweet"}],
            "result_item": "ihh:sweet_cocktail",
            "params": {"technique": "shake"},
        },
        {
            "recipe_id": "ihh:special_bakery_mantou",
            "type": "special",
            "special_kind": "bakery",
            "name": "手工白馒头",
            "category": "food",
            "ingredients": [{"tag": "food:flour", "count": 2}],
            "result_item": "ihh:steamed_mantou",
            "params": {"dough_type": "leavened", "shape": "mantou", "flour": "mid_gluten", "yeast": "dry_yeast", "cook_method": "steam"},
        },
        {
            "recipe_id": "ihh:special_bakery_sweet_bun",
            "type": "special",
            "special_kind": "bakery",
            "name": "甜心蒸包",
            "category": "food",
            "ingredients": [{"tag": "food:flour", "count": 2}, {"tag": "food:sweet"}],
            "result_item": "ihh:sweet_steamed_bun",
            "params": {"dough_type": "leavened", "shape": "mantou", "cook_method": "steam"},
        },
        {
            "recipe_id": "ihh:special_bakery_cocoa_mantou",
            "type": "special",
            "special_kind": "bakery",
            "name": "可可双色馒头",
            "category": "food",
            "ingredients": [{"tag": "food:flour", "count": 2}, {"item": "ihh:cocoa_powder"}],
            "result_item": "ihh:cocoa_mantou",
            "params": {"dough_type": "leavened", "shape": "mantou", "dough_color": "purple_yam", "cook_method": "steam"},
        },
        # --- 3 smithing_transform recipes ---
        {
            "recipe_id": "ihh:smithing_chef_knife_steel",
            "type": "smithing_transform",
            "name": "钢制厨刀锻造",
            "category": "tool",
            "base": {"item": "ihh:chef_knife"},
            "addition": {"item": "ihh:steel_ingot"},
            "result": {"id": "ihh:steel_chef_knife", "count": 1},
            "params": {"slot_roles_note": "base + addition"},
        },
        {
            "recipe_id": "ihh:smithing_copper_pot",
            "type": "minecraft:smithing_transform",
            "name": "紫铜汤锅锻造",
            "category": "tool",
            "base": "ihh:iron_pot",
            "addition": {"item": "ihh:copper_ingot"},
            "result_item": "ihh:copper_pot",
            "result_count": 1,
        },
        {
            "recipe_id": "ihh:smithing_berry_cake",
            "type": "smithing_transform",
            "name": "莓果裱花蛋糕",
            "category": "food",
            "template": {"item": "ihh:piping_template"},
            "base": {"item": "ihh:plain_cake"},
            "addition": {"item": "ihh:berry"},
            "result": {"id": "ihh:berry_cake", "count": 1, "components": {"ihh:rarity": "uncommon"}},
        },
    ]
    # Clean accidental space in item id defensively
    for entry in raw:
        if "ingredients" in entry:
            for ing in entry["ingredients"]:
                if isinstance(ing, dict) and isinstance(ing.get("item"), str):
                    ing["item"] = ing["item"].strip()
    return copy.deepcopy(raw)


__all__ = [
    "RECIPE_TYPE_SHAPELESS",
    "RECIPE_TYPE_SPECIAL",
    "RECIPE_TYPE_SMITHING",
    "normalize_recipe_type",
    "extract_special_kind",
    "IngredientSpec",
    "RecipeEntry",
    "RecipeBook",
    "CraftInput",
    "CraftPlan",
    "SpecialContext",
    "SPECIAL_HANDLERS",
    "register_special_handler",
    "plan_craft",
    "builtin_recipe_entries",
    "ItemStack",
    "ItemComponentRegistry",
    "ItemDefinition",
    "normalize_component_id",
    "normalize_tag",
    "ComponentValidationError",
]

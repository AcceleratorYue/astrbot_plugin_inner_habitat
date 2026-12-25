"""纯 Python 穿戴（Curios 模式）与展示槽光环聚合模块（零网络、零 LLM、零 astrbot 依赖）。

槽位模型与规则约定：
- **Curios 饰品功能槽**：裸标识符（如 `hairpin`、`ring`），槽键为 `curios:<slot_type>:<idx>`，
  容量来自 `slot_config["slots"][slot_type]["size"]`。支持多格（如发卡 2 格、戒指 4 格）；
  未指定 `index` 自动选第一个空位，全满返回 `curios_slot_full`；显式 `index` 越界返回 `invalid_index`，
  显式 `index` 指向已占用槽位时原子换装（旧 `stack_uid` 与新 `stack_uid` 均进入 `changed_uids`）。
- **Curios 美容位（cosmetic）**：`cosmetic=True` 且非衣橱槽时进入独立命名空间 `curios_cosmetic:<slot_type>:<idx>`，
  容量取 `cosmetic_size`（缺省等于 `size`）。美容位与功能槽同下标可并存、互不顶掉；
  美容位**不贡献** `clo` / `waterproof` / `windproof` / `attributes`，但计入 `appearance_items` 与 `cosmetic_items`。
- **衣橱层（wardrobe）**：以 `"wardrobe:"` 开头的槽（如 `"wardrobe:outer"`），槽键固定为 `wardrobe:<part>`，
  `kind="wardrobe"`、`index=0`、`cosmetic` 参数对衣橱忽略。
  简单稳定优先：同一 `wardrobe:<part>` 主槽位直接替换（旧件自动换下进入 `changed_uids`），不同 `part` 默认叠穿共存；
  若调用方额外传入 `existing_stacks`（`Mapping[stack_uid, ItemStack]` 或 callable），则额外按双方 `ihh:wardrobe_layer`
  的 `exclusive_group`（缺省回退 `group` -> `part`）做跨 `part` 互斥替换。
- **跨系统绝不互斥**：衣橱换装只移除 `kind == "wardrobe"` 的冲突引用；Curios 换装只触碰自身精确 `slot_key`，
  因此穿衣服绝不掉发卡/项链，戴项链绝不换掉裙子。
- **防重与零复制**：同一 `stack_uid` 在全部槽位（含美容位、衣橱）全局唯一；重复穿戴返回 `already_equipped`。
  `EquippedRef` 只持有 `stack_uid` 引用，绝不复制 `ItemStack` 本体；所有状态变更都在 `state.clone()` 上完成。
- **展示槽光环**：仅 `placed_slot` 非空、`status` 与 `location` 不在禁用集合且携带非空 `ihh:mood_aura` 的物品触发；
  按 `group` 分组取 `strength` 最大者（并列按 `item_id` 字典序小者胜），输出直接兼容
  `SubstanceMetabolismEngine.apply_direct_effects` 的状态效果卡 spec。
"""
from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .item_components import ItemComponentRegistry, ItemStack

DEFAULT_SLOT_CONFIG: dict[str, Any] = {
    "slots": {
        "hairpin": {"name_zh": "发卡", "size": 2, "cosmetic_size": 2, "icon": "🌸"},
        "necklace": {"name_zh": "项链", "size": 1, "cosmetic_size": 1, "icon": "📿"},
        "earring": {"name_zh": "耳饰", "size": 2, "cosmetic_size": 2, "icon": "💎"},
        "ring": {"name_zh": "戒指", "size": 4, "cosmetic_size": 4, "icon": "💍"},
        "bracelet": {"name_zh": "手链", "size": 2, "cosmetic_size": 2, "icon": "🔗"},
        "thigh_ring": {"name_zh": "腿环", "size": 2, "cosmetic_size": 2, "icon": "🎀"},
        "anklet": {"name_zh": "脚链", "size": 2, "cosmetic_size": 2, "icon": "🔔"},
        "whale_tail": {"name_zh": "鲸尾装饰", "size": 1, "cosmetic_size": 1, "icon": "🐋"},
        "brooch": {"name_zh": "胸针", "size": 2, "cosmetic_size": 2, "icon": "🏵️"},
        "headband": {"name_zh": "发箍", "size": 1, "cosmetic_size": 1, "icon": "👑"},
    },
    "wardrobe_parts": [
        "inner", "top", "bottom", "outer", "socks", "shoes", "head", "cloak",
    ],
}

_AURA_FORBIDDEN_STATUS: frozenset[str] = frozenset({
    "trashed", "consumed", "archived", "equipped",
})
_AURA_FORBIDDEN_LOCATION: frozenset[str] = frozenset({
    "vault", "fridge", "pantry", "trash", "archived", "bag", "inventory",
})


def _default_slots_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data/item_components/curios/slots.json"


def _normalize_slot_config(raw: Any) -> dict[str, Any]:
    """Normalize arbitrary parsed JSON into {'slots': {...}, 'wardrobe_parts': [...]} with fresh copies."""
    fallback = copy.deepcopy(DEFAULT_SLOT_CONFIG)
    if not isinstance(raw, dict):
        return fallback

    raw_slots = raw.get("slots")
    slots_out: dict[str, dict[str, Any]] = {}
    if isinstance(raw_slots, dict):
        for key, val in raw_slots.items():
            sid = str(key or "").strip()
            if not sid or not isinstance(val, dict):
                continue
            entry = copy.deepcopy(val)
            try:
                size = int(entry.get("size", 1))
            except (TypeError, ValueError):
                size = 1
            size = max(1, size)
            try:
                cs_raw = entry.get("cosmetic_size", size)
                cosmetic_size = max(1, int(cs_raw)) if cs_raw is not None else size
            except (TypeError, ValueError):
                cosmetic_size = size
            entry["size"] = size
            entry["cosmetic_size"] = cosmetic_size
            entry["name_zh"] = str(entry.get("name_zh") or sid)
            entry["icon"] = str(entry.get("icon") or "✨")
            slots_out[sid] = entry
    if not slots_out:
        slots_out = fallback["slots"]

    raw_parts = raw.get("wardrobe_parts")
    if isinstance(raw_parts, list):
        parts_out = [str(p).strip() for p in raw_parts if str(p or "").strip()]
    else:
        parts_out = []
    if not parts_out:
        parts_out = fallback["wardrobe_parts"]

    return {"slots": slots_out, "wardrobe_parts": parts_out}


def load_slot_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load Curios slot config from `path`, else bundled `data/item_components/curios/slots.json`, else default deepcopy."""
    target: Path | None = None
    if path is not None:
        candidate = Path(path)
        if candidate.is_file():
            target = candidate
    else:
        candidate = _default_slots_path()
        if candidate.is_file():
            target = candidate

    if target is not None:
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return _normalize_slot_config(data)
        except Exception:
            return copy.deepcopy(DEFAULT_SLOT_CONFIG)
    return copy.deepcopy(DEFAULT_SLOT_CONFIG)


@dataclass
class EquippedRef:
    """Reference to an equipped ItemStack by `stack_uid` (never copies the item itself)."""

    slot_key: str
    kind: str
    slot_type: str
    index: int
    stack_uid: str
    equipped_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_key": str(self.slot_key),
            "kind": str(self.kind),
            "slot_type": str(self.slot_type),
            "index": int(self.index),
            "stack_uid": str(self.stack_uid),
            "equipped_at": float(self.equipped_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str) -> "EquippedRef":
        if isinstance(data, str):
            data = json.loads(data)
        return cls(
            slot_key=str(data.get("slot_key") or ""),
            kind=str(data.get("kind") or ""),
            slot_type=str(data.get("slot_type") or ""),
            index=int(data.get("index", 0) or 0),
            stack_uid=str(data.get("stack_uid") or ""),
            equipped_at=float(data.get("equipped_at", 0.0) or 0.0),
        )


@dataclass
class EquipState:
    """Pure-data equipment state keyed by `slot_key`."""

    refs: dict[str, EquippedRef] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"refs": {str(k): ref.to_dict() for k, ref in self.refs.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str) -> "EquipState":
        if isinstance(data, str):
            data = json.loads(data)
        raw_refs = data.get("refs") if isinstance(data.get("refs"), dict) else {}
        refs: dict[str, EquippedRef] = {}
        for k, v in raw_refs.items():
            ref = EquippedRef.from_dict(v)
            key = str(k) or ref.slot_key
            refs[key] = ref
        return cls(refs=refs)

    def clone(self) -> "EquipState":
        return EquipState.from_dict(self.to_dict())

    def get_by_uid(self, stack_uid: str) -> EquippedRef | None:
        uid = str(stack_uid or "")
        for ref in self.refs.values():
            if ref.stack_uid == uid:
                return ref
        return None

    def all_refs(self) -> list[EquippedRef]:
        return list(self.refs.values())


@dataclass
class EquipResult:
    ok: bool
    reason: str
    message_zh: str
    new_state: EquipState
    changed_uids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.changed_uids = tuple(dict.fromkeys(str(u) for u in (self.changed_uids or ()) if str(u)))


@dataclass
class AuraSource:
    stack: ItemStack
    placed_slot: str = ""
    location: str = "shelf"
    status: str = "placed"


def _definition_for(stack: ItemStack, registry: ItemComponentRegistry | None) -> Any:
    if registry is None or stack is None:
        return None
    try:
        return registry.get(stack.item_id)
    except Exception:
        return None


def _get_comp(stack: ItemStack, key: str, registry: ItemComponentRegistry | None = None, default: Any = None) -> Any:
    if stack is None or not isinstance(stack, ItemStack):
        return copy.deepcopy(default)
    return stack.get(key, default, _definition_for(stack, registry))


def _lookup_stack(lookup: Any, stack_uid: str) -> ItemStack | None:
    if lookup is None:
        return None
    try:
        if callable(lookup):
            val = lookup(stack_uid)
        elif isinstance(lookup, Mapping):
            val = lookup.get(stack_uid)
        elif hasattr(lookup, "get"):
            val = lookup.get(stack_uid)
        else:
            return None
    except Exception:
        return None
    return val if isinstance(val, ItemStack) else None


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return float(default)
    return f if math.isfinite(f) else float(default)


def _bare_slot_id(s: str) -> str:
    t = str(s or "").strip()
    if t.startswith("wardrobe:"):
        return t[len("wardrobe:"):].strip()
    if t.startswith("curios:"):
        return t[len("curios:"):].strip()
    return t


def _slot_matches(requested: str, routed_item: str) -> bool:
    a = str(requested or "").strip()
    b = str(routed_item or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    return _bare_slot_id(a) == _bare_slot_id(b)


def route_equip_slots(stack: ItemStack, registry: ItemComponentRegistry | None = None) -> list[str]:
    """Read `ihh:equippable` `slot` and/or `slots` into a deduplicated ordered list of slot strings."""
    eq = _get_comp(stack, "ihh:equippable", registry, None)
    out: list[str] = []
    seen: set[str] = set()

    def _push(val: Any) -> None:
        if not isinstance(val, str):
            return
        s = val.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    if isinstance(eq, dict):
        _push(eq.get("slot"))
        slots_val = eq.get("slots")
        if isinstance(slots_val, (list, tuple)):
            for item in slots_val:
                _push(item)
    elif isinstance(eq, str):
        _push(eq)
    return out


def _layer_exclusive_group(stack: ItemStack | None, registry: ItemComponentRegistry | None, fallback_part: str) -> str:
    if stack is None:
        return ""
    wl = _get_comp(stack, "ihh:wardrobe_layer", registry, None)
    if not isinstance(wl, dict):
        return str(fallback_part or "")
    eg = wl.get("exclusive_group") or wl.get("group") or fallback_part
    return str(eg or "").strip()


def equip_stack(
    state: EquipState,
    stack_uid: str,
    stack: ItemStack,
    *,
    registry: ItemComponentRegistry | None = None,
    slot_config: dict | None = None,
    slot_type: str = "",
    index: int | None = None,
    cosmetic: bool = False,
    now: float = 0.0,
    existing_stacks: Mapping[str, ItemStack] | None = None,
) -> EquipResult:
    """Equip `stack` (referenced by `stack_uid`) into a copy of `state`; never mutates `state` or `stack`."""
    cur_state = state if isinstance(state, EquipState) else EquipState()
    uid = str(stack_uid or "").strip()

    # 1. Global anti-duplication across all namespaces (curios, curios_cosmetic, wardrobe).
    already = cur_state.get_by_uid(uid)
    if not uid or already is not None:
        if already is not None:
            msg = f"这件物品已经穿戴在槽位 {already.slot_key} 上了，无需重复佩戴。"
            return EquipResult(False, "already_equipped", msg, cur_state.clone(), ())
        return EquipResult(False, "invalid_uid", "物品实例标识为空，无法穿戴。", cur_state.clone(), ())

    cfg = slot_config if isinstance(slot_config, dict) else load_slot_config()
    cfg_slots_raw = cfg.get("slots")
    cfg_slots: dict[str, Any] = cfg_slots_raw if isinstance(cfg_slots_raw, dict) else {}

    routed = route_equip_slots(stack, registry)
    requested = str(slot_type or "").strip()

    if requested:
        matched_routed = next((r for r in routed if _slot_matches(requested, r)), None)
        if routed and matched_routed is None:
            return EquipResult(
                False, "not_equippable",
                f"这件物品不支持穿戴到 {requested} 槽位（可装备槽位：{', '.join(routed)}）。",
                cur_state.clone(), (),
            )
        chosen = requested
        # If caller omitted `wardrobe:` prefix and target is not a Curios slot, adopt matched routed slot.
        if (
            matched_routed is not None
            and matched_routed.startswith("wardrobe:")
            and not requested.startswith("wardrobe:")
            and _bare_slot_id(requested) not in cfg_slots
        ):
            chosen = matched_routed
    else:
        if not routed:
            return EquipResult(
                False, "not_equippable",
                "这件物品没有可装备（equippable）属性，无法穿戴。",
                cur_state.clone(), (),
            )
        chosen = routed[0]

    # 2. Wardrobe branch (`wardrobe:<part>`)
    if chosen.startswith("wardrobe:"):
        part = chosen[len("wardrobe:"):].strip()
        if not part:
            return EquipResult(
                False, "unknown_slot_type", "衣橱槽位缺少部件名称。", cur_state.clone(), (),
            )
        slot_key = f"wardrobe:{part}"
        new_eg = _layer_exclusive_group(stack, registry, part)
        # Use full list so optional cross-part exclusivity also works with custom wardrobe_parts.
        new_state = cur_state.clone()
        removed_uids: list[str] = []
        for key, ref in list(new_state.refs.items()):
            if ref.kind != "wardrobe":
                continue
            should_remove = key == slot_key or ref.slot_key == slot_key
            if not should_remove and existing_stacks is not None and new_eg:
                old_stack = _lookup_stack(existing_stacks, ref.stack_uid)
                old_eg = _layer_exclusive_group(old_stack, registry, ref.slot_type)
                if old_eg and old_eg == new_eg:
                    should_remove = True
            if should_remove:
                removed_uids.append(ref.stack_uid)
                new_state.refs.pop(key, None)

        new_state.refs[slot_key] = EquippedRef(
            slot_key=slot_key,
            kind="wardrobe",
            slot_type=part,
            index=0,
            stack_uid=uid,
            equipped_at=float(now or 0.0),
        )
        changed = tuple(dict.fromkeys(removed_uids + [uid]))
        replaced_note = "，已换下原先同层衣物" if removed_uids else ""
        msg = f"已穿戴到衣橱 {part} 部位{replaced_note}。"
        return EquipResult(True, "ok", msg, new_state, changed)

    # 3. Curios branch (bare identifier, optional `curios:` prefix stripped)
    cs_type = chosen[len("curios:"):].strip() if chosen.startswith("curios:") else chosen
    slot_cfg = cfg_slots.get(cs_type)
    if not cs_type or not isinstance(slot_cfg, dict):
        return EquipResult(
            False, "unknown_slot_type",
            f"未知的饰品槽位：{cs_type or chosen}。",
            cur_state.clone(), (),
        )

    try:
        size = max(1, int(slot_cfg.get("size", 1)))
    except (TypeError, ValueError):
        size = 1
    if cosmetic:
        raw_cs = slot_cfg.get("cosmetic_size", size)
        try:
            cap = max(1, int(raw_cs)) if raw_cs is not None else size
        except (TypeError, ValueError):
            cap = size
        kind = "curios_cosmetic"
        prefix = "curios_cosmetic"
    else:
        cap = size
        kind = "curios"
        prefix = "curios"

    new_state = cur_state.clone()
    if index is not None:
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return EquipResult(
                False, "invalid_index",
                f"槽位下标 {index!r} 无效。", cur_state.clone(), (),
            )
        if idx < 0 or idx >= cap:
            return EquipResult(
                False, "invalid_index",
                f"{slot_cfg.get('name_zh', cs_type)}槽位下标需在 0~{cap - 1} 之间（收到 {idx}）。",
                cur_state.clone(), (),
            )
    else:
        idx = -1
        for i in range(cap):
            if f"{prefix}:{cs_type}:{i}" not in new_state.refs:
                idx = i
                break
        if idx < 0:
            name_zh = slot_cfg.get("name_zh", cs_type)
            return EquipResult(
                False, "curios_slot_full",
                f"{name_zh}槽位已满（{cap} 格都已佩戴），请先取下一件再换。",
                cur_state.clone(), (),
            )

    slot_key = f"{prefix}:{cs_type}:{idx}"
    removed_uids: list[str] = []
    old_ref = new_state.refs.pop(slot_key, None)
    if old_ref is not None and old_ref.stack_uid != uid:
        removed_uids.append(old_ref.stack_uid)

    new_state.refs[slot_key] = EquippedRef(
        slot_key=slot_key,
        kind=kind,
        slot_type=cs_type,
        index=idx,
        stack_uid=uid,
        equipped_at=float(now or 0.0),
    )
    changed = tuple(dict.fromkeys(removed_uids + [uid]))
    name_zh = str(slot_cfg.get("name_zh") or cs_type)
    if removed_uids:
        msg = f"已在{name_zh}第 {idx + 1} 格换上新饰品（替换原槽位物品）。"
    else:
        tag = "美容" if cosmetic else "饰品"
        msg = f"已佩戴{name_zh}（{tag}位 {idx + 1}/{cap}）。"
    return EquipResult(True, "ok", msg, new_state, changed)


def unequip_stack(state: EquipState, stack_uid: str = "", *, slot_key: str = "") -> EquipResult:
    """Unequip by non-empty `stack_uid` (priority) or exact `slot_key`, returning changed old uid for status restore."""
    cur_state = state if isinstance(state, EquipState) else EquipState()
    new_state = cur_state.clone()
    uid = str(stack_uid or "").strip()
    skey = str(slot_key or "").strip()

    found_key = ""
    if uid:
        for k, ref in new_state.refs.items():
            if ref.stack_uid == uid:
                found_key = k
                break
    elif skey and skey in new_state.refs:
        found_key = skey

    if not found_key:
        return EquipResult(
            False, "not_equipped",
            "没有找到对应的已穿戴物品（可能尚未穿戴或已取下）。",
            cur_state.clone(), (),
        )

    removed = new_state.refs.pop(found_key)
    return EquipResult(
        True, "ok",
        f"已取下槽位 {found_key} 上的穿戴物，恢复为普通存放。",
        new_state, (removed.stack_uid,),
    )


def compute_wearable_stats(
    state: EquipState,
    stack_lookup: Mapping[str, ItemStack] | Callable[[str], ItemStack | None],
    *,
    registry: ItemComponentRegistry | None = None,
) -> dict[str, Any]:
    """Aggregate thermal, attribute, and display lists from valid functional/cosmetic equipped refs.

    Cosmetic (`curios_cosmetic`) refs contribute ONLY to `cosmetic_items` / `appearance_items` / `equipped_uids`
    and NEVER to `clo`, `waterproof`, `windproof`, or `attributes`. Stale refs (missing stack) are ignored and counted.
    """
    cur_state = state if isinstance(state, EquipState) else EquipState()
    clo_sum = 0.0
    waterproof_max = 0.0
    windproof_max = 0.0
    attributes: dict[str, float] = {}
    curios_items: list[str] = []
    wardrobe_items: list[str] = []
    cosmetic_items: list[str] = []
    appearance_items: list[str] = []
    appearance_seen: set[str] = set()
    equipped_uids: list[str] = []
    equipped_seen: set[str] = set()
    stale_count = 0

    for ref in cur_state.refs.values():
        s = _lookup_stack(stack_lookup, ref.stack_uid)
        if s is None:
            stale_count += 1
            continue
        definition = _definition_for(s, registry)
        disp = s.display_name(definition)

        if ref.stack_uid not in equipped_seen:
            equipped_seen.add(ref.stack_uid)
            equipped_uids.append(ref.stack_uid)
        if disp not in appearance_seen:
            appearance_seen.add(disp)
            appearance_items.append(disp)

        if ref.kind == "curios_cosmetic":
            cosmetic_items.append(disp)
            continue
        if ref.kind == "curios":
            curios_items.append(disp)
        elif ref.kind == "wardrobe":
            wardrobe_items.append(disp)
        else:
            # Unknown ref kinds are still tracked in equipped_uids/appearance_items only.
            continue

        thermal = _get_comp(s, "ihh:thermal_insulation", registry, None)
        if isinstance(thermal, dict):
            clo_sum += _safe_float(thermal.get("clo"), 0.0)
            if ref.kind == "wardrobe":
                waterproof_max = max(waterproof_max, _safe_float(thermal.get("waterproof"), 0.0))
                windproof_max = max(windproof_max, _safe_float(thermal.get("windproof"), 0.0))

        mods = _get_comp(s, "ihh:attribute_modifiers", registry, None)
        if isinstance(mods, list):
            for m in mods:
                if not isinstance(m, dict):
                    continue
                attr = str(m.get("attribute") or m.get("name") or "").strip()
                if not attr:
                    continue
                op = str(m.get("operation") or "add").strip().lower()
                amount = _safe_float(m.get("amount"), 0.0)
                if op == "multiply":
                    mk = f"mult:{attr}"
                    attributes[mk] = attributes.get(mk, 1.0) * amount
                elif op == "add":
                    attributes[attr] = attributes.get(attr, 0.0) + amount

    return {
        "clo": round(min(8.0, clo_sum), 4),
        "waterproof": round(waterproof_max, 4),
        "windproof": round(windproof_max, 4),
        "attributes": {k: round(v, 4) for k, v in attributes.items()},
        "curios_items": curios_items,
        "wardrobe_items": wardrobe_items,
        "cosmetic_items": cosmetic_items,
        "appearance_items": appearance_items,
        "equipped_uids": equipped_uids,
        "stale_ignored_count": stale_count,
    }


def _normalize_aura_source(src: Any, registry: ItemComponentRegistry | None) -> tuple[ItemStack, str, str, str] | None:
    if isinstance(src, AuraSource):
        stack = src.stack
        placed_slot, location, status = src.placed_slot, src.location, src.status
    elif isinstance(src, ItemStack):
        stack = src
        placed_slot = _get_comp(src, "ihh:placed_slot", registry, "")
        location, status = "shelf", "placed"
    elif isinstance(src, (tuple, list)) and len(src) >= 4:
        stack, placed_slot, location, status = src[0], src[1], src[2], src[3]
    elif isinstance(src, (tuple, list)) and len(src) >= 1 and isinstance(src[0], ItemStack):
        padded = list(src) + ["", "shelf", "placed"]
        stack, placed_slot, location, status = padded[0], padded[1] or "", padded[2] or "shelf", padded[3] or "placed"
    else:
        return None

    if not isinstance(stack, ItemStack):
        return None
    return stack, str(placed_slot or "").strip(), str(location or "").strip().lower(), str(status or "").strip().lower()


def compute_active_auras(
    sources: Any,
    *,
    registry: ItemComponentRegistry | None = None,
) -> dict[str, dict[str, Any]]:
    """Aggregate active display-slot mood auras grouped by `aura.group` (max strength wins, no infinite stacking)."""
    best: dict[str, tuple[float, str, dict[str, Any], ItemStack]] = {}
    iterable = sources if isinstance(sources, (list, tuple, set, frozenset)) else [sources]

    for src in iterable:
        norm = _normalize_aura_source(src, registry)
        if norm is None:
            continue
        stack, placed_slot, location, status = norm
        if not placed_slot:
            continue
        if status in _AURA_FORBIDDEN_STATUS:
            continue
        if location in _AURA_FORBIDDEN_LOCATION:
            continue
        aura = _get_comp(stack, "ihh:mood_aura", registry, None)
        if not isinstance(aura, dict) or not aura:
            continue

        group = str(aura.get("group") or "default")
        strength = _safe_float(aura.get("strength", 1.0), 1.0)
        iid = str(stack.item_id)
        if group not in best:
            best[group] = (strength, iid, aura, stack)
        else:
            cur_st, cur_iid, _, _ = best[group]
            if strength > cur_st or (strength == cur_st and iid < cur_iid):
                best[group] = (strength, iid, aura, stack)

    result: dict[str, dict[str, Any]] = {}
    for group, (strength, _iid, aura, stack) in best.items():
        effect_id = str(aura.get("effect_id") or f"aura_{group}")
        try:
            amplifier = int(aura.get("amplifier", 0) or 0)
        except (TypeError, ValueError):
            amplifier = 0
        duration_sec = _safe_float(aura.get("duration_sec", 120.0), 120.0)
        s_clamped = min(4.0, max(0.1, strength))
        raw_mods = aura.get("modifiers")
        modifiers: dict[str, float] = {}
        if isinstance(raw_mods, dict):
            for k, v in raw_mods.items():
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    continue
                fv = float(v)
                if not math.isfinite(fv):
                    continue
                modifiers[str(k)] = round(fv * s_clamped, 4)

        name = str(aura.get("name") or stack.display_name(_definition_for(stack, registry)) or effect_id)
        cue_text = aura.get("cue") or aura.get("cue_text") or ""
        result[effect_id] = {
            "effect_id": effect_id,
            "amplifier": amplifier,
            "duration_sec": duration_sec,
            "name": name,
            "icon": str(aura.get("icon") or "✨"),
            "category": str(aura.get("category") or "positive"),
            "cue_text": str(cue_text),
            "modifiers": modifiers,
            "sources": [stack.display_name(_definition_for(stack, registry))],
            "ambient": True,
        }
    return result


__all__ = [
    "DEFAULT_SLOT_CONFIG",
    "EquippedRef",
    "EquipState",
    "EquipResult",
    "AuraSource",
    "load_slot_config",
    "route_equip_slots",
    "equip_stack",
    "unequip_stack",
    "compute_wearable_stats",
    "compute_active_auras",
]

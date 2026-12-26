"""MC 1.20.5+ / 1.21 Data Components 核心模型（纯 Python，零网络、零 LLM、零外部依赖）。

设计要点（对应灰测规范）：
- 数据模型：`ItemStack(item_id, count, patch)` + `ItemDefinition.default_components` 合并解析；
  `patch` 中值为 `None` 表示显式移除该组件（MC DataComponentPatch removed 语义），非 `None` 深拷贝覆盖默认值。
- 组件不可变更新：`ItemStack` 为 `frozen=True` dataclass，`with_component` / `without_component` /
  `with_count` / `materialize` 全部返回新对象，绝不原地修改调用方 stack 或内部字典。
- 命名空间：内置 48 个组件统一 `ihh:*`，通过映射表兼容 `mc:*` 与 `minecraft:*`（如 `mc:food`/`minecraft:food` -> `ihh:food`）。
- 物化防漂移：入库前调用 `ItemComponentRegistry.create_stack(..., materialize=True)` 或 `stack.materialize(definition)`，
  将解析后的全量组件快照写入 `stack.components`；物化后的 `ItemStack` 在解析组件、`stack_hash`、合并判定时
  **绝不重新读取 `definition.default_components`**，保证热重载改了默认配方后老物品不漂移。
- 堆叠与溯源分离：合并键为 `(item_id, stack_hash)`，`stack_hash` 对物化后的有效组件规范哈希——
  自定义名、附魔、lore/赠言、药理载荷不同均不会误合并。
  **送礼者、赠送时间绝不进组件**：内置 `RESERVED_PROVENANCE_KEYS` 在组件与 `custom_data`/`gift_wrap` 内硬拦截，
  溯源统一由存储层 `item_provenance` 批次表按 FIFO 结算。
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

NAMESPACE = "ihh"

# 保留字段：送礼者/赠送时间溯源绝不写入组件（防止污染组件哈希与跨赠礼合并）
RESERVED_PROVENANCE_KEYS: frozenset[str] = frozenset({
    "sender_id", "sender_name", "sender", "giver", "giver_id", "giver_name",
    "origin_actor_id", "origin_sender_id", "origin_sender", "provenance",
    "received_at", "gift_time", "gifted_at", "gift_sender",
})

_RARITY_VALUES = {"common", "uncommon", "rare", "epic"}


class ComponentValidationError(ValueError):
    """Raised when a component value is invalid or contains reserved provenance fields."""


@dataclass(frozen=True, slots=True)
class ComponentSpec:
    key: str               # canonical ihh:* id
    mc_key: str | None     # short MC name (e.g. 'food' -> mc:food / minecraft:food) or None for native ihh extension
    default: Any           # typical single-component default (informational; ItemDefinition.default_components is sparse)
    description: str


# 精确 48 个内置组件（前 38 个为 MC 1.20.5+/1.21 核心组件映射，后 10 个为 ihh 原生生活/光环/药理扩展，数量经断言保证）
_RAW_SPECS: list[tuple[str, str | None, Any, str]] = [
    ("max_stack_size", "max_stack_size", 64, "最大堆叠数量（未声明默认按 64）"),
    ("max_damage", "max_damage", 100, "最大耐久；None 表示无耐久属性"),
    ("damage", "damage", 0, "当前已损耗耐久（整数 >=0，与 max_damage 共同决定外观/合并）"),
    ("unbreakable", "unbreakable", False, "不可损坏标记"),
    ("custom_name", "custom_name", None, "自定义名称（如赠礼署名外号或菜品名，影响堆叠合并）"),
    ("item_name", "item_name", None, "物品基础显示名覆盖"),
    ("lore", "lore", [], "风味手账/赠言文本行列表（不同 lore 绝不误合并）"),
    ("rarity", "rarity", "common", "稀有度 common/uncommon/rare/epic"),
    ("enchantments", "enchantments", {}, "附魔映射 enchant_id -> 等级"),
    ("attribute_modifiers", "attribute_modifiers", [], "属性修正列表 [{attribute, operation, amount, slot}]"),
    ("repairable", "repairable", None, "可修复材料声明 {'materials': [item_or_tag,...]}"),
    ("repair_cost", "repair_cost", 0, "修理经验代价整数"),
    ("equippable", "equippable", None, "可装备组件 {'slot': str, 'slots': [str]?}；wardrobe: 前缀走衣橱叠穿层，裸标识符走 Curios 饰品槽"),
    ("curios", None, None, "Curios 饰品扩展 {'cosmetic_allowed': True, 'beauty_slot': bool}"),
    ("wardrobe_layer", None, None, "衣橱叠穿层规则 {'layer': int, 'group': str, 'exclusive_group': str}"),
    ("thermal_insulation", None, None, "保暖与防水 {'clo': float, 'waterproof': float, 'windproof': float}"),
    ("food", "food", None, "营养组件 {'nutrition': float(饱腹0..1), 'saturation': float, 'eat_seconds': float, 'can_always_eat': bool}"),
    ("consumable", "consumable", None, "消耗行为组件（MC 1.20.5 从 food 拆出）{'consume_seconds': float, 'animation': str, 'consume_effects': []}"),
    ("pharma", None, None, "药理载荷 {'pk': {caffeine/alcohol/sugar/theanine/spice/cold_shock/hydration/satiety/warm_comfort/thermal...}, 'direct_effects': [StatusEffect spec], 'antidote': [str]}"),
    ("mood_effects", None, None, "情绪涟漪载荷（与 ItemProfile.mood_effects 同键：approach_delta/care_delta/calm/comfort 等）"),
    ("flavor_profile", None, None, "非线性六维风味 {'sour','sweet','bitter','spicy','salty','umami'} 及 texture_axes/subtitle/score/temperature_c"),
    ("dough", None, None, "面团与面点工艺 {'dough_type','flour','yeast','dough_color','proof_ratio','shape'}"),
    ("brew", None, None, "酒饮风味信息 {'abv','style','sweetness','body','aroma_notes':[str],'vessel','bottle','aged_hours'}"),
    ("mood_aura", None, None, "展示槽光环 {'group','effect_id','name','icon','category','cue','strength','duration_sec','modifiers'}；仅正式摆在 placed_slot 生效"),
    ("placed_slot", None, "", "正式展示槽标识（如 'display:shelf_0'），非空且未收进仓库时光环开启"),
    ("tags", None, [], "物品标签列表（如 'food:sweet'、'food:tonic'），配方原料按标签匹配"),
    ("perishable", None, None, "保鲜与腐坏 {'shelf_life_hours': float, 'fridge_mult': float, 'spoils_to': str|None}"),
    ("tool", "tool", None, "工具组件 {'default_mining_speed': 1.0, 'rules': [], 'durability_cost': int, 'tool_kind': str}"),
    ("damage_resistant", "damage_resistant", None, "物品损伤抗性 {'types': ['fire',...]}"),
    ("container", "container", [], "容器内物品列表 [{'slot': int, 'stack': <ItemStack dict>}]"),
    ("bundle_contents", "bundle_contents", [], "收纳袋内 ItemStack 字典列表"),
    ("writable_book_content", "writable_book_content", None, "可写书页内容 {'pages': [str], 'filtered': bool}"),
    ("written_book_content", "written_book_content", None, "成书/菜谱手账 {'title','author','pages':[str],'generation':int}"),
    ("custom_model_data", "custom_model_data", None, "自定义模型数据（归一化为 {'floats','flags','strings','colors'}）"),
    ("custom_data", "custom_data", {}, "自定义键值数据（严禁含送礼者/赠送时间等保留溯源键）"),
    ("dyed_color", "dyed_color", None, "染色 {'rgb': int, 'show_in_tooltip': bool}"),
    ("potion_contents", "potion_contents", None, "药水内容 {'potion': str|None, 'custom_color': int|None, 'custom_effects': [...]}"),
    ("use_cooldown", "use_cooldown", None, "使用冷却 {'seconds': float, 'cooldown_group': str|None}"),
    ("enchantment_glint_override", "enchantment_glint_override", None, "附魔光效覆盖布尔值"),
    ("jukebox_playable", "jukebox_playable", None, "唱片可播放 {'song': str, 'duration_sec': float, 'cue': str}"),
    ("plantable", None, None, "可种植 {'seed_id': str|None, 'grow_hours': float, 'yield_item': str, 'yield_count': int}"),
    ("fuel", "fuel", None, "燃料燃烧秒数 {'burn_seconds': float}"),
    ("compostable", "compostable", None, "堆肥概率 {'chance': float}"),
    ("interaction_cue", None, None, "感官演绎提示 {'sensory_prompt': str, 'on_eat_say': str, 'on_place_cue': str}"),
    ("vintage", None, None, "酿造工艺年份与桶批风格 {'vintage_year': int, 'batch_style': str, 'cellar_style': str}（非送礼溯源）"),
    ("gift_wrap", None, None, "礼包装外观 {'ribbon': str, 'card_style': str}（严禁写送礼人或时间）"),
    ("recipe_unlock", None, None, "配方图纸解锁 {'unlock_recipe_ids': [str,...]}"),
    ("suspicious_stew_effects", "suspicious_stew_effects", None, "迷之炖菜效果表 {'effects': [{'effect_id','duration_sec','amplifier'?}]}"),
]

BUILTIN_COMPONENT_SPECS: dict[str, ComponentSpec] = {}
for _short, _mc_short, _dflt, _desc in _RAW_SPECS:
    _key = f"{NAMESPACE}:{_short}"
    BUILTIN_COMPONENT_SPECS[_key] = ComponentSpec(key=_key, mc_key=_mc_short, default=copy.deepcopy(_dflt), description=_desc)
assert len(BUILTIN_COMPONENT_SPECS) == 48, f"Expected exactly 48 built-in components, got {len(BUILTIN_COMPONENT_SPECS)}"
BUILTIN_COMPONENT_IDS: tuple[str, ...] = tuple(BUILTIN_COMPONENT_SPECS.keys())

# mc:* 与 minecraft:* 双映射表（规范名 -> ihh:*），同时导出 IHH_TO_MC_MAP
MC_COMPONENT_MAP: dict[str, str] = {}
IHH_TO_MC_MAP: dict[str, str] = {}
for _key, _spec in BUILTIN_COMPONENT_SPECS.items():
    if _spec.mc_key:
        MC_COMPONENT_MAP[f"mc:{_spec.mc_key}"] = _key
        MC_COMPONENT_MAP[f"minecraft:{_spec.mc_key}"] = _key
        IHH_TO_MC_MAP[_key] = f"mc:{_spec.mc_key}"

# 额外兼容常见别名
MC_COMPONENT_MAP["mc:max_stack_size"] = "ihh:max_stack_size"
MC_COMPONENT_MAP["minecraft:max_stack_size"] = "ihh:max_stack_size"


def normalize_component_id(key: str) -> str:
    """Normalize mc:*/minecraft:* or bare known builtin short name to canonical ihh:* (pass-through unknown namespaced keys)."""
    k = str(key or "").strip()
    if not k:
        raise ComponentValidationError("Empty component id")
    if k in MC_COMPONENT_MAP:
        return MC_COMPONENT_MAP[k]
    if k in {"utility", "ihh:utility"}:
        return "ihh:utility"
    if ":" not in k:
        cand = f"{NAMESPACE}:{k}"
        if cand in BUILTIN_COMPONENT_SPECS:
            return cand
    return k


def _assert_no_provenance_keys(obj: Any, path: str = "component") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            if kl in RESERVED_PROVENANCE_KEYS or kl.startswith("provenance"):
                raise ComponentValidationError(f"Reserved provenance field '{k}' is forbidden inside components ({path}); store provenance in item_provenance batches instead")
            _assert_no_provenance_keys(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_provenance_keys(v, f"{path}[{i}]")


def _require_json_safe(v: Any, ctx: str) -> Any:
    try:
        json.dumps(v, ensure_ascii=False, allow_nan=False)
    except Exception as exc:
        raise ComponentValidationError(f"Component value not JSON-serializable at {ctx}: {exc}") from exc
    return copy.deepcopy(v)


def validate_component_value(comp_id: str, value: Any) -> Any:
    """Validate & deep-copy a non-None component value. Normalizes mc names already handled by caller."""
    cid = normalize_component_id(comp_id)
    if value is None:
        return None
    _assert_no_provenance_keys(value, cid)

    if cid == "ihh:max_stack_size":
        v = int(value)
        if v < 1 or v > 9999:
            raise ComponentValidationError("max_stack_size must be in [1, 9999]")
        return v
    if cid == "ihh:max_damage":
        if value is None:
            return None
        v = int(value)
        if v < 1:
            raise ComponentValidationError("max_damage must be >= 1 when set")
        return v
    if cid == "ihh:damage":
        v = int(value)
        if v < 0:
            raise ComponentValidationError("damage must be >= 0")
        return v
    if cid == "ihh:repair_cost":
        return max(0, int(value))
    if cid in {"ihh:unbreakable", "ihh:enchantment_glint_override"}:
        if value is None:
            return None
        return bool(value)
    if cid in {"ihh:custom_name", "ihh:item_name", "ihh:placed_slot"}:
        s = str(value)
        return s if s else ("" if cid == "ihh:placed_slot" else None)
    if cid == "ihh:lore":
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            raise ComponentValidationError("lore must be list[str] or str")
        return [str(x) for x in value]
    if cid == "ihh:rarity":
        v = str(value).strip().lower()
        if v not in _RARITY_VALUES:
            raise ComponentValidationError(f"Invalid rarity: {value!r}")
        return v
    if cid == "ihh:enchantments":
        if not isinstance(value, dict):
            raise ComponentValidationError("enchantments must be dict[str, int]")
        out: dict[str, int] = {}
        for k, lvl in value.items():
            if int(lvl) <= 0:
                continue
            out[str(k)] = int(lvl)
        return out
    if cid == "ihh:equippable":
        if not isinstance(value, dict) or not (value.get("slot") or value.get("slots")):
            raise ComponentValidationError("equippable requires non-empty 'slot' or 'slots'")
        out = dict(value)
        if "slot" in out and out["slot"] is not None:
            out["slot"] = str(out["slot"]).strip()
        if "slots" in out and isinstance(out["slots"], list):
            out["slots"] = [str(s).strip() for s in out["slots"] if str(s).strip()]
        return _require_json_safe(out, cid)
    if cid == "ihh:tags":
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple, set)):
            raise ComponentValidationError("tags must be list[str]")
        seen = []
        for t in value:
            nt = normalize_tag(str(t))
            if nt and nt not in seen:
                seen.append(nt)
        return seen
    if cid in {"ihh:container"}:
        if not isinstance(value, list):
            raise ComponentValidationError("container must be list")
        return _require_json_safe(value, cid)
    if cid in {"ihh:bundle_contents"}:
        if not isinstance(value, list):
            raise ComponentValidationError("bundle_contents must be list")
        return _require_json_safe(value, cid)
    if cid == "ihh:custom_model_data":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return {"floats": [float(value)], "flags": [], "strings": [], "colors": []}
        if not isinstance(value, dict):
            raise ComponentValidationError("custom_model_data must be number or dict")
        return {
            "floats": [float(x) for x in value.get("floats", []) or []],
            "flags": [bool(x) for x in value.get("flags", []) or []],
            "strings": [str(x) for x in value.get("strings", []) or []],
            "colors": [int(x) for x in value.get("colors", []) or []],
        }
    if cid == "ihh:dyed_color":
        if isinstance(value, int):
            return {"rgb": value & 0xFFFFFF, "show_in_tooltip": True}
        if isinstance(value, str) and value.startswith("#"):
            return {"rgb": int(value[1:], 16) & 0xFFFFFF, "show_in_tooltip": True}
        if isinstance(value, dict) and "rgb" in value:
            return {"rgb": int(value["rgb"]) & 0xFFFFFF, "show_in_tooltip": bool(value.get("show_in_tooltip", True))}
        raise ComponentValidationError(f"Invalid dyed_color: {value!r}")
    if cid == "ihh:utility":
        if not isinstance(value, dict):
            raise ComponentValidationError("utility must be dict")
        k_name = str(value.get("kind") or "").strip()
        if not k_name:
            raise ComponentValidationError("utility requires non-empty 'kind'")
        ct = str(value.get("consumable_type") or "durability")
        if ct not in {"durability", "count", "none"}:
            raise ComponentValidationError("utility.consumable_type must be durability | count | none")
        out_u = copy.deepcopy(value)
        out_u["kind"] = k_name
        out_u["consumable_type"] = ct
        if "uses_total" in out_u and out_u["uses_total"] is not None:
            ut_n = int(out_u["uses_total"])
            if ut_n < 1:
                raise ComponentValidationError("utility.uses_total must be >= 1")
            out_u["uses_total"] = ut_n
        if "scene_tags" in out_u and out_u["scene_tags"] is not None and not isinstance(out_u["scene_tags"], (list, tuple)):
            raise ComponentValidationError("utility.scene_tags must be list")
        return _require_json_safe(out_u, cid)

    if cid in {"ihh:pharma", "ihh:mood_aura", "ihh:food", "ihh:flavor_profile", "ihh:brew", "ihh:dough", "ihh:thermal_insulation", "ihh:custom_data", "ihh:gift_wrap"}:
        if not isinstance(value, dict):
            raise ComponentValidationError(f"{cid} must be dict")
        if cid == "ihh:gift_wrap":
            forbidden_wrap = {"from", "to", "sender", "giver", "date", "time", "timestamp"}
            for k in value:
                if str(k).lower() in forbidden_wrap:
                    raise ComponentValidationError(f"gift_wrap key '{k}' is forbidden (gift provenance belongs in item_provenance)")
        return _require_json_safe(value, cid)

    return _require_json_safe(value, cid)


def validate_components_map(comp_map: dict[str, Any]) -> dict[str, Any]:
    """Normalize component keys via normalize_component_id, validate non-None values; preserve None as removal marker."""
    if not isinstance(comp_map, dict):
        raise ComponentValidationError("Component map must be dict")
    out: dict[str, Any] = {}
    for raw_k, v in comp_map.items():
        cid = normalize_component_id(raw_k)
        if v is None and cid not in BUILTIN_COMPONENT_SPECS:
            # Allow None removal marker in patch on any key
            out[cid] = None
            continue
        # For optional MC components whose typical spec default is None, None in ItemDefinition.default_components
        # means 'explicitly cleared/absent' — normalize via validate_component_value only for non-None.
        if v is None:
            out[cid] = None
        else:
            out[cid] = validate_component_value(cid, v)
    return out


def normalize_tag(tag: str) -> str:
    t = str(tag or "").strip().lower()
    if t.startswith("#"):
        t = t[1:]
    if t.startswith("tag:"):
        t = t[4:]
    return t


def _deep_merge_components(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """MC patch semantics: shallow map merge at component granularity (each component value replaces whole component)."""
    out = copy.deepcopy(base or {})
    for k, v in (patch or {}).items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = copy.deepcopy(v)
    return out


@dataclass(frozen=True, slots=True)
class ItemDefinition:
    """Item definition with sparse `default_components` map (component key -> default value)."""

    item_id: str
    default_components: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        iid = str(self.item_id or "").strip()
        if not iid:
            raise ComponentValidationError("ItemDefinition.item_id must be non-empty")
        norm = validate_components_map(self.default_components or {})
        # Sparse defaults must not store None values in default_components (None means absent default)
        norm = {k: v for k, v in norm.items() if v is not None}
        object.__setattr__(self, "item_id", iid)
        object.__setattr__(self, "default_components", norm)

    def to_dict(self) -> dict[str, Any]:
        return {"item_id": self.item_id, "default_components": copy.deepcopy(self.default_components)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ItemDefinition":
        return cls(item_id=str(data["item_id"]), default_components=copy.deepcopy(data.get("default_components") or {}))

    def with_default(self, key: str, value: Any) -> "ItemDefinition":
        cid = normalize_component_id(key)
        d = copy.deepcopy(self.default_components)
        if value is None:
            d.pop(cid, None)
        else:
            d[cid] = validate_component_value(cid, value)
        return ItemDefinition(item_id=self.item_id, default_components=d)


@dataclass(frozen=True, slots=True)
class ItemStack:
    """Immutable ItemStack(item_id, count, patch) with optional materialized component snapshot.

    - When `components is None`: virtual/unmaterialized stack; `resolve_components(definition)` merges
      `definition.default_components` with `patch` (`None` in patch removes component).
    - When `components is not None`: materialized snapshot — `resolve_components()` ignores `definition`
      defaults completely so hot-reload changes to default recipes never make existing items drift.
    """

    item_id: str
    count: int = 1
    patch: dict[str, Any] = field(default_factory=dict)
    components: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        iid = str(self.item_id or "").strip()
        if not iid:
            raise ComponentValidationError("ItemStack.item_id must be non-empty")
        cnt = int(self.count)
        if cnt < 1:
            raise ComponentValidationError("ItemStack.count must be >= 1")
        norm_patch: dict[str, Any] = {}
        for k, v in (self.patch or {}).items():
            cid = normalize_component_id(k)
            norm_patch[cid] = None if v is None else validate_component_value(cid, v)
        norm_comp = None
        if self.components is not None:
            cm = validate_components_map(self.components)
            norm_comp = {k: v for k, v in cm.items() if v is not None}
        object.__setattr__(self, "item_id", iid)
        object.__setattr__(self, "count", cnt)
        object.__setattr__(self, "patch", norm_patch)
        object.__setattr__(self, "components", norm_comp)

    def is_materialized(self) -> bool:
        return self.components is not None

    def resolve_components(self, definition: ItemDefinition | None = None) -> dict[str, Any]:
        """Full effective components snapshot. Materialized stacks NEVER consult live defaults."""
        if self.components is not None:
            return copy.deepcopy(self.components)
        base = definition.default_components if (definition is not None and definition.item_id == self.item_id) else {}
        return _deep_merge_components(base, self.patch)

    # Alias convenience
    def resolved(self, definition: ItemDefinition | None = None) -> dict[str, Any]:
        return self.resolve_components(definition)

    def get(self, key: str, default: Any = None, definition: ItemDefinition | None = None) -> Any:
        cid = normalize_component_id(key)
        if self.components is not None:
            return copy.deepcopy(self.components.get(cid, default))
        if cid in self.patch:
            v = self.patch[cid]
            return copy.deepcopy(default if v is None else v)
        if definition is not None and definition.item_id == self.item_id and cid in definition.default_components:
            return copy.deepcopy(definition.default_components[cid])
        return copy.deepcopy(default)

    def materialize(self, definition: ItemDefinition) -> "ItemStack":
        """Freeze full resolved components snapshot into a new ItemStack (does not mutate self)."""
        if definition is None or definition.item_id != self.item_id:
            # Materialize against empty defaults + patch if definition mismatch/None rather than silently failing
            base = definition.default_components if definition is not None and definition.item_id == self.item_id else {}
        else:
            base = definition.default_components
        snap = _deep_merge_components(base, self.patch)
        # Materialized snapshot stores only non-None components and rebuilds patch as override-only over current snapshot
        # Keep original patch too for provenance of patch overrides? Keep `patch` normalized so resolve() is deterministic.
        return replace(self, components=snap)

    def materialize_empty(self) -> "ItemStack":
        return replace(self, components=self.resolve_components(None))

    def with_component(self, key: str, value: Any) -> "ItemStack":
        """Immutable component set (value None removes component). Updates both patch and materialized snapshot if present."""
        cid = normalize_component_id(key)
        new_patch = copy.deepcopy(self.patch)
        new_comp = copy.deepcopy(self.components) if self.components is not None else None
        if value is None:
            new_patch[cid] = None
            if new_comp is not None:
                new_comp.pop(cid, None)
        else:
            val = validate_component_value(cid, value)
            new_patch[cid] = val
            if new_comp is not None:
                new_comp[cid] = copy.deepcopy(val)
        return replace(self, patch=new_patch, components=new_comp)

    def without_component(self, key: str) -> "ItemStack":
        return self.with_component(key, None)

    def with_count(self, new_count: int) -> "ItemStack":
        n = int(new_count)
        if n < 1:
            raise ComponentValidationError("new_count must be >= 1")
        return replace(self, count=n)

    def max_stack_size(self, definition: ItemDefinition | None = None) -> int:
        raw = self.get("ihh:max_stack_size", None, definition)
        if raw is None:
            return 64
        return max(1, int(raw))

    def stack_hash(self, definition: ItemDefinition | None = None) -> str:
        """Canonical component hash — identical effective components yield identical hash regardless of patch encoding."""
        comps = self.resolve_components(definition)
        canonical = json.dumps(comps, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]

    def merge_key(self, definition: ItemDefinition | None = None) -> tuple[str, str]:
        return (self.item_id, self.stack_hash(definition))

    def can_stack_with(self, other: "ItemStack", definition: ItemDefinition | None = None) -> bool:
        if not isinstance(other, ItemStack):
            return False
        if self.item_id != other.item_id:
            return False
        # For materialized stacks resolve via own snapshot; for unmaterialized pass definition if given
        return self.stack_hash(definition) == other.stack_hash(definition)

    def merge(self, other: "ItemStack", definition: ItemDefinition | None = None, *, max_stack: int | None = None) -> "ItemStack | None":
        """All-or-nothing pure stack merge. Never merges different custom_name/lore/enchantments/pharma/etc."""
        if not self.can_stack_with(other, definition):
            return None
        cap = int(max_stack) if max_stack is not None else min(self.max_stack_size(definition), other.max_stack_size(definition))
        if self.count + other.count > cap:
            return None
        # Keep materialized snapshot if either was materialized (freeze full components so future defaults cannot drift)
        use_comp = self.components if self.components is not None else other.components
        return ItemStack(item_id=self.item_id, count=self.count + other.count, patch=copy.deepcopy(self.patch), components=copy.deepcopy(use_comp))

    def split(self, take: int) -> tuple["ItemStack", "ItemStack"]:
        """Split into (taken_stack, remaining_stack) preserving exact patch & materialized components."""
        t = int(take)
        if t < 1 or t >= self.count:
            raise ComponentValidationError(f"split take must be in [1, {self.count - 1}], got {take}")
        return (
            ItemStack(item_id=self.item_id, count=t, patch=copy.deepcopy(self.patch), components=copy.deepcopy(self.components)),
            ItemStack(item_id=self.item_id, count=self.count - t, patch=copy.deepcopy(self.patch), components=copy.deepcopy(self.components)),
        )

    def display_name(self, definition: ItemDefinition | None = None) -> str:
        cn = self.get("ihh:custom_name", None, definition)
        if cn:
            return str(cn)
        base = self.get("ihh:item_name", None, definition)
        if base:
            return str(base)
        if definition is not None and definition.item_id == self.item_id:
            nm = definition.default_components.get("ihh:item_name")
            if nm:
                return str(nm)
        return str(self.item_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "count": int(self.count),
            "patch": copy.deepcopy(self.patch),
            "components": copy.deepcopy(self.components),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ItemStack":
        if not isinstance(data, dict) or "item_id" not in data:
            raise ComponentValidationError(f"Invalid ItemStack dict: {data!r}")
        return cls(
            item_id=str(data["item_id"]),
            count=int(data.get("count", 1) or 1),
            patch=copy.deepcopy(data.get("patch") or {}),
            components=copy.deepcopy(data["components"]) if data.get("components") is not None else None,
        )


def stack_hash_of(stack: ItemStack, definition: ItemDefinition | None = None) -> str:
    return stack.stack_hash(definition)


class ItemComponentRegistry:
    """Registry of `ItemDefinition`s and item tags (`food:sweet` etc.), with datapack directory loading."""

    def __init__(self, definitions: Iterable[ItemDefinition] | None = None, tags: dict[str, Iterable[str]] | None = None):
        self._defs: dict[str, ItemDefinition] = {}
        self._tags: dict[str, set[str]] = {}
        if definitions:
            for d in definitions:
                self.register(d)
        if tags:
            for t, ids in tags.items():
                self.add_tag(t, ids)

    def register(self, definition: ItemDefinition) -> None:
        if not isinstance(definition, ItemDefinition):
            raise ComponentValidationError(f"Expected ItemDefinition, got {type(definition)!r}")
        self._defs[definition.item_id] = definition
        # Auto-index component tags (`ihh:tags`) so tag matching works out of the box
        for tg in definition.default_components.get("ihh:tags") or []:
            nt = normalize_tag(tg)
            if nt:
                self._tags.setdefault(nt, set()).add(definition.item_id)

    def unregister(self, item_id: str) -> None:
        self._defs.pop(item_id, None)
        for s in self._tags.values():
            s.discard(item_id)

    def get(self, item_id: str) -> ItemDefinition | None:
        return self._defs.get(str(item_id or "").strip())

    def require(self, item_id: str) -> ItemDefinition:
        iid = str(item_id or "").strip()
        if iid not in self._defs:
            raise KeyError(f"Unknown item definition: {item_id!r}")
        return self._defs[iid]

    def all_ids(self) -> list[str]:
        return sorted(self._defs.keys())

    def definitions(self) -> list[ItemDefinition]:
        return [self._defs[k] for k in sorted(self._defs.keys())]

    def add_tag(self, tag: str, item_ids: Iterable[str]) -> None:
        nt = normalize_tag(tag)
        if not nt:
            return
        bucket = self._tags.setdefault(nt, set())
        for raw in item_ids or []:
            s = str(raw or "").strip()
            if not s:
                continue
            if s.startswith("#") or s.startswith("tag:"):
                # Tag referencing another tag
                ref = normalize_tag(s)
                bucket.update(self.items_in_tag(ref))
            else:
                bucket.add(s)

    def items_in_tag(self, tag: str, _seen: set[str] | None = None) -> set[str]:
        nt = normalize_tag(tag)
        direct = set(self._tags.get(nt, set()))
        # Also include any item whose component `ihh:tags` lists this tag (even custom registered items)
        for iid, d in self._defs.items():
            for tg in d.default_components.get("ihh:tags") or []:
                if normalize_tag(tg) == nt:
                    direct.add(iid)
        return direct

    def matches_item(self, item_id: str, target: str) -> bool:
        t = str(target or "").strip()
        if t.startswith("#") or t.startswith("tag:"):
            return item_id in self.items_in_tag(t)
        return item_id == t

    def create_stack(self, item_id: str, count: int = 1, patch: dict[str, Any] | None = None, *, materialize: bool = True) -> ItemStack:
        d = self.require(item_id)
        s = ItemStack(item_id=d.item_id, count=count, patch=patch or {})
        return s.materialize(d) if materialize else s

    def materialize(self, stack: ItemStack) -> ItemStack:
        d = self.get(stack.item_id)
        return stack.materialize(d) if d is not None else stack.materialize_empty()

    def load_definitions_file(self, path: str | Path) -> int:
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data.get("definitions") if isinstance(data, dict) and "definitions" in data else data
        if isinstance(items, dict):
            items = list(items.values())
        n = 0
        for entry in items or []:
            if isinstance(entry, dict) and "item_id" in entry:
                self.register(ItemDefinition.from_dict(entry))
                n += 1
        return n

    def load_directory(self, root_dir: str | Path) -> int:
        """Load `definitions/*.json` and `tags/*.json` (MC datapack style folders or flat files)."""
        root = Path(root_dir)
        n = 0
        def_dir = root / "definitions"
        tag_dir = root / "tags"
        if def_dir.is_dir():
            for f in sorted(def_dir.rglob("*.json")):
                n += self.load_definitions_file(f)
        elif root.is_dir():
            for f in sorted(root.glob("*.json")):
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, dict) and ("tag" in data or "values" in data):
                    continue
                n += self.load_definitions_file(f)
        if tag_dir.is_dir():
            for f in sorted(tag_dir.rglob("*.json")):
                data = json.loads(f.read_text(encoding="utf-8"))
                tags_list = data.get("tags") if isinstance(data, dict) and isinstance(data.get("tags"), list) else None
                if tags_list:
                    for entry in tags_list:
                        self.add_tag(str(entry.get("tag") or ""), [str(v) for v in (entry.get("values") or []) if not str(v).startswith("#")])
                        for ref in entry.get("values") or []:
                            if str(ref).startswith("#") or str(ref).startswith("tag:"):
                                self.add_tag(str(entry.get("tag") or ""), self.items_in_tag(str(ref)))
                elif isinstance(data, dict) and ("tag" in data or "name" in data):
                    tname = str(data.get("tag") or data.get("name") or "")
                    values = [str(v) for v in (data.get("values") or data.get("items") or []) if not str(v).startswith("#")]
                    self.add_tag(tname, values)
                    for ref in (data.get("values") or data.get("items") or []):
                        if str(ref).startswith("#") or str(ref).startswith("tag:"):
                            self.add_tag(tname, self.items_in_tag(str(ref)))
        return n


_SHARED_DP_STATE: dict[str, Any] = {"key": None, "reg": None}
_GENERIC_SHORT_NAMES = {"面包", "蛋糕", "饼干", "糖果", "汤", "粥", "饭", "酒", "茶", "水", "牛奶", "咖啡"}


def get_shared_datapack_registry() -> ItemComponentRegistry:
    """Module-level registry cache keyed by JSON file mtimes (auto-refreshes when datapack files are edited)."""
    import time as _time

    ddir = Path(__file__).resolve().parent.parent / "data" / "item_components"
    key_parts = []
    if ddir.is_dir():
        for sub in ("definitions", "tags"):
            sd = ddir / sub
            if sd.is_dir():
                for f in sorted(sd.rglob("*.json")):
                    try:
                        key_parts.append((str(f.relative_to(ddir)), f.stat().st_mtime_ns))
                    except OSError:
                        pass
    k = tuple(key_parts)
    if _SHARED_DP_STATE.get("reg") is None or _SHARED_DP_STATE.get("key") != k:
        reg = ItemComponentRegistry()
        if ddir.is_dir():
            reg.load_directory(ddir)
        _SHARED_DP_STATE["reg"] = reg
        _SHARED_DP_STATE["key"] = k
    return _SHARED_DP_STATE["reg"]


def find_datapack_item_by_name(item_name: str, registry: ItemComponentRegistry | None = None) -> ItemDefinition | None:
    """Find datapack ItemDefinition by Chinese/alias display name (exact first, then nearest-length substring >=2 chars)."""
    import re as _re

    reg = registry or get_shared_datapack_registry()
    raw_q = str(item_name or "").strip()
    if not raw_q:
        return None
    q = _re.sub(r"^(?:一|两|二|几|半|\d+)(?:个|只|杯|碗|盘|碟|份|块|罐|条|颗|串|对|双|提|壶|瓶|勺|袋|包|箱|盒)+", "", raw_q).strip()
    ql = q.lower()
    raw_l = raw_q.lower()
    defs = reg.definitions()
    # Exact match
    for d in defs:
        nm = str(d.default_components.get("ihh:item_name") or "").strip()
        if nm and nm.lower() in {ql, raw_l}:
            return d
    # Avoid generic tiny category words from mis-matching specific variants
    if len(q) < 2 or q in _GENERIC_SHORT_NAMES:
        return None
    cands: list[tuple[int, int, ItemDefinition]] = []
    for d in defs:
        nm = str(d.default_components.get("ihh:item_name") or "").strip()
        nml = nm.lower()
        if not nml or min(len(nml), len(ql)) < 2:
            continue
        if ql in nml or nml in ql:
            dlen = abs(len(nml) - len(ql))
            min_len = min(len(nml), len(ql))
            max_len = max(len(nml), len(ql))
            # Tight guard: avoid short raw ingredients (e.g. "草莓" len 2) matching long products ("草莓气泡莫克泰" len 7)
            if not (dlen <= 2 or (max_len > 0 and min_len / max_len >= 0.55)):
                continue
            overlap = min_len
            cands.append((dlen, -overlap, d))
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1]))
    # Guard extremely loose substring where query is generic modifier only (e.g. '甜') already filtered by len<2
    return cands[0][2]

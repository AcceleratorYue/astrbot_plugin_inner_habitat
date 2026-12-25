from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from .home_space import HOME_CORNERS, PLACEABLE_SURFACES
from .item_catalog import ResolvedItemSpec, resolve_incoming_item
from .models import ItemState, SpaceEvent, make_id

if TYPE_CHECKING:
    from .memory_field import MemoryFieldStore

CONTAINER_SPECS: dict[str, dict[str, Any]] = {
    "desk": {"zh": "客厅桌面", "max_slots": 8, "decay_mul": 1.0},
    "pantry": {"zh": "茶水角冰箱", "max_slots": 16, "decay_mul": 0.25},
    "dimension_vault": {"zh": "次元仓库", "max_slots": 64, "curio_cap": 12, "decay_mul": 0.05},
    "ingredient_box": {"zh": "次元仓库 · 原料格", "max_slots": 32, "decay_mul": 0.05},
    "mailbox": {"zh": "空间信箱", "max_slots": 12, "decay_mul": 0.0},
    "trash": {"zh": "垃圾桶", "max_slots": 5, "decay_mul": 0.0},
}

CORNER_SLOT_CAPS: dict[str, int] = {
    "windowsill": 4,
    "shelf": 6,
    "desk": 4,
    "tea_corner": 3,
    "bed_nook": 3,
}


def normalize_container_name(loc: str) -> str:
    s = (loc or "desk").strip().lower()
    if s in {"fridge", "tea_fridge", "pantry"}:
        return "pantry"
    if s in {"vault", "dimension_vault", "subspace", "warehouse"}:
        return "dimension_vault"
    if s in {"ingredient", "ingredients", "ingredient_box"}:
        return "ingredient_box"
    if s in {"mail", "mailbox"}:
        return "mailbox"
    if s in {"trash", "bin", "garbage"}:
        return "trash"
    if s in PLACEABLE_SURFACES:
        return s
    return "desk"


class StorageEngine:
    """Unified sandbox container storage engine (`desk` / `fridge(pantry)` / `dimension_vault` / `corners` / `mailbox` / `trash`)."""

    @staticmethod
    def build_inventory_snapshot(store: "MemoryFieldStore", *, now: float | None = None) -> dict[str, Any]:
        now_ts = float(now if now is not None else time.time())
        active = store.get_active_items(include_stale=True)
        placed = store.get_placed_items()
        trash = store.list_trash_bin()
        codex = store.list_item_codex(limit=60)

        desk_list: list[dict[str, Any]] = []
        fridge_list: list[dict[str, Any]] = []
        vault_list: list[dict[str, Any]] = []
        mail_list: list[dict[str, Any]] = []

        for it in active:
            d = it.to_json_dict()
            d["age"] = _age_short(it.received_at, now_ts)
            loc = it.location
            if loc == "pantry":
                fridge_list.append(d)
            elif loc in {"dimension_vault", "ingredient_box", "collection"}:
                d["vault_group"] = "curio" if d["namespace_id"].startswith("curio:") else ("ingredient" if (loc == "ingredient_box" or d["namespace_id"].startswith("ingredient:")) else "other")
                vault_list.append(d)
            elif loc == "mailbox" or it.item_key == "letter":
                mail_list.append(d)
            else:
                desk_list.append(d)

        placed_list = [{**it.to_json_dict(), "age": _age_short(it.received_at, now_ts)} for it in placed]
        stale_cnt = sum(1 for it in active if it.status == "stale")
        curio_cnt = sum(1 for d in vault_list + desk_list if d["namespace_id"].startswith("curio:"))

        return {
            "containers": {
                "desk": {"zh": "客厅桌面", "cap": CONTAINER_SPECS["desk"]["max_slots"], "items": desk_list},
                "fridge": {"zh": "茶水角冰箱", "cap": CONTAINER_SPECS["pantry"]["max_slots"], "items": fridge_list},
                "dimension_vault": {"zh": "次元仓库", "cap": CONTAINER_SPECS["dimension_vault"]["max_slots"], "items": vault_list},
                "corners": {"zh": "角落摆件", "cap": sum(CORNER_SLOT_CAPS.values()), "items": placed_list},
                "mailbox": {"zh": "空间信箱", "cap": CONTAINER_SPECS["mailbox"]["max_slots"], "items": mail_list},
                "trash": {"zh": "垃圾桶", "cap": CONTAINER_SPECS["trash"]["max_slots"], "items": trash},
            },
            "codex": codex,
            "summary": {
                "desk_count": len(desk_list),
                "fridge_count": len(fridge_list),
                "vault_count": len(vault_list),
                "corners_count": len(placed_list),
                "mailbox_count": len(mail_list),
                "trash_count": len(trash),
                "stale_count": stale_cnt,
                "curio_count": curio_cnt,
                "codex_count": len(codex),
            },
        }

    @staticmethod
    def deposit_resolved_item(
        store: "MemoryFieldStore",
        *,
        spec: ResolvedItemSpec,
        actor_id: str,
        actor_name: str,
        source_umo: str,
        trust_tier: str,
        raw_text: str,
        servings: int = 1,
        idempotency_key: str = "",
        provenance_note: str = "",
        space_gm: Any = None,
        now: float | None = None,
    ) -> tuple[bool, str, str, dict[str, Any]]:
        """
        Deposit a resolved item into its target container with:
        1. Contraband/self rejection guard;
        2. In-place homogeneous ItemStack merging (same namespace_id + display_name + container);
        3. Container quota / curio LRU auto-eviction;
        4. Item Codex permanent collection tracking.
        Returns (ok, event_id, human_msg, meta).
        """
        now_ts = float(now if now is not None else time.time())
        if spec.rejected:
            return False, "", spec.reject_reason or f"「{spec.display_name}」不能放进小屋。", {"rejected": True}

        target_loc = normalize_container_name(spec.default_container)
        qty = max(1, int(servings or 1))
        idem = idempotency_key or make_id("idem_store")

        # 1. Record permanent Codex discovery/gift stats
        store.record_item_codex(
            namespace_id=spec.namespace_id,
            display_name=spec.display_name,
            tags=spec.tags,
            sender_id=actor_id,
            sender_name=actor_name,
            received_delta=qty,
            now=now_ts,
        )

        # 2. Attempt in-place stack merge for stackable non-stale stacks in same container
        if spec.stackable:
            cand_hash = store.component_bridge().candidate_stack_hash(
                spec.item_key, spec.display_name, dict(spec.physical_props or {}), qty
            )
            merged_eid = store.try_merge_item_stack(
                namespace_id=spec.namespace_id,
                display_name=spec.display_name,
                location=target_loc,
                add_servings=qty,
                max_stack=spec.max_stack,
                sender_name=actor_name,
                sender_id=actor_id,
                item_key=spec.item_key,
                candidate_stack_hash=cand_hash,
                now=now_ts,
            )
            if merged_eid:
                if space_gm is not None:
                    space_gm.append_timeline_event(
                        SpaceEvent(
                            event_id=make_id("stack"),
                            ts=now_ts,
                            kind="feed",
                            actor_id=actor_id,
                            actor_name=actor_name,
                            source_umo=source_umo,
                            trust_tier=trust_tier,
                            item_key=spec.item_key,
                            display_name=f"{spec.display_name}(×{qty}堆叠)",
                            payload={"raw_text": raw_text, "merged_into": merged_eid, "container": target_loc},
                            idempotency_key=f"merge:{idem}",
                        )
                    )
                    space_gm.rebuild_projections(now=now_ts)
                c_zh = CONTAINER_SPECS.get(target_loc, {}).get("zh", target_loc)
                return (
                    True,
                    merged_eid,
                    f"已堆叠存入「{c_zh}」：{spec.display_name} +{qty}份（{merged_eid}）。",
                    {"merged": True, "container": target_loc, "namespace_id": spec.namespace_id},
                )

        # 3. Enforce container quota before inserting new stack
        StorageEngine._enforce_quota_before_insert(store, target_loc, is_curio=spec.is_curio, now=now_ts)

        # Fallback: if desk is full of fresh items, gently overflow non-urgent stacks to dimension_vault
        active_here = [it for it in store.get_active_items(include_stale=True) if it.location == target_loc]
        cap = int(CONTAINER_SPECS.get(target_loc, {}).get("max_slots", 16))
        if target_loc == "desk" and len(active_here) >= cap:
            target_loc = "dimension_vault"

        ev = SpaceEvent(
            event_id=make_id("ev"),
            ts=now_ts,
            kind="mail" if spec.category == "mail" else "feed",
            actor_id=actor_id,
            actor_name=actor_name,
            source_umo=source_umo,
            trust_tier=trust_tier,
            item_key=spec.item_key,
            display_name=spec.display_name,
            payload={
                "raw_text": raw_text,
                "namespace_id": spec.namespace_id,
                "tags": spec.tags,
                "container": target_loc,
                "servings": qty,
            },
            idempotency_key=idem,
        )
        create_payload = {
            "physical_props": spec.physical_props,
            "affordances": spec.affordances,
            "location": target_loc,
            "provenance_note": provenance_note,
        }
        if space_gm is not None:
            created, eid = space_gm.record_external_event(ev, create_item=create_payload)
        else:
            created, eid = store.record_space_event(ev, create_item=create_payload)
        if not created:
            return False, eid, "该物品已记录过了。", {"duplicate": True}

        c_zh = CONTAINER_SPECS.get(target_loc, {}).get("zh", target_loc)
        curio_hint = "（奇物已隔离收纳，不会当成食物）" if spec.is_curio else ""
        return (
            True,
            eid,
            f"已放入「{c_zh}」：{spec.display_name}" + (f" ×{qty}份" if qty > 1 else "") + f"{curio_hint}（{eid}）。",
            {"merged": False, "container": target_loc, "namespace_id": spec.namespace_id},
        )

    @staticmethod
    def _enforce_quota_before_insert(
        store: "MemoryFieldStore",
        target_loc: str,
        *,
        is_curio: bool,
        now: float,
    ) -> None:
        active = store.get_active_items(include_stale=True)
        # Curio LRU eviction inside dimension_vault (cap = 12)
        if is_curio:
            curios = sorted(
                [it for it in active if it.namespace_id.startswith("curio:")],
                key=lambda x: x.updated_at,
            )
            curio_cap = int(CONTAINER_SPECS["dimension_vault"].get("curio_cap", 12))
            while len(curios) >= curio_cap:
                oldest = curios.pop(0)
                store.move_item_to_trash(oldest.event_id, reason="奇物槽位满，旧奇物自动移入回收箱", now=now)

        here = sorted([it for it in active if it.location == target_loc], key=lambda x: (0 if x.status == "stale" else 1, x.updated_at))
        cap = int(CONTAINER_SPECS.get(target_loc, {}).get("max_slots", 16))
        while len(here) >= cap:
            victim = here.pop(0)
            if target_loc == "desk" and victim.status != "stale":
                # Move oldest desk non-stale item cleanly to dimension_vault instead of discarding!
                store.move_item_location(victim.event_id, "dimension_vault", now=now)
            else:
                store.move_item_to_trash(victim.event_id, reason=f"{target_loc}空间已满自动收纳清理", now=now)

    @staticmethod
    def move_item(
        store: "MemoryFieldStore",
        event_id: str,
        to_container: str,
        *,
        now: float | None = None,
    ) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        dest = normalize_container_name(to_container)
        if dest == "trash":
            return StorageEngine.trash_item(store, event_id, reason="手动/整理移入垃圾桶", now=now_ts)
        if dest in PLACEABLE_SURFACES:
            placed_here = store.get_placed_items(dest)
            cap = CORNER_SLOT_CAPS.get(dest, 4)
            if len(placed_here) >= cap:
                return False, f"角落「{HOME_CORNERS.get(dest, {}).get('name', dest)}」摆件槽位已满（{cap}/{cap}），请先收起或拆解旧摆件。"
            ok = store.consume_event(event_id, action="place", new_location=dest, note="从储物系统摆上角落", now=now_ts)
            return (True, f"已摆放到「{HOME_CORNERS.get(dest, {}).get('name', dest)}」。") if ok else (False, "未找到该物品。")
        ok = store.move_item_location(event_id, dest, now=now_ts)
        c_zh = CONTAINER_SPECS.get(dest, {}).get("zh", dest)
        return (True, f"已转移至「{c_zh}」。") if ok else (False, "未找到该物品或状态不可移动。")

    @staticmethod
    def trash_item(
        store: "MemoryFieldStore",
        event_id: str,
        *,
        reason: str = "",
        now: float | None = None,
    ) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        ok, name = store.move_item_to_trash(event_id, reason=reason, now=now_ts)
        if not ok:
            return False, f"未找到可清理的物件 `{event_id}`。"
        return True, f"已把「{name}」扔进垃圾桶（可撤销或彻底清空）。"

    @staticmethod
    def bulk_cleanup(store: "MemoryFieldStore", *, mode: str = "stale_and_curio", now: float | None = None) -> tuple[int, str]:
        """One-click cleanup for stale food and/or flood curios."""
        now_ts = float(now if now is not None else time.time())
        active = store.get_active_items(include_stale=True)
        removed = 0
        for it in active:
            if mode == "stale_only" and it.status == "stale":
                if store.move_item_to_trash(it.event_id, reason="一键清理过期腐坏物品", now=now_ts)[0]:
                    removed += 1
            elif mode == "curio_only" and it.namespace_id.startswith("curio:"):
                if store.move_item_to_trash(it.event_id, reason="一键清理奇物整活箱", now=now_ts)[0]:
                    removed += 1
            elif mode == "stale_and_curio" and (it.status == "stale" or it.namespace_id.startswith("curio:")):
                if store.move_item_to_trash(it.event_id, reason="一键清理过期与奇物杂物", now=now_ts)[0]:
                    removed += 1
        return removed, f"已将 {removed} 件{'过期物/奇物' if mode != 'stale_only' else '过期物'}移入垃圾桶。"


def _age_short(ts: float, now: float) -> str:
    sec = max(0, int(now - (ts or now)))
    if sec < 60:
        return "刚刚"
    if sec < 3600:
        return f"{sec // 60}分钟前"
    if sec < 86400:
        return f"{sec // 3600}小时前"
    return f"{sec // 86400}天前"

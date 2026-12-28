from __future__ import annotations

import copy
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot.api import logger

try:
    from ..service_compat import probe_service
except ImportError:  # pragma: no cover
    from service_compat import probe_service  # type: ignore[no-redef]

try:
    from astrbot.api import web as astrbot_web
except Exception:  # pragma: no cover - bare offline test fallback
    astrbot_web = None  # type: ignore[assignment]

try:
    from ..core.config_utils import (
        cfg_bool,
        cfg_get,
        cfg_int,
        is_session_blacklisted,
        list_host_chat_provider_ids,
        normalize_blacklist_entries,
        resolve_game_provider,
        resolve_gm_provider,
    )
    from ..core.continuity_monitor import ContinuityMonitor, format_duration_zh
    from ..core.crafting import (
        INGREDIENT_CATALOG_GUIDE,
        CraftingEngine,
        CraftRecipe,
        infer_ingredient_tags,
    )
    from ..core.game_corner import GAME_RULES_MARKDOWN
    from ..core.gm_advisor import GMAdvisor, GMAdvisorTools
    from ..core.gm_observer import collect_telemetry_snapshot, export_issue_developer_brief
    from ..core.gm_sandbox import CounterfactualSandbox
    from ..core.home_space import (
        COMFORT_ZH_MAP,
        HOME_CORNERS,
        HVAC_MODE_ZH,
        PLACEABLE_SURFACES,
        WINDOW_STATE_ZH,
        HomeSpaceEngine,
    )
    from ..core.item_catalog import ItemProfile, check_forbidden_contraband, resolve_incoming_item
    from ..core.models import SpaceEvent, SupplyRule, make_id
    from ..core.space_gm import _age_label, _sanitize_untrusted
    from ..core.storage_engine import StorageEngine
    from ..core.weather_engine import fetch_open_meteo_weather
    from ..core.supply_scheduler import SupplyScheduler, preset_supply_rules
    from ..core.wardrobe import OutfitPreset, WardrobeEngine
except ImportError:  # pragma: no cover
    from core.config_utils import (  # type: ignore[no-redef]
        cfg_bool,
        cfg_get,
        cfg_int,
        is_session_blacklisted,
        list_host_chat_provider_ids,
        normalize_blacklist_entries,
        resolve_game_provider,
        resolve_gm_provider,
    )
    from core.continuity_monitor import ContinuityMonitor, format_duration_zh  # type: ignore[no-redef]
    from core.crafting import (  # type: ignore[no-redef]
        INGREDIENT_CATALOG_GUIDE,
        CraftingEngine,
        CraftRecipe,
        infer_ingredient_tags,
    )
    from core.game_corner import GAME_RULES_MARKDOWN  # type: ignore[no-redef]
    from core.gm_advisor import GMAdvisor, GMAdvisorTools  # type: ignore[no-redef]
    from core.gm_observer import collect_telemetry_snapshot, export_issue_developer_brief  # type: ignore[no-redef]
    from core.gm_sandbox import CounterfactualSandbox  # type: ignore[no-redef]
    from core.home_space import (  # type: ignore[no-redef]
        COMFORT_ZH_MAP,
        HOME_CORNERS,
        HVAC_MODE_ZH,
        PLACEABLE_SURFACES,
        WINDOW_STATE_ZH,
        HomeSpaceEngine,
    )
    from core.item_catalog import ItemProfile, check_forbidden_contraband, resolve_incoming_item  # type: ignore[no-redef]
    from core.models import SpaceEvent, SupplyRule, make_id  # type: ignore[no-redef]
    from core.space_gm import _age_label, _sanitize_untrusted  # type: ignore[no-redef]
    from core.storage_engine import StorageEngine  # type: ignore[no-redef]
    from core.weather_engine import fetch_open_meteo_weather  # type: ignore[no-redef]
    from core.supply_scheduler import SupplyScheduler, preset_supply_rules  # type: ignore[no-redef]
    from core.wardrobe import OutfitPreset, WardrobeEngine  # type: ignore[no-redef]


def _read_jsonl_paginated(
    path: Path,
    *,
    page: int = 1,
    page_size: int = 10,
    filter_fn: Any = None,
) -> tuple[list[dict[str, Any]], int, int]:
    if not path.is_file():
        return [], 0, 1
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], 0, 1
    rows: list[dict[str, Any]] = []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if filter_fn is not None and not filter_fn(obj):
            continue
        rows.append(obj)
    total = len(rows)
    ps = max(1, min(100, int(page_size)))
    total_pages = max(1, (total + ps - 1) // ps)
    cur_page = max(1, min(total_pages, int(page)))
    start = (cur_page - 1) * ps
    return rows[start : start + ps], total, total_pages


def _paginate_list(items: list[Any], *, page: int = 1, page_size: int = 10) -> tuple[list[Any], int, int, int]:
    total = len(items)
    ps = max(1, min(100, int(page_size)))
    total_pages = max(1, (total + ps - 1) // ps)
    cur_page = max(1, min(total_pages, int(page)))
    start = (cur_page - 1) * ps
    return items[start : start + ps], total, cur_page, total_pages


def _q_int(query: Any, key: str, default: int, lo: int = 1, hi: int = 100) -> int:
    try:
        raw = query.get(key) if query is not None else None
        if raw is None or str(raw).strip() == "":
            return default
        return max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return default


def _q_str(query: Any, key: str, default: str = "") -> str:
    if query is None:
        return default
    val = query.get(key)
    return str(val).strip() if val is not None else default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or (isinstance(value, str) and not value.strip()):
            return int(default)
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _json_plain(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _is_liquid_text(name: str) -> bool:
    return any(w in name for w in ("水", "茶", "奶", "咖啡", "汤", "汁", "可乐", "饮"))


def _infer_feed_specs(
    name: str,
    *,
    category: str = "auto",
    temp: str = "auto",
    servings: int = 0,
    storable_override: Any = None,
) -> dict[str, Any]:
    """Smartly infer servings, storability, temperature, location, and kind from item name & user options."""
    cat = (category or "auto").strip().lower()
    t = (temp or "auto").strip().lower()
    is_liq = _is_liquid_text(name)

    inferred_servings = 1
    inferred_storable = False
    if any(w in name for w in ("一箱", "箱装", "一提", "整箱", "整提")):
        inferred_servings = 6
        inferred_storable = True
    elif any(w in name for w in ("一壶", "一罐", "一盒", "一袋", "一大瓶", "整盒")):
        inferred_servings = 4
        inferred_storable = True
    elif any(w in name for w in ("矿泉水", "饼干", "曲奇", "茶叶", "糖果")):
        inferred_storable = True

    is_keepsake = cat == "keepsake" or (
        cat == "auto" and any(w in name for w in ("发卡", "贝壳", "风铃", "挂件", "明信片", "手办", "玩偶", "摆件"))
    )
    is_ingredient = cat == "ingredient" or (
        cat == "auto"
        and any(w in name for w in ("面粉", "黄油", "海盐", "茶叶", "鲜奶", "漂流贝壳", "银丝带", "丝带", "星砂", "方糖", "布料"))
        and not any(w in name for w in ("风铃", "曲奇", "饼干", "奶茶"))
    )

    if is_ingredient:
        final_servings = max(1, min(30, servings)) if servings > 0 else (4 if inferred_servings == 1 else inferred_servings)
        return {
            "kind": "feed",
            "is_liquid": False,
            "servings": final_servings,
            "storable": True,
            "location": "ingredient_box",
            "temp": "none",
            "tags": infer_ingredient_tags(name),
            "affordances": ["craft", "inspect"],
        }

    if is_keepsake:
        final_servings = 1
        final_storable = True
        final_kind = "mail"
        final_loc = "desk"
        final_temp = "none" if t == "auto" else t
        affordances = ["place", "store", "inspect"]
    else:
        final_kind = "feed"
        final_servings = max(1, min(30, servings)) if servings > 0 else inferred_servings
        if cat == "pantry" or cat == "pantry_stock":
            final_storable = True
            if servings <= 0 and final_servings == 1:
                final_servings = 4
        elif cat == "instant" or cat == "instant_food":
            final_storable = False
        elif storable_override is not None:
            final_storable = bool(storable_override)
        else:
            final_storable = inferred_storable

        final_loc = "pantry" if final_storable else "desk"
        if t == "auto":
            if any(w in name for w in ("热", "煮", "烤", "炒", "面", "饭", "汤", "蛋挞", "鸡")):
                final_temp = "hot" if "热" in name else "warm"
            elif any(w in name for w in ("茶", "咖啡", "奶")):
                final_temp = "warm"
            elif any(w in name for w in ("冰", "可乐")):
                final_temp = "cold"
            else:
                final_temp = "none"
        else:
            final_temp = t if t in {"hot", "warm", "cold", "none"} else "none"
        affordances = (
            ["drink", "store_pantry", "place"]
            if is_liq
            else ["eat", "store_pantry", "place"]
        )

    return {
        "kind": final_kind,
        "is_liquid": is_liq,
        "servings": final_servings,
        "storable": final_storable,
        "location": final_loc,
        "temp": final_temp,
        "affordances": affordances,
    }


def _gm_cfg_get(plugin: Any, key: str) -> Any:
    cfg = getattr(plugin, "_config", None)
    if cfg is None:
        return None
    try:
        return cfg.get(key)
    except Exception:
        return getattr(cfg, key, None)


def _gm_save_cfg(plugin: Any, key: str, value: Any) -> None:
    saver = getattr(plugin, "_save_cfg_value", None)
    if callable(saver):
        saver(key, value)
    else:
        plugin._config[key] = value


def _gm_sync_guard_config(plugin: Any) -> None:
    store = getattr(plugin, "_store", None)
    cfg = getattr(plugin, "_config", None)
    if store is not None and cfg is not None:
        try:
            store.guard_config = dict(cfg)
        except Exception:
            logger.warning("同步 store.guard_config 失败", exc_info=True)


def _gm_rebuild_projections(plugin: Any) -> None:
    space_gm = getattr(plugin, "_space_gm", None)
    if space_gm is not None and callable(getattr(space_gm, "rebuild_projections", None)):
        space_gm.rebuild_projections()


def _gm_commit_affect_snapshot(store: Any, snap: Any, *, run_id_prefix: str, audit_payload: dict[str, Any]) -> tuple[bool, str]:
    snap.updated_at = time.time()
    ok_cas, _ver, reason_cas = store.commit_affect_cas(
        run_id=make_id(run_id_prefix),
        umo="gm:console",
        turn_seq=store.next_turn_seq(),
        base_state_version=snap.state_version,
        evidence_mode="gm_cleanup",
        new_snapshot=snap,
        audit_payload=audit_payload,
        task_started_at=time.time(),
        strict_version=True,
    )
    return bool(ok_cas), str(reason_cas or "")


def _gm_apply_cleanup_to_snapshot(snap: Any, dirs: list[str]) -> None:
    for d in dirs:
        if isinstance(snap.fast_tensions, dict):
            snap.fast_tensions.pop(d, None)
        sm = snap.slow_mood
        if isinstance(sm, dict):
            lv = sm.get("levels")
            if isinstance(lv, dict):
                lv.pop(d, None)
            else:
                sm.pop(d, None)
        if isinstance(snap.baseline_mood, dict):
            snap.baseline_mood.pop(d, None)
    if snap.dominant_direction in dirs:
        snap.dominant_direction = ""
        snap.dominant_strength = 0.0
        snap.dominant_since = time.time()
    snap.negative_streak_turns = 0
    snap.allostatic_load = 0.0


def _gm_restore_affect_fields(snap: Any, fields_before: dict[str, Any]) -> None:
    snap.fast_tensions = copy.deepcopy(fields_before.get("fast_tensions") or {})
    snap.slow_mood = copy.deepcopy(fields_before.get("slow_mood") or {})
    snap.baseline_mood = copy.deepcopy(fields_before.get("baseline_mood") or {})
    snap.dominant_direction = str(fields_before.get("dominant_direction") or "")
    snap.dominant_strength = float(fields_before.get("dominant_strength") or 0.0)
    snap.dominant_since = float(fields_before.get("dominant_since") or 0.0)
    snap.overload_active = bool(fields_before.get("overload_active", False))
    if "negative_streak_turns" in fields_before:
        snap.negative_streak_turns = int(fields_before.get("negative_streak_turns") or 0)
    if "allostatic_load" in fields_before:
        snap.allostatic_load = float(fields_before.get("allostatic_load") or 0.0)


def _gm_patches_from_params(pr: dict[str, Any]) -> dict[str, Any]:
    raw_p = pr.get("patches")
    if isinstance(raw_p, dict) and raw_p:
        return {str(k): v for k, v in raw_p.items()}
    k = str(pr.get("key") or "").strip()
    if k:
        return {k: pr.get("value")}
    return {}


def _gm_proposal_strict_int(value: Any) -> int | None:
    """Strict integer / integer-string parser for world GM proposals."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        s = value.strip()
        if not s or "_" in s:
            return None
        digits = s[1:] if s[0] in "+-" else s
        if not digits or not digits.isascii() or not digits.isdigit():
            return None
        try:
            return int(s, 10)
        except Exception:
            return None
    return None


def _gm_proposal_village_locations() -> dict[str, Any]:
    try:
        from ..core.world_engine import VILLAGE_LOCATIONS
    except ImportError:
        try:
            from core.world_engine import VILLAGE_LOCATIONS  # type: ignore
        except Exception:
            VILLAGE_LOCATIONS = {}  # type: ignore
    return dict(VILLAGE_LOCATIONS or {})


def _gm_proposal_engine_result(res: Any) -> tuple[bool, str]:
    if isinstance(res, tuple) and len(res) >= 2:
        return bool(res[0]), str(res[1] or "")
    return bool(res), "" if isinstance(res, bool) else str(res or "")


def _gm_proposal_wallet_row(store: Any) -> tuple[int, int]:
    with store._lock:
        row = store._connect().execute("SELECT balance, allowance_daily FROM world_wallet WHERE id=1").fetchone()
    if row is None:
        return 0, 120
    bal = int(row[0] if row[0] is not None else 0)
    allow = int(row[1] if row[1] is not None else 120)
    return bal, allow


def _gm_validate_world_proposal_params(
    store: Any, at: str, pr: dict[str, Any]
) -> tuple[bool, str, dict[str, Any], dict[str, Any]]:
    """Validate & normalize world proposal params; returns (ok, err, clean_params, snap_fields)."""
    if at == "world_allowance_config":
        raw_amount = pr.get("allowance_daily") or pr.get("amount")
        amount = _gm_proposal_strict_int(raw_amount)
        if amount is None or not (1 <= amount <= 2000):
            return False, f"world_allowance_config 参数校验失败：allowance_daily 必须是 1~2000 的整数星贝（收到 {raw_amount!r}）", {}, {}
        _bal, old_allowance = _gm_proposal_wallet_row(store)
        clean = {"allowance_daily": amount}
        return True, "", clean, {"old_allowance": old_allowance, "allowance_daily": amount}

    if at == "world_wallet_adjust":
        delta = _gm_proposal_strict_int(pr.get("delta"))
        if delta is None or delta == 0 or not (-10000 <= delta <= 10000):
            return False, f"world_wallet_adjust 参数校验失败：delta 必须是非零整数且范围 -10000~10000（收到 {pr.get('delta')!r}）", {}, {}
        reason = str(pr.get("reason") or "").strip()[:80] or "GM 世界提案调整"
        balance_before, _old_allowance = _gm_proposal_wallet_row(store)
        if delta < 0 and balance_before < -delta:
            return (
                False,
                f"world_wallet_adjust 参数校验失败：当前钱包余额 {balance_before} 星贝不足以扣减 {abs(delta)} 星贝（不允许扣成负余额）",
                {},
                {},
            )
        clean = {"delta": delta, "reason": reason}
        return True, "", clean, {"delta": delta, "reason": reason, "balance_before": balance_before}

    if at == "world_event_inject":
        valid_locs = _gm_proposal_village_locations()
        ev_title = str(pr.get("title") or "").strip()[:40]
        if not ev_title:
            return False, "world_event_inject 参数校验失败：title 不能为空", {}, {}
        ev_loc = str(pr.get("location_id") or "").strip() or "vil:plaza"
        if not valid_locs or ev_loc not in valid_locs:
            return False, f"world_event_inject 参数校验失败：location_id=`{ev_loc}` 不在小镇合法场所内（可选 {sorted(valid_locs)}）", {}, {}
        ev_narrative = str(pr.get("narrative_md") or "").strip()[:200]
        if not ev_narrative:
            loc_name = str((valid_locs.get(ev_loc) or {}).get("name") or "小镇街角")
            ev_narrative = f"小镇的{loc_name}最近有了新动静——「{ev_title}」，邻里间都在议论这件新鲜事。"[:200]
        raw_dur = pr.get("duration_hours")
        duration_hours = 6 if raw_dur is None else _gm_proposal_strict_int(raw_dur)
        if duration_hours is None or not (1 <= duration_hours <= 72):
            return False, f"world_event_inject 参数校验失败：duration_hours 必须是 1~72 的整数（收到 {raw_dur!r}）", {}, {}
        clean = {
            "title": ev_title,
            "location_id": ev_loc,
            "narrative_md": ev_narrative,
            "duration_hours": duration_hours,
        }
        return True, "", clean, {"event_params": dict(clean)}

    return False, f"非世界提案类型 `{at}`", {}, {}


async def apply_gm_proposal(plugin: Any, proposal_id: str) -> tuple[bool, str]:
    """Apply a pending GM proposal with pre-recorded rollback_snapshot. Shared by WebUI & /habitat gm apply."""
    store = getattr(plugin, "_store", None)
    if store is None:
        return False, "存储层尚未初始化，无法应用提案"
    pid = str(proposal_id or "").strip()
    if not pid:
        return False, "缺少 proposal_id"
    prop = store.get_gm_proposal(pid)
    if prop is None:
        return False, f"未找到提案 {pid}"
    if prop.get("status") != "pending":
        return False, f"提案 {pid} 当前状态为 {prop.get('status')}，仅 pending 状态可应用。"

    at = str(prop.get("action_type") or "")
    raw_pr = prop.get("params")
    if isinstance(raw_pr, str):
        try:
            raw_pr = json.loads(raw_pr or "{}")
        except Exception:
            raw_pr = {}
    pr = dict(raw_pr) if isinstance(raw_pr, dict) else {}
    snapshot: dict[str, Any] = {"action_type": at, "recorded_at": time.time()}

    # Pre-validate all static constraints BEFORE writing rollback_snapshot and executing.
    if at == "config_patch":
        patches = _gm_patches_from_params(pr)
        if not patches:
            return False, "config_patch 缺少有效的 patches 或 key/value 参数"
        for k in patches:
            if k not in GMAdvisorTools.SAFE_CONFIG_PATCH_KEYS:
                return False, f"拒绝执行非白名单配置键 `{k}`"
        cfg = getattr(plugin, "_config", {}) or {}
        snapshot["patches"] = copy.deepcopy(patches)
        snapshot["patches_before"] = {k: copy.deepcopy(cfg.get(k)) for k in patches}
    elif at == "maintenance_op":
        op_name = str(pr.get("op") or "").strip()
        if op_name not in {"rebuild_projections", "reload_component_pack", "reconcile_auras"}:
            return False, f"未知维护动作 `{op_name}`"
        snapshot["op"] = op_name
    elif at == "relation_calibrate":
        aid = str(pr.get("actor_id") or "").strip()
        if not aid:
            return False, "relation_calibrate 缺少 actor_id"
        rels = store.get_all_relations()
        info = rels.get(aid)
        if info is None:
            return False, f"未找到人物 {aid}"
        snapshot["actor_id"] = aid
        snapshot["relation_before"] = {
            "pinned_min_stage": str(info.get("保底阶段") or ""),
            "relationship_label": info.get("主观标签"),
            "note": info.get("印象笔记"),
        }
        snapshot["reset_arc"] = bool(pr.get("reset_arc", False))
    elif at == "cleanup_affect_residue":
        raw_dirs = pr.get("directions")
        dirs = [str(x) for x in raw_dirs] if isinstance(raw_dirs, list) and raw_dirs else ["guard", "withdraw"]
        valid_dirs = {"approach", "guard", "withdraw", "curious", "care", "irritated"}
        if any(d not in valid_dirs for d in dirs):
            return False, f"cleanup_affect_residue 方向非法：{dirs}"
        snapshot["directions"] = dirs
    elif at == "forge_component_item":
        bridge = store.component_bridge()
        if not callable(getattr(bridge, "forge_custom_component_item", None)):
            return False, "自定义物品锻造接口尚未就绪（forge_custom_component_item 缺失）"
    elif at == "world_allowance_config":
        ok_wv, msg_wv, clean_pr, snap_fields = _gm_validate_world_proposal_params(store, at, pr)
        if not ok_wv:
            return False, msg_wv
        pr = clean_pr
        prop["params"] = clean_pr
        snapshot.update(snap_fields)
    elif at == "world_wallet_adjust":
        ok_wv, msg_wv, clean_pr, snap_fields = _gm_validate_world_proposal_params(store, at, pr)
        if not ok_wv:
            return False, msg_wv
        pr = clean_pr
        prop["params"] = clean_pr
        snapshot.update(snap_fields)
    elif at == "world_event_inject":
        ok_wv, msg_wv, clean_pr, snap_fields = _gm_validate_world_proposal_params(store, at, pr)
        if not ok_wv:
            return False, msg_wv
        pr = clean_pr
        prop["params"] = clean_pr
        snapshot.update(snap_fields)
    elif at == "boundary_cooldown_adjust":
        from core.boundary_cooldown import read_active_cooldowns as _rcd
        aid = str(pr.get("actor_id") or "").strip()
        act_mode = str(pr.get("action") or "set").strip().lower()
        if act_mode not in {"set", "clear"} or not (aid.isdigit() and 5 <= len(aid) <= 12):
            return False, "boundary_cooldown_adjust 参数非法（action 须为 set/clear，actor_id 为 5~12 位数字 QQ）"
        cfg_c = getattr(plugin, "_config", {}) or {}
        if str(cfg_c.get("admin_qq") or "").strip() and aid == str(cfg_c.get("admin_qq") or "").strip():
            return False, "目标为管理员 QQ，拒绝执行冷静屏蔽"
        m_val = pr.get("minutes", 45)
        if not isinstance(m_val, int) or isinstance(m_val, bool) or not (5 <= m_val <= 180):
            return False, "boundary_cooldown_adjust minutes 必须是 5~180 整数"
        pr = {"action": act_mode, "actor_id": aid, "minutes": m_val, "reason": str(pr.get("reason") or "")[:60]}
        prop["params"] = pr
        snapshot["cooldowns_before"] = _rcd(store)
    else:
        return False, f"不支持的提案动作 `{at}`"

    prop["rollback_snapshot"] = snapshot
    store.save_gm_proposal(prop)

    wallet_applied_delta = 0
    try:
        result_msg = ""
        if at == "config_patch":
            patches = snapshot["patches"]
            for k, v in patches.items():
                _gm_save_cfg(plugin, k, v)
            _gm_sync_guard_config(plugin)
            result_msg = "已将配置 " + "、".join(f"`{k}` 更新为 `{v}`" for k, v in patches.items())

        elif at == "maintenance_op":
            op_name = snapshot["op"]
            bridge = store.component_bridge() if op_name in {"reload_component_pack", "reconcile_auras"} else None
            if op_name == "rebuild_projections":
                _gm_rebuild_projections(plugin)
                result_msg = "已重建全部衍生投影文件"
            elif op_name == "reload_component_pack":
                stats = bridge.reload_datapacks()
                result_msg = f"已热重载组件物品与配方数据包（{stats}）"
            elif op_name == "reconcile_auras":
                info_r = bridge.reconcile_auras()
                result_msg = f"已重新对账展示光环与状态联动（{info_r}）"

        elif at == "relation_calibrate":
            aid = snapshot["actor_id"]
            ok_c, bond = store.calibrate_relation(
                aid,
                pinned_min_stage=pr.get("pinned_min_stage") if "pinned_min_stage" in pr else None,
                relationship_label=pr.get("relationship_label") if "relationship_label" in pr else None,
                note=pr.get("note") if "note" in pr else None,
                reset_arc=bool(pr.get("reset_arc", False)),
            )
            if not ok_c or bond is None:
                return False, f"未找到人物 {aid}，校准未生效"
            _gm_rebuild_projections(plugin)
            result_msg = f"已校准 {getattr(bond, 'display_name', '') or aid}({aid}) 关系"

        elif at == "cleanup_affect_residue":
            dirs = snapshot["directions"]
            snap = store.get_committed_snapshot()
            snapshot["snapshot_fields_before"] = {
                "fast_tensions": copy.deepcopy(snap.fast_tensions or {}),
                "slow_mood": copy.deepcopy(snap.slow_mood or {}),
                "baseline_mood": copy.deepcopy(snap.baseline_mood or {}),
                "dominant_direction": snap.dominant_direction,
                "dominant_strength": snap.dominant_strength,
                "dominant_since": snap.dominant_since,
                "overload_active": bool(snap.overload_active),
                "negative_streak_turns": int(snap.negative_streak_turns or 0),
                "allostatic_load": float(snap.allostatic_load or 0.0),
            }
            # Persist full rollback snapshot BEFORE mutating committed affect state.
            store.save_gm_proposal(prop)
            _gm_apply_cleanup_to_snapshot(snap, dirs)
            ok_cas, reason_cas = _gm_commit_affect_snapshot(
                store, snap, run_id_prefix="gmclean",
                audit_payload={"cleaned_directions": dirs, "proposal_id": pid},
            )
            if not ok_cas:
                return False, f"清理情绪残留 CAS 提交被拒绝（{reason_cas}），快照未变更"
            _gm_rebuild_projections(plugin)
            result_msg = f"已清理残留方向 {dirs}（含快张力、慢心境、基线情绪与主导方向）"

        elif at == "forge_component_item":
            bridge = store.component_bridge()
            ok_f, msg_f, info = bridge.forge_custom_component_item(pr)
            if not ok_f:
                return False, msg_f or "自定义物品锻造失败"
            info_d = dict(info or {})
            snapshot["forge_info"] = info_d
            store.save_gm_proposal(prop)
            result_msg = (
                f"已锻造自定义组件物品「{info_d.get('display_name')}」（{info_d.get('item_id')}）"
                + (f"并注册配方 {info_d['recipe_id']}" if info_d.get("recipe_id") else "")
                + "，数据包已热重载。"
            )

        elif at == "world_allowance_config":
            engine = store.world_engine()
            amount = int(snapshot["allowance_daily"])
            old_allowance = int(snapshot["old_allowance"])
            ok_a, msg_a = _gm_proposal_engine_result(engine.set_allowance(amount))
            if not ok_a:
                return False, f"调整每日零花钱额度失败（已中止）：{msg_a}"
            result_msg = f"每日零花钱额度已从 {old_allowance} 星贝调整为 {amount} 星贝。"

        elif at == "world_wallet_adjust":
            engine = store.world_engine()
            delta = int(snapshot["delta"])
            reason = str(snapshot.get("reason") or "GM 世界提案调整")
            bal_before = int(snapshot["balance_before"])
            ok_w, msg_w = _gm_proposal_engine_result(engine.adjust_wallet(delta, f"GM提案:{reason}"))
            if not ok_w:
                return False, f"小钱包差额调整未生效（已中止）：{msg_w}"
            wallet_applied_delta = delta
            bal_now, _allow_now = _gm_proposal_wallet_row(store)
            sign_txt = "增加" if delta > 0 else "扣减"
            result_msg = (
                f"小钱包差额调整已入账：调前余额 {bal_before} 星贝，{sign_txt} {abs(delta)} 星贝"
                f"（delta={'+' if delta > 0 else ''}{delta}），调后余额 {bal_now} 星贝（事由：{reason}）。"
            )

        elif at == "world_event_inject":
            ep = dict(snapshot["event_params"])
            now_ts = time.time()
            duration_hours = int(ep["duration_hours"])
            expires_at = now_ts + duration_hours * 3600
            event_id = make_id("wevent")
            snapshot["event_id"] = event_id
            with store._lock:
                conn = store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "INSERT INTO world_events (event_id, title, kind, location_id, narrative_md, status, choices_json, reward_rule_json, started_at, expires_at, resolved_at, resolution_note, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            event_id,
                            str(ep["title"]),
                            "flavor",
                            str(ep["location_id"]),
                            str(ep["narrative_md"]),
                            "open",
                            "{}",
                            "{}",
                            now_ts,
                            expires_at,
                            0.0,
                            "",
                            "gm_proposal",
                        ),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            store.save_gm_proposal(prop)
            exp_str = datetime.fromtimestamp(expires_at).strftime("%Y-%m-%d %H:%M:%S")
            loc_label = str(ep["location_id"] or "全镇")
            result_msg = (
                f"已投放小镇事件「{ep['title']}」（编号 {event_id}，场所 {loc_label}，持续 {duration_hours} 小时，"
                f"预计 {exp_str} 到期）。"
            )

        elif at == "boundary_cooldown_adjust":
            from core.boundary_cooldown import set_actor_cooldown, clear_actor_cooldown
            aid = str(pr.get("actor_id") or "").strip()
            if str(pr.get("action") or "set") == "set":
                ok_c, msg_c = set_actor_cooldown(store, aid, minutes=int(pr.get("minutes") or 45), reason=str(pr.get("reason") or "GM 提案冷静屏蔽"))
                if not ok_c:
                    return False, f"设置冷静屏蔽失败：{msg_c}"
            else:
                ok_c, msg_c = clear_actor_cooldown(store, aid)
            result_msg = msg_c

        store.mark_gm_proposal(pid, "applied", result_msg=result_msg)
        return True, result_msg
    except Exception as e:
        # Best-effort compensation so failed apply never leaves half-applied side effects.
        try:
            if at == "config_patch" and snapshot.get("patches_before") is not None:
                for k, old_v in snapshot["patches_before"].items():
                    _gm_save_cfg(plugin, k, old_v)
                _gm_sync_guard_config(plugin)
            elif at == "cleanup_affect_residue" and snapshot.get("snapshot_fields_before") is not None:
                snap_now = store.get_committed_snapshot()
                _gm_restore_affect_fields(snap_now, snapshot["snapshot_fields_before"])
                _gm_commit_affect_snapshot(
                    store, snap_now, run_id_prefix="gmundocl",
                    audit_payload={"undo_partial_cleanup": pid},
                )
                _gm_rebuild_projections(plugin)
            elif at == "forge_component_item":
                bridge = store.component_bridge()
                f_info = snapshot.get("forge_info") or {}
                cand_id = str(f_info.get("item_id") or "").strip()
                if not cand_id and callable(getattr(bridge, "normalize_custom_item_id", None)):
                    cand_id = str(bridge.normalize_custom_item_id(str(pr.get("item_id") or ""), str(pr.get("display_name") or "")))
                if cand_id.startswith("ihh:custom_") and bridge.get_registry().get(cand_id) is not None and callable(getattr(bridge, "remove_custom_component_item", None)):
                    bridge.remove_custom_component_item(cand_id)
            elif at == "world_allowance_config" and snapshot.get("old_allowance") is not None:
                store.world_engine().set_allowance(int(snapshot["old_allowance"]))
            elif at == "world_wallet_adjust" and wallet_applied_delta:
                # Reverse ledger compensation entry; never delete existing ledger rows.
                store.world_engine().adjust_wallet(-int(snapshot["delta"]), f"GM提案异常补偿冲正:{pid}")
            elif at == "world_event_inject" and snapshot.get("event_id"):
                with store._lock:
                    store._connect().execute(
                        "UPDATE world_events SET status='expired', resolved_at=?, resolution_note='GM提案异常撤回' WHERE event_id=?",
                        (time.time(), str(snapshot["event_id"])),
                    )
            store.save_gm_proposal(prop)
        except Exception:
            logger.warning(f"提案 {pid} 异常后的补偿回滚未完成", exc_info=True)
        return False, f"执行提案异常：{type(e).__name__}: {e}"


async def dismiss_gm_proposal(plugin: Any, proposal_id: str) -> tuple[bool, str]:
    """Dismiss a pending GM proposal. Shared by WebUI & /habitat gm dismiss."""
    store = getattr(plugin, "_store", None)
    if store is None:
        return False, "存储层尚未初始化"
    pid = str(proposal_id or "").strip()
    if not pid:
        return False, "缺少 proposal_id"
    prop = store.get_gm_proposal(pid)
    if prop is None:
        return False, f"未找到提案 {pid}"
    if prop.get("status") != "pending":
        return False, f"提案 {pid} 当前状态为 {prop.get('status')}，仅 pending 状态可忽略。"
    ok = store.mark_gm_proposal(pid, "dismissed", result_msg="管理员暂不执行")
    return (True, f"已忽略提案 {pid}") if ok else (False, f"忽略提案失败：{pid}")


async def rollback_gm_proposal(plugin: Any, proposal_id: str) -> tuple[bool, str]:
    """Rollback an applied GM proposal using its rollback_snapshot. Shared by WebUI & /habitat gm rollback."""
    store = getattr(plugin, "_store", None)
    if store is None:
        return False, "存储层尚未初始化"
    pid = str(proposal_id or "").strip()
    if not pid:
        return False, "缺少 proposal_id"
    prop = store.get_gm_proposal(pid)
    if prop is None:
        return False, f"未找到提案 {pid}"
    if prop.get("status") != "applied":
        return False, f"提案 {pid} 当前状态为 {prop.get('status')}，仅 applied（已应用）状态可回滚。"

    snap_info_root = prop.get("rollback_snapshot")
    if not isinstance(snap_info_root, dict) or not snap_info_root:
        return False, f"提案 {pid} 缺少有效的 rollback_snapshot 回滚快照，无法安全回滚"

    at = str(prop.get("action_type") or snap_info_root.get("action_type") or "")
    try:
        if at == "config_patch":
            patches_before = snap_info_root.get("patches_before")
            if not isinstance(patches_before, dict) or not patches_before:
                return False, "回滚快照中缺少 patches_before，无法恢复配置"
            for k, old_v in patches_before.items():
                _gm_save_cfg(plugin, k, old_v)
            _gm_sync_guard_config(plugin)
            result_msg = "已回滚恢复配置旧值：" + "、".join(f"`{k}`={v}" for k, v in patches_before.items())

        elif at == "forge_component_item":
            f_info = snap_info_root.get("forge_info")
            item_id = str((f_info or {}).get("item_id") or "").strip() if isinstance(f_info, dict) else ""
            if not item_id:
                return False, "回滚快照缺少 forge_info.item_id，无法安全移除自定义物品"
            bridge = store.component_bridge()
            ok_rm, msg_rm = bridge.remove_custom_component_item(item_id)
            if not ok_rm:
                return False, f"回滚移除自定义物品失败：{msg_rm}"
            result_msg = f"已回滚并移除自定义物品（{item_id}）：{msg_rm}"

        elif at == "cleanup_affect_residue":
            fields_before = snap_info_root.get("snapshot_fields_before")
            if not isinstance(fields_before, dict) or "baseline_mood" not in fields_before:
                return False, "回滚快照缺少 snapshot_fields_before，无法恢复情绪快照"
            snap = store.get_committed_snapshot()
            _gm_restore_affect_fields(snap, fields_before)
            ok_cas, reason_cas = _gm_commit_affect_snapshot(
                store, snap, run_id_prefix="gmrbcl",
                audit_payload={"rollback_cleanup_proposal": pid},
            )
            if not ok_cas:
                return False, f"回滚情绪快照 CAS 提交被拒绝（{reason_cas}）"
            _gm_rebuild_projections(plugin)
            result_msg = "已回滚清理操作，恢复提案应用前的快张力/慢心境/基线情绪/主导方向等快照字段"

        elif at == "relation_calibrate":
            rb = snap_info_root.get("relation_before")
            aid = str(snap_info_root.get("actor_id") or (prop.get("params") or {}).get("actor_id") or "").strip()
            if not isinstance(rb, dict) or not aid:
                return False, "回滚快照缺少 relation_before 或 actor_id，无法恢复关系字段"
            ok_c, bond = store.calibrate_relation(
                aid,
                pinned_min_stage=str(rb.get("pinned_min_stage") or ""),
                relationship_label=rb.get("relationship_label"),
                note=rb.get("note"),
                reset_arc=False,
            )
            if not ok_c or bond is None:
                return False, f"回滚关系校准失败：未找到人物 {aid}"
            _gm_rebuild_projections(plugin)
            result_msg = f"已尽力恢复 {aid} 的保底阶段、主观标签与印象笔记"
            if snap_info_root.get("reset_arc"):
                result_msg += "（注：原提案重置了关系弧 reset_arc，关系弧状态无法自动精确还原，请人工核对）"
            else:
                result_msg += "（注：实时四维轴与阶段活跃进度未做整行冻结，如有自然变动请人工核对）"

        elif at == "maintenance_op":
            op_name = str(snap_info_root.get("op") or (prop.get("params") or {}).get("op") or "")
            if op_name == "rebuild_projections":
                _gm_rebuild_projections(plugin)
                result_msg = "已回滚（重建衍生投影为幂等操作，已重新确认投影与当前状态一致）"
            else:
                result_msg = "已刷新类操作无需数据回滚，已再次确认状态"

        elif at == "world_allowance_config":
            if snap_info_root.get("old_allowance") is None:
                return False, "回滚快照缺少 old_allowance，无法恢复每日零花钱额度"
            old_allowance = int(snap_info_root["old_allowance"])
            ok_a, msg_a = _gm_proposal_engine_result(store.world_engine().set_allowance(old_allowance))
            if not ok_a:
                return False, f"回滚每日零花钱额度失败：{msg_a}"
            result_msg = f"已恢复每日零花钱额度为 {old_allowance} 星贝。"

        elif at == "world_wallet_adjust":
            pr_rb = prop.get("params") if isinstance(prop.get("params"), dict) else {}
            raw_delta_rb = snap_info_root.get("delta") if snap_info_root.get("delta") is not None else pr_rb.get("delta")
            delta_rb = _gm_proposal_strict_int(raw_delta_rb)
            if delta_rb is None or delta_rb == 0:
                return False, "回滚快照缺少有效 delta，无法安全冲正钱包差额"
            engine = store.world_engine()
            ok_rb_w, msg_rb_w = _gm_proposal_engine_result(engine.adjust_wallet(-delta_rb, f"GM提案回滚冲正:{pid}"))
            if not ok_rb_w:
                return (
                    False,
                    f"回滚冲正失败：当前钱包余额不足或账本调整被拒绝，无法完成 {-delta_rb:+d} 星贝的反向冲正"
                    f"（原调整 {'+' if delta_rb > 0 else ''}{delta_rb} 星贝）：{msg_rb_w}",
                )
            bal_after_rb, _allow_after_rb = _gm_proposal_wallet_row(store)
            result_msg = (
                f"已通过反向冲正账本流水回滚钱包差额：冲正金额 {-delta_rb:+d} 星贝（原调整 {'+' if delta_rb > 0 else ''}{delta_rb} 星贝），"
                f"冲正后当前余额 {bal_after_rb} 星贝，历史账本流水全部保留未删改。"
            )

        elif at == "boundary_cooldown_adjust":
            cb = snap_info_root.get("cooldowns_before")
            if not isinstance(cb, dict):
                return False, "回滚快照缺少 cooldowns_before，无法恢复冷静屏蔽名单"
            store.set_runtime_meta("boundary_cooldowns_json", json.dumps(cb, ensure_ascii=False))
            result_msg = "已回滚冷静屏蔽调整，恢复提案前的冷静屏蔽名单快照"

        elif at == "world_event_inject":
            event_id = str(snap_info_root.get("event_id") or "").strip()
            if not event_id:
                return False, "回滚快照缺少 event_id，无法撤回小镇事件"
            now_rb = time.time()
            with store._lock:
                conn = store._connect()
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "UPDATE world_events SET status='expired', resolved_at=?, resolution_note='GM提案回滚撤回' WHERE event_id=?",
                        (now_rb, event_id),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            result_msg = "已撤回该小镇事件（标记过期归档）"

        else:
            return False, f"不支持的提案动作 `{at}`，无法回滚"

        store.mark_gm_proposal(pid, "rolled_back", result_msg=result_msg)
        return True, result_msg
    except Exception as e:
        return False, f"回滚提案异常：{type(e).__name__}: {e}"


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
            ("home", self.get_home, ["GET"], "InnerHabitat 小屋五角落拓扑、摆件溯源、茶水角与定时补给"),
            ("space", self.get_space, ["GET"], "InnerHabitat 生活空间、桌面物件、日记与刻痕"),
            ("world", self.get_world, ["GET"], "InnerHabitat 外部世界、星湾小镇、钱包、菜畦与商店快照"),
            ("evaluations", self.get_evaluations, ["GET"], "InnerHabitat 双轨评估摘要、CAS审计与会话隔离"),
            ("relations", self.get_relations, ["GET"], "InnerHabitat 客观人物关系物证"),
            ("gm", self.get_gm, ["GET"], "InnerHabitat GM遥测、观察日志、Issue提案与顾问对话"),
            ("media", self.get_media, ["GET"], "InnerHabitat 安全受控图片原图预览"),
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
        phys = store.get_physiology(now=now)
        weather_snap = store.get_effective_weather(self.plugin._config, now=now)
        # If Open-Meteo cache is stale (> 15 min) or city config changed, trigger background refresh
        w_mode = str(cfg_get(self.plugin._config, "weather_mode", "auto") or "auto")
        w_city = str(cfg_get(self.plugin._config, "weather_city", "") or "").strip()
        w_lat = float(cfg_get(self.plugin._config, "weather_lat", 0.0) or 0.0)
        w_lon = float(cfg_get(self.plugin._config, "weather_lon", 0.0) or 0.0)
        if w_mode != "pure_sim" and (w_city or w_lat != 0.0 or w_lon != 0.0):
            last_w_ts = float(store.get_runtime_meta("last_open_meteo_ts", "0") or 0.0)
            last_q_city = store.get_runtime_meta("last_weather_query_city", "")
            sync_fn = getattr(self.plugin, "_sync_weather_if_needed", None)
            track_fn = getattr(self.plugin, "_track_task", None)
            if callable(sync_fn) and callable(track_fn) and (last_q_city != w_city or (now - last_w_ts) >= 900.0):
                track_fn(sync_fn(force=(last_q_city != w_city)))
        refresher = getattr(self.plugin, "_refresh_extractor_health", None)
        if callable(refresher) and (
            self.plugin._extractor_health is None or not self.plugin._extractor_health.available
        ):
            refresher(force=True)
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
        # Build lightweight recent 24h affect series for SVG chart rendering
        tele_24h = collect_telemetry_snapshot(store, self.plugin._config, now=now)
        audit_series = []
        with store._lock:
            conn = store._connect()
            arows = conn.execute(
                "SELECT turn_seq, ts, payload_json FROM affect_audit WHERE accepted=1 ORDER BY id DESC LIMIT 18"
            ).fetchall()
        for ar in reversed(arows):
            try:
                pl = json.loads(ar["payload_json"] or "{}")
            except Exception:
                pl = {}
            cs = pl.get("salient_concerns") or []
            pos_c = sum(1 for x in cs if isinstance(x, dict) and x.get("direction") in {"approach", "care"})
            neg_c = sum(1 for x in cs if isinstance(x, dict) and x.get("direction") in {"guard", "withdraw", "irritated"})
            audit_series.append({"seq": int(ar["turn_seq"]), "pos": pos_c, "neg": neg_c})

        h_now = datetime.fromtimestamp(now).hour + datetime.fromtimestamp(now).minute / 60.0
        sr_h = float(weather_snap.sunrise_hour or 6.5)
        ss_h = float(weather_snap.sunset_hour or 17.5)
        if abs(h_now - sr_h) <= 1.2 or (5.0 <= h_now < 7.2):
            tod_node = "dawn"
        elif sr_h < h_now < (ss_h - 1.0):
            tod_node = "day"
        elif abs(h_now - ss_h) <= 1.2:
            tod_node = "dusk"
        else:
            tod_node = "night"

        last_pat = float(store.get_runtime_meta("webui_pat_last_at", "0") or 0.0)
        pat_cd_sec = 60.0
        pat_until = last_pat + pat_cd_sec
        pat_rem = max(0, int(pat_until - now))
        pat_total = int(store.get_runtime_meta("webui_pat_count", "0") or 0)

        return {
            "version": getattr(self.plugin, "_version", "0.28.3-alpha"),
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
                "biorhythm_enabled": cfg_bool(self.plugin._config, "biorhythm_enabled", True),
                "sleep_behavior_mode": str(cfg_get(self.plugin._config, "sleep_behavior_mode", "adaptive") or "adaptive"),
                "home_space_enabled": cfg_bool(self.plugin._config, "home_space_enabled", True),
                "wardrobe_image_sync": cfg_bool(self.plugin._config, "wardrobe_image_sync", True),
                "visual_interaction_enabled": cfg_bool(self.plugin._config, "visual_interaction_enabled", True),
                "supply_scheduler_enabled": cfg_bool(self.plugin._config, "supply_scheduler_enabled", True),
                "game_use_light_model": cfg_bool(self.plugin._config, "game_use_light_model", True),
                "presence_monitor_enabled": cfg_bool(self.plugin._config, "presence_monitor_enabled", True),
                "napcat_offline_block_outbound": cfg_bool(self.plugin._config, "napcat_offline_block_outbound", True),
                "gm_patrol_enabled": cfg_bool(self.plugin._config, "gm_patrol_enabled", True),
                "extraction_mode": str(cfg_get(self.plugin._config, "extraction_mode", "significant_only")),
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
            "weather": weather_snap.to_dict(),
            "tod_node": tod_node,
            "head_pat": {
                "cooldown_sec": int(pat_cd_sec),
                "cooldown_until": pat_until if pat_rem > 0 else 0.0,
                "cooldown_remaining_sec": pat_rem,
                "total_count": pat_total,
            },
            "charts": {
                "affect_series": audit_series,
                "direction_counts_24h": tele_24h.get("affect_24h", {}).get("direction_counts") or {},
                "inject_24h": tele_24h.get("inject") or {},
            },
            "quiet_sessions": self._build_quiet_summary(now),
            "session_blacklist": normalize_blacklist_entries(cfg_get(self.plugin._config, "session_blacklist", [])),
            "physiology": {
                **phys.to_json_dict(now=now),
                "cues": phys.to_descriptive_cues(now),
            },
            "presence": self._build_presence_summary(now),
            "glance_md": glance_txt,
        }

    def _build_presence_summary(self, now: float) -> dict[str, Any]:
        cont = getattr(self.plugin, "_continuity", None)
        store = self.plugin._store
        ps_dict = (
            cont.protocol_snap.to_dict()
            if cont is not None
            else {"status": "unknown", "adapter_found": False, "ws_connected": False, "qq_online": None, "detail": ""}
        )
        uptime_sec = max(0.0, now - cont.boot_ts) if cont is not None else 0.0
        min_turns = int(cfg_get(self.plugin._config, "blackout_surface_min_turns", 3) or 3)
        active_resumes = [w.to_dict() for w in store.get_active_surface_windows(now=now, min_turns=min_turns)]
        history = [w.to_dict() for w in store.list_blackout_windows(limit=15)]
        return {
            "protocol": ps_dict,
            "uptime_zh": format_duration_zh(uptime_sec),
            "active_resumes": active_resumes,
            "history": history,
        }

    def _build_circadian_summary(self, now: float) -> dict[str, Any]:
        auto = getattr(self.plugin, "_autonomous", None)
        if auto is None or not callable(getattr(auto, "current_circadian", None)):
            return {
                "phase": "awake_active",
                "bio_phase": "morning_clear",
                "description": "未初始化",
                "dream_due_tonight": False,
                "sleep_pressure": 0.0,
                "biorhythm": {},
            }
        c = auto.current_circadian(now=now)
        bio = getattr(c, "biorhythm", None)
        return {
            "phase": c.phase,
            "bio_phase": getattr(c, "bio_phase", c.phase),
            "description": c.description,
            "nocturnal_curfew_active": c.nocturnal_curfew_active,
            "sleep_pressure": c.sleep_pressure,
            "allow_social_autonomous": c.allow_social_autonomous,
            "dream_due_tonight": c.dream_due_tonight,
            "last_dream_date": self.plugin._store.get_runtime_meta("last_dream_date", ""),
            "biorhythm": bio.to_dict() if bio is not None else {},
        }

    def _build_quiet_summary(self, now: float) -> list[dict[str, Any]]:
        qr = getattr(self.plugin, "_quiet_resolver", None)
        if qr is None:
            return []
        admin_umo = str(cfg_get(self.plugin._config, "admin_umo", "") or "").strip()
        recent = self.plugin._store.get_recent_active_sessions(limit=8)
        umos = ([admin_umo] if admin_umo else []) + [
            str(r["umo"]) for r in recent if str(r.get("umo") or "") != admin_umo
        ]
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
                    "blacklisted": is_session_blacklisted(self.plugin._config, umo=u),
                    "matched_schemes": qs.matched_schemes,
                    "next_open": qs.next_open_str,
                    "reason": qs.reason,
                }
            )
        return out

    def build_space_payload(
        self,
        *,
        item_page: int = 1,
        item_size: int = 6,
        diary_page: int = 1,
        diary_size: int = 3,
        dream_page: int = 1,
        dream_size: int = 3,
        scar_page: int = 1,
        scar_size: int = 8,
        timeline_month: str = "",
        timeline_kind: str = "all",
        timeline_page: int = 1,
        timeline_size: int = 15,
    ) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        gm = self.plugin._space_gm
        now = time.time()

        active_raw = store.get_active_items()
        all_items = [
            {
                **it.to_json_dict(),
                "age": _age_label(it.received_at, now),
                "seen_count": it.seen_count,
                "is_liquid": _is_liquid_text(it.display_name),
            }
            for it in active_raw
            if it.location not in {"pantry", "ingredient_box"}
        ]
        items, items_total, item_p, item_pages = _paginate_list(all_items, page=item_page, page_size=item_size)

        unconsumed = [
            {
                **ev,
                "age": _age_label(float(ev["ts"]), now),
            }
            for ev in store.get_unconsumed_events(limit=30)
        ]
        thoughts = []
        for th in store.get_thought_pool(limit=30, now=now):
            ttl_at = th.get("ttl_at")
            ttl_rem_h = max(0, int((float(ttl_at) - now) // 3600)) if ttl_at else None
            thoughts.append(
                {
                    **th,
                    "age": _age_label(float(th["updated_at"]), now),
                    "ttl_label": (f"剩{ttl_rem_h}h" if ttl_rem_h is not None else "长期"),
                }
            )

        # Timeline months + paginated slice
        dt_now = datetime.fromtimestamp(now)
        avail_months = (
            [p.stem for p in sorted(gm.timeline_dir.glob("*.jsonl"), key=lambda x: x.stem, reverse=True)]
            if gm.timeline_dir.is_dir()
            else []
        )
        cur_month = timeline_month if (timeline_month and timeline_month in avail_months) else (
            avail_months[0] if avail_months else f"{dt_now:%Y-%m}"
        )
        tl_file = gm.timeline_dir / f"{cur_month}.jsonl"
        kind_filter = (
            (lambda row: str(row.get("kind") or "") == timeline_kind)
            if timeline_kind and timeline_kind != "all"
            else None
        )
        timeline, tl_total, tl_pages = _read_jsonl_paginated(
            tl_file, page=timeline_page, page_size=timeline_size, filter_fn=kind_filter
        )
        tl_cur_page = max(1, min(tl_pages, int(timeline_page)))
        for row in timeline:
            if "ts" in row:
                row["time_str"] = datetime.fromtimestamp(float(row["ts"])).strftime("%m-%d %H:%M:%S")

        # Diaries paginated
        diary_files = (
            sorted(gm.diary_dir.glob("*.md"), key=lambda x: x.name, reverse=True)
            if gm.diary_dir.is_dir()
            else []
        )
        diary_slice, diaries_total, diary_p, diary_pages = _paginate_list(
            diary_files, page=diary_page, page_size=diary_size
        )
        diaries = []
        for p in diary_slice:
            try:
                diaries.append({"name": p.name, "content": p.read_text(encoding="utf-8")[:4000]})
            except OSError:
                pass

        # Scars paginated
        scars, scars_total, scar_pages = _read_jsonl_paginated(
            gm.scars_file, page=scar_page, page_size=scar_size
        )
        scar_p = max(1, min(scar_pages, int(scar_page)))

        # Dreams paginated
        dream_dir = gm.life_dir / "做梦"
        dream_files = (
            sorted(dream_dir.glob("*.md"), key=lambda x: x.name, reverse=True)
            if dream_dir.is_dir()
            else []
        )
        dream_slice, dreams_total, dream_p, dream_pages = _paginate_list(
            dream_files, page=dream_page, page_size=dream_size
        )
        dreams = []
        for p in dream_slice:
            try:
                dreams.append({"name": p.name, "content": p.read_text(encoding="utf-8")[:4000]})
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
            "timeline_month": cur_month,
            "timeline_months": avail_months,
            "diaries": diaries,
            "dreams": dreams,
            "scars": scars,
            "skills": skills_list,
            "desk_md": desk_md,
            "pagination": {
                "items": {"page": item_p, "pages": item_pages, "total": items_total},
                "diaries": {"page": diary_p, "pages": diary_pages, "total": diaries_total},
                "dreams": {"page": dream_p, "pages": dream_pages, "total": dreams_total},
                "scars": {"page": scar_p, "pages": scar_pages, "total": scars_total},
                "timeline": {"page": tl_cur_page, "pages": tl_pages, "total": tl_total},
            },
        }

    def build_evaluations_payload(
        self,
        *,
        digest_page: int = 1,
        digest_size: int = 8,
        digest_mode: str = "all",
        audit_page: int = 1,
        audit_size: int = 12,
        peer_page: int = 1,
        peer_size: int = 10,
    ) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        gm = self.plugin._space_gm

        mode_filter = (
            (lambda row: str(row.get("evidence_mode") or "") == digest_mode)
            if digest_mode and digest_mode != "all"
            else None
        )
        digests, digests_total, digest_pages = _read_jsonl_paginated(
            gm.judge_digest_file,
            page=digest_page,
            page_size=digest_size,
            filter_fn=mode_filter,
        )
        d_cur_page = max(1, min(digest_pages, int(digest_page)))
        for d in digests:
            if "ts" in d:
                d["time_str"] = datetime.fromtimestamp(float(d["ts"])).strftime("%m-%d %H:%M:%S")

        with store._lock:
            conn = store._connect()
            audits_total = int(conn.execute("SELECT COUNT(*) FROM affect_audit").fetchone()[0])
            a_ps = max(1, min(100, int(audit_size)))
            audit_pages = max(1, (audits_total + a_ps - 1) // a_ps)
            a_cur_page = max(1, min(audit_pages, int(audit_page)))
            a_offset = (a_cur_page - 1) * a_ps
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
                    "SELECT id, ts, umo, turn_seq, accepted, reject_reason, evidence_mode "
                    "FROM affect_audit ORDER BY id DESC LIMIT ? OFFSET ?",
                    (a_ps, a_offset),
                ).fetchall()
            ]

            peers_total = int(conn.execute("SELECT COUNT(*) FROM session_peer_context").fetchone()[0])
            p_ps = max(1, min(100, int(peer_size)))
            peer_pages = max(1, (peers_total + p_ps - 1) // p_ps)
            p_cur_page = max(1, min(peer_pages, int(peer_page)))
            p_offset = (p_cur_page - 1) * p_ps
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
                    "SELECT * FROM session_peer_context ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                    (p_ps, p_offset),
                ).fetchall()
            ]

        return {
            "digests": digests,
            "audits": audit_rows,
            "peer_contexts": peer_rows,
            "stats": store.get_evidence_mode_stats(),
            "pagination": {
                "digests": {"page": d_cur_page, "pages": digest_pages, "total": digests_total},
                "audits": {"page": a_cur_page, "pages": audit_pages, "total": audits_total},
                "peers": {"page": p_cur_page, "pages": peer_pages, "total": peers_total},
            },
        }

    def build_relations_payload(
        self,
        *,
        query: str = "",
        page: int = 1,
        page_size: int = 12,
    ) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        rels = store.get_all_relations()
        q = query.strip().lower()
        all_items = []
        for aid, info in rels.items():
            last_ms = float(info.get("上次") or 0)
            last_str = (
                datetime.fromtimestamp(last_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
                if last_ms > 0
                else "—"
            )
            disp = str(info.get("称呼", aid))
            stage = str(info.get("阶段", "初见"))
            aliases = list(info.get("别名") or [])
            lbl = str(info.get("主观标签") or "")
            note = str(info.get("印象笔记") or "")
            if q and not (
                q in aid.lower()
                or q in disp.lower()
                or q in stage.lower()
                or q in lbl.lower()
                or q in note.lower()
                or any(q in str(a).lower() for a in aliases)
            ):
                continue
            all_items.append(
                {
                    "actor_id": aid,
                    "display_name": disp,
                    "stage": stage,
                    "peak_stage": str(info.get("峰值阶段") or stage),
                    "pinned_min_stage": str(info.get("保底阶段") or ""),
                    "relationship_label": lbl,
                    "bond_arc": str(info.get("关系弧") or "steady"),
                    "arc_reason": str(info.get("关系弧说明") or ""),
                    "axes": info.get("关系轴") or {"familiarity": 0.1, "warmth": 0.1, "trust": 0.1, "playfulness": 0.1},
                    "note": note,
                    "interact_count": info.get("交互", 0),
                    "feed_count": info.get("投喂", 0),
                    "judged_count": info.get("判过", 0),
                    "affection_evidence": info.get("好感", 0),
                    "aliases": aliases,
                    "last_seen_str": last_str,
                    "_sort_ts": last_ms,
                }
            )
        all_items.sort(key=lambda x: -float(x.get("_sort_ts", 0)))
        for it in all_items:
            it.pop("_sort_ts", None)
        sliced, total, cur_page, total_pages = _paginate_list(all_items, page=page, page_size=page_size)
        return {
            "relations": sliced,
            "pagination": {"page": cur_page, "pages": total_pages, "total": total},
        }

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
            if key == "biorhythm_enabled":
                self.plugin._save_cfg_flag("biorhythm_enabled", val)
                return True, f"已将仿生物钟与行为调制切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "home_space_enabled":
                self.plugin._save_cfg_flag("home_space_enabled", val)
                return True, f"已将家感小屋模式切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "visual_interaction_enabled":
                self.plugin._save_cfg_flag("visual_interaction_enabled", val)
                return True, f"已将图片/表情包互动识别切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "supply_scheduler_enabled":
                self.plugin._save_cfg_flag("supply_scheduler_enabled", val)
                return True, f"已将定时空间补给切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "wardrobe_image_sync":
                self.plugin._save_cfg_flag("wardrobe_image_sync", val)
                return True, f"已将衣柜×生图联动切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "game_use_light_model":
                self.plugin._save_cfg_flag("game_use_light_model", val)
                return True, f"已将游戏轻量模型路由切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "presence_monitor_enabled":
                self.plugin._save_cfg_flag("presence_monitor_enabled", val)
                return True, f"已将掉线与休眠监测切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "napcat_offline_block_outbound":
                self.plugin._save_cfg_flag("napcat_offline_block_outbound", val)
                return True, f"已将断线拦截自主外发切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            if key == "gm_patrol_enabled":
                self.plugin._save_cfg_flag("gm_patrol_enabled", val)
                return True, f"已将每日 GM 自动巡检切换为 {'ON' if val else 'OFF'}", {"key": key, "value": val}
            return False, f"不支持的开关项：{key}", {}

        if action == "wardrobe_change":
            qid = str(payload.get("outfit_id") or payload.get("outfit_name") or "").strip()
            ok, msg, _ = self.plugin._store.change_wardrobe_outfit(qid)
            return ok, msg, {}

        if action == "wardrobe_auto_toggle":
            w = self.plugin._store.get_wardrobe_state()
            w.auto_switch_by_rhythm = bool(payload.get("value", not w.auto_switch_by_rhythm))
            self.plugin._store.save_wardrobe_state(w)
            return True, f"随节律自动换装已设为 {'开启' if w.auto_switch_by_rhythm else '关闭'}", {"auto": w.auto_switch_by_rhythm}

        if action == "wardrobe_add":
            name = _sanitize_untrusted(str(payload.get("name") or ""), 20)
            prompt_en = _sanitize_untrusted(str(payload.get("outfit_prompt") or ""), 240)
            desc = _sanitize_untrusted(str(payload.get("description_zh") or name), 80)
            preset = str(payload.get("image_gen_preset") or "自拍").strip() or "自拍"
            refs_raw = str(payload.get("reference_images") or "").strip()
            refs = [x.strip() for x in refs_raw.split(",") if x.strip()] if refs_raw else []
            if not name or not prompt_en:
                return False, "请填写穿搭中文名和英文服饰描述。", {}
            outfit = OutfitPreset(
                outfit_id=make_id("outfit"),
                name=name,
                description_zh=desc,
                outfit_prompt=prompt_en,
                image_gen_preset=preset,
                reference_images=refs,
                unlocked=True,
                provenance="WebUI 自定义衣柜",
                created_at=time.time(),
            )
            self.plugin._store.add_wardrobe_outfit(outfit)
            return True, f"已在衣柜新增穿搭「{name}」。", outfit.to_dict()

        if action == "wardrobe_delete":
            oid = str(payload.get("outfit_id") or "").strip()
            ok = self.plugin._store.remove_wardrobe_outfit(oid)
            return ok, "已删除自定义穿搭。" if ok else "基础默认常服不可删除或未找到该穿搭。", {}

        if action == "wardrobe_sync":
            w = self.plugin._store.get_wardrobe_state()
            ok, msg = await WardrobeEngine.sync_to_image_generation_async(self.plugin.context, w)
            return ok, msg, {}

        if action == "wardrobe_photo":
            tools = getattr(self.plugin, "_tools_svc", None)
            if tools is None:
                return False, "工具服务未初始化", {}
            ok, msg, paths = await tools.take_home_photo(
                context=self.plugin.context,
                extra_prompt=str(payload.get("extra_prompt") or ""),
                preset=str(payload.get("preset") or ""),
                outfit_name=str(payload.get("outfit_name") or ""),
                caller_type="system",
            )
            return ok, msg, {"paths": paths}

        if action == "wardrobe_photo_delete":
            key = str(payload.get("path") or payload.get("index") or "").strip()
            ok = self.plugin._store.delete_wardrobe_photo(key)
            return ok, "已从留影相册移除。" if ok else "未找到该留影记录。", {}

        if action == "move_corner":
            corner = str(payload.get("corner") or "windowsill").strip().lower()
            activity = _sanitize_untrusted(str(payload.get("activity") or ""), 50)
            if corner not in HOME_CORNERS:
                return False, f"未知角落：{corner}", {}
            now_ts = time.time()
            cur = self.plugin._store.advance_home_state(now=now_ts, config=self.plugin._config)
            nxt = HomeSpaceEngine.move_corner(cur, corner, activity=activity, now=now_ts)
            self.plugin._store.save_home_state(nxt)
            self.plugin._space_gm.rebuild_projections(now=now_ts)
            return True, f"星澜走到了{HOME_CORNERS[corner]['name']}（{nxt.activity}）", nxt.to_dict()

        if action == "webui_head_pat":
            now_ts = time.time()
            cd_sec = float(payload.get("cooldown_sec") or 60.0)
            cd_sec = max(5.0, min(300.0, cd_sec))
            last_pat = float(self.plugin._store.get_runtime_meta("webui_pat_last_at", "0") or 0.0)
            rem = int((last_pat + cd_sec) - now_ts)
            if last_pat > 0 and rem > 0:
                return (
                    False,
                    f"刚揉过脑袋还没散呢，等 {rem} 秒再摸嘛～",
                    {"cooldown_remaining_sec": rem, "cooldown_until": last_pat + cd_sec},
                )
            admin_qq = str(cfg_get(self.plugin._config, "admin_qq", "") or "").strip() or "webui_admin"
            admin_umo = str(cfg_get(self.plugin._config, "admin_umo", "") or "").strip() or "webui:admin"
            eid = make_id("pat")
            ev = SpaceEvent(
                event_id=eid,
                ts=now_ts,
                kind="act",
                actor_id=admin_qq,
                actor_name="主人（维C）",
                source_umo=admin_umo,
                trust_tier="admin",
                item_key="webui_head_pat",
                display_name="摸摸头",
                payload={"raw_text": "[箱庭摸头互动]", "channel": "webui"},
                idempotency_key=f"webpat:{eid}",
            )
            self.plugin._space_gm.record_external_event(
                ev,
                physiology_delta={
                    "touch_trace": "刚才主人（维C）透过海畔小屋轻轻摸了摸你的头，暖暖的",
                    "touch_ttl_sec": 900.0,
                },
            )
            cnt = int(self.plugin._store.get_runtime_meta("webui_pat_count", "0") or 0) + 1
            self.plugin._store.set_runtime_meta("webui_pat_last_at", str(now_ts))
            self.plugin._store.set_runtime_meta("webui_pat_count", str(cnt))
            lines = [
                "唔喵……突然被摸头啦！呆毛都要翘起来咯～",
                "嘿嘿，掌心好暖呀……再轻轻揉两下也是可以的。",
                "（开心得尾巴一晃一晃）被偏爱的感觉真好呀！",
            ]
            reply_line = lines[(cnt - 1) % len(lines)]
            return (
                True,
                reply_line,
                {
                    "event_id": eid,
                    "cooldown_sec": int(cd_sec),
                    "cooldown_until": now_ts + cd_sec,
                    "total_count": cnt,
                    "reply_line": reply_line,
                },
            )

        if action == "tidy_home":
            ok, msg = self.plugin._space_gm.consume_item_via_actor(action="tidy")
            return ok, msg, {}

        if action == "place_item":
            eid = str(payload.get("event_id") or "").strip()
            surface = str(payload.get("surface") or "shelf").strip().lower()
            ok, msg = self.plugin._space_gm.consume_item_via_actor(
                action="place", target_event_id=eid, target_surface=surface
            )
            return ok, msg, {}

        if action == "store_pantry":
            eid = str(payload.get("event_id") or "").strip()
            ok, msg = self.plugin._space_gm.consume_item_via_actor(
                action="store_pantry", target_event_id=eid
            )
            return ok, msg, {}

        if action == "consume_portion":
            eid = str(payload.get("event_id") or "").strip()
            act = str(payload.get("consume_action") or "drink").strip()
            portions = max(1, int(payload.get("portions") or 1))
            ok, msg = self.plugin._space_gm.consume_item_via_actor(
                action=act, target_event_id=eid, portions=portions, note="WebUI 饮用/享用一份"
            )
            return ok, msg, {}

        if action == "supply_preset":
            presets = preset_supply_rules()
            for r in presets:
                self.plugin._store.create_supply_rule(r)
            return True, f"已导入 {len(presets)} 条推荐补给规则。", {"count": len(presets)}

        if action == "supply_add":
            title = _sanitize_untrusted(str(payload.get("title") or payload.get("display_name") or "定时补给"), 30)
            trigger_type = str(payload.get("trigger_type") or "daily_time").strip()
            if trigger_type not in {"daily_time", "interval_hours", "low_vital_fallback"}:
                return False, f"不支持的触发类型：{trigger_type}", {}
            trigger_val = str(payload.get("trigger_value") or "09:00").strip()
            kind = str(payload.get("kind") or "feed").strip()
            if kind not in {"feed", "mail", "act"}:
                kind = "feed"
            display_name = _sanitize_untrusted(str(payload.get("display_name") or "温水"), 24)
            servings = max(1, min(30, int(payload.get("servings") or 1)))
            storable = bool(payload.get("storable", servings > 1))
            location = str(payload.get("location") or ("pantry" if storable else "desk"))
            if location == "ingredient_box":
                storable = True
                kind = "feed"
            max_stock = max(1, min(30, int(payload.get("max_stock") or max(4, servings))))
            rule = SupplyRule(
                rule_id=make_id("sup"),
                title=title,
                trigger_type=trigger_type,
                trigger_value=trigger_val,
                kind=kind,
                item_key=make_id("key")[:16],
                display_name=display_name,
                servings=servings,
                storable=storable,
                location=location if location in {"desk", "pantry", "ingredient_box"} else "desk",
                max_stock=max_stock,
                sender_name=_sanitize_untrusted(str(payload.get("sender_name") or "空间小补给"), 20),
                note=_sanitize_untrusted(str(payload.get("note") or ""), 60),
                enabled=True,
                created_at=time.time(),
            )
            self.plugin._store.create_supply_rule(rule)
            return True, f"已新增定时补给规则「{rule.title}」。", rule.to_dict()

        if action == "supply_toggle":
            rid = str(payload.get("rule_id") or "").strip()
            r = self.plugin._store.get_supply_rule(rid)
            if r is None:
                return False, f"未找到补给规则 {rid}", {}
            self.plugin._store.set_supply_rule_enabled(rid, not r.enabled)
            return True, f"规则「{r.title}」已{'启用' if not r.enabled else '暂停'}", {"enabled": not r.enabled}

        if action == "supply_delete":
            rid = str(payload.get("rule_id") or "").strip()
            ok = self.plugin._store.delete_supply_rule(rid)
            return ok, f"已删除补给规则 {rid}" if ok else f"未找到规则 {rid}", {}

        if action == "supply_run":
            rid = str(payload.get("rule_id") or "").strip()
            sched = SupplyScheduler(self.plugin._store, self.plugin._space_gm)
            if not rid:
                msgs = sched.tick()
                return True, ("执行巡检完成：" + "；".join(msgs)) if msgs else "当前无到期或触发的规则。", {}
            r = self.plugin._store.get_supply_rule(rid)
            if r is None:
                return False, f"未找到规则 {rid}", {}
            ok, msg = sched.fire_rule(r, force=True)
            return ok, msg, {}

        if action == "set_sleep_mode":
            mode = str(payload.get("mode") or "adaptive").strip().lower()
            if mode not in {"adaptive", "soft_only", "deep_rest_gate"}:
                return False, f"不支持的睡眠响应模式：{mode}", {}
            self.plugin._save_cfg_flag("sleep_behavior_mode", mode)
            return True, f"已将睡眠期响应模式设为 {mode}", {"mode": mode}

        if action == "rebuild_projections":
            res = self.plugin._space_gm.rebuild_projections()
            return True, "已从 SQLite SSOT 幂等重建全部衍生投影。", res

        if action == "wake_once":
            if self.plugin._autonomous is None:
                return False, "自主控制器未初始化", {}
            ok, msg = await self.plugin._autonomous.wake_once(reason="webui_manual_wake", force=True)
            return ok, msg, {}

        if action == "run_dream":
            guarded = getattr(self.plugin, "run_manual_dream_guarded", None)
            if callable(guarded):
                ok, msg, detail = await guarded()
            else:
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
            category = str(payload.get("category") or "auto")
            temp_in = str(payload.get("temp") or "auto")
            try:
                servings_in = int(payload.get("servings") or 0)
            except (TypeError, ValueError):
                servings_in = 0
            storable_override = payload.get("storable") if "storable" in payload else None
            inferred = _infer_feed_specs(
                name,
                category=category,
                temp=temp_in,
                servings=servings_in,
                storable_override=storable_override,
            )
            pref_loc = str(payload.get("container") or "").strip() or inferred["location"]
            extra_props: dict[str, Any] = {
                "temp": inferred["temp"],
                "storable": inferred["storable"],
            }
            if "tags" in inferred:
                extra_props["tags"] = inferred["tags"]
                extra_props["category"] = "ingredient"
            elif category in {"decor", "food", "drink", "ingredient", "keepsake"}:
                extra_props["category"] = category

            spec = resolve_incoming_item(
                name,
                catalog=self.plugin._store.list_item_catalog(),
                act_kind=inferred["kind"],
                preferred_container=pref_loc,
                servings=inferred["servings"],
                physical_props=extra_props,
            )
            if spec.rejected:
                return False, spec.reject_reason, {}

            admin_qq = str(cfg_get(self.plugin._config, "admin_qq", "") or "").strip() or "webui_admin"
            admin_umo = str(cfg_get(self.plugin._config, "admin_umo", "") or "").strip() or "webui:admin"
            admin_label = "主人（维C）"
            ok_d, real_eid, msg_d, meta_d = StorageEngine.deposit_resolved_item(
                self.plugin._store,
                spec=spec,
                actor_id=admin_qq,
                actor_name=admin_label,
                source_umo=admin_umo,
                trust_tier="admin",
                raw_text=f"[WebUI投喂] {name}×{inferred['servings']}",
                servings=inferred["servings"],
                space_gm=self.plugin._space_gm,
            )
            if ok_d and callable(getattr(self.plugin, "_ensure_item_catalog_profile", None)):
                bg_fn = getattr(self.plugin, "_track_task", None)
                if callable(bg_fn):
                    bg_fn(self.plugin._ensure_item_catalog_profile(name, act_kind=inferred["kind"], physical_props=spec.physical_props))
            return ok_d, msg_d, {"event_id": real_eid, "spec": inferred, **meta_d}

        if action == "craft_execute":
            tools = getattr(self.plugin, "_tools_svc", None)
            if tools is None:
                return False, "工具服务未初始化", {}
            ok, msg, detail = await tools.craft_and_optionally_render(
                recipe_id=str(payload.get("recipe_id") or "auto"),
                render_image=bool(payload.get("render_image", False)),
                share_in_reply=False,
                context=self.plugin.context,
                caller_type="system",
            )
            return ok, msg, detail

        if action == "craft_render_item":
            eid = str(payload.get("event_id") or "").strip()
            item_name = str(payload.get("item_name") or "手作品").strip()
            tools = getattr(self.plugin, "_tools_svc", None)
            if tools is None or not eid:
                return False, "缺少 event_id 或工具未就绪", {}
            ok, msg, img_p = await tools.render_craft_preview(
                context=self.plugin.context,
                prompt_en=str(payload.get("prompt_en") or ""),
                item_name=item_name,
                caller_type="system",
            )
            if ok and img_p:
                self.plugin._store.attach_craft_image(eid, img_p)
            return ok, msg, {"path": img_p}

        if action == "craft_recipe_add":
            name = _sanitize_untrusted(str(payload.get("name") or ""), 24)
            out_name = _sanitize_untrusted(str(payload.get("output_item_name") or name), 24)
            req_raw = str(payload.get("required_tags") or "").strip()
            req_tags: dict[str, int] = {}
            for part in req_raw.replace("，", ",").split(","):
                part = part.strip()
                if not part:
                    continue
                if ":" in part:
                    k, v = part.split(":", 1)
                    req_tags[k.strip().lower()] = max(1, int(v.strip() or 1))
                elif "*" in part:
                    k, v = part.split("*", 1)
                    req_tags[k.strip().lower()] = max(1, int(v.strip() or 1))
                else:
                    req_tags[part.lower()] = 1
            if not name or not req_tags:
                return False, "请填写配方名称与所需原料标签（如 tea:1, dairy:1）。", {}
            ckind = str(payload.get("craft_kind") or "food").strip()
            storable = ckind in {"decor", "outfit"} or bool(payload.get("output_storable", False))
            loc = str(payload.get("output_location") or ("windowsill" if ckind == "decor" else ("pantry" if storable else "desk")))
            rec = CraftRecipe(
                recipe_id=make_id("rec"),
                name=name,
                description_zh=_sanitize_untrusted(str(payload.get("description_zh") or name), 80),
                craft_kind=ckind if ckind in {"food", "drink", "decor", "outfit"} else "food",
                required_tags=req_tags,
                output_item_name=out_name,
                output_servings=max(1, min(30, int(payload.get("output_servings") or 2))),
                output_storable=storable,
                output_location=loc,
                image_prompt_en=_sanitize_untrusted(str(payload.get("image_prompt_en") or ""), 240),
                is_custom=True,
            )
            self.plugin._store.upsert_craft_recipe(rec)
            return True, f"已添加自定义合成配方「{rec.name}」。", rec.to_dict()

        if action == "craft_recipe_delete":
            rid = str(payload.get("recipe_id") or "").strip()
            ok = self.plugin._store.delete_craft_recipe(rid)
            return ok, "已删除自定义配方。" if ok else "内置基础配方不可删除或未找到。", {}

        if action == "craft_slots":
            tools = getattr(self.plugin, "_tools_svc", None)
            if tools is None:
                return False, "工具服务未初始化", {}
            slot_ids = [str(x).strip() for x in (payload.get("slot_event_ids") or []) if str(x).strip()]
            ok, msg, data = tools.craft_from_slots(slot_event_ids=slot_ids)
            return ok, msg, data

        if action == "game_play":
            tools = getattr(self.plugin, "_tools_svc", None)
            if tools is None:
                return False, "工具服务未初始化", {}
            act = str(payload.get("game_action") or "start_or_move").strip()
            gt = str(payload.get("game_type") or "gomoku").strip()
            mv = str(payload.get("move") or "").strip()
            mode = str(payload.get("mode") or "").strip()
            diff = str(
                payload.get("difficulty")
                or cfg_get(self.plugin._config, "game_default_gomoku_difficulty", "hard")
                or "hard"
            ).strip()
            bj_mode = str(payload.get("bj_mode") or "").strip()
            umo = str(payload.get("umo") or "webui:game_corner").strip()
            ok, msg, img_p = tools.play_board_game(
                action=act,
                game_type=gt,
                move=mv,
                mode=mode,
                difficulty=diff,
                bj_mode=bj_mode,
                umo=umo,
                actor_id=str(payload.get("actor_id") or "webui_player"),
                actor_name=str(payload.get("actor_name") or "控制台玩家"),
            )
            return ok, msg, {"image_path": img_p}

        if action == "set_game_model":
            # Strictly independent from extractor_provider_id / functional_provider_id!
            pid = str(payload.get("game_provider_id") or "").strip()
            use_light = bool(payload.get("game_use_light_model", True))
            diff = str(payload.get("game_default_gomoku_difficulty") or "").strip().lower()
            saver = getattr(self.plugin, "_save_cfg_value", None)
            if callable(saver):
                saver("game_provider_id", pid)
                saver("game_use_light_model", use_light)
                if diff in {"normal", "hard", "master"}:
                    saver("game_default_gomoku_difficulty", diff)
            else:
                self.plugin._config["game_provider_id"] = pid
                self.plugin._config["game_use_light_model"] = use_light
            gh = (
                self.plugin._refresh_game_provider()
                if callable(getattr(self.plugin, "_refresh_game_provider", None))
                else resolve_game_provider(getattr(self.plugin, "context", None), self.plugin._config)
            )
            return (
                True,
                f"已更新游戏专用模型配置：{gh.provider_id or '(按本地规则降级)'}（{gh.source}），评估模型未受影响。",
                {"provider_id": gh.provider_id, "source": gh.source, "available": gh.available},
            )

        if action == "game_delete":
            skey = str(payload.get("session_key") or "").strip()
            ok = self.plugin._store.delete_game_session(skey)
            return ok, "已清理该局棋牌存档。" if ok else "未找到该对局存档。", {}

        if action == "presence_probe":
            cont = getattr(self.plugin, "_continuity", None)
            if cont is None:
                return False, "连续性监控器未初始化", {}
            probe = await cont.probe_napcat_platform(self.plugin.context)
            surf_h = float(max(1, int(cfg_get(self.plugin._config, "blackout_surface_hours", 2) or 2)))
            trans, _ = cont.step_protocol_state(self.plugin._store, probe, surface_hours=surf_h)
            self.plugin._space_gm.rebuild_projections()
            return True, f"探测结果：{probe.status}（状态变更={trans}）· {probe.detail}", probe.to_dict()

        if action == "presence_ack":
            wid = str(payload.get("window_id") or "").strip()
            cnt = self.plugin._store.acknowledge_blackout_windows(wid)
            self.plugin._space_gm.rebuild_projections()
            return True, f"已将 {cnt} 条盲区提醒标记为已知晓。", {"count": cnt}

        if action == "presence_sim_sleep":
            mins = max(5, min(1440, int(payload.get("minutes") or 120)))
            surf_h = float(max(1, int(cfg_get(self.plugin._config, "blackout_surface_hours", 2) or 2)))
            hib = ContinuityMonitor.reconcile_startup_hibernation(
                self.plugin._store,
                force_simulated_gap_sec=mins * 60.0,
                surface_hours=surf_h,
            )
            self.plugin._space_gm.rebuild_projections()
            return bool(hib), f"已注入模拟休眠记录：{hib.note if hib else '失败'}", hib.to_dict() if hib else {}

        if action == "blacklist_add":
            entry = str(payload.get("entry") or "").strip()
            if not entry:
                return False, "请输入要屏蔽的 UMO、群号或 QQ 号。", {}
            entries = normalize_blacklist_entries(cfg_get(self.plugin._config, "session_blacklist", []))
            if entry not in entries:
                entries.append(entry)
                saver = getattr(self.plugin, "_save_cfg_value", None)
                if callable(saver):
                    saver("session_blacklist", entries)
                else:
                    self.plugin._config["session_blacklist"] = entries
            return True, f"已将「{entry}」加入会话黑名单。", {"session_blacklist": entries}

        if action == "blacklist_remove":
            entry = str(payload.get("entry") or "").strip()
            entries = normalize_blacklist_entries(cfg_get(self.plugin._config, "session_blacklist", []))
            if entry not in entries:
                return False, f"黑名单中未找到「{entry}」。", {}
            kept = [x for x in entries if x != entry]
            saver = getattr(self.plugin, "_save_cfg_value", None)
            if callable(saver):
                saver("session_blacklist", kept)
            else:
                self.plugin._config["session_blacklist"] = kept
            return True, f"已将「{entry}」移出会话黑名单。", {"session_blacklist": kept}

        if action == "relation_calibrate":
            aid = str(payload.get("actor_id") or "").strip()
            if not aid:
                return False, "缺少 actor_id", {}
            axes_ov: dict[str, float] | None = None
            raw_axes = payload.get("axes")
            if isinstance(raw_axes, dict):
                axes_ov = {
                    k: float(raw_axes[k])
                    for k in ("familiarity", "warmth", "trust", "playfulness")
                    if k in raw_axes and raw_axes[k] is not None
                }
            ok, bond = self.plugin._store.calibrate_relation(
                aid,
                pinned_min_stage=payload.get("pinned_min_stage") if "pinned_min_stage" in payload else None,
                relationship_label=payload.get("relationship_label") if "relationship_label" in payload else None,
                note=payload.get("note") if "note" in payload else None,
                axes_override=axes_ov,
                reset_arc=bool(payload.get("reset_arc", False)),
            )
            if not ok or bond is None:
                return False, f"未找到人物档案 {aid}", {}
            self.plugin._space_gm.rebuild_projections()
            return (
                True,
                f"已校准「{bond.display_name}」关系档案：阶段={bond.stage}"
                + (f"（{bond.relationship_label}）" if bond.relationship_label else ""),
                bond.to_legacy_dict(),
            )

        if action == "thought_resolve":
            tid = str(payload.get("thought_id") or "").strip()
            if not tid:
                return False, "缺少 thought_id", {}
            ok = self.plugin._store.resolve_thought(tid)
            if ok:
                self.plugin._space_gm.rebuild_projections()
            return ok, f"已划掉念头 {tid}。" if ok else f"未找到活跃念头 {tid}。", {"thought_id": tid}

        if action == "gm_patrol_now":
            runner = getattr(self.plugin, "run_gm_patrol_now", None)
            if not callable(runner):
                return False, "GM 巡检器未就绪", {}
            res = await runner(trigger_kind="manual", force_llm=bool(payload.get("force_llm", False)))
            return (
                True,
                f"GM 体检完成（{res['health_level']}），新建/更新 {len(res['new_issue_ids'])} 条提案。",
                res,
            )

        if action == "gm_issue_status":
            iid = str(payload.get("issue_id") or "").strip()
            st_val = str(payload.get("status") or "").strip()
            ok = self.plugin._store.update_gm_issue_status(iid, st_val)
            return ok, f"已将 {iid} 标记为 {st_val}" if ok else f"更新失败：{iid}", {"issue_id": iid, "status": st_val}

        if action == "gm_issue_export":
            iid = str(payload.get("issue_id") or "").strip()
            log_p = self.plugin._gm_log_path() if callable(getattr(self.plugin, "_gm_log_path", None)) else None
            brief = export_issue_developer_brief(
                self.plugin._store,
                iid,
                config=self.plugin._config,
                log_path=log_p,
                version=str(getattr(self.plugin, "_version", "0.28.3-alpha")),
            )
            return True, "已生成标准开发者诊断简报。", {"brief": brief}

        if action == "gm_model_set":
            pid = str(payload.get("provider_id") if "provider_id" in payload else cfg_get(self.plugin._config, "gm_provider_id", "") or "").strip()
            saver = getattr(self.plugin, "_save_cfg_value", None)
            if callable(saver):
                saver("gm_provider_id", pid)
            else:
                self.plugin._config["gm_provider_id"] = pid
            if "max_steps" in payload and payload.get("max_steps") not in (None, ""):
                ms = max(4, min(40, int(payload["max_steps"])))
                if callable(saver):
                    saver("gm_max_steps", ms)
                else:
                    self.plugin._config["gm_max_steps"] = ms
            if "tool_call_timeout" in payload and payload.get("tool_call_timeout") not in (None, ""):
                tt = max(10, min(120, int(payload["tool_call_timeout"])))
                if callable(saver):
                    saver("gm_tool_call_timeout", tt)
                else:
                    self.plugin._config["gm_tool_call_timeout"] = tt
            gm_h = (
                self.plugin._refresh_gm_provider()
                if callable(getattr(self.plugin, "_refresh_gm_provider", None))
                else resolve_gm_provider(getattr(self.plugin, "context", None), self.plugin._config, getattr(self.plugin, "_extractor_health", None))
            )
            eff_steps = max(4, min(40, int(cfg_int(self.plugin._config, "gm_max_steps", 16) or 16)))
            return (
                True,
                f"已保存 GM 配置：模型 {gm_h.provider_id or '(未可用)'} · 单轮工具上限 {eff_steps} 步",
                {"provider_id": gm_h.provider_id, "source": gm_h.source, "max_steps": eff_steps},
            )

        if action == "gm_chat":
            msg = str(payload.get("message") or "").strip()
            sid = str(payload.get("session_id") or "default").strip() or "default"
            ctx = getattr(self.plugin, "context", None)
            gm_h = (
                self.plugin._refresh_gm_provider()
                if callable(getattr(self.plugin, "_refresh_gm_provider", None))
                else resolve_gm_provider(ctx, self.plugin._config, getattr(self.plugin, "_extractor_health", None))
            )
            svc_fn = getattr(self.plugin, "_build_gm_tools_svc", None)
            tools_svc = svc_fn() if callable(svc_fn) else GMAdvisorTools(
                plugin_root=Path(__file__).resolve().parents[1],
                store=self.plugin._store,
                config=self.plugin._config,
                space_gm=getattr(self.plugin, "_space_gm", None),
                extractor_health=getattr(self.plugin, "_extractor_health", None),
                gm_health=gm_h,
                version=str(getattr(self.plugin, "_version", "0.28.3-alpha")),
            )
            res = await GMAdvisor.chat(
                context=ctx,
                gm_health=gm_h,
                tools_svc=tools_svc,
                store=self.plugin._store,
                user_message=msg,
                session_id=sid,
            )
            return bool(res.get("ok")), "GM 已回复" if res.get("ok") else str(res.get("reply") or "GM 回复失败"), res

        if action == "gm_chat_clear":
            sid = str(payload.get("session_id") or "default").strip() or "default"
            cnt = self.plugin._store.clear_gm_dialog_history(session_id=sid)
            return True, f"已清空 GM 顾问会话历史（共 {cnt} 条）。", {"cleared": cnt}

        if action == "catalog_upsert":
            ikey = str(payload.get("item_key") or "").strip()
            if not ikey:
                return False, "缺少 item_key", {}
            aliases = [str(a).strip() for a in (payload.get("display_aliases") or []) if str(a).strip()]
            prof = ItemProfile(
                item_key=ikey,
                display_aliases=aliases or [ikey],
                category=str(payload.get("category") or "food"),
                culinary_values=dict(payload.get("culinary_values") or {}),
                phys_effects=dict(payload.get("phys_effects") or {}),
                mood_effects=dict(payload.get("mood_effects") or {}),
                craft_role=str(payload.get("craft_role") or "finished"),
                shelf_life_hours=float(payload.get("shelf_life_hours") or 48.0),
                inedible=bool(payload.get("inedible", False)),
                forbidden=bool(payload.get("forbidden", False)),
                source="admin_edited",
                gm_reasoning=str(payload.get("gm_reasoning") or "管理员手动修订")[:80],
                updated_at=time.time(),
            )
            self.plugin._store.upsert_item_profile(prof)
            return True, f"已更新物性词典条目 `{ikey}`。", prof.to_dict()

        if action == "gm_proposal_apply":
            pid = str(payload.get("proposal_id") or "").strip()
            ok, msg = await apply_gm_proposal(self.plugin, pid)
            return ok, msg, {"proposal_id": pid, "result": msg}

        if action == "gm_proposal_dismiss":
            pid = str(payload.get("proposal_id") or "").strip()
            ok, msg = await dismiss_gm_proposal(self.plugin, pid)
            return ok, msg, {"proposal_id": pid, "result": msg}

        if action == "gm_proposal_rollback":
            pid = str(payload.get("proposal_id") or "").strip()
            ok, msg = await rollback_gm_proposal(self.plugin, pid)
            return ok, msg, {"proposal_id": pid, "result": msg}

        if action == "weather_set":
            w_mode = str(payload.get("weather_mode") or "auto").strip()
            w_city = str(payload.get("weather_city") or "").strip()
            saver = getattr(self.plugin, "_save_cfg_value", None)
            for k, v in (("weather_mode", w_mode), ("weather_city", w_city)):
                if callable(saver):
                    saver(k, v)
                else:
                    self.plugin._config[k] = v
            now_ts = time.time()
            msg_w = "已切回四季昼夜纯函数气候模拟"
            if w_mode != "pure_sim" and w_city:
                ws, new_geo, msg_w = await fetch_open_meteo_weather(
                    city=w_city,
                    geo_cache=self.plugin._store.get_weather_geo_cache(),
                    now=now_ts,
                )
                if ws is not None:
                    self.plugin._store.save_weather_cache(ws, new_geo)
                    self.plugin._store.set_runtime_meta("last_open_meteo_ts", str(int(now_ts)))
            ws_now = self.plugin._store.get_effective_weather(self.plugin._config, now=now_ts)
            self.plugin._store.advance_home_state(now=now_ts, weather_snap=ws_now, config=self.plugin._config)
            self.plugin._space_gm.rebuild_projections(now=now_ts)
            return True, msg_w, ws_now.to_dict()

        if action == "weather_sync":
            now_ts = time.time()
            sync_fn = getattr(self.plugin, "_sync_weather_if_needed", None)
            ws = await sync_fn(force=True) if callable(sync_fn) else None
            ws_now = ws or self.plugin._store.get_effective_weather(self.plugin._config, now=now_ts)
            self.plugin._store.advance_home_state(now=now_ts, weather_snap=ws_now, config=self.plugin._config)
            self.plugin._space_gm.rebuild_projections(now=now_ts)
            return (
                True,
                f"已同步气象：{ws_now.city_label} · {ws_now.temp_c}°C · {ws_now.weather_label}",
                ws_now.to_dict(),
            )

        if action == "set_climate":
            now_ts = time.time()
            cur = self.plugin._store.advance_home_state(now=now_ts, config=self.plugin._config)
            nxt = cur
            if "hvac_mode" in payload or "hvac_target_c" in payload:
                hm = str(payload.get("hvac_mode") or cur.hvac_mode).strip()
                tgt = float(payload["hvac_target_c"]) if payload.get("hvac_target_c") not in (None, "") else cur.hvac_target_c
                nxt = HomeSpaceEngine.set_hvac(nxt, hm, tgt, now=now_ts)
            if "window_state" in payload and payload.get("window_state"):
                nxt = HomeSpaceEngine.set_window(nxt, str(payload.get("window_state")), now=now_ts)
            self.plugin._store.save_home_state(nxt)
            nxt2 = self.plugin._store.advance_home_state(now=now_ts, config=self.plugin._config)
            self.plugin._space_gm.rebuild_projections(now=now_ts)
            return (
                True,
                f"微气候已更新：窗户={WINDOW_STATE_ZH.get(nxt2.window_state, nxt2.window_state)} · 空调={HVAC_MODE_ZH.get(nxt2.hvac_mode, nxt2.hvac_mode)}({nxt2.hvac_target_c:.1f}°C) · 当前室温 {nxt2.indoor_temp_c:.1f}°C。",
                nxt2.to_dict(),
            )

        if action == "storage_move":
            eid = str(payload.get("event_id") or "").strip()
            dest = str(payload.get("to_container") or "dimension_vault").strip()
            ok, msg = StorageEngine.move_item(self.plugin._store, eid, dest)
            if ok:
                self.plugin._space_gm.rebuild_projections()
            return ok, msg, {}

        if action == "storage_trash":
            eid = str(payload.get("event_id") or "").strip()
            reason = _sanitize_untrusted(str(payload.get("reason") or "控制台移入垃圾桶"), 60)
            ok, msg = StorageEngine.trash_item(self.plugin._store, eid, reason=reason)
            if ok:
                self.plugin._space_gm.rebuild_projections()
            return ok, msg, {}

        if action == "storage_restore":
            eid = str(payload.get("event_id") or "").strip()
            ok, msg = self.plugin._store.restore_item_from_trash(eid)
            if ok:
                self.plugin._space_gm.rebuild_projections()
            return ok, msg, {}

        if action == "storage_purge_trash":
            cnt = self.plugin._store.purge_trash_bin()
            self.plugin._space_gm.rebuild_projections()
            return True, f"已永久清空垃圾桶（共清理 {cnt} 条）。", {"purged": cnt}

        if action == "storage_cleanup":
            mode = str(payload.get("mode") or "stale_and_curio").strip()
            cnt, msg = StorageEngine.bulk_cleanup(self.plugin._store, mode=mode)
            self.plugin._space_gm.rebuild_projections()
            return True, msg, {"count": cnt}

        if action == "codex_set_pref":
            ns = str(payload.get("namespace_id") or "").strip()
            pref = str(payload.get("preference_tag") or "normal").strip()
            ok = self.plugin._store.set_item_codex_preference(ns, pref)
            return ok, f"已将图鉴「{ns}」偏好标记为 {pref}。" if ok else "未找到该图鉴条目或偏好无效。", {}

        if action == "salvage_decor":
            eid = str(payload.get("event_id") or "").strip()
            ok, msg = self.plugin._space_gm.consume_item_via_actor(action="salvage", target_event_id=eid)
            return ok, msg, {}

        if action == "gm_sandbox_replay":
            res = CounterfactualSandbox.replay_recent(
                self.plugin._store,
                limit=int(payload.get("limit") or 50),
                fast_half_life_hours=float(payload["fast_half_life_hours"]) if payload.get("fast_half_life_hours") else None,
                slow_half_life_hours=float(payload["slow_half_life_hours"]) if payload.get("slow_half_life_hours") else None,
                hysteresis_threshold=float(payload["hysteresis_threshold"]) if payload.get("hysteresis_threshold") else None,
                slow_alpha=float(payload["slow_alpha"]) if payload.get("slow_alpha") else None,
                baseline_half_life_hours=float(payload["baseline_half_life_hours"]) if payload.get("baseline_half_life_hours") else None,
                min_dominant_dwell_sec=float(payload["min_dominant_dwell_sec"]) if payload.get("min_dominant_dwell_sec") else None,
                dominant_hysteresis_gap=float(payload["dominant_hysteresis_gap"]) if payload.get("dominant_hysteresis_gap") else None,
                soft_cap_fast_level=float(payload["soft_cap_fast_level"]) if payload.get("soft_cap_fast_level") else None,
                overload_threshold=float(payload["overload_threshold"]) if payload.get("overload_threshold") else None,
                overload_release_threshold=float(payload["overload_release_threshold"]) if payload.get("overload_release_threshold") else None,
                config=self.plugin._config,
            )
            return True, f"已完成 {res.get('turns_replayed', 0)} 轮历史沙盒反事实回放对比。", res

        if action == "world_go_to":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "go_to", None)):
                return False, "外部世界引擎未就绪", {}
            target = str(payload.get("target") or payload.get("location_id") or "").strip()
            if not target:
                return False, "请指定要前往的小镇场所或 home", {}
            ok, msg = engine.go_to(target)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_return_home":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "go_to", None)):
                return False, "外部世界引擎未就绪", {}
            ok, msg = engine.go_to("home")
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_plot_water":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "water", None)):
                return False, "种植菜畦服务未就绪", {}
            idx = _to_int(payload.get("plot_index", 0), 0)
            ok, msg = engine.water(idx)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_plot_harvest":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "harvest", None)):
                return False, "种植菜畦服务未就绪", {}
            idx = _to_int(payload.get("plot_index", 0), 0)
            ok, msg = engine.harvest(idx)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_shop_buy":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "buy", None)):
                return False, "商店服务未就绪", {}
            sku = str(payload.get("sku") or "").strip()
            shop_id = str(payload.get("shop_id") or "").strip()
            count = max(1, _to_int(payload.get("count") or 1, 1))
            if not sku:
                return False, "请选择要购买的商品", {}
            ok, msg = engine.buy(sku, shop_id=shop_id, count=count)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_shop_sell":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "sell", None)):
                return False, "寄卖服务未就绪", {}
            target = str(payload.get("target_event_id") or payload.get("item_id") or payload.get("target") or "").strip()
            portions = max(1, _to_int(payload.get("portions") or 1, 1))
            if not target:
                return False, "请选择要出售的物品", {}
            ok, msg = engine.sell(target, portions=portions)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_utility_use":
            store = getattr(self.plugin, "_store", None)
            if store is None or not callable(getattr(store, "use_utility_item", None)):
                return False, "存储或实用物品服务未就绪", {}
            target = str(payload.get("target_event_id") or payload.get("item_id") or payload.get("target") or "").strip()
            if not target:
                return False, "请选择要使用的实用物品", {}
            ok, msg = store.use_utility_item(target, note="WebUI 使用")
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_allowance_set":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "set_allowance", None)):
                return False, "钱包服务未就绪", {}
            amount = _to_int(payload.get("allowance_daily") or payload.get("amount") or 120, 120)
            ok, msg = engine.set_allowance(amount)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_wallet_adjust":
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "adjust_wallet", None)):
                return False, "钱包服务未就绪", {}
            delta = _to_int(payload.get("delta") or 0, 0)
            reason = str(payload.get("reason") or "WebUI 调整").strip() or "WebUI 调整"
            ok, msg = engine.adjust_wallet(delta, reason)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_event_admin":
            store = getattr(self.plugin, "_store", None)
            if store is None or not callable(getattr(store, "_connect", None)) or not hasattr(store, "_lock"):
                return False, "存储未就绪，无法投放小镇事件", {}
            try:
                from ..core.world_engine import VILLAGE_LOCATIONS
            except ImportError:
                try:
                    from core.world_engine import VILLAGE_LOCATIONS  # type: ignore
                except Exception:
                    VILLAGE_LOCATIONS = {}  # type: ignore
            valid_locs = set(VILLAGE_LOCATIONS.keys()) or {
                "vil:plaza", "vil:park", "vil:beach", "vil:farm",
                "vil:market", "vil:teahouse", "vil:woods", "vil:pier",
            }
            location_id = str(payload.get("location_id") or "vil:plaza").strip() or "vil:plaza"
            if location_id not in valid_locs:
                location_id = "vil:plaza"
            title = _sanitize_untrusted(str(payload.get("title") or "小镇的新鲜事").strip() or "小镇的新鲜事", 40)[:40]
            narrative = _sanitize_untrusted(
                str(payload.get("narrative_md") or "小镇的街角刚刚发生了一点新鲜事，风吹过公告栏和檐角的风铃。").strip()[:200],
                200,
            )[:200]
            kind = str(payload.get("kind") or "flavor").strip()[:32] or "flavor"
            now_ts = time.time()
            event_id = make_id("wevent")
            expires_at = now_ts + 6 * 3600
            try:
                with store._lock:
                    conn = store._connect()
                    conn.execute(
                        "INSERT INTO world_events (event_id, title, kind, location_id, narrative_md, status, choices_json, reward_rule_json, started_at, expires_at, resolved_at, resolution_note, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            event_id,
                            title,
                            kind,
                            location_id,
                            narrative,
                            "open",
                            "{}",
                            "{}",
                            now_ts,
                            expires_at,
                            0.0,
                            "",
                            "admin",
                        ),
                    )
            except Exception as exc:
                return False, f"投放小镇事件失败：{type(exc).__name__}: {exc}", {}
            return True, f"已向小镇投放小事件「{title}」。", {"action": action, "event_id": event_id, "expires_at": expires_at}

        if action == "world_portal_search":
            query = str(payload.get("query") or payload.get("destination") or "").strip()
            if not query:
                return False, "请输入想查询的城市或景点名字", {}
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "search_places", None)):
                return False, "地点检索服务未就绪", {}
            import asyncio

            try:
                cands = await asyncio.to_thread(engine.search_places, query, 6)
            except Exception as exc:
                return False, f"查找地点失败：{type(exc).__name__}: {exc}", {}
            if not isinstance(cands, list):
                cands = []
            return True, f"找到 {len(cands)} 个相关地点", {"candidates": _json_plain(cands), "query": query}

        if action == "world_portal_go":
            destination = str(payload.get("destination") or payload.get("target") or payload.get("query") or "").strip()
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "portal_travel", None)):
                return False, "次元传送门服务未就绪", {}
            ok, msg = await engine.portal_travel(destination)
            return bool(ok), str(msg or ""), {"action": action}

        if action == "world_poi_go":
            poi_name = str(payload.get("poi_name") or payload.get("target") or "").strip()
            if not poi_name:
                return False, "请提供想去的周边 POI 名称", {}
            store = getattr(self.plugin, "_store", None)
            engine = store.world_engine() if store is not None and callable(getattr(store, "world_engine", None)) else None
            if engine is None or not callable(getattr(engine, "go_poi", None)):
                return False, "周边 POI 导览服务未就绪", {}
            ok, msg = await engine.go_poi(poi_name)
            return bool(ok), str(msg or ""), {"action": action}

        return False, f"未知操作：{action}", {}

    def build_world_payload(self) -> dict[str, Any]:
        """Build read-only external world, wallet, farm, shop, bag and travel snapshot for WebUI."""
        ensure_fn = getattr(self.plugin, "_ensure_ready", None)
        if callable(ensure_fn):
            ensure_fn()
        store = getattr(self.plugin, "_store", None)
        empty_out = {
            "ok": False,
            "world": None,
            "shop_details": {},
            "bag_items": [],
            "travel": {},
            "journals": {},
            "journal_list": [],
        }
        if store is None:
            return {**empty_out, "message": "存储未就绪"}
        we_factory = getattr(store, "world_engine", None)
        if not callable(we_factory):
            return {**empty_out, "message": "世界引擎未就绪"}
        try:
            engine = we_factory()
            snapshot = engine.get_world_snapshot()
            if not isinstance(snapshot, dict):
                snapshot = {}
            snapshot = _json_plain(snapshot)
        except Exception as exc:
            logger.warning(f"[InnerHabitat] 读取世界快照失败: {type(exc).__name__}: {exc}")
            return {**empty_out, "message": f"世界快照读取失败：{type(exc).__name__}"}

        shops_raw = snapshot.get("shops") or []
        shop_meta: dict[str, dict[str, Any]] = {}
        shop_ids: list[str] = []
        if isinstance(shops_raw, list):
            for sh in shops_raw:
                if not isinstance(sh, dict):
                    continue
                sid = str(sh.get("shop_id") or "").strip()
                if sid and sid not in shop_ids:
                    shop_ids.append(sid)
                    shop_meta[sid] = sh
        if not shop_ids:
            try:
                with store._lock:
                    rows = store._connect().execute("SELECT shop_id FROM world_shops ORDER BY shop_id").fetchall()
                shop_ids = [str(r[0]) for r in rows if r and r[0]]
            except Exception:
                shop_ids = []

        shop_details: dict[str, Any] = {}
        for sid in shop_ids:
            try:
                detail = engine.list_shop(sid)
                if isinstance(detail, dict):
                    shop_details[sid] = _json_plain(detail)
            except Exception as exc:
                logger.warning(f"[InnerHabitat] 读取商店货架失败 {sid}: {type(exc).__name__}: {exc}")
            if sid not in shop_details:
                shop_details[sid] = {
                    "shop_id": sid,
                    "name": str(shop_meta.get(sid, {}).get("name") or sid),
                    "location_id": str(shop_meta.get(sid, {}).get("location_id") or ""),
                    "items": [],
                }

        bag_items: list[dict[str, Any]] = []
        try:
            active_items = store.get_active_items(include_stale=False)
        except TypeError:
            active_items = store.get_active_items()
        except Exception:
            active_items = []
        for it in active_items or []:
            try:
                if isinstance(it, dict):
                    props = it.get("physical_props") if isinstance(it.get("physical_props"), dict) else {}
                    loc = str(it.get("location") or "")
                    ns = str(it.get("namespace_id") or props.get("namespace_id") or "")
                    serv_rem = _to_int(it.get("servings_remaining", props.get("servings_remaining", 1)), 1)
                    aff_raw = it.get("affordances")
                    iid = str(it.get("item_id") or "")
                    eid = str(it.get("event_id") or "")
                    name = str(it.get("display_name") or "")
                    status = str(it.get("status") or "")
                else:
                    raw_props = getattr(it, "physical_props", None)
                    props = raw_props if isinstance(raw_props, dict) else {}
                    loc = str(getattr(it, "location", "") or "")
                    ns_attr = getattr(it, "namespace_id", "")
                    ns = str(ns_attr or props.get("namespace_id") or "")
                    serv_rem = _to_int(getattr(it, "servings_remaining", props.get("servings_remaining", 1)), 1)
                    aff_raw = getattr(it, "affordances", [])
                    iid = str(getattr(it, "item_id", "") or "")
                    eid = str(getattr(it, "event_id", "") or "")
                    name = str(getattr(it, "display_name", "") or "")
                    status = str(getattr(it, "status", "") or "")
                uprof_raw = props.get("utility_profile")
                uprof = uprof_raw if isinstance(uprof_raw, dict) and uprof_raw else None
                is_utility = bool(
                    uprof
                    or ns.startswith("util:")
                    or str(props.get("category") or "") == "utility"
                    or "use" in [str(a) for a in (aff_raw if isinstance(aff_raw, list) else [])]
                )
                if not (loc == "bag" or (loc == "desk" and is_utility)):
                    continue
                ctype = str((uprof or {}).get("consumable_type") or "durability")
                uses_total = max(1, _to_int((uprof or {}).get("uses_total"), 1))
                uses_rem: Any = props.get("utility_uses_remaining")
                if uses_rem is None and uprof is not None:
                    stack_info: Any = props.get("stack_json")
                    if isinstance(stack_info, str) and stack_info:
                        try:
                            stack_info = json.loads(stack_info)
                        except Exception:
                            stack_info = {}
                    comps = stack_info.get("components") if isinstance(stack_info, dict) else None
                    if isinstance(comps, dict) and "ihh:max_damage" in comps:
                        max_d = _to_int(comps.get("ihh:max_damage"), uses_total)
                        dmg = _to_int(comps.get("ihh:damage"), 0)
                        uses_total = max(uses_total, max_d)
                        uses_rem = max(0, max_d - dmg)
                    elif ctype == "none":
                        uses_rem = None
                    else:
                        uses_rem = uses_total
                bag_items.append(
                    {
                        "item_id": iid,
                        "event_id": eid,
                        "display_name": name,
                        "location": loc,
                        "status": status,
                        "servings_remaining": serv_rem,
                        "namespace_id": ns or str(props.get("namespace_id") or ""),
                        "utility_profile": _json_plain(uprof) if uprof else None,
                        "affordances": [str(a) for a in (aff_raw if isinstance(aff_raw, list) else [])],
                        "uses_remaining": None if uses_rem is None else max(0, _to_int(uses_rem, 0)),
                        "uses_total": uses_total,
                    }
                )
            except Exception:
                continue
        bag_items.sort(key=lambda x: (0 if x.get("location") == "bag" else 1, x.get("display_name") or ""))

        # P3 travel snapshot: top-level convenience copy plus parsed JSON columns.
        travel_raw: dict[str, Any] = {}
        travel_fn = getattr(engine, "get_travel_snapshot", None)
        if callable(travel_fn):
            try:
                raw_t = engine.get_travel_snapshot(20)
                if isinstance(raw_t, dict):
                    travel_raw = raw_t
            except Exception as exc:
                logger.warning(f"[InnerHabitat] 读取旅行快照失败: {type(exc).__name__}: {exc}")
        if not travel_raw and isinstance(snapshot, dict) and any(
            k in snapshot for k in ("active_trip", "recent_trips", "travel_notes", "journal_dir")
        ):
            travel_raw = {
                k: snapshot.get(k)
                for k in ("active_trip", "recent_trips", "travel_notes", "journal_dir")
                if k in snapshot
            }
        try:
            travel: dict[str, Any] = _json_plain(travel_raw) if travel_raw else {}
        except Exception:
            travel = {}
        if not isinstance(travel.get("journal_dir"), str) or not travel.get("journal_dir"):
            travel["journal_dir"] = str(snapshot.get("journal_dir") or "") if isinstance(snapshot, dict) else ""
        if not isinstance(travel.get("recent_trips"), list):
            travel["recent_trips"] = []
        if not isinstance(travel.get("travel_notes"), list):
            travel["travel_notes"] = []

        def _norm_trip_row(row: Any) -> dict[str, Any] | None:
            if not isinstance(row, dict):
                return None
            item = dict(row)
            for jkey, default_val in (
                ("weather_json", {}),
                ("cultural_json", {}),
                ("pois_json", []),
                ("highlights_json", []),
            ):
                val = item.get(jkey)
                if isinstance(val, str):
                    try:
                        val = json.loads(val) if val.strip() else default_val
                    except Exception:
                        val = default_val
                if val is None or not isinstance(val, type(default_val)):
                    val = default_val
                item[jkey] = val
            return item

        travel["active_trip"] = _norm_trip_row(travel.get("active_trip"))
        travel["recent_trips"] = [
            norm for norm in (_norm_trip_row(r) for r in travel["recent_trips"]) if norm is not None
        ]
        travel["travel_notes"] = [dict(n) for n in travel["travel_notes"] if isinstance(n, dict)]

        # Safe photo thumbnails: strictly confined to <db_dir>/travel_media, <=8MB source.
        import base64
        import io
        import re as _re

        try:
            from PIL import Image as _PilImage
        except Exception:
            _PilImage = None  # type: ignore[assignment]

        try:
            media_root = (Path(store.db_path).parent / "travel_media").resolve()
        except Exception:
            media_root = None
        for note in travel["travel_notes"]:
            note.pop("thumb_data_url", None)
            if note.get("kind") != "photo" or not note.get("photo_path") or media_root is None or _PilImage is None:
                continue
            try:
                resolved_path = Path(str(note["photo_path"])).resolve()
                if not resolved_path.is_relative_to(media_root):
                    continue
                if not resolved_path.is_file():
                    continue
                if resolved_path.stat().st_size > 8 * 1024 * 1024:
                    continue
                with _PilImage.open(resolved_path) as im:
                    if im.mode in ("RGBA", "LA", "P"):
                        rgba = im.convert("RGBA")
                        rgb = _PilImage.new("RGB", rgba.size, (255, 255, 255))
                        rgb.paste(rgba, mask=rgba.split()[-1])
                        im_work = rgb
                    else:
                        im_work = im.convert("RGB")
                    im_work.thumbnail((420, 420))
                    buf = io.BytesIO()
                    im_work.save(buf, format="JPEG", quality=84)
                note["thumb_data_url"] = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            except Exception:
                continue

        # Her own Markdown travel journals: at most 4 newest, <=100KB, inside journal_dir only.
        journals: dict[str, str] = {}
        journal_list: list[dict[str, Any]] = []
        journal_dir_raw = str(travel.get("journal_dir") or "")
        if journal_dir_raw:
            try:
                journal_root = Path(journal_dir_raw).resolve()
                candidates: list[tuple[float, str, Path, int]] = []
                if journal_root.is_dir():
                    for entry in journal_root.iterdir():
                        try:
                            if entry.suffix.lower() != ".md":
                                continue
                            resolved_j = entry.resolve()
                            if not resolved_j.is_relative_to(journal_root) or not resolved_j.is_file():
                                continue
                            st = resolved_j.stat()
                            if st.st_size > 100 * 1024:
                                continue
                            candidates.append((float(st.st_mtime), entry.name, resolved_j, int(st.st_size)))
                        except Exception:
                            continue
                    candidates.sort(key=lambda item: (-item[0], item[1]))
                    for mtime, fname, fpath, fsize in candidates:
                        if len(journal_list) >= 4:
                            break
                        try:
                            text = fpath.read_text(encoding="utf-8")
                        except Exception:
                            continue
                        m = _re.search(r"(\d{4}-\d{2}-\d{2})", fname)
                        hint = m.group(1) if m else datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
                        journals[fname] = text
                        journal_list.append({"filename": fname, "trip_date_hint": hint, "size": fsize})
            except Exception:
                pass

        return {
            "ok": True,
            "world": snapshot,
            "shop_details": shop_details,
            "bag_items": _json_plain(bag_items[:100]),
            "travel": travel,
            "journals": journals,
            "journal_list": journal_list,
        }

    def build_home_payload(self) -> dict[str, Any]:
        self.plugin._ensure_ready()
        now = time.time()
        store = self.plugin._store
        weather_snap = store.get_effective_weather(self.plugin._config, now=now)
        home = store.advance_home_state(now=now, weather_snap=weather_snap, config=self.plugin._config)
        phys = store.get_physiology(now=now)
        active_items = store.get_active_items()
        placed_items = store.get_placed_items()
        pantry_items = [it for it in active_items if it.location == "pantry"]
        ingredient_items = store.get_ingredient_items()
        desk_items = [
            it
            for it in active_items
            if it.location in {"desk", "mailbox"} and not it.namespace_id.startswith("curio:")
        ]
        storage_snap = StorageEngine.build_inventory_snapshot(store, now=now)
        rules = store.list_supply_rules()
        recipes = store.get_craft_recipes()

        corners_out: list[dict[str, Any]] = []
        for cid, meta in HOME_CORNERS.items():
            placed_here = [
                {
                    **it.to_json_dict(),
                    "age": _age_label(it.received_at, now),
                }
                for it in placed_items
                if it.location == cid
            ]
            corners_out.append(
                {
                    "id": cid,
                    "name": meta["name"],
                    "short": meta["short"],
                    "desc": meta["desc"],
                    "is_current": home.current_corner == cid,
                    "placed_items": placed_here,
                }
            )

        wardrobe = store.advance_wardrobe_state(now=now)
        cur_outfit = wardrobe.current_outfit()
        photos_out: list[dict[str, Any]] = []
        for ph in wardrobe.recent_photos[:6]:
            ph_copy = dict(ph)
            p_path = Path(str(ph.get("path") or ""))
            if p_path.is_file() and p_path.stat().st_size <= 8 * 1024 * 1024:
                try:
                    import base64, io
                    from PIL import Image as _PilImg

                    with _PilImg.open(p_path) as im:
                        im.thumbnail((320, 320))
                        buf = io.BytesIO()
                        im.save(buf, format="PNG")
                        ph_copy["thumb_data_url"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                except Exception:
                    pass
            photos_out.append(ph_copy)

        ctx = getattr(self.plugin, "context", None)
        img_star_ready = probe_service(ctx, "railgun19457/astrbot_plugin_image_generation", "image-generation")
        if not img_star_ready and ctx is not None and callable(getattr(ctx, "get_registered_star", None)):
            try:
                m = ctx.get_registered_star("astrbot_plugin_image_generation")
                img_star_ready = bool(m and getattr(m, "activated", False))
            except Exception:
                pass

        recipes_out: list[dict[str, Any]] = []
        for r in recipes:
            can_craft, _ = CraftingEngine.match_ingredients_for_recipe(r, ingredient_items)
            recipes_out.append({**r.to_dict(), "craftable": can_craft})

        crafted_gallery: list[dict[str, Any]] = []
        for it in active_items + placed_items:
            props = it.physical_props or {}
            c_img = str(props.get("craft_image_path") or "")
            if props.get("category") in {"food", "drink", "decor", "outfit"} or c_img:
                entry = {
                    **it.to_json_dict(),
                    "age": _age_label(it.received_at, now),
                }
                if c_img:
                    cp = Path(c_img)
                    if cp.is_file() and cp.stat().st_size <= 8 * 1024 * 1024:
                        try:
                            import base64, io
                            from PIL import Image as _PilImg

                            with _PilImg.open(cp) as im:
                                im.thumbnail((280, 280))
                                buf = io.BytesIO()
                                im.save(buf, format="PNG")
                                entry["craft_thumb_data_url"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                        except Exception:
                            pass
                crafted_gallery.append(entry)

        game_sessions_out: list[dict[str, Any]] = []
        for gs in store.list_game_sessions(limit=10):
            gd = gs.to_dict()
            gd["age"] = _age_label(gs.updated_at, now)
            gp = Path(gs.last_image_path) if gs.last_image_path else None
            if gp is not None and gp.is_file() and gp.stat().st_size <= 8 * 1024 * 1024:
                try:
                    import base64, io
                    from PIL import Image as _PilImg

                    with _PilImg.open(gp) as im:
                        im.thumbnail((420, 420))
                        buf = io.BytesIO()
                        im.save(buf, format="PNG")
                        gd["board_thumb_data_url"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                except Exception:
                    pass
            game_sessions_out.append(gd)

        rules_md = (
            self.plugin._space_gm.game_rules_file.read_text(encoding="utf-8")
            if self.plugin._space_gm.game_rules_file.is_file()
            else GAME_RULES_MARKDOWN
        )

        gh = getattr(self.plugin, "_game_health", None) or resolve_game_provider(ctx, self.plugin._config)
        avail_chat_providers = list_host_chat_provider_ids(ctx)

        return {
            "now_str": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
            "home": home.to_dict(),
            "climate_summary": {
                "comfort_band": home.climate_comfort,
                "comfort_zh": COMFORT_ZH_MAP.get(home.climate_comfort, "舒爽正好"),
                "hvac_zh": HVAC_MODE_ZH.get(home.hvac_mode, home.hvac_mode),
                "window_zh": WINDOW_STATE_ZH.get(home.window_state, home.window_state),
            },
            "weather": weather_snap.to_dict(),
            "storage": storage_snap,
            "wardrobe": {**wardrobe.to_dict(), "current_outfit": cur_outfit.to_dict(), "recent_photos": photos_out},
            "image_plugin_ready": img_star_ready,
            "physiology": {
                **phys.to_json_dict(now=now),
                "cues": phys.to_descriptive_cues(now),
            },
            "corners": corners_out,
            "pantry_items": [
                {**it.to_json_dict(), "age": _age_label(it.received_at, now), "is_liquid": _is_liquid_text(it.display_name)}
                for it in pantry_items
            ],
            "ingredient_items": [
                {
                    **it.to_json_dict(),
                    "age": _age_label(it.received_at, now),
                    "tags": infer_ingredient_tags(it.display_name, (it.physical_props or {}).get("tags")),
                }
                for it in ingredient_items
            ],
            "recipes": recipes_out,
            "ingredient_catalog": INGREDIENT_CATALOG_GUIDE,
            "item_catalog": [p.to_dict() for p in store.list_item_catalog()],
            "crafted_gallery": crafted_gallery[:8],
            "game_corner": {
                "stats": store.get_game_stats(),
                "sessions": game_sessions_out,
                "history": store.list_game_history(limit=25),
                "rules_md": rules_md,
                "default_gomoku_difficulty": str(cfg_get(self.plugin._config, "game_default_gomoku_difficulty", "hard") or "hard"),
                "game_model": {
                    "use_light_model": cfg_bool(self.plugin._config, "game_use_light_model", True),
                    "configured_provider_id": str(cfg_get(self.plugin._config, "game_provider_id", "") or ""),
                    "active_provider_id": gh.provider_id,
                    "source": gh.source,
                    "available": gh.available,
                    "warning": gh.warning,
                    "available_providers": avail_chat_providers,
                },
            },
            "desk_items": [
                {**it.to_json_dict(), "age": _age_label(it.received_at, now), "is_liquid": _is_liquid_text(it.display_name)}
                for it in desk_items
            ],
            "supply_rules": [r.to_dict() for r in rules],
        }

    # ------------------------------------------------------------------
    # HTTP Handlers (AstrBot 4.30+ astrbot.api.web)
    # ------------------------------------------------------------------

    async def get_overview(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_overview_payload()})

    async def get_home(self):
        return astrbot_web.json_response({"status": "ok", "data": self.build_home_payload()})

    async def get_space(self):
        q = astrbot_web.request.query
        data = self.build_space_payload(
            item_page=_q_int(q, "item_page", 1),
            item_size=_q_int(q, "item_size", 6, 1, 50),
            diary_page=_q_int(q, "diary_page", 1),
            diary_size=_q_int(q, "diary_size", 3, 1, 20),
            dream_page=_q_int(q, "dream_page", 1),
            dream_size=_q_int(q, "dream_size", 3, 1, 20),
            scar_page=_q_int(q, "scar_page", 1),
            scar_size=_q_int(q, "scar_size", 8, 1, 50),
            timeline_month=_q_str(q, "timeline_month", ""),
            timeline_kind=_q_str(q, "timeline_kind", "all"),
            timeline_page=_q_int(q, "timeline_page", 1),
            timeline_size=_q_int(q, "timeline_size", 15, 1, 100),
        )
        return astrbot_web.json_response({"status": "ok", "data": data})

    async def get_world(self):
        try:
            q = astrbot_web.request.query
        except Exception:
            q = None
        data = self.build_world_payload()
        section = _q_str(q, "section", "")
        if section and isinstance(data.get("world"), dict) and section in data["world"]:
            data = {**data, "section": section, "section_data": data["world"].get(section)}
        return astrbot_web.json_response({"status": "ok", "data": data})

    async def get_evaluations(self):
        q = astrbot_web.request.query
        data = self.build_evaluations_payload(
            digest_page=_q_int(q, "digest_page", 1),
            digest_size=_q_int(q, "digest_size", 8, 1, 50),
            digest_mode=_q_str(q, "digest_mode", "all"),
            audit_page=_q_int(q, "audit_page", 1),
            audit_size=_q_int(q, "audit_size", 12, 1, 100),
            peer_page=_q_int(q, "peer_page", 1),
            peer_size=_q_int(q, "peer_size", 10, 1, 100),
        )
        return astrbot_web.json_response({"status": "ok", "data": data})

    def build_gm_payload(
        self,
        *,
        issue_status: str = "all",
        issue_severity: str = "all",
        obs_page: int = 1,
        obs_size: int = 6,
    ) -> dict[str, Any]:
        self.plugin._ensure_ready()
        store = self.plugin._store
        ctx = getattr(self.plugin, "context", None)
        gm_h = (
            self.plugin._refresh_gm_provider()
            if callable(getattr(self.plugin, "_refresh_gm_provider", None))
            else resolve_gm_provider(ctx, self.plugin._config, getattr(self.plugin, "_extractor_health", None))
        )
        log_p = self.plugin._gm_log_path() if callable(getattr(self.plugin, "_gm_log_path", None)) else None
        cont = getattr(self.plugin, "_continuity", None)
        proto = cont.protocol_snap.to_dict() if cont is not None else {}
        brk = self.plugin._breaker.status_dict() if getattr(self.plugin, "_breaker", None) else {}
        tele = collect_telemetry_snapshot(
            store,
            self.plugin._config,
            extractor_health=getattr(self.plugin, "_extractor_health", None),
            breaker_status=brk,
            protocol_status=proto,
            log_path=log_p,
        )
        obs_rows, obs_total = store.list_gm_observations(limit=obs_size, offset=(max(1, obs_page) - 1) * obs_size)
        for ob in obs_rows:
            ob["ts_str"] = datetime.fromtimestamp(ob["ts"]).strftime("%Y-%m-%d %H:%M:%S")
        issues_rows, issues_total = store.list_gm_issues(status=issue_status, severity=issue_severity, limit=30, offset=0)
        for iss in issues_rows:
            iss["last_seen_str"] = datetime.fromtimestamp(iss["last_seen_at"]).strftime("%Y-%m-%d %H:%M:%S")
        dialog = store.get_gm_dialog_history(session_id="default", limit=60)
        for d in dialog:
            d["time_str"] = datetime.fromtimestamp(d["created_at"]).strftime("%H:%M:%S")
        obs_md_p = self.plugin._gm_obs_md_path() if callable(getattr(self.plugin, "_gm_obs_md_path", None)) else None
        return {
            "telemetry": tele,
            "gm_model": {
                "configured_provider_id": str(cfg_get(self.plugin._config, "gm_provider_id", "") or ""),
                "active_provider_id": gm_h.provider_id,
                "source": gm_h.source,
                "available": gm_h.available,
                "warning": gm_h.warning,
                "available_providers": list_host_chat_provider_ids(ctx),
                "max_steps": max(4, min(40, int(cfg_int(self.plugin._config, "gm_max_steps", 16) or 16))),
                "tool_call_timeout": max(10, min(120, int(cfg_int(self.plugin._config, "gm_tool_call_timeout", 30) or 30))),
            },
            "patrol_enabled": cfg_bool(self.plugin._config, "gm_patrol_enabled", True),
            "patrol_hour": int(cfg_get(self.plugin._config, "gm_patrol_hour", 23) or 23),
            "obs_md_path": str(obs_md_p) if obs_md_p else "",
            "observations": obs_rows,
            "obs_pagination": {
                "page": obs_page,
                "pages": max(1, (obs_total + obs_size - 1) // obs_size),
                "total": obs_total,
            },
            "issues": issues_rows,
            "issues_total": issues_total,
            "proposals": list(reversed(store.list_gm_proposals()))[:12],
            "dialog": dialog,
        }

    async def get_gm(self):
        q = astrbot_web.request.query
        data = self.build_gm_payload(
            issue_status=_q_str(q, "issue_status", "all"),
            issue_severity=_q_str(q, "issue_severity", "all"),
            obs_page=_q_int(q, "obs_page", 1),
            obs_size=_q_int(q, "obs_size", 6, 1, 20),
        )
        return astrbot_web.json_response({"status": "ok", "data": data})

    async def get_relations(self):
        q = astrbot_web.request.query
        data = self.build_relations_payload(
            query=_q_str(q, "q", ""),
            page=_q_int(q, "page", 1),
            page_size=_q_int(q, "page_size", 12, 1, 100),
        )
        return astrbot_web.json_response({"status": "ok", "data": data})

    async def get_media(self):
        """Serve full-resolution data URL strictly for plugin-owned or image_generation output images."""
        import base64
        import mimetypes

        self.plugin._ensure_ready()
        raw_p = _q_str(astrbot_web.request.query, "path", "")
        if not raw_p:
            return astrbot_web.error_response("缺少 path 参数", status_code=400)
        try:
            target = Path(raw_p).resolve()
        except Exception:
            return astrbot_web.error_response("非法路径", status_code=400)
        if not target.is_file() or target.stat().st_size > 12 * 1024 * 1024:
            return astrbot_web.error_response("文件不存在或过大", status_code=404)

        allowed_roots: list[Path] = []
        store = self.plugin._store
        if store is not None:
            allowed_roots.append(store.db_path.parent.resolve())
            allowed_roots.append((store.db_path.parent.parent / "astrbot_plugin_image_generation").resolve())
        if self.plugin._space_gm is not None:
            allowed_roots.append(self.plugin._space_gm.root.resolve())
        recorded_paths = {
            str(ph.get("path") or "") for ph in store.get_wardrobe_state().recent_photos
        } if store is not None else set()

        is_allowed = (str(target) in recorded_paths or raw_p in recorded_paths) or any(
            target.is_relative_to(r) for r in allowed_roots
        )
        if not is_allowed or target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            return astrbot_web.error_response("拒绝访问非空间媒体文件", status_code=403)

        mime, _ = mimetypes.guess_type(str(target))
        mime = mime or "image/png"
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return astrbot_web.json_response(
            {"status": "ok", "data": {"data_url": f"data:{mime};base64,{b64}", "name": target.name}}
        )

    def _is_web_owner_request(self) -> tuple[bool, str]:
        """OWNER check via AstrBot dashboard JWT username injected into plugin Web request."""
        try:
            uname = str(getattr(astrbot_web.request, "username", None) or "").strip()
        except Exception:
            uname = ""
        allowed: set[str] = set()
        ctx = getattr(self.plugin, "context", None)
        if ctx is not None and callable(getattr(ctx, "get_config", None)):
            try:
                dcfg = (ctx.get_config() or {}).get("dashboard", {}) or {}
                du = str(dcfg.get("username") or "").strip()
                if du:
                    allowed.add(du)
            except Exception:
                pass
        if not allowed:
            allowed.add("astrbot")
        for extra in list(cfg_get(self.plugin._config, "web_owner_usernames", []) or []):
            st = str(extra or "").strip()
            if st:
                allowed.add(st)
        if uname and uname in allowed:
            return True, uname
        return False, uname or "anonymous"

    async def post_action(self):
        payload = await astrbot_web.request.json(default={})
        if not isinstance(payload, dict):
            return astrbot_web.error_response("请求体必须是 JSON 对象", status_code=400)
        action_name = str(payload.get("action") or "").strip()
        want_llm = bool(payload.get("force_llm", False))
        if action_name in {"run_dream", "wake_once"} or (action_name == "gm_patrol_now" and want_llm):
            ok_owner, who = self._is_web_owner_request()
            if not ok_owner:
                logger.warning(f"[InnerHabitat] 拦截非 OWNER Web 高成本操作: action={action_name} user={who!r}")
                return astrbot_web.error_response("权限不足：触发付费模型需要宿主 OWNER 登录身份。", status_code=403)
        ok, msg, data = await self.execute_action(payload)
        if not ok:
            return astrbot_web.error_response(msg, status_code=400, data=data)
        return astrbot_web.json_response({"status": "ok", "message": msg, "data": data})

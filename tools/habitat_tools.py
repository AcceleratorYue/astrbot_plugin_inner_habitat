from __future__ import annotations

import json
import math
import random
import shutil
import sqlite3
import time
from datetime import datetime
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
            "use",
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
        msg = (
            "<system_receipt>后台执行记录（仅供你知晓结果，禁止把 ev_ 编号或「已放入」流水原样念出来，用你平时的口吻简短带过）："
            + str(msg or "")
            + "</system_receipt>"
        )
        if ok and target_event_id and act in {"eat", "drink", "discard", "trash", "salvage"}:
            # If the crafted/shared item is now completely consumed/trashed, settle any linked sharing thought
            still_active = any(it.event_id == target_event_id for it in self.store.get_active_items())
            if not still_active:
                self.store.resolve_matching_thoughts(source_event_id=target_event_id)
        return msg

    def world_explore(
        self,
        *,
        action: str,
        location_id: str = "",
        npc_id: str = "",
        message: str = "",
        event_id: str = "",
        gift_event_id: str = "",
    ) -> str:
        """星湾小镇外出、探索、移动、采集、垂钓、NPC 互动与世界事件参与（纯本地/引擎结算，0 额外 LLM）。"""
        act = (action or "").strip().lower()
        valid = {
            "look",
            "go_to",
            "portal_travel",
            "return_home",
            "stroll",
            "gather",
            "fish",
            "talk",
            "join_event",
        }
        if act not in valid:
            return (
                f"不支持的外出探索动作 `{action}`；可用动作："
                "look（查看当前场所与在场居民）、"
                "go_to（去小镇场所，location_id 填 vil:plaza/vil:park/vil:beach/vil:farm/vil:market/vil:teahouse/vil:woods/vil:pier 或中文名如 月汐海滩/广场/公园/农场/集市/茶馆/后山/渔港）、"
                "return_home（返回海畔阁楼）、stroll（在小镇当前场所散步）、"
                "gather（采集当前场所资源）、fish（抛竿/收竿钓鱼，需鱼竿）、"
                "talk（与 NPC 说话，填 npc_id 和 message，可选 gift_event_id 送礼）、"
                "join_event（参与当前事件，填 event_id）、"
                "portal_travel（次元传送门真实地理旅行，即将开放）。"
            )

        we = self.store.world_engine()
        now_ts = time.time()

        if act == "look":
            text = str(we.describe_current_place() or "").strip()
            try:
                npcs_here = [n for n in (we.list_npcs() or []) if isinstance(n, dict) and n.get("here_now")]
                names = [str(n.get("name") or "").strip() for n in npcs_here if n.get("name")]
                missing = [nm for nm in names if nm not in text]
                if missing:
                    text = (text + "\n" if text else "") + "这会儿在这里的人：" + "、".join(missing) + "。"
            except Exception:
                pass
            return text or "这会儿四周安安静静的，没什么特别的动静。"

        if act == "go_to":
            target = (location_id or "").strip()
            if not target:
                # 效果优先兜底：模型偶尔把地点填进 npc_id / message / event_id
                for cand in (npc_id, message, event_id):
                    c = (cand or "").strip()
                    if c:
                        target = c
                        break
            if not target:
                return (
                    "想去哪儿逛逛呀？请在 location_id 填地点 ID 或中文名（如 vil:beach、月汐海滩、广场、公园、"
                    "农场、集市、茶馆、后山、渔港）；回阁楼用 return_home。"
                )
            _ok, msg = we.go_to(target, now=now_ts)
            return str(msg or "")

        if act == "portal_travel":
            return "次元传送门的真实地理坐标校准还在最后调试中，先在星湾小镇逛逛吧（可用 go_to 去小广场/海滩/公园等）。"

        if act == "return_home":
            _ok, msg = we.go_to("home", now=now_ts)
            return str(msg or "")

        if act == "stroll":
            st = we.get_state() or {}
            if str(st.get("layer") or "home") != "village":
                return "先到小镇户外再慢慢散步吧（可先 go_to 去海滩或公园）"
            place = str(we.describe_current_place() or "").strip()
            stroll_lines = [
                "海风从发梢穿过去，带着一点咸咸的暖意，脚步也跟着慢了下来。",
                "沿路慢慢走了一圈，看云影在地上挪，心里那点紧绷不知不觉松开了些。",
                "鞋底踩过干净的小路，听见远处的鸟叫和海浪声叠在一起，挺自在的。",
                "顺手把路边的野花看了个遍，没摘，就记下了它们今天开得挺好。",
                "在街角停了一会儿，看来往的人和猫各忙各的，小镇的时间过得很慢。",
                "空气里有晒过太阳的味道，伸了个懒腰，感觉整个人松快了不少。",
                "沿着小路绕了一小段，发现平时没留意的橱窗和小招牌也挺有意思。",
            ]
            line = random.choice(stroll_lines)
            return (place + "\n" if place else "") + line

        if act == "gather":
            _ok, msg = we.gather(now=now_ts)
            return str(msg or "")

        if act == "fish":
            _ok, msg = we.fish(now=now_ts)
            return str(msg or "")

        if act == "talk":
            npc_ref = (npc_id or "").strip()
            msg_text = message or ""
            if not npc_ref:
                return (
                    "想和谁聊聊呢？请把居民 ID 填在 npc_id（可先 look 看身边有谁），想说的话填在 message；"
                    "例如 action='talk', npc_id='npc_linjie', message='今天店里有什么新鲜货？'"
                )
            known_ids = set()
            try:
                known_ids = {str(n.get("npc_id") or "") for n in (we.list_npcs() or []) if isinstance(n, dict)}
            except Exception:
                known_ids = set()
            is_npc_id = npc_ref.startswith("npc_") or npc_ref in known_ids
            if not msg_text.strip():
                if not is_npc_id:
                    return (
                        f"「{npc_ref[:30]}」看起来像是想对居民说的话～请把居民 ID 填在 npc_id（如 npc_linjie，可先 look 看身边有谁），"
                        f"把想说的话填在 message，例如：npc_id='npc_linjie', message='{npc_ref[:20]}'。"
                    )
                return (
                    f"想跟 {npc_ref} 说什么呀？请在 message 里填上想说的话"
                    "（例如 message='今天生意怎么样？'，也可以顺手用 gift_event_id 送一件小礼物）。"
                )
            if not is_npc_id:
                # 模型把名字或话填进了 npc_id：尝试按 NPC 名字匹配
                try:
                    for n in (we.list_npcs() or []):
                        if isinstance(n, dict) and str(n.get("name") or "").strip() and str(n.get("name")).strip() == npc_ref:
                            npc_ref = str(n.get("npc_id") or npc_ref)
                            is_npc_id = True
                            break
                except Exception:
                    pass
                if not is_npc_id and len(npc_ref) > 24:
                    return (
                        f"npc_id 看起来不像居民 ID（收到：{npc_ref[:30]}…）。请把居民 ID（如 npc_linjie）填在 npc_id，"
                        "把想说的话填在 message 再试一次。"
                    )
            _ok, msg = we.talk_npc(npc_ref, msg_text, gift_event_id=(gift_event_id or "").strip(), now=now_ts)
            return str(msg or "")

        if act == "join_event":
            eid = (event_id or "").strip()
            if not eid:
                try:
                    evs = we.get_active_events() or []
                    if len(evs) == 1:
                        eid = str(evs[0].get("event_id") or "").strip()
                    elif len(evs) == 0:
                        return "这会儿没有正在进行的世界小事件，先四处逛逛吧（可用 look 查看周围）。"
                    else:
                        lines = ["当前有多个进行中的事件，请在 event_id 里选一个再参与："]
                        for e in evs[:8]:
                            lines.append(f"- {e.get('event_id')}：{e.get('title')}")
                        return "\n".join(lines)
                except Exception:
                    return "请提供要参与的事件 event_id（可先用 look 查看当前场所进行中的事件）。"
            _ok, msg = we.join_event(eid, now=now_ts)
            return str(msg or "")

        return "这个动作暂时处理不了，可用 look 看看周围再决定。"

    async def world_explore_async(
        self,
        *,
        action: str,
        location_id: str = "",
        npc_id: str = "",
        message: str = "",
        event_id: str = "",
        gift_event_id: str = "",
        destination: str = "",
        poi_name: str = "",
        text: str = "",
        food_name: str = "",
    ) -> str:
        """P3 次元传送门与真实地理旅行异步动作入口；非 P3 动作原样委托给同步 world_explore。"""
        act = (action or "").strip().lower()
        we = self.store.world_engine()

        if act == "portal_travel":
            npc_ref = (npc_id or "").strip()
            npc_dest = "" if npc_ref.lower().startswith("npc_") else npc_ref
            dest = (destination or location_id or npc_dest or "").strip()
            _ok, msg = await we.portal_travel(dest)
            return str(msg or "")

        if act == "go_poi":
            pname = (poi_name or location_id or message or "").strip()
            if not pname:
                return "请提供想去的周边 POI 名字或序号（如 poi_name='2'）"
            _ok, msg = await we.go_poi(pname)
            return str(msg or "")

        if act == "sightsee":
            _ok, msg = we.sightsee()
            return str(msg or "")

        if act == "try_local_food":
            _ok, msg = we.try_local_food((food_name or poi_name or "").strip())
            return str(msg or "")

        if act == "buy_souvenir":
            _ok, msg = we.buy_souvenir()
            return str(msg or "")

        if act == "write_note":
            note_text = (text or message or "").strip()
            if not note_text:
                return "请把你想写进旅行手账的话填在 text 里（用你自己的第一人称口吻）"
            _ok, msg = we.write_travel_note(note_text)
            return str(msg or "")

        if act == "refresh_weather":
            ref = await we.refresh_trip_weather()
            trip = we.get_active_trip() or {}
            w = trip.get("weather_json") if isinstance(trip, dict) else None
            if isinstance(w, str):
                try:
                    w = json.loads(w)
                except Exception:
                    w = {}
            if not isinstance(w, dict):
                w = {}
            if not w and isinstance(ref, dict):
                cand_w = ref.get("weather_json")
                w = cand_w if isinstance(cand_w, dict) else ref
            w_label = str(w.get("weather_label") or w.get("weather_zh") or w.get("weather") or "").strip()
            temp_c = w.get("temp_c")
            temp_txt = f"{temp_c}°C" if temp_c is not None and str(temp_c) != "" else ""
            light = str(w.get("lighting_label") or "").strip()
            place = str((trip.get("destination_name") if isinstance(trip, dict) else "") or "").strip()
            head = f"此刻{place}的天气" if place else "此刻当地的天气"
            bits = [b for b in (w_label, temp_txt, light) if b]
            if bits:
                return f"{head}：" + "，".join(bits)
            return f"{head}已刷新，可以出门感受当地空气啦～"

        return self.world_explore(
            action=act,
            location_id=location_id,
            npc_id=npc_id,
            message=message,
            event_id=event_id,
            gift_event_id=gift_event_id,
        )

    @staticmethod
    def _resolve_shop_sku(we: Any, query: str, shop_id: str = "") -> str:
        """把模型传入的商品中文名模糊映射成货架 sku；找不到时原样返回。"""
        q = (query or "").strip()
        if not q:
            return q
        ql = q.lower()

        def _scan_items(items: list[dict[str, Any]]) -> str | None:
            norm_items = [it for it in items if isinstance(it, dict) and it.get("sku")]
            # 1) sku 精确匹配
            for it in norm_items:
                if str(it.get("sku") or "").strip() == q:
                    return str(it["sku"])
            for it in norm_items:
                if str(it.get("sku") or "").strip().lower() == ql:
                    return str(it["sku"])
            # 2) display_name 精确匹配
            for it in norm_items:
                if str(it.get("display_name") or "").strip() == q:
                    return str(it["sku"])
            # 3) display_name 包含 query（选名称最短最贴近的）
            contains = [it for it in norm_items if q and q in str(it.get("display_name") or "")]
            if contains:
                contains.sort(key=lambda it: len(str(it.get("display_name") or "")))
                return str(contains[0]["sku"])
            # 4) query 包含完整 display_name（如「买一份草莓果酱」）
            rev = [it for it in norm_items if str(it.get("display_name") or "").strip() and str(it.get("display_name")).strip() in q]
            if rev:
                rev.sort(key=lambda it: len(str(it.get("display_name") or "")), reverse=True)
                return str(rev[0]["sku"])
            return None

        candidate_shop_ids: list[str] = []
        if (shop_id or "").strip():
            candidate_shop_ids.append(shop_id.strip())
        else:
            try:
                for s in (we.shops_here() or []):
                    if isinstance(s, dict) and s.get("shop_id"):
                        candidate_shop_ids.append(str(s["shop_id"]))
            except Exception:
                pass

        for sid in candidate_shop_ids:
            try:
                info = we.list_shop(sid) or {}
                found = _scan_items(list(info.get("items") or []))
                if found:
                    return found
            except Exception:
                continue
        return q

    def world_market(
        self,
        *,
        action: str,
        plot_index: int = -1,
        seed_name: str = "",
        shop_id: str = "",
        sku: str = "",
        target_event_id: str = "",
        portions: int = 1,
        item_name: str = "",
    ) -> str:
        """星湾小镇菜畦种植、商店买卖、寄卖清单与小钱包查询（纯本地结算，0 额外 LLM）。"""
        act = (action or "").strip().lower()
        valid = {
            "list_plots",
            "plant",
            "water",
            "harvest",
            "list_shop",
            "buy",
            "sell",
            "sell_preview",
            "wallet",
        }
        if act not in valid:
            return (
                f"不支持的集市/农场动作 `{action}`；可用动作："
                "list_plots（看 6 块菜畦与种子参考）、plant（播种，填 seed_name，plot_index 0~5 不填自动找空地）、"
                "water（浇水，plot_index<0 自动浇全部）、harvest（收获，plot_index<0 自动收全部成熟菜畦）、"
                "list_shop（看店铺货架与折扣，可填 shop_id）、buy（购买，sku 可填 sku 或商品中文名，portions 份数）、"
                "sell（出售，target_event_id 或 item_name 指定物品，portions 份数）、"
                "sell_preview（查看可出售物品估价清单）、wallet（查看小钱包余额与最近流水）。"
            )

        we = self.store.world_engine()
        try:
            p_idx = int(plot_index)
        except (TypeError, ValueError):
            p_idx = -1
        try:
            count = max(1, int(portions if portions is not None else 1))
        except (TypeError, ValueError):
            count = 1

        stage_zh_map = {
            "empty": "空地",
            "seed": "种子",
            "sprout": "发芽",
            "grow": "生长中",
            "growing": "生长中",
            "ripe": "成熟可收",
        }

        if act == "list_plots":
            plots = list(we.list_plots() or [])
            plots.sort(key=lambda p: int(p.get("plot_index", 0) or 0))
            lines = ["【星湾小镇菜畦一览（共 6 畦，plot_index 编号 0~5）】"]
            for p in plots[:6]:
                idx = int(p.get("plot_index", 0) or 0)
                stg = str(p.get("stage") or "empty").strip().lower()
                stg_zh = stage_zh_map.get(stg, str(p.get("stage") or "生长中"))
                crop = str(p.get("crop_name") or "").strip()
                if stg == "empty" or not crop:
                    lines.append(f"- 第 {idx} 畦（plot_index={idx}）：空地，可播种")
                elif stg == "ripe":
                    lines.append(f"- 第 {idx} 畦（plot_index={idx}）：{crop} · 成熟可收！可以直接 harvest 收获")
                else:
                    rem_sec = p.get("ready_in_sec")
                    if rem_sec is not None:
                        mins = max(1, int(math.ceil(max(0.0, float(rem_sec)) / 60.0)))
                        tail = f"预计还需约 {mins} 分钟成熟"
                    else:
                        prog = p.get("progress")
                        if prog is not None:
                            pv = float(prog)
                            pct = int(round(pv * 100 if pv <= 1.0 else pv))
                            tail = f"生长进度约 {pct}%"
                        else:
                            tail = "正在慢慢长大"
                    lines.append(f"- 第 {idx} 畦（plot_index={idx}）：{crop} · {stg_zh}（{tail}）")
            try:
                crops = list(we.list_crops() or [])
            except Exception:
                crops = []
            if crops:
                lines.append("【种子参考】（在种子铺购买，plant 时 seed_name 填作物名或种子名均可）：")
                for c in crops:
                    if not isinstance(c, dict):
                        continue
                    cname = str(c.get("name") or "").strip()
                    sname = str(c.get("seed_name") or cname).strip()
                    sp = c.get("seed_price", "?")
                    gh = c.get("grow_hours", "?")
                    yc = c.get("yield_count")
                    y_txt = f"，收获约 {yc} 份" if yc is not None else ""
                    lines.append(f"- {cname}｜种子名：{sname}｜{sp} 星贝｜生长约 {gh} 小时{y_txt}")
            lines.append("小提示：plant 不填 plot_index 会自动选第一块空地；water/harvest 不填 plot_index 会批量照料或收获。")
            return "\n".join(lines)

        if act == "plant":
            seed = (seed_name or item_name or "").strip()
            if not seed:
                return "播种需要种子名～请在 seed_name 填种子名（如 小白菜种子、薄荷种子、番茄苗、草莓苗、向日葵种子），可先 list_plots 看种子参考。"
            if p_idx < 0:
                plots = list(we.list_plots() or [])
                empty_idxs = sorted(
                    int(p.get("plot_index", 0) or 0) for p in plots if str(p.get("stage") or "empty") == "empty"
                )
                if not empty_idxs:
                    return "现在 6 块菜畦都种满了，没有空地播种；可以先 harvest 收成熟作物，或先 list_plots 看看。"
                p_idx = empty_idxs[0]
            _ok, msg = we.plant(p_idx, seed)
            return str(msg or "")

        if act == "water":
            if p_idx >= 0:
                _ok, msg = we.water(p_idx)
                return str(msg or "")
            plots = list(we.list_plots() or [])
            non_empty = [p for p in plots if str(p.get("stage") or "empty") != "empty"]
            waterable = [p for p in non_empty if str(p.get("stage") or "") != "ripe"]
            if not non_empty:
                return "菜畦这会儿全是空地，不用浇水；先用 plant 播种吧。"
            if not waterable:
                return "菜畦里的作物都已经成熟啦，不用再浇水，直接 harvest 收获吧！"
            waterable.sort(key=lambda p: int(p.get("plot_index", 0) or 0))
            lines = [f"给 {len(waterable)} 块菜畦浇了一遍水："]
            for p in waterable:
                idx = int(p.get("plot_index", 0) or 0)
                _ok, m = we.water(idx)
                lines.append(f"- 第 {idx} 畦（{p.get('crop_name') or '作物'}）：{m}")
            return "\n".join(lines)

        if act == "harvest":
            if p_idx >= 0:
                _ok, msg = we.harvest(p_idx)
                return str(msg or "")
            plots = list(we.list_plots() or [])
            ripe = [p for p in plots if str(p.get("stage") or "") == "ripe"]
            if not ripe:
                return "现在还没有成熟可收的作物（可用 list_plots 看各菜畦还要多久成熟）。"
            ripe.sort(key=lambda p: int(p.get("plot_index", 0) or 0))
            lines = [f"收获了 {len(ripe)} 块成熟菜畦："]
            for p in ripe:
                idx = int(p.get("plot_index", 0) or 0)
                _ok, m = we.harvest(idx)
                lines.append(f"- 第 {idx} 畦（{p.get('crop_name') or '作物'}）：{m}")
            return "\n".join(lines)

        if act == "list_shop":
            sid = (shop_id or "").strip()
            here = [s for s in (we.shops_here() or []) if isinstance(s, dict)]
            prefix = ""
            if not sid:
                if len(here) == 1:
                    sid = str(here[0].get("shop_id") or "").strip()
                elif len(here) > 1:
                    shop_lines = ["当前这里有这些店可以逛（用 shop_id 指定要看哪一家）："]
                    for s in here:
                        shop_lines.append(f"- {s.get('name')}（shop_id=`{s.get('shop_id')}`）")
                    prefix = "\n".join(shop_lines) + "\n\n"
                    sid = str(here[0].get("shop_id") or "").strip()
                else:
                    all_shops = [s for s in (we.list_shops_all() or []) if isinstance(s, dict)]
                    lines = ["这里附近没有店铺。星湾小镇的商店分布如下（去对应店里才能购买）："]
                    for s in all_shops:
                        lines.append(
                            f"- {s.get('name')}（shop_id=`{s.get('shop_id')}`）｜位置：{s.get('location_id')}｜类型：{s.get('shop_kind') or '杂货'}"
                        )
                    lines.append("小提示：先 world_explore(action='go_to', location_id='集市' 或对应地点)，再 list_shop 看货架；购买用 buy。")
                    return "\n".join(lines)

            info = we.list_shop(sid) or {}
            name = info.get("name") or sid
            lines = [f"【{name}】（shop_id=`{info.get('shop_id') or sid}`）"]
            bi = info.get("buy_interest") or {}
            bi_label = str(bi.get("label") or "").strip() if isinstance(bi, dict) else ""
            if bi_label:
                mult = bi.get("mult") if isinstance(bi, dict) else None
                suffix = f"（收购系数 {mult}）" if mult is not None and str(mult) not in bi_label else ""
                lines.append(f"今日收购热潮：{bi_label}{suffix}")
            items = list(info.get("items") or [])
            if items:
                lines.append("货架商品：")
            else:
                lines.append("这会儿货架上看不到商品。")
            for it in items:
                if not isinstance(it, dict):
                    continue
                dname = it.get("display_name") or it.get("sku")
                sku_s = str(it.get("sku") or "")
                eff = it.get("effective_price", it.get("unit_price"))
                unit = it.get("unit_price", eff)
                if unit is not None and eff is not None and unit != eff:
                    price_txt = f"{eff} 星贝（原价 {unit} → 现价 {eff}）"
                else:
                    price_txt = f"{eff} 星贝"
                stock = it.get("stock", -1)
                stock_txt = "常备" if stock == -1 else f"库存 {stock}"
                lines.append(f"- {dname}（sku: `{sku_s}`）｜{price_txt}｜{stock_txt}")
            lines.append("购买用 action='buy'，sku 填上面的 sku 或商品中文名，portions 填份数。")
            return prefix + "\n".join(lines)

        if act == "buy":
            q = (sku or item_name or "").strip()
            if not q:
                return "购买需要商品名或 sku～请先用 list_shop 看货架，再用 sku（或商品中文名）加 portions 购买。"
            sid = (shop_id or "").strip()
            resolved_sku = self._resolve_shop_sku(we, q, shop_id=sid)
            _ok, msg = we.buy(resolved_sku, shop_id=sid, count=count)
            return str(msg or "")

        if act == "sell":
            target = (target_event_id or item_name or sku or "").strip()
            if not target:
                return "出售需要指定物品～请先用 sell_preview 查看可卖清单，再用 target_event_id（或 item_name 填名称）加 portions 出售。"
            _ok, msg = we.sell(target, portions=count)
            return str(msg or "")

        if act == "sell_preview":
            items = list(we.sell_list_preview(25) or [])
            if not items:
                return "现在还没有适合拿去卖的东西（可以种点菜、做点手作、钓几条鱼或去海边捡贝壳再来）。"
            lines = ["【可出售物品参考（前 25 项）】"]
            for it in items:
                if not isinstance(it, dict):
                    continue
                ref_id = it.get("event_id") or it.get("item_id") or ""
                name = it.get("display_name") or ref_id
                remain = it.get("servings_remaining", "?")
                up = it.get("unit_price", "?")
                reason = str(it.get("reason") or "").strip()
                gift_tag = "（朋友送的）" if it.get("is_gift_item") else ""
                lines.append(f"- {name}{gift_tag}（id: `{ref_id}`）｜剩 {remain} 份｜参考单价 {up} 星贝｜{reason}")
            lines.append("出售用 action='sell'，target_event_id 填上面的 id（或 item_name 填名称），portions 填份数。")
            return "\n".join(lines)

        if act == "wallet":
            w = we.get_wallet() or {}
            bal = int(w.get("balance") or 0)
            allow = int(w.get("allowance_daily") or 0)
            last_date = str(w.get("last_allowance_date") or "").strip()
            today = datetime.fromtimestamp(time.time()).strftime("%Y-%m-%d")
            allow_state = "今日零花钱已到账" if last_date == today else "今日零花钱尚未发放，跨天会自动到账"
            lines = [
                f"小钱包现有 {bal} 星贝，每日零花钱 {allow} 星贝（{allow_state}；最近发放日期：{last_date or '暂无'}）。",
                "最近账目（最多 5 笔）：",
            ]
            entries = list(we.list_ledger(5) or [])
            if not entries:
                lines.append("- 还没有账目记录。")
            for row in entries[:5]:
                if not isinstance(row, dict):
                    continue
                try:
                    hhmm = datetime.fromtimestamp(float(row.get("ts") or time.time())).strftime("%H:%M")
                except Exception:
                    hhmm = "--:--"
                delta = int(row.get("delta") or 0)
                sign_txt = f"+{delta}" if delta >= 0 else f"{delta}"
                label = str(row.get("item_name") or row.get("note") or row.get("kind") or "账目变动").strip()
                note = str(row.get("note") or "").strip()
                if note and note not in label and row.get("item_name"):
                    label = f"{label}（{note}）"
                ba = row.get("balance_after")
                ba_txt = f"（余 {ba} 星贝）" if ba is not None else ""
                lines.append(f"- {hhmm} {sign_txt} 星贝 · {label}{ba_txt}")
            return "\n".join(lines)

        return "暂时处理不了这个集市动作。"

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

        world_layer = "home"
        world_loc_id = ""
        world_loc_name = ""
        world_weather: dict[str, Any] = {}
        try:
            with self.store._lock:
                wrow = self.store._connect().execute(
                    "SELECT layer, location_id, location_name, weather_json FROM world_state WHERE id=1"
                ).fetchone()
            if wrow is not None:
                wd = wrow if isinstance(wrow, dict) else dict(wrow)
                world_layer = str(wd.get("layer") or "home")
                world_loc_id = str(wd.get("location_id") or "")
                world_loc_name = str(wd.get("location_name") or "")
                raw_w = wd.get("weather_json")
                if isinstance(raw_w, dict):
                    world_weather = raw_w
                elif raw_w:
                    try:
                        parsed_w = json.loads(raw_w)
                        if isinstance(parsed_w, dict):
                            world_weather = parsed_w
                    except Exception:
                        world_weather = {}
        except Exception:
            world_layer = "home"

        is_exterior = bool(world_layer and world_layer != "home")
        exterior_line = ""
        if is_exterior:
            w_label = str(
                world_weather.get("weather_label")
                or world_weather.get("weather_zh")
                or world_weather.get("weather")
                or "当地天气"
            ).strip()
            temp_c = world_weather.get("temp_c")
            weather_txt = f"{w_label}（{temp_c}°C）" if temp_c is not None and str(temp_c) != "" else w_label
            light_label = str(world_weather.get("lighting_label") or "").strip()
            ext_parts = [
                f"外景地点：{world_loc_name or '户外景点'}",
                f"当地天气：{weather_txt}",
            ]
            if light_label:
                ext_parts.append(f"光线：{light_label}")
            ext_parts.append("自然光影氛围，真实户外街景风景作背景，不在室内卧室")
            exterior_line = "，".join(ext_parts)

        use_home_scene = bool(include_home_scene) and not is_exterior
        user_extra = _sanitize_untrusted(extra_prompt, 240)
        final_extra = f"{exterior_line} {user_extra}".strip() if exterior_line else user_extra
        scene_prompt = WardrobeEngine.build_scene_prompt(
            wardrobe=wardrobe,
            home=home if use_home_scene else None,
            extra_prompt=final_extra,
            desk_items=desk_items if (use_home_scene and include_desk_props) else None,
            override_outfit=outfit,
            include_outfit=True,
            include_scene=use_home_scene,
            include_props=bool(use_home_scene and include_desk_props),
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

        travel_photo_recorded = False
        if paths and world_layer == "portal_real":
            try:
                src_photo = Path(paths[0])
                if src_photo.is_file():
                    trip_info: dict[str, Any] = {}
                    try:
                        t_obj = self.store.world_engine().get_active_trip()
                        if isinstance(t_obj, dict):
                            trip_info = t_obj
                    except Exception:
                        trip_info = {}
                    trip_id = str(trip_info.get("trip_id") or "").strip()
                    if not trip_id:
                        try:
                            with self.store._lock:
                                trow = self.store._connect().execute(
                                    "SELECT trip_id FROM world_trips WHERE status='active' ORDER BY started_at DESC LIMIT 1"
                                ).fetchone()
                            if trow is not None:
                                td_row = trow if isinstance(trow, dict) else dict(trow)
                                trip_id = str(td_row.get("trip_id") or "").strip()
                        except Exception:
                            trip_id = ""
                    trip_id = (trip_id or "current_trip").replace("..", "_").replace("/", "_").replace("\\", "_")
                    album_dir = Path(self.store.db_path).parent / "travel_media" / trip_id
                    album_dir.mkdir(parents=True, exist_ok=True)
                    dst_photo = album_dir / src_photo.name
                    if src_photo.resolve() != dst_photo.resolve():
                        shutil.copy2(str(src_photo), str(dst_photo))
                    loc_name = (world_loc_name or str(trip_info.get("destination_name") or "") or "旅途中").strip()
                    with self.store._lock:
                        self.store._connect().execute(
                            "INSERT INTO world_travel_notes (note_id, trip_id, location_id, location_name, kind, summary, photo_path, journal_file, ts) "
                            "VALUES (?, ?, ?, ?, 'photo', ?, ?, '', ?)",
                            (
                                make_id("tnote"),
                                trip_id,
                                world_loc_id,
                                loc_name,
                                f"在{loc_name}拍下的旅行照片",
                                str(dst_photo),
                                float(now_ts),
                            ),
                        )
                    travel_photo_recorded = True
            except Exception:
                travel_photo_recorded = False

        base_msg = f"已拍好生活照（穿搭：{outfit.name}｜角落：{HOME_CORNERS.get(home.current_corner, {}).get('name', home.current_corner)}｜天气：{home.weather}），图片将在本轮回复一并发送给对方。"
        if travel_photo_recorded:
            base_msg += "\n这次外景照片也收进了你的旅行手账相册～"
        return True, base_msg, paths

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

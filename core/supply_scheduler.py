from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from .memory_field import MemoryFieldStore
from .models import SupplyRule, make_id
from .nl_interaction import PlatformIdentity, record_parsed_interaction
from .space_gm import SpaceGM


def preset_supply_rules() -> list[SupplyRule]:
    """Optional cozy starter presets (users can import/toggle in WebUI or /habitat supply preset)."""
    now = time.time()
    return [
        SupplyRule(
            rule_id="preset_morning_water",
            title="早间温水与小点心",
            trigger_type="daily_time",
            trigger_value="08:00",
            kind="feed",
            item_key="warm_water_breakfast",
            display_name="一杯温开水配小点心",
            servings=2,
            storable=False,
            location="desk",
            max_stock=2,
            sender_name="小空间补给站",
            note="每天早上的醒神温水",
            enabled=True,
            created_at=now,
        ),
        SupplyRule(
            rule_id="preset_pantry_water",
            title="茶水角瓶装矿泉水补充",
            trigger_type="interval_hours",
            trigger_value="12",
            kind="feed",
            item_key="mineral_water_pack",
            display_name="一提矿泉水",
            servings=6,
            storable=True,
            location="pantry",
            max_stock=8,
            sender_name="小空间补给站",
            note="常备茶水角多份饮用水",
            enabled=True,
            created_at=now,
        ),
        SupplyRule(
            rule_id="preset_pantry_biscuit",
            title="茶水角海盐饼干囤货",
            trigger_type="daily_time",
            trigger_value="15:00",
            kind="feed",
            item_key="sea_salt_biscuits",
            display_name="一罐海盐小饼干",
            servings=5,
            storable=True,
            location="pantry",
            max_stock=8,
            sender_name="小空间补给站",
            note="星澜最爱的耐放咸甜小点心",
            enabled=True,
            created_at=now,
        ),
        SupplyRule(
            rule_id="preset_low_vital_water",
            title="严重口渴自动兜底温水",
            trigger_type="low_vital_fallback",
            trigger_value="hydration<=0.22",
            kind="feed",
            item_key="fallback_warm_water",
            display_name="一壶现烧温水",
            servings=4,
            storable=True,
            location="pantry",
            max_stock=4,
            sender_name="小空间补给站",
            note="避免忙起来长期忘记喂水导致嗓子干透",
            enabled=True,
            created_at=now,
        ),
    ]


def _parse_hhmm(val: str) -> tuple[int, int] | None:
    parts = (val or "").strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except ValueError:
        pass
    return None


def _is_liquid_name(name: str, key: str) -> bool:
    txt = f"{name} {key}".lower()
    return any(w in txt for w in ("水", "茶", "奶", "咖啡", "汤", "汁", "饮", "water", "tea", "milk", "drink"))


class SupplyScheduler:
    """Zero-LLM, zero-chat-spam local scheduled supply & pantry refill engine."""

    def __init__(self, store: MemoryFieldStore, space_gm: SpaceGM) -> None:
        self.store = store
        self.space_gm = space_gm

    def _rule_due(self, rule: SupplyRule, *, now: float) -> tuple[bool, str, str]:
        dt = datetime.fromtimestamp(now)
        today_key = dt.strftime("%Y-%m-%d")

        if rule.trigger_type == "daily_time":
            hhmm = _parse_hhmm(rule.trigger_value)
            if hhmm is None:
                return False, "", "invalid_hhmm"
            if rule.last_fired_date == today_key:
                return False, "", "already_fired_today"
            target_min = hhmm[0] * 60 + hhmm[1]
            cur_min = dt.hour * 60 + dt.minute
            # Fire within [target_min, target_min + 240] so late-night restarts don't trigger breakfast
            if target_min <= cur_min <= target_min + 240:
                return True, f"supply:{rule.rule_id}:{today_key}", "daily_due"
            return False, "", "outside_window"

        if rule.trigger_type == "interval_hours":
            try:
                hours = max(1.0, float(rule.trigger_value or 12))
            except ValueError:
                hours = 12.0
            elapsed = now - (rule.last_fired_at or 0.0)
            if elapsed >= hours * 3600.0:
                bucket = int(now // (hours * 3600.0))
                return True, f"supply:{rule.rule_id}:iv_{bucket}", "interval_due"
            return False, "", "interval_cooldown"

        if rule.trigger_type == "low_vital_fallback":
            # Prevent back-to-back firing within 3 hours
            if rule.last_fired_at > 0 and (now - rule.last_fired_at) < 3 * 3600.0:
                return False, "", "fallback_cooldown"
            phys = self.store.get_physiology()
            spec = (rule.trigger_value or "").lower().replace(" ", "")
            triggered = False
            if "hydration<=" in spec:
                try:
                    thr = float(spec.split("hydration<=", 1)[1])
                    triggered = phys.hydration <= thr
                except ValueError:
                    triggered = phys.hydration <= 0.22
            elif "stomach<=" in spec:
                try:
                    thr = float(spec.split("stomach<=", 1)[1])
                    triggered = phys.stomach_load <= thr
                except ValueError:
                    triggered = phys.stomach_load <= 0.18
            else:
                triggered = phys.hydration <= 0.22 or phys.stomach_load <= 0.15
            if not triggered:
                return False, "", "vitals_ok"
            bucket = int(now // (3 * 3600))
            return True, f"supply:{rule.rule_id}:fb_{bucket}", "low_vital_due"

        return False, "", "unknown_trigger"

    def fire_rule(
        self,
        rule: SupplyRule,
        *,
        now: float | None = None,
        force: bool = False,
        idem_key: str = "",
    ) -> tuple[bool, str]:
        now_ts = float(now if now is not None else time.time())
        today_key = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")

        if rule.kind in {"feed", "mail"}:
            existing_servings = self.store.count_active_servings(
                item_key=rule.item_key,
                display_name=rule.display_name,
            )
            if not force and existing_servings >= max(1, rule.max_stock):
                return False, f"库存已足（{existing_servings}/{rule.max_stock}份），跳过补给"

        ident = PlatformIdentity(
            actor_id="space_supply",
            actor_name=rule.sender_name or "空间小补给",
            group_id="",
            source_umo="space:supply",
            message_id=idem_key or make_id("supmsg"),
            is_group=False,
            is_admin=False,
            trust_tier="system",
        )
        is_ing = rule.location == "ingredient_box" or rule.kind == "ingredient"
        is_liq = False if is_ing else _is_liquid_name(rule.display_name, rule.item_key)
        is_act = rule.kind == "act"
        if is_ing:
            from .crafting import infer_ingredient_tags

            props: dict[str, Any] = {
                "category": "ingredient",
                "tags": infer_ingredient_tags(rule.display_name),
                "temp": "none",
                "portion": "multi" if rule.servings > 1 else "standard",
                "servings_total": max(1, int(rule.servings)),
                "servings_remaining": max(1, int(rule.servings)),
                "storable": True,
                "sensory": rule.note or f"{rule.sender_name}按时补充进原料箱的{rule.display_name}",
                "freshness_half_life_sec": 30 * 86400,
            }
            affordances = ["craft", "inspect"]
            hint = "none"
            loc = "ingredient_box"
            act_kind = "feed"
        else:
            props = {
                "temp": "warm" if (not is_act and not rule.storable) else "none",
                "portion": "multi" if rule.servings > 1 else "standard",
                "servings_total": max(1, int(rule.servings)),
                "servings_remaining": max(1, int(rule.servings)),
                "storable": bool(rule.storable),
                "sensory": rule.note or f"{rule.sender_name}按时放好的{rule.display_name}",
                "freshness_half_life_sec": (14 * 86400) if rule.storable else 7200,
            }
            affordances = (
                ["acknowledge"]
                if is_act
                else (
                    ["place", "store", "inspect"]
                    if rule.kind == "mail"
                    else (
                        ["drink", "store_pantry", "leave_on_desk"]
                        if is_liq
                        else ["eat", "store_pantry", "leave_on_desk"]
                    )
                )
            )
            hint = "head_pat" if is_act else ("hydration" if is_liq else "warm_food")
            loc = "pantry" if (rule.location == "pantry" or (rule.storable and rule.kind == "feed")) else "desk"
            act_kind = rule.kind

        created, eid = record_parsed_interaction(
            self.space_gm,
            identity=ident,
            act_kind=act_kind,
            display_name=rule.display_name,
            item_key=rule.item_key,
            raw_text=rule.note or f"[定时空间补给] {rule.title}：{rule.display_name}",
            physical_props=props,
            affordances=affordances,
            physiology_hint=hint,
            source_channel="supply_scheduler",
            location=loc,
            idempotency_key=idem_key or make_id("idem_sup"),
            now=now_ts,
        )
        # Routine ingredient_box or pantry stock replenishment isn't a pending peer letter
        if created and loc in {"ingredient_box", "pantry", "dimension_vault"}:
            self.store.consume_event(eid, action="stocked", note="定时补给自动入库", now=now_ts)
        self.store.mark_supply_rule_fired(rule.rule_id, date_key=today_key, fired_at=now_ts)
        if not created:
            return False, f"幂等跳过：{eid}"
        return True, f"已补给「{rule.display_name}」（{rule.servings}份 → {loc}，{eid}）"

    def tick(self, *, now: float | None = None) -> list[str]:
        now_ts = float(now if now is not None else time.time())
        fired_msgs: list[str] = []
        for rule in self.store.list_supply_rules(enabled_only=True):
            due, idem_key, _ = self._rule_due(rule, now=now_ts)
            if not due:
                continue
            ok, msg = self.fire_rule(rule, now=now_ts, force=False, idem_key=idem_key)
            if ok:
                fired_msgs.append(f"{rule.title}: {msg}")
        return fired_msgs

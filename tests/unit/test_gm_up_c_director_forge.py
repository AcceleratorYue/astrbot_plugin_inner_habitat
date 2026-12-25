"""Offline unit tests for GM Upgrade Pack C (director + forge workshop) and replay sandbox params.

Zero LLM calls; external network sockets blocked. Temporary custom datapack files are always cleaned up.
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.gm_sandbox import CounterfactualSandbox, WorldCausalDirector  # noqa: E402
from core.item_bridge import DATA_PACK_DIR, ComponentItemBridge  # noqa: E402
from core.item_components import ItemComponentRegistry, find_datapack_item_by_name  # noqa: E402
from core.item_recipes import CraftInput, plan_craft  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, DynamicsParams, SpaceEvent  # noqa: E402

_PREV_CONNECT = None


def setUpModule() -> None:
    global _PREV_CONNECT
    _PREV_CONNECT = socket.socket.connect

    def _guard(self, address):
        if isinstance(address, tuple) and str(address[0]) in ("127.0.0.1", "localhost", "::1"):
            return _PREV_CONNECT(self, address)
        raise RuntimeError(f"BLOCKED outbound socket in gm forge/director tests: {address!r}")

    socket.socket.connect = _guard


def tearDownModule() -> None:
    global _PREV_CONNECT
    if _PREV_CONNECT is not None:
        socket.socket.connect = _PREV_CONNECT
        _PREV_CONNECT = None


def _disk_official_ids() -> set[str]:
    reg = ItemComponentRegistry()
    reg.load_directory(DATA_PACK_DIR)
    return {iid for iid in reg.all_ids() if not iid.startswith("ihh:custom_")}


class TestGMUpCDirectorForge(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="ihh_gm_up_c_")
        self.store = MemoryFieldStore(Path(self.td.name) / "habitat.db")
        self.bridge = self.store.component_bridge()
        self._forged_ids: set[str] = set()
        self._official_ids_before = _disk_official_ids()
        self._pre_def_files = set((DATA_PACK_DIR / "definitions" / "custom").glob("*.json")) if (DATA_PACK_DIR / "definitions" / "custom").is_dir() else set()
        self._pre_rec_files = set((DATA_PACK_DIR / "recipes" / "custom").glob("*.json")) if (DATA_PACK_DIR / "recipes" / "custom").is_dir() else set()

    def tearDown(self) -> None:
        try:
            for iid in sorted(self._forged_ids):
                try:
                    self.bridge.remove_custom_component_item(iid)
                except Exception:
                    pass
            # Sweep any leftover test-created files under custom/ (never pre-existing ones)
            for d, pre in (
                (DATA_PACK_DIR / "definitions" / "custom", self._pre_def_files),
                (DATA_PACK_DIR / "recipes" / "custom", self._pre_rec_files),
            ):
                if d.is_dir():
                    for f in d.glob("*.json"):
                        if f not in pre and f.name.startswith("custom_"):
                            try:
                                f.unlink()
                            except OSError:
                                pass
                    try:
                        if not any(d.iterdir()):
                            d.rmdir()
                    except OSError:
                        pass
            try:
                self.bridge.reload_datapacks()
            except Exception:
                pass
        finally:
            self.store.close()
            self.td.cleanup()

        self.assertEqual(_disk_official_ids(), self._official_ids_before, "官方物品定义集合发生漂移")

    def _seed_item(
        self,
        store: MemoryFieldStore,
        *,
        event_id: str,
        item_id: str,
        item_key: str,
        display_name: str,
        actor_id: str = "self",
        actor_name: str = "星澜",
        servings: int = 2,
        location: str = "desk",
        ts: float,
        kind: str = "self",
    ) -> None:
        ev = SpaceEvent(
            event_id=event_id,
            ts=ts,
            kind=kind,
            actor_id=actor_id,
            actor_name=actor_name,
            source_umo="space:craft" if actor_id == "self" else f"napcat:FriendMessage:{actor_id}",
            trust_tier="self" if actor_id == "self" else "member",
            item_key=item_key,
            display_name=display_name,
            payload={},
            idempotency_key=f"idem_{event_id}",
        )
        store.record_space_event(
            ev,
            create_item={
                "item_id": item_id,
                "physical_props": {"servings_total": servings, "servings_remaining": servings},
                "location": location,
            },
        )

    def _add_provenance(
        self,
        bridge: ComponentItemBridge,
        *,
        stack_uid: str,
        origin_actor_id: str,
        origin_name: str,
        origin_kind: str,
        received_at: float,
        qty: int = 2,
    ) -> None:
        with bridge.store._lock:
            conn = bridge.store._connect()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                bridge.add_provenance_batch_conn(
                    conn,
                    stack_uid=stack_uid,
                    origin_actor_id=origin_actor_id,
                    origin_name=origin_name,
                    origin_kind=origin_kind,
                    source_umo=f"napcat:FriendMessage:{origin_actor_id}",
                    received_at=received_at,
                    qty=qty,
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    # ------------------------------------------------------------------
    # 1. craft_pack event_id prefix fix
    # ------------------------------------------------------------------
    def test_01_craft_pack_event_id_keeps_evpack_prefix(self) -> None:
        now = time.time()
        self._seed_item(
            self.store,
            event_id="ev_lemon_seed_1",
            item_id="itm_lemon_1",
            item_key="ihh:lemon_fruit",
            display_name="柠檬",
            actor_id="giver_x",
            actor_name="阿橘",
            servings=4,
            ts=now - 60.0,
            kind="feed",
        )
        ev_ids: list[str] = []
        for i in range(2):
            ok, msg, meta = self.bridge.craft_pack(
                "ihh:mix_honey_lemon_iced_drink",
                now=now + 10.0 + i,
                merge_output=False,
            )
            self.assertTrue(ok, msg)
            produced_uid = str(meta.get("stack_uid") or "")
            conn = self.store._connect()
            row = conn.execute("SELECT * FROM items_state WHERE item_id=?", (produced_uid,)).fetchone()
            self.assertIsNotNone(row)
            eid = str(row["event_id"] or "")
            self.assertTrue(eid.startswith("evpack_"), f"事件 ID 未保留 evpack_ 前缀: {eid!r}")
            self.assertEqual(eid.split("_")[0], "evpack")
            self.assertTrue(any(ch.isalpha() for ch in eid), f"事件 ID 缺少字母前缀: {eid!r}")
            sev = conn.execute("SELECT event_id FROM space_events WHERE event_id=?", (eid,)).fetchone()
            self.assertIsNotNone(sev, "space_events 与 items_state 的 event_id 不一致")
            ev_ids.append(eid)
        self.assertNotEqual(ev_ids[0], ev_ids[1], "两次 craft_pack 生成了相同 event_id")

    # ------------------------------------------------------------------
    # 2. forge_custom_component_item full lifecycle + shared name lookup
    # ------------------------------------------------------------------
    def test_02_forge_custom_item_full_lifecycle(self) -> None:
        reg0 = self.bridge.get_registry()
        # ID normalization rules
        self.assertEqual(self.bridge.normalize_custom_item_id("ihh:custom_foo"), "ihh:custom_foo")
        self.assertEqual(self.bridge.normalize_custom_item_id("osmanthus_tangyuan"), "ihh:custom_osmanthus_tangyuan")
        self.assertEqual(self.bridge.normalize_custom_item_id("custom_bar"), "ihh:custom_bar")
        h_cn = self.bridge.normalize_custom_item_id("桂花酒酿小圆子")
        self.assertTrue(h_cn.startswith("ihh:custom_u") and len(h_cn) == len("ihh:custom_u") + 10, h_cn)

        display_name = "测试桂花酒酿星河盏"
        params = {
            "display_name": display_name,
            # Intentionally omit item_id -> exercise Chinese hash-slug fallback branch
            "components": {
                "ihh:food": {"nutrition": 0.22, "saturation": 0.18, "eat_seconds": 2.4, "can_always_eat": False},
                "ihh:pharma": {
                    "pk": {"satiety": 0.22, "sugar": 0.14, "warm_comfort": 0.26},
                    "direct_effects": [],
                },
                "ihh:lore": ["酒酿微甜，桂花香在尾调慢慢散开"],
                "ihh:tags": ["food:sweet"],
                "ihh:flavor_profile": {"sweet": 0.65, "subtitle": "桂花蜜香"},
                "ihh:rarity": "uncommon",
            },
            "recipe": {
                "type": "craft",  # also exercises craft -> shapeless mapping
                "ingredients": [
                    {"tag": "food:sweet", "count": 2},
                    {"item": "ihh:milk", "count": 1},
                ],
                "result_count": 2,
            },
        }
        self.assertIsNotNone(reg0.get("ihh:milk"), "官方牛奶 ihh:milk 不在注册表中")
        self.assertGreater(len(reg0.items_in_tag("food:sweet")), 0, "官方标签 food:sweet 下无物品")

        ok_v, reason_v = self.bridge.validate_custom_component_spec(params)
        self.assertTrue(ok_v, reason_v)

        try:
            ok, msg, meta = self.bridge.forge_custom_component_item(params)
            self.assertTrue(ok, msg)
            item_id = str(meta["item_id"])
            self._forged_ids.add(item_id)
            slug = str(meta["slug"])
            recipe_id = str(meta["recipe_id"])
            self.assertTrue(item_id.startswith("ihh:custom_u"), item_id)
            self.assertEqual(recipe_id, f"ihh:custom_recipe_{slug}")
            self.assertIn(display_name, msg)
            self.assertIn("配方", msg)

            # Registry + files on disk
            d_on_disk = self.bridge.get_registry().get(item_id)
            self.assertIsNotNone(d_on_disk)
            self.assertEqual(d_on_disk.default_components["ihh:item_name"], display_name)
            self.assertEqual(d_on_disk.default_components["ihh:max_stack_size"], 16)

            def_file = DATA_PACK_DIR / "definitions" / "custom" / f"{slug}.json"
            rec_file = DATA_PACK_DIR / "recipes" / "custom" / f"{slug}.json"
            self.assertTrue(def_file.is_file())
            self.assertTrue(rec_file.is_file())
            check_reg = ItemComponentRegistry()
            self.assertEqual(check_reg.load_definitions_file(def_file), 1)
            self.assertIsNotNone(check_reg.get(item_id))

            # RecipeBook + plan_craft with real matching ingredient stacks
            rb = self.bridge.get_recipe_book()
            rec_entry = rb.get(recipe_id)
            self.assertIsNotNone(rec_entry)
            self.assertEqual(rec_entry.result_item, item_id)
            self.assertEqual(rec_entry.result_count, 2)
            self.assertEqual(rec_entry.type, "shapeless")

            sweet_ids = sorted(self.bridge.get_registry().items_in_tag("food:sweet"))
            sweet_st = self.bridge.get_registry().create_stack(sweet_ids[0], count=6)
            milk_st = self.bridge.get_registry().create_stack("ihh:milk", count=4)
            plan = plan_craft(
                rec_entry,
                [CraftInput(ref="st_sweet", stack=sweet_st), CraftInput(ref="st_milk", stack=milk_st)],
                self.bridge.get_registry(),
            )
            self.assertTrue(plan.ok, f"plan_craft 未通过: {plan.reason}")
            self.assertIsNotNone(plan.result)
            self.assertEqual(plan.result.item_id, item_id)
            self.assertEqual(plan.result.count, 2)

            # Shared mtime registry name match (registry=None -> get_shared_datapack_registry)
            found_dp = find_datapack_item_by_name(display_name)
            self.assertIsNotNone(found_dp, "共享 mtime 注册表 find_datapack_item_by_name 未找到新造物")
            self.assertEqual(found_dp.item_id, item_id)

            # Overwrite=False guard; default overwrite=True update
            ok_no_ov, _, _ = self.bridge.forge_custom_component_item({**params, "overwrite": False})
            self.assertFalse(ok_no_ov)
            params2 = json.loads(json.dumps(params, ensure_ascii=False))
            params2["components"]["ihh:lore"] = ["重新锻造后的新手记"]
            ok_upd, msg_upd, meta_upd = self.bridge.forge_custom_component_item(params2)
            self.assertTrue(ok_upd, msg_upd)
            self.assertEqual(meta_upd["item_id"], item_id)
            self.assertEqual(self.bridge.get_registry().get(item_id).default_components["ihh:lore"], ["重新锻造后的新手记"])

            # Explicit Chinese item_id also maps to stable hash slug
            p_cn = {
                "item_id": "桂花酒酿小圆子自制",
                "display_name": "测试桂花酒酿小圆子",
                "components": {"ihh:item_name": "测试桂花酒酿小圆子", "ihh:lore": "暖乎乎"},
            }
            ok2, msg2, meta2 = self.bridge.forge_custom_component_item(p_cn)
            self.assertTrue(ok2, msg2)
            self._forged_ids.add(meta2["item_id"])
            self.assertTrue(meta2["item_id"].startswith("ihh:custom_u"))
            self.assertEqual(meta2["recipe_id"], "")
            rm2_ok, _ = self.bridge.remove_custom_component_item(meta2["item_id"])
            self.assertTrue(rm2_ok)
            self.assertIsNone(self.bridge.get_registry().get(meta2["item_id"]))

            # Remove primary item and verify registry / recipe book / files / shared lookup all clean
            rm_ok, rm_msg = self.bridge.remove_custom_component_item(item_id)
            self.assertTrue(rm_ok, rm_msg)
            self.assertIsNone(self.bridge.get_registry().get(item_id), "移除后 registry 仍含自定义物品")
            self.assertIsNone(self.bridge.get_recipe_book().get(recipe_id), "移除后 recipe book 仍含自定义配方")
            self.assertFalse(def_file.exists())
            self.assertFalse(rec_file.exists())
            found_after = find_datapack_item_by_name(display_name)
            self.assertTrue(found_after is None or found_after.item_id != item_id)
            self._forged_ids.discard(item_id)
        finally:
            for iid in list(self._forged_ids):
                self.bridge.remove_custom_component_item(iid)

    # ------------------------------------------------------------------
    # 3. Deletion guard & invalid component/recipe validation
    # ------------------------------------------------------------------
    def test_03_remove_guard_and_invalid_spec_rejections(self) -> None:
        ok_rm, reason_rm = self.bridge.remove_custom_component_item("ihh:milk")
        self.assertFalse(ok_rm)
        self.assertIn("非自定义物品", reason_rm)
        self.assertIsNotNone(self.bridge.get_registry().get("ihh:milk"))

        ok_rm2, _ = self.bridge.remove_custom_component_item("ihh:custom_u0000000000")
        self.assertTrue(ok_rm2)  # idempotent

        base = {
            "display_name": "测试校验小物",
            "components": {"ihh:lore": ["一行手记"]},
        }
        bad_cases: list[dict] = [
            {**base, "display_name": ""},
            {**base, "display_name": "长" * 41},
            {**base, "components": {}},
            {**base, "components": "ihh:food"},
            {**base, "components": {"ihh:totally_unknown_comp_xyz": {"a": 1}}},
            {**base, "components": {"ihh:max_stack_size": -3}},
            {**base, "components": {"ihh:max_stack_size": 0}},
            {**base, "components": {"ihh:max_damage": 0}},
            {**base, "components": {"ihh:damage": -1}},
            {**base, "components": {"ihh:rarity": "mythic_custom"}},
            {**base, "components": {"ihh:food": "not_a_dict"}},
            {**base, "components": {"ihh:custom_data": {"sender_name": "阿橘"}}},
            {**base, "recipe": {}},
            {**base, "recipe": {"ingredients": [{"item": "ihh:milk", "count": 1}], "result_count": 0}},
            {**base, "recipe": {"ingredients": [{"item": "ihh:milk", "count": 1}], "result_count": 65}},
            {**base, "recipe": {"ingredients": [{"item": "ihh:milk", "count": 0}]}},
            {**base, "recipe": {"ingredients": [{"item": "ihh:milk", "count": True}]}},
            {**base, "recipe": {"ingredients": [{}]}},
            {**base, "recipe": {"ingredients": [{"item": "ihh:not_in_registry_999", "count": 1}]}},
            {**base, "recipe": {"ingredients": [{"item": "milk", "count": 1}]}},
            {**base, "recipe": {"type": "unknown_type_xyz", "ingredients": [{"tag": "food:sweet"}]}},
            {
                **base,
                "item_id": "self_ref_probe",
                "recipe": {"ingredients": [{"item": "ihh:custom_self_ref_probe", "count": 1}]},
            },
        ]
        for idx, case in enumerate(bad_cases):
            ok_v, reason = self.bridge.validate_custom_component_spec(case)
            self.assertFalse(ok_v, f"bad case #{idx} 未被拒绝: {case!r}")
            self.assertIsInstance(reason, str)
            self.assertTrue(reason)

        # Valid mc:* alias for food should normalize and pass (without recipe)
        ok_alias, reason_alias = self.bridge.validate_custom_component_spec({
            "display_name": "测试别名组件",
            "components": {"mc:food": {"nutrition": 0.1}, "minecraft:max_stack_size": 8},
        })
        self.assertTrue(ok_alias, reason_alias)

    def test_03b_forge_failure_restores_previous_custom_files(self) -> None:
        params1 = {
            "item_id": "rollback_probe_item",
            "display_name": "测试回滚保护甜点",
            "components": {"ihh:lore": ["原版手记"]},
            "recipe": {"ingredients": [{"item": "ihh:milk", "count": 1}], "result_count": 1},
        }
        ok1, msg1, meta1 = self.bridge.forge_custom_component_item(params1)
        self.assertTrue(ok1, msg1)
        item_id = meta1["item_id"]
        self._forged_ids.add(item_id)
        slug = meta1["slug"]
        def_file = DATA_PACK_DIR / "definitions" / "custom" / f"{slug}.json"
        orig_bytes = def_file.read_bytes()

        orig_reload = self.bridge.reload_datapacks
        calls = {"n": 0}

        def _flaky_reload():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("模拟首次热重载异常")
            return orig_reload()

        self.bridge.reload_datapacks = _flaky_reload  # type: ignore[method-assign]
        try:
            params2 = dict(params1)
            params2["components"] = {"ihh:lore": ["不应残留的新手记"]}
            ok2, msg2, meta2 = self.bridge.forge_custom_component_item(params2)
            self.assertFalse(ok2)
            self.assertIn("回滚", msg2)
            self.assertEqual(meta2, {})
            self.assertEqual(def_file.read_bytes(), orig_bytes)
            self.assertEqual(self.bridge.get_registry().get(item_id).default_components["ihh:lore"], ["原版手记"])
        finally:
            self.bridge.reload_datapacks = orig_reload  # type: ignore[method-assign]

    # ------------------------------------------------------------------
    # 4. Director gift echo, craft evpack_ recognition, diversity & daily cap
    # ------------------------------------------------------------------
    def test_04_director_gift_echo_deterministic_and_dedup(self) -> None:
        now = time.time()
        today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        self.store.touch_relation_on_chat(actor_id="aju_001", actor_name="阿橘", ts=now - 600.0)
        self._seed_item(
            self.store,
            event_id="ev_gift_aju_001",
            item_id="itm_gift_aju_001",
            item_key="osmanthus_wulong_cake",
            display_name="桂花乌龙酥",
            actor_id="aju_001",
            actor_name="阿橘",
            servings=2,
            ts=now - 3600.0,
            kind="feed",
        )
        self._add_provenance(
            self.bridge,
            stack_uid="itm_gift_aju_001",
            origin_actor_id="aju_001",
            origin_name="阿橘",
            origin_kind="gift",
            received_at=now - 3600.0,
            qty=2,
        )

        notes1 = WorldCausalDirector.tick(self.store, now=now)
        self.assertEqual(len(notes1), 1, f"期望只触发收礼回响 1 条念头，实际: {notes1}")
        self.assertIn("阿橘", notes1[0])
        self.assertIn("桂花乌龙酥", notes1[0])

        conn = self.store._connect()
        rows = conn.execute("SELECT * FROM thought_pool WHERE source='director'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0]["target_actor_id"]), "aju_001")
        self.assertEqual(str(rows[0]["source_event_id"]), "ev_gift_aju_001")
        self.assertEqual(str(rows[0]["content"]), notes1[0])
        self.assertEqual(self.store.get_runtime_meta(f"director_spark_count:{today}"), "1")

        # Second tick same day: dedup + no repeated source kind / text
        notes2 = WorldCausalDirector.tick(self.store, now=now + 120.0)
        self.assertEqual(notes2, [])
        cnt = int(conn.execute("SELECT COUNT(*) FROM thought_pool WHERE source='director'").fetchone()[0])
        self.assertEqual(cnt, 1)

        # Even if legacy last_spark_date meta is cleared manually, source_event_id idempotency still blocks repeat
        self.store.set_runtime_meta("director_last_spark_date", "")
        self.assertEqual(WorldCausalDirector.tick(self.store, now=now + 300.0), [])

    def test_04b_director_evpack_craft_rotation_weather_and_daily_cap_two(self) -> None:
        now = time.time()
        today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        st = MemoryFieldStore(Path(self.td.name) / "director_b.db")
        try:
            bridge = st.component_bridge()
            st.touch_relation_on_chat(actor_id="u_vc", actor_name="维C", ts=now - 500.0)
            st.calibrate_relation("u_vc", pinned_min_stage="偏爱", now=now)
            st.touch_relation_on_chat(actor_id="u_xm", actor_name="小满", ts=now - 3000.0)
            st.calibrate_relation("u_xm", pinned_min_stage="挚友", now=now)

            # evpack_ self-made warm drink (satisfies craft_share AND warm drink hint for weather_warm)
            self._seed_item(
                st,
                event_id="evpack_test_1",
                item_id="itm_craft_evpack_1",
                item_key="ihh:hot_cocoa_milk_drink",
                display_name="热可可牛奶",
                actor_id="self",
                actor_name="星澜",
                servings=2,
                ts=now - 1800.0,
                kind="self",
            )
            # Gift item from 阿橘 (gift echo candidate)
            self._seed_item(
                st,
                event_id="ev_gift_b_2",
                item_id="itm_gift_b_2",
                item_key="star_shelf_decor",
                display_name="星砂贝壳小夜灯",
                actor_id="aju_b",
                actor_name="阿橘",
                servings=1,
                ts=now - 7200.0,
                kind="feed",
            )
            st.touch_relation_on_chat(actor_id="aju_b", actor_name="阿橘", ts=now - 9000.0)
            with st._lock:
                conn = st._connect()
                conn.execute("BEGIN IMMEDIATE;")
                bridge.add_provenance_batch_conn(
                    conn, stack_uid="itm_gift_b_2", origin_actor_id="aju_b", origin_name="阿橘",
                    origin_kind="gift", source_umo="napcat:FriendMessage:aju_b", received_at=now - 7200.0, qty=1,
                )
                conn.execute("COMMIT;")

            # Stored cold weather snapshot (-3°C)
            st.set_runtime_meta(
                "weather_cache_json",
                json.dumps({"temp_c": -3.0, "weather_label": "小雪", "city_label": "星海湾", "source": "open_meteo", "updated_at": now}, ensure_ascii=False),
            )

            notes1 = WorldCausalDirector.tick(st, now=now)
            self.assertEqual(len(notes1), 2, f"期望同日一次投递 2 条不同来源类型念头，实际: {notes1}")
            self.assertEqual(len(set(notes1)), 2, "两条念头文本重复")
            self.assertEqual(st.get_runtime_meta(f"director_spark_count:{today}"), "2")
            conn = st._connect()
            d_rows = conn.execute("SELECT * FROM thought_pool WHERE source='director'").fetchall()
            self.assertEqual(len(d_rows), 2)
            # At least craft or gift is present, and craft text matches evpack_ item
            all_texts = " | ".join(str(r["content"]) for r in d_rows)
            self.assertTrue(("热可可牛奶" in all_texts) or ("阿橘" in all_texts))

            # Cap = 2 for same day even on later tick; nothing new spawned
            self.assertEqual(WorldCausalDirector.tick(st, now=now + 600.0), [])
            cnt_after = int(conn.execute("SELECT COUNT(*) FROM thought_pool WHERE source='director'").fetchone()[0])
            self.assertEqual(cnt_after, 2)

            # Peer rotation helper does not fixate on a single peer across different seeds
            rels = st.get_all_relations()
            fav_peers = [(aid, info) for aid, info in rels.items() if aid in {"u_vc", "u_xm"}]
            chosen = {
                WorldCausalDirector._pick_rotating_peer(fav_peers, now_ts=now, seed_text=f"seed_{i}")[0]
                for i in range(24)
            }
            self.assertEqual(chosen, {"u_vc", "u_xm"}, "目标亲友选择没有发生轮换")
        finally:
            st.close()

    # ------------------------------------------------------------------
    # 5. CounterfactualSandbox replay with real baseline & 3-layer metrics
    # ------------------------------------------------------------------
    def test_05_replay_sandbox_real_baseline_and_three_layer_metrics(self) -> None:
        now = time.time()
        with self.store._lock:
            conn = self.store._connect()
            base_ts = now - 3600.0 * 30.0
            for i in range(24):
                # Alternate positive/caring and strained blocks to exercise dominant switches & overload
                direction = ("care", "approach", "curious")[i % 3] if (i // 4) % 2 == 0 else ("irritated", "guard")[i % 2]
                payload = {
                    "salient_concerns": [
                        {
                            "target_ref": "other",
                            "concern": f"回放测试事件 {i}",
                            "direction": direction,
                            "persistence": "lingering",
                            "anchor": "sandbox_test",
                            "evidence_type": "clear_utterance",
                        }
                    ],
                    "stage1_observation": "测试回放",
                    "kept_silent": False,
                }
                conn.execute(
                    """
                    INSERT INTO affect_audit
                    (ts, run_id, umo, turn_seq, base_state_version, accepted, evidence_mode, payload_json)
                    VALUES (?, ?, ?, ?, ?, 1, 'cot', ?)
                    """,
                    (
                        base_ts + i * 900.0,
                        f"run_sim_{i}",
                        "napcat:FriendMessage:sim_u1",
                        i + 1,
                        i,
                        json.dumps(payload, ensure_ascii=False),
                    ),
                )

        cfg = {"slow_alpha": 0.42, "hysteresis_threshold": 0.61}
        before_ver = self.store.get_committed_snapshot().state_version
        res = CounterfactualSandbox.replay_recent(
            self.store,
            limit=30,
            baseline_half_life_hours=24.0,
            min_dominant_dwell_sec=60.0,
            dominant_hysteresis_gap=0.3,
            soft_cap_fast_level=1.5,
            overload_threshold=0.05,
            overload_release_threshold=0.03,
            config=cfg,
        )
        self.assertEqual(res["turns_replayed"], 24)
        self.assertIn("baseline_source", res)
        self.assertIsInstance(res["baseline_source"], str)
        self.assertTrue(res["baseline_source"])
        self.assertIn("config", res["baseline_source"])

        # Baseline honors config mapping, not hardcoded DynamicsParams()
        dp_default = DynamicsParams()
        self.assertAlmostEqual(float(res["baseline_params"]["slow_alpha"]), 0.42, places=6)
        self.assertAlmostEqual(float(res["baseline_params"]["hysteresis_threshold"]), 0.61, places=6)
        self.assertAlmostEqual(float(res["baseline_params"]["baseline_half_life_sec"]), dp_default.baseline_half_life_sec, places=3)
        # Candidate applies new overrides on top of real baseline; untouched params stay consistent
        self.assertAlmostEqual(float(res["candidate_params"]["baseline_half_life_sec"]), 24.0 * 3600.0, places=3)
        self.assertAlmostEqual(float(res["candidate_params"]["min_dominant_dwell_sec"]), 60.0, places=6)
        self.assertAlmostEqual(float(res["candidate_params"]["dominant_hysteresis_gap"]), 0.3, places=6)
        self.assertAlmostEqual(float(res["candidate_params"]["soft_cap_fast_level"]), 1.5, places=6)
        self.assertAlmostEqual(float(res["candidate_params"]["overload_threshold"]), 0.05, places=6)
        self.assertAlmostEqual(float(res["candidate_params"]["overload_release_threshold"]), 0.03, places=6)
        self.assertAlmostEqual(
            float(res["candidate_params"]["slow_half_life_sec"]),
            float(res["baseline_params"]["slow_half_life_sec"]),
            places=3,
        )
        self.assertAlmostEqual(
            float(res["candidate_params"]["debt_half_life_sec"]),
            dp_default.debt_half_life_sec,
            places=3,
        )

        for side in ("baseline", "candidate"):
            sub = res[side]
            self.assertIn("dominant_switches", sub)
            self.assertIn("overload_turns", sub)
            self.assertIn("final_baseline_mood", sub)
            self.assertIsInstance(sub["dominant_switches"], int)
            self.assertIsInstance(sub["overload_turns"], int)
            self.assertGreaterEqual(sub["dominant_switches"], 0)
            self.assertGreaterEqual(sub["overload_turns"], 0)
            self.assertIsInstance(sub["final_baseline_mood"], dict)
            self.assertTrue(sub["final_baseline_mood"])
            for v in sub["final_baseline_mood"].values():
                self.assertAlmostEqual(v, round(float(v), 3), places=6)

        self.assertIsInstance(res["diff_summary"], str)
        for kw in ("正向外显率", "过载轮次", "主导情绪切换次数"):
            self.assertIn(kw, res["diff_summary"])

        # SSOT snapshot version unchanged
        self.assertEqual(self.store.get_committed_snapshot().state_version, before_ver)

        # config=None falls back to store.guard_config and labels baseline_source accordingly
        self.store.guard_config = {"slow_alpha": 0.51}
        res_guard = CounterfactualSandbox.replay_recent(self.store, limit=10)
        self.assertAlmostEqual(float(res_guard["baseline_params"]["slow_alpha"]), 0.51, places=6)
        self.assertIn("guard_config", res_guard["baseline_source"])

        # Empty store returns graceful result with baseline_source
        with tempfile.TemporaryDirectory() as td2:
            st_empty = MemoryFieldStore(Path(td2) / "empty.db")
            try:
                res_e = CounterfactualSandbox.replay_recent(st_empty, limit=10)
                self.assertEqual(res_e["turns_replayed"], 0)
                self.assertIn("baseline_source", res_e)
            finally:
                st_empty.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

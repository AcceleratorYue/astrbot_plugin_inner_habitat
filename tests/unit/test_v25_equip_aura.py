"""纯离线单元测试：Curios 穿戴、衣橱叠穿、穿戴属性汇总与展示槽光环聚合（不 import astrbot）。"""
from __future__ import annotations

import copy
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))


class _SocketHardBlock:
    """Hard socket blocker (raises AssertionError on any outbound connect/create_connection)."""

    def __init__(self) -> None:
        self._orig_connect = None
        self._orig_connect_ex = None
        self._orig_create_connection = None

    def __enter__(self):
        self._orig_connect = socket.socket.connect
        self._orig_connect_ex = socket.socket.connect_ex
        self._orig_create_connection = socket.create_connection

        def _forbid(*args, **kwargs):
            raise AssertionError(f"HARD NETWORK BLOCK in test_v25_equip_aura: {args!r} {kwargs!r}")

        socket.socket.connect = _forbid
        socket.socket.connect_ex = _forbid
        socket.create_connection = _forbid
        return self

    def __exit__(self, exc_type, exc, tb):
        socket.socket.connect = self._orig_connect
        socket.socket.connect_ex = self._orig_connect_ex
        socket.create_connection = self._orig_create_connection
        return False


with _SocketHardBlock():
    from core.item_catalog import SubstanceMetabolismEngine
    from core.item_components import ItemComponentRegistry, ItemDefinition, ItemStack
    from core.item_equip import (
        DEFAULT_SLOT_CONFIG,
        AuraSource,
        EquippedRef,
        EquipResult,
        EquipState,
        compute_active_auras,
        compute_wearable_stats,
        equip_stack,
        load_slot_config,
        route_equip_slots,
        unequip_stack,
    )

SLOTS_JSON_PATH = PLUGIN_ROOT / "data/item_components/curios/slots.json"


def _stack(
    item_id: str,
    *,
    name: str | None = None,
    equippable: dict | None = None,
    clo: float | None = None,
    waterproof: float | None = None,
    windproof: float | None = None,
    attrs: list[dict] | None = None,
    layer: dict | None = None,
    aura: dict | None = None,
    placed_slot: str | None = None,
    custom_name: str | None = None,
) -> ItemStack:
    patch: dict = {}
    if name is not None:
        patch["ihh:item_name"] = name
    if custom_name is not None:
        patch["ihh:custom_name"] = custom_name
    if equippable is not None:
        patch["ihh:equippable"] = equippable
    if clo is not None or waterproof is not None or windproof is not None:
        thermal: dict = {}
        if clo is not None:
            thermal["clo"] = clo
        if waterproof is not None:
            thermal["waterproof"] = waterproof
        if windproof is not None:
            thermal["windproof"] = windproof
        patch["ihh:thermal_insulation"] = thermal
    if attrs is not None:
        patch["ihh:attribute_modifiers"] = attrs
    if layer is not None:
        patch["ihh:wardrobe_layer"] = layer
    if aura is not None:
        patch["ihh:mood_aura"] = aura
    if placed_slot is not None:
        patch["ihh:placed_slot"] = placed_slot
    return ItemStack(item_id=item_id, patch=patch)


def _sample_aura(group: str = "sleep_calm", strength: float = 1.2, effect_id: str | None = None, **overrides) -> dict:
    base = {
        "group": group,
        "effect_id": effect_id if effect_id is not None else f"aura_{group}",
        "name": "海盐香薰宁神",
        "icon": "🌙",
        "category": "positive",
        "cue": "小夜灯的淡香在屋里静静散开，呼吸慢了下来",
        "strength": strength,
        "duration_sec": 120.0,
        "modifiers": {"sleep_drive_offset": 0.04, "frag_bump": -0.03},
    }
    base.update(overrides)
    return base


class TestV25EquipAndAura(unittest.TestCase):
    def setUp(self) -> None:
        self._blocker = _SocketHardBlock()
        self._blocker.__enter__()

    def tearDown(self) -> None:
        self._blocker.__exit__(None, None, None)

    def test_01_socket_hard_block_active(self) -> None:
        with self.assertRaises(AssertionError):
            socket.create_connection(("192.0.2.1", 80), timeout=0.01)
        with self.assertRaises(AssertionError):
            socket.socket().connect(("127.0.0.1", 9))

    # -------------------- Slot config & route --------------------

    def test_02_default_slot_config_and_slots_json_consistent(self) -> None:
        self.assertTrue(SLOTS_JSON_PATH.is_file(), "data/item_components/curios/slots.json must exist")
        file_cfg = json.loads(SLOTS_JSON_PATH.read_text(encoding="utf-8"))
        self.assertEqual(file_cfg, DEFAULT_SLOT_CONFIG)
        loaded = load_slot_config()
        self.assertEqual(loaded, DEFAULT_SLOT_CONFIG)
        self.assertEqual(load_slot_config(SLOTS_JSON_PATH), DEFAULT_SLOT_CONFIG)

        expected = {
            "hairpin": (2, 2), "necklace": (1, 1), "earring": (2, 2), "ring": (4, 4),
            "bracelet": (2, 2), "thigh_ring": (2, 2), "anklet": (2, 2), "whale_tail": (1, 1),
            "brooch": (2, 2), "headband": (1, 1),
        }
        self.assertEqual(set(loaded["slots"].keys()), set(expected.keys()))
        for sid, (sz, csz) in expected.items():
            entry = loaded["slots"][sid]
            self.assertEqual(entry["size"], sz)
            self.assertEqual(entry["cosmetic_size"], csz)
            self.assertTrue(entry["name_zh"])
            self.assertTrue(entry["icon"])
        self.assertEqual(
            loaded["wardrobe_parts"],
            ["inner", "top", "bottom", "outer", "socks", "shoes", "head", "cloak"],
        )

        # Mutating a returned dict must never pollute DEFAULT_SLOT_CONFIG.
        loaded["slots"]["hairpin"]["size"] = 999
        loaded["wardrobe_parts"].clear()
        self.assertEqual(load_slot_config(), DEFAULT_SLOT_CONFIG)

    def test_03_load_slot_config_custom_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            custom_p = Path(td) / "custom_slots.json"
            custom_data = {
                "slots": {"charm": {"name_zh": "护身符", "size": 3, "icon": "🧿"}},
                "wardrobe_parts": ["outer"],
            }
            custom_p.write_text(json.dumps(custom_data, ensure_ascii=False), encoding="utf-8")
            cfg = load_slot_config(custom_p)
            self.assertEqual(set(cfg.keys()), {"slots", "wardrobe_parts"})
            self.assertEqual(cfg["slots"]["charm"]["size"], 3)
            self.assertEqual(cfg["slots"]["charm"]["cosmetic_size"], 3)
            self.assertEqual(cfg["wardrobe_parts"], ["outer"])

            bad_p = Path(td) / "broken.json"
            bad_p.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(load_slot_config(bad_p), DEFAULT_SLOT_CONFIG)

        self.assertEqual(load_slot_config(Path(tempfile.gettempdir()) / "definitely_missing_slots_xyz.json"), DEFAULT_SLOT_CONFIG)

    def test_04_route_equip_slots_and_registry_definition(self) -> None:
        s1 = _stack("ihh:combo_pin", equippable={"slot": "hairpin", "slots": ["brooch", "hairpin", "necklace"]})
        self.assertEqual(route_equip_slots(s1), ["hairpin", "brooch", "necklace"])
        s2 = _stack("ihh:coat", equippable={"slot": "wardrobe:outer"})
        self.assertEqual(route_equip_slots(s2), ["wardrobe:outer"])
        self.assertEqual(route_equip_slots(_stack("ihh:apple")), [])

        # Registry definition default_components apply to unmaterialized stacks.
        reg = ItemComponentRegistry([
            ItemDefinition("ihh:reg_pin", {"ihh:equippable": {"slot": "earring"}, "ihh:item_name": "月光耳坠"}),
        ])
        unmat = reg.create_stack("ihh:reg_pin", materialize=False)
        self.assertIsNone(unmat.components)
        self.assertEqual(route_equip_slots(unmat), [])
        self.assertEqual(route_equip_slots(unmat, reg), ["earring"])
        r = equip_stack(EquipState(), "u_reg", unmat, registry=reg)
        self.assertTrue(r.ok)
        self.assertEqual(r.new_state.get_by_uid("u_reg").slot_key, "curios:earring:0")

    # -------------------- Curios equip rules --------------------

    def test_05_curios_multi_slot_hairpin_full_and_ring_size4(self) -> None:
        s1 = _stack("ihh:pin1", equippable={"slot": "hairpin"})
        s2 = _stack("ihh:pin2", equippable={"slot": "hairpin"})
        s3 = _stack("ihh:pin3", equippable={"slot": "hairpin"})
        r1 = equip_stack(EquipState(), "u1", s1, now=10.0)
        self.assertTrue(r1.ok)
        self.assertEqual(r1.reason, "ok")
        self.assertEqual(r1.changed_uids, ("u1",))
        ref1 = r1.new_state.get_by_uid("u1")
        self.assertEqual((ref1.slot_key, ref1.kind, ref1.slot_type, ref1.index, ref1.equipped_at), ("curios:hairpin:0", "curios", "hairpin", 0, 10.0))

        r2 = equip_stack(r1.new_state, "u2", s2)
        self.assertTrue(r2.ok)
        self.assertEqual(r2.new_state.get_by_uid("u2").index, 1)

        r3 = equip_stack(r2.new_state, "u3", s3)
        self.assertFalse(r3.ok)
        self.assertEqual(r3.reason, "curios_slot_full")
        self.assertEqual(r3.changed_uids, ())
        self.assertEqual(r3.new_state.to_dict(), r2.new_state.to_dict())
        self.assertIsNot(r3.new_state, r2.new_state)
        self.assertTrue(r3.message_zh)

        # Ring size = 4
        st = EquipState()
        ring_s = _stack("ihh:ring", equippable={"slot": "ring"})
        for i in range(4):
            res = equip_stack(st, f"ring_u{i}", ring_s)
            self.assertTrue(res.ok)
            self.assertEqual(res.new_state.get_by_uid(f"ring_u{i}").index, i)
            st = res.new_state
        r_full = equip_stack(st, "ring_u4", ring_s)
        self.assertFalse(r_full.ok)
        self.assertEqual(r_full.reason, "curios_slot_full")
        self.assertEqual(len(st.refs), 4)

    def test_06_already_equipped_no_duplicate_occupancy(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin", "slots": ["brooch"]})
        coat = _stack("ihh:coat", equippable={"slot": "wardrobe:outer"})
        r1 = equip_stack(EquipState(), "dup_uid", pin)
        st1 = r1.new_state

        attempts = [
            equip_stack(st1, "dup_uid", pin),
            equip_stack(st1, "dup_uid", pin, slot_type="brooch"),
            equip_stack(st1, "dup_uid", pin, cosmetic=True),
            equip_stack(st1, "dup_uid", coat, slot_type="wardrobe:outer"),
        ]
        for res in attempts:
            self.assertFalse(res.ok)
            self.assertEqual(res.reason, "already_equipped")
            self.assertEqual(res.changed_uids, ())
            self.assertEqual(len(res.new_state.refs), 1)
            self.assertEqual(res.new_state.to_dict(), st1.to_dict())
            self.assertIn("curios:hairpin:0", res.message_zh)

    def test_07_explicit_occupied_slot_atomic_swap_and_changed_uids(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        r1 = equip_stack(EquipState(), "old_pin_uid", pin, index=0)
        r2 = equip_stack(EquipState(), "other_uid", _stack("ihh:pin2", equippable={"slot": "hairpin"}), index=1)
        st = r2.new_state
        for k, v in r1.new_state.refs.items():
            st.refs[k] = v

        swap = equip_stack(st, "new_pin_uid", pin, index=0, now=50.0)
        self.assertTrue(swap.ok)
        self.assertEqual(swap.reason, "ok")
        self.assertEqual(set(swap.changed_uids), {"old_pin_uid", "new_pin_uid"})
        self.assertEqual(len(swap.changed_uids), 2)  # deduplicated
        self.assertIsNone(swap.new_state.get_by_uid("old_pin_uid"))
        self.assertIsNotNone(swap.new_state.get_by_uid("new_pin_uid"))
        self.assertIsNotNone(swap.new_state.get_by_uid("other_uid"))
        self.assertEqual(len(swap.new_state.refs), 2)
        # Input state untouched
        self.assertIsNotNone(st.get_by_uid("old_pin_uid"))
        self.assertIsNone(st.get_by_uid("new_pin_uid"))

    def test_08_invalid_index_unknown_slot_and_not_equippable(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        base = equip_stack(EquipState(), "base_uid", pin).new_state
        for bad_idx in (-1, 2, 99):
            res = equip_stack(base, "u_new", pin, index=bad_idx)
            self.assertFalse(res.ok)
            self.assertEqual(res.reason, "invalid_index")
            self.assertEqual(res.changed_uids, ())
            self.assertEqual(res.new_state.to_dict(), base.to_dict())

        # Caller-specified slot_type conflicting with non-empty routed list -> not_equippable
        mismatch = equip_stack(base, "u_new", pin, slot_type="ring")
        self.assertFalse(mismatch.ok)
        self.assertEqual(mismatch.reason, "not_equippable")
        self.assertEqual(mismatch.changed_uids, ())

        # Non-equippable item without slot_type -> not_equippable
        plain = equip_stack(EquipState(), "u_plain", _stack("ihh:stone"))
        self.assertFalse(plain.ok)
        self.assertEqual(plain.reason, "not_equippable")

        # Routed slot name not present in slot_config["slots"] -> unknown_slot_type
        weird = _stack("ihh:weird", equippable={"slot": "mystery_socket"})
        unk = equip_stack(EquipState(), "u_w", weird)
        self.assertFalse(unk.ok)
        self.assertEqual(unk.reason, "unknown_slot_type")

    def test_09_slot_type_prefix_compatibility_and_multi_route_choice(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        r = equip_stack(EquipState(), "u1", pin, slot_type="curios:hairpin")
        self.assertTrue(r.ok)
        self.assertEqual(r.new_state.get_by_uid("u1").slot_key, "curios:hairpin:0")

        coat = _stack("ihh:coat", equippable={"slot": "wardrobe:outer"})
        r2 = equip_stack(EquipState(), "u2", coat, slot_type="outer")
        self.assertTrue(r2.ok)
        self.assertEqual(r2.new_state.get_by_uid("u2").slot_key, "wardrobe:outer")
        self.assertEqual(r2.new_state.get_by_uid("u2").kind, "wardrobe")

        # slots list: pick non-first entry via slot_type
        dual = _stack("ihh:dual", equippable={"slots": ["necklace", "brooch"]})
        r3 = equip_stack(EquipState(), "u3", dual, slot_type="brooch")
        self.assertTrue(r3.ok)
        self.assertEqual(r3.new_state.get_by_uid("u3").slot_type, "brooch")

    def test_10_cosmetic_and_functional_same_index_coexist_and_stats(self) -> None:
        warm_pin = _stack(
            "ihh:warm_pin", name="暖绒发卡", equippable={"slot": "hairpin"},
            clo=0.6, attrs=[{"attribute": "calm", "operation": "add", "amount": 0.05}],
        )
        fancy_pin = _stack(
            "ihh:fancy_pin", name="星钻发卡", equippable={"slot": "hairpin"},
            clo=3.5, attrs=[{"attribute": "calm", "operation": "add", "amount": 9.9}],
        )
        r1 = equip_stack(EquipState(), "func_u", warm_pin)
        self.assertTrue(r1.ok)
        r2 = equip_stack(r1.new_state, "cos_u", fancy_pin, index=0, cosmetic=True)
        self.assertTrue(r2.ok)
        st = r2.new_state
        self.assertEqual(len(st.refs), 2)
        self.assertIn("curios:hairpin:0", st.refs)
        self.assertIn("curios_cosmetic:hairpin:0", st.refs)
        self.assertEqual(st.refs["curios_cosmetic:hairpin:0"].kind, "curios_cosmetic")

        lookup = {"func_u": warm_pin, "cos_u": fancy_pin}
        stats = compute_wearable_stats(st, lookup)
        self.assertAlmostEqual(stats["clo"], 0.6, places=4)
        self.assertEqual(stats["attributes"], {"calm": 0.05})
        self.assertEqual(stats["curios_items"], ["暖绒发卡"])
        self.assertEqual(stats["cosmetic_items"], ["星钻发卡"])
        self.assertEqual(set(stats["appearance_items"]), {"暖绒发卡", "星钻发卡"})
        self.assertEqual(len(stats["appearance_items"]), 2)
        self.assertEqual(set(stats["equipped_uids"]), {"func_u", "cos_u"})
        self.assertEqual(stats["stale_ignored_count"], 0)

    # -------------------- Wardrobe & cross-kind isolation --------------------

    def test_11_wardrobe_and_curios_never_conflict(self) -> None:
        st = EquipState()
        hairpin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        necklace = _stack("ihh:neck", equippable={"slot": "necklace"})
        coat = _stack("ihh:coat", name="羊绒大衣", equippable={"slot": "wardrobe:outer"}, clo=2.2)
        shirt = _stack("ihh:shirt", name="棉衬衫", equippable={"slot": "wardrobe:top"}, clo=0.5)

        st = equip_stack(st, "pin_u", hairpin).new_state
        st = equip_stack(st, "neck_u", necklace).new_state
        st = equip_stack(st, "cos_u", hairpin, cosmetic=True).new_state
        before_curios_keys = {k for k, r in st.refs.items() if r.kind != "wardrobe"}

        r_coat = equip_stack(st, "coat_u", coat, cosmetic=True)
        self.assertTrue(r_coat.ok)
        coat_ref = r_coat.new_state.get_by_uid("coat_u")
        self.assertEqual((coat_ref.slot_key, coat_ref.kind, coat_ref.slot_type, coat_ref.index), ("wardrobe:outer", "wardrobe", "outer", 0))
        self.assertEqual({k for k, r in r_coat.new_state.refs.items() if r.kind != "wardrobe"}, before_curios_keys)

        r_shirt = equip_stack(r_coat.new_state, "shirt_u", shirt)
        self.assertTrue(r_shirt.ok)
        self.assertEqual(len(r_shirt.new_state.refs), 5)

        # Equipping another curios never knocks off coat/shirt
        r_ring = equip_stack(r_shirt.new_state, "ring_u", _stack("ihh:r", equippable={"slot": "ring"}))
        self.assertEqual(r_ring.new_state.get_by_uid("coat_u").slot_key, "wardrobe:outer")
        self.assertEqual(r_ring.new_state.get_by_uid("shirt_u").slot_key, "wardrobe:top")

        stats = compute_wearable_stats(r_ring.new_state, {
            "pin_u": hairpin, "neck_u": necklace, "cos_u": hairpin, "coat_u": coat, "shirt_u": shirt, "ring_u": _stack("ihh:r"),
        })
        self.assertAlmostEqual(stats["clo"], 2.7, places=4)
        self.assertEqual(stats["wardrobe_items"], ["羊绒大衣", "棉衬衫"])

    def test_12_wardrobe_same_part_replace_and_exclusive_group(self) -> None:
        outer_a = _stack("ihh:coat_a", equippable={"slot": "wardrobe:outer"}, layer={"layer": 3, "group": "coat_heavy", "exclusive_group": "heavy_outer"})
        outer_b = _stack("ihh:coat_b", equippable={"slot": "wardrobe:outer"}, layer={"layer": 3, "group": "coat_light", "exclusive_group": "light_outer"})
        cloak = _stack("ihh:cloak", equippable={"slot": "wardrobe:cloak"}, layer={"exclusive_group": "heavy_outer"})
        socks = _stack("ihh:socks", equippable={"slot": "wardrobe:socks"})

        r1 = equip_stack(EquipState(), "outer_a", outer_a)
        r2 = equip_stack(r1.new_state, "socks_u", socks)
        # Same part `wardrobe:outer` replaces even when exclusive_group differs
        r3 = equip_stack(r2.new_state, "outer_b", outer_b)
        self.assertTrue(r3.ok)
        self.assertIn("outer_a", r3.changed_uids)
        self.assertIn("outer_b", r3.changed_uids)
        self.assertIsNone(r3.new_state.get_by_uid("outer_a"))
        self.assertIsNotNone(r3.new_state.get_by_uid("socks_u"))

        # Without existing_stacks: different part never cross-excludes
        r4 = equip_stack(r3.new_state, "cloak_u", cloak)
        self.assertTrue(r4.ok)
        self.assertIsNotNone(r4.new_state.get_by_uid("outer_b"))
        self.assertIsNotNone(r4.new_state.get_by_uid("cloak_u"))

        # With existing_stacks: cross-part shared exclusive_group replaces old
        lookup_map = {"outer_b": outer_b, "cloak_u": cloak, "socks_u": socks}
        r5 = equip_stack(r4.new_state, "outer_a2", outer_a, existing_stacks=lookup_map)
        self.assertTrue(r5.ok)
        # outer_a has exclusive_group heavy_outer shared with cloak_u
        self.assertIsNone(r5.new_state.get_by_uid("cloak_u"))
        self.assertIsNotNone(r5.new_state.get_by_uid("socks_u"))

    # -------------------- Unequip, immutability, serialization --------------------

    def test_13_unequip_by_uid_slot_key_and_not_equipped(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        st = EquipState()
        st = equip_stack(st, "u1", pin, index=0).new_state
        st = equip_stack(st, "u2", pin, index=1).new_state
        orig_snapshot = st.to_dict()

        u_res = unequip_stack(st, "u1")
        self.assertTrue(u_res.ok)
        self.assertEqual(u_res.changed_uids, ("u1",))
        self.assertIsNone(u_res.new_state.get_by_uid("u1"))
        self.assertIsNotNone(u_res.new_state.get_by_uid("u2"))

        k_res = unequip_stack(st, slot_key="curios:hairpin:1")
        self.assertTrue(k_res.ok)
        self.assertEqual(k_res.changed_uids, ("u2",))
        self.assertIsNone(k_res.new_state.get_by_uid("u2"))

        # Priority of stack_uid over slot_key
        p_res = unequip_stack(st, "u2", slot_key="curios:hairpin:0")
        self.assertTrue(p_res.ok)
        self.assertEqual(p_res.changed_uids, ("u2",))
        self.assertIsNotNone(p_res.new_state.get_by_uid("u1"))

        miss1 = unequip_stack(st, "missing_uid")
        self.assertFalse(miss1.ok)
        self.assertEqual(miss1.reason, "not_equipped")
        self.assertEqual(miss1.changed_uids, ())
        miss2 = unequip_stack(st, slot_key="curios:ring:3")
        self.assertFalse(miss2.ok)
        self.assertEqual(miss2.reason, "not_equipped")

        # Original untouched
        self.assertEqual(st.to_dict(), orig_snapshot)

    def test_14_inputs_state_and_stack_never_mutated(self) -> None:
        pin = _stack("ihh:pin", name="云母发卡", equippable={"slot": "hairpin"}, attrs=[{"attribute": "calm", "amount": 0.02}])
        coat = _stack("ihh:coat", equippable={"slot": "wardrobe:outer"}, clo=1.0)
        st = EquipState()
        st_before = copy.deepcopy(st.to_dict())
        s1_before = copy.deepcopy(pin.to_dict())
        s2_before = copy.deepcopy(coat.to_dict())

        r1 = equip_stack(st, "u1", pin)
        r2 = equip_stack(r1.new_state, "u2", coat)
        r3 = equip_stack(r2.new_state, "u3", pin, index=0, cosmetic=True)
        u1 = unequip_stack(r3.new_state, "u1")
        compute_wearable_stats(r3.new_state, {"u1": pin, "u2": coat})
        compute_active_auras([AuraSource(stack=pin, placed_slot="display:0")])

        self.assertEqual(st.to_dict(), st_before)
        self.assertEqual(pin.to_dict(), s1_before)
        self.assertEqual(coat.to_dict(), s2_before)
        self.assertIsNot(r1.new_state, st)
        # Clone independence
        self.assertEqual(len(r1.new_state.refs), 1)
        cloned = r1.new_state.clone()
        cloned.refs.clear()
        self.assertEqual(len(r1.new_state.refs), 1)

    def test_15_equipped_ref_and_state_json_roundtrip(self) -> None:
        ref = EquippedRef("curios:hairpin:1", "curios", "hairpin", 1, "uid_abc", 123.5)
        d = json.loads(json.dumps(ref.to_dict(), ensure_ascii=False))
        ref2 = EquippedRef.from_dict(d)
        self.assertEqual(ref, ref2)

        st = EquipState({"curios:hairpin:1": ref})
        raw_json = json.dumps(st.to_dict(), ensure_ascii=False)
        st2 = EquipState.from_dict(json.loads(raw_json))
        self.assertEqual(st2.to_dict(), st.to_dict())
        self.assertIsNot(st2.get_by_uid("uid_abc"), ref)
        st2.get_by_uid("uid_abc").stack_uid = "mutated"
        self.assertEqual(st.get_by_uid("uid_abc").stack_uid, "uid_abc")

        clone = st.clone()
        self.assertEqual(clone.to_dict(), st.to_dict())
        self.assertIsNot(clone.refs["curios:hairpin:1"], ref)
        self.assertIs(st.get_by_uid("nope"), None)
        self.assertEqual(st.all_refs(), [ref])

        res = EquipResult(True, "ok", "好", st, ["a", "a", "b"])
        self.assertEqual(res.changed_uids, ("a", "b"))
        json.dumps(res.new_state.to_dict())

    def test_16_compute_wearable_stats_clo_cap_waterproof_windproof_stale(self) -> None:
        st = EquipState()
        lookup: dict[str, ItemStack] = {}
        # Six heavy coats -> clo sum 6*1.5 = 9.0 clamped to 8.0
        for i in range(6):
            uid = f"c{i}"
            s = _stack(
                f"ihh:coat_{i}", name=f"外套{i}", equippable={"slot": "wardrobe:outer" if i == 0 else "wardrobe:cloak"},
                clo=1.5, waterproof=0.8 - i * 0.1, windproof=0.4 + i * 0.05,
            )
            # Give each a unique slot_key so they coexist in synthetic test state
            ref_key = f"wardrobe:test_{i}"
            st.refs[ref_key] = EquippedRef(ref_key, "wardrobe", "outer", 0, uid)
            lookup[uid] = s

        # Curios item with waterproof=0.99 (must not contribute to waterproof max since rule is wardrobe-only)
        curios_w = _stack("ihh:curios_w", name="护腕", equippable={"slot": "bracelet"}, clo=0.5, waterproof=0.99, windproof=0.99)
        st.refs["curios:bracelet:0"] = EquippedRef("curios:bracelet:0", "curios", "bracelet", 0, "cw")
        lookup["cw"] = curios_w

        # Stale ref not in lookup
        st.refs["curios:ring:0"] = EquippedRef("curios:ring:0", "curios", "ring", 0, "ghost_uid")
        before_state = st.to_dict()

        for lk in (lookup, lambda uid: lookup.get(uid)):
            stats = compute_wearable_stats(st, lk)
            self.assertEqual(stats["clo"], 8.0)
            self.assertEqual(stats["waterproof"], 0.8)
            self.assertEqual(stats["windproof"], 0.65)  # max of wardrobe items (0.99 on curios is excluded)
            self.assertEqual(stats["stale_ignored_count"], 1)
            self.assertNotIn("ghost_uid", stats["equipped_uids"])
            self.assertIn("cw", stats["equipped_uids"])
            self.assertIn("护腕", stats["curios_items"])
            self.assertNotIn("护腕", stats["wardrobe_items"])
            self.assertEqual(len(stats["wardrobe_items"]), 6)
        self.assertEqual(st.to_dict(), before_state)

    def test_17_attribute_modifiers_add_multiply_and_name_fallback(self) -> None:
        a = _stack(
            "ihh:a", name="静心坠", equippable={"slot": "necklace"},
            attrs=[
                {"attribute": "calm", "amount": 0.05},  # default add
                {"name": "focus", "operation": "add", "amount": 0.1},  # name fallback
                {"attribute": "calm", "operation": "multiply", "amount": 1.2},
            ],
        )
        b = _stack(
            "ihh:b", name="专注戒", equippable={"slot": "ring"},
            attrs=[
                {"attribute": "calm", "operation": "add", "amount": 0.03},
                {"attribute": "calm", "operation": "multiply", "amount": 1.1},
            ],
        )
        cos = _stack(
            "ihh:cos", name="美容戒", equippable={"slot": "ring"},
            attrs=[{"attribute": "calm", "operation": "add", "amount": 99.0}],
        )
        st = EquipState()
        st = equip_stack(st, "ua", a).new_state
        st = equip_stack(st, "ub", b).new_state
        st = equip_stack(st, "uc", cos, cosmetic=True).new_state
        stats = compute_wearable_stats(st, {"ua": a, "ub": b, "uc": cos})
        self.assertEqual(stats["attributes"]["calm"], 0.08)
        self.assertEqual(stats["attributes"]["focus"], 0.1)
        self.assertAlmostEqual(stats["attributes"]["mult:calm"], 1.32, places=4)

    def test_18_display_name_custom_over_item_name_and_dupes_in_lists(self) -> None:
        s1 = _stack("ihh:pin", name="基础名", custom_name="她送的星星发卡", equippable={"slot": "hairpin"})
        s2 = _stack("ihh:pin2", name="基础名", equippable={"slot": "hairpin"})
        self.assertEqual(s1.display_name(), "她送的星星发卡")
        self.assertEqual(s2.display_name(), "基础名")

        st = EquipState()
        st = equip_stack(st, "u1", s1).new_state
        st = equip_stack(st, "u2", s2).new_state
        st = equip_stack(st, "u3", s1, cosmetic=True).new_state
        stats = compute_wearable_stats(st, {"u1": s1, "u2": s2, "u3": s1})
        self.assertEqual(stats["curios_items"], ["她送的星星发卡", "基础名"])
        # appearance_items deduplicates display names across all categories
        self.assertEqual(stats["appearance_items"].count("她送的星星发卡"), 1)
        self.assertEqual(len(stats["appearance_items"]), 2)

    # -------------------- Mood aura aggregation --------------------

    def test_19_aura_requires_placed_slot_allowed_status_and_location(self) -> None:
        # Bare stack without placed_slot -> no aura (even if mood_aura component exists)
        bare_no_slot = _stack("ihh:lamp", aura=_sample_aura())
        self.assertEqual(compute_active_auras([bare_no_slot]), {})

        # Bare stack with placed_slot in components -> triggers with default location/status
        bare_ok = _stack("ihh:lamp2", aura=_sample_aura(group="g_bare"), placed_slot="display:shelf_0")
        res_bare = compute_active_auras([bare_ok])
        self.assertIn("aura_g_bare", res_bare)

        # Tuple & AuraSource forms
        t_ok = compute_active_auras([(bare_no_slot, "display:1", "shelf", "placed")])
        self.assertEqual(len(t_ok), 1)
        self.assertEqual(compute_active_auras([(bare_no_slot, "", "shelf", "placed")]), {})

        for bad_status in ("trashed", "consumed", "archived", "equipped"):
            r = compute_active_auras([AuraSource(bare_no_slot, placed_slot="display:1", location="shelf", status=bad_status)])
            self.assertEqual(r, {}, f"status {bad_status} must not trigger")

        for bad_loc in ("vault", "fridge", "pantry", "trash", "archived", "bag", "inventory"):
            r = compute_active_auras([AuraSource(bare_no_slot, placed_slot="display:1", location=bad_loc, status="placed")])
            self.assertEqual(r, {}, f"location {bad_loc} must not trigger")

        for ok_loc in ("shelf", "desk", "display_cabinet"):
            r = compute_active_auras([AuraSource(bare_no_slot, placed_slot="display:1", location=ok_loc, status="placed")])
            self.assertEqual(len(r), 1)

        # Stack without mood_aura never triggers
        no_aura = _stack("ihh:plain", placed_slot="display:1")
        self.assertEqual(compute_active_auras([no_aura]), {})
        # Non-dict / empty aura safe
        self.assertEqual(compute_active_auras([]), {})

    def test_20_aura_same_group_max_strength_tiebreak_and_groups_coexist(self) -> None:
        a_weak = _stack("ihh:lamp_w", name="小香薰", aura=_sample_aura(group="sleep_calm", strength=1.0))
        a_best = _stack("ihh:lamp_best", name="大香薰", aura=_sample_aura(group="sleep_calm", strength=1.8, name="浓情宁神", modifiers={"sleep_drive_offset": 0.05}))
        a_mid = _stack("ihh:lamp_m", name="中香薰", aura=_sample_aura(group="sleep_calm", strength=1.2))
        warm = _stack("ihh:candle", name="暖炉摆件", aura=_sample_aura(group="warm_halo", strength=1.25, effect_id="aura_custom_warm", name="暖光", icon="🔥", modifiers={"thermal_body_offset": 0.8}, duration_sec=200.0, cue="暖意在屋里流淌"))

        sources = [
            AuraSource(a_weak, "display:0"),
            AuraSource(a_mid, "display:1"),
            AuraSource(a_best, "display:2"),
            AuraSource(warm, "display:3"),
        ]
        auras = compute_active_auras(sources)
        self.assertEqual(set(auras.keys()), {"aura_sleep_calm", "aura_custom_warm"})
        calm = auras["aura_sleep_calm"]
        self.assertEqual(calm["sources"], ["大香薰"])
        self.assertEqual(calm["name"], "浓情宁神")
        self.assertAlmostEqual(calm["modifiers"]["sleep_drive_offset"], 0.09, places=4)  # 0.05 * 1.8

        w = auras["aura_custom_warm"]
        self.assertEqual(w["icon"], "🔥")
        self.assertEqual(w["cue_text"], "暖意在屋里流淌")
        self.assertEqual(w["duration_sec"], 200.0)
        self.assertAlmostEqual(w["modifiers"]["thermal_body_offset"], 1.0, places=4)  # 0.8 * 1.25

        # Tie-break: equal strength -> smaller item_id lexicographically wins
        t1 = _stack("ihh:tie_b", name="B", aura=_sample_aura(group="tie_g", strength=1.5, name="B名"))
        t2 = _stack("ihh:tie_a", name="A", aura=_sample_aura(group="tie_g", strength=1.5, name="A名"))
        tied = compute_active_auras([
            (t1, "display:0", "shelf", "placed"),
            (t2, "display:1", "shelf", "placed"),
        ])
        self.assertEqual(tied["aura_tie_g"]["name"], "A名")
        self.assertEqual(tied["aura_tie_g"]["sources"], ["A"])

        # Default group & default effect_id when omitted
        no_ids = _stack("ihh:no_ids", name="默认光环", aura={"modifiers": {"frag_bump": -0.02}, "strength": 1.0})
        d_auras = compute_active_auras([(no_ids, "display:9", "shelf", "placed")])
        self.assertIn("aura_default", d_auras)
        self.assertEqual(d_auras["aura_default"]["effect_id"], "aura_default")
        self.assertEqual(d_auras["aura_default"]["icon"], "✨")
        self.assertEqual(d_auras["aura_default"]["category"], "positive")
        self.assertEqual(d_auras["aura_default"]["duration_sec"], 120.0)

    def test_21_aura_strength_clamp_and_inputs_not_mutated(self) -> None:
        s_high = _stack("ihh:s_high", name="强", aura=_sample_aura(group="gh", strength=10.0, modifiers={"thermal_body_offset": 1.0}))
        s_low = _stack("ihh:s_low", name="弱", aura=_sample_aura(group="gl", strength=0.001, modifiers={"thermal_body_offset": 1.0}))
        src_high = AuraSource(s_high, placed_slot="display:0")
        before_patch = copy.deepcopy(s_high.patch)
        before_low_patch = copy.deepcopy(s_low.patch)

        auras = compute_active_auras([src_high, AuraSource(s_low, placed_slot="display:1")])
        self.assertEqual(auras["aura_gh"]["modifiers"]["thermal_body_offset"], 4.0)  # clamp 4.0
        self.assertEqual(auras["aura_gl"]["modifiers"]["thermal_body_offset"], 0.1)  # clamp 0.1
        self.assertTrue(auras["aura_gh"]["ambient"])

        # Mutating output must not touch input components
        auras["aura_gh"]["modifiers"]["thermal_body_offset"] = -999
        auras["aura_gh"]["sources"].append("mutated")
        self.assertEqual(s_high.patch, before_patch)
        self.assertEqual(s_low.patch, before_low_patch)
        self.assertEqual(src_high.placed_slot, "display:0")

    def test_22_aura_registry_definition_display_name_and_materialized(self) -> None:
        reg = ItemComponentRegistry([
            ItemDefinition("ihh:reg_aura", {
                "ihh:item_name": "馆藏星砂瓶",
                "ihh:mood_aura": _sample_aura(group="star", strength=1.1),
            }),
        ])
        mat = reg.create_stack("ihh:reg_aura", materialize=True).with_component("ihh:placed_slot", "display:shelf_1")
        auras = compute_active_auras([mat], registry=reg)
        self.assertIn("aura_star", auras)
        self.assertEqual(auras["aura_star"]["sources"], ["馆藏星砂瓶"])

    # -------------------- Real SubstanceMetabolismEngine bridge --------------------

    def test_23_bridge_to_substance_metabolism_engine_apply_and_evaluate(self) -> None:
        calm_best = _stack(
            "ihh:calm_best", name="海盐扩香石",
            aura=_sample_aura(
                group="sleep_calm", strength=1.5, effect_id="aura_sleep_calm",
                name="海盐香薰宁神", icon="🌙",
                cue="小夜灯的淡香在屋里静静散开，呼吸慢了下来",
                duration_sec=180.0,
                modifiers={"sleep_drive_offset": 0.04, "frag_bump": -0.03},
            ),
        )
        calm_dup = _stack(
            "ihh:calm_dup", name="第二瓶香薰",
            aura=_sample_aura(group="sleep_calm", strength=0.9, effect_id="aura_sleep_calm"),
        )
        warm_item = _stack(
            "ihh:warm_stone", name="暖玉镇纸",
            aura=_sample_aura(
                group="warm_focus", strength=1.25, effect_id="aura_warm_focus",
                name="暖玉温养", icon="☀️", category="positive",
                cue="掌心贴着微温的玉石，肩背松了下来",
                duration_sec=240.0,
                modifiers={"thermal_body_offset": 0.8, "social_regen_bonus": 0.04},
            ),
        )
        # Also an unequipped-but-in-bag identical aura item must NOT contribute
        in_bag = _stack(
            "ihh:bag_aura", name="包里香薰",
            aura=_sample_aura(group="bag_g", strength=4.0, effect_id="aura_bag"),
        )
        sources = [
            AuraSource(calm_best, placed_slot="display:shelf_0", location="shelf", status="placed"),
            AuraSource(calm_dup, placed_slot="display:shelf_1", location="shelf", status="placed"),
            AuraSource(warm_item, placed_slot="display:desk_0", location="desk", status="placed"),
            AuraSource(in_bag, placed_slot="bag:slot_2", location="bag", status="placed"),
        ]
        auras = compute_active_auras(sources)
        self.assertEqual(len(auras), 2)
        self.assertNotIn("aura_bag", auras)

        # Feed directly into real metabolism engine
        active = SubstanceMetabolismEngine.apply_direct_effects(
            [], list(auras.values()), now=100000.0, item_name="展示槽",
        )
        self.assertEqual(len(active), 2)
        for card in active:
            self.assertTrue(card.ambient)
            self.assertEqual(card.managed_by, "direct_apply")
        self.assertTrue(all(float(c.expires_at) > 100000.0 for c in active))

        ev = SubstanceMetabolismEngine.evaluate_effects({}, active_effects=active, now=100010.0)
        # Single group not stacked: 0.04*1.5 = 0.06, -0.03*1.5 = -0.045
        self.assertEqual(ev["sleep_drive_offset"], 0.06)
        self.assertEqual(ev["frag_bump"], -0.045)
        self.assertEqual(ev["thermal_body_offset"], 1.0)  # 0.8*1.25 (engine rounds thermal to 2 decimals)
        self.assertEqual(ev["social_regen_bonus"], 0.05)
        self.assertIn("小夜灯的淡香在屋里静静散开，呼吸慢了下来", ev["cues"])
        self.assertIn("掌心贴着微温的玉石，肩背松了下来", ev["cues"])
        self.assertEqual(len(ev["cues"]), 2)

        # Re-applying same auras (ambient refresh) must upsert same effect_ids rather than stacking cards
        active_2 = SubstanceMetabolismEngine.apply_direct_effects(active, list(auras.values()), now=100020.0)
        self.assertEqual(len(active_2), 2)
        ev2 = SubstanceMetabolismEngine.evaluate_effects({}, active_effects=active_2, now=100030.0)
        self.assertEqual(ev2["sleep_drive_offset"], 0.06)

        # Partial expiry: calm_sleep (180s) expires at 100180, warm_focus (240s) still live at 100200
        ev3 = SubstanceMetabolismEngine.evaluate_effects({}, active_effects=active, now=100200.0)
        self.assertEqual(ev3["sleep_drive_offset"], 0.0)
        self.assertNotIn("小夜灯的淡香在屋里静静散开，呼吸慢了下来", ev3["cues"])
        self.assertEqual(ev3["thermal_body_offset"], 1.0)

    def test_24_end_to_end_wear_then_display_aura_lifecycle(self) -> None:
        # Same item type can be worn OR placed on display; aura checks status != equipped & placed_slot non-empty
        aura_item = _stack(
            "ihh:amulet", name="潮汐护符", equippable={"slot": "necklace"},
            attrs=[{"attribute": "calm", "operation": "add", "amount": 0.04}],
            aura=_sample_aura(group="tide", effect_id="aura_tide", strength=1.0),
        )
        # Worn -> placed_slot empty and status equipped -> no display aura
        worn = equip_stack(EquipState(), "amulet_1", aura_item)
        self.assertTrue(worn.ok)
        self.assertEqual(compute_active_auras([AuraSource(aura_item, placed_slot="", status="equipped")]), {})
        self.assertAlmostEqual(compute_wearable_stats(worn.new_state, {"amulet_1": aura_item})["attributes"]["calm"], 0.04)

        # Unequip -> restore normal storage (no aura until placed on shelf) -> place on shelf -> aura active
        un = unequip_stack(worn.new_state, "amulet_1")
        self.assertTrue(un.ok)
        self.assertEqual(un.changed_uids, ("amulet_1",))
        self.assertEqual(un.new_state.refs, {})
        self.assertEqual(compute_active_auras([AuraSource(aura_item, placed_slot="", location="inventory", status="stored")]), {})
        placed_auras = compute_active_auras([AuraSource(aura_item, placed_slot="display:curio_1", location="shelf", status="placed")])
        self.assertIn("aura_tide", placed_auras)
        self.assertEqual(placed_auras["aura_tide"]["sources"], ["潮汐护符"])

    def test_25_custom_slot_config_dict_param_and_str_path(self) -> None:
        custom_cfg = {
            "slots": {"hairpin": {"name_zh": "定制发卡", "size": 3, "cosmetic_size": 1, "icon": "🌟"}},
            "wardrobe_parts": ["outer"],
        }
        snap = copy.deepcopy(custom_cfg)
        pin = _stack("ihh:p", equippable={"slot": "hairpin"})
        st = EquipState()
        for i in range(3):
            r = equip_stack(st, f"u{i}", pin, slot_config=custom_cfg)
            self.assertTrue(r.ok)
            self.assertEqual(r.new_state.get_by_uid(f"u{i}").index, i)
            st = r.new_state
        self.assertEqual(equip_stack(st, "u3", pin, slot_config=custom_cfg).reason, "curios_slot_full")
        # cosmetic_size=1 in custom config
        rc0 = equip_stack(st, "c0", pin, slot_config=custom_cfg, cosmetic=True)
        self.assertTrue(rc0.ok)
        st = rc0.new_state
        self.assertEqual(st.refs["curios_cosmetic:hairpin:0"].kind, "curios_cosmetic")
        self.assertEqual(equip_stack(st, "c1", pin, slot_config=custom_cfg, cosmetic=True).reason, "curios_slot_full")
        self.assertEqual(custom_cfg, snap)

        # load_slot_config accepts str path too
        loaded_str = load_slot_config(str(SLOTS_JSON_PATH))
        self.assertEqual(loaded_str, DEFAULT_SLOT_CONFIG)

    def test_26_ref_only_stores_uid_no_item_copy(self) -> None:
        heavy_stack = ItemStack(
            "ihh:heavy_amulet", count=1,
            patch={
                "ihh:equippable": {"slot": "necklace"},
                "ihh:lore": ["很长的一段手账" * 100],
                "ihh:custom_data": {"blob": [list(range(20)) for _ in range(20)]},
            },
        )
        res = equip_stack(EquipState(), "uid_heavy", heavy_stack)
        self.assertTrue(res.ok)
        ref_dict = res.new_state.refs["curios:necklace:0"].to_dict()
        self.assertEqual(set(ref_dict.keys()), {"slot_key", "kind", "slot_type", "index", "stack_uid", "equipped_at"})
        serialized = json.dumps(res.new_state.to_dict(), ensure_ascii=False)
        self.assertNotIn("blob", serialized)
        self.assertNotIn("手账", serialized)
        self.assertLess(len(serialized), 400)

    def test_27_cosmetic_fullness_independent_of_functional(self) -> None:
        pin = _stack("ihh:pin", equippable={"slot": "hairpin"})
        st = EquipState()
        # Fill functional 2 slots and cosmetic 2 slots independently
        for i in range(2):
            rf = equip_stack(st, f"f{i}", pin)
            self.assertTrue(rf.ok)
            rc = equip_stack(rf.new_state, f"c{i}", pin, cosmetic=True)
            self.assertTrue(rc.ok)
            st = rc.new_state
        self.assertEqual(len(st.refs), 4)
        self.assertEqual(equip_stack(st, "f_extra", pin).reason, "curios_slot_full")
        self.assertEqual(equip_stack(st, "c_extra", pin, cosmetic=True).reason, "curios_slot_full")
        # Replacing functional index 1 leaves cosmetic index 1 intact
        swap = equip_stack(st, "f_new", pin, index=1)
        self.assertEqual(set(swap.changed_uids), {"f1", "f_new"})
        self.assertIsNotNone(swap.new_state.get_by_uid("c1"))
        self.assertIsNotNone(swap.new_state.get_by_uid("f0"))

    def test_28_unmaterialized_stack_mood_aura_via_registry_and_raw_tuple(self) -> None:
        reg = ItemComponentRegistry([
            ItemDefinition("ihh:unmat_lamp", {
                "ihh:item_name": "默认小夜灯",
                "ihh:placed_slot": "display:default_0",
                "ihh:mood_aura": _sample_aura(group="night", effect_id="aura_night_lamp", strength=1.2),
            }),
        ])
        # Unmaterialized stack: placed_slot & mood_aura only exist in definition defaults -> need registry
        s = ItemStack("ihh:unmat_lamp")
        self.assertEqual(compute_active_auras([s]), {})
        auras = compute_active_auras([s], registry=reg)
        self.assertIn("aura_night_lamp", auras)
        self.assertEqual(auras["aura_night_lamp"]["sources"], ["默认小夜灯"])
        # Short tuple padding: (stack, placed_slot) uses defaults for location/status
        auras2 = compute_active_auras([(s, "display:raw_1")], registry=reg)
        self.assertIn("aura_night_lamp", auras2)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.unit.test_v25_equip_aura")
    unittest.TextTestRunner(verbosity=2).run(suite)

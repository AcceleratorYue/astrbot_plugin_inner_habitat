"""Offline unit tests for boundary_strain relationship self-defense & omnidirectional cooldown (0.28.2-alpha)."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core.boundary_cooldown import (  # type: ignore
    DEFAULT_COOLDOWN_MINUTES,
    active_cooldown_actor_ids,
    clear_actor_cooldown,
    read_active_cooldowns,
    set_actor_cooldown,
)
from astrbot_plugin_inner_habitat.core.chat_browse import ChatBrowseService  # type: ignore
from astrbot_plugin_inner_habitat.core.cot_extractor import EXTRACTION_SYSTEM_PROMPT  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.relationship_engine import RelationshipBond, RelationshipEngine  # type: ignore


def _mk_appraisal(direction: str = "irritated", persistence: str = "fleeting", concern: str = "被反复挑衅有些烦", anchor: str = "对方又一拳打来"):
    c = SimpleNamespace(direction=direction, persistence=persistence, concern=concern, anchor=anchor)
    return SimpleNamespace(
        salient_concerns=[c],
        open_loop_action={"op": "none", "summary": ""},
        expectation_next={"prev_check": "none", "expect": ""},
    )


def _mk_evidence(user_text: str, kept_silent: bool = False):
    # TurnEvidence dataclass constructor minimal via SimpleNamespace with attributes used by apply_turn_appraisal
    return SimpleNamespace(user_text=user_text, kept_silent=kept_silent)


class _FakeEvent:
    def __init__(self, sender_id="111111", umo="napcat:GroupMessage:751966140", is_admin=False, is_wakeup=False):
        self.source_id = "inner_habitat:autonomous" if is_wakeup else ""
        self.event_kind = "agent_wakeup" if is_wakeup else "message"
        self.unified_msg_origin = umo
        self.message_str = "hello"
        self._sender = sender_id
        self._admin = is_admin
        self._extra = {}
        self.stopped = False
        self.message_obj = SimpleNamespace(sender=SimpleNamespace(user_id=sender_id))

    def get_sender_id(self):
        return self._sender

    def is_admin(self):
        return self._admin

    def get_extra(self, k, default=None):
        return self._extra.get(k, default)

    def set_extra(self, k, v):
        self._extra[k] = v

    def stop_event(self):
        self.stopped = True


class TestBoundaryStrainAndCooldown(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ih_bs_cd_")
        self.store = MemoryFieldStore(Path(self.td.name) / "hab.db")
        self.now = time.time()

    def tearDown(self):
        self.store.close()
        self.td.cleanup()

    def test_01_harassment_accumulates_strain_and_lowers_warmth_trust(self):
        bond = RelationshipBond(actor_id="2702060003", display_name="琴音")
        RelationshipEngine.advance_decay(bond, now=self.now)
        w0, t0 = bond.warmth, bond.trust

        for i in range(4):
            ap = _mk_appraisal("irritated", "fleeting" if i < 2 else "lingering")
            ev = _mk_evidence("[At:3909610392] （一拳打在面门）/拽尾巴摔到墙上，给脸不要脸，叫你练还敢跑吗", kept_silent=False)
            RelationshipEngine.apply_turn_appraisal(bond, appraisal=ap, ev=ev, now=self.now + i * 30)
            RelationshipEngine.advance_decay(bond, now=self.now + (i + 1) * 30)

        self.assertGreater(bond.boundary_strain, 0.65, f"Repeated harassment must push boundary_strain >0.65: {bond.boundary_strain}")
        self.assertLess(bond.warmth, w0, f"Warmth must DECREASE under harassment, not rise: {bond.warmth} vs {w0}")
        self.assertLess(bond.trust, t0, f"Trust must DECREASE under harassment, not rise: {bond.trust} vs {t0}")
        self.assertEqual(bond.bond_arc, "strained")

        cue = RelationshipEngine.render_projector_cue(bond, is_group=True, now=self.now)
        self.assertNotIn("语气收着等台阶", cue, "Must never render the doormat 'wait for a step' instruction for peer-caused strain")
        self.assertIn("【自我边界与反击】", cue)
        self.assertIn("keep_silent", cue)
        self.assertIn("谁跑了", cue, "Anti-provocation rule included")

    def test_02_friendly_interaction_keeps_zero_strain_and_no_hostile_cue(self):
        bond = RelationshipBond(actor_id="10001", display_name="好友")
        ap = _mk_appraisal("approach", "lingering", concern="朋友温和分享趣事", anchor="今天天气真好一起喝杯茶")
        ev = _mk_evidence("今天天气好好呀，给你分享一杯好喝的奶茶", kept_silent=False)
        RelationshipEngine.apply_turn_appraisal(bond, appraisal=ap, ev=ev, now=self.now)

        self.assertEqual(bond.boundary_strain, 0.0)
        cue = RelationshipEngine.render_projector_cue(bond, is_group=True, now=self.now)
        self.assertNotIn("【自我边界与反击】", cue)
        self.assertNotIn("提醒：跟这人相处留意别被牵着走", cue)

        # Moderate strain below 0.35 also stays free of hostile pushback hints
        bond2 = RelationshipBond(actor_id="10002", display_name="乙", boundary_strain=0.3)
        cue2 = RelationshipEngine.render_projector_cue(bond2, is_group=True, now=self.now)
        self.assertNotIn("提醒：跟这人相处", cue2)
        self.assertNotIn("【自我边界与反击】", cue2)

    def test_03_boundary_strain_persists_and_decays_within_48h(self):
        with self.store._lock:
            conn = self.store._connect()
            b = self.store._get_or_create_bond_locked(conn, "20001", "甲", self.now)
            self.assertIsNotNone(b)
            b.boundary_strain = 0.6
            self.store._save_bond_locked(conn, b)
        loaded = self.store.get_relation_bond("20001")
        self.assertIsNotNone(loaded)
        self.assertAlmostEqual(loaded.boundary_strain, 0.6, places=3)
        self.assertIn("boundary_strain", loaded.axes_dict())

        # Decay after 20h even inside the 48h grace window for affection axes
        loaded.boundary_strain = 0.8
        loaded.last_decay_at = self.now - 20 * 3600
        loaded.last_seen_ms = int((self.now - 10 * 3600) * 1000)  # seen 10h ago (within 48h grace)
        RelationshipEngine.advance_decay(loaded, now=self.now)
        self.assertAlmostEqual(loaded.boundary_strain, 0.4, delta=0.05)

    def test_04_extractor_prompt_forbids_banter_on_unilateral_offense(self):
        self.assertIn("单方面进攻", EXTRACTION_SYSTEM_PROMPT)
        self.assertIn("延续互怼", EXTRACTION_SYSTEM_PROMPT)  # appears in prohibition clause

    def test_05_cooldown_state_and_admin_exemption(self):
        ok_admin, _ = set_actor_cooldown(self.store, "2394211873", minutes=60, admin_ids={"2394211873"})
        self.assertFalse(ok_admin, "Admin can never be put into cooldown")

        ok, msg = set_actor_cooldown(self.store, "123456789", minutes=2, reason="反复挑衅", admin_ids={"2394211873"})
        # minutes=2 clamps up to minimum 5
        self.assertTrue(ok, msg)
        self.assertIn("5 分钟", msg)
        self.assertTrue(active_cooldown_actor_ids(self.store) == {"123456789"})

        ok_c, _ = clear_actor_cooldown(self.store, "123456789")
        self.assertTrue(ok_c)
        self.assertEqual(active_cooldown_actor_ids(self.store), set())

        # Expiry automatic
        set_actor_cooldown(self.store, "123456789", minutes=5, admin_ids={"2394211873"}, now=self.now - 400)
        self.assertEqual(active_cooldown_actor_ids(self.store, now=self.now), set())

    def test_06_inbound_hook_blocks_cooldowned_in_group_and_private_but_never_admin(self):
        set_actor_cooldown(self.store, "555555", minutes=60, admin_ids={"2394211873"})
        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin._store = self.store
        plugin._config = {"enable": True, "admin_qq": "2394211873", "admin_umo": "napcat:FriendMessage:2394211873"}
        plugin._ensure_ready = lambda: None

        for umo in ("napcat:GroupMessage:751966140", "napcat:FriendMessage:555555"):
            ev = _FakeEvent(sender_id="555555", umo=umo)
            asyncio.run(plugin.enforce_boundary_cooldown_inbound(ev))
            self.assertTrue(ev.stopped, f"Cooled user must be stopped in {umo}")
            self.assertTrue(ev.get_extra("_habitat_skip_turn"))

        # Admin bypass
        ev_admin = _FakeEvent(sender_id="2394211873", umo="napcat:GroupMessage:751966140", is_admin=True)
        asyncio.run(plugin.enforce_boundary_cooldown_inbound(ev_admin))
        self.assertFalse(ev_admin.stopped)

        # Even if admin is somehow manually put in raw meta, still exempt via is_admin
        ev_admin2 = _FakeEvent(sender_id="2394211873", umo="napcat:FriendMessage:2394211873", is_admin=False)
        asyncio.run(plugin.enforce_boundary_cooldown_inbound(ev_admin2))
        self.assertFalse(ev_admin2.stopped, "admin_qq must be exempt even when is_admin() false")

        # Normal user unaffected
        ev_other = _FakeEvent(sender_id="777777")
        asyncio.run(plugin.enforce_boundary_cooldown_inbound(ev_other))
        self.assertFalse(ev_other.stopped)

    def test_07_autonomous_outbound_and_chat_browse_filter_cooldown(self):
        from astrbot_plugin_inner_habitat.core.autonomous_loop import OutboundFloodGuard
        set_actor_cooldown(self.store, "888888", minutes=30, reason="纠缠", admin_ids={"2394211873"})

        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin._store = self.store
        plugin._autonomous = SimpleNamespace(chat_browse=SimpleNamespace(archive_db_path=None), flood_guard=OutboundFloodGuard(min_interval_per_session_sec=0))
        plugin._config = {"admin_qq": "2394211873", "autonomous_chat_browse_enabled": True}
        plugin._is_blacklisted = lambda **kw: False
        plugin._quiet_resolver = None
        plugin._continuity = SimpleNamespace(protocol_snap=SimpleNamespace(is_offline=False))

        ev = _FakeEvent(sender_id="2394211873", is_wakeup=True)
        tool = SimpleNamespace(name="send_message_to_user")
        # Direct private message to cooled user blocked
        args1 = {"session": "napcat:FriendMessage:888888", "messages": [{"type": "plain", "text": "在吗"}]}
        asyncio.run(plugin.guard_autonomous_outbound_tool(ev, tool, args1))
        self.assertEqual(args1["messages"], [])

        # Group message @-mentioning cooled user blocked
        args2 = {"session": "napcat:GroupMessage:751966140", "messages": [{"type": "plain", "text": "[At:888888] 继续啊"}]}
        asyncio.run(plugin.guard_autonomous_outbound_tool(ev, tool, args2))
        self.assertEqual(args2["messages"], [])

        # Message to non-cooled user allowed
        args3 = {"session": "napcat:FriendMessage:999999", "messages": [{"type": "plain", "text": "你好呀"}]}
        asyncio.run(plugin.guard_autonomous_outbound_tool(ev, tool, args3))
        self.assertNotEqual(args3["messages"], [])

    def test_08_inner_thought_manage_cooldown_ops(self):
        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin._store = self.store
        plugin._config = {"admin_qq": "2394211873", "admin_umo": "napcat:FriendMessage:2394211873"}
        plugin._tools_svc = SimpleNamespace(inner_thought_manage=lambda **kw: "normal thought path")
        plugin._ensure_ready = lambda: None
        plugin._is_blacklisted_event = lambda e: False

        ev = _FakeEvent(sender_id="2394211873", umo="napcat:FriendMessage:2394211873")
        r1 = asyncio.run(plugin.tool_inner_thought_manage(ev, op="cooldown_user", content="123123123", minutes=30, urge_reason="拿话激将纠缠"))
        self.assertIn("30", r1)
        self.assertIn("123123123", active_cooldown_actor_ids(self.store))

        r_list = asyncio.run(plugin.tool_inner_thought_manage(ev, op="list_cooldown"))
        self.assertIn("123123123", r_list)

        # Cannot cooldown admin
        r_adm = asyncio.run(plugin.tool_inner_thought_manage(ev, op="cooldown_user", content="2394211873"))
        self.assertIn("管理员", r_adm)

        r2 = asyncio.run(plugin.tool_inner_thought_manage(ev, op="resume_user", content="123123123"))
        self.assertIn("已解除", r2)
        self.assertEqual(active_cooldown_actor_ids(self.store), set())

        # Non-boundary op still delegates to tools service
        r_normal = asyncio.run(plugin.tool_inner_thought_manage(ev, op="add", content="想吃草莓"))
        self.assertEqual(r_normal, "normal thought path")


if __name__ == "__main__":
    unittest.main()

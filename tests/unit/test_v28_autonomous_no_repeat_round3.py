"""Round-3 regression tests: autonomous turn re-replying to already-answered private/group messages.

Replays real incidents proven from autonomous_cid conversation_events (ref=63) on 2026-12-27/28.
Pure stdlib unit tests under tests.unit stubs (zero real LLM, zero network).
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core.autonomous_loop import (  # type: ignore
    AUTONOMOUS_SOURCE_ID,
    OutboundFloodGuard,
    evaluate_private_repeat_guard,
)
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore


def _load_ih_main():
    """Import plugin main module under tests.unit AstrBot stubs."""
    import importlib
    for name in list(sys.modules):
        if name.endswith("astrbot_plugin_inner_habitat.main"):
            return sys.modules[name]
    # Add parent dir of plugin folder so `astrbot_plugin_inner_habitat.main` resolves
    parent = str(ROOT.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    return importlib.import_module(f"{ROOT.name}.main")


class _DummyEvent:
    def __init__(self, source_id="", umo="napcat:FriendMessage:2394211873"):
        self.source_id = source_id
        self.unified_msg_origin = umo
        self.message_str = "autonomous prompt"
        self._extra = {}

    def get_extra(self, k, default=None):
        return self._extra.get(k, default)

    def set_extra(self, k, v):
        self._extra[k] = v


class TestAutonomousNoRepeatRound3(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ih_nr3_")
        base = Path(self.td.name)
        inner = base / "plugin_data" / "astrbot_plugin_inner_habitat"
        arc_dir = base / "plugin_data" / "astrbot_plugin_livingarchive"
        inner.mkdir(parents=True)
        arc_dir.mkdir(parents=True)
        self.arc_db = arc_dir / "archive.db"
        self.store = MemoryFieldStore(inner / "habitat.db")
        self.now = time.time()

        c = sqlite3.connect(str(self.arc_db))
        try:
            c.executescript("""
            CREATE TABLE archive_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, session_type TEXT,
                role TEXT, message_id TEXT, sender_id TEXT, content TEXT, timestamp REAL
            );
            """)
            c.commit()
        finally:
            c.close()

    def tearDown(self):
        self.store.close()
        self.td.cleanup()

    def _insert(self, sess: str, role: str, content: str, ts_offset: float, mid: str = ""):
        stype = "private" if "FriendMessage" in sess else "group"
        c = sqlite3.connect(str(self.arc_db))
        try:
            c.execute(
                "INSERT INTO archive_messages (session_id, session_type, role, message_id, sender_id, content, timestamp) VALUES (?,?,?,?,?,?,?)",
                (sess, stype, role, mid or str(int(ts_offset)), "u" if role == "user" else "bot", content, self.now + ts_offset),
            )
            c.commit()
        finally:
            c.close()

    def test_01_quote_already_answered_private_blocked(self):
        sess = "napcat:FriendMessage:2394211873"
        self._insert(sess, "user", "拉钩~上吊~一百年不许变~", -2600, mid="2098119077")
        self._insert(sess, "assistant", "一百年不许变，盖章啦", -2585)
        ok, reason = evaluate_private_repeat_guard(self.arc_db, sess, [{"type": "plain", "text": "[quote:2098119077] 拉钩。一百年不许变，赖账的是小狗。"}], now=self.now)
        self.assertFalse(ok, "Quote-reply to an already-answered private msg must be blocked")
        self.assertIn("防私聊重复回复", reason)

    def test_02_repeat_phrase_against_earlier_answered_user_msg_even_if_newer_answered_msg_exists(self):
        sess = "napcat:FriendMessage:2394211873"
        # 19:26 懂你奇奇怪怪 (answered), then 19:35 拉钩 (also answered), now autonomous at 20:30 repeats 奇奇怪怪
        self._insert(sess, "user", "懂你奇奇怪怪，陪我可可爱爱~", -3860)
        self._insert(sess, "assistant", "懂我就行啦，那你可得一直陪着我~", -3840)
        self._insert(sess, "user", "当然不嫌~", -3300)
        self._insert(sess, "assistant", "嗯，说定了就不许反悔", -3280)
        ok, reason = evaluate_private_repeat_guard(self.arc_db, sess, [{"text": "那说好了，你懂我的奇奇怪怪，我就一直陪你可可爱爱。"}], now=self.now)
        self.assertFalse(ok, f"Paraphrase overlap with answered user msg must be caught (scans last 6 user rows): {reason}")

    def test_03_real_0735_sticker_quote_case_blocked(self):
        sess = "napcat:FriendMessage:2394211873"
        # 07:22 sticker image (no text), she replied at 07:22:25; at 07:35 she sends [quote:587160323] ...
        self._insert(sess, "user", "早上好呀～", -900)
        self._insert(sess, "assistant", "早呀主人，贴贴~ 周一别忘吃早饭哦", -870)
        self._insert(sess, "user", "[图片: sticker.png]", -800, mid="587160323")
        self._insert(sess, "assistant", "收到就去吃早饭 乖~", -780)
        ok, _ = evaluate_private_repeat_guard(self.arc_db, sess, [{"text": "[quote:587160323] 早上好~发这么黏糊的小猫贴贴，还说“收到”，你这是在领早安吻呢还是在点早饭呀。"}], now=self.now)
        self.assertFalse(ok, "Exact 07:35 [quote] repeat case must be blocked")

    def test_04_unanswered_new_user_message_is_never_blocked(self):
        sess = "napcat:FriendMessage:2394211873"
        self._insert(sess, "user", "拉钩~上吊~一百年不许变~", -2600)
        self._insert(sess, "assistant", "一百年不许变，盖章啦", -2585)
        # User sends a NEW message 20s ago that she has NOT replied to
        self._insert(sess, "user", "哈哈刚看到，新话题：周末去吃啥好吃的？", -20)
        ok, reason = evaluate_private_repeat_guard(self.arc_db, sess, [{"text": "周末去吃火锅吧，一百年不许变那种！"}], now=self.now)
        self.assertTrue(ok, f"Must never block replying to a genuinely new unanswered user message: {reason}")

    def test_05_fresh_unrelated_private_outreach_is_allowed(self):
        sess = "napcat:FriendMessage:3171317681"
        self._insert(sess, "user", "快开饭了，今天中午有羊肉", -7200)
        self._insert(sess, "assistant", "大冷天吃羊肉最暖了，给我留块羊腿肉", -7100)
        # New fresh unrelated topic initiated autonomously hours later
        ok, reason = evaluate_private_repeat_guard(self.arc_db, sess, [{"text": "刚刚窗外飞过一只灰喜鹊，扑棱棱落在栏杆上看了我一眼"}], now=self.now)
        self.assertTrue(ok, f"Fresh unrelated initiative should be allowed: {reason}")

    def test_06_group_self_echo_blocked_but_normal_instant_reply_untouched(self):
        g = "napcat:GroupMessage:751966140"
        # She replied 50s ago about Fenger/Mo Qingci; someone else continues chatting or new topic comes
        self._insert(g, "user", "（从后面紧紧抱住）别回头我是主人", -120)
        self._insert(g, "assistant", "Fenger正抱着莫清辞说我是主人呢", -50)
        # 50s later autonomous turn repeats near-identical line ("酸什么呀，人家 Fenger 一手抱着莫清辞喊主人，一手还不忘给你塞“不明物体”") — shared long phrase
        ok_dup, _ = evaluate_private_repeat_guard(self.arc_db, g, [{"text": "你看人家 Fenger 正抱着莫清辞说我是主人呢，还不嫌挤"}], now=self.now)
        self.assertFalse(ok_dup, "Near-immediate repetition of her own just-spoken group line should be blocked")

        # Normal fresh reply to a new topic in group is allowed
        self._insert(g, "user", "今晚五排缺一个人速来", -5)
        ok_new, _ = evaluate_private_repeat_guard(self.arc_db, g, [{"text": "我来了我来了，让我玩辅助位就行"}], now=self.now)
        self.assertTrue(ok_new, "Normal fresh topic reply in group must never be blocked by self-echo guard")

if __name__ == "__main__":
    unittest.main()

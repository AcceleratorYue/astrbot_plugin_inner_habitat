from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import build_autonomous_prompt  # noqa: E402
from core.config_utils import is_session_blacklisted, normalize_blacklist_entries  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV141SessionBlacklist(unittest.TestCase):
    def test_01_matching_exact_umo_prefixes_and_bare_ids(self) -> None:
        cfg = {
            "session_blacklist": [
                "napcat:GroupMessage:111222",
                "999888",
                "user:777666",
                "group:555444",
                "webchat:*",
            ]
        }
        # Exact UMO match
        self.assertTrue(is_session_blacklisted(cfg, umo="napcat:GroupMessage:111222", group_id="111222", actor_id="1001"))
        # Bare group id match
        self.assertTrue(is_session_blacklisted(cfg, umo="napcat:GroupMessage:999888", group_id="999888", actor_id="1001"))
        # Bare user id matches private chat ONLY (not random group where 999888 chats!)
        self.assertTrue(is_session_blacklisted(cfg, umo="napcat:FriendMessage:999888", group_id="", actor_id="999888"))
        self.assertFalse(is_session_blacklisted(cfg, umo="napcat:GroupMessage:333333", group_id="333333", actor_id="999888"))
        # Explicit user: prefix matches across private & group
        self.assertTrue(is_session_blacklisted(cfg, umo="napcat:GroupMessage:333333", group_id="333333", actor_id="777666"))
        # Explicit group: prefix
        self.assertTrue(is_session_blacklisted(cfg, umo="napcat:GroupMessage:555444", group_id="555444", actor_id="1001"))
        # Wildcard prefix
        self.assertTrue(is_session_blacklisted(cfg, umo="webchat:WebChatMessage:abc"))
        # Normal clean session stays active
        self.assertFalse(is_session_blacklisted(cfg, umo="napcat:GroupMessage:910170207", group_id="910170207", actor_id="2394211873"))
        self.assertEqual(normalize_blacklist_entries("123, 456\n123"), ["123", "456"])

    def test_02_autonomous_prompt_excludes_blacklisted_recent_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            store.record_space_event(
                SpaceEvent(
                    event_id="e1",
                    ts=1000.0,
                    kind="feed",
                    actor_id="u1",
                    actor_name="A",
                    source_umo="napcat:GroupMessage:111222",
                    trust_tier="member",
                    item_key="tea",
                    display_name="热茶",
                    idempotency_key="k1",
                )
            )
            store.record_space_event(
                SpaceEvent(
                    event_id="e2",
                    ts=1001.0,
                    kind="feed",
                    actor_id="u2",
                    actor_name="B",
                    source_umo="napcat:GroupMessage:751966",
                    trust_tier="member",
                    item_key="tea2",
                    display_name="饼干",
                    idempotency_key="k2",
                )
            )
            prompt = build_autonomous_prompt(
                store,
                gm,
                impulses=["test"],
                session_blacklist=["111222"],
                now=1002.0,
            )
            self.assertNotIn("napcat:GroupMessage:111222", prompt)
            self.assertIn("napcat:GroupMessage:751966", prompt)
            store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

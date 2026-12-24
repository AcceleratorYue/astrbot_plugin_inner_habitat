from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class TestV143RelationAliasCleanup(unittest.TestCase):
    def test_01_system_webui_and_numeric_ids_never_pollute_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", store)
            gm.ensure_dirs_and_agent_files()
            try:
                # 1. Synthetic System / space_supply / webui_admin NEVER create relation rows
                store.touch_relation_on_chat(actor_id="910170207", actor_name="System", ts=1000.0)
                store.touch_relation_on_chat(actor_id="space_supply", actor_name="小空间补给站", ts=1001.0)
                store.touch_relation_on_chat(actor_id="webui_admin", actor_name="主人（维C）", ts=1002.0)
                self.assertEqual(store.get_all_relations(), {})

                # 2. Real user accumulates real nickname change ONLY (never System/WebUI/numeric ID/主人（维C）)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="维C", ts=1010.0)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="System", ts=1011.0)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="WebUI控制台", ts=1012.0)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="2394211873", ts=1013.0)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="主人（维C）", ts=1014.0)
                store.touch_relation_on_chat(actor_id="2394211873", actor_name="L-Ascorbic acid", ts=1015.0)

                rel = store.get_relation("2394211873")
                assert rel is not None
                self.assertEqual(rel["display_name"], "L-Ascorbic acid")
                self.assertEqual(rel["aliases"], ["维C"])

                # 3. Direct WebUI feed with actor_name='主人（维C）' records clean provenance without polluting aliases
                store.record_space_event(
                    SpaceEvent(
                        event_id="evt_webui_1",
                        ts=1020.0,
                        kind="feed",
                        actor_id="2394211873",
                        actor_name="主人（维C）",
                        source_umo="napcat:FriendMessage:2394211873",
                        trust_tier="admin",
                        item_key="webui_feed",
                        display_name="热白饭",
                        idempotency_key="k_webui_1",
                    ),
                    create_item={"physical_props": {"servings_total": 1, "servings_remaining": 1}, "location": "desk"},
                )
                rel2 = store.get_relation("2394211873")
                assert rel2 is not None
                self.assertEqual(rel2["display_name"], "L-Ascorbic acid")
                self.assertEqual(rel2["aliases"], ["维C"])
                items = store.get_active_items()
                self.assertIn("主人（维C）", items[0].provenance)
                # Fixed anti-grind: delivery arrival on desk is 0 feed credit until actually eaten!
                self.assertEqual(rel2["feed_count"], 0)
                store.consume_event(items[0].event_id, action="eat", physiology_delta={"stomach_delta": 0.2})
                rel3 = store.get_relation("2394211873")
                self.assertIsNotNone(rel3)
                self.assertEqual(rel3["feed_count"], 1)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

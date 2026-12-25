from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.gm_advisor import GMAdvisorTools  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from tools.habitat_tools import SpaceToolsService  # noqa: E402


class TestV18Crafting2AndGMProposals(unittest.TestCase):
    def test_01_sandbox_crafting2_physical_inheritance_and_mishap_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            gm = SpaceGM(root / "space", st)
            gm.ensure_dirs_and_agent_files()
            tools = SpaceToolsService(st, gm)
            try:
                now = time.time()
                # Stock black_coffee + milk + honey -> crafts high-priority '手冲蜂蜜暖拿铁' inheriting caffeine + sugar!
                for idx, (iname, ikey) in enumerate(
                    [("浓缩黑咖啡", "black_coffee"), ("鲜牛奶", "milk"), ("蜂蜜", "honey"), ("漂流贝壳", "shell")]
                ):
                    st.record_space_event(
                        SpaceEvent(
                            event_id=f"ing_{idx}",
                            ts=now + idx,
                            kind="feed",
                            actor_id="1",
                            actor_name="主人",
                            source_umo="u1",
                            trust_tier="admin",
                            item_key=ikey,
                            display_name=iname,
                            idempotency_key=f"k_{idx}",
                        ),
                        create_item={
                            "physical_props": {"servings_total": 3, "servings_remaining": 3, "storable": True},
                            "location": "ingredient_box",
                        },
                    )

                ok_s, msg_s, data_s = tools.craft_from_slots(slot_event_ids=["ing_0", "ing_1", "ing_2"], now=now + 10)
                self.assertTrue(ok_s, msg_s)
                self.assertFalse(data_s["is_mishap"])
                self.assertIn("手冲蜂蜜暖拿铁", msg_s)
                prof = data_s["inherited_profile"]
                self.assertGreater(prof["phys_effects"]["caffeine"], 20.0)
                self.assertGreater(prof["phys_effects"]["sugar"], 5.0)

                # Drinking the crafted latte transfers inherited caffeine into substance_load!
                ok_d, msg_d = gm.consume_item_via_actor(action="drink", target_event_id=data_s["event_id"], portions=1, now=now + 20)
                self.assertTrue(ok_d, msg_d)
                self.assertGreater(st.get_physiology().substance_load.get("caffeine", 0.0), 20.0)

                # Mixing inedible shell with coffee produces humorous mishap artifact (inedible=True)
                ok_m, msg_m, data_m = tools.craft_from_slots(slot_event_ids=["ing_0", "ing_3"], now=now + 30)
                self.assertTrue(ok_m, msg_m)
                self.assertTrue(data_m["is_mishap"])
                self.assertTrue(data_m["inherited_profile"]["inedible"])
            finally:
                st.close()

    def test_02_gm_propose_action_whitelist_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            st = MemoryFieldStore(root / "habitat.db")
            try:
                svc = GMAdvisorTools(plugin_root=PLUGIN_ROOT, store=st, config={"max_inject_chars": 550})
                ts = svc.build_toolset([])
                self.assertEqual(len(ts.tools), 12)
                self.assertIn("gm_read_code_lines", [t.name for t in ts.tools])

                # Dangerous config key is rejected outright!
                bad_res = svc.gm_propose_action(
                    "config_patch",
                    "禁止修改管理员",
                    "测试越权",
                    json.dumps({"key": "admin_qq", "value": "999"}),
                )
                self.assertIn("安全拒绝", bad_res)
                self.assertEqual(st.list_gm_proposals(), [])

                # Whitelisted config key generates pending confirmation card
                ok_res = svc.gm_propose_action(
                    "config_patch",
                    "扩充注入上限",
                    "减少小屋行被裁",
                    json.dumps({"key": "max_inject_chars", "value": 650}),
                )
                parsed = json.loads(ok_res)
                self.assertTrue(parsed["proposal_created"])
                pid = parsed["proposal"]["proposal_id"]
                self.assertEqual(st.get_gm_proposal(pid)["status"], "pending")
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

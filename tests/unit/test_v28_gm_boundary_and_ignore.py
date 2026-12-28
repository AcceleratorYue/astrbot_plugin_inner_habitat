"""Offline tests for GM/semantic boundary referee & admin semantic ignore commands (0.28.3-alpha, zero LLM calls)."""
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
    active_cooldown_actor_ids,
    clear_actor_cooldown,
    parse_ignore_intent,
    resolve_target_with_gm,
)
from astrbot_plugin_inner_habitat.core.cot_extractor import (  # type: ignore
    local_fallback_appraisal,
    sanitize_bystander_appraisal,
    validate_and_normalize_appraisal,
)
from astrbot_plugin_inner_habitat.core.gm_advisor import GMAdvisorTools  # type: ignore
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.relationship_engine import RelationshipBond, RelationshipEngine  # type: ignore
from plugin_api.web_api import apply_gm_proposal, rollback_gm_proposal  # type: ignore


def _raw_json(**over):
    d = {
        "stage1_observation": "对方做了某动作",
        "stage2_mental_state": "对方意图",
        "is_emotionally_neutral": False,
        "salient_concerns": [
            {
                "target_ref": "other",
                "concern": "对方只是开玩笑闹着玩有点烦",
                "direction": "irritated",
                "persistence": "fleeting",
                "evidence_type": "clear_utterance",
                "anchor": "刚才那句玩笑",
            }
        ],
        "other_intent_tom": "",
        "stance_hint": "",
        "open_loop_action": {"op": "none", "summary": ""},
        "expectation_next": {"expect": "", "prev_check": "none"},
    }
    d.update(over)
    return json.dumps(d, ensure_ascii=False)


class TestGMBoundaryAndIgnore(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ih_gm_b_")
        self.store = MemoryFieldStore(Path(self.td.name) / "hab.db")
        self.now = time.time()

    def tearDown(self):
        self.store.close()
        self.td.cleanup()

    def test_01_schema_parses_boundary_fields_and_fallback_stays_unclear(self):
        r = validate_and_normalize_appraisal(_raw_json(interaction_boundary="violation", boundary_reason="强行拳打侵犯"))
        self.assertTrue(r.valid)
        self.assertEqual(r.interaction_boundary, "violation")
        self.assertEqual(r.boundary_reason, "强行拳打侵犯")

        r_bad = validate_and_normalize_appraisal(_raw_json(interaction_boundary="extreme_angry"))
        self.assertEqual(r_bad.interaction_boundary, "unclear")
        r_old = validate_and_normalize_appraisal(_raw_json())
        self.assertEqual(r_old.interaction_boundary, "unclear")

        # Local rule fallback never auto-declares violation (only LLM model judges semantics)
        fb = local_fallback_appraisal("你这个人真讨厌，恶心死了")
        self.assertEqual(getattr(fb, "interaction_boundary", "unclear"), "unclear")

    def test_02_sanitize_bystander_only_skips_wash_on_semantic_violation(self):
        ev = SimpleNamespace(kept_silent=False)
        # unclear -> old banter wash still applies (keeps gentle baseline intact)
        res_u = validate_and_normalize_appraisal(_raw_json(interaction_boundary="unclear"))
        res_u = sanitize_bystander_appraisal(res_u, ev)
        self.assertEqual(res_u.salient_concerns[0].direction, "approach")

        # violation -> banter wash disabled, stays irritated
        res_v = validate_and_normalize_appraisal(_raw_json(interaction_boundary="violation", concern="对方拿玩笑当幌子动手有点烦"))
        # re-parse via over arg
        res_v = validate_and_normalize_appraisal(_raw_json(interaction_boundary="violation"))
        res_v.salient_concerns[0].concern = "对方拿玩笑当幌子动手有点烦"
        res_v = sanitize_bystander_appraisal(res_v, ev)
        self.assertEqual(res_v.salient_concerns[0].direction, "irritated")

        # friendly -> stays friendly, no violation injection
        res_f = validate_and_normalize_appraisal(_raw_json(interaction_boundary="friendly", concern="互相开玩笑很开心"))
        res_f = sanitize_bystander_appraisal(res_f, ev)
        self.assertEqual(res_f.salient_concerns[0].direction, "approach")

    def test_03_semantic_violation_drives_boundary_strain_without_keywords(self):
        # Pure RP scenario with no hardcoded phrase from _BOUNDARY_PHRASES
        b = RelationshipBond(actor_id="111222", display_name="某群友")
        c = SimpleNamespace(direction="approach", persistence="fleeting", concern="以为只是剧情互动", anchor="背后环抱")
        ap = SimpleNamespace(
            salient_concerns=[c],
            open_loop_action={"op": "none"},
            expectation_next={"prev_check": "none"},
            interaction_boundary="violation",
        )
        ev = SimpleNamespace(user_text="（剧本里突然从背后死死箍住不放）", kept_silent=False)
        RelationshipEngine.apply_turn_appraisal(b, appraisal=ap, ev=ev, now=self.now)
        self.assertGreater(b.boundary_strain, 0.0, "Semantic violation from model must increase boundary_strain even without keyword match")

    def test_04_parse_ignore_intent_semantic_table(self):
        positives = [
            ("星澜，你别理他", False, ""),
            ("无视 [At:123456789]", False, "123456789"),
            ("别理 123456789，让他自己刷", False, "123456789"),
            ("把他拉黑半小时", False, ""),
            ("先把他晾着两个小时，省得烦", False, ""),
            ("不用理他", False, ""),
            ("屏蔽他，烦死了", False, ""),
            ("星澜，别搭理那个人", False, ""),
        ]
        for txt, exp_cancel, exp_qq in positives:
            r = parse_ignore_intent(txt)
            self.assertIsNotNone(r, f"Expected ignore command detected for {txt!r}")
            self.assertTrue(r["is_command"])
            self.assertEqual(r["cancel"], exp_cancel, txt)
            self.assertEqual(r["explicit_qq"], exp_qq, txt)
        self.assertEqual(parse_ignore_intent("把他拉黑半小时")["minutes"], 30)
        self.assertEqual(parse_ignore_intent("先把他晾着两个小时，省得烦")["minutes"], 120)

        cancels = [
            ("不用无视他，可以理他了", ""),
            ("星澜，取消对 123456789 的屏蔽", "123456789"),
        ]
        for txt, exp_qq in cancels:
            r = parse_ignore_intent(txt)
            self.assertIsNotNone(r, txt)
            self.assertTrue(r["cancel"], txt)
            self.assertEqual(r["explicit_qq"], exp_qq)

        negatives = [
            "别理我，我在忙",
            "无视我算了",
            "你说他为什么总是无视我",
            "他怎么老是无视别人",
            "星澜你怎么不理他",  # question about her behavior, not command
            "今天聊得挺开心",
            "/habitat avoid 123456",
        ]
        for txt in negatives:
            r = parse_ignore_intent(txt)
            self.assertIsNone(r, f"Must NOT treat as ignore command: {txt!r} (got {r})")

    def test_05_gm_target_resolver_safety_gate_and_single_call_cap(self):
        calls = []

        async def fake_llm(prompt, system_prompt=None, **kw):
            calls.append(kw)
            out = getattr(fake_llm, "next_out", '{"target_qq":"777777","minutes":30,"confidence":0.95,"reason":"刚挑衅的人"}')
            return SimpleNamespace(completion_text=out)

        ctx = SimpleNamespace(llm_generate=fake_llm)
        # Patch call_llm_with_safe_fallback? resolve_target_with_gm uses production call_llm_with_safe_fallback which calls context.llm_generate
        cands = [("777777", "甲", "刚才挑衅"), ("888888", "乙", "聊吃饭")]
        r = asyncio.run(resolve_target_with_gm(ctx, "gm_model", raw_text="星澜别理他", candidates=cands, admin_ids={"2394211873"}))
        self.assertTrue(r["applied"], r)
        self.assertEqual(r["target_qq"], "777777")
        self.assertEqual(len(calls), 1)

        # Low confidence rejected
        fake_llm.next_out = '{"target_qq":"777777","minutes":30,"confidence":0.5,"reason":"不确定"}'
        r_low = asyncio.run(resolve_target_with_gm(ctx, "gm_model", raw_text="别理他", candidates=cands, admin_ids={"2394211873"}))
        self.assertFalse(r_low["applied"])

        # Target outside candidates rejected
        fake_llm.next_out = '{"target_qq":"999999","minutes":30,"confidence":0.99,"reason":"猜的"}'
        r_out = asyncio.run(resolve_target_with_gm(ctx, "gm_model", raw_text="别理他", candidates=cands, admin_ids={"2394211873"}))
        self.assertFalse(r_out["applied"])

        # Admin as target rejected by hard safety gate
        cands_with_admin = cands + [("2394211873", "主人", "别理他")]
        fake_llm.next_out = '{"target_qq":"2394211873","minutes":30,"confidence":0.99,"reason":"测试"}'
        r_adm = asyncio.run(resolve_target_with_gm(ctx, "gm_model", raw_text="别理他", candidates=cands_with_admin, admin_ids={"2394211873"}))
        self.assertFalse(r_adm["applied"])

    def test_06_admin_hook_local_and_gm_paths_and_admin_safety(self):
        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin._store = self.store
        plugin._config = {"admin_qq": "2394211873", "admin_umo": "napcat:FriendMessage:2394211873", "gm_provider_id": "gm_model"}
        plugin._gm_health = SimpleNamespace(available=True, provider_id="gm_model")
        plugin.context = SimpleNamespace()
        spawned = []
        plugin._track_task = lambda coro: spawned.append(coro)
        plugin._recent_speaker_candidates = lambda umo, self_qq, admin_ids, limit=18: [("555555", "讨厌鬼", "又来挑衅"), ("666666", "朋友", "聊游戏")]
        plugin._boundary_admin_ids = lambda: {"2394211873"}

        # Local explicit QQ applies immediately, no task spawned
        plugin._handle_admin_ignore_intent(SimpleNamespace(get_self_id=lambda: "3909610392"), {"is_command": True, "cancel": False, "minutes": 30, "explicit_qq": "555555"}, "2394211873")
        self.assertIn("555555", active_cooldown_actor_ids(self.store))
        self.assertEqual(spawned, [])
        clear_actor_cooldown(self.store, "555555")

        # Target admin self -> never blocked
        plugin._handle_admin_ignore_intent(SimpleNamespace(get_self_id=lambda: "3909610392"), {"is_command": True, "cancel": False, "minutes": 30, "explicit_qq": "2394211873"}, "2394211873")
        self.assertNotIn("2394211873", active_cooldown_actor_ids(self.store))

        # Ambiguous -> background task spawned; run it with mocked resolve_target_with_gm
        plugin._handle_admin_ignore_intent(SimpleNamespace(get_self_id=lambda: "3909610392"), {"is_command": True, "cancel": False, "minutes": 60, "explicit_qq": ""}, "2394211873")
        self.assertEqual(len(spawned), 1)
        coro = spawned[0]
        import unittest.mock as _m
        with _m.patch("astrbot_plugin_inner_habitat.core.boundary_cooldown.resolve_target_with_gm", new=_m.AsyncMock(return_value={"applied": True, "target_qq": "555555", "minutes": 60, "confidence": 0.92, "reason": "刚挑衅"})):
            # main.py imported symbol directly; patch in main module namespace
            with _m.patch("astrbot_plugin_inner_habitat.main.resolve_target_with_gm", new=_m.AsyncMock(return_value={"applied": True, "target_qq": "555555", "minutes": 60, "confidence": 0.92, "reason": "刚挑衅"})):
                asyncio.run(coro)
        self.assertIn("555555", active_cooldown_actor_ids(self.store))

    def test_07_gm_proposal_boundary_cooldown_adjust_create_apply_rollback(self):
        svc = GMAdvisorTools(plugin_root=ROOT, store=self.store, config={"admin_qq": "2394211873", "enable": True}, space_gm=SimpleNamespace(), version="0.28.3-alpha")

        # Reject admin target, invalid minutes, non-digit QQ
        for bad_params in (
            '{"action":"set","actor_id":"2394211873","minutes":60}',
            '{"action":"set","actor_id":"123456","minutes":999}',
            '{"action":"set","actor_id":"abc","minutes":60}',
            '{"action":"boom","actor_id":"123456","minutes":60}',
        ):
            out_raw = svc.gm_propose_action(action_type="boundary_cooldown_adjust", title="t", summary="s", params_json=bad_params)
            self.assertNotIn('"proposal_created": true', out_raw, f"Invalid params must not create proposal: {bad_params} -> {out_raw}")

        # Valid set proposal created as pending WITHOUT applying yet
        out = json.loads(svc.gm_propose_action(action_type="boundary_cooldown_adjust", title="屏蔽骚扰者", summary="测试", params_json='{"action":"set","actor_id":"123456","minutes":60,"reason":"持续纠缠"}'))
        self.assertTrue(out.get("proposal_created"), out)
        pid = out["proposal"]["proposal_id"]
        self.assertEqual(active_cooldown_actor_ids(self.store), set(), "Pending proposal must NOT apply before admin confirm!")

        plugin = SimpleNamespace(_store=self.store, _config={"admin_qq": "2394211873"}, _space_gm=None)
        ok_a, msg_a = asyncio.run(apply_gm_proposal(plugin, pid))
        self.assertTrue(ok_a, msg_a)
        self.assertIn("123456", active_cooldown_actor_ids(self.store))

        # Rollback restores empty cooldown list
        ok_r, msg_r = asyncio.run(rollback_gm_proposal(plugin, pid))
        self.assertTrue(ok_r, msg_r)
        self.assertEqual(active_cooldown_actor_ids(self.store), set())

        # GM proposal tool enum updated to include boundary_cooldown_adjust
        found_tool = False
        for obj in svc.get_tools() if callable(getattr(svc, "get_tools", None)) else []:
            pass
        self.assertIn("boundary_cooldown_adjust", (ROOT / "core" / "gm_advisor.py").read_text(encoding="utf-8"))

    def test_09_autonomous_style_anchor_survives_full_hook_priority_order(self):
        # Simulate AstrBot priority order: sorted by -priority (larger number runs earlier)
        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)

        def ctx_aware_hook(ev, req):  # ContextAware priority=-10
            req.extra_user_content_parts.append(SimpleNamespace(text="<conversation_scene>私聊旧历史 20 条</conversation_scene>"))

        def reply_budget_hook(ev, req):  # reply_budget priority=-100000
            req.extra_user_content_parts.append(SimpleNamespace(text="<reply_budget>我默认说一句 15 字左右，最多 30 字</reply_budget>"))

        async def our_clean_hook(ev, req):
            await plugin.strip_external_chat_scene_for_autonomous(ev, req)

        # AST check that decorator priority on our method is -200000 (later than reply_budget -100000)
        import ast as _ast
        tree = _ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        prio_found = None
        for node in _ast.walk(tree):
            if isinstance(node, _ast.AsyncFunctionDef) and node.name == "strip_external_chat_scene_for_autonomous":
                for dec in node.decorator_list:
                    if isinstance(dec, _ast.Call) and getattr(dec.func, "attr", "") == "on_llm_request":
                        for kw in dec.keywords:
                            if kw.arg == "priority":
                                prio_found = _ast.literal_eval(kw.value)
        self.assertEqual(prio_found, -200000, "Cleaner priority must be -200000 (runs after reply_budget -100000)")

        # Autonomous turn: after ALL three run in host order, 15-char budget is gone, style anchor is LAST
        req = SimpleNamespace(extra_user_content_parts=[], system_prompt="sys", contexts=[{"role": "user", "content": "old"}])
        ev = SimpleNamespace(source_id="inner_habitat:autonomous")
        handlers = [(ctx_aware_hook, -10), (reply_budget_hook, -100000), (our_clean_hook, -200000)]
        for fn, _p in sorted(handlers, key=lambda x: -x[1]):
            out = fn(ev, req)
            if asyncio.iscoroutine(out):
                asyncio.run(out)

        texts = [str(getattr(p, "text", "")) for p in req.extra_user_content_parts]
        joined = "\n".join(texts)
        self.assertNotIn("<conversation_scene>", joined)
        self.assertNotIn("15 字", joined, "reply_budget 15-char template must NOT survive in autonomous turns")
        self.assertTrue(texts[-1].startswith("【你此刻刷群随口插话的说话风格】"))
        self.assertIn("[quote:", texts[-1])
        self.assertIn("绝不编造", texts[-1])

        # Non-autonomous normal private turn must keep reply_budget untouched
        req2 = SimpleNamespace(extra_user_content_parts=[], system_prompt="sys", contexts=[{"role": "user", "content": "私聊上下文"}])
        ev2 = SimpleNamespace(source_id="", unified_msg_origin="napcat:FriendMessage:2394211873")
        for fn, _p in sorted(handlers, key=lambda x: -x[1]):
            out = fn(ev2, req2)
            if asyncio.iscoroutine(out):
                asyncio.run(out)
        joined2 = "\n".join(str(getattr(p, "text", "")) for p in req2.extra_user_content_parts)
        self.assertIn("15 字", joined2, "Live private replies must NOT lose reply_budget")
        self.assertEqual(len(req2.contexts), 1)

    def test_10_browse_header_style_added_and_window_images_untouched(self):
        import sqlite3 as _sq
        arc_db = Path(self.td.name) / "arc.db"
        conn = _sq.connect(str(arc_db))
        try:
            conn.executescript("""
            CREATE TABLE archive_sessions (session_id TEXT PRIMARY KEY, session_type TEXT, group_id TEXT, first_ts REAL, last_ts REAL, message_count INTEGER);
            CREATE TABLE archive_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, session_id TEXT, session_type TEXT, group_id TEXT, role TEXT, sender_id TEXT, sender_name TEXT, content TEXT, content_type TEXT, timestamp REAL);
            """)
            now_t = time.time()
            conn.execute("INSERT INTO archive_sessions VALUES ('napcat:GroupMessage:99','group','99',?,?,?)", (now_t-100, now_t, 2))
            conn.execute("INSERT INTO archive_messages (session_id, session_type, role, sender_id, sender_name, content, timestamp) VALUES ('napcat:GroupMessage:99','group','user','u1','甲','刚出的新图笑死',?)", (now_t-60,))
            conn.commit()
        finally:
            conn.close()
        from astrbot_plugin_inner_habitat.core.chat_browse import ChatBrowseService
        svc = ChatBrowseService(self.store, {"autonomous_chat_browse_enabled": True, "chat_browse_source": "archive"}, archive_db_path=arc_db)
        # Window and auto-images config defaults MUST stay 15 and 6 per author instruction
        self.assertEqual(svc._reply_window_minutes(), 15)
        src_cb = (ROOT / "core" / "chat_browse.py").read_text(encoding="utf-8")
        self.assertIn('self._cfg_int("chat_browse_auto_images", 6,', src_cb)

        block, _nc, _st = svc.collect_preview(now=time.time(), commit=False)
        self.assertIn("开口风格：像自己刷手机随口冒一句", block)
        self.assertIn("刚出的新图笑死", block)


if __name__ == "__main__":
    unittest.main()

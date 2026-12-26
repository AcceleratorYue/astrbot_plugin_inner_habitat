from __future__ import annotations

import asyncio
import importlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.autonomous_loop import AUTONOMOUS_SOURCE_ID, AutonomousController  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import SpaceEvent  # noqa: E402
from core.projector import Projector  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402


class _MockConvMeta:
    def __init__(self, cid: str, umo: str) -> None:
        self.conversation_id = cid
        self.umo = umo


class _MockConvStore:
    def __init__(self) -> None:
        self.rows: dict[str, _MockConvMeta] = {}

    async def get_metadata(self, cid: str):
        return self.rows.get(cid)


class _MockDB:
    def __init__(self) -> None:
        self.conversation_store = _MockConvStore()
        self.seq = 0

    async def create_conversation(self, *, user_id: str, platform_id: str, title: str = "", **kwargs):
        self.seq += 1
        cid = f"auto_cid_{self.seq}"
        meta = _MockConvMeta(cid, user_id)
        self.conversation_store.rows[cid] = meta
        return meta


class _MockConvManager:
    def __init__(self) -> None:
        self.db = _MockDB()
        self.sel_conv_id = "admin_active_cid"


class _MockPlatform:
    def __init__(self, pid: str) -> None:
        from astrbot.core.platform.platform_metadata import PlatformMetadata

        self._meta = PlatformMetadata(name="aiocqhttp", description="mock", id=pid)

    def meta(self):
        return self._meta


class _MockQueue:
    def __init__(self) -> None:
        self.items = []

    async def put(self, item) -> None:
        self.items.append(item)


class _MockContext:
    def __init__(self) -> None:
        self.conversation_manager = _MockConvManager()
        self._queue = _MockQueue()
        self._platforms = {"napcat": _MockPlatform("napcat")}

    def get_platform_inst(self, pid: str):
        return self._platforms.get(pid)

    def get_event_queue(self):
        return self._queue


class TestAstrBotHostSDKIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = MemoryFieldStore(self.root / "plugin_data" / "habitat.db")
        self.gm = SpaceGM(self.root / "Space", self.store)
        self.gm.ensure_dirs_and_agent_files()
        self.gm.rebuild_projections()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_01_provider_request_and_temp_textpart_invariance(self) -> None:
        prev_cwd = os.getcwd()
        astro_cwd = self.root / "astrbot_cwd_1"
        astro_cwd.mkdir(parents=True, exist_ok=True)
        os.chdir(astro_cwd)
        try:
            from astrbot.core.agent.message import TextPart
            from astrbot.core.provider.entities import ProviderRequest

            req = ProviderRequest(
                prompt="在干嘛呀？",
                session_id="napcat:GroupMessage:1001",
                system_prompt="BASE_SYSTEM_PROMPT_FIXED",
                contexts=[
                    {"role": "user", "content": "晚上好"},
                    {"role": "assistant", "content": "晚上好呀~"},
                ],
            )
            sys_before = req.system_prompt
            ctx_before = list(req.contexts)
            now = time.time()
            self.gm.record_external_event(
                SpaceEvent(
                    event_id="evt_sdk_1",
                    ts=now,
                    kind="feed",
                    actor_id="10002",
                    actor_name="访客A",
                    source_umo="napcat:GroupMessage:1001",
                    trust_tier="member",
                    item_key="rice",
                    display_name="热白饭",
                    payload={"raw_text": "递来热白饭"},
                    idempotency_key="sdk_k1",
                ),
                create_item={
                    "item_id": "item_sdk_1",
                    "physical_props": {"temp": "hot", "freshness_half_life_sec": 3600},
                },
            )
            proj = Projector(self.store, max_chars=380, inject_minimal_when_neutral=False)
            surfaced = proj.inject_into_request(
                req, actor_id="10002", actor_name="访客A", is_group=True, now=now + 10
            )
            self.assertEqual(surfaced, ["evt_sdk_1"])
            self.assertEqual(req.system_prompt, sys_before)
            self.assertEqual(req.contexts, ctx_before)
            self.assertEqual(len(req.extra_user_content_parts), 1)
            self.assertIsInstance(req.extra_user_content_parts[0], TextPart)
            self.assertTrue(req.extra_user_content_parts[0]._no_save)
        finally:
            os.chdir(prev_cwd)

    def test_02_astrbot_hook_priority_sort_order(self) -> None:
        handlers = [
            ("attention_gate_llm", 900000),
            ("reasoning_guard_llm", 100000),
            ("smart_reply_tag_llm", 90000),
            ("inner_habitat_llm", 5000),
            ("astrna_llm", 1000),
            ("context_aware_llm", -10),
            ("reply_budget_llm", -100000),
        ]
        ordered = [name for name, _ in sorted(handlers, key=lambda x: -x[1])]
        self.assertLess(ordered.index("smart_reply_tag_llm"), ordered.index("inner_habitat_llm"))
        self.assertLess(ordered.index("inner_habitat_llm"), ordered.index("astrna_llm"))

    def test_03_plugin_import_and_llm_tool_docstrings_valid(self) -> None:
        prev = os.getcwd()
        cw = self.root / "import_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            if str(PLUGIN_ROOT.parent) not in sys.path:
                sys.path.insert(0, str(PLUGIN_ROOT.parent))
            mod = importlib.import_module("astrbot_plugin_inner_habitat.main")
            self.assertEqual(mod.VERSION, "0.28.0-alpha")
            self.assertTrue(mod.InnerHabitatPlugin._guide_card_path().is_file())

            # Verify GM 7-tool FunctionTool + ToolSet exports cleanly under real AstrBot v4.30+ schemas
            # AND _GMReadOnlyEvent passes real AstrMessageEvent + AstrAgentContext Pydantic validation!
            from astrbot.api.event import AstrMessageEvent
            from astrbot.core.astr_agent_runtime.context import AstrAgentContext
            from astrbot.core.star.context import Context as _RealAstrContext
            from astrbot_plugin_inner_habitat.core.gm_advisor import GMAdvisorTools, _GMReadOnlyEvent
            from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore

            gm_ev = _GMReadOnlyEvent()
            self.assertIsInstance(gm_ev, AstrMessageEvent)
            # Validate Pydantic field validation on event without constructing full DB Context
            ctx_stub = _RealAstrContext.__new__(_RealAstrContext)
            agent_ctx = AstrAgentContext(context=ctx_stub, event=gm_ev, send_to_user=False)
            self.assertEqual(agent_ctx.permissions.role.value, "admin")
            self.assertFalse(agent_ctx.send_to_user)

            with tempfile.TemporaryDirectory() as td:
                st = MemoryFieldStore(Path(td) / "gm.db")
                svc = GMAdvisorTools(plugin_root=PLUGIN_ROOT, store=st, config={})
                ts = svc.build_toolset([])
                self.assertEqual(len(ts.tools), 12)
                self.assertEqual(len(ts.openai_schema()), 12)
                self.assertIn("function_declarations", ts.google_schema())
                st.close()
            self.assertTrue(hasattr(mod.InnerHabitatPlugin, "tool_home_action"))
            self.assertTrue(hasattr(mod.InnerHabitatPlugin, "tool_wardrobe_action"))
            self.assertTrue(hasattr(mod.InnerHabitatPlugin, "tool_craft_item"))
            self.assertTrue(hasattr(mod.InnerHabitatPlugin, "tool_play_board_game"))
            self.assertTrue(hasattr(mod.InnerHabitatPlugin, "tool_space_interact"))
        finally:
            os.chdir(prev)

    def test_04_real_agent_wakeup_event_and_preemption(self) -> None:
        prev = os.getcwd()
        cw = self.root / "wakeup_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            async def run():
                from datetime import datetime

                ctx = _MockContext()
                cur_hr = datetime.now().hour
                # Ensure test_04's daytime preemption check runs deterministically regardless of wall-clock hour
                sleep_s = (cur_hr + 2) % 24
                sleep_e = (cur_hr + 3) % 24
                ctrl = AutonomousController(
                    context=ctx,
                    config={
                        "admin_umo": "napcat:FriendMessage:10001",
                        "autonomous_idle_guard_seconds": 60,
                        "sleep_start_hour": sleep_s,
                        "sleep_end_hour": sleep_e,
                    },
                    store=self.store,
                    space_gm=self.gm,
                )
                ctrl.notify_admin_activity(now=time.time())
                ok_defer, msg_defer = await ctrl.wake_once(reason="clock", force=False)
                self.assertFalse(ok_defer)
                self.assertIn("刚发言不久", msg_defer)

                ok_wake, _ = await ctrl.wake_once(reason="manual", force=True)
                self.assertTrue(ok_wake)
                self.assertEqual(len(ctx._queue.items), 1)
                ev = ctx._queue.items[0]
                self.assertEqual(ev.source, "background_task")
                self.assertEqual(ev.source_id, AUTONOMOUS_SOURCE_ID)
                self.assertEqual(ev.role, "admin")
                self.assertEqual(ev.agent_session.session_id, "auto_cid_1")
                self.assertFalse(ev.get_extra("enable_streaming"))
                self.assertTrue(ev.get_extra("_send_gate_internal"))
                sig = ev.get_extra("_background_stop_signal")
                self.assertIsInstance(sig, asyncio.Event)
                ctrl.notify_admin_activity()
                self.assertTrue(sig.is_set())

            asyncio.run(run())
        finally:
            os.chdir(prev)

    def test_05_metadata_viewspec_validation(self) -> None:
        prev = os.getcwd()
        cw = self.root / "viewspec_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            from astrbot.core.message.interactive_ui import ViewSpec

            meta = yaml.safe_load((PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
            self.assertEqual(meta["version"], "0.28.0-alpha")
            raw_views = meta.get("views", [])
            self.assertEqual(len(raw_views), 1)
            spec = ViewSpec.model_validate(raw_views[0])
            self.assertEqual(spec.target, "plugin_page")
            self.assertTrue((PLUGIN_ROOT / spec.entry).is_file())
        finally:
            os.chdir(prev)

    def test_06_companion_plugins_soft_coupling_smoke(self) -> None:
        """Verify reply_budget & suanle_bushuo read InnerHabitat event extras cleanly without hard deps."""
        prev = os.getcwd()
        cw = self.root / "coupling_cwd"
        cw.mkdir(parents=True, exist_ok=True)
        os.chdir(cw)
        try:
            import os as _os
            env_plugins = _os.environ.get("IHH_TEST_COMPANION_PLUGINS_DIR", "").strip()
            candidates: list[Path] = []
            if env_plugins:
                candidates.append(Path(env_plugins))
            astrbot_root_env = _os.environ.get("ASTRBOT_ROOT", "").strip()
            if astrbot_root_env:
                candidates.append(Path(astrbot_root_env) / "data" / "plugins")
            # Pre-chdir cwd was repo root; also check its parent workspace standard layout and sibling plugins
            candidates.append(Path(prev) / "data" / "plugins")
            candidates.append(Path(prev).parent / "data" / "plugins")
            candidates.append(PLUGIN_ROOT.resolve().parent)
            plugins_root = next(
                (c for c in candidates if (c / "astrbot_plugin_reply_budget" / "main.py").is_file() and (c / "astrbot_plugin_suanle_bushuo" / "main.py").is_file()),
                None,
            )
            if plugins_root is None:
                self.skipTest("Companion plugins not found (pass --plugins-dir or IHH_TEST_COMPANION_PLUGINS_DIR to locate them)")
            rb_path = plugins_root / "astrbot_plugin_reply_budget" / "main.py"
            sl_path = plugins_root / "astrbot_plugin_suanle_bushuo" / "main.py"
            if not rb_path.is_file() or not sl_path.is_file():
                self.skipTest("Companion plugins not present on this host")

            import importlib.util

            def _load_mod(name: str, path: Path):
                spec = importlib.util.spec_from_file_location(name, str(path))
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                return mod

            from astrbot.core.provider.entities import ProviderRequest

            class _FakeEvt:
                def __init__(self, msg: str) -> None:
                    self.message_str = msg
                    self.unified_msg_origin = "napcat:FriendMessage:10001"
                    self._extras = {
                        "_habitat_budget_scale": 0.42,
                        "_habitat_sleep_silence_nudge": "strong",
                        "_habitat_sleep_silence_reason": "夜深正在熟睡",
                    }

                def get_extra(self, k, d=None):
                    return self._extras.get(k, d)

                def set_extra(self, k, v):
                    self._extras[k] = v

                def get_sender_id(self):
                    return "10001"

                def get_group_id(self):
                    return ""

                def is_private_chat(self):
                    return True

                def get_platform_name(self):
                    return "aiocqhttp"

                def is_stopped(self):
                    return False

            rb_mod = _load_mod("_rb_test", rb_path)
            rb = rb_mod.ReplyBudgetPlugin(
                context=type("Ctx", (), {})(),
                config={"enable": True, "human_speech_mode": True, "direct_target_chars": 20, "direct_max_chars": 30},
            )
            req = ProviderRequest(prompt="晚安", session_id="s1", system_prompt="SYS")
            req.func_tool = {"keep_silent": object()}
            ev = _FakeEvt("睡了吗")
            block = rb._soft_budget_block(ev, req)
            # 20 * 0.42 => 8 chars; strong sleep silence nudge included!
            self.assertIn("8 字左右", block)
            self.assertIn("深睡", block)

            sl_mod = _load_mod("_sl_test", sl_path)
            sl = sl_mod.Main(
                context=type("Ctx", (), {"get_config": lambda _s: {"admins_id": []}})(),
                config={"enable": True, "silence_tool_enable": True},
            )
            asyncio.run(sl.on_llm_request(ev, req))
            joined = "\n".join(getattr(p, "text", "") for p in req.extra_user_content_parts)
            self.assertIn("内生生物钟强引导", joined)
            self.assertIn("夜深正在熟睡", joined)
        finally:
            os.chdir(prev)


if __name__ == "__main__":
    unittest.main(verbosity=2)

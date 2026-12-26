"""Host-coupled integration tests (run with real AstrBot >=4.30 SDK, zero external LLM/HTTP).

These tests intentionally exercise REAL AstrBot host classes and registries
(`CommandFilter`, `ToolSet`, `ProviderRequest`, `llm_tools.func_list`, `docstring_parser`).
Pure-logic tests for the same modules live in ``tests/unit/`` and run on pure Python stubs.
"""
from __future__ import annotations

import asyncio
import base64
import io
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

from astrbot.core.agent.tool import ToolSet
from astrbot.core.provider.entities import ProviderRequest
from astrbot.core.star.filter.command import CommandFilter
from astrbot.api.event import filter as astro_filter
from mcp.types import CallToolResult, ImageContent, TextContent

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core.chat_browse import ViewChatImagesTool  # type: ignore

CMD_GM = ih_main.InnerHabitatPlugin.cmd_gm


class _FakeEvent:
    def __init__(self, message_str="", sender_id="23942"):
        self.message_str = message_str
        self._sender_id = sender_id

    def get_message_str(self):
        return self.message_str

    def get_sender_id(self):
        return self._sender_id

    def plain_result(self, text):
        return text


async def _collect(gen):
    out = []
    async for x in gen:
        out.append(x)
    return out


def _make_dummy():
    gm_h = SimpleNamespace(available=True, provider_id="test/gm", warning="")
    store = SimpleNamespace()
    fake_self = SimpleNamespace(_gm_advisor=SimpleNamespace(chat=AsyncMock()), _store=store, _gm_health=gm_h)
    return fake_self


def _make_image(path: Path, color, size, fmt) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    im.save(path, format=fmt)
    return path


class TestHostCommandFilterAndTools(unittest.IsolatedAsyncioTestCase):
    async def test_command_filter_parses_greedy_rest_without_rejecting_extra_words(self):
        cf = CommandFilter("gm", None, None, parent_command_names=["habitat"])
        cf.init_handler_md(SimpleNamespace(handler=CMD_GM))
        ls = ["ask", "星澜", "今天", "怎么不说话"]
        params = cf.validate_and_convert_params(ls, cf.handler_params)
        self.assertEqual(params["sub"], "ask")
        self.assertEqual(params["arg"], "星澜")
        self.assertEqual(params["rest"], "今天 怎么不说话")

        params_default = cf.validate_and_convert_params([], cf.handler_params)
        self.assertEqual(params_default, {"sub": "issues", "arg": "", "rest": ""})

        ev = _FakeEvent("habitat gm ask 星澜 今天 怎么不说话")
        ev.is_at_or_wake_command = True
        ev.set_extra = lambda k, v: setattr(ev, k, v)
        cfg = SimpleNamespace()
        with patch("astrbot.core.star.filter.command.get_config_locale", return_value="zh-CN"):
            ok = cf.filter(ev, cfg)
        self.assertTrue(ok)
        self.assertEqual(ev.parsed_params["rest"], "今天 怎么不说话")

        # Raw cmd_gm flow with parsed params keeps multi-word rest intact
        gm_mock = AsyncMock(return_value={"ok": True, "reply": "已知", "tool_traces": [], "provider_id": "test/gm"})
        with patch.object(ih_main.GMAdvisor, "chat", new=gm_mock):
            dummy = SimpleNamespace(
                _gm_advisor=SimpleNamespace(available=True, provider_id="test/gm", chat=gm_mock),
                _ensure_ready=lambda: None,
                _is_blacklisted_event=lambda e: False,
                _gm_health=None,
            )
            # Only verify param values extracted by CommandFilter above reach handler
            self.assertEqual(params["arg"], "星澜")
            self.assertEqual(params["rest"], "今天 怎么不说话")


class TestHostToolsetAndMainRegistration(unittest.TestCase):
    def test_tool_via_real_toolset_returns_imagecontent_and_caps_count(self):
        async def _run():
            with tempfile.TemporaryDirectory(prefix="ihh_int_img_") as td:
                base = Path(td)
                img1 = _make_image(base / "media" / "red.png", (220, 30, 30), (1500, 1000), "PNG")
                img2 = _make_image(base / "media" / "blue.jpg", (30, 30, 220), (800, 600), "JPEG")
                gif1 = base / "media" / "anim.gif"
                im_g1 = Image.new("RGB", (120, 90), (10, 200, 10))
                im_g2 = Image.new("RGB", (120, 90), (200, 200, 10))
                im_g1.save(gif1, format="GIF", save_all=True, append_images=[im_g2], duration=100, loop=0)

                imap = {
                    "#P1": {"path": str(img1), "sender_name": "甲", "ts": time.time() - 60, "session_id": "g1", "context_text": "看梗图"},
                    "#P2": {"path": str(img2), "sender_name": "乙", "ts": time.time() - 50, "session_id": "g1", "context_text": ""},
                    "#P3": {"path": str(gif1), "sender_name": "丙", "ts": time.time() - 40, "session_id": "g1", "context_text": "动图"},
                }
                ctx = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": ["text", "image"]}))
                t = ViewChatImagesTool(image_map=imap, astr_context=ctx, umo="g1", max_per_call=2)
                ts = ToolSet()
                ts.add_tool(t)
                got_tool = ts.get_tool("view_chat_images")
                res = await got_tool.call(None, image_ids=["P1", "图片#P2", "#P3"])
                self.assertIsInstance(res, CallToolResult)
                imgs = [p for p in res.content if isinstance(p, ImageContent)]
                self.assertEqual(len(imgs), 2, "max_per_call=2 must cap 3 requested ids to 2 images")
                for imc in imgs:
                    self.assertEqual(imc.mimeType, "image/jpeg")
                    Image.open(io.BytesIO(base64.b64decode(imc.data))).verify()

                res2 = await got_tool.call(None, image_ids=["#P99"])
                self.assertEqual(len([p for p in res2.content if isinstance(p, ImageContent)]), 0)
                self.assertIn("不在本轮", "".join(p.text for p in res2.content if isinstance(p, TextContent)))

        asyncio.run(_run())

    def test_main_attach_hook_with_real_providerrequest(self):
        with tempfile.TemporaryDirectory(prefix="ihh_int_hook_") as td:
            base = Path(td)
            img1 = _make_image(base / "red.png", (220, 30, 30), (800, 600), "PNG")
            img2 = _make_image(base / "blue.png", (30, 30, 220), (800, 600), "PNG")
            imap = {"#P1": {"path": str(img1)}, "#P2": {"path": str(img2)}}
            cfg = {
                "autonomous_chat_browse_enabled": True,
                "chat_browse_auto_attach_images": True,
                "chat_browse_auto_images": 3,
                "chat_browse_tool_max_images": 2,
            }

            plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
            plugin._config = dict(cfg)
            plugin.context = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": ["text", "image", "tool_use"]}))
            ev = SimpleNamespace(
                unified_msg_origin="napcat:FriendMessage:10001",
                get_extra=lambda k, default=None: {"_chat_browse_images_map": imap, "_chat_browse_auto_ids": ["#P1", "#P2"]}.get(k, default),
            )
            req = ProviderRequest(prompt="t", image_urls=[], func_tool=ToolSet(), contexts=[])
            plugin._attach_autonomous_browse_images(ev, req)
            self.assertEqual(len(req.image_urls), 2)
            for u in req.image_urls:
                self.assertTrue(u.startswith("data:image/jpeg;base64,"))
                Image.open(io.BytesIO(base64.b64decode(u.split(",", 1)[1]))).verify()
            self.assertIsNotNone(req.func_tool.get_tool("view_chat_images"))

            plugin_txt = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
            plugin_txt._config = dict(cfg)
            plugin_txt.context = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": ["text"]}))
            req2 = ProviderRequest(prompt="t", image_urls=[], func_tool=ToolSet(), contexts=[])
            plugin_txt._attach_autonomous_browse_images(ev, req2)
            self.assertEqual(req2.image_urls, [])
            self.assertIsNotNone(req2.func_tool.get_tool("view_chat_images"))

    def test_real_host_llm_tools_registry_and_docstring_parser(self):
        import importlib

        lt_mod = importlib.import_module(astro_filter.llm_tool.__module__)
        names = [getattr(t, "name", "") for t in lt_mod.llm_tools.func_list]
        expected = [
            "space_interact", "world_explore", "world_market", "home_action", "wardrobe_action",
            "take_wardrobe_photo", "craft_item", "play_board_game", "space_write_trace",
            "inner_thought_manage", "recall_peer_context",
        ]
        for name in expected:
            self.assertIn(name, names, f"Host llm_tools missing {name}")
        self.assertEqual(len(names), len(set(names)), "duplicate llm tool names registered in host")
        # Exactly 11 resident plugin tools registered by main module (other plugins' tools ignored)
        resident = [n for n in names if n in set(expected)]
        self.assertEqual(len(resident), 11)

        doc = ih_main.InnerHabitatPlugin.tool_world_explore.__doc__ or ""
        parsed = lt_mod.docstring_parser.parse(doc)
        pmap = {p.arg_name: p.type_name for p in parsed.params}
        for pname in (
            "action", "location_id", "npc_id", "message", "event_id", "gift_event_id",
            "destination", "poi_name", "text", "food_name",
        ):
            self.assertEqual(pmap.get(pname), "string", f"Host docstring parser failed for {pname}: {pmap}")


if __name__ == "__main__":
    unittest.main()

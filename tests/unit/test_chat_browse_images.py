"""Offline tests for image-faithful autonomous browse: inline anchors, auto-attached images and view_chat_images tool."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
if r"D:\QQbot\astrbot" not in sys.path:
    sys.path.insert(0, r"D:\QQbot\astrbot")

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore
from astrbot_plugin_inner_habitat.core import autonomous_loop as al_mod  # type: ignore
from astrbot_plugin_inner_habitat.core.autonomous_loop import AutonomousController  # type: ignore
from astrbot_plugin_inner_habitat.core.chat_browse import (  # type: ignore
    ChatBrowseService,
    ViewChatImagesTool,
    prepare_image_for_model,
    strip_view_chat_images,
)
from astrbot_plugin_inner_habitat.core.memory_field import MemoryFieldStore  # type: ignore
from astrbot_plugin_inner_habitat.core.quiet_resolver import QuietHoursResolver  # type: ignore

from astrbot.core.agent.tool import ToolSet  # noqa: E402
from astrbot.core.provider.entities import ProviderRequest  # noqa: E402
from mcp.types import CallToolResult, ImageContent, TextContent  # noqa: E402


def _make_real_image(path: Path, color=(200, 60, 60), size=(1400, 900), fmt="PNG") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    im.save(path, format=fmt)
    return path


class TestChatBrowseImages(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ihh_cb_img_test_")
        base = Path(self.td.name)
        pdir = base / "plugin_data"
        self.arc_db = pdir / "astrbot_plugin_livingarchive" / "archive.db"
        self.arc_db.parent.mkdir(parents=True, exist_ok=True)
        inner_dir = pdir / "astrbot_plugin_inner_habitat"
        inner_dir.mkdir(parents=True, exist_ok=True)

        conn = self._arc_conn()
        conn.executescript(
            """
            CREATE TABLE archive_sessions (session_id TEXT PRIMARY KEY, session_type TEXT, group_id TEXT, first_ts REAL, last_ts REAL, message_count INTEGER);
            CREATE TABLE archive_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, session_id TEXT, session_type TEXT, group_id TEXT,
                role TEXT, sender_id TEXT, sender_name TEXT, content TEXT, content_type TEXT, media_json TEXT, timestamp REAL
            );
            """
        )
        conn.commit()
        conn.close()

        self.store = MemoryFieldStore(inner_dir / "habitat.db")
        self.now = time.time()
        self.cfg = {
            "autonomous_chat_browse_enabled": True,
            "chat_browse_source": "archive",
            "bot_names": ["星澜"],
            "session_blacklist": [],
            "chat_browse_auto_attach_images": True,
            "chat_browse_auto_images": 3,
            "chat_browse_tool_max_images": 2,
        }
        self.img1 = _make_real_image(self.arc_db.parent / "media" / "2026" / "12" / "red.png", (220, 30, 30), (1500, 1000), "PNG")
        self.img2 = _make_real_image(self.arc_db.parent / "media" / "2026" / "12" / "blue.jpg", (30, 30, 220), (800, 600), "JPEG")
        self.gif1 = self.arc_db.parent / "media" / "2026" / "12" / "anim.gif"
        im_g1 = Image.new("RGB", (120, 90), (10, 200, 10))
        im_g2 = Image.new("RGB", (120, 90), (200, 200, 10))
        self.gif1.parent.mkdir(parents=True, exist_ok=True)
        im_g1.save(self.gif1, format="GIF", save_all=True, append_images=[im_g2], duration=100, loop=0)

        # File outside allowed archive media/ root -> must NEVER be indexed
        self.outside_img = _make_real_image(Path(self.td.name) / "secret_outside_media.png", (1, 2, 3), (100, 100), "PNG")

    def tearDown(self):
        self.store.close()
        self.td.cleanup()

    def _arc_conn(self):
        return __import__("sqlite3").connect(str(self.arc_db))

    def _add_group_with_rows(self, session_id: str, rows: list[tuple]):
        gid = session_id.split(":")[-1]
        conn = self._arc_conn()
        conn.execute(
            "INSERT OR REPLACE INTO archive_sessions (session_id, session_type, group_id, first_ts, last_ts, message_count) VALUES (?, 'group', ?, ?, ?, ?)",
            (session_id, gid, rows[0][0] - 10, rows[-1][0], len(rows)),
        )
        for ts, role, sid, sname, content, ctype, mpaths in rows:
            mj = json.dumps([{"kind": "image", "path": str(p)} for p in mpaths], ensure_ascii=False) if mpaths else ""
            conn.execute(
                "INSERT INTO archive_messages (platform, session_id, session_type, group_id, role, sender_id, sender_name, content, content_type, media_json, timestamp) VALUES ('aiocqhttp', ?, 'group', ?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, gid, role, sid, sname, content, ctype, mj, ts),
            )
        conn.commit()
        conn.close()

    def _svc(self) -> ChatBrowseService:
        return ChatBrowseService(self.store, self.cfg, quiet_resolver=QuietHoursResolver(context=None), archive_db_path=self.arc_db)

    def test_01_inline_image_order_text_and_outside_root_rejection(self):
        sid = "napcat:GroupMessage:6601"
        self._add_group_with_rows(sid, [
            (self.now - 50, "user", "u1", "甲", "你们看这个图笑死", "text", []),
            (self.now - 49, "user", "u1", "甲", f"[图片: {self.img1}]", "image", [self.img1]),
            (self.now - 48, "user", "u2", "乙", "确实离谱，尤其是右边那个", "text", []),
            (self.now - 47, "user", "u2", "乙", f"那这个呢 [图片: {self.img2}]", "image+text", [self.img2]),
            (self.now - 46, "user", "u3", "丙", "哈哈哈哈哈赞同", "text", []),
            (self.now - 45, "user", "u4", "丁", f"[图片: {self.outside_img}]", "image", [self.outside_img]),
            (self.now - 44, "user", "u5", "戊", "[图片: D:\\nonexistent\\gone.jpg]", "image", ["D:\\nonexistent\\gone.jpg"]),
        ])
        svc = self._svc()
        block, _c, stats = svc.collect_preview(now=self.now, commit=False)
        # Strict chronological order of text and inline image tokens
        i1 = block.index("你们看这个图笑死")
        i2 = block.index("[图片 #P1]")
        i3 = block.index("确实离谱，尤其是右边那个")
        i4 = block.index("那这个呢")
        i5 = block.index("[图片 #P2]")
        i6 = block.index("哈哈哈哈哈赞同")
        self.assertTrue(i1 < i2 < i3 < i4 < i5 < i6, f"Image anchors must preserve exact chronological context order: {[i1,i2,i3,i4,i5,i6]}")
        # Zero local path leak and outside-media file never indexed
        self.assertNotIn("red.png", block)
        self.assertNotIn("blue.jpg", block)
        self.assertNotIn("secret_outside_media", block)
        self.assertNotIn("nonexistent", block)
        self.assertIn("[图片（原图已过期/暂不可读）]", block)
        img_map = svc.last_preview_image_map()
        self.assertEqual(set(img_map.keys()), {"#P1", "#P2"}, f"Only #P1 and #P2 inside media root should be viewable, got {list(img_map.keys())}")
        self.assertEqual(img_map["#P1"]["path"], str(self.img1.resolve()))
        self.assertTrue(st1_ok := stats["auto_image_ids"], "Auto image ids should be non-empty")
        self.assertTrue(set(stats["auto_image_ids"]).issubset({"#P1", "#P2"}))

    def test_02_prepare_image_for_model_gif_png_and_corrupt(self):
        b64, mime = prepare_image_for_model(self.gif1, max_side=512)
        self.assertEqual(mime, "image/jpeg")
        raw = base64.b64decode(b64)
        im = Image.open(io.BytesIO(raw))
        self.assertEqual(im.format, "JPEG")
        self.assertLessEqual(max(im.size), 512)

        b64_png, mime_png = prepare_image_for_model(self.img1, max_side=1024)
        im2 = Image.open(io.BytesIO(base64.b64decode(b64_png)))
        self.assertEqual(im2.format, "JPEG")
        self.assertLessEqual(max(im2.size), 1024)

        bad = self.arc_db.parent / "media" / "broken.jpg"
        bad.write_bytes(b"not an image at all")
        self.assertIsNone(prepare_image_for_model(bad))
        self.assertIsNone(prepare_image_for_model(Path(self.td.name) / "missing_xyz.png"))

    def test_03_tool_via_real_toolset_returns_imagecontent_and_caps_count(self):
        async def _run():
            imap = {
                "#P1": {"path": str(self.img1), "sender_name": "甲", "ts": self.now - 60, "session_id": "g1", "context_text": "看梗图"},
                "#P2": {"path": str(self.img2), "sender_name": "乙", "ts": self.now - 50, "session_id": "g1", "context_text": ""},
                "#P3": {"path": str(self.gif1), "sender_name": "丙", "ts": self.now - 40, "session_id": "g1", "context_text": "动图"},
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
                raw = base64.b64decode(imc.data)
                Image.open(io.BytesIO(raw)).verify()

            # Non-existent ID returns text only, no exception
            res2 = await got_tool.call(None, image_ids=["#P99"])
            self.assertEqual(len([p for p in res2.content if isinstance(p, ImageContent)]), 0)
            self.assertIn("不在本轮", "".join(p.text for p in res2.content if isinstance(p, TextContent)))

        asyncio.run(_run())

    def test_04_tool_vision_unsupported_returns_text_and_zero_images(self):
        async def _run():
            imap = {"#P1": {"path": str(self.img1), "sender_name": "甲", "ts": self.now, "session_id": "g", "context_text": ""}}
            for prov in (SimpleNamespace(provider_config={"modalities": ["text"]}), None):
                ctx = SimpleNamespace(get_using_provider=lambda umo=None, _p=prov: _p)
                t = ViewChatImagesTool(image_map=imap, astr_context=ctx, umo="g")
                res = await t.call(None, image_ids=["#P1"])
                self.assertEqual(len([p for p in res.content if isinstance(p, ImageContent)]), 0)
            # modalities None -> treated vision-capable per context_aware convention
            ctx_open = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": None}))
            t_open = ViewChatImagesTool(image_map=imap, astr_context=ctx_open, umo="g")
            r_open = await t_open.call(None, image_ids=["#P1"])
            self.assertEqual(len([p for p in r_open.content if isinstance(p, ImageContent)]), 1)

        asyncio.run(_run())

    def test_05_main_attach_hook_mounts_tool_and_data_urls_respecting_vision(self):
        plugin = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin._config = dict(self.cfg)
        imap = {
            "#P1": {"path": str(self.img1)},
            "#P2": {"path": str(self.img2)},
        }

        # Vision supported provider -> attaches data URLs & mounts tool
        plugin.context = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": ["text", "image", "tool_use"]}))
        ev = SimpleNamespace(
            unified_msg_origin="napcat:FriendMessage:2394211873",
            get_extra=lambda k, default=None: {"_chat_browse_images_map": imap, "_chat_browse_auto_ids": ["#P1", "#P2"]}.get(k, default),
        )
        req = ProviderRequest(prompt="t", image_urls=[], func_tool=ToolSet(), contexts=[])
        plugin._attach_autonomous_browse_images(ev, req)
        self.assertEqual(len(req.image_urls), 2)
        for u in req.image_urls:
            self.assertTrue(u.startswith("data:image/jpeg;base64,"))
            Image.open(io.BytesIO(base64.b64decode(u.split(",", 1)[1]))).verify()
        self.assertIsNotNone(req.func_tool.get_tool("view_chat_images"))

        # Non-vision model -> zero image_urls injected (never 400s text-only APIs), tool still available with guard text
        plugin_txt = ih_main.InnerHabitatPlugin.__new__(ih_main.InnerHabitatPlugin)
        plugin_txt._config = dict(self.cfg)
        plugin_txt.context = SimpleNamespace(get_using_provider=lambda umo=None: SimpleNamespace(provider_config={"modalities": ["text"]}))
        req2 = ProviderRequest(prompt="t", image_urls=[], func_tool=ToolSet(), contexts=[])
        plugin_txt._attach_autonomous_browse_images(ev, req2)
        self.assertEqual(req2.image_urls, [])
        self.assertIsNotNone(req2.func_tool.get_tool("view_chat_images"))

    def test_06_strip_view_chat_images_keeps_real_user_images_untouched(self):
        tool_marker = "[Image from tool 'view_chat_images', path='/tmp/x.jpg']"
        contexts = [
            {"role": "user", "content": [
                {"type": "text", "text": tool_marker},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,TOOLIMG"}},
            ]},
            {"role": "user", "content": [
                {"type": "text", "text": "看我发的猫"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,USERIMG"}},
            ]},
        ]
        cleaned, removed = strip_view_chat_images(contexts)
        self.assertEqual(removed, 1)
        self.assertEqual(cleaned[0]["content"], [{"type": "text", "text": "[此前用 view_chat_images 查看的群聊图片已收起；如确需复查可按 #P 编号再次调用工具。]"}])
        self.assertEqual(cleaned[1]["content"][1]["image_url"]["url"], "data:image/jpeg;base64,USERIMG")

    def test_07_wake_once_puts_image_map_on_event_extras(self):
        sid = "napcat:GroupMessage:6607"
        self._add_group_with_rows(sid, [
            (self.now - 40, "user", "u77", "同好", f"星澜快看这张 [图片: {self.img2}]", "image+text", [self.img2]),
        ])
        svc = self._svc()

        class _Q:
            def __init__(self):
                self.items = []
            async def put(self, ev):
                self.items.append(ev)

        fq = _Q()
        ctx = SimpleNamespace(
            get_platform_inst=lambda pid: SimpleNamespace(meta=lambda: SimpleNamespace(id=pid, name="aiocqhttp")),
            get_db=lambda: SimpleNamespace(
                conversation_store=SimpleNamespace(get_metadata=lambda cid: _async_ret(SimpleNamespace(umo="napcat:FriendMessage:2394211873"))),
                create_conversation=lambda **kw: _async_ret(SimpleNamespace(conversation_id="cid_img_wake")),
            ),
            get_event_queue=lambda: fq,
        )
        ctl = AutonomousController(
            context=ctx,
            config={"admin_umo": "napcat:FriendMessage:2394211873", "autonomous_chat_browse_enabled": True},
            store=self.store,
            space_gm=SimpleNamespace(root=Path(self.td.name), glance_file=Path(self.td.name) / "none.md"),
            quiet_resolver=QuietHoursResolver(context=None),
            chat_browse=svc,
        )
        with patch.object(al_mod, "require_service", new=AsyncMock(return_value=None)):
            ok, msg = asyncio.run(ctl.wake_once(reason="img_test", force=True))
        self.assertTrue(ok, msg)
        ev = fq.items[0]
        emap = ev.get_extra("_chat_browse_images_map", {})
        self.assertIn("#P1", emap)
        auto_ids = ev.get_extra("_chat_browse_auto_ids", [])
        self.assertIn("#P1", auto_ids)
        self.assertIn("[图片 #P1]", str(ev.message_str))


async def _async_ret(v):
    return v


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.capabilities import CapabilityMatrix  # noqa: E402
from core.config_utils import DEFAULTS, resolve_extractor_provider  # noqa: E402
from core.cot_extractor import ExtractorCircuitBreaker, build_extraction_system_prompt  # noqa: E402
from core.integrations import BuiltinAttentionModulator  # noqa: E402
from core.lexicon import build_contraband_regex  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.profile import PersonaProfile, resolve_persona_profile_async, resolve_persona_profile_sync  # noqa: E402
from core.space_gm import SpaceGM  # noqa: E402
from core.theme_manager import ThemeManager, validate_theme_manifest  # noqa: E402
from plugin_api.web_api import HabitatWebApi  # noqa: E402


class _MockPlugin:
    def __init__(self, root: Path, config: dict | None = None) -> None:
        self._version = "0.24.0-beta.2"
        self.context = None
        self._config = config or {"enable": True, "theme_id": "neutral", "persona_name": "小橘"}
        self._data_dir = root / "pdata"
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._capabilities = CapabilityMatrix.probe(None)
        self._persona = resolve_persona_profile_sync(config=self._config, data_dir=self._data_dir)
        self._store = MemoryFieldStore(root / "habitat.db")
        self._space_gm = SpaceGM(
            root / "space",
            self._store,
            persona_name=self._persona.name,
            world_name=self._persona.terms.world_name,
        )
        self._breaker = ExtractorCircuitBreaker()
        self._extractor_health = resolve_extractor_provider(None, {})

    def _ensure_ready(self) -> None:
        return None

    def _is_inject_enabled(self) -> bool:
        return True

    def _is_auto_enabled(self) -> bool:
        return False

    def _gm_log_path(self) -> Path:
        return self._data_dir / "gm.log"

    def _gm_obs_md_path(self) -> Path:
        return self._data_dir / "GM运行观察.md"

    def _save_cfg_flag(self, k: str, v: bool) -> None:
        self._config[k] = v

    def _save_cfg_value(self, k: str, v) -> None:
        self._config[k] = v


class TestV216BetaGenericRelease(unittest.TestCase):
    def test_01_persona_profile_4_tier_resolution_and_host_persona(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dd = Path(td)
            (dd / "profiles").mkdir(parents=True, exist_ok=True)
            (dd / "profiles" / "default.json").write_text(
                json.dumps({"name": "FileBot", "world_name": "文件小屋"}, ensure_ascii=False),
                encoding="utf-8",
            )

            # 1. Host persona wins when plugin_config is empty
            class _FakePM:
                async def get_default_persona_v3(self, umo=None):
                    return {"name": "Nova", "prompt": "热爱天文与摄影的伙伴"}

            ctx = type("Ctx", (), {"persona_manager": _FakePM()})()
            prof_host = asyncio.run(resolve_persona_profile_async(context=ctx, config={"bind_host_persona": True}, data_dir=dd))
            self.assertEqual(prof_host.name, "Nova")
            self.assertEqual(prof_host.source, "host_persona")
            self.assertIn("天文与摄影", prof_host.role_brief)

            # 2. Explicit plugin_config overrides host_persona
            prof_cfg = asyncio.run(
                resolve_persona_profile_async(context=ctx, config={"persona_name": "小橘", "world_name": "橘子窝"}, data_dir=dd)
            )
            self.assertEqual(prof_cfg.name, "小橘")
            self.assertEqual(prof_cfg.source, "plugin_config")
            self.assertEqual(prof_cfg.terms.world_name, "橘子窝")

            # 3. Profile file fallback when host ignores / returns default
            prof_file = resolve_persona_profile_sync(config={}, data_dir=dd)
            self.assertEqual(prof_file.name, "FileBot")
            self.assertEqual(prof_file.source, "profile_file")

            # 4. Prompt builder injects active persona name cleanly
            sys_p = build_extraction_system_prompt(prof_cfg.name, prof_cfg.role_brief)
            self.assertIn("你是小橘", sys_p)
            self.assertNotIn("星澜", sys_p)

    def test_02_theme_manager_builtin_and_user_pack_bridge_media_isolation(self) -> None:
        builtin_root = PLUGIN_ROOT / "views" / "habitatConsole" / "themes"
        with tempfile.TemporaryDirectory() as td:
            user_root = Path(td) / "themes"
            custom = user_root / "sunset_loft"
            (custom / "assets").mkdir(parents=True, exist_ok=True)
            (custom / "assets" / "day.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
            manifest = {
                "schema": "inner_habitat.theme/2",
                "id": "sunset_loft",
                "meta": {"title": {"zh-CN": "日落阁楼"}},
                "stage": {"aspect": 1.6},
                "rooms": {"dawn": {"image": "assets/day.png"}, "day": {"image": "assets/day.png"}, "dusk": {"image": "assets/day.png"}, "night": {"image": "assets/day.png"}},
                "palette": {"dawn": {}, "day": {}, "dusk": {}, "night": {}},
                "hotspots": [{"id": "w", "drawer": "window", "x": 0.2, "y": 0.3}],
            }
            self.assertEqual(validate_theme_manifest(manifest), [])
            (custom / "theme.json").write_text(json.dumps(manifest), encoding="utf-8")

            tm = ThemeManager(builtin_root=builtin_root, user_root=user_root)
            packs = {p["id"]: p["scope"] for p in tm.list_packs()}
            self.assertEqual(packs.get("neutral"), "builtin")
            self.assertEqual(packs.get("sunset_loft"), "user")

            # Builtin neutral theme uses native WebGL 3D sandbox diorama (zero SVG room files!)
            pl_neutral = tm.build_theme_payload("neutral", persona_name="Nova")
            self.assertEqual(pl_neutral.get("renderer"), "webgl3d")
            self.assertEqual(pl_neutral["__assets"], {})
            self.assertTrue((PLUGIN_ROOT / "views" / "habitatConsole" / "scene3d.js").is_file())

            # User custom pack routes securely via bridge_media (preventing 401/CORS inside sandbox iframe)
            pl_user = tm.build_theme_payload("sunset_loft", persona_name="Nova")
            self.assertEqual(pl_user["__assets"]["assets/day.png"]["kind"], "bridge_media")
            self.assertIn("sunset_loft", pl_user["__assets"]["assets/day.png"]["path"])

    def test_03_web_api_theme_route_and_capabilities_and_builtin_attention(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                api = HabitatWebApi(plg)
                ov = api.build_overview_payload()
                self.assertEqual(ov["persona_name"], "小橘")
                self.assertIn("capabilities", ov)
                self.assertIn("pillow", ov["capabilities"]["capabilities"])
                th = api.build_theme_payload()
                self.assertEqual(th["id"], "neutral")
                self.assertEqual(th["persona_name"], "小橘")

                # Built-in self-sufficient attention modulator works with 0 sibling plugins
                mod = BuiltinAttentionModulator()
                fake_bio = type("Bio", (), {"reply_desire": 0.10, "attention_threshold_offset": 0.8, "budget_scale": 0.5, "is_sleeping": True, "woken_turns_during_sleep": 2})()
                res = mod.modulate(bio=fake_bio, is_group=True, is_admin=False, is_urgent=False)
                self.assertEqual(res.silence_hint, "strong")
            finally:
                plg._store.close()

    def test_04_public_main_release_zero_ip_and_zero_heavy_assets(self) -> None:
        rx = re.compile(r"星澜|澜澜|维[Cc]|550W|MOSS|鲸鱼娘|星海")
        offenders: list[str] = []
        for p in sorted(PLUGIN_ROOT.rglob("*")):
            if not p.is_file() or p.suffix not in {".py", ".js", ".html", ".css", ".json", ".yaml"}:
                continue
            if "tests" in p.parts:
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if rx.search(txt):
                offenders.append(str(p.relative_to(PLUGIN_ROOT)))
        self.assertEqual(offenders, [], f"Hardcoded IP/persona strings left in: {offenders}")

        # Verify lightweight distribution size (zero heavy PNG/JPG backgrounds; pure JS WebGL 3D engine stays tiny)
        total_view_bytes = sum(
            p.stat().st_size for p in (PLUGIN_ROOT / "views").rglob("*") if p.is_file()
        )
        self.assertLess(total_view_bytes, 350_000, f"views/ too heavy: {total_view_bytes} bytes")
        self.assertIn("theme_id", DEFAULTS)
        self.assertTrue(build_contraband_regex().search("槟榔"))

    def test_05_weather_fx_strictly_behind_room_diorama_layer(self) -> None:
        css = (PLUGIN_ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")
        fx_m = re.search(r"\.weather-fx-overlay\s*\{[^}]*z-index:\s*(\d+)", css)
        cv_m = re.search(r"#weather-canvas\s*\{[^}]*z-index:\s*(\d+)", css)
        vp_m = re.search(r"\.pan-zoom-viewport\s*\{[^}]*z-index:\s*(\d+)", css)
        self.assertIsNotNone(fx_m)
        self.assertIsNotNone(cv_m)
        self.assertIsNotNone(vp_m)
        assert fx_m and cv_m and vp_m
        self.assertLess(int(fx_m.group(1)), int(vp_m.group(1)))
        self.assertLess(int(cv_m.group(1)), int(vp_m.group(1)))

    def test_06_astrbot_market_compliance_selfie_dedup_and_game_history(self) -> None:
        import yaml
        from core.nl_interaction import parse_game_percent_command
        from tools.habitat_tools import SpaceToolsService

        # 1. Zero `import logging` / `from logging` / `logging.getLogger` / `urllib.request` / `requests` across ALL plugin .py files (including root helpers)!
        checked_py = sorted(
            fp
            for fp in PLUGIN_ROOT.rglob("*.py")
            if "tests" not in fp.parts and "scripts" not in fp.parts
        )
        self.assertIn(PLUGIN_ROOT / "service_compat.py", checked_py)
        for fp in checked_py:
            src = fp.read_text(encoding="utf-8")
            self.assertFalse(
                re.search(
                    r"\bimport logging\b|\bfrom logging\b|logging\.getLogger|urllib\.request|\bimport requests\b|\bfrom requests\b",
                    src,
                ),
                f"Compliance issue in {fp}",
            )

        # 2. metadata.yaml conforms strictly to AstrBot Market validation
        meta = yaml.safe_load((PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "astrbot_plugin_inner_habitat")
        self.assertEqual(meta["version"], "0.24.0-beta.2")
        self.assertIn("desc", meta)
        self.assertNotIn("description", meta)
        self.assertEqual(meta.get("category"), "ai_context")
        self.assertIn("telegram", meta.get("support_platforms", []))
        self.assertIn("discord", meta.get("support_platforms", []))

        # 3. Selfie saved strictly once + normalized game commands & history
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                fake_img = Path(td) / "selfie.png"
                fake_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

                class _FakePublicApi:
                    async def generate_image_files(self, **kw):
                        return type("Res", (), {"ok": True, "paths": [str(fake_img)], "error": ""})()

                img_star = type("ImgStar", (), {"public_api": _FakePublicApi(), "config_manager": None})()
                plg.context = type(
                    "Ctx",
                    (),
                    {
                        "get_registered_star": lambda _s, n: (
                            type("M", (), {"activated": True, "star_cls": img_star})()
                            if n == "astrbot_plugin_image_generation"
                            else None
                        )
                    },
                )()
                plg._tools_svc = SpaceToolsService(plg._store, plg._space_gm, persona_name=plg._persona.name)
                api = HabitatWebApi(plg)

                async def run():
                    ok_p, msg_p, _ = await api.execute_action({"action": "wardrobe_photo"})
                    self.assertTrue(ok_p, msg_p)
                    self.assertEqual(len(plg._store.get_wardrobe_state().recent_photos), 1)

                asyncio.run(run())

                self.assertEqual(parse_game_percent_command("%棋牌状态"), ("status", "", ""))
                self.assertEqual(parse_game_percent_command("%棋牌历史"), ("history", "", ""))
                self.assertEqual(parse_game_percent_command("%21点 抽庄"), ("start_or_move", "blackjack", "抽庄"))
                plg._tools_svc.play_board_game(action="start_or_move", game_type="gomoku", move="H8", umo="g:1")
                ok_st, msg_st, _ = plg._tools_svc.play_board_game(action="status", game_type="", umo="g:1")
                self.assertTrue(ok_st, msg_st)
                hm = api.build_home_payload()
                self.assertIn("history", hm["game_corner"])
                self.assertIn("pvp_finished", hm["game_corner"]["stats"])
            finally:
                plg._store.close()

    def test_07_multi_platform_protocol_probe_and_cross_adapter_compat(self) -> None:
        import time
        import xml.etree.ElementTree as ET
        from core.continuity_monitor import ContinuityMonitor
        from core.multimodal_interaction import extract_visual_payload
        from core.nl_interaction import extract_clean_body_and_targets
        from core.quiet_resolver import _parse_umo_parts

        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            plg = _MockPlugin(Path(td))
            try:
                mon = ContinuityMonitor(boot_ts=now - 120.0)

                # 1. Telegram running -> online; application.running=False -> ws_disconnected
                tg_ok = type("TG", (), {
                    "meta": lambda _s: type("M", (), {"id": "tg_main", "name": "telegram", "adapter_display_name": "Telegram"})(),
                    "status": "running",
                    "application": type("App", (), {"running": True})(),
                })()
                dc_closed = type("DC", (), {
                    "meta": lambda _s: type("M", (), {"id": "dc_main", "name": "discord", "adapter_display_name": "Discord"})(),
                    "status": "running",
                    "client": type("C", (), {"is_closed": lambda _s: True, "is_ready": lambda _s: False})(),
                })()
                wc_only = type("WC", (), {
                    "meta": lambda _s: type("M", (), {"id": "webchat", "name": "webchat", "adapter_display_name": "WebChat"})(),
                    "status": "running",
                })()

                ctx_tg = type("Ctx", (), {"platform_manager": type("PM", (), {"get_insts": lambda _s: [wc_only, tg_ok]})()})()
                s_tg = asyncio.run(mon.probe_platforms(ctx_tg, target_umo="tg_main:FriendMessage:u1", now=now))
                self.assertEqual(s_tg.status, "online")
                self.assertEqual(s_tg.platform_type, "telegram")

                ctx_dc = type("Ctx", (), {"platform_manager": type("PM", (), {"get_insts": lambda _s: [wc_only, dc_closed]})()})()
                s_dc = asyncio.run(mon.probe_platforms(ctx_dc, target_umo="dc_main:ChannelMessage:c1", now=now))
                self.assertEqual(s_dc.status, "ws_disconnected")
                self.assertEqual(s_dc.platform_type, "discord")

                # Debounce enter offline then recover via generic Telegram inbound message!
                mon.step_protocol_state(plg._store, s_dc, now=now)
                tr2, w2 = mon.step_protocol_state(plg._store, s_dc, now=now + 30.0)
                self.assertEqual(tr2, "entered_offline")
                self.assertIsNotNone(w2)
                closed = mon.notify_inbound_message(plg._store, source_umo="telegram:FriendMessage:999", now=now + 120.0)
                self.assertIsNotNone(closed)

                # WebChat-only setup stays online gracefully without complaining about missing NapCat
                ctx_wc = type("Ctx", (), {"platform_manager": type("PM", (), {"get_insts": lambda _s: [wc_only]})()})()
                s_wc = asyncio.run(mon.probe_platforms(ctx_wc, now=now))
                self.assertEqual(s_wc.status, "online")
                self.assertEqual(s_wc.platform_type, "webchat")
            finally:
                plg._store.close()

        # 2. Cross-platform At(user_id=...) & Image(path=...) & Discord Channel UMO parsing
        fake_ev = type("Ev", (), {
            "get_self_id": lambda _s: "bot_888",
            "get_messages": lambda _s: [
                type("At", (), {"type": "at", "user_id": "bot_888"})(),
                type("Plain", (), {"type": "plain", "text": "给你杯热茶"})(),
                type("Image", (), {"type": "image", "path": "/tmp/tea.png"})(),
            ],
        })()
        body, at_bot, foreign_at = extract_clean_body_and_targets(fake_ev)
        self.assertTrue(at_bot)
        self.assertFalse(foreign_at)
        self.assertEqual(body, "给你杯热茶")
        vp = extract_visual_payload(fake_ev)
        self.assertIn("/tmp/tea.png", vp.image_urls)
        self.assertEqual(_parse_umo_parts("discord:ChannelMessage:chan_123"), ("discord", True, "chan_123"))

        # 3. Generic Edition SVG Architecture Tree exists, is valid XML, reflects v0.21.6-beta.4, and is linked in README.md
        svg_path = PLUGIN_ROOT / "docs" / "assets" / "system_architecture.svg"
        self.assertTrue(svg_path.is_file())
        svg_txt = svg_path.read_text(encoding="utf-8")
        ET.fromstring(svg_txt)
        self.assertIn("v0.24.0-beta.2", svg_txt)
        readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("docs/assets/system_architecture.svg", readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)

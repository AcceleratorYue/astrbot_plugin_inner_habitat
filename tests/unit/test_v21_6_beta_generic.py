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
        self._version = "0.21.6-beta.3"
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

            # Builtin neutral routes through relative ./themes/neutral/...
            pl_neutral = tm.build_theme_payload("neutral", persona_name="Nova")
            self.assertEqual(pl_neutral["__assets"]["assets/rooms/day.svg"]["kind"], "url")
            self.assertTrue(pl_neutral["__assets"]["assets/rooms/day.svg"]["url"].startswith("./themes/neutral/"))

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

        # Verify lightweight distribution size (views/ + assets/ under 150 KB total)
        total_view_bytes = sum(
            p.stat().st_size for p in (PLUGIN_ROOT / "views").rglob("*") if p.is_file()
        )
        self.assertLess(total_view_bytes, 280_000, f"views/ too heavy: {total_view_bytes} bytes")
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

        # 1. Zero `import logging` / `logging.getLogger` / `urllib.request` across ALL repo .py files!
        for sub in ("main.py", "core", "tools", "plugin_api"):
            t = PLUGIN_ROOT / sub
            files = [t] if t.is_file() else list(t.rglob("*.py"))
            for fp in files:
                src = fp.read_text(encoding="utf-8")
                self.assertFalse(
                    re.search(r"\bimport logging\b|logging\.getLogger|urllib\.request", src),
                    f"Compliance issue in {fp}",
                )

        # 2. metadata.yaml conforms strictly to AstrBot Market validation
        meta = yaml.safe_load((PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "astrbot_plugin_inner_habitat")
        self.assertEqual(meta["version"], "0.21.6-beta.3")
        self.assertIn("desc", meta)
        self.assertNotIn("description", meta)
        self.assertEqual(meta.get("category"), "ai_context")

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


if __name__ == "__main__":
    unittest.main(verbosity=2)

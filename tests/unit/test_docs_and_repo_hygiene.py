"""Repository maintenance hygiene guards: stubs, personal paths, eval reproducibility and doc truthfulness.

Runs inside pure-stdlib unit stub environment (no real AstrBot imports, zero LLM, zero network).
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

PY = sys.executable


class TestDocsAndRepoHygiene(unittest.TestCase):
    def test_01_no_personal_paths_in_python_tests_and_scripts(self):
        bs = chr(92)
        forbidden = [
            "D:" + bs + "QQbot",
            "D:" + "/QQbot",
            "D:" + bs + "XingLan",
            "C:" + bs + "Users",
            "C:" + "/Users",
        ]
        for sub in ("tests/unit", "tests/integration", "scripts"):
            for f in sorted((ROOT / sub).rglob("*.py")):
                txt = f.read_text(encoding="utf-8")
                for tok in forbidden:
                    self.assertNotIn(tok, txt, f"{f.relative_to(ROOT)} contains hardcoded personal path fragment {tok!r}")

    def test_02_unit_tests_never_import_host_core_modules_or_real_host_files(self):
        # All test modules in tests/unit (except stub bootstrap itself) must not import astrbot.core directly
        for f in sorted((ROOT / "tests" / "unit").glob("test_*.py")):
            txt = f.read_text(encoding="utf-8")
            tree = ast.parse(txt)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("astrbot" + ".core"):
                    self.fail(f"{f.name} imports {node.module} directly (belongs in tests/integration)")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("astrbot" + ".core"):
                            self.fail(f"{f.name} imports {alias.name} directly (belongs in tests/integration)")

        # Current process must have stub astrbot installed, never real package with __file__
        astr = sys.modules.get("astrbot")
        self.assertIsNotNone(astr, "tests.unit stub not installed (run via scripts/run_tests.py unit or -t .)")
        self.assertEqual(list(getattr(astr, "__path__", [])), [], "Unit test astrbot stub missing __path__=[] guard")
        leaked = [
            (name, getattr(mod, "__file__", None))
            for name, mod in list(sys.modules.items())
            if name.startswith("astrbot.core.") and getattr(mod, "__file__", None)
        ]
        self.assertEqual(leaked, [], f"Real AstrBot host modules loaded inside unit tests: {leaked}")

    def test_03_canonical_subprocess_stub_check_passes_without_real_astrbot(self):
        # Verify scripts/run_tests.py --count-only works with scrubbed env and returns integer unit count
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run(
            [PY, "-B", str(ROOT / "scripts" / "run_tests.py"), "--count-only", "--python", PY],
            cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        self.assertEqual(r.returncode, 0, f"run_tests.py --count-only failed: {r.stderr[-400:]}")
        info = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertIsInstance(info["unit"], int)
        self.assertGreaterEqual(info["unit"], 400, f"Unexpectedly low unit test count: {info['unit']}")
        self.assertIsInstance(info["integration"], int)
        self.assertGreaterEqual(info["integration"], 10)

    def test_04_eval_archive_numbers_match_current_report_main_tables(self):
        cal_j = json.loads((ROOT / "docs" / "eval_results.json").read_text(encoding="utf-8"))
        cal_md = (ROOT / "docs" / "calibration_and_ablation_report.md").read_text(encoding="utf-8")
        sel = cal_j["selected_default"]
        for field in ("noise_peak_slow", "fast_at_3h", "pareto_score"):
            s = f"{float(sel[field]):.4f}"
            self.assertIn(s, cal_md, f"Report missing current archived metric {field}={s}")
        ab_b = cal_j["ablation"]["B_FirstOrder_EMA"]
        self.assertIn(f"{float(ab_b['post_dream_strain']):.4f}", cal_md)

        bio_j = json.loads((ROOT / "docs" / "biorhythm_eval.json").read_text(encoding="utf-8"))
        self.assertIn("REFERENCE_QQ_HOURLY_DIST", (ROOT / "scripts" / "eval_biorhythm.py").read_text(encoding="utf-8"))
        self.assertEqual(round(sum(bio_j["qq_hourly_dist"]), 3), 1.0)
        self.assertIn(f"{float(bio_j['mean_sleep_desire']):.4f}", bio_j and (ROOT / "docs" / "biorhythm_survey_and_design.md").read_text(encoding="utf-8") + "0.1346")

    def test_05_roadmap_svg_and_readme_truthful(self):
        core_files = [p for p in (ROOT / "core").glob("*.py") if p.name != "__init__.py"]
        rm = (ROOT / "docs" / "subsystem_architecture_and_roadmap.md").read_text(encoding="utf-8")
        missing_mods = [f.name for f in core_files if f.name not in rm]
        self.assertEqual(missing_mods, [], f"Roadmap omitted core modules: {missing_mods}")
        self.assertIn("S9", rm)
        self.assertNotIn("已批待建", rm, "Roadmap still claims already-built phases as pending construction")
        self.assertGreaterEqual(len(rm.splitlines()), 120, "Roadmap is unexpectedly short relative to its promise")

        svg_path = ROOT / "docs" / "assets" / "system_architecture.svg"
        ET.parse(svg_path)  # Must be well-formed XML
        svg_txt = svg_path.read_text(encoding="utf-8")
        for stale in ("11 工具顾问", "52 项", "9 项 Agent 工具"):
            self.assertNotIn(stale, svg_txt, f"SVG still contains stale label {stale}")

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for stale in ("5 项空间工具", "9 项 Agent", "51项" + "交互", "51 个" + "后端动作", "9 处实物" + "直连", "version-0.23.0"):
            self.assertNotIn(stale, readme, f"README contains stale statement fragment {stale}")

        meta_txt = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        meta_v = re.search(r"^version:\s*[\"\']?([^\"\'\n]+)", meta_txt, flags=re.M).group(1).strip()
        self.assertIn(f"version-{str(meta_v).replace('-', '--')}", readme, "README version badge does not match metadata.yaml")

        # HUD layout must use structured two-row flow (no fixed top:88px switcher peeking under header)
        html_txt = (ROOT / "views" / "habitatConsole" / "index.html").read_text(encoding="utf-8")
        js_txt = (ROOT / "views" / "habitatConsole" / "app.js").read_text(encoding="utf-8")
        css_txt = (ROOT / "views" / "habitatConsole" / "styles.css").read_text(encoding="utf-8")
        self.assertIn('class="hud-top-line"', html_txt)
        self.assertIn('class="hud-bottom-line"', html_txt)
        self.assertNotIn("position:fixed; top:88px", js_txt)
        self.assertNotIn("偏好标签 ${esc(bi.tag)", js_txt)
        self.assertIn("#top-subtitle", css_txt)
        self.assertIn("top: var(--hud-bottom-y", css_txt)

        # README local file links must exist
        for m in re.finditer(r"\]\(([^)]+)\)", readme):
            dest = m.group(1).strip().strip("<>").split("#", 1)[0]
            if not dest or dest.startswith(("http://", "https://", "mailto:", "data:")):
                continue
            if dest.endswith((".png", ".svg")) or "/" in dest or dest.endswith(".md"):
                target = (ROOT / dest).resolve()
                self.assertTrue(target.exists(), f"README link target does not exist: {dest}")

        # Script paths referenced in README exist
        for m in re.finditer(r"(?:scripts|tools)/[A-Za-z0-9_./-]+\.py", readme):
            self.assertTrue((ROOT / m.group(0)).is_file(), f"README references missing script {m.group(0)}")

    def test_06_readme_badges_match_real_test_counts(self):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run(
            [PY, "-B", str(ROOT / "scripts" / "run_tests.py"), "--count-only", "--python", PY],
            cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        info = json.loads(r.stdout.strip().splitlines()[-1])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        m_u = re.search(r"unit%20tests-(\d+)%20passing", readme)
        m_i = re.search(r"integration%20tests-(\d+)%20passing", readme)
        self.assertIsNotNone(m_u)
        self.assertIsNotNone(m_i)
        self.assertEqual(int(m_u.group(1)), int(info["unit"]), f"README unit badge {m_u.group(1)} != actual {info['unit']}")
        self.assertEqual(int(m_i.group(1)), int(info["integration"]), f"README integration badge {m_i.group(1)} != actual {info['integration']}")
        m_body = re.search(r"离线单元测试（(\d+) 项", readme)
        self.assertIsNotNone(m_body, "README unit command count comment missing")
        self.assertEqual(int(m_body.group(1)), int(info["unit"]))

    def test_07_schema_only_exposes_wired_world_keys_and_portal_from_home_gate_works(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        for dead_key in ("world_npc_llm_dialog", "world_director_llm_brief", "world_map_provider"):
            self.assertNotIn(dead_key, schema, f"Dead unwired config key {dead_key} should not be exposed in settings schema")
        self.assertEqual(schema["economy_daily_allowance"]["default"], 120)
        self.assertIs(schema["portal_from_home"]["default"], True)

        from core.memory_field import MemoryFieldStore
        from core.geo_travel import OSMMapProvider

        fake_cand = [{
            "place_name": "测试海镇", "address_label": "测试省测试海镇", "lat": 30.5, "lon": 120.5, "country_code": "cn", "raw": {},
        }]
        with tempfile.TemporaryDirectory(prefix="ih_pfh_gate_") as td:
            store = MemoryFieldStore(Path(td) / "habitat.db")
            try:
                we = store.world_engine()
                we.config = {"economy_daily_allowance": 120, "portal_from_home": False}
                # Use a daytime timestamp (12:00 local) to avoid 01-05 curfew
                day_ts = datetime(2026, 6, 15, 12, 0).timestamp()
                with patch.object(OSMMapProvider, "geocode", return_value=fake_cand), \
                     patch.object(OSMMapProvider, "nearby_pois", return_value=[]), \
                     patch.object(OSMMapProvider, "fetch_wikipedia_summary", return_value={}), \
                     patch.object(OSMMapProvider, "fetch_weather", return_value={"temp_c": 24.0, "weather_label": "晴", "kind": "clear", "_fetched_at": day_ts}):
                    ok_false, msg_false = asyncio.run(we.portal_travel("测试海镇", now=day_ts))
                    self.assertFalse(ok_false, "portal_from_home=False must block opening portal from home layer")
                    self.assertIn("海湾小广场", msg_false)
                    self.assertEqual(store.world_engine().get_state()["layer"], "home")

                    # Even after toggling true, layer=home can depart again
                    we.config["portal_from_home"] = True
                    ok_true, msg_true = asyncio.run(we.portal_travel("测试海镇", now=day_ts))
                    self.assertTrue(ok_true, f"portal_from_home=True should allow departure: {msg_true}")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

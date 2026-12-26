"""Reproducibility and hygiene tests for the pure-local evaluation scripts.

Runs in both a bare standard-library Python environment and the repository's
pure-Python ``tests/unit`` stub environment. Never imports ``main.py`` or ``astrbot``
directly; subprocess checks invoke ``scripts/eval_*.py --check`` with ``python -B``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import ModuleType

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CALIB_SCRIPT = PLUGIN_ROOT / "scripts" / "eval_calibration_ablation.py"
BIO_SCRIPT = PLUGIN_ROOT / "scripts" / "eval_biorhythm.py"
EVAL_JSON = PLUGIN_ROOT / "docs" / "eval_results.json"
BIO_JSON = PLUGIN_ROOT / "docs" / "biorhythm_eval.json"
FIXTURE_JSON = PLUGIN_ROOT / "scripts" / "fixtures" / "replay_judge_digests_fixture.json"


def _load_script_module(module_name: str, script_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Cannot build module spec for {script_path}")
    module = importlib.util.module_from_spec(spec)
    old_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old_dont_write
    return module


def _clean_subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "IHH_EVAL_DIGESTS",
        "IHH_EVAL_QQ_JOURNAL",
        "IHH_QQ_JOURNALS",
        "PYTHONSTARTUP",
    ):
        env.pop(key, None)
    env["PYTHONPATH"] = str(PLUGIN_ROOT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_script(args: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", *[str(a) for a in args]],
        cwd=str(PLUGIN_ROOT),
        env=_clean_subprocess_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


class TestEvalScriptsReproducibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cal_mod = _load_script_module("_eval_cal_ablation_under_test", CALIB_SCRIPT)
        cls.bio_mod = _load_script_module("_eval_biorhythm_under_test", BIO_SCRIPT)

    def _assert_check_ok(self, script: Path, label: str) -> None:
        proc = _run_script([script, "--check"])
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"{label} --check failed with {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_calibration_script_check_subprocess_exit_zero(self) -> None:
        self._assert_check_ok(CALIB_SCRIPT, "eval_calibration_ablation")

    def test_biorhythm_script_check_subprocess_exit_zero(self) -> None:
        self._assert_check_ok(BIO_SCRIPT, "eval_biorhythm")

    def test_no_hardcoded_private_paths_or_literal_backslash_n_print(self) -> None:
        bs = chr(92)  # single backslash character
        forbidden = [
            "D:" + bs,
            "D:" + "/",
            "C:" + bs + "Users",
            "C:" + "/Users",
            "XingLan" + "_Space",
            "群聊记录_" + "957302634",
        ]
        # Bug pattern in source text is print("\\n...") i.e. two literal backslashes then 'n'.
        double_bs_n = bs + bs + "n"
        for script in (CALIB_SCRIPT, BIO_SCRIPT):
            source = script.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, source, f"{script.name} contains forbidden private path token")
            self.assertNotIn('print("' + double_bs_n, source, f"{script.name} prints literal backslash-n")
            self.assertNotIn("print('" + double_bs_n, source, f"{script.name} prints literal backslash-n")

    def test_benchmark_suite_default_matches_archived_and_is_deterministic(self) -> None:
        from core.models import DynamicsParams

        first = self.cal_mod.run_benchmark_suite(DynamicsParams(), enable_dream=True)
        second = self.cal_mod.run_benchmark_suite(DynamicsParams(), enable_dream=True)
        self.assertEqual(first, second)
        archived = json.loads(EVAL_JSON.read_text(encoding="utf-8"))
        self.assertEqual(first, archived["selected_default"])
        self.assertEqual(first["fast_at_3h"], 0.3572)
        self.assertEqual(first["slow_at_12h"], 1.1637)
        self.assertEqual(first["pareto_score"], 0.8814)
        self.assertEqual(archived["selected_default_params"], [1.0, 36.0, 0.35, 0.55])

    def test_biorhythm_simulate_48h_deterministic_and_matches_archived_summary(self) -> None:
        from core.biorhythm import BiorhythmParams

        t1 = self.bio_mod.simulate_48h(params=BiorhythmParams())
        t2 = self.bio_mod.simulate_48h(params=BiorhythmParams())
        self.assertEqual(t1, t2)

        archived = json.loads(BIO_JSON.read_text(encoding="utf-8"))
        summary = self.bio_mod.compute_biorhythm_summary()
        self.assertEqual(summary, archived)
        self.assertEqual(summary["qq_dist_source"], "archived_reference_baseline")
        self.assertEqual(summary["qq_hourly_dist"], self.bio_mod.REFERENCE_QQ_HOURLY_DIST)
        self.assertEqual(len(summary["qq_hourly_dist"]), 24)
        self.assertEqual(summary["mean_sleep_desire"], 0.1346)
        self.assertEqual(summary["mean_evening_desire"], 0.6281)
        self.assertEqual(summary["dark_phase_triggers_under_burst"], 24)
        expected_day1 = [r for r in t1[:48] if r["time"].endswith(":00")]
        self.assertEqual(summary["day1_hourly"], expected_day1)
        self.assertEqual(summary["day1_hourly"], archived["day1_hourly"])

    def test_builtin_fixture_file_matches_generator_and_exact_quotas(self) -> None:
        generated = self.cal_mod.build_builtin_fixture_digests()
        self.assertEqual(generated, self.cal_mod.build_builtin_fixture_digests())
        self.assertEqual(len(generated), 120)
        from_disk = json.loads(FIXTURE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(from_disk, generated)
        self.assertEqual(self.cal_mod.load_builtin_fixture_digests(), generated)

        check_counts = Counter(d["expectation_next"]["prev_check"] for d in generated)
        self.assertEqual(check_counts, {"aligned": 48, "none": 36, "mild_gap": 24, "sharp_gap": 12})
        mode_counts = Counter(d["evidence_mode"] for d in generated)
        self.assertEqual(mode_counts, {"cot": 100, "overt_appraisal": 20})
        self.assertTrue(all(isinstance(d.get("ts"), float) and d["ts"] > 0 for d in generated))

        full_result = self.cal_mod.compute_evaluation()
        self.assertEqual(full_result, json.loads(EVAL_JSON.read_text(encoding="utf-8")))

    def test_check_is_read_only_and_fails_with_exit_1_on_mismatch(self) -> None:
        for script, src_json, label in (
            (CALIB_SCRIPT, EVAL_JSON, "calibration"),
            (BIO_SCRIPT, BIO_JSON, "biorhythm"),
        ):
            with self.subTest(script=label), tempfile.TemporaryDirectory() as tmp_dir:
                target = Path(tmp_dir) / "archived_copy.json"
                raw_bytes = src_json.read_bytes()
                target.write_bytes(raw_bytes)
                before_stat = target.stat()

                ok_proc = _run_script([script, "--check", "--out", target])
                self.assertEqual(ok_proc.returncode, 0, msg=ok_proc.stdout + ok_proc.stderr)
                self.assertEqual(target.read_bytes(), raw_bytes)
                self.assertEqual(target.stat().st_mtime_ns, before_stat.st_mtime_ns)

                tampered = json.loads(target.read_text(encoding="utf-8"))
                if label == "calibration":
                    tampered["selected_default"]["pareto_score"] = 0.1234
                else:
                    tampered["mean_sleep_desire"] = 0.1234
                tampered_bytes = json.dumps(tampered, ensure_ascii=False, indent=2).encode("utf-8")
                target.write_bytes(tampered_bytes)

                bad_proc = _run_script([script, "--check", "--out", target])
                self.assertEqual(
                    bad_proc.returncode,
                    1,
                    msg=f"{label} --check should exit 1 on mismatch\n{bad_proc.stdout}\n{bad_proc.stderr}",
                )
                self.assertEqual(target.read_bytes(), tampered_bytes)

    def test_user_supplied_logs_default_to_stdout_and_never_touch_repo_baselines(self) -> None:
        cal_before = EVAL_JSON.read_bytes()
        bio_before = BIO_JSON.read_bytes()
        cal_mtime = EVAL_JSON.stat().st_mtime_ns
        bio_mtime = BIO_JSON.stat().st_mtime_ns

        with tempfile.TemporaryDirectory() as tmp_dir:
            digests_file = Path(tmp_dir) / "sample_digests.jsonl"
            sample_rows = self.cal_mod.build_builtin_fixture_digests()[:5]
            digests_file.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in sample_rows) + "\n",
                encoding="utf-8",
            )
            journal_file = Path(tmp_dir) / "journal.jsonl"
            journal_lines = [
                json.dumps({"timestamp": f"2026-12-10 20:{i:02d}:00", "text": "hi"})
                for i in range(10)
            ]
            journal_file.write_text("\n".join(journal_lines) + "\n", encoding="utf-8")

            cal_proc = _run_script([CALIB_SCRIPT, "--digests", digests_file, "--qq-journal", journal_file])
            self.assertEqual(cal_proc.returncode, 0, msg=cal_proc.stdout + cal_proc.stderr)
            self.assertIn("user_supplied_logs", cal_proc.stdout)

            bio_proc = _run_script([BIO_SCRIPT, "--qq-journal", journal_file])
            self.assertEqual(bio_proc.returncode, 0, msg=bio_proc.stdout + bio_proc.stderr)
            self.assertIn("user_supplied_journals", bio_proc.stdout)

        self.assertEqual(EVAL_JSON.read_bytes(), cal_before)
        self.assertEqual(BIO_JSON.read_bytes(), bio_before)
        self.assertEqual(EVAL_JSON.stat().st_mtime_ns, cal_mtime)
        self.assertEqual(BIO_JSON.stat().st_mtime_ns, bio_mtime)


if __name__ == "__main__":
    unittest.main()

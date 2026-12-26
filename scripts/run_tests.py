#!/usr/bin/env python3
"""Canonical cross-platform test runner for astrbot_plugin_inner_habitat.

Why use this instead of a bare `unittest discover` command?
- **Unit tests (`tests/unit/`) must run on pure Python stubs** installed by `tests/unit/__init__.py`.
  Calling `python -m unittest discover -s tests/unit` WITHOUT `-t .` skips `tests/unit/__init__.py` and
  pre-importing real `astrbot` into `sys.modules` bypasses the stub bootstrap. This script launches a
  clean subprocess with a scrubbed PYTHONPATH, imports `tests.unit` (stub bootstrap) first, then runs
  discovery with `top_level_dir = <repo_root>`, and asserts afterwards that NO real AstrBot internal
  module (`astrbot.core.*` from site-packages) was imported during unit tests.
- Unit tests run with non-loopback socket connections hard-blocked (offline hermetic).
- Integration tests (`tests/integration/`) run in a separate subprocess with the real AstrBot SDK
  Python interpreter (pass `--python <AstrBot venv python>` or `--integration-python <...>`).

Usage:
    python scripts/run_tests.py unit
    python scripts/run_tests.py integration --python <AstrBot python.exe>
    python scripts/run_tests.py all --python <AstrBot python.exe>
    python scripts/run_tests.py all --python <bare python> --integration-python <AstrBot python.exe>
    python scripts/run_tests.py --count-only [--integration-python <AstrBot python.exe>]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


_UNIT_CHILD = r"""
import json, socket, sys, unittest
from pathlib import Path

root = Path(sys.argv[1]).resolve()
for p in (str(root), str(root.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

_orig_connect = socket.socket.connect
def _guard_connect(self, address):
    try:
        host = str(address[0])
    except Exception:
        host = ""
    if host in ("127.0.0.1", "localhost", "::1"):
        return _orig_connect(self, address)
    raise RuntimeError(f"Network disabled in offline unit tests: {address}")
socket.socket.connect = _guard_connect

# 1. Bootstrap pure-Python AstrBot stubs FIRST (never pre-import real astrbot)
import tests.unit  # noqa: F401,E402

stub_astrbot_id = id(sys.modules["astrbot"])
stub_api_id = id(sys.modules["astrbot.api"])

loader = unittest.TestLoader()
suite = loader.discover("tests/unit", pattern="test_*.py", top_level_dir=str(root))

# Before running, verify discovered unit modules belong to tests.unit package namespace
failed = False
res = unittest.TextTestRunner(verbosity=1).run(suite)

# 2. Post-run invariants: stub was never replaced by real AstrBot, and no host internal module leaked in
post_astrbot_ok = id(sys.modules.get("astrbot")) == stub_astrbot_id and list(getattr(sys.modules["astrbot"], "__path__", [])) == []
real_host_internal_loaded = [
    name for name, mod in list(sys.modules.items())
    if (name.startswith("astrbot.core.") or name.startswith("astrbot.api.star.")) and getattr(mod, "__file__", None)
]

summary = {
    "suite": "unit",
    "run": res.testsRun,
    "failures": len(res.failures),
    "errors": len(res.errors),
    "stub_intact": post_astrbot_ok,
    "host_internal_leaks": real_host_internal_loaded[:10],
}
print("RUN_TESTS_RESULT " + json.dumps(summary, ensure_ascii=False))
sys.exit(0 if (res.wasSuccessful() and post_astrbot_ok and not real_host_internal_loaded) else 1)
"""


_INTEG_CHILD = r"""
import json, socket, sys, unittest
from pathlib import Path

root = Path(sys.argv[1]).resolve()
for p in (str(root), str(root.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import astrbot.core.star  # noqa: F401  (verify real AstrBot SDK present before running integration)

_orig_connect = socket.socket.connect
def _guard_connect(self, address):
    try:
        host = str(address[0])
    except Exception:
        host = ""
    if host in ("127.0.0.1", "localhost", "::1"):
        return _orig_connect(self, address)
    raise RuntimeError(f"Network disabled in offline integration tests: {address}")
socket.socket.connect = _guard_connect

loader = unittest.TestLoader()
suite = loader.discover("tests/integration", pattern="test_*.py", top_level_dir=str(root))
res = unittest.TextTestRunner(verbosity=1).run(suite)
print("RUN_TESTS_RESULT " + json.dumps({"suite": "integration", "run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors)}, ensure_ascii=False))
sys.exit(0 if res.wasSuccessful() else 1)
"""


_COUNT_UNIT_CHILD = r"""
import json, sys, unittest
from pathlib import Path
root = Path(sys.argv[1]).resolve()
for p in (str(root), str(root.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)
import tests.unit  # noqa: F401
n = unittest.TestLoader().discover("tests/unit", pattern="test_*.py", top_level_dir=str(root)).countTestCases()
print("COUNT_JSON " + json.dumps({"count": n}))
"""


_COUNT_INTEG_CHILD = r"""
import json, sys, unittest
from pathlib import Path
root = Path(sys.argv[1]).resolve()
for p in (str(root), str(root.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)
import astrbot.core.star  # noqa: F401
n = unittest.TestLoader().discover("tests/integration", pattern="test_*.py", top_level_dir=str(root)).countTestCases()
print("COUNT_JSON " + json.dumps({"count": n}))
"""


def _clean_env(pythonpath_mode: str = "repo_only") -> dict:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if pythonpath_mode == "repo_only":
        env["PYTHONPATH"] = str(REPO_ROOT)
    elif pythonpath_mode == "unit_isolated":
        # Do not inject any AstrBot site-packages path via PYTHONPATH; rely solely on stdlib (+ installed pure deps like PIL).
        env.pop("PYTHONPATH", None)
        env["PYTHONPATH"] = str(REPO_ROOT)
    return env


def _parse_result_line(output: str) -> dict | None:
    for line in reversed(output.splitlines()):
        if line.startswith("RUN_TESTS_RESULT "):
            return json.loads(line[len("RUN_TESTS_RESULT "):])
    return None


def run_suite(mode: str, interp: str, plugins_dir: str = "") -> tuple[int, dict | None]:
    child = _UNIT_CHILD if mode == "unit" else _INTEG_CHILD
    env = _clean_env("unit_isolated" if mode == "unit" else "repo_only")
    if plugins_dir:
        env["IHH_TEST_COMPANION_PLUGINS_DIR"] = plugins_dir
    r = subprocess.run(
        [interp, "-B", "-c", child, str(REPO_ROOT)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    # Forward stdout and stderr so user sees normal unittest progress and failures
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode, _parse_result_line(r.stdout)


def get_counts(unit_python: str, integ_python: str) -> dict:
    out: dict = {"unit": None, "integration": None, "integration_count_method": "loader"}
    env_u = _clean_env("unit_isolated")
    ru = subprocess.run(
        [unit_python, "-B", "-c", _COUNT_UNIT_CHILD, str(REPO_ROOT)],
        cwd=str(REPO_ROOT), env=env_u, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    for line in ru.stdout.splitlines():
        if line.startswith("COUNT_JSON "):
            out["unit"] = json.loads(line[len("COUNT_JSON "):])["count"]

    # Check whether real AstrBot SDK is importable by integ_python without loading our stubs
    probe = subprocess.run(
        [integ_python, "-B", "-c", "import importlib.util; print('1' if importlib.util.find_spec('astrbot') else '0')"],
        capture_output=True, text=True, timeout=30,
    )
    has_host = probe.stdout.strip().endswith("1")
    if has_host:
        ri = subprocess.run(
            [integ_python, "-B", "-c", _COUNT_INTEG_CHILD, str(REPO_ROOT)],
            cwd=str(REPO_ROOT), env=_clean_env("repo_only"), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        for line in ri.stdout.splitlines():
            if line.startswith("COUNT_JSON "):
                out["integration"] = json.loads(line[len("COUNT_JSON "):])["count"]
    else:
        # Static AST count fallback on bare Python without AstrBot installed
        import ast

        total = 0
        for f in sorted((REPO_ROOT / "tests" / "integration").glob("test_*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    total += sum(
                        1 for sub in node.body
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test_")
                    )
        out["integration"] = total
        out["integration_count_method"] = "ast_static (AstrBot SDK not in this interpreter)"
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="InnerHabitat canonical test runner (unit stubs vs host integration)")
    parser.add_argument("mode", nargs="?", default="unit", choices=["unit", "integration", "all"])
    parser.add_argument("--python", default=sys.executable, help="Python interpreter for this suite (default: current interpreter)")
    parser.add_argument("--integration-python", default="", help="Python interpreter with AstrBot installed (defaults to --python)")
    parser.add_argument("--count-only", action="store_true", help="Print JSON test counts and exit without running tests")
    parser.add_argument("--plugins-dir", default="", help="Optional AstrBot plugins directory (passed to integration companion smoke test via IHH_TEST_COMPANION_PLUGINS_DIR)")
    args = parser.parse_args()

    integ_py = args.integration_python or args.python

    if args.count_only:
        print(json.dumps(get_counts(args.python, integ_py), ensure_ascii=False))
        return 0

    if args.mode == "unit":
        rc, res = run_suite("unit", args.python)
        if res is None:
            print("ERROR: unit runner produced no summary result", file=sys.stderr)
            return 1
        return 0 if (rc == 0 and res.get("stub_intact") and not res.get("host_internal_leaks")) else 1

    if args.mode == "integration":
        rc, _ = run_suite("integration", integ_py, plugins_dir=args.plugins_dir)
        return rc

    # mode == "all": run unit first, then integration
    rc_u, res_u = run_suite("unit", args.python)
    ok_u = rc_u == 0 and res_u is not None and res_u.get("stub_intact") and not res_u.get("host_internal_leaks")
    print(f"\n=== Unit gate: {'PASS' if ok_u else 'FAIL'} (run={res_u.get('run') if res_u else 'N/A'}) ===\n", flush=True)
    rc_i, _ = run_suite("integration", integ_py, plugins_dir=args.plugins_dir)
    return 0 if (ok_u and rc_i == 0) else 1


if __name__ == "__main__":
    sys.exit(main())

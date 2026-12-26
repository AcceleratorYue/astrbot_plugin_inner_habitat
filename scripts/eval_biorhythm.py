from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import logging
import os
import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))


def _ensure_standalone_logger_stub() -> None:
    """Provide a stdlib ``logger`` under ``astrbot.api`` only when AstrBot is absent.

    Never overrides a real installed AstrBot package or an already configured logger stub.
    """
    existing_api = sys.modules.get("astrbot.api")
    if existing_api is not None and hasattr(existing_api, "logger"):
        return
    try:
        spec = importlib.util.find_spec("astrbot")
    except Exception:
        spec = None
    if spec is not None:
        return

    astrbot_mod = sys.modules.get("astrbot")
    if astrbot_mod is None:
        astrbot_mod = types.ModuleType("astrbot")
        astrbot_mod.__path__ = []
        astrbot_mod.__spec__ = importlib.machinery.ModuleSpec("astrbot", loader=None, is_package=True)
        sys.modules["astrbot"] = astrbot_mod
    if existing_api is None:
        api_mod = types.ModuleType("astrbot.api")
        api_mod.__spec__ = importlib.machinery.ModuleSpec("astrbot.api", loader=None)
        sys.modules["astrbot.api"] = api_mod
        setattr(astrbot_mod, "api", api_mod)
        existing_api = api_mod
    existing_api.logger = logging.getLogger("astrbot")


_ensure_standalone_logger_stub()

from core.biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState  # noqa: E402
from core.models import PhysiologyState  # noqa: E402

DEFAULT_OUT = PLUGIN_ROOT / "docs" / "biorhythm_eval.json"

# 来源：早期实机群消息小时分布归档基线（作者历史实测留档的 24 小时占比向量，来自 docs/biorhythm_eval.json 首版归档）。
# 作为固定基线常量保证跨机器 100% 可复现；如需用当前本地群聊日志分布请显式传 --qq-journal。
REFERENCE_QQ_HOURLY_DIST = [
    0.0956,
    0.0205,
    0.0122,
    0.0049,
    0.0,
    0.0013,
    0.0011,
    0.0041,
    0.0051,
    0.0153,
    0.0137,
    0.0272,
    0.0287,
    0.0474,
    0.0404,
    0.0322,
    0.0291,
    0.0444,
    0.0609,
    0.0684,
    0.0863,
    0.1163,
    0.0651,
    0.1798,
]


def _configure_stdio() -> None:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def load_qq_hourly_distribution(paths: list[Path]) -> list[float]:
    counts = [0] * 24
    for p in paths:
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]:
            try:
                obj = json.loads(line)
                hr = int(str(obj.get("timestamp") or "")[11:13])
                if 0 <= hr <= 23:
                    counts[hr] += 1
            except Exception:
                continue
    tot = sum(counts) or 1
    return [round(c / tot, 4) for c in counts]


def simulate_48h(
    *,
    params: BiorhythmParams,
    night_disruptions: bool = False,
    heavy_social_burst: bool = False,
) -> list[dict]:
    """Simulate 48 hours at 30-min resolution."""
    t0 = datetime(2026, 12, 10, 7, 0).timestamp()
    state = BiorhythmState(
        sleep_pressure=0.14,
        social_energy=0.90,
        is_sleeping=False,
        phase="morning_clear",
        last_wake_at=t0,
        last_chat_at=t0,
        updated_at=t0,
    )
    phys = PhysiologyState(stomach_load=0.45, hydration=0.70, updated_at=t0)
    trace = []

    for step in range(96):  # 48h in 30m steps
        now = t0 + step * 1800.0
        dt = datetime.fromtimestamp(now)
        hr = dt.hour + dt.minute / 60.0

        # Simulate realistic meal intake at 12:30 and 19:00 on Day 1 & Day 2
        fed = dt.minute == 30 and dt.hour in {12, 19}
        if fed:
            phys.stomach_load = 0.86
            phys.last_feed_at = now
        else:
            phys.stomach_load = max(0.10, phys.stomach_load - 0.06)

        chat_occurred = False
        intensity = 1.0
        if 9 <= hr <= 23 and (step % 2 == 0):
            chat_occurred = True
        if heavy_social_burst and 18 <= hr <= 22:
            # Simulate realistic multi-turn intense banter burst (~10 rapid messages in 30m)
            for sub in range(6):
                state = BiorhythmEngine.advance(
                    state,
                    now=now + sub * 180.0,
                    phys=phys,
                    allostatic_load=0.75,
                    curfew_active=False,
                    params=params,
                    chat_turn_occurred=True,
                    turn_intensity=1.2,
                )
            chat_occurred = False
        if night_disruptions and 25.0 <= step <= 29.0:  # ~01:30-03:30 Night 1 repeated pings
            chat_occurred = True
            intensity = 1.2

        state = BiorhythmEngine.advance(
            state,
            now=now,
            phys=phys,
            allostatic_load=0.75 if (heavy_social_burst and 18 <= hr <= 22) else 0.1,
            curfew_active=(1.0 <= hr < 6.0),
            params=params,
            chat_turn_occurred=chat_occurred,
            turn_intensity=intensity,
            consumed_food_or_drink=fed,
        )
        trace.append(
            {
                "time": dt.strftime("%d %H:%M"),
                "hour": round(hr, 2),
                "phase": state.phase,
                "sleeping": state.is_sleeping,
                "S": state.sleep_pressure,
                "C": state.circadian_drive,
                "W": state.sleep_inertia,
                "E_soc": state.social_energy,
                "desire": state.reply_desire,
                "budget_scale": state.budget_scale,
                "gate_offset": state.attention_threshold_offset,
            }
        )
    return trace


def compute_biorhythm_summary(journal_paths: list[Path] | None = None) -> dict[str, Any]:
    if journal_paths:
        qq_dist = load_qq_hourly_distribution(journal_paths)
        qq_dist_source = "user_supplied_journals"
    else:
        qq_dist = list(REFERENCE_QQ_HOURLY_DIST)
        qq_dist_source = "archived_reference_baseline"

    params = BiorhythmParams()
    normal_48h = simulate_48h(params=params)
    disrupted_48h = simulate_48h(params=params, night_disruptions=True)
    burst_48h = simulate_48h(params=params, heavy_social_burst=True)

    night_desires = [r["desire"] for r in normal_48h[:48] if r["sleeping"]]
    evening_desires = [r["desire"] for r in normal_48h[:48] if 19.0 <= r["hour"] <= 22.0]
    dark_hits = [r for r in burst_48h if r["phase"] == "dark_phase_rest"]
    morning_w_disrupted = [r["W"] for r in disrupted_48h[46:54]]

    return {
        "qq_hourly_dist": qq_dist,
        "qq_dist_source": qq_dist_source,
        "mean_sleep_desire": round(sum(night_desires) / max(1, len(night_desires)), 4),
        "mean_evening_desire": round(sum(evening_desires) / max(1, len(evening_desires)), 4),
        "dark_phase_triggers_under_burst": len(dark_hits),
        "morning_wake_inertia_after_disruption": morning_w_disrupted,
        "day1_hourly": [r for r in normal_48h[:48] if r["time"].endswith(":00")],
    }


def _diff_values(computed: Any, archived: Any, path: str = "$") -> list[str]:
    diffs: list[str] = []
    if isinstance(computed, dict) and isinstance(archived, dict):
        keys = sorted(set(computed.keys()) | set(archived.keys()), key=str)
        for k in keys:
            sub_path = f"{path}.{k}"
            if k not in computed:
                diffs.append(f"{sub_path}: missing in computed result")
            elif k not in archived:
                diffs.append(f"{sub_path}: extra key in computed result ({computed[k]!r})")
            else:
                diffs.extend(_diff_values(computed[k], archived[k], sub_path))
        return diffs
    if isinstance(computed, list) and isinstance(archived, list):
        if len(computed) != len(archived):
            diffs.append(f"{path}: list length {len(computed)} != archived {len(archived)}")
        for idx, (c_item, a_item) in enumerate(zip(computed, archived)):
            diffs.extend(_diff_values(c_item, a_item, f"{path}[{idx}]"))
        return diffs
    is_bool_mismatch = isinstance(computed, bool) != isinstance(archived, bool)
    if is_bool_mismatch or type(computed) is not type(archived) or computed != archived:
        diffs.append(f"{path}: computed={computed!r} != archived={archived!r}")
    return diffs


def _write_json_lf(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inner Habitat 生物钟 48h 仿真评测（纯本地数学仿真，零 LLM 调用）"
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help=f"结果 JSON 输出/比对路径（默认 {DEFAULT_OUT}）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="只读比对模式：在内存中计算并与 --out 指向的 JSON 深度比对，一致 exit 0，不一致 exit 1，绝不写文件",
    )
    parser.add_argument(
        "--qq-journal",
        type=str,
        action="append",
        default=None,
        help="可选：群聊 journal.jsonl 路径，可重复传入多次；也可用环境变量 IHH_QQ_JOURNALS（以 os.pathsep 分隔）",
    )
    return parser


def _resolve_journal_paths(cli_values: list[str] | None) -> list[Path]:
    if cli_values:
        return [Path(p) for p in cli_values if str(p).strip()]
    env_raw = os.environ.get("IHH_QQ_JOURNALS") or ""
    env_parts = [part.strip() for part in env_raw.split(os.pathsep) if part.strip()]
    return [Path(p) for p in env_parts]


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_arg_parser().parse_args(argv)

    explicit_out = args.out is not None
    out_path = Path(args.out) if explicit_out else DEFAULT_OUT
    journal_paths = _resolve_journal_paths(args.qq_journal)

    summary = compute_biorhythm_summary(journal_paths or None)
    normal_48h = simulate_48h(params=BiorhythmParams())

    if args.check:
        if not out_path.is_file():
            print(f"[FAIL] --check 失败：找不到归档结果文件 {out_path}", file=sys.stderr)
            return 1
        try:
            archived = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[FAIL] --check 失败：无法解析 {out_path} 为 JSON：{exc}", file=sys.stderr)
            return 1
        diffs = _diff_values(summary, archived)
        if not diffs:
            print(f"[OK] --check 通过：内存计算结果与 {out_path} 完全一致（只读比对，未写入任何文件）。")
            return 0
        print(f"[FAIL] --check 不一致：共 {len(diffs)} 处差异（最多展示前 40 条）：", file=sys.stderr)
        for line in diffs[:40]:
            print(f"  - {line}", file=sys.stderr)
        print("提示：若指定了 --qq-journal 或 IHH_QQ_JOURNALS 环境变量，实时群聊分布默认不与归档基准一致。", file=sys.stderr)
        return 1

    print("=== Day 1 24h Curve (Normal) ===")
    for row in normal_48h[:48]:
        if row["time"].endswith(":00"):
            print(
                f"  {row['time']} | {row['phase']:15s} | sleep={str(row['sleeping']):5s} | "
                f"S={row['S']:.2f} C={row['C']:+.2f} W={row['W']:.2f} E={row['E_soc']:.2f} | "
                f"desire={row['desire']:.2f} scale={row['budget_scale']:.2f} gate={row['gate_offset']:+.2f}"
            )

    print(f"\nSummary: {json.dumps({k: v for k, v in summary.items() if k != 'day1_hourly'}, ensure_ascii=False)}")

    for jp in journal_paths:
        if not jp.is_file():
            print(f"警告：--qq-journal 文件不存在：{jp}", file=sys.stderr)

    should_write = explicit_out or not journal_paths
    if should_write:
        _write_json_lf(out_path, summary)
        print("Saved:", out_path)
        if explicit_out and journal_paths:
            print("（已按用户显式指定的 --out 路径写入；默认仓库基准 JSON 未被覆盖。）")
    else:
        print("用户群聊日志模式：默认只打印、不写入仓库归档基准 JSON（如需保存请显式加 --out <path>）。")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

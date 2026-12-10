from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.biorhythm import BiorhythmEngine, BiorhythmParams, BiorhythmState  # noqa: E402
from core.models import PhysiologyState  # noqa: E402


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


def main() -> None:
    params = BiorhythmParams()
    qq_dist = load_qq_hourly_distribution(
        [
            Path(r"D:\QQbot\群聊记录\751966140\journal.jsonl"),
            Path(r"D:\QQbot\群聊记录_957302634\journal.jsonl"),
        ]
    )
    normal_48h = simulate_48h(params=params)
    disrupted_48h = simulate_48h(params=params, night_disruptions=True)
    burst_48h = simulate_48h(params=params, heavy_social_burst=True)

    print("=== Day 1 24h Curve (Normal) ===")
    for row in normal_48h[:48]:
        if row["time"].endswith(":00"):
            print(
                f"  {row['time']} | {row['phase']:15s} | sleep={str(row['sleeping']):5s} | "
                f"S={row['S']:.2f} C={row['C']:+.2f} W={row['W']:.2f} E={row['E_soc']:.2f} | "
                f"desire={row['desire']:.2f} scale={row['budget_scale']:.2f} gate={row['gate_offset']:+.2f}"
            )

    # Check key invariants
    night_desires = [r["desire"] for r in normal_48h[:48] if r["sleeping"]]
    evening_desires = [r["desire"] for r in normal_48h[:48] if 19.0 <= r["hour"] <= 22.0]
    dark_hits = [r for r in burst_48h if r["phase"] == "dark_phase_rest"]
    morning_w_disrupted = [r["W"] for r in disrupted_48h[46:54]]

    summary = {
        "qq_hourly_dist": qq_dist,
        "mean_sleep_desire": round(sum(night_desires) / max(1, len(night_desires)), 4),
        "mean_evening_desire": round(sum(evening_desires) / max(1, len(evening_desires)), 4),
        "dark_phase_triggers_under_burst": len(dark_hits),
        "morning_wake_inertia_after_disruption": morning_w_disrupted,
        "day1_hourly": [r for r in normal_48h[:48] if r["time"].endswith(":00")],
    }
    print("\nSummary:", json.dumps({k: v for k, v in summary.items() if k != "day1_hourly"}, ensure_ascii=False))
    out = PLUGIN_ROOT / "docs" / "biorhythm_eval.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved:", out)


if __name__ == "__main__":
    main()

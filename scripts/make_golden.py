"""Write a synthetic Samsung Health export and the analytics JSON the Python engine produces for it.

The Android app's Kotlin engine (android/core) reads the same export and must return the same
JSON. Run this after changing either engine's behaviour on purpose:

    uv run python scripts/make_golden.py

It is synthetic data only: no personal data goes into the repo.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "android" / "core" / "src" / "test" / "resources" / "golden"
TS = "20250101000000"

PERIODS_TOML = (
    '[[period]]\nname = "A"\nstart = "2025-01-01"\nend = "2025-01-31"\ntz_offsets = ["+01:00"]\n\n'
    '[[period]]\nname = "B"\nstart = "2025-03-01"\nend = "2025-03-31"\n'
)


def _csv(d: Path, key: str, header: list[str], rows: list[list]) -> None:
    lines = [f"com.samsung.{key},7010053,1", ",".join(header)] + [",".join(map(str, r)) + "," for r in rows]
    (d / f"com.samsung.{key}.{TS}.csv").write_text("\n".join(lines) + "\n")


def write_export(d: Path) -> None:
    """Two homes (UTC+01 in January, UTC+03 in March), a 3-day trip, naps, workouts and hourly bins."""
    d.mkdir(parents=True, exist_ok=True)
    days = [(date(2025, 1, 1) + timedelta(i), "UTC+0100") for i in range(31)]
    days += [(date(2025, 2, 1) + timedelta(i), "UTC+0100") for i in range(28)]
    days += [(date(2025, 3, 1) + timedelta(i), "UTC+0300") for i in range(31)]
    for i in (10, 11, 12):  # a trip in January
        days[i] = (days[i][0], "UTC+0530")
    hr, step_count, trend, activity, floors, sleep, stage, vit, stress, exercise = ([] for _ in range(10))
    jsons = d / "jsons" / "com.samsung.shealth.step_daily_trend"
    for i, (day, tz) in enumerate(days):
        n = 4000 + (i * 137) % 5000 + (3000 if tz == "UTC+0300" else 0)
        for h, bpm in ((3, 52 + i % 5), (10, 70 + i % 11), (18, 88 + i % 7), (22, 64)):
            hr.append([f"{day} {h:02d}:00:00.000", tz, bpm])
        step_count.append([f"{day} 12:00:00.000", tz, n // 3])
        uuid = f"bin{i:04d}"
        trend.append([f"{day} 00:00:00.000", -2, n, round(n * 0.75, 1), round(n * 0.04, 2), f"{uuid}.binning_data.json", uuid])
        trend.append([f"{day} 00:00:00.000", 0, n // 2, 0, 0, "", f"dev{i}"])
        bins = [{"count": (n // 48 if 7 * 6 <= k < 22 * 6 else 0) + (k % 7 == 0)} for k in range(144)]
        (jsons / uuid[0]).mkdir(parents=True, exist_ok=True)
        (jsons / uuid[0] / f"{uuid}.binning_data.json").write_text(json.dumps(bins))
        activity.append([f"{day} 00:00:00.000", (30 + i % 40) * 60000])
        floors.append([f"{day} 00:00:00.000", i % 9])
        bed = 22 + (i % 3) * 0.5
        start = f"{day - timedelta(1)} {int(bed):02d}:{int(bed % 1 * 60):02d}:00.000"
        sleep.append([start, f"{day} 02:00:00.000", tz, 200 + i % 30, 60 + i % 30, 85 + i % 10, 60, 120])
        if i % 4 == 0:  # a split night
            sleep.append([f"{day} 02:30:00.000", f"{day} 05:30:00.000", tz, 170, 0, 0, 30, 90])
        if i % 6 == 0:  # an afternoon nap (13:00 local or so)
            sleep.append([f"{day} 11:00:00.000", f"{day} 11:40:00.000", tz, 40, 0, 0, 0, 30])
        stage.append([f"{day} 00:30:00.000", f"{day} 01:15:00.000", tz, 40003])
        stage.append([f"{day} 01:15:00.000", f"{day} 01:45:00.000", tz, 40002])
        vit.append([f"{day} 00:00:00.000", 70 + i % 20, 55 + i % 6, 40 + i % 15])
        stress.append([f"{day} 09:00:00.000", tz, 20 + i % 50])
        stress.append([f"{day} 15:00:00.000", tz, 0])  # zero scores are ignored
        if i % 3 == 0:
            exercise.append([f"{day} 06:00:00.000", tz, 1002 if i % 2 else 1001, (25 + i % 20) * 60000, 5000 + i * 10, 300, 140])
    _csv(d, "shealth.tracker.heart_rate", ["com.samsung.health.heart_rate.start_time", "com.samsung.health.heart_rate.time_offset", "com.samsung.health.heart_rate.heart_rate"], hr)
    _csv(d, "shealth.tracker.pedometer_step_count", ["com.samsung.health.step_count.start_time", "com.samsung.health.step_count.time_offset", "com.samsung.health.step_count.count"], step_count)
    _csv(d, "shealth.step_daily_trend", ["day_time", "source_type", "count", "distance", "calorie", "binning_data", "datauuid"], trend)
    _csv(d, "shealth.activity.day_summary", ["day_time", "active_time"], activity)
    _csv(d, "shealth.tracker.floors_day_summary", ["day_time", "floor_count"], floors)
    _csv(d, "shealth.sleep", ["com.samsung.health.sleep.start_time", "com.samsung.health.sleep.end_time", "com.samsung.health.sleep.time_offset", "sleep_duration", "sleep_score", "efficiency", "total_rem_duration", "total_light_duration"], sleep)
    _csv(d, "health.sleep_stage", ["start_time", "end_time", "time_offset", "stage"], stage)
    _csv(d, "shealth.vitality_score", ["day_time", "total_score", "shr_value", "shrv_value"], vit)
    _csv(d, "shealth.stress", ["start_time", "time_offset", "score"], stress)
    _csv(d, "shealth.exercise", ["com.samsung.health.exercise.start_time", "com.samsung.health.exercise.time_offset", "com.samsung.health.exercise.exercise_type", "com.samsung.health.exercise.duration", "com.samsung.health.exercise.distance", "com.samsung.health.exercise.calorie", "com.samsung.health.exercise.mean_heart_rate"], exercise)


def golden(export: Path, work: Path) -> dict:
    """Run every analytics function the app uses on the export and return the results."""
    sys.path.insert(0, str(ROOT / "src"))
    from shealth import analytics as an
    from shealth import dashboard
    from shealth.ingest import ingest

    db = work / "health.duckdb"
    periods = work / "periods.toml"
    periods.write_text(PERIODS_TOML)
    ingest(export, db)
    an.DB_PATH, an.PERIODS_PATH = db, periods
    payload = dashboard.build_payload()
    payload.pop("generated_at")
    payload.pop("signals")  # depends on today's date
    return {
        "overview": an.overview(),
        "compare_all_metrics": an.compare_periods(metrics=list(an.METRICS)),
        "compare_all_days": an.compare_periods(home_only=False),
        "monthly_all_metrics": an.monthly_trends(list(an.METRICS)),
        "detect_locations": an.detect_locations(min_days=1),
        "trips": an.trips(min_days=1),
        "payload": payload,
    }


def main() -> None:
    export = OUT / "export"
    shutil.rmtree(export, ignore_errors=True)
    write_export(export)
    with tempfile.TemporaryDirectory() as tmp:
        result = golden(export, Path(tmp))
    (OUT / "periods.toml").write_text(PERIODS_TOML)
    (OUT / "golden.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

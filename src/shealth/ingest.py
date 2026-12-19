"""Load a Samsung Health export (zip or extracted folder) into a local DuckDB file.

Samsung exports one CSV per data type. Line 1 is metadata, line 2 is the header,
timestamps are UTC with a separate `time_offset` column (e.g. "UTC+0300"), and some
columns are prefixed with the full type name. We read only the columns we need so
that schema drift between app versions does not break ingestion.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import zipfile
from collections import Counter
from datetime import timedelta
from pathlib import Path

import duckdb

from .analytics import DB_PATH as DEFAULT_DB

# table -> (export file key, columns we need after prefix stripping)
SOURCES: dict[str, tuple[str, list[str]]] = {
    "raw_hr": ("shealth.tracker.heart_rate", ["start_time", "time_offset", "heart_rate"]),
    "raw_step_count": ("shealth.tracker.pedometer_step_count", ["start_time", "time_offset", "count"]),
    "raw_step_trend": ("shealth.step_daily_trend", ["day_time", "source_type", "count", "distance", "calorie", "binning_data", "datauuid"]),
    "raw_activity": ("shealth.activity.day_summary", ["day_time", "active_time"]),
    "raw_floors": ("shealth.tracker.floors_day_summary", ["day_time", "floor_count"]),
    "raw_sleep": ("shealth.sleep", ["start_time", "end_time", "time_offset", "sleep_duration", "sleep_score", "efficiency", "total_rem_duration", "total_light_duration"]),
    "raw_stage": ("health.sleep_stage", ["start_time", "end_time", "time_offset", "stage"]),
    "raw_vitality": ("shealth.vitality_score", ["day_time", "total_score", "shr_value", "shrv_value"]),
    "raw_stress": ("shealth.stress", ["start_time", "time_offset", "score"]),
    "raw_exercise": ("shealth.exercise", ["start_time", "time_offset", "exercise_type", "duration", "distance", "calorie", "mean_heart_rate"]),
    "raw_weight": ("health.weight", ["start_time", "time_offset", "weight", "body_fat"]),
}

# Samsung exercise_type codes we are confident about; others keep their code.
EXERCISE_LABELS = {
    "0": "Other workout",
    "1001": "Walking",
    "1002": "Running",
    "11007": "Cycling",
    "13001": "Hiking",
    "14001": "Swimming",
    "10004": "Push-ups",
    "15001": "Step machine",
    "15002": "Weight machine",
    "15003": "Exercise bike",
    "15004": "Rowing machine",
    "15005": "Treadmill",
    "15006": "Elliptical",
}


def find_export_dir(path: Path, workdir: Path) -> Path:
    """Return the folder that holds the com.samsung.*.csv files, extracting a zip if needed."""
    if path.is_file() and path.suffix == ".zip":
        target = workdir / "raw"
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        with zipfile.ZipFile(path) as zf:
            for member in zf.namelist():
                # refuse path traversal entries
                if member.startswith("/") or ".." in Path(member).parts:
                    raise ValueError(f"unsafe path in zip: {member}")
            zf.extractall(target)
        path = target
    hits = sorted(path.rglob("com.samsung.shealth.tracker.heart_rate.*.csv")) or sorted(path.rglob("com.samsung.*.csv"))
    if not hits:
        raise FileNotFoundError(f"no Samsung Health CSVs found under {path}")
    return hits[0].parent


def find_csv(export_dir: Path, key: str) -> Path | None:
    for f in sorted(export_dir.glob(f"com.samsung.{key}.*.csv")):
        # guard against prefix matches like shealth.sleep vs shealth.sleep_combined
        if f.name[len(f"com.samsung.{key}."):].split(".")[0].isdigit():
            return f
    return None


def short_name(col: str) -> str:
    return col.rsplit(".", 1)[-1] if col.startswith("com.samsung.") else col


def load_raw(con: duckdb.DuckDBPyConnection, export_dir: Path) -> list[str]:
    missing = []
    for table, (key, cols) in SOURCES.items():
        f = find_csv(export_dir, key)
        if f is None:
            missing.append(key)
            con.execute(f"create or replace table {table} as select {', '.join(f'null::varchar as {c}' for c in cols)} where false")
            continue
        src = (
            f"read_csv('{f.as_posix()}', skip=1, header=true, all_varchar=true, "
            "null_padding=true, ignore_errors=true, max_line_size=10000000)"
        )
        present = {short_name(c): c for c in con.sql(f"select * from {src} limit 0").columns}
        select = ", ".join(f'"{present[c]}" as {c}' if c in present else f"null::varchar as {c}" for c in cols)
        con.execute(f"create or replace table {table} as select {select} from {src}")
    return missing


def load_hourly_steps(con: duckdb.DuckDBPyConnection, export_dir: Path) -> int:
    """Expand the merged (source_type -2) daily step trend bins into steps per local hour."""
    rows = con.execute(
        """
        select cast(try_cast(day_time as timestamp) as date) as day,
               arg_max(binning_data, try_cast(count as int)) as binning
        from raw_step_trend
        where source_type = '-2' and binning_data is not null
        group by 1
        """
    ).fetchall()
    base = export_dir / "jsons" / "com.samsung.shealth.step_daily_trend"
    out = []
    for day, binning in rows:
        if day is None:
            continue
        f = base / binning[0] / binning
        if not f.exists():
            continue
        try:
            bins = json.loads(f.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not bins:
            continue
        per_hour = [0] * 24
        minutes = 1440 / len(bins)
        for i, b in enumerate(bins):
            per_hour[min(23, int(i * minutes // 60))] += int(b.get("count") or 0)
        out.extend((day, h, s) for h, s in enumerate(per_hour))
    con.execute("create or replace table hourly_steps (day date, hour int, steps int)")
    if out:
        con.executemany("insert into hourly_steps values (?, ?, ?)", out)
    return len(rows)


MODEL_SQL = """
create or replace macro tzm(s) as
    case when s like 'UTC%' and length(s) >= 8
         then (case when substr(s, 4, 1) = '-' then -1 else 1 end)
              * (try_cast(substr(s, 5, 2) as int) * 60 + try_cast(substr(s, 7, 2) as int))
    end;
create or replace macro lts(ts, s) as try_cast(ts as timestamp) + to_minutes(coalesce(tzm(s), 0));
create or replace macro dday(s) as cast(try_cast(s as timestamp) as date);

-- dominant UTC offset per local day: tells us where you were
create or replace table day_tz as
with s as (
    select cast(lts(start_time, time_offset) as date) as day, tzm(time_offset) as off from raw_hr
    union all
    select cast(lts(start_time, time_offset) as date), tzm(time_offset) from raw_step_count
)
select day, mode(off) as tz_offset_min, count(*) as samples
from s where day is not null and off is not null group by day;

create or replace table steps_daily as
select dday(day_time) as day,
       max(try_cast(count as int)) as steps,
       arg_max(try_cast(distance as double), try_cast(count as int)) / 1000 as distance_km,
       arg_max(try_cast(calorie as double), try_cast(count as int)) as step_kcal
from raw_step_trend where source_type = '-2' group by 1;

create or replace table activity_daily as
select dday(day_time) as day, max(try_cast(active_time as double)) / 60000 as active_min
from raw_activity group by 1;

create or replace table floors_daily as
select dday(day_time) as day, max(try_cast(floor_count as double)) as floors
from raw_floors group by 1;

create or replace table sleep_sessions as
select lts(start_time, time_offset) as start_local,
       lts(end_time, time_offset) as end_local,
       cast(lts(start_time, time_offset) + interval 12 hour as date) as wake_day,
       try_cast(sleep_duration as double) as sleep_min,
       nullif(try_cast(sleep_score as double), 0) as sleep_score,
       nullif(try_cast(efficiency as double), 0) as efficiency,
       try_cast(total_rem_duration as double) as rem_min,
       try_cast(total_light_duration as double) as light_min
from raw_sleep where try_cast(sleep_duration as double) > 0;

-- a night is often split into several sessions (you woke up); merge them, skip daytime naps
create or replace table sleep_daily as
select wake_day as day,
       sum(sleep_min) as sleep_min,
       count(*) as sleep_segments,
       arg_max(sleep_score, sleep_min) as sleep_score,
       arg_max(sleep_efficiency, sleep_min) as sleep_efficiency,
       sum(rem_min) as rem_min,
       -- bedtime as hours after midnight of the previous day: 23:30 -> 23.5, 01:15 -> 25.25
       hour(min(start_local)) + minute(min(start_local)) / 60
           + case when hour(min(start_local)) < 12 then 24 else 0 end as bedtime_h,
       hour(max(end_local)) + minute(max(end_local)) / 60 as wake_h
from (select *, efficiency as sleep_efficiency from sleep_sessions)
where hour(start_local) >= 19 or hour(start_local) < 10
group by 1;

create or replace table nap_daily as
select cast(start_local as date) as day, sum(sleep_min) as nap_min
from sleep_sessions where hour(start_local) between 10 and 18 group by 1;

create or replace table deep_daily as
select cast(lts(start_time, time_offset) + interval 12 hour as date) as day,
       sum(date_diff('second', try_cast(start_time as timestamp), try_cast(end_time as timestamp))) / 60 as deep_min
from raw_stage where stage = '40003' group by 1;

create or replace table vitality_daily as
select dday(day_time) as day,
       avg(nullif(try_cast(total_score as double), 0)) as vitality,
       avg(nullif(try_cast(shr_value as double), 0)) as sleeping_hr,
       avg(nullif(try_cast(shrv_value as double), 0)) as sleeping_hrv
from raw_vitality group by 1;

create or replace table stress_daily as
select cast(lts(start_time, time_offset) as date) as day, avg(try_cast(score as double)) as stress
from raw_stress where try_cast(score as double) > 0 group by 1;

create or replace table hr_daily as
select cast(lts(start_time, time_offset) as date) as day,
       avg(try_cast(heart_rate as double)) as avg_hr,
       quantile_cont(try_cast(heart_rate as double), 0.05) as low_hr
from raw_hr where try_cast(heart_rate as double) between 25 and 230 group by 1;

create or replace table exercise as
select lts(start_time, time_offset) as start_local,
       cast(lts(start_time, time_offset) as date) as day,
       exercise_type as type_code,
       try_cast(duration as double) / 60000 as duration_min,
       try_cast(distance as double) / 1000 as distance_km,
       try_cast(calorie as double) as kcal,
       try_cast(mean_heart_rate as double) as mean_hr
from raw_exercise where try_cast(duration as double) > 0;

create or replace table weight as
select cast(lts(start_time, time_offset) as date) as day,
       try_cast(weight as double) as weight_kg,
       try_cast(body_fat as double) as body_fat_pct
from raw_weight where try_cast(weight as double) > 0;

create or replace table daily as
with bounds as (
    select min(day) as lo, max(day) as hi from (select day from steps_daily union all select day from hr_daily)
), spine as (
    select cast(unnest(generate_series(lo, hi, interval 1 day)) as date) as day from bounds
), ex as (
    select day, count(*) as workouts,
           sum(duration_min) filter (where type_code <> '1001') as workout_min,
           sum(duration_min) filter (where type_code = '1001') as walk_min
    from exercise group by 1
)
select spine.day,
       t.tz_offset_min,
       s.steps, s.distance_km, s.step_kcal,
       a.active_min, f.floors,
       sl.sleep_min / 60 as sleep_h, sl.sleep_segments, sl.sleep_score, sl.sleep_efficiency, sl.rem_min, d.deep_min,
       sl.bedtime_h, sl.wake_h, coalesce(n.nap_min, 0) as nap_min,
       v.vitality, v.sleeping_hr, v.sleeping_hrv,
       st.stress, h.avg_hr, h.low_hr,
       coalesce(ex.workouts, 0) as workouts, coalesce(ex.workout_min, 0) as workout_min,
       coalesce(ex.walk_min, 0) as walk_min
from spine
left join day_tz t using (day)
left join steps_daily s using (day)
left join activity_daily a using (day)
left join floors_daily f using (day)
left join sleep_daily sl using (day)
left join deep_daily d using (day)
left join nap_daily n using (day)
left join vitality_daily v using (day)
left join stress_daily st using (day)
left join hr_daily h using (day)
left join ex using (day)
order by spine.day;
"""


def load_day_home(con: duckdb.DuckDBPyConnection, window_days: int = 45, home_share: float = 0.35) -> None:
    """Flag travel days without any config.

    A timezone counts as home for a day when it covers at least `home_share` of the days within
    +-`window_days`. That keeps both DST offsets (+01/+02) as home and follows a permanent move,
    while short trips stand out.
    """
    rows = con.execute("select day, tz_offset_min from day_tz order by day").fetchall()
    out, lo, hi = [], 0, 0
    for day, off in rows:
        while rows[lo][0] < day - timedelta(days=window_days):
            lo += 1
        while hi < len(rows) and rows[hi][0] <= day + timedelta(days=window_days):
            hi += 1
        counts = Counter(o for _, o in rows[lo:hi])
        home = {o for o, c in counts.items() if c / (hi - lo) >= home_share}
        out.append((day, off, off not in home))
    con.execute("create or replace table day_home (day date, tz_offset_min int, away boolean)")
    if out:
        con.executemany("insert into day_home values (?, ?, ?)", out)


def ingest(src: Path, db_path: Path = DEFAULT_DB) -> dict:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    export_dir = find_export_dir(src, db_path.parent)
    tmp = db_path.with_suffix(".tmp.duckdb")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    missing = load_raw(con, export_dir)
    con.execute(MODEL_SQL)
    labels = ", ".join(f"('{k}', '{v}')" for k, v in EXERCISE_LABELS.items())
    con.execute(f"create or replace table exercise_labels as select * from (values {labels}) t(type_code, label)")
    load_hourly_steps(con, export_dir)
    load_day_home(con)
    stats = dict(zip(["first_day", "last_day", "days"], con.execute("select min(day), max(day), count(*) from daily").fetchone()))
    con.close()
    tmp.replace(db_path)
    return {**{k: str(v) for k, v in stats.items()}, "db": str(db_path), "missing_sources": missing}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Ingest a Samsung Health export into DuckDB")
    p.add_argument("export", type=Path, help="Samsung Health export .zip or extracted folder")
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = p.parse_args(argv)
    try:
        print(json.dumps(ingest(args.export, args.db), indent=2))
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

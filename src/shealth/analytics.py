"""Read-only analytics over data/health.duckdb. Every function returns plain JSON-able data."""

from __future__ import annotations

import math
import os
import re
import tomllib
from datetime import date, timedelta
from pathlib import Path

import duckdb

# Your data lives outside the code (a plugin install is replaced on every update).
HOME = Path(os.environ.get("SHEALTH_HOME", Path.home() / ".samsung-health")).expanduser()
DB_PATH = HOME / "health.duckdb"
PERIODS_PATH = HOME / "periods.toml"
AUTO_WINDOW_DAYS = 90
# set by a weekly refresh: compare the last N days with the N before, ignoring periods.toml
FORCE_WINDOW_DAYS: int | None = None
FORCE_PERIODS: list[dict] | None = None  # set by a calendar-period report (dashboard.build_payload(period=...))

# key -> (label, unit, sql expression over `daily`, which direction is "better")
METRICS: dict[str, tuple[str, str, str, str]] = {
    "steps": ("Steps", "steps/day", "steps", "higher"),
    "distance_km": ("Distance", "km/day", "distance_km", "higher"),
    "active_min": ("Active time", "min/day", "active_min", "higher"),
    "workout_min": ("Workouts", "min/day, not counting walks", "workout_min", "higher"),
    "floors": ("Floors climbed", "floors/day", "floors", "higher"),
    "sleep_h": ("Sleep", "hours", "sleep_h", "higher"),
    "sleep_score": ("Sleep score", "0-100", "sleep_score", "higher"),
    "sleep_segments": ("Sleep interruptions", "segments/night", "sleep_segments", "lower"),
    "deep_min": ("Deep sleep", "min", "deep_min", "higher"),
    "nap_min": ("Daytime naps", "min/day", "nap_min", "neutral"),
    "bedtime_h": ("Bedtime", "clock", "bedtime_h", "lower"),
    "wake_h": ("Wake time", "clock", "wake_h", "neutral"),
    "sleeping_hr": ("Sleeping heart rate", "bpm", "sleeping_hr", "lower"),
    "sleeping_hrv": ("Sleeping HRV", "ms", "sleeping_hrv", "higher"),
    "vitality": ("Energy score", "0-100", "vitality", "higher"),
    "low_hr": ("Lowest daily HR (p5)", "bpm", "low_hr", "lower"),
    "stress": ("Stress", "0-100", "stress", "lower"),
}
DEFAULT_METRICS = ["steps", "active_min", "workout_min", "sleep_h", "sleep_score", "sleep_segments", "deep_min", "bedtime_h", "sleeping_hr", "sleeping_hrv", "vitality"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def connect() -> duckdb.DuckDBPyConnection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"no data at {DB_PATH}: load your export first (MCP tool ingest_export, or: shealth-ingest <export.zip>)")
    return duckdb.connect(str(DB_PATH), read_only=True)


def _rows(con, sql: str, params=None) -> list[dict]:
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [{c: _clean(v) for c, v in zip(cols, r)} for r in cur.fetchall()]


def _clean(v):
    if isinstance(v, float):
        return None if math.isnan(v) else round(v, 2)
    if isinstance(v, date):
        return v.isoformat()
    return v


def _offset_min(s: str) -> int:
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", s.strip())
    if not m:
        raise ValueError(f"bad tz offset {s!r}, expected like +03:00")
    return (1 if m[1] == "+" else -1) * (int(m[2]) * 60 + int(m[3]))


def _period(name: str, start, end=None, tz_offsets=None, **extra) -> dict:
    p = {**extra, "name": str(name).replace("'", ""),
         "start": date.fromisoformat(str(start)).isoformat(),
         "end": date.fromisoformat(str(end or date.today())).isoformat(),
         "tz_offsets": list(tz_offsets or [])}
    p["offsets_min"] = [_offset_min(o) for o in p["tz_offsets"]]
    return p


def parse_range(r: str, name: str) -> dict:
    """'2025-03-01..2025-03-31' -> period dict."""
    try:
        start, end = r.split("..")
    except ValueError:
        raise ValueError(f"bad range {r!r}, expected YYYY-MM-DD..YYYY-MM-DD") from None
    return _period(name, start, end)


def load_periods() -> list[dict]:
    """Periods from config/periods.toml, or by default the last 90 days vs the 90 days before."""
    if FORCE_PERIODS:
        return FORCE_PERIODS
    if PERIODS_PATH.exists() and not FORCE_WINDOW_DAYS:
        return [_period(**p) for p in tomllib.loads(PERIODS_PATH.read_text()).get("period", [])]
    (last,) = connect().execute("select max(day) from daily").fetchone()
    n = FORCE_WINDOW_DAYS or AUTO_WINDOW_DAYS
    return [
        _period(f"Previous {n} days", last - timedelta(2 * n - 1), last - timedelta(n)),
        _period(f"Last {n} days", last - timedelta(n - 1), last),
    ]


def _period_cte(periods: list[dict]) -> str:
    """SQL CTE `pd` = daily + period name + home flag.

    A day is "home" unless it was flagged as travel at ingest (day_home.away). A period can
    override that with explicit tz_offsets in config.
    """
    base = "select d.*, coalesce(h.away, false) as away from daily d left join day_home h using (day)"
    if not periods:
        return f"pd as (select *, null::varchar as period, not away as home from ({base}))"
    cases = " ".join(f"when day between date '{p['start']}' and date '{p['end']}' then '{p['name']}'" for p in periods)
    home = " ".join(
        f"when day between date '{p['start']}' and date '{p['end']}' then "
        + (f"coalesce(tz_offset_min in ({', '.join(map(str, p['offsets_min']))}), true)" if p["offsets_min"] else "not away")
        for p in periods
    )
    return f"pd as (select *, case {cases} end as period, case {home} else not away end as home from ({base}))"


def _metric_keys(metrics: list[str] | None) -> list[str]:
    keys = metrics or DEFAULT_METRICS
    bad = [k for k in keys if k not in METRICS]
    if bad:
        raise ValueError(f"unknown metrics {bad}; choose from {list(METRICS)}")
    return keys


def fmt_clock(h: float | None) -> str | None:
    if h is None:
        return None
    h = h % 24
    return f"{int(h):02d}:{int(round((h % 1) * 60)) % 60:02d}"


# ---------------------------------------------------------------- overview

def overview() -> dict:
    con = connect()
    span = _rows(con, "select min(day) as first_day, max(day) as last_day, count(*) as days, count(steps) as days_with_steps, count(sleep_h) as nights_with_sleep, cast(sum(workouts) as int) as workouts from daily")[0]
    coverage = {k: con.execute(f"select count({METRICS[k][2]}) from daily").fetchone()[0] for k in METRICS}
    return {"span": span, "days_with_data_per_metric": coverage, "metrics": {k: {"label": v[0], "unit": v[1], "better": v[3]} for k, v in METRICS.items()}, "periods": [{k: p[k] for k in ("name", "start", "end", "tz_offsets")} for p in load_periods()]}


# ---------------------------------------------------------------- trends

def monthly_trends(metrics: list[str] | None = None, start: str | None = None, end: str | None = None, home_only: bool = False) -> list[dict]:
    keys = _metric_keys(metrics)
    con = connect()
    cols = ", ".join(f"avg({METRICS[k][2]}) as {k}" for k in keys)
    where = ["true"]
    if start:
        where.append(f"day >= date '{date.fromisoformat(start)}'")
    if end:
        where.append(f"day <= date '{date.fromisoformat(end)}'")
    if home_only:
        where.append("home")
    rows = _rows(con, f"""
        with {_period_cte(load_periods())}
        select strftime(day, '%Y-%m') as month, mode(period) as period, count(*) as days,
               sum(case when not home then 1 else 0 end) as travel_days, {cols}
        from pd where {' and '.join(where)} group by 1 order by 1""")
    prev = None
    for r in rows:
        r["mom_pct"] = {k: (round((r[k] - prev[k]) / prev[k] * 100, 1) if prev and r[k] is not None and prev[k] else None) for k in keys}
        prev = r
    return rows


def weekly_trends(metrics: list[str] | None = None, start: str | None = None, end: str | None = None, home_only: bool = False) -> list[dict]:
    """Like monthly_trends, per ISO week (Monday start), with week-over-week change (wow_pct)."""
    keys = _metric_keys(metrics)
    con = connect()
    cols = ", ".join(f"avg({METRICS[k][2]}) as {k}" for k in keys)
    where = ["true"]
    if start:
        where.append(f"day >= date '{date.fromisoformat(start)}'")
    if end:
        where.append(f"day <= date '{date.fromisoformat(end)}'")
    if home_only:
        where.append("home")
    rows = _rows(con, f"""
        with {_period_cte(load_periods())}
        select strftime(date_trunc('week', day), '%Y-%m-%d') as week_start, strftime(day, '%G-W%V') as week,
               count(*) as days, sum(case when not home then 1 else 0 end) as travel_days, {cols}
        from pd where {' and '.join(where)} group by 1, 2 order by 1""")
    prev = None
    for r in rows:
        r["wow_pct"] = {k: (round((r[k] - prev[k]) / prev[k] * 100, 1) if prev and r[k] is not None and prev[k] else None) for k in keys}
        prev = r
    return rows


def rolling_baseline(metric: str = "steps", window_days: int = 28) -> list[dict]:
    """Daily value, rolling mean and z-score vs your own trailing baseline (spots drifts Samsung never flags)."""
    _metric_keys([metric])
    expr = METRICS[metric][2]
    con = connect()
    return _rows(con, f"""
        with b as (
            select day, {expr} as v,
                   avg({expr}) over w as base, stddev_samp({expr}) over w as sd
            from daily window w as (order by day rows between {int(window_days)} preceding and 1 preceding)
        )
        select day, v as value, base as baseline, case when sd > 0 then (v - base) / sd end as z
        from b where v is not null order by day""")


# ---------------------------------------------------------------- periods

def compare_periods(period_a: str | None = None, period_b: str | None = None, metrics: list[str] | None = None,
                    home_only: bool = True, a_range: str | None = None, b_range: str | None = None) -> dict:
    if a_range or b_range:
        if not (a_range and b_range):
            raise ValueError("pass both a_range and b_range")
        periods = [parse_range(a_range, period_a or a_range), parse_range(b_range, period_b or b_range)]
        period_a, period_b = periods[0]["name"], periods[1]["name"]
    else:
        periods = load_periods()
    names = [p["name"] for p in periods]
    if len(names) < 2:
        raise ValueError("need two periods: save them with set_periods, or pass a_range and b_range")
    a, b = period_a or names[0], period_b or names[1]
    for n in (a, b):
        if n not in names:
            raise ValueError(f"unknown period {n!r}; known: {names}")
    keys = _metric_keys(metrics)
    con = connect()
    home = "and home" if home_only else ""
    out = []
    for k in keys:
        label, unit, expr, better = METRICS[k]
        stats = {}
        for n in (a, b):
            stats[n] = _rows(con, f"""with {_period_cte(periods)}
                select avg({expr}) mean, median({expr}) median, stddev_samp({expr}) sd, count({expr}) n
                from pd where period = ? {home}""", [n])[0]
        sa, sb = stats[a], stats[b]
        delta = (sb["mean"] - sa["mean"]) if sa["mean"] is not None and sb["mean"] is not None else None
        pooled = math.sqrt(((sa["sd"] or 0) ** 2 + (sb["sd"] or 0) ** 2) / 2) if sa["sd"] and sb["sd"] else None
        d = round(delta / pooled, 2) if delta is not None and pooled else None
        verdict = None
        if d is not None and better != "neutral":
            size = "large" if abs(d) >= 0.8 else "medium" if abs(d) >= 0.5 else "small" if abs(d) >= 0.2 else "negligible"
            good = (delta > 0) == (better == "higher")
            verdict = f"{size} {'improvement' if good else 'decline'}" if size != "negligible" else "no real difference"
        row = {"metric": k, "label": label, "unit": unit, "better": better, a: sa, b: sb,
               "delta": _clean(delta), "delta_pct": round(delta / sa["mean"] * 100, 1) if delta is not None and sa["mean"] else None,
               "effect_size_d": d, "verdict": verdict}
        if k in ("bedtime_h", "wake_h"):
            row["clock"] = {a: fmt_clock(sa["mean"]), b: fmt_clock(sb["mean"])}
        out.append(row)
    days = _rows(con, f"""with {_period_cte(periods)}
        select period, count(*) filter (where home) home_days, count(*) filter (where not home) travel_days
        from pd where period in (?, ?) group by 1""", [a, b])
    return {"a": a, "b": b, "home_only": home_only, "days": days, "metrics": out,
            "note": "effect_size_d is Cohen's d (0.2 small, 0.5 medium, 0.8 large). Positive delta means B is higher than A."}


def hourly_profile(period: str | None = None, home_only: bool = True, periods: list[dict] | None = None) -> dict:
    """Average steps per hour of day, per period. Shows *when* you move."""
    periods = periods or load_periods()
    con = connect()
    rows = _rows(con, f"""
        with {_period_cte(periods)}
        select pd.period, h.hour, avg(h.steps) as steps
        from hourly_steps h join pd using (day)
        where pd.period is not null {'and pd.home' if home_only else ''} {'and pd.period = ?' if period else ''}
        group by 1, 2 order by 1, 2""", [period] if period else [])
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["period"], [0] * 24)[r["hour"]] = round(r["steps"] or 0)
    return out


def weekday_profile(metric: str = "steps", home_only: bool = True) -> dict:
    _metric_keys([metric])
    expr = METRICS[metric][2]
    con = connect()
    rows = _rows(con, f"""
        with {_period_cte(load_periods())}
        select period, isodow(day) as dow, avg({expr}) as v
        from pd where period is not null {'and home' if home_only else ''} group by 1, 2 order by 1, 2""")
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["period"], [None] * 7)[r["dow"] - 1] = r["v"]
    return {"metric": metric, "days": WEEKDAYS, "by_period": out}


def detect_locations(min_days: int = 3) -> list[dict]:
    """Contiguous runs of the same UTC offset: a timeline of where you were (homes and trips)."""
    con = connect()
    rows = _rows(con, f"""
        with t as (
            select day, tz_offset_min,
                   day - cast(row_number() over (partition by tz_offset_min order by day) as int) as grp
            from day_tz
        )
        select tz_offset_min, min(day) as start, max(day) as "end", count(*) as days
        from t group by tz_offset_min, grp having count(*) >= {int(min_days)} order by start""")
    for r in rows:
        r["utc_offset"] = _fmt_offset(r["tz_offset_min"])
    return rows


def _fmt_offset(m: int) -> str:
    return f"{'+' if m >= 0 else '-'}{abs(m) // 60:02d}:{abs(m) % 60:02d}"


TRAVEL_METRICS = ["steps", "sleep_h", "sleep_score", "sleeping_hrv", "sleeping_hr"]


def trips(min_days: int = 2) -> dict:
    """Trips detected from timezone changes, each compared to the 30 home days before it,
    plus the overall travel effect (all away days vs all home days)."""
    con = connect()
    cols = ", ".join(f"avg({METRICS[k][2]}) as {k}" for k in TRAVEL_METRICS)
    found = _rows(con, f"""
        with l as (
            select day, tz_offset_min, lag(day) over (order by day) as prev_day,
                   lag(tz_offset_min) over (order by day) as prev_off
            from day_home where away
        ), a as (
            -- consecutive away days (1 day gaps allowed) with the same offset form one trip
            select day, tz_offset_min,
                   sum(case when prev_day is null or date_diff('day', prev_day, day) > 2 or prev_off <> tz_offset_min
                            then 1 else 0 end) over (order by day) as trip
            from l
        )
        select trip, tz_offset_min, min(day) as start, max(day) as "end", count(*) as days
        from a group by trip, tz_offset_min having count(*) >= {int(min_days)} order by start""")
    for t in found:
        t.pop("trip")
        t["utc_offset"] = _fmt_offset(t["tz_offset_min"])
        t["during"] = _rows(con, f"select {cols} from daily where day between ? and ?", [t["start"], t["end"]])[0]
        t["home_before"] = _rows(con, f"""
            select {cols} from daily d join day_home h using (day)
            where not h.away and d.day between date '{t['start']}' - interval 30 day and date '{t['start']}' - interval 1 day""")[0]
    effect = {}
    for k in TRAVEL_METRICS:
        expr = METRICS[k][2]
        home, away = con.execute(f"""
            select avg({expr}) filter (where not h.away), avg({expr}) filter (where h.away)
            from daily d join day_home h using (day)""").fetchone()
        effect[k] = {"label": METRICS[k][0], "home": _clean(home), "away": _clean(away),
                     "delta_pct": round((away - home) / home * 100, 1) if home and away is not None else None}
    totals = _rows(con, "select count(*) filter (where away) as away_days, count(*) as days from day_home")[0]
    return {"trips": found, "travel_effect": effect, **totals,
            "note": "Away = the day's timezone covers under 35% of the surrounding 90 days. Trips longer than about a month read as a move."}


def sleep_timing(home_only: bool = True, periods: list[dict] | None = None) -> dict:
    con = connect()
    rows = _rows(con, f"""
        with {_period_cte(periods or load_periods())}
        select period, avg(bedtime_h) bed, avg(wake_h) wake, stddev_samp(bedtime_h) bed_sd, avg(sleep_h) sleep_h, count(bedtime_h) nights,
               avg(sleep_segments) segments, avg(case when sleep_segments > 1 then 100.0 else 0 end) pct_split_nights,
               avg(nap_min) filter (where sleep_h is not null) nap_min
        from pd where period is not null {'and home' if home_only else ''} group by 1""")
    for r in rows:
        r["bedtime"] = fmt_clock(r["bed"])
        r["wake_time"] = fmt_clock(r["wake"])
        r["bedtime_consistency_min"] = round(r["bed_sd"] * 60) if r["bed_sd"] else None
    return {r.pop("period"): r for r in rows}


def workouts(start: str | None = None, end: str | None = None) -> list[dict]:
    con = connect()
    where = []
    if start:
        where.append(f"day >= date '{date.fromisoformat(start)}'")
    if end:
        where.append(f"day <= date '{date.fromisoformat(end)}'")
    return _rows(con, f"""
        with {_period_cte(load_periods())}
        select strftime(e.day, '%Y-%m') month, pd.period, coalesce(l.label, 'Workout ' || e.type_code) as type,
               count(*) sessions, sum(duration_min) minutes, sum(distance_km) km, avg(mean_hr) avg_hr
        from exercise e left join exercise_labels l using (type_code) left join pd on pd.day = e.day
        {('where ' + ' and '.join('e.' + w for w in where)) if where else ''}
        group by all order by 1, 4 desc""")


def workout_summary(periods: list[dict] | None = None) -> dict:
    """Workouts per compared period: totals (walks left out, since the watch logs many on its own)
    and sessions / minutes per type, all as per-week rates so periods of any length compare."""
    con = connect()
    periods = periods or load_periods()
    cte = _period_cte(periods)
    days = {r["period"]: r["n_days"] for r in _rows(con, f"with {cte} select period, count(*) as n_days from pd where period is not null group by 1")}
    rows = _rows(con, f"""
        with {cte}
        select pd.period, e.type_code = '1001' as walk, coalesce(l.label, 'Workout ' || e.type_code) as type,
               count(*) as sessions, sum(e.duration_min) as minutes
        from exercise e join pd on pd.day = e.day left join exercise_labels l using (type_code)
        where pd.period is not null group by all""")
    if not rows:
        return {}
    wk = lambda p: max(days.get(p, 0), 1) / 7
    totals = {p: {"days": days.get(p, 0), "sessions_per_week": 0.0, "minutes_per_week": 0.0} for p in days}
    types: dict[str, dict] = {}
    for r in rows:
        p = r["period"]
        t = types.setdefault(r["type"], {"type": r["type"], "walk": bool(r["walk"]), "by_period": {}})
        t["by_period"][p] = {"sessions_per_week": round(r["sessions"] / wk(p), 2), "minutes_per_week": round(r["minutes"] / wk(p), 1), "sessions": r["sessions"]}
        if not r["walk"]:
            totals[p]["sessions_per_week"] = round(totals[p]["sessions_per_week"] + r["sessions"] / wk(p), 2)
            totals[p]["minutes_per_week"] = round(totals[p]["minutes_per_week"] + r["minutes"] / wk(p), 1)
    order = sorted(types.values(), key=lambda t: (t["walk"], -sum(v["sessions_per_week"] for v in t["by_period"].values())))
    return {"by_period": totals, "types": order}


def run_sql(query: str, limit: int = 200) -> list[dict]:
    """Read-only SQL. The connection is opened read-only, so writes fail at the engine level."""
    if not re.match(r"^\s*(with|select|describe|show|summarize|from)\b", query, re.I):
        raise ValueError("only SELECT / WITH / DESCRIBE / SHOW / SUMMARIZE queries are allowed")
    con = connect()
    q = query.strip().rstrip(";")
    if re.match(r"^(with|select|from)\b", q, re.I):
        q = f"select * from ({q}) limit {int(limit)}"
    return _rows(con, q)


def schema() -> dict:
    con = connect()
    out = {}
    for (t,) in con.execute("select table_name from information_schema.tables where table_name not like 'raw_%' order by 1").fetchall():
        out[t] = [c for c, in con.execute(f"select column_name from information_schema.columns where table_name = '{t}' order by ordinal_position").fetchall()]
    return out

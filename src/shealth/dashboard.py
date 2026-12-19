"""Build the dashboard payload and render it into the single-file HTML template."""

from __future__ import annotations

import argparse
import html
import json
from datetime import date, datetime
from importlib.resources import files
from pathlib import Path

from . import analytics as an

OUT = an.HOME / "dashboard.html"
PLACEHOLDER = "/*__PAYLOAD__*/null"


def _signals(cmp: dict, hourly: dict, monthly: list[dict]) -> dict:
    sig: dict = {"peak_hour": {}, "early_morning_share_pct": {}, "evening_share_pct": {}}
    for period, hours in hourly.items():
        total = sum(hours) or 1
        sig["peak_hour"][period] = max(range(24), key=lambda h: hours[h])
        sig["early_morning_share_pct"][period] = round(sum(hours[3:7]) / total * 100, 1)
        sig["evening_share_pct"][period] = round(sum(hours[18:23]) / total * 100, 1)
    ranked = [m for m in cmp["metrics"] if m["effect_size_d"] is not None and m["better"] != "neutral"]
    ranked.sort(key=lambda m: abs(m["effect_size_d"]), reverse=True)
    sig["biggest_differences"] = [{"metric": m["metric"], "label": m["label"], "delta_pct": m["delta_pct"], "verdict": m["verdict"]} for m in ranked[:4]]

    # last complete month vs the 3 months before it
    this_month = date.today().strftime("%Y-%m")
    full = [m for m in monthly if m["month"] < this_month]
    if len(full) >= 4:
        last, prior = full[-1], full[-4:-1]
        drift = {}
        for k in an.DEFAULT_METRICS:
            vals = [p[k] for p in prior if p[k] is not None]
            if last[k] is not None and vals:
                base = sum(vals) / len(vals)
                drift[k] = {"last": last[k], "baseline_3m": round(base, 2), "pct": round((last[k] - base) / base * 100, 1) if base else None}
        sig["last_month_vs_3m"] = {"month": last["month"], "metrics": drift}
    return sig


STORY_KEYS = ("headline", "subtitle", "actions", "callouts", "travel_note", "trip_labels")


def build_payload(story: dict | None = None, cadence: str = "monthly", period: str | None = None,
                  vs: str | None = None, kind: str | None = None) -> dict:
    """story: the personal layer Claude writes (see STORY_KEYS); everything else is computed.
    period / kind / vs: a calendar report instead of the saved periods, e.g. period="2026-Q3" (vs Q2),
    kind="year" (latest full year vs the one before), vs="2025-Q3" (year over year). Same keys as the video."""
    if period or kind or vs:
        from . import video
        cur, prev = video.period_pair(period, vs, kind)
        an.FORCE_PERIODS = [an._period(p["label"], p["start"], p["end"]) for p in (prev, cur)]
        try:
            return {**build_payload(story, cadence), "report_period": {"kind": cur["kind"], "key": cur["key"], "vs": prev["key"]}}
        finally:
            an.FORCE_PERIODS = None
    story = {k: v for k, v in (story or {}).items() if k in STORY_KEYS and v}
    cmp = an.compare_periods()
    hourly = an.hourly_profile()
    monthly = an.monthly_trends(an.DEFAULT_METRICS)
    con = an.connect()
    periods = an.load_periods()
    cal = an._rows(con, f"""
        with {an._period_cte(periods)}
        select day, steps, sleep_h, sleep_score, sleeping_hrv, period, home, tz_offset_min
        from pd order by day""")
    return {
        "generated_at": datetime.now().isoformat(timespec="minutes"),
        "cadence": cadence,
        "span": an.overview()["span"],
        "periods": [{k: p[k] for k in ("name", "start", "end") if k in p} for p in periods],
        "compare": cmp,
        "monthly": monthly,
        "hourly": hourly,
        "weekday": an.weekday_profile("steps")["by_period"],
        "sleep_timing": an.sleep_timing(),
        "trips": an.trips(),
        "workouts": an.workout_summary(),
        "calendar": {k: [r[k] for r in cal] for k in ("day", "steps", "sleep_h", "sleep_score", "sleeping_hrv", "period", "home", "tz_offset_min")},
        "signals": _signals(cmp, hourly, monthly),
        **story,
    }


def render(payload: dict, out: Path = OUT) -> Path:
    template = files("shealth").joinpath("templates/dashboard.html").read_text()
    # keep </script> inside JSON strings from closing the tag
    blob = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    names = [p["name"] for p in payload["periods"]][:2]
    title = " vs ".join(names) if len(names) == 2 else "Health Trends"
    page = template.replace("__TITLE__", html.escape(title)).replace(PLACEHOLDER, blob)
    own = user_css()
    if own:
        page = page.replace("</style>", f"/* your theme (report.css) */\n{own}\n</style>", 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    return out


def user_css() -> str:
    """The user's own look for every report: CSS in $SHEALTH_HOME/report.css, added after the
    template's THEME block so it wins (usually just :root { --bg: ...; --p1: ...; })."""
    try:
        return (an.HOME / "report.css").read_text().replace("</", "<\\/")
    except OSError:
        return ""


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Render the Samsung Health trends dashboard to a single HTML file")
    p.add_argument("--story", type=Path, help=f"JSON file with any of {', '.join(STORY_KEYS)}")
    p.add_argument("-o", "--out", type=Path, default=OUT)
    p.add_argument("--period", help="a calendar report: YYYY-MM, YYYY-Q1..Q4, YYYY-H1/H2 or YYYY (default: the saved periods)")
    p.add_argument("--kind", choices=["month", "quarter", "half", "year"], help="the latest complete one of these")
    p.add_argument("--vs", help="compare with this period instead of the one before (e.g. 2025-Q3)")
    p.add_argument("--auto-story", action="store_true", help="fill the headline and plan from the numbers (0 tokens)")
    args = p.parse_args(argv)
    payload = build_payload(json.loads(args.story.read_text()) if args.story else None,
                            period=args.period, vs=args.vs, kind=args.kind)
    if args.auto_story:
        from . import story as st
        payload = {**st.auto_story(payload), **payload}
    print(render(payload, args.out))


if __name__ == "__main__":
    main()

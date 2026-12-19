"""MCP server: lets Claude (or any MCP client, e.g. Codex) analyse your Samsung Health data locally.

Runs over stdio. Your export is parsed into a DuckDB file under ~/.samsung-health and only
aggregates computed from it are returned to the model; the raw export never leaves your machine.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

import duckdb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import analytics as an
from . import dashboard, prefs, video
from . import inbox as ib
from . import story as story_text
from .ingest import ingest
from . import pipeline
from .pipeline import save_story

mcp = MCPServer(
    "samsung-health",
    instructions=(
        "Personal Samsung Health analytics over a local DuckDB file. "
        "If `overview` says there is no data, call `setup_inbox` and give the user its `phone_steps`, "
        "then `ingest_export` with no path once they have exported. "
        "Then: `compare_periods` for any two periods (config or ad hoc date ranges), `monthly_trends` for "
        "month-over-month change, `trips` for travel detected from timezones, `hourly_profile` / "
        "`weekday_profile` for when activity happens, `rolling_baseline` for unusual days, and `run_sql` "
        "for anything else (call `schema` first; the main table is `daily`, one row per local day). "
        "Bedtime values are hours after midnight of the previous day (24.5 = 00:30). "
        "This is wellness data, not medical advice: describe patterns, do not diagnose."
    ),
)


def tool(fn):
    """Register an MCP tool; expected errors go back to the model as readable messages it can act on."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, TypeError, FileNotFoundError, duckdb.Error) as e:
            raise ToolError(str(e)) from e
    return mcp.tool()(wrapper)


# ---------------------------------------------------------------- setup

@tool
def setup_inbox(drive: str | None = None) -> dict:
    """Where exports land. Call with no drive first: if the user hasn't chosen yet it creates nothing and
    returns `options` (the cloud drives synced on this computer, plus "Downloads only"); ask the user which
    one, then call again with drive set to their pick. The plugin then reads a `Samsung Health` folder in that
    drive's local synced folder (no cloud account access). ~/Downloads is always checked too.
    Call with drive later to change the choice. Returns the folder and the phone steps to tell the user."""
    if drive:
        path, provider = ib.choose(drive)
    elif not ib.chosen():
        return {"status": "choose a place", "options": ib.options(),
                "next": "Ask the user where they will send the export from the phone, with AskUserQuestion (one option per entry in options) where available. Mention that "
                        "the plugin only uses a folder that drive's app already syncs to this computer, and never "
                        "signs in to the drive. Then call setup_inbox with drive set to their answer."}
    else:
        path, provider = ib.resolve()
    found = pipeline.find_newest(path, also=(an.HOME,), downloads=True)
    out = {"inbox": str(path), "provider": provider, "cloud_drives": [n for n, _ in ib.cloud_roots()],
           "phone_steps": ib.share_hint(path, provider),
           "export_waiting": found.name if found else None,
           "next": "Tell the user phone_steps in one or two lines. If export_waiting is set, call ingest_export with no path."}
    if found:
        out["export_freshness"] = ib.freshness(found)
        if not out["export_freshness"]["fresh"]:
            out["next"] = (f"The waiting export ({found.name}) was made on {out['export_freshness']['exported_on']}, "
                           f"{out['export_freshness']['age_days']} days ago. Tell the user, recommend a fresh export with "
                           "phone_steps, and load the old one only if they say so (ingest_export with accept_old=true).")
    return out


@tool
def preferences(video_theme: str | None = None, video_every: list[str] | None = None,
                with_video: bool | None = None) -> dict:
    """The user's saved video choices, asked once at setup. With no arguments, returns them: `asked` is False
    until the user has answered, and then never ask again unless they bring it up.
    video_theme: retro, space, match, news or notes. video_every: one or more of month, quarter, half, year:
    how often a highlights video is made and how often the user is reminded to export (the shortest one).
    with_video: false for the report only, true for report + 20-second video.
    Pass any of them to save it."""
    if video_theme is None and video_every is None and with_video is None:
        return prefs.load(an.HOME)
    return prefs.save(video_theme, video_every, home=an.HOME, with_video=with_video)


@tool
def ingest_export(path: str = "", accept_old: bool = False) -> dict:
    """Load a Samsung Health export (.zip or extracted folder) into the local database, replacing the old one.
    Takes about 10 seconds. With no path, loads the newest export in the inbox or ~/Downloads.
    An export made more than 14 days ago is not loaded: the result says how old it is. Tell the user,
    suggest a fresh export, and call again with accept_old=true only if they want the old data anyway.
    Re-run whenever the user downloads a fresh export."""
    if not path:
        found = pipeline.find_newest(pipeline.default_inbox(), also=(an.HOME,), downloads=True)
        if found is None:
            inbox, provider = ib.resolve()
            raise FileNotFoundError(f"No export found in {inbox} or ~/Downloads yet. {ib.share_hint(inbox, provider)}")
        path = str(found)
    src = Path(path).expanduser()
    if not src.is_absolute() and not src.exists():
        src = an.HOME / src  # e.g. "export.zip" dropped into the data folder
    if not src.exists():
        raise FileNotFoundError(f"{path} not found. In the dev container only the repo folder is visible: copy the export into data/ first.")
    fresh = ib.freshness(src)
    if not fresh["fresh"] and not accept_old:
        inbox, provider = ib.resolve()
        return {"status": "not loaded: old export", **fresh, "phone_steps": ib.share_hint(inbox, provider),
                "next": f"Do not analyse yet. Tell the user this export is from {fresh['exported_on']} "
                        f"({fresh['age_days']} days ago), so the last {fresh['age_days']} days are missing. Recommend a "
                        "fresh export (phone_steps), asking with AskUserQuestion: 'Export a fresh one' or 'Use this export anyway'. Only if they pick the second, call ingest_export "
                        "again with accept_old=true."}
    result = ingest(src, an.DB_PATH)
    t = an.trips()
    return {**result, "export_freshness": fresh, "trips_detected": len(t["trips"]), "away_days": t["away_days"],
            "periods": [p["name"] for p in an.load_periods()],
            "next": "Follow the health-setup skill: ask with AskUserQuestion how often they want a video, which theme, and what to compare (two periods, e.g. before/after a move or a new job). "
                    "Without periods.toml the default is the last 90 days vs the 90 days before."}


@tool
def set_periods(periods: list[dict]) -> dict:
    """Save the periods to compare, e.g. [{"name": "Before", "start": "2025-01-01", "end": "2025-06-30"},
    {"name": "After", "start": "2025-07-01"}]. `end` empty means today. Optional `tz_offsets` (["+01:00"])
    overrides automatic travel detection for that period. Pass [] to go back to the 90-day default."""
    path = an.PERIODS_PATH
    if not periods:
        path.unlink(missing_ok=True)
        return {"periods": [p["name"] for p in an.load_periods()], "file": None}
    clean = [an._period(**p) for p in periods]  # validates dates and offsets
    lines = ["# Written by the samsung-health MCP server (set_periods). Edit freely.", ""]
    for raw, p in zip(periods, clean):
        # keep an empty end as "until today" instead of freezing today's date
        end = p["end"] if raw.get("end") else ""
        lines += ["[[period]]", f'name = "{p["name"]}"', f'start = "{p["start"]}"', f'end = "{end}"']
        if p["tz_offsets"]:
            lines.append("tz_offsets = [" + ", ".join(f'"{o}"' for o in p["tz_offsets"]) + "]")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))
    return {"periods": [p["name"] for p in an.load_periods()], "file": str(path)}


# ---------------------------------------------------------------- analysis

@tool
def overview() -> dict:
    """Date range, data coverage per metric, available metrics and the periods being compared."""
    if not an.DB_PATH.exists():
        return {"status": "no data yet", "next": "Ask the user for their Samsung Health export zip and call ingest_export."}
    return an.overview()


@tool
def monthly_trends(metrics: list[str] | None = None, start: str | None = None, end: str | None = None, home_only: bool = False) -> list[dict]:
    """Monthly averages per metric with month-over-month % change (mom_pct). Dates are YYYY-MM-DD.
    home_only=True drops travel days. Metrics default to the core set; see overview() for all keys."""
    return an.monthly_trends(metrics, start, end, home_only)


@tool
def weekly_trends(metrics: list[str] | None = None, start: str | None = None, end: str | None = None, home_only: bool = False) -> list[dict]:
    """Weekly (Monday-start ISO week) averages per metric with week-over-week % change (wow_pct).
    Use start to keep it short, e.g. the last 8 weeks."""
    return an.weekly_trends(metrics, start, end, home_only)


@tool
def compare_periods(period_a: str | None = None, period_b: str | None = None, metrics: list[str] | None = None,
                    home_only: bool = True, a_range: str | None = None, b_range: str | None = None) -> dict:
    """Compare two periods. Either names from set_periods (defaults: the first two), or ad hoc ranges
    a_range/b_range like "2025-03-01..2025-03-31" (period_a/period_b then become their labels).
    Returns mean/median/n per period, delta %, Cohen's d and a plain verdict per metric. Travel days excluded by default."""
    return an.compare_periods(period_a, period_b, metrics, home_only, a_range, b_range)


@tool
def trips(min_days: int = 2) -> dict:
    """Trips detected from the phone's timezone (no location data needed), each compared with the 30 home
    days before it, plus the overall travel effect on steps, sleep and heart rate."""
    return an.trips(min_days)


@tool
def hourly_profile(period: str | None = None, home_only: bool = True) -> dict:
    """Average steps for each hour of the day (0-23), per period. Shows when you move."""
    return an.hourly_profile(period, home_only)


@tool
def weekday_profile(metric: str = "steps", home_only: bool = True) -> dict:
    """Average of a metric per weekday (Mon..Sun), per period. Useful for weekend effects (Sat/Sun vs Fri/Sat)."""
    return an.weekday_profile(metric, home_only)


@tool
def sleep_timing(home_only: bool = True) -> dict:
    """Bedtime, wake time, sleep hours, split nights and bedtime consistency (std dev in minutes) per period."""
    return an.sleep_timing(home_only)


@tool
def rolling_baseline(metric: str = "steps", window_days: int = 28) -> list[dict]:
    """Each day's value against your own trailing baseline, with a z-score. |z| > 2 is unusual for you."""
    return an.rolling_baseline(metric, window_days)


@tool
def detect_locations(min_days: int = 3) -> list[dict]:
    """Timeline of contiguous UTC-offset runs: homes and trips. Use it to suggest periods (e.g. a move)."""
    return an.detect_locations(min_days)


@tool
def workouts(start: str | None = None, end: str | None = None) -> list[dict]:
    """Recorded exercise sessions grouped by month, period and type."""
    return an.workouts(start, end)


@tool
def schema() -> dict:
    """Tables and columns available to run_sql."""
    return an.schema()


@tool
def run_sql(query: str, limit: int = 200) -> list[dict]:
    """Run a read-only DuckDB query. Main table: `daily`. Others: hourly_steps, exercise, sleep_sessions, weight, day_tz, day_home."""
    return an.run_sql(query, limit)


# ---------------------------------------------------------------- dashboard

@tool
def refresh_from_inbox(cadence: str = "monthly", video: bool = True) -> dict:
    """The scheduled check-in in one call: load the newest export from the inbox or data folder if it is new,
    then rebuild the report (and the monthly video) with the zero-token template story. Returns only
    status, file paths and the 3 biggest changes, so the check-in costs few tokens.
    cadence: "monthly" (full report) or "weekly" (last 7 days vs the 7 before, short report)."""
    inbox, provider = ib.resolve()
    if not an.DB_PATH.exists() and pipeline.find_newest(inbox, also=(an.HOME,), downloads=True) is None:
        return {"status": "no data", "phone_steps": ib.share_hint(inbox, provider),
                "next": "Tell the user phone_steps in one or two lines."}
    try:
        res = pipeline.refresh(story="auto", video=video, cadence=cadence)
    except FileNotFoundError:
        res = {"status": "no export in inbox"}
    if res["status"] != "refreshed":
        return {**res, "data_until": str(an.overview()["span"]["last_day"]), "inbox": str(inbox),
                "phone_steps": ib.share_hint(inbox, provider), "last_goals": prefs.last_goals(an.HOME),
                "next": "If data_until is older than the user's period, nudge them in two or three warm lines: recall "
                        "last_goals, say new data shows whether they kept it up, then phone_steps."}
    brief = json.loads(Path(res["highlights"]).read_text())
    top = sorted((m for m in brief["metrics"].values() if m["d"] is not None and m["better"] != "neutral"),
                 key=lambda m: abs(m["d"]), reverse=True)[:3]
    out = {k: res[k] for k in ("status", "last_day", "dashboard", "video") if k in res} | {
        "periods": brief["periods"], "biggest_changes": top, "headline": brief["story"].get("headline")}
    fresh = ib.freshness(Path(res["export"]))
    if not fresh["fresh"]:
        out["warning"] = (f"This export was made on {fresh['exported_on']} ({fresh['age_days']} days ago): say so first "
                          "and suggest a fresh export with phone_steps.")
        out["phone_steps"] = ib.share_hint(inbox, provider)
    return out


@tool
def dashboard_payload(period: str | None = None, kind: str | None = None, vs: str | None = None) -> dict:
    """Everything the dashboard renders, including precomputed `signals` and `trips`. Read this before writing the story.
    period / kind / vs: a calendar report (as in render_dashboard) instead of the saved periods."""
    return dashboard.build_payload(period=period, kind=kind, vs=vs)


@tool
def story_brief() -> dict:
    """About 1 KB: each metric for both periods with % change, effect size and verdict, last month vs the
    3 before, trips. Enough to write the dashboard story; prefer it to dashboard_payload to save tokens."""
    return story_text.brief(dashboard.build_payload())


@tool
def render_dashboard(actions: list[dict], headline: str | None = None, subtitle: str | None = None,
                     callouts: list[dict] | None = None, travel_note: str | None = None,
                     trip_labels: list[dict] | None = None, period: str | None = None, kind: str | None = None,
                     vs: str | None = None, return_html: bool = False) -> dict:
    """Render the single-file dashboard with the story you wrote from the payload.
    By default it compares the saved periods and writes dashboard.html. For a calendar report pass period
    (YYYY-MM, YYYY-Q3, YYYY-H2, YYYY) or kind (month, quarter, half, year: the latest complete one), and
    optionally vs (e.g. 2025-Q3); it writes report-<kind>.html. Read dashboard_payload with the same arguments first.
    actions: 3 items of {title, detail, metric, target}, each grounded in a payload number.
    headline: one sentence, the most important finding. subtitle: one line of context.
    callouts: labels on the 24h clock, e.g. [{"hour": 6, "text": "Morning run"}], only for causes the user confirmed.
    travel_note: one or two sentences about the user's travel, from `trips`.
    trip_labels: [{"start": "2025-08-02", "label": "Lisbon"}] keyed by trip start date; only labels the user
    confirmed or that the timezone makes unambiguous.
    Returns the file path; set return_html=True when the client cannot read local files (e.g. Claude Desktop)."""
    story = {"actions": actions, "headline": headline, "subtitle": subtitle, "callouts": callouts,
             "travel_note": travel_note, "trip_labels": trip_labels}
    if period or kind or vs:
        payload = dashboard.build_payload(story, period=period, kind=kind, vs=vs)
        path = dashboard.render(payload, an.HOME / f"report-{payload['report_period']['kind']}.html").resolve()
    else:
        save_story(story)  # an unattended `shealth-refresh` keeps the plan on the page
        payload = dashboard.build_payload(story)
        path = dashboard.render(payload).resolve()
        # what the export reminder recalls next time ("last time you aimed for ...")
        (an.HOME / "brief.json").write_text(json.dumps({**story_text.brief(payload), "story": story}, indent=2, default=str))
    out = {"path": str(path)}
    if path.is_relative_to(Path.cwd()):
        # in the dev container this is the same path on the host, relative to the repo
        out["repo_relative_path"] = str(path.relative_to(Path.cwd()))
    if return_html:
        out["html"] = path.read_text()
    return out


# ---------------------------------------------------------------- monthly video

@tool
def video_payload(month: str | None = None, theme: str | None = None, kind: str | None = None,
                  vs: str | None = None) -> dict:
    """Everything the highlights video shows: one period against another, home days only. Read this before
    writing the video story. month: the period key, YYYY-MM, YYYY-Q1..Q4, YYYY-H1/H2 or YYYY; default the
    latest complete period of kind (month, quarter, half, year; default month). vs: the period to compare with,
    default the one just before (Q3 vs Q2, H2 vs H1, 2026 vs 2025); e.g. 2025-Q3 for year over year.
    theme (retro, space, match, news, notes) only sets the tone of the words you write."""
    return video.build_payload(month, theme=theme, kind=kind, vs=vs)


@tool
def render_video(actions: list[dict] | None = None, headline: str | None = None, captions: dict | None = None,
                 trip_labels: list[dict] | None = None, month: str | None = None, kind: str | None = None,
                 vs: str | None = None, theme: str | None = None,
                 sound: bool = True, mp4: bool = True, return_html: bool = False) -> dict:
    """Render the ~20 second highlights of a month, quarter, half year or year (month, kind and vs as in
    video_payload): an animated HTML page and, with mp4=True, a
    1080x1920 H.264 MP4 that WhatsApp accepts. Scenes: intro, steps, sleep, heart, actions, outro.
    theme: retro (16-bit RPG, default), space (Mission Control), match (Matchday scoreboard),
    news (Newsroom broadcast) or notes (hand-drawn Field Notes). sound: the theme's sound effects
    (never music) in the page and the MP4.
    headline: at most 8 words. captions: per scene, the line typed in the dialogue box (at most 10 words, digits ok).
    actions: 3 goals of {title, target}; title at most 6 words, target measurable from next month's export.
    Leave the story out (no actions, headline or captions) to write it from the numbers: 0 tokens, as at setup.
    The MP4 takes about a minute. Returns the paths; publish the HTML as an artifact."""
    story = {"actions": actions, "headline": headline, "captions": captions, "trip_labels": trip_labels}
    payload = video.build_payload(month, story, theme, kind, vs)
    for k, v in video.auto_story(payload).items():  # fill whatever the story left out
        if isinstance(v, dict):
            payload[k] = {**v, **(payload.get(k) or {})}
        elif not payload.get(k):
            payload[k] = v
    try:
        res = video.render(payload, mp4_out=video.MP4_OUT if mp4 else None, sound=sound)
    except RuntimeError as e:  # no browser or ffmpeg: still give the page
        res = video.render(payload, mp4_out=None, sound=False)
        res["mp4_error"] = str(e)
    out = {k: (str(v.resolve()) if isinstance(v, Path) else v) for k, v in res.items()}
    paths = [v.resolve() for v in res.values() if isinstance(v, Path)]
    if all(p.is_relative_to(Path.cwd()) for p in paths):
        out["repo_relative_paths"] = {k: str(v.resolve().relative_to(Path.cwd())) for k, v in res.items() if isinstance(v, Path)}
    if return_html:
        out["html_content"] = res["html"].read_text()
    return out


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

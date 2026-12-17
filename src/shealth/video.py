"""Monthly highlights: one month against the month before, as an animated page and a ~1 minute MP4.

The page (templates/highlights.html) is a fixed design driven by one deterministic function,
`seek(t)`. In a browser it plays like a video; for the MP4 a headless Chromium steps through
every frame and pipes the screenshots to ffmpeg. Everything runs locally.
"""

from __future__ import annotations

import argparse
import calendar
import html
import json
import os
import shutil
import subprocess
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path

from . import analytics as an

HTML_OUT = an.HOME / "highlights.html"
MP4_OUT = an.HOME / "highlights.mp4"
PLACEHOLDER = "/*__PAYLOAD__*/null"
WIDTH, HEIGHT = 1080, 1920
DURATION_S = 60

VIDEO_METRICS = ["steps", "active_min", "workout_min", "distance_km", "sleep_h", "sleep_score", "deep_min",
                 "sleep_segments", "bedtime_h", "wake_h", "sleeping_hr", "sleeping_hrv", "vitality"]
STORY_KEYS = ("headline", "subtitle", "captions", "actions", "trip_labels")
SCENES = ("intro", "steps", "sleep", "heart", "clock", "changes", "moments", "actions", "outro")


def _month_bounds(key: str) -> tuple[date, date]:
    y, m = map(int, key.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def default_month() -> str:
    """The latest complete calendar month in the data (the current month if the data ends on its last day)."""
    (last,) = an.connect().execute("select max(day) from daily").fetchone()
    if last is None:
        raise ValueError("the database has no days yet: load an export first")
    if (last + timedelta(1)).month == last.month:
        last = last.replace(day=1) - timedelta(1)
    return last.strftime("%Y-%m")


def _period(key: str) -> dict:
    start, end = _month_bounds(key)
    p = an._period(start.strftime("%b %Y"), start, end)
    return {**p, "key": key, "label": start.strftime("%B %Y"), "month_name": start.strftime("%B"), "days_in_month": end.day}


def build_payload(month: str | None = None, story: dict | None = None) -> dict:
    """Everything the highlights video shows. month: YYYY-MM, default the latest complete month."""
    key = month or default_month()
    try:
        start, _ = _month_bounds(key)
    except ValueError:
        raise ValueError(f"bad month {key!r}, expected YYYY-MM") from None
    cur, prev = _period(key), _period((start - timedelta(1)).strftime("%Y-%m"))
    periods = [prev, cur]
    con = an.connect()
    n_cur = con.execute("select count(*) from daily where day between ? and ?", [cur["start"], cur["end"]]).fetchone()[0]
    if not n_cur:
        raise ValueError(f"no data for {cur['label']}")

    cmp = an.compare_periods(prev["name"], cur["name"], VIDEO_METRICS, True,
                             f"{prev['start']}..{prev['end']}", f"{cur['start']}..{cur['end']}")
    days = an._rows(con, f"""
        with {an._period_cte(periods)}
        select period, day, steps, sleep_h, home from pd where period is not null order by day""")
    by = {p["name"]: [{k: r[k] for k in ("day", "steps", "sleep_h", "home")} for r in days if r["period"] == p["name"]] for p in periods}

    totals = an._rows(con, f"""
        with {an._period_cte(periods)}
        select period, cast(sum(steps) as bigint) as steps, round(sum(distance_km), 1) as distance_km,
               cast(sum(workouts) as int) as workouts, round(sum(workout_min)) as workout_min,
               count(*) as days, count(*) filter (where not home) as travel_days
        from pd where period is not null group by 1""")
    best = an._rows(con, "select day, steps from daily where day between ? and ? and steps is not null order by steps desc limit 1",
                    [cur["start"], cur["end"]])
    best_sleep = an._rows(con, "select day, sleep_h, sleep_score from daily where day between ? and ? and sleep_score is not null order by sleep_score desc, sleep_h desc limit 1",
                          [cur["start"], cur["end"]])
    trips = [t for t in an.trips()["trips"] if t["start"] <= cur["end"] and t["end"] >= cur["start"]]

    ranked = [m for m in cmp["metrics"] if m["effect_size_d"] is not None and m["better"] != "neutral"]
    ranked.sort(key=lambda m: abs(m["effect_size_d"]), reverse=True)

    story = {k: v for k, v in (story or {}).items() if k in STORY_KEYS and v}
    if "captions" in story:
        story["captions"] = {k: v for k, v in story["captions"].items() if k in SCENES and v}
    return {
        "generated_at": datetime.now().isoformat(timespec="minutes"),
        "duration_s": DURATION_S,
        "month": {k: cur[k] for k in ("key", "name", "label", "month_name", "start", "end", "days_in_month")},
        "prev": {k: prev[k] for k in ("key", "name", "label", "month_name", "start", "end", "days_in_month")},
        "compare": cmp,
        "days": by,
        "totals": {r.pop("period"): r for r in totals},
        "hourly": an.hourly_profile(periods=periods),
        "sleep_timing": an.sleep_timing(periods=periods),
        "best_day": best[0] if best else None,
        "best_night": best_sleep[0] if best_sleep else None,
        "trips": trips,
        "biggest_changes": [{"metric": m["metric"], "label": m["label"], "delta_pct": m["delta_pct"],
                             "effect_size_d": m["effect_size_d"], "verdict": m["verdict"]} for m in ranked[:5]],
        "scenes": list(SCENES),
        **story,
    }


def render_html(payload: dict, out: Path = HTML_OUT) -> Path:
    template = files("shealth").joinpath("templates/highlights.html").read_text()
    blob = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    title = f"{payload['month']['label']} highlights"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(template.replace("__TITLE__", html.escape(title)).replace(PLACEHOLDER, blob))
    return out


def _ffmpeg() -> str:
    exe = os.environ.get("SHEALTH_FFMPEG") or shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
    except ImportError:
        raise RuntimeError("ffmpeg not found: install it (apt install ffmpeg / brew install ffmpeg) "
                           "or the video extra (uv sync --extra video)") from None
    return imageio_ffmpeg.get_ffmpeg_exe()


def render_mp4(html_path: Path, out: Path = MP4_OUT, fps: int = 30) -> Path:
    """Step a headless Chromium through the page's timeline and encode an H.264 MP4."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("video export needs Playwright: uv sync --extra video && uv run playwright install chromium") from None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".partial.mp4")
    enc = subprocess.Popen(
        [_ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)],
        stdin=subprocess.PIPE)
    launch = {"executable_path": os.environ["SHEALTH_CHROMIUM"]} if os.environ.get("SHEALTH_CHROMIUM") else {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch)
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.goto(html_path.resolve().as_uri() + "#render")
            page.wait_for_function("window.__ready === true", timeout=30_000)
            total = page.evaluate("window.DURATION")
            for i in range(int(total * fps)):
                page.evaluate(f"window.seek({i / fps})")
                enc.stdin.write(page.screenshot(type="jpeg", quality=92))
            browser.close()
    finally:
        enc.stdin.close()
        code = enc.wait()
    if code:
        raise RuntimeError(f"ffmpeg exited with {code}")
    tmp.replace(out)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Render the monthly highlights page and MP4")
    p.add_argument("--month", help="YYYY-MM (default: the latest complete month)")
    p.add_argument("--story", type=Path, help=f"JSON file with any of {', '.join(STORY_KEYS)}")
    p.add_argument("--html", type=Path, default=HTML_OUT)
    p.add_argument("-o", "--out", type=Path, default=MP4_OUT)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--no-mp4", action="store_true", help="only write the animated HTML page")
    args = p.parse_args(argv)
    story = json.loads(args.story.read_text()) if args.story else None
    page = render_html(build_payload(args.month, story), args.html)
    print(page)
    if not args.no_mp4:
        print(render_mp4(page, args.out, args.fps))


if __name__ == "__main__":
    main()

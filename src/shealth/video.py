"""Monthly highlights: one month against the month before, as a ~20 second video in one of five themes.

The page (templates/highlights.html) is a fixed 16-bit RPG design driven by one deterministic
function, `seek(t)`. In a browser it plays like a video; for the MP4 a headless Chromium steps
through every frame and pipes the screenshots to ffmpeg. Silent: no voice, no music.
Everything runs on your machine.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import html
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path

from . import analytics as an
from . import sfx

HTML_OUT = an.HOME / "highlights.html"
MP4_OUT = an.HOME / "highlights.mp4"
PLACEHOLDER = "/*__PAYLOAD__*/null"
WIDTH, HEIGHT = 1080, 1920
DURATION_S = 20

VIDEO_METRICS = ["steps", "active_min", "workout_min", "distance_km", "sleep_h", "sleep_score", "deep_min",
                 "sleep_segments", "bedtime_h", "wake_h", "sleeping_hr", "sleeping_hrv", "vitality"]
STORY_KEYS = ("headline", "subtitle", "captions", "actions", "trip_labels")
SCENES = ("intro", "steps", "sleep", "heart", "actions", "outro")
# Looks for the video. Each has its own world, icons, words and non-music sound effects.
THEMES = {
    "retro": "16-bit handheld RPG: pixel world, quests, chiptune-style blips (no tunes)",
    "space": "Mission Control: starfield, telemetry panels, radio static and beeps",
    "match": "Matchday: floodlit stadium, LED scoreboard, crowd and referee whistle",
    "news": "Newsroom: breaking-news plates, ticker, whooshes and teletype clacks",
    "notes": "Field Notes: hand-drawn notebook, page flips, pencil scratches, desk clock",
}
OUTRO = {"retro": "Game saved.", "space": "Transmission ends.", "match": "Full time.",
         "news": "That's the news.", "notes": "Notebook closed."}
GOALS = {"retro": "quests", "space": "objectives", "match": "points in the game plan", "news": "things to watch",
         "notes": "to-dos"}


def default_theme() -> str:
    t = os.environ.get("SHEALTH_VIDEO_THEME", "retro")
    return t if t in THEMES else "retro"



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


def build_payload(month: str | None = None, story: dict | None = None, theme: str | None = None) -> dict:
    """Everything the highlights video shows. month: YYYY-MM, default the latest complete month."""
    theme = theme or default_theme()
    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}, choose one of {', '.join(THEMES)}")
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
        "theme": theme,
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


def _approx(v: float) -> str:
    return f"{round(v / 100) * 100:,}" if v >= 1000 else str(round(v))


def auto_story(payload: dict) -> dict:
    """A zero-token story (headline, captions, quests) from the numbers alone, for unattended monthly runs.
    Claude's own story is better; this keeps the video useful when no session is involved."""
    cmp, a, b = payload["compare"], payload["compare"]["a"], payload["compare"]["b"]
    m = {r["metric"]: r for r in cmp["metrics"]}
    prev, cur = payload["prev"]["month_name"], payload["month"]["month_name"]
    cap, heads = {}, []

    def moved(r):
        return r.get("verdict") not in (None, "no real difference") and r["delta"] is not None

    st = m.get("steps")
    if st and st[b]["mean"] is not None:
        if moved(st):
            word = "rose" if st["delta"] > 0 else "fell"
            cap["steps"] = f"Steps {word} {abs(st['delta_pct'])}% vs {prev}."
            heads.append((abs(st["effect_size_d"]), f"Steps {word} {abs(st['delta_pct'])}%"))
        else:
            cap["steps"] = f"Steps held steady at {_approx(st[b]['mean'])} a day."
        if payload.get("best_day"):
            cap["steps"] += f" Best day: {payload['best_day']['steps']:,}."
    sl = m.get("sleep_h")
    if sl and sl[b]["mean"] is not None:
        mins = round(sl["delta"] * 60) if sl["delta"] is not None else 0
        if moved(sl):
            word = "rose" if mins > 0 else "dipped"
            cap["sleep"] = f"Sleep {word} {abs(mins)} minutes a night."
            heads.append((abs(sl["effect_size_d"]), f"Sleep {word} {abs(mins)} min"))
        else:
            cap["sleep"] = "Sleep held steady."
        if sl[b].get("n") and sl[b]["n"] < 20:
            cap["sleep"] += f" {sl[b]['n']} nights recorded."
    hv = m.get("sleeping_hrv")
    if hv and hv[b]["mean"] is not None:
        state = ("up" if hv["delta"] > 0 else "down") if moved(hv) else "steady"
        cap["heart"] = f"Sleeping HRV {state} at {round(hv[b]['mean'])} ms."
    acts = []
    if st and st[b]["mean"] is not None:
        if moved(st) and st["delta"] < 0:
            acts.append({"title": "Win back your steps", "target": f"{round(st[a]['mean']):,} a day (now {round(st[b]['mean']):,})"})
        else:
            acts.append({"title": "Keep your steps up", "target": f"{round(st[b]['mean']):,}+ a day"})
    if sl and sl[b]["mean"] is not None:
        hm = lambda h: f"{int(round(h * 60)) // 60}h {int(round(h * 60)) % 60:02d}m"
        if moved(sl) and sl["delta"] < 0:
            acts.append({"title": "Win back your sleep", "target": f"{hm(sl[a]['mean'])} a night (now {hm(sl[b]['mean'])})"})
        else:
            acts.append({"title": "Protect your sleep", "target": f"{hm(sl[b]['mean'])}+ a night"})
        if sl[b].get("n") and sl[b]["n"] < 20:
            acts.append({"title": "Wear the watch to bed", "target": f"25+ nights recorded (now {sl[b]['n']})"})
    bt = m.get("bedtime_h")
    if len(acts) < 3 and bt and bt[b]["mean"] is not None:
        acts.append({"title": "Keep a steady bedtime", "target": f"Lights out by {an.fmt_clock(bt[b]['mean'])}"})
    heads.sort(reverse=True)
    headline = f"{cur}: {heads[0][1]}." if heads else f"{cur}: a steady month."
    cap["intro"] = f"{cur} vs {prev}. {heads[0][1] + '.' if heads else 'A steady month.'}"
    theme = payload.get("theme") if payload.get("theme") in THEMES else "retro"
    cap["outro"] = OUTRO[theme]
    if acts:
        cap["actions"] = f"{len(acts[:3])} {GOALS[theme]} for next month."
    return {"headline": headline, "captions": cap, "actions": acts[:3]}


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


def _browser(pw):
    launch = {"executable_path": os.environ["SHEALTH_CHROMIUM"]} if os.environ.get("SHEALTH_CHROMIUM") else {}
    return pw.chromium.launch(**launch)


def _open(browser, html_path: Path):
    page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    page.goto(html_path.resolve().as_uri() + "#render")
    page.wait_for_function("window.__ready === true", timeout=30_000)
    return page


def collect_cues(html_path: Path, fps: int = 30) -> dict:
    """Step the page once without drawing frames and return its sound cues."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = _browser(pw)
        cues = _open(browser, html_path).evaluate(f"window.collectCues({fps})")
        browser.close()
    return cues


def add_sound(payload: dict, html_out: Path, wav: Path, fps: int = 30) -> Path:
    """Synthesize the theme's sound effects from the page's cues, keep them as `wav` (for the MP4)
    and embed them in the page as a small MP3 so the artifact plays them too."""
    wav = sfx.synth(collect_cues(html_out, fps), wav)
    mp3 = wav.with_suffix(".mp3")
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "libmp3lame", "-b:a", "64k", str(mp3)], check=True)
    payload["audio"] = "data:audio/mpeg;base64," + base64.b64encode(mp3.read_bytes()).decode()
    mp3.unlink()
    render_html(payload, html_out)
    return wav


def render_mp4(html_path: Path, out: Path = MP4_OUT, fps: int = 30, audio: Path | None = None) -> Path:
    """Step a headless Chromium through the page's timeline and encode an H.264 MP4 that
    messaging apps (WhatsApp, Signal, Telegram) accept as a video."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("video export needs Playwright: uv sync --extra video && uv run playwright install chromium") from None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".partial.mp4")
    cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-"]
    if audio:
        cmd += ["-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "96k", "-shortest"]
    cmd += ["-c:v", "libx264", "-profile:v", "main", "-preset", "medium", "-crf", "23", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(tmp)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        with sync_playwright() as pw:
            browser = _browser(pw)
            page = _open(browser, html_path)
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


def render(payload: dict, html_out: Path = HTML_OUT, mp4_out: Path | None = MP4_OUT, fps: int = 30,
           sound: bool = True) -> dict:
    """Write the page and, optionally, the MP4. With sound, both carry the theme's sound effects
    (needs Playwright and ffmpeg; without them the page is written silent and `sound_error` says why)."""
    if not payload.get("actions"):  # no quests written: skip that scene rather than show a placeholder
        payload["scenes"] = [x for x in payload["scenes"] if x != "actions"]
    payload.setdefault("theme", default_theme())
    payload.pop("audio", None)
    out = {"html": render_html(payload, html_out), "duration_s": payload["duration_s"], "theme": payload["theme"]}
    with tempfile.TemporaryDirectory() as tmp:
        wav = None
        if sound:
            try:
                wav = add_sound(payload, html_out, Path(tmp) / "sfx.wav", fps)
                out["sound"] = "sound effects (no music)"
            except Exception as e:  # noqa: BLE001 - a silent video beats no video
                out["sound_error"] = str(e) or type(e).__name__
        if mp4_out:
            out["mp4"] = render_mp4(out["html"], mp4_out, fps, wav)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Render the monthly highlights page and MP4")
    p.add_argument("--month", help="YYYY-MM (default: the latest complete month)")
    p.add_argument("--story", type=Path, help=f"JSON file with any of {', '.join(STORY_KEYS)}")
    p.add_argument("--payload", type=Path, help="a ready payload JSON (skips the database)")
    p.add_argument("--html", type=Path, default=HTML_OUT)
    p.add_argument("-o", "--out", type=Path, default=MP4_OUT)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--theme", choices=list(THEMES), help="look and sound (default: $SHEALTH_VIDEO_THEME or retro): "
                   + "; ".join(f"{k} = {v}" for k, v in THEMES.items()))
    p.add_argument("--no-sound", action="store_true", help="leave out the sound effects")
    p.add_argument("--no-mp4", action="store_true", help="only write the animated HTML page")
    p.add_argument("--auto-story", action="store_true",
                   help="fill any missing headline, captions and quests from the numbers (no Claude needed)")
    args = p.parse_args(argv)
    story = json.loads(args.story.read_text()) if args.story else {}
    if args.payload:
        payload = {**json.loads(args.payload.read_text()), **{k: v for k, v in story.items() if k in STORY_KEYS}}
    else:
        payload = build_payload(args.month, story, args.theme)
    if args.theme:
        payload["theme"] = args.theme
    if args.auto_story:
        auto = auto_story(payload)
        for k, v in auto.items():
            if isinstance(v, dict):
                payload[k] = {**v, **(payload.get(k) or {})}
            elif not payload.get(k):
                payload[k] = v
    for k, v in render(payload, args.html, None if args.no_mp4 else args.out, args.fps, not args.no_sound).items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()

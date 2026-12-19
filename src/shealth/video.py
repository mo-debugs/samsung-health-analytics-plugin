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
import sys
import tempfile
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path

from . import analytics as an
from . import prefs, sfx

HTML_OUT = an.HOME / "highlights.html"
MP4_OUT = an.HOME / "highlights.mp4"
PLACEHOLDER = "/*__PAYLOAD__*/null"
WIDTH, HEIGHT = 1080, 1920
DURATION_S = 20

VIDEO_METRICS = ["steps", "active_min", "workout_min", "distance_km", "sleep_h", "sleep_score", "deep_min",
                 "sleep_segments", "bedtime_h", "wake_h", "sleeping_hr", "sleeping_hrv", "vitality"]
STORY_KEYS = ("headline", "subtitle", "captions", "actions", "trip_labels")
SCENES = ("intro", "steps", "workouts", "sleep", "heart", "actions", "outro")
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
    """$SHEALTH_VIDEO_THEME, else the theme the user chose at setup, else retro."""
    t = os.environ.get("SHEALTH_VIDEO_THEME") or prefs.load(an.HOME)["video_theme"]
    return t if t in THEMES else "retro"


def default_kind() -> str:
    """The period the user chose at setup (the shortest if several), else month."""
    return prefs.load(an.HOME)["video_every"][0]



PERIOD_KEYS = ("key", "kind", "name", "label", "month_name", "short", "hud", "next", "next_short", "start", "end", "days_in_month")
KINDS = ("month", "quarter", "half", "year")
NOUN = {"month": "month", "quarter": "quarter", "half": "half-year", "year": "year"}


def parse_period(key: str) -> tuple[str, date, date]:
    """A period key: YYYY-MM (month), YYYY-Q1..Q4 (quarter), YYYY-H1/H2 (half year) or YYYY (year)."""
    k = key.strip().upper()
    try:
        if len(k) == 4:
            y = int(k)
            return "year", date(y, 1, 1), date(y, 12, 31)
        y, rest = int(k[:4]), k[5:]
        if k[4] != "-":
            raise ValueError
        if rest[0] in "QH":
            n, size = int(rest[1:]), 3 if rest[0] == "Q" else 6
            if not 1 <= n <= 12 // size:
                raise ValueError
            m0 = (n - 1) * size + 1
            end_m = m0 + size - 1
            return ("quarter" if size == 3 else "half"), date(y, m0, 1), date(y, end_m, calendar.monthrange(y, end_m)[1])
        m = int(rest)
        return "month", date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    except (ValueError, IndexError):
        raise ValueError(f"bad period {key!r}: use YYYY-MM, YYYY-Q1..Q4, YYYY-H1/H2 or YYYY") from None


def period_key(kind: str, d: date) -> str:
    """The key of the period of this kind that contains day d."""
    return {"month": f"{d.year}-{d.month:02d}", "quarter": f"{d.year}-Q{(d.month - 1) // 3 + 1}",
            "half": f"{d.year}-H{(d.month - 1) // 6 + 1}", "year": f"{d.year}"}[kind]


def default_period(kind: str = "month") -> str:
    """The latest complete period of this kind in the data (the current one if the data ends on its last day)."""
    if kind not in KINDS:
        raise ValueError(f"unknown period kind {kind!r}, choose one of {', '.join(KINDS)}")
    (last,) = an.connect().execute("select max(day) from daily").fetchone()
    if last is None:
        raise ValueError("the database has no days yet: load an export first")
    _, start, end = parse_period(period_key(kind, last))
    return period_key(kind, start - timedelta(1)) if last < end else period_key(kind, last)


def default_month() -> str:
    return default_period("month")


def _names(kind: str, start: date) -> dict:
    if kind == "month":
        return {"label": start.strftime("%B %Y"), "month_name": start.strftime("%B"), "short": start.strftime("%b")}
    if kind == "year":
        return {"label": f"{start.year}", "month_name": f"{start.year}", "short": f"{start.year}"}
    tag = f"Q{(start.month - 1) // 3 + 1}" if kind == "quarter" else f"H{(start.month - 1) // 6 + 1}"
    return {"label": f"{tag} {start.year}", "month_name": tag, "short": tag}


def _period(key: str) -> dict:
    kind, start, end = parse_period(key)
    names = _names(kind, start)
    nxt = _names(kind, end + timedelta(1))
    if kind == "month":
        nxt["month_name"] = (end + timedelta(1)).strftime("%B")
    p = an._period(f"{names['short']} {start.year}" if kind != "year" else names["short"], start, end)
    return {**p, **names, "key": period_key(kind, start), "kind": kind, "hud": names["label"] if kind != "month" else start.strftime("%b %Y"),
            "next": nxt["month_name"] if kind in ("month", "year") else nxt["label"], "next_short": nxt["short"],
            "days_in_month": (end - start).days + 1}


def period_pair(key: str | None = None, vs: str | None = None, kind: str | None = None) -> tuple[dict, dict]:
    """(current, previous) calendar periods: key or the latest complete period of kind, against vs or the one before."""
    key = key or default_period(kind or default_kind())
    kind, start, _ = parse_period(key)
    cur = _period(key)
    prev = _period(vs or period_key(kind, start - timedelta(1)))
    if prev["kind"] != kind:
        raise ValueError(f"compare like with like: {key} is a {kind}, {vs} is a {prev['kind']}")
    if prev["start"] >= cur["start"]:
        raise ValueError(f"vs must be a period before {key}")
    if cur["short"] == prev["short"]:  # same quarter or month in two years: say which year
        cur["short"], prev["short"] = (f"{x['short']} '{str(x['start'])[2:4]}" for x in (cur, prev))
    return cur, prev


def build_payload(month: str | None = None, story: dict | None = None, theme: str | None = None,
                  kind: str | None = None, vs: str | None = None) -> dict:
    """Everything the highlights video shows. month: a period key (YYYY-MM, YYYY-Q3, YYYY-H2 or YYYY),
    default the latest complete period of `kind` (month). vs: the period to compare with, default the one
    just before (Q3 vs Q2, H2 vs H1, 2026 vs 2025); any key of the same kind, e.g. 2025-Q3 for year over year."""
    theme = theme or default_theme()
    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}, choose one of {', '.join(THEMES)}")
    cur, prev = period_pair(month, vs, kind)
    kind = cur["kind"]
    periods = [prev, cur]
    con = an.connect()
    n_cur = con.execute("select count(*) from daily where day between ? and ?", [cur["start"], cur["end"]]).fetchone()[0]
    if not n_cur:
        raise ValueError(f"no data for {cur['label']}")

    cmp = an.compare_periods(prev["name"], cur["name"], VIDEO_METRICS, True,
                             f"{prev['start']}..{prev['end']}", f"{cur['start']}..{cur['end']}")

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

    workouts = an.workout_summary(periods)
    scenes = [s for s in SCENES if s != "workouts" or workouts]  # no workouts recorded: no workouts scene

    story = {k: v for k, v in (story or {}).items() if k in STORY_KEYS and v}
    if "captions" in story:
        story["captions"] = {k: v for k, v in story["captions"].items() if k in SCENES and v}
    return {
        "generated_at": datetime.now().isoformat(timespec="minutes"),
        "duration_s": DURATION_S,
        "theme": theme,
        "period_kind": kind,
        "month": {k: cur[k] for k in PERIOD_KEYS},
        "prev": {k: prev[k] for k in PERIOD_KEYS},
        "compare": cmp,
        "totals": {r.pop("period"): r for r in totals},
        "sleep_timing": an.sleep_timing(periods=periods),
        "best_day": best[0] if best else None,
        "best_night": best_sleep[0] if best_sleep else None,
        "trips": trips,
        "biggest_changes": [{"metric": m["metric"], "label": m["label"], "delta_pct": m["delta_pct"],
                             "effect_size_d": m["effect_size_d"], "verdict": m["verdict"]} for m in ranked[:5]],
        "workouts": workouts,
        "scenes": scenes,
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
    noun = NOUN.get(payload.get("period_kind", "month"), "month")
    if prev == cur or noun != "month":  # Q4 2026 reads better than Q4; and say the year when both are Q4
        prev, cur = payload["prev"]["label"], payload["month"]["label"]
    few = round(0.65 * payload["month"].get("days_in_month", 30))  # under this many nights, say the data is thin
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
    wo = (payload.get("workouts") or {}).get("by_period", {})
    if wo:
        wa, wb = wo.get(a, {}).get("sessions_per_week", 0), wo.get(b, {}).get("sessions_per_week", 0)
        if abs(wb - wa) >= 0.5:
            word = "up" if wb > wa else "down"
            cap["workouts"] = f"Workouts {word}: {wb:.1f} a week, from {wa:.1f}."
            heads.append((min(abs(wb - wa), 3) / 2, f"Workouts {word} to {wb:.1f} a week"))
        else:
            cap["workouts"] = f"Workouts held at {wb:.1f} a week."
    sl = m.get("sleep_h")
    if sl and sl[b]["mean"] is not None:
        mins = round(sl["delta"] * 60) if sl["delta"] is not None else 0
        if moved(sl):
            word = "rose" if mins > 0 else "dipped"
            cap["sleep"] = f"Sleep {word} {abs(mins)} minutes a night."
            heads.append((abs(sl["effect_size_d"]), f"Sleep {word} {abs(mins)} min"))
        else:
            cap["sleep"] = "Sleep held steady."
        if sl[b].get("n") and sl[b]["n"] < few:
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
    if wo and len(acts) < 3:
        wa, wb = wo.get(a, {}).get("sessions_per_week", 0), wo.get(b, {}).get("sessions_per_week", 0)
        if wb < wa - 0.5:
            acts.append({"title": "Win back your workouts", "target": f"{wa:.0f} a week (now {wb:.1f})"})
        elif wb >= 1:
            acts.append({"title": "Keep training", "target": f"{max(1, round(wb))}+ workouts a week"})
    if sl and sl[b]["mean"] is not None:
        hm = lambda h: f"{int(round(h * 60)) // 60}h {int(round(h * 60)) % 60:02d}m"
        if moved(sl) and sl["delta"] < 0:
            acts.append({"title": "Win back your sleep", "target": f"{hm(sl[a]['mean'])} a night (now {hm(sl[b]['mean'])})"})
        else:
            acts.append({"title": "Protect your sleep", "target": f"{hm(sl[b]['mean'])}+ a night"})
        if sl[b].get("n") and sl[b]["n"] < few:
            acts.append({"title": "Wear the watch to bed", "target": f"{round(few * 1.25)}+ nights recorded (now {sl[b]['n']})"})
    bt = m.get("bedtime_h")
    if len(acts) < 3 and bt and bt[b]["mean"] is not None:
        acts.append({"title": "Keep a steady bedtime", "target": f"Lights out by {an.fmt_clock(bt[b]['mean'])}"})
    heads.sort(reverse=True)
    headline = f"{cur}: {heads[0][1]}." if heads else f"{cur}: a steady {noun}."
    cap["intro"] = f"{cur} vs {prev}. {heads[0][1] + '.' if heads else f'A steady {noun}.'}"
    theme = payload.get("theme") if payload.get("theme") in THEMES else "retro"
    cap["outro"] = OUTRO[theme]
    if acts:
        cap["actions"] = f"{len(acts[:3])} {GOALS[theme]} for next {noun}."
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
    if os.environ.get("SHEALTH_CHROMIUM"):
        return pw.chromium.launch(executable_path=os.environ["SHEALTH_CHROMIUM"])
    try:
        return pw.chromium.launch()
    except Exception as e:  # noqa: BLE001 - first video on this computer: fetch Playwright's Chromium once
        if "playwright install" not in str(e) and "Executable doesn't exist" not in str(e):
            raise
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return pw.chromium.launch()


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
    p = argparse.ArgumentParser(description="Render the highlights page and MP4 (month, quarter, half year or year)")
    p.add_argument("--period", "--month", dest="period",
                   help="YYYY-MM, YYYY-Q1..Q4, YYYY-H1/H2 or YYYY (default: the latest complete period of --kind)")
    p.add_argument("--kind", choices=KINDS, help="with no --period: month (default), quarter, half or year")
    p.add_argument("--vs", help="the period to compare with (default: the one just before; e.g. 2025-Q3 for year over year)")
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
        payload = build_payload(args.period, story, args.theme, args.kind, args.vs)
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

"""Monthly highlights: one month against the month before, as a ~30 second retro video.

The page (templates/highlights.html) is a fixed 16-bit RPG design driven by one deterministic
function, `seek(t)`. In a browser it plays like a video; for the MP4 a headless Chromium steps
through every frame and pipes the screenshots to ffmpeg. Optional narration is spoken by a local
Piper voice. Everything runs on your machine.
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
import wave
from datetime import date, datetime, timedelta
from importlib.resources import files
from pathlib import Path

from . import analytics as an

HTML_OUT = an.HOME / "highlights.html"
MP4_OUT = an.HOME / "highlights.mp4"
PLACEHOLDER = "/*__PAYLOAD__*/null"
WIDTH, HEIGHT = 1080, 1920
DURATION_S = 32
MAX_DURATION_S = 35

VIDEO_METRICS = ["steps", "active_min", "workout_min", "distance_km", "sleep_h", "sleep_score", "deep_min",
                 "sleep_segments", "bedtime_h", "wake_h", "sleeping_hr", "sleeping_hrv", "vitality"]
STORY_KEYS = ("headline", "subtitle", "captions", "narration", "actions", "trip_labels")
SCENES = ("intro", "steps", "sleep", "heart", "actions", "outro")
# shortest time on screen per scene (seconds); narration stretches a scene to fit its line
MIN_DUR = {"intro": 4.5, "steps": 6.5, "sleep": 6.5, "heart": 6, "actions": 6, "outro": 3}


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
    for key in ("captions", "narration"):
        if key in story:
            story[key] = {k: v for k, v in story[key].items() if k in SCENES and v}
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


def _say_int(v: float) -> str:
    return f"{round(v / 100) * 100:,}" if v >= 1000 else str(round(v))


def auto_story(payload: dict) -> dict:
    """A zero-token story from the numbers alone (with simple quests), for unattended monthly runs.
    Claude's own story is better; this keeps the video useful when no session is involved."""
    cmp, a, b = payload["compare"], payload["compare"]["a"], payload["compare"]["b"]
    m = {r["metric"]: r for r in cmp["metrics"]}
    prev, cur = payload["prev"]["month_name"], payload["month"]["month_name"]
    cap, nar, heads = {}, {}, []

    def moved(r):
        return r.get("verdict") not in (None, "no real difference") and r["delta"] is not None

    st = m.get("steps")
    if st and st[b]["mean"] is not None:
        if moved(st):
            word = "rose" if st["delta"] > 0 else "fell"
            cap["steps"] = f"Steps {word} {abs(st['delta_pct'])}% vs {prev}."
            heads.append((abs(st["effect_size_d"]), f"Steps {word} {abs(st['delta_pct'])}%"))
        else:
            cap["steps"] = f"Steps held steady at {_say_int(st[b]['mean'])} a day."
        nar["steps"] = f"About {_say_int(st[b]['mean'])} steps a day" + (f", {'up' if st['delta'] > 0 else 'down'} {round(abs(st['delta_pct']))} percent." if moved(st) else ", steady with " + prev + ".")
        if payload.get("best_day"):
            cap["steps"] += f" Best day: {payload['best_day']['steps']:,}."
    sl = m.get("sleep_h")
    if sl and sl[b]["mean"] is not None:
        mins = round(sl["delta"] * 60) if sl["delta"] is not None else 0
        if moved(sl):
            word = "rose" if mins > 0 else "dipped"
            cap["sleep"] = f"Sleep {word} {abs(mins)} minutes a night."
            nar["sleep"] = f"Sleep {word} {abs(mins)} minutes a night."
            heads.append((abs(sl["effect_size_d"]), f"Sleep {word} {abs(mins)} min"))
        else:
            cap["sleep"] = nar["sleep"] = "Sleep held steady."
        if sl[b].get("n") and sl[b]["n"] < 20:
            cap["sleep"] += f" {sl[b]['n']} nights recorded."
    hv = m.get("sleeping_hrv")
    if hv and hv[b]["mean"] is not None:
        state = ("up" if hv["delta"] > 0 else "down") if moved(hv) else "steady"
        cap["heart"] = f"Sleeping HRV {state} at {round(hv[b]['mean'])} ms."
        nar["heart"] = f"Your overnight H R V was {state}, at {round(hv[b]['mean'])}."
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
    nar["intro"] = f"{cur} versus {prev}. Here's your month."
    cap["outro"] = nar["outro"] = "Game saved."
    if acts:
        cap["actions"] = nar["actions"] = f"{len(acts[:3])} quests for next month."
    return {"headline": headline, "captions": cap, "narration": nar, "actions": acts[:3]}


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


def find_voice() -> Path | None:
    """A Piper voice (.onnx): $SHEALTH_VOICE, or the first one in <data>/voices/."""
    if os.environ.get("SHEALTH_VOICE"):
        return Path(os.environ["SHEALTH_VOICE"]).expanduser()
    found = sorted((an.HOME / "voices").glob("*.onnx"))
    return found[0] if found else None


def narrate(payload: dict, workdir: Path) -> Path | None:
    """Speak each scene's narration line with Piper, stretch scenes to fit, and build one WAV track.
    Sets payload["timings"] and payload["audio"] (an MP3 data URI the page plays). Returns the WAV."""
    lines = payload.get("narration") or {}
    voice = find_voice()
    if not lines or not voice:
        return None
    if not voice.exists():
        raise RuntimeError(f"voice {voice} not found")
    clips, timings = {}, {}
    for scene in payload["scenes"]:
        if lines.get(scene):
            wav = workdir / f"{scene}.wav"
            subprocess.run([sys.executable, "-m", "piper", "-m", str(voice), "-f", str(wav)],
                           input=lines[scene].encode(), check=True, capture_output=True)
            clips[scene] = wav
    rate = None
    frames: list[bytes] = []
    for scene in payload["scenes"]:
        audio, n = b"", 0
        if scene in clips:
            with wave.open(str(clips[scene])) as w:
                rate = rate or w.getframerate()
                if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (rate, 1, 2):
                    raise RuntimeError("narration clips must be mono 16-bit at one sample rate")
                audio, n = w.readframes(w.getnframes()), w.getnframes()
        lead = 0.3  # the dialogue box starts typing 0.25 s into a scene
        floor = MIN_DUR[scene] * max(1.0, 30 / sum(MIN_DUR[x] for x in payload["scenes"]))  # stay at 30 s or more
        dur = max(floor, (lead + n / (rate or 22050)) + 0.6) if n else floor
        timings[scene] = round(dur, 2)
        r = rate or 22050
        pad = int(dur * r) - int(lead * r) - n
        frames.append(b"\0\0" * int(lead * r) + audio + b"\0\0" * max(0, pad))
    track = workdir / "narration.wav"
    with wave.open(str(track), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate or 22050)
        w.writeframes(b"".join(frames))
    total = sum(timings.values())
    if total > MAX_DURATION_S:
        print(f"warning: narration makes the video {total:.1f}s; shorten the lines to stay under {MAX_DURATION_S}s", file=sys.stderr)
    mp3 = workdir / "narration.mp3"
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(track), "-c:a", "libmp3lame", "-b:a", "64k", str(mp3)], check=True)
    payload["timings"] = timings
    payload["audio"] = "data:audio/mpeg;base64," + base64.b64encode(mp3.read_bytes()).decode()
    return track


def render_mp4(html_path: Path, out: Path = MP4_OUT, fps: int = 30, audio: Path | None = None) -> Path:
    """Step a headless Chromium through the page's timeline and encode an H.264/AAC MP4 that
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


def render(payload: dict, html_out: Path = HTML_OUT, mp4_out: Path | None = MP4_OUT, fps: int = 30) -> dict:
    """Narrate (if a voice and lines are present), write the page, and optionally the MP4."""
    if not payload.get("actions"):  # no quests written: skip that scene rather than show a placeholder
        payload["scenes"] = [x for x in payload["scenes"] if x != "actions"]
    with tempfile.TemporaryDirectory() as tmp:
        track = narrate(payload, Path(tmp))
        out = {"html": render_html(payload, html_out), "narrated": track is not None,
               "duration_s": round(sum(payload.get("timings", {}).values()), 1) or payload["duration_s"]}
        if mp4_out:
            out["mp4"] = render_mp4(out["html"], mp4_out, fps, track)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Render the monthly highlights page and MP4")
    p.add_argument("--month", help="YYYY-MM (default: the latest complete month)")
    p.add_argument("--story", type=Path, help=f"JSON file with any of {', '.join(STORY_KEYS)}")
    p.add_argument("--payload", type=Path, help="a ready payload JSON (skips the database)")
    p.add_argument("--html", type=Path, default=HTML_OUT)
    p.add_argument("-o", "--out", type=Path, default=MP4_OUT)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--no-mp4", action="store_true", help="only write the animated HTML page")
    p.add_argument("--auto-story", action="store_true",
                   help="fill any missing headline, captions and narration from the numbers (no Claude needed)")
    args = p.parse_args(argv)
    story = json.loads(args.story.read_text()) if args.story else {}
    if args.payload:
        payload = {**json.loads(args.payload.read_text()), **{k: v for k, v in story.items() if k in STORY_KEYS}}
    else:
        payload = build_payload(args.month, story)
    if args.auto_story:
        auto = auto_story(payload)
        for k, v in auto.items():
            if isinstance(v, dict):
                payload[k] = {**v, **(payload.get(k) or {})}
            elif not payload.get(k):
                payload[k] = v
    for k, v in render(payload, args.html, None if args.no_mp4 else args.out, args.fps).items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()

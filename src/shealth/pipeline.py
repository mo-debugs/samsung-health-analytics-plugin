"""One command from a new export to a fresh dashboard.

    shealth-refresh                 # newest export in the inbox -> ingest -> dashboard.html
    shealth-refresh --watch         # keep running, refresh whenever a new export lands
    shealth-refresh --story auto --video   # unattended: template words, plus the highlights video

The inbox is found by `inbox.resolve()`: `$SHEALTH_INBOX`, the folder chosen at setup, a
`Samsung Health` folder in Google Drive / OneDrive / Dropbox / iCloud Drive, or `$SHEALTH_HOME/inbox`.
`~/Downloads` is checked too, for Samsung exports only.
An export is skipped when it was already ingested, so the watcher is safe to leave running.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import analytics as an
from . import dashboard
from . import inbox as ib
from . import story as st
from .ingest import ingest

STATE = "last_ingest.json"
STORY = "story.json"
PARTIAL = ib.PARTIAL
# story parts that stay true across refreshes; headline/subtitle describe one month and are dropped
CARRY_OVER = ("actions", "callouts", "travel_note", "trip_labels")
SKIP_DIRS = ib.SKIP_DIRS


def default_inbox() -> Path:
    return ib.resolve()[0]


def _fingerprint(p: Path) -> dict:
    files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
    stats = [f.stat() for f in files]
    return {"path": str(p.resolve()), "bytes": sum(s.st_size for s in stats),
            "mtime": max((s.st_mtime for s in stats), default=0), "files": len(files)}


def find_newest(src: Path, also: tuple[Path, ...] = (), downloads: bool = False) -> Path | None:
    """`src` itself if it is an export, else the newest export zip or folder inside it or in `also`
    (and, with `downloads`, the newest Samsung export in ~/Downloads)."""
    found = [ib.newest_in(src), *(ib.newest_in(a) for a in also if a != src)]
    if downloads:
        found.append(ib.newest_in_downloads(ib.downloads_dir()))
    return max((p for p in found if p is not None), key=lambda p: _fingerprint(p)["mtime"], default=None)


def _scan(src: Path) -> Path | None:
    """The default inbox also covers ~/Downloads and exports dropped straight into the data folder."""
    if src == default_inbox():
        return find_newest(src, also=(an.HOME,), downloads=True)
    return find_newest(src)


def _is_new(fp: dict) -> bool:
    """Not loaded yet, and not older than what was (say, an old export left in Downloads)."""
    last = _read_json(an.HOME / STATE)
    return not last or (last != fp and fp["mtime"] >= last.get("mtime", 0))


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def save_story(story: dict, home: Path | None = None) -> None:
    """Remember the story Claude wrote so an unattended refresh keeps the plan on the page."""
    home = home or an.HOME
    keep = {k: v for k, v in story.items() if k in dashboard.STORY_KEYS and v}
    if keep:
        home.mkdir(parents=True, exist_ok=True)
        (home / STORY).write_text(json.dumps({**keep, "written_at": datetime.now().isoformat(timespec="minutes")}, indent=2))


STORY_MODES = ("keep", "auto", "claude")


def write_story(mode: str, payload: dict) -> tuple[dict, str]:
    """keep: reuse the plan Claude last wrote (0 tokens). auto: template (0 tokens).
    claude: one small headless call on the brief, falling back to the template if it fails."""
    if mode == "keep":
        kept = {k: v for k, v in (_read_json(an.HOME / STORY) or {}).items() if k in CARRY_OVER}
        if kept:
            return kept, "kept the plan Claude wrote last time; ask Claude to rewrite it"
        mode = "auto"
    if mode == "claude":
        try:
            return st.claude_story(payload), "written by Claude from a 1 KB brief"
        except RuntimeError as e:
            return st.auto_story(payload), f"template ({e})"
    return st.auto_story(payload), "template (0 tokens)"


CADENCES = {"monthly": None, "weekly": 7}


def refresh(src: Path | None = None, force: bool = False, out: Path | None = None, story: str = "keep",
            video: bool = False, cadence: str = "monthly") -> dict:
    """Ingest the newest export under `src` (if it is new) and re-render the dashboard.

    cadence "weekly" compares the last 7 days with the 7 before and renders the short layout;
    "monthly" uses the saved periods (default: last 90 days vs the 90 before)."""
    if cadence not in CADENCES:
        raise ValueError(f"cadence must be one of {list(CADENCES)}")
    src = (src or default_inbox()).expanduser()
    export = _scan(src)
    if export is None:
        where = f"{src} or ~/Downloads" if src == default_inbox() else str(src)
        raise FileNotFoundError(f"no Samsung Health export (.zip or folder of com.samsung.*.csv) in {where}")
    state_path = an.HOME / STATE
    fp = _fingerprint(export)
    if not force and not _is_new(fp):
        return {"status": "unchanged", "export": str(export)}

    result = ingest(export, an.DB_PATH)
    state_path.write_text(json.dumps(fp))
    return {"status": "refreshed", "export": str(export), **result, **render_outputs(story, video, cadence, out)}


def render_outputs(story: str = "keep", video: bool = False, cadence: str = "monthly", out: Path | None = None) -> dict:
    """Dashboard + highlights (+ video) from the database as it is, without ingesting."""
    an.FORCE_WINDOW_DAYS = CADENCES[cadence]
    try:
        payload = dashboard.build_payload(cadence=cadence)
    finally:
        an.FORCE_WINDOW_DAYS = None
    text, how = write_story(story if cadence == "monthly" else ("auto" if story == "keep" else story), payload)
    payload.update({k: v for k, v in text.items() if k in dashboard.STORY_KEYS and v})
    path = dashboard.render(payload, out or (dashboard.OUT if cadence == "monthly" else an.HOME / "dashboard-weekly.html"))
    # highlights for the video and for Claude, without the full payload
    brief_path = an.HOME / ("brief.json" if cadence == "monthly" else "brief-weekly.json")
    brief_path.write_text(json.dumps({**st.brief(payload), "story": text}, indent=2))
    res = {"dashboard": str(path), "highlights": str(brief_path), "story": how}
    if cadence == "monthly":
        res["reports"] = render_period_reports()
    if video:
        from . import prefs
        if not prefs.load(an.HOME)["with_video"]:
            res["video"] = "skipped: the user chose report only"
        else:
            res["video"] = render_video(text) if cadence == "monthly" else "skipped: the video covers a full month or more"
    return res


def render_period_reports() -> dict:
    """One calendar report per period the user chose at setup (report-month.html, report-quarter.html, ...):
    the latest complete month, quarter, half year or year against the one before, template story, 0 tokens."""
    from . import prefs
    out = {}
    for kind in prefs.load(an.HOME)["video_every"]:
        try:
            payload = dashboard.build_payload(kind=kind)
        except ValueError as e:
            out[kind] = f"skipped: {e}"
            continue
        payload = {**st.auto_story(payload), **payload}
        out[kind] = str(dashboard.render(payload, an.HOME / f"report-{kind}.html"))
    return out


VIDEO_STATE = "videos.json"


def video_outputs(kind: str) -> tuple[Path, Path]:
    """Where each kind of video goes: the monthly one keeps highlights.html/.mp4."""
    stem = "highlights" if kind == "month" else f"highlights-{kind}"
    return an.HOME / f"{stem}.html", an.HOME / f"{stem}.mp4"


def render_video(text: dict) -> str | dict:
    """The highlights videos the user chose at setup (month by default; quarter, half year, year), each
    rendered once when a new complete period is in the data, via `shealth-video` if installed."""
    from . import prefs, video
    exe = Path(sys.executable).with_name("shealth-video")
    exe = str(exe) if exe.exists() else shutil.which("shealth-video")
    if not exe:
        return "skipped: install the video extra (uv sync --extra video) to get the highlights video"
    story_file = an.HOME / "video_story.json"
    # the dashboard's actions compare its own periods; the video writes its own period-vs-period quests
    story_file.write_text(json.dumps({k: text[k] for k in ("trip_labels",) if text.get(k)}))
    state_path = an.HOME / VIDEO_STATE
    try:
        state = json.loads(state_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        state = {}
    out = {}
    for kind in prefs.load(an.HOME)["video_every"]:
        try:
            key = video.default_period(kind)
        except ValueError as e:
            out[kind] = f"skipped: {e}"
            continue
        html, mp4 = video_outputs(kind)
        if state.get(kind) == key and mp4.exists():
            out[kind] = f"up to date ({key}): {mp4}"
            continue
        done = subprocess.run([exe, "--auto-story", "--story", str(story_file), "--period", key,
                               "--html", str(html), "-o", str(mp4)], capture_output=True, text=True,
                              env={**os.environ, "SHEALTH_HOOK_OFF": "1"})
        if done.returncode:
            out[kind] = f"failed: {(done.stderr or done.stdout).strip()[-300:]}"
            continue
        state[kind] = key
        out[kind] = str(mp4)
    state_path.write_text(json.dumps(state))
    return out["month"] if list(out) == ["month"] else out


def _wait_until_stable(p: Path, settle: float) -> None:
    """Sync clients write large zips over minutes; only ingest once size and mtime stop moving."""
    last = None
    while (now := _fingerprint(p)) != last:
        last = now
        time.sleep(settle)


def watch(src: Path, interval: float, settle: float, then: str | None, story: str = "keep", video: bool = False,
          cadence: str = "monthly") -> None:
    print(f"watching {src} every {interval:.0f}s (Ctrl+C to stop)", flush=True)
    while True:
        try:
            export = _scan(src)
            if export is not None and _is_new(_fingerprint(export)):
                _wait_until_stable(export, settle)
                _report(refresh(src, story=story, video=video, cadence=cadence), then)
        except (FileNotFoundError, ValueError, OSError) as e:
            print(f"{datetime.now():%H:%M} skipped: {e}", file=sys.stderr, flush=True)
        time.sleep(interval)


def _report(result: dict, then: str | None) -> None:
    print(json.dumps(result, indent=2), flush=True)
    if then and result["status"] == "refreshed":
        # e.g. publish the dashboard, render a video, or `claude -p "refresh my health dashboard"`
        subprocess.run(then, shell=True, check=False,
                       env={**os.environ, "SHEALTH_DASHBOARD": result["dashboard"], "SHEALTH_HIGHLIGHTS": result["highlights"]})


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Ingest the newest Samsung Health export and refresh the dashboard")
    p.add_argument("source", nargs="?", type=Path, help="export zip/folder, or a folder exports land in (default: the inbox from setup, plus ~/Downloads)")
    p.add_argument("--watch", action="store_true", help="keep running and refresh whenever a new export appears")
    p.add_argument("--interval", type=float, default=60, help="seconds between checks in --watch mode")
    p.add_argument("--settle", type=float, default=10, help="seconds a new export must stay unchanged before ingesting")
    p.add_argument("--force", action="store_true", help="ingest even if this export was already loaded")
    p.add_argument("--story", choices=STORY_MODES, default=os.environ.get("SHEALTH_STORY", "keep"),
                   help="dashboard words: keep the last plan Claude wrote, auto (template, 0 tokens), or claude (one small call)")
    p.add_argument("--cadence", choices=list(CADENCES), default=os.environ.get("SHEALTH_CADENCE", "monthly"),
                   help="monthly: saved periods and the full report; weekly: last 7 days vs the 7 before, short report")
    p.add_argument("--video", action="store_true", help="also render the monthly highlights video (needs the video extra)")
    p.add_argument("--then", help="shell command to run after each refresh ($SHEALTH_DASHBOARD and $SHEALTH_HIGHLIGHTS hold the output paths)")
    args = p.parse_args(argv)
    if args.source is None:
        src, provider = ib.resolve(create=True)  # first run: create the inbox to drop exports into
        print(f"inbox: {src} ({provider})", file=sys.stderr, flush=True)
    else:
        src = args.source.expanduser()
    try:
        if args.watch:
            watch(src, args.interval, args.settle, args.then, args.story, args.video, args.cadence)
        else:
            _report(refresh(src, args.force, story=args.story, video=args.video, cadence=args.cadence), args.then)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

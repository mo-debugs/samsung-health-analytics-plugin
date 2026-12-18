"""One command from a new export to a fresh dashboard.

    shealth-refresh                 # newest export in the inbox -> ingest -> dashboard.html
    shealth-refresh --watch         # keep running, refresh whenever a new export lands
    shealth-refresh --story auto --video   # unattended: template words, plus the highlights video

The inbox is any folder an export can land in: `$SHEALTH_HOME/inbox` by default, or a
Google Drive / Syncthing / Dropbox folder that mirrors the phone's `Download/Samsung Health`.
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
from . import story as st
from .ingest import ingest

STATE = "last_ingest.json"
STORY = "story.json"
# files a sync client is still writing
PARTIAL = (".tmp", ".part", ".partial", ".crdownload", ".download", ".!sync", ".syncthing")
# story parts that stay true across refreshes; headline/subtitle describe one month and are dropped
CARRY_OVER = ("actions", "callouts", "travel_note", "trip_labels")
# folders under $SHEALTH_HOME that are not exports: ingest's unzip target and the inbox itself
SKIP_DIRS = {"raw", "inbox"}


def default_inbox() -> Path:
    return Path(os.environ.get("SHEALTH_INBOX", an.HOME / "inbox")).expanduser()


def _is_export_dir(p: Path) -> bool:
    return p.is_dir() and any(p.rglob("com.samsung.*.csv"))


def _fingerprint(p: Path) -> dict:
    files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
    stats = [f.stat() for f in files]
    return {"path": str(p.resolve()), "bytes": sum(s.st_size for s in stats),
            "mtime": max((s.st_mtime for s in stats), default=0), "files": len(files)}


def find_newest(src: Path, also: tuple[Path, ...] = ()) -> Path | None:
    """`src` itself if it is an export, else the newest export zip or folder inside it or in `also`."""
    found = [p for p in (_newest_in(src), *(_newest_in(a) for a in also if a != src)) if p is not None]
    return max(found, key=lambda p: _fingerprint(p)["mtime"], default=None)


def _newest_in(src: Path) -> Path | None:
    if src.is_file():
        return src if src.suffix == ".zip" else None
    if not src.is_dir():
        return None
    if any(src.glob("com.samsung.*.csv")):
        return src
    candidates = [
        p for p in src.iterdir()
        if not p.name.startswith(".") and not p.name.endswith(PARTIAL) and p.name not in SKIP_DIRS
        and ((p.is_file() and p.suffix == ".zip") or _is_export_dir(p))
    ]
    return max(candidates, key=lambda p: _fingerprint(p)["mtime"], default=None)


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
    # an export dropped straight into the data folder counts too
    export = find_newest(src, also=(an.HOME,) if src == default_inbox() else ())
    if export is None:
        raise FileNotFoundError(f"no Samsung Health export (.zip or folder of com.samsung.*.csv) in {src}")
    state_path = an.HOME / STATE
    fp = _fingerprint(export)
    if not force and _read_json(state_path) == fp:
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
    if video:
        res["video"] = render_video(text) if cadence == "monthly" else "skipped: the video covers a full month"
    return res


def render_video(text: dict) -> str:
    """Monthly highlights video (latest full month vs the one before) via `shealth-video`, if installed."""
    exe = Path(sys.executable).with_name("shealth-video")
    exe = str(exe) if exe.exists() else shutil.which("shealth-video")
    if not exe:
        return "skipped: install the video extra (uv sync --extra video) to get a video each month"
    story_file = an.HOME / "video_story.json"
    # the dashboard's actions compare its own periods; the video writes month-vs-month quests itself
    story_file.write_text(json.dumps({k: text[k] for k in ("trip_labels",) if text.get(k)}))
    done = subprocess.run([exe, "--auto-story", "--story", str(story_file)], capture_output=True, text=True,
                          env={**os.environ, "SHEALTH_HOOK_OFF": "1"})
    if done.returncode:
        return f"failed: {(done.stderr or done.stdout).strip()[-300:]}"
    return str(an.HOME / "highlights.mp4")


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
            export = find_newest(src)
            if export is not None and _read_json(an.HOME / STATE) != _fingerprint(export):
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
    p.add_argument("source", nargs="?", type=Path, help="export zip/folder, or a folder exports land in (default: $SHEALTH_INBOX or $SHEALTH_HOME/inbox)")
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
    src = (args.source or default_inbox()).expanduser()
    if args.source is None:
        src.mkdir(parents=True, exist_ok=True)  # first run: create the inbox to drop exports into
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

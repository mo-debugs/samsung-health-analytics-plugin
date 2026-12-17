"""One command from a new export to a fresh dashboard.

    shealth-refresh                 # newest export in the inbox -> ingest -> dashboard.html
    shealth-refresh --watch         # keep running, refresh whenever a new export lands

The inbox is any folder an export can land in: `$SHEALTH_HOME/inbox` by default, or a
Google Drive / Syncthing / Dropbox folder that mirrors the phone's `Download/Samsung Health`.
An export is skipped when it was already ingested, so the watcher is safe to leave running.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import analytics as an
from . import dashboard
from .ingest import ingest

STATE = "last_ingest.json"
STORY = "story.json"
# files a sync client is still writing
PARTIAL = (".tmp", ".part", ".partial", ".crdownload", ".download", ".!sync", ".syncthing")
# story parts that stay true across refreshes; headline/subtitle describe one month and are dropped
CARRY_OVER = ("actions", "callouts", "travel_note", "trip_labels")


def default_inbox() -> Path:
    return Path(os.environ.get("SHEALTH_INBOX", an.HOME / "inbox")).expanduser()


def _is_export_dir(p: Path) -> bool:
    return p.is_dir() and any(p.rglob("com.samsung.*.csv"))


def _fingerprint(p: Path) -> dict:
    files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
    stats = [f.stat() for f in files]
    return {"path": str(p.resolve()), "bytes": sum(s.st_size for s in stats),
            "mtime": max((s.st_mtime for s in stats), default=0), "files": len(files)}


def find_newest(src: Path) -> Path | None:
    """`src` itself if it is an export, else the newest export zip or folder inside it."""
    if src.is_file():
        return src if src.suffix == ".zip" else None
    if not src.is_dir():
        return None
    if any(src.glob("com.samsung.*.csv")):
        return src
    candidates = [
        p for p in src.iterdir()
        if not p.name.startswith(".") and not p.name.endswith(PARTIAL)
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


def refresh(src: Path | None = None, force: bool = False, out: Path | None = None) -> dict:
    """Ingest the newest export under `src` (if it is new) and re-render the dashboard."""
    src = (src or default_inbox()).expanduser()
    export = find_newest(src)
    if export is None:
        raise FileNotFoundError(f"no Samsung Health export (.zip or folder of com.samsung.*.csv) in {src}")
    state_path = an.HOME / STATE
    fp = _fingerprint(export)
    if not force and _read_json(state_path) == fp:
        return {"status": "unchanged", "export": str(export)}

    result = ingest(export, an.DB_PATH)
    state_path.write_text(json.dumps(fp))

    story = {k: v for k, v in (_read_json(an.HOME / STORY) or {}).items() if k in CARRY_OVER}
    path = dashboard.render(dashboard.build_payload(story), out or dashboard.OUT)
    return {"status": "refreshed", "export": str(export), **result, "dashboard": str(path),
            "story": "carried over from the last run; ask Claude to rewrite it" if story else "none yet"}


def _wait_until_stable(p: Path, settle: float) -> None:
    """Sync clients write large zips over minutes; only ingest once size and mtime stop moving."""
    last = None
    while (now := _fingerprint(p)) != last:
        last = now
        time.sleep(settle)


def watch(src: Path, interval: float, settle: float, then: str | None) -> None:
    print(f"watching {src} every {interval:.0f}s (Ctrl+C to stop)", flush=True)
    while True:
        try:
            export = find_newest(src)
            if export is not None and _read_json(an.HOME / STATE) != _fingerprint(export):
                _wait_until_stable(export, settle)
                _report(refresh(src), then)
        except (FileNotFoundError, ValueError, OSError) as e:
            print(f"{datetime.now():%H:%M} skipped: {e}", file=sys.stderr, flush=True)
        time.sleep(interval)


def _report(result: dict, then: str | None) -> None:
    print(json.dumps(result, indent=2), flush=True)
    if then and result["status"] == "refreshed":
        # e.g. publish the dashboard, render a video, or `claude -p "refresh my health dashboard"`
        subprocess.run(then, shell=True, check=False, env={**os.environ, "SHEALTH_DASHBOARD": result["dashboard"]})


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Ingest the newest Samsung Health export and refresh the dashboard")
    p.add_argument("source", nargs="?", type=Path, help="export zip/folder, or a folder exports land in (default: $SHEALTH_INBOX or $SHEALTH_HOME/inbox)")
    p.add_argument("--watch", action="store_true", help="keep running and refresh whenever a new export appears")
    p.add_argument("--interval", type=float, default=60, help="seconds between checks in --watch mode")
    p.add_argument("--settle", type=float, default=10, help="seconds a new export must stay unchanged before ingesting")
    p.add_argument("--force", action="store_true", help="ingest even if this export was already loaded")
    p.add_argument("--then", help="shell command to run after each refresh ($SHEALTH_DASHBOARD holds the HTML path)")
    args = p.parse_args(argv)
    src = (args.source or default_inbox()).expanduser()
    if args.source is None:
        src.mkdir(parents=True, exist_ok=True)  # first run: create the inbox to drop exports into
    try:
        if args.watch:
            watch(src, args.interval, args.settle, args.then)
        else:
            _report(refresh(src, args.force), args.then)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

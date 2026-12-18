"""SessionStart hook: the plugin's monthly nudge. Standard library only, finishes in milliseconds.

- A new export finished syncing into the inbox: start `shealth-refresh` in the background
  (ingest, dashboard, highlights, video, then $SHEALTH_THEN) and tell Claude in one line.
- The data is 30+ days old: ask Claude to remind the user to export, at most once a week.
- Otherwise print nothing, so the hook adds no tokens to the session.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DAY = 86400
STALE_DAYS = 30
REMIND_EVERY_DAYS = 7
SETTLED_S = 120  # a sync client has stopped writing the export
PARTIAL = (".tmp", ".part", ".partial", ".crdownload", ".download", ".!sync", ".syncthing")


def newest_export(inbox: Path) -> tuple[Path, float] | None:
    best = None
    for p in inbox.iterdir() if inbox.is_dir() else []:
        if p.name.startswith(".") or p.name.endswith(PARTIAL) or not (p.suffix == ".zip" or p.is_dir()):
            continue
        m = p.stat().st_mtime if p.is_file() else max((f.stat().st_mtime for f in p.rglob("*")), default=0)
        if best is None or m > best[1]:
            best = (p, m)
    return best


def main() -> None:
    if os.environ.get("SHEALTH_HOOK_OFF"):
        return
    home = Path(os.environ.get("SHEALTH_HOME", Path.home() / ".samsung-health")).expanduser()
    inbox = Path(os.environ.get("SHEALTH_INBOX", home / "inbox")).expanduser()
    db, state = home / "health.duckdb", home / "last_ingest.json"
    if not db.exists():
        return  # not set up yet: the health-setup skill handles first use
    now = time.time()
    loaded_at = state.stat().st_mtime if state.exists() else db.stat().st_mtime

    found = newest_export(inbox)
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    uv = shutil.which("uv")
    if found and found[1] > loaded_at and now - found[1] > SETTLED_S and root and uv:
        cmd = [uv, "run", "--quiet", "--directory", root, "shealth-refresh", str(inbox),
               "--story", os.environ.get("SHEALTH_STORY", "auto"), "--video",
               "--cadence", os.environ.get("SHEALTH_CADENCE", "monthly")]
        if os.environ.get("SHEALTH_THEN"):
            cmd += ["--then", os.environ["SHEALTH_THEN"]]
        with open(home / "refresh.log", "a") as log:
            subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
                             env={**os.environ, "SHEALTH_HOOK_OFF": "1"})
        print(f"Samsung Health: a new export ({found[0].name}) is being loaded in the background; the dashboard "
              f"({home / 'dashboard.html'}), highlights ({home / 'brief.json'}) and video ({home / 'highlights.mp4'}) "
              "update within two minutes. "
              "Mention it in one line only if the user asks about health.")
        return

    age = int((now - loaded_at) // DAY)
    nudge = home / "reminded_at"
    if age >= STALE_DAYS and (not nudge.exists() or now - nudge.stat().st_mtime > REMIND_EVERY_DAYS * DAY):
        nudge.touch()
        print(f"Samsung Health data is {age} days old. Once, at a natural break, remind the user: Samsung Health > "
              f"Settings > Download personal data, then save or sync the export to {inbox}. "
              "The monthly report and video build themselves from there.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a reminder must never break a session
        print(f"samsung-health hook: {e}", file=sys.stderr)

"""The user's saved choices, asked once at setup and never again unless they ask to change them.

Standard library only: the SessionStart hook imports it. Stored in `$SHEALTH_HOME/preferences.json`.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

FILE = "preferences.json"
THEMES = ("retro", "space", "match", "news", "notes")
EVERY = ("month", "quarter", "half", "year")  # how often the highlights video is made, shortest first
DAYS = {"month": 30, "quarter": 91, "half": 182, "year": 365}
DEFAULTS = {"video_theme": "retro", "video_every": ["month"], "with_video": True}


def _home(home: Path | None = None) -> Path:
    return Path(home) if home else Path(os.environ.get("SHEALTH_HOME", Path.home() / ".samsung-health")).expanduser()


def load(home: Path | None = None) -> dict:
    """The saved choices over the defaults. `asked` is False until the user has answered once."""
    try:
        saved = json.loads((_home(home) / FILE).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}, "asked": bool(saved.get("saved_at"))}


def save(video_theme: str | None = None, video_every: list[str] | str | None = None, home: Path | None = None,
         with_video: bool | None = None) -> dict:
    cur = load(home)
    if video_theme is not None:
        if video_theme not in THEMES:
            raise ValueError(f"video_theme must be one of {', '.join(THEMES)}")
        cur["video_theme"] = video_theme
    if video_every is not None:
        every = [video_every] if isinstance(video_every, str) else list(video_every)
        bad = [k for k in every if k not in EVERY]
        if bad or not every:
            raise ValueError(f"video_every takes one or more of {', '.join(EVERY)}")
        cur["video_every"] = [k for k in EVERY if k in every]
    if with_video is not None:
        cur["with_video"] = bool(with_video)
    out = {k: cur[k] for k in DEFAULTS} | {"saved_at": datetime.now().isoformat(timespec="minutes")}
    home = _home(home)
    home.mkdir(parents=True, exist_ok=True)
    (home / FILE).write_text(json.dumps(out, indent=2))
    return {**out, "asked": True}


def last_goals(home: Path | None = None) -> str:
    """What the user was working on at the last refresh (headline and goals from brief.json), in one line,
    so an export reminder can say what the new data will show. Empty when there is none."""
    try:
        brief = json.loads((_home(home) / "brief.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return ""
    story = brief.get("story") or {}
    goals = [f"{a['title']}" + (f" ({a['target']})" if a.get("target") else "") for a in story.get("actions") or [] if a.get("title")]
    parts = [f"Last report: {story['headline']}" if story.get("headline") else "",
             f"Goals set then: {'; '.join(goals[:3])}" if goals else ""]
    return " ".join(p.rstrip(".") + "." for p in parts if p)


def remind_after_days(home: Path | None = None) -> int:
    """Remind the user to export only as often as they get a video: the shortest chosen period."""
    return DAYS[load(home)["video_every"][0]]

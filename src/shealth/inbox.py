"""Where Samsung Health exports land, found without asking the user for a path.

Standard library only: the SessionStart hook imports this with plain `python3`.

The inbox is, in order:
1. `$SHEALTH_INBOX`, if set;
2. the folder chosen at setup, saved in `$SHEALTH_HOME/inbox.json`;
3. a `Samsung Health` folder the user already made in a cloud drive on this computer (Google Drive,
   OneDrive, Dropbox, iCloud Drive);
4. `$SHEALTH_HOME/inbox`.

Nothing is created in a cloud drive until the user picks that drive at setup (`choose`).

`~/Downloads` is checked as well, for people who email or Quick Share the export to themselves.
There only Samsung exports are picked up: zips and folders named `samsunghealth_*`, or zips whose
files are Samsung Health CSVs.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime
import zipfile
from pathlib import Path

FOLDER_NAME = "Samsung Health"
CONFIG = "inbox.json"
# files a sync client is still writing
PARTIAL = (".tmp", ".part", ".partial", ".crdownload", ".download", ".!sync", ".syncthing")
# folders under $SHEALTH_HOME that are not exports: ingest's unzip target and the inbox itself
SKIP_DIRS = {"raw", "inbox"}
# in Downloads, only look at zips this recent: older ones were loaded already or are not wanted
DOWNLOADS_MAX_AGE_DAYS = 120
# an export older than this is "not fresh": ask the user before loading it
FRESH_DAYS = 14
_STAMP = re.compile(r"(20\d{2})(\d{2})(\d{2})\d{6}")


def export_date(p: Path) -> date:
    """When the export was made on the phone: the YYYYMMDDhhmmss stamp Samsung puts in the export's
    folder and CSV names, else the file's modified time."""
    names = [p.name]
    try:
        if p.is_file() and p.suffix == ".zip":
            with zipfile.ZipFile(p) as z:
                names += z.namelist()[:50]
        elif p.is_dir():
            names += [f.name for _, f in zip(range(50), p.rglob("com.samsung.*.csv"))]
    except (zipfile.BadZipFile, OSError):
        pass
    stamps = []
    for n in names:
        for m in _STAMP.finditer(n):
            try:
                stamps.append(date(int(m[1]), int(m[2]), int(m[3])))
            except ValueError:
                pass
    return max(stamps) if stamps else datetime.fromtimestamp(_mtime(p)).date()


def freshness(p: Path, today: date | None = None) -> dict:
    d = export_date(p)
    age = ((today or date.today()) - d).days
    return {"export": p.name, "exported_on": d.isoformat(), "age_days": age, "fresh": age <= FRESH_DAYS}


def home() -> Path:
    return Path(os.environ.get("SHEALTH_HOME", Path.home() / ".samsung-health")).expanduser()


def cloud_roots(user_home: Path | None = None) -> list[tuple[str, Path]]:
    """Cloud drive folders that exist on this computer, as (provider, folder), best guess first."""
    h = user_home or Path.home()
    cs = h / "Library" / "CloudStorage"  # macOS File Provider mounts
    found: list[tuple[str, Path]] = []

    def add(name: str, *paths: Path | None) -> None:
        for p in paths:
            if p is not None and p.is_dir() and all(p != q for _, q in found):
                found.append((name, p))

    def glob(pattern: str) -> list[Path]:
        return sorted(cs.glob(pattern)) if cs.is_dir() else []

    add("Google Drive", *(p / "My Drive" for p in glob("GoogleDrive-*")), h / "Google Drive" / "My Drive",
        h / "Google Drive", h / "My Drive",
        *(Path(f"{d}:/My Drive") for d in "GHIJKLMNOPQRSTUVWXYZ" if os.name == "nt"))
    add("OneDrive", *(Path(os.environ[k]) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if os.environ.get(k)),
        *glob("OneDrive-*"), h / "OneDrive")
    add("Dropbox", *glob("Dropbox*"), h / "Dropbox")
    add("iCloud Drive", h / "Library" / "Mobile Documents" / "com~apple~CloudDocs", h / "iCloudDrive")
    return found


def downloads_dir(user_home: Path | None = None) -> Path | None:
    if os.environ.get("SHEALTH_SCAN_DOWNLOADS", "1") in ("0", "false", "no"):
        return None
    d = (user_home or Path.home()) / "Downloads"
    return d if d.is_dir() else None


def _saved(h: Path) -> dict | None:
    try:
        return json.loads((h / CONFIG).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def resolve(create: bool = False, user_home: Path | None = None) -> tuple[Path, str]:
    """The inbox folder and where it lives ("SHEALTH_INBOX", "Google Drive", ..., or "local").

    Never picks a cloud drive on its own: without a saved choice it uses a `Samsung Health` folder the
    user already made in a cloud drive, else the local inbox. With `create`, makes that folder.
    The user picks a drive with `choose`, which is remembered."""
    if os.environ.get("SHEALTH_INBOX"):
        p = Path(os.environ["SHEALTH_INBOX"]).expanduser()
        if create:
            p.mkdir(parents=True, exist_ok=True)
        return p, "SHEALTH_INBOX"
    h = home()
    saved = _saved(h)
    if saved and Path(saved["path"]).is_dir():
        return Path(saved["path"]), saved.get("provider", "local")
    roots = cloud_roots(user_home)
    # an existing Samsung Health folder in any cloud drive wins: the user may have made it on the phone
    provider, path = next(((n, r / FOLDER_NAME) for n, r in roots if (r / FOLDER_NAME).is_dir()), ("local", h / "inbox"))
    if create:  # make the folder, but leave the choice to the user (setup_inbox asks)
        path.mkdir(parents=True, exist_ok=True)
    return path, provider


def _save(h: Path, path: Path, provider: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    h.mkdir(parents=True, exist_ok=True)
    (h / CONFIG).write_text(json.dumps({"path": str(path), "provider": provider}, indent=2))


DOWNLOADS_ONLY = "Downloads only"


def chosen(h: Path | None = None) -> bool:
    """Whether the user has picked where exports go (or set $SHEALTH_INBOX)."""
    return bool(os.environ.get("SHEALTH_INBOX") or _saved(h or home()))


def options(user_home: Path | None = None) -> list[str]:
    """What setup offers: the cloud drives synced on this computer, then Downloads only."""
    names = [n for n, _ in cloud_roots(user_home)]
    return list(dict.fromkeys(names)) + [DOWNLOADS_ONLY]


def choose(provider: str, user_home: Path | None = None) -> tuple[Path, str]:
    """Save the user's pick: a `Samsung Health` folder in that cloud drive's local folder (created now),
    or with "Downloads only" the local inbox (Downloads is always checked)."""
    h = home()
    if provider == DOWNLOADS_ONLY:
        _save(h, h / "inbox", "local")
        return h / "inbox", "local"
    roots = {}
    for n, r in cloud_roots(user_home):
        roots.setdefault(n, r)
    if provider not in roots:
        raise ValueError(f"{provider!r} is not synced on this computer; choose one of {', '.join(options(user_home))}")
    _save(h, roots[provider] / FOLDER_NAME, provider)
    return roots[provider] / FOLDER_NAME, provider


def share_hint(path: Path, provider: str) -> str:
    """The phone-side steps, in one sentence."""
    if provider in ("Google Drive", "OneDrive", "Dropbox", "iCloud Drive"):
        rel = path.name if path.name == FOLDER_NAME else str(path)
        return (f"Samsung Health > Settings > Download personal data, then Share the export to {provider} > {rel}. "
                "Email or Quick Share to this computer's Downloads works too.")
    return (f"Samsung Health > Settings > Download personal data, then get the export onto this computer: email or "
            f"Quick Share it to Downloads, or save it in {path}.")


# ---------------------------------------------------------------- finding exports

def _mtime(p: Path) -> float:
    if p.is_file():
        return p.stat().st_mtime
    return max((f.stat().st_mtime for f in p.rglob("*") if f.is_file()), default=0)


def _zip_is_export(p: Path) -> bool:
    try:
        with zipfile.ZipFile(p) as z:
            return any(Path(n).name.startswith("com.samsung.") and n.endswith(".csv") for n in z.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def _dir_is_export(p: Path) -> bool:
    return p.is_dir() and any(p.rglob("com.samsung.*.csv"))


def _skip(p: Path) -> bool:
    return p.name.startswith(".") or p.name.endswith(PARTIAL) or p.name in SKIP_DIRS


def newest_in(src: Path) -> Path | None:
    """`src` if it is an export, else the newest export zip or folder directly inside it."""
    if src.is_file():
        return src if src.suffix == ".zip" else None
    if not src.is_dir():
        return None
    if any(src.glob("com.samsung.*.csv")):
        return src
    found = [p for p in src.iterdir() if not _skip(p) and ((p.is_file() and p.suffix == ".zip") or _dir_is_export(p))]
    return max(found, key=_mtime, default=None)


def newest_in_downloads(d: Path | None, now: float | None = None) -> Path | None:
    """The newest Samsung export in Downloads, ignoring every other zip and folder there."""
    if d is None or not d.is_dir():
        return None
    cutoff = (now or time.time()) - DOWNLOADS_MAX_AGE_DAYS * 86400
    found = []
    for p in d.iterdir():
        if _skip(p):
            continue
        named = p.name.lower().startswith("samsunghealth")
        if p.is_file() and p.suffix == ".zip" and p.stat().st_mtime >= cutoff and (named or _zip_is_export(p)):
            found.append(p)
        elif p.is_dir() and named and _dir_is_export(p):
            found.append(p)
    return max(found, key=_mtime, default=None)


def newest_export(extra: tuple[Path, ...] = ()) -> tuple[Path, float] | None:
    """The newest export across the inbox, Downloads and `extra` folders, with its modified time."""
    inbox, _ = resolve()
    found = [p for p in (newest_in(inbox), newest_in_downloads(downloads_dir()), *(newest_in(e) for e in extra if e != inbox))
             if p is not None]
    if not found:
        return None
    best = max(found, key=_mtime)
    return best, _mtime(best)

"""The inbox is found without the user typing a path: cloud drive folder, then Downloads."""

import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from shealth import inbox as ib


def _zip(path: Path, member: str = "com.samsung.shealth.sleep.20250101.csv") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(member, "x")
    return path


def test_local_when_no_cloud_drive(_isolated_home):
    path, provider = ib.resolve()
    assert provider == "local" and path == _isolated_home / ".samsung-health" / "inbox"
    assert "Downloads" in ib.share_hint(path, provider)


def test_google_drive_folder_is_created_and_remembered(_isolated_home):
    drive = _isolated_home / "Library" / "CloudStorage" / "GoogleDrive-me@example.com" / "My Drive"
    drive.mkdir(parents=True)
    (_isolated_home / "Dropbox").mkdir()
    assert [n for n, _ in ib.cloud_roots()] == ["Google Drive", "Dropbox"]
    # no drive is picked for the user
    assert ib.resolve()[1] == "local" and not ib.chosen() and not (drive / "Samsung Health").exists()
    assert ib.options() == ["Google Drive", "Dropbox", "Downloads only"]

    path, provider = ib.choose("Google Drive")
    assert (provider, path) == ("Google Drive", drive / "Samsung Health") and path.is_dir()
    assert "Share the export to Google Drive > Samsung Health" in ib.share_hint(path, provider)
    saved = json.loads((_isolated_home / ".samsung-health" / "inbox.json").read_text())
    assert saved == {"path": str(path), "provider": "Google Drive"}

    # a folder the user already made on another drive would win on a fresh setup, but the saved choice stays
    (_isolated_home / "Dropbox" / "Samsung Health").mkdir()
    assert ib.resolve() == (path, "Google Drive")
    (_isolated_home / ".samsung-health" / "inbox.json").unlink()
    path.rmdir()
    assert ib.resolve()[1] == "Dropbox"


def test_env_override(_isolated_home, monkeypatch, tmp_path):
    monkeypatch.setenv("SHEALTH_INBOX", str(tmp_path / "mine"))
    assert ib.resolve(create=True) == (tmp_path / "mine", "SHEALTH_INBOX")


def test_downloads_only_samsung_exports(_isolated_home):
    dl = _isolated_home / "Downloads"
    _zip(dl / "holiday-photos.zip", "IMG_1.jpg")
    renamed = _zip(dl / "export (1).zip")  # name changed by the browser, contents are Samsung's
    old = _zip(dl / "samsunghealth_me_2024.zip")
    os.utime(old, (time.time() - 200 * 86400,) * 2)  # older than 120 days: ignored
    (dl / "samsunghealth_me_x.zip.crdownload").write_text("partial")
    assert ib.newest_in_downloads(ib.downloads_dir()) == renamed

    named = _zip(dl / "samsunghealth_me_20250401.zip")
    os.utime(named, (time.time() + 5,) * 2)
    assert ib.newest_export()[0] == named

    os.environ["SHEALTH_SCAN_DOWNLOADS"] = "0"
    try:
        assert ib.downloads_dir() is None and ib.newest_export() is None
    finally:
        del os.environ["SHEALTH_SCAN_DOWNLOADS"]


def test_hook_reminder_names_the_drive(_isolated_home):
    shome = _isolated_home / ".samsung-health"
    shome.mkdir()
    db = shome / "health.duckdb"
    db.write_text("")
    os.utime(db, (time.time() - 40 * 86400,) * 2)
    (_isolated_home / "OneDrive").mkdir()
    ib.choose("OneDrive")
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(root)}
    out = subprocess.run([sys.executable, str(root / "hooks" / "monthly_check.py")], env=env,
                         capture_output=True, text=True, check=True)
    assert "40 days old" in out.stdout and "OneDrive > Samsung Health" in out.stdout
    # reminded once a week, silent otherwise
    again = subprocess.run([sys.executable, str(root / "hooks" / "monthly_check.py")], env=env,
                           capture_output=True, text=True, check=True)
    assert again.stdout == ""


def test_setup_inbox_tool(_isolated_home):
    from shealth import server
    (_isolated_home / "OneDrive").mkdir()
    _zip(_isolated_home / "Downloads" / "samsunghealth_me_20250401.zip")
    first = server.setup_inbox()
    assert first["options"] == ["OneDrive", "Downloads only"] and not (_isolated_home / "OneDrive" / "Samsung Health").exists()
    res = server.setup_inbox(drive="OneDrive")
    assert res["provider"] == "OneDrive" and Path(res["inbox"]).is_dir()
    assert res["export_waiting"] == "samsunghealth_me_20250401.zip" and "OneDrive" in res["phone_steps"]

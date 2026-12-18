import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """Keep tests away from the real ~/Downloads, cloud drives and ~/.samsung-health."""
    fake = tmp_path_factory.mktemp("user-home")
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("SHEALTH_HOME", str(fake / ".samsung-health"))
    for k in ("SHEALTH_INBOX", "SHEALTH_SCAN_DOWNLOADS", "OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(k, raising=False)
    return fake

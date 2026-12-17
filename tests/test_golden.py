"""The Kotlin engine in android/core is tested against golden.json. Keep that file in step with
the Python engine: if this fails after an intended change, run scripts/make_golden.py."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import make_golden  # noqa: E402


def test_golden_is_current(tmp_path, monkeypatch):
    from shealth import analytics as an

    monkeypatch.setattr(an, "DB_PATH", an.DB_PATH)  # restored after the test
    monkeypatch.setattr(an, "PERIODS_PATH", an.PERIODS_PATH)
    export = tmp_path / "export"
    make_golden.write_export(export)
    fresh = json.loads(json.dumps(make_golden.golden(export, tmp_path), sort_keys=True))
    committed = json.loads((make_golden.OUT / "golden.json").read_text())
    assert fresh == committed, "golden.json is stale: run `uv run python scripts/make_golden.py`"

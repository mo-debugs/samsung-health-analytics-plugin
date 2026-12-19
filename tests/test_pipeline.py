"""End-to-end test on a tiny synthetic export: ingest -> analytics -> dashboard render."""

import json
from datetime import date, timedelta

import pytest

from shealth import analytics as an
from shealth import dashboard
from shealth.ingest import ingest

TS = "20250101000000"


def write_csv(d, key, header, rows):
    lines = [f"com.samsung.{key},7010053,1", ",".join(header)] + [",".join(map(str, r)) + "," for r in rows]
    (d / f"com.samsung.{key}.{TS}.csv").write_text("\n".join(lines) + "\n")


@pytest.fixture()
def export(tmp_path):
    d = tmp_path / "export"
    d.mkdir()
    hr, steps, sleep, vit = [], [], [], []
    # 20 days in A (UTC+01:00) with one trip day (UTC+05:30), then 20 days in B (UTC+03:00)
    days = [(date(2025, 1, 1) + timedelta(i), "UTC+0100", 5000) for i in range(20)]
    days += [(date(2025, 3, 1) + timedelta(i), "UTC+0300", 9000) for i in range(20)]
    days[5] = (days[5][0], "UTC+0530", 20000)
    for day, tz, n in days:
        hr.append([f"{day} 10:00:00.000", tz, 60])
        steps.append([f"{day} 00:00:00.000", -2, n, n * 0.75, n * 0.04])
        steps.append([f"{day} 00:00:00.000", 0, n // 2, 0, 0])  # per-device row must be ignored
        sleep.append([f"{day - timedelta(1)} 22:30:00.000", f"{day} 02:00:00.000", tz, 210, 70, 90])
        sleep.append([f"{day} 02:30:00.000", f"{day} 05:00:00.000", tz, 150, 0, 0])
        vit.append([f"{day} 00:00:00.000", 80, 55, 60])
    write_csv(d, "shealth.tracker.heart_rate", ["com.samsung.health.heart_rate.start_time", "com.samsung.health.heart_rate.time_offset", "com.samsung.health.heart_rate.heart_rate"], hr)
    write_csv(d, "shealth.step_daily_trend", ["day_time", "source_type", "count", "distance", "calorie"], steps)
    write_csv(d, "shealth.sleep", ["com.samsung.health.sleep.start_time", "com.samsung.health.sleep.end_time", "com.samsung.health.sleep.time_offset", "sleep_duration", "sleep_score", "efficiency"], sleep)
    write_csv(d, "shealth.vitality_score", ["day_time", "total_score", "shr_value", "shrv_value"], vit)
    # workouts: one 30-min run in A, two runs and a walk in B
    ex = [["2025-01-03 07:00:00.000", "UTC+0100", "1002", 1800000],
          ["2025-03-03 07:00:00.000", "UTC+0300", "1002", 1800000], ["2025-03-10 07:00:00.000", "UTC+0300", "1002", 1800000],
          ["2025-03-11 07:00:00.000", "UTC+0300", "1001", 1200000]]
    write_csv(d, "shealth.exercise", [f"com.samsung.health.exercise.{c}" for c in ("start_time", "time_offset", "exercise_type", "duration")], ex)
    periods = tmp_path / "periods.toml"
    periods.write_text(
        '[[period]]\nname = "A"\nstart = "2025-01-01"\nend = "2025-01-31"\ntz_offsets = ["+01:00"]\n\n'
        '[[period]]\nname = "B"\nstart = "2025-03-01"\nend = "2025-03-31"\ntz_offsets = ["+03:00"]\n'
    )
    return d, tmp_path / "health.duckdb", periods


def test_pipeline(export, monkeypatch, tmp_path):
    src, db, periods = export
    result = ingest(src, db)
    assert "health.sleep_stage" in result["missing_sources"]
    monkeypatch.setattr(an, "DB_PATH", db)
    monkeypatch.setattr(an, "PERIODS_PATH", periods)

    cmp = an.compare_periods(metrics=["steps", "sleep_h", "sleep_segments"])
    assert {d["period"]: d["travel_days"] for d in cmp["days"]} == {"A": 1, "B": 0}
    steps = next(m for m in cmp["metrics"] if m["metric"] == "steps")
    assert steps["A"]["mean"] == 5000  # merged total only, trip day excluded
    assert steps["delta_pct"] == 80.0
    seg = next(m for m in cmp["metrics"] if m["metric"] == "sleep_segments")
    assert seg["B"]["mean"] == 2  # two sessions merged into one night
    sleep_h = next(m for m in cmp["metrics"] if m["metric"] == "sleep_h")
    assert sleep_h["A"]["mean"] == 6.0

    timing = an.sleep_timing()
    assert timing["A"]["bedtime"] == "23:30"  # 22:30 UTC at +01:00
    assert timing["B"]["pct_split_nights"] == 100

    offsets = {r["utc_offset"] for r in an.detect_locations(min_days=1)}
    assert {"+01:00", "+03:00", "+05:30"} <= offsets

    with pytest.raises(ValueError):
        an.run_sql("delete from daily")

    t = an.trips(min_days=1)
    assert [x["utc_offset"] for x in t["trips"]] == ["+05:30"]  # found without any config
    assert t["away_days"] == 1

    # without a periods file: last 90 days vs the 90 before
    monkeypatch.setattr(an, "PERIODS_PATH", tmp_path / "missing.toml")
    assert [p["name"] for p in an.load_periods()] == ["Previous 90 days", "Last 90 days"]
    adhoc = an.compare_periods(a_range="2025-01-01..2025-01-20", b_range="2025-03-01..2025-03-20", metrics=["steps"])
    assert adhoc["metrics"][0]["delta_pct"] == 80.0
    monkeypatch.setattr(an, "PERIODS_PATH", periods)

    out = dashboard.render(dashboard.build_payload({"headline": "test", "unknown_key": "dropped"}), tmp_path / "d.html")
    html = out.read_text()
    assert "<title>A vs B</title>" in html
    payload = json.loads(html.split("const D = ", 1)[1].split(";\nconst NS", 1)[0])
    assert payload["headline"] == "test"
    assert "unknown_key" not in payload
    wo = payload["workouts"]
    assert wo["by_period"]["B"]["minutes_per_week"] == 21.0  # 60 min over the 20 days with data; the walk is left out
    assert [t["type"] for t in wo["types"]] == ["Running", "Walking"]
    # the user's own look: $SHEALTH_HOME/report.css lands after the THEME block
    monkeypatch.setattr(an, "HOME", tmp_path)
    (tmp_path / "report.css").write_text(":root { --bg: #fff; }")
    themed = dashboard.render(dashboard.build_payload(), tmp_path / "t.html").read_text()
    assert themed.index(":root { --bg: #fff; }") > themed.index("end of THEME block")

    # monthly highlights video: payload + animated page (the MP4 step needs a browser, so it is not run here)
    from shealth import video
    assert video.default_month() == "2025-02"  # data ends 2025-03-20, so March is not complete
    vp = video.build_payload("2025-03", {"headline": "h", "captions": {"steps": "s", "bogus": "x"}})
    assert (vp["month"]["label"], vp["prev"]["label"]) == ("March 2025", "February 2025")
    assert vp["captions"] == {"steps": "s"}
    assert vp["best_day"]["steps"] == 9000
    with pytest.raises(ValueError):
        video.build_payload("2024-06")
    page = video.render_html(vp, tmp_path / "v.html").read_text()
    assert "<title>March 2025 highlights</title>" in page
    assert json.loads(page.split("const D = ", 1)[1].split(";\nconst $", 1)[0])["headline"] == "h"
    auto = video.auto_story(vp)
    assert auto["captions"]["steps"].startswith("Steps")
    assert len(auto["actions"]) <= 3 and auto["headline"].startswith("March")
    assert vp["theme"] == "retro" and auto["captions"]["outro"] == "Game saved."
    news = video.build_payload("2025-03", theme="news")
    assert news["theme"] == "news" and video.auto_story(news)["captions"]["outro"] == "That's the news."
    with pytest.raises(ValueError):
        video.build_payload("2025-03", theme="disco")

    # quarters, half years and years: compared with the period just before, or any period of the same kind
    assert video.parse_period("2026-q3")[1:] == (date(2026, 7, 1), date(2026, 9, 30))
    assert video.parse_period("2026-H1")[0] == "half" and video.parse_period("2026")[2] == date(2026, 12, 31)
    for bad in ("2026-Q5", "2026-H3", "26-01", "2026/03"):
        with pytest.raises(ValueError):
            video.parse_period(bad)
    assert video.default_period("quarter") == "2024-Q4" and video.default_period("year") == "2024"
    q = video.build_payload("2025-Q1")
    assert (q["period_kind"], q["month"]["label"], q["prev"]["label"], q["month"]["next"]) == ("quarter", "Q1 2025", "Q4 2024", "Q2 2025")
    assert q["month"]["days_in_month"] == 90 and video.auto_story(q)["headline"].startswith("Q1 2025")
    yoy = video.build_payload("2025-03", vs="2024-03")
    assert (yoy["month"]["short"], yoy["prev"]["short"]) == ("Mar '25", "Mar '24")
    with pytest.raises(ValueError):
        video.build_payload("2025-Q1", vs="2024-12")

    # choices asked once at setup drive the defaults
    from shealth import prefs
    monkeypatch.setattr(an, "HOME", tmp_path)
    assert prefs.load(an.HOME)["asked"] is False
    prefs.save("notes", ["year", "quarter"], home=an.HOME)
    assert prefs.load(an.HOME) == {"video_theme": "notes", "video_every": ["quarter", "year"], "with_video": True, "asked": True}
    prefs.save(with_video=False, home=an.HOME)
    assert prefs.load(an.HOME)["with_video"] is False and prefs.load(an.HOME)["video_theme"] == "notes"
    prefs.save(with_video=True, home=an.HOME)
    assert prefs.last_goals(an.HOME) == ""
    (an.HOME / "brief.json").write_text(json.dumps({"story": {"headline": "Sleep dipped 32 minutes.",
        "actions": [{"title": "Guard your sleep", "target": "6h 30m a night"}, {"title": "Walk after dinner"}]}}))
    assert prefs.last_goals(an.HOME) == ("Last report: Sleep dipped 32 minutes. "
                                         "Goals set then: Guard your sleep (6h 30m a night); Walk after dinner.")
    assert video.default_theme() == "notes" and video.default_kind() == "quarter" and prefs.remind_after_days(an.HOME) == 91
    assert video.build_payload("2025-Q1")["theme"] == "notes"
    with pytest.raises(ValueError):
        prefs.save(video_every=["weekly"], home=an.HOME)

    # calendar reports use the same period keys, and leave the saved periods alone afterwards
    rep = dashboard.build_payload(period="2025-03", vs="2025-01")
    assert [p["name"] for p in rep["periods"]] == ["January 2025", "March 2025"]
    assert rep["report_period"] == {"kind": "month", "key": "2025-03", "vs": "2025-01"}
    assert [p["name"] for p in dashboard.build_payload()["periods"]] == ["A", "B"]

    # sound effects: deterministic, the right length, never louder than full scale
    import wave
    from shealth import sfx
    cues = {"theme": "match", "duration": 3, "cues": [[0, "scene", "intro"], [0.5, "pop", None], [1, "tick", None],
                                                      [1.02, "tick", None], [1.5, "type", None]]}
    a, b = sfx.synth(cues, tmp_path / "a.wav"), sfx.synth(cues, tmp_path / "b.wav")
    assert a.read_bytes() == b.read_bytes()
    with wave.open(str(a)) as w:
        assert w.getnframes() == 3 * sfx.SR and w.getnchannels() == 1
    for theme in sfx.THEMES:
        sfx.synth({**cues, "theme": theme}, tmp_path / f"{theme}.wav")
    assert set(sfx.THEMES) == set(video.THEMES)

def test_refresh_from_inbox(export, monkeypatch, tmp_path):
    from shealth import pipeline

    src, _, periods = export
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(an, "HOME", home)
    monkeypatch.setattr(an, "DB_PATH", home / "health.duckdb")
    monkeypatch.setattr(an, "PERIODS_PATH", periods)

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "half-synced.zip.tmp").write_text("partial")
    with pytest.raises(FileNotFoundError):
        pipeline.refresh(inbox)

    src.rename(inbox / "samsunghealth_me_20250401")
    pipeline.save_story({"headline": "old month", "actions": [{"title": "Walk more"}]}, home)
    out = tmp_path / "d.html"
    first = pipeline.refresh(inbox, out=out)
    assert first["status"] == "refreshed" and first["days"] != "0"
    payload = json.loads(out.read_text().split("const D = ", 1)[1].split(";\nconst NS", 1)[0])
    assert payload["actions"] == [{"title": "Walk more"}]  # plan carried over
    assert "headline" not in payload  # month-specific text is not

    assert pipeline.refresh(inbox, out=out)["status"] == "unchanged"

    # zero-token template story and the highlights brief for the video
    auto = pipeline.refresh(inbox, force=True, out=out, story="auto")
    assert auto["story"] == "template (0 tokens)"
    payload = json.loads(out.read_text().split("const D = ", 1)[1].split(";\nconst NS", 1)[0])
    assert payload["headline"].startswith("Workouts: ")  # the only metric that varies in the synthetic days
    brief = json.loads((home / "brief.json").read_text())
    assert brief["metrics"]["steps"]["delta_pct"] == 80.0 and len(json.dumps(brief)) < 4000

    monkeypatch.setattr(pipeline, "render_video", lambda text: f"rendered with {len(text['actions'])} actions")
    assert pipeline.refresh(inbox, force=True, out=out, video=True)["video"] == "rendered with 1 actions"

    weekly = pipeline.render_outputs(cadence="weekly")
    html = (home / "dashboard-weekly.html").read_text()
    assert '"cadence":"weekly"' in html and weekly["highlights"].endswith("brief-weekly.json")
    assert json.loads((home / "brief-weekly.json").read_text())["periods"] == ["Previous 7 days", "Last 7 days"]
    assert an.FORCE_WINDOW_DAYS is None  # weekly does not leak into later calls
    weeks = an.weekly_trends(["steps"])
    assert weeks[0]["week"] == "2025-W01" and weeks[1]["wow_pct"]["steps"] is not None

    # an export dropped straight into the data folder is found too; ingest's unzip folder is not
    (home / "raw").mkdir(exist_ok=True)
    (home / "raw" / "com.samsung.shealth.sleep.1.csv").write_text("x")
    assert pipeline.find_newest(inbox, also=(home,)).name == "samsunghealth_me_20250401"

    from shealth import server
    monkeypatch.setenv("SHEALTH_INBOX", str(inbox))
    checkin = server.refresh_from_inbox(cadence="weekly", video=False)
    assert checkin["status"] == "unchanged" and checkin["data_until"] == "2025-03-20"

    monkeypatch.setenv("PATH", "")  # no claude CLI: falls back to the template
    assert pipeline.refresh(inbox, force=True, out=out, story="claude")["story"].startswith("template (")
    assert pipeline.refresh(inbox, force=True, out=out)["status"] == "refreshed"


def test_auto_story():
    from shealth.story import auto_story

    def row(metric, label, a, b, d, verdict):
        return {"metric": metric, "label": label, "A": {"mean": a}, "B": {"mean": b}, "delta": b - a,
                "delta_pct": round((b - a) / a * 100, 1), "effect_size_d": d, "verdict": verdict}

    payload = {"compare": {"a": "A", "b": "B", "metrics": [
        row("steps", "Steps", 9000, 7200, -0.9, "large decline"),
        row("sleep_h", "Sleep", 6.5, 6.6, 0.1, "no real difference"),
        row("bedtime_h", "Bedtime", 24.5, 23.75, -0.6, "medium improvement"),
    ]}, "trips": {"trips": [], "away_days": 0}}
    s = auto_story(payload)
    assert s["headline"] == "Steps: 20% lower in B than A."
    assert [a["metric"] for a in s["actions"]] == ["steps", "bedtime_h"]  # no action on noise
    assert s["actions"][0]["target"] == "9,000" and s["actions"][1]["target"] == "23:45"


def test_export_freshness(tmp_path):
    import zipfile
    from shealth import inbox as ib
    z = tmp_path / "samsunghealth_me_20261023230600.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("samsunghealth_me_20261023230600/com.samsung.shealth.sleep.20261023230600.csv", "x")
    f = ib.freshness(z, today=date(2026, 12, 19))
    assert (f["exported_on"], f["age_days"], f["fresh"]) == ("2026-10-23", 57, False)
    assert ib.freshness(z, today=date(2026, 10, 30))["fresh"] is True
    plain = tmp_path / "SamsungH.zip"  # renamed: the CSV names inside still carry the date
    with zipfile.ZipFile(plain, "w") as f:
        f.writestr("com.samsung.shealth.sleep.20261023230600.csv", "x")
    assert ib.export_date(plain) == date(2026, 10, 23)


def test_inbox_choice(tmp_path, monkeypatch):
    from shealth import inbox as ib
    user = tmp_path / "user"
    (user / "Google Drive" / "My Drive").mkdir(parents=True)
    (user / "Library" / "Mobile Documents" / "com~apple~CloudDocs").mkdir(parents=True)
    monkeypatch.setenv("SHEALTH_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SHEALTH_INBOX", raising=False)
    # nothing is created in a cloud drive until the user picks one
    assert ib.resolve(user_home=user)[1] == "local" and not ib.chosen()
    assert not (user / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Samsung Health").exists()
    assert ib.options(user) == ["Google Drive", "iCloud Drive", "Downloads only"]
    path, provider = ib.choose("Google Drive", user)
    assert provider == "Google Drive" and path.is_dir() and ib.resolve(user_home=user) == (path, "Google Drive")
    assert ib.choose("Downloads only", user)[1] == "local"
    with pytest.raises(ValueError):
        ib.choose("OneDrive", user)

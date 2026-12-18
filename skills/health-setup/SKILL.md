---
name: health-setup
description: Load a Samsung Health export into the local database and choose what to compare. Use when the user shares or mentions a Samsung Health export (.zip or folder), says they downloaded new data, or wants to change the periods being compared.
---

# Health setup

## Get the export

If the user has no export yet, tell them how to get one:
Samsung Health app > profile > Settings (gear) > Download personal data > Download. The phone saves a folder (or zip) under `Download/Samsung Health/`; they copy it to this computer.

## Load it

If exports sync into the inbox (see README, Monthly autopilot), `refresh_from_inbox` loads the newest one, also from a zip dropped straight into the data folder, and rebuilds the report and video. Otherwise:


Call `ingest_export` with the path to the zip or the extracted folder (`~` is fine). It replaces the previous database, so a fresh export always gives the full history. The raw export stays local; only aggregates reach the conversation.

Report back in two or three lines: date range, days of data, and how many trips were detected.

## Choose periods

The default compares the last 90 days with the 90 days before. Ask the user if there is a better split: a move, a new job, a new training plan, a season. `detect_locations` shows timezone runs, which makes moves easy to spot.

Save the choice with `set_periods`, e.g. `[{"name": "Before", "start": "2025-01-01", "end": "2025-06-30"}, {"name": "After", "start": "2025-07-01"}]`. An empty `end` means today. Pass `[]` to return to the default.

### Weekly instead of monthly

If the user wants a weekly check-in, the weekly report compares the last 7 days with the 7 before and leaves out the month-by-month and trip sections. It does not change the saved periods: `refresh_from_inbox` with `cadence: "weekly"` builds it, and `weekly_trends` gives week-by-week numbers for questions. To get it on a schedule, follow "Setting up the schedule" in the `health-checkin` skill.

For a one-off question ("compare March with April") use `compare_periods` with `a_range` and `b_range` instead of saving periods.

## Then

Offer the dashboard (`health-dashboard` skill) or answer their question with the analysis tools.

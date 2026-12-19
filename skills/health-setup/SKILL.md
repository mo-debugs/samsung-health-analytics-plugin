---
name: health-setup
description: Load a Samsung Health export into the local database and choose what to compare. Use when the user shares or mentions a Samsung Health export (.zip or folder), says they downloaded new data, or wants to change the periods being compared.
---

# Health setup

## Get the export (one-time setup, no paths to type)

Call `setup_inbox`. The first time it returns `options`: the cloud drives synced on this computer (Google Drive, OneDrive, Dropbox, iCloud Drive) plus "Downloads only". Ask the user which one they use. Never pick for them. Then call `setup_inbox` with `drive` set to their answer: it makes a `Samsung Health` folder in that drive's local folder and remembers it. The plugin never signs in to the drive; the drive's own app syncs the folder. `~/Downloads` is always checked as well. To change it later, call `setup_inbox` with another `drive`.

Tell the user its `phone_steps` in one or two lines, for example: "On your phone: Samsung Health > profile > Settings > Download personal data. When it's done, tap Share and save it to Google Drive > Samsung Health. That's the only step, every month." Android phones have no iCloud Drive app, so if `provider` is iCloud Drive, suggest emailing or Quick Sharing the zip to this computer instead. If no cloud drive was found, Downloads is the easy path.

## Load it

If `export_waiting` is set, or once the user says they have exported, call `ingest_export` with no path. If the export is more than 14 days old (`export_freshness` in `setup_inbox`, or `ingest_export` returns `not loaded: old export`), tell the user the date it was made and how many days are missing, recommend a fresh export with the phone steps, and load it with `accept_old: true` only if they say the old data is fine. Otherwise: it loads the newest export from the inbox or Downloads. Only pass a path if the user names a specific file (`~` is fine). It replaces the previous database, so a fresh export always gives the full history. The raw export stays local; only aggregates reach the conversation.

Later exports load themselves: the plugin's start-of-session check and `refresh_from_inbox` pick up anything new in the same folder.

Report back in two or three lines: date range, days of data, and how many trips were detected.

## Ask once: video theme and how often

Call `preferences`. If `asked` is false, ask the user once, in one short message, two questions:

1. **How often do you want a highlights video?** Monthly (default), quarterly, every half year or yearly. More than one is fine (e.g. quarterly and yearly).
2. **Which look?** Retro (16-bit game, default), Mission Control (space), Matchday (stadium scoreboard), Newsroom (breaking news) or Field Notes (hand-drawn notebook). Sound effects, never music.

Save the answers with `preferences(video_every=[...], video_theme=...)`. If the user skips, save the defaults so the question is never repeated. The choice also sets how often the user is reminded to export (the shortest period they picked). After that, never ask again: use the saved choice everywhere, and change it only when the user asks.

## Choose periods

The default compares the last 90 days with the 90 days before. Ask the user if there is a better split: a move, a new job, a new training plan, a season. `detect_locations` shows timezone runs, which makes moves easy to spot.

Save the choice with `set_periods`, e.g. `[{"name": "Before", "start": "2025-01-01", "end": "2025-06-30"}, {"name": "After", "start": "2025-07-01"}]`. An empty `end` means today. Pass `[]` to return to the default.

### Weekly instead of monthly

If the user wants a weekly check-in, the weekly report compares the last 7 days with the 7 before and leaves out the month-by-month and trip sections. It does not change the saved periods: `refresh_from_inbox` with `cadence: "weekly"` builds it, and `weekly_trends` gives week-by-week numbers for questions. To get it on a schedule, follow "Setting up the schedule" in the `health-checkin` skill.

For a one-off question ("compare March with April") use `compare_periods` with `a_range` and `b_range` instead of saving periods.

## Then

Offer the dashboard (`health-dashboard` skill) or answer their question with the analysis tools.

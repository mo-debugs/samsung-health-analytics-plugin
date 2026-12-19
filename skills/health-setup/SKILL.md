---
name: health-setup
description: Load a Samsung Health export into the local database and choose what to compare. Use when the user shares or mentions a Samsung Health export (.zip or folder), says they downloaded new data, or wants to change the periods being compared.
---

# Health setup

## Keep it easy

This is the user's first impression, so setup should feel like three taps, not a form:

- Short, plain sentences. No file paths, tool names, database or JSON talk unless the user asks.
- Don't steer taste. Frequency, look and what to compare are the user's call: no "(Recommended)" on those, list them in a neutral order. Only the old-export question recommends something (a fresh export), because that's about correct numbers.
- At most two rounds of questions: where the export comes from, then (in one picker) report or report + video, how often, the video's look, and what to compare. Don't ask anything the data or a default already answers.
- Between steps, one line on what happened ("Loaded 18 months of data, 10 trips found."), then the next step. End with the report, not a summary of settings.

## How to ask

Every question in this skill has fixed choices. In Claude Code, ask with the `AskUserQuestion` tool so the user picks with the arrow keys instead of typing: up to 4 questions per call, 2 to 4 options each, a short `label` (1 to 5 words) and a one-line `description`. The user can always type something else under "Other". Ask related questions in one call. Where that tool isn't available, ask the same choices as a short numbered list.

## Get the export (one-time setup, no paths to type)

Call `setup_inbox`. The first time it returns `options`: the cloud drives synced on this computer (Google Drive, OneDrive, Dropbox, iCloud Drive) plus "Downloads only". Ask the user with `AskUserQuestion`: "Where will you send the export from your phone?", one option per entry in `options`, none marked "(Recommended)" (a cloud drive's description: "A Samsung Health folder in your <drive> folder, synced by its app"; "Downloads only": "Email or Quick Share the zip to this computer"). With more than 4, offer the first 3 drives and "Downloads only"; the rest are reachable under Other. Never pick for them. Then call `setup_inbox` with `drive` set to their answer: it makes a `Samsung Health` folder in that drive's local folder and remembers it. The plugin never signs in to the drive; the drive's own app syncs the folder. `~/Downloads` is always checked as well. To change it later, call `setup_inbox` with another `drive`.

Tell the user its `phone_steps` in one or two lines, for example: "On your phone: Samsung Health > profile > Settings > Download personal data. When it's done, tap Share and save it to Google Drive > Samsung Health. That's the only step, every month." Android phones have no iCloud Drive app, so if `provider` is iCloud Drive, suggest emailing or Quick Sharing the zip to this computer instead. If no cloud drive was found, Downloads is the easy path.

## Load it

If `export_waiting` is set, or once the user says they have exported, call `ingest_export` with no path. If the export is more than 14 days old (`export_freshness` in `setup_inbox`, or `ingest_export` returns `not loaded: old export`), tell the user the date it was made and how many days are missing, and ask with `AskUserQuestion`: "This export is from <date>, so the last <n> days are missing. What now?" with options "Export a fresh one (Recommended)" (description: the phone steps) and "Use this export anyway". Load it with `accept_old: true` only if they pick the second. If they export again, wait for them to say it's done, then call `ingest_export` with no path. Otherwise: it loads the newest export from the inbox or Downloads. Only pass a path if the user names a specific file (`~` is fine). It replaces the previous database, so a fresh export always gives the full history. The raw export stays local; only aggregates reach the conversation.

Later exports load themselves: the plugin's start-of-session check and `refresh_from_inbox` pick up anything new in the same folder.

Report back in one line: how much data (in months) and how many trips were found.

## Ask once: video theme and how often

Call `preferences`. If `asked` is false, ask once, in the same `AskUserQuestion` call as the periods question below (4 questions):

None of these four questions has a recommended answer: write the labels exactly as below, never add "(Recommended)" to any of them, and keep this order.

0. "What should each update give you?": "Report" (the comparison page) and "Report + 20-second video" (plus a short video you can share). Save as `with_video`.
1. "How often do you want a highlights video and report?" with `multiSelect: true`: "Monthly", "Quarterly", "Every 6 months", "Yearly". Map them to `month`, `quarter`, `half`, `year`.
2. "Which look for the video? (Field Notes, a hand-drawn notebook, is under Other; ignored if you chose report only)": "Retro" (16-bit handheld game), "Mission Control" (space), "Matchday" (stadium scoreboard), "Newsroom" (breaking news). All have sound effects, never music. Map to `retro`, `space`, `match`, `news`, and "Field Notes" typed under Other to `notes`.

Save the answers with `preferences(with_video=..., video_every=[...], video_theme=...)`. If the user skips, save the defaults (report + video, monthly, retro) so the question is never repeated. The choice also sets how often the user is reminded to export (the shortest period they picked). After that, never ask again: use the saved choice everywhere, and change it only when the user asks.

## Choose periods

The default compares the last 90 days with the 90 days before. Before asking, call `detect_locations`: timezone runs make moves easy to spot. Then ask (third question in the call above): "What should the main report compare?" with options such as "Keep <current split>" when periods are already saved, "Before vs after <move>" when `detect_locations` shows one (with the dates in the description), and "Last 90 days vs the 90 before". A new job, training plan or season can be typed under Other; ask for the dates in a follow-up only if they did.

Save the choice with `set_periods`, e.g. `[{"name": "Before", "start": "2025-01-01", "end": "2025-06-30"}, {"name": "After", "start": "2025-07-01"}]`. An empty `end` means today. Pass `[]` to return to the default.

### Weekly instead of monthly

If the user wants a weekly check-in, the weekly report compares the last 7 days with the 7 before and leaves out the month-by-month and trip sections. It does not change the saved periods: `refresh_from_inbox` with `cadence: "weekly"` builds it, and `weekly_trends` gives week-by-week numbers for questions. To get it on a schedule, follow "Setting up the schedule" in the `health-checkin` skill.

For a one-off question ("compare March with April") use `compare_periods` with `a_range` and `b_range` instead of saving periods.

## Then: the report and the video, without asking

Setup ends with both, so the user sees what they signed up for:

1. Build and publish the report (`health-dashboard` skill).
2. Only if `with_video` is true: right after, call `render_video` with no story: it uses the saved theme and period and writes the words from the numbers (0 tokens). It takes about a minute, so say "Making your video, about a minute" first. Publish the returned `html` as an artifact and give the MP4 path in one line ("Ready for WhatsApp: …").
3. Then offer to answer questions.

If the latest full period isn't in the data yet (`no data for …`), skip the video and say when it will come.

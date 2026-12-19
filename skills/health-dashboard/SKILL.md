---
name: health-dashboard
description: Build or refresh the Samsung Health dashboard (two periods side by side, month-by-month trends, 24h movement clock, detected trips, next-30-days plan) as a Claude artifact. Use when the user asks for their health dashboard, a monthly health review, or to refresh the dashboard after a new export.
---

# Health dashboard

The page design is fixed in `src/shealth/templates/dashboard.html`. Your job is the story: a headline, three actions and a few labels, all grounded in the user's numbers. Never redesign the page.

## Calendar reports (month, quarter, half year, year)

When the user asks for a monthly, quarterly, half-year or yearly report, or the period they chose at setup (`preferences`, `video_every`), don't change the saved periods: pass `kind` (the latest complete one), or `period` (`2026-09`, `2026-Q3`, `2026-H2`, `2026`) and optionally `vs` (`2025-Q3` for the same quarter last year) to `dashboard_payload` and `render_dashboard`. Write the story from that payload (skip `story_brief`, which follows the saved periods). It writes `report-<kind>.html`; publish it as its own artifact. The automatic refresh already writes these with a template story, at 0 tokens.

## Steps

1. Call `overview`. If there is no data, follow the `health-setup` skill first.
2. Call `story_brief` (about 1 KB). Call `dashboard_payload` only if you need something the brief lacks, such as `hourly` for clock callouts or trip dates for `trip_labels`.
3. Before writing, ask the user about anything you cannot know from data. In Claude Code use `AskUserQuestion` (pickable options, up to 4 questions in one call; e.g. for a trip, offer the likely places for its timezone and let them type another under Other). Typical questions:
   - A spike at an unusual hour in `hourly` (for example 04:00 or 22:00): what is it?
   - Trips in `trips.trips`: where were they? You only know the UTC offset.
   - Are the compared periods right? If not, call `set_periods`.
4. Write the story:
   - `headline`: one sentence in the user's voice, the single most important finding with its number. At most 16 words.
   - `subtitle`: one sentence of context (the two periods, home days only).
   - `actions`: exactly 3 items of `{title, detail, metric, target}`. Each one cites a number from the payload, says what to change in the next 30 days, and sets a measurable target the next refresh can check. `metric` is a key from the brief's `metrics`.
   - `callouts`: labels on the 24h clock, like `[{"hour": 6, "text": "Morning run"}]`. Only for causes the user confirmed.
   - `travel_note`: one or two sentences about their travel from `trips` (count, days away, travel effect).
   - `trip_labels`: `[{"start": "<trip start date>", "label": "<place>"}]`, only for places the user confirmed. Unlabelled trips show their UTC offset.
5. Call `render_dashboard` with the story. In Claude Code, publish the returned path with the Artifact tool; on later refreshes publish the same path again so the link stays the same. Where local files are not readable, pass `return_html=true` and create an HTML artifact from the returned `html`.
6. Reply with the link and the 3 biggest changes since last month (`last_month_vs_prior_3` in the brief).

## Changing the look

The report is e-ink on grid paper. If the user asks for another look (warmer, darker, plain paper, bigger text, their own colors), write CSS to `~/.samsung-health/report.css` (or `$SHEALTH_HOME/report.css`), usually a `:root { ... }` block that overrides variables from the THEME block at the top of `src/shealth/templates/dashboard.html` (`--bg`, `--surface`, `--ink`, `--p1`..`--p4`, `--good`, `--bad`, `--heat0`..`--heat5`, `--paper-line`, `--radius`, `--display`, `--body`, `--prose`). Every report rendered after that uses it. Then re-render and republish. Do not offer theme choices unprompted.

## Rules

- Every number you write comes from a tool result. If you need one that is not in the payload, use `run_sql`.
- Compare home days. Travel days are excluded on purpose.
- Wellness data, not medical advice: describe patterns and suggest habits; never diagnose or name conditions.
- Effect sizes below 0.2 mean "no real difference". Do not build an action on them.

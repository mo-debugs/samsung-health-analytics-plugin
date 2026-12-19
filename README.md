# Samsung Health Analytics MCP

<p align="center">
  <img src="docs/banner.png" alt="Pixel art of a person at a retro computer, with health data flowing from their smartwatch into a dashboard of charts" width="480">
</p>

Ask Claude about your Samsung Health data. Get the trends the Samsung Health app does not show you.

The Samsung Health app shows you today and this week. Your export holds months of data, but nothing in the app answers questions like these:

- How has my sleep changed month by month this year?
- Did my habits change after I moved, changed jobs or started training?
- When in the day do I actually move?
- What happens to my sleep and heart rate when I travel?

This repo loads your export into a local DuckDB database and gives Claude an MCP server to query it. Claude builds a one-page dashboard artifact first, then answers your questions.

## What you get

- **Month-by-month trends** for steps, active time, sleep, sleep score, deep sleep, sleep interruptions, sleeping heart rate and HRV.
- **Any two periods side by side** (before/after a move, a new job, a training block), with effect sizes, so small noise is not reported as change.
- **Trips detected automatically** from the timezone your phone reported. No location data needed. Each trip is compared with the 30 home days before it, and travel days are left out of the comparisons.
- **A 24-hour movement clock** showing when in the day you walk.
- **A dashboard artifact** with three actions for the next 30 days, written by Claude from your numbers.
- **A 20-second monthly video**: this month against last month in one of five themes (16-bit RPG, Mission Control, Matchday, Newsroom, Field Notes) with sound effects and no music, as an animated artifact and a vertical MP4 you can post on WhatsApp.

## How it works

```
Samsung Health app
  | Settings > Download personal data
  v
export.zip ---> data/ (gitignored, stays on your machine)
                  |
                  v
        +------ dev container ------+
        |  ingest -> health.duckdb  |
        |  MCP server (stdio)       |
        +---------------------------+
                  ^  docker exec (.mcp.json)
                  |
            Claude Code
              |  1. ingest_export
              |  2. health-dashboard skill -> artifact
              v  3. your questions
```

Only aggregates (averages, counts, comparisons) reach the conversation. The raw export never leaves your machine, and the server opens the database read-only for queries.

## Quick start

You need [Claude Code](https://claude.com/claude-code) (terminal or the desktop app's Code tab) and [uv](https://docs.astral.sh/uv/). Your data is stored in `~/.samsung-health/` on your computer.

1. Install the plugin. In Claude Code, run:
   ```
   /plugin install samsung-health-analytics --marketplace mo-debugs/samsung-health-analytics-plugin
   ```
   From a shell: `claude plugin install samsung-health-analytics --marketplace mo-debugs/samsung-health-analytics-plugin`.
2. Say: **"Set up my Samsung Health report."** Claude finds the cloud drive on your computer (Google Drive, OneDrive, Dropbox or iCloud Drive), makes a `Samsung Health` folder in it, and tells you the one step on your phone.
3. On your phone: Samsung Health > profile > Settings > **Download personal data**. When it finishes, tap **Share** and save it to that `Samsung Health` folder. Emailing or Quick Sharing it to your computer's Downloads works too.
4. Claude loads it, asks what you want to compare, and builds your dashboard. Then ask anything:
   - "Compare March with April."
   - "Which month did I sleep best, and what was different?"
   - "Show my unusual days for resting heart rate."
   - "How did my last trip affect my sleep?"

Next month, export and Share again. The report and video rebuild on their own: see [Monthly autopilot](#monthly-autopilot).

### With Docker (for development)

To work on the code, run everything in the dev container instead. You need [Docker](https://www.docker.com/).

```sh
git clone https://github.com/mo-debugs/samsung-health-analytics-plugin
cd samsung-health-analytics-plugin
claude
```

Say **"Set up the health MCP."** Claude builds the dev container (a few minutes the first time) and asks you to reconnect the server with `/mcp`. Then say **"My export is at ~/Downloads/<your export>.zip."** Claude copies it into `data/` and loads it.

## Monthly autopilot

Once a month you export from the phone. The plugin does the rest in the background: the month-over-month report, a short highlights video, and a highlights file. It spends no tokens unless you ask it to.

Samsung Health has no cloud API, so the export itself still starts on the phone: Samsung Health > Settings > **Download personal data**, then **Share** it to your cloud drive. That is the only manual step.

1. **The export reaches your computer on its own.** On first use, Claude calls `setup_inbox`. It finds the cloud drive already syncing on your computer and makes a `Samsung Health` folder in it, so you never type a path:

   | Cloud drive | Folder it uses |
   |---|---|
   | Google Drive | `My Drive/Samsung Health` (Drive for desktop on macOS or Windows) |
   | OneDrive | `OneDrive/Samsung Health` |
   | Dropbox | `Dropbox/Samsung Health` |
   | iCloud Drive | `iCloud Drive/Samsung Health` (Android has no iCloud Drive app: from a Samsung phone, email or Quick Share the export instead) |

   On the phone, after the export finishes, tap **Share** and pick that drive and folder. Emailing it or Quick Sharing it to your computer works too: `~/Downloads` is checked, for Samsung exports only (zips named `samsunghealth_*`, or zips holding Samsung Health files, from the last 120 days). An older export never replaces newer data.

   Without a cloud drive the inbox is `~/.samsung-health/inbox`. To pick another folder set `SHEALTH_INBOX`. Set `SHEALTH_SCAN_DOWNLOADS=0` to leave Downloads alone. The dev container uses `data/inbox/`, and a zip dropped straight into `~/.samsung-health/` or `data/` is picked up too.
2. **Get a nudge on schedule.** Plugins can't send phone notifications, so the reminder comes from Claude. Ask Claude: "Set up my monthly health check-in" (or weekly). It creates a local [Claude Desktop scheduled task](https://code.claude.com/docs/en/desktop-scheduled-tasks) that runs the `health-checkin` skill: one `refresh_from_inbox` call, then a five-line summary, or a reminder to export if your data is old.
3. **Or just open Claude Code.** At session start, the plugin's hook checks the inbox and Downloads:
   - **A new export has finished syncing:** it starts `shealth-refresh --story auto --video` in the background and tells Claude in one line.
   - **Your data is more than 30 days old:** Claude reminds you to export, with the Share steps for your drive, at most once a week.
   - **Otherwise:** it prints nothing, so it adds no tokens to your session.

Each refresh writes these files to `~/.samsung-health/`:

| File | What it is |
|---|---|
| `dashboard.html` | The report: latest periods side by side, month-by-month trends, trips, three actions |
| `brief.json` | The highlights: every metric for both periods with % change and effect size, last month vs the 3 before, trips, and the story text |
| `highlights.mp4` | A 20-second video of the latest full month against the month before (Playwright and ffmpeg come with the plugin; Chromium downloads itself on the first video) |
| `report-quarter.html` (and `-month`, `-half`, `-year`) | The same report for each period you chose at setup: the latest full quarter against the one before, and so on |
| `highlights-quarter.mp4` (and `-half`, `-year`) | The video for each longer period you chose, made once the period is complete |

### Keeping it cheap

All numbers are computed locally in Python. Words are the only thing a model could write, and you choose how:

| `--story` | Who writes the headline and actions | Tokens |
|---|---|---|
| `auto` (hook default) | A template built from the biggest changes | 0 |
| `keep` | The plan Claude last wrote in a conversation; the headline is dropped because it described an earlier month | 0 |
| `claude` | One headless `claude -p` call on Haiku that sees only `brief.json` (about 1 KB), with no tools, MCP servers or skills loaded. Falls back to `auto` if it fails | a few thousand |

Set `SHEALTH_STORY=claude` to make the hook use it. In a conversation, Claude reads `story_brief` (about 1 KB) instead of the full `dashboard_payload`.

### Run it yourself

```sh
uv run shealth-refresh                           # newest export in the inbox -> report + highlights
uv run shealth-refresh --story auto --video      # what the hook runs
uv run shealth-refresh --watch                   # keep running; refresh whenever an export finishes syncing
scripts/refresh.sh [same options]                # the same, inside the dev container
```

### Weekly check-in

`--cadence weekly` (or `cadence: "weekly"` in `refresh_from_inbox`) compares the last 7 days with the 7 before in a shorter report, `dashboard-weekly.html`, without the month-by-month and trip sections, and writes `brief-weekly.json`. It leaves your saved periods alone. The video stays monthly. `weekly_trends` gives week-by-week averages with week-over-week change.

An export that was already loaded is skipped, and a file that is still syncing is left alone until it stops changing. `--then "<command>"` runs a command after each refresh with `$SHEALTH_DASHBOARD` and `$SHEALTH_HIGHLIGHTS` set to the output paths.

## MCP tools

| Tool | What it does |
|---|---|
| `setup_inbox` | Find the cloud drive, make its `Samsung Health` folder, return the phone steps |
| `ingest_export` | Load an export zip or folder (replaces the previous load); with no path, the newest one in the inbox or Downloads |
| `set_periods` | Save the two periods to compare |
| `overview` | Date range and data coverage per metric |
| `monthly_trends`, `weekly_trends` | Monthly or weekly averages with month-over-month or week-over-week change |
| `refresh_from_inbox` | The scheduled check-in: load the newest export, rebuild report and video, return the 3 biggest changes |
| `compare_periods` | Two periods side by side, saved or ad hoc date ranges |
| `trips` | Trips from timezone changes, and the travel effect |
| `hourly_profile`, `weekday_profile` | When you move, by hour and weekday |
| `sleep_timing` | Bedtime, wake time, split nights, consistency |
| `rolling_baseline` | Days that were unusual for you (z-score vs your last 28 days) |
| `detect_locations` | Timeline of timezone runs, to spot moves |
| `workouts` | Exercise sessions by month and type |
| `schema`, `run_sql` | Read-only SQL for anything else |
| `story_brief` | About 1 KB of highlights: enough to write the story on few tokens |
| `dashboard_payload`, `render_dashboard` | Data for the report, and the rendered HTML |
| `video_payload`, `render_video` | Data for the monthly highlights video, and the rendered page + MP4 |

## Monthly highlights video

Say **"Make my monthly video."** Claude compares the latest complete month with the month before and writes the dialogue and three goals. At setup Claude asks once how often you want a video (monthly, quarterly, every half year, yearly, or several) and which theme, saves it in `~/.samsung-health/preferences.json`, and doesn't ask again. The autopilot then renders each chosen video once its period is complete (`highlights.mp4` for months, `highlights-quarter.mp4` and so on), and export reminders follow the same rhythm. On request, quarters, half years and years work the same way: "quarterly video" (Q3 vs Q2), "first half vs second half" (H2 vs H1), "yearly video" (2026 vs 2025), or "Q3 against Q3 last year". Pick a theme, or say "in the newsroom theme":

| Theme | Look | Sound effects (never music) |
|---|---|---|
| `retro` (default) | 16-bit handheld RPG: pixel icons, day and night landscape, quests | wind, blips, menu clicks |
| `space` | Mission Control: starfield, orbiting satellite, telemetry panels | engine rumble, radio static, beeps |
| `match` | Matchday: floodlit pitch, LED scoreboard | crowd, referee whistle, scoreboard clacks |
| `news` | Newsroom: breaking-news plates, globe, red ticker | whooshes, impacts, teletype |
| `notes` | Field Notes: hand-drawn notebook, tape and coffee ring | page flips, pencil scratches, desk clock |

You get:

- `data/highlights.html`: the video as a page that plays in the browser, published as an artifact.
- `data/highlights.mp4`: about 20 seconds, 1080x1920, H.264 with AAC sound effects (no voice, no music), ready to post on WhatsApp.

The design is one HTML file (`src/shealth/templates/highlights.html`) whose `seek(t)` function draws any moment of the video. The MP4 is made by stepping a headless Chromium through every frame and piping the screenshots to ffmpeg. The sound effects are synthesized on your machine (`src/shealth/sfx.py`, standard library only) from the moments the page records: scene changes, panels landing, counters ticking, letters typing. Each cue kind keeps one pitch, so nothing forms a tune. All of it runs on your machine and takes about a minute. The plugin installs Playwright and ffmpeg with its other dependencies, and the first video downloads Playwright's Chromium once. From a checkout:

```sh
uv sync --extra video
uv run shealth-video --story story.json --theme space   # --no-mp4: page only; --no-sound
uv run shealth-video --auto-story --kind quarter           # latest full quarter vs the one before
uv run shealth-video --auto-story --period 2026-H2         # also 2026-Q3, 2026, and --vs 2025-Q3
```

With [Monthly autopilot](#monthly-autopilot), `shealth-refresh --video` renders it after each refresh with `--auto-story`: the dialogue and three month-over-month quests come from the numbers, no Claude session needed. Set `SHEALTH_VIDEO_THEME` (for example `news`) to change its theme.

## Notes and limits

- **Steps** use Samsung's merged daily total (phone and watch combined), so they are not double counted.
- **Travel detection:** a day counts as away when its timezone covers less than 35% of the surrounding 90 days. Daylight saving and permanent moves are handled. A trip longer than about a month starts to look like a move, so its first days may be counted as home.
- **Timezone is not location.** Two countries in the same timezone look the same. Claude asks you to name your trips.
- Samsung changes its export format between app versions. The ingester reads columns by name and skips files it cannot find. If something breaks, open an issue with the file name (never your data).
- This is wellness data, not medical advice.

## What the plugin runs and sends

Everything runs on your computer. Nothing is uploaded by the plugin.

- **MCP server** (`uv run --frozen shealth-mcp`): reads your export and keeps a DuckDB database in `~/.samsung-health/`. Claude sees only aggregates (averages, counts, comparisons), never raw rows.
- **Start-of-session hook** (`hooks/monthly_check.py`, Python standard library): looks in the inbox folder and `~/Downloads` for a new Samsung export. If one arrived, it starts `shealth-refresh` in the background; if your data is 30+ days old, it adds a one-line reminder (at most once a week). Otherwise it prints nothing.
- **Inbox setup** (`setup_inbox`): creates a `Samsung Health` folder in your cloud drive's local folder and saves its path in `~/.samsung-health/inbox.json`. Your cloud drive app syncs it as usual; the plugin never talks to the cloud service.
- **Story text**: by default a template, with no model call. With `--story claude` (opt-in), one `claude -p` call sends the 1 KB `brief.json` (metric averages and % changes, no raw data) to Claude.
- **Video**: the plugin installs Playwright and a bundled ffmpeg from PyPI; the first video downloads Playwright's Chromium from the Playwright CDN. Nothing is uploaded.
- **Installing** the Python dependencies with uv downloads them from PyPI at the versions pinned in `uv.lock`.

Samsung and Samsung Health are trademarks of Samsung Electronics. This project is independent and not affiliated with or endorsed by Samsung.

## Security

Changes reach `main` only through a pull request approved by the maintainer (see [SECURITY.md](SECURITY.md) and `.github/CODEOWNERS`). Report vulnerabilities privately under **Security > Report a vulnerability**, never in a public issue, and never attach your health data.

## Development

```sh
uv sync
uv run pytest                                     # pipeline test on a synthetic export
uv run shealth-ingest path/to/export.zip          # CLI ingest
uv run shealth-dashboard --story story.json       # render the dashboard without Claude
uv run shealth-refresh --story auto                # ingest the newest inbox export and render, 0 tokens
uv run shealth-video --story story.json           # render the monthly video without Claude
```

## Credits

Created by [Mohammed Sarfarazuddin](https://www.linkedin.com/in/mohammedsarfarazuddin). If you use or build on this work, please credit it with a link back to this repository.

Feel free to connect on [LinkedIn](https://www.linkedin.com/in/mohammedsarfarazuddin). Based in Riyadh? Feel free to reach out! I am on my quest to explore the best coffee place in Riyadh :)

## License

[MIT](LICENSE)

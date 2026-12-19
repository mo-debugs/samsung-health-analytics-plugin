# Reference

The details behind the [README](../README.md): the autopilot, every MCP tool, the video, limits, and exactly what runs on your computer.

## Monthly autopilot

Once a month you export from the phone. The plugin does the rest in the background: the month-over-month report, a short highlights video, and a highlights file. It spends no tokens unless you ask it to.

Samsung Health has no cloud API, so the export itself still starts on the phone: Samsung Health > Settings > **Download personal data**, then **Share** it to your cloud drive. That is the only manual step.

1. **The export reaches your computer on its own.** On first use, Claude asks which of the cloud drives syncing on your computer you use (or Downloads only) and makes a `Samsung Health` folder in the one you pick, so you never type a path. The plugin only reads that local synced folder; it never signs in to the drive:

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
   - **Your data is older than your chosen video period (30 days for monthly):** Claude reminds you to export, with the Share steps for your drive, at most once a week.
   - **Otherwise:** it prints nothing, so it adds no tokens to your session.

Each refresh writes these files to `~/.samsung-health/`:

| File | What it is |
|---|---|
| `dashboard.html` | The report: latest periods side by side, month-by-month trends, workouts per week by type, trips, three actions |
| `brief.json` | The highlights: every metric for both periods with % change and effect size, last month vs the 3 before, trips, and the story text |
| `highlights.mp4` | A 20-second video of the latest full month against the month before (Playwright and ffmpeg come with the plugin; Chromium downloads itself on the first video) |
| `report-quarter.html` (and `-month`, `-half`, `-year`) | The same report for each period you chose at setup: the latest full quarter against the one before, and so on |
| `highlights-quarter.mp4` (and `-half`, `-year`) | The video for each longer period you chose, made once the period is complete |

**Your own look.** The report is drawn as e-ink on grid paper. To change it, put CSS in `~/.samsung-health/report.css`, for example `:root { --bg: #fff; --paper-line: transparent; --p1: #345; }`. It is added after the theme block at the top of `src/shealth/templates/dashboard.html`, which lists every color and font, so it wins and survives plugin updates. Or ask Claude to change it for you.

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
| `setup_inbox` | List the cloud drives on this computer; with `drive`, make the `Samsung Health` folder in the one the user picked and return the phone steps |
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
- **Start-of-session hook** (`hooks/monthly_check.py`, Python standard library): looks in the inbox folder and `~/Downloads` for a new Samsung export. If one arrived, it starts `shealth-refresh` in the background; if your data is older than your chosen period, it adds a one-line reminder (at most once a week). Otherwise it prints nothing.
- **Inbox setup** (`setup_inbox`): creates a `Samsung Health` folder in the local folder of the cloud drive you pick (nothing until you pick) and saves its path in `~/.samsung-health/inbox.json`. Your cloud drive app syncs it as usual; the plugin never talks to the cloud service.
- **Story text**: by default a template, with no model call. With `--story claude` (opt-in), one `claude -p` call sends the 1 KB `brief.json` (metric averages and % changes, no raw data) to Claude.
- **Video**: the plugin installs Playwright and a bundled ffmpeg from PyPI; the first video downloads Playwright's Chromium from the Playwright CDN. Nothing is uploaded.
- **Installing** the Python dependencies with uv downloads them from PyPI at the versions pinned in `uv.lock`.

## Development

To work on the code in the dev container (needs [Docker](https://www.docker.com/)): clone the repo, run `claude` in it and say **"Set up the health MCP."** Claude builds the container and asks you to reconnect the server with `/mcp`.

```sh
uv sync
uv run pytest                                     # pipeline test on a synthetic export
uv run shealth-ingest path/to/export.zip          # CLI ingest
uv run shealth-dashboard --story story.json       # render the dashboard without Claude
uv run shealth-refresh --story auto                # ingest the newest inbox export and render, 0 tokens
uv run shealth-video --story story.json           # render the monthly video without Claude
```

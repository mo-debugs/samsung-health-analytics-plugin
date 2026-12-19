# Samsung Health Analytics MCP

A local MCP server that turns a Samsung Health export into trends, period comparisons, trip detection and a dashboard artifact. The server runs inside this repo's dev container; `.mcp.json` reaches it with `docker exec` (see `scripts/mcp-docker.sh`).

## When a user opens this repo, follow this flow

1. **Start the server.** Check `docker info` works. Then run `npx -y @devcontainers/cli up --workspace-folder .` (first build takes a few minutes). When it finishes, ask the user to run `/mcp` and reconnect `samsung-health`, because the server could not start before the container existed.
2. **Get the data.** Ask where their Samsung Health export is (zip or folder). If they have none, the `health-setup` skill explains how to download it. Copy it into `data/` with `cp`, then call `ingest_export` with the file or folder name only (for example `export.zip`). The container sees only this repo, so a host path will not work.
3. **Choose what to compare** (see the `health-setup` skill). The default is the last 90 days vs the 90 days before.
4. **Build the report before answering questions.** Run the `health-dashboard` skill, then publish `data/dashboard.html` (the `repo_relative_path` from `render_dashboard`) as an artifact. Reuse the same file path on later refreshes so the link stays the same.
5. **Highlights video (automatic after the first report, then on request).** Right after the first report, call `render_video` with no story (0 tokens); later, run the `health-video` skill: a 20-second highlights video of the latest complete month vs the month before (or quarter, half year, year), in one of five themes (retro default, space, match, news, notes) with sound effects and never music, published as an artifact plus `data/highlights.mp4`.
6. **Answer questions** with the MCP tools. Every number comes from a tool result.

## Rules

- `data/` holds personal health data. Never commit it, never paste raw CSV rows into the conversation, never read the export files directly: use the MCP tools.
- Wellness patterns only. Do not diagnose.

## Development

- `uv run pytest` runs the pipeline test on a synthetic export.
- `src/shealth/inbox.py` (stdlib only, the hook imports it): where exports land. `$SHEALTH_INBOX`, the folder saved by `setup_inbox`, a `Samsung Health` folder in Google Drive / OneDrive / Dropbox / iCloud Drive, or `$SHEALTH_HOME/inbox`; plus Samsung exports in `~/Downloads`.
- `src/shealth/pipeline.py` (`shealth-refresh`, `scripts/refresh.sh`): newest export in `data/inbox` -> ingest -> dashboard + `brief.json` (+ video with `--video`), once or `--watch`. `story.py`: template story (0 tokens) or one small `claude -p` call on the brief.
- `refresh_from_inbox` + the `health-checkin` skill: the scheduled (Claude Desktop) monthly or weekly check-in, one tool call. `--cadence weekly` / `weekly_trends`: last 7 days vs the 7 before, short report.
- `hooks/`: the plugin's SessionStart hook. Silent unless a new export synced (starts a background refresh) or the data is older than the user's video period (30 days for monthly; one reminder a week).
- `src/shealth/prefs.py` (stdlib only): the video theme and frequency (month, quarter, half, year) asked once at setup (`preferences` tool, `health-setup` skill), saved in `$SHEALTH_HOME/preferences.json`. Never ask again unless the user brings it up.
- `src/shealth/ingest.py`: export to DuckDB. `analytics.py`: queries. `server.py`: MCP tools. `dashboard.py` + `templates/dashboard.html`: the report. `video.py` + `templates/highlights.html`: the monthly video (`seek(t)` draws any frame; Playwright + ffmpeg export the MP4). `sfx.py`: the themes' sound effects, synthesized from the page's `collectCues` (stdlib, no music).
- The plugin manifest is `.claude-plugin/plugin.json`; skills live in `skills/` (`.claude/skills` links there).

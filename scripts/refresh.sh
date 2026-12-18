#!/bin/sh
# Ingest the newest export in data/inbox and refresh data/dashboard.html, inside the dev container.
#   scripts/refresh.sh            # once
#   scripts/refresh.sh --watch    # keep running; refresh when a new export lands
# Point Google Drive, Syncthing or Dropbox at data/inbox so exports from the phone land there.
set -e
NAME=samsung-health-mcp
docker start "$NAME" >/dev/null 2>&1 || { echo "dev container '$NAME' not found. Set it up: npx -y @devcontainers/cli up --workspace-folder ." >&2; exit 1; }
mkdir -p "$(dirname "$0")/../data/inbox"
exec docker exec -i -u vscode -w /workspace "$NAME" /home/vscode/.local/bin/uv run --quiet shealth-refresh "$@"

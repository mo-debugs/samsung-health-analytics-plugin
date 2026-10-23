#!/bin/sh
# Runs the MCP server inside the dev container over stdio. Used by .mcp.json.
# Starts the container if it exists but is stopped; set it up once with:
#   npx -y @devcontainers/cli up --workspace-folder .
set -e
NAME=samsung-health-mcp

if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != "true" ]; then
  if ! docker start "$NAME" >/dev/null 2>&1; then
    echo "dev container '$NAME' not found. Set it up: npx -y @devcontainers/cli up --workspace-folder ." >&2
    exit 1
  fi
fi

exec docker exec -i -u vscode -w /workspace "$NAME" /home/vscode/.local/bin/uv run --quiet shealth-mcp

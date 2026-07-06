#!/usr/bin/env bash
# Run PollMe locally using the ADK CLI.
#
# Usage:
#   ./scripts/run_local.sh web   -> ADK Dev UI (shows live agent graph + traces)
#   ./scripts/run_local.sh run   -> interactive terminal chat
#   ./scripts/run_local.sh app   -> plain FastAPI server (python run.py)
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "No .env found. Copy .env.example to .env and set GEMINI_API_KEY." >&2
  exit 1
fi
set -a; source .env; set +a

MODE="${1:-web}"
case "$MODE" in
  web)
    echo "Starting ADK Dev UI at http://localhost:8000 ..."
    adk web
    ;;
  run)
    echo "Starting interactive terminal agent..."
    adk run pollme_agent
    ;;
  app)
    echo "Starting FastAPI server..."
    python run.py
    ;;
  *)
    echo "Unknown mode '$MODE'. Use web, run, or app." >&2; exit 1 ;;
esac

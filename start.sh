#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

cleanup() {
  echo ""
  echo "Stopping Samantha..."
  kill $(jobs -p) 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting FastAPI backend on http://127.0.0.1:8787 ..."
(cd backend && uv run uvicorn samantha_lang.app:app --host 127.0.0.1 --port 8787 --reload) &

echo "Starting Vite frontend on http://localhost:5173 ..."
(cd frontend && npm run dev) &

wait

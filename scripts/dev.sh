#!/usr/bin/env bash
# Development: backend with auto-reload on :8765, Vite hot-reload UI on :5173.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && ../.venv/bin/python -m uvicorn jarvis.main:create_app --factory --reload --host 127.0.0.1 --port 8765) &
BACK=$!
trap 'kill $BACK 2>/dev/null' EXIT
cd frontend && npm run dev

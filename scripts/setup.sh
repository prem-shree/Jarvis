#!/usr/bin/env bash
# One-time setup: Python venv + backend deps, frontend deps + production build.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r backend/requirements-dev.txt
(cd frontend && npm install && npm run build)
[ -f .env ] || { cp .env.example .env; echo "Created .env — add your ANTHROPIC_API_KEY to it."; }
echo "Setup complete. Start JARVIS with: scripts/run.sh"

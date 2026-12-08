#!/usr/bin/env bash
# Serve backend + built UI on http://127.0.0.1:8765   (scripts/run.sh --open also opens the window)
set -euo pipefail
cd "$(dirname "$0")/../backend"
exec ../.venv/bin/python -m jarvis.main "$@"

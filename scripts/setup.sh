#!/usr/bin/env bash
# One-time setup: Python venv + backend deps, frontend build, speech + wake-word
# models, optional NVIDIA GPU support, then a readiness check.
#   scripts/setup.sh            (auto-detects an NVIDIA GPU)
#   scripts/setup.sh --no-gpu   (CPU only, skips the ~550 MB cuBLAS download)
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r backend/requirements-dev.txt
if [ "${1:-}" != "--no-gpu" ] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  echo "NVIDIA GPU found ($(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)): installing cuBLAS (~550 MB)..."
  .venv/bin/pip install -q -r backend/requirements-gpu.txt
else
  echo "No NVIDIA GPU detected (or --no-gpu): speech recognition will use the CPU."
fi
(cd frontend && npm install && npm run build)
.venv/bin/python scripts/download_models.py   # ~450 MB of local models
[ -f .env ] || { cp .env.example .env; echo "Created .env — add your ANTHROPIC_API_KEY to it."; }
echo; echo "Checking the installation..."
.venv/bin/python scripts/doctor.py --quick || true
echo "Setup complete. Start JARVIS with: scripts/run.sh"

# One-time setup on Windows (PowerShell): venv, backend deps, frontend build.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m venv .venv
.\.venv\Scripts\python -m pip install -q --upgrade pip
.\.venv\Scripts\pip install -q -r backend\requirements-dev.txt
Push-Location frontend; npm install; npm run build; Pop-Location
.\.venv\Scripts\python scripts\download_models.py   # ~440 MB of local speech models
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env - add your ANTHROPIC_API_KEY to it." }
Write-Host "Setup complete. Start JARVIS with: scripts\run.ps1"

# Serve backend + built UI on http://127.0.0.1:8765 (Windows)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
..\.venv\Scripts\python -m jarvis.main

# Serve backend + built UI on http://127.0.0.1:8765 (Windows)
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1          server only; open the address yourself
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open    also opens the JARVIS window when ready
param([switch]$Open)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
if ($Open) { ..\.venv\Scripts\python.exe -m jarvis.main --open } else { ..\.venv\Scripts\python.exe -m jarvis.main }

# One-time setup on Windows (PowerShell): venv, backend deps, frontend build,
# speech + wake-word models, optional NVIDIA GPU support, then a readiness check.
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1          (auto-detects an NVIDIA GPU)
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -NoGpu   (CPU only; skips the ~550 MB cuBLAS download)
param([switch]$NoGpu)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# Native programs don't stop the script when they fail, so every step checks $LASTEXITCODE.
function Check([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step failed (exit code $LASTEXITCODE). See the messages above." }
}

# Prerequisites, with the fix for each (see docs\SETUP_AND_TESTING.md, section 1).
$missing = @()
if (-not (Get-Command py -ErrorAction SilentlyContinue) -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    $missing += "Python 3.12:  winget install -e --id Python.Python.3.12"
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    $missing += "Node.js LTS:  winget install -e --id OpenJS.NodeJS.LTS"
}
if (-not (Test-Path "$env:SystemRoot\System32\msvcp140.dll")) {
    $missing += "Visual C++ runtime (needed by the speech engines):  winget install -e --id Microsoft.VCRedist.2015+.x64"
}
if ($missing) {
    Write-Host "Missing prerequisites:" -ForegroundColor Yellow
    $missing | ForEach-Object { Write-Host "  - $_" }
    throw "Install the above, open a NEW PowerShell window (so PATH is refreshed), and run setup again."
}
if (Get-Command python -ErrorAction SilentlyContinue) {
    $pyPath = (Get-Command python).Source
    if ($pyPath -like "*WindowsApps*" -and -not (Get-Command py -ErrorAction SilentlyContinue)) {
        Write-Host "Note: 'python' is the Microsoft Store alias. If venv creation fails, install Python from python.org or winget." -ForegroundColor Yellow
    }
}

if (-not (Test-Path .venv)) {
    Write-Host "Creating the Python virtual environment..."
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.12 -m venv .venv          # the Python launcher; uses 3.12 if installed
        if ($LASTEXITCODE -ne 0) { py -3 -m venv .venv }
    } else {
        python -m venv .venv
    }
    Check "Creating the virtual environment"
}

.\.venv\Scripts\python.exe -m pip install -q --upgrade pip
Check "Upgrading pip"
.\.venv\Scripts\python.exe -m pip install -q -r backend\requirements-dev.txt
Check "Installing Python packages"

$gpu = $null
if (-not $NoGpu) {
    $smi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
    if (-not $smi -and (Test-Path "$env:SystemRoot\System32\nvidia-smi.exe")) { $smi = "$env:SystemRoot\System32\nvidia-smi.exe" }
    if ($smi) { $gpu = & $smi --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1 }
}
if ($gpu) {
    Write-Host "NVIDIA GPU found ($gpu): installing cuBLAS for GPU speech recognition (~550 MB)..."
    .\.venv\Scripts\python.exe -m pip install -q -r backend\requirements-gpu.txt
    Check "Installing GPU support"
} else {
    Write-Host "No NVIDIA GPU detected (or -NoGpu given): speech recognition will use the CPU."
}

Push-Location frontend
try {
    npm install
    Check "npm install"
    npm run build
    Check "Building the UI"
} finally {
    Pop-Location
}

.\.venv\Scripts\python.exe scripts\download_models.py
Check "Downloading models"
if ($gpu) {
    # Phase 4A: on a working GPU JARVIS uses the more accurate small.en model (~480 MB).
    Write-Host "Downloading the more accurate speech model for the GPU (small.en)..."
    .\.venv\Scripts\python.exe scripts\download_models.py --whisper small.en --skip-voices --skip-wakeword
    Check "Downloading small.en"
}

if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
    Write-Host "Created .env - open it and set ANTHROPIC_API_KEY."
}

Write-Host ""
Write-Host "Checking the installation..."
.\.venv\Scripts\python.exe scripts\doctor.py --quick
Write-Host ""
Write-Host "Setup complete. Start JARVIS with: powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open"

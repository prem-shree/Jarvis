# Opt-in: start JARVIS when you sign in to Windows.
#   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Enable    add a shortcut to your Startup folder
#   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Disable   remove it
#   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1            show whether it is on
#
# The shortcut runs scripts\run.ps1 -Open in a minimised window: the server
# starts and the JARVIS window opens. Whether the MICROPHONE starts by itself
# is a separate choice in Voice settings ("Listen for the wake word as soon as
# JARVIS opens"), off by default. Nothing here touches the registry, services
# or scheduled tasks; it is one shortcut file you can also delete by hand
# (Win+R, shell:startup).
param([switch]$Enable, [switch]$Disable)
$ErrorActionPreference = "Stop"

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$startup = [Environment]::GetFolderPath("Startup")
$link = Join-Path $startup "JARVIS.lnk"

if ($Enable -and $Disable) { throw "Use -Enable or -Disable, not both." }

if ($Enable) {
    if (-not (Test-Path (Join-Path $repo ".venv\Scripts\python.exe"))) {
        throw "Run scripts\setup.ps1 first (no .venv found in $repo)."
    }
    $shell = New-Object -ComObject WScript.Shell
    $s = $shell.CreateShortcut($link)
    $s.TargetPath = (Get-Command powershell.exe).Source
    $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File `"$repo\scripts\run.ps1`" -Open"
    $s.WorkingDirectory = $repo
    $s.WindowStyle = 7          # minimised
    $s.Description = "Start the JARVIS assistant"
    $s.Save()
    Write-Host "On: JARVIS will start when you sign in ($link)."
    Write-Host "The microphone stays off unless 'Listen for the wake word as soon as JARVIS opens' is ticked in Voice settings."
} elseif ($Disable) {
    if (Test-Path $link) { Remove-Item $link; Write-Host "Off: removed $link." }
    else { Write-Host "Already off (no $link)." }
} else {
    if (Test-Path $link) { Write-Host "Auto-start is ON ($link). Turn off with -Disable." }
    else { Write-Host "Auto-start is OFF. Turn on with -Enable." }
}

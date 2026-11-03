# LAFhvst server autostart / ensure-running.
# - If 127.0.0.1:17363 is already listening, do nothing.
# - Otherwise start main.py --serve hidden, rotating previous logs.
# Called at logon by the "LAFhvst Server" startup shortcut and manually for recovery.

$ErrorActionPreference = "Stop"
$root = "C:\Users\HUN\HUNcod\LAFhvst"
$py = Join-Path $root ".venv\Scripts\python.exe"
$logDir = Join-Path $root "log"
$out = Join-Path $logDir "server.out"
$err = Join-Path $logDir "server.err"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$listening = Get-NetTCPConnection -LocalPort 17363 -State Listen -ErrorAction SilentlyContinue
if ($listening) { exit 0 }

if (Test-Path $out) { Move-Item -Force $out "$out.prev" }
if (Test-Path $err) { Move-Item -Force $err "$err.prev" }

Start-Process -FilePath $py -ArgumentList "main.py", "--serve" -WorkingDirectory $root `
    -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err

$deadline = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $deadline) {
    if (Get-NetTCPConnection -LocalPort 17363 -State Listen -ErrorAction SilentlyContinue) { exit 0 }
    Start-Sleep -Seconds 2
}
exit 1

# LAFhvst server autostart / ensure-running.
# - If 127.0.0.1:17363 is already listening, do nothing.
# - Otherwise start main.py --serve hidden, rotating previous logs.
# Called at logon by the "LAFhvst Server" startup shortcut and manually for recovery.

$ErrorActionPreference = "Stop"
# 스크립트 자기 위치 기준으로 저장소 루트를 유도한다(폴더 이동 대응).
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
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

# LAFhvst autostart 재설치 스크립트.
# - 시작 프로그램 바로가기("LAFhvst Server")와 5분 주기 감시 작업
#   ("LAFhvst Server Watchdog")을 현재 저장소 위치 기준으로 다시 만든다.
# - 저장소 폴더를 통째로 옮긴 뒤 이 스크립트를 한 번 실행하면
#   자동시작 경로가 새 위치로 다시 묶인다. 멱등이라 아무 때나 재실행 가능.
#
# 사용: powershell -NoProfile -ExecutionPolicy Bypass -File tools\install_autostart.ps1

$ErrorActionPreference = "Stop"

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$autostart = Join-Path $repo "tools\server_autostart.ps1"
$hiddenLauncher = Join-Path $repo "tools\watchdog_hidden.vbs"
if (-not (Test-Path $autostart)) {
    Write-Error "server_autostart.ps1 not found: $autostart"
}
if (-not (Test-Path $hiddenLauncher)) {
    Write-Error "watchdog_hidden.vbs not found: $hiddenLauncher"
}

# powershell.exe를 직접 실행하면 콘솔 창이 0.1초 깜빡이며 게임 포커스를
# 훔친다. wscript(GUI 서브시스템)로 감싸 콘솔 창 생성 자체를 막는다.
# wscript 인자: //B(에러 UI 억제) //Nologo
$vbsArgLine = "//B //Nologo `"$hiddenLauncher`""

# 1) 시작 프로그램 바로가기 (로그온 시 기동)
$startupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$lnkPath = Join-Path $startupDir "LAFhvst Server.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = "$env:SystemRoot\System32\wscript.exe"
$shortcut.Arguments = $vbsArgLine
$shortcut.WorkingDirectory = $repo
$shortcut.WindowStyle = 7
$shortcut.Save()
Write-Host "Shortcut: $lnkPath"

# 2) 5분 주기 감시 작업 (죽으면 재기동)
$taskName = "LAFhvst Server Watchdog"
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument $vbsArgLine -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Scheduled task: $taskName"

Write-Host "Autostart re-anchored to: $repo"

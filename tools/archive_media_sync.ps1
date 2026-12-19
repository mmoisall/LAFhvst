# LAFhvst archive media fill (routine check).
# - Fills attachments that dcinside has since purged, from the external gallery archive.
# - Only looks at posts that have NO media at all (`--missing-only`), so a run costs about
#   one directory listing on the archive instead of one per post.
# - Credentials come from data/archive_ftp.json (gitignored), see tools/import_archive_media.py.
# Registered as the "LAFhvst dcinside archive media" scheduled task (daily).

param(
    [int]$SourceId = 275
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$py = Join-Path $root ".venv\Scripts\python.exe"
$tool = Join-Path $root "tools\import_archive_media.py"
$logDir = Join-Path $root "log"
$log = Join-Path $logDir "dcinside_archive_media.log"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
Add-Content -LiteralPath $log -Value ("`n=== $stamp (source $SourceId) ===") -Encoding utf8

$output = & $py $tool --source-id $SourceId --missing-only --apply --index --pace 0.2 2>&1
$code = $LASTEXITCODE
$output | Add-Content -LiteralPath $log -Encoding utf8
Add-Content -LiteralPath $log -Value ("exit=$code") -Encoding utf8

# 로그가 무한정 자라지 않게 마지막 2000줄만 남긴다.
$lines = Get-Content -LiteralPath $log -ErrorAction SilentlyContinue
if ($lines -and $lines.Count -gt 2000) {
    $lines[-2000..-1] | Set-Content -LiteralPath $log -Encoding utf8
}

exit $code

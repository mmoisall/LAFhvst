param(
    [string]$Version = "",
    [switch]$VersionOnly
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# 앱 버전의 단일 출처는 core/version.py (core/updater.py 가 이 값을 읽는다).
# 기본값을 하드코딩하면 설치된 앱보다 낮은 버전이 아티팩트에 찍혀
# 인앱 업데이터가 자기 자신으로의 다운그레이드를 제안하므로 항상 읽어온다.
function Get-AppVersion {
    param([string]$Root)
    $versionFile = Join-Path $Root "core\version.py"
    if (-not (Test-Path $versionFile)) {
        throw "버전을 확인할 수 없습니다: $versionFile 이 없습니다. -Version 으로 명시하세요."
    }
    $text = [System.IO.File]::ReadAllText($versionFile)
    $match = [regex]::Match($text, '__version__\s*=\s*["'']([^"'']+)["'']')
    if (-not $match.Success -or -not $match.Groups[1].Value.Trim()) {
        throw "버전을 확인할 수 없습니다: $versionFile 에 __version__ 정의가 없습니다. -Version 으로 명시하세요."
    }
    return $match.Groups[1].Value.Trim()
}

if ([string]::IsNullOrWhiteSpace($Version)) {
    $Version = Get-AppVersion -Root $root
}
if ($Version -notmatch '^\d+\.\d+\.\d+') {
    throw "버전 형식이 올바르지 않습니다: '$Version' (예: 1.2.3)"
}
Write-Host "==> Version: $Version"

# 빌드 없이 버전 해석만 확인하는 드라이런(CI/로컬 점검용).
if ($VersionOnly) {
    return
}

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "==> Writing version $Version to core/version.py"
$versionFile = Join-Path $root "core\version.py"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($versionFile, "__version__ = `"$Version`"`n", $utf8NoBom)

Write-Host "==> Installing PyInstaller"
& $py -m pip install --upgrade pyinstaller

Write-Host "==> Generating icon"
& $py "packaging\make_icon.py"

Write-Host "==> Cleaning"
foreach ($dir in @("build", "dist")) {
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
}

Write-Host "==> Building (onedir)"
& $py -m PyInstaller --noconfirm --clean "packaging\LAFhvst.spec" --distpath "dist" --workpath "build"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }

$zip = Join-Path $root "dist\LAFhvst-$Version-win64.zip"
for ($attempt = 1; $attempt -le 3; $attempt++) {
    try {
        if (Test-Path $zip) { Remove-Item $zip -Force }
        Compress-Archive -Path "dist\LAFhvst\*" -DestinationPath $zip -ErrorAction Stop
        break
    } catch {
        if ($attempt -eq 3) { throw }
        Write-Host "==> Zip retry $attempt ($($_.Exception.Message))"
        Start-Sleep -Seconds 3
    }
}

Write-Host "==> Done: $zip"

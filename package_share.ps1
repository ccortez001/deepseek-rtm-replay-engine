# Build shareable zip(s) for DeepSeek / external analysis (under 100 MB).
# Usage:
#   .\package_share.ps1           # both full + slim on Desktop
#   .\package_share.ps1 -FullOnly
#   .\package_share.ps1 -SlimOnly

param(
    [switch]$FullOnly,
    [switch]$SlimOnly,
    [string]$OutDir = "$env:USERPROFILE\Desktop"
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Staging = Join-Path $Root "share_staging\package"
$Stamp = Get-Date -Format "yyyy-MM-dd"

if (Test-Path $Staging) { Remove-Item -LiteralPath $Staging -Recurse -Force }
New-Item -ItemType Directory -Path $Staging -Force | Out-Null

function Stage-File([string]$Rel) {
    $src = Join-Path $Root $Rel
    if (-not (Test-Path -LiteralPath $src)) {
        Write-Warning "Skip missing: $Rel"
        return
    }
    $dst = Join-Path $Staging $Rel
    $parent = Split-Path $dst -Parent
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Copy-Item -LiteralPath $src -Destination $dst -Force
}

function Stage-Tree([string]$Rel) {
    $src = Join-Path $Root $Rel
    if (-not (Test-Path -LiteralPath $src)) { return }
    Get-ChildItem -LiteralPath $src -Recurse -File |
        Where-Object { $_.FullName -notmatch '\\__pycache__\\' } |
        ForEach-Object {
            $relPath = $_.FullName.Substring($Root.Length + 1)
            Stage-File $relPath
        }
}

# --- Core shell (no results, no issue_bank history, no pycache) ---
@(
    "SHARE_FOR_ANALYSIS.md",
    "DEEPSEEK_PROMPT.txt",
    "check_setup.py",
    "run_replay.py",
    "execution_audit.py",
    "issue_bank.py",
    "convert_nq_data.py",
    "start_replay_hud.bat",
    "start_replay_hud_lan.bat",
    "run_replay.bat",
    "data\DATA_README.txt"
) | ForEach-Object { Stage-File $_ }

Stage-Tree "replay_hud"
Stage-Tree "share_staging\samples"

# Share-friendly paths (relative data path, placeholder bot root)
Copy-Item -LiteralPath (Join-Path $Root "paths.share.json") `
    -Destination (Join-Path $Staging "paths.json") -Force

# Portable batch files (no hardcoded user paths)
@'
@echo off
setlocal
cd /d "%~dp0"
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-Content -LiteralPath 'paths.json' -Raw | ConvertFrom-Json).orb_bot_root"`) do set "ORB_ROOT=%%P"
set "PY=%ORB_ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Clone ORB-trading-Bot and run Install-ORB-Bot.bat, then set orb_bot_root in paths.json
  pause & exit /b 1
)
"%PY%" check_setup.py
if errorlevel 1 pause & exit /b 1
"%PY%" run_replay.py %*
pause
'@ | Set-Content -LiteralPath (Join-Path $Staging "run_replay.bat") -Encoding ASCII

# Rename samples folder to top-level
$samplesSrc = Join-Path $Staging "share_staging\samples"
$samplesDst = Join-Path $Staging "samples"
if (Test-Path $samplesSrc) {
    if (Test-Path $samplesDst) { Remove-Item $samplesDst -Recurse -Force }
    Move-Item $samplesSrc $samplesDst
    $nested = Join-Path $Staging "share_staging"
    if (Test-Path $nested) { Remove-Item $nested -Recurse -Force -ErrorAction SilentlyContinue }
}

$csvSrc = Join-Path $Root "data\MNQ_5m_RTH_local.csv"
if (-not (Test-Path -LiteralPath $csvSrc)) {
    Write-Error "Missing data\MNQ_5m_RTH_local.csv - cannot package."
}

$fullZip = Join-Path $OutDir "ORB-Replay-Shell-full_$Stamp.zip"
$slimZip = Join-Path $OutDir "ORB-Replay-Shell-slim_$Stamp.zip"

function New-Zip([string]$Path, [scriptblock]$Mutate) {
    $temp = Join-Path $env:TEMP ("orb_share_" + [guid]::NewGuid().ToString())
    Copy-Item -LiteralPath $Staging -Destination $temp -Recurse
    & $Mutate $temp
    if (Test-Path $Path) { Remove-Item $Path -Force }
    Compress-Archive -Path (Join-Path $temp "*") -DestinationPath $Path -CompressionLevel Optimal
    Remove-Item $temp -Recurse -Force
    $mb = [math]::Round((Get-Item $Path).Length / 1MB, 2)
    Write-Host ('Created {0} ({1} MB)' -f $Path, $mb)
}

if (-not $SlimOnly) {
    New-Zip $fullZip {
        param($t)
        $dstData = Join-Path $t "data"
        New-Item -ItemType Directory -Path $dstData -Force | Out-Null
        Copy-Item -LiteralPath $csvSrc -Destination (Join-Path $dstData "MNQ_5m_RTH_local.csv")
    }
}

if (-not $FullOnly) {
    New-Zip $slimZip {
        param($t)
        $dstData = Join-Path $t "data"
        New-Item -ItemType Directory -Path $dstData -Force | Out-Null
        $innerCsv = Join-Path $dstData "MNQ_5m_RTH_local.csv"
        Copy-Item -LiteralPath $csvSrc -Destination $innerCsv
        $innerZip = Join-Path $dstData "MNQ_5m_RTH_local.csv.zip"
        Compress-Archive -LiteralPath $innerCsv -DestinationPath $innerZip -CompressionLevel Optimal
        Remove-Item $innerCsv -Force
    }
}

Write-Host ""
Write-Host "Upload either zip to DeepSeek (limit 100 MB):"
Write-Host "  FULL (~47 MB) - ready to run after setting paths.json + bot clone"
Write-Host "  SLIM (~6 MB)  - extract data/MNQ_5m_RTH_local.csv.zip before running"
Write-Host "Paste DEEPSEEK_PROMPT.txt as your first message."
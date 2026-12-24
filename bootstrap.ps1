<#
.SYNOPSIS
    One-command zero-touch Windows bootstrap for job-apply-agent-workflow on your personal PC.
.DESCRIPTION
    1. Creates a repo-local Python virtual environment (.venv) using Python 3.11+.
    2. Initializes git-ignored private config templates (config/candidate_profile.json, etc.).
    3. Installs Playwright + Chromium inside .venv (unless -SkipBrowser is set).
    4. Installs the bundled 7-skill Antigravity plugin & live MCP server wired to .venv\Scripts\python.exe.
    5. Runs all unit tests, mock-ATS E2E tests, and scripts/doctor.py health check.
    6. Optionally runs real Chrome mock-ATS validation (-RunLiveTest) and registers the
       Windows Logon + Wake/Unlock Scheduled Task (-RegisterTask -SyncMode all).
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -RunLiveTest -RegisterTask -SyncMode all
#>
param(
    [switch]$SkipBrowser,
    [switch]$SkipPlugin,
    [switch]$SkipTests,
    [switch]$RunLiveTest,
    [switch]$RegisterTask,
    [ValidateSet('pipeline', 'naukri-agent', 'all')]
    [string]$SyncMode = 'all'
)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$venvDir  = Join-Path $repoRoot '.venv'
$venvPy   = Join-Path $venvDir 'Scripts\python.exe'

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  job-apply-agent-workflow :: Personal PC One-Command Setup" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Locate Python 3.11+
$basePy = $null
foreach ($cand in @('python', 'py')) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if ($cmd) {
        try {
            $verArgs = if ($cand -eq 'py') { @('-3', '-c', 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")') } else { @('-c', 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")') }
            $verStr = (& $cand @verArgs 2>$null).Trim()
            if ($verStr -match '^(\d+)\.(\d+)$') {
                $maj = [int]$Matches[1]; $min = [int]$Matches[2]
                if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 11)) {
                    $basePy = $cand
                    Write-Host "[1/5] Found Python $verStr ($($cmd.Source))" -ForegroundColor Green
                    break
                }
            }
        } catch { }
    }
}
if (-not $basePy) {
    throw "Python 3.11+ was not found on PATH. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and re-run .\bootstrap.ps1."
}

# 2. Create repo-local .venv if needed
if (-not (Test-Path $venvPy)) {
    Write-Host "[2/5] Creating isolated virtual environment at .venv..." -ForegroundColor Yellow
    if ($basePy -eq 'py') {
        & py -3 -m venv $venvDir
    } else {
        & python -m venv $venvDir
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed creating .venv (exit $LASTEXITCODE)" }
} else {
    Write-Host "[2/5] Reusing existing virtual environment at .venv" -ForegroundColor Green
}

# 3. Run setup.py inside .venv (configs + plugin MCP wired to .venv + Playwright Chromium)
$setupArgs = @((Join-Path $repoRoot 'scripts\setup.py'))
if (-not $SkipPlugin)  { $setupArgs += '--install-plugin' }
if (-not $SkipBrowser) { $setupArgs += '--install-browser' }

Write-Host "[3/5] Running setup.py ($($setupArgs -join ' '))..." -ForegroundColor Yellow
& $venvPy @setupArgs
if ($LASTEXITCODE -ne 0) { throw "setup.py failed with exit code $LASTEXITCODE" }

# 4. Run tests + doctor
if (-not $SkipTests) {
    Write-Host "[4/5] Running unit tests, mock-ATS E2E tests, and doctor check..." -ForegroundColor Yellow
    & $venvPy (Join-Path $repoRoot 'tests\test_pipeline.py')
    if ($LASTEXITCODE -ne 0) { throw "test_pipeline.py failed with exit code $LASTEXITCODE" }
    & $venvPy (Join-Path $repoRoot 'tests\test_e2e_validation.py')
    if ($LASTEXITCODE -ne 0) { throw "test_e2e_validation.py failed with exit code $LASTEXITCODE" }
    if ($RunLiveTest -and (-not $SkipBrowser)) {
        Write-Host "[4/5] Running LIVE Chrome E2E validation against local mock ATS server..." -ForegroundColor Yellow
        & $venvPy (Join-Path $repoRoot 'tests\test_e2e_validation.py') --live-browser
        if ($LASTEXITCODE -ne 0) { throw "Live browser E2E validation failed (exit $LASTEXITCODE)" }
    }
}

$docArgs = @((Join-Path $repoRoot 'scripts\doctor.py'))
if (-not $SkipBrowser) { $docArgs += '--check-chrome' }
& $venvPy @docArgs

# 5. Optional Windows Logon + Wake/Unlock Scheduled Task registration
if ($RegisterTask) {
    Write-Host "[5/5] Registering Windows Logon + Wake/Unlock Scheduled Task (-Mode $SyncMode)..." -ForegroundColor Yellow
    & (Join-Path $repoRoot 'scripts\run_scheduled_sync.ps1') -RegisterTask -Mode $SyncMode
} else {
    Write-Host "[5/5] Scheduled task skipped (pass -RegisterTask to auto-run on restart & wake from sleep)." -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Bootstrap complete! Next:" -ForegroundColor Green
Write-Host "  1. Drop your resume (.docx/.pdf) into .\resume\ and edit .\config\candidate_profile.json (git-ignored)."
Write-Host "  2. Run Google Jobs Chrome search + direct portals (safe dry-run):"
Write-Host "       .\.venv\Scripts\python.exe scripts\run_pipeline.py --source all --min-score 70 --mode dry-run --max-apply 10"
Write-Host "  3. Auto-apply to top HIGH matches in Chrome (DevTools + Gmail OTP + Auto-Submit):"
Write-Host "       .\.venv\Scripts\python.exe scripts\04_prepare_and_autofill.py --mode auto-apply --max-apply 5"
Write-Host "  4. Full personal-PC guide: PERSONAL_PC_SETUP.md"

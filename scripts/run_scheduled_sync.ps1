<#
.SYNOPSIS
    Portable scheduled / logon / wake sync runner for job-apply-agent-workflow.
.DESCRIPTION
    Runs the direct career-portal + Google Jobs discovery pipeline (`-Mode pipeline`),
    an Antigravity (`agy.exe`) Naukri refresh & recommended-jobs session (`-Mode naukri-agent`),
    or both (`-Mode all`) with overlap locking, 6-hour cooldown, .venv auto-detection,
    and repo-local logs.
    Pass `-RegisterTask` once on your personal Windows PC to create a Logon (restart) +
    SessionUnlock (wake from sleep) Windows Scheduled Task (no admin rights required).
#>
param(
    [ValidateSet('pipeline', 'naukri-agent', 'all')]
    [string]$Mode = 'pipeline',
    [int]$CooldownHours = 6,
    [int]$MinScore = 70,
    [switch]$Force,
    [switch]$RegisterTask
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$logDir   = Join-Path $repoRoot 'data\logs'
$logFile  = Join-Path $logDir 'scheduled_sync.log'
$lastFile = Join-Path $logDir "last_run_$Mode.txt"
$lockFile = Join-Path $logDir "run_$Mode.lock"
$venvPy   = Join-Path $repoRoot '.venv\Scripts\python.exe'
$pythonExe = if (Test-Path $venvPy) { $venvPy } else { 'python' }

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Write-Log([string]$msg) {
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $logFile -Value "[$ts] $msg" -Encoding UTF8
}

if ($RegisterTask) {
    $taskName = "JobApplyAgentWorkflow-Sync-$Mode"
    $scriptPath = $PSCommandPath
    $userId = "$env:USERDOMAIN\$env:USERNAME"
    $xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Runs job-apply-agent-workflow ($Mode) on restart (logon) and wake/unlock with a $CooldownHours-hour cooldown.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$userId</UserId>
      <Delay>PT30S</Delay>
    </LogonTrigger>
    <SessionStateChangeTrigger>
      <Enabled>true</Enabled>
      <StateChange>SessionUnlock</StateChange>
      <UserId>$userId</UserId>
      <Delay>PT15S</Delay>
    </SessionStateChangeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$userId</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT15M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$scriptPath" -Mode $Mode -CooldownHours $CooldownHours -MinScore $MinScore</Arguments>
    </Exec>
  </Actions>
</Task>
"@
    Register-ScheduledTask -TaskName $taskName -Xml $xml -Force | Out-Null
    Write-Host "[sync] Registered Windows Scheduled Task '$taskName' (Logon + Wake/Unlock triggers) -> $scriptPath (-Mode $Mode)"
    exit 0
}

# Prevent overlapping runs
if (Test-Path $lockFile) {
    $lockAge = (Get-Date) - (Get-Item $lockFile).LastWriteTime
    if ($lockAge.TotalMinutes -lt 20) {
        Write-Log "Skipped ($Mode): another sync run is already in progress."
        exit 0
    }
    Remove-Item $lockFile -Force -ErrorAction SilentlyContinue
}

# Enforce cooldown unless -Force is passed
if (-not $Force -and (Test-Path $lastFile)) {
    try {
        $lastRun = [datetime]::Parse((Get-Content $lastFile -Raw).Trim())
        $elapsed = (Get-Date) - $lastRun
        if ($elapsed.TotalHours -lt $CooldownHours) {
            Write-Log ("Skipped ($Mode): last run was {0:N1}h ago (cooldown: {1}h)." -f $elapsed.TotalHours, $CooldownHours)
            exit 0
        }
    } catch {
        # Ignore malformed timestamp and proceed
    }
}

Set-Content -Path $lockFile -Value $PID -Encoding UTF8
try {
    $overallCode = 0

    if ($Mode -in @('pipeline', 'all')) {
        Write-Log "Running 4-stage direct-portal & Google Jobs discovery pipeline (dry-run) using $pythonExe..."
        Push-Location $repoRoot
        try {
            $out = & $pythonExe (Join-Path $repoRoot 'scripts\run_pipeline.py') --source google --min-score $MinScore --mode dry-run --max-apply 10 2>&1
            $code = $LASTEXITCODE
            ($out | Out-String).Trim() | ForEach-Object { if ($_) { Add-Content -Path $logFile -Value $_ -Encoding UTF8 } }
            Write-Log "Pipeline finished with exit code $code."
            if ($code -ne 0) { $overallCode = $code }
        } finally {
            Pop-Location
        }
    }

    if ($Mode -in @('naukri-agent', 'all')) {
        $agyExe = Join-Path $env:LOCALAPPDATA 'agy\bin\agy.exe'
        if (-not (Test-Path $agyExe)) {
            Write-Log "WARN: agy.exe not found at $agyExe — skipping Naukri agent step."
            $overallCode = 1
        } else {
            Start-Sleep -Seconds 15
            $prefsPath = Join-Path $repoRoot 'config\naukri_preferences.md'
            $appsPath  = Join-Path $repoRoot 'data\naukri_applications.md'
            $prompt = @(
                "Run my Naukri routine using the bundled skills (naukri-resume-refresh and naukri-apply-recommended).",
                "1. Read $prefsPath and $appsPath.",
                "2. Refresh my Naukri profile (https://www.naukri.com/mnjuser/profile) by uploading the resume_file_path from $prefsPath so profile freshness shows Updated Today.",
                "3. Open Naukri Recommended Jobs (https://www.naukri.com/mnjuser/recommendedjobs), score matches against $prefsPath, skip excluded companies and already-applied jobs, and apply only according to apply_mode (pause on any unseen question, external redirect, login, OTP, or CAPTCHA).",
                "4. Append results and refresh timestamp to $appsPath."
            ) -join ' '
            Write-Log "Starting Antigravity Naukri sync..."
            $out = & $agyExe -p $prompt --print-timeout 10m 2>&1
            $code = $LASTEXITCODE
            ($out | Out-String).Trim() | ForEach-Object { if ($_) { Add-Content -Path $logFile -Value $_ -Encoding UTF8 } }
            Write-Log "Antigravity Naukri sync finished with exit code $code."
            if ($code -ne 0) { $overallCode = $code }
        }
    }

    if ($overallCode -eq 0) {
        (Get-Date).ToString('o') | Set-Content -Path $lastFile -Encoding UTF8
    }
    exit $overallCode
} finally {
    Remove-Item $lockFile -Force -ErrorAction SilentlyContinue
}

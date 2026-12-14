<#
Stop the warehouse system completely and release file locks in this folder.

Usage:
    powershell -ExecutionPolicy Bypass -File .\scripts\stop.ps1

The script stops:
  - the Django web server
  - the local PostgreSQL server in .pgdata
  - any remaining process whose executable or command line belongs to this folder
#>
param()

$ErrorActionPreference = "Continue"
$root = (Split-Path -Parent $PSScriptRoot).TrimEnd("\")
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
$exclude = @($PID)
$current = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction SilentlyContinue
if ($current -and $current.ParentProcessId) {
    $exclude += [int]$current.ParentProcessId
}

function Get-ProjectProcesses {
    $lockNames = @("python.exe", "postgres.exe", "powershell.exe", "pwsh.exe")
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $exeUnderRoot = $_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)
        $commandUnderRoot = $_.CommandLine -and (
            $_.CommandLine.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $_.CommandLine.Replace("/", "\").IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0
        )
        $_.ProcessId -notin $exclude -and
        $_.Name -in $lockNames -and
        ($exeUnderRoot -or $commandUnderRoot) -and
        $_.CommandLine -notmatch "stop-server\.bat|stop\.ps1" -and
        (
            $_.Name -in @("python.exe", "postgres.exe") -or
            $_.CommandLine -match "serve_lan\.ps1|start\.ps1|manage\.py|runserver"
        )
    }
}

function Stop-Processes($processes, [switch]$Force) {
    foreach ($process in $processes) {
        $label = "{0} (PID {1})" -f $process.Name, $process.ProcessId
        if ($Force) {
            Write-Host "Force stopping $label ..." -ForegroundColor Yellow
            Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
        }
        else {
            Write-Host "Stopping $label ..." -ForegroundColor Cyan
            Stop-Process -Id $process.ProcessId -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "Stopping web server and project processes..." -ForegroundColor Cyan
$processes = @(Get-ProjectProcesses)
$postgresRunning = @($processes | Where-Object { $_.Name -eq "postgres.exe" }).Count -gt 0
$webProcesses = @($processes | Where-Object { $_.Name -ne "postgres.exe" })
Stop-Processes $webProcesses
Start-Sleep -Seconds 2

$pgCtl = Join-Path $root ".venv\Lib\site-packages\pgserver\pginstall\bin\pg_ctl.exe"
if ($postgresRunning -and (Test-Path -LiteralPath $pgCtl)) {
    Write-Host "Stopping local PostgreSQL gracefully..." -ForegroundColor Cyan
    & $pgCtl -D (Join-Path $root ".pgdata") -m fast -w stop 2>&1 | Out-Host
    Start-Sleep -Seconds 2
}

$remaining = @(Get-ProjectProcesses)
if ($remaining.Count -gt 0) {
    Stop-Processes $remaining -Force
    Start-Sleep -Seconds 2
}

$remaining = @(Get-ProjectProcesses)
if ($remaining.Count -gt 0) {
    Write-Warning "Some processes may still use this folder:"
    $remaining | ForEach-Object {
        Write-Warning ("  {0} (PID {1})" -f $_.Name, $_.ProcessId)
    }
    Write-Warning "Run this script as Administrator and try again."
    exit 1
}

$pidFile = Join-Path $root ".pgdata\postmaster.pid"
if (Test-Path -LiteralPath $pidFile) {
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    Write-Host "Removed stale .pgdata\postmaster.pid" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Done. The web server and database are stopped." -ForegroundColor Green
Write-Host "You can now zip or move this folder without file-in-use warnings." -ForegroundColor Green
exit 0

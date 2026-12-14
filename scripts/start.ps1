<#
Start the warehouse system after a fresh boot.

Usage:
    powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1

Options:
    -Port 8011        Web server port (default 8011)
    -SkipFirewall     Do not try to create the Windows firewall rule
    -NoBrowser        Do not open the browser automatically
#>
param(
    [int]$Port = 8011,
    [switch]$SkipFirewall,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Virtual environment not found. Create .venv and install requirements first (see README)."
}

function Start-LocalPostgres {
    & $python scripts\dev_postgres.py start --write-env | Out-Host
    return $LASTEXITCODE -eq 0
}

Write-Host "Starting local PostgreSQL..." -ForegroundColor Cyan
$databaseReady = Start-LocalPostgres
if (-not $databaseReady) {
    Write-Warning "PostgreSQL is still recovering. Waiting up to 120 seconds..."
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $databaseReady = Start-LocalPostgres
        if ($databaseReady) { break }
    }
}
if (-not $databaseReady) {
    throw "PostgreSQL did not become ready. Check .pgdata\log for details."
}

Write-Host "Applying database migrations..." -ForegroundColor Cyan
& $python manage.py migrate
if ($LASTEXITCODE -ne 0) {
    throw "Database migration failed."
}

if (-not $NoBrowser) {
    Start-Process -FilePath "powershell" -WindowStyle Hidden -ArgumentList @(
        "-NoProfile",
        "-Command",
        "Start-Sleep -Seconds 4; Start-Process 'http://127.0.0.1:$Port/'"
    ) | Out-Null
}

Write-Host "Starting web server on port $Port ..." -ForegroundColor Green
Write-Host "Press Ctrl+C to stop the web server." -ForegroundColor DarkGray
& (Join-Path $PSScriptRoot "serve_lan.ps1") -Port $Port -SkipFirewall:$SkipFirewall

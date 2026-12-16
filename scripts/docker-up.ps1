<#
راه‌اندازی سامانه انبار با Docker.

Usage:
    powershell -ExecutionPolicy Bypass -File .\scripts\docker-up.ps1

Options:
    -NoBuild     بدون build مجدد تصویر
#>
param(
    [switch]$NoBuild
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker پیدا نشد. ابتدا Docker Desktop را نصب و اجرا کنید: https://www.docker.com/products/docker-desktop/"
}

function New-RandomToken([int]$Bytes) {
    $buffer = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($buffer).Replace('+', '-').Replace('/', '_').TrimEnd('=')
}

if (-not (Test-Path -LiteralPath ".env.docker")) {
    Write-Host "ساخت .env.docker از نمونه با رمزهای تصادفی..." -ForegroundColor Cyan
    $content = Get-Content -LiteralPath ".env.docker.example" -Encoding UTF8 -Raw
    $content = $content.Replace("change-me-to-a-long-random-string", (New-RandomToken 48))
    $content = $content.Replace("change-me-too", (New-RandomToken 24))
    $content = $content.Replace("change-me-as-well", (New-RandomToken 18))
    [System.IO.File]::WriteAllText((Join-Path $root ".env.docker"), $content, (New-Object System.Text.UTF8Encoding($false)))
}

$composeArgs = @("compose", "--env-file", ".env.docker", "up", "-d")
if (-not $NoBuild) { $composeArgs += "--build" }

Write-Host "بالا آوردن سرویس‌ها..." -ForegroundColor Cyan
& docker @composeArgs
if ($LASTEXITCODE -ne 0) { throw "docker compose up ناموفق بود." }

& docker compose --env-file .env.docker ps

$port = "8011"
foreach ($line in (Get-Content -LiteralPath ".env.docker" -Encoding UTF8)) {
    if ($line -match '^\s*WEB_PORT\s*=\s*(\d+)') { $port = $Matches[1] }
}

Write-Host ""
Write-Host "سامانه در دسترس است:" -ForegroundColor Green
Write-Host "  http://127.0.0.1:$port/"
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    ForEach-Object { Write-Host ("  http://{0}:{1}/" -f $_.IPAddress, $port) }
Write-Host ""
Write-Host "لاگ‌ها: docker compose --env-file .env.docker logs -f web" -ForegroundColor DarkGray
Write-Host "توقف:  docker compose --env-file .env.docker down" -ForegroundColor DarkGray
Write-Host "توجه: برای دسترسی از شبکه، آی‌پی دستگاه را به DJANGO_ALLOWED_HOSTS در .env.docker اضافه کنید." -ForegroundColor Yellow

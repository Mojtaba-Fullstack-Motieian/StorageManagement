<#
اجرای سامانه انبار روی شبکه محلی تا همکاران بتوانند وصل شوند.

روش استفاده (پنجره PowerShell با دسترسی Administrator):
    powershell -ExecutionPolicy Bypass -File .\scripts\serve_lan.ps1

گزینه‌ها:
    -Port 8011        شماره پورت (پیش‌فرض 8011)
    -SkipFirewall     بدون تلاش برای ساخت قاعده فایروال
#>
param(
    [int]$Port = 8011,
    [switch]$SkipFirewall
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "محیط مجازی پیدا نشد. ابتدا طبق README محیط مجازی و وابستگی‌ها را نصب کنید."
}

if (-not $SkipFirewall) {
    $ruleName = "WMS $Port"
    $existing = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "قاعده فایروال «$ruleName» از قبل وجود دارد." -ForegroundColor DarkGray
    }
    else {
        try {
            New-NetFirewallRule -DisplayName $ruleName -Direction Inbound `
                -Protocol TCP -LocalPort $Port -Action Allow -Profile Private | Out-Null
            Write-Host "قاعده فایروال برای پورت $Port ساخته شد." -ForegroundColor Green
        }
        catch {
            Write-Warning "ساخت قاعده فایروال انجام نشد (نیاز به Administrator)."
            Write-Warning "این اسکریپت را در پنجره PowerShell با دسترسی Administrator اجرا کنید."
        }
    }
}

Write-Host ""
Write-Host "سامانه از این آدرس‌ها در دسترس است:" -ForegroundColor Cyan
Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    ForEach-Object { Write-Host ("  http://{0}:{1}/" -f $_.IPAddress, $Port) }
Write-Host ""
Write-Host "توجه: اگر آی‌پی این دستگاه عوض شد، آن را به DJANGO_ALLOWED_HOSTS در فایل .env اضافه کنید." -ForegroundColor Yellow
Write-Host "برای توقف: Ctrl+C" -ForegroundColor DarkGray
Write-Host ""

& $python manage.py runserver "0.0.0.0:$Port" --noreload

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Python project environment was not found.' }
& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) { throw 'Install PyInstaller into the project virtual environment first.' }
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --name WarehouseNotifier --add-data "$(Join-Path $PSScriptRoot 'fonts');fonts" --distpath (Join-Path $PSScriptRoot 'dist') --workpath (Join-Path $PSScriptRoot 'build') --specpath $PSScriptRoot (Join-Path $PSScriptRoot 'notifier.py')
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
Write-Host 'Executable created in desktop_notifier\dist\WarehouseNotifier.exe'

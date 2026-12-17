$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'WarehouseNotifier.exe'
if (-not (Test-Path -LiteralPath $source)) { $source = Join-Path $PSScriptRoot 'dist\WarehouseNotifier.exe' }
if (-not (Test-Path -LiteralPath $source)) { throw 'WarehouseNotifier.exe was not found. Build it first.' }
$destination = Join-Path $env:LOCALAPPDATA 'WarehouseNotifier'
New-Item -ItemType Directory -Force -Path $destination | Out-Null
$executable = Join-Path $destination 'WarehouseNotifier.exe'
Copy-Item -LiteralPath $source -Destination $executable -Force
$shortcutPath = Join-Path ([Environment]::GetFolderPath('Programs')) 'Warehouse Notifier.lnk'
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
$shortcut.TargetPath = $executable
$shortcut.WorkingDirectory = $destination
$shortcut.Save()
$desktopPath = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'Warehouse Notifier.lnk'
$desktopShortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($desktopPath)
$desktopShortcut.TargetPath = $executable
$desktopShortcut.WorkingDirectory = $destination
$desktopShortcut.Save()
Start-Process -FilePath $executable

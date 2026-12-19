# DieselGuard — Desktop Shortcut Creator
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "DieselGuard.lnk"
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = Join-Path $Root ".venv\Scripts\pythonw.exe"
$Shortcut.Arguments = "`"$Root\main.py`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.Description = "DieselGuard - Fleet Diesel Tracking Automation"
$Shortcut.Save()
Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green

# DieselGuard — PyInstaller Packaging Script
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
& ".\.venv\Scripts\pyinstaller.exe" --noconfirm --windowed --name "DieselGuard" `
    --add-data "config;config" `
    --add-data "reference;reference" `
    main.py
Write-Host "Build complete: dist\DieselGuard\DieselGuard.exe" -ForegroundColor Green

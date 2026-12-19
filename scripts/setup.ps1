# DieselGuard — Setup Script
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt
& ".\.venv\Scripts\playwright.exe" install chromium
& ".\.venv\Scripts\python.exe" main.py --preflight
Write-Host "DieselGuard setup completed successfully." -ForegroundColor Green

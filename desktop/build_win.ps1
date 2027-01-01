# Build standalone Windows desktop app (dist\Hachimitex\Hachimitex.exe)
# Usage (PowerShell on Windows): .\desktop\build_win.ps1
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

Write-Host "[1/3] Checking PyInstaller & PyMuPDF..." -ForegroundColor Cyan
python -m pip install --upgrade pip pyinstaller pymupdf

Write-Host "[2/3] Bundling Hachimitex.exe (portable windowed app)..." -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "Hachimitex" `
    --icon "desktop\assets\AppIcon.ico" `
    --add-data "ui;ui" `
    --add-data "engine;engine" `
    --collect-submodules "engine" `
    --hidden-import "fitz" `
    --collect-all "pymupdf" `
    "desktop\win_app.py"

Write-Host "[3/3] Done! Standalone Windows app created at:" -ForegroundColor Green
Write-Host "  $RootDir\dist\Hachimitex\Hachimitex.exe"

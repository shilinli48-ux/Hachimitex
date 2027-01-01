# Build standalone Windows desktop app (dist\Hachimitex\Hachimitex.exe)
# Usage (PowerShell on Windows): .\desktop\build_win.ps1
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

Write-Host "[1/3] Checking PyInstaller, PyMuPDF & pywebview..." -ForegroundColor Cyan
python -m pip install --upgrade pip pyinstaller pymupdf pywebview

Write-Host "[2/3] Bundling Hachimitex.exe (portable windowed app)..." -ForegroundColor Cyan
$pyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--windowed",
    "--name", "Hachimitex",
    "--icon", "desktop\assets\AppIcon.ico",
    "--add-data", "ui;ui",
    "--add-data", "engine;engine",
    "--collect-submodules", "engine",
    "--hidden-import", "fitz",
    "--hidden-import", "clr",
    "--collect-all", "pymupdf",
    "--collect-all", "webview",
    "--collect-all", "pythonnet",
    "--collect-all", "clr_loader"
)

$tectonicExe = Join-Path $RootDir "desktop\bin\tectonic.exe"
if (Test-Path $tectonicExe) {
    Write-Host "  -> Bundling zero-setup Tectonic TeX engine ($tectonicExe)" -ForegroundColor Green
    $pyiArgs += @("--add-binary", "desktop\bin\tectonic.exe;bin")
} else {
    Write-Host "  -> desktop\bin\tectonic.exe not found; building without bundled Tectonic" -ForegroundColor Yellow
}

$pyiArgs += "desktop\win_app.py"
& python @pyiArgs

Write-Host "[3/3] Done! Standalone Windows app created at:" -ForegroundColor Green
Write-Host "  $RootDir\dist\Hachimitex\Hachimitex.exe"

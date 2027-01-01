@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0desktop\win_app.py"
    exit /b 0
)

where py >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3 "%~dp0desktop\win_app.py"
    exit /b 0
)

where python >nul 2>nul
if %errorlevel%==0 (
    python "%~dp0desktop\win_app.py"
    exit /b 0
)

echo [Hachimitex] 未检测到 Python 3，请先从 https://www.python.org 安装 Python 3.9+。
pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"
set "qwen_desktop_python=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%qwen_desktop_python%" (
    echo Run install.ps1 first.
    pause
    exit /b 1
)
start "" "%qwen_desktop_python%" "%~dp0desktop.py" %*

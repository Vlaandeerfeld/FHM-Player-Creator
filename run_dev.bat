@echo off
setlocal
cd /d "%~dp0"
if exist ".build_venv\Scripts\python.exe" (
    ".build_venv\Scripts\python.exe" main.py %*
) else (
    python main.py %*
)
endlocal

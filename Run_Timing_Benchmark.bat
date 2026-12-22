@echo off
cd /d "%~dp0"
if exist "python\python.exe" (
    "python\python.exe" benchmark_timing.py %*
) else if exist ".build_venv\Scripts\python.exe" (
    ".build_venv\Scripts\python.exe" benchmark_timing.py %*
) else (
    python benchmark_timing.py %*
)
pause

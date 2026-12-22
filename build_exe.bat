@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Creating clean .build_venv (no torch/easyocr/cuda bloat)...
if not exist ".build_venv\Scripts\python.exe" (
    python -m venv .build_venv
    if errorlevel 1 exit /b 1
)

echo [2/4] Installing lightweight dependencies...
".build_venv\Scripts\python.exe" -m pip install --upgrade pip
".build_venv\Scripts\pip.exe" install --no-cache-dir -r requirements.txt
if errorlevel 1 exit /b 1

echo [2b/4] Removing obsolete VS 2019 CRT DLLs bundled by PyQt5 (prevents onnxruntime 0xC0000005 crash)...
for %%D in (concrt140.dll msvcp140.dll msvcp140_1.dll msvcp140_2.dll vcruntime140.dll vcruntime140_1.dll) do (
    if exist ".build_venv\Lib\site-packages\PyQt5\Qt5\bin\%%D" del /f /q ".build_venv\Lib\site-packages\PyQt5\Qt5\bin\%%D"
)

echo [3/4] Running PyInstaller build...
".build_venv\Scripts\pyinstaller.exe" --noconfirm --clean fhm_player_creator.spec
if errorlevel 1 exit /b 1

echo [4/4] Copying config.json, players.csv, and README.txt into dist\FHMPlayerCreator\...
copy /y "config.json" "dist\FHMPlayerCreator\config.json" >nul
copy /y "players.csv" "dist\FHMPlayerCreator\players.csv" >nul
copy /y "README.txt" "dist\FHMPlayerCreator\README.txt" >nul
(
    echo @echo off
    echo setlocal
    echo cd /d "%%~dp0"
    echo "%%~dp0FHMPlayerCreator.exe" --randomize
    echo endlocal
) > "dist\FHMPlayerCreator\Generate_Random_CSV.bat"
if not exist "dist\FHMPlayerCreator\logs" mkdir "dist\FHMPlayerCreator\logs"

echo.
echo BUILD COMPLETE! Share the entire folder: dist\FHMPlayerCreator\
endlocal

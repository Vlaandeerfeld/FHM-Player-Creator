@echo off
setlocal
cd /d "%~dp0"

set "PY_VER=3.13.7"
set "PY_ZIP=build\python-%PY_VER%-embed-amd64.zip"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "PORTABLE_DIR=dist\FHMPlayerCreator_Portable"
set "PY_DIR=%PORTABLE_DIR%\python"
set "SITE_DST=%PY_DIR%\Lib\site-packages"
set "SITE_SRC=.build_venv\Lib\site-packages"

if not exist "%SITE_SRC%\rapidocr_onnxruntime" (
    echo ERROR: .build_venv is missing. Run build_exe.bat first or create .build_venv with requirements.txt.
    exit /b 1
)

echo [1/5] Ensuring official Python %PY_VER% embeddable zip is downloaded...
if not exist "build" mkdir "build"
if not exist "%PY_ZIP%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri '%PY_URL%' -OutFile '%PY_ZIP%' -UseBasicParsing"
    if errorlevel 1 exit /b 1
)

echo [2/5] Extracting embeddable Python into %PY_DIR%...
if exist "%PORTABLE_DIR%" rmdir /s /q "%PORTABLE_DIR%"
mkdir "%PY_DIR%" "%SITE_DST%" "%PORTABLE_DIR%\logs"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%PY_ZIP%' -DestinationPath '%PY_DIR%' -Force"
if errorlevel 1 exit /b 1

(
    echo python313.zip
    echo .
    echo Lib\site-packages
    echo ..
    echo import site
) > "%PY_DIR%\python313._pth"

echo [3/5] Copying modern MSVC CRT DLLs and runtime-only site-packages...
for %%D in (msvcp140.dll msvcp140_1.dll msvcp140_2.dll vcruntime140.dll vcruntime140_1.dll concrt140.dll) do (
    if exist "%SystemRoot%\System32\%%D" copy /y "%SystemRoot%\System32\%%D" "%PY_DIR%\%%D" >nul
)

robocopy "%SITE_SRC%" "%SITE_DST%" /E /NFL /NDL /NJH /NJS /NC /NS ^
    /XD pip setuptools pkg_resources wheel PyInstaller _pyinstaller_hooks_contrib altgraph pefile pywin32_ctypes __pycache__ ^
        pip-* setuptools-* wheel-* pyinstaller-* pyinstaller_hooks_contrib-* altgraph-* pefile-* pywin32_ctypes-*
if %ERRORLEVEL% GEQ 8 (
    echo ERROR: robocopy failed with exit code %ERRORLEVEL%.
    exit /b 1
)

for %%D in (concrt140.dll msvcp140.dll msvcp140_1.dll msvcp140_2.dll vcruntime140.dll vcruntime140_1.dll) do (
    if exist "%SITE_DST%\PyQt5\Qt5\bin\%%D" del /f /q "%SITE_DST%\PyQt5\Qt5\bin\%%D"
)

echo [4/5] Copying application files and assets...
for %%F in (main.py config_loader.py csv_randomizer.py fhm_dat_reader.py ocr_cv.py qt_templates.py fhm_ui.py config.json players.csv) do (
    copy /y "%%F" "%PORTABLE_DIR%\%%F" >nul
)
robocopy "assets" "%PORTABLE_DIR%\assets" /E /NFL /NDL /NJH /NJS /NC /NS
if %ERRORLEVEL% GEQ 8 exit /b 1

echo [5/5] Writing .bat launchers and README.txt...
(
    echo @echo off
    echo setlocal
    echo cd /d "%%~dp0"
    echo set "PYTHONNOUSERSITE=1"
    echo set "PYTHONPATH="
    echo "%%~dp0python\python.exe" -s "%%~dp0main.py" %%*
    echo endlocal
) > "%PORTABLE_DIR%\Run_Player_Creator.bat"

(
    echo @echo off
    echo setlocal
    echo cd /d "%%~dp0"
    echo set "PYTHONNOUSERSITE=1"
    echo set "PYTHONPATH="
    echo "%%~dp0python\python.exe" -s "%%~dp0main.py" --validate --no-pause
    echo echo.
    echo pause
    echo endlocal
) > "%PORTABLE_DIR%\Validate_CSV.bat"

(
    echo @echo off
    echo setlocal
    echo cd /d "%%~dp0"
    echo set "PYTHONNOUSERSITE=1"
    echo set "PYTHONPATH="
    echo "%%~dp0python\python.exe" -s "%%~dp0main.py" --randomize
    echo endlocal
) > "%PORTABLE_DIR%\Generate_Random_CSV.bat"

(
    echo ================================================================
    echo   FHM 11 STANDALONE PLAYER CREATOR ^(PORTABLE .BAT EDITION^)
    echo ================================================================
    echo.
    echo 100%% OFFLINE - NO PYTHON INSTALL - NO INTERNET REQUIRED!
    echo Runs using the officially signed Python 3.13 embeddable runtime
    echo bundled inside the "python" subfolder ^(avoids unsigned .exe warnings^).
    echo.
    echo HOW TO USE
    echo ----------
    echo 1. Keep ALL files and the "python" and "assets" folders together
    echo    inside this one directory.
    echo.
    echo 2. Open "config.json" in Notepad to set:
    echo      - save_file          : Your save name ^(without .lg^), e.g. "CHE"
    echo      - league_abbr        : Top-bar league abbreviation, e.g. "CHE"
    echo      - league_full_name   : Full league name, e.g. "Cuban Hockey Enterprise"
    echo      - commish_name       : Commissioner name in Select Manager
    echo      - commish_password   : Commissioner password ^(leave "" if none^)
    echo      - auto_save_on_finish: true or false
    echo.
    echo 3. Open "players.csv" in Excel or Notepad and add one row per player.
    echo    - Required column: main_position
    echo      ^(Goalie, Left Defenceman, Right Defenceman, Left Wing, Centre, Right Wing
    echo       -- US spellings and abbreviations like LD, RD, C, LW, RW, G also work!^)
    echo    - Set use_random_name to true to let FHM pick the name.
    echo    - Optional fields can be left blank to keep FHM's default.
    echo    - Height accepts inches ^(74^) OR feet-inches ^(6'2"^).
    echo    - DOB accepts YYYY-MM-DD, MM/DD/YYYY, or DD-MMM-YYYY.
    echo    - Ability / Potential: 0.5 to 5.0 in 0.5 increments.
    echo    - Post-creation EDIT fields ^(optional -- leave blank to skip^):
    echo        * current_team   : "Free Agent" or "Nation ^> League ^> Team"
    echo        * contracted_to  : "Free Agent" or "Nation ^> League ^> Team"
    echo        * league_rights  : "MHF:Team Name^|CJVC:Free"
    echo.
    echo 4. Make sure FHM 11 is set to 1920x1080 fullscreen/borderless windowed.
    echo.
    echo 5. ^(Optional^) Double-click "Generate_Random_CSV.bat" to generate a
    echo    randomized CSV ^(choose F/D/G counts, nationalities, year/star ranges^).
    echo    Double-click "Validate_CSV.bat" to check your CSV without launching FHM.
    echo.
    echo 6. Double-click "Run_Player_Creator.bat"!
    echo    - It validates config.json and players.csv BEFORE launching FHM.
    echo    - You get a 3-second countdown before mouse/keyboard control starts.
    echo    - EMERGENCY STOP: Move your mouse to the TOP-LEFT corner of your
    echo      screen or press Ctrl+C in the window.
    echo.
    echo 7. Logs are saved automatically in the "logs" subfolder.
    echo.
    echo ADVANCED FLAGS ^(from Command Prompt in this folder^)
    echo ----------------------------------------------------
    echo   Run_Player_Creator.bat --validate
    echo   Run_Player_Creator.bat --dry-run
    echo   Run_Player_Creator.bat --skip-launch
) > "%PORTABLE_DIR%\README.txt"

echo.
echo PORTABLE BUILD COMPLETE! Share the entire folder: %PORTABLE_DIR%\
endlocal

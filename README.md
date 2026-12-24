# FHM 11 Standalone Player Creator

> **Disclaimer:** This project was created with the assistance of AI.

An offline, standalone Windows automation tool for bulk-creating custom players in **Franchise Hockey Manager 11 (FHM 11)** from a CSV file, with built-in OCR verification, a July 1st safety guard, a randomized CSV generator, and an automated timing benchmark.

## Features

- **100% Offline**: Uses `rapidocr-onnxruntime` (CPU ONNX), PyQt5 template synthesis (`qt_templates.py`), and OpenCV—no PyTorch/CUDA, no external APIs, and no manual screenshot cropping required.
- **Automatic UI Skin Support (Dark & Default)**: When `"ui_skin": "auto"` is set in `config.json`, automatically detects FHM 11's active skin from `settings.dat`, parses the matching `dark.qss` / `default.qss` stylesheet and referenced skin assets, and tailors rendered Qt5 templates and checkbox detection to match.
- **CSV Bulk Creation**: Reads `players.csv` with flexible aliases (e.g., `C`/`Centre`, `LD`/`Left Defenceman`, `6'2"` or `74`, `MM/DD/YYYY` or `YYYY-MM-DD`).
- **Pre-Flight Validation**: Validates `config.json` and `players.csv` against your save's `nations.dat` and `template.dat` (with bundled JSON fallbacks) before launching FHM 11.
- **July 1st Safety Guard**: Verifies via top-bar OCR that the in-game date is **July 1st** before attempting to edit leagues or create players.
- **Optional Post-Creation Edits**: Supports assigning `current_team`, `contracted_to` (`"Free Agent"` or `"Nation > League > Team"`), and `league_rights` on the player `EDIT -> BIO/CONTRACT` tab.
- **Configurable Speed Multipliers**: Independently scale major screen transitions (`transition_delay_multiplier`) and clicks/typing (`click_delay_multiplier`) while preserving Qt5 double-click safety floors.
- **Automated Timing Benchmark**: `benchmark_timing.py` cold-launches FHM 11, sweeps speed multipliers down until a mistake appears, OCR-verifies the form before canceling (leaving your save untouched), and writes the fastest safe multipliers into `config.json`.
- **CSV Randomizer**: Generate realistic randomized `players.csv` batches by position counts (`--forwards`, `--defensemen`, `--goalies`) and weighted nationalities (`--nations`).

## Requirements

- Windows 10/11
- **Franchise Hockey Manager 11** set to **1920×1080** (fullscreen or borderless windowed)
- Python 3.10+ (or use `build_exe.bat` / `build_portable.bat` to package a standalone offline bundle)

## Quick Start

1. **Install dependencies** (in a virtual environment):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **Create your `config.json`**:
   Copy `config.example.json` to `config.json` and set your save name, league abbreviation/full name, and commissioner name/password:
   ```json
   {
       "save_file": "MySave",
       "league_abbr": "NHL",
       "league_full_name": "National Hockey League",
       "commish_name": "The Commish",
       "commish_password": "",
       "ui_skin": "auto",
       "fhm_install_dir": "",
       "transition_delay_multiplier": 1.0,
       "click_delay_multiplier": 1.0
   }
   ```
3. **Edit `players.csv`** (or generate one with `--randomize`):
   ```powershell
   python main.py --randomize --forwards 6 --defensemen 4 --goalies 2 --nations "Canada,USA"
   ```
4. **Validate and preview** before running live:
   ```powershell
   python main.py --validate
   python main.py --dry-run
   ```
5. **Run live**:
   ```powershell
   python main.py
   ```
   - **Emergency Stop**: Move your mouse to the **top-left corner** of the screen or press `Ctrl+C`.
   - Use `--skip-launch` if FHM 11 is already open and logged in on the main screen.
   - Use `--start-row N` to resume a large batch from row `N`.

## UI Skin Support (Dark & Default)

The tool supports both official FHM 11 skins (`dark` and `default`):

- **`"ui_skin": "auto"` (default in `config.json` / `config.example.json`)**: Auto-detects the currently active skin from FHM 11's `settings.dat` (`%APPDATA%\Out of the Park Developments\Franchise Hockey Manager 11\config\settings.dat`, located via the Windows Registry when available) with no startup prompt.
- **Manual override**: Set `"ui_skin": "dark"` or `"ui_skin": "default"` in `config.json`, or pass `--skin dark` / `--skin default` / `--skin auto` on the command line.
- **Stylesheet & asset tailoring**: Reads `<FHM11>\data\skins\<skin>\<skin>.qss` and samples its referenced `[%SKINPATH]` PNG textures (with calibrated built-in fallback palettes if the install folder cannot be found). If FHM 11 is installed in a non-standard location, set `"fhm_install_dir"` in `config.json`.
- **Checkbox & button polarity**: Automatically switches button templates and `Random Name` checkbox luminance detection to match the active skin.

## Timing Benchmark

To automatically tune `transition_delay_multiplier` and `click_delay_multiplier` for your PC:

1. Close FHM 11.
2. Run:
   ```powershell
   python benchmark_timing.py
   ```
   (or double-click `Run_Timing_Benchmark.bat`).

The benchmark steps down `1.0 → 0.85 → 0.70 → 0.55 → 0.40 → 0.25` (or steps up if `1.0` fails), verifies the filled form via OCR, clicks **Cancel** (never modifying your save), saves a JSON report in `logs/`, and updates `config.json` with a `+0.05` safety margin above the fastest passing step.

## Packaging Standalone Distributions

- **Portable Python Folder**: Run `build_portable.bat` to build `dist\FHMPlayerCreator_Portable\`.
- **Single-Folder `.exe`**: Run `build_exe.bat` to build `dist\FHMPlayerCreator\FHMPlayerCreator.exe`.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

# fhmPlayerCreator Project Rules

- **Strict Isolation from `simBotV4`**: Keep `fhmPlayerCreator` 100% standalone. Never import from `simBotV4` or add MariaDB, MQTT, Discord, or PyTorch/CUDA dependencies.
- **Offline End-User Packaging**: Use `rapidocr-onnxruntime`, PyQt5 template synthesis (`qt_templates.py`), and Unicode-safe OpenCV (`np.fromfile` + `cv2.imdecode`) rather than `easyocr` or CUDA PyTorch so non-Python users can run offline out of the box.
- **July 1st Safety Guard**: Enforce the top-right July 1st OCR check (`verify_is_july_first` / `NotJulyFirstError`) before player creation.
- **Dual Distribution Sync**: Whenever editing source `.py` / `.bat` / `config.json` files:
  1. Sync changes to `dist\FHMPlayerCreator_Portable\`.
  2. Rebuild `dist\FHMPlayerCreator\FHMPlayerCreator.exe` via `build_exe.bat` when `.exe` updates are requested (or before release).
  3. Verify `python -m unittest discover -s tests -v`, `--validate`, and `--dry-run` under both `.build_venv` and `dist\FHMPlayerCreator_Portable\python\python.exe`.

# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller --onedir spec for FHM 11 Standalone Player Creator.
Bundles RapidOCR ONNX models, PyQt5 offscreen plugin, Georama TTF,
fallback nation/template JSONs, and base UI PNG templates.
Excludes heavy unused ML libraries (PyTorch, EasyOCR, TensorFlow, etc.).
"""

import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None
project_dir = os.path.abspath(SPECPATH)

datas = [
    (os.path.join(project_dir, "assets"), "assets"),
]
datas += collect_data_files("rapidocr_onnxruntime", include_py_files=True)

binaries = []
binaries += collect_dynamic_libs("onnxruntime")
# Bundle modern MSVC CRT DLLs from System32 so the offline dist works on PCs with older VC++ redists
_sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
for _crt in ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"):
    _crt_path = os.path.join(_sys32, _crt)
    if os.path.isfile(_crt_path):
        binaries.append((_crt_path, "."))

hiddenimports = [
    "onnxruntime",
    "rapidocr_onnxruntime",
    "pyclipper",
    "shapely",
    "shapely.geometry",
    "cv2",
    "rapidfuzz",
    "pyperclip",
    "pyautogui",
    "PIL",
    "PyQt5",
    "PyQt5.QtCore",
    "PyQt5.QtGui",
    "PyQt5.QtWidgets",
] + collect_submodules("rapidocr_onnxruntime")

excludes = [
    "torch",
    "torchvision",
    "torchaudio",
    "easyocr",
    "tensorflow",
    "keras",
    "pandas",
    "scipy",
    "matplotlib",
    "tkinter",
    "pytest",
    "IPython",
    "jupyter",
]

a = Analysis(
    [os.path.join(project_dir, "main.py")],
    pathex=[project_dir],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FHMPlayerCreator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FHMPlayerCreator",
)

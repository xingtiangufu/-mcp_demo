# -*- mode: python ; coding: utf-8 -*-

import importlib.util
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


BASE_DIR = Path(globals().get("SPECPATH", ".")).resolve()
DIST_NAME = os.getenv("STARLIGHT_DIST_NAME", "StarLight_Assistant_Hotfix")


def existing_data(src: str, dest: str):
    path = BASE_DIR / src
    return [(str(path), dest)] if path.exists() else []


datas = []
datas += existing_data("static", "static")
datas += existing_data("prompts", "prompts")
datas += existing_data("tools", "tools")
datas += existing_data("config.json", ".")
datas += existing_data(".env", ".")
datas += existing_data(".env.example", ".")
datas += existing_data("character.png", ".")
for character_asset in BASE_DIR.glob("character_*.png"):
    datas += existing_data(character_asset.name, ".")

for root_file in (
    "app.py",
    "client_mcp.py",
    "security_server.py",
    "tts_engine.py",
    "desktop_voice.py",
    "emotion_mic.py",
    "hotkey_manager.py",
    "game_watcher.py",
    "character_overlay.py",
    "qt_compat.py",
    "setup_wizard.py",
):
    datas += existing_data(root_file, ".")

hiddenimports = [
    "openai",
    "flask",
    "dotenv",
    "jinja2",
    "werkzeug",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebChannel",
    "rank_bm25",
    "numpy",
    "scipy",
    "sounddevice",
    "pyaudio",
]
hiddenimports += collect_submodules("tools")

if importlib.util.find_spec("sklearn") is not None:
    hiddenimports += collect_submodules("sklearn")

if importlib.util.find_spec("whisper") is not None:
    hiddenimports.append("whisper")
    whisper_spec = importlib.util.find_spec("whisper")
    whisper_dir = Path(whisper_spec.origin).resolve().parent if whisper_spec and whisper_spec.origin else None
    if whisper_dir is not None:
        whisper_assets = whisper_dir / "assets"
        if whisper_assets.exists():
            datas.append((str(whisper_assets), "whisper/assets"))

icon_path = BASE_DIR / ".build_assets" / "starlight_assistant.ico"
icon_value = str(icon_path) if icon_path.exists() else None

block_cipher = None


a = Analysis(
    ["desktop_app.py"],
    pathex=[str(BASE_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PyQt5", "PyQt5.QtWebEngineWidgets", "PyQt5.QtWebChannel"],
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
    name=DIST_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=icon_value,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=DIST_NAME,
)

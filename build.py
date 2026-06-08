from __future__ import annotations

import os
import shutil
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
DIST_NAME = os.getenv("STARLIGHT_DIST_NAME", "StarLight_Assistant_Hotfix")
DIST_DIR = BASE_DIR / "dist" / DIST_NAME


def _build_icon() -> None:
    asset_dir = BASE_DIR / ".build_assets"
    icon_path = asset_dir / "starlight_assistant.ico"
    if icon_path.exists():
        return

    try:
        from PIL import Image, ImageDraw
    except Exception:
        return

    asset_dir.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 18, 238, 238), radius=54, fill=(15, 139, 141, 255))
    draw.rounded_rectangle((42, 42, 214, 214), radius=42, fill=(20, 54, 66, 255))
    draw.text((78, 80), "AI", fill=(246, 245, 245, 255))
    image.save(icon_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32)])


def _copy_if_exists(src: Path, dest: Path) -> None:
    if not src.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _copy_qt_runtime_fixes(dist_dir: Path) -> None:
    python_exe = Path(os.sys.executable).resolve()
    library_bin = python_exe.parent / "Library" / "bin"
    candidate = python_exe.parent / "Library" / "bin" / "jpeg8.dll"
    for qt_dir, qt_runtime in (("PyQt6", "Qt6"), ("PyQt5", "Qt5")):
        target = dist_dir / "_internal" / qt_dir / qt_runtime / "bin" / "jpeg8.dll"
        _copy_if_exists(candidate, target)

    # PyInstaller can collect OpenSSL DLLs from a different dependency first.
    # Force the DLLs that match this conda Python so `import ssl` works in the packaged app.
    for dll_name in ("libssl-3-x64.dll", "libcrypto-3-x64.dll"):
        _copy_if_exists(
            library_bin / dll_name,
            dist_dir / "_internal" / dll_name,
        )

    # Torch's CPU runtime can require extra MSVC DLLs that PyInstaller sometimes
    # leaves behind when building a windowed app. Copy them explicitly.
    for dll_name in (
        "concrt140.dll",
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "msvcp140_atomic_wait.dll",
        "msvcp140_codecvt_ids.dll",
        "vcomp140.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "vcruntime140_threads.dll",
    ):
        _copy_if_exists(
            library_bin / dll_name,
            dist_dir / "_internal" / dll_name,
        )


def _copy_character_state_assets(dist_dir: Path) -> None:
    internal_dir = dist_dir / "_internal"
    for asset in BASE_DIR.glob("character_*.png"):
        _copy_if_exists(asset, internal_dir / asset.name)


def main() -> None:
    _build_icon()

    try:
        import PyInstaller.__main__
    except ImportError as exc:
        raise SystemExit("PyInstaller is not installed. Run: pip install -r requirements_build.txt") from exc

    os.environ["MCP_QT_API"] = "pyqt6"
    PyInstaller.__main__.run([str(BASE_DIR / "mcp_demo.spec"), "--noconfirm", "--clean"])

    (DIST_DIR / "chat_data").mkdir(parents=True, exist_ok=True)
    (DIST_DIR / "uploads").mkdir(parents=True, exist_ok=True)
    _copy_if_exists(BASE_DIR / ".env", DIST_DIR / "_internal" / ".env")
    _copy_if_exists(BASE_DIR / ".env.example", DIST_DIR / ".env.example")
    _copy_character_state_assets(DIST_DIR)
    _copy_qt_runtime_fixes(DIST_DIR)

    print(f"Build complete! Distribute the entire `{DIST_DIR}` folder.")


if __name__ == "__main__":
    main()

from __future__ import annotations

from pathlib import Path

import cairosvg


BASE_DIR = Path(__file__).resolve().parent
SRC_DIR = BASE_DIR / "chapter3_diagrams"


def main() -> None:
    for svg_path in sorted(SRC_DIR.glob("*.svg")):
        png_path = svg_path.with_suffix(".png")
        cairosvg.svg2png(
            url=str(svg_path),
            write_to=str(png_path),
            output_width=2400,
            output_height=1400,
        )
        print(f"exported: {png_path.name}")


if __name__ == "__main__":
    main()

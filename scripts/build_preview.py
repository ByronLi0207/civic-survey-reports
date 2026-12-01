"""Render the README preview from the generated one-page board PDF."""

import argparse
from hashlib import sha256
from pathlib import Path

import pypdfium2 as pdfium
from PIL.PngImagePlugin import PngInfo


def render_board(source: Path):
    with pdfium.PdfDocument(source) as document:
        if len(document) != 1:
            raise ValueError("The board preview requires a one-page PDF")
        page = document[0]
        bitmap = page.render(scale=2)
        try:
            return bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()
            page.close()


def build(source: Path, destination: Path) -> None:
    info = PngInfo()
    info.add_text("Board PDF SHA-256", sha256(source.read_bytes()).hexdigest())
    render_board(source).save(destination, pnginfo=info, optimize=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    build(arguments.source, arguments.destination)

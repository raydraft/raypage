"""Create a printable, reusable A4 separator for the scan import preview.

No additional packages: OpenCV encodes the marker, PyMuPDF draws vector modules.
Run: uv run python scripts/generate_separator.py [output.pdf]
The preview detects this marker and proposes document boundaries for review.
"""
from pathlib import Path
import sys

import cv2
import numpy as np
import pymupdf

# Support both `python scripts/generate_separator.py` and module imports.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.scan_protocol import SEPARATOR_MARKER


def create_separator(path: Path):
    code = cv2.QRCodeEncoder_create().encode(SEPARATOR_MARKER)
    code = np.pad(code, 4, constant_values=255)
    doc = pymupdf.open()
    page = doc.new_page(width=595.276, height=841.89)
    black, gray = (0.12, 0.13, 0.15), (0.36, 0.38, 0.42)
    page.insert_text((50, 55), "Raypage", fontsize=18, fontname="hebo", color=black)
    page.insert_text((50, 76), "Out of mind, within reach.", fontsize=10, color=gray)
    page.insert_text((50, 115), "Dokumenttrenner", fontsize=32, fontname="hebo", color=black)
    page.insert_text((50, 145), "Nach diesem Blatt beginnt ein neues Dokument.", fontsize=13, color=gray)
    page.draw_line((50, 167), (545, 167), color=(0.8, 0.81, 0.83), width=0.7)

    size = 230  # ~81 mm; enough for robust detection in normal A4 scans.
    left, top = (page.rect.width-size)/2, 205
    module = size/code.shape[0]
    shape = page.new_shape()
    for y, row in enumerate(code):
        for x, value in enumerate(row):
            if value == 0:
                shape.draw_rect(pymupdf.Rect(left+x*module, top+y*module, left+(x+1)*module, top+(y+1)*module))
    shape.finish(color=None, fill=(0, 0, 0))
    shape.commit()
    page.insert_textbox(pymupdf.Rect(50, 455, 545, 477), "Ein QR-Code für alle deine Dokumente", fontsize=11, align=1, color=gray)

    page.insert_text((50, 520), "So legst du den Scan-Stapel zusammen", fontsize=15, fontname="hebo", color=black)
    instructions = [
        "1. Dieses Trennblatt vor das erste Dokument legen.",
        "2. Alle Seiten dieses Dokuments direkt dahinter einlegen.",
        "3. Vor das nächste Dokument eine weitere Kopie dieses Blatts legen.",
        "4. Den gesamten Stapel als ein mehrseitiges PDF scannen.",
    ]
    for i, text in enumerate(instructions):
        page.insert_text((50, 552+i*25), text, fontsize=11, color=black)
    page.insert_text((50, 681), "Wiederverwendbar. Für alle Dokumente dasselbe Trennblatt nutzen.", fontsize=11, color=gray)
    page.insert_text((50, 706), "Einseitig auf A4 drucken. Den QR-Code frei und vollständig lassen.", fontsize=11, color=gray)
    page.draw_line((50, 765), (545, 765), color=(0.8, 0.81, 0.83), width=0.7)
    page.insert_text((50, 791), "Scan-Trennblatt · Standard 1 · Ältere Trennblätter bleiben gültig.", fontsize=9, color=gray)
    doc.set_metadata({"title":"Raypage: Dokumenttrenner", "author":"Raypage", "subject":"Wiederverwendbares QR-Trennblatt für Stapelscans"})
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, deflate=True)
    doc.close()


def verify_separator(path: Path):
    # Verify the finished PDF, rather than only testing the pre-render QR array.
    with pymupdf.open(path) as doc:
        for dpi in (150, 300):
            pix = doc[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
            decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(pixels)
            if decoded != SEPARATOR_MARKER:
                raise RuntimeError(f"QR-Code im fertigen PDF bei {dpi} dpi nicht lesbar.")


if __name__ == "__main__":
    output = Path(sys.argv[1] if len(sys.argv)>1 else "assets/raypage-trennblatt.pdf")
    create_separator(output)
    verify_separator(output)
    print(f"Erstellt: {output} (QR im PDF bei 150 und 300 dpi geprüft)")

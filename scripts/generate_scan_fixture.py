"""Synthetic duplex scan for offline integration tests; contains no real records."""
from pathlib import Path
import sys
import pymupdf as fitz


def create_scan():
    with fitz.open() as pdf, fitz.open(Path(__file__).resolve().parents[1] / "assets/raypage-trennblatt.pdf") as separator:
        pdf.insert_pdf(separator)  # 1
        pdf.new_page()  # 2: back of separator
        p = pdf.new_page()  # 3: front of first invoice
        p.insert_text((60, 90), "FIKTIVE TESTRECHNUNG A. Gesamtkosten 100 Euro.", fontsize=12)
        p = pdf.new_page()  # 4: back of invoice
        p.insert_text((60, 90), "FIKTIVE RUECKSEITE A. Zahlungsbedingungen und Hinweise.", fontsize=12)
        pdf.insert_pdf(separator)  # 5
        pdf.new_page()  # 6: back of separator
        p = pdf.new_page()  # 7: one-sided letter
        p.insert_text((60, 90), "FIKTIVER BRIEF B. Dieser Brief dient nur als Testdokument.", fontsize=12)
        pdf.new_page()  # 8: back of letter
        return pdf.tobytes(garbage=4, deflate=True)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(create_scan())
    print(f"Fiktiver Scan mit 8 Seiten erstellt: {path}")

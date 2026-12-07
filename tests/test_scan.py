import pymupdf as fitz
import cv2
import numpy as np
from pathlib import Path
import pytest
from fastapi.testclient import TestClient


def test_separator_requires_login(app):
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/scan/separator").status_code == 401


def test_separator_is_printable_a4_pdf(client):
    response = client.get("/api/scan/separator")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["cache-control"] == "no-store"
    with fitz.open(stream=response.content, filetype="pdf") as pdf:
        assert len(pdf) == 1
        assert abs(pdf[0].rect.width - 595.276) < 1
        assert abs(pdf[0].rect.height - 841.89) < 1
        assert "Raypage" in pdf[0].get_text()
        assert "Out of mind, within reach." in pdf[0].get_text()
        assert pdf.metadata["author"] == "Raypage"
        assert "raypage-trennblatt.pdf" in response.headers["content-disposition"]
    assert client.get("/api/documents").json() == []


@pytest.mark.parametrize("dpi", [150, 300])
def test_new_and_original_printed_sheets_use_identical_protocol(dpi):
    root = Path(__file__).resolve().parents[1]
    for path in (root / "assets/raypage-trennblatt.pdf",
                 root / "tests/fixtures/legacy-fundstelle-trennblatt.pdf"):
        with fitz.open(path) as pdf:
            pix = pdf[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
            pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
            decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(pixels)
            # Literal pins the already printed format; do not derive it from
            # the generator's constant or a branding change could break both.
            assert decoded == "FUNDSTELLE:SEPARATOR:V1"

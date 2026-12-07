"""Validierung, lokale Textextraktion (PyMuPDF), lokales OCR (RapidOCR) und Chunking."""
from __future__ import annotations

import io
import threading
from pathlib import Path
from dataclasses import dataclass, field

import pymupdf as fitz  # PyMuPDF

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 100
MAX_PIXELS = 40_000_000
MIN_TEXT_CHARS = 25  # darunter gilt die Seite als gescannt -> OCR
SCAN_IMAGE_COVERAGE = 0.6  # Anteil der Seitenfläche, der von Bildern bedeckt ist
SCAN_MAX_TEXT_CHARS = 120  # kurzer Text (z. B. Wasserzeichen) auf Bildseite -> trotzdem OCR
CHUNK_MIN, CHUNK_MAX = 1200, 2200
RENDER_MAX_DIM = 1600
OCR_MODEL_PATH = Path(__file__).resolve().parents[1] / "assets/ocr/latin_PP-OCRv5_rec_mobile.onnx"


class ExtractionError(Exception):
    """Nutzerlesbare (deutsche) Fehlermeldung."""


class _ProgressError(Exception):
    def __init__(self, original):
        self.original = original


@dataclass
class Unit:
    text: str
    rect: tuple[float, float, float, float]  # normalisiert
    block: int

    def __post_init__(self):
        self.text = self.text.replace("\x00", "")


@dataclass
class Prepared:
    pdf_bytes: bytes
    mime: str
    page_count: int
    units: list[list[Unit]] = field(default_factory=list)  # je Seite
    ocr_pages: int = 0


def sniff(data: bytes) -> str | None:
    if b"%PDF-" in data[:1024]:
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


_ocr_engine = None
_ocr_lock = threading.Lock()


def ocr_image(png: bytes) -> list[tuple[list[list[float]], str, float]]:
    """Lokales OCR. Liefert (Eckpunkte in Pixeln, Text, Konfidenz). Tests dürfen das ersetzen."""
    global _ocr_engine
    import numpy as np
    from PIL import Image

    with _ocr_lock:
        if _ocr_engine is None:
            import rapidocr
            from rapidocr import RapidOCR, LangRec, ModelType, OCRVersion

            models = Path(rapidocr.__file__).resolve().parent / "models"
            # Explicit bundled paths prevent downloads, including on first use.
            _ocr_engine = RapidOCR(params={
                "Global.log_level": "warning",
                "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
                "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
                "Rec.model_path": str(OCR_MODEL_PATH),
                "Rec.lang_type": LangRec.LATIN,
                "Rec.model_type": ModelType.MOBILE,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
            })
        arr = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
        result = _ocr_engine(arr)
    if result.boxes is None or result.txts is None or result.scores is None:
        return []
    return [(box.tolist(), text, float(score))
            for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True)]


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, v))


def _norm(rect, w: float, h: float):
    x0, y0, x1, y1 = rect
    return (round(_clamp(x0 / w), 5), round(_clamp(y0 / h), 5),
            round(_clamp(x1 / w), 5), round(_clamp(y1 / h), 5))


def _pdf_units(page) -> list[Unit]:
    rect = page.rect
    w, h = rect.width, rect.height
    out: list[Unit] = []
    d = page.get_text("dict")
    for bi, block in enumerate(d.get("blocks", [])):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            if not text:
                continue
            r = fitz.Rect(line["bbox"]) * page.rotation_matrix
            r.normalize()
            out.append(Unit(text, _norm((r.x0 - rect.x0, r.y0 - rect.y0, r.x1 - rect.x0, r.y1 - rect.y0), w, h), bi))
    return out


def _image_coverage(page) -> float:
    """Anteil der Seitenfläche, der von eingebetteten Bildern bedeckt ist (grob, Rasterzellen)."""
    r = page.rect
    try:
        infos = page.get_image_info()
    except Exception:
        return 0.0
    n = 40
    cells: set[tuple[int, int]] = set()
    for info in infos:
        b = fitz.Rect(info.get("bbox", (0, 0, 0, 0))) & r
        if b.is_empty or b.width <= 0 or b.height <= 0:
            continue
        x0, x1 = int((b.x0 - r.x0) / r.width * n), min(n - 1, int((b.x1 - r.x0) / r.width * n - 1e-9))
        y0, y1 = int((b.y0 - r.y0) / r.height * n), min(n - 1, int((b.y1 - r.y0) / r.height * n - 1e-9))
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                cells.add((x, y))
    return len(cells) / (n * n)


def _looks_scanned(page, text_chars: int) -> bool:
    if text_chars < MIN_TEXT_CHARS:
        return True
    return text_chars < SCAN_MAX_TEXT_CHARS and _image_coverage(page) >= SCAN_IMAGE_COVERAGE


def _ocr_units(page) -> list[Unit]:
    r = page.rect
    zoom = min(3.0, 2000.0 / max(r.width, r.height))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    items = []
    for pts, text, score in ocr_image(pix.tobytes("png")):
        text = (text or "").strip()
        if not text or score < 0.5:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        items.append((min(ys), min(xs), max(ys), max(xs), text))
    items.sort(key=lambda t: (round(t[0] / 8), t[1]))
    units: list[Unit] = []
    block, prev_bottom, prev_h = 0, None, None
    for top, left, bottom, right, text in items:
        height = max(bottom - top, 1.0)
        if prev_bottom is not None and top - prev_bottom > 1.5 * (prev_h or height):
            block += 1
        prev_bottom, prev_h = bottom, height
        units.append(Unit(text, _norm((left, top, right, bottom), pix.width, pix.height), block))
    return units


def _image_to_pdf(data: bytes) -> bytes:
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_PIXELS:
            raise ExtractionError("Das Bild ist zu groß (maximal 40 Megapixel).")
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, "white")
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        else:
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        doc = fitz.open(stream=buf.getvalue(), filetype="png")
        return doc.convert_to_pdf()
    except ExtractionError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, RuntimeError):
        raise ExtractionError("Das Bild ist ungültig oder beschädigt.")


def prepare(data: bytes, progress=None, force_ocr=False, refresh_scans=False) -> Prepared:
    def notify(*args):
        if progress:
            try:
                progress(*args)
            except Exception as exc:
                raise _ProgressError(exc) from exc
    if not data:
        raise ExtractionError("Die Datei ist leer.")
    if len(data) > MAX_BYTES:
        raise ExtractionError("Die Datei ist größer als 25 MB.")
    kind = sniff(data)
    if kind is None:
        raise ExtractionError("Nur PDF-, JPEG- und PNG-Dateien werden unterstützt.")
    pdf_bytes = data if kind == "application/pdf" else _image_to_pdf(data)
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        raise ExtractionError("Die PDF-Datei ist ungültig oder beschädigt.")
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise ExtractionError("Verschlüsselte oder passwortgeschützte PDF-Dateien werden nicht unterstützt.")
        n = doc.page_count
        if n < 1:
            raise ExtractionError("Das Dokument enthält keine Seiten.")
        if n > MAX_PAGES:
            raise ExtractionError("Das Dokument hat mehr als 100 Seiten.")
        units: list[list[Unit]] = []
        ocr_pages = 0
        try:
            for i in range(n):
                notify("reading", i, n)
                page = doc[i]
                if page.rect.width < 1 or page.rect.height < 1 or max(page.rect.width, page.rect.height) > 20000:
                    raise ExtractionError("Das Dokument hat ungültige Seitenmaße.")
                u = _pdf_units(page)
                if (force_ocr or (refresh_scans and _image_coverage(page) >= SCAN_IMAGE_COVERAGE)
                        or _looks_scanned(page, sum(len(x.text) for x in u))):
                    notify("ocr", i, n)
                    try:
                        recognized = _ocr_units(page)
                    except Exception:
                        raise ExtractionError("Die Texterkennung (OCR) ist fehlgeschlagen.")
                    if recognized:  # nur tatsächlich erkannte Seiten zählen; sonst eingebetteten Text behalten
                        u = recognized
                        ocr_pages += 1
                units.append(u)
                notify("reading", i + 1, n)
        except _ProgressError as exc:
            raise exc.original
        except ExtractionError:
            raise
        except Exception:
            raise ExtractionError("Die PDF-Datei ist ungültig oder beschädigt.")
        if not any(units):
            raise ExtractionError("Im Dokument wurde kein Text gefunden.")
        return Prepared(pdf_bytes, kind, n, units, ocr_pages)
    finally:
        doc.close()


def _union(rects):
    return [min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects)]


def _make_chunk(page: int, units: list[Unit]) -> dict:
    parts: list[str] = []
    by_block: dict[int, list] = {}
    last_block = None
    for u in units:
        if last_block is not None:
            parts.append("\n\n" if u.block != last_block else "\n")
        parts.append(u.text)
        last_block = u.block
        by_block.setdefault(u.block, []).append(u.rect)
    return {"page": page, "text": "".join(parts), "boxes": [_union(r) for r in by_block.values()],
            "lines": [{"text": u.text, "rect": list(u.rect)} for u in units]}


def build_chunks(units_per_page: list[list[Unit]]) -> list[dict]:
    """Chunks von ca. 1200-2200 Zeichen aus benachbarten Blöcken derselben Seite."""
    chunks: list[dict] = []
    for pno, units in enumerate(units_per_page, start=1):
        cur: list[Unit] = []
        size = 0
        for u in units:
            new_block = bool(cur) and u.block != cur[-1].block
            if cur and (size + len(u.text) + 1 > CHUNK_MAX or (size >= CHUNK_MIN and new_block)):
                chunks.append(_make_chunk(pno, cur))
                cur, size = [], 0
            cur.append(u)
            size += len(u.text) + 1
        if cur:
            chunks.append(_make_chunk(pno, cur))
    return chunks


def render_dims(width: float, height: float) -> tuple[int, int, float]:
    scale = RENDER_MAX_DIM / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale)), scale


def render_page_png(pdf_path: str, page_no: int) -> tuple[bytes, int, int]:
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_no - 1]
        w, h, scale = render_dims(page.rect.width, page.rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(w / page.rect.width, h / page.rect.height), alpha=False)
        return pix.tobytes("png"), pix.width, pix.height
    finally:
        doc.close()

import io
from pathlib import Path

import pymupdf as fitz
import pytest
from PIL import Image

from backend import extraction, scan_import
from backend.db import connect
from conftest import make_pdf, upload
from scripts.generate_scan_fixture import create_scan


@pytest.fixture
def scan(client, monkeypatch):
    # Text pages stay real; blank pages do not need an OCR model in unit tests.
    monkeypatch.setattr(extraction, "_ocr_units", lambda page: [])
    response = upload(client, create_scan(), "duplex.pdf", title="Scan-Stapel")
    assert response.status_code == 200
    return response.json()


def preview(client, scan, **kwargs):
    return client.post(f"/api/versions/{scan['version']['id']}/scan-preview", **kwargs)


def commit(client, scan, plan=None, **kwargs):
    return client.post(f"/api/versions/{scan['version']['id']}/scan-commit", json=plan or {
        "groups": [{"title": "Rechnung A", "pages": [3, 4]}, {"title": "Brief B", "pages": [7]}],
        "excluded_pages": [1, 2, 5, 6, 8],
    }, **kwargs)


def test_preview_detects_separator_and_blank_but_preserves_original(client, scan):
    before = client.get(f"/api/versions/{scan['version']['id']}/file").content
    response = preview(client, scan)
    assert response.status_code == 200
    pages = response.json()["pages"]
    assert [p["number"] for p in pages if p["separator"]] == [1, 5]
    assert [p["number"] for p in pages if p["blank_candidate"]] == [2, 6, 8]
    assert client.get(f"/api/versions/{scan['version']['id']}/file").content == before
    assert len(client.get("/api/documents").json()) == 1


def test_confirm_creates_parts_and_preserves_original_and_all_versions(client, app, scan):
    document_id = scan["document"]["id"]
    before = client.get(f"/api/versions/{scan['version']['id']}/file").content
    response = commit(client, scan)
    assert response.status_code == 200, response.text
    docs = client.get("/api/documents").json()
    assert {d["title"]: d["latest_version"]["page_count"] for d in docs} == {"Rechnung A": 2, "Brief B": 1}
    for d in docs:
        data = client.get(f"/api/versions/{d['latest_version']['id']}/file").content
        with fitz.open(stream=data, filetype="pdf") as part:
            text = " ".join(p.get_text() for p in part)
            assert "Dokumenttrenner" not in text
            if d["title"] == "Rechnung A":
                assert "RUECKSEITE" in text and "BRIEF B" not in text
            else:
                assert "BRIEF B" in text and "RECHNUNG A" not in text
    assert [d["id"] for d in client.get("/api/documents?trashed=true").json()] == [document_id]
    assert commit(client, scan).status_code == 409  # Retry cannot create duplicates.
    assert client.post(f"/api/documents/{document_id}/restore").status_code == 200
    assert client.get(f"/api/versions/{scan['version']['id']}/file").content == before
    c = connect(app.state.settings.db_path)
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()


def test_manual_split_without_separators_and_keep_blank(client, monkeypatch):
    monkeypatch.setattr(extraction, "_ocr_units", lambda p: [])
    result = upload(client, make_pdf(["Rechnung eins mit ausreichend Text", "", "Brief zwei mit ausreichend Text"])).json()
    assert not any(p["separator"] for p in preview(client, result).json()["pages"])
    r = commit(client, result, {"groups": [{"title": "A", "pages": [1, 2]}, {"title": "B", "pages": [3]}], "excluded_pages": []})
    assert r.status_code == 200
    assert sorted(d["latest_version"]["page_count"] for d in client.get("/api/documents").json()) == [1, 2]


@pytest.mark.parametrize("pages,excluded", [([3, 4], [1, 2, 5, 6]), ([3, 3], [1, 2, 5, 6, 7, 8]),
                                         ([4, 3], [1, 2, 5, 6, 7, 8]), ([0, 3], [1, 2, 5, 6, 7, 8]),
                                         ([3, 9], [1, 2, 5, 6, 7, 8])])
def test_invalid_page_plan_cannot_drop_duplicate_or_reorder_pages(client, scan, pages, excluded):
    assert commit(client, scan, {"groups": [{"title": "X", "pages": pages}], "excluded_pages": excluded}).status_code == 422
    assert len(client.get("/api/documents").json()) == 1
    assert client.get("/api/documents?trashed=true").json() == []


def test_workspace_and_version_isolation(client, second_client, scan):
    assert preview(second_client, scan).status_code == 404
    assert commit(second_client, scan).status_code == 404
    other = client.post("/api/workspaces", json={"name": "Andere Ablage"}).json()["id"]
    assert preview(client, scan, headers={"X-Workspace-ID": other}).status_code == 404
    assert commit(client, scan, headers={"X-Workspace-ID": other}).status_code == 404
    assert upload(client, make_pdf(["Eine neue Version wurde hochgeladen"]), document_id=scan["document"]["id"]).status_code == 200
    assert preview(client, scan).status_code == 409
    assert commit(client, scan).status_code == 409


def test_failed_second_file_rolls_back_all_new_documents(client, app, scan, monkeypatch):
    real = scan_import._write
    calls = 0
    def fail_second(path, data):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk full")
        real(path, data)
    monkeypatch.setattr(scan_import, "_write", fail_second)
    assert commit(client, scan).status_code == 500
    assert len(client.get("/api/documents").json()) == 1
    assert client.get("/api/documents?trashed=true").json() == []
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 1


def test_permission_rechecked_after_extraction(client, app, scan, monkeypatch):
    real = extraction.prepare
    def revoke(data):
        c = connect(app.state.settings.db_path)
        c.execute("DELETE FROM workspace_members")
        c.close()
        return real(data)
    monkeypatch.setattr(extraction, "prepare", revoke)
    assert commit(client, scan).status_code == 404
    c = connect(app.state.settings.db_path)
    assert c.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    assert c.execute("SELECT deleted_at FROM documents").fetchone()[0] is None
    c.close()
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 1


def test_database_failure_publishes_no_partial_parts(client, app, scan):
    c = connect(app.state.settings.db_path)
    c.execute("CREATE TRIGGER reject_second_part BEFORE INSERT ON documents WHEN NEW.title='Brief B' "
              "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
    before_chunks = c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    try:
        assert commit(client, scan).status_code == 500
        assert c.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM versions").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == before_chunks
        assert c.execute("SELECT deleted_at FROM documents").fetchone()[0] is None
        assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 1
    finally:
        c.close()


def test_split_newest_keeps_older_original_versions(client, scan):
    newer = upload(client, create_scan(), "neu.pdf", document_id=scan["document"]["id"])
    # PyMuPDF emits a fresh PDF id, producing a distinct immutable version.
    assert newer.status_code == 200
    assert commit(client, newer.json()).status_code == 200
    trashed = client.get("/api/documents?trashed=true").json()
    assert trashed[0]["version_count"] == 2
    assert client.post(f"/api/documents/{scan['document']['id']}/restore").status_code == 200
    assert len(client.get(f"/api/documents/{scan['document']['id']}/versions").json()) == 2


def test_blank_only_part_rejected_before_any_change(client, scan):
    assert commit(client, scan, {"groups": [{"title": "Leer", "pages": [2]}], "excluded_pages": [1, 3, 4, 5, 6, 7, 8]}).status_code == 422
    assert client.get("/api/documents?trashed=true").json() == []


@pytest.mark.parametrize("sheet", ["assets/raypage-trennblatt.pdf", "tests/fixtures/legacy-fundstelle-trennblatt.pdf"])
def test_scanned_rotated_separator_and_visual_nonblank_without_text(client, monkeypatch, sheet):
    monkeypatch.setattr(extraction, "_ocr_units", lambda page: [])
    with fitz.open(Path(__file__).resolve().parents[1] / sheet) as fixture, fitz.open() as pdf:
        png = fixture[0].get_pixmap(dpi=120).tobytes("png")
        image = Image.open(io.BytesIO(png)).rotate(90, expand=True)
        buf = io.BytesIO(); image.save(buf, format="PNG")
        p = pdf.new_page(width=image.width, height=image.height)
        p.insert_image(p.rect, stream=buf.getvalue())
        p = pdf.new_page()
        p.draw_rect(fitz.Rect(100, 100, 300, 300), fill=(0, 0, 0))
        p = pdf.new_page()
        p.insert_text((60, 90), "Testtext damit das Dokument gespeichert werden kann.")
        result = upload(client, pdf.tobytes()).json()
    pages = preview(client, result).json()["pages"]
    assert pages[0]["separator"]
    assert not pages[1]["blank_candidate"]  # No OCR text is not proof of an empty page.

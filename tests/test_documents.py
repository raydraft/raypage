import io
import json
import sqlite3

import pymupdf as fitz
from PIL import Image, ImageDraw

from backend import extraction
from conftest import make_pdf, upload

LONG = "\n".join(f"Zeile {i} mit einigem Text zur Rechnung Nummer {i}" for i in range(80))


def test_upload_pdf_and_listing(client, fake_rag):
    r = upload(client, make_pdf(["Seite eins Strom 1248,60 Gesamtbetrag", "Seite zwei mit genug Text hier"]), "Rechnung.pdf", title="Strom")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["title"] == "Strom" and body["document"]["version_count"] == 1
    assert body["version"]["number"] == 1 and body["version"]["page_count"] == 2
    assert "warning" not in body
    # The fake indexer stores no vectors; the response must not claim semantic readiness.
    assert body["version"]["index_status"] == "keyword_only"
    assert fake_rag.calls["index"] == [body["version"]["id"]]
    docs = client.get("/api/documents").json()
    assert len(docs) == 1 and docs[0]["latest_version"]["filename"] == "Rechnung.pdf"


def test_versioning_and_duplicates(client):
    first = make_pdf(["Version eins"])
    d = upload(client, first, "a.pdf").json()["document"]["id"]
    r = upload(client, make_pdf(["Version zwei"]), "ganz_anders.pdf", document_id=d, note="korrigiert")
    assert r.status_code == 200 and r.json()["version"]["number"] == 2
    assert r.json()["document"]["latest_version"]["note"] == "korrigiert"
    assert upload(client, first, "b.pdf", document_id=d).status_code == 409
    same = make_pdf(["Version drei"])
    assert upload(client, same, "c.pdf", document_id=d).status_code == 200
    assert upload(client, same, "d.pdf", document_id=d).status_code == 409
    vs = client.get(f"/api/documents/{d}/versions").json()
    assert [v["number"] for v in vs][:2] == [vs[0]["number"], vs[0]["number"] - 1]
    assert vs[0]["number"] == max(v["number"] for v in vs)
    assert client.get("/api/documents").json()[0]["version_count"] == len(vs)


def test_rejects_bad_files(client):
    assert upload(client, b"", "a.pdf").status_code == 422
    assert upload(client, b"nur text", "a.pdf").status_code == 422
    assert upload(client, b"%PDF-1.4 kaputt", "a.pdf").status_code == 422
    doc = fitz.open()
    doc.new_page().insert_text((50, 50), "geheim geheim geheim geheim geheim")
    enc = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    r = upload(client, enc, "enc.pdf")
    assert r.status_code == 422 and "Verschlüsselt" in r.json()["detail"]
    many = fitz.open()
    for _ in range(101):
        many.new_page().insert_text((50, 50), "Seite mit genug Text fuer die Pruefung hier")
    assert upload(client, many.tobytes(), "viel.pdf").status_code == 422
    assert upload(client, make_pdf([""]), "leer.pdf", ).status_code == 422
    r = upload(client, make_pdf(["x"]), "a.pdf", document_id="nicht-uuid")
    assert r.status_code == 404


def test_blank_pdf_without_ocr_text_rejected(client, monkeypatch):
    monkeypatch.setattr(extraction, "ocr_image", lambda png: [])
    doc = fitz.open()
    doc.new_page()
    assert upload(client, doc.tobytes(), "leer.pdf").status_code == 422


def test_chunks_geometry_and_page_endpoints(client):
    r = upload(client, make_pdf([LONG, "Kurz Seite zwei mit etwas mehr Text hier"]), "x.pdf").json()
    vid = r["version"]["id"]
    p1 = client.get(f"/api/versions/{vid}/pages/1").json()
    ws = client.get("/api/workspaces").json()[0]["id"]
    assert p1["page"] == 1 and p1["image_url"] == f"/api/versions/{vid}/pages/1/image?workspace_id={ws}"
    assert max(p1["width"], p1["height"]) == 1600 and len(p1["blocks"]) >= 2
    for b in p1["blocks"]:
        assert 1000 <= len(b["text"]) <= 2300 or b is p1["blocks"][-1]
        for box in b["boxes"]:
            assert len(box) == 4 and all(0 <= v <= 1 for v in box) and box[0] <= box[2] and box[1] <= box[3]
    assert "Zeile 0 mit" in p1["blocks"][0]["text"]
    p2 = client.get(f"/api/versions/{vid}/pages/2").json()
    assert all("Zeile" not in b["text"] for b in p2["blocks"])  # Chunks bleiben auf einer Seite
    assert client.get(f"/api/versions/{vid}/pages/3").status_code == 404
    assert client.get(f"/api/versions/{vid}/pages/0").status_code == 404
    img = client.get(f"/api/versions/{vid}/pages/1/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert "no-store" in img.headers["cache-control"] and img.content.startswith(b"\x89PNG")
    assert max(Image.open(io.BytesIO(img.content)).size) <= 1601
    f = client.get(f"/api/versions/{vid}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF") and "no-store" in f.headers["cache-control"]
    assert f.headers["content-disposition"].startswith("inline")
    assert f.headers["x-content-type-options"] == "nosniff"


def test_header_injection_in_filename(client):
    r = upload(client, make_pdf(["Inhalt mit genug Text zum Speichern"]), 'a"\r\nX-Evil: 1/../../x.pdf')
    assert r.status_code == 200
    f = client.get(f"/api/versions/{r.json()['version']['id']}/file")
    assert "x-evil" not in f.headers and "\n" not in f.headers["content-disposition"]


def test_rotated_page_boxes_in_range(client):
    r = upload(client, make_pdf(["Gedrehte Seite mit Text zum Testen der Boxen"], rotate=90), "r.pdf")
    p = client.get(f"/api/versions/{r.json()['version']['id']}/pages/1").json()
    for b in p["blocks"]:
        for box in b["boxes"]:
            assert all(0 <= v <= 1 for v in box)


def _image(fmt="PNG"):
    img = Image.new("RGB", (800, 300), "white")
    ImageDraw.Draw(img).text((20, 20), "RECHNUNG 1248,60 EUR", fill="black")
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def test_image_upload_uses_ocr_and_stores_original(client, app, monkeypatch):
    calls = []

    def fake_ocr(png):
        calls.append(1)
        return [([[10, 10], [400, 10], [400, 40], [10, 40]], "Rechnung 1248,60 EUR", 0.95),
                ([[10, 60], [300, 60], [300, 90], [10, 90]], "unsicher", 0.1)]

    monkeypatch.setattr(extraction, "ocr_image", fake_ocr)
    for fmt, name in (("PNG", "scan.png"), ("JPEG", "scan.jpg")):
        r = upload(client, _image(fmt), name)
        assert r.status_code == 200, r.text
        assert "OCR" in r.json()["warning"]
        vid = r.json()["version"]["id"]
        blocks = client.get(f"/api/versions/{vid}/pages/1").json()["blocks"]
        assert blocks[0]["text"] == "Rechnung 1248,60 EUR"  # unsichere Zeile verworfen
        assert client.get(f"/api/versions/{vid}/file").content.startswith(b"%PDF")
    assert len(calls) == 2
    assert len(list(app.state.settings.uploads_dir.glob("*.orig"))) == 2


def test_real_local_ocr_smoke(client):
    img = Image.new("RGB", (900, 200), "white")
    d = ImageDraw.Draw(img)
    from PIL import ImageFont
    try:
        font = ImageFont.load_default(size=48)
    except TypeError:
        font = None
    d.text((20, 60), "RECHNUNG 1248", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    r = upload(client, buf.getvalue(), "ocr.png")
    assert r.status_code == 200, r.text
    blocks = client.get(f"/api/versions/{r.json()['version']['id']}/pages/1").json()["blocks"]
    assert "1248" in blocks[0]["text"]


def test_fake_image_bytes_rejected(client):
    assert upload(client, b"\x89PNG\r\n\x1a\nkaputt", "x.png").status_code == 422
    assert upload(client, b"GIF89a....", "x.gif").status_code == 422


def test_index_failure_keeps_document_with_warning(client, fake_rag):
    def boom(conn, vid):
        raise RuntimeError("secret-token-123")
    fake_rag.index_version = boom
    r = upload(client, make_pdf(["Dokument mit ausreichend Text fuer Test"]), "a.pdf")
    assert r.status_code == 200 and "Stichwortsuche" in r.json()["warning"]
    assert "secret" not in r.text
    assert r.json()["version"]["index_status"] == "keyword_only"
    assert len(client.get("/api/documents").json()) == 1


def test_index_warning_passthrough(client, fake_rag):
    fake_rag.index_version = lambda conn, vid: "Embeddings nicht verfügbar."
    r = upload(client, make_pdf(["Dokument mit ausreichend Text fuer Test"]), "a.pdf")
    assert r.json()["warning"] == "Embeddings nicht verfügbar."
    assert r.json()["version"]["index_status"] == "keyword_only"


def test_ownership_isolation(client, second_client):
    r = upload(client, make_pdf(["Privates Dokument mit genug Text"]), "a.pdf").json()
    did, vid = r["document"]["id"], r["version"]["id"]
    cid = client.post("/api/conversations").json()["id"]
    client.post("/api/chat", json={"conversation_id": cid, "question": "Hallo?"})
    b = second_client
    assert b.get("/api/documents").json() == []
    for url in (f"/api/documents/{did}/versions", f"/api/versions/{vid}/pages/1",
                f"/api/versions/{vid}/pages/1/image", f"/api/versions/{vid}/file",
                f"/api/conversations/{cid}/messages"):
        assert b.get(url).status_code == 404, url
        assert client.get(url).status_code == 200, url
    assert upload(b, make_pdf(["Fremde neue Version mit Text"]), "b.pdf", document_id=did).status_code == 404
    assert b.post("/api/chat", json={"conversation_id": cid, "question": "x"}).status_code == 404
    assert b.get("/api/conversations").json() == []
    assert len(client.get(f"/api/documents/{did}/versions").json()) == 1


def test_unauthenticated_everything_401(app):
    from fastapi.testclient import TestClient
    with TestClient(app, base_url="http://localhost") as c:
        zero = "00000000-0000-4000-8000-000000000000"
        for m, u in (("get", "/api/documents"), ("post", "/api/documents"), ("get", f"/api/versions/{zero}/file"),
                     ("get", f"/api/versions/{zero}/pages/1"), ("get", f"/api/versions/{zero}/pages/1/image"),
                     ("get", "/api/conversations"), ("post", "/api/conversations"), ("post", "/api/chat"),
                     ("post", "/api/demo"), ("get", f"/api/documents/{zero}/versions")):
            assert getattr(c, m)(u).status_code == 401, u


def test_schema_and_pragmas(app):
    from backend.db import connect
    conn = connect(app.state.settings.db_path)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(versions)")}
    assert {"id", "document_id", "number", "filename", "file_path", "mime_type", "sha256", "page_count",
            "created_at", "note", "index_status"} <= cols
    assert isinstance(conn.row_factory, type(sqlite3.Row)) or conn.row_factory is sqlite3.Row
    conn.close()


def test_chunks_stored_with_json_boxes(client, app):
    r = upload(client, make_pdf([LONG]), "x.pdf").json()
    from backend.db import connect
    conn = connect(app.state.settings.db_path)
    rows = conn.execute("SELECT * FROM chunks WHERE version_id=?", (r["version"]["id"],)).fetchall()
    assert rows and all(json.loads(x["boxes"]) and x["embedding"] is None for x in rows)
    conn.close()


def test_chunks_store_lines_with_rects(client, app):
    r = upload(client, make_pdf([LONG]), "x.pdf").json()
    from backend.db import connect
    conn = connect(app.state.settings.db_path)
    rows = conn.execute("SELECT text, lines FROM chunks WHERE version_id=?", (r["version"]["id"],)).fetchall()
    conn.close()
    assert rows
    for row in rows:
        lines = json.loads(row["lines"])
        joined = "".join(ln["text"] for ln in lines)
        assert lines and joined == row["text"].replace("\n", "")
        for ln in lines:
            assert len(ln["rect"]) == 4 and all(0 <= v <= 1 for v in ln["rect"])


def test_build_chunks_returns_lines():
    units = [[extraction.Unit("Erste Zeile", (0.1, 0.1, 0.5, 0.15), 0),
              extraction.Unit("Zweite Zeile", (0.1, 0.16, 0.5, 0.2), 0)]]
    c = extraction.build_chunks(units)[0]
    assert c["lines"] == [{"text": "Erste Zeile", "rect": [0.1, 0.1, 0.5, 0.15]},
                          {"text": "Zweite Zeile", "rect": [0.1, 0.16, 0.5, 0.2]}]


def test_migration_adds_lines_column(tmp_path):
    from backend.config import Settings
    from backend.db import connect, init_db
    s = Settings(data_dir=tmp_path / "d")
    init_db(s)
    conn = connect(s.db_path)
    conn.execute("ALTER TABLE chunks DROP COLUMN lines")  # simuliert alte Datenbank
    conn.execute("INSERT INTO users VALUES('u','e@x.de','h','t')")
    conn.execute("INSERT INTO documents(id,user_id,title,created_at) VALUES('d','u','t','t')")
    conn.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at)"
                 " VALUES('v','d',1,'f','p','application/pdf','s',1,'t')")
    conn.execute("INSERT INTO chunks(id,version_id,page,text,boxes) VALUES('c','v',1,'x','[]')")
    conn.close()
    init_db(s)
    init_db(s)  # idempotent
    conn = connect(s.db_path)
    assert conn.execute("SELECT lines FROM chunks WHERE id='c'").fetchone()["lines"] == "[]"
    conn.close()


def _scan_pdf(watermark: str) -> bytes:
    img = Image.new("RGB", (400, 560), "white")
    ImageDraw.Draw(img).text((20, 20), "SCAN", fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=buf.getvalue())
    if watermark:
        page.insert_text((60, 400), watermark, fontsize=9)
    return doc.tobytes()


def test_scan_with_short_watermark_gets_ocr(client, monkeypatch):
    calls = []

    def fake_ocr(png):
        calls.append(1)
        return [([[10, 10], [300, 10], [300, 40], [10, 40]], "Rechnung 1248,60 EUR Gesamtbetrag", 0.95)]

    monkeypatch.setattr(extraction, "ocr_image", fake_ocr)
    r = upload(client, _scan_pdf("Entwurf - nicht gueltig - Kopie"), "scan.pdf")
    assert r.status_code == 200, r.text
    assert calls and "1 Seite(n)" in r.json()["warning"]
    blocks = client.get(f"/api/versions/{r.json()['version']['id']}/pages/1").json()["blocks"]
    assert "1248,60" in blocks[0]["text"]


def test_ocr_without_result_keeps_embedded_text_and_no_ocr_warning(client, monkeypatch):
    monkeypatch.setattr(extraction, "ocr_image", lambda png: [])
    r = upload(client, _scan_pdf("Entwurf - nicht gueltig - Kopie"), "scan.pdf")
    assert r.status_code == 200, r.text
    assert "warning" not in r.json()
    blocks = client.get(f"/api/versions/{r.json()['version']['id']}/pages/1").json()["blocks"]
    assert "Entwurf" in blocks[0]["text"]


def test_text_page_with_background_image_is_not_ocred(client, monkeypatch):
    def boom(png):
        raise AssertionError("OCR darf nicht laufen")

    monkeypatch.setattr(extraction, "ocr_image", boom)
    text = "Echter eingebetteter Text, der deutlich laenger ist als ein Wasserzeichen. " * 3
    doc = fitz.open()
    page = doc.new_page()
    buf = io.BytesIO()
    Image.new("RGB", (50, 70), "white").save(buf, "PNG")
    page.insert_image(page.rect, stream=buf.getvalue())
    page.insert_textbox(fitz.Rect(40, 60, 550, 300), text, fontsize=9)
    assert upload(client, doc.tobytes(), "t.pdf").status_code == 200


def test_rotated_page_boxes_are_positionally_correct(client):
    # Text steht unrotiert links oben (x=60, y=80); bei 90 Grad im Uhrzeigersinn landet er rechts oben.
    r = upload(client, make_pdf(["Gedrehte Seite mit Text zum Testen der Boxen"], rotate=90), "r.pdf")
    p = client.get(f"/api/versions/{r.json()['version']['id']}/pages/1").json()
    box = p["blocks"][0]["boxes"][0]
    assert box[0] > 0.85 and box[2] <= 1.0 and box[1] < 0.15 and box[3] > box[1] + 0.2


def test_reindex_success_and_ownership(client, second_client, fake_rag):
    r = upload(client, make_pdf(["Dokument mit ausreichend Text fuer Test"]), "a.pdf").json()
    vid = r["version"]["id"]
    out = client.post(f"/api/versions/{vid}/reindex")
    assert out.status_code == 200 and out.json() == {"index_status": "ready", "warning": None}
    assert fake_rag.calls["index"] == [vid, vid]
    assert second_client.post(f"/api/versions/{vid}/reindex").status_code == 404
    assert second_client.post("/api/versions/not-a-uuid/reindex").status_code == 404
    assert fake_rag.calls["index"] == [vid, vid]  # fremder Aufruf hat nichts ausgelöst


def test_reindex_requires_login(app):
    from fastapi.testclient import TestClient
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/api/versions/00000000-0000-4000-8000-000000000000/reindex").status_code == 401


def test_reindex_failure_keeps_document(client, fake_rag):
    r = upload(client, make_pdf(["Dokument mit ausreichend Text fuer Test"]), "a.pdf").json()
    vid = r["version"]["id"]

    def boom(conn, v):
        raise RuntimeError("secret-token-123")

    fake_rag.index_version = boom
    out = client.post(f"/api/versions/{vid}/reindex")
    assert out.status_code == 200 and out.json()["index_status"] == "keyword_only"
    assert "Stichwortsuche" in out.json()["warning"] and "secret" not in out.text
    assert len(client.get("/api/documents").json()) == 1
    fake_rag.index_version = lambda conn, v: "Embeddings nicht verfügbar."
    out = client.post(f"/api/versions/{vid}/reindex")
    assert out.json() == {"index_status": "keyword_only", "warning": "Embeddings nicht verfügbar."}

"""Idempotenter Import der fiktiven Beispieldokumente über die normale Upload-Pipeline."""
from __future__ import annotations

import importlib.util

from .config import REPO_ROOT
from .ingest import IngestError, ingest


def _load_generator():
    path = REPO_ROOT / "scripts" / "generate_demo.py"
    spec = importlib.util.spec_from_file_location("raypage_generate_demo", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def import_demo(conn, settings, workspace_id: str, user_id: str) -> tuple[int, list[str]]:
    """Gibt (Anzahl neu importierter Versionen, Warnungen) zurück."""
    items = _load_generator().generate_demo_documents()
    count, warnings = 0, []
    for item in items:
        for attempt in range(2):
            doc = conn.execute("SELECT id,deleted_at,purge_pending FROM documents WHERE workspace_id=? AND demo_key=?",
                               (workspace_id, item["doc_key"])).fetchone()
            if doc and (doc["deleted_at"] is not None or doc["purge_pending"]):
                msg = (f"„{item['title']}“ liegt im Papierkorb und wurde nicht erneut importiert. "
                       "Stelle das Dokument wieder her oder lösche es endgültig.")
                if msg not in warnings:
                    warnings.append(msg)
                break
            if doc and conn.execute("SELECT 1 FROM versions WHERE document_id=? AND filename=?",
                                    (doc["id"], item["filename"])).fetchone():
                break
            try:
                res = ingest(conn, settings, workspace_id, user_id, item["filename"], item["data"], title=item["title"],
                             document_id=doc["id"] if doc else None, note=item["note"],
                             demo_key=None if doc else item["doc_key"])
            except IngestError as e:
                if e.status == 409 and attempt == 0:
                    continue  # parallele Anfrage hat gewonnen
                raise
            count += 1
            if res["warning"] and res["warning"] not in warnings:
                warnings.append(res["warning"])
            break
    return count, warnings

"""Read-only import/search diagnostics; no provider calls or document text output.

Run against the Docker archive from the project directory:
docker compose exec -T raypage python -m scripts.diagnose_retrieval --term Stadtwerke --year 2026
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3

from backend import rag
from backend.document_lifecycle import capture_pending


def report(conn, term, year, question):
    # Substring match also finds filenames when OCR missed the sender entirely.
    needle = term.casefold()
    matched = []
    for row in conn.execute("""SELECT d.*, v.id AS version_id, v.filename,
            v.page_count, v.index_status FROM documents d JOIN versions v ON v.document_id=d.id
            WHERE v.number=(SELECT MAX(v2.number) FROM versions v2 WHERE v2.document_id=d.id)"""):
        chunks = conn.execute("SELECT page,text,embedding FROM chunks WHERE version_id=?",
                              (row['version_id'],)).fetchall()
        haystack = ' '.join([row['title'], row['sender'], row['filename']]
                            + [c['text'] for c in chunks]).casefold()
        if needle not in haystack:
            continue
        pending = capture_pending(conn, row['id'])
        matched.append({
            'document_id': row['id'], 'workspace_id': row['workspace_id'],
            'title': row['title'], 'pages': row['page_count'],
            'capture_pending': pending, 'trashed': bool(row['deleted_at']),
            'searchable': not (pending or row['deleted_at'] or row['purge_pending']),
            'index_status': row['index_status'],
            'text_characters': sum(len(c['text']) for c in chunks),
            'pages_with_text': len({c['page'] for c in chunks if c['text'].strip()}),
            'text_contains_sender': any(needle in c['text'].casefold() for c in chunks),
            'text_contains_year': any(year in c['text'] for c in chunks),
            'chunks': len(chunks), 'chunks_with_embeddings': sum(bool(c['embedding']) for c in chunks),
        })

    def offline_embed(_):
        raise rag.InferenceError('Offline diagnostics')

    original_embed = rag._embed
    searches = []
    try:
        rag._embed = offline_embed
        for workspace in sorted({d['workspace_id'] for d in matched}):
            hits, _ = rag._retrieve(conn, workspace, question, False, [])
            searches.append({'workspace_id': workspace, 'keyword_hits': len(hits),
                'matching_document_ids_in_keyword_results': sorted({r['document_id'] for r in hits}
                    & {d['document_id'] for d in matched if d['workspace_id'] == workspace})})
    finally:
        rag._embed = original_embed
    return {'note': 'Nur lokale Stichwortsuche; Modellantwort und OCR-Qualitaet damit nicht abschliessend geprueft.',
            'matching_documents': matched, 'searches': searches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--term', required=True)
    parser.add_argument('--year', required=True)
    parser.add_argument('--question')
    parser.add_argument('--db', type=Path, default=Path(os.environ.get('DATA_DIR', '/app/data')) / 'db/app.db')
    args = parser.parse_args()
    conn = sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        question = args.question or f'Welche Dokumente von {args.term} gibt es für {args.year}?'
        print(json.dumps(report(conn, args.term, args.year, question), ensure_ascii=False, indent=2))
    finally:
        conn.close()


if __name__ == '__main__':
    main()

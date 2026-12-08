"""Preflight and explicit NUL cleanup of human-readable legacy fields only."""

CLEANABLE = {
    'chunks': {'text'},
    'documents': {'title', 'sender', 'designation', 'document_date'},
    'versions': {'filename', 'note'},
    'messages': {'content'},
    'conversations': {'title'},
    'workspaces': {'name'},
    'upload_jobs': {'filename', 'title', 'note', 'warning', 'error'},
    'inbox_receipts': {'filename'},
    'inbox_bindings': {'error', 'notice'},
}


def inspect_nul(conn):
    from .postgres import table_names
    from .transfer import _columns
    found = []
    for table in table_names(1):
        for column in _columns(conn, table):
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE typeof("{column}")=\'text\' '
                                 f'AND instr("{column}",char(0))>0').fetchone()[0]
            if count:
                found.append((table, column, count))
    return found


def validate_nul(found, strip_nul):
    unsupported = [(t, c, n) for t, c, n in found if c not in CLEANABLE.get(t, set())]
    if found and (not strip_nul or unsupported):
        details = ', '.join(f'{t}.{c} ({n} rows)' for t, c, n in (unsupported or found))
        advice = ('These identifier or structured fields cannot be cleaned automatically.' if unsupported else
                  'Re-run with --strip-nul to clean supported text fields in a temporary copy.')
        raise ValueError(f'Legacy SQLite contains NUL characters: {details}. {advice} Source remains unchanged.')


def clean_nul(conn, found):
    # SQLite replace(text,char(0),...) does not reliably remove embedded NUL.
    for table, column, _ in found:
        rows = conn.execute(f'SELECT rowid,"{column}" FROM "{table}" WHERE typeof("{column}")=\'text\' '
                            f'AND instr("{column}",char(0))>0')
        for row in rows.fetchall():
            conn.execute(f'UPDATE "{table}" SET "{column}"=? WHERE rowid=?', (row[1].replace('\x00', ''), row[0]))

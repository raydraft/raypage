"""PostgreSQL COPY snapshots for offline archives. No SQLite dependency."""
from psycopg import sql

from .postgres import table_names
from .schema import SCHEMA_VERSION


def columns(conn, table):
    return [r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() "
        "AND table_name=? ORDER BY ordinal_position", (table,))]


def snapshot_columns(conn, table):
    fields = columns(conn, table)
    # Upgrades from pre-RBAC schemas straight to schema 11 could append these
    # columns in reverse order. Always write the fresh-install order.
    if table == 'workspace_invites' and 'require_mfa' in fields:
        index = fields.index('require_mfa')
        if fields[index:index+2] == ['require_mfa', 'role']:
            fields[index:index+2] = ['role', 'require_mfa']
    return fields


def copy_query(table, fields, direction):
    return sql.SQL("COPY {} ({}) {} WITH (FORMAT CSV, ENCODING 'UTF8')").format(
        sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, fields)), sql.SQL(direction))


def export_snapshot(conn, directory):
    directory.mkdir(mode=0o700, parents=True)
    conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    try:
        if conn.execute("SELECT version FROM raypage_schema WHERE singleton=1").fetchone()[0] != SCHEMA_VERSION:
            raise ValueError("Use the matching Raypage release to back up this database schema")
        tables = {}
        for table in table_names():
            fields = snapshot_columns(conn, table)
            with (directory / (table + '.csv')).open('xb') as handle, conn.raw.cursor().copy(copy_query(table, fields, 'TO STDOUT')) as copy:
                for block in copy:
                    handle.write(block)
            tables[table] = {'columns': fields, 'rows': conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]}
        conn.execute("COMMIT")
        return {'schema_version': SCHEMA_VERSION, 'tables': tables}
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def require_empty(conn):
    for table in table_names():
        if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
            raise ValueError("Target database must be empty; existing data is never overwritten")


def import_snapshot(conn, directory, metadata):
    """Called in the restore transaction after checking checksums and paths."""
    version = metadata.get('schema_version')
    if version not in range(1, SCHEMA_VERSION + 1) or set(metadata.get('tables', {})) != set(table_names(version)):
        raise ValueError("Unsupported database snapshot schema")
    require_empty(conn)
    for table in table_names(version):
        spec = metadata['tables'][table]
        fields = snapshot_columns(conn, table)
        # COPY names columns explicitly. Accept only the known historical layout
        # and keep the positional CSV mapping intact.
        # Only schema 11 exports could contain this order.
        if version == 11 and table == 'workspace_invites' and spec.get('columns') != fields:
            index = fields.index('role')
            if fields[index:index+2] == ['role', 'require_mfa']:
                fields[index:index+2] = ['require_mfa', 'role']
        if version < 12 and table == 'messages':
            fields = [name for name in fields if name != 'checks']
        if version < 11 and table in ('workspace_invites', 'workspace_members'):
            fields = [name for name in fields if name != 'require_mfa']
        if version < 7 and table == 'admin_events':
            fields = [name for name in fields if name not in ('previous_role', 'new_role')]
        if version < 7 and table == 'workspace_invites':
            fields = [name for name in fields if name != 'role']
        if version < 5 and table == 'admin_events':
            fields = [name for name in fields if name not in ('document_id', 'version_id', 'version_number', 'changed_fields', 'origin')]
        if version == 3 and table == 'admin_events':
            fields = [name for name in fields if name not in ('invitation_id', 'invitation_email')]
        if spec.get('columns') != fields or type(spec.get('rows')) is not int or spec['rows'] < 0:
            raise ValueError("Invalid table snapshot metadata")
        with (directory / (table + '.csv')).open('rb') as handle, conn.raw.cursor().copy(copy_query(table, fields, 'FROM STDIN')) as copy:
            while block := handle.read(1024 * 1024):
                copy.write(block)
        if conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] != spec['rows']:
            raise ValueError("Restored table count differs from the backup")
        conn.execute(f"SELECT setval(pg_get_serial_sequence(?, 'rowid'), COALESCE(MAX(rowid),1), COUNT(*)>0) FROM \"{table}\"", (table,))
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")


def rebase_paths(conn, old_root, target, files_root):
    from .archive_files import document_paths, validate_files
    from ..mfa import validate_secrets
    validate_secrets(conn, files_root)
    validate_files(conn, old_root, files_root)
    for version_id, paths in document_paths(conn, old_root, files_root):
        values = [str(target / path) if path is not None else None for path in paths]
        conn.execute("UPDATE versions SET file_path=?,original_path=? WHERE id=?", (*values, version_id))

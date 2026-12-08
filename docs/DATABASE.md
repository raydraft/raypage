# PostgreSQL

Raypage 0.1.1 requires PostgreSQL. The standard Docker Compose configuration starts PostgreSQL 19.0 alongside the application. SQLite is supported only as an import format for existing archives and old backups.

Original documents and pending uploads remain in the `archive` volume at `/app/data`. PostgreSQL stores accounts, permissions, metadata, versions, OCR text, embeddings, conversations and job records in a separate `postgres` volume. Workspaces share the database and retain the same application authorization checks.

This release does not add `pgvector`, Row-Level Security, concurrent OCR workers or multiple app replicas. Embeddings retain their JSON representation and are ranked in the application. Short writes use a transaction advisory lock to preserve existing permission, version-allocation and job invariants. PostgreSQL provides a foundation for later scaling work; this change alone does not promise faster OCR or retrieval.

## Start a new archive

Complete the provider setup in the [README](../README.md). Copy `.env.example` to `.env` and generate a password locally:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

Put the result in your private `.env` as `POSTGRES_PASSWORD=your_generated_value`. Use the hexadecimal output without spaces, so it needs no URL encoding. Never commit `.env` or paste a real connection URL into an issue.

For a new, empty archive:

```sh
docker compose up --build -d --wait
```

The database has no published host port. Initialization creates the database owner `raypage` without superuser, role-creation or database-creation privileges. The administrator has no password usable over the network. Administration uses the local container socket:

```sh
docker compose exec postgres psql -U postgres -d raypage
```

Initialization runs only for an empty database volume. Changing `POSTGRES_PASSWORD` in `.env` does not rotate an existing role's password.

Add `-f compose.yaml -f compose.inbox.yaml` if you use the scanner inbox. Do not use `down -v` on an archive you want to keep. If SQLite data already exists, startup deliberately refuses to switch; use the migration below.

## Use an existing PostgreSQL server

Set `DATABASE_URL` in the private `.env`. A fictional example is in [.env.example](../.env.example). Disable the bundled database with the external database override:

```sh
docker compose -f compose.yaml -f compose.external-db.yaml up --build -d --wait
```

Keep both `-f` options on subsequent Compose commands, including maintenance. The override uses Docker Compose’s `!reset` support. Native execution requires `DATABASE_URL` too; `start.sh` loads `.env`. The bundled database hostname `postgres` is reachable only from its Docker network. Native development needs a separately provisioned PostgreSQL server reachable from the host.

Use a dedicated empty database and a role allowed to create and own its tables, indexes and identity sequences. Do not use a superuser or share the schema with unrelated applications. Use a direct connection or session pooling; transaction pooling is incompatible with the session lock used to coordinate maintenance. For a remote server, use certificate verification (`sslmode=verify-full`) and provide the required CA certificate. The private Docker network in the supplied local setup does not use TLS.

Missing configuration, invalid URLs and unavailable servers stop startup. There is no SQLite fallback. Settings representations and application error responses do not include the connection URL.

The service checks ownership of its PostgreSQL session lock during requests, worker processing and health checks. Losing that connection makes health and database requests fail with HTTP 503 and stops the worker. After PostgreSQL is available again, restart Raypage. The service deliberately does not reacquire the lock automatically. Maintenance waits for writes already in progress before taking ownership.

## Migrate an existing SQLite archive

The operation copies the database. It leaves SQLite and the document files intact. Existing IDs, sessions, versions, page coordinates, stored embeddings, capture progress and pending jobs are preserved. No OCR or model calls are made. Scanner source folders are never modified.

1. Keep the existing Compose project name and archive volume. Stop Raypage and create an offline backup **with the previous release and its backup tool**, before replacing its source or image. Preserve your private configuration separately.
2. Update the source and build the new application while it is stopped:

   ```sh
   docker compose build raypage
   ```

3. Configure `POSTGRES_PASSWORD` and start only PostgreSQL:

   ```sh
   docker compose up -d --wait postgres
   ```

4. Run the import with the application still stopped:

   ```sh
   docker compose run --rm --no-deps -T raypage python scripts/migrate_database.py
   ```

5. After successful verification, start Raypage:

   ```sh
   docker compose up -d --wait
   ```

Check an existing login, an original document, a citation, document history, saved conversations and pending capture jobs. Retain the pre-migration backup until verification is complete.

The importer requires valid foreign keys, readable files at their recorded paths and an empty PostgreSQL target. Older supported SQLite schemas are upgraded in a private temporary copy before import. The source database is never upgraded in place. If the data directory moved, restore a complete old backup into PostgreSQL using [the restore procedure](OPERATIONS.md#restore-rehearsal-into-a-new-volume); copying `app.db` alone is insufficient.

All inserts occur in one PostgreSQL transaction. Each table's row count and ordered content hash are compared before commit. Failures during copying roll back the inserted data. Logs report counts, not document text. The importer refuses populated targets and repeated imports.

PostgreSQL cannot store embedded NUL characters in text. The importer checks legacy fields first and reports only table names, column names and affected row counts. If needed, explicitly add `--strip-nul` to the migration command. This removes NUL from supported display text, such as OCR text, titles and chat content, in a temporary SQLite copy. IDs, file paths, authentication values and structured fields are never automatically changed. Verification compares PostgreSQL with this prepared copy; original SQLite bytes, PDFs and stored embeddings remain unchanged. Newly extracted OCR/PDF text also has NUL removed before indexing, while user inputs containing NUL are rejected.

After import, `/app/data/database.json` records a non-secret archive identity. It prevents startup with a different database. Do not remove or edit it to switch databases. The old SQLite copy is no longer updated and is excluded from new backups.

The retained `db/app.db` can still contain documents or conversations deleted later from PostgreSQL. Once the migration and a PostgreSQL backup have been verified, remove the obsolete SQLite copy and any associated WAL/SHM files according to your retention policy, with Raypage stopped. Apply that policy to pre-migration backups too. Raypage does not delete these recovery copies automatically.

If an interruption occurs after commit but before the binding file is written, another import reports a populated target. With Raypage still stopped, add `--finish` to the migration command. This compares the entire target with SQLite again before publishing the binding and refuses if anything differs. It never merges or overwrites data.

If the original import used `--strip-nul`, use it together with `--finish` so verification prepares the same text again.

## Backup and restore

Follow the [offline backup and restore procedure](OPERATIONS.md#offline-backup). New backups contain PostgreSQL COPY snapshots, originals and pending uploads. No SQLite database is created. Credentials and PostgreSQL's physical data files are excluded. The archive is unencrypted; protect it like the original documents.

Restore requires a new, empty PostgreSQL database and an empty archive directory or volume. The tool also accepts the old SQLite backup format and imports it directly into PostgreSQL, including rebasing document paths. Keep the original archive and database until the restored copy is verified. Backups exclude external inbox contents and provider configuration.

Backup creation checks that referenced originals and unsaved queued uploads exist. Files already removed during an interrupted permanent deletion are allowed only for documents marked `purge_pending`; restore preserves that state so permanent deletion can be retried. Missing files for other documents, including ordinary trash, stop backup creation. Legacy backup restoration also accepts `--strip-nul` with the same explicit cleanup policy as migration.

A failed restore before commit can be retried into the same empty target after correcting the cause. The tool's two regular lock files do not count as archive data. Symlinks and other contents still block restoration.

If a restore is interrupted during commit or archive binding, `restore.pending` blocks application startup. Preserve the intact backup and retry into another empty database and directory. Do not remove the marker and start an uncertain restore.

Leftover `.raypage-restore-*` staging directories also block startup after a process crash. Backup and restore flush their output files and directories before reporting completion. Their temporary COPY snapshots contain private archive text; after a crash, inspect and remove abandoned `.raypage-backup-*` directories only when no maintenance command is running.

If PostgreSQL commits an upload but its reply is lost, Raypage preserves the PDF and staging input. Background jobs recover through their persisted job ID and saved status on a fresh connection. Repeating intake with the same request ID does not create a second job. A synchronous upload or scan confirmation can return HTTP 503 even if it was saved; inspect the document or capture state before retrying. Files left by an uncommitted attempt can be examined with the offline `backup.py cleanup` command before explicitly deleting orphans.

Returning to release 0.1.0 requires its pre-migration backup and matching old code. The retained SQLite file does not contain writes made after migration. New backups restore to PostgreSQL, not to an older application release.

## Development and CI

Backend and browser tests require a disposable PostgreSQL database named **`raypage_test`**. For example, start a separate local test server with fictional credentials:

```sh
docker run -d --name raypage-test-db \
  -e POSTGRES_DB=raypage_test -e POSTGRES_PASSWORD=fictional-test-password \
  -p 127.0.0.1:55432:5432 postgres:19.0-trixie
export RAYPAGE_TEST_DATABASE_URL=postgresql://postgres:fictional-test-password@localhost:55432/raypage_test
uv run --frozen pytest -q
```

Wait for the test server to be ready before running the suite. This dedicated test container uses no archive volume. Remove it with `docker rm -fv raypage-test-db` when finished.

The test role needs schema-creation permission. Tests create and delete unique schemas and refuse a different database name. The same variable is required for `npm run test:e2e` in `frontend/`; its backend uses a separate temporary schema. All application tests run on PostgreSQL. Frozen SQLite fixtures cover only legacy import and old-backup compatibility. Tests use fictional documents and mocked inference.

The GitHub workflow runs backend tests, frontend/browser tests and Docker checks in three parallel jobs. Backend and browser jobs each use their own PostgreSQL service on a separate runner. The Docker job checks offline OCR and the standard PostgreSQL Compose smoke test against the same built image. The required `CI / verify` check succeeds only when all three jobs succeed. Failed, cancelled or skipped jobs block that check. For container-based development, `docker build --target backend-test -t raypage:backend-test .` builds the backend test environment without a provider token or private archive.

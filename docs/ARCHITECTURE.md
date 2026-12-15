# Architecture

```mermaid
flowchart LR
  B[Browser: React / TypeScript] --> A[FastAPI: sessions and workspace checks]
  A --> D[(PostgreSQL + original files)]
  A --> Q[Durable upload/OCR job queue]
  Q --> O[Local CPU OCR: RapidOCR + ONNX]
  O --> D
  A --> R[Workspace-scoped hybrid retrieval]
  R --> D
  R --> H[Configured local or hosted model APIs]
  H --> V[Quote and source validation]
  V --> B
```

The Docker image builds the client separately, installs locked Python dependencies, and runs a single Uvicorn process without root privileges. The backend serves the compiled client and API. PostgreSQL stores rows in a separate service and volume; originals and pending uploads remain in the archive volume. A worker thread serializes jobs; a file lock prevents multiple workers from processing the same files simultaneously. PostgreSQL also uses a session advisory lock to exclude another service or maintenance on the same database. Multiple web replicas are not supported.

`backend/db.py` exposes the PostgreSQL connection. `backend/storage/` contains the Psycopg adapter, schema initialization, archive binding, service lease, COPY snapshots and legacy import. Values remain driver-bound; the adapter translates only parameter markers. Identity columns preserve insertion order when timestamps tie. Schema versions are recorded in PostgreSQL's `raypage_schema` table. Short writes use a transaction advisory lock to retain current check-then-write invariants; long OCR and model calls are outside these transactions. The frozen `legacy_sqlite.py` schema exists only to read old archives during explicit import, never for application runtime. See [database setup](DATABASE.md).

OCR uses bundled recognition weights and RapidOCR's packaged detector/orientation models. PDF text is used directly where possible. Text chunks retain page coordinates for source highlights. Retrieval combines keyword ranking and embedding similarity using reciprocal rank fusion, after filtering workspace and version scope.

The model produces structured answers and citations. The server verifies source IDs and quote text and checks numeric claims against source text or supported calculations. A second request asks the chat model whether each paragraph that passed these rules follows from its own excerpts. Every paragraph is shown with the result: confirmed, unconfirmed or incorrect. A confirmed paragraph remains a model verdict. It does not prove correctness or completeness. Document content can contain adversarial instructions; the model has no tools to browse, execute commands, or modify the archive.

## Data compatibility

Database initialization creates PostgreSQL schema 6 and transactionally upgrades schemas 1–5. Schema 2 adds password-reset tokens; schema 3 adds account controls and administrative events without promoting existing users. Schema 4 adds invitation IDs and recipient snapshots to administrative events. Schema 5 adds document events with document/version IDs, changed field names and origin. Schema 6 adds optional MFA credentials and single-use recovery codes. TOTP seeds are encrypted with an archive-local key included in backups. Snapshot restore accepts schemas 1–6; older events keep unknown fields empty. Older SQLite archives require an explicit offline import; legacy upgrades run only in a private copy during that import. Take a full offline backup before upgrades. There is no general downgrade migration; rollback restores the old code and its matching backup together.

Document paths are absolute in the database. The backup restore tool rewrites document paths when restoring into another data directory. Docker keeps `/app/data` stable. Do not copy only `app.db`: uploads and pending jobs are also required.

The QR payload printed on separator sheets and session cookie keep their historical Fundstelle identifiers intentionally. Renaming Raypage does not invalidate printed sheets or sessions. The fixed original PDF is a regression fixture.

## Authorization changes

Authenticated requests capture the session and workspace membership identity. The PostgreSQL adapter checks that grant under the advisory write lock before each write transaction. Middleware rechecks successful responses immediately before sending HTTP headers. Removing and recreating a membership does not revive an existing request. Background jobs check account status, membership identity and cancellation state before publishing progress or data. Long OCR/model calls remain outside the write transaction; already-started response streams may finish. Dedicated operator endpoints expose all-workspace role and budget administration without requiring membership; document and conversation endpoints still require workspace membership. Administrative actions and their events commit or roll back together. Terminal staging files are removed after the action commits, with retries by the idle worker. Once an authorized permanent deletion has removed its files, metadata cleanup finishes even if the initiating session expires; it retains the database lease and transaction lock and uses only the server-generated purge inventory. Response publication still enforces the revoked session.

## Limits

- One process / one worker; vectors are compared in memory. No scale or throughput guarantees for large corporate archives.
- 25 MiB, 100 pages per file; OCR performance depends on CPU capacity and may misread tables, handwriting or faint text.
- Automatic splitting uses QR separators, not document semantics. The user can override the proposed exclusion of blank pages.
- Metadata suggestions require review. New versions are assigned explicitly; a matching filename is not a version relationship.
- Search uses a bounded selection of excerpts. Questions requiring a complete inventory or totals across an entire archive need separate completeness checks.
- No billing, SSO, verified email, audit ledger, or compliance certification.

## Source layout

- `backend/main.py`: application startup, middleware and static frontend.
- `backend/api/`: authentication, documents, conversations, workspaces, public routes, request schemas and shared authorization dependencies.
- `backend/inference.py`: provider configuration, credential boundaries and HTTP transport. `rag.py` handles retrieval and answer validation.
- `backend/mailer.py`: optional SMTP invitation and password-recovery delivery.
- `frontend/src/main.tsx`: application entry and session routing. `workspace.tsx` coordinates the active archive. Authentication, document viewer/library, upload dialog, conversations, shared UI and domain types have separate modules.
- `frontend/src/i18n.ts` and `locales/`: German source labels, typed English translations and a separate catalog for known server messages. A browser-local language preference defaults to German and does not change workspace scope or remount the archive. Locale formatting applies to interface dates and token counters. Document metadata, OCR, quotes, user input and model answers are never passed through the translation catalog. Unknown server messages remain unchanged.

Embedding identity includes endpoint, model and an optional operator-controlled revision. Legacy vectors without an identity and vectors from a previous model are excluded from semantic ranking. Stored text remains available to keyword retrieval.

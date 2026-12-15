# Changelog

## 0.3.0

- Chat answers keep every paragraph and mark each one. Green means the check confirmed the statement in its cited source. Yellow means unconfirmed, with the reason shown below the paragraph. Red means the source says something else or a checked calculation gives another result. Earlier versions omitted paragraphs that failed a check. Read yellow and red paragraphs in the source.
- After the quote and number rules, a second request asks the chat model whether each paragraph follows from its own excerpts. It sends the question, the answer paragraphs and their cited excerpts to the configured chat service. If the request fails or the budget is exhausted, the answer stays visible and unconfirmed. A confirmed paragraph is a model verdict, not proof. The original page remains the reference.
- The second request counts toward the answer's chat tokens and the workspace budget. In a test with 140 questions it added about one fifth to the chat tokens. Unconfirmed paragraphs stay part of the conversation context for follow-up questions.
- Number checks are more precise. A date must match as a whole date, an amount needs the unit stated in the source, and calculation inputs must be quoted and unambiguous. If checked inputs give another result than the text states, the paragraph is marked red and shows the checked equation.
- PostgreSQL upgrades from schema 11 to 12 on first start and stores the status per paragraph. Existing answers stay unchanged and show no status. Backups from schemas 1–11 remain restorable. No configuration changes are required. To roll back, use the previous release with the verified pre-update backup.

## 0.2.15

- `./raypage repair` restores missing or damaged host commands from a release image pinned by signed metadata. It backs up changed commands first and leaves the application, archive and local configuration in place. Repair requires GitHub CLI. See the [verified bootstrap](docs/UPDATES.md#repair-host-commands) for older installations or a broken launcher.
- `./raypage doctor` reports maintenance locks, unfinished updates, backup network selection, configuration differences and optional tunnel readiness. Account maintenance can run even when the backup network is ambiguous. Use the account that manages updates to read private recovery records.
- Backup and update checks detect permission problems before downtime. Empty LAN settings on older containers no longer block updates. After manual recovery, [archive unresolved records](docs/UPDATES.md#find-the-backup-and-recover) only once the installation has been verified.
- Restore accepts the historical invitation column order from direct upgrades to schema 11. Release checks now exercise real upgrades, password resets and restores across eight deployment scenarios.
- Invitation checkboxes sit alongside their labels. Public authentication screens omit the version and the sign-in page omits the AI notice. The health endpoint still returns the version for existing updaters.
- PostgreSQL remains on schema 11. No database migration or timer changes are required for installations on 0.2.14.

## 0.2.14

- Scheduled backups, updates and tunnel management work with the optional Cloudflare Tunnel active. Affected 0.2.13 installations need a [one-time host script update](docs/UPDATES.md#updating-an-active-cloudflare-tunnel-from-0213) before upgrading.
- Login entries in the application container log show the IP address used for rate limiting, the trusted proxy IP when present, and whether the login succeeded, failed, needs a second factor or was blocked. Blocked entries distinguish IP, email and second-factor limits.
- These entries include IP addresses. Limit access and configure log retention. They omit email addresses, passwords, security codes and session tokens.
- No configuration changes or database migration are required. PostgreSQL remains on schema 11.

## 0.2.13

- `./raypage tunnel setup cloudflare` connects an existing Compose installation to a dedicated Cloudflare Tunnel. The connector is optional. Its public route is configured separately in Cloudflare, which terminates HTTPS. `tunnel status`, `disable`, `enable` and `remove` manage the local connector. Existing inbox overlays and the base network settings are retained.
- When both public and LAN addresses are configured, owners can select which address appears in a copied or emailed invitation. The default is the public address. This choice does not restrict where the account can sign in.
- Owners can require two-factor authentication per invitation. New accounts enroll before accessing the archive. Existing accounts enroll before joining. The second factor remains mandatory while any membership requires it.
- PostgreSQL upgrades from schema 10 to 11 on first start. Existing invitations and memberships keep their previous behavior. Backups from schemas 1–10 remain restorable. No configuration changes are required. To roll back, use the previous release with the verified pre-update backup.

## 0.2.12

- Raypage can serve a public HTTPS address and a direct HTTP address on a trusted IPv4 LAN at the same time. If the tunnel goes down, open the local address and sign in separately. Both addresses use the same accounts, two-factor authentication and workspaces. Sessions stay separate, and invitation and password reset links use the public address.
- To enable the optional LAN address, set `APP_LOCAL_ORIGIN` and `APP_LOCAL_NETWORK` alongside an HTTPS `APP_ORIGIN` and `COOKIE_SECURE=true`. Existing Compose installations need to copy the two new environment entries from the updated Compose file. HTTP traffic is unencrypted. Keep the LAN port private and see [the setup instructions](docs/OPERATIONS.md#optional-direct-lan-access-alongside-https).
- PostgreSQL remains on schema 10. Upgrading from 0.2.11 requires no migration or configuration changes. To disable LAN access, remove both optional settings and recreate the app container.

## 0.2.11

- Workspace owners can move documents to another workspace in which they are owner or editor, one at a time or many at once. **Documents → Archive → Move** starts a selection with search and “select all matches”; the folder icon on a document preselects that one. The target workspace is never preselected.
- A moved document takes all versions, its details and its text recognition along and leaves the source workspace completely: it no longer appears in the archive or in new answers, running answers discard themselves, and earlier chat answers keep their text while quote and marks of the moved source are removed. Files that already exist byte for byte in the target, documents in the recycle bin and documents being processed or captured are skipped and listed. A document imported from an incoming folder is not imported again.
- Both workspace audit logs record the move. PostgreSQL migrates from schema 9 to 10 for the two new audit actions; there are no table changes and no new configuration. Schema 1–9 backups remain restorable; rollback needs the previous release and the pre-upgrade backup the updater creates.
- Headings and status messages that receive keyboard focus after a view change no longer show a focus frame. Buttons, links and form fields keep theirs.
- `./raypage inbox list` without root explains that the list of incoming folders is private to root instead of reporting an unreadable file.

## 0.2.10

- New host command `./raypage inbox add NAME --owner EMAIL` for further incoming folders. One parent folder is mounted read-only once; every incoming folder is a subfolder of it, so additional folders need no Compose change and no restart. On Linux hosts with Samba the command also creates a network share with its own login and password for each folder, so the login of one scanner cannot read the scans of another workspace. `inbox list`, `inbox password NAME` and `inbox remove NAME` manage them; removing keeps the files and the documents already imported. Without options the command asks for the folder name, owner account, label and kind of share; `--share none` registers a folder without a network share.
- Incoming folders configured by hand through `compose.inbox.yaml` and `.inboxes.json` keep working and stay assigned.
- `./raypage update` now also brings the host files up to the installed release. The image carries the `raypage` command, its host scripts, the Compose files and the configuration examples; after a verified update they are copied into the installation. Commands and scripts are always replaced. `compose.yaml`, Compose files in use and files changed on the host are kept; a released change to them is reported once, with the released version stored in `.raypage/release/` for comparison. `./raypage doctor` reports outdated host files.
- Installations with host files older than 0.2.10 need one last manual step after updating the image: `docker cp "$(docker compose ps -q raypage)":/app/host/scripts/. scripts/`, then `./raypage update` again. See `docs/UPDATES.md#host-files`.
- PostgreSQL remains on schema 9; upgrading from 0.2.9 requires no new configuration or data migration.

## 0.2.9

- New installations start with one command: `./raypage setup` asks for the API token and for the intended access (this computer, local network or your HTTPS reverse proxy), writes `.token` and `.env` with a generated database password, starts the published release image instead of building on the host and prints the address to open. It checks that the chosen port is free and that the container can read the token.
- Setup keeps existing `.token` and `.env` files and adds only missing values, so a prepared provider configuration such as the Ollama example can be completed with the same command. `--access`, `--port` and `--origin` answer the questions in advance; `--build` builds the checked-out source.
- The API token is optional during setup and only requested when the configured provider needs one. `./raypage token` sets or replaces it later with hidden input, restarts Raypage and reports whether the AI service is configured. `./raypage doctor` reports a missing AI configuration.
- Setup is safe to repeat: wrong answers are asked again with an explanation, an interrupted or failed first start is continued by running the command again, and an existing database is never paired with a newly generated password. Missing Docker, a stopped Docker service and an outdated Python are reported in plain words.
- PostgreSQL remains on schema 9; upgrading from 0.2.8 requires no new configuration or data migration.

## 0.2.8

- New host command `./raypage` for Docker Compose installations. `./raypage adopt` records once how the running installation was started (Compose files, env file, project name); afterwards `./raypage update` installs the newest ready release with the usual mandatory verified backup and no further options. `status`, `doctor`, `logs`, `backup enable|run|status|disable`, `operator grant|revoke`, `accounts` and `reset-password` replace the multi-step host procedures. The existing `scripts/update.py` and `scripts/scheduled_backup.py` commands keep working.
- `./raypage backup enable` creates the backup directory for the image user, checks that backups can be written and read back, and installs a daily systemd timer (Linux, as root) or launchd agent (macOS) with the installation's actual paths. Before an update, the same access check runs while Raypage is still online.
- The Updates page shows `./raypage update`. Existing checkouts need the updated host files once to use it.
- The updater no longer refuses installations on Docker Desktop for macOS whose incoming folder is reported below `/host_mnt`.
- The chat input no longer shows a horizontal scrollbar; long questions scroll vertically.
- CI checks version alignment across backend, package metadata, lockfiles, Docker labels and the changelog before running builds. Pull requests may retain the existing version; release publication additionally checks the exact tag at this early stage.
- PostgreSQL remains on schema 9; upgrading from 0.2.7 requires no new configuration or data migration.

## 0.2.7

- Workspace management is more compact: invitations, workspace creation and detailed help expand on demand. Chat usage and budgets are easier to scan; incoming folders show a clear status, a separate last-check time and grouped actions.
- Docker Compose accepts `RAYPAGE_BIND_ADDRESS` alongside `PORT`; the default remains localhost. The configuration template documents LAN access with a matching `APP_ORIGIN`, without editing Compose YAML. Existing installations need the updated host-side Compose file to use this option.

- PostgreSQL remains on schema 9; upgrading from 0.2.5 or 0.2.6 requires no data migration. Existing configuration remains supported.

## 0.2.6

- Chat, manual uploads and OCR refresh now work when Raypage is opened over HTTP on a LAN address. Client request IDs use a secure random fallback when the browser does not provide `crypto.randomUUID`.
- A local error while preparing a chat message restores the question and releases the chat controls instead of leaving them disabled. Upload preparation errors are shown in the upload dialog.
- PostgreSQL remains on schema 9; upgrading from 0.2.5 requires no new configuration or data migration.

## 0.2.5

- Operators can manage existing members’ roles across all workspaces under Settings → Roles and permissions, with password confirmation and audit entries. The selection identifies owners and stays independent of the header. Document and chat access still requires workspace membership; self-role changes and removal of the last owner remain blocked.

- PostgreSQL remains on schema 9; upgrading from 0.2.4 requires no new configuration or data migration.

## 0.2.4

- Workspace creation is restricted to operators. Newly invited accounts receive only their invited workspace. Operators can provision workspaces for existing accounts and set their monthly budget directly at creation (blank means unlimited); existing workspaces and limits are preserved.
- Operators manage shared monthly chat-token budgets for all workspaces under Settings → Usage & budgets, with current totals and up to twelve months of history. Workspaces remain unlimited by default. All workspace members can see their current usage and limit, but only operators can change it. Budget administration does not grant document or chat access, and usage is not broken down by member.
- All members see a warning at 80% and an explanation when the budget is exhausted. New chat requests are blocked at the limit; an already started answer completes and can exceed it. Chat requests can run in parallel, so answers already in flight can together exceed the remaining budget.
- Accounting starts with this release, includes temporary/deleted chats and discarded model answers, and uses provider-reported chat input/output totals. Embeddings and title suggestions are excluded. Months reset in Europe/Berlin; budget changes appear in the workspace audit log.
- Missing or ambiguous provider usage is shown as incomplete. A limited workspace then blocks further requests for that month until an operator removes the limit; increasing it does not resolve incomplete usage. Connection failures before transmission do not consume the budget.
- PostgreSQL upgrades from schema 7 to 9, adding budget settings and independent monthly accounting. Existing workspaces start unlimited with no historical backfill. The host updater creates the pre-upgrade backup; rollback requires the previous release and that matching backup. Older supported backups remain restorable into empty targets.

## 0.2.3

- Operator settings are available through the user menu, bringing account management, administration logs, updates and role management together. The header stays visible; the Raypage logo returns to the archive.
- Workspaces support Owner, Editor and Reader roles. Existing members remain editors. Readers can view/download documents and use private chats; document changes require editor or owner access. Invitations can grant editor or reader access.
- Owners change other members’ roles with password confirmation. Role changes appear in the workspace audit log. Revoking write access cancels running/queued uploads; demoting an owner pauses their inbox folders and revokes their pending invitations.
- Operators can grant or revoke operator access for other accounts with password confirmation. Changes invalidate the affected account’s sessions and reset links, without granting workspace access.
- PostgreSQL upgrades from schema 6 to 7, preserving memberships and pending invitations. Older supported backups remain restorable into empty targets. The host updater creates the pre-upgrade backup; rollback requires the previous release and that matching backup.

## 0.2.2

- Optional per-account two-factor authentication using a TOTP authenticator app, with local QR generation and manual setup keys. Enrollment requires the current password and a valid authenticator code.
- Sign-in requires both factors before issuing a session. Ten single-use recovery codes are shown once and can be replaced after password and second-factor confirmation. Disabling MFA requires the same confirmation; enabling or disabling it revokes other sessions.
- Successful MFA activation, deactivation, recovery-code replacement and host resets appear in the operator administration log. After disabling MFA, the dialog confirms completion before closing.
- Password resets preserve active MFA. Verified host recovery can explicitly remove MFA through the stopped-archive account-management command without changing the password. TOTP seeds are encrypted, recovery codes are hashed, and the archive key is included in backups. Update scheduled-backup and update helpers to this release before enabling MFA.
- PostgreSQL upgrades from schema 5 to 6. Back up with the previous release before upgrading; rollback requires matching old code and its pre-upgrade backup. Supported older snapshots remain restorable into empty targets.

## 0.2.1

- Workspace owners open a dedicated audit page through the account menu; the header workspace selector controls its scope. They can inspect document activity alongside invitation and member events, filter by action and local date range, and load older entries.
- Uploads, incoming-folder imports, document versions, capture metadata, scan splits, trash, restore and permanent deletion write audit events in the action transaction. Permanent deletion records its start separately from completion, including safe retries.
- Document history retains IDs and changed field names without document text or historical metadata values. Current titles are visible until permanent deletion starts. Instance operator logs do not expose document activity.
- PostgreSQL upgrades to schema 5 while preserving existing events. Back up with the old release first; rollback to 0.2.0 requires its matching pre-upgrade backup. Existing schema 1–4 and legacy SQLite backups remain restorable into empty targets. No historical document activity is backfilled.

## 0.2.0

### Added

- Manual **Check now** in the operator update dialog, with progress, result, check time and a shared sixty-second cooldown. Disabled update checks remain disabled.
- Visible setup guidance when an upgraded instance has no active operator; the host updater prints commands using the selected deployment files without automatically assigning privileges.
- Reproducible synthetic HTTP capacity checks and documented small-team deployment scope.
- Real loopback SMTP/TLS recovery tests and a calendar-triggered macOS backup rehearsal. External mailbox delivery remains an installation check.

### Changed

- Document lists batch embedding-status and user-specific capture checks, avoiding database round trips per document while retaining workspace boundaries.
- Release metadata, documentation and lockfile project versions prepared for 0.2.0. PostgreSQL schema remains 4; no new data migration is introduced by this candidate.

### Upgrade

- Use the explicit update command and retain its verified pre-update backup.
- Existing accounts are not automatically promoted to operators. If the setup notice appears, follow the host instructions and sign in again.
- See `docs/CAPACITY.md` for measured workloads and limits; the results do not measure OCR/AI throughput or external mail delivery.

## 0.1.1 — 2026-12-08

### Administration, backups and updates

#### Added

- Operator-only release notices with cached public metadata, release notes and a host update command. Checks can be disabled for offline deployments.
- Explicit version updates with a mandatory verified pre-update archive, named recovery record, immutable image selection and shared maintenance exclusion with scheduled backups. Update backups are retained separately without automatic pruning; uncertain migrations never trigger an automatic downgrade.
- A stable-release publication workflow with CI, AMD64/ARM64 images and ready metadata published only after anonymous registry access succeeds. No release is published automatically on merge.

- Host-side scheduled Docker backups with restart attempts on failure, checksum and table-count verification, configurable retention, machine-readable status and systemd/launchd examples. Backup helpers use the deployed image and runtime database settings; scheduling is explicitly installed on the host.

- Explicit instance operator role, account disable/enable actions with password confirmation, and German/English administration views. Fresh setup grants operator rights to the first account; upgrades require an explicit offline host grant.
- Transactional administration events for account controls, operator privileges, invitations and member removal, visible to operators or scoped workspace owners.
- German/English account actions for password changes and signing out other sessions, requiring the current password.
- Password recovery by email with a 30-minute, single-use link, generic request responses and separate request limits. Links are hashed in storage and removed from the browser address bar when opened.
- Interactive offline operator recovery without SMTP; no password command-line argument, account recreation or archive deletion.

#### Changed

- Password replacement revokes all old sessions and reset links atomically. An authenticated password change rotates the current session; email and operator recovery require a fresh login.
- Login rechecks the verified password hash under the write lock so a concurrent password replacement cannot issue a stale session.
- Account disabling revokes sessions, recovery links and pending invitations, cancels jobs and pauses incoming folders. Pending request writes and successful responses revalidate account/session/workspace access; membership recreation cannot revive earlier requests.
- PostgreSQL schema 1, 2 or 3 upgrades transactionally to schema 4 on startup. Existing PostgreSQL and legacy SQLite backups remain restorable into empty targets. Back up with the old release before upgrading; rollback requires its matching pre-upgrade backup.

#### Fixed

- Canceled queued uploads release staging files after commit; the idle worker retries cleanup. Invitation events preserve recipient addresses and invitation IDs, including automatic revocations caused by account disabling or invitation replacement.
- Credential actions share a session-specific password-attempt budget and reset it after successful verification. Disabled operators can be demoted before re-enabling, and disabled accounts cannot receive new invitations.
- Revoked reindexing preserves the previous status; concurrent inbox scans preserve pause notices. Already-authorized permanent deletions complete metadata cleanup after file removal even if their initiating session expires.
- Account confirmation receives focus, preserves loaded pages and explains restored operator rights. Administration logs refresh after workspace changes and discard superseded responses. A stale unauthorized response during password rotation revalidates the new session before signing out the UI.

### PostgreSQL transition

PostgreSQL support and recovery improvements for the early testing release. Business readiness is the target for 0.2.0 and is not claimed for this version.

#### Added

- Standard Compose includes PostgreSQL and a dedicated application role; an override supports independently managed servers.
- Explicit offline SQLite import with transactional copying, content verification, preserved row order and archive binding. Existing OCR, embeddings, sessions and capture progress are retained.
- New backups use PostgreSQL COPY snapshots. Restore accepts these and legacy SQLite backups, always into an empty PostgreSQL database and archive. Maintenance refuses a running service.
- PostgreSQL application and migration tests in the existing required CI job, using disposable databases and fictional documents.

#### Changed

- PostgreSQL replaces SQLite for application runtime. All application and browser tests now use PostgreSQL; SQLite remains only in the frozen legacy importer.
- CI runs backend tests, frontend/browser tests and Docker checks in parallel, with separate test databases and the existing `CI / verify` check combining their results. Automatic code-change checks run only for PRs targeting `main`; manual runs and scheduled dependency audits remain available.

#### Fixed

- Upload and scan files survive a lost PostgreSQL commit acknowledgement. Background jobs recover using their saved state; lease loss stops database access until application restart.
- Backup and restore share reference validation, preserve interrupted permanent deletions and allow retry after failures before commit. Restore markers and durable file writes guard incomplete recovery.
- Legacy import diagnoses embedded NUL characters and offers explicit cleanup in a temporary copy with `--strip-nul`. Original archives remain unchanged.

#### Upgrade notes

- **Manual migration required from 0.1.0:** despite the patch version number, the storage backend changes. Back up the stopped archive with the previous release before following the [SQLite import procedure](docs/DATABASE.md#migrate-an-existing-sqlite-archive). There is no automatic conversion or SQLite runtime fallback.
- Set `POSTGRES_PASSWORD` in the private `.env` before first startup with the bundled database. Existing document files, OCR text and embeddings are preserved by migration; no recapture is required.
- Rollback to 0.1.0 requires its matching code and pre-migration backup. New backups restore to PostgreSQL.

### Scope

- One service and one background worker remain supported. Write transactions retain serialization for correctness. Vector indexing, Row-Level Security and multiple replicas are not part of this release.

## 0.1.0: candidate for public release

### Added

- Account menu with German/English language selection and an explicit sign-out confirmation. Language can also be selected before signing in; failed sign-out requests keep the confirmation open for retry.
- German and English interface translations, including dialogs, accessibility labels, dates, usage counters and known status/error messages. Original document and chat content is preserved.
- Unified incoming jobs panel with folder status, visible errors, import origin, review counts and compact folder settings.

- Small per-answer chat token display with provider-reported input/output counters and an explicit fallback for missing usage.

- Optional temporary chats with saving enabled by default, plus confirmed deletion of all own saved conversations in the current workspace.

- Optional read-only incoming folder per workspace, with operator grants, durable content deduplication, stability checks and background upload jobs. Source files are never modified.


- Configurable OpenAI-compatible chat and embedding providers, including local services, example configuration and a fictional-data connection check.
- Provider/model identity for embeddings, preventing comparisons across incompatible search indexes.
- Optional SMTP invitation delivery with explicit user choice and link fallback.
- Separate backend route modules and frontend components for authentication, documents, conversations and workspace coordination.

- Docker application for hosting on your own server with local accounts, invitations, shared workspaces, and private conversations.
- PDF/image uploads with byte progress, durable background jobs, local OCR, and OCR refresh.
- Reusable QR separators, review of blank pages in duplex scans, resumable capture of individual documents, and optional AI metadata suggestions.
- Document versions, hybrid text/vector retrieval, source citations, highlighted original pages, and confirmed deletion.
- Raypage branding: “Out of mind, within reach.” Existing Fundstelle separator sheets and sessions remain compatible.
- AGPL-3.0 licensing, bundled dependency notices, version display, and a link to the public source repository.
- Offline backup/restore with integrity checks and restoration into a new archive.
- CI, dependency checks, contributor/security documentation, and an explicit manifest for source releases.

### Fixed for release

- Source code links on the sign-in page and in the app footer open the public GitHub repository in a new tab. Removed the source download endpoint, ZIP generator and source archive packaging in Docker and CI.

- Recover background processing after transient failures and expose worker readiness in health checks.
- Reject chat answers when uploads change their archive snapshot; retain access to unreviewed imports.
- Preserve native PDF text during OCR refresh, report completed splits correctly and preserve callback error causes.
- Restrict development origins, support explicit trusted proxies, scrub purged import metadata and cache inbox receipts across restarts.
- Add offline orphan cleanup, a service-wide maintenance lock and restore tests that start the restored application.
- Keep AI metadata suggestions working during unrelated uploads; retire an old capture review when a newer document version is uploaded.
- Scrub historical failed jobs targeting purged documents during migration; keep processing available when staging cleanup fails.
- Refresh worker availability in the interface, clear finished upload tracking and reject unrestricted proxy trust settings.

### Dependency updates

- Migrated to PyMuPDF 2.2, including the upstream fix for CVE-2026-82035 in CLI font extraction, and switched imports to the supported pymupdf module.
- Updated Vite to 8.4, the React plugin to 6.3, TypeScript to 7.0 and Lucide to 1.88.
- Updated the Docker base to Debian 13, uv to 0.13.13 and npm to 12.2.3.
- Pinned Python 3.14.10 and Node.js 26.14.0 across local startup, Docker and CI, with checks against version drift.
- Updated Pillow to 13.0.0 following dependency security advisories.
- Migrated to RapidOCR 3.10 and ONNX Runtime 1.32 with bundled detection/orientation models and the existing Latin recognition model. OCR needs no runtime downloads.
- Python 3.15 remains excluded until ONNX Runtime supplies compatible wheels.
- Removed private diagnostic defaults and excluded local data and credentials from the release process.
- Local startup now installs dependencies from the current npm lockfile on every launch.

### Scope

German UI; local/private deployment; one OCR worker; 25 MiB and 100 pages per file. No enterprise readiness claim. See the README for limits and the release checklist for verification. A GitHub tag/release is created only after the repository is selected and publication is authorized.

# Raypage release verification

## 0.2.0 candidate completion round, 2026-12-08

The candidate adds an operator-only **Check now** button, a shared 60-second manual-check cooldown, and a visible setup notice when an existing installation has no active operator. Disabled update checks stay disabled. Document-list status checks are now batched; workspace access, personal capture state and stale-vector handling remain covered by regressions. Versions are prepared as 0.2.0, with PostgreSQL schema 4 unchanged. This section supersedes earlier publication and verification status below; those entries record their historical stage.

The full backend suite passed **543 tests** and the full offline browser suite passed **47 tests**, with one paid inference test skipped. Frontend typecheck/build, the production candidate Docker build, frozen dependency-lock validation, source manifest and whitespace checks passed. Four backend tests use actual loopback SMTP sockets with authenticated STARTTLS/implicit TLS, trusted and untrusted certificates, delivery refusal and the full password-reset/login flow. No external mailbox delivery was attempted; SMTP is not configured in the local test installation. Each operator must verify delivery with their own SMTP service as described in [mail setup](MAIL.md).

The public `v0.1.1` release and its successful publication workflow were checked, and its advertised GHCR digest was pulled. A separate fictional Compose archive upgraded from that image to the locally built 0.2.0 candidate through the host updater, with a newly verified mandatory backup, preserved original PDF bytes and a missing-operator notice. Explicit host assignment restored operator access. The same pre-update backup restored into a separate empty 0.1.1 instance with preserved permissions and byte-identical original access. Both temporary projects and their volumes were removed afterward. The candidate itself has not been published or tagged.

A temporary macOS launchd job actually fired at its scheduled calendar time, created and verified a schema-4 backup, restarted the app and reported completion. The temporary job was removed afterward. This extends the earlier direct-run backup tests; an actual Linux systemd calendar trigger remains unverified. CI now also runs the scheduled-backup helper against a real Docker archive on Linux. Hosted CI must pass for the final committed candidate; local success does not establish that result.

The [capacity report](CAPACITY.md) records repeatable synthetic HTTP measurements for 1,000 and 5,000 documents, three versions per document and fully populated matching vector metadata, with 1/5/10 concurrent users. All operations and final archive counts passed. At 5,000 documents and ten users, list p95 was 0.538 seconds. The supported starting profile is personal archives and small trusted teams; these short bursts do not measure OCR/AI throughput, browser rendering, large-file storage pressure or prolonged load.

Claude Fable reviewed the implementation and a correction round, finding no remaining blocker or medium finding. Its documentation and benchmark findings were corrected: the public 0.1.1 tag contains the features attributed to it, this evidence section was added, and the final benchmark uses matching vectors and an explicit subprocess environment. The review is an AI code review, not an external audit. Private deployment records, backup archives and test logs remain outside the release manifest.

## Towards 0.2: release updates with mandatory backups, 2026-12-08

Operators can see stable release notices and a host update command. Each actual update requires a newly created, verified database/file backup before replacing the app. Update backups and recovery records are retained separately from scheduled-backup rotation. The publication workflow advertises an update only after the versioned public image is available; merging a PR does not publish or install it.

The full backend suite passed **524 tests**; after review corrections and further regressions, **79 affected tests** passed. The full offline browser suite passed **44 tests**, with one paid inference test skipped. Frontend typecheck/build, the production Docker build, release manifest and whitespace checks passed. Coverage includes operator authorization, incomplete publication, disabled/offline checks, mandatory backup ordering, restart races, configuration drift, failed backups, schema downgrade refusal, environment preservation and cleanup errors after a verified update.

A disposable Compose project with fictional data passed fresh setup/upload, forced backup-verification failure with recovery of the previous app, and a successful update preserving the PostgreSQL container and byte-identical original PDF. A deliberately broken target changed the schema and failed startup; the updater stopped it without reopening the old app. Its automatic pre-update backup restored into a separate empty database/archive, preserving login and original-file access. Local fixture images exercised the updater; public GHCR delivery, multi-architecture publication and a real release have not been performed. No live inference or SMTP delivery was used.

Claude Fable 5.2 reviewed the implementation and two correction rounds. Its final focused review found no remaining blocker or medium finding; a remaining low-priority warning-combination issue was then fixed and regression-tested. The Docker rehearsal also passed with literal dollar signs in the env configuration and a repeated update command against a failed, stopped target. The AI review is not an external audit.

## Towards 0.2: scheduled backups, 2026-12-08

The host runner adds scheduled offline Docker backups, verified retention and machine-readable status without changing the app schema, UI or account roles. Linux and macOS examples use a fixed daily 03:00 window and retain seven successful backups. Schedules require explicit installation; none was activated during development.

The affected backup, runner and release suites passed **79 tests**, including SIGTERM arriving for the first time during cleanup/start/health, large PostgreSQL text fields, destination locking, changed-file and symlink retention refusals, failure retry, missing-backup status and interrupted staging cleanup. A disposable Docker project independently passed rotation, a forced helper timeout with service recovery and staging removal, overdue retry and recent-success skip. A selected backup was restored into a separate empty PostgreSQL database/archive; login, workspace access, table counts and the identical original PDF were verified. An additional real Docker test interrupted a deliberately slow container shutdown with SIGTERM and verified a new start generation that remained healthy after the shutdown window. A subprocess regression checks terminal SIGINT isolation. All data in these checks was fictional; no paid inference or SMTP delivery was used.

Claude Fable 5.2 reviewed the implementation and two correction rounds. Its five initial findings and two cancellation/restart follow-up findings were addressed; the final review found no blocker or remaining medium finding in that scope. Minor diagnostics, scheduler stop grace, test working directory and terminal-hangup handling were then refined and tested. These are AI code reviews, not an external audit.

The Docker build and release manifest passed; the launchd plist parsed successfully. The systemd and launchd schedules themselves were not installed or exercised on a production host. This package does not provide off-host storage, encryption, automatic notifications or guaranteed recovery after host loss/SIGKILL. Those operational limits and manual recovery are documented in [scheduled backups](SCHEDULED_BACKUPS.md).

## Account-administration review corrections, 2026-12-08

Claude Fable 5.2 identified two medium findings in `aad06c3`: canceled queued uploads retained staging files, and invitation history omitted recipients and automatic revocations. Both were independently reproduced, corrected and covered by regressions. The eight lower-priority findings were also addressed. A focused follow-up confirmed all ten original findings resolved and found no new medium-or-higher issue. Its cleanup, privacy and late-session-event notes were then addressed in a final delta. The final review found no blocker. These are AI code reviews, not an external security audit.

The final review's conditional concern about a failed `begin_write` leaving a transaction open does not apply: the adapter rolls back failures itself. A regression using a real PostgreSQL advisory-lock timeout confirmed that cleanup leaves the connection usable and does not delete a file without the lock. The remaining review prerequisites were checked: `record` defaults `actor_id` to `None`, frozen schema-3/4 table order matches the current schema, and `/auth/status` returns 200 with a null user for an expired session without recursively emitting browser expiry events.

Verification: the full backend suite passed **450 tests** after the original corrections. After the final cleanup refinements and four additional regressions, **133 affected tests** passed; the subsequent real-lock-timeout regression also passed. The final full offline browser run passed **41 tests**, with one paid inference test skipped. Coverage includes delayed session rotation, another expiry during status validation, confirmation focus and later account pages, refreshed invitation history, and superseded audit responses. Frontend typecheck/build, final production Docker build, release-manifest and whitespace checks passed.

A separate disposable Compose project passed setup/upload/download. With the ordinary application/database roles, its stopped archive also passed schema 3→4 migration with preserved row counts, a schema-4 backup and restoration into a new empty schema/archive, preserved operator rights and restored original-file access. Schema-1/2/3 backup compatibility is covered by the backend tests. The disposable project and volumes were removed afterward. No live SMTP or paid provider calls were made.

Invitation recipient addresses now remain in administrative history. The documented privacy tradeoff is that a workspace owner who knows an address can infer a disabled account from invitation rejection; automatic workspace revocations hide the unrelated operator identity. Older schema-3 events retain unknown invitation details as null. The normal pre-upgrade backup and explicit operator assignment for an existing archive still apply.

## Towards 0.2: account administration, 2026-12-08

The account-administration branch adds explicit operator rights, account disable/enable actions, transactional administrative events and authorization rechecks during ongoing requests and jobs. This remains an unreleased part of the 0.2 milestone.

The full backend suite passed **439 tests**. The full offline browser suite passed **38 tests**, with one paid inference test skipped. Frontend typecheck/build, production Docker build, release-manifest checks and whitespace checks passed. Existing language test doubles were extended to include the new operator-status request.

Regression coverage includes operator/workspace isolation, password confirmation, self/last-operator protection, session/reset/invitation revocation, fresh login after re-enabling, audit rollback, owner-scoped events and pagination. Tests disable accounts during chat, upload, image rendering, original-file delivery and embedding generation. Removing and recreating a membership cannot revive an earlier request; canceled workers stay canceled after re-enabling. Schema-1/2 migration grants no operator rights, and schema-1/2/3 backup restore plus legacy SQLite regressions pass.

A separate disposable Compose project passed setup, upload and original-file access with the ordinary application/database roles. Its administration checks passed account disabling/enabling, stale-session rejection, scoped operator access and event creation. With that test service stopped, the host helper granted operator rights and produced a schema-3 backup containing both account controls and events. The disposable project and its volumes were removed afterward.

These checks use fictional data and no live inference or SMTP delivery. No new Fable review or hosted CI result is asserted for this package. Deployment requires a pre-upgrade backup and explicit host assignment of operator rights for an existing archive; see [account administration](OPERATIONS.md#account-administration).

## Towards 0.2: account security, 2026-12-08

The development tree adds authenticated password changes, signing out other sessions, email password recovery and offline operator recovery. This is one part of the 0.2 milestone, not a business-readiness declaration or a published release.

The full backend suite passed 408 tests. After adding bounded public recovery quota storage and six further regression cases, the affected authentication, recovery and mail suites passed 49 tests. The full offline browser suite passed 37 tests; the paid inference test remained skipped. Frontend typecheck/build, the production Docker build and release-manifest checks passed.

Coverage includes password/session rotation, unaffected second accounts, invalid/expired/superseded links, concurrent single-use consumption, credential rollback, login racing with password replacement, reset request/attempt quotas, generic delivery failures, STARTTLS/SSL delivery doubles, offline maintenance locks, schema-1 upgrade, schema-1 PostgreSQL backup restore and existing SQLite migration/restore regressions. Browser checks cover confirmation mismatch, wrong current passwords, cancellation, English account labels, missing SMTP, generic recovery acknowledgement, URL token removal and duplicate-submission prevention.

Claude Fable 5.2 performed a static review of the account-security package and a separate follow-up review. Two medium findings were corrected: a stolen session can no longer exhaust another session's credential-action quota, and invalid or unknown email addresses cannot exhaust the global outbound recovery quota. Quota exhaustion preserves existing links and logs no addresses. The follow-up confirmed both corrections and reported no open medium-or-higher finding in the implemented scope. This is an AI code review, not an external security audit.

After these corrections, 95 affected authentication/recovery/mail/database/backup tests passed; the full backend and browser suites were not rerun. The production Docker build and release checks passed again. An additional local Chromium check exercised the actual request/reset/login APIs using a generated token and locally captured mail: the new password worked, the old password and session were rejected, and token reuse failed. No API responses were mocked in that check; SMTP transport was replaced with a local capture, so real delivery remains unverified.

Remaining review suggestions include reducing Argon2 work under the database-wide write lock, improving operator-prompt error messages, and further abuse controls for public deployments. Existing limits and proxy requirements are documented in MAIL.md. All three questioned frontend error translations are present in en.json, which systemText combines with messages.en.json.

All verification used separate test databases and fictional accounts. Real SMTP delivery and hosted CI for a committed revision were not checked. The first startup of this code migrates PostgreSQL schema 1 to 2; retain a backup made with the preceding release before deployment.

Local deployment verification subsequently passed: the preceding image created a complete schema-1 archive backup, every backup checksum was verified, and the updated application started healthy on schema 2. Account and archive row counts were preserved, archived file checksums matched the backup, and the worker reported ready. SMTP remains unconfigured in that local instance; no recovery mail was sent. Private backups and deployment records are excluded from the repository.

## Historical 0.1.1 candidate verification, 2026-12-08

The PostgreSQL change is assigned to 0.1.1. Version 0.2.0 is reserved for the [business readiness milestone](RELEASING.md#release-milestones). At the time of this candidate verification, the local workflow had not tagged or published it. This section records that historical verification, not the current publication status.

The complete backend suite passed 385 tests with a PostgreSQL role without superuser privileges. After four final review corrections, the affected database, recovery and backup modules passed 56 tests, including six added cases. The offline browser suite passed 33 tests; one test requiring paid inference was deliberately skipped. The production Docker build and release manifest checks passed.

A separate Compose setup verified backup and restore with the normal application user and database role. Restored login, document listing and byte-identical original retrieval passed. Losing the service database lock produced HTTP 503; an explicit application restart restored health. Claude Fable 5.2 found no blockers in the reviewed corrections and confirmed the four final changes in a focused follow-up. This was an AI code review, not an external security audit.

The user also confirmed local upload, scan splitting and document questions after a fresh PostgreSQL installation. This manual check does not establish business readiness or replace migration and recovery tests. Hosted CI must still pass for the exact revision selected for release. Earlier verification below is historical and does not imply that old audits were rerun for this candidate.

## Historical 0.1.0 verification: full review fixes, 2026-12-07

At this stage, the full suite passed 356 backend tests and 24 offline browser tests. One browser test requiring paid inference remained deliberately skipped. Frontend typecheck, production build and the release manifest check passed. Counts in this historical section record earlier stages, not the current total.

Regression coverage includes archive changes during chat generation, parallel title suggestions, recoverable worker/database failures, native PDF text preservation through an OCR job, capture recovery across versions, shared-workspace access, purged capture sources, metadata migration, trusted proxy chains and bounded multipart transfers. Provider responses use fictional fixtures; these runs did not send private documents or real email.

A separate Docker Compose instance verified an actual incoming-folder polling cycle using a fictional eight-page scan with QR separators. The source mount rejected writes; two captured documents were saved, the split status was correct and source bytes were unchanged. A stopped backup was restored into a separate volume using the documented cutover override. The restored app passed login, original PDF retrieval, database integrity and worker health checks. A separate automated restore test also covers an archive with a SQLite WAL.

The cutover rehearsal identified and corrected the setup helper's missing `CHOWN` capability. That capability is enabled only for the one-time ownership command, not the running service. A real SMB/CIFS scanner share remains untested because none is configured locally.

Claude Fable 5.2 reviewed the fixes twice. The first follow-up identified regressions in parallel title suggestions and obsolete capture reviews, plus incomplete historical metadata cleanup. These were fixed and covered by tests. The final follow-up found no confirmed blocker in the supplied code. Its remaining documentation notes were incorporated. The production archive was still on schema 7 before deployment, so the complete schema 8 migration applies; no earlier incomplete schema 8 migration had run there. A read-only count found no dismissed capture jobs that would reappear. This model review is not an external security audit.

The source ZIP was extracted into a clean directory; its full backend suite and Docker build passed. Compose configuration was validated for both the base service and optional inbox override. Hosted CI and an actual scanner/network-share test remain separate publication and operator checks.

## Local release gates

- [x] Backend tests, including workspace isolation, build-context boundaries and backup/restore.
- [x] Frontend typecheck/build and offline browser tests.
- [x] Dependency audits against the actual lockfiles; no known findings left unresolved.
- [x] License texts, dependency notices and OCR model checksum checked.
- [x] Source manifest validation and local documentation link check.
- [x] Clean source snapshot built and tested separately.
- [x] Docker smoke test without root privileges with a separate empty archive.
- [x] Backup/restore rehearsal on fictional data.
- [x] Desktop/mobile view and public screenshot checked; no private data in assets.

Verified locally on 2026-12-07 after the runtime upgrade and provider/mail restructuring: 266 backend tests on Python 3.14.10, 20 offline browser tests on Node.js 26.14.0 (1 test requiring paid inference skipped), frontend build and container smoke test with a separate empty archive. The Docker image uses Debian 13 (trixie), Python 3.14.10 and PyMuPDF 2.2; its frontend build uses Node.js 26.14.0, npm 12.2.3, Vite 8.4.1 and TypeScript 7.0.2. Development and CI use the same pinned runtime versions with uv 0.13.13. Real OCR passed inside the nonroot, read-only container with network access disabled, including German spaces, umlauts, numbers, page coordinates and an empty page. The Python runtime audit covered 46 packages; both Python and npm audits reported no known vulnerabilities. The installed Python and frontend package lists reported no outdated versions. Python 3.15 remains excluded because ONNX Runtime 1.32.0 has no compatible wheels. These audits do not prove the absence of vulnerabilities. PyMuPDF was also checked against its upstream security fix for the CLI font-extraction vulnerability CVE-2026-82035, fixed since 2.0.

The source package was extracted and built in a separate directory. Backup/restore with fictional data and desktop/mobile views were checked during the preceding 0.1 release preparation. Docker build and offline OCR passed on Linux/ARM64 and on Linux/AMD64 under Docker Desktop emulation; the application smoke test ran on ARM64. Hosted GitHub CI is still pending. Native startup through start.sh also passed using an isolated archive.

Claude Fable 5.2 reviewed the runtime migration and found no confirmed release blocker. Its open checks for AMD64 binaries and the license files in the PyMuPDF 2.2 wheel were followed up locally. Dependency notices, runtime drift checks and changelog duplication were corrected. The review was performed by an AI model and is not an external security audit.

## Historical pre-0.1.0 publication checklist

- [ ] Select/create canonical repository and inspect staged source files.
- [ ] Enable private vulnerability reporting, appropriate repository protections and dependency/secret alerts.
- [ ] First GitHub CI and dependency workflows pass.
- [ ] Create `v0.1.0` tag/release with the corresponding public source.

These unchecked items record the pre-0.1.0 planning state. Current publication and verification evidence appears at the top of this file; this historical section does not establish repository settings or an external security audit.

## Provider and mail integration verification

Claude Fable 5.2 reviewed the provider, email and module changes. Confirmed findings concerning stale index status, preserving vectors on reindex failure, scan splitting, release path checks and SMTP headers were corrected and covered by tests. A follow-up review found no remaining blockers in the supplied files; configuration and mail-origin edge cases were subsequently tightened.

- OpenAI-compatible requests, key isolation, local keyless operation, error redaction and embedding model changes are covered by fictional unit fixtures.
- Embedding identity is preserved through scan splitting and OCR refresh. Failed reindexing retains a usable previous index, and stale identities expose the reindex action in document history.
- SMTP STARTTLS/SSL, TLS refusal, explicit send selection, owner authorization, delivery failure fallback and the per-account quota are covered by test doubles. No real mail was sent.
- The Ollama example starts through Compose without a real token. A fresh archive smoke test uses a deliberately unreachable local inference endpoint.
- No real Ollama/LM Studio model was downloaded or benchmarked for this change. A successful synthetic protocol test is not a guarantee of document-answer quality. Operators should run the supplied provider check and verify their SMTP delivery.

## Incoming folder verification

The optional folder importer uses owner-specific operator grants and read-only source access. Backend tests cover workspace isolation, stability checks, restart and rename deduplication, source preservation, existing uploads, permission revocation, pausing, invalid files and additive migration. A browser test covers assignment, pause and disconnect. A separate Docker Compose instance with fictional documents verified the real polling loop, completed background import and permanent archive deletion without changing source bytes. Its incoming mount rejected write access. No real scanner folder was used; scanner configuration remains operator-specific.

The inbox review by Claude Fable 5.2 led to explicit retry of unsaved failures, fsync before publishing file records, reserved manual-upload queue capacity, reclaiming revoked grants, bounded restart scans and cleanup of orphaned staging copies. Email grants refer to normalized, existing accounts in the invitation-only account model. Native metadata access timestamps require a read-only mount for strict preservation.

Validation after the inbox changes: 290 backend tests passed in the full suite, followed by three additional hostile-entry/source-boundary tests; frontend build and four affected browser tests passed.

## Chat storage controls

319 backend tests passed after adding optional temporary chats, confirmed deletion of all own saved conversations in the current workspace and per-answer token feedback. Tests cover no message/conversation writes in temporary mode, bounded follow-up context, unavailable source handling, access rechecks, strict confirmation and user/workspace isolation. Browser checks cover the default-enabled switch, temporary follow-ups, mode changes, reload, cancellation, deletion failures and clearing the active conversation.

Token feedback is tested with complete, partial, missing and malformed provider counters, including no-chat requests and answers rejected by source validation. Browser checks cover formatting, missing usage and clearing stale counters. Shared-workspace tests explicitly cover owner/member access in both directions. No live model requests were needed for this change.

## Interface languages and account menu

German remains the default interface language; English is available through the account menu and before sign-in. Language changes retain drafts and open dialogs. Document content, filenames and model answers retain their original text. The preference is stored in the browser, with an in-memory fallback when storage is unavailable.

Claude Fable 5.2 reviewed the translation change before the account menu was added. Its confirmed findings concerning composed warnings, filename preservation, workspace startup errors and missing inbox messages were corrected. Regression checks use fictional data. The review was performed by an AI model and is not an external security audit.

Validation on 2026-12-07: frontend typecheck/build, 33 offline browser tests and 24 source-release tests passed; the paid inference test was skipped. Account tests cover confirmation, cancellation, keyboard focus, duplicate submission protection, retry after logout failure, empty workspaces and invitation account switching. Desktop and mobile menu layouts were inspected. The interface was subsequently deployed and health checked in the local Docker instance.

## Source download removal

The interface links to the public repository. The source download endpoint, ZIP generator, archive packaging and CI packaging step were removed. Build-input validation remains in `scripts/release_manifest.py` and is enforced by Docker's validation stage.

Local validation on 2026-12-07: all 356 backend tests and all 33 offline browser tests passed after the final review follow-up; the paid inference test was skipped. The Docker build and release checks on a clean source snapshot passed. A disposable container with fictional data passed setup, upload and original-file access; `/api/source` returned 404. Inspection confirmed that the runtime image contains no source archive, ZIP generator or old source module. No private document content was used for these checks.

Claude Fable 5.2 reviewed the source download removal together with the account menu, logout confirmation and language switch and found no blocker in the supplied sources. Its possible double-Escape issue could not be reproduced in the supported Chromium browser; the busy logout regression now presses Escape twice before checking failure and retry. Repository and license links were also added to invitation and empty-workspace views following the review. The review was performed by an AI model and is not an external security audit.

# Raypage release verification

## Version 0.2.2, 2026-12-09

- 131 MFA, administration and backup tests passed, including TOTP replay rejection, single-use recovery codes, concurrent consumption, session revocation, rate limits, host recovery, audit rollback and operator-only visibility.
- 56 offline browser tests passed; the paid-inference test was skipped. MFA setup, login, recovery, replacement and disabling work in German and English; its setup dialog was also checked at smartphone width.
- Schema 5→6 migration and encrypted MFA backup/restore passed, including consumed recovery codes and missing or mismatched keys. The scheduled-backup helper also verified a schema-6 Docker archive with enabled MFA and restarted the service.
- Frontend typecheck/build, Docker build, Compose smoke test, frozen lockfile and release-manifest checks passed. Python and frontend dependency audits reported no known vulnerabilities.

## Version 0.2.1, 2026-12-09

- 555 backend tests passed, including workspace audit authorization, transactional rollback, filtering, pagination and deletion retries.
- 54 offline browser tests passed; the paid-inference test was skipped. Coverage includes both interface languages, workspace switching, audit navigation and session expiry.
- PostgreSQL schema 4→5 upgrades preserve existing events. Restore tests cover older supported snapshots and schema-5 backups, including document audit events and pending deletions.
- Frontend typecheck/build, Docker build, Compose smoke test, frozen lockfile and release-manifest checks passed. Python and frontend dependency audits reported no known vulnerabilities.

## Version 0.2.0, 2026-12-08

Verification covers the single-instance deployment for personal archives and small trusted teams described in [capacity and deployment scope](CAPACITY.md). PostgreSQL remains on schema 4.

### Automated checks

- 543 backend tests passed, including authentication, workspace isolation, permission revocation, update authorization and backup/restore.
- 47 offline browser tests passed; one test requiring paid inference was skipped.
- Frontend typecheck/build, production Docker build, frozen dependency-lock validation, source manifest and documentation-link checks passed.
- [GitHub CI](https://github.com/raydraft/raypage/actions/runs/48138705418) and the [dependency audit](https://github.com/raydraft/raypage/actions/runs/48138705447) passed for commit `d0f87d81e40130c81e592e6afb9d48cb3dc06129`.

### Upgrade and recovery

- The published 0.1.1 image was pulled from GHCR and upgraded to the 0.2.0 candidate in a separate deployment with fictional data.
- The host updater created and verified its mandatory pre-update backup. Original PDF bytes and account permissions were preserved.
- The pre-update backup restored successfully into a separate empty 0.1.1 deployment, including login and byte-identical original-file access.
- Missing-operator guidance and explicit host assignment of operator rights were checked.
- A macOS launchd calendar trigger created a verified backup and restarted the application. The scheduled-backup helper also passed against a real Docker archive in Linux CI.

### Mail and capacity

- Four backend tests use actual loopback SMTP sockets with authenticated STARTTLS/implicit TLS, certificate validation, delivery refusal and the full password-reset/login flow.
- Synthetic archives with 1,000 and 5,000 documents, three versions per document and matching vector metadata passed concurrent HTTP workloads with 1, 5 and 10 users. All operations and final archive counts passed.
- At 5,000 documents and ten users, document-list p95 was 0.538 seconds. The [capacity report](CAPACITY.md) describes the host, workload, reproduction steps and measurement limits.

## Installation-specific checks and limits

- External mailbox delivery must be verified with the configured SMTP service; the release tests use fictional recipients and loopback transport. See [mail setup](MAIL.md).
- An actual Linux systemd calendar trigger remains unverified. Operators must install their schedule and check that it fires, retains verified backups and restarts the service. See [scheduled backups](SCHEDULED_BACKUPS.md).
- Capacity measurements are short HTTP workloads. They do not measure OCR/AI throughput, browser rendering, large-file storage pressure or prolonged load.
- Provider configuration, answer quality and real scanner/network-share behavior depend on the installation. Follow the [provider](PROVIDERS.md) and [incoming-folder](INBOX.md) checks.
- Rehearse recovery with the installation's own storage and backup destination. Verified local backups alone do not provide protection from host loss. See [operations](OPERATIONS.md).

## Before each release

Run the checks in [release preparation](RELEASING.md#prepare-a-candidate) for the exact revision selected for publication. Earlier results do not replace checks of changed code or installation-specific validation. Keep release notes focused on resulting behavior, upgrade requirements, reproducible verification and known limits.

# Operations

## Supported deployment

Docker Compose on a local/private host is the recommended setup. The container runs as UID/GID 10001, with a root filesystem that cannot be modified and writable `/app/data` and `/tmp`. Native development uses Python 3.14.10, Node.js 26.14.0 LTS, npm 12.2.3 and uv 0.13.13 on Linux/macOS (Windows: Docker or WSL2).

The first visitor can create the initial account. Complete setup on localhost before providing network access. The Compose file intentionally publishes `127.0.0.1:8000`, not all interfaces. Shared remote access requires an independently configured HTTPS reverse proxy and network controls; the repository does not supply or enable a public deployment.

## Configuration

See [provider setup](PROVIDERS.md) for all AI variables and local models, and [mail setup](MAIL.md) for optional SMTP. Existing HETZNER_* variables remain legacy fallbacks for the Hetzner provider.

Copy `.env.example` to `.env` for Compose or `start.sh`. Direct `uvicorn` does not automatically load `.env`.

| Setting | Default / purpose |
| --- | --- |
| `.token` | Provider token, mounted without write access in Docker; keep outside version control |
| `HETZNER_INFERENCE_TOKEN` | Alternative for native execution; not forwarded by default Compose |
| `HETZNER_BASE_URL` | `https://inference.hetzner.com/v1` |
| `HETZNER_CHAT_MODEL` | `zai-org/GLM-5.3-Flash`; must be available to your account |
| `HETZNER_EMBEDDING_MODEL` | `BAAI/bge-m3`; changing it requires reindexing all searchable documents |
| `PORT` | Host port, default 8000 |
| `DATA_DIR` | Native data directory; Docker fixes it to `/app/data` |
| `APP_ORIGIN` | Explicit external origin for a separately configured proxy; otherwise local hosts only |
| `TRUSTED_PROXIES` | Empty by default; only explicit proxy IPs/CIDRs may forward client addresses. Invalid values and `/0` networks prevent startup |
| `RAYPAGE_DEV` | Native development only; enables port 5173 origins when set to `true` |
| `COOKIE_SECURE` | `false` for local HTTP; set `true` for HTTPS |

After replacing `.token`, recreate the container (`docker compose up -d --force-recreate`) so the mounted file is refreshed. Protect the token file and parent directory; account for container UID 10001 when setting read permissions. Never paste the token into an issue or build argument.

## Upgrade

1. Back up the entire archive as below.
2. Replace/update the application sources in the same project directory. Keep the Compose project name unchanged so the `archive` volume is reused.
3. Run `docker compose up --build -d --remove-orphans`.
4. Check `docker compose ps`, open a document, check a citation and inspect the job list.

When upgrading from Fundstelle, the service name changes to `raypage`; old QR sheets and sessions remain valid. `--remove-orphans` removes the obsolete service container, not the archive volume. Never use `down -v` during an upgrade.

## Offline backup

A complete backup needs both the database and files. Stop the service so no document changes can occur. The helper refuses to run while the web application or upload worker holds its lock, including when the worker is recovering. Keep the backup outside `/app/data`; it contains sensitive data and is **not encrypted**.

From the project directory:

```sh
mkdir -p .work/backups
docker compose stop raypage
docker compose run --rm --no-deps -T \
  -v "$PWD/.work/backups:/backups" raypage \
  python scripts/backup.py create --output /backups/raypage-backup.zip
docker compose up -d --wait
```

Choose a new filename for each backup: existing backups are never overwritten. On Linux, grant UID 10001 write permission to the specific backup directory (for example `sudo chown 10001:10001 .work/backups`); do not change ownership of the entire project. If backup creation fails, restart the service after investigating the error. Copy successful backups to a separate protected device/location and set a retention policy.

Included: database (including SQLite journal/WAL if present), original files, and pending upload files, with a SHA-256 checksum for every file. Previous backups, logs, token files and the worker lock are excluded. Application code, API tokens, private `.env`, `.inboxes.json` and any private Compose overrides must be retained separately and protected. Keep the source version corresponding to each backup.

## Restore rehearsal into a new volume

The restore command only accepts an **empty** target. Never restore over your working archive. Use a new volume and a temporary loopback port to test first:

```sh
docker volume create raypage-restore-test
docker compose run --rm --no-deps -T \
  -v raypage-restore-test:/restore \
  -v "$PWD/.work/backups:/backups:ro" --user 0:0 --cap-add CHOWN raypage \
  sh -c 'chown 10001:10001 /restore'
docker compose run --rm --no-deps -T \
  -v raypage-restore-test:/restore \
  -v "$PWD/.work/backups:/backups:ro" raypage \
  python scripts/backup.py restore --input /backups/raypage-backup.zip --data-dir /restore
```

The helper validates paths, checksums and SQLite integrity before installing the restored folders. It rebases absolute document paths to the target directory. Keep the same mount path when starting the restored archive:

```sh
docker compose run --rm --no-deps -T \
  -p 127.0.0.1:8002:8000 \
  -v raypage-restore-test:/restore -e DATA_DIR=/restore raypage
```

Open `http://localhost:8002` in a separate browser profile. Check login, original files, source highlights, versions and pending jobs. Stop this temporary container with Ctrl+C. This rehearsal does not replace the live archive. For a deliberate switch, follow the cutover instructions below.

For native execution, stop the server and use `python scripts/backup.py create --data-dir data --output /path/outside/data/backup.zip`, then `restore --input … --data-dir /new/empty/archive`. Restore only backups you trust; checksums detect corruption, not a malicious author.

## Troubleshooting

- **Token configured but chat fails:** health status only verifies presence, not provider authorization, credits or model availability. Check `.env` model names and provider account; do not post raw provider requests.
- **No search results:** check capture completion and selected workspace. Retry indexing from the document history. OCR refresh is under Documents and runs as a job. Existing stored quotes do not change retroactively.
- **Slow scans:** OCR runs locally on CPU; progress is per page. Minimize the job window. No GPU is required.
- **Filesystem permission errors:** archive paths must be writable by UID 10001; `.token` must be readable. Do not disable all container safeguards to work around one mount permission.
- **Native startup after updating:** `start.sh` bootstraps the pinned Python, Node.js, npm and uv tools, reinstalls the npm lockfile and rebuilds the client. Runtime consistency is checked by `scripts/check_release.py`.
- **Logs:** `docker compose logs --tail=100 raypage`. Diagnostics may contain file metadata; redact before sharing.

Version 0.1 has no interface for resetting passwords. Preserve administrator credentials securely. A healthy backup is essential; do not delete the archive to reset an account you need to keep.

## Restore for an actual cutover

Retain the old volume until verification is complete. First create a new volume and a private `compose.restore.yaml` that points the logical archive volume to it:

```yaml
volumes:
  archive:
    external: true
    name: raypage-restored
```

Restore at the final `/app/data` mount path:

```sh
docker volume create raypage-restored
docker compose stop raypage
docker compose -f compose.yaml -f compose.restore.yaml run --rm --no-deps -T --user 0:0 --cap-add CHOWN raypage \
  sh -c 'chown 10001:10001 /app/data'
docker compose -f compose.yaml -f compose.restore.yaml run --rm --no-deps -T \
  -v "$PWD/.work/backups:/backups:ro" raypage \
  python scripts/backup.py restore --input /backups/raypage-backup.zip --data-dir /app/data
docker compose -f compose.yaml -f compose.restore.yaml up -d --wait
```

Keep this override in every later Compose command, together with `compose.inbox.yaml` if used. Verify login, documents, citations and pending imports. To roll back, stop the new container and start with the previous Compose files; do not remove either volume. Configuration, credentials and external incoming folders are not in the archive backup.

## Offline orphan cleanup

An interrupted write can leave an unreferenced internal PDF or image copy. Stop Raypage before checking. This command reports only a count and does not change anything:

```sh
docker compose stop raypage
docker compose run --rm --no-deps -T raypage python scripts/backup.py cleanup
```

After taking a backup, append `--delete` to remove those unreferenced internal files, then restart with `docker compose up -d --wait`. Referenced files, unknown filenames and symlinks are preserved. External source folders are never inspected or changed by this command. No automatic cleanup runs alongside web requests.

## Compatibility APIs

The authenticated `/api/demo` and `/api/versions/{id}/scan-commit` endpoints remain for compatibility and tests. They have no navigation entry and continue to enforce workspace permissions. New uploads use the resumable capture workflow.

At most four HTTP file transfers are parsed concurrently, bounding multipart temporary-file usage on the supplied 256 MiB tmpfs. Extra transfers receive HTTP 429 and can be retried. The archive job queue is a separate limit. Health returns HTTP 503 while the background worker is unavailable or recovering.

If the operating system refuses removal of a staging upload, processing continues and cleanup retries at the next worker start. Until permissions or storage errors are resolved, that copy can remain even after its document is purged and can be included in backups. Investigate cleanup warnings and apply the backup retention policy after resolving the cause.

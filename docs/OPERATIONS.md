# Operations

## Supported deployment

Docker Compose on a local/private host is the recommended setup. The container runs as UID/GID 10001, with a root filesystem that cannot be modified and writable `/app/data` and `/tmp`. Native development uses Python 3.14.10, Node.js 26.14.0 LTS, npm 12.2.3 and uv 0.13.13 on Linux/macOS (Windows: Docker or WSL2).

The first visitor can create the initial account. Complete setup on localhost before providing network access. Compose publishes `127.0.0.1:8000` by default; the bind address and port can be changed through `.env`. Internet access requires an independently configured HTTPS reverse proxy and network controls; the repository does not supply or enable a public deployment.

## Configuration

PostgreSQL is required and starts with the standard Compose configuration. [Database setup](DATABASE.md) describes external servers, explicit SQLite migration and backup formats. Use the same Compose files for the running service and maintenance commands.

See [provider setup](PROVIDERS.md) for all AI variables and local models, and [mail setup](MAIL.md) for optional SMTP. Existing HETZNER_* variables remain legacy fallbacks for the Hetzner provider.

`./raypage setup` writes `.token` and `.env` for a new installation and keeps existing files, adding only missing values. To configure by hand instead, copy `.token.example` to `.token` and `.env.example` to `.env`, set a generated `POSTGRES_PASSWORD`, and run `docker compose up --build -d`; the container runs as UID 10001 and must be able to read `.token`. `./raypage setup --build` builds the checked-out source instead of downloading the published image. `start.sh` reads the same `.env`; direct `uvicorn` does not load it automatically.

Stop the service with `docker compose down` and start it again with `docker compose up -d`. The `archive` volume holds documents and pending uploads; the `postgres` volume holds the database. **Do not use `down -v` unless you intend to delete both.** Available models depend on your provider account; configure an enabled model if the defaults are unavailable. A missing or rejected token does not erase documents, but AI answers require a working API connection.

| Setting | Default / purpose |
| --- | --- |
| `.token` | Provider token, mounted without write access in Docker; keep outside version control |
| `HETZNER_INFERENCE_TOKEN` | Alternative for native execution; not forwarded by default Compose |
| `HETZNER_BASE_URL` | `https://inference.hetzner.com/v1` |
| `HETZNER_CHAT_MODEL` | `zai-org/GLM-5.3-Flash`; must be available to your account |
| `HETZNER_EMBEDDING_MODEL` | `BAAI/bge-m3`; changing it requires reindexing all searchable documents |
| `PORT` | Host port, default 8000 |
| `RAYPAGE_BIND_ADDRESS` | Compose host bind address, default `127.0.0.1`; `0.0.0.0` listens on all IPv4 interfaces |
| `DATA_DIR` | Native data directory; Docker fixes it to `/app/data` |
| `POSTGRES_PASSWORD` | Required private password for the bundled PostgreSQL application role |
| `DATABASE_URL` | Required PostgreSQL URL for native/external deployments; Compose constructs it for the bundled server |
| `APP_ORIGIN` | Full browser origin for LAN or proxy access, including scheme and non-default port; otherwise local hosts only |
| `TRUSTED_PROXIES` | Empty by default; only explicit proxy IPs/CIDRs may forward client addresses. Invalid values and `/0` networks prevent startup |
| `RAYPAGE_DEV` | Native development only; enables port 5173 origins when set to `true` |
| `COOKIE_SECURE` | `false` for local HTTP; set `true` for HTTPS |

`./raypage token` replaces the token and recreates the container in one step. After replacing `.token` by hand, recreate the container (`docker compose up -d --force-recreate`) so the mounted file is refreshed. Protect the token file and parent directory; account for container UID 10001 when setting read permissions. Never paste the token into an issue or build argument.

## Host command

`./raypage` in the installation directory wraps the routine host tasks for the Docker Compose deployment. It needs Python 3.11+ and the local Docker CLI and can be started from any directory. A new installation is registered by `./raypage setup`. Run `./raypage adopt` once for an installation that was started by hand; later commands use the recorded Compose files, env file and project name.

| Command | Purpose |
| --- | --- |
| `./raypage setup` | First start of a new installation: token, database password, network access, published image. `--access`, `--port` and `--origin` answer its questions in advance; `--build` builds the local source |
| `./raypage status` | Version, health, available update, last scheduled backup |
| `./raypage doctor` | Checks Docker, health, Compose configuration, maintenance locks, update recovery, backup networks and permissions, browser address, operator setup and the optional Cloudflare connector. `--provider` also tests the AI services with fictional text and may incur charges |
| `./raypage update` | [Update with a mandatory backup](UPDATES.md#update-with-one-command) |
| `./raypage backup enable` | [Daily verified backup](SCHEDULED_BACKUPS.md); also `run`, `status`, `disable` |
| `./raypage operator grant EMAIL` | Assign the operator role; `revoke` removes it |
| `./raypage accounts list` | Also `disable`, `enable` and `reset-mfa` with an email address |
| `./raypage reset-password EMAIL` | [Account recovery without SMTP](#account-recovery-without-smtp) |
| `./raypage inbox add` | [Incoming folder with its own network share and login](INBOX.md#several-folders-with-the-host-command); also `list`, `password NAME`, `remove NAME` |
| `./raypage token` | Set or replace the AI service token. Asks for it with hidden input, keeps the file's owner and permissions, recreates the app container and reports whether the AI service is configured |
| `./raypage logs` | Application logs; `--follow` keeps them open |

Account commands reserve the same maintenance slot as updates and backups. They stop Raypage briefly and restart the original container even if the script fails. An already stopped container stays stopped. Account commands check the running configuration and update recovery records. They can still run when the backup helper cannot select a database network. The procedures below show the equivalent individual Docker commands.

## Network access

For a trusted LAN, configure the bind address, an unused host port and the browser origin together in `.env`. For example:

```dotenv
RAYPAGE_BIND_ADDRESS=0.0.0.0
PORT=8002
APP_ORIGIN=http://192.168.1.100:8002
```

Replace the example IP with the server's actual LAN address. `0.0.0.0` is a listening address, not a browser address. To listen on one interface only, use that interface's IP as `RAYPAGE_BIND_ADDRESS`. Keep `COOKIE_SECURE=false` for HTTP. Apply with `docker compose up -d` using the same project and Compose files, then open the configured `APP_ORIGIN` from another LAN device. PostgreSQL still has no published host port.

If the page reports “Ungültiger Host”, check that `APP_ORIGIN` matches the address used in the browser. If the connection cannot be established, check the bind address, port and host firewall. Docker port publishing follows Docker's networking rules; setting `APP_ORIGIN` does not restrict which clients may connect. HTTP is unencrypted; use HTTPS for access over untrusted networks.

With an HTTPS reverse proxy, set `APP_ORIGIN` to the public HTTPS origin and `COOKIE_SECURE=true`. Configure the backend binding so only the intended proxy/network can reach it, and trust only the actual proxy addresses when using `TRUSTED_PROXIES`.

For existing installations, this option requires the updated Compose file on the host. Updating only the application image does not change host-side port mappings.

The default Uvicorn INFO level shows login decisions. Higher log levels hide these entries. Requests rejected before the login handler and unexpected server errors may have no login entry. To check which address the login limiter uses, run `docker compose logs --since 5m raypage | grep 'LOGIN '` after signing in. The ordinary access log shows the direct peer. In login entries, `client` is the address used for the IP limit and `proxy` is the trusted peer (`-` for direct requests). If both addresses match, check forwarding before relying on separate IP limits. Missing or invalid forwarding data leaves the proxy address in use. Compare log entries from two different internet connections. The email limit also applies across IP addresses. See [log privacy](PRIVACY.md).

### Optional direct LAN access alongside HTTPS

For a trusted IPv4 LAN, keep the public address for invitations and password resets and add a direct fallback. Example for a host on a /24 network:

```dotenv
RAYPAGE_BIND_ADDRESS=192.168.1.100
PORT=8002
APP_ORIGIN=https://archive.example.org
COOKIE_SECURE=true
APP_LOCAL_ORIGIN=http://192.168.1.100:8002
APP_LOCAL_NETWORK=192.168.1.0/24
```

Use the actual private subnet containing the server and clients. Both extra settings are required together. Use lowercase addresses without paths or default ports. Apply with the same Compose project and inbox files. Sign in separately at each address. Enabling this mode requires a fresh login. The HTTPS cookie stays Secure. The LAN cookie works only on the local route.

HTTP exposes passwords, session cookies and documents to anyone able to intercept LAN traffic. Browsers share cookies across ports on the same IP, so use an address with only trusted services. Only use this on a trusted network. Restrict the port to the LAN and intended proxy by firewall. Never forward the LAN port from the internet. If the proxy used loopback, update its upstream to the new binding. Preserve the public Host header through the HTTPS proxy (for nginx, set `proxy_set_header Host $http_host;`). A proxy inside the allowed LAN that hides its presence and rewrites Host looks like a direct client. List only actual proxy addresses in TRUSTED_PROXIES. The fallback rejects proxy headers, trusted proxies and connections whose direct peer is outside APP_LOCAL_NETWORK. If NAT masks the peer, fix the network path instead of widening the subnet.

Test both addresses, then disconnect the tunnel and sign in again via the IP. External AI and mail services still require connectivity. To disable the fallback, remove both APP_LOCAL settings and recreate the app container.

### Optional Cloudflare Tunnel

Local operation and other reverse proxies need no Cloudflare account. The optional connector requires a registered Docker Compose installation with a working initial account. Cloudflare terminates HTTPS and can read requests and documents. A published route exposes the sign-in page to the internet unless you configure Cloudflare Access. Consider protecting the hostname before publishing it.

1. In the [Cloudflare dashboard](https://dash.cloudflare.com/), create a dedicated remotely managed tunnel. Copy only its connector token. Do not reuse a token from another application or put it in a shell command.
2. Run `./raypage tunnel setup cloudflare` in the registered installation. Supply the HTTPS origin, optionally the existing private HTTP address and subnet, and the token at the hidden prompt. Confirm the brief app restart. For LAN access the existing host binding must already serve the selected IP and port. The HTTP risks above still apply.
3. After the connector is ready, add a [published application route](https://developers.cloudflare.com/tunnel/concepts/routing/) for the chosen hostname with service `http://raypage:8000`. Preserve the public Host header. Keep the archived documents and API responses out of CDN cache rules.
4. Test the public login from outside the LAN. If configured, test the LAN login separately. The connector status verifies its connection to Cloudflare. DNS, Access rules and public routing need separate checks.

`./raypage tunnel status` reports local connector readiness. `disable` stops the connector and restores the underlying Compose settings, including the original invitation address. `enable` reapplies the saved tunnel settings. `remove` disables the connector and deletes the local token and site settings. Remove the route and tunnel at Cloudflare separately. Links already sent keep their original address.

The helper registers `compose.cloudflared.yaml` and `.raypage/cloudflared.json` alongside the existing files, including inbox overlays. It leaves the base Compose files and env file untouched. Use the registered host commands or include every file listed by `./raypage status` in manual Compose commands. The connector uses a separate outbound network and shares a private network only with the app. The app trusts the connector's assigned IPv4 address. The helper checks Docker subnets and, where available, host routes via `ip`. Check VPN routes before enabling. The connector image is pinned in the overlay. Review changes there when updating.

Keep `.raypage/cloudflared.token` private. It is mounted as a file only in the connector and is outside Raypage archive backups. Recreate the connector after restoring to another server. If the connector cannot connect, check outbound connectivity and the token. Use `./raypage tunnel remove` before setting up a replacement.

### Invitation security

Owners can require two-factor authentication per invitation. Existing accounts enroll before joining. New accounts set a password, then complete authenticator enrollment before archive access. While any such membership remains, the account cannot disable its second factor. A host reset requires enrollment again. Removing the last such membership allows the member to disable MFA without automatically turning it off.

## Upgrade

For an upgrade from 0.1.0, follow the [SQLite migration procedure](DATABASE.md#migrate-an-existing-sqlite-archive) instead. The new application refuses to open a SQLite archive directly.

1. Back up the entire archive as below.
2. Replace/update the application sources in the same project directory. Keep the Compose project name unchanged so the `archive` volume is reused.
3. Run `docker compose up --build -d --remove-orphans`.
4. Check `docker compose ps`, open a document, check a citation and inspect the job list.

When upgrading from Fundstelle, the service name changes to `raypage`; old QR sheets and sessions remain valid. `--remove-orphans` removes the obsolete service container, not the archive volume. Never use `down -v` during an upgrade.

## Offline backup

The [release update command](UPDATES.md) takes a separate, mandatory verified backup before every installation. Its recovery record names the exact backup and previous image; scheduled retention never removes these update backups.

For host scheduling, retention and machine-readable backup status, see [scheduled backups](SCHEDULED_BACKUPS.md). The scheduled runner uses the same offline snapshot format and restores through the procedure below.

These commands use the bundled PostgreSQL deployment. For an external database, include `-f compose.yaml -f compose.external-db.yaml`. Leave PostgreSQL running while the application is stopped.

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

Included: a consistent PostgreSQL COPY snapshot, original files, and pending upload files, with a SHA-256 checksum for every file. New backups contain no SQLite database. Previous backups, logs, token files and the worker lock are excluded. Application code, API tokens, private `.env`, `.inboxes.json` and any private Compose overrides must be retained separately and protected. Keep the source version corresponding to each backup.

## Restore rehearsal into a new volume

The restore command requires both an **empty PostgreSQL database** and an **empty archive directory**. It accepts current PostgreSQL backups and old SQLite backups. Never restore over your working archive.

Use a separate Compose project and loopback port. Create a private `.work/restore.env` with the provider configuration needed for verification, a newly generated `POSTGRES_PASSWORD`, and `PORT=8002`. Leave `DATABASE_URL` unset so this project uses its own bundled database. Set `AI_TOKEN_FILE` if your provider setup needs it. Ensure your shell does not export a `DATABASE_URL` that overrides this file.

```sh
docker compose --env-file .work/restore.env -p raypage-restore-test up -d --wait postgres
docker compose --env-file .work/restore.env -p raypage-restore-test run --rm --no-deps -T \
  -v "$PWD/.work/backups:/backups:ro" raypage \
  python scripts/backup.py restore --input /backups/raypage-backup.zip --data-dir /app/data
docker compose --env-file .work/restore.env -p raypage-restore-test up --build -d --wait
```

This creates separate `raypage-restore-test_archive` and `raypage-restore-test_postgres` volumes. Use a new project name for each rehearsal; a repeated restore refuses populated targets. The image must already be built, or build it before the restore command.

The helper validates paths, checksums, schema, row counts, foreign keys and referenced files. It rebases absolute document paths and creates a new database binding. If commit or binding is interrupted, `restore.pending` blocks startup; retry from the intact backup into another empty database and archive.

Open `http://localhost:8002` in a separate browser profile. Check login, original files, source highlights, versions and pending jobs. Stop the rehearsal with the same project and environment options followed by `down`. Retain its volumes until verification is complete. This rehearsal does not replace the live archive.

For native execution, stop the server, export its `DATABASE_URL`, and use `python scripts/backup.py create --data-dir data --output /path/outside/data/backup.zip`. For restoration, set `DATABASE_URL` to a new empty database and run `python scripts/backup.py restore --input /path/to/backup.zip --data-dir /new/empty/archive`. Restore only backups you trust; checksums detect corruption, not a malicious author.

## Troubleshooting

- **Token configured but chat fails:** health status only verifies presence, not provider authorization, credits or model availability. Check `.env` model names and provider account; do not post raw provider requests.
- **No search results:** check capture completion and selected workspace. Retry indexing from the document history. OCR refresh is under Documents and runs as a job. Existing stored quotes do not change retroactively.
- **Slow scans:** OCR runs locally on CPU; progress is per page. Minimize the job window. No GPU is required.
- **Filesystem permission errors:** archive paths must be writable by UID 10001; `.token` must be readable. Do not disable all container safeguards to work around one mount permission.
- **Native startup after updating:** `start.sh` bootstraps the pinned Python, Node.js, npm and uv tools, reinstalls the npm lockfile and rebuilds the client. Runtime consistency is checked by `scripts/check_release.py`.
- **Logs:** `docker compose logs --tail=100 raypage`. Diagnostics may contain file metadata; redact before sharing.

Use **Passwort vergessen? / Forgot password?** on the sign-in page for email recovery when SMTP is configured. Without SMTP, use the operator procedure below. Never delete the archive to reset an account.

## Account administration

Operators open **Einstellungen / Settings → Konten verwalten / Manage accounts** through the account menu to disable or enable accounts and grant or revoke operator access. Changes require the operator's current password and explicit confirmation. Operators cannot disable themselves or change their own operator role. The last active operator remains protected. Under **Settings → Roles and permissions**, operators can list all workspaces and their members and change existing members’ roles without joining the workspace. Role changes require the operator’s current password, preserve the last active owner and cannot change the actor’s own workspace role. Changes are recorded in both workspace and administration logs. This role grants account and workspace-role administration and access to the administration log; document and conversation access still follows workspace membership and authorship.

An upgraded instance with no active operator shows **Betreiber fehlt / No operator** to signed-in users. The update command prints the corresponding host commands. This notice does not grant access to accounts, update metadata or documents. Assign the role explicitly, then sign in again to see account administration and updates.

On a new installation, the first account created during setup becomes an operator. Upgrades and legacy imports grant no operator rights to existing accounts. After taking the pre-upgrade backup and applying the new image, assign the intended operator explicitly on the host:

```sh
docker compose stop raypage
docker compose run --rm --no-deps -T raypage python scripts/manage_accounts.py list
docker compose run --rm --no-deps -T raypage python scripts/manage_accounts.py grant-operator --email person@example.org
docker compose up -d --wait raypage
```

The helper applies the schema migration under maintenance locks and checks the archive/database binding. It refuses a running service. Other actions are `revoke-operator`, `disable` and `enable`, each with `--email`; the last active operator remains protected. Native installations use the same commands with the matching private `DATABASE_URL` and `--data-dir /path/to/archive`. Operator rights can be revoked while an account is disabled; enabling a still-privileged account restores its operator access, as shown in the confirmation. Granting or revoking operator rights invalidates that account's sessions and reset links, requiring a fresh login.

Disabling an account revokes its sessions, reset links, invitations it created and invitations addressed to it. Its queued/running jobs fail and its configured incoming folders pause. Staging files for terminal jobs are removed after commit, with retries while the worker is idle. New invitations to disabled accounts are rejected. Existing archive documents, conversations and memberships remain. Enabling the account requires a fresh login; failed jobs and paused incoming folders do not restart automatically. Already committed document content remains even if subsequent indexing is interrupted. Interrupted reindexing retains the previous index status. A permanent deletion that already removed its files completes its database cleanup even if the initiating session is revoked. Pending writes and responses recheck authorization; response streams already started and requests already sent to a model provider cannot be recalled.

The log records account state, operator grants/revocations, invitations, member removals and workspace-role changes in the same transaction as the action. Operators see the instance log; workspace owners see their own workspace's invitation/member events and document audit log. Document activity is excluded from the instance operator log; operator status alone grants no access to it. Events retain IDs, timestamps and action types, and resolve current account emails for display. New invitation events also retain the recipient address and invitation ID, so creation, acceptance and revocation remain traceable after the invitation itself is gone. Account disabling and replacement invitations record each automatic revocation. Workspace logs attribute revocations caused by account disabling to server administration; the instance account event retains the initiating operator. Normal expiry remains defined by the invitation expiry time. Old schema-3 events may lack recipient details. Passwords, tokens and document contents are excluded. There is no API for editing or deleting events; they remain until the archive is removed or restored. A host/database administrator can alter them, so this is not a tamper-evident audit ledger. Backups include account restrictions and events. Restoring an older backup also restores its earlier permissions; review account access before reopening the service.

### Workspace audit log

Workspace owners open **Benutzermenü → Workspace-Audit-Log**. The dedicated page keeps the app header and follows its selected workspace. **Zurück zum Archiv** returns to the chat and document view. The log shows document creation, added versions, metadata changes during capture, moves to trash, restores, and the start and completion of permanent deletion. Uploads, incoming folders, demo imports and both scan-splitting paths are included. Incoming-folder events identify the account responsible for the folder and label the origin. Failed or repeated operations do not create duplicate successful events. A failed permanent deletion leaves a start event; completion is recorded only after file removal and metadata cleanup.

Filter by action and an inclusive local date range; dates use the browser's time zone. The API accepts timezone-aware `since` (inclusive) and `until` (exclusive) timestamps, an exact `action`, and an opaque `before` cursor returned as `next_cursor` (an event ID, not a row number). Each page contains at most 100 events. Refresh to see new activity.

Events retain document/version IDs, version numbers, actors, timestamps, origin and changed field names. They do not retain document contents, filenames, historical titles, metadata values or private chats. Displayed document titles and account emails reflect current records. Titles disappear once permanent deletion begins; document IDs remain after deletion. Viewing, downloading, OCR refresh and reindexing are not recorded in this first version. Older document activity is not backfilled.

Version 0.2.1 introduced the PostgreSQL schema 4 to 5 migration. Stop the old application and create a verified backup before upgrading. Existing administrative events are preserved. Schema 1–4 PostgreSQL backups and legacy SQLite backups can still be restored into an empty target with the new code; new backups include document events. To return to 0.2.0, use its matching pre-upgrade backup and code. Audit records are retained with the archive and are not tamper-evident against host/database administrators.


## Account recovery without SMTP

This command is for the host operator with access to the matching archive and database. It changes only the selected account's password and revokes its sessions and reset links; documents, workspaces and conversations remain intact. Workspace ownership does not grant password-reset authority over other members.

Use the updated image and schema (start the updated application once to apply its transactional schema migration). Then stop the application, keep PostgreSQL running, and use an interactive terminal:

```sh
docker compose stop raypage
docker compose run --rm --no-deps raypage python scripts/reset_password.py --email person@example.org
docker compose up -d --wait raypage
```

Enter the new password twice at the hidden prompts (10–256 characters). Do not use `-T`, shell arguments, environment variables, or a pipe for passwords. For native installations, stop the server, export its private `DATABASE_URL`, and run `python scripts/reset_password.py --data-dir /path/to/archive --email person@example.org` in a terminal. The helper requires the archive binding and both file/database maintenance locks; it refuses a running service or an unknown account.

Email resets and operator resets require signing in again. Changing a password from the account menu keeps only a newly issued current session. **Andere Sitzungen abmelden / Sign out other sessions** preserves the current session and requires the current password. Revocation prevents subsequent authenticated requests; it does not retract downloaded data or cancel every request that already passed authentication. Already accepted background uploads continue.

Backups contain the credential state at backup time. A restore can bring back earlier passwords, unexpired sessions and unexpired reset links; perform the necessary credential resets before reopening a restored instance.

## Optional MFA

Successful MFA activation, deactivation, recovery-code replacement and explicit host resets are recorded in the operator administration log with the account, actor and timestamp. These account-wide events do not appear in workspace logs. Setup keys and codes are never included. Earlier changes are not backfilled.

Users manage **Benutzermenü → Zwei-Faktor-Authentifizierung** independently of their workspace role. Setup requires the current password, scanning the locally generated QR code (or entering its key), and a valid six-digit authenticator code within ten minutes. Ten recovery codes are shown once; each replaces the authenticator code for one operation. Replacing the codes or disabling MFA requires the password and a current second factor. Enabling or disabling MFA invalidates all existing sessions and reset links, then creates a fresh session for the initiating browser.

MFA uses 30-second TOTP intervals with a one-interval clock tolerance and rejects previously accepted counters. Keep the host clock synchronized. Account-level factor limits apply across login and MFA management, in addition to the existing password limits; the process-local limits reset on restart. A password-only login never creates a session for an MFA account. Email password recovery preserves active MFA, and invitations to existing accounts still require login.

TOTP seeds are encrypted in PostgreSQL with the key at `DATA_DIR/security/mfa.key`. Normal backup/restore includes and validates that key. Update the host checkout used by scheduled backups and updates to 0.2.2 before enabling MFA; older host helpers reject the new security directory. Do not remove or replace it: a missing or mismatched key prevents TOTP verification and backups. Recovery codes and accounts without MFA remain usable; restore the matching key from a trusted backup. Protect full backups as credentials; restoring a backup also restores its MFA settings and recovery-code usage state. Schema 6 upgrades schemas 1–5 transactionally. Back up the stopped archive with the previous release before upgrading; rollback to 0.2.1 requires its matching pre-upgrade backup.

If the authenticator and all recovery codes are lost, a trusted host administrator can use **`python scripts/manage_accounts.py reset-mfa --email person@example.org`** against the stopped archive after verifying the account owner's identity. The command requires typing the account email at an interactive prompt. It removes MFA and recovery codes and revokes sessions/reset links while preserving the password. A pending, unconfirmed setup is discarded without revoking sessions or recording an active-factor reset; an account without any MFA setup is unchanged. The host command `list` reports enabled or pending MFA without exposing secrets. Ordinary password recovery preserves active MFA. There is no web-admin MFA bypass.

Use an interactive terminal after verifying the account owner's identity:

```sh
docker compose stop raypage
docker compose run --rm --no-deps raypage python scripts/manage_accounts.py reset-mfa --email person@example.org
docker compose up -d --wait raypage
```

Do not add `-T`: the confirmation requires an interactive terminal. For a native installation, stop the server and use its private `DATABASE_URL` with `--data-dir /path/to/archive`.

## Restore for an actual cutover

Restore and verify a separate Compose project using the rehearsal procedure above. Stop the old application before allowing users or scanner imports to write to the restored instance. Keep the restored project's environment file, project name, archive volume and PostgreSQL volume together in every subsequent command. Adjust its private port/proxy configuration for the intended access point.

Retain the old archive and database until verification is complete. Returning to them loses any changes made in the restored instance after cutover, so decide before admitting new writes. Configuration, credentials and external incoming folders are not in the archive backup. A return to release 0.1.0 requires its original pre-migration backup and matching old application, not a current PostgreSQL backup.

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

## Workspace roles

Schema 7 adds the `viewer` role and role-bearing invitations. Existing `member` memberships and pending invitations keep editor access. Owners retain membership administration, inbox management, audit access and permanent deletion; readers can view/download documents and use private chats. Workspace permissions are independent of operator status and are checked again before writes and response publication.

Owners change other members’ roles with password confirmation through workspace management. Operators also have **Settings → Roles and permissions**, listing all workspaces and members, including workspaces they have not joined. Role changes record the previous and new role transactionally. Downgrading to reader cancels queued/running uploads. Demoting an owner pauses their inbox bindings and revokes their pending invitations in that workspace; promotion does not restart them.

Schema 1–6 PostgreSQL snapshots and legacy SQLite backups remain restorable into empty targets. New backups preserve reader memberships, invitation roles and role-change events. Rollback requires the previous release and its matching pre-upgrade backup; the host updater creates that backup automatically as part of its normal update procedure.

## Moving documents between workspaces

Schema 10 adds the audit actions `document.moved_out` and `document.moved_in`; no table or column changes. An owner of the source workspace can move documents into another workspace in which the same account may add documents. The move is one transaction: the documents with all versions, search data and a finished capture change workspace, stored quotes and marks of the moved sources are removed from chat answers of the source workspace, and both archive revisions advance so running answers discard themselves. Stored files do not move; they are kept per version, independent of the workspace. Import receipts of an incoming folder stay with the source workspace, so the unchanged source file is not imported again. Documents whose bytes already exist in the target, documents in the recycle bin and documents with a queued or running job or an unfinished capture are skipped and reported.

Schema 1–9 snapshots remain restorable into empty targets. Rollback requires the previous release and its matching pre-upgrade backup; the host updater creates that backup automatically.

## Workspace chat-token budgets

Version 0.2.4 migrates schema 7 to 9. Existing workspaces start unlimited; accounting starts at upgrade without historical estimates. Operators configure monthly shared chat-token limits for any workspace under Settings → Usage & budgets. Workspace members, including owners, can read their current totals and limit but cannot change it. Budget administration exposes workspace names, owner email addresses for identification, and aggregate usage without granting document or chat access. Chat input/output counts toward the start month in Europe/Berlin; embeddings and title suggestions are excluded. Monthly aggregates are independent of chat retention, contain no account IDs and have no automatic expiry. The UI shows at most twelve months.

Provider calls are recorded before transmission and finalized with reported usage. Transient database failures retain exact counters in memory for retries on subsequent status, settings or chat requests. On service restart, unfinished records become incomplete usage in their original month. A limited workspace blocks further requests when that month's usage is incomplete; raising the limit does not fix missing counts. An operator may remove the limit; otherwise a new accounting period starts next month. Chat requests can run in parallel. New requests are blocked once recorded usage reaches the limit; requests already started finish and count toward usage, so their combined cost may exceed the remaining budget. See the [user guide](USER_GUIDE.de.md#workspace-verbrauch-und-chat-budget).

Backups include limits, monthly totals and unfinished calls. Schema 1–8 snapshots remain restorable into empty targets; startup reconciles restored unfinished calls conservatively. Use the host updater's verified pre-upgrade backup and matching old release for rollback.

Workspace provisioning is operator-only. New invitation accounts skip personal-workspace bootstrap permanently, including after removal from all workspaces. Existing archives and legacy-data bootstrap remain available. Operators can provision archives for an existing account without gaining membership. Budgets can be supplied directly when provisioning either kind of workspace; an omitted or empty budget means unlimited. Workspace creation and budget changes are recorded in administrative events.

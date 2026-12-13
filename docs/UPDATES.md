# Updates with a mandatory backup

Operators open **Settings → Updates** through their account menu. When a newer stable release has finished publication, the Settings menu entry shows **Update available**; the Updates page provides release notes and the host command. The web app cannot replace containers. It checks public GitHub release metadata when an operator signs in, caching successful checks for six hours and errors for fifteen minutes. Offline/network failures are displayed as unknown, never as “up to date”. Set `RAYPAGE_UPDATE_CHECKS=false` in the deployment environment to disable these checks. Requests contain no account, document, host name or installed-version data; GitHub sees the requesting server's IP address.

## Update with one command

Register the running installation once. This reads how the Raypage container was started (Compose files, env file and project name) and writes `.raypage/deployment.json` in the installation directory; it changes nothing in Docker:

```sh
./raypage adopt
./raypage doctor
```

From then on, install the newest ready release with:

```sh
./raypage update
```

The command shows the installed and the new version, asks for confirmation, checks that the backup directory can be used by the image user and by your account, and then runs the procedure described below with the registered files. Use `--version 0.2.1` for a specific release and `--yes` to skip the prompt. Update backups are stored in `.work/update-backups` inside the installation directory. On Linux the command usually needs `sudo`, because backups are written by the image user and verified by the host account. `./raypage` can be started from any directory; it manages the installation it is located in.

## Updating an active Cloudflare Tunnel from 0.2.13

The original 0.2.13 and first 0.2.14 host runners reject the second application network before downloading an update. This also blocks scheduled backups and disabling the tunnel. If you see `This runner requires exactly one Docker network for the application` with Raypage's Cloudflare Tunnel, leave the tunnel connected. Replace only the affected host script from the installation directory. The checks below stop if the local file was customized or the download differs from the corrected version.

Run the block as the installation owner with write access to `scripts/`. If that directory is root-owned and unwritable, start `sudo -s` in the installation directory first and leave it with `exit` afterwards. On systems without `sha256sum`, use `shasum -a 256 -c -` in place of each `sha256sum -c -`.

```sh
(
  set -eu
  file=scripts/scheduled_backup.py
  echo "8112cca2fa1baffd22cc607bd435b66670ede9694484e341c636afed715c4c4d  $file" | sha256sum -c -
  tmp=$(mktemp scripts/.backup-runner.XXXXXX)
  trap 'rm -f "$tmp"' EXIT
  curl -fsSL https://raw.githubusercontent.com/raydraft/raypage/v0.2.14/scripts/scheduled_backup.py -o "$tmp"
  echo "b4987373d1041ef1884afea32395323ea2108f9fb9a195aeb1f59d698609f54b  $tmp" | sha256sum -c -
  chmod 644 "$tmp"
  mv "$tmp" "$file"
)
```

On 0.2.13, wait until the corrected release has finished publishing its image and metadata. After both checks pass and the file is replaced, run `sudo ./raypage update --version 0.2.14`. Running a plain update before publication can restore the old host script. The mandatory verified backup still runs. Check `sudo ./raypage doctor` and `sudo ./raypage tunnel status` afterwards. Check the last scheduled backup time and run a [backup](SCHEDULED_BACKUPS.md) if one was missed.

If you already installed the first 0.2.14 image, the script replacement restores backup support. The updater skips same-version images and synchronizes host scripts from the running image. Wait for a newer version before running update again, otherwise the old script will return. Doctor can report this host file difference until then.

## Host files

The release image carries the host-side files of its version: the `raypage` command, the scripts it runs on the host, the Compose files and the configuration examples. After the new version is running and verified, `./raypage update` copies them into the installation, so the host command always matches the installed release. Running `./raypage update` again when no newer release exists repeats only this step, and `./raypage doctor` reports host files that are older than the installed release.

- The `raypage` command and `scripts/` are always replaced.
- Compose files and configuration examples are created when missing and replaced while you have not changed them and the installation does not run with them.
- `compose.yaml`, every Compose file the installation is registered with, and files you changed are never overwritten. When a release changes such a file, the update says so once and keeps the released version in `.raypage/release/` for comparison, for example `diff compose.yaml .raypage/release/compose.yaml`. To adopt it, apply the differences you want and recreate the containers with your usual Compose command.
- `.env`, `.token` and `.inboxes.json` are never touched.

An installation whose host files predate 0.2.10 needs them once, because its updater does not know this step yet. After updating the image to 0.2.10 or later, copy the scripts out of the running container and run the update again:

```sh
docker cp "$(docker compose ps -q raypage)":/app/host/scripts/. scripts/
./raypage update
```

Use the Compose options (`-p`, `-f`, `--env-file`) your installation was started with. From then on no manual step is needed.

## Install a selected version

The following describes the underlying updater, which `./raypage update` calls. It remains available directly.

Operators can choose **Jetzt prüfen / Check now** to bypass the cached result. Manual checks share a sixty-second server cooldown across sessions; the dialog shows progress, the result, check time and remaining cooldown. Disabled checks stay disabled, including manual requests.

If an upgraded instance has no active operator, signed-in users see **Betreiber fehlt / No operator** with setup guidance. The host update command also checks this condition, prints commands using the selected Compose/env files and records it as `operator_setup_required`. It never chooses an account or grants privileges automatically. After assigning the role, sign in again.

This procedure supports the local Docker Compose deployment with one `raypage` service. Keep the project's Compose files, host scripts and private env file. Run from that installation directory with Python 3.11+ and access to Docker. The Compose service must include `image: ${RAYPAGE_IMAGE:-}` as in the supplied configuration. Existing source installations need this configuration and the host scripts once before using this update path; a normal source build remains available when `RAYPAGE_IMAGE` is unset.

For example, when version **0.2.1 has actually been published**:

```sh
python3 scripts/update.py --version 0.2.1
```

For a different env file, backup location or Compose overrides, use the same files as the running installation:

```sh
python3 scripts/update.py --version 0.2.1 \
  --env-file .env \
  --compose-file compose.yaml --compose-file compose.inbox.yaml \
  --backup-dir /var/backups/raypage-updates
```

The host and image user must be able to access the backup directory. On Linux, prepare this specific directory as described for [scheduled backups](SCHEDULED_BACKUPS.md#first-run-and-status); Docker Desktop normally uses `.work/update-backups`. Use a filesystem supporting POSIX permissions and hardlinks. A ready public release is required: `latest`, prereleases, arbitrary images, downgrades and versions below the supported upgrade path are refused. Selecting the already installed version performs no update and creates no backup.

Run `./raypage doctor` with the same account you use for updates. It checks for existing maintenance helpers and unresolved update records even if the app has stopped. If Compose settings differ, compare the reported setting locally and apply the intended configuration before updating. Missing `APP_LOCAL_ORIGIN` and `APP_LOCAL_NETWORK` in older containers are accepted when the corresponding Compose values are empty.

The updater follows these steps.

1. Checks the deployment, release metadata and existing settings. It downloads the selected image by immutable digest and verifies its version, source and revision before stopping anything.
2. Reserves the same maintenance slot as scheduled backups. A concurrent backup or update is refused. It retains the previous image under a local `raypage-before-update:…` tag.
3. Stops the app and creates a database-and-file snapshot with the **old image**. It verifies checksums and table row counts while the old app stays stopped. There is no write window between backup and installation.
4. Prints the full ZIP path and writes a private recovery record alongside it. **There is no option to skip this backup.** Failed backups abort the update and attempt to restart the old container.
5. Appends the selected immutable `RAYPAGE_IMAGE` to the chosen env file, preserving other configuration, then recreates only the app. It verifies health, actual application version and database schema. PostgreSQL is not upgraded by this command.

Expect an outage during snapshot, verification and restart. Do not edit configuration or run other deployment commands during the update. Configuration changes beyond the image must be applied and verified separately. The selected env file controls subsequent `docker compose up -d --no-build` runs; do not override `RAYPAGE_IMAGE` in the shell or combine a released digest with `--build`. Compose uses the final assignment in the env file; previous assignments are preserved so quoted multiline values elsewhere are never accidentally rewritten.

If the installation uses a custom Compose project name, set `COMPOSE_PROJECT_NAME` in its env file to the existing project name. Startup and migrations have a default fifteen-minute limit; use `--start-timeout SECONDS` for larger installations. Backup creation has a separate `--timeout` (default one hour). A release awaiting ready metadata is retried after fifteen minutes.

## Find the backup and recover

Each update creates a uniquely named `before-update-<old>-to-<new>-<time>-<id>.zip` and a JSON recovery record in the selected directory. The record includes the old image, target image, backup checksum, phase and exact backup path. They are separate from scheduled-backup retention and **never automatically deleted**. Review and remove obsolete update backups manually after the new version has been verified. Copy important backups to a separate protected location. ZIPs contain credentials and documents and are not encrypted; provider secrets, private configuration and external scanner folders remain outside the archive backup.

If the new image cannot be verified after it may have started, the updater attempts to stop it and reports `recovery_required`. It does **not** automatically reopen the old image against a potentially migrated database. Check the printed JSON record and use its exact backup and old image tag:

1. Keep the failed deployment stopped and retain its database/archive, especially if users could already have written new data.
2. Follow the [restore rehearsal procedure](OPERATIONS.md#restore-rehearsal-into-a-new-volume) with a new Compose project, empty database/archive and separate loopback port. In that project's private env file, set `RAYPAGE_IMAGE` to the record's `old_image_tag`; pass `--no-build` when starting it. Restore the record's `backup` ZIP using that old image's `scripts/backup.py`.
3. Verify login, workspace access and original documents. The restored archive contains data up to the pre-update snapshot; reconcile later writes before cutover.
4. Use the [actual cutover procedure](OPERATIONS.md#restore-for-an-actual-cutover) to move access to the verified restored deployment. Never restore over the failed archive or delete its volumes merely to retry.

Normal cancellation and timeouts trigger cleanup/recovery attempts. Power loss, SIGKILL or an unavailable Docker daemon can require manual recovery from the recorded phase. An unfinished update record blocks maintenance. After verifying recovery, move the unresolved JSON file into a protected recovery folder outside the update directory and keep it with the original backup. A stale maintenance helper deliberately blocks another attempt. Inspect it before removing it, as described in [scheduled backup recovery](SCHEDULED_BACKUPS.md#failure-recovery-and-restore-rehearsal).

A `complete` result with `cleanup_warning` means the new version and schema were verified, but a later host cleanup or status write failed. Keep the printed backup path and resolve that warning; it alone is not a reason to restore the previous version.

## Publishing releases

The [publication workflow](../.github/workflows/publish.yml) runs only when a stable GitHub release is explicitly published. It reruns CI on the release revision, validates the tag against the source version, builds AMD64/ARM64 images, rehearses the upgrade with the immutable image digest on Linux AMD64 and publishes `ghcr.io/raydraft/raypage:vX.Y.Z`. It checks anonymous registry access before uploading `raypage-release.json` as the **last** release artifact. The app and updater ignore releases without that ready metadata. Existing metadata is never overwritten. No release or image is published merely by merging a PR.

For the first publication, the repository owner must make the GHCR package public; a private package fails the anonymous-access check without advertising an unusable update. The workflow uses GitHub's short-lived token and pinned actions. Before publishing, complete the [release checks](RELEASING.md#prepare-a-candidate), update all version fields and tag the exact tested source. The release manifest records the minimum supported starting version and target schema; review both when changing migration compatibility. Publishing to GHCR and the first real release remain separate operator actions, not a local test result.

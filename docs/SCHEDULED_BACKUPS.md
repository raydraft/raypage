# Scheduled backups

`scripts/scheduled_backup.py` is a host tool for the single-container Docker Compose deployment. It needs Python 3.11 or later and access to the **local** Docker daemon. Native servers, remote Docker contexts and application replicas are not supported by this runner. The app does not receive the Docker socket or backup credentials. Account operator rights do not grant host backup control.

## Set up with one command

For a registered installation (`./raypage adopt`), this creates the destination for the image user, checks that a backup can be written there and read back, and installs a daily schedule with the installation's actual paths and container name:

```sh
sudo ./raypage backup enable
sudo ./raypage backup run
sudo ./raypage backup status
```

On Linux with systemd this installs `raypage-backup.service` and `.timer`; the destination is private to the image user, so these commands need root. On macOS, run them without `sudo`; it installs a launchd agent for your account. Elsewhere it prints a matching cron line. Options: `--destination DIR` (default `.work/scheduled-backups` in the installation directory; prefer a separate disk), `--keep 7` and `--time 03:00`. `./raypage backup disable` stops future runs and keeps existing backups. The remaining sections describe the runner and the manual setup.

## First run and status

Find the application container with `docker compose ps`. Use its stable name, not a container ID, in the schedule. Create a dedicated destination outside the archive. On Linux, the image user (normally UID 10001) must be able to write there; the host scheduler must be able to read and remove its files. The systemd example runs as root. For that example, prepare only the specific destination:

```sh
sudo install -d -o 10001 -g 10001 -m 0700 /var/backups/raypage
sudo python3 scripts/scheduled_backup.py run --container raypage-raypage-1 --destination /var/backups/raypage --keep 7
sudo python3 scripts/scheduled_backup.py status --destination /var/backups/raypage
```

On Docker Desktop, use a private host directory such as `.work/scheduled-backups` and run as the Docker Desktop user. Keep the destination and `status.json` together. The destination filesystem must support POSIX locks, atomic rename and hardlinks; exFAT is not supported. The destination is bound to the container name, archive volume and database configuration; changed credentials or a moved deployment require an explicit review and a new destination. Old destinations are retained for manual review.

Each run reserves a helper container, stops the app, creates a PostgreSQL/file snapshot using the **running container's exact image**, then restarts that same app container and checks its Docker health. It preserves runtime mounts, database URL, data directory, user, network and extra hosts; it does not rebuild or reread a changed `.env`. With the optional Cloudflare Tunnel, the helper joins only the project’s default network. The private tunnel network stays isolated. For additional networks, the runner looks for a unique shared network matching the database host through live Compose service aliases or addresses. If the choice is ambiguous, the runner stops before taking Raypage offline. Use `./raypage doctor` to check the selected network.

The runner tests backup access with a temporary directory as the image user before stopping Raypage. Existing timers in registered installations also check for unfinished [update recovery](UPDATES.md#find-the-backup-and-recover). PostgreSQL remains running. The app must initially be healthy. There is a short outage during the snapshot; checksum verification happens after restart.

Every ZIP member and table row count is checked before a backup enters the catalogue. This is an integrity check, **not a restore rehearsal**. `--keep 7` retains the newest seven successful backups created by this runner. Only catalogued regular files with matching hashes are removed, after the new backup is verified and the app is healthy. Manual backups, unknown files, symlinks and modified backups are never automatically removed. If a changed catalogued file blocks retention, pause the timer, inspect and move that file to a separate protected quarantine location, then run a manual backup. Retention removes its now-missing catalogue entry; do not edit hashes to force deletion. Each run writes its ZIP and temporary table dumps inside a private, recorded staging directory. After its helper has been removed, the runner removes that directory on both success and failure. After a hard interruption, the next successful helper reservation removes the recorded stale directory before stopping the app. A failed cleanup stays visible as an error. An interruption between publishing a ZIP and recording it may leave an uncatalogued ZIP for manual inspection.

`status` prints the last attempt, last success, phase, error, source image and retained backup list. Its exit code is nonzero if the latest run failed, is incomplete, has never succeeded, the newest catalogued ZIP is missing, or the last success is more than the configured interval plus one hour old. Use that exit code in host monitoring. Output does not contain database credentials or document contents. There is no backup page or automatic notification in the web UI in this version. Docker errors are deliberately summarized; inspect detailed diagnostics locally.

## Linux schedule

Adapt the paths, Python executable, container name and retention in [raypage-backup.service](../deploy/raypage-backup.service). Install it together with [raypage-backup.timer](../deploy/raypage-backup.timer):

```sh
sudo cp deploy/raypage-backup.service deploy/raypage-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now raypage-backup.timer
sudo systemctl list-timers raypage-backup.timer
sudo journalctl -u raypage-backup.service
```

The example runs daily at 03:00 in the host time zone. Set the calendar time to the agreed maintenance window. `Persistent=true` catches up a missed activation after boot, potentially outside that window; remove it if that is undesirable. A catch-up attempt can fail while Docker is still starting the app; retry manually once the app is healthy. See the [systemd timer reference](https://freedesktop.org/software/systemd/man/latest/systemd.timer.html). The helper snapshot has a one-hour default timeout (`--timeout`); verification after restart has no service time limit. The ten-minute stop grace lets cleanup and restart finish after cancellation.

For a frequent external trigger, `--if-due --interval-hours 24` enforces a minimum interval since the last successful backup. This is an elapsed interval, not a fixed daily window. A recent successful snapshot suppresses another snapshot even if retention subsequently failed; the command keeps reporting that error. A failed overdue snapshot is retried at the next trigger. With the provided daily templates, failures are reported immediately and retried at the next daily run or an explicit manual run.

Disable future runs with `sudo systemctl disable --now raypage-backup.timer`. Let an already running backup finish. Do not deploy, migrate, reset credentials or manually stop/start the same archive while a scheduled backup is running.

## macOS schedule

Copy [org.raypage.backup.plist](../deploy/org.raypage.backup.plist), replacing **all** example paths and the container name. Point it to Python 3.11+ and ensure its PATH finds Docker. Create the log parent directory. Install the adapted file in `~/Library/LaunchAgents/`, then load it with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.raypage.backup.plist`. Inspect with `launchctl print gui/$(id -u)/org.raypage.backup`; unload with `launchctl bootout gui/$(id -u)/org.raypage.backup` when idle.

The agent runs daily at 03:00 in the host time zone. The user must be logged in and Docker Desktop available; a sleeping or powered-off laptop cannot provide a reliable server backup schedule. See Apple's [launchd job documentation](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html). These example files do not activate a schedule merely by being included in the repository.

## Failure recovery and restore rehearsal

Ordinary errors, helper timeouts, SIGINT, SIGTERM and SIGHUP trigger helper cleanup and an app restart attempt. SIGINT/SIGTERM/SIGHUP are temporarily ignored during cleanup and restart so cancellation cannot interrupt recovery. Failed snapshots never prune previous backups. If Docker is unavailable, helper cleanup fails, the host loses power, or the runner is killed with SIGKILL, automatic recovery cannot be guaranteed. `status.json` records the helper name, application container ID and phase. A stale helper name deliberately blocks new backups: inspect and remove that helper only after confirming no backup is still running, then start the recorded app container and check its health before retrying. Do not remove archive/database volumes.

Use the [restore rehearsal procedure](OPERATIONS.md#restore-rehearsal-into-a-new-volume) with a selected catalogued ZIP and its matching source/image. Restore into an empty database and archive in a separate Compose project. Verify login, document downloads, workspace access and counts. Keep a dated record of the backup selected and the outcome. A green checksum check alone does not establish recoverability.

Backups contain credentials and real documents and are not encrypted. Local retention does not protect against host or disk loss. Copy successful ZIPs to a separate protected location, applying its own encryption/access and retention policy. The runner does not upload backups, delete remote copies or include `.env`, provider secrets or external scanner folders; retain the necessary deployment configuration separately as described in [operations](OPERATIONS.md#offline-backup).

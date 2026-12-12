# Read-only incoming folder

A workspace owner can assign one incoming folder under **Workspaces verwalten → Eingangsordner**. Raypage copies new PDFs, JPEGs and PNGs into its own archive and runs the existing background upload/OCR workflow. Open a completed job to review separator pages, blank pages and capture fields. No folder is enabled by default.

## Files stay where they are

Raypage never renames, moves, overwrites or deletes source files. Docker mounts the incoming folder read-only. You may manually clear successfully imported files from the folder later; their archive copies remain available. Deleting a document in Raypage removes only Raypage's own copy, subject to the normal recycle-bin workflow.

Import receipts use a content hash scoped to the workspace. The same bytes are not imported twice, even after renaming a file, restarting Raypage, disconnecting/reconnecting the folder, or deleting its archive copy. Existing manually uploaded bytes are also recognized. Different contents create a new document; there is no automatic version matching. Importing the same bytes again intentionally is possible through manual upload.

A file must have unchanged size and timestamps across two checks at least 30 seconds apart. Raypage also checks it before and after reading. This is a practical stability check, not a way to know whether a scanner has finished a long pause. Where possible, configure the producer to write to a temporary filename and rename it to its final extension when complete. Hidden files, symbolic links and subdirectories are ignored. Existing files in the selected folder are eligible too. The usual 25 MiB and 100-page limits apply.

## Several folders with the host command

`./raypage inbox` manages incoming folders of a registered Docker Compose installation without editing Compose files:

```sh
sudo ./raypage inbox add accounting --owner owner@example.org --label "Buchhaltung"
```

Run `sudo ./raypage inbox add` without options to be asked for the folder name, the owner account, the label and the kind of share; options answer these questions in advance.

The first call creates a parent folder (`inboxes/` in the installation, or `--root DIR`), mounts it read-only through `compose.inboxes.yaml` and restarts Raypage once. Each incoming folder is a subfolder of that parent, listed in the parent's `.inboxes.json`; further folders are available within a minute without a restart. `--owner` names the Raypage account that may assign the folder to a workspace it owns, exactly as `owner_email` below.

On a Linux host with Samba installed, the command also creates a network share named after the folder with its own login (`scan-NAME`, or `--user`) and asks for its password with hidden input. Only that login can write to the folder and only the Raypage container can read it, so a scanner or person using one login cannot see the scans of another folder. The share is added to `/etc/samba/smb.conf` as a marked block after Samba has validated the new file; the first original is kept as `smb.conf.before-raypage`. The command prints the share address and login to enter on the scanner. Open the Samba port only on a trusted network.

```sh
./raypage inbox list
sudo ./raypage inbox password accounting   # new password for the network login
sudo ./raypage inbox remove accounting     # stops imports and network access
```

Removing a folder keeps its files, the local account and the documents already imported. Pass `--share none` to register a folder without a network share, for example on macOS or when you share it by other means; the container (UID 10001) must then be able to read files placed there. Folders set up by hand as described below keep working and stay assigned; they appear in `inbox list` and are changed by hand. One workspace still has at most one incoming folder.

## Docker setup

1. Create a dedicated incoming directory outside the Raypage archive. The container runs as UID 10001 and needs read access to files and search/list access to the directory.
2. Copy `.inboxes.example.json` to `.inboxes.json`. Set `owner_email` to an existing Raypage account permitted to assign this folder. Raypage normalizes account emails to lowercase; this is an operator grant, not an email verification feature. Keep `path` as `/inbox` for the supplied Docker overlay and choose a recognizable `label`.
3. Set `INBOX_HOST_PATH` in your private `.env` to the absolute existing host directory. The private config file and `.env` are excluded from Git, image builds and source releases.
4. Start with the optional overlay:

   ```sh
   docker compose -f compose.yaml -f compose.inbox.yaml up --build -d
   ```

5. In Raypage, select the target workspace, open **Workspaces verwalten**, select the approved folder and choose **Ordner zuordnen und aktivieren**.

Use both Compose files for later recreations and updates. The base Compose file alone intentionally does not mount host folders. The overlay refuses missing paths rather than creating empty directories. It never mounts the whole host filesystem. On Docker Desktop, allow access to the chosen host directory if required by Docker's file sharing settings.

The operator config is an object keyed by a stable source ID. Each entry has `label`, an absolute `path` as visible inside the container, and `owner_email`. Only that account may select it, and only for a workspace it owns. A source may be assigned to only one workspace at a time. Other users cannot browse approved folder names or server paths. Changing a path or the owner grant suspends the old assignment until explicitly assigned again. A newly authorized account can replace an invalid old assignment; previously imported documents stay in their original workspace. Changes to bind-mounted files may require a container recreation, depending on how the editor replaces the file.

To provide multiple folders, add distinct IDs and paths to the private config and explicit read-only mounts to your private Compose override. Native execution uses `INBOX_CONFIG_FILE=/absolute/path/to/inboxes.json`; its configured paths refer to the local filesystem. Native execution only reads the sources; use a read-only filesystem mount when filesystem metadata must also remain unchanged. Ordinary filesystem reads can update access timestamps on a writable native mount. Do not select the archive directory itself or overlapping source directories.

## Progress and failures

Checks run approximately every 30 seconds between upload jobs. Long OCR jobs delay the next check. At most ten queued/running inbox jobs per account reserve capacity for manual uploads within the shared 30-job limit. A full inbox queue defers additional files without dropping them and is shown as a waiting status. An archive-side cache retains file signatures and content hashes across restarts. Already receipted files with unchanged signatures need no content read. Changed or unknown files still pass stability and byte checks. Cache keys contain a filename hash rather than its plaintext. The per-check read budget bounds content reading; directory metadata must still be enumerated, so use a dedicated incoming folder. There is no 10,000-entry cutoff. File copying and the durable job/receipt transaction finish before processing starts; a restart does not enqueue a second copy.

The workspace owner who assigns the folder receives its jobs in the **Eingang und Aufträge** panel. Other workspace members see the resulting shared documents. The incoming panel shows the last folder check and errors, including the reason for rejected files. Its header badge counts documents ready for review. Job cards distinguish manual uploads and folder imports. Folder settings are accessible directly from this panel and show recent imports. **Übernahme pausieren** stops new imports; **Zuordnung aufheben** disconnects the folder. Already queued jobs continue, and archive documents and receipts remain.

A missing or unreadable folder reports an error and never removes archive documents. Invalid individual files do not block valid files. A failed OCR/import job is not retried on every poll; use **Erneut versuchen** on an unsaved failed import, correct the source contents, or upload the file manually. An explicit retry releases only that failed receipt; it does not retry already saved or deliberately deleted documents. The same file must still be present in the assigned folder and automatic import must be enabled. Check failures and job failures are distinct: a successful folder check does not mean every processing job succeeded.

An incoming-folder receipt is not a permanent synchronization link. Deleting or changing source files does not modify existing archive documents. SharePoint, recursive indexing, source permission synchronization and writing back are not part of this feature.

## Archive storage

With Compose, the named `archive` volume is mounted at `/app/data`. Document PDFs and retained image originals live in `/app/data/uploads`; PostgreSQL stores metadata, OCR text, vectors, jobs and import receipts in the separate database volume. Temporary job copies live in `/app/data/jobs` until processing finishes. For native execution the default is `data/` in the project, overridable through `DATA_DIR`.

Back up Raypage's volume using the existing backup procedure. Source folders are external and are not included in that backup. On Docker Desktop, the volume resides in Docker's Linux VM, not in the project directory.

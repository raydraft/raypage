# Raypage

**Out of mind, within reach.**

Scan your paperwork, ask questions when you need it, and check the answer against the original page.

Raypage is a document archive you host yourself with local OCR, shared workspaces, document versions, and a chat that links its answers to highlighted sources. Version **0.2.11** is prepared for personal archives and small, trusted teams, with optional workspace chat-token budgets, workspace roles, operator settings, optional two-factor authentication, account administration, workspace audit logs, verified backups and explicit release updates. The interface supports German and English, with German as the default. Changing the interface language does not translate documents or chat answers. The current model prompts and printed separator sheet remain in German.

The [capacity report](docs/CAPACITY.md) describes the measured workload and deployment limits. See the [release criteria](docs/RELEASING.md#release-milestones) and [verification record](docs/RELEASE_CHECKLIST.md); a version in the source tree is not itself a published release.

![Raypage: a question beside its highlighted source document](docs/images/raypage.png)

*Illustrative screenshot with fictional documents and a simulated answer. No private documents are included.*

## What you can do

- Import new files automatically from a [read-only incoming folder](docs/INBOX.md) assigned to a workspace.
- Upload PDFs, JPGs, and PNGs; follow upload and OCR progress in background jobs.
- Split duplex scan batches with reusable [separator sheets](assets/raypage-trennblatt.pdf), review blank pages, and capture sender, description, and date with optional AI suggestions.
- Ask questions and open cited pages beside the conversation, with the supporting text highlighted.
- Keep document versions, repeat OCR, restore trashed documents, and confirm permanent deletions.
- Change your password, sign out other sessions, and recover access by email or through the [operator recovery procedure](docs/OPERATIONS.md#account-recovery-without-smtp).
- Share an archive through workspace invitations. Documents are shared within a workspace; conversations remain private to each member.
- Store archive data in PostgreSQL, with an explicit migration path for existing SQLite archives. See [database setup](docs/DATABASE.md).

## Quick start

You need Docker with Compose and a chat model plus an embedding model. Use [Hetzner Inference API](https://www.hetzner.com/ai/inference-api/), local Ollama/LM Studio, or another OpenAI-compatible service. Hosted AI requests may incur charges. The steps below use Hetzner; [local setup and provider configuration](docs/PROVIDERS.md) includes a ready-to-copy Ollama example.

1. Download [Raypage](https://github.com/raydraft/raypage) or clone the repository and enter its directory:

   ```sh
   git clone https://github.com/raydraft/raypage.git
   cd raypage
   ```

2. Run the setup assistant and answer its questions (API token, which you can skip and add later with `./raypage token`, and whether Raypage should be reachable from this computer only, your local network or through your HTTPS reverse proxy):

   ```sh
   ./raypage setup
   ```

   It needs Python 3.11 or later on the host. The assistant writes `.token` and `.env` with a generated database password, downloads the published image, starts Raypage with PostgreSQL and prints the address to open. Existing `.token` and `.env` files are kept; only missing values are added. Keep both files private and do not commit them.
3. Open the printed address, create the first account, and upload a document.

To configure everything by hand instead, copy `.token.example` to `.token` and `.env.example` to `.env`, set a generated `POSTGRES_PASSWORD`, and run `docker compose up --build -d`; the container runs as UID 10001 and must be able to read `.token`. Developers can build the checked-out source with `./raypage setup --build`.

The first account is created through the browser; there is no default password. Complete setup before making the instance accessible to anyone else. Later accounts require a workspace invitation. The default configuration binds only to localhost.

Choose **Deutsch** or **English** on the sign-in screen or through the user icon at the top right. The choice is remembered in this browser when local storage is available. Clicking the user icon opens the account menu; signing out requires confirmation.

Routine host tasks such as updates, scheduled backups and operator assignment use the [`./raypage` host command](docs/OPERATIONS.md#host-command).

To stop: `docker compose down`. To start again: `docker compose up -d`. The `archive` volume holds documents and pending uploads; the `postgres` volume holds the database. **Do not use `down -v` unless you intend to delete both.**

Use `.env` to override the bind address, port, model names, or API endpoint. The setup assistant writes the network values for you; to change them later for access from another device on a trusted LAN, set these three values, replacing the example IP with your server's address:

```dotenv
RAYPAGE_BIND_ADDRESS=0.0.0.0
PORT=8002
APP_ORIGIN=http://192.168.1.100:8002
```

Apply changes with `docker compose up -d`, then open `APP_ORIGIN` in your browser. No Compose YAML edit is needed. `0.0.0.0` listens on all IPv4 interfaces; use your server's LAN IP as `RAYPAGE_BIND_ADDRESS` to limit the binding to that interface. `APP_ORIGIN` tells Raypage which browser address to accept; it does not configure DNS, firewall access or HTTPS. See [network access](docs/OPERATIONS.md#network-access) for details.

Available models depend on your provider account; configure an enabled model if the defaults are unavailable. A missing or rejected token does not erase documents, but AI answers require a working API connection.

**Upgrading from 0.1.0:** PostgreSQL is now required. Follow the [explicit SQLite migration](docs/DATABASE.md#migrate-an-existing-sqlite-archive) before starting the new application against an existing archive.

## Where your data goes

PDFs, images, OCR, metadata, accounts, and chats are stored on your Raypage host. OCR runs locally on the CPU. **AI processing uses your configured services:** extracted text is sent to the embedding endpoint; questions, selected excerpts, recent conversation context, and classification text go to the chat endpoint. Both can run locally. Hetzner is the default. See [data flow and privacy](docs/PRIVACY.md).

Workspace access is checked by the server before retrieval and document access. All workspaces still share one database and host: this is isolation enforced by the application, not a separate encrypted database per customer. Source validation checks quoted text and references, but cannot guarantee that an AI interpretation is correct or that all relevant documents were found.

## Documentation

- [German user guide](docs/USER_GUIDE.de.md): upload, scans, capture, chat, versions, workspaces, deletion.
- [Model providers and local setup](docs/PROVIDERS.md), [optional invitation email](docs/MAIL.md).
- [Incoming folders](docs/INBOX.md): scanner setup, workspace assignment and source protection.
- [Operations](docs/OPERATIONS.md): configuration, upgrades, backup, restore, troubleshooting.
- [Architecture and limits](docs/ARCHITECTURE.md).
- [Security policy](SECURITY.md), [contributing](CONTRIBUTING.md), [changelog](CHANGELOG.md).
- [Release procedure](docs/RELEASING.md) and [release verification](docs/RELEASE_CHECKLIST.md).
- [Update notices and installation with automatic backups](docs/UPDATES.md).

## Development

The project pins **Python 3.14.10**, **Node.js 26.14.0 LTS**, **npm 12.2.3** and **uv 0.13.13**. Docker uses Debian 13 (`trixie`). Python 3.15 is currently blocked by [ONNX Runtime 1.32](https://pypi.org/project/onnxruntime/1.32.0/#files), whose wheels support Python up to 3.14.

Native Windows execution is not supported; use Docker or WSL2. On Linux and macOS, install [uv](https://docs.astral.sh/uv/) and Node.js with npm as bootstrap tools. The startup script downloads/caches the pinned project tools, synchronizes Python and builds the frontend without replacing system-wide installations. The bootstrap commands were tested with host Node.js 24.11.0, npm 11.6.1 and uv 0.11.7. Startup may contact package registries; use the built Docker image when the application must start without those downloads:

```sh
./start.sh
```

For native execution, configure `DATABASE_URL` for your PostgreSQL server in `.env`. For backend and browser checks, first provision a disposable `raypage_test` database and export `RAYPAGE_TEST_DATABASE_URL` as described in [database testing](docs/DATABASE.md#development-and-ci). No real inference token is needed:

```sh
uv tool run --from uv==0.13.13 uv sync --frozen
uv tool run --from uv==0.13.13 uv run --frozen pytest -q
uv tool run --from uv==0.13.13 uv run --frozen python scripts/check_release.py
cd frontend
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm ci
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm run build
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm exec playwright -- install chromium
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm run test:e2e
```

On Linux, Playwright may need `npm exec playwright -- install --with-deps chromium`. Browser tests start an isolated server on port 8001 with mock inference that only uses local connections; they never use your live archive. A separate test can be explicitly enabled to use paid Hetzner requests; see [contributing](CONTRIBUTING.md).

## Current limitations

This is not yet a managed service or an enterprise document management system. There is no SSO, tamper-evident audit ledger, approval workflow, mailbox import, automatic document matching, or guarantee of accounting/legal completeness. Account operators can disable accounts and inspect a transactional administration log; see [account administration](docs/OPERATIONS.md#account-administration). Files are limited to **25 MiB / 100 pages** each. One worker handles OCR jobs; vector search runs in memory. Large archives need further performance work.

Do not expose an unconfigured instance directly to the internet. TLS, network access controls, disk encryption, backups, monitoring, and external limits on resources and request rates are operator responsibilities. See [security](SECURITY.md).

## License

Raypage is licensed under **[GNU AGPL version 3](LICENSE)** (`AGPL-3.0-only`). Copyright © 2026 Raypage contributors. It is provided without warranty. Dependencies retain their own licenses; see [dependency notices](THIRD_PARTY_NOTICES.md) and the [OCR model notice](assets/ocr/NOTICE.txt).

The **Source code** link (**Quellcode** in German) on the sign-in page and in the app footer opens the [Raypage repository](https://github.com/raydraft/raypage). Raypage does not generate or serve source archives. When deploying a modified version, publish the corresponding source and update the repository link to that source. Commercial use is possible under the license; open source does not remove its obligations when distributing the software or offering it over a network. PyMuPDF remains part of this release under its AGPL licensing option; see [upstream licensing](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright).

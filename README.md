# Raypage

**Out of mind, within reach.**

Scan your paperwork, ask questions when you need it, and check the answer against the original page.

Raypage is a document archive you host yourself. It reads your scans with local OCR, keeps them in shared workspaces, and answers questions with links to the highlighted passage in the original. It is built for personal archives and small, trusted teams.

![Raypage: a question beside its highlighted source document](docs/images/raypage.png)

*Illustrative screenshot with fictional documents and a simulated answer. No private documents are included.*

## What you can do

- **Ask and verify.** Ask questions about your documents and open the cited page beside the conversation, with the supporting text highlighted.
- **Scan straight into the archive.** A scanner writes into a [read-only incoming folder](docs/INBOX.md) with its own network login; Raypage imports new PDFs, JPGs and PNGs automatically. Manual upload works too.
- **Sort scan batches.** Split duplex batches with reusable [separator sheets](assets/raypage-trennblatt.pdf), review blank pages, and capture sender, description and date with optional AI suggestions.
- **Share selectively.** Invite others into a workspace as reader or editor. Documents are shared within a workspace; conversations stay private to each member. Owners can move documents to another workspace, for example payroll papers out of the family archive.
- **Keep control of documents.** Versions, repeated OCR, a recycle bin, confirmed permanent deletion and a workspace audit log.
- **Run it like an appliance.** One host command for setup, updates with a verified backup, daily backups and account recovery.

The interface is available in German and English. Model prompts and the printed separator sheet are in German.

## Requirements

- Linux or macOS with Docker and the Compose plugin (Windows: inside WSL2)
- Python 3.11 or later on the host, for the `./raypage` command
- A chat model and an embedding model: [Hetzner Inference API](https://www.hetzner.com/ai/inference-api/) (default), local Ollama or LM Studio, or another OpenAI-compatible service. Hosted AI requests may incur charges; see [providers and local setup](docs/PROVIDERS.md).

## Quick start

1. Get Raypage:

   ```sh
   git clone https://github.com/raydraft/raypage.git
   cd raypage
   ```

2. Run the setup assistant:

   ```sh
   ./raypage setup
   ```

   It asks for the API token (optional; add it later with `./raypage token`) and whether Raypage should be reachable from this computer only, from your local network or through your own HTTPS reverse proxy. Then it downloads the published image, starts Raypage with PostgreSQL and prints the address to open.

3. Open that address and create the first account. There is no default password, and the first account becomes the operator, so do this before giving anyone else access. Later accounts join through workspace invitations.

That is all. Upload a document or [connect a scanner folder](docs/INBOX.md) and ask your first question.

The assistant writes `.token` and `.env`; keep both private. To configure by hand, build from source, change the network access later or stop and start the service, see [operations](docs/OPERATIONS.md#configuration).

## Day to day

Run these in the installation directory. On Linux most of them need `sudo`.

| Command | What it does |
| --- | --- |
| `./raypage update` | Installs the newest release after a verified backup and brings the host files along |
| `./raypage inbox add` | Adds an incoming folder with its own network share and login for a scanner |
| `./raypage tunnel setup cloudflare` | Optionally connects a dedicated [Cloudflare Tunnel](docs/OPERATIONS.md#optional-cloudflare-tunnel) to an existing installation |
| `./raypage backup enable` | Sets up a daily verified backup |
| `./raypage doctor` | Checks the installation and says what to fix |
| `./raypage status` | Shows version, health, available update and last backup |
| `./raypage token` | Sets or replaces the AI service token |

All commands, including account recovery and operator assignment, are listed under [host command](docs/OPERATIONS.md#host-command). Releases and their changes are in the [changelog](CHANGELOG.md).

## Where your data goes

PDFs, images, OCR, metadata, accounts, and chats are stored on your Raypage host. OCR runs locally on the CPU. **AI processing uses your configured services:** extracted text is sent to the embedding endpoint; questions, selected excerpts, recent conversation context, and classification text go to the chat endpoint. Both can run locally. Hetzner is the default. See [data flow and privacy](docs/PRIVACY.md).

Workspace access is checked by the server before retrieval and document access. All workspaces still share one database and host: this is isolation enforced by the application, not a separate encrypted database per customer. Source validation checks quoted text and references, but cannot guarantee that an AI interpretation is correct or that all relevant documents were found.

## Documentation

- [German user guide](docs/USER_GUIDE.de.md): upload, scans, capture, chat, versions, workspaces, deletion.
- [Model providers and local setup](docs/PROVIDERS.md), [optional invitation email](docs/MAIL.md).
- [Incoming folders](docs/INBOX.md): scanner setup, workspace assignment and source protection.
- [Operations](docs/OPERATIONS.md): host command, configuration, network access, backup, restore, troubleshooting.
- [Architecture and limits](docs/ARCHITECTURE.md).
- [Security policy](SECURITY.md), [contributing](CONTRIBUTING.md), [changelog](CHANGELOG.md).
- [Release procedure](docs/RELEASING.md), [release verification](docs/RELEASE_CHECKLIST.md) and [capacity report](docs/CAPACITY.md).
- [Update notices and installation with automatic backups](docs/UPDATES.md).

## Development

The project pins **Python 3.14.10**, **Node.js 26.14.0 LTS**, **npm 12.2.3** and **uv 0.13.13**; Docker uses Debian 13 (`trixie`). `./raypage setup --build` builds the checked-out source in Docker, and `./start.sh` runs it natively on Linux and macOS. Tests, the pinned tool commands and the workflow for changes are described in [contributing](CONTRIBUTING.md).

## Current limitations

This is not yet a managed service or an enterprise document management system. There is no SSO, tamper-evident audit ledger, approval workflow, mailbox import, automatic document matching, or guarantee of accounting/legal completeness. Account operators can disable accounts and inspect a transactional administration log; see [account administration](docs/OPERATIONS.md#account-administration). Files are limited to **25 MiB / 100 pages** each. One worker handles OCR jobs; vector search runs in memory. Large archives need further performance work.

Do not expose an unconfigured instance directly to the internet. TLS, network access controls, disk encryption, backups, monitoring, and external limits on resources and request rates are operator responsibilities. See [security](SECURITY.md).

## License

Raypage is licensed under **[GNU AGPL version 3](LICENSE)** (`AGPL-3.0-only`). Copyright © 2026 Raypage contributors. It is provided without warranty. Dependencies retain their own licenses; see [dependency notices](THIRD_PARTY_NOTICES.md) and the [OCR model notice](assets/ocr/NOTICE.txt).

The **Source code** link (**Quellcode** in German) on the sign-in page and in the app footer opens the [Raypage repository](https://github.com/raydraft/raypage). Raypage does not generate or serve source archives. When deploying a modified version, publish the corresponding source and update the repository link to that source. Commercial use is possible under the license; open source does not remove its obligations when distributing the software or offering it over a network. PyMuPDF remains part of this release under its AGPL licensing option; see [upstream licensing](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright).

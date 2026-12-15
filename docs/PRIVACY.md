# Data flow and privacy

Raypage runs on your own server, with local OCR and configurable model inference. Inference stays local only when both configured model services and their selected models run locally.

| Operation | Local storage/processing | Sent to the configured inference provider |
| --- | --- | --- |
| Upload and OCR | Original files, rendered pages, recognized text and positions | Extracted text chunks for embedding/indexing |
| Capture suggestions | Selected pages and editable metadata | Up to 8,000 characters from the first three selected pages for sender, description, date |
| Ask a question | Retrieval limited to the active workspace and stored conversation | Query and retrieval context for embeddings; question, selected excerpts and recent chat context for the answer; question, answer paragraphs and their cited excerpts for the content check |
| OCR refresh | Original rendered locally; old index retained until replacement | Newly recognized text for replacement embeddings |
| Source viewing | Original PDF or rendered page served from Raypage | Nothing; the browser does not call model providers |

The default provider is Hetzner. Changing `AI_BASE_URL` or `AI_EMBEDDING_BASE_URL` changes the recipients. Configuration applies to the whole instance, not individual workspaces. Raypage cannot independently guarantee a provider's retention/training policy or your contractual permissions. Consult the current provider terms before using confidential or regulated data.

Optional SMTP sends the invited email address, workspace name and invitation link to your configured mail service. The link grants access to the named workspace after acceptance and must be treated as a credential. Password recovery sends the account email address and a temporary password-reset link to the same mail service. No documents or chat contents are included. See [mail configuration](MAIL.md).

## Stored data

Raypage stores documents, image originals and PDF copies, OCR text, metadata, vectors, chats, source quotes, users, hashed passwords/session tokens, workspace membership, invitations, hashed password-reset tokens with expiry timestamps, and upload jobs. Database rows are stored in PostgreSQL while original files and pending uploads remain in the archive volume. Standard Compose uses a separate PostgreSQL volume on the same host. The application does not encrypt these at rest. Protect the file host, database server and backups accordingly. See [database setup](DATABASE.md).

A workspace is an authorization boundary enforced by the application. It is not a separate container/database or cryptographic boundary. Members share documents and versions; conversation contents are private to their author within that workspace. A host/database administrator can access all data.

Chat usage is also stored as monthly workspace totals, incomplete-request counts and optional budget settings. Temporary and later-deleted chats contribute to these aggregates. No user or conversation ID, question or answer is stored in accounting records. In-flight records contain a random call ID, workspace, accounting month and start timestamp; they are removed after finalization or restart recovery. Monthly totals have no automatic expiry; the UI displays at most twelve months. All workspace members see exact current totals, limits, budget warnings and blocks. Operators can see workspace names, owner email addresses for identification, and aggregate usage across the instance, including up to twelve months of history, and set limits without receiving document or conversation access. Changes in this shared status can indicate aggregate usage, but do not expose individual requests, their authors or contents. Accounting records and budget settings are included in backups.

The server writes login outcomes to the application container log. Entries include the client IP used for rate limiting, the trusted proxy IP when present, and the outcome or limit type. They omit email addresses, passwords, security codes, session tokens and raw forwarding headers. IP addresses can identify users. Limit access and configure retention in your logging system. Raypage archive backups exclude these container logs.

Account operators can inspect account addresses, all workspace memberships and roles, and administrative events. They can change existing members’ roles without joining those workspaces; document and conversation access still requires the corresponding membership and authorship. Role changes retain the actor, target, workspace, previous role and new role in the administration and workspace logs. Workspace owners see the acting operator’s current email address on these changes and on invitations revoked as a result. Administrative events retain actor/target IDs, action types, workspace IDs and timestamps for account controls, operator privileges, invitations and member removal. The UI resolves current account email addresses. New invitation events retain the recipient address and invitation ID as an immutable snapshot, including automatic revocations caused by account disabling or invitation replacement. Events contain no passwords, tokens or document contents, are included in backups and have no automatic expiry. Workspace owners see only events scoped to their workspace. The log is not protected against modification by a host/database administrator.

Workspace owners can also inspect document creation/version events, capture metadata changes, trash, restore and permanent deletion. These events retain document/version IDs, version numbers, actors, timestamps, origin and changed field names, without historical metadata values or document text. Current document titles are resolved for display until permanent deletion starts. Document IDs and events remain after deletion, are included in backups and have no automatic expiry. Document activity is excluded from the instance operator log. Views, downloads and individual chat requests are not audit events; chat usage contributes to the separate monthly totals. Budget changes appear in both workspace and operator logs, with the actor, workspace, timestamp and changed field name, without historical limit values. See the [workspace audit log](OPERATIONS.md#workspace-audit-log).

## Optional MFA

Successful MFA activation, deactivation, recovery-code replacement and explicit host resets are recorded in the operator administration log with the account, actor and timestamp. These account-wide events do not appear in workspace logs. Setup keys and codes are never included. Earlier changes are not backfilled.

Optional MFA stores an encrypted TOTP seed, the last accepted time counter and hashes of single-use recovery codes. The encryption key is held in the local archive at `security/mfa.key`, separately from PostgreSQL; normal backups include it. A full archive backup therefore contains the material needed to restore MFA and must be kept private. QR codes are generated locally, and seeds/codes are not sent to an external QR or authentication service. Pending enrollment is bound to the current session and expires after ten minutes. Disabling MFA removes that account's seed and recovery-code records; existing backups retain their earlier state.

## Deletion

- Trash excludes a document from new retrieval and ordinary file access; restoration retains all versions.
- Permanent deletion removes document files, indexed text/vectors, and quoted source text/boxes. Existing chat prose, source titles and page references may still mention the document.
- Permanent deletion also neutralizes filenames, titles and notes in associated upload jobs and filenames in import receipts. Content hashes and status records remain to prevent automatic reimport. Other retained documents (including split copies), their notes, saved chat prose and backups may independently retain references to the original.
- Confirmed chat deletion removes that conversation, messages, and citations without deleting documents or reducing the workspace's monthly token totals.
- Backups are not rewritten when something is deleted. Set an appropriate retention period and delete expired backups separately.
- Removing a workspace member revokes access but does not erase their previously contributed documents or stored conversations.

The application includes no external analytics, advertising or fonts. The browser does not send requests directly to the inference provider. Network requests during installation/build download software dependencies. Runtime OCR models come with the application or its installed packages. The source code link opens the public GitHub repository in a new tab; it does not transmit documents or archive data.

When an operator opens the app, the server checks public GitHub release metadata for update notices. These requests contain no account, document, host name or installed-version data; GitHub sees the server's IP address. Checks are cached and can be disabled with `RAYPAGE_UPDATE_CHECKS=false`. See [updates](UPDATES.md).

## Temporary chats

The German **Chat speichern** switch defaults to enabled. When disabled, Raypage does not persist conversation rows, messages or citations for those requests. Their token usage still contributes to monthly workspace accounting. Follow-up context is held in browser memory and submitted with subsequent questions. Reloading or closing the page discards that local context. Requests still use the configured inference provider; disabling conversation storage does not change the provider's data policies. Existing saved conversations are not deleted by the switch.

Bulk conversation deletion requires explicit confirmation and applies only to the current user's stored conversations in the selected workspace. Documents, other members' conversations and other workspaces remain intact. Existing operator backups are separate from live database deletion.

Invitation creation rejects addresses of disabled accounts. Workspace owners who know an address can therefore infer that such an account exists and is disabled from that rejection. Automatic invitation revocations are attributed to server administration in workspace logs; the initiating operator is retained in the instance account event.

## Optional Cloudflare Tunnel

Enabling the connector sends traffic for the published hostname through Cloudflare, which terminates HTTPS and can process documents, credentials, chat content and connection metadata. Direct LAN requests bypass the tunnel. Selecting a LAN address for an invitation includes the private address in the link and in any requested invitation email. Direct HTTP is unencrypted.

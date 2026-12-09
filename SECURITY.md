# Security policy

## Supported scope

The latest 0.2.x version is the supported release series. No independent security audit or commitment to production service levels is claimed. The default Docker port is bound to loopback; configure the first account locally before granting access to the instance.

Raypage stores private documents and therefore relies on the security of its host, Docker daemon, mounted volumes, backups, and operator accounts. Workspace checks isolate normal application access, not a compromised administrator or process.

## Reporting a vulnerability

Do not post exploit details, private documents, credentials, or database dumps in public issues. On the canonical GitHub repository, use **Security → Report a vulnerability** when private reporting is enabled. If it is unavailable, open a minimal issue asking the maintainer to establish a private reporting channel, without including vulnerability details. No security email address is invented or collected by this project.

Provide the affected version, a fictional reproducer, expected/actual access, and impact through the private channel. Rotate any credentials that have already been exposed. The maintainer should enable GitHub private vulnerability reporting before public launch.

## Included controls

- Argon2 password hashes; hashed session, invitation and password-reset tokens; HttpOnly, SameSite=Strict cookies. Secure cookies are configurable for HTTPS.
- Optional TOTP MFA with replay protection, account-level attempt limits and hashed single-use recovery codes. Seeds are encrypted with an archive-local key; full backups include that key and require credential-level protection. MFA changes require the password and second factor. Password resets preserve active MFA; explicit host recovery requires stopped-archive access.
- Workspace checks on the server, private chat ownership, and repeated authorization checks around long operations.
- Host validation against DNS rebinding, origin checks for unsafe methods, request/upload limits, local login/invitation attempt limits, no-store API responses, and sanitized error messages.
- The Docker container runs without root privileges. Its root filesystem cannot be modified, Linux capabilities are dropped, and `no-new-privileges` is enabled. The data volume is writable and temporary storage has a size limit.
- Explicit manifest for Docker build inputs: the build context must never include `.token`, environment secrets, archives, or symlinked private files.

## Remaining operator responsibilities and limitations

- TLS/reverse proxy and network access controls for any shared instance; `APP_ORIGIN` and `COOKIE_SECURE=true` must match that deployment. No reverse proxy is bundled. Do not publish port 8000 directly as a service accessible from the internet.
- Backups and tested restores, storage encryption, host patching, monitoring, and resource/cost limits. Files and extracted text are not encrypted at rest by the application.
- Login limits are maintained in each process and reset on restart. There is no persistent global rate limit or storage or inference quota for individual workspaces.
- A single trusted service processes untrusted PDFs/images using native libraries. It is not a hardened sandbox for file conversion.
- No SSO, verified email identities, audit trail protected against tampering, or separate database encryption for each customer. TOTP MFA is not phishing-resistant.
- LLM output and OCR may be incorrect. Quote validation reduces unsupported citations but does not guarantee semantic accuracy, completeness, or resistance to every attempt to manipulate the model through document instructions.

See [privacy](docs/PRIVACY.md) for provider data flow and [operations](docs/OPERATIONS.md) for backups.

## Reverse proxies and development

Development origins on port 5173 are rejected by default. `RAYPAGE_DEV=true` is only for native local development and is not forwarded by the supplied production Compose file.

Raypage ignores forwarded client addresses unless the direct peer is in `TRUSTED_PROXIES` (explicit comma-separated IP addresses or CIDRs). Configure only the proxy network you control, and make the proxy overwrite or append the real client address to `X-Forwarded-For`. The chain is evaluated from the trusted peer backwards. Without this setting, clients behind one proxy share its IP-based login limit. The supplied launch commands disable Uvicorn proxy-header processing so the application can check the actual peer itself. Keep both IP and account limits enabled.

Password changes require the current password and atomically revoke old sessions and reset links. Email recovery uses random, hashed, single-use tokens with a 30-minute expiry and a generic acknowledgement sent before mail delivery. A local operator can recover an account only through the stopped-archive maintenance command. Password recovery is not MFA or general email verification. Revocation applies to subsequent authentication checks; previously downloaded data and already authorized in-flight work cannot be retracted. See [account recovery](docs/OPERATIONS.md#account-recovery-without-smtp) and [mail limits](docs/MAIL.md#password-recovery).

# Workspace invitations and email

Mail is optional. Without SMTP, an owner creates a link and shares it through a channel of their choice. With SMTP configured, the invitation form additionally offers **Einladung per E-Mail senden**. Sending is an explicit choice; simply creating a link never sends mail.

Configure the private `.env` and recreate the container:

```dotenv
APP_ORIGIN=https://archive.example.org
COOKIE_SECURE=true
SMTP_HOST=smtp.example.org
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_FROM=raypage@example.org
SMTP_USERNAME=raypage@example.org
SMTP_PASSWORD=your-private-smtp-password
```

Use a dedicated SMTP account or app password. Keep `.env` out of Git and backups intended for publication. `APP_ORIGIN` must be the address recipients can actually reach, without a path, query or fragment. Mail links are never generated from an untrusted request Host header. HTTPS deployment also requires a reverse proxy and network configuration; see [operations](OPERATIONS.md).

`SMTP_SECURITY=starttls` requires successful STARTTLS and validates the server certificate. `ssl` uses implicit TLS, normally on port 465. There is no automatic downgrade to plaintext. `none` is only for a trusted development relay and rejects authentication credentials. If SMTP is missing or incomplete, the link workflow remains available.

The SMTP service must permit the configured sender. Set up SPF, DKIM and DMARC through your mail provider for your sending domain. Raypage does not operate a mail server or configure DNS. SMTP acceptance does not prove inbox delivery; check the provider logs and spam folder if a recipient reports no mail.

Invitations expire after seven days, are bound to one email address, and can be used once or revoked by the workspace owner. Only a token hash is stored in the invitation table. The link contains the raw token in its URL fragment. Treat the message and copied link as access credentials. Existing accounts must sign in as the invited address; new accounts set their password when accepting. Invitation delivery is not general account email verification or password recovery.

Owners can request at most ten invitation mails per hour per account within a running application process. SMTP delivery has a 15-second socket timeout and happens during the request. There is no delivery queue or automatic retry in 0.1. On a reported delivery failure, the invitation remains valid and the UI presents its link. A retry by creating a new invitation invalidates the previous link for that address in the workspace.

Tests use an in-memory SMTP double and fictional addresses. No real invitations or test messages are sent during release verification. A real SMTP configuration still needs an operator-controlled delivery check.

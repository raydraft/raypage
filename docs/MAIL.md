# Invitations, password recovery and email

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

Invitations expire after seven days, are bound to one email address, and can be used once or revoked by the workspace owner. Only a token hash is stored in the invitation table. The link contains the raw token in its URL fragment. Treat the message and copied link as access credentials. Existing accounts must sign in as the invited address; new accounts set their password when accepting. Invitation delivery does not verify account email addresses generally. Password recovery uses a separate flow described below.

Owners can request at most ten invitation mails per hour per account within a running application process. SMTP delivery has a 15-second socket timeout and happens during the request. There is no delivery queue or automatic retry in 0.1. On a reported delivery failure, the invitation remains valid and the UI presents its link. A retry by creating a new invitation invalidates the previous link for that address in the workspace.

Unit tests use SMTP doubles and fictional addresses. Release tests additionally send password-reset messages through actual loopback SMTP sockets with STARTTLS and implicit TLS, certificate validation and authentication. No messages leave the host. A real SMTP configuration still needs an operator-controlled delivery check, including the recipient's inbox/spam folder.

## Password recovery

The sign-in page offers **Passwort vergessen? / Forgot password?**. With SMTP configured, it accepts an account email address and always gives the same acknowledgement, including for unknown accounts, exhausted quotas and delivery failures. Without SMTP, it directs the user to the instance operator; see [offline account recovery](OPERATIONS.md#account-recovery-without-smtp).

Recovery uses the configured canonical `APP_ORIGIN` and SMTP transport. The link carries a cryptographically random token in `#reset=…`, is valid for 30 minutes and can be consumed once. Only its hash is stored. Opening the link removes the token from the address bar; reloading the form requires reopening the email link. A newly issued link replaces the previous link for that account. A completed password replacement invalidates every reset link and session for that account. Requesting a link alone does not change the password or sign the user out.

Delivery runs after the generic response, without a durable mail queue or automatic retry. On failure the new token is invalidated and a generic warning is logged without addresses or tokens. Requests are limited to ten per IP and three per address in 15 minutes, plus 100 outbound attempts for existing accounts per instance in 15 minutes. Invalid addresses consume no request quotas; unknown accounts and disabled SMTP consume no outbound quota. An exhausted outbound quota leaves existing links intact and logs an address-free warning. Reset completion allows 20 attempts per IP in five minutes. These limits are held in memory and restart with the single application process; operators still need external rate limits. Quotas may prevent immediate retries, so wait before requesting another link.

Transport tests also verify rejection of untrusted certificates, refused messages, invalidation of failed-delivery tokens, replacement of the password and single use of the delivered reset link. Actual external mailbox delivery still needs a check with the operator's configured service.

The outbound cap can still be exhausted through enough known account addresses. External abuse controls remain necessary for an internet-facing deployment. Configure `TRUSTED_PROXIES` precisely when using a reverse proxy; otherwise clients share the proxy's IP quota. Limits use full client IP addresses, so distributed sources or rotating IPv6 addresses remain a limitation of the in-process limiter.

A newly issued link replaces the old link before SMTP delivery. If that delivery fails, the old link is not restored; an ambiguous SMTP timeout can also leave a delivered message with an invalid link. Wait for the request quota to renew and request a new link. Database connections are released before waiting for SMTP.

Control of the account's mailbox permits password recovery, including for addresses never separately verified by Raypage. Ensure the setup account uses a correct address controlled by its owner before enabling SMTP recovery. Credential verification for password changes and signing out other sessions is limited to ten attempts per session in five minutes; exhausting one stolen session's budget does not lock the owner's other sessions out of these actions.

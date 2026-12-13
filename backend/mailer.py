"""Optional invitation and password-recovery mail, sent only on explicit request."""
from __future__ import annotations

from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr, formatdate, make_msgid
import os
import smtplib
import ssl
import unicodedata
from urllib.parse import quote, urlsplit


class MailError(Exception):
    """Safe error without SMTP response, address, link or credentials."""


@dataclass(frozen=True)
class MailConfig:
    host: str
    port: int
    security: str
    sender: str
    username: str
    password: str = field(repr=False)
    origin: str


def address_valid(value):
    if not value or any(c in value for c in '\r\n,;<>"'):
        return False
    try:
        name, address = parseaddr(value, strict=True)
        return not name and address == value and '@' in address
    except ValueError:
        return False


def _origin():
    origin = os.environ.get("APP_ORIGIN", "").strip().rstrip('/')
    try:
        parsed = urlsplit(origin)
        if (parsed.scheme not in {'https', 'http'} or not parsed.hostname
                or parsed.username or parsed.password or parsed.port == 0
                or parsed.path not in {'', '/'} or parsed.query or parsed.fragment
                or any(c.isspace() for c in origin)):
            return None
    except ValueError:
        return None
    return origin


def load_config():
    host = os.environ.get("SMTP_HOST", "").strip()
    if not host:
        return None
    security = os.environ.get("SMTP_SECURITY", "starttls").strip().lower()
    sender = os.environ.get("SMTP_FROM", "").strip()
    origin = _origin()
    username = os.environ.get("SMTP_USERNAME", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    try:
        port = int(os.environ.get("SMTP_PORT", "") or (465 if security == "ssl" else 587))
    except ValueError:
        raise MailError("SMTP_PORT muss eine gültige Portnummer sein.") from None
    if not 1 <= port <= 65535 or security not in {"starttls", "ssl", "none"}:
        raise MailError("Bitte SMTP_PORT und SMTP_SECURITY prüfen.")
    if not address_valid(sender):
        raise MailError("SMTP_FROM muss eine einzelne gültige Absenderadresse sein.")
    if origin is None:
        raise MailError("Für Einladungsmails muss APP_ORIGIN die erreichbare Adresse von Raypage enthalten.")
    if security == "none" and (username or password):
        raise MailError("SMTP-Anmeldung erfordert TLS. Unverschlüsselter Versand ist nur ohne Anmeldung erlaubt.")
    if bool(username) != bool(password):
        raise MailError("SMTP_USERNAME und SMTP_PASSWORD müssen gemeinsam gesetzt sein.")
    return MailConfig(host, port, security, sender, username, password, origin)


def status():
    try:
        return {"email_available": load_config() is not None}
    except (MailError, ValueError):
        return {"email_available": False}


def invitation_url(token, origin=None):
    origin = origin or _origin()
    if origin is None:
        return None
    return origin + '/#invite=' + quote(token, safe='')


def send_invitation(recipient, workspace_name, token, origin=None):
    try:
        config = load_config()
        if config is None:
            raise MailError("Der Mailversand ist nicht eingerichtet. Bitte den Einladungslink weitergeben.")
        if not address_valid(recipient):
            raise MailError("Die Empfängeradresse ist ungültig.")
        message = EmailMessage()
        message['Subject'] = 'Einladung zu Raypage'
        message['From'] = config.sender
        message['To'] = recipient
        message['Date'] = formatdate(localtime=False)
        message['Message-ID'] = make_msgid(domain=config.sender.rsplit('@', 1)[1])
        workspace_name = ''.join(c for c in workspace_name if unicodedata.category(c)[0] != 'C')
        link = invitation_url(token, origin or config.origin)
        message.set_content(f'Du wurdest zum Workspace „{workspace_name}“ eingeladen.\n\n'
                            f'{link}\n\nDer Link gilt sieben Tage und nur für deine E-Mail-Adresse. '
                            'Er kann einmal verwendet werden.\n\nWenn du keine Einladung erwartet hast, '
                            'kannst du diese Nachricht ignorieren.\n')
        _deliver(config, recipient, message)
    except MailError:
        raise
    except (OSError, smtplib.SMTPException, ValueError):
        raise MailError("Die Einladung konnte nicht per E-Mail versendet werden. Bitte den Link weitergeben oder die SMTP-Einstellungen prüfen.") from None


def _deliver(config, recipient, message):
    context = ssl.create_default_context()
    if config.security == 'ssl':
        server = smtplib.SMTP_SSL(config.host, config.port, timeout=15, context=context)
    else:
        server = smtplib.SMTP(config.host, config.port, timeout=15)
    with server:
        server.ehlo()
        if config.security == 'starttls':
            server.starttls(context=context)
            server.ehlo()
        if config.username:
            server.login(config.username, config.password)
        if server.send_message(message, from_addr=config.sender, to_addrs=[recipient]):
            raise MailError("Der Mailserver hat die Nachricht nicht angenommen.")


def send_password_reset(recipient, token):
    try:
        config = load_config()
        if config is None or not address_valid(recipient):
            raise MailError("Der Mailversand ist nicht eingerichtet.")
        message = EmailMessage()
        message['Subject'] = 'Raypage: Passwort zurücksetzen'
        message['From'] = config.sender
        message['To'] = recipient
        message['Date'] = formatdate(localtime=False)
        message['Message-ID'] = make_msgid(domain=config.sender.rsplit('@', 1)[1])
        link = config.origin + '/#reset=' + quote(token, safe='')
        message.set_content(f'Für dein Raypage-Konto wurde ein neues Passwort angefordert.\n\n{link}\n\n'
                            'Der Link gilt 30 Minuten und kann einmal verwendet werden.\n'
                            'Wenn du dies nicht angefordert hast, ignoriere diese Nachricht. '
                            'Dein Passwort bleibt unverändert.\n')
        _deliver(config, recipient, message)
    except MailError:
        raise
    except (OSError, smtplib.SMTPException, ValueError):
        raise MailError("Die Wiederherstellungsmail konnte nicht versendet werden.") from None

"""Passwörter, Sessions, Rate-Limit und ASGI-Schutz (Origin, Body-Größe, Header)."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import threading
import time
import uuid
from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .config import Settings

# Persistent wire identifier: retain existing sessions across product renames.
COOKIE_NAME = "fundstelle_session"
MAX_UPLOAD_BODY = 26 * 1024 * 1024
MAX_JSON_BODY = 1024 * 1024

_ph = PasswordHasher()
DUMMY_HASH = _ph.hash("dummy-password-for-constant-time")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_token_hash = token_hash


def session_token(request):
    token = request.cookies.get(COOKIE_NAME)
    if not token or "." in token:
        return None
    return _scoped_token(token, request.scope.get("raypage_session"))


def _scoped_token(token, channel):
    # The prefix is hashed into the database key, never sent to the browser.
    return f"{channel}.{token}" if channel else token


def create_session(conn, settings: Settings, user_id: str, request=None) -> str:
    from .access import active_account, AccessRevoked
    if not active_account(conn, user_id):
        raise AccessRevoked()
    channel = request.scope.get("raypage_session") if request is not None else None
    if settings.local_origin and channel not in {"lan", "https"}:
        raise RuntimeError("Missing session channel")
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    conn.execute(
        "INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
        (_token_hash(_scoped_token(token, channel)), user_id, now.isoformat(),
         (now + timedelta(hours=settings.session_hours)).isoformat()),
    )
    return token


def lookup_session(conn, token: str | None):
    """Gibt die User-Zeile (id,email) zur gültigen Session zurück oder None."""
    if not token or len(token) > 200:
        return None
    return conn.execute(
        "SELECT u.id, u.email FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>? AND NOT EXISTS "
        "(SELECT 1 FROM account_controls a WHERE a.user_id=u.id AND a.disabled_at IS NOT NULL)",
        (_token_hash(token), now_iso()),
    ).fetchone()


def delete_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def purge_expired(conn) -> None:
    conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now_iso(),))


class LoginLimiter:
    """Einfaches In-Memory-Limit: max. 5 Fehlversuche je Schlüssel in 5 Minuten."""

    def __init__(self, limit: int = 5, window: float = 300.0):
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str) -> list[float]:
        cutoff = time.monotonic() - self.window
        lst = [t for t in self._fails.get(key, []) if t > cutoff]
        if lst:
            self._fails[key] = lst
        else:
            self._fails.pop(key, None)
        return lst

    def blocked_key(self, *keys: str) -> str | None:
        with self._lock:
            return next((k for k in keys if len(self._prune(k)) >= self.limit), None)

    def blocked(self, *keys: str) -> bool:
        return self.blocked_key(*keys) is not None

    def fail(self, *keys: str) -> None:
        with self._lock:
            if len(self._fails) > 10000:
                self._fails.clear()
            for k in keys:
                self._prune(k)
                self._fails.setdefault(k, []).append(time.monotonic())

    def consume(self, key: str) -> bool:
        """Atomically reserve a quota slot for an outbound operation."""
        with self._lock:
            if key not in self._fails and len(self._fails) >= 10000:
                for existing in list(self._fails):
                    self._prune(existing)
                if len(self._fails) >= 10000:
                    return False  # Bound public-endpoint memory without clearing active quotas.
            if len(self._prune(key)) >= self.limit:
                return False
            self._fails.setdefault(key, []).append(time.monotonic())
            return True

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
DEV_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"SAMEORIGIN"),
]


class GuardMiddleware:
    """Pure ASGI: Origin-Prüfung, Body-Limit und Sicherheits-Header."""

    def __init__(self, app, settings: Settings):
        self.app = app
        self.allowed = set(DEV_ORIGINS) if settings.dev_origins else set()
        self.proxies = [ipaddress.ip_network(network) for network in settings.trusted_proxies]
        self.upload_slots = threading.BoundedSemaphore(4)
        self.hosts = set(LOCAL_HOSTS)
        self.local_origin = settings.local_origin
        self.local_network = settings.local_network
        self.public_origin = settings.app_origin
        if self.local_origin:
            public = urlsplit(self.public_origin)
            self.public_hosts = {public.netloc}
            if public.port is None:
                self.public_hosts.add(public.netloc + ":443")
        if settings.app_origin:
            self.allowed.add(settings.app_origin)
            h = urlsplit(settings.app_origin).hostname
            if h:
                self.hosts.add(h.lower())

    def _host_ok(self, raw: bytes | None) -> bool:
        if not raw:
            return False
        try:
            host = urlsplit("//" + raw.decode("latin-1")).hostname
        except ValueError:
            return False
        return host is not None and host.lower() in self.hosts

    def _direct_lan(self, scope, headers):
        # Decide before proxy processing. Forwarded metadata never grants LAN access.
        try:
            direct = ipaddress.ip_address(scope["client"][0])
        except (KeyError, ValueError, TypeError, IndexError):
            return False
        peer = getattr(direct, "ipv4_mapped", None) or direct
        if peer not in self.local_network or any(peer in net or direct in net for net in self.proxies):
            return False
        proxy_headers = {b"forwarded", b"via", b"x-real-ip", b"true-client-ip"}
        return not any(k.startswith((b"x-forwarded-", b"cf-")) or k in proxy_headers for k in headers)

    async def _reply(self, send, status: int, detail: str):
        body = json.dumps({"detail": detail}).encode()
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), *SECURITY_HEADERS]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k: v for k, v in scope["headers"]}
        if self.local_origin:
            if sum(k == b"host" for k, _ in scope["headers"]) != 1 or sum(
                    k == b"origin" for k, _ in scope["headers"]) > 1:
                return await self._reply(send, 400, "Ungültige Header.")
            host = headers[b"host"].decode("latin-1").lower()
            local = f"http://{host}" == self.local_origin
            if local:
                if not self._direct_lan(scope, headers):
                    return await self._reply(send, 403, "Nur direkter Zugriff aus dem Heimnetz erlaubt.")
            elif host not in self.public_hosts:
                health = scope["path"] == "/api/health" and scope["method"] == "GET"
                if not health or host not in {"localhost", "127.0.0.1", "127.0.0.1:8000", "localhost:8000"}:
                    return await self._reply(send, 400, "Ungültiger Host.")
            expected = self.local_origin if local else self.public_origin
            if b"origin" in headers and headers[b"origin"].decode("latin-1") != expected:
                return await self._reply(send, 403, "Anfrage von fremdem Ursprung abgelehnt.")
            scope = dict(scope, raypage_session="lan" if local else "https")
        # Ignore forwarded addresses unless the direct peer is explicitly trusted.
        # Walk from the proxy towards the client, ignoring attacker-supplied left entries.
        try:
            peer = ipaddress.ip_address(scope.get("client", ("", 0))[0])
            if any(peer in network for network in self.proxies):
                scope = dict(scope, raypage_proxy=str(peer))
                forwarded = headers.get(b"x-forwarded-for", b"").decode("ascii")
                chain = [ipaddress.ip_address(value.strip()) for value in forwarded.split(",") if value.strip()]
                if len(chain) > 20:
                    chain = []
                for candidate in reversed(chain):
                    if not any(peer in network for network in self.proxies):
                        break
                    peer = candidate
                scope = dict(scope, client=(str(peer), 0))
        except (ValueError, UnicodeError, TypeError):
            pass
        if not self.local_origin and not self._host_ok(headers.get(b"host")):  # DNS-Rebinding-Schutz
            return await self._reply(send, 400, "Ungültiger Host.")
        is_api = scope["path"].startswith("/api/")
        method = scope["method"]
        path = scope["path"]
        limit = MAX_JSON_BODY
        if method in UNSAFE:
            origin = headers.get(b"origin")
            if origin is not None and not self.local_origin:
                o = origin.decode("latin-1")
                host = headers.get(b"host", b"").decode("latin-1")
                same = host and o == f"{scope.get('scheme', 'http')}://{host}"
                if o not in self.allowed and not same:
                    return await self._reply(send, 403, "Anfrage von fremdem Ursprung abgelehnt.")
            if method == "POST" and path in {"/api/documents", "/api/upload-jobs"}:
                limit = MAX_UPLOAD_BODY
        cl = headers.get(b"content-length")
        if cl and cl.isdigit() and int(cl) > limit:
            return await self._reply(send, 413, "Die Anfrage ist zu groß.")
        upload_slot = method == "POST" and path in {"/api/documents", "/api/upload-jobs"}
        if upload_slot and not self.upload_slots.acquire(blocking=False):
            return await self._reply(send, 429, "Es werden bereits vier Dateien übertragen. Bitte versuche es gleich erneut.")

        state = {"received": 0, "exceeded": False, "started": False, "swallow": False}

        async def recv():
            msg = await receive()
            if msg["type"] == "http.request":
                state["received"] += len(msg.get("body", b""))
                if state["received"] > limit:
                    state["exceeded"] = True
                    return {"type": "http.disconnect"}
            return msg

        async def snd(msg):
            if state["swallow"]:
                return
            if msg["type"] == "http.response.start":
                if state["exceeded"]:
                    state["swallow"] = True
                    state["started"] = True
                    return await self._reply(send, 413, "Die Anfrage ist zu groß.")
                state["started"] = True
                msg = dict(msg)
                present = {k.lower() for k, _ in msg.get("headers", [])}
                extra = [h for h in SECURITY_HEADERS if h[0] not in present]
                if is_api and b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-store"))
                msg["headers"] = list(msg.get("headers", [])) + extra
            await send(msg)

        try:
            await self.app(scope, recv, snd)
        except Exception:
            if state["exceeded"] and not state["started"]:
                await self._reply(send, 413, "Die Anfrage ist zu groß.")
            else:
                raise
        finally:
            if upload_slot:
                self.upload_slots.release()

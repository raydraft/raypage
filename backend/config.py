"""Konfiguration aus Umgebungsvariablen (keine Geheimnisse hier)."""
from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str = field(repr=False)
    app_origin: str | None = None
    cookie_secure: bool = False
    session_hours: int = 24 * 7
    dev_origins: bool = False
    trusted_proxies: tuple[str, ...] = ()
    update_checks: bool = True
    local_origin: str | None = None
    local_network: ipaddress.IPv4Network | None = None

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


def _local_access(origin, secure):
    local = os.environ.get("APP_LOCAL_ORIGIN", "").strip().rstrip("/")
    cidr = os.environ.get("APP_LOCAL_NETWORK", "").strip()
    if not local and not cidr:
        return None, None
    if os.environ.get("RAYPAGE_DEV", "").lower() == "true":
        raise ValueError("APP_LOCAL_ORIGIN cannot be combined with RAYPAGE_DEV")
    try:
        public, address = urlsplit(origin or ""), urlsplit(local)
        public_port, local_port = public.port, address.port
        network = ipaddress.IPv4Network(cidr)
        ip = ipaddress.IPv4Address(address.hostname or "")
    except ValueError as exc:
        raise ValueError("Check APP_ORIGIN, APP_LOCAL_ORIGIN and APP_LOCAL_NETWORK") from exc
    if (not secure or not public.hostname or public.hostname == address.hostname
            or origin != f"https://{public.hostname}" + (f":{public_port}" if public_port else "")
            or public_port in (0, 443) or any(c.isspace() or c in "/\\@?#%" for c in public.hostname)):
        raise ValueError("APP_LOCAL_ORIGIN requires a distinct canonical HTTPS APP_ORIGIN and COOKIE_SECURE=true")
    private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if (not any(network.subnet_of(ipaddress.IPv4Network(n)) for n in private)
            or ip not in network or local_port in (0, 80)
            or local != f"http://{ip}" + (f":{local_port}" if local_port else "")):
        raise ValueError("APP_LOCAL_ORIGIN must be an HTTP IP inside a private APP_LOCAL_NETWORK")
    return local, network


def load_settings(data_dir: str | os.PathLike | None = None) -> Settings:
    if data_dir is None:
        data_dir = os.environ.get("DATA_DIR") or (REPO_ROOT / "data")
    origin = (os.environ.get("APP_ORIGIN") or "").strip().rstrip("/") or None
    secure = os.environ.get("COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes", "on"}
    local, network = _local_access(origin, secure)
    proxies = tuple(s.strip() for s in os.environ.get("TRUSTED_PROXIES", "").split(",") if s.strip())
    for proxy in proxies:
        proxy_net = ipaddress.ip_network(proxy)
        if network and proxy_net.version == 4 and network.subnet_of(proxy_net):
            raise ValueError("TRUSTED_PROXIES cannot cover the entire APP_LOCAL_NETWORK")
        if proxy_net.prefixlen == 0:
            raise ValueError("TRUSTED_PROXIES must not trust the entire Internet")
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL is required and must be a PostgreSQL URL")
    return Settings(data_dir=Path(data_dir).resolve(), database_url=database_url, app_origin=origin, cookie_secure=secure,
                    local_origin=local, local_network=network,
                    dev_origins=os.environ.get("RAYPAGE_DEV", "").lower() == "true", trusted_proxies=proxies,
                    update_checks=os.environ.get('RAYPAGE_UPDATE_CHECKS', 'true').lower() in {'true', '1', 'yes'})

"""Konfiguration aus Umgebungsvariablen (keine Geheimnisse hier)."""
from __future__ import annotations

import os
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

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


def load_settings(data_dir: str | os.PathLike | None = None) -> Settings:
    if data_dir is None:
        data_dir = os.environ.get("DATA_DIR") or (REPO_ROOT / "data")
    origin = (os.environ.get("APP_ORIGIN") or "").strip().rstrip("/") or None
    secure = os.environ.get("COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes", "on"}
    import ipaddress
    proxies = tuple(s.strip() for s in os.environ.get("TRUSTED_PROXIES", "").split(",") if s.strip())
    for proxy in proxies:
        if ipaddress.ip_network(proxy).prefixlen == 0:
            raise ValueError("TRUSTED_PROXIES must not trust the entire Internet")
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL is required and must be a PostgreSQL URL")
    return Settings(data_dir=Path(data_dir).resolve(), database_url=database_url, app_origin=origin, cookie_secure=secure,
                    dev_origins=os.environ.get("RAYPAGE_DEV", "").lower() == "true", trusted_proxies=proxies,
                    update_checks=os.environ.get('RAYPAGE_UPDATE_CHECKS', 'true').lower() in {'true', '1', 'yes'})

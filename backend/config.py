"""Konfiguration aus Umgebungsvariablen (keine Geheimnisse hier)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    app_origin: str | None = None
    cookie_secure: bool = False
    session_hours: int = 24 * 7
    dev_origins: bool = False
    trusted_proxies: tuple[str, ...] = ()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "app.db"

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
    return Settings(data_dir=Path(data_dir).resolve(), app_origin=origin, cookie_secure=secure,
                    dev_origins=os.environ.get("RAYPAGE_DEV", "").lower() == "true", trusted_proxies=proxies)

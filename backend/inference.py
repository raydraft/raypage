"""Server-owned configuration and transport for OpenAI-compatible inference APIs."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import REPO_ROOT

HETZNER_URL = "https://inference.hetzner.com/v1"


class InferenceError(Exception):
    """Safe user-facing message; never include provider bodies or credentials."""


def _value(name, legacy=None, default=""):
    value = os.environ.get(name, "").strip()
    return value or (os.environ.get(legacy, "").strip() if legacy else "") or default


def _secret(name, file_name, fallback=None):
    value = os.environ.get(name, "").strip()
    path = os.environ.get(file_name, "").strip()
    if not value and (path or fallback):
        try:
            lines = Path(path or fallback).read_text().splitlines()
            value = next((s.strip() for s in lines if s.strip() and not s.strip().startswith(("#", "http://", "https://"))), "")
        except FileNotFoundError:
            if path:
                raise InferenceError("Die konfigurierte API-Schlüsseldatei fehlt.") from None
        except (OSError, UnicodeError):
            raise InferenceError("Die API-Schlüsseldatei ist nicht lesbar.") from None
    if any(c.isspace() for c in value):
        raise InferenceError("Der API-Schlüssel enthält ungültige Leerzeichen.")
    return value


def _url(value):
    value = value.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise InferenceError("Die konfigurierte KI-Adresse ist ungültig.") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment or any(c.isspace() for c in value)):
        raise InferenceError("Die KI-Adresse muss eine HTTP- oder HTTPS-Basisadresse ohne Zugangsdaten sein.")
    return value


@dataclass(frozen=True)
class Endpoint:
    url: str
    model: str
    key: str = field(repr=False)


@dataclass(frozen=True)
class InferenceConfig:
    provider: str
    chat: Endpoint
    embedding: Endpoint
    json_mode: bool
    reasoning_effort: str
    embedding_revision: str

    @property
    def embedding_space(self):
        # Same dimensions do not imply compatible vectors. Tokens are not identity.
        identity = [self.embedding.url, self.embedding.model,
                    self.embedding_revision]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def load_config():
    provider = _value("AI_PROVIDER", default="hetzner").lower()
    defaults = {
        "hetzner": (HETZNER_URL, "zai-org/GLM-5.3-Flash", "BAAI/bge-m3"),
        "ollama": ("http://localhost:11434/v1", "", ""),
        "lmstudio": ("http://localhost:1234/v1", "", ""),
        "openai": ("", "", ""),
    }
    if provider not in defaults:
        raise InferenceError("AI_PROVIDER muss hetzner, ollama, lmstudio oder openai sein.")
    base, chat_model, embedding_model = defaults[provider]
    legacy = provider == "hetzner"
    url = _url(_value("AI_BASE_URL", "HETZNER_BASE_URL" if legacy else None, base))
    model = _value("AI_CHAT_MODEL", "HETZNER_CHAT_MODEL" if legacy else None, chat_model)
    emb_model = _value("AI_EMBEDDING_MODEL", "HETZNER_EMBEDDING_MODEL" if legacy else None, embedding_model)
    emb_url = _url(_value("AI_EMBEDDING_BASE_URL", default=url))
    # Never silently forward the existing Hetzner secret to a different host/provider.
    legacy_key = os.environ.get("HETZNER_INFERENCE_TOKEN", "").strip() if legacy and url == HETZNER_URL else ""
    key = _secret("AI_API_KEY", "AI_API_KEY_FILE", REPO_ROOT / ".token" if legacy and url == HETZNER_URL and not legacy_key else None)
    key = key or legacy_key
    separate_embedding = bool(_value("AI_EMBEDDING_API_KEY") or _value("AI_EMBEDDING_API_KEY_FILE"))
    emb_key = (_secret("AI_EMBEDDING_API_KEY", "AI_EMBEDDING_API_KEY_FILE")
               if separate_embedding else key if emb_url == url else "")
    return InferenceConfig(provider, Endpoint(url, model, key), Endpoint(emb_url, emb_model, emb_key),
                           _value("AI_JSON_MODE", default="true").lower() not in {"false", "0", "off"},
                           _value("AI_REASONING_EFFORT", default="low" if legacy and url == HETZNER_URL else ""),
                           _value("AI_EMBEDDING_REVISION"))


def get_config_status():
    c = load_config()
    missing = not c.chat.model or not c.embedding.model or (c.chat.url == HETZNER_URL and not c.chat.key) or (c.embedding.url == HETZNER_URL and not c.embedding.key)
    try:
        _check_transport(c.chat)
        _check_transport(c.embedding)
    except InferenceError:
        missing = True
    return {"token_configured": bool(c.chat.key), "configured": not missing, "provider": c.provider if c.chat.url == c.embedding.url else "mixed",
            "chat_model": c.chat.model, "embedding_model": c.embedding.model}


def _check_transport(target):
    address = urlsplit(target.url)
    host = address.hostname or ""
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host in {"localhost", "host.docker.internal"}
    if (target.key and address.scheme == "http" and not loopback
            and _value("AI_ALLOW_INSECURE_HTTP", default="false").lower() != "true"):
        raise InferenceError("API-Schlüssel an entfernte Dienste erfordern HTTPS. Für ein bewusst vertrautes internes Netz kann AI_ALLOW_INSECURE_HTTP=true gesetzt werden.")


def post(endpoint, payload):
    if endpoint not in {"/embeddings", "/chat/completions"}:
        raise InferenceError("Nicht unterstützte KI-Anfrage.")
    config = load_config()
    target = config.embedding if endpoint == "/embeddings" else config.chat
    if not target.model:
        raise InferenceError("Bitte das Chat- und das Embedding-Modell serverseitig konfigurieren.")
    if target.url == HETZNER_URL and not target.key:
        raise InferenceError("Der API-Schlüssel fehlt. Bitte AI_EMBEDDING_API_KEY für den Embedding-Dienst oder AI_API_KEY für den Chatdienst konfigurieren. Bei der Standardkonfiguration wird .token verwendet.")
    _check_transport(target)
    payload = dict(payload, model=target.model)
    if endpoint == "/chat/completions":
        payload.pop("reasoning_effort", None)
        if config.reasoning_effort:
            payload["reasoning_effort"] = config.reasoning_effort
        if not config.json_mode:
            payload.pop("response_format", None)
    headers = {"Authorization": "Bearer " + target.key} if target.key else {}
    from .token_budget import current_meter
    meter = current_meter() if endpoint == '/chat/completions' else None
    ticket = meter.begin() if meter else None
    usage = None
    try:
        response = httpx.post(target.url + endpoint, headers=headers, json=payload,
                              timeout=httpx.Timeout(120, connect=15), follow_redirects=False)
        if 300 <= response.status_code < 400 or response.status_code in (400, 401, 402, 403, 404, 405, 413, 415, 422, 429):
            usage = {'total_tokens': 0}  # The provider explicitly rejected this request.
        if response.status_code in (401, 403):
            raise InferenceError("Der KI-Dienst hat den Zugang abgelehnt. Bitte den API-Schlüssel prüfen.")
        if response.status_code == 429:
            raise InferenceError("Das Nutzungslimit des KI-Dienstes ist erreicht. Bitte später erneut versuchen.")
        response.raise_for_status()
        data = response.json()
        usage = chat_token_usage(data)
        return data
    except InferenceError:
        raise
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol, httpx.LocalProtocolError):
        usage = {'total_tokens': 0}  # No request reached the provider.
        raise InferenceError("Der KI-Dienst ist nicht erreichbar oder hat die Anfrage abgelehnt. Bitte Endpunkt, Modell und JSON-Unterstützung prüfen. Deine Dokumente bleiben gespeichert.") from None
    except (httpx.HTTPError, ValueError):
        raise InferenceError("Der KI-Dienst ist nicht erreichbar oder hat die Anfrage abgelehnt. Bitte Endpunkt, Modell und JSON-Unterstützung prüfen. Deine Dokumente bleiben gespeichert.") from None

    finally:
        if meter and ticket:
            meter.finish(ticket, usage)


def chat_token_usage(response):
    """Optional provider counters only; never estimate tokens from text length."""
    usage = response.get('usage') if isinstance(response, dict) else None
    if not isinstance(usage, dict):
        return None

    def counter(name):
        value = usage.get(name)
        return value if type(value) is int and 0 <= value <= 2**53 - 1 else None

    incoming, outgoing, total = (counter(name) for name in ('prompt_tokens', 'completion_tokens', 'total_tokens'))
    if incoming is not None and outgoing is not None:
        combined = incoming + outgoing
        if combined > 2**53 - 1 or (total is not None and total < combined):
            return None
        if total is None:
            total = combined
    if total is not None and any(value is not None and value > total for value in (incoming, outgoing)):
        return None
    if incoming is None and outgoing is None and total is None:
        return None
    return {'input_tokens': incoming, 'output_tokens': outgoing, 'total_tokens': total}

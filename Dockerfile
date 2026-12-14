# syntax=docker/dockerfile:1
FROM node:26.15.0-trixie-slim AS frontend-build
WORKDIR /build/frontend
RUN npm install --global npm@12.2.3 --no-audit --no-fund
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.14.10-slim-trixie AS python-build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python

FROM python-build AS backend-test
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --python /usr/local/bin/python
WORKDIR /source
COPY . .
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "pytest", "-q"]

FROM python:3.14.10-slim-trixie AS build-check
WORKDIR /source
COPY . .
RUN python scripts/check_release.py --build-context

FROM python:3.14.10-slim-trixie AS runtime
# OpenCV and ONNX Runtime are used by local OCR, including on Apple Silicon.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 raypage \
    && useradd --uid 10001 --gid raypage --no-create-home --home-dir /tmp raypage \
    && mkdir -p /app/data \
    && chown raypage:raypage /app/data
WORKDIR /app
LABEL org.opencontainers.image.title="Raypage" \
    org.opencontainers.image.source="https://github.com/raydraft/raypage" \
    org.opencontainers.image.version="0.2.15" \
    org.opencontainers.image.licenses="AGPL-3.0-only" \
    org.opencontainers.image.description="Out of mind, within reach. A document archive with verifiable sources that runs on your own server."
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/app/data \
    HOME=/tmp
COPY --from=python-build /app/.venv /app/.venv
COPY --from=frontend-build /build/frontend/dist /app/frontend/dist
COPY backend ./backend
COPY scripts ./scripts
COPY assets/raypage-trennblatt.pdf ./assets/raypage-trennblatt.pdf
COPY assets/ocr ./assets/ocr
COPY --from=build-check /source/LICENSE /source/THIRD_PARTY_NOTICES.md ./
COPY LICENSES ./LICENSES
# Host-side files of this release; `./raypage update` copies them into the installation.
COPY raypage compose.yaml compose.inbox.yaml compose.inboxes.yaml compose.cloudflared.yaml compose.external-db.yaml .env.example .env.ollama.example ./host/
COPY scripts/__init__.py scripts/raypage.py scripts/raypage_setup.py scripts/raypage_inbox.py scripts/raypage_tunnel.py scripts/host_files.py \
    scripts/repair.py scripts/update.py scripts/scheduled_backup.py scripts/release_info.py scripts/init_postgres.sql ./host/scripts/
USER raypage
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).close()"]
CMD ["uvicorn", "backend.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

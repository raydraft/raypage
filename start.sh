#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo 'Bitte uv installieren: https://docs.astral.sh/uv/'; exit 1; }
command -v npm >/dev/null || { echo 'Bitte Node.js mit npm installieren.'; exit 1; }
# Bootstrap the project tools without replacing system-wide installations.
uv_cmd=(uv tool run --from uv==0.13.13 uv)
node_cmd=(npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 --)
"${uv_cmd[@]}" sync --frozen --python 3.14.10
(cd frontend && "${node_cmd[@]}" npm ci --no-audit --no-fund)
(cd frontend && "${node_cmd[@]}" npm run build)
runtime=("${uv_cmd[@]}" run --frozen)
if [ -f .env ]; then runtime+=(--env-file .env); fi
printf '\nRaypage öffnen: http://127.0.0.1:%s\nMit Strg+C beenden.\n\n' "${PORT:-8000}"
exec "${runtime[@]}" uvicorn backend.main:create_app --factory --host 127.0.0.1 --port "${PORT:-8000}" --no-proxy-headers

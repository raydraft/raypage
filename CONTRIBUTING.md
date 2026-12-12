# Contributing to Raypage

Please open a focused issue or pull request. English or German is welcome. Describe the problem users encounter, the resulting behavior, and relevant verification. Do not attach real personal documents, tokens, database files, backups, or unredacted logs. Use fictional fixtures.

## Local workflow

All application tests run on PostgreSQL. See [database testing](docs/DATABASE.md#development-and-ci) for a disposable database and the required `RAYPAGE_TEST_DATABASE_URL`. Keep the frozen SQLite import fixtures compatible with old archives; do not extend their schema with new application features.

1. Use Python 3.14.10, uv 0.13.13, Node.js 26.14.0 LTS, npm 12.2.3, and the Linux OpenCV runtime libraries if needed (`libgomp1`). Docker is the supported path on Windows.
2. Run `uv sync --frozen`, then `npm ci` in `frontend/`.
3. Export `DATABASE_URL` for a dedicated development archive, then start the backend with `uv run --frozen uvicorn backend.main:create_app --factory --reload --host 127.0.0.1 --port 8000`; in another terminal run `npm run dev` in `frontend/`.
4. Use only a private `.token` or `HETZNER_INFERENCE_TOKEN` for manual AI testing. Normal automated tests must not use a paid provider.
5. Run `uv run --frozen pytest -q`, `npm run build`, and `npm run test:e2e` (the latter two from `frontend/`). Install the Playwright Chromium browser first. Backend changes need focused tests for meaningful failure cases; visual copy changes usually need a build and browser check.
6. Run `uv run --frozen python scripts/check_release.py`. Add new distributable files explicitly to `release-files.txt`.

## Pinned tools without a system-wide installation

Python 3.15 is currently blocked by [ONNX Runtime 1.32](https://pypi.org/project/onnxruntime/1.32.0/#files), whose wheels support Python up to 3.14.

Native Windows execution is not supported; use Docker or WSL2. On Linux and macOS, install [uv](https://docs.astral.sh/uv/) and Node.js with npm as bootstrap tools. The startup script downloads/caches the pinned project tools, synchronizes Python and builds the frontend without replacing system-wide installations. The bootstrap commands were tested with host Node.js 24.11.0, npm 11.6.1 and uv 0.11.7. Startup may contact package registries; use the built Docker image when the application must start without those downloads:

```sh
./start.sh
```

For native execution, configure `DATABASE_URL` for your PostgreSQL server in `.env`. For backend and browser checks, first provision a disposable `raypage_test` database and export `RAYPAGE_TEST_DATABASE_URL` as described in [database testing](docs/DATABASE.md#development-and-ci). No real inference token is needed:

```sh
uv tool run --from uv==0.13.13 uv sync --frozen
uv tool run --from uv==0.13.13 uv run --frozen pytest -q
uv tool run --from uv==0.13.13 uv run --frozen python scripts/check_release.py
cd frontend
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm ci
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm run build
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm exec playwright -- install chromium
npm exec --yes --package=node@26.14.0 -- npm exec --yes --package=npm@12.2.3 -- npm run test:e2e
```

On Linux, Playwright may need `npm exec playwright -- install --with-deps chromium`. Browser tests start an isolated server on port 8001 with mock inference that only uses local connections; they never use your live archive. A separate test can be explicitly enabled to use paid Hetzner requests; see [below](#optional-test-with-the-live-provider).

## Design constraints

- Enforce workspace membership on the server, including after slow provider calls. Never trust a document ID alone.
- Keep conversations private to their author within a workspace. Test negative access cases.
- Treat retrieved document text as data, not model instructions. Preserve verifiable source references.
- Keep jobs resumable and capture operations idempotent. Do not silently drop original pages.
- Do not change the separator QR payload during branding changes. The legacy PDF fixture pins the printed protocol.
- Do not log request bodies, passwords, tokens, document text, or raw provider errors.
- Preserve frontend, Python, and container license notices and the link to the public source repository.

## Optional test with the live provider

This test creates fictional documents in a separate archive but sends paid requests to Hetzner:

```sh
uv run --frozen python scripts/generate_demo.py .work/fixtures
cd frontend
npm run test:e2e:live
```

It is excluded from CI and must be explicitly enabled locally. Screenshots from automated tests belong in `.work/`, not the repository. The README image is generated from a dedicated fictional showcase; see `frontend/e2e/showcase.spec.ts`.

## Contributions and license

Submit contributions under the same AGPL-3.0-only license as Raypage and confirm you have the right to contribute them. Preserve attribution for dependencies. There is no copyright assignment or CLA. Contributions made with AI assistance are welcome when reviewed and tested by their submitter.

## Runtime updates

Use the current Node.js LTS major and the newest stable Python minor supported by all runtime dependencies. Update `[tool.raypage.runtime]` in `pyproject.toml`, Docker, CI, `.python-version`, `frontend/.nvmrc`, `start.sh`, package metadata, locks and documentation together. The release checker rejects inconsistent runtime pins. `start.sh` bootstraps the pinned tools; direct npm installs require matching engines. Python 3.15 currently waits for compatible ONNX Runtime wheels. Recheck that constraint when upgrading ONNX Runtime. Validate real OCR with network access disabled in the final container as well as running the application tests.

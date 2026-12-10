# Model providers and first setup

Raypage uses OpenAI-compatible `/v1/chat/completions` and `/v1/embeddings` APIs. Configure providers on the server for the whole instance. Workspace members cannot change endpoints or read API keys. Chat and embeddings may use different services. OCR always runs on the Raypage host.

## Hetzner

```sh
cp .token.example .token
cp .env.example .env
```

`./raypage setup` performs these steps and asks for the key. By hand: put your API key on a new line in `.token`. Set a generated `POSTGRES_PASSWORD` in `.env` as described in the [quick start](../README.md#quick-start), then run `docker compose up --build -d` and open http://localhost:8000. Existing SQLite installations require the [database migration](DATABASE.md#migrate-an-existing-sqlite-archive). `.token`, `.env` and private archives are excluded from Git, Docker build inputs and source releases. On Linux, ensure the mounted key is readable by container UID 10001 without making it publicly readable.

## Ollama on your machine

Install [Ollama](https://docs.ollama.com/) and pull a chat model and an embedding model, for example:

```sh
ollama pull qwen3:8b
ollama pull bge-m3
cp .env.ollama.example .env
```

Copying the example replaces any existing `.env`; keep a private copy if you already configured Raypage. Set a generated `POSTGRES_PASSWORD` in `.env` using the [quick start](../README.md#quick-start), then run `docker compose up --build -d`. The model names ([Qwen3 8B](https://ollama.com/library/qwen3:8b) and [BGE-M3](https://ollama.com/library/bge-m3)) are examples, not hardware or quality guarantees. The example disables optional thinking for Qwen with `AI_REASONING_EFFORT=none` to reserve output tokens for JSON. If you choose a different model, check which reasoning settings it supports. Models require disk space and sufficient RAM; smaller chat models may not reliably follow the required JSON and citation format. Select installed models suited to your hardware and documents. Configure sufficient context for retrieved excerpts and chat history; around 16,000 tokens is a useful starting point if supported by your model and memory budget. A small context can truncate evidence. Ollama context size is configured on the server or through a Modelfile, not through the OpenAI-compatible request.

The example uses `http://host.docker.internal:11434/v1` from Docker. Compose adds that hostname on Linux too. Ollama must listen on an interface reachable from the container; on Linux a service bound only to host loopback is not reachable over the Docker bridge. Configure `OLLAMA_HOST` for the reachable interface and restrict access with your firewall. Do not expose an unauthenticated model server publicly. For native Raypage execution, use `http://localhost:11434/v1`.

No API key is required for a normal local Ollama server. Compose mounts the comment-only `.token.example` so there is no need to create a fake secret. The existing Hetzner key is not inherited. Locality depends on the selected models and server configuration: Ollama cloud models still use a remote service. Both chat and embeddings must run locally for document inference to stay on your machine. [Ollama compatibility reference](https://docs.ollama.com/api/openai-compatibility).

## LM Studio or another compatible service

Complete the [database setup](DATABASE.md#start-a-new-archive), start the model server, load models supporting chat and embeddings, and add their exact identifiers to your private `.env`:

```dotenv
AI_PROVIDER=lmstudio
AI_BASE_URL=http://host.docker.internal:1234/v1
AI_CHAT_MODEL=your-loaded-chat-model
AI_EMBEDDING_MODEL=your-loaded-embedding-model
AI_TOKEN_FILE=./.token.example
```

For other services set `AI_PROVIDER=openai` and configure the base URL and both model names explicitly. This selects the API protocol, not necessarily OpenAI as a hosting company. Native Anthropic Messages endpoints are not supported. [LM Studio compatibility reference](https://lmstudio.ai/docs/developer/openai-compat).

If authentication is required, set `AI_TOKEN_FILE=./.token` and `AI_API_KEY_FILE=/app/.token`. Alternatively set `AI_API_KEY` in the private `.env`; environment secrets are visible to administrators inspecting the container. `AI_API_KEY_FILE` is a path inside the container, while `AI_TOKEN_FILE` selects the host file mounted by Compose.

Use `AI_EMBEDDING_BASE_URL`, `AI_EMBEDDING_MODEL` and optionally `AI_EMBEDDING_API_KEY` or `AI_EMBEDDING_API_KEY_FILE` for separate embeddings. Credentials are shared only when both normalized endpoint URLs are identical. Authenticated remote endpoints require HTTPS. For a deliberately trusted internal HTTP service, `AI_ALLOW_INSECURE_HTTP=true` is an explicit opt-in; its API key then travels unencrypted. Loopback and `host.docker.internal` are allowed for local services. A file path for a separate service must be explicitly mounted by your deployment. Existing `HETZNER_*` names remain fallbacks for the Hetzner provider, while nonempty `AI_*` values take precedence. The legacy Hetzner token is only automatically used with the original Hetzner endpoint.

## Verify the connection

After changing `.env`, recreate the container with `docker compose up -d`. Check both APIs with:

```sh
docker compose exec raypage python scripts/check_provider.py
```

This sends fictional test text to both configured endpoints and may incur provider charges. It never reads archive documents and does not print API keys, raw responses or endpoint URLs. It verifies embeddings and a small JSON chat response, not the quality of answers about your documents. No hosted provider or mail server is contacted by the normal automated tests.

`AI_JSON_MODE=false` omits `response_format` for servers that reject it. The model must still produce valid JSON; source validation remains enabled. `AI_REASONING_EFFORT` is sent only when configured, with a default of `low` for the original Hetzner endpoint. Request timeouts allow up to 120 seconds of inactivity; extremely slow local models can time out.

The UI reports whether configuration is complete, not whether the service is currently reachable. A missing model, refused connection, rejected token or incompatible output is reported without exposing provider response bodies. Uploads remain stored and keyword search remains available when embeddings fail.

## Changing models with an existing archive

Changing the chat model requires no reindexing. Changing the embedding endpoint, model or `AI_EMBEDDING_REVISION` requires rebuilding the search index for affected versions through **Dokumentverlauf → Suche erneut aufbauen**. This sends stored extracted text to the configured embedding service. It does not rerun OCR or the capture process.

Every new embedding records the endpoint/model identity. Vectors from different identities are never compared, even if they have the same dimensions. When changing model weights behind an unchanged model name, change `AI_EMBEDDING_REVISION` too. Old archives created before identity tracking have unknown vector provenance; keyword search continues until those versions are reindexed. There is no automatic mass reindexing or unannounced transfer to a new provider.

# Setup and configuration

This guide covers a local RepoSage installation. The supported local database
is SQLite. PostgreSQL can be selected with `DATABASE_URL`, but live PostgreSQL
runtime behavior has not been verified for this release. Docker and Compose
files are not included.

## Requirements

- Python 3.11 or newer and Git.
- Network access to the public GitHub API to add and ingest public repositories.
- Network access on first use to download the local FastEmbed model, unless its
  weights are already cached.
- Optional: an OpenAI-compatible provider or local Ollama server for chat,
  architecture generation, review, and test-draft generation.

## Install

```bash
git clone https://github.com/Ramssmb/CodeSage-AI.git
cd CodeSage-AI
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env       # Windows PowerShell: Copy-Item .env.example .env
```

`.env` is local configuration and is excluded from Git. The template contains
development defaults and empty optional provider fields; replace values as
needed. Never put real credentials in source files or commit `.env`.

## Configure environment

Settings are loaded by Pydantic from process environment variables and the
repository-root `.env` file. `.env.example` is the complete list of defaults.
Important variables are grouped below.

| Variables | Purpose |
| --- | --- |
| `APP_ENV`, `DEBUG`, `API_PREFIX`, `ALLOWED_HOSTS`, `REQUEST_MAX_BYTES`, `SECRET_KEY` | Runtime environment, API prefix, allowed hostnames, body limit, and signing secret. Production requires a random `SECRET_KEY` of at least 32 characters and disallows wildcard hosts. |
| `DATABASE_URL`, `SQL_ECHO` | SQLAlchemy database connection and optional SQL diagnostics. SQLite is the default. |
| `GITHUB_TOKEN`, `GITHUB_TIMEOUT_SECONDS`, `GITHUB_MAX_RETRIES`, `GITHUB_RETRY_MAX_DELAY_SECONDS` | Optional public GitHub API token and bounded API retry settings. The token is sent only to `api.github.com`; private repository access is not implemented. |
| `MAX_REPOSITORY_FILES`, `MAX_REPOSITORY_BYTES`, `MAX_FILE_BYTES`, `MAX_GITHUB_API_RESPONSE_BYTES`, `MAX_GITHUB_BRANCHES` | Ingestion limits for repository trees, files, responses, and branch enumeration. |
| `EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION`, `EMBEDDING_BATCH_SIZE`, `VECTOR_STORE_PATH` | Local FastEmbed model and repository-isolated FAISS storage. |
| `MAX_CHUNK_CHARS`, `CHUNK_OVERLAP_LINES`, `PROCESSING_BATCH_SIZE`, `MAX_PROCESSING_CONCURRENCY`, `MAX_PROCESSING_CHUNKS` | Code chunking and processing bounds. |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` | Optional AI provider. `none` disables generation; use `openai` or `ollama` when configured. |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_CONTEXT_MAX_CHARS`, `LLM_MAX_TOKENS`, `LLM_MIN_RELEVANCE_SCORE`, `RAG_TOP_K` | Bound provider calls and retrieved context. |
| `AUTH_ACCESS_TOKEN_EXPIRE_MINUTES`, `AUTH_LOGIN_*`, `AUTH_REGISTRATION_*` | JWT lifetime and database-backed authentication throttling thresholds/windows. |
| `REPORT_MAX_RECORDS`, `REPORT_MAX_BYTES` | Report generation limits. |
| `RUFF_ENABLED`, `BANDIT_ENABLED`, `SEMGREP_ENABLED`, `DEPENDENCY_SCANNER`, `SCAN_SECRETS`, `SCANNER_TIMEOUT_SECONDS`, `SCANNER_MAX_FILES`, `SCANNER_MAX_FINDINGS` | Scanner selection and resource bounds. Semgrep and pip-audit must be separately installed and available when enabled. |
| `LOG_LEVEL`, `SQL_ECHO` | Operational logging and optional SQL logging. Never enable verbose SQL logging in production without reviewing data exposure. |

Generate a production signing secret locally rather than copying the example:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Place the generated value in the deployment's secret manager or environment.
Do not include it in `.env.example`, screenshots, logs, or source control.

To select an external OpenAI-compatible service, set `LLM_PROVIDER`, `LLM_MODEL`,
and `LLM_API_KEY`. For local Ollama, set `LLM_PROVIDER=ollama` and
`LLM_MODEL`; the default OpenAI-compatible endpoint is
`http://127.0.0.1:11434/v1`. `LLM_BASE_URL` can override the endpoint. When an
external provider is configured, selected public source excerpts and questions
are sent to it. Do not use this with private or sensitive source; private
repositories are not supported.

The local BGE embedding model is separate from the LLM provider and is
downloaded on first processing use. Pre-cache its model weights for offline
operation.

## Database setup

From the repository root, apply the schema using Alembic:

```bash
alembic upgrade head
```

The default `DATABASE_URL=sqlite:///./reposage.db` creates a local SQLite
database in the working directory. Database files, SQLite sidecars, and FAISS
indexes are ignored by Git. Back up the database before migrations in an
existing deployment.

For PostgreSQL, install the declared `psycopg` driver and set a URL such as:

```text
postgresql+psycopg://user:password@localhost/reposage
```

Use a URL-encoded password or a secret manager rather than committing a URL
containing credentials. PostgreSQL migrations are intended to use portable
SQLAlchemy/Alembic operations; live PostgreSQL integration was unavailable and
must be tested before relying on PostgreSQL in production.

The Phase 9 migration creates membership rows only for repositories with a
recorded legacy `owner_id`. Ownerless legacy repositories remain inaccessible
until an account explicitly registers the same public GitHub URL. The
migration also refuses to proceed if duplicate active ingestion jobs need
resolution; review the migration error and database state before retrying.

## Run the application

Start the backend from the repository root:

```bash
uvicorn app.main:app --app-dir backend --reload
```

Then, in a second terminal with the virtual environment active, start
Streamlit:

```bash
streamlit run frontend/app.py
```

Set `REPOSAGE_API_URL` for Streamlit if the API is not at
`http://127.0.0.1:8000/api`. The API health endpoints are
`/api/health/live`, `/api/health`, and `/api/ready`; OpenAPI documentation is at
`/docs`.

## Optional scanners

Ruff and Bandit are installed with the application. Semgrep can be enabled by
setting `SEMGREP_ENABLED=true` and installing its executable. Dependency
scanning can be enabled with `DEPENDENCY_SCANNER=pip-audit` and an available
`pip-audit` executable. Secret scanning is enabled by default. A missing
optional scanner is reported as skipped, not as a successful scan.

## Troubleshooting

- **Invalid host:** add the hostname used by the browser to the JSON list in
  `ALLOWED_HOSTS`.
- **Database tables missing:** run `alembic upgrade head` from the repository
  root and verify `DATABASE_URL`.
- **Provider unavailable:** inspect `/api/ready`; it reports provider state
  without returning credentials. Confirm the local service/URL or API
  configuration.
- **Embedding download fails:** restore network access to the model source or
  pre-populate the FastEmbed model cache.
- **Ingestion rate-limited:** wait for GitHub's rate-limit window or configure
  a GitHub token with public API access.

See [API reference](api.md), [architecture](architecture.md), and
[security notes](security.md) for behavior and data-boundary details.

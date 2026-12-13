# RepoSage

**Understand Your Code. Secure Your Code. Improve Your Code.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](https://www.python.org/)
[![MIT License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

RepoSage is an open-source developer assistant for exploring and analyzing
**public GitHub repositories**. A Streamlit dashboard connects to a FastAPI
backend that retrieves repository data, builds local code embeddings and
repository-scoped FAISS indexes, and presents evidence-linked analysis.

## Why RepoSage?

Understanding an unfamiliar codebase often means switching between source
files, documentation, static-analysis tools, and external AI assistants. That
makes it difficult to trace claims to source and to distinguish a scanner
finding from an AI suggestion. RepoSage brings these workflows together while
keeping repository code unexecuted and AI responses tied to retrieved code
evidence.

## Objectives

- Make public repositories easier to explore and explain.
- Ground AI answers and review suggestions in source paths and line ranges.
- Surface static-analysis and secret-scanning results with provenance.
- Keep repository access, chat, reviews, test drafts, and reports scoped to
  authenticated users.
- Avoid running downloaded source or generated tests.

## Features

| Area | Available functionality |
| --- | --- |
| GitHub repositories | Validate public repository URLs, load metadata, branches and recent commits, and ingest bounded file metadata |
| Code understanding | Parse supported source files into line-addressed chunks, generate local embeddings, and search repository-specific FAISS indexes |
| AI chat and architecture | Ask evidence-grounded questions, request beginner or advanced explanations, and generate architecture descriptions from retrieved chunks |
| Static analysis | Run Ruff and Bandit; optionally run Semgrep and pip-audit when enabled and installed; report secret-scanning results with redacted evidence |
| Code review | Review ingested source or submitted snippets; validate AI evidence against source and keep scanner findings distinct |
| Test generation | Generate syntax-checked, downloadable pytest drafts for parsed Python functions/classes; drafts are not executed |
| Workspace dashboard | Show authenticated-user repository, job, finding, language, and review data |
| Reports | Generate persisted JSON or PDF reports from authorized saved records |
| Authentication | Argon2id password hashing, expiring JWTs, revocation on logout, and database-backed login/registration throttles |

Unavailable features are listed under [Limitations](#limitations); the UI does
not use fabricated dashboard data or pretend unimplemented operations succeed.

## Screenshots

The images below are genuine captures from the running application using a
disposable local account and metadata retrieved from the public
`Ramssmb/CodeSage-AI` repository. The repository was registered but not
ingested; zero findings and unprocessed source screens reflect that actual
state. The repository detail view is part of the Repositories page. No
credentials appear in these captures.

| Sign in | Create account |
| --- | --- |
| ![RepoSage sign-in page](docs/screenshots/sign-in.png) | ![RepoSage registration page](docs/screenshots/create-account.png) |

| Overview | Repository management and details |
| --- | --- |
| ![RepoSage workspace overview](docs/screenshots/overview.png) | ![RepoSage repository management and selected public repository details](docs/screenshots/repositories.png) |

| AI chat | Architecture explorer |
| --- | --- |
| ![RepoSage AI chat before source processing](docs/screenshots/chat.png) | ![RepoSage architecture explorer before source processing](docs/screenshots/architecture.png) |

| Security analysis | Bug analysis |
| --- | --- |
| ![RepoSage security analysis before a scan](docs/screenshots/security-analysis.png) | ![RepoSage bug analysis before a scan](docs/screenshots/bug-analysis.png) |

| Code review prerequisite | Test-generation prerequisite |
| --- | --- |
| ![RepoSage code review page before source ingestion](docs/screenshots/code-review-unprocessed.png) | ![RepoSage test generation page before source ingestion](docs/screenshots/test-generation-unprocessed.png) |

| Reports | Settings |
| --- | --- |
| ![RepoSage reports with a persisted JSON export](docs/screenshots/reports.png) | ![RepoSage account and provider settings](docs/screenshots/settings.png) |

Source review and pytest generation require ingested source, and AI generation
requires an available LLM provider. The screenshots show the real empty
prerequisite states rather than fabricated results.

## Architecture

```mermaid
flowchart LR
    User[Developer] --> UI[Streamlit UI]
    UI -->|HTTP + bearer token| API[FastAPI]
    API --> Auth[Authentication and membership checks]
    API --> DB[(SQLite or PostgreSQL)]
    API --> GH[Fixed GitHub API client]
    GH --> Ingest[Bounded ingestion]
    Ingest --> Parse[Tree-sitter chunking]
    Parse --> Embed[Local FastEmbed embeddings]
    Embed --> FAISS[(Per-repository FAISS index)]
    API --> RAG[Evidence retrieval and validation]
    RAG --> LLM[Optional OpenAI-compatible or Ollama provider]
    API --> Scan[Ruff, Bandit, optional scanners]
    Scan --> DB
    API --> Report[Persisted JSON/PDF reports]
    Report --> DB
```

Streamlit uses the centralized API client; it does not access the database
directly. FastAPI routes enforce authentication and repository membership
before returning stored repository data. See
[Architecture](docs/architecture.md), [Setup](docs/setup.md), and
[Security](docs/security.md) for implementation details.

## Technology stack

| Layer | Technologies |
| --- | --- |
| Frontend | Python, Streamlit |
| API | Python, FastAPI, Pydantic |
| Persistence | SQLAlchemy, Alembic, SQLite by default, PostgreSQL driver supported |
| Code processing | Tree-sitter language pack, FastEmbed, NumPy, CPU FAISS |
| AI providers | OpenAI-compatible API or local Ollama; disabled by default |
| Analysis | Ruff, Bandit, built-in secret scanning; optional Semgrep and pip-audit |
| Reports | JSON and ReportLab PDF |
| Testing and quality | pytest, Ruff, Python compilation, pip-audit |

## Project layout

```text
.
├── backend/
│   ├── app/
│   │   ├── api/routes/       # FastAPI route handlers
│   │   ├── core/             # Settings, security, logging, middleware
│   │   ├── database/         # SQLAlchemy engine and sessions
│   │   ├── models/           # Persistence models
│   │   ├── scanners/         # Static-analysis adapters and redaction
│   │   └── services/         # GitHub, ingestion, RAG, reports, workflows
│   ├── migrations/           # Alembic environment and versioned schema
│   └── tests/                # Backend, API, security, and frontend-client tests
├── frontend/
│   ├── app.py                # Streamlit navigation shell
│   ├── components/           # Shared UI and authentication helpers
│   ├── pages/                # Dashboard and workflow pages
│   └── services/             # Centralized FastAPI client
├── docs/                     # Architecture, API, setup, security, screenshots
├── .github/workflows/ci.yml  # Automated quality checks
├── .env.example              # Local configuration template
├── alembic.ini
└── pyproject.toml
```

## Requirements

- Python 3.11 or newer.
- Git.
- Internet access for public GitHub API calls and the first download of local
  embedding-model weights. Pre-cache model weights for offline operation.
- An LLM provider only for chat, architecture generation, and AI-assisted
  review/test drafting. Local Ollama is supported; external API credentials
  are optional and are not needed for non-AI features.

## Installation and setup

Clone the existing repository:

```bash
git clone https://github.com/Ramssmb/CodeSage-AI.git
cd CodeSage-AI
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env       # Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env` only for settings you need. It is ignored by Git. Set a random
`SECRET_KEY` of at least 32 characters for production; the development default
must not be used in a production deployment. See
[Environment configuration](docs/setup.md) for settings, database setup, and
provider configuration.

### Database

SQLite is the default for local development. Apply the Alembic migrations from
the repository root before starting the API:

```bash
alembic upgrade head
```

To configure PostgreSQL, set `DATABASE_URL` to a SQLAlchemy URL such as
`postgresql+psycopg://user:password@localhost/reposage`. PostgreSQL support is
implemented in the SQLAlchemy layer, but a live PostgreSQL integration
environment has not been verified for this release.

### Start the backend

From the repository root:

```bash
uvicorn app.main:app --app-dir backend --reload
```

The API listens at `http://127.0.0.1:8000`. Health endpoints are
`/api/health/live`, `/api/health`, and `/api/ready`. Interactive OpenAPI docs
are available at `http://127.0.0.1:8000/docs`; see [API documentation](docs/api.md).

### Start the frontend

In a second terminal, activate the virtual environment and run:

```bash
streamlit run frontend/app.py
```

Streamlit defaults to `http://localhost:8501` and connects to
`http://127.0.0.1:8000/api`. Set `REPOSAGE_API_URL` if the backend uses another
address. Register an account or sign in, then add a public GitHub repository
from **Repositories**.

## How to use RepoSage

1. Register or sign in through the Streamlit page.
2. Add a public `https://github.com/{owner}/{repository}` URL.
3. Use **Repositories** to inspect metadata, then start ingestion.
4. After ingestion, optionally build the local code index or run configured
   static analysis.
5. Ask evidence-grounded questions or explore architecture when code has been
   processed and an LLM provider is available.
6. Review source, generate a pytest draft, and create JSON/PDF reports from
   saved records.

Ingestion, processing, and scanner work runs as in-process background tasks.
Progress and failure states are stored in the database, but jobs can be
interrupted by a server restart.

## Testing and quality checks

From the repository root with the development dependencies installed:

```bash
pytest -q
ruff check backend frontend
ruff format --check backend frontend
python -m compileall -q backend frontend
python -m pip check
alembic upgrade head
alembic check
pip-audit
```

The automated suite uses mocked GitHub and LLM responses where appropriate.
The optional live-LLM smoke test is skipped unless explicitly configured.
CI runs the test, lint, formatting, compilation, dependency, migration, and
dependency-audit checks.

## Docker

There is currently no Dockerfile or Docker Compose configuration. The
`.dockerignore` is present to keep local secrets, databases, caches, and
artifacts out of future build contexts; it does not imply that a container
deployment is available.

## Security considerations

- RepoSage accepts public GitHub repositories only and uses a fixed GitHub API
  origin with URL validation, redirect restrictions, and size limits.
- Downloaded repository code and generated tests are never executed.
- Source chunks are persisted for retrieval; do not ingest private or sensitive
  code. Private repositories and GitHub OAuth are not supported.
- When configured, an external LLM receives the question and selected public
  source excerpts. Use local Ollama if inference must remain local.
- Repository membership controls API access; chat, reviews, test drafts, and
  reports are additionally scoped to the creating user.
- Use a unique production `SECRET_KEY`, HTTPS, a protected database, and
  managed secrets. Review [Security documentation](docs/security.md) before
  deployment.

## Limitations

- Private GitHub repositories, GitHub OAuth, email verification, and password
  reset are not implemented.
- Background jobs are not durable across process restarts; there is no queue
  worker or automatic stale-job recovery.
- Generated pytest files are syntax-checked but never run. The test execution
  API returns `501` because no verified sandbox exists.
- PostgreSQL runtime behavior has not been tested against a live server.
- External LLM, live GitHub, and optional Semgrep/pip-audit scanner availability
  depends on local configuration and service/network access.
- Theme preference is session-only. Docker deployment is not provided.

## Future improvements

- Add a durable job worker with leases and restart-safe recovery.
- Add an isolated, resource-limited test sandbox before enabling test runs.
- Add a verified PostgreSQL integration pipeline.
- Add an explicit-consent and data-retention design before private-repository
  or third-party-provider support for sensitive source.
- Add deployment packaging and operational monitoring after the runtime model
  is hardened.

## Contributing

Contributions are welcome. Before opening a pull request:

1. Review the [architecture](docs/architecture.md), [security boundaries](docs/security.md),
   and [development guide](docs/development.md).
2. Keep backend authorization in API/service paths; frontend visibility is not
   an access control.
3. Add focused tests for behavior changes and do not execute untrusted
   repository code.
4. Run the quality checks listed above and document any unavailable external
   service.
5. Describe security implications and user-visible limitations in the pull
   request.

## License

RepoSage is licensed under the MIT License. See [LICENSE](LICENSE).

## Author

Maintained by [Ramssmb](https://github.com/Ramssmb).

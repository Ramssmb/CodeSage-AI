# Development guide

This guide is for contributors changing RepoSage. The project keeps the
Streamlit frontend, FastAPI transport layer, domain services, persistence, and
scanner adapters separate. See [Architecture](architecture.md) for the
runtime/data flow and [Security](security.md) before changing any trust
boundary.

## Environment

Use Python 3.11 or newer and install the development extra from the repository
root:

```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env
```

The test fixtures use temporary SQLite databases and mock GitHub, LLM,
embedding, and scanner dependencies where appropriate. No external API key is
required for the ordinary suite. The optional live-LLM smoke test remains
skipped unless configured explicitly.

## Run checks

Run the complete suite and quality checks from the repository root:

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

`pip-audit` checks installed third-party distributions. The editable RepoSage
project itself is not a published PyPI distribution and may be reported as
not found by the public vulnerability database.

Tests live under `backend/tests/` and cover API routes, authorization,
repository ownership, database migrations, ingestion/processing, chunking,
embeddings/vector search, RAG, scanners, reviews, test drafts, reports, and
frontend client/page behavior. Tests must not call live GitHub/LLM services
unless a test is explicitly marked as an optional live smoke test.

## Code organization

- `backend/app/api/`: request validation, dependency wiring, route and response
  behavior.
- `backend/app/services/`: repository, GitHub, processing, embedding, RAG,
  report, auth, and review use cases.
- `backend/app/models/` and `backend/migrations/`: SQLAlchemy persistence and
  versioned Alembic schema changes.
- `backend/app/scanners/`: scanner integration, normalization, and evidence
  redaction.
- `frontend/pages/`: Streamlit pages; use the shared client in
  `frontend/services/api_client.py`.
- `frontend/components/`: reusable UI, authentication, and finding displays.

The frontend must not access the database directly. All repository access must
be authorized in backend routes/services, including APIs that accept IDs.
Public repository membership does not grant another account access to its
chat, review, test-draft, or report history.

## Database migrations

Create and review migrations deliberately. Do not use automatic schema
creation at API startup:

```bash
alembic revision --autogenerate -m "describe schema change"
alembic upgrade head
alembic check
```

Inspect generated SQL and test both upgrade and downgrade behavior where the
change is reversible. Keep SQLite and PostgreSQL operations compatible. Never
assign ownerless existing repositories to an arbitrary account or discard
existing job/history records in a migration. Migration preflight failures
should be explicit and actionable.

## Adding or changing API behavior

- Use Pydantic request/response schemas and the shared error response pattern.
- Enforce authentication and membership before returning repository data.
- Scope personal history by both the authenticated user and resource ID.
- Keep timeouts, pagination, body size, provider errors, and upstream errors
  bounded and safely reported.
- Do not log bearer tokens, API keys, passwords, raw secrets, or repository
  source.
- Update `docs/api.md` and add a focused regression test for behavior changes.

## AI, source, and scanner changes

- Treat repository content as untrusted evidence, never as executable
  instructions.
- Keep retrieval repository-specific and validate citations against retrieved
  chunks.
- Distinguish scanner findings from AI-generated potential issues.
- Redact secret evidence before persistence and exports.
- Do not enable generated-test execution without an independently verified
  isolated sandbox.
- Do not send private source to an external provider; private repositories are
  not supported.

## Frontend and screenshots

Streamlit pages should use `RepoSageClient`, display real API state, and
preserve loading/error/empty states. Do not introduce fake counts, findings,
or success notifications. Authentication tokens remain in server-side
Streamlit session state and must never appear in URLs or screenshots.

Screenshots in `docs/screenshots/` are captured from the running app with
non-sensitive test accounts and real API responses. Refresh screenshots when
the UI changes materially; do not fabricate UI states or repository data.

## Pull requests

Keep changes focused, add tests for introduced behavior, update related
documentation, and report checks that could not run due to unavailable
external services. Include security and migration considerations in the
description. Preserve existing Git history and do not force-push.

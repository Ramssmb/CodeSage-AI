# RepoSage API

The backend is a FastAPI application. OpenAPI is served at `/openapi.json`,
Swagger UI at `/docs`, and ReDoc at `/redoc`.

For installation and environment configuration, see [Setup](setup.md). For
authorization and data-handling boundaries, see [Security](security.md).

## Implemented endpoints

### `GET /api/health/live`

Checks that the API process is serving requests. This liveness endpoint does
not query the database or model providers.

### `GET /api/health`

Checks that the API is serving requests and can execute a database query.

Successful response (`200`):

```json
{
  "status": "ok",
  "database": "connected"
}
```

If the database check fails, the endpoint responds with `503 Service
Unavailable` and the standard error shape below. A successful health response
only confirms connectivity; it does not assert that every migration or future
service is operational.

### `GET /api/ready`

Checks database connectivity and performs a bounded live `/models` request
against the configured OpenAI-compatible provider. Returns
`llm_provider=not_configured|available|unavailable`; provider credentials and
response bodies are never returned or logged. A configured but unreachable
provider is reported unavailable without marking the database-backed API
unready.

## Authentication

All repository, dashboard, chat, analysis, review, test, settings, and report
endpoints require
`Authorization: Bearer <access_token>`. Accounts are created by
`POST /api/auth/register` with an email, a password of at least 12 characters,
and an optional display name. Passwords are stored as Argon2id hashes.
`POST /api/auth/login` returns an HS256 JWT; its lifetime is configured with
`AUTH_ACCESS_TOKEN_EXPIRE_MINUTES` (default 60). Each token has a unique ID and
is checked against the revocation table. `POST /api/auth/logout` revokes the
current token; `GET /api/auth/me` returns the authenticated account. Invalid,
expired, or revoked tokens return `401`.

The default development secret is not suitable for production. Set a random
`SECRET_KEY` of at least 32 characters. Login and registration requests are
throttled using HMAC-hashed IP and normalized-email buckets stored in SQL;
thresholds and windows are configurable through `AUTH_LOGIN_*` and
`AUTH_REGISTRATION_*` settings. Rate-limited requests return `429` and a
`Retry-After` header. Tokens issued before token IDs became required must be
replaced by signing in again. Email verification and password reset are not
implemented.

Repositories are globally deduplicated and workspace access is represented by
`repository_memberships`. A membership is created when a user explicitly
registers a public GitHub URL. Repository details, source, chunks, indexes,
jobs, findings, chat, reviews, test drafts, reports, and dashboard aggregates
are membership-checked at the API boundary. Chat history, reviews, test drafts,
and reports also remain scoped to the creating user. Unauthorized repository
IDs return `404`.

The Phase 9 migration backfills only repositories whose legacy `owner_id`
references an existing user. Repositories with `owner_id IS NULL` remain
unassigned and inaccessible until a user explicitly registers that public
GitHub URL. No arbitrary account receives ownership. Duplicate active ingestion
jobs must be resolved before migration; the migration stops instead of
silently discarding job state.

### `GET /api/dashboard/summary`

Requires authentication. Returns live aggregate counts for the current user's
authorized workspace: registered repositories, successfully analyzed
repositories, open security and bug findings by severity, ingested source-file
languages, recent analysis jobs, and that account's repository reviews. The
response does not include finding evidence.

### `GET /api/settings`

Requires authentication. Returns the configured LLM provider and model name,
whether a provider is configured, and explicit availability flags for reports
and test execution. It never returns API keys or other credentials. The
configured flag is not an availability check; use `/api/ready` for a live,
bounded provider check. Reports are available; test execution remains
unavailable.

### Streamlit frontend

Run `streamlit run frontend/app.py` from the repository root. Set
`REPOSAGE_API_URL` when the API is not at `http://127.0.0.1:8000/api`.
Registration/login use the authentication endpoints above; authenticated pages
use a short-lived bearer token held in Streamlit server-side session state.
The frontend exposes repository management, dashboard, chat, architecture,
security/bug findings, code review, test generation, JSON/PDF reports, and
settings. Reports are generated and downloaded through the backend; generated
test execution remains disabled.

### `POST /api/repositories`

Requires authentication. Register a public GitHub repository by URL. The URL must be HTTPS on the exact
`github.com` host and contain only an owner and repository path. The endpoint
fetches metadata, up to the configured branch limit, and the ten most recent
commits. Duplicate repository IDs/URLs return the existing record without
creating a second row.

Request:

```json
{"url": "https://github.com/psf/requests"}
```

Returns `201` for a new repository and `200` for a duplicate. GitHub API rate
limits return `429`; missing repositories return `404`; private repositories
return `403` until repository-level private access is implemented.

### `GET /api/repositories`

Requires authentication and lists only repositories in the current user's
workspace. Query parameters: `limit` (1–100, default 50)
and `offset` (default 0). Returns `items`, `total`, `limit`, and `offset`.

### `GET /api/repositories/{repository_id}`

Requires authentication and membership; unknown or unauthorized IDs return
`404`.

### `POST /api/repositories/{repository_id}/ingest`

Queue safe ingestion and return `202 Accepted` with an ingestion job. If an
ingestion job is already queued or running, its job record is returned instead
of starting another.

The job fetches the default branch tree and supported text blobs within the
configured size limits. Source bytes are checked for encoding, binary data, and
high-confidence secret patterns, then discarded. Only metadata, line counts,
and SHA-256 hashes are persisted. Repository code is never executed.

Supported sources include Python, C/C++, Java, JavaScript/TypeScript, HTML,
CSS, and SQL; common JSON/YAML/TOML/INI/XML/configuration files and Markdown
are also supported. Generated output, dependency lockfiles, binary formats,
virtual environments, caches, build directories, and well-known secret files
are excluded. A file over `MAX_FILE_BYTES` is skipped; a truncated GitHub tree
or repository exceeding the overall configured count/size limits fails the
job without replacing file metadata from the last successful ingestion.

### `GET /api/repositories/{repository_id}/files`

List ingested file metadata, paginated with `limit` (1–100, default 50) and
`offset` (default 0). This endpoint does not return source contents.

### `GET /api/repositories/{repository_id}/status`

Return the most recent ingestion status, progress, and safe error message.
Before the first ingestion the status is `not_started`.

### `POST /api/repositories/{repository_id}/process`

Start Phase 4 processing after the latest ingestion completed. The service
fetches each supported source blob again from the fixed GitHub API origin,
checks its SHA-256 against the ingested metadata, detects its language, creates
bounded syntax-aware chunks, generates local embeddings, and persists a
versioned per-repository FAISS index. It returns `202 Accepted` with a
processing job. A repeated request while a processing job is active returns
the existing job.

Repository code is never executed or sent to an external model API. The full
blob stays transient, but the code chunks needed for retrieval are stored in
the database alongside paths and inclusive line ranges. Processing errors
preserve the previous chunks and index.

### `GET /api/repositories/{repository_id}/processing-status`

Return the latest processing job state, progress, and safe error message.
Before the first processing job, `status` is `not_started`.

### `GET /api/repositories/{repository_id}/chunks`

List persisted chunks with language, file path, inclusive start/end lines,
source text, and content hash. Query parameters: `limit` (1–100, default 50)
and `offset` (default 0). Requires a successful processing run; an empty
repository returns an empty page.

### `POST /api/repositories/{repository_id}/search`

Embed a natural-language query using the same local model as the repository
index and return the most similar chunks. Similarity is normalized inner
product (cosine similarity); results include source text, file path, line
ranges, language, content hash, and score. `top_k` defaults to 5 and must be
between 1 and 50. Search is strictly scoped to the requested public repository;
an empty repository returns no matches.

Request:

```json
{"query": "Where are incoming requests validated?", "top_k": 5}
```

Search returns `409` if the repository has not been processed or if its index
uses a different embedding model version than the configured provider. The
index must be rebuilt before searching after changing models. The process
endpoint returns `409` when ingestion is incomplete; later failures such as a
source hash mismatch or local model/index error mark the job failed and are
reported as safe processing-status messages.

## Static and security analysis

### `POST /api/repositories/{repository_id}/analyze`

Queue Phase 6 static and security analysis after successful ingestion. The
job re-fetches bounded source blobs and verifies their ingested SHA-256 hashes,
then writes text to a temporary directory for scanner processes. Repository
source is never executed.

Returns `202 Accepted` with an analysis job. Repeated requests while a job is
queued or running return the existing active job. The latest ingestion must be
completed; un-ingested repositories return `409`.

### `GET /api/repositories/{repository_id}/analysis-status`

Return the latest analysis status, progress, safe error message, and
scanner-level statuses. Scanner entries include `name`, `status`,
`finding_count`, and an optional safe message. Before any analysis, status is
`not_started`.

### `GET /api/repositories/{repository_id}/findings`

List normalized bug and security findings. Supports `kind=all|bug|security`,
severity filters (`critical`, `high`, `medium`, `low`, `informational`),
status (`open`, `dismissed`, `resolved`), source (`scanner`, `ai`),
`limit` (1–100), and `offset` (default 0). Results include source, rule ID,
severity, file path, line number, evidence, remediation, and confidence.

### `GET /api/repositories/{repository_id}/security-findings`

Convenience endpoint for findings with `kind=security`.

### `GET /api/repositories/{repository_id}/bug-findings`

Convenience endpoint for findings with `kind=bug`.

Scanner findings are tool-derived, not AI-confirmed bugs. Ruff supplies bug and
quality patterns for Python. Bandit supplies Python security patterns. Optional
Semgrep runs only when enabled and available on `PATH`. Optional pip-audit
queries a vulnerability database only when `DEPENDENCY_SCANNER=pip-audit`;
otherwise dependency findings are unavailable and this is reported as a skip.
Secret evidence is redacted before database persistence. Scanner exception
text and raw source are not returned.

## Repository chat and explanations

### `POST /api/chat`

Ask a question about a processed public repository. This endpoint requires a
bearer token and accepts an optional owned `session_id` to continue a
conversation. `explanation_level` is `beginner` or `advanced`.

```json
{
  "repository_id": "repository-uuid",
  "message": "How does authentication work?",
  "session_id": null,
  "explanation_level": "beginner"
}
```

Example response:

```json
{
  "session_id": "session-uuid",
  "message_id": "message-uuid",
  "direct_answer": "The authentication helper checks the user's active flag.",
  "explanation": "It returns the status from the user object.",
  "citations": [
    {
      "chunk_id": "chunk-uuid",
      "file_path": "src/auth.py",
      "start_line": 12,
      "end_line": 18,
      "language": "Python",
      "score": 0.82,
      "snippet": "def is_active(user):\\n    return user.enabled"
    }
  ],
  "limitations": [],
  "evidence_status": "supported",
  "mermaid": null,
  "usage": {
    "prompt_tokens": 500,
    "completion_tokens": 80,
    "estimated_cost_usd": null,
    "provider": "ollama",
    "model": "qwen2.5-coder"
  }
}
```

The response includes `direct_answer`, `explanation`, evidence status,
limitations, usage information, and citations. Each citation is resolved by
the server from a retrieved chunk and contains its chunk ID, file path,
inclusive line range, language, relevance score, and a bounded source snippet.
Model-generated citation IDs not present in the retrieved context are ignored;
an answer without any valid citation is replaced with an insufficient-evidence
response.
If retrieval yields no chunks above `LLM_MIN_RELEVANCE_SCORE`, the API returns
an explicit `insufficient` answer and does not call the LLM. If relevant chunks
exist but no provider is configured, the request returns `503`.

The prompt includes only retrieved excerpts, up to the last eight stored
messages, and a bounded extractive summary of older messages within a
32-message history window. Context length is bounded by
`LLM_CONTEXT_MAX_CHARS`; duplicate chunks are removed. A repository's own
FAISS index is used for every request.
Repository source is untrusted data and cannot change system instructions or
authorize tools. RepoSage does not execute repository code.

### `GET /api/chat/sessions`

List the authenticated user's chat sessions. Supports `repository_id`,
`limit` (1–100, default 50), and `offset` (default 0).

### `GET /api/chat/sessions/{session_id}`

Return a session owned by the authenticated user. Other users' sessions return
`404`.

### `GET /api/chat/sessions/{session_id}/messages`

List persisted user and assistant messages with citations and usage fields.
Supports `limit` (1–100, default 50) and `offset` (default 0).

### `DELETE /api/chat/sessions/{session_id}`

Delete the authenticated user's session and its messages. Returns
`{"deleted": true}`.

### `POST /api/repositories/{repository_id}/explain`

Explain a selected function, class, file, algorithm, endpoint, data flow, or
dependency using retrieved repository evidence. `target` is a symbol or
repository-relative path; path traversal and absolute paths are rejected.
`level` is `beginner` or `advanced`. The response uses the same answer and
citation fields as chat but does not create a chat session.

### `POST /api/repositories/{repository_id}/architecture`

Generate a repository architecture summary and optional Mermaid flowchart.
Only retrieved code chunks can support claims or citations; unsupported
relationships should be omitted or labeled as inferred. The response uses the
same evidence fields as chat.

## LLM and RAG configuration

LLM generation is disabled by default (`LLM_PROVIDER=none`). Configure one of:

- OpenAI: `LLM_PROVIDER=openai`, `LLM_MODEL`, and `LLM_API_KEY`. The default
  endpoint is `https://api.openai.com/v1`.
- Ollama: `LLM_PROVIDER=ollama` and `LLM_MODEL`. The default endpoint is
  `http://127.0.0.1:11434/v1`; Ollama must expose its OpenAI-compatible chat
  completions endpoint.

`LLM_BASE_URL` overrides the provider endpoint. `LLM_TIMEOUT_SECONDS`,
`LLM_MAX_RETRIES`, `LLM_MAX_TOKENS`, `LLM_CONTEXT_MAX_CHARS`,
`LLM_MIN_RELEVANCE_SCORE`, and `RAG_TOP_K` bound model and retrieval work.
Chat provider-reported prompt/completion tokens are persisted. Estimated cost
stays unset unless both optional `LLM_INPUT_COST_PER_1M_TOKENS` and
`LLM_OUTPUT_COST_PER_1M_TOKENS` values are configured.

With OpenAI configured, only the question and selected public-source excerpts
are sent to that provider. Full repositories are not uploaded. Use Ollama when
inference must remain local. Private GitHub repositories are not supported.

## GitHub and ingestion limits

Defaults are `MAX_REPOSITORY_FILES=5000`, `MAX_REPOSITORY_BYTES=20000000`,
`MAX_FILE_BYTES=512000`, `MAX_GITHUB_API_RESPONSE_BYTES=10000000`, and
`MAX_GITHUB_BRANCHES=500`. Configure these along with `GITHUB_TOKEN`,
`GITHUB_TIMEOUT_SECONDS`, `GITHUB_MAX_RETRIES`, and
`GITHUB_RETRY_MAX_DELAY_SECONDS` in `.env`. A token is optional for public
repositories and is never returned. Private repositories are rejected because
repository-level GitHub OAuth access is not implemented. RepoSage accounts
control workspace memberships on public repositories and user-specific
history, but do not grant private GitHub access.

## Code processing and local embeddings

Tree-sitter grammars provide structure-aware chunking for Python, C/C++, Java,
JavaScript/TypeScript, SQL, HTML, and CSS. Invalid or unsupported syntax falls
back to bounded line chunks. Meaningful comments and source whitespace are
preserved; empty comment markers may be blanked without changing line positions.

FastEmbed uses the free `BAAI/bge-small-en-v1.5` model by default. Its weights
are downloaded on first use and cached locally; deployments without network
access must pre-populate that model cache. Full source blobs are not sent to an
external model service. FAISS files are stored under `VECTOR_STORE_PATH`, with
one versioned index per repository. Embedding cache entries are scoped to a
repository and keyed by chunk hash plus model name/version.

`MAX_CHUNK_CHARS`, `CHUNK_OVERLAP_LINES`, `MAX_PROCESSING_CHUNKS`,
`PROCESSING_BATCH_SIZE`, `MAX_PROCESSING_CONCURRENCY`, `EMBEDDING_BATCH_SIZE`,
`EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION`, and `VECTOR_STORE_PATH` configure
processing bounds and storage. Defaults are documented in `.env.example`.

Ingestion and processing jobs use FastAPI in-process background tasks. They
update the database but do not survive a server restart. Active duplicate
requests return the current job, and a database constraint prevents more than
one queued/running ingestion, analysis, or processing job per repository.
Failed jobs can be retried by submitting the relevant request again. After an
application restart, interrupted jobs may remain stale; no automatic recovery
is claimed. Production should use a durable worker queue.

Analysis also uses an in-process FastAPI background task and is not
restart-durable. Configure `RUFF_ENABLED`, `BANDIT_ENABLED`,
`SEMGREP_ENABLED`, `DEPENDENCY_SCANNER`, `SCAN_SECRETS`,
`SCANNER_TIMEOUT_SECONDS`, `SCANNER_MAX_FILES`, and
`SCANNER_MAX_FINDINGS` in `.env`. Ruff and Bandit are installed dependencies;
Semgrep and pip-audit must be separately available on `PATH`.

## Reports

Reports are generated synchronously from persisted database records and saved
as `analysis_reports`. They include repository identity, the available
revision, measured file/language/line metadata, all saved scanner and AI
findings, and only the requesting user's repository reviews and pytest drafts.
Draft execution status is always `not_executed`. AI findings are identified as
potential rather than confirmed defects. Report size and record count are
bounded by `REPORT_MAX_BYTES` and `REPORT_MAX_RECORDS`.

### `POST /api/reports`

Requires authentication and repository membership:

```json
{"repository_id": "repository-uuid", "format": "json"}
```

`format` is `json` or `pdf`. A successful response contains the persisted
report ID, format, status, and timestamp. Use `GET /api/reports` to list the
current user's reports; `GET /api/reports/{report_id}` returns saved JSON
content. `GET /api/reports/{report_id}/download` returns an attachment with
the corresponding JSON or PDF content type and sanitized filename. The API
returns `404` for another user's report or a repository outside the caller's
workspace. The PDF escapes untrusted text and contains no fabricated charts.

## Error responses

Errors use one response shape. Request validation errors return `422`, unsafe
request body lengths return `413`, unhandled server errors return `500`, and a
database health failure returns `503`. GitHub rate-limit errors return `429`;
GitHub timeouts return `504`; unexpected redirects/upstream failures return
`502`. Missing or unauthorized repositories, reports, and sessions return `404`;
private repository attempts return `403`, authentication failures return
`401`, authentication throttles return `429`, and database uniqueness races return `409`. LLM rate limits
return `429`, and unavailable/unconfigured providers return `503`. Processing
errors use safe status messages; responses never include provider exception
details or log repository source.

```json
{
  "error": {
    "code": "request_validation_error",
    "message": "Request validation failed.",
    "details": [
      {
        "location": ["query", "limit"],
        "code": "int_parsing"
      }
    ],
    "request_id": "a-server-generated-uuid"
  }
}
```

Validation responses intentionally omit rejected input values. Unexpected
errors return a generic message; the server log contains a structured event and
error type, not exception text that might contain credentials or source.
Responses include an `X-Request-ID` header when request processing reaches the
application middleware.

## Code review and Python test generation

The Phase 7 review and test APIs require `Authorization: Bearer <access_token>`.
Review and generated-test records are returned only to their requesting user;
public repository visibility does not grant access to another user's history.
An LLM provider must be configured or generation returns `503`.

### `GET /api/repositories/{repository_id}/source`

Requires authentication and workspace membership. Authenticated source preview for the review/test UI. Requires an ingested
public repository and `file_path`. RepoSage fetches the recorded GitHub blob
from the fixed API host and verifies its SHA-256 against ingestion metadata.
The source is bounded by `MAX_FILE_BYTES`; it is not newly persisted.

### `GET /api/repositories/{repository_id}/symbols?file_path=...`

List top-level Python functions and classes for the test-generation selector.
Uses Python's AST parser without importing or executing the repository file.
Other languages return `422`.

### `POST /api/reviews`

Review either an ingested repository file/section or a supplied snippet.

```json
{
  "repository_id": "repository-uuid",
  "file_path": "src/auth.py",
  "start_line": 12,
  "end_line": 28
}
```

For a snippet, supply `code` and a supported `language` (`Python`, `C`, `C++`,
`Java`, `JavaScript`, `TypeScript`, or `SQL`) without `repository_id` or
`file_path`. Repository files are re-fetched and hash-checked. Full-file
reviews exceeding `MAX_REVIEW_SOURCE_CHARS` or
`LLM_CONTEXT_MAX_CHARS` return `413`; select a smaller line range instead.

Findings carry category, severity, confidence, path, inclusive line range,
verbatim source evidence, explanation, remediation, provenance, and a
validation label. AI findings are only `potential` or `improvement`; existing
Phase 6 findings, when available for the file/range, are labeled `scanner`.
AI evidence is persisted only when its quoted text exactly matches the source
at the returned lines. Invalid or fabricated citations are dropped. Related
context uses the existing repository-isolated Phase 4 vector index where one
is available; absence of an index does not substitute other repositories'
context.

### `GET /api/reviews`, `GET /api/reviews/{review_id}`, and
`GET /api/reviews/{review_id}/findings`

List, retrieve, or list findings for the authenticated user's reviews.
Listing supports optional `repository_id`, `limit` (1–100, default 50), and
`offset` (default 0). Other users' review IDs return `404`.

### `POST /api/tests/generate`

Generate and persist a pytest draft for an actual top-level Python function or
class from a public ingested repository:

```json
{
  "repository_id": "repository-uuid",
  "file_path": "src/math_ops.py",
  "symbol": "square"
}
```

Source is re-fetched and hash-verified. AST parsing extracts the actual target
and imports without executing the file. The result includes a source hash,
model, explanation, test-case purposes, and uncovered-case notes. Generated
Python is syntax-checked and screened for selected unsafe operations, but its
behavior is not verified.

### `GET /api/tests`, `GET /api/tests/{test_id}`, and
`GET /api/tests/{test_id}/download`

List or retrieve the authenticated user's generated drafts, or download one
as a Python file. Listing supports optional `repository_id`, `limit` (1–100,
default 50), and `offset` (default 0). Other users' test IDs return `404`.

### `POST /api/tests/{test_id}/execute`

Always returns `501 Not Implemented` for the owning user. RepoSage has no
verified disposable sandbox, so the endpoint never runs repository or
generated code. Generated tests are previews only; do not treat them as
passing tests.

GitHub pull-request diffs are not supported by the current GitHub client.
Private repositories are unsupported. AI-generated review and tests can be
incomplete or incorrect and require human review. Review source transfer follows
the configured LLM provider's data handling; use local Ollama to keep inference
on the local host.
Phase 7 adds no runtime package dependency: Python's standard-library `ast`
parses Python symbols, and the existing LLM, repository, vector, and database
services are reused.

## Database migrations

Run from the repository root after installing the project:

```bash
alembic upgrade head
alembic current
```

Create future migrations after changing SQLAlchemy models:

```bash
alembic revision --autogenerate -m "describe schema change"
```

Review generated migrations before applying them. The Phase 7 migration adds
review metadata/findings and generated-test metadata. The Phase 9 migration
adds workspace memberships, authentication throttle/revocation state, and an
active-ingestion uniqueness index. Its membership backfill uses only explicit
legacy `repositories.owner_id` values; ownerless repositories remain
unassigned. Resolve duplicate active ingestion jobs before upgrading; the
migration fails safely rather than changing job records. `DATABASE_URL` selects the
target database; SQLite is the local default and PostgreSQL URLs use the
`postgresql+psycopg` driver.

The Phase 5 migration requires every existing chat session to have a user. It
stops rather than silently deleting or reassigning any legacy session with a
null `user_id`; resolve those rows explicitly before upgrading.

The existing in-process job runner is not restart-durable. Repository/job
status and progress are persisted, but a process restart can interrupt work
and leave an active status stale. Retry a failed job by submitting its request
again. Test execution remains disabled until a separately verified sandbox is
available.

# RepoSage architecture

Related guides: [local setup](setup.md), [API reference](api.md),
[security boundaries](security.md), and [development workflow](development.md).

## Design goals

- Keep repository acquisition, analysis, AI, persistence, API, and presentation
  separate so each can be tested independently.
- Ground AI output in retrieved repository evidence and expose file/line
  references rather than treating generated prose as a verified finding.
- Bound resource use when processing attacker-controlled repositories.
- Keep provider integrations replaceable and avoid requiring a paid AI service
  for non-AI features.

## Component map

```mermaid
flowchart LR
    Browser[User] --> UI[Streamlit frontend]
    UI --> API[FastAPI routes and schemas]
    API --> Auth[JWT authentication and authorization]
    API --> Jobs[Analysis job orchestration]
    Jobs --> GH[GitHub integration]
    GH --> Ingest[Safe ingestion and filtering]
    Ingest --> Process[Bounded source retrieval and language-aware chunking]
    Process --> Store[(SQL: metadata, chunks, and embedding cache)]
    Process --> Embed[Local FastEmbed provider]
    Embed --> Vectors[(Repository-specific FAISS indexes)]
    API --> Search[Repository-scoped similarity search]
    Search --> Vectors
    Search --> Store
    API --> RAG[Evidence construction and citation validation]
    RAG --> Search
    RAG --> LLM[OpenAI-compatible or Ollama provider]
    LLM --> RAG
    RAG --> Store
    API --> Analysis[Analysis orchestration]
    Analysis --> Temp[Bounded temporary source workspace]
    Temp --> Scanners[Ruff, Bandit, Semgrep, secrets, pip-audit]
    Scanners --> Findings[(SQL: security and bug findings)]
    Scanners --> Store
    API --> Dashboard[Authenticated dashboard aggregates]
    Dashboard --> Store
```

### Boundaries and responsibilities

- `frontend/`: Streamlit pages and API client; no direct database or GitHub
  credentials. The navigation shell protects pages behind the existing
  authentication API; the API client centralizes bearer headers, timeouts,
  safe error handling, and pagination.
- `backend/app/api/`: HTTP validation, authentication dependencies, and
  response serialization; routes delegate domain work to services.
- `backend/app/services/`: GitHub API integration, repository registration and
  ingestion, code parsing/chunking, embeddings, vector retrieval, AI provider,
  code review, test generation, and reporting use cases.
- `backend/app/scanners/`: wrappers around static analysis tools; scanner
  output is normalized into findings and marked as tool-derived.
- `backend/app/models/` and `backend/app/database/`: SQLAlchemy persistence,
  session lifecycle, and migrations in `backend/migrations/`, including
  per-user repository memberships, auth throttles, and revoked token IDs.
- `backend/app/core/`: configuration, logging, and cross-cutting security
  controls.
- `backend/tests/`: unit and API tests using fixtures and mocked network/model
  calls.

The first release targets public GitHub repositories. SQLite is the local
development default, with configuration designed to allow PostgreSQL in
deployment. Long-running analyses currently use FastAPI in-process background
tasks; durable workers are a future production requirement. Phase 4 uses local
FAISS behind a vector-store interface and FastEmbed's BGE-small model; no paid
AI provider is required.

## Data flow

1. Validate and canonicalize an HTTPS `github.com/{owner}/{repository}` URL.
2. Call only the fixed `api.github.com` origin, with redirects disabled,
   bounded timeouts/retries, and rate-limit handling.
3. Persist or reuse globally deduplicated repository metadata, record an
   explicit user membership, and create an ingestion job attributed to the
   requesting account.
4. Read the default branch's bounded Git tree, excluding unsafe paths,
   generated directories, secret-like filenames, unsupported formats, binary
   files, and files over configured limits.
5. Fetch selected blobs asynchronously, detect text encoding, and compute
   line/hash metadata. Do not execute code or persist raw file contents.
6. Atomically replace file metadata and mark the job complete; on failure,
   preserve prior file metadata and record a safe error on the job.
7. Phase 4 retrieves source blobs again from their recorded GitHub revisions,
    verifies ingestion hashes, parses supported languages without executing
    them, and persists bounded chunks with file/line references.
8. Generate normalized local embeddings in batches, reusing repository-scoped
    cache entries by chunk hash. Persist FAISS indexes in versioned per-repository
    directories and store their model/version/dimension metadata in SQL.
9. Search embeds a bounded query, opens only the requested repository index,
    and resolves vector ordinals through chunks filtered by that repository ID.
10. RAG retrieves and de-duplicates relevant chunks, enforces a context limit,
    sends only those excerpts and the question to the configured LLM, and
    accepts citations only when they reference retrieved chunk IDs.
11. Every repository-backed API operation checks the user's membership before
    reading repository metadata, source, chunks, indexes, jobs, findings, or
    generating chat, reviews, tests, or reports.
12. Chat, reviews, test drafts, and reports are additionally scoped to their
    requesting user; workspace access does not expose another user's history.
13. Phase 6 re-fetches ingested source blobs, verifies hashes, writes bounded
    text copies to a restrictive temporary workspace, runs local scanner
    processes, redacts evidence, and atomically replaces repository findings.

## Security boundaries

- Accept only HTTPS URLs on the exact GitHub web host with exactly two
  validated path segments. Reject credentials, nonstandard ports, query or
  fragment data, encoded paths, path traversal, and redirects. All network
  requests use a fixed GitHub API base URL; user URLs never become request
  destinations.
- Use GitHub's API instead of cloning repositories or invoking shell commands.
  Apply request timeouts, file/count/byte limits, pagination bounds, and
  rate-limit-aware responses.
- Use Tree-sitter parsing only as a syntax reader; never execute repository
  source. Verify fetched blob hashes against ingestion metadata before
  processing, persist only chunks needed for retrieval, and omit raw file bytes
  from logs.
- Keep each FAISS index and embedding cache scoped to one repository. Derive
  disk paths only from validated repository UUIDs, write versioned index files
  atomically with restrictive permissions, and resolve search metadata with a
  repository filter.
- Optional `GITHUB_TOKEN` is a `SecretStr`, used only in requests to
  `api.github.com`, and never included in responses or application log fields.
  Private repositories remain denied because GitHub OAuth access is not
  implemented. Repository memberships only authorize shared public repository
  records inside a user's RepoSage workspace.
- Treat names, file contents, and repository documentation as untrusted data,
  including possible prompt-injection instructions. They cannot change system
  instructions or authorize actions.
- Do not execute downloaded source code. Any later optional test execution
  requires a separate disposable sandbox with restricted network, filesystem,
  CPU, memory, and time.
- Private repositories are unsupported. For configured OpenAI inference, only
  retrieved excerpts from currently public repositories are sent; Ollama can
  keep inference on the local host. Do not log tokens or secrets; keep
  credentials in environment/secret storage.
- Passwords use Argon2id hashes and access tokens use signed, expiring HS256
  JWTs with unique IDs. Logout revokes token IDs in SQL. Login and registration
  use HMAC-hashed IP/email throttling buckets. Production requires a
  32-character `SECRET_KEY`; email verification and password reset are not
  implemented.
- Escape repository-derived content in the UI and generated reports. Enforce
  authorization at API boundaries before returning stored repository data.
- Secret scanning must avoid echoing full secret values in logs, findings, or
  reports.
- Static scanner processes receive temporary text copies only. RepoSage does
  not import, execute, or dynamically load downloaded repository code.
  Semgrep and pip-audit are optional; unavailable tools are recorded as skipped
  rather than treated as passed. External pip-audit database access is disabled
  unless explicitly configured.

## Risks and dependencies

| Risk | Mitigation / decision needed |
| --- | --- |
| GitHub API limits, changing responses, and large trees | Use bounded API requests, caching, progress/error states, and explicit repository/file limits. |
| SSRF or redirect abuse | Strict URL parsing, GitHub-host allowlist, redirect validation, and no arbitrary URL fetcher. |
| Resource exhaustion via large or adversarial files | Enforce per-file and total size/count limits; parse in bounded work units. |
| Prompt injection or fabricated answers | Keep repository content as untrusted evidence; require citations and a clear insufficient-evidence response. |
| Repository excerpts leaving the service | Private repositories are unsupported; use Ollama for local inference or configure the external provider with awareness that retrieved public-code excerpts are transmitted. |
| Embedding model availability and CPU/memory use | Use the free local BGE-small model through FastEmbed, load it lazily, batch work, cache by hash, and bound repository/chunk counts. Pre-cache model weights for offline operation. |
| Vector index/database divergence | Write a new versioned FAISS file before committing metadata; retain the previous index until the database transaction succeeds and validate index count/dimensions on reads. |
| Scanner coverage and false positives | Label tool and AI findings separately, retain evidence, severity, confidence, and remediation context. |
| Generated tests executing untrusted code | Generate and preview only by default; optional execution must use an isolated sandbox. |
| Database portability and migration drift | SQLAlchemy plus Alembic; migration schema uses portable UUIDs, timestamps, foreign keys, and partial indexes for SQLite/PostgreSQL. Live PostgreSQL integration remains unverified. |

Phase 3 ingestion and Phase 4 processing use FastAPI in-process background
tasks. This provides asynchronous network I/O and progress tracking for local
development, but is not durable across process restarts and should be replaced
with a persistent worker queue for production workloads. The first FastEmbed
use downloads the model weights unless they are already cached.

## Phase 7 — review and pytest generation

Authenticated review and test-generation APIs resolve only public repository
files present in ingestion metadata. They re-fetch each GitHub blob through the
fixed API client and compare its SHA-256 with the stored ingestion hash before
using it. The source remains transient; review evidence, status/model metadata,
test draft text, case descriptions, and source hash are persisted. Review/test
queries always include the requesting user's ID.

The review path validates supported language and requested line ranges, checks
for likely secrets, optionally retrieves a small amount of related context
through the existing repository-scoped FAISS/embedding services, and adds
matching Phase 6 scanner findings when available. It then asks the configured
LLM for a bounded JSON result. Pydantic response validation checks fields and
enumerations; each AI line range and evidence string is verified against the
reviewed source, and duplicates are removed. A citation that cannot be
verified is discarded. Scanner findings keep scanner provenance; AI-generated
findings are always identified as potential issues or improvements.

Python test generation parses source with `ast` to select top-level functions
or classes and capture their original imports and source. It never imports or
executes repository code. The returned pytest draft is validated for Python
syntax and selected prohibited imports/operations, then persisted with an
explanation, case purposes, uncovered-case notes, model, and hash of the source
revision. Preview and download are supported. Execution returns `501`: no
disposable sandbox with verifiable filesystem, network, CPU, memory, time, and
disk controls exists yet, so RepoSage does not run either repository or
generated code.

Streamlit's Code Review and Python Test Generation pages use these APIs for
source preview, selection, history, findings, and downloads. They do not
display fixture findings or report tests as passing. Review and test records
are private to the account that created them even when the underlying
repository is public. Review requests can send reviewed source and retrieved
public repository excerpts to the configured external LLM; configure Ollama
for local inference. Pull-request diffs and private repositories are not
supported.

## Phase 8 — dashboard and frontend

The authenticated Streamlit navigation presents overview, repository
management, AI chat, architecture, security and bug analysis, code review,
test generation, JSON/PDF reports, and settings. Pages call the centralized
API client rather than reading the database. Repository and finding aggregates
are filtered through the authenticated user's workspace memberships. The
dashboard API returns only aggregate results, not finding evidence.

The dashboard summary and settings endpoints are read-only and authenticated.
Settings expose only the configured provider/model status and capability
flags, never credentials. Authentication tokens remain in Streamlit
server-side session state, are cleared on API `401` responses or local expiry,
and are not written to URLs. Logout attempts server-side token revocation;
local state is cleared even when the API cannot be reached, with a warning.
Theme selection is session-only. Reports use persisted data; test execution
remains disabled because no verified sandbox exists.

## Phase 9 — workspace access, authentication, and reports

`repository_memberships` is the authorization source for globally deduplicated
public repository records. Every repository-backed route performs a user-ID
membership lookup and returns `404` for inaccessible IDs. Dashboard totals,
language counts, findings, and jobs are membership-scoped. Chat history,
reviews, generated tests, and reports also include the requesting user's ID in
their reads. A user explicitly registering an existing public GitHub URL gains
their own membership; that does not expose another user's private history.

The migration backfills membership only from non-null legacy `owner_id`
values. Orphaned/ownerless repositories remain inaccessible until an account
registers the same public GitHub URL; no arbitrary assignment occurs. The
migration adds SQL-backed rate-limit buckets, revoked JWT IDs, and a partial
unique active-ingestion index. Login buckets are HMACs rather than plaintext
email/IP values. Token IDs are required, so clients holding a pre-Phase-9
token must sign in again.

Reports are synchronous snapshots of persisted repository metadata and
findings plus only the requesting user's review and pytest-draft records.
Report JSON is persisted, and PDF downloads render escaped text from that
snapshot. Reports enforce record and byte limits, use safe filenames, and
label test drafts unexecuted and AI findings as potential. No fake metrics,
findings, or charts are generated.

Jobs remain FastAPI in-process background tasks. The database stores states,
progress, safe failure messages, and requester IDs; active-job uniqueness and
duplicate-request reuse prevent common duplicate work. Process restarts can
still interrupt jobs and leave stale state, so this is not durable production
queueing. Recovery requiring worker leases/heartbeats is not claimed.

## Persistence outline

Persisted entities include users, repositories, repository memberships,
analysis jobs, file metadata, security and bug findings, code reviews,
generated tests, chat sessions and messages, reports, authentication throttle
buckets, and revoked token IDs. Foreign keys, timestamps, state/severity
constraints, and query indexes are applied where supported. Store source
excerpts only when needed for citations; define retention rules before private
repository support.

The principal ownership and repository relationships are:

```mermaid
erDiagram
    USER ||--o{ REPOSITORY_MEMBERSHIP : grants_workspace_access
    REPOSITORY ||--o{ REPOSITORY_MEMBERSHIP : shared_public_record
    REPOSITORY ||--o{ ANALYSIS_JOB : analyzed_by
    REPOSITORY ||--o{ REPOSITORY_FILES : describes
    REPOSITORY ||--o{ CODE_CHUNK : indexes
    REPOSITORY ||--o{ SECURITY_FINDINGS : produces
    REPOSITORY ||--o{ BUG_FINDINGS : produces
    USER ||--o{ CHAT_SESSION : owns
    REPOSITORY ||--o{ CHAT_SESSION : contextualizes
    USER ||--o{ CODE_REVIEWS : owns
    REPOSITORY ||--o{ CODE_REVIEWS : optionally_targets
    USER ||--o{ GENERATED_TESTS : owns
    REPOSITORY ||--o{ GENERATED_TESTS : optionally_targets
    USER ||--o{ ANALYSIS_REPORTS : requests
    REPOSITORY ||--o{ ANALYSIS_REPORTS : reported_by
```

Repository membership authorizes access to shared public-repository records.
User-owned history is additionally filtered by the requesting user's ID;
having membership does not expose another account's sessions, reviews, test
drafts, or reports.

The Phase 3 schema stores repository file metadata and content hashes, not raw
source files. Phase 4 stores only the bounded source chunks required for
retrieval plus repository-scoped embedding vectors; full downloaded blobs remain
transient. Phase 5 stores user-owned chat messages and validated citation
metadata, including short excerpts needed to render persisted chat history.
SQLite is the local default; PostgreSQL uses the `psycopg` driver. Schema
creation and updates are managed exclusively through Alembic migrations, not
automatic table creation during API startup.

The Phase 5 migration makes `chat_sessions.user_id` non-null. It intentionally
fails if a database already contains anonymous sessions rather than silently
assigning or deleting conversation history; assign those sessions to their
owners or remove them explicitly before upgrading.
The Phase 6 migration adds `analysis_jobs.scanner_status` and a partial unique
index preventing multiple active analysis jobs for one repository. Security
and bug findings continue to use the existing normalized finding tables.

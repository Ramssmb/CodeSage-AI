# RepoSage implementation checklist

The phases are intentionally incremental. Each phase should end with focused
tests and documented behavior before dependent features begin.

## Phase 1 — Foundation

- [x] Inspect the workspace; initialize a dedicated local Git repository.
- [x] Document modular architecture, data flow, security boundaries, risks, and
  staged implementation.
- [x] Create the backend, frontend, infrastructure, docs, and test package
  layout.
- [x] Define Python package metadata, development tools, and safe environment
  placeholders.
- [x] Implement application configuration and run the first test/lint suite.

## Phase 2 — Backend, configuration, and persistence

- [x] Add typed settings, structured logging, FastAPI app, and health endpoint.
- [x] Add SQLAlchemy models, SQLite development setup, PostgreSQL support, and
  Alembic migrations.
- [x] Cover database lifecycle, constraints, and health/API behavior in tests.

## Phase 3 — GitHub integration and ingestion

- [x] Validate/canonicalize public GitHub URLs and reject unsafe hosts/forms.
- [x] Fetch repository metadata, branches/commits as needed, and bounded trees
  with timeouts, pagination, rate-limit handling, and clear errors.
- [x] Filter binary/generated/irrelevant files and enforce count/size limits.
- [x] Test URL validation, mocked GitHub responses, filtering, and hostile inputs.

## Phase 4 — Code processing, embeddings, and vector storage

- [x] Re-fetch supported source blobs by validated GitHub blob SHA and verify
  their ingestion hashes; never assume raw source was persisted or execute it.
- [x] Detect supported languages and create bounded Tree-sitter-aware chunks
  with exact repository paths, content hashes, and inclusive line references.
- [x] Add a replaceable embedding-provider interface and local FastEmbed BGE
  model with batch generation, dimension validation, and repository-scoped
  content-hash caching.
- [x] Persist versioned, repository-isolated FAISS indexes and SQL metadata;
  enforce limits, progress, failure recovery, and reversible migrations.
- [x] Add process/status/chunk/search APIs and tests for parsing, embeddings,
  caching, persistence, repository isolation, and failure handling.

## Phase 5 — RAG, chat, and explanations

- [x] Add replaceable OpenAI-compatible and Ollama provider configuration,
  bounded retries, response validation, usage tracking, and mocked tests.
- [x] Retrieve repository evidence and produce cited answers, explanations, and
  explicit insufficient-evidence responses.
- [x] Treat repository text as untrusted context; version prompts and record
  provider/model usage without logging secrets.
- [x] Persist user-owned chat sessions, validate citations against retrieved
  chunks, and add explanation/architecture endpoints.
- [x] Add minimal Argon2id password authentication and expiring JWTs for chat
  authorization; preserve per-user session isolation.
- [x] Add an API-connected Streamlit chat with repository selection, history,
  citations, excerpts, and beginner/technical response levels.

## Phase 6 — Static analysis and security

- [x] Integrate Ruff/Bandit and optional Semgrep and pip-audit dependency
  scanning, plus built-in secret scanning.
- [x] Normalize findings with source, severity, evidence, remediation, and
  confidence; distinguish scanner results from AI suggestions.
- [x] Test scanner parsing, unavailable tools, false-positive labeling, and
  sensitive-value redaction.

## Phase 7 — Review and test generation

- [x] Implement authenticated review for hash-verified public files, line
  sections, and supplied snippets in supported languages.
- [x] Validate structured AI findings, exact source evidence and line ranges;
  include matching Phase 6 scanner results and repository-isolated context.
- [x] Persist user-owned review history and findings with provenance, severity,
  confidence, model, and validation status; enforce owner filters on reads.
- [x] Parse actual Python functions/classes with `ast` and generate
  previewable/downloadable pytest drafts with case notes and source hashes.
- [x] Add authenticated APIs and Streamlit review/test-generation pages backed
  by real repository source and persisted history.
- [x] Keep execution endpoint explicitly unavailable (`501`) until a verified
  disposable sandbox exists; never execute repository/generated code.
- [x] Document unsupported GitHub PR diffs, private repositories, and LLM
  limitations.

## Phase 8 — Streamlit product interface

- [x] Build the Phase 5 API-connected chat and sign-in interface; later
  repository, dashboard, security, bug, review, test, and report screens remain
  pending.
- [x] Add API-connected review and test-generation screens; repository,
  dashboard, security, bug, report, and settings screens remain pending.
- [x] Build authenticated navigation and real API-connected repository,
  dashboard, security, bug, report-availability, and settings screens.
- [x] Add loading/error/empty states, search/filter, job progress, and
  severity indicators.
- [x] Exercise authentication, dashboard endpoints, and the Streamlit app
  against a local API; document local run and feature availability.
- [x] Capture genuine local screenshots for authentication, overview,
  repositories/details, chat, architecture, findings, review/test prerequisites,
  reports, and settings in `docs/screenshots/`.

## Phase 9 — Reports, ownership, and production hardening

- [x] Add per-user repository memberships and enforce them in repository,
  source, job, finding, chat, review, test, dashboard, and report APIs.
- [x] Backfill memberships only from explicit legacy `owner_id` values;
  leave ownerless repositories unassigned and document explicit re-registration.
- [x] Scope dashboard aggregates to the authenticated workspace and keep chat,
  review, test-draft, and report history user-specific.
- [x] Add persistent login/registration throttles and JWT ID revocation with a
  server-side logout endpoint; legacy tokens require a fresh sign-in.
- [x] Generate persisted JSON/PDF reports with real records, safe filenames,
  escaped PDF text, content/record bounds, and explicit test-execution limits.
- [x] Add active-ingestion idempotency, requester attribution, migration checks,
  and clear documentation that in-process jobs are not restart-durable.
- [x] Add authorization, auth, report, and migration regression tests; add CI
  checks for tests, Ruff, compilation, dependencies, migrations, and pip-audit.
- [ ] Email verification, password reset, private GitHub OAuth, consent
  workflows, and durable background workers remain unavailable.

## Phase 10 — Finalization and publishing

- [x] Complete the automated unit/API/security regression suite and local
  quality checks; the optional live-LLM test remains skipped.
- [x] Add CI checks for tests, Ruff, formatting, compilation, dependencies,
  migration consistency, and pip-audit.
- [x] Complete setup, API, architecture, security, and development
  documentation; accurately identify unavailable features.
- [x] Run a local Streamlit/API workflow and register the target public
  repository using GitHub metadata; no source ingestion or analysis was run
  for screenshot generation.
- [x] Capture genuine application screenshots and document their unprocessed
  repository state without fabricated findings or results.
- [ ] Live PostgreSQL and external LLM integration remain unverified. Docker
  and Compose deployment are not implemented.
- [x] Publish the verified project to the existing public GitHub repository
  while preserving its initial commit.

## Phase gates

- Never claim AI output or generated tests are correct without evidence or an
  actual isolated test run.
- Do not add a paid model dependency without an explicit provider/cost decision.
- Do not enable private-repository code transfer to external services without
  explicit consent and an authorization/data-retention design.
- Do not enable execution of repository code in the API process.

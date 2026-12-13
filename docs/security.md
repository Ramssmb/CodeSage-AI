# RepoSage security and production limitations

## Repository access and stored data

RepoSage currently ingests public GitHub repositories only. Repository records
are globally deduplicated; `repository_memberships` is the authorization
boundary for repository metadata, source, chunks, indexes, jobs, findings,
chat, review, test, dashboard, and report APIs. A public GitHub URL is added to
a user's workspace only when that user explicitly registers it. Membership
does not grant access to another user's chat sessions, reviews, test drafts,
or reports.

The Phase 9 migration backfills memberships only for repositories with a
non-null legacy `owner_id`. Ownerless legacy records remain inaccessible until
an account explicitly registers the corresponding public GitHub URL. The
migration does not select an arbitrary user. Review the migration's duplicate
active-ingestion preflight and resolve any reported duplicates before
upgrading.

Downloaded source is treated as untrusted input. RepoSage uses GitHub's fixed
API origin, rejects redirects and non-GitHub repository URLs, validates source
paths, bounds requests and downloads, verifies ingested blob hashes, and never
executes repository or generated test code. Test execution always returns
`501` until an isolated sandbox is separately designed and verified.

Reports are generated only from persisted records, scoped to the authorized
repository and requesting user, and bounded by `REPORT_MAX_RECORDS` and
`REPORT_MAX_BYTES`. JSON is encoded as data; PDF text is escaped before it is
rendered. Filenames are sanitized. Secret-scanner evidence is redacted before
persistence. Reports may contain public source excerpts already persisted in
findings or test drafts; handle downloaded reports accordingly.

## Authentication and credentials

Passwords are hashed with Argon2id. Access tokens are signed HS256 JWTs with
required issuer, issue/expiry times, subject, and unique token ID. Logout
persists token revocation in SQL. Tokens issued before the token-ID requirement
must be replaced by signing in again. There is no refresh-token flow, email
verification, or password-reset workflow.

Login and registration throttles store HMAC-SHA256 hashes of normalized email
and client IP buckets, not plaintext identifiers. The HMAC key is the
application `SECRET_KEY`. Configure the `AUTH_LOGIN_*` and
`AUTH_REGISTRATION_*` settings deliberately for the deployment. The API does
not trust `X-Forwarded-For`; behind a reverse proxy, requests may share the
proxy's client IP bucket. Do not expose registration through such a proxy
without a trusted-proxy-aware rate-limit design.

Set a random production `SECRET_KEY` of at least 32 characters. Keep `.env`,
provider credentials, GitHub tokens, Streamlit secrets, local databases, and
vector indexes out of source control and container build contexts. The API
does not return credentials. Provider readiness checks report only
`not_configured`, `available`, or `unavailable`; they do not return response
bodies or credentials.

OpenAI-compatible providers receive retrieved public-source excerpts and
questions when AI features are used. Private repositories are unsupported;
use local Ollama when inference must remain local. Review reports and drafts
before sharing them outside the workspace.

## Operational limits

Ingestion, processing, and analysis still use FastAPI in-process background
tasks. Job state is persisted and duplicate active work is constrained, but a
process restart can interrupt work and leave stale state. There is no durable
queue, lease, or safe automatic recovery. Do not rely on these jobs for
production workloads that require guaranteed completion.

SQLite migrations and tests run in CI. PostgreSQL uses SQLAlchemy's portable
UUID/time types, standard foreign keys, and supported partial indexes, but a
live PostgreSQL integration environment was not available for this phase;
production PostgreSQL behavior remains unverified.

The repository does not include a Dockerfile or Compose deployment. CI runs
tests, Ruff lint/format, Python compilation, `pip check`, Alembic upgrade and
consistency checks, and `pip-audit`. Configure HTTPS, backups, database
retention, trusted proxy handling, monitoring, and access to secrets in the
deployment environment.

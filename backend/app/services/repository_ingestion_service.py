import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from charset_normalizer import from_bytes
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.base import utc_now
from app.models.users import Repository
from app.services.github_service import (
    GitHubClient,
    GitHubRepositoryURL,
    validate_github_repository_url,
)

logger = logging.getLogger(__name__)

EXCLUDED_DIRECTORIES = {
    ".git",
    "node_modules",
    "build",
    "dist",
    "target",
    "vendor",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".next",
    ".nuxt",
    ".cache",
    "coverage",
    "site-packages",
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    "secrets",
    "credentials",
}
EXCLUDED_FILENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    ".envrc",
    "secrets",
    "secrets.yml",
    "secrets.yaml",
    "secrets.json",
    "credentials",
    "credentials.json",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "id_rsa",
    "id_ed25519",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pipfile.lock",
    "cargo.lock",
    "composer.lock",
    "gemfile.lock",
}
EXCLUDED_SUFFIXES = {".min.js", ".min.css", ".map", ".pyc", ".pyo", ".class", ".jar"}
SUPPORTED_EXTENSIONS = {
    ".py": "Python",
    ".pyi": "Python",
    ".c": "C",
    ".h": "C",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".hh": "C++",
    ".java": "Java",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sass": "CSS",
    ".sql": "SQL",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".ini": "INI",
    ".cfg": "Configuration",
    ".conf": "Configuration",
    ".xml": "XML",
    ".properties": "Properties",
    ".gradle": "Gradle",
    ".mk": "Make",
    ".cmake": "CMake",
    ".md": "Markdown",
    ".rst": "reStructuredText",
}
SUPPORTED_FILENAMES = {
    "dockerfile": "Docker",
    "makefile": "Make",
    "cmakelists.txt": "CMake",
    "requirements.txt": "Python requirements",
    "pipfile": "Python dependencies",
    "gemfile": "Ruby dependencies",
    ".gitignore": "Configuration",
    ".dockerignore": "Configuration",
    ".editorconfig": "Configuration",
}
SECRET_CONTENT_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)


@dataclass(frozen=True)
class FileCandidate:
    path: str
    blob_sha: str
    size_bytes: int
    language: str


def safe_repository_path(path: str) -> bool:
    if not path or len(path) > 1_024 or path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return False
    pure_path = PurePosixPath(path)
    return not pure_path.is_absolute()


def filter_repository_file(path: str) -> str | None:
    if not safe_repository_path(path):
        return None

    parts = path.split("/")
    if any(part.casefold() in EXCLUDED_DIRECTORIES for part in parts[:-1]):
        return None
    filename = parts[-1].casefold()
    if (
        filename in EXCLUDED_FILENAMES
        or filename.startswith(".env.")
        or "secret" in filename
        or "credential" in filename
    ):
        return None
    if any(filename.endswith(suffix) for suffix in EXCLUDED_SUFFIXES):
        return None
    if filename.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")):
        return None
    if filename in SUPPORTED_FILENAMES:
        return SUPPORTED_FILENAMES[filename]
    if filename.startswith("requirements") and filename.endswith(".txt"):
        return "Python requirements"
    if filename.startswith("dockerfile"):
        return "Docker"
    return SUPPORTED_EXTENSIONS.get(PurePosixPath(filename).suffix)


def decode_text_content(data: bytes) -> str | None:
    if b"\x00" in data:
        return None
    if not data:
        return ""
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        ascii_ratio = sum(byte < 128 for byte in data) / len(data)
        if ascii_ratio >= 0.6:
            try:
                decoded = data.decode("cp1252")
            except UnicodeDecodeError:
                return None
        else:
            match = from_bytes(data).best()
            if match is None or match.percent_chaos > 15:
                return None
            try:
                decoded = str(match)
            except UnicodeDecodeError:
                return None
    control_characters = sum(
        ord(character) < 32 and character not in "\t\n\r\f" for character in decoded
    )
    if control_characters / max(len(decoded), 1) > 0.02:
        return None
    return decoded


def contains_high_confidence_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_CONTENT_PATTERNS)


def _file_candidates(tree_entries: list[dict[str, Any]], settings: Settings) -> list[FileCandidate]:
    candidates: list[FileCandidate] = []
    for entry in tree_entries:
        if not isinstance(entry, dict):
            raise AppException(502, "github_invalid_tree", "GitHub returned invalid tree data.")
        path = entry.get("path")
        if not isinstance(path, str) or not safe_repository_path(path):
            raise AppException(502, "github_invalid_tree", "GitHub returned an unsafe file path.")
        if entry.get("type") != "blob" or entry.get("mode") == "120000":
            continue
        language = filter_repository_file(path)
        if language is None:
            continue
        size = entry.get("size")
        sha = entry.get("sha")
        if (
            not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or not isinstance(sha, str)
        ):
            raise AppException(502, "github_invalid_tree", "GitHub returned invalid file metadata.")
        if size > settings.max_file_bytes:
            continue
        candidates.append(
            FileCandidate(path=path, blob_sha=sha, size_bytes=size, language=language)
        )
        if len(candidates) > settings.max_repository_files:
            raise AppException(
                413,
                "repository_file_limit_exceeded",
                "Repository has more supported files than the configured limit.",
            )

    total_bytes = sum(candidate.size_bytes for candidate in candidates)
    if total_bytes > settings.max_repository_bytes:
        raise AppException(
            413,
            "repository_size_limit_exceeded",
            "Supported repository files exceed the configured total size limit.",
        )
    return candidates


def _set_job_progress(session_factory: sessionmaker[Session], job_id: UUID, progress: int) -> None:
    with session_factory() as session:
        job = session.get(AnalysisJob, job_id)
        if job is not None and job.status == "running":
            job.progress = min(max(progress, 1), 99)
            session.commit()


async def run_ingestion_job(
    session_factory: sessionmaker[Session],
    github_client_factory: Callable[[], GitHubClient],
    settings: Settings,
    repository_id: UUID,
    job_id: UUID,
) -> None:
    try:
        with session_factory() as session:
            job = session.get(AnalysisJob, job_id)
            repository = session.get(Repository, repository_id)
            if (
                job is None
                or repository is None
                or job.status != "queued"
                or job.job_type != "ingestion"
            ):
                return
            if repository.visibility != "public":
                raise AppException(
                    403,
                    "private_repository_unsupported",
                    "Private repository ingestion is disabled until authorization is implemented.",
                )
            job.status = "running"
            job.progress = 1
            job.started_at = utc_now()
            session.commit()
            repository_url = repository.url
            default_branch = repository.default_branch

        parsed_url: GitHubRepositoryURL = validate_github_repository_url(repository_url)
        if not default_branch:
            raise AppException(
                422, "repository_branch_missing", "Repository has no default branch to ingest."
            )

        github = github_client_factory()
        try:
            branch_data = await github.get_branch(
                parsed_url.owner, parsed_url.repository, default_branch
            )
            commit = branch_data.get("commit")
            commit_sha = commit.get("sha") if isinstance(commit, dict) else None
            if not isinstance(commit_sha, str):
                raise AppException(
                    502, "github_invalid_response", "GitHub returned invalid branch data."
                )
            tree_data = await github.get_tree(parsed_url.owner, parsed_url.repository, commit_sha)
            if tree_data.get("truncated") is True:
                raise AppException(
                    413,
                    "github_tree_truncated",
                    "Repository tree is too large for safe ingestion.",
                )
            tree_entries = tree_data["tree"]
            if len(tree_entries) > settings.max_repository_files * 10:
                raise AppException(
                    413,
                    "repository_tree_limit_exceeded",
                    "Repository tree exceeds the configured processing limit.",
                )
            candidates = _file_candidates(tree_entries, settings)
            file_records = []
            total = len(candidates)
            last_progress = 1
            for index, candidate in enumerate(candidates, start=1):
                content = await github.get_blob(
                    parsed_url.owner, parsed_url.repository, candidate.blob_sha
                )
                if len(content) != candidate.size_bytes:
                    raise AppException(
                        502,
                        "github_invalid_blob",
                        "GitHub file size does not match repository tree metadata.",
                    )
                text = decode_text_content(content)
                if text is not None and not contains_high_confidence_secret(text):
                    file_records.append(
                        RepositoryFile(
                            repository_id=repository_id,
                            commit_sha=commit_sha,
                            path=candidate.path,
                            blob_sha=candidate.blob_sha,
                            size_bytes=len(content),
                            language=candidate.language,
                            line_count=text.count("\n")
                            + int(bool(text) and not text.endswith("\n")),
                            content_hash=hashlib.sha256(content).hexdigest(),
                        )
                    )
                progress = 1 + int(index * 98 / max(total, 1))
                if progress > last_progress:
                    _set_job_progress(session_factory, job_id, progress)
                    last_progress = progress
        finally:
            await github.aclose()

        with session_factory.begin() as session:
            session.execute(
                delete(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
            )
            session.add_all(file_records)
            job = session.get(AnalysisJob, job_id)
            if job is not None:
                job.status = "completed"
                job.progress = 100
                job.error_message = None
                job.completed_at = utc_now()
    except Exception as exc:
        error_message = (
            exc.message
            if isinstance(exc, AppException)
            else "Ingestion failed due to an internal error."
        )
        with session_factory() as session:
            job = session.get(AnalysisJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = error_message
                job.completed_at = utc_now()
                session.commit()
        logger.error(
            "Repository ingestion failed",
            extra={"error_type": type(exc).__name__},
        )

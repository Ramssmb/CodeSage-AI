import asyncio
import hashlib
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.base import utc_now
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import Repository
from app.scanners.base import FindingDraft, ScannerResult
from app.scanners.pipeline import ScannerPipeline
from app.services.github_service import (
    GitHubClient,
    GitHubRepositoryURL,
    validate_github_repository_url,
)
from app.services.repository_ingestion_service import (
    contains_high_confidence_secret,
    decode_text_content,
)

logger = logging.getLogger(__name__)


def _set_progress(session_factory: sessionmaker[Session], job_id: UUID, progress: int) -> None:
    with session_factory() as session:
        job = session.get(AnalysisJob, job_id)
        if job is not None and job.status == "running":
            job.progress = min(max(progress, 1), 99)
            session.commit()


def _safe_temp_path(root: Path, repository_path: str) -> Path:
    parts = PurePosixPath(repository_path).parts
    target = root.joinpath(*parts)
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError:
        raise AppException(
            422, "repository_source_path_invalid", "Repository source path is invalid."
        ) from None
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return target


async def run_analysis_job(
    session_factory: sessionmaker[Session],
    github_client_factory: Callable[[], GitHubClient],
    scanner_pipeline_factory: Callable[[], ScannerPipeline],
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
                or job.job_type != "analysis"
            ):
                return
            if repository.visibility != "public":
                raise AppException(
                    403,
                    "private_repository_unsupported",
                    "Private repository analysis is disabled until authorization is implemented.",
                )
            latest_ingestion = session.scalar(
                select(AnalysisJob)
                .where(
                    AnalysisJob.repository_id == repository_id,
                    AnalysisJob.job_type == "ingestion",
                )
                .order_by(AnalysisJob.created_at.desc())
                .limit(1)
            )
            if latest_ingestion is None or latest_ingestion.status != "completed":
                raise AppException(
                    409,
                    "repository_not_ingested",
                    "Complete repository ingestion before static analysis.",
                )
            files = list(
                session.scalars(
                    select(RepositoryFile)
                    .where(RepositoryFile.repository_id == repository_id)
                    .order_by(RepositoryFile.path)
                )
            )
            if len(files) > settings.scanner_max_files:
                raise AppException(
                    413,
                    "repository_file_limit_exceeded",
                    "Repository has more source files than the static-analysis limit.",
                )
            total_bytes = sum(file.size_bytes for file in files)
            if total_bytes > settings.max_repository_bytes:
                raise AppException(
                    413,
                    "repository_size_limit_exceeded",
                    "Repository source files exceed the configured static-analysis limit.",
                )
            parsed_url: GitHubRepositoryURL = validate_github_repository_url(repository.url)
            job.status = "running"
            job.progress = 1
            job.started_at = utc_now()
            job.scanner_status = []
            session.commit()

        github = github_client_factory()
        findings: list[FindingDraft] = []
        scanner_results: list[ScannerResult] = []
        try:
            with tempfile.TemporaryDirectory(prefix="reposage-analysis-") as temp_directory:
                root = Path(temp_directory).resolve()
                root.chmod(0o700)
                semaphore = asyncio.Semaphore(settings.max_processing_concurrency)

                async def fetch_file(file: RepositoryFile) -> tuple[str, str] | None:
                    if not file.blob_sha or not file.content_hash:
                        raise AppException(
                            409,
                            "repository_file_metadata_incomplete",
                            "A source file is missing required ingestion metadata.",
                        )
                    async with semaphore:
                        content = await github.get_blob(
                            parsed_url.owner,
                            parsed_url.repository,
                            file.blob_sha,
                        )
                    if len(content) > settings.max_file_bytes:
                        raise AppException(
                            413,
                            "repository_file_limit_exceeded",
                            "A source file exceeds the configured static-analysis limit.",
                        )
                    if hashlib.sha256(content).hexdigest() != file.content_hash:
                        raise AppException(
                            409,
                            "repository_source_changed",
                            "A source file no longer matches the ingested revision.",
                        )
                    text = decode_text_content(content)
                    if text is None or contains_high_confidence_secret(text):
                        return None
                    return file.path, text

                outcomes = await asyncio.gather(
                    *(fetch_file(file) for file in files),
                    return_exceptions=True,
                )
                for outcome in outcomes:
                    if isinstance(outcome, BaseException):
                        raise outcome
                    if outcome is None:
                        continue
                    repository_path, text = outcome
                    target = _safe_temp_path(root, repository_path)
                    target.write_text(text, encoding="utf-8", errors="strict")
                    target.chmod(0o600)
                _set_progress(session_factory, job_id, 35)

                scanner_results = await asyncio.to_thread(
                    scanner_pipeline_factory().run,
                    root,
                )
        finally:
            await github.aclose()

        for result in scanner_results:
            findings.extend(result.findings)
        if len(findings) > settings.scanner_max_findings:
            raise AppException(
                413,
                "scanner_finding_limit_exceeded",
                "Static analysis produced more findings than the configured limit.",
            )

        scanner_status = [
            {
                "name": result.name,
                "status": result.status,
                "finding_count": len(result.findings),
                **({"message": result.message} if result.message else {}),
            }
            for result in scanner_results
        ]
        with session_factory.begin() as session:
            job = session.get(AnalysisJob, job_id)
            if job is None or job.status != "running":
                raise AppException(409, "analysis_job_changed", "Analysis job is no longer active.")
            session.execute(
                delete(SecurityFinding).where(SecurityFinding.repository_id == repository_id)
            )
            session.execute(delete(BugFinding).where(BugFinding.repository_id == repository_id))
            for finding in findings:
                common = {
                    "repository_id": repository_id,
                    "analysis_job_id": job_id,
                    "source": "scanner",
                    "rule_id": finding.rule_id,
                    "severity": finding.severity,
                    "status": "open",
                    "title": finding.title,
                    "description": finding.description,
                    "file_path": finding.file_path,
                    "line_number": finding.line_number,
                    "evidence": finding.evidence,
                    "remediation": finding.remediation,
                    "confidence": finding.confidence,
                }
                if finding.kind == "security":
                    session.add(SecurityFinding(**common))
                else:
                    session.add(BugFinding(**common))
            job.status = "completed"
            job.progress = 100
            job.error_message = None
            job.scanner_status = scanner_status
            job.completed_at = utc_now()
    except Exception as exc:
        error_message = (
            exc.message
            if isinstance(exc, AppException)
            else "Static analysis failed due to an internal error."
        )
        with session_factory() as session:
            job = session.get(AnalysisJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = error_message
                job.completed_at = utc_now()
                session.commit()
        logger.error(
            "Repository static analysis failed",
            extra={"error_type": type(exc).__name__},
        )

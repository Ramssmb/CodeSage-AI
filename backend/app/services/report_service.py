import json
import re
from datetime import UTC, datetime
from html import escape
from io import BytesIO
from typing import Any
from uuid import UUID

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import Repository
from app.models.workflows import CodeReview, GeneratedTest, ReviewFinding


def _count(session: Session, statement) -> int:
    return int(session.scalar(statement) or 0)


def _finding_record(finding: SecurityFinding | BugFinding, kind: str) -> dict[str, Any]:
    return {
        "id": str(finding.id),
        "kind": kind,
        "source": finding.source,
        "rule_id": finding.rule_id,
        "severity": finding.severity,
        "status": finding.status,
        "title": finding.title,
        "description": finding.description,
        "file_path": finding.file_path,
        "line_number": finding.line_number,
        "evidence": finding.evidence,
        "remediation": finding.remediation,
        "confidence": finding.confidence,
        "created_at": finding.created_at.isoformat(),
    }


def build_report_content(
    session: Session,
    repository: Repository,
    user_id: UUID,
    settings: Settings,
) -> dict[str, Any]:
    review_query = select(CodeReview).where(
        CodeReview.repository_id == repository.id,
        CodeReview.requested_by_id == user_id,
    )
    test_query = select(GeneratedTest).where(
        GeneratedTest.repository_id == repository.id,
        GeneratedTest.requested_by_id == user_id,
    )
    count_queries = (
        select(func.count())
        .select_from(RepositoryFile)
        .where(RepositoryFile.repository_id == repository.id),
        select(func.count())
        .select_from(SecurityFinding)
        .where(SecurityFinding.repository_id == repository.id),
        select(func.count())
        .select_from(BugFinding)
        .where(BugFinding.repository_id == repository.id),
        select(func.count()).select_from(review_query.subquery()),
        select(func.count())
        .select_from(ReviewFinding)
        .join(CodeReview, CodeReview.id == ReviewFinding.review_id)
        .where(
            CodeReview.repository_id == repository.id,
            CodeReview.requested_by_id == user_id,
        ),
        select(func.count()).select_from(test_query.subquery()),
    )
    if sum(_count(session, query) for query in count_queries) > settings.report_max_records:
        raise AppException(
            413,
            "report_too_large",
            "The repository has too many persisted records for a single report.",
        )

    file_stats = session.execute(
        select(
            func.count(RepositoryFile.id),
            func.count(RepositoryFile.line_count),
            func.sum(RepositoryFile.line_count),
        ).where(RepositoryFile.repository_id == repository.id)
    ).one()
    file_count, measured_file_count, line_sum = file_stats
    languages = session.execute(
        select(RepositoryFile.language, func.count(RepositoryFile.id))
        .where(
            RepositoryFile.repository_id == repository.id,
            RepositoryFile.language.is_not(None),
        )
        .group_by(RepositoryFile.language)
        .order_by(func.count(RepositoryFile.id).desc(), RepositoryFile.language)
    )
    commits = list(
        session.scalars(
            select(RepositoryFile.commit_sha)
            .where(RepositoryFile.repository_id == repository.id)
            .distinct()
            .limit(2)
        )
    )
    revision = commits[0] if len(commits) == 1 else None
    if revision is None and not commits and repository.recent_commits:
        first_commit = repository.recent_commits[0]
        revision = first_commit.get("sha") if isinstance(first_commit, dict) else None

    latest_analysis = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository.id,
            AnalysisJob.job_type == "analysis",
        )
        .order_by(AnalysisJob.created_at.desc(), AnalysisJob.id)
        .limit(1)
    )
    security_findings = list(
        session.scalars(
            select(SecurityFinding)
            .where(SecurityFinding.repository_id == repository.id)
            .order_by(SecurityFinding.severity, SecurityFinding.created_at)
        )
    )
    bug_findings = list(
        session.scalars(
            select(BugFinding)
            .where(BugFinding.repository_id == repository.id)
            .order_by(BugFinding.severity, BugFinding.created_at)
        )
    )
    reviews = list(
        session.scalars(review_query.order_by(CodeReview.created_at.desc(), CodeReview.id))
    )
    review_findings = list(
        session.scalars(
            select(ReviewFinding)
            .join(CodeReview, CodeReview.id == ReviewFinding.review_id)
            .where(
                CodeReview.repository_id == repository.id,
                CodeReview.requested_by_id == user_id,
            )
            .order_by(ReviewFinding.created_at, ReviewFinding.id)
        )
    )
    tests = list(session.scalars(test_query.order_by(GeneratedTest.created_at, GeneratedTest.id)))
    review_findings_by_review: dict[UUID, list[dict[str, Any]]] = {}
    for finding in review_findings:
        review_findings_by_review.setdefault(finding.review_id, []).append(
            {
                "id": str(finding.id),
                "title": finding.title,
                "category": finding.category,
                "severity": finding.severity,
                "confidence": finding.confidence,
                "file_path": finding.file_path,
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "explanation": finding.explanation,
                "evidence": finding.evidence,
                "why_it_matters": finding.why_it_matters,
                "suggested_fix": finding.suggested_fix,
                "code_example": finding.code_example,
                "source": finding.source,
                "validation_status": finding.validation_status,
            }
        )

    generated_at = datetime.now(UTC)
    content = {
        "report_scope": (
            "Persisted repository metadata, current ingested file metadata, all saved scanner "
            "and AI findings, and only the requesting user's repository review and test records."
        ),
        "generated_at": generated_at.isoformat(),
        "repository": {
            "id": str(repository.id),
            "full_name": repository.full_name,
            "url": repository.url,
            "default_branch": repository.default_branch,
            "revision": revision,
        },
        "analysis": {
            "status": latest_analysis.status if latest_analysis else "not_started",
            "completed_at": latest_analysis.completed_at.isoformat()
            if latest_analysis and latest_analysis.completed_at
            else None,
            "scanner_status": latest_analysis.scanner_status if latest_analysis else [],
            "file_count": int(file_count or 0),
            "line_count": int(line_sum or 0) if measured_file_count == file_count else None,
            "measured_line_count": int(line_sum or 0),
            "files_with_line_counts": int(measured_file_count or 0),
            "language_distribution": [
                {"language": language, "file_count": int(count)} for language, count in languages
            ],
        },
        "security_findings": [
            _finding_record(finding, "security") for finding in security_findings
        ],
        "bug_findings": [_finding_record(finding, "bug") for finding in bug_findings],
        "reviews": [
            {
                "id": str(review.id),
                "target_ref": review.target_ref,
                "target_type": review.target_type,
                "language": review.language,
                "status": review.status,
                "summary": review.summary,
                "model": review.model,
                "created_at": review.created_at.isoformat(),
                "findings": review_findings_by_review.get(review.id, []),
            }
            for review in reviews
        ],
        "generated_tests": [
            {
                "id": str(test.id),
                "target_file": test.target_file,
                "target_symbol": test.target_symbol,
                "framework": test.framework,
                "test_code": test.test_code,
                "explanation": test.explanation,
                "test_cases": test.test_cases,
                "uncovered_cases": test.uncovered_cases,
                "source_hash": test.source_hash,
                "status": test.status,
                "execution_status": "not_executed",
                "created_at": test.created_at.isoformat(),
            }
            for test in tests
        ],
        "limitations": [
            "Persisted analysis results may not match the repository's current GitHub revision.",
            "Generated pytest drafts are previews and have not been executed.",
            "AI-generated findings are potential issues, not confirmed defects.",
        ],
    }
    encoded = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    if len(encoded) > settings.report_max_bytes:
        raise AppException(
            413, "report_too_large", "The generated report exceeds the configured size limit."
        )
    return content


def render_pdf_report(content: dict[str, Any], max_bytes: int) -> bytes:
    output = BytesIO()
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ReportTitle", parent=styles["Title"], alignment=TA_CENTER))
    styles.add(
        ParagraphStyle(
            name="ReportH2", parent=styles["Heading2"], textColor=colors.HexColor("#263b52")
        )
    )
    styles.add(
        ParagraphStyle(name="ReportCode", parent=styles["Code"], fontName="Courier", fontSize=7)
    )
    story = [
        Paragraph("RepoSage Repository Analysis Report", styles["ReportTitle"]),
        Spacer(1, 0.2 * inch),
        Paragraph(f"Generated: {escape(str(content.get('generated_at', '')))}", styles["BodyText"]),
    ]
    repository = content.get("repository", {})
    if isinstance(repository, dict):
        story.extend(
            [
                Paragraph(
                    escape(str(repository.get("full_name", "Repository"))), styles["Heading1"]
                ),
                Paragraph(f"URL: {escape(str(repository.get('url', '')))}", styles["BodyText"]),
                Paragraph(
                    f"Default branch: {escape(str(repository.get('default_branch') or 'Unknown'))}",
                    styles["BodyText"],
                ),
                Paragraph(
                    f"Revision: {escape(str(repository.get('revision') or 'Unknown / multiple'))}",
                    styles["BodyText"],
                ),
            ]
        )

    analysis = content.get("analysis", {})
    if isinstance(analysis, dict):
        reported_lines = (
            analysis.get("line_count")
            if analysis.get("line_count") is not None
            else "partially measured"
        )
        story.extend(
            [
                Spacer(1, 0.15 * inch),
                Paragraph("Analysis summary", styles["ReportH2"]),
                Paragraph(
                    escape(
                        f"Status: {analysis.get('status')}; files: {analysis.get('file_count')}; "
                        f"lines: {reported_lines}"
                    ),
                    styles["BodyText"],
                ),
            ]
        )
        for language in analysis.get("language_distribution", []):
            story.append(
                Paragraph(
                    escape(f"{language.get('language')}: {language.get('file_count')} files"),
                    styles["BodyText"],
                )
            )

    for key, title in (
        ("security_findings", "Security findings"),
        ("bug_findings", "Bug analysis findings"),
    ):
        records = content.get(key, [])
        story.extend([Spacer(1, 0.15 * inch), Paragraph(title, styles["ReportH2"])])
        if not records:
            story.append(Paragraph("No persisted findings.", styles["BodyText"]))
        for finding in records:
            if not isinstance(finding, dict):
                continue
            fields = [
                f"{finding.get('severity', 'unknown').upper()} — {finding.get('title', '')}",
                (
                    f"Source: {finding.get('source', '')}; "
                    f"file: {finding.get('file_path') or 'not specified'}"
                ),
                (
                    f"Line: {finding.get('line_number') or 'not specified'}; "
                    f"status: {finding.get('status', '')}"
                ),
                str(finding.get("description") or ""),
                f"Evidence: {finding.get('evidence') or 'not recorded'}",
                f"Remediation: {finding.get('remediation') or 'not recorded'}",
            ]
            story.append(
                KeepTogether(
                    [Paragraph(escape(field), styles["BodyText"]) for field in fields]
                    + [Spacer(1, 0.1 * inch)]
                )
            )

    story.extend([PageBreak(), Paragraph("Code reviews", styles["ReportH2"])])
    reviews = content.get("reviews", [])
    if not reviews:
        story.append(
            Paragraph("No user-owned repository reviews are persisted.", styles["BodyText"])
        )
    for review in reviews:
        if not isinstance(review, dict):
            continue
        story.append(
            Paragraph(
                escape(
                    f"{review.get('target_type')}: {review.get('target_ref')} "
                    f"({review.get('status')})"
                ),
                styles["Heading3"],
            )
        )
        story.append(Paragraph(escape(str(review.get("summary") or "")), styles["BodyText"]))
        for finding in review.get("findings", []):
            if isinstance(finding, dict):
                story.append(
                    Paragraph(
                        escape(
                            f"{finding.get('severity')} {finding.get('title')} — "
                            f"{finding.get('file_path')}:{finding.get('start_line')}-"
                            f"{finding.get('end_line')}"
                        ),
                        styles["BodyText"],
                    )
                )
                story.append(
                    Paragraph(escape(str(finding.get("suggested_fix") or "")), styles["BodyText"])
                )

    story.extend([Spacer(1, 0.2 * inch), Paragraph("Generated pytest drafts", styles["ReportH2"])])
    tests = content.get("generated_tests", [])
    if not tests:
        story.append(Paragraph("No user-owned pytest drafts are persisted.", styles["BodyText"]))
    for test in tests:
        if not isinstance(test, dict):
            continue
        story.append(
            Paragraph(
                escape(f"{test.get('target_file')} — {test.get('target_symbol')} (not executed)"),
                styles["Heading3"],
            )
        )
        story.append(Paragraph(escape(str(test.get("explanation") or "")), styles["BodyText"]))
        code = str(test.get("test_code") or "")
        for line in code.splitlines():
            story.append(Paragraph(escape(line) or "&#160;", styles["ReportCode"]))

    story.extend([Spacer(1, 0.2 * inch), Paragraph("Scope and limitations", styles["ReportH2"])])
    story.append(Paragraph(escape(str(content.get("report_scope", ""))), styles["BodyText"]))
    for limitation in content.get("limitations", []):
        story.append(Paragraph(f"• {escape(str(limitation))}", styles["BodyText"]))
    document = SimpleDocTemplate(
        output,
        pagesize=letter,
        rightMargin=0.65 * inch,
        leftMargin=0.65 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title="RepoSage Repository Analysis Report",
        author="RepoSage",
    )
    document.build(story)
    pdf = output.getvalue()
    if len(pdf) > max_bytes:
        raise AppException(
            413, "report_too_large", "The generated PDF exceeds the configured size limit."
        )
    return pdf


def safe_report_filename(repository_name: str, report_id: UUID, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", repository_name).strip("-.")[:80] or "repository"
    return f"reposage-{slug}-{report_id}.{extension}"

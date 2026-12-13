from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_github_client
from app.core.config import Settings
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.users import RepositoryMembership, User
from app.models.workflows import CodeReview, GeneratedTest, ReviewFinding
from app.schemas.reviews import (
    CodeReviewPage,
    CodeReviewRead,
    CodeReviewRequest,
    ExecutionUnavailable,
    GeneratedTestPage,
    GeneratedTestRead,
    GenerateTestsRequest,
    RepositorySourceRead,
    ReviewFindingRead,
)
from app.services.github_service import GitHubClient
from app.services.repository_service import get_authorized_repository
from app.services.review_service import (
    SUPPORTED_REVIEW_LANGUAGES,
    ReviewSource,
    _related_context,
    fetch_repository_source,
    generate_python_tests,
    list_python_symbols,
    run_code_review,
)

router = APIRouter(tags=["review and test generation"])


def _review_read(session: Session, review: CodeReview) -> dict[str, Any]:
    findings = list(
        session.scalars(
            select(ReviewFinding)
            .where(ReviewFinding.review_id == review.id)
            .order_by(ReviewFinding.start_line, ReviewFinding.created_at)
        )
    )
    return {
        "id": review.id,
        "repository_id": review.repository_id,
        "target_ref": review.target_ref,
        "target_type": review.target_type,
        "language": review.language,
        "status": review.status,
        "summary": review.summary,
        "model": review.model,
        "findings": findings,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
    }


def _owned_review(session: Session, review_id: UUID, user_id: UUID) -> CodeReview:
    review = session.scalar(
        select(CodeReview).where(
            CodeReview.id == review_id,
            CodeReview.requested_by_id == user_id,
        )
    )
    if review is None:
        raise AppException(404, "review_not_found", "Code review was not found.")
    if review.repository_id is not None:
        get_authorized_repository(session, review.repository_id, user_id)
    return review


def _owned_test(session: Session, test_id: UUID, user_id: UUID) -> GeneratedTest:
    generated = session.scalar(
        select(GeneratedTest).where(
            GeneratedTest.id == test_id,
            GeneratedTest.requested_by_id == user_id,
        )
    )
    if generated is None:
        raise AppException(404, "generated_test_not_found", "Generated test was not found.")
    get_authorized_repository(session, generated.repository_id, user_id)
    return generated


@router.post(
    "/reviews",
    response_model=CodeReviewRead,
    status_code=201,
    summary="Review a public repository file, section, or supplied snippet",
)
async def create_review(
    payload: CodeReviewRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    github: Annotated[GitHubClient, Depends(get_github_client)],
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    has_repository_id = payload.repository_id is not None
    has_file_path = payload.file_path is not None
    if has_repository_id != has_file_path:
        raise AppException(
            422,
            "review_target_invalid",
            "Repository ID and file path must be provided together.",
        )
    has_repository_target = has_repository_id and has_file_path
    if has_repository_target == (payload.code is not None):
        raise AppException(
            422,
            "review_target_invalid",
            "Provide either a repository file path or a standalone code snippet, not both.",
        )
    if (payload.start_line is None) != (payload.end_line is None):
        raise AppException(
            422, "review_line_range_invalid", "Both start_line and end_line are required together."
        )
    repository_id = payload.repository_id
    if has_repository_target:
        assert repository_id is not None and payload.file_path is not None
        fetched = await fetch_repository_source(
            session, github, repository_id, user.id, payload.file_path, settings
        )
        language = fetched.language
        if payload.language is not None and payload.language != language:
            raise AppException(
                422, "review_language_mismatch", "The requested language does not match the source."
            )
        full_lines = fetched.text.splitlines()
        start_line = payload.start_line or 1
        end_line = payload.end_line or len(full_lines)
        if start_line > end_line or end_line > len(full_lines):
            raise AppException(
                422,
                "review_line_range_invalid",
                "The requested line range is outside the source file.",
            )
        source = ReviewSource(
            path=fetched.path,
            language=language,
            text="\n".join(full_lines[start_line - 1 : end_line]),
            start_line=start_line,
            target_type="file" if payload.start_line is None else "section",
        )
        target_ref = fetched.path
    else:
        if payload.code is None or payload.language not in SUPPORTED_REVIEW_LANGUAGES:
            raise AppException(
                422,
                "review_language_invalid",
                "A supported language is required for a standalone snippet.",
            )
        source_text = payload.code
        if (
            not source_text.strip()
            or "\x00" in source_text
            or len(source_text) > settings.max_review_source_chars
        ):
            raise AppException(
                413, "review_source_too_large", "The submitted code exceeds review limits."
            )
        from app.services.repository_ingestion_service import contains_high_confidence_secret

        if contains_high_confidence_secret(source_text):
            raise AppException(
                422,
                "source_contains_secret",
                "The submitted snippet appears to contain a secret and cannot be sent "
                "for AI processing.",
            )
        start_line = payload.start_line or 1
        source = ReviewSource(
            path="submitted-snippet",
            language=payload.language,
            text=source_text,
            start_line=start_line,
            target_type="snippet",
        )
        if (
            payload.end_line is not None
            and payload.end_line != start_line + len(source_text.splitlines()) - 1
        ):
            raise AppException(
                422,
                "review_line_range_invalid",
                "The supplied line range does not match the snippet length.",
            )
        target_ref = "submitted-snippet"

    review = CodeReview(
        repository_id=repository_id,
        requested_by_id=user.id,
        target_ref=target_ref,
        target_type=source.target_type,
        language=source.language,
        status="pending",
        findings=[],
    )
    session.add(review)
    session.commit()
    session.refresh(review)
    try:
        provider = request.app.state.llm_provider_factory()
        context = (
            await _related_context(
                session,
                repository_id,
                source,
                request.app.state.embedding_provider_factory(),
                request.app.state.vector_store_factory(),
                settings,
            )
            if repository_id is not None
            else []
        )
        await run_code_review(
            session,
            review=review,
            source=source,
            related_context=context,
            provider=provider,
            settings=settings,
        )
    except AppException:
        review.status = "failed"
        session.commit()
        raise
    session.refresh(review)
    return _review_read(session, review)


@router.get("/reviews", response_model=CodeReviewPage, summary="List the current user's reviews")
def list_reviews(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    repository_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    membership_join = and_(
        RepositoryMembership.repository_id == CodeReview.repository_id,
        RepositoryMembership.user_id == user.id,
    )
    query = (
        select(CodeReview)
        .outerjoin(RepositoryMembership, membership_join)
        .where(
            CodeReview.requested_by_id == user.id,
            or_(CodeReview.repository_id.is_(None), RepositoryMembership.user_id.is_not(None)),
        )
    )
    if repository_id is not None:
        get_authorized_repository(session, repository_id, user.id)
        query = query.where(CodeReview.repository_id == repository_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    reviews = list(
        session.scalars(
            query.order_by(CodeReview.created_at.desc(), CodeReview.id).limit(limit).offset(offset)
        )
    )
    return {
        "items": [_review_read(session, review) for review in reviews],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/reviews/{review_id}", response_model=CodeReviewRead, summary="Get an owned review")
def get_review(
    review_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    return _review_read(session, _owned_review(session, review_id, user.id))


@router.get(
    "/reviews/{review_id}/findings",
    response_model=list[ReviewFindingRead],
    summary="List findings from an owned review",
)
def list_review_findings(
    review_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> list[ReviewFinding]:
    _owned_review(session, review_id, user.id)
    return list(
        session.scalars(
            select(ReviewFinding)
            .where(ReviewFinding.review_id == review_id)
            .order_by(ReviewFinding.start_line, ReviewFinding.created_at)
        )
    )


@router.get(
    "/repositories/{repository_id}/source",
    response_model=RepositorySourceRead,
    summary="Fetch a hash-verified public source file for review",
)
async def get_repository_source(
    repository_id: UUID,
    file_path: Annotated[str, Query(min_length=1, max_length=1024)],
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    github: Annotated[GitHubClient, Depends(get_github_client)],
) -> dict[str, str]:
    source = await fetch_repository_source(
        session,
        github,
        repository_id,
        user.id,
        file_path,
        request.app.state.settings,
    )
    return {
        "file_path": source.path,
        "language": source.language,
        "content": source.text,
        "content_hash": source.content_hash,
    }


@router.get(
    "/repositories/{repository_id}/symbols",
    summary="List top-level Python functions and classes for test generation",
)
async def list_repository_symbols(
    repository_id: UUID,
    file_path: Annotated[str, Query(min_length=1, max_length=1024)],
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    github: Annotated[GitHubClient, Depends(get_github_client)],
) -> dict[str, Any]:
    get_authorized_repository(session, repository_id, user.id)
    source = await fetch_repository_source(
        session,
        github,
        repository_id,
        user.id,
        file_path,
        request.app.state.settings,
    )
    if source.language != "Python":
        raise AppException(
            422,
            "test_generation_language_unsupported",
            "Symbol discovery currently supports Python.",
        )
    return {"file_path": source.path, "symbols": list_python_symbols(source.text)}


@router.post(
    "/tests/generate",
    response_model=GeneratedTestRead,
    status_code=201,
    summary="Generate a previewable pytest draft for a Python function or class",
)
async def create_generated_test(
    payload: GenerateTestsRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    github: Annotated[GitHubClient, Depends(get_github_client)],
) -> GeneratedTest:
    settings: Settings = request.app.state.settings
    source = await fetch_repository_source(
        session, github, payload.repository_id, user.id, payload.file_path, settings
    )
    if source.language != "Python":
        raise AppException(
            422,
            "test_generation_language_unsupported",
            "Pytest generation currently supports Python.",
        )
    provider = request.app.state.llm_provider_factory()
    generated = GeneratedTest(
        repository_id=payload.repository_id,
        requested_by_id=user.id,
        target_file=source.path,
        target_symbol=payload.symbol,
        framework="pytest",
        test_code="",
        explanation="",
        test_cases=[],
        uncovered_cases=[],
        model=None,
        source_hash=source.content_hash,
    )
    return await generate_python_tests(
        session=session,
        test_record=generated,
        source=source,
        symbol=payload.symbol,
        provider=provider,
        settings=settings,
    )


@router.get(
    "/tests", response_model=GeneratedTestPage, summary="List the current user's test drafts"
)
def list_generated_tests(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    repository_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    query = (
        select(GeneratedTest)
        .join(
            RepositoryMembership,
            and_(
                RepositoryMembership.repository_id == GeneratedTest.repository_id,
                RepositoryMembership.user_id == user.id,
            ),
        )
        .where(GeneratedTest.requested_by_id == user.id)
    )
    if repository_id is not None:
        get_authorized_repository(session, repository_id, user.id)
        query = query.where(GeneratedTest.repository_id == repository_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = list(
        session.scalars(
            query.order_by(GeneratedTest.created_at.desc(), GeneratedTest.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/tests/{test_id}", response_model=GeneratedTestRead, summary="Get an owned test draft")
def get_generated_test(
    test_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> GeneratedTest:
    return _owned_test(session, test_id, user.id)


@router.get("/tests/{test_id}/download", summary="Download an owned pytest draft")
def download_generated_test(
    test_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    generated = _owned_test(session, test_id, user.id)
    filename = generated.target_file.rsplit("/", 1)[-1].removesuffix(".py") or "tests"
    filename = "".join(char for char in filename if char.isalnum() or char in "-_")[:64]
    return Response(
        content=generated.test_code,
        media_type="text/x-python",
        headers={"Content-Disposition": f'attachment; filename="test_{filename}.py"'},
    )


@router.post(
    "/tests/{test_id}/execute",
    response_model=ExecutionUnavailable,
    status_code=501,
    summary="Test execution is disabled until a secure sandbox is available",
)
def execute_generated_test(
    test_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ExecutionUnavailable:
    _owned_test(session, test_id, user.id)
    return ExecutionUnavailable(
        detail=(
            "Test execution is disabled. RepoSage has not configured a verified isolated sandbox."
        )
    )

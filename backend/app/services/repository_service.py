from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.users import Repository, RepositoryMembership
from app.services.github_service import (
    GitHubClient,
    GitHubRepositoryURL,
    validate_github_repository_url,
)


def _parse_github_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    if not isinstance(value, str):
        raise AppException(
            502, "github_invalid_response", "GitHub returned an invalid repository date."
        )
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AppException(
            502, "github_invalid_response", "GitHub returned an invalid repository date."
        ) from exc


def _metadata_entries(
    branches: list[dict[str, Any]], commits: list[dict[str, Any]]
) -> tuple[list[dict[str, str]], list[dict[str, str | None]]]:
    branch_metadata = []
    for branch in branches:
        name, commit = branch.get("name"), branch.get("commit")
        sha = commit.get("sha") if isinstance(commit, dict) else None
        if isinstance(name, str) and isinstance(sha, str):
            branch_metadata.append({"name": name, "sha": sha})

    commit_metadata = []
    for commit in commits:
        sha, commit_body = commit.get("sha"), commit.get("commit")
        message = commit_body.get("message") if isinstance(commit_body, dict) else None
        author = commit_body.get("author") if isinstance(commit_body, dict) else None
        author_name = author.get("name") if isinstance(author, dict) else None
        author_date = author.get("date") if isinstance(author, dict) else None
        if isinstance(sha, str):
            commit_metadata.append(
                {
                    "sha": sha,
                    "message": message.splitlines()[0] if isinstance(message, str) else None,
                    "author": author_name if isinstance(author_name, str) else None,
                    "date": author_date if isinstance(author_date, str) else None,
                }
            )
    return branch_metadata, commit_metadata


async def register_repository(
    session: Session,
    github: GitHubClient,
    parsed_url: GitHubRepositoryURL,
    user_id: UUID,
) -> tuple[Repository, bool]:
    existing = session.scalar(select(Repository).where(Repository.url == parsed_url.canonical_url))
    if existing is not None:
        if existing.visibility != "public":
            raise AppException(
                403,
                "private_repository_unsupported",
                "Private repositories are unavailable until user authorization is implemented.",
            ) from None
        _ensure_membership(session, existing, user_id)
        return existing, False
    session.rollback()

    metadata = await github.get_repository(parsed_url.owner, parsed_url.repository)
    repository_id = metadata.get("id")
    owner_data = metadata.get("owner")
    api_owner = owner_data.get("login") if isinstance(owner_data, dict) else None
    api_name = metadata.get("name")
    is_private = metadata.get("private")
    if (
        not isinstance(repository_id, int)
        or isinstance(repository_id, bool)
        or repository_id <= 0
        or not isinstance(api_owner, str)
        or not isinstance(api_name, str)
        or not isinstance(is_private, bool)
    ):
        raise AppException(
            502, "github_invalid_response", "GitHub returned invalid repository data."
        )
    if is_private:
        raise AppException(
            403,
            "private_repository_unsupported",
            "Private repositories are unavailable until user authorization is implemented.",
        )

    by_id = session.scalar(select(Repository).where(Repository.github_repo_id == repository_id))
    if by_id is not None:
        if by_id.visibility != "public":
            raise AppException(
                403,
                "private_repository_unsupported",
                "Private repositories are unavailable until user authorization is implemented.",
            )
        _ensure_membership(session, by_id, user_id)
        return by_id, False
    session.rollback()

    try:
        canonical_url = validate_github_repository_url(
            f"https://github.com/{api_owner}/{api_name}"
        ).canonical_url
    except ValueError as exc:
        raise AppException(
            502, "github_invalid_response", "GitHub returned invalid repository names."
        ) from exc

    stars = metadata.get("stargazers_count", 0)
    forks = metadata.get("forks_count", 0)
    if (
        not isinstance(stars, int)
        or isinstance(stars, bool)
        or stars < 0
        or not isinstance(forks, int)
        or isinstance(forks, bool)
        or forks < 0
    ):
        raise AppException(
            502, "github_invalid_response", "GitHub returned invalid repository counts."
        )
    description = metadata.get("description")
    default_branch = metadata.get("default_branch")
    language = metadata.get("language")
    if (
        description is not None
        and not isinstance(description, str)
        or default_branch is not None
        and not isinstance(default_branch, str)
        or language is not None
        and not isinstance(language, str)
    ):
        raise AppException(
            502, "github_invalid_response", "GitHub returned invalid repository metadata."
        )

    branches = await github.get_branches(
        parsed_url.owner, parsed_url.repository, github.settings.max_github_branches
    )
    commits = await github.get_recent_commits(parsed_url.owner, parsed_url.repository)
    branch_metadata, commit_metadata = _metadata_entries(branches, commits)
    repository = Repository(
        github_repo_id=repository_id,
        full_name=f"{api_owner}/{api_name}",
        url=canonical_url,
        description=description,
        default_branch=default_branch,
        primary_language=language,
        stars=stars,
        forks=forks,
        github_updated_at=_parse_github_datetime(metadata.get("updated_at")),
        branches=branch_metadata,
        recent_commits=commit_metadata,
        visibility="public",
    )
    try:
        session.add(repository)
        session.flush()
        session.add(RepositoryMembership(user_id=user_id, repository_id=repository.id))
        session.commit()
        session.refresh(repository)
    except IntegrityError:
        session.rollback()
        duplicate = session.scalar(
            select(Repository).where(Repository.github_repo_id == repository_id)
        )
        if duplicate is not None:
            if duplicate.visibility != "public":
                raise AppException(
                    403,
                    "private_repository_unsupported",
                    "Private repositories are unavailable until user authorization is implemented.",
                ) from None
            _ensure_membership(session, duplicate, user_id)
            return duplicate, False
        raise AppException(
            409, "repository_conflict", "Repository conflicts with an existing record."
        ) from None
    return repository, True


def _ensure_membership(session: Session, repository: Repository, user_id: UUID) -> None:
    membership = session.get(RepositoryMembership, (user_id, repository.id))
    if membership is not None:
        return
    session.add(RepositoryMembership(user_id=user_id, repository_id=repository.id))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        membership = session.get(RepositoryMembership, (user_id, repository.id))
        if membership is None:
            raise AppException(
                409, "repository_membership_conflict", "Repository access could not be recorded."
            ) from None


def get_authorized_repository(session: Session, repository_id: UUID, user_id: UUID) -> Repository:
    repository = session.scalar(
        select(Repository)
        .join(
            RepositoryMembership,
            RepositoryMembership.repository_id == Repository.id,
        )
        .where(
            Repository.id == repository_id,
            RepositoryMembership.user_id == user_id,
            Repository.visibility == "public",
        )
    )
    if repository is None:
        raise AppException(404, "repository_not_found", "Repository was not found.")
    return repository

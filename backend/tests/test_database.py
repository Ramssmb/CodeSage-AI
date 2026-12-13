from uuid import uuid4

from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.database.base import Base
from app.database.session import create_database_engine
from app.models import AnalysisJob, Repository, User


def test_all_application_tables_are_registered(application) -> None:
    expected = {
        "analysis_jobs",
        "analysis_reports",
        "auth_rate_limits",
        "bug_findings",
        "chat_messages",
        "chat_sessions",
        "code_reviews",
        "code_chunks",
        "embedding_cache",
        "generated_tests",
        "repositories",
        "repository_memberships",
        "repository_files",
        "repository_vector_indexes",
        "review_findings",
        "security_findings",
        "revoked_tokens",
        "users",
    }

    assert set(inspect(application.state.engine).get_table_names()) == expected


def test_database_persists_user_repository_and_analysis_job(application) -> None:
    session_factory = application.state.session_factory
    with session_factory() as session:
        user = User(email="dev@example.test", display_name="Developer")
        repository = Repository(
            github_repo_id=1234,
            full_name="example/project",
            url="https://github.com/example/project",
        )
        session.add_all([user, repository])
        session.flush()

        job = AnalysisJob(repository_id=repository.id, requested_by_id=user.id)
        session.add(job)
        session.commit()

        assert session.get(User, user.id).email == "dev@example.test"
        assert session.get(Repository, repository.id).full_name == "example/project"
        assert session.get(AnalysisJob, job.id).status == "queued"


def test_sqlite_enforces_unique_user_email(application) -> None:
    session_factory = application.state.session_factory
    with session_factory() as session:
        session.add_all([User(email="same@example.test"), User(email="same@example.test")])
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
        else:
            raise AssertionError("duplicate email should violate the unique constraint")


def test_model_metadata_has_foreign_keys_and_indexes() -> None:
    assert Base.metadata.tables["analysis_jobs"].c.repository_id.foreign_keys
    assert Base.metadata.tables["security_findings"].indexes
    assert Base.metadata.tables["repositories"].c.github_repo_id.unique
    assert str(Base.metadata.tables["repositories"].c.github_repo_id.type) == "BIGINT"


def test_sqlite_enforces_foreign_keys(application) -> None:
    session_factory = application.state.session_factory
    with session_factory() as session:
        session.add(AnalysisJob(repository_id=uuid4()))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
        else:
            raise AssertionError("an analysis job must reference an existing repository")


def test_only_one_active_processing_job_per_repository(application) -> None:
    with application.state.session_factory() as session:
        repository = Repository(
            github_repo_id=5678,
            full_name="example/processing",
            url="https://github.com/example/processing",
        )
        session.add(repository)
        session.flush()
        active = AnalysisJob(
            repository_id=repository.id,
            job_type="processing",
            status="queued",
        )
        session.add(active)
        session.commit()

        session.add(
            AnalysisJob(
                repository_id=repository.id,
                job_type="processing",
                status="running",
            )
        )
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
        else:
            raise AssertionError("a repository must not have concurrent processing jobs")

        active = session.get(AnalysisJob, active.id)
        active.status = "completed"
        session.add(
            AnalysisJob(
                repository_id=repository.id,
                job_type="processing",
                status="queued",
            )
        )
        session.commit()


def test_postgresql_engine_uses_psycopg_dialect() -> None:
    engine = create_database_engine("postgresql+psycopg://user:pass@localhost/reposage")
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
    finally:
        engine.dispose()

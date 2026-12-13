from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text

from app.core.config import get_settings
from app.database.session import create_database_engine, create_session_factory
from app.models.users import Repository, RepositoryMembership, User


def test_processing_migration_upgrades_and_downgrades(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "migration.db"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    config = Config("alembic.ini")

    try:
        command.upgrade(config, "head")
        engine = create_database_engine(database_url)
        try:
            inspector = inspect(engine)
            assert {
                "code_chunks",
                "embedding_cache",
                "repository_vector_indexes",
            }.issubset(inspector.get_table_names())
            checks = {
                constraint["sqltext"]
                for constraint in inspector.get_check_constraints("analysis_jobs")
            }
            assert any("processing" in check for check in checks)
        finally:
            engine.dispose()

        command.downgrade(config, "f3b5fd23b021")
        engine = create_database_engine(database_url)
        try:
            assert not {
                "code_chunks",
                "embedding_cache",
                "repository_vector_indexes",
            }.intersection(inspect(engine).get_table_names())
            checks = {
                constraint["sqltext"]
                for constraint in inspect(engine).get_check_constraints("analysis_jobs")
            }
            assert all("processing" not in check for check in checks)
        finally:
            engine.dispose()

        command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()


def test_phase7_review_migration_is_reversible(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "phase7-migration.db"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    config = Config("alembic.ini")
    try:
        command.upgrade(config, "head")
        engine = create_database_engine(database_url)
        try:
            inspector = inspect(engine)
            assert "review_findings" in inspector.get_table_names()
            assert {
                "target_type",
                "language",
                "model",
            }.issubset({column["name"] for column in inspector.get_columns("code_reviews")})
            assert {
                "explanation",
                "test_cases",
                "uncovered_cases",
                "model",
                "source_hash",
            }.issubset({column["name"] for column in inspector.get_columns("generated_tests")})
        finally:
            engine.dispose()

        command.downgrade(config, "6f3a2d1b8c40")
        engine = create_database_engine(database_url)
        try:
            inspector = inspect(engine)
            assert "review_findings" not in inspector.get_table_names()
            assert "target_type" not in {
                column["name"] for column in inspector.get_columns("code_reviews")
            }
            assert "source_hash" not in {
                column["name"] for column in inspector.get_columns("generated_tests")
            }
        finally:
            engine.dispose()
        command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()


def test_phase9_migration_only_backfills_explicit_repository_owners(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "phase9-migration.db"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    config = Config("alembic.ini")
    try:
        command.upgrade(config, "48e21d08c5af")
        engine = create_database_engine(database_url)
        try:
            session_factory = create_session_factory(engine)
            with session_factory() as session:
                owner = User(
                    email="known-owner@example.com",
                    password_hash="not-used-by-this-migration-test",
                )
                session.add(owner)
                session.flush()
                owned = Repository(
                    github_repo_id=7001,
                    full_name="octo/owned",
                    url="https://github.com/octo/owned",
                    owner_id=owner.id,
                )
                unowned = Repository(
                    github_repo_id=7002,
                    full_name="octo/unowned",
                    url="https://github.com/octo/unowned",
                )
                session.add_all([owned, unowned])
                session.commit()
                owned_id = owned.id
                unowned_id = unowned.id
                owner_id = owner.id
        finally:
            engine.dispose()

        command.upgrade(config, "head")
        engine = create_database_engine(database_url)
        try:
            session_factory = create_session_factory(engine)
            with session_factory() as session:
                assert session.get(Repository, owned_id) is not None
                assert session.get(Repository, unowned_id) is not None
                memberships = list(session.scalars(select(RepositoryMembership)))
                assert [(item.user_id, item.repository_id) for item in memberships] == [
                    (owner_id, owned_id)
                ]
        finally:
            engine.dispose()

        command.downgrade(config, "48e21d08c5af")
    finally:
        get_settings.cache_clear()


def test_phase9_migration_refuses_duplicate_active_ingestion_without_mutating(
    tmp_path, monkeypatch
) -> None:
    database_path = tmp_path / "duplicate-ingestion.db"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    config = Config("alembic.ini")
    try:
        command.upgrade(config, "48e21d08c5af")
        engine = create_database_engine(database_url)
        try:
            session_factory = create_session_factory(engine)
            with session_factory() as session:
                repository = Repository(
                    github_repo_id=8001,
                    full_name="octo/duplicate-jobs",
                    url="https://github.com/octo/duplicate-jobs",
                )
                session.add(repository)
                session.flush()
                session.execute(
                    text(
                        "INSERT INTO analysis_jobs (id, repository_id, job_type, status) "
                        "VALUES (:id, :repository_id, 'ingestion', :status)"
                    ),
                    [
                        {
                            "id": uuid4().hex,
                            "repository_id": repository.id.hex,
                            "status": "queued",
                        },
                        {
                            "id": uuid4().hex,
                            "repository_id": repository.id.hex,
                            "status": "running",
                        },
                    ],
                )
                session.commit()
        finally:
            engine.dispose()

        with pytest.raises(RuntimeError, match="Resolve duplicate queued/running ingestion jobs"):
            command.upgrade(config, "head")

        engine = create_database_engine(database_url)
        try:
            inspector = inspect(engine)
            assert "repository_memberships" not in inspector.get_table_names()
            session_factory = create_session_factory(engine)
            with session_factory() as session:
                statuses = list(
                    session.scalars(text("SELECT status FROM analysis_jobs ORDER BY status"))
                )
                assert statuses == ["queued", "running"]
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()

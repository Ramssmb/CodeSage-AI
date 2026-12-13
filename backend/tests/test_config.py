import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings


def test_settings_reject_invalid_api_prefix() -> None:
    with pytest.raises(ValidationError, match="API_PREFIX"):
        Settings(_env_file=None, api_prefix="/api/")


def test_production_requires_strong_secret_and_specific_hosts() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            allowed_hosts=["reposage.example"],
        )

    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=SecretStr("short"),
            allowed_hosts=["reposage.example"],
        )

    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=SecretStr("replace-with-a-random-local-value"),
            allowed_hosts=["reposage.example"],
        )

    with pytest.raises(ValidationError, match="Wildcard ALLOWED_HOSTS"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=SecretStr("s" * 32),
            allowed_hosts=["*"],
        )


def test_settings_normalize_log_level_and_hosts() -> None:
    settings = Settings(
        _env_file=None,
        log_level="warning",
        allowed_hosts=[" localhost ", "127.0.0.1"],
    )
    assert settings.log_level == "WARNING"
    assert settings.allowed_hosts == ["localhost", "127.0.0.1"]


def test_environment_example_loads_with_llm_disabled_by_default() -> None:
    settings = Settings(_env_file=".env.example", app_env="test")

    assert settings.llm_provider == "none"
    assert settings.embedding_model == "BAAI/bge-small-en-v1.5"
    assert settings.ruff_enabled is True
    assert settings.bandit_enabled is True
    assert settings.dependency_scanner == "none"

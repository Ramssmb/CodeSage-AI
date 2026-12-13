import pytest

from app.core.config import Settings
from app.core.exceptions import AppException
from app.services.repository_ingestion_service import (
    _file_candidates,
    contains_high_confidence_secret,
    decode_text_content,
    filter_repository_file,
    safe_repository_path,
)


def test_file_filter_supports_sources_and_configuration_files() -> None:
    supported = {
        "src/app.py": "Python",
        "src/core.c": "C",
        "src/math.cpp": "C++",
        "src/Main.java": "Java",
        "web/app.js": "JavaScript",
        "web/app.tsx": "TypeScript",
        "templates/index.html": "HTML",
        "web/site.css": "CSS",
        "schema/query.sql": "SQL",
        "pyproject.toml": "TOML",
        "Dockerfile": "Docker",
        "Dockerfile.dev": "Docker",
        "requirements-dev.txt": "Python requirements",
    }
    assert {path: filter_repository_file(path) for path in supported} == supported


@pytest.mark.parametrize(
    "path",
    [
        ".git/config",
        "node_modules/pkg/index.js",
        "build/app.py",
        "dist/bundle.js",
        "venv/lib/site.py",
        "__pycache__/module.pyc",
        ".pytest_cache/data.json",
        ".env",
        "config/secrets.yaml",
        "keys/id_rsa",
        "src/app.min.js",
        "static/logo.png",
        "dist/app.map",
    ],
)
def test_file_filter_excludes_generated_binary_and_sensitive_paths(path: str) -> None:
    assert filter_repository_file(path) is None


@pytest.mark.parametrize(
    "path",
    ["../secret.py", "/root.py", "src//main.py", "a\\b.py", "x/\x00.py"],
)
def test_unsafe_paths_are_rejected(path: str) -> None:
    assert not safe_repository_path(path)
    assert filter_repository_file(path) is None


def test_text_encoding_is_detected_and_binary_is_rejected() -> None:
    assert decode_text_content("café".encode()) == "café"
    assert decode_text_content("# café\nprint('ok')\n".encode("cp1252")) == (
        "# café\nprint('ok')\n"
    )
    assert decode_text_content(b"\x00\x01\x02") is None


def test_high_confidence_secrets_are_detected() -> None:
    assert contains_high_confidence_secret("token = ghp_" + "A" * 36)
    assert contains_high_confidence_secret("-----BEGIN PRIVATE KEY-----")
    assert not contains_high_confidence_secret("token = example-placeholder")


def test_repository_byte_and_file_count_limits_are_enforced() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        allowed_hosts=["testserver"],
        max_repository_bytes=1_024,
        max_file_bytes=1_024,
        max_repository_files=1,
        max_github_api_response_bytes=10_000,
    )
    entries = [
        {"path": "one.py", "type": "blob", "mode": "100644", "size": 1, "sha": "a" * 40},
        {"path": "two.py", "type": "blob", "mode": "100644", "size": 1, "sha": "b" * 40},
    ]

    with pytest.raises(AppException) as raised:
        _file_candidates(entries, settings)
    assert raised.value.code == "repository_file_limit_exceeded"

    assert (
        _file_candidates(
            [
                {
                    "path": "large.py",
                    "type": "blob",
                    "mode": "100644",
                    "size": 1_025,
                    "sha": "c" * 40,
                }
            ],
            settings,
        )
        == []
    )

    byte_limited = settings.model_copy(update={"max_repository_files": 10})
    with pytest.raises(AppException) as raised:
        _file_candidates(
            [
                {
                    "path": "one.py",
                    "type": "blob",
                    "mode": "100644",
                    "size": 600,
                    "sha": "d" * 40,
                },
                {
                    "path": "two.py",
                    "type": "blob",
                    "mode": "100644",
                    "size": 600,
                    "sha": "e" * 40,
                },
            ],
            byte_limited,
        )
    assert raised.value.code == "repository_size_limit_exceeded"

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "RepoSage API"
    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_prefix: str = "/api"
    database_url: str = "sqlite:///./reposage.db"
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )
    request_max_bytes: int = 1_048_576
    github_token: SecretStr | None = None
    github_timeout_seconds: float = 10.0
    github_max_retries: int = 2
    github_retry_max_delay_seconds: float = 2.0
    max_repository_files: int = 5_000
    max_repository_bytes: int = 20_000_000
    max_file_bytes: int = 512_000
    max_github_api_response_bytes: int = 10_000_000
    max_github_branches: int = 500
    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5", min_length=1, max_length=255)
    embedding_model_version: str = Field(default="v1.5", min_length=1, max_length=64)
    embedding_batch_size: int = 32
    vector_store_path: str = Field(default=".reposage/vectors", min_length=1, max_length=1_024)
    max_chunk_chars: int = 6_000
    chunk_overlap_lines: int = 5
    processing_batch_size: int = 16
    max_processing_concurrency: int = 8
    max_processing_chunks: int = 20_000
    sql_echo: bool = False
    log_level: str = "INFO"
    secret_key: SecretStr = SecretStr("development-only-secret-change-me-32chars")
    auth_access_token_expire_minutes: int = 60
    auth_login_ip_attempts: int = 30
    auth_login_email_attempts: int = 8
    auth_login_rate_window_seconds: int = 900
    auth_registration_ip_attempts: int = 10
    auth_registration_email_attempts: int = 5
    auth_registration_rate_window_seconds: int = 3_600
    report_max_records: int = 10_000
    report_max_bytes: int = 10_485_760
    llm_provider: Literal["none", "openai", "ollama"] = "none"
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_context_max_chars: int = 16_000
    llm_max_tokens: int = 1_500
    max_review_source_chars: int = 30_000
    max_generated_test_source_chars: int = 15_000
    llm_min_relevance_score: float = 0.25
    rag_top_k: int = 8
    llm_input_cost_per_1m_tokens: float | None = None
    llm_output_cost_per_1m_tokens: float | None = None
    ruff_enabled: bool = True
    bandit_enabled: bool = True
    semgrep_enabled: bool = False
    dependency_scanner: Literal["none", "pip-audit"] = "none"
    scan_secrets: bool = True
    scanner_timeout_seconds: float = 120.0
    scanner_max_files: int = 2_000
    scanner_max_findings: int = 5_000

    @field_validator("api_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/") or value == "/" or value.endswith("/"):
            raise ValueError("API_PREFIX must start with '/' and must not end with '/'")
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def validate_allowed_hosts(cls, value: list[str]) -> list[str]:
        hosts = [host.strip() for host in value if host.strip()]
        if not hosts:
            raise ValueError("ALLOWED_HOSTS must contain at least one host")
        return hosts

    @field_validator("request_max_bytes")
    @classmethod
    def validate_request_max_bytes(cls, value: int) -> int:
        if not 1_024 <= value <= 10_485_760:
            raise ValueError("REQUEST_MAX_BYTES must be between 1024 and 10485760")
        return value

    @field_validator("github_timeout_seconds")
    @classmethod
    def validate_github_timeout(cls, value: float) -> float:
        if not 1 <= value <= 60:
            raise ValueError("GITHUB_TIMEOUT_SECONDS must be between 1 and 60")
        return value

    @field_validator("github_max_retries")
    @classmethod
    def validate_github_retries(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("GITHUB_MAX_RETRIES must be between 0 and 5")
        return value

    @field_validator("github_retry_max_delay_seconds")
    @classmethod
    def validate_github_retry_delay(cls, value: float) -> float:
        if not 0 <= value <= 10:
            raise ValueError("GITHUB_RETRY_MAX_DELAY_SECONDS must be between 0 and 10")
        return value

    @field_validator("embedding_model", "embedding_model_version")
    @classmethod
    def normalize_embedding_identifier(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_ingestion_limits(self) -> "Settings":
        if not 1 <= self.max_repository_files <= 50_000:
            raise ValueError("MAX_REPOSITORY_FILES must be between 1 and 50000")
        if self.max_file_bytes < 1 or self.max_repository_bytes < self.max_file_bytes:
            raise ValueError("Repository byte limit must be at least the positive file byte limit")
        if self.max_file_bytes > 2_000_000 or self.max_repository_bytes > 1_000_000_000:
            raise ValueError("File and repository byte limits exceed the supported maximum")
        if self.max_github_api_response_bytes < self.max_file_bytes * 2:
            raise ValueError("MAX_GITHUB_API_RESPONSE_BYTES must be at least twice MAX_FILE_BYTES")
        if not 1 <= self.max_github_api_response_bytes <= 100_000_000:
            raise ValueError("MAX_GITHUB_API_RESPONSE_BYTES must be between 1 and 100000000")
        if not 1 <= self.max_github_branches <= 5_000:
            raise ValueError("MAX_GITHUB_BRANCHES must be between 1 and 5000")
        if not self.embedding_model.strip() or not self.embedding_model_version.strip():
            raise ValueError("Embedding model name and version must not be empty")
        if not 1 <= self.embedding_batch_size <= 256:
            raise ValueError("EMBEDDING_BATCH_SIZE must be between 1 and 256")
        if (
            not self.vector_store_path.strip()
            or "\x00" in self.vector_store_path
            or self.vector_store_path.strip() == "/"
        ):
            raise ValueError("VECTOR_STORE_PATH must be a non-root local path")
        if not 256 <= self.max_chunk_chars <= 50_000:
            raise ValueError("MAX_CHUNK_CHARS must be between 256 and 50000")
        if not 0 <= self.chunk_overlap_lines <= 50:
            raise ValueError("CHUNK_OVERLAP_LINES must be between 0 and 50")
        if not 1 <= self.processing_batch_size <= 128:
            raise ValueError("PROCESSING_BATCH_SIZE must be between 1 and 128")
        if not 1 <= self.max_processing_concurrency <= 32:
            raise ValueError("MAX_PROCESSING_CONCURRENCY must be between 1 and 32")
        if not 1 <= self.max_processing_chunks <= 100_000:
            raise ValueError("MAX_PROCESSING_CHUNKS must be between 1 and 100000")
        if not 5 <= self.auth_access_token_expire_minutes <= 1_440:
            raise ValueError("AUTH_ACCESS_TOKEN_EXPIRE_MINUTES must be between 5 and 1440")
        if not 1 <= self.auth_login_ip_attempts <= 10_000:
            raise ValueError("AUTH_LOGIN_IP_ATTEMPTS must be between 1 and 10000")
        if not 1 <= self.auth_login_email_attempts <= 1_000:
            raise ValueError("AUTH_LOGIN_EMAIL_ATTEMPTS must be between 1 and 1000")
        if not 60 <= self.auth_login_rate_window_seconds <= 86_400:
            raise ValueError("AUTH_LOGIN_RATE_WINDOW_SECONDS must be between 60 and 86400")
        if not 1 <= self.auth_registration_ip_attempts <= 10_000:
            raise ValueError("AUTH_REGISTRATION_IP_ATTEMPTS must be between 1 and 10000")
        if not 1 <= self.auth_registration_email_attempts <= 1_000:
            raise ValueError("AUTH_REGISTRATION_EMAIL_ATTEMPTS must be between 1 and 1000")
        if not 60 <= self.auth_registration_rate_window_seconds <= 86_400:
            raise ValueError("AUTH_REGISTRATION_RATE_WINDOW_SECONDS must be between 60 and 86400")
        if not 1 <= self.report_max_records <= 100_000:
            raise ValueError("REPORT_MAX_RECORDS must be between 1 and 100000")
        if not 10_240 <= self.report_max_bytes <= 100_000_000:
            raise ValueError("REPORT_MAX_BYTES must be between 10240 and 100000000")
        if not 1 <= self.llm_timeout_seconds <= 180:
            raise ValueError("LLM_TIMEOUT_SECONDS must be between 1 and 180")
        if not 0 <= self.llm_max_retries <= 5:
            raise ValueError("LLM_MAX_RETRIES must be between 0 and 5")
        if not 1_000 <= self.llm_context_max_chars <= 100_000:
            raise ValueError("LLM_CONTEXT_MAX_CHARS must be between 1000 and 100000")
        if not 128 <= self.llm_max_tokens <= 16_000:
            raise ValueError("LLM_MAX_TOKENS must be between 128 and 16000")
        if not 1_000 <= self.max_review_source_chars <= 100_000:
            raise ValueError("MAX_REVIEW_SOURCE_CHARS must be between 1000 and 100000")
        if not 1_000 <= self.max_generated_test_source_chars <= 50_000:
            raise ValueError("MAX_GENERATED_TEST_SOURCE_CHARS must be between 1000 and 50000")
        if not 0 <= self.llm_min_relevance_score <= 1:
            raise ValueError("LLM_MIN_RELEVANCE_SCORE must be between 0 and 1")
        if not 1 <= self.rag_top_k <= 25:
            raise ValueError("RAG_TOP_K must be between 1 and 25")
        if not 10 <= self.scanner_timeout_seconds <= 600:
            raise ValueError("SCANNER_TIMEOUT_SECONDS must be between 10 and 600")
        if not 1 <= self.scanner_max_files <= 50_000:
            raise ValueError("SCANNER_MAX_FILES must be between 1 and 50000")
        if not 1 <= self.scanner_max_findings <= 100_000:
            raise ValueError("SCANNER_MAX_FINDINGS must be between 1 and 100000")
        for cost in (
            self.llm_input_cost_per_1m_tokens,
            self.llm_output_cost_per_1m_tokens,
        ):
            if cost is not None and not 0 <= cost <= 100_000:
                raise ValueError("LLM token costs must be between 0 and 100000")
        if self.llm_provider != "none":
            if self.llm_model is None:
                raise ValueError("LLM_MODEL is required when LLM_PROVIDER is configured")
            if self.llm_provider == "openai" and (
                self.llm_api_key is None or not self.llm_api_key.get_secret_value().strip()
            ):
                raise ValueError("LLM_API_KEY is required when LLM_PROVIDER=openai")
        return self

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("LOG_LEVEL must be a standard Python logging level")
        return level

    @field_validator("llm_base_url")
    @classmethod
    def validate_llm_base_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        try:
            parsed = urlsplit(value)
            valid = (
                parsed.scheme in {"http", "https"}
                and bool(parsed.hostname)
                and (parsed.port is None or 1 <= parsed.port <= 65_535)
                and parsed.username is None
                and parsed.password is None
                and not parsed.query
                and not parsed.fragment
            )
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("LLM_BASE_URL must be an HTTP(S) URL without credentials or query.")
        return value

    @field_validator("llm_api_key", mode="before")
    @classmethod
    def normalize_llm_api_key(cls, value: str | SecretStr | None) -> str | SecretStr | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("llm_model")
    @classmethod
    def normalize_llm_model(cls, value: str | None) -> str | None:
        value = value.strip() if value is not None else None
        return value or None

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.app_env == "production":
            secret = self.secret_key.get_secret_value()
            if (
                len(secret) < 32
                or secret == "development-only-secret-change-me-32chars"
                or secret.lower().startswith(("replace-", "change-me"))
            ):
                raise ValueError("Production SECRET_KEY must be at least 32 characters")
            if "*" in self.allowed_hosts:
                raise ValueError("Wildcard ALLOWED_HOSTS is not allowed in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

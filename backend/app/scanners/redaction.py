import re

PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?-----END "
    r"(?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    re.DOTALL,
)
ASSIGNMENT_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|client[_-]?secret)"
    r"(\s*[:=]\s*)(['\"]?)([^'\"\s,;}]+)",
)
BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~-]{12,}")
AWS_PATTERN = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
GITHUB_PATTERN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")


def redact_sensitive_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = PRIVATE_KEY_PATTERN.sub("[REDACTED PRIVATE KEY]", value)
    value = ASSIGNMENT_PATTERN.sub(r"\1\2\3[REDACTED]", value)
    value = BEARER_PATTERN.sub("Bearer [REDACTED]", value)
    value = AWS_PATTERN.sub("[REDACTED_AWS_KEY]", value)
    value = GITHUB_PATTERN.sub("[REDACTED_GITHUB_TOKEN]", value)
    return value[:5_000]

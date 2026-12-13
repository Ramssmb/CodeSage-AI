import re
from pathlib import Path

from app.scanners.base import FindingDraft, ScannerResult
from app.scanners.redaction import redact_sensitive_text

SECRET_PATTERNS = (
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
        "critical",
    ),
    (
        "GITHUB_TOKEN",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "critical",
    ),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "high"),
    (
        "ASSIGNED_CREDENTIAL",
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|client[_-]?secret)"
            r"\s*[:=]\s*['\"]?[A-Za-z0-9._~/+=-]{12,}"
        ),
        "high",
    ),
)


def scan_secrets(root: Path) -> ScannerResult:
    findings: list[FindingDraft] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        relative = path.relative_to(root).as_posix()
        for line_number, line in enumerate(text.splitlines(), start=1):
            for rule_id, pattern, severity in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        FindingDraft(
                            kind="security",
                            scanner="secrets",
                            rule_id=rule_id,
                            severity=severity,
                            title=f"Potential {rule_id.lower().replace('_', ' ')} detected",
                            description=(
                                "A high-confidence secret-like credential pattern was found."
                            ),
                            file_path=relative,
                            line_number=line_number,
                            evidence=redact_sensitive_text(line),
                            remediation=(
                                "Rotate the credential and load it from a "
                                "secret store or environment."
                            ),
                            confidence=0.95 if rule_id in {"PRIVATE_KEY", "GITHUB_TOKEN"} else 0.8,
                        )
                    )
    return ScannerResult(name="secrets", status="completed", findings=tuple(findings))

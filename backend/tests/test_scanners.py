import json
import subprocess
from pathlib import Path

from app.scanners.bandit_scanner import scan_bandit
from app.scanners.dependency_scanner import scan_dependencies
from app.scanners.redaction import redact_sensitive_text
from app.scanners.ruff_scanner import scan_ruff
from app.scanners.secrets import scan_secrets
from app.scanners.semgrep_scanner import scan_semgrep


def test_secret_scanning_and_evidence_redaction(tmp_path: Path) -> None:
    source = tmp_path / "config.py"
    source.write_text(
        'api_key = "super-secret-value-123456"\ngithub_token = ghp_' + "A" * 36 + "\n",
        encoding="utf-8",
    )

    result = scan_secrets(tmp_path)

    assert result.status == "completed"
    assert {finding.rule_id for finding in result.findings}
    assert all(
        finding.evidence is None
        or "[REDACTED]" in finding.evidence
        or "[REDACTED_GITHUB_TOKEN]" in finding.evidence
        for finding in result.findings
    )
    redacted = redact_sensitive_text('password="plaintext-secret-value"')
    assert "plaintext-secret-value" not in redacted
    assert "[REDACTED]" in redacted


def test_ruff_parser_and_missing_tool(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "sample.py").write_text(
        "def broken():\n    return missing_name\n",
        encoding="utf-8",
    )

    def mock_run(command, **kwargs):
        payload = [
            {
                "code": "F821",
                "filename": str(tmp_path / "sample.py"),
                "location": {"row": 2, "column": 12},
                "message": "Undefined name `missing_name`",
            }
        ]
        return subprocess.CompletedProcess(command, 1, json.dumps(payload), "")

    monkeypatch.setattr("app.scanners.ruff_scanner.shutil.which", lambda name: "/usr/bin/ruff")
    monkeypatch.setattr("app.scanners.ruff_scanner.subprocess.run", mock_run)
    result = scan_ruff(tmp_path, 30)

    assert result.status == "completed"
    assert result.findings[0].kind == "bug"
    assert result.findings[0].rule_id == "F821"
    assert result.findings[0].severity == "high"
    assert result.findings[0].line_number == 2

    monkeypatch.setattr("app.scanners.ruff_scanner.shutil.which", lambda name: None)
    unavailable = scan_ruff(tmp_path, 30)
    assert unavailable.status == "skipped"


def test_bandit_parser_redacts_source_evidence(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "unsafe.py").write_text(
        "password = 'super-secret-value'\n",
        encoding="utf-8",
    )
    payload = {
        "results": [
            {
                "test_id": "B105",
                "filename": str(tmp_path / "unsafe.py"),
                "line_number": 1,
                "issue_text": "Hardcoded password string",
                "issue_severity": "LOW",
                "issue_confidence": "MEDIUM",
                "code": "password = 'super-secret-value'",
            }
        ]
    }

    monkeypatch.setattr("app.scanners.bandit_scanner.shutil.which", lambda name: "/usr/bin/bandit")

    def mock_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, json.dumps(payload), "")

    monkeypatch.setattr("app.scanners.bandit_scanner.subprocess.run", mock_run)
    result = scan_bandit(tmp_path, 30)

    assert result.status == "completed"
    assert result.findings[0].kind == "security"
    assert result.findings[0].severity == "low"
    assert "super-secret-value" not in result.findings[0].evidence
    assert "[REDACTED]" in result.findings[0].evidence


def test_semgrep_optional_unavailable_and_parsing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.scanners.semgrep_scanner.shutil.which", lambda name: None)
    unavailable = scan_semgrep(tmp_path, 30)
    assert unavailable.status == "skipped"

    payload = {
        "results": [
            {
                "check_id": "python.lang.security.injection",
                "path": "app.py",
                "start": {"line": 8},
                "extra": {
                    "message": "Unsafe SQL construction",
                    "severity": "ERROR",
                    "lines": 'cursor.execute("select * where id=" + user_id)',
                },
            }
        ]
    }
    monkeypatch.setattr(
        "app.scanners.semgrep_scanner.shutil.which",
        lambda name: "/usr/bin/semgrep",
    )

    def mock_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")

    monkeypatch.setattr("app.scanners.semgrep_scanner.subprocess.run", mock_run)
    result = scan_semgrep(tmp_path, 30)
    assert result.status == "completed"
    assert result.findings[0].severity == "high"
    assert result.findings[0].line_number == 8


def test_dependency_scanner_requires_optional_tool(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "requirements.txt").write_text("django==2.0\n", encoding="utf-8")
    monkeypatch.setattr(
        "app.scanners.dependency_scanner.shutil.which",
        lambda name: None,
    )

    result = scan_dependencies(tmp_path, 30)

    assert result.status == "skipped"
    assert "not installed" in result.message

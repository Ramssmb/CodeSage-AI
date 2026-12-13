import json
import shutil
import subprocess
from pathlib import Path

from app.scanners.base import FindingDraft, ScannerResult
from app.scanners.redaction import redact_sensitive_text


def _severity(value: object) -> str:
    normalized = str(value).upper()
    return {"ERROR": "high", "WARNING": "medium", "INFO": "low"}.get(normalized, "informational")


def scan_semgrep(root: Path, timeout: float) -> ScannerResult:
    executable = shutil.which("semgrep")
    if executable is None:
        return ScannerResult(
            name="semgrep",
            status="skipped",
            message="Semgrep is not installed or is unavailable on PATH.",
        )
    try:
        result = subprocess.run(
            [
                executable,
                "scan",
                "--json",
                "--quiet",
                "--config",
                "p/python",
                "--config",
                "p/security-audit",
                str(root),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=root,
        )
    except subprocess.TimeoutExpired:
        return ScannerResult(name="semgrep", status="failed", message="Semgrep timed out.")
    except OSError:
        return ScannerResult(
            name="semgrep", status="failed", message="Semgrep could not be started."
        )
    if result.returncode not in {0, 1}:
        return ScannerResult(
            name="semgrep", status="failed", message="Semgrep returned a scan error."
        )
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return ScannerResult(
            name="semgrep",
            status="failed",
            message="Semgrep returned malformed JSON.",
        )
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return ScannerResult(
            name="semgrep",
            status="failed",
            message="Semgrep JSON shape was invalid.",
        )
    findings = []
    for item in results:
        if not isinstance(item, dict):
            continue
        check_id = item.get("check_id")
        rule_id = check_id if isinstance(check_id, str) else "SEMGREP"
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        message = extra.get("message")
        if not isinstance(message, str):
            message = "Semgrep reported a security pattern."
        path = item.get("path")
        start = item.get("start") if isinstance(item.get("start"), dict) else {}
        line_number = start.get("line")
        if not isinstance(line_number, int) or line_number < 1:
            line_number = None
        lines = extra.get("lines")
        evidence = redact_sensitive_text(lines if isinstance(lines, str) else None)
        if isinstance(path, str):
            path_object = Path(path)
            if path_object.is_absolute():
                try:
                    path = path_object.relative_to(root).as_posix()
                except ValueError:
                    path = path_object.name
            elif path.startswith(str(root)):
                path = path[len(str(root)) :].lstrip("/")
        findings.append(
            FindingDraft(
                kind="security",
                scanner="semgrep",
                rule_id=rule_id,
                severity=_severity(extra.get("severity")),
                title=message[:255],
                description=message,
                file_path=path if isinstance(path, str) else None,
                line_number=line_number,
                evidence=evidence,
                remediation="Review the matched pattern and use a safer API or input validation.",
                confidence=0.75,
            )
        )
    return ScannerResult(name="semgrep", status="completed", findings=tuple(findings))

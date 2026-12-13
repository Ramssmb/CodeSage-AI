import json
import shutil
import subprocess
from pathlib import Path

from app.scanners.base import FindingDraft, ScannerResult
from app.scanners.redaction import redact_sensitive_text


def _severity(value: object) -> str:
    normalized = str(value).lower()
    return {"high": "high", "medium": "medium", "low": "low"}.get(normalized, "informational")


def _confidence(value: object) -> float:
    normalized = str(value).lower()
    return {"high": 0.95, "medium": 0.75, "low": 0.45}.get(normalized, 0.5)


def scan_bandit(root: Path, timeout: float) -> ScannerResult:
    executable = shutil.which("bandit")
    if executable is None:
        return ScannerResult(
            name="bandit",
            status="skipped",
            message="Bandit is not installed or is unavailable on PATH.",
        )
    try:
        result = subprocess.run(
            [executable, "-r", "-f", "json", str(root)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=root,
        )
    except subprocess.TimeoutExpired:
        return ScannerResult(name="bandit", status="failed", message="Bandit timed out.")
    except OSError:
        return ScannerResult(name="bandit", status="failed", message="Bandit could not be started.")
    if result.returncode not in {0, 1}:
        return ScannerResult(
            name="bandit", status="failed", message="Bandit returned a scan error."
        )
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return ScannerResult(
            name="bandit",
            status="failed",
            message="Bandit returned malformed JSON.",
        )
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return ScannerResult(
            name="bandit", status="failed", message="Bandit JSON shape was invalid."
        )

    findings = []
    for item in results:
        if not isinstance(item, dict):
            continue
        filename = item.get("filename")
        relative = (
            Path(filename).relative_to(root).as_posix()
            if isinstance(filename, str) and Path(filename).is_relative_to(root)
            else str(filename).replace(str(root) + "/", "")
            if isinstance(filename, str)
            else None
        )
        line_number = item.get("line_number")
        if not isinstance(line_number, int) or line_number < 1:
            line_number = None
        rule_id = item.get("test_id")
        if not isinstance(rule_id, str):
            rule_id = "BANDIT"
        title = item.get("issue_text")
        if not isinstance(title, str):
            title = f"Bandit {rule_id} security finding"
        code = item.get("code")
        evidence = redact_sensitive_text(code if isinstance(code, str) else None)
        findings.append(
            FindingDraft(
                kind="security",
                scanner="bandit",
                rule_id=rule_id,
                severity=_severity(item.get("issue_severity")),
                title=title[:255],
                description=(
                    f"Bandit rule {rule_id} reported a "
                    f"{str(item.get('issue_severity') or 'unknown').lower()} severity issue."
                ),
                file_path=relative,
                line_number=line_number,
                evidence=evidence,
                remediation=(
                    "Replace the unsafe pattern with a reviewed, least-privilege alternative."
                ),
                confidence=_confidence(item.get("issue_confidence")),
            )
        )
    return ScannerResult(name="bandit", status="completed", findings=tuple(findings))

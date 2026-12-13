import json
import shutil
import subprocess
from pathlib import Path

from app.scanners.base import FindingDraft, ScannerResult


def _severity(code: str) -> str:
    if code.startswith(("F821", "F822", "F823", "E9")):
        return "high"
    if code.startswith(("B0", "B9", "F6", "F7")):
        return "medium"
    if code.startswith(("E", "F", "B")):
        return "low"
    return "informational"


def scan_ruff(root: Path, timeout: float) -> ScannerResult:
    executable = shutil.which("ruff")
    if executable is None:
        return ScannerResult(
            name="ruff",
            status="skipped",
            message="Ruff is not installed or is unavailable on PATH.",
        )
    command = [executable, "check", "--output-format=json", str(root)]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=root,
        )
    except subprocess.TimeoutExpired:
        return ScannerResult(name="ruff", status="failed", message="Ruff timed out.")
    except OSError:
        return ScannerResult(name="ruff", status="failed", message="Ruff could not be started.")
    if result.returncode not in {0, 1}:
        return ScannerResult(name="ruff", status="failed", message="Ruff returned a scan error.")
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return ScannerResult(
            name="ruff",
            status="failed",
            message="Ruff returned malformed JSON.",
        )
    findings = []
    if not isinstance(payload, list):
        return ScannerResult(name="ruff", status="failed", message="Ruff JSON shape was invalid.")
    for item in payload:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "RUFF")
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        filename = item.get("filename")
        relative = (
            Path(filename).relative_to(root).as_posix()
            if isinstance(filename, str) and Path(filename).is_relative_to(root)
            else (filename if isinstance(filename, str) else None)
        )
        line_number = location.get("row")
        if not isinstance(line_number, int) or line_number < 1:
            line_number = None
        message = item.get("message")
        if not isinstance(message, str):
            message = "Ruff reported a source issue."
        findings.append(
            FindingDraft(
                kind="bug",
                scanner="ruff",
                rule_id=code,
                severity=_severity(code),
                title=f"Ruff {code}",
                description=message,
                file_path=relative,
                line_number=line_number,
                evidence=None,
                remediation="Apply the suggested local fix and add a regression test.",
                confidence=0.85,
            )
        )
    return ScannerResult(name="ruff", status="completed", findings=tuple(findings))

import json
import shutil
import subprocess
from pathlib import Path

from app.scanners.base import FindingDraft, ScannerResult


def scan_dependencies(root: Path, timeout: float) -> ScannerResult:
    executable = shutil.which("pip-audit")
    if executable is None:
        return ScannerResult(
            name="dependencies",
            status="skipped",
            message="The configured pip-audit dependency scanner is not installed.",
        )
    requirement_files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.name.startswith("requirements") and path.suffix.lower() == ".txt"
    )
    if not requirement_files:
        return ScannerResult(
            name="dependencies",
            status="completed",
            findings=(),
            message="No requirements.txt file was available for dependency scanning.",
        )

    findings: list[FindingDraft] = []
    for requirements in requirement_files:
        try:
            result = subprocess.run(
                [
                    executable,
                    "--progress-spinner",
                    "off",
                    "--disable-pip",
                    "--format",
                    "json",
                    "-r",
                    str(requirements),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                cwd=root,
            )
        except subprocess.TimeoutExpired:
            return ScannerResult(
                name="dependencies",
                status="failed",
                message="The dependency vulnerability scanner timed out.",
            )
        except OSError:
            return ScannerResult(
                name="dependencies",
                status="failed",
                message="The dependency vulnerability scanner could not be started.",
            )
        if result.returncode not in {0, 1}:
            return ScannerResult(
                name="dependencies",
                status="failed",
                message="The dependency vulnerability scanner returned a scan error.",
            )
        try:
            payload = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError):
            return ScannerResult(
                name="dependencies",
                status="failed",
                message="The dependency vulnerability scanner returned malformed JSON.",
            )
        dependencies = payload if isinstance(payload, list) else payload.get("dependencies")
        if not isinstance(dependencies, list):
            return ScannerResult(
                name="dependencies",
                status="failed",
                message="Dependency scanner JSON shape was invalid.",
            )
        relative = requirements.relative_to(root).as_posix()
        for dependency in dependencies:
            if not isinstance(dependency, dict):
                continue
            vulns = dependency.get("vulns")
            if not isinstance(vulns, list):
                continue
            name = dependency.get("name")
            version = dependency.get("version")
            name = name if isinstance(name, str) else "unknown"
            version = version if isinstance(version, str) else "unknown"
            for vulnerability in vulns:
                if not isinstance(vulnerability, dict):
                    continue
                vulnerability_id = vulnerability.get("id")
                rule_id = (
                    vulnerability_id if isinstance(vulnerability_id, str) else "DEPENDENCY_CVE"
                )
                fix_versions = vulnerability.get("fix_versions")
                fixed = (
                    ", ".join(str(value) for value in fix_versions)
                    if isinstance(fix_versions, list) and fix_versions
                    else None
                )
                findings.append(
                    FindingDraft(
                        kind="security",
                        scanner="pip-audit",
                        rule_id=rule_id,
                        severity="high",
                        title=f"Known vulnerability in {name} {version}",
                        description=(
                            f"The dependency {name} at version {version} has "
                            f"{rule_id} reported by the vulnerability database."
                        ),
                        file_path=relative,
                        line_number=None,
                        evidence=None,
                        remediation=(
                            f"Upgrade {name} to fixed version {fixed}."
                            if fixed
                            else f"Replace or upgrade {name} and verify the affected version."
                        ),
                        confidence=0.95,
                    )
                )
    return ScannerResult(name="dependencies", status="completed", findings=tuple(findings))

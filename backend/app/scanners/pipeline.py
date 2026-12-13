from pathlib import Path

from app.core.config import Settings
from app.scanners.bandit_scanner import scan_bandit
from app.scanners.base import ScannerResult
from app.scanners.dependency_scanner import scan_dependencies
from app.scanners.ruff_scanner import scan_ruff
from app.scanners.secrets import scan_secrets
from app.scanners.semgrep_scanner import scan_semgrep


class ScannerPipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run(self, root: Path) -> list[ScannerResult]:
        results: list[ScannerResult] = []
        if self.settings.ruff_enabled:
            results.append(scan_ruff(root, self.settings.scanner_timeout_seconds))
        else:
            results.append(
                ScannerResult(name="ruff", status="skipped", message="Ruff scanning is disabled.")
            )
        if self.settings.bandit_enabled:
            results.append(scan_bandit(root, self.settings.scanner_timeout_seconds))
        else:
            results.append(
                ScannerResult(
                    name="bandit", status="skipped", message="Bandit scanning is disabled."
                )
            )
        if self.settings.semgrep_enabled:
            results.append(scan_semgrep(root, self.settings.scanner_timeout_seconds))
        else:
            results.append(
                ScannerResult(
                    name="semgrep",
                    status="skipped",
                    message="Semgrep scanning is disabled.",
                )
            )
        if self.settings.scan_secrets:
            results.append(scan_secrets(root))
        else:
            results.append(
                ScannerResult(
                    name="secrets",
                    status="skipped",
                    message="Secret scanning is disabled.",
                )
            )
        if self.settings.dependency_scanner == "pip-audit":
            results.append(scan_dependencies(root, self.settings.scanner_timeout_seconds))
        else:
            results.append(
                ScannerResult(
                    name="dependencies",
                    status="skipped",
                    message="No external dependency scanner is configured.",
                )
            )
        return results

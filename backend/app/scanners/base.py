from dataclasses import dataclass
from typing import Literal

FindingKind = Literal["bug", "security"]
FindingSeverity = Literal["critical", "high", "medium", "low", "informational"]


@dataclass(frozen=True)
class FindingDraft:
    kind: FindingKind
    scanner: str
    rule_id: str
    severity: FindingSeverity
    title: str
    description: str
    file_path: str | None
    line_number: int | None
    evidence: str | None
    remediation: str | None
    confidence: float


@dataclass(frozen=True)
class ScannerResult:
    name: str
    status: Literal["completed", "skipped", "failed"]
    findings: tuple[FindingDraft, ...] = ()
    message: str | None = None

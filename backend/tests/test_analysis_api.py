import base64
import hashlib
import uuid

import httpx

from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.users import Repository, RepositoryMembership
from app.scanners.base import FindingDraft, ScannerResult

COMMIT = "a" * 40
BLOB = "b" * 40
SOURCE = b"import pickle\nvalue = pickle.loads(input())\n"


class FakeScannerPipeline:
    def run(self, root):
        finding = FindingDraft(
            kind="security",
            scanner="bandit",
            rule_id="B301",
            severity="high",
            title="Unsafe deserialization",
            description="pickle.loads can deserialize attacker-controlled data.",
            file_path="src/unsafe.py",
            line_number=2,
            evidence="value = pickle.loads(input())",
            remediation="Use a signed or non-pickle serialization format.",
            confidence=0.95,
        )
        bug = FindingDraft(
            kind="bug",
            scanner="ruff",
            rule_id="F821",
            severity="high",
            title="Ruff F821",
            description="Undefined name `missing_name`",
            file_path="src/unsafe.py",
            line_number=3,
            evidence=None,
            remediation="Define or import the referenced name.",
            confidence=0.85,
        )
        return [
            ScannerResult(name="ruff", status="completed", findings=(bug,)),
            ScannerResult(name="bandit", status="completed", findings=(finding,)),
            ScannerResult(name="semgrep", status="skipped", message="Semgrep is disabled."),
        ]


def _seed_repository(application, user_id: uuid.UUID) -> uuid.UUID:
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/analysis-demo",
                url="https://github.com/octo/analysis-demo",
                default_branch="main",
                visibility="public",
            )
        )
        session.flush()
        session.add(RepositoryMembership(user_id=user_id, repository_id=repository_id))
        session.add(
            AnalysisJob(
                repository_id=repository_id,
                job_type="ingestion",
                status="completed",
                progress=100,
            )
        )
        session.add(
            RepositoryFile(
                repository_id=repository_id,
                commit_sha=COMMIT,
                path="src/unsafe.py",
                blob_sha=BLOB,
                size_bytes=len(SOURCE),
                language="Python",
                line_count=2,
                content_hash=hashlib.sha256(SOURCE).hexdigest(),
            )
        )
        session.commit()
    return repository_id


def _configure_github(application) -> None:
    settings = application.state.settings

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(SOURCE).decode(),
            },
        )

    application.state.github_client_factory = lambda: httpx_GitHubClient(settings, handler)


def httpx_GitHubClient(settings, handler):
    from app.services.github_service import GitHubClient

    return GitHubClient(settings, transport=httpx.MockTransport(handler))


def test_analysis_job_persists_normalized_findings(application, authenticated_client) -> None:
    client = authenticated_client
    repository_id = _seed_repository(application, client.authenticated_user_id)
    _configure_github(application)
    application.state.scanner_pipeline_factory = FakeScannerPipeline

    queued = client.post(f"/api/repositories/{repository_id}/analyze")

    assert queued.status_code == 202
    assert queued.json()["job_type"] == "analysis"
    status = client.get(f"/api/repositories/{repository_id}/analysis-status")
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert status.json()["progress"] == 100
    assert {item["name"] for item in status.json()["scanner_status"]} == {
        "ruff",
        "bandit",
        "semgrep",
    }

    findings = client.get(f"/api/repositories/{repository_id}/findings")
    assert findings.status_code == 200
    assert findings.json()["total"] == 2
    security = client.get(
        f"/api/repositories/{repository_id}/security-findings",
        params={"severity": "high"},
    )
    assert security.status_code == 200
    assert security.json()["total"] == 1
    assert security.json()["items"][0]["source"] == "scanner"
    assert security.json()["items"][0]["confidence"] == 0.95
    assert security.json()["items"][0]["file_path"] == "src/unsafe.py"

    bugs = client.get(f"/api/repositories/{repository_id}/bug-findings")
    assert bugs.status_code == 200
    assert bugs.json()["total"] == 1
    assert bugs.json()["items"][0]["rule_id"] == "F821"


def test_analysis_requires_completed_ingestion(application, authenticated_client) -> None:
    client = authenticated_client
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=987654,
                full_name="octo/not-ingested",
                url="https://github.com/octo/not-ingested",
                visibility="public",
            )
        )
        session.commit()
        session.add(
            RepositoryMembership(
                user_id=client.authenticated_user_id,
                repository_id=repository_id,
            )
        )
        session.commit()

    response = client.post(f"/api/repositories/{repository_id}/analyze")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "repository_not_ingested"


def test_analysis_source_hash_mismatch_fails_safely(application, authenticated_client) -> None:
    client = authenticated_client
    repository_id = _seed_repository(application, client.authenticated_user_id)
    settings = application.state.settings

    def handler(request: httpx.Request) -> httpx.Response:
        changed_source = b"print('new source')\n"
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(changed_source).decode(),
            },
        )

    application.state.github_client_factory = lambda: httpx_GitHubClient(settings, handler)
    application.state.scanner_pipeline_factory = FakeScannerPipeline

    queued = client.post(f"/api/repositories/{repository_id}/analyze")
    assert queued.status_code == 202
    status = client.get(f"/api/repositories/{repository_id}/analysis-status")

    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert status.json()["error_message"] == (
        "A source file no longer matches the ingested revision."
    )
    assert "new source" not in status.text

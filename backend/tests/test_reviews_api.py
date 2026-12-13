import base64
import hashlib
import json
import uuid

import httpx
from sqlalchemy import select

from app.api.dependencies import get_github_client
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.findings import BugFinding
from app.models.users import Repository, RepositoryMembership
from app.schemas.reviews import LLMReviewResponse
from app.services.github_service import GitHubClient
from app.services.llm_service import LLMCompletion
from app.services.review_service import (
    ReviewSource,
    _validate_review_findings,
    extract_python_target,
)

REPOSITORY_ID = uuid.uuid4()
USER_CODE = "def add(left, right):\n    return left + right\n"


class FakeLLM:
    def __init__(self, content: str) -> None:
        self.content = content
        self.messages = []

    async def complete(self, messages, *, max_tokens):
        self.messages.append(messages)
        return LLMCompletion(self.content, "test", "review-model", 12, 9)


def _register(client, email: str) -> dict:
    return client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    ).json()


def _grant_repository_access(application, account: dict, repository_id: uuid.UUID) -> None:
    with application.state.session_factory() as session:
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(account["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.commit()


def _seed_repository(application, code: str = USER_CODE) -> uuid.UUID:
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/review-demo",
                url="https://github.com/octo/review-demo",
                visibility="public",
                default_branch="main",
            )
        )
        session.flush()
        session.add(
            AnalysisJob(
                repository_id=repository_id,
                job_type="ingestion",
                status="completed",
                progress=100,
            )
        )
        raw = code.encode()
        session.add(
            RepositoryFile(
                repository_id=repository_id,
                commit_sha="a" * 40,
                path="src/math_ops.py",
                blob_sha="b" * 40,
                size_bytes=len(raw),
                language="Python",
                line_count=len(code.splitlines()),
                content_hash=hashlib.sha256(raw).hexdigest(),
            )
        )
        session.commit()

    settings = application.state.settings

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.github.com"
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(code.encode()).decode(),
            },
        )

    async def github_dependency():
        client_instance = GitHubClient(
            settings,
            transport=httpx.MockTransport(handler),
            sleep=_no_sleep,
        )
        try:
            yield client_instance
        finally:
            await client_instance.aclose()

    application.dependency_overrides[get_github_client] = github_dependency
    return repository_id


async def _no_sleep(_delay: float) -> None:
    return None


def _review_response(evidence: str = "    return left + right") -> str:
    return json.dumps(
        {
            "summary": "One potential maintainability issue was reviewed.",
            "findings": [
                {
                    "title": "Potential example",
                    "category": "code_quality",
                    "severity": "low",
                    "confidence": 0.61,
                    "start_line": 2,
                    "end_line": 2,
                    "evidence": evidence,
                    "explanation": "A test suggestion for evidence handling.",
                    "why_it_matters": "The example demonstrates validated line references.",
                    "suggested_fix": "Review this source manually.",
                    "code_example": None,
                    "validation_status": "potential",
                }
            ],
        }
    )


def test_review_api_validates_line_evidence_and_scopes_history(application, client) -> None:
    repository_id = _seed_repository(application)
    alice = _register(client, "reviewer@example.com")
    bob = _register(client, "reader@example.com")
    _grant_repository_access(application, alice, repository_id)
    alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}
    llm = FakeLLM(_review_response())
    application.state.llm_provider_factory = lambda: llm

    unauthorized = client.post(
        "/api/reviews",
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )
    assert unauthorized.status_code == 401

    response = client.post(
        "/api/reviews",
        headers=alice_headers,
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["model"] == "review-model"
    assert body["findings"][0]["evidence"] == "    return left + right"
    assert body["findings"][0]["file_path"] == "src/math_ops.py"
    assert body["findings"][0]["source"] == "ai"

    review_id = body["id"]
    assert client.get("/api/reviews", headers=alice_headers).json()["total"] == 1
    assert client.get("/api/reviews", headers=bob_headers).json()["total"] == 0
    assert client.get(f"/api/reviews/{review_id}", headers=bob_headers).status_code == 404
    assert (
        client.get(f"/api/reviews/{review_id}/findings", headers=alice_headers).json()[0][
            "start_line"
        ]
        == 2
    )
    assert llm.messages[0][0]["role"] == "system"
    assert "untrusted data" in llm.messages[0][0]["content"]


def test_review_rejects_traversal_and_drops_invented_evidence(application, client) -> None:
    repository_id = _seed_repository(application)
    auth = _register(client, "review-evidence@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    traversal = client.post(
        "/api/reviews",
        headers=headers,
        json={"repository_id": str(repository_id), "file_path": "../secret.py"},
    )
    assert traversal.status_code == 422

    application.state.llm_provider_factory = lambda: FakeLLM(_review_response("invented code"))
    response = client.post(
        "/api/reviews",
        headers=headers,
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )
    assert response.status_code == 201
    assert response.json()["findings"] == []


def test_review_provider_failure_is_reported_and_recorded(application, client) -> None:
    repository_id = _seed_repository(application)
    auth = _register(client, "review-failure@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    application.state.llm_provider_factory = lambda: FakeLLM("not json")

    response = client.post(
        "/api/reviews",
        headers=headers,
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )

    assert response.status_code == 502
    with application.state.session_factory() as session:
        from sqlalchemy import select

        from app.models.workflows import CodeReview

        review = session.scalar(
            select(CodeReview).where(CodeReview.requested_by_id == uuid.UUID(auth["user"]["id"]))
        )
        assert review is not None
        assert review.status == "failed"


def test_review_merges_matching_static_findings_without_duplicates(application, client) -> None:
    repository_id = _seed_repository(application)
    auth = _register(client, "scanner-review@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    with application.state.session_factory() as session:
        session.add(
            BugFinding(
                repository_id=repository_id,
                source="scanner",
                rule_id="F401",
                severity="low",
                status="open",
                title="Unused local issue",
                description="Static analysis reported a source issue.",
                file_path="src/math_ops.py",
                line_number=2,
                evidence=None,
                remediation="Review the statement.",
                confidence=0.85,
            )
        )
        session.commit()
    application.state.llm_provider_factory = lambda: FakeLLM(_review_response())

    response = client.post(
        "/api/reviews",
        headers=headers,
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )

    assert response.status_code == 201
    findings = response.json()["findings"]
    assert len(findings) == 1
    assert findings[0]["source"] == "scanner"
    assert findings[0]["validation_status"] == "scanner"
    assert findings[0]["evidence"] == "    return left + right"


def test_review_rejects_source_that_no_longer_matches_ingestion(application, client) -> None:
    repository_id = _seed_repository(application)
    auth = _register(client, "hash-review@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    with application.state.session_factory() as session:
        file_record = session.scalar(
            select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
        )
        assert file_record is not None
        file_record.content_hash = "0" * 64
        session.commit()

    response = client.post(
        "/api/reviews",
        headers=headers,
        json={"repository_id": str(repository_id), "file_path": "src/math_ops.py"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "repository_source_changed"


def test_snippet_review_requires_language_and_rejects_ambiguous_targets(
    application, client
) -> None:
    auth = _register(client, "snippet-review@example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    application.state.llm_provider_factory = lambda: FakeLLM(_review_response())

    missing_language = client.post(
        "/api/reviews",
        headers=headers,
        json={"code": USER_CODE},
    )
    assert missing_language.status_code == 422

    both_targets = client.post(
        "/api/reviews",
        headers=headers,
        json={
            "repository_id": str(uuid.uuid4()),
            "file_path": "src/math_ops.py",
            "code": USER_CODE,
            "language": "Python",
        },
    )
    assert both_targets.status_code == 422

    valid = client.post(
        "/api/reviews",
        headers=headers,
        json={"code": USER_CODE, "language": "Python"},
    )
    assert valid.status_code == 201
    assert valid.json()["target_type"] == "snippet"


def test_python_test_generation_preview_download_and_execution_disabled(
    application, client
) -> None:
    source = "def square(value: int) -> int:\n    return value * value\n"
    repository_id = _seed_repository(application, source)
    auth = _register(client, "test-author@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    llm = FakeLLM(
        json.dumps(
            {
                "test_code": (
                    "from src.math_ops import square\n\n"
                    "def test_square_positive_value():\n"
                    "    assert square(3) == 9\n"
                ),
                "explanation": "Checks a typical positive integer input.",
                "test_cases": [{"name": "positive integer", "purpose": "Checks multiplication."}],
                "uncovered_cases": ["Negative integer and zero cases."],
            }
        )
    )
    application.state.llm_provider_factory = lambda: llm

    response = client.post(
        "/api/tests/generate",
        headers=headers,
        json={
            "repository_id": str(repository_id),
            "file_path": "src/math_ops.py",
            "symbol": "square",
        },
    )
    assert response.status_code == 201, response.text
    generated = response.json()
    assert generated["target_symbol"] == "square"
    assert generated["status"] == "draft"
    assert "def test_square_positive_value" in generated["test_code"]
    assert generated["source_hash"] == hashlib.sha256(source.encode()).hexdigest()
    symbols = client.get(
        f"/api/repositories/{repository_id}/symbols",
        headers=headers,
        params={"file_path": "src/math_ops.py"},
    )
    assert symbols.status_code == 200
    assert symbols.json()["symbols"] == [{"name": "square", "kind": "function", "line": 1}]

    test_id = generated["id"]
    assert client.get("/api/tests", headers=headers).json()["total"] == 1
    assert client.get(f"/api/tests/{test_id}", headers=headers).json()["model"] == "review-model"
    download = client.get(f"/api/tests/{test_id}/download", headers=headers)
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/x-python")
    assert "square(3)" in download.text
    other_user = _register(client, "other-test-reader@example.com")
    assert (
        client.get(
            f"/api/tests/{test_id}",
            headers={"Authorization": f"Bearer {other_user['access_token']}"},
        ).status_code
        == 404
    )
    execution = client.post(f"/api/tests/{test_id}/execute", headers=headers)
    assert execution.status_code == 501
    assert "disabled" in execution.json()["detail"].lower()


def test_test_generation_rejects_missing_symbols_and_unsafe_output(application, client) -> None:
    repository_id = _seed_repository(application)
    auth = _register(client, "test-invalid@example.com")
    _grant_repository_access(application, auth, repository_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    application.state.llm_provider_factory = lambda: FakeLLM(
        json.dumps(
            {
                "test_code": "import subprocess\n\ndef test_unsafe():\n    assert True\n",
                "explanation": "unsafe",
                "test_cases": [{"name": "case", "purpose": "case"}],
                "uncovered_cases": [],
            }
        )
    )
    missing = client.post(
        "/api/tests/generate",
        headers=headers,
        json={
            "repository_id": str(repository_id),
            "file_path": "src/math_ops.py",
            "symbol": "missing",
        },
    )
    assert missing.status_code == 404

    response = client.post(
        "/api/tests/generate",
        headers=headers,
        json={
            "repository_id": str(repository_id),
            "file_path": "src/math_ops.py",
            "symbol": "add",
        },
    )
    assert response.status_code == 502


def test_ast_extraction_and_strict_evidence_normalization() -> None:
    code = "def answer():\n    return 42\n"
    extracted, start, end = extract_python_target(code, "answer")
    assert extracted == "def answer():\n    return 42"
    assert (start, end) == (1, 2)

    response = LLMReviewResponse.model_validate_json(_review_response("not source"))
    findings = _validate_review_findings(
        response,
        ReviewSource("sample.py", "Python", code, 1, "file"),
    )
    assert findings == []

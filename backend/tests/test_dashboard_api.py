import uuid

from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import Repository, RepositoryMembership
from app.models.workflows import CodeReview


def _register(client, email: str) -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    )
    assert response.status_code == 201
    return response.json()


def test_dashboard_summary_returns_database_aggregates_and_owner_reviews(
    application, client
) -> None:
    account = _register(client, "dashboard@example.com")
    other_account = _register(client, "other-dashboard@example.com")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/dashboard",
                url="https://github.com/octo/dashboard",
                visibility="public",
                primary_language="Python",
            )
        )
        session.flush()
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(account["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.add_all(
            [
                RepositoryFile(
                    repository_id=repository_id,
                    commit_sha="a" * 40,
                    path="src/app.py",
                    size_bytes=20,
                    language="Python",
                    line_count=2,
                ),
                AnalysisJob(
                    repository_id=repository_id,
                    job_type="analysis",
                    status="completed",
                    progress=100,
                ),
                SecurityFinding(
                    repository_id=repository_id,
                    source="scanner",
                    severity="critical",
                    status="open",
                    title="Critical issue",
                    description="Scanner evidence.",
                    confidence=0.95,
                ),
                BugFinding(
                    repository_id=repository_id,
                    source="scanner",
                    severity="medium",
                    status="open",
                    title="Possible bug",
                    description="Scanner evidence.",
                    confidence=0.8,
                ),
                CodeReview(
                    repository_id=repository_id,
                    requested_by_id=uuid.UUID(account["user"]["id"]),
                    target_ref="src/app.py",
                    target_type="file",
                    language="Python",
                    status="completed",
                    summary="One review.",
                ),
                CodeReview(
                    repository_id=repository_id,
                    requested_by_id=uuid.UUID(other_account["user"]["id"]),
                    target_ref="src/other.py",
                    target_type="file",
                    language="Python",
                    status="completed",
                    summary="Another user's review.",
                ),
            ]
        )
        session.commit()

    response = client.get("/api/dashboard/summary", headers=headers)

    assert response.status_code == 200
    summary = response.json()
    assert summary["total_repositories"] == 1
    assert summary["analyzed_repositories"] == 1
    assert summary["security_findings"] == 1
    assert summary["high_critical_security_findings"] == 1
    assert summary["security_by_severity"]["critical"] == 1
    assert summary["bug_findings"] == 1
    assert summary["bug_by_severity"]["medium"] == 1
    assert summary["language_distribution"] == [{"language": "Python", "count": 1}]
    assert len(summary["recent_reviews"]) == 1
    assert summary["recent_reviews"][0]["target_ref"] == "src/app.py"
    assert summary["recent_jobs"][0]["repository_name"] == "octo/dashboard"


def test_settings_endpoint_is_authenticated_and_does_not_expose_secrets(client) -> None:
    assert client.get("/api/settings").status_code == 401
    account = _register(client, "settings@example.com")
    response = client.get(
        "/api/settings",
        headers={"Authorization": f"Bearer {account['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "llm_provider": "none",
        "llm_configured": False,
        "llm_model": None,
        "reports_available": True,
        "test_execution_available": False,
    }

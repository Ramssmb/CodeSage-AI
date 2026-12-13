from uuid import UUID, uuid4

from app.models.findings import SecurityFinding
from app.models.reports import AnalysisReport
from app.models.users import Repository, RepositoryMembership
from app.models.workflows import ChatMessage, ChatSession, CodeReview, GeneratedTest


def _register(client, email: str) -> tuple[UUID, dict[str, str]]:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    )
    assert response.status_code == 201
    data = response.json()
    return UUID(data["user"]["id"]), {"Authorization": f"Bearer {data['access_token']}"}


def test_repository_membership_is_required_for_all_persisted_repository_resources(
    application, client
) -> None:
    alice_id, alice_headers = _register(client, "workspace-owner@example.com")
    _, bob_headers = _register(client, "other-workspace@example.com")
    repository_id = uuid4()
    chat_id = uuid4()
    review_id = uuid4()
    test_id = uuid4()
    report_id = uuid4()
    with application.state.session_factory() as session:
        repository = Repository(
            id=repository_id,
            github_repo_id=int(repository_id.int % 1_000_000_000),
            full_name="octo/private-workspace",
            url="https://github.com/octo/private-workspace",
            visibility="public",
        )
        session.add(repository)
        session.flush()
        session.add(RepositoryMembership(user_id=alice_id, repository_id=repository_id))
        session.add(
            SecurityFinding(
                repository_id=repository_id,
                source="scanner",
                severity="high",
                status="open",
                title="Saved finding",
                description="Persisted finding for the workspace.",
                confidence=0.9,
            )
        )
        session.add(
            ChatSession(
                id=chat_id,
                repository_id=repository_id,
                user_id=alice_id,
                title="Private workspace conversation",
            )
        )
        session.flush()
        session.add(ChatMessage(session_id=chat_id, role="user", content="Private prompt."))
        session.add(
            CodeReview(
                id=review_id,
                repository_id=repository_id,
                requested_by_id=alice_id,
                target_ref="src/app.py",
                target_type="file",
                language="Python",
                status="completed",
                summary="Private review.",
            )
        )
        session.add(
            GeneratedTest(
                id=test_id,
                repository_id=repository_id,
                requested_by_id=alice_id,
                target_file="src/app.py",
                target_symbol="run",
                framework="pytest",
                test_code="def test_run(): pass",
                explanation="Private test draft.",
                test_cases=[],
                uncovered_cases=[],
                source_hash="a" * 64,
                status="draft",
            )
        )
        session.add(
            AnalysisReport(
                id=report_id,
                repository_id=repository_id,
                requested_by_id=alice_id,
                format="json",
                status="ready",
                content={"repository": {"full_name": "octo/private-workspace"}},
            )
        )
        session.commit()

    repository_path = f"/api/repositories/{repository_id}"
    assert client.get(repository_path, headers=alice_headers).status_code == 200
    assert client.get(f"{repository_path}/findings", headers=alice_headers).json()["total"] == 1
    assert client.get(f"/api/chat/sessions/{chat_id}", headers=alice_headers).status_code == 200
    assert client.get(f"/api/reviews/{review_id}", headers=alice_headers).status_code == 200
    assert client.get(f"/api/tests/{test_id}", headers=alice_headers).status_code == 200
    assert client.get(f"/api/reports/{report_id}", headers=alice_headers).status_code == 200

    assert client.get(repository_path, headers=bob_headers).status_code == 404
    assert client.get(f"{repository_path}/files", headers=bob_headers).status_code == 404
    assert client.get(f"{repository_path}/status", headers=bob_headers).status_code == 404
    assert (
        client.get(f"{repository_path}/processing-status", headers=bob_headers).status_code == 404
    )
    assert client.get(f"{repository_path}/findings", headers=bob_headers).status_code == 404
    assert client.get(f"{repository_path}/chunks", headers=bob_headers).status_code == 404
    assert client.get(f"/api/chat/sessions/{chat_id}", headers=bob_headers).status_code == 404
    assert (
        client.get(f"/api/chat/sessions/{chat_id}/messages", headers=bob_headers).status_code == 404
    )
    assert client.get(f"/api/reviews/{review_id}", headers=bob_headers).status_code == 404
    assert client.get(f"/api/tests/{test_id}", headers=bob_headers).status_code == 404
    assert client.get(f"/api/reports/{report_id}", headers=bob_headers).status_code == 404
    assert client.get(f"/api/reports/{report_id}/download", headers=bob_headers).status_code == 404
    assert client.get("/api/repositories", headers=bob_headers).json()["total"] == 0
    assert client.get("/api/reports", headers=bob_headers).json()["total"] == 0
    dashboard = client.get("/api/dashboard/summary", headers=bob_headers).json()
    assert dashboard["total_repositories"] == 0
    assert dashboard["security_findings"] == 0


def test_registering_existing_public_url_explicitly_adds_workspace_membership(
    application, client
) -> None:
    alice_id, _ = _register(client, "existing-repository-owner@example.com")
    _, bob_headers = _register(client, "existing-repository-registrant@example.com")
    repository_id = uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/shared-public",
                url="https://github.com/octo/shared-public",
            )
        )
        session.flush()
        session.add(RepositoryMembership(user_id=alice_id, repository_id=repository_id))
        session.commit()

    path = f"/api/repositories/{repository_id}"
    assert client.get(path, headers=bob_headers).status_code == 404
    response = client.post(
        "/api/repositories",
        headers=bob_headers,
        json={"url": "https://github.com/octo/shared-public"},
    )
    assert response.status_code == 200
    assert response.json()["id"] == str(repository_id)
    assert client.get(path, headers=bob_headers).status_code == 200

import json
from uuid import UUID, uuid4

from app.models.analysis import RepositoryFile
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import Repository, RepositoryMembership
from app.models.workflows import CodeReview, GeneratedTest, ReviewFinding


def _register(client, email: str) -> tuple[UUID, dict[str, str]]:
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "a-secure-test-password"},
    )
    assert response.status_code == 201
    data = response.json()
    return UUID(data["user"]["id"]), {"Authorization": f"Bearer {data['access_token']}"}


def test_json_and_pdf_reports_use_saved_records_and_safe_downloads(application, client) -> None:
    alice_id, alice_headers = _register(client, "report-owner@example.com")
    bob_id, bob_headers = _register(client, "report-other@example.com")
    repository_id = uuid4()
    with application.state.session_factory() as session:
        repository = Repository(
            id=repository_id,
            github_repo_id=int(repository_id.int % 1_000_000_000),
            full_name="octo/../../safe<report>",
            url="https://github.com/octo/safe-report",
            default_branch="main",
            recent_commits=[{"sha": "c" * 40, "message": "saved commit"}],
        )
        session.add(repository)
        session.flush()
        session.add(RepositoryMembership(user_id=alice_id, repository_id=repository_id))
        session.add(
            RepositoryFile(
                repository_id=repository_id,
                commit_sha="a" * 40,
                path="src/app.py",
                size_bytes=20,
                language="Python",
                line_count=4,
            )
        )
        session.add(
            SecurityFinding(
                repository_id=repository_id,
                source="scanner",
                rule_id="B301",
                severity="high",
                status="open",
                title="Unsafe deserialization",
                description="Untrusted data is deserialized.",
                file_path="src/app.py",
                line_number=2,
                evidence="pickle.loads(value)",
                remediation="Use a safe serialization format.",
                confidence=0.95,
            )
        )
        session.add(
            BugFinding(
                repository_id=repository_id,
                source="ai",
                severity="medium",
                status="open",
                title="Potential bug",
                description="AI-suggested potential issue.",
                file_path="src/app.py",
                line_number=3,
                confidence=0.62,
            )
        )
        review = CodeReview(
            repository_id=repository_id,
            requested_by_id=alice_id,
            target_ref="src/app.py",
            target_type="file",
            language="Python",
            status="completed",
            summary="Review summary.",
        )
        other_review = CodeReview(
            repository_id=repository_id,
            requested_by_id=bob_id,
            target_ref="src/other.py",
            target_type="file",
            language="Python",
            status="completed",
            summary="Must not appear in Alice's report.",
        )
        session.add_all([review, other_review])
        session.flush()
        session.add(
            ReviewFinding(
                review_id=review.id,
                title="Potential issue",
                category="reliability",
                severity="low",
                confidence=0.7,
                file_path="src/app.py",
                start_line=2,
                end_line=3,
                explanation="Potential behavior issue.",
                evidence="return value",
                why_it_matters="May fail for edge cases.",
                suggested_fix="Check the boundary condition.",
                source="ai",
                validation_status="potential",
            )
        )
        session.add(
            GeneratedTest(
                repository_id=repository_id,
                requested_by_id=alice_id,
                target_file="src/app.py",
                target_symbol="run",
                framework="pytest",
                test_code="def test_run():\\n    assert '</script>'",
                explanation="Generated preview.",
                test_cases=[{"name": "normal", "purpose": "normal input"}],
                uncovered_cases=[],
                source_hash="b" * 64,
                status="draft",
            )
        )
        session.commit()

    created = client.post(
        "/api/reports",
        headers=alice_headers,
        json={"repository_id": str(repository_id), "format": "json"},
    )
    assert created.status_code == 201, created.text
    report_id = created.json()["id"]
    report = client.get(f"/api/reports/{report_id}", headers=alice_headers)
    content = report.json()["content"]
    assert content["repository"]["revision"] == "a" * 40
    assert content["analysis"]["file_count"] == 1
    assert content["analysis"]["line_count"] == 4
    assert content["security_findings"][0]["source"] == "scanner"
    assert content["security_findings"][0]["remediation"] == ("Use a safe serialization format.")
    assert content["bug_findings"][0]["source"] == "ai"
    assert content["reviews"][0]["summary"] == "Review summary."
    assert all("Must not appear" not in json.dumps(row) for row in content["reviews"])
    assert content["generated_tests"][0]["execution_status"] == "not_executed"
    assert "not been executed" in " ".join(content["limitations"])

    downloaded = client.get(f"/api/reports/{report_id}/download", headers=alice_headers)
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"].startswith("application/json")
    assert downloaded.headers["content-disposition"].startswith("attachment; filename=")
    assert json.loads(downloaded.content)["repository"]["full_name"] == "octo/../../safe<report>"
    assert "../" not in downloaded.headers["content-disposition"]
    assert client.get(f"/api/reports/{report_id}", headers=bob_headers).status_code == 404
    assert client.get(f"/api/reports/{report_id}/download", headers=bob_headers).status_code == 404

    pdf_report = client.post(
        "/api/reports",
        headers=alice_headers,
        json={"repository_id": str(repository_id), "format": "pdf"},
    )
    pdf_download = client.get(
        f"/api/reports/{pdf_report.json()['id']}/download",
        headers=alice_headers,
    )
    assert pdf_download.status_code == 200
    assert pdf_download.headers["content-type"] == "application/pdf"
    assert pdf_download.content.startswith(b"%PDF-")
    assert b"<script>" not in pdf_download.content


def test_report_generation_enforces_membership_and_empty_records(application, client) -> None:
    owner_id, owner_headers = _register(client, "empty-report-owner@example.com")
    _, outsider_headers = _register(client, "empty-report-outsider@example.com")
    repository_id = uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/empty",
                url="https://github.com/octo/empty",
            )
        )
        session.flush()
        session.add(RepositoryMembership(user_id=owner_id, repository_id=repository_id))
        session.commit()

    report = client.post(
        "/api/reports",
        headers=owner_headers,
        json={"repository_id": str(repository_id), "format": "json"},
    )
    assert report.status_code == 201
    content = client.get(f"/api/reports/{report.json()['id']}", headers=owner_headers).json()[
        "content"
    ]
    assert content["analysis"]["file_count"] == 0
    assert content["analysis"]["line_count"] == 0
    assert content["security_findings"] == []
    assert content["bug_findings"] == []
    assert (
        client.post(
            "/api/reports",
            headers=outsider_headers,
            json={"repository_id": str(repository_id), "format": "json"},
        ).status_code
        == 404
    )

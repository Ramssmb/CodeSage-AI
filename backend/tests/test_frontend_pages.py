import subprocess
import sys
import time
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

FRONTEND_ROOT = Path(__file__).resolve().parents[2] / "frontend"
PROTECTED_PAGES = (
    "pages/1_Overview.py",
    "pages/2_Repositories.py",
    "pages/3_AI_Repository_Chat.py",
    "pages/4_Architecture_Explorer.py",
    "pages/5_Security_Analysis.py",
    "pages/6_Bug_Analysis.py",
    "pages/1_Code_Review.py",
    "pages/2_Pytest_Generation.py",
    "pages/9_Reports.py",
    "pages/10_Settings.py",
)


def test_frontend_package_imports_outside_repository_root(tmp_path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import frontend; "
                "import frontend.components.theme; "
                "import frontend.services.api_client"
            ),
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr


def test_authenticated_navigation_renders_sign_in_page() -> None:
    app = AppTest.from_file(str(FRONTEND_ROOT / "app.py")).run()

    assert not app.exception
    assert any(item.label == "Sign in" for item in app.button)


def test_authentication_page_renders_login_and_registration_forms() -> None:
    app = AppTest.from_file(str(FRONTEND_ROOT / "pages/0_Authentication.py")).run()

    assert not app.exception
    assert len(app.form) == 2
    assert any(item.label == "Email" for item in app.text_input)


def test_registration_callback_stores_session_without_exposing_password(monkeypatch) -> None:
    def register(method, url, **_kwargs):
        return httpx.Response(
            201,
            json={
                "access_token": "test-access-token",
                "expires_in": 3600,
                "user": {"id": "user-id", "email": "user@example.com"},
            },
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "request", register)
    app = AppTest.from_file(str(FRONTEND_ROOT / "pages/0_Authentication.py")).run()
    app.text_input(key="register_email").set_value("new@example.com")
    app.text_input(key="register_password").set_value("a-long-test-password")
    app.button[1].click().run()

    assert app.session_state["access_token"] == "test-access-token"
    assert app.session_state["user"]["email"] == "user@example.com"
    assert app.session_state["register_password"] == ""


def test_login_callback_stores_session_and_clears_password(monkeypatch) -> None:
    def authenticate(method, url, **_kwargs):
        return httpx.Response(
            200,
            json={
                "access_token": "test-access-token",
                "expires_in": 3600,
                "user": {"id": "user-id", "email": "user@example.com"},
            },
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "request", authenticate)
    app = AppTest.from_file(str(FRONTEND_ROOT / "pages/0_Authentication.py")).run()
    app.text_input(key="login_email").set_value("user@example.com")
    app.text_input(key="login_password").set_value("a-long-test-password")
    app.button[0].click().run()

    assert app.session_state["access_token"] == "test-access-token"
    assert app.session_state["login_password"] == ""


def test_registration_switches_to_authenticated_dashboard(monkeypatch) -> None:
    severities = ("critical", "high", "medium", "low", "informational")

    def api_request(method, url, **_kwargs):
        if url.endswith("/auth/register"):
            status, body = (
                201,
                {
                    "access_token": "test-access-token",
                    "expires_in": 3600,
                    "user": {"id": "user-id", "email": "new@example.com"},
                },
            )
        elif url.endswith("/dashboard/summary"):
            status, body = (
                200,
                {
                    "total_repositories": 0,
                    "analyzed_repositories": 0,
                    "security_findings": 0,
                    "security_by_severity": dict.fromkeys(severities, 0),
                    "high_critical_security_findings": 0,
                    "bug_findings": 0,
                    "bug_by_severity": dict.fromkeys(severities, 0),
                    "language_distribution": [],
                    "recent_jobs": [],
                    "recent_reviews": [],
                },
            )
        else:
            status, body = 200, {"items": [], "total": 0}
        return httpx.Response(status, json=body, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", api_request)
    app = AppTest.from_file(str(FRONTEND_ROOT / "app.py")).run()
    app.text_input(key="register_email").set_value("new@example.com")
    app.text_input(key="register_password").set_value("a-long-test-password")
    app.button[1].click().run()

    assert not app.exception
    assert app.session_state["access_token"] == "test-access-token"
    assert any(item.value == "Overview" for item in app.title)


def test_sign_out_clears_user_specific_results() -> None:
    app = AppTest.from_string(
        """
import streamlit as st
from frontend.components.workflow_ui import clear_authenticated_session

if st.button("Sign out"):
    clear_authenticated_session()
"""
    )
    app.session_state["access_token"] = "test-token"
    app.session_state["access_token_expires_at"] = time.time() + 3600
    app.session_state["user"] = {"email": "user@example.com"}
    app.session_state["active_session_id"] = "old-chat"
    app.session_state["current_code_review"] = {"id": "old-review"}
    app.session_state["current_generated_test"] = {"id": "old-test"}
    app.run()
    app.button[0].click().run()

    assert "access_token" not in app.session_state
    assert "active_session_id" not in app.session_state
    assert "current_code_review" not in app.session_state
    assert "current_generated_test" not in app.session_state


def test_protected_pages_show_authentication_required_without_network() -> None:
    for relative_path in PROTECTED_PAGES:
        app = AppTest.from_file(str(FRONTEND_ROOT / relative_path)).run()

        assert not app.exception, relative_path
        assert any("Sign in" in item.value for item in app.warning), relative_path


def test_reports_page_loads_empty_real_api_state(monkeypatch) -> None:
    def api_request(method, url, **_kwargs):
        body = {"items": [], "total": 0, "limit": 100, "offset": 0}
        return httpx.Response(200, json=body, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", api_request)
    app = AppTest.from_file(str(FRONTEND_ROOT / "pages/9_Reports.py"))
    app.session_state["access_token"] = "test-token"
    app.session_state["access_token_expires_at"] = time.time() + 3600
    app.run()

    assert not app.exception
    assert any("No reports have been generated" in item.value for item in app.info)

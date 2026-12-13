import os
from collections.abc import Callable
from typing import Any

import httpx


class ApiError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RepoSageClient:
    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        on_unauthorized: Callable[[], None] | None = None,
        timeout_seconds: float = 60,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.on_unauthorized = on_unauthorized
        self.timeout_seconds = timeout_seconds

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> httpx.Response:
        try:
            response = httpx.request(
                method,
                f"{self.base_url}{path}",
                params=params,
                json=payload,
                headers=self._headers(),
                timeout=self.timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise ApiError("The RepoSage API request timed out.") from None
        except httpx.HTTPError:
            raise ApiError("Could not reach the RepoSage API.") from None
        if response.status_code == 401:
            if self.on_unauthorized is not None:
                self.on_unauthorized()
            raise ApiError(
                "Your session has expired or is no longer authorized. Sign in again.",
                status_code=401,
            )
        if not response.is_success:
            message = "The RepoSage API could not complete the request."
            try:
                error = response.json().get("error", {})
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    message = error["message"]
            except (ValueError, TypeError):
                pass
            raise ApiError(message, status_code=response.status_code)
        return response

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        response = self._request(method, path, params=params, payload=payload)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise ApiError("The RepoSage API returned an invalid response.") from None

    def download(self, path: str) -> bytes:
        return self._request("GET", path).content

    def register(self, email: str, password: str, display_name: str | None) -> dict[str, Any]:
        return self.request(
            "POST",
            "/auth/register",
            payload={"email": email, "password": password, "display_name": display_name},
        )

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/auth/login",
            payload={"email": email, "password": password},
        )

    def current_user(self) -> dict[str, Any]:
        return self.request("GET", "/auth/me")

    def logout(self) -> None:
        self.request("POST", "/auth/logout")

    def dashboard_summary(self) -> dict[str, Any]:
        return self.request("GET", "/dashboard/summary")

    def application_settings(self) -> dict[str, Any]:
        return self.request("GET", "/settings")

    def reports_page(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        return self.request("GET", "/reports", params={"limit": limit, "offset": offset})

    def reports(self) -> list[dict[str, Any]]:
        return self._all_items("/reports")

    def create_report(self, repository_id: str, report_format: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/reports",
            payload={"repository_id": repository_id, "format": report_format},
        )

    def download_report(self, report_id: str) -> bytes:
        return self.download(f"/reports/{report_id}/download")

    def repository_page(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        return self.request(
            "GET",
            "/repositories",
            params={"limit": limit, "offset": offset},
        )

    def _all_items(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        max_items: int = 5_000,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        total: int | None = None
        for offset in range(0, max_items, 100):
            page = self.request(
                "GET",
                path,
                params={"limit": 100, "offset": offset, **(params or {})},
            )
            total = page["total"]
            items.extend(page["items"])
            if len(items) >= total or len(page["items"]) < 100:
                return items[:total]
        if total is not None and total > max_items:
            raise ApiError(
                "This list exceeds the frontend's safe display limit. Narrow the selection first."
            )
        return items

    def repositories(self) -> list[dict[str, Any]]:
        return self._all_items("/repositories")

    def create_repository(self, url: str) -> dict[str, Any]:
        return self.request("POST", "/repositories", payload={"url": url})

    def repository(self, repository_id: str) -> dict[str, Any]:
        return self.request("GET", f"/repositories/{repository_id}")

    def repository_files_page(
        self, repository_id: str, *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        return self.request(
            "GET",
            f"/repositories/{repository_id}/files",
            params={"limit": limit, "offset": offset},
        )

    def repository_files(self, repository_id: str) -> list[dict[str, Any]]:
        return self._all_items(f"/repositories/{repository_id}/files")

    def repository_source(self, repository_id: str, file_path: str) -> dict[str, Any]:
        return self.request(
            "GET",
            f"/repositories/{repository_id}/source",
            params={"file_path": file_path},
        )

    def repository_status(self, repository_id: str) -> dict[str, Any]:
        return self.request("GET", f"/repositories/{repository_id}/status")

    def processing_status(self, repository_id: str) -> dict[str, Any]:
        return self.request("GET", f"/repositories/{repository_id}/processing-status")

    def analysis_status(self, repository_id: str) -> dict[str, Any]:
        return self.request("GET", f"/repositories/{repository_id}/analysis-status")

    def ingest_repository(self, repository_id: str) -> dict[str, Any]:
        return self.request("POST", f"/repositories/{repository_id}/ingest")

    def process_repository(self, repository_id: str) -> dict[str, Any]:
        return self.request("POST", f"/repositories/{repository_id}/process")

    def analyze_repository(self, repository_id: str) -> dict[str, Any]:
        return self.request("POST", f"/repositories/{repository_id}/analyze")

    def repository_findings(
        self,
        repository_id: str,
        kind: str,
        *,
        severity: str | None = None,
        source: str | None = None,
        status: str | None = "open",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if severity:
            params["severity"] = severity
        if source:
            params["source"] = source
        if status:
            params["status"] = status
        endpoint = {
            "security": "security-findings",
            "bug": "bug-findings",
            "all": "findings",
        }[kind]
        return self.request(
            "GET",
            f"/repositories/{repository_id}/{endpoint}",
            params=params,
        )

    def all_repository_findings(
        self,
        repository_id: str,
        kind: str,
        *,
        severity: str | None = None,
        source: str | None = None,
        status: str | None = "open",
        max_items: int = 5_000,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        total: int | None = None
        for offset in range(0, max_items, 100):
            page = self.repository_findings(
                repository_id,
                kind,
                severity=severity,
                source=source,
                status=status,
                limit=100,
                offset=offset,
            )
            total = page["total"]
            items.extend(page["items"])
            if len(items) >= total:
                return items[:total]
        if total is not None and total > max_items:
            raise ApiError(
                "The finding set exceeds the safe display limit. Add filters and reload."
            )
        return items

    def python_symbols(self, repository_id: str, file_path: str) -> list[dict[str, Any]]:
        return self.request(
            "GET",
            f"/repositories/{repository_id}/symbols",
            params={"file_path": file_path},
        )["symbols"]

    def create_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/reviews", payload=payload)

    def review_page(
        self,
        repository_id: str | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if repository_id:
            params["repository_id"] = repository_id
        return self.request("GET", "/reviews", params=params)

    def reviews(self, repository_id: str | None = None) -> list[dict[str, Any]]:
        params = {"repository_id": repository_id} if repository_id else None
        return self._all_items("/reviews", params=params)

    def review(self, review_id: str) -> dict[str, Any]:
        return self.request("GET", f"/reviews/{review_id}")

    def generate_tests(self, repository_id: str, file_path: str, symbol: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/tests/generate",
            payload={
                "repository_id": repository_id,
                "file_path": file_path,
                "symbol": symbol,
            },
        )

    def generated_test_page(
        self,
        repository_id: str | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if repository_id:
            params["repository_id"] = repository_id
        return self.request("GET", "/tests", params=params)

    def generated_tests(self, repository_id: str | None = None) -> list[dict[str, Any]]:
        params = {"repository_id": repository_id} if repository_id else None
        return self._all_items("/tests", params=params)

    def generated_test(self, test_id: str) -> dict[str, Any]:
        return self.request("GET", f"/tests/{test_id}")

    def download_generated_test(self, test_id: str) -> bytes:
        return self.download(f"/tests/{test_id}/download")

    def chat_sessions(self, repository_id: str) -> list[dict[str, Any]]:
        return self.request(
            "GET",
            "/chat/sessions",
            params={"repository_id": repository_id, "limit": 100},
        )["items"]

    def chat_messages(self, session_id: str) -> list[dict[str, Any]]:
        return self.request(
            "GET",
            f"/chat/sessions/{session_id}/messages",
            params={"limit": 100},
        )["items"]

    def send_chat(
        self,
        repository_id: str,
        message: str,
        session_id: str | None,
        level: str,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "repository_id": repository_id,
            "message": message,
            "explanation_level": level,
        }
        if session_id:
            payload["session_id"] = session_id
        return self.request("POST", "/chat", payload=payload)

    def explain_architecture(self, repository_id: str, level: str) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/repositories/{repository_id}/architecture",
            payload={"level": level},
        )


def default_api_url() -> str:
    return os.environ.get("REPOSAGE_API_URL", "http://127.0.0.1:8000/api")

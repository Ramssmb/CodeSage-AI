import time
from typing import Any

import streamlit as st

from frontend.services.api_client import ApiError, RepoSageClient, default_api_url

AUTHENTICATED_STATE_KEYS = (
    "access_token",
    "access_token_expires_at",
    "user",
    "active_session_id",
    "chat_repository_id",
    "architecture_repository_id",
    "architecture_result",
    "repository_architecture_id",
    "repository_architecture_result",
    "current_code_review",
    "review_result_repository_id",
    "current_generated_test",
    "test_result_repository_id",
    "report_download",
    "login_password",
    "register_password",
    "login_error",
)


def clear_authenticated_session(*, expired: bool = False) -> None:
    for key in AUTHENTICATED_STATE_KEYS:
        st.session_state.pop(key, None)
    if expired:
        st.session_state.login_expired = True
    else:
        st.session_state.pop("login_expired", None)


def sign_out() -> None:
    token = st.session_state.get("access_token")
    if token:
        client = RepoSageClient(
            st.session_state.get("api_url", default_api_url()),
            token,
        )
        try:
            client.logout()
            st.session_state.pop("logout_warning", None)
        except ApiError as exc:
            st.session_state.logout_warning = (
                "Local sign-out completed, but server-side token revocation could not be "
                f"confirmed: {exc}"
            )
    clear_authenticated_session()
    st.rerun()


def authenticated_client() -> RepoSageClient:
    if "api_url" not in st.session_state:
        st.session_state.api_url = default_api_url()
    expires_at = st.session_state.get("access_token_expires_at")
    if expires_at is not None and time.time() >= expires_at:
        _expire_session()
    if not st.session_state.get("access_token"):
        st.warning("Sign in to access RepoSage.")
        st.stop()
    return RepoSageClient(
        st.session_state.api_url,
        st.session_state.access_token,
        on_unauthorized=_expire_session,
    )


def _expire_session() -> None:
    clear_authenticated_session(expired=True)
    st.rerun()


def repository_selector(
    client: RepoSageClient,
    *,
    key: str,
) -> dict[str, Any] | None:
    try:
        repositories = client.repositories()
    except ApiError as exc:
        st.error(str(exc))
        st.stop()
    if not repositories:
        st.info("No public repositories are registered yet.")
        return None
    by_id = {repository["id"]: repository for repository in repositories}
    repository_id = st.selectbox(
        "Repository",
        options=list(by_id),
        format_func=lambda value: by_id[value]["full_name"],
        key=key,
    )
    return by_id[repository_id]


def repository_file_selector(
    client: RepoSageClient,
    repository: dict[str, Any],
    *,
    key: str,
    python_only: bool = False,
) -> dict[str, Any] | None:
    try:
        files = client.repository_files(repository["id"])
    except ApiError as exc:
        st.error(str(exc))
        st.stop()
    if python_only:
        files = [item for item in files if item.get("language") == "Python"]
    else:
        supported = {"Python", "C", "C++", "Java", "JavaScript", "TypeScript", "SQL"}
        files = [item for item in files if item.get("language") in supported]
    if not files:
        st.info("No ingested files match the supported languages.")
        return None
    by_path = {item["path"]: item for item in files}
    file_path = st.selectbox(
        "Source file",
        options=list(by_path),
        key=key,
    )
    return by_path[file_path]

import time

import streamlit as st
from frontend.services.api_client import ApiError, RepoSageClient, default_api_url

if "api_url" not in st.session_state:
    st.session_state.api_url = default_api_url()


def _store_session(token_data: dict) -> None:
    st.session_state.access_token = token_data["access_token"]
    st.session_state.access_token_expires_at = time.time() + token_data["expires_in"]
    st.session_state.user = token_data["user"]
    st.session_state.login_error = None
    st.session_state.login_password = ""
    st.session_state.register_password = ""
    st.session_state.pop("logout_warning", None)
    overview_page = st.session_state.get("reposage_overview_page")
    if overview_page is not None:
        st.switch_page(overview_page)
    st.rerun()


def _login() -> None:
    client = RepoSageClient(st.session_state.api_url)
    try:
        token_data = client.login(
            st.session_state.login_email,
            st.session_state.login_password,
        )
    except ApiError as exc:
        st.session_state.login_error = str(exc)
        st.session_state.login_password = ""
        return
    _store_session(token_data)


def _register() -> None:
    client = RepoSageClient(st.session_state.api_url)
    try:
        token_data = client.register(
            st.session_state.register_email,
            st.session_state.register_password,
            st.session_state.display_name or None,
        )
    except ApiError as exc:
        st.session_state.login_error = str(exc)
        st.session_state.register_password = ""
        return
    _store_session(token_data)


st.title("RepoSage")
st.caption("Evidence-based intelligence for public code repositories.")
if st.session_state.pop("login_expired", False):
    st.warning("Your session expired. Sign in again to continue.")
if warning := st.session_state.pop("logout_warning", None):
    st.warning(warning)
if st.session_state.get("login_error"):
    st.error(st.session_state.pop("login_error"))

login_tab, register_tab = st.tabs(["Sign in", "Create account"])
with login_tab:
    with st.form("reposage_sign_in"):
        st.text_input("Email", key="login_email", autocomplete="email")
        st.text_input(
            "Password",
            type="password",
            key="login_password",
            autocomplete="current-password",
        )
        st.form_submit_button("Sign in", type="primary", on_click=_login)
with register_tab:
    with st.form("reposage_register"):
        st.text_input("Display name (optional)", key="display_name")
        st.text_input("Email", key="register_email", autocomplete="email")
        st.text_input(
            "Password (12 characters minimum)",
            type="password",
            key="register_password",
            autocomplete="new-password",
        )
        st.form_submit_button("Create account", type="primary", on_click=_register)

st.caption("Passwords are sent only to the configured RepoSage API and are not saved in the UI.")

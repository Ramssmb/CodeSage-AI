import time

import streamlit as st

from frontend.components.theme import apply_theme
from frontend.components.workflow_ui import sign_out

st.set_page_config(
    page_title="RepoSage",
    page_icon=":material/code:",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "api_url" not in st.session_state:
    from frontend.services.api_client import default_api_url

    st.session_state.api_url = default_api_url()
if "theme_preference" not in st.session_state:
    st.session_state.theme_preference = "Dark"

expires_at = st.session_state.get("access_token_expires_at")
if st.session_state.get("access_token") and expires_at is not None and time.time() >= expires_at:
    st.session_state.access_token = None
    st.session_state.user = None
    st.session_state.access_token_expires_at = None
    st.session_state.login_expired = True

apply_theme()

authenticated = bool(st.session_state.get("access_token"))
protected_visibility = "visible"
authentication_visibility = "hidden" if authenticated else "visible"
overview_page = st.Page(
    "pages/1_Overview.py",
    title="Overview",
    icon=":material/dashboard:",
    default=authenticated,
    visibility=protected_visibility,
)
st.session_state.reposage_overview_page = overview_page

if authenticated:
    with st.sidebar:
        user = st.session_state.get("user") or {}
        st.caption(user.get("display_name") or user.get("email") or "Signed in")
        if st.button("Sign out", key="global_sign_out", use_container_width=True):
            sign_out()

pages = {
    "Workspace": [
        overview_page,
        st.Page(
            "pages/2_Repositories.py",
            title="Repositories",
            icon=":material/folder_open:",
            visibility=protected_visibility,
        ),
    ],
    "AI tools": [
        st.Page(
            "pages/3_AI_Repository_Chat.py",
            title="AI Repository Chat",
            icon=":material/chat:",
            visibility=protected_visibility,
        ),
        st.Page(
            "pages/4_Architecture_Explorer.py",
            title="Architecture Explorer",
            icon=":material/account_tree:",
            visibility=protected_visibility,
        ),
    ],
    "Analysis": [
        st.Page(
            "pages/5_Security_Analysis.py",
            title="Security Analysis",
            icon=":material/gpp_maybe:",
            visibility=protected_visibility,
        ),
        st.Page(
            "pages/6_Bug_Analysis.py",
            title="Bug Analysis",
            icon=":material/bug_report:",
            visibility=protected_visibility,
        ),
        st.Page(
            "pages/1_Code_Review.py",
            title="Code Review",
            icon=":material/rate_review:",
            visibility=protected_visibility,
        ),
        st.Page(
            "pages/2_Pytest_Generation.py",
            title="Test Generation",
            icon=":material/science:",
            visibility=protected_visibility,
        ),
    ],
    "Account": [
        st.Page(
            "pages/0_Authentication.py",
            title="Sign in",
            icon=":material/lock:",
            default=not authenticated,
            visibility=authentication_visibility,
        ),
        st.Page(
            "pages/9_Reports.py",
            title="Reports",
            icon=":material/description:",
            visibility=protected_visibility,
        ),
        st.Page(
            "pages/10_Settings.py",
            title="Settings",
            icon=":material/settings:",
            visibility=protected_visibility,
        ),
    ],
}

navigation = st.navigation(pages, position="sidebar", expanded=True)
navigation.run()

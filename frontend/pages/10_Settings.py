import streamlit as st
from frontend.components.workflow_ui import authenticated_client, sign_out
from frontend.services.api_client import ApiError

st.title("Settings")
st.caption("Account and application preferences.")
client = authenticated_client()

try:
    user = client.current_user()
    settings = client.application_settings()
except ApiError as exc:
    st.error(str(exc))
    st.stop()

st.subheader("Account")
account_columns = st.columns(2)
account_columns[0].text_input("Email", value=user["email"], disabled=True)
account_columns[1].text_input(
    "Display name",
    value=user.get("display_name") or "",
    disabled=True,
)
st.caption(f"Account created: {user['created_at']}")

st.subheader("Appearance")
theme = st.selectbox(
    "Theme preference",
    ["Dark", "Light"],
    key="theme_preference",
    help="This preference applies to the current Streamlit session.",
)
st.caption(f"{theme} theme is active for this session.")

st.subheader("AI provider")
provider_columns = st.columns(3)
provider_columns[0].metric("Provider", settings["llm_provider"].title())
provider_columns[1].metric(
    "Status",
    "Configured" if settings["llm_configured"] else "Not configured",
)
provider_columns[2].metric("Model", settings.get("llm_model") or "Not reported")
st.info(
    "Provider credentials are managed in the backend environment. RepoSage does not return "
    "or display API key values. When using an external provider, reviewed public source excerpts "
    "may be sent to that provider; use local Ollama for local inference."
)
st.caption(f"API endpoint: {client.base_url}")

st.subheader("Session")
st.caption(
    "Access tokens remain in Streamlit server-side session state and are never placed in URLs."
)
if st.button("Sign out", key="settings_sign_out", type="secondary"):
    sign_out()

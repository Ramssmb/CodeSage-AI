from urllib.parse import quote

import streamlit as st
from frontend.components.workflow_ui import authenticated_client, repository_selector
from frontend.services.api_client import ApiError

st.title("AI Repository Chat")
st.caption("Ask questions grounded in code retrieved from the selected repository.")
client = authenticated_client()
repository = repository_selector(client, key="chat_repository")
if repository is None:
    st.stop()
repository_id = repository["id"]
if st.session_state.get("chat_repository_id") != repository_id:
    st.session_state.chat_repository_id = repository_id
    st.session_state.active_session_id = None

try:
    sessions = client.chat_sessions(repository_id)
except ApiError as exc:
    st.error(str(exc))
    st.stop()

session_by_id = {item["id"]: item for item in sessions}
session_options = ["new", *session_by_id]
active_session_id = st.session_state.get("active_session_id")
if active_session_id not in session_options:
    active_session_id = "new"
selected_session_id = st.selectbox(
    "Conversation",
    options=session_options,
    index=session_options.index(active_session_id),
    format_func=lambda value: (
        "New conversation"
        if value == "new"
        else (session_by_id[value]["title"] or "Untitled conversation")
    ),
)
st.session_state.active_session_id = None if selected_session_id == "new" else selected_session_id

level = st.radio(
    "Explanation level",
    ["beginner", "advanced"],
    horizontal=True,
    format_func=lambda value: "Beginner-friendly" if value == "beginner" else "Technical",
)

if selected_session_id != "new":
    try:
        messages = client.chat_messages(selected_session_id)
    except ApiError as exc:
        st.error(str(exc))
        st.stop()
    if not messages:
        st.info("This conversation has no messages yet.")
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message["role"] == "assistant":
                with st.expander("Copy response"):
                    st.code(message["content"], language=None)
                for citation in message.get("citations", []):
                    path = citation["file_path"]
                    line_range = f"{citation['start_line']}-{citation['end_line']}"
                    branch = repository.get("default_branch") or "HEAD"
                    url = (
                        f"https://github.com/{repository['full_name']}/blob/"
                        f"{quote(branch, safe='')}/{quote(path, safe='/')}#L"
                        f"{citation['start_line']}-L{citation['end_line']}"
                    )
                    st.link_button(
                        f"{path}:{line_range}",
                        url,
                        use_container_width=False,
                    )
                    if citation.get("snippet"):
                        st.code(
                            citation["snippet"],
                            language=(citation.get("language") or "").lower() or None,
                        )

prompt = st.chat_input("Ask about the selected repository")
if prompt:
    with st.spinner("Retrieving code evidence and preparing an answer..."):
        try:
            response = client.send_chat(
                repository_id,
                prompt,
                st.session_state.active_session_id,
                level,
            )
            st.session_state.active_session_id = response["session_id"]
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))

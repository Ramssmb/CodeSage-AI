from urllib.parse import quote

import streamlit as st
from frontend.components.workflow_ui import authenticated_client, repository_selector
from frontend.services.api_client import ApiError

st.title("Architecture Explorer")
st.caption("Generate architecture descriptions from retrieved repository evidence.")
client = authenticated_client()
repository = repository_selector(client, key="architecture_repository")
if repository is None:
    st.stop()
repository_id = repository["id"]
if st.session_state.get("architecture_repository_id") != repository_id:
    st.session_state.architecture_repository_id = repository_id
    st.session_state.architecture_result = None

level = st.radio(
    "Explanation level",
    ["beginner", "advanced"],
    horizontal=True,
    format_func=lambda value: "Beginner-friendly" if value == "beginner" else "Technical",
)
if st.button("Explore architecture", type="primary"):
    with st.spinner("Retrieving code chunks and preparing an evidence-based architecture..."):
        try:
            st.session_state.architecture_result = client.explain_architecture(
                repository_id,
                level,
            )
        except ApiError as exc:
            st.error(str(exc))

result = st.session_state.get("architecture_result")
if result is None:
    st.info("Select a processed repository and generate an architecture summary.")
    st.stop()

if result["evidence_status"] == "insufficient":
    st.warning(
        "The indexed repository did not provide enough evidence for an architecture summary."
    )
else:
    st.markdown(result["direct_answer"])
    if result.get("explanation"):
        st.markdown(result["explanation"])
    if result.get("mermaid"):
        st.subheader("Evidence-based relationship diagram")
        st.code(result["mermaid"], language="mermaid")
    if result["limitations"]:
        st.subheader("Limitations")
        for limitation in result["limitations"]:
            st.markdown(f"- {limitation}")

st.subheader("Source evidence")
if not result["citations"]:
    st.info("No source citations were returned.")
for citation in result["citations"]:
    branch = repository.get("default_branch") or "HEAD"
    url = (
        f"https://github.com/{repository['full_name']}/blob/{quote(branch, safe='')}/"
        f"{quote(citation['file_path'], safe='/')}#L{citation['start_line']}"
        f"-L{citation['end_line']}"
    )
    st.link_button(
        f"{citation['file_path']}:{citation['start_line']}-{citation['end_line']}",
        url,
    )
    st.code(citation["snippet"], language=(citation["language"] or "").lower() or None)

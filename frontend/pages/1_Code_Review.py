import streamlit as st
from frontend.components.workflow_ui import (
    authenticated_client,
    repository_file_selector,
    repository_selector,
)
from frontend.services.api_client import ApiError

st.title("AI code review")
st.caption(
    "Evidence-checked suggestions for public repository source; AI findings are "
    "not confirmed defects."
)

client = authenticated_client()
repository = repository_selector(client, key="review_repository")
if repository is None:
    st.stop()
if st.session_state.get("review_result_repository_id") != repository["id"]:
    st.session_state["current_code_review"] = None
    st.session_state["review_result_repository_id"] = repository["id"]
source_file = repository_file_selector(client, repository, key="review_file")
if source_file is None:
    st.stop()

try:
    source = client.repository_source(repository["id"], source_file["path"])
except ApiError as exc:
    st.error(str(exc))
    st.stop()

st.subheader(source["file_path"])
st.caption(f"{source['language']} · SHA-256 {source['content_hash']}")
st.code(source["content"], language=source["language"].lower())

lines = source["content"].splitlines()
review_section = st.checkbox("Review a selected line range")
payload = {"repository_id": repository["id"], "file_path": source["file_path"]}
if review_section and lines:
    first, last = st.columns(2)
    with first:
        start_line = st.number_input("Start line", min_value=1, max_value=len(lines), value=1)
    with last:
        end_line = st.number_input("End line", min_value=1, max_value=len(lines), value=len(lines))
    payload["start_line"] = int(start_line)
    payload["end_line"] = int(end_line)

if st.button("Review source", type="primary"):
    with st.spinner("Checking source evidence and preparing the review..."):
        try:
            st.session_state["current_code_review"] = client.create_review(payload)
        except ApiError as exc:
            st.error(str(exc))

try:
    history = client.reviews(repository["id"])
except ApiError as exc:
    st.error(str(exc))
    history = []

history_by_id = {item["id"]: item for item in history}
history_options = ["Current review", *history_by_id]
selected_review = st.selectbox(
    "Review history",
    options=history_options,
    format_func=lambda value: (
        "Current result"
        if value == "Current review"
        else (
            f"{history_by_id[value]['target_ref'] or 'Snippet'} · "
            f"{history_by_id[value]['created_at']}"
        )
    ),
)
review_result = st.session_state.get("current_code_review")
if selected_review != "Current review":
    try:
        review_result = client.review(selected_review)
    except ApiError as exc:
        st.error(str(exc))
        review_result = None

if review_result:
    st.subheader("Review summary")
    st.write(review_result.get("summary") or "No summary was returned.")
    st.caption(
        f"Status: {review_result['status']} · Model: {review_result.get('model') or 'not recorded'}"
    )
    findings = review_result.get("findings", [])
    if not findings:
        st.info(
            "No evidence-validated findings were returned. This is not a guarantee "
            "of defect-free code."
        )
    else:
        severity_options = sorted({item["severity"] for item in findings})
        category_options = sorted({item["category"] for item in findings})
        selected_severities = st.multiselect(
            "Severity filter", severity_options, default=severity_options
        )
        selected_categories = st.multiselect(
            "Category filter", category_options, default=category_options
        )
        for finding in findings:
            if (
                finding["severity"] not in selected_severities
                or finding["category"] not in selected_categories
            ):
                continue
            with st.container(border=True):
                st.markdown(
                    f"**{finding['severity'].title()} · "
                    f"{finding['category'].replace('_', ' ').title()} · "
                    f"{finding['title']}**"
                )
                st.caption(
                    f"{finding['file_path']}:{finding['start_line']}-{finding['end_line']} · "
                    f"{finding['source']} · {finding['validation_status']} · "
                    f"confidence {finding['confidence']:.0%}"
                )
                st.write(finding["explanation"])
                st.code(finding["evidence"], language=review_result["language"].lower())
                st.markdown(f"**Why it matters:** {finding['why_it_matters']}")
                st.markdown(f"**Suggested fix:** {finding['suggested_fix']}")
                if finding.get("code_example"):
                    st.code(finding["code_example"], language=review_result["language"].lower())

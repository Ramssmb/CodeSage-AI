from collections import Counter

import streamlit as st
from frontend.components.workflow_ui import authenticated_client
from frontend.services.api_client import ApiError

st.title("Repositories")
st.caption("Register and operate on public GitHub repositories.")
client = authenticated_client()

with st.expander("Add a public GitHub repository", expanded=False):
    with st.form("add_repository"):
        repository_url = st.text_input(
            "GitHub repository URL",
            placeholder="https://github.com/owner/repository",
        )
        submitted = st.form_submit_button("Add repository", type="primary")
    if submitted:
        with st.spinner("Validating the URL and retrieving GitHub metadata..."):
            try:
                created = client.create_repository(repository_url.strip())
                st.success(f"Registered {created['full_name']}.")
                st.rerun()
            except ApiError as exc:
                st.error(str(exc))

with st.spinner("Loading repositories..."):
    try:
        repositories = client.repositories()
    except ApiError as exc:
        st.error(str(exc))
        st.stop()

if not repositories:
    st.info("No repositories are registered. Add a public GitHub repository to get started.")
    st.stop()

search_column, language_column = st.columns([2, 1])
search = search_column.text_input("Search repositories", placeholder="owner/name")
languages = sorted(
    {item["primary_language"] for item in repositories if item.get("primary_language")}
)
selected_language = language_column.selectbox("Primary language", ["All", *languages])
filtered = [
    item
    for item in repositories
    if search.casefold() in item["full_name"].casefold()
    and (selected_language == "All" or item["primary_language"] == selected_language)
]
if not filtered:
    st.info("No repositories match these filters.")
    st.stop()

repository_by_id = {item["id"]: item for item in filtered}
repository_id = st.selectbox(
    "Repository",
    options=list(repository_by_id),
    format_func=lambda value: repository_by_id[value]["full_name"],
    key="repository_detail_selector",
)
if st.session_state.get("repository_architecture_id") != repository_id:
    st.session_state.repository_architecture_id = repository_id
    st.session_state.pop("repository_architecture_result", None)

try:
    repository = client.repository(repository_id)
    ingestion = client.repository_status(repository_id)
    processing = client.processing_status(repository_id)
    analysis = client.analysis_status(repository_id)
    file_page = client.repository_files_page(repository_id, limit=100, offset=0)
    files = client.repository_files(repository_id)
except ApiError as exc:
    st.error(str(exc))
    st.stop()

st.divider()
st.header(repository["full_name"])
st.caption(repository.get("description") or "No repository description provided.")
meta = st.columns(4)
meta[0].metric("Stars", repository["stars"])
meta[1].metric("Forks", repository["forks"])
meta[2].metric("Primary language", repository.get("primary_language") or "Unknown")
meta[3].metric("Ingested files", file_page["total"])
st.link_button("Open on GitHub", repository["url"])

overview_tab, files_tab, analysis_tab, architecture_tab = st.tabs(
    ["Overview", "Files", "Analysis", "Architecture & reviews"]
)
with overview_tab:
    status_columns = st.columns(3)
    for column, label, job in zip(
        status_columns,
        ("Ingestion", "Code processing", "Static analysis"),
        (ingestion, processing, analysis),
        strict=True,
    ):
        column.metric(label, job["status"].replace("_", " ").title())
        if job.get("progress") is not None:
            column.progress(job["progress"], text=f"{job['progress']}%")
        if job.get("error_message"):
            column.error(job["error_message"])

    distribution = Counter(item["language"] for item in files if item.get("language"))
    if distribution:
        st.subheader("Ingested source languages")
        st.bar_chart(
            {
                "Language": list(distribution),
                "Files": list(distribution.values()),
            },
            x="Language",
            y="Files",
            horizontal=True,
        )
    branches_column, commits_column = st.columns(2)
    with branches_column:
        st.subheader("Branches")
        st.dataframe(
            repository.get("branches") or [],
            use_container_width=True,
            hide_index=True,
        )
    with commits_column:
        st.subheader("Recent commits")
        st.dataframe(
            repository.get("recent_commits") or [],
            use_container_width=True,
            hide_index=True,
        )

with files_tab:
    file_search = st.text_input("Filter file paths", placeholder="src/")
    page_size = 100
    page_count = max(1, (len(files) + page_size - 1) // page_size)
    file_page_number = st.number_input(
        "File page",
        min_value=1,
        max_value=page_count,
        value=1,
        step=1,
    )
    page_files = files[(int(file_page_number) - 1) * page_size : int(file_page_number) * page_size]
    page_files = [item for item in page_files if file_search.casefold() in item["path"].casefold()]
    st.dataframe(
        [
            {
                "Path": item["path"],
                "Language": item.get("language") or "Unknown",
                "Lines": item.get("line_count"),
                "Size (bytes)": item["size_bytes"],
            }
            for item in page_files
        ],
        use_container_width=True,
        hide_index=True,
    )

with analysis_tab:
    st.subheader("Repository processing")
    button_columns = st.columns(3)
    if button_columns[0].button("Ingest / refresh source", use_container_width=True):
        try:
            with st.spinner("Ingesting repository metadata..."):
                client.ingest_repository(repository_id)
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))
    if button_columns[1].button(
        "Build / refresh code index",
        disabled=ingestion["status"] != "completed",
        use_container_width=True,
    ):
        try:
            with st.spinner("Building the code index..."):
                client.process_repository(repository_id)
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))
    if button_columns[2].button(
        "Run security analysis",
        disabled=ingestion["status"] != "completed",
        use_container_width=True,
    ):
        try:
            with st.spinner("Running configured static scanners..."):
                client.analyze_repository(repository_id)
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))
    st.caption(
        "Jobs run on the backend. Refresh this page to see the latest status; "
        "processing is not durable across server restarts."
    )
    if analysis.get("scanner_status"):
        st.subheader("Scanner status")
        st.dataframe(analysis["scanner_status"], use_container_width=True, hide_index=True)

with architecture_tab:
    st.subheader("Evidence-based architecture")
    st.caption("Requires a processed repository and configured LLM provider.")
    level = st.radio(
        "Explanation level",
        ["beginner", "advanced"],
        horizontal=True,
        format_func=lambda value: "Beginner-friendly" if value == "beginner" else "Technical",
        key="repository_architecture_level",
    )
    if st.button("Generate architecture summary", type="primary"):
        try:
            with st.spinner("Retrieving code evidence and generating the summary..."):
                result = client.explain_architecture(repository_id, level)
            st.session_state["repository_architecture_result"] = result
            st.rerun()
        except ApiError as exc:
            st.error(str(exc))
    architecture_result = st.session_state.get("repository_architecture_result")
    if architecture_result:
        st.markdown(architecture_result["direct_answer"])
        st.markdown(architecture_result["explanation"])
        if architecture_result.get("mermaid"):
            st.code(architecture_result["mermaid"], language="mermaid")
        for citation in architecture_result["citations"]:
            st.caption(f"{citation['file_path']}:{citation['start_line']}-{citation['end_line']}")
    st.subheader("Your review history")
    try:
        reviews = client.reviews(repository_id)
    except ApiError as exc:
        st.error(str(exc))
        reviews = []
    if reviews:
        st.dataframe(
            [
                {
                    "Target": item["target_ref"] or "Snippet",
                    "Status": item["status"].title(),
                    "Created": item["created_at"],
                }
                for item in reviews
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No reviews are available for this repository in your account.")
    st.page_link("pages/3_AI_Repository_Chat.py", label="Ask about this repository")

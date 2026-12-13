import streamlit as st
from frontend.components.workflow_ui import authenticated_client
from frontend.services.api_client import ApiError

st.title("Overview")
st.caption("Live repository, analysis, and review activity from RepoSage.")
client = authenticated_client()

with st.spinner("Loading dashboard data..."):
    try:
        summary = client.dashboard_summary()
        recent_repositories = client.repository_page(limit=8)["items"]
    except ApiError as exc:
        st.error(str(exc))
        st.stop()

metrics = st.columns(4)
metrics[0].metric("Repositories", summary["total_repositories"])
metrics[1].metric("Analyzed", summary["analyzed_repositories"])
metrics[2].metric("Open security findings", summary["security_findings"])
metrics[3].metric("Open bug findings", summary["bug_findings"])

severity = summary["security_by_severity"]
severity_columns = st.columns(5)
for column, level in zip(
    severity_columns,
    ("critical", "high", "medium", "low", "informational"),
    strict=True,
):
    column.metric(f"{level.title()} security", severity[level])

language_column, findings_column = st.columns(2)
with language_column:
    st.subheader("Source-file language distribution")
    languages = summary["language_distribution"]
    if languages:
        st.bar_chart(
            {
                "Language": [item["language"] for item in languages],
                "Files": [item["count"] for item in languages],
            },
            x="Language",
            y="Files",
            horizontal=True,
        )
    else:
        st.info("No ingested source-file language data is available yet.")

with findings_column:
    st.subheader("Open findings by severity")
    bug_counts = summary["bug_by_severity"]
    if summary["security_findings"] or summary["bug_findings"]:
        levels = ("critical", "high", "medium", "low", "informational")
        st.bar_chart(
            {
                "Severity": [level.title() for level in levels],
                "Security": [severity[level] for level in levels],
                "Potential bugs": [bug_counts[level] for level in levels],
            },
            x="Severity",
        )
    else:
        st.info("No open findings have been reported.")

repositories_column, activity_column = st.columns(2)
with repositories_column:
    st.subheader("Recently added repositories")
    if recent_repositories:
        st.dataframe(
            [
                {
                    "Repository": item["full_name"],
                    "Language": item["primary_language"] or "Unknown",
                    "Stars": item["stars"],
                    "Updated": item["github_updated_at"] or "Not reported",
                }
                for item in recent_repositories
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No repositories have been registered.")

with activity_column:
    st.subheader("Recent analysis activity")
    jobs = summary["recent_jobs"]
    if jobs:
        st.dataframe(
            [
                {
                    "Repository": item["repository_name"],
                    "Job": item["job_type"].title(),
                    "Status": item["status"].title(),
                    "Progress": f"{item['progress']}%",
                    "Updated": item["updated_at"],
                }
                for item in jobs
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No ingestion, processing, or analysis jobs have run yet.")

st.subheader("Recent code reviews")
reviews = summary["recent_reviews"]
if reviews:
    st.dataframe(
        [
            {
                "Repository": item["repository_name"] or "Submitted snippet",
                "Target": item["target_ref"] or "Code snippet",
                "Status": item["status"].title(),
                "Created": item["created_at"],
            }
            for item in reviews
        ],
        use_container_width=True,
        hide_index=True,
    )
else:
    st.info("No code reviews have been created by this account.")

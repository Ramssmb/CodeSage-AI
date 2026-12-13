import streamlit as st
from frontend.components.workflow_ui import authenticated_client
from frontend.services.api_client import ApiError

st.title("Reports")
st.caption("Generate and download reports from saved repository analysis records.")
client = authenticated_client()

try:
    repositories = client.repositories()
    report_page = client.reports_page(limit=100)
except ApiError as exc:
    st.error(str(exc))
    st.stop()

if not repositories:
    st.info("Register a repository before generating a report.")
else:
    repository_by_id = {repository["id"]: repository for repository in repositories}
    with st.form("create_report"):
        repository_id = st.selectbox(
            "Repository",
            options=list(repository_by_id),
            format_func=lambda value: repository_by_id[value]["full_name"],
        )
        report_format = st.selectbox("Format", ["json", "pdf"])
        generate = st.form_submit_button("Generate report", type="primary")
    if generate:
        try:
            report = client.create_report(repository_id, report_format)
        except ApiError as exc:
            st.error(str(exc))
        else:
            st.success(f"Report {report['id']} was generated from persisted records.")
            st.rerun()

st.subheader("Available reports")
if not report_page["items"]:
    st.info("No reports have been generated for your workspace.")
else:
    for report in report_page["items"]:
        repository = repository_by_id.get(report["repository_id"])
        name = repository["full_name"] if repository else "Repository no longer in workspace"
        with st.container(border=True):
            report_columns = st.columns([3, 1, 1])
            report_columns[0].markdown(f"**{name}**")
            report_columns[0].caption(f"Generated: {report['generated_at'] or 'Unknown'}")
            report_columns[1].write(report["format"].upper())
            report_columns[2].write(report["status"].title())
            if st.button("Prepare download", key=f"prepare-report-{report['id']}"):
                try:
                    body = client.download_report(report["id"])
                except ApiError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.report_download = {
                        "id": report["id"],
                        "format": report["format"],
                        "data": body,
                    }
            download = st.session_state.get("report_download")
            if download and download["id"] == report["id"]:
                extension = download["format"]
                st.download_button(
                    "Download report",
                    data=download["data"],
                    file_name=f"reposage-report-{report['id']}.{extension}",
                    mime="application/pdf" if extension == "pdf" else "application/json",
                    key=f"download-report-{report['id']}",
                )

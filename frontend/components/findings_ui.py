from collections import Counter

import streamlit as st

from frontend.components.workflow_ui import authenticated_client, repository_selector
from frontend.services.api_client import ApiError

SEVERITIES = ("critical", "high", "medium", "low", "informational")
SEVERITY_COLORS = {
    "critical": "red",
    "high": "red",
    "medium": "orange",
    "low": "yellow",
    "informational": "blue",
}


def show_findings_page(kind: str, title: str, description: str) -> None:
    st.title(title)
    st.caption(description)
    client = authenticated_client()
    repository = repository_selector(client, key=f"{kind}_repository")
    if repository is None:
        return

    filter_columns = st.columns(3)
    severity_filter = filter_columns[0].selectbox(
        "Severity",
        ["All", *SEVERITIES],
        key=f"{kind}_severity_filter",
    )
    source_filter = filter_columns[1].selectbox(
        "Finding source",
        ["All", "scanner", "ai"],
        key=f"{kind}_source_filter",
    )
    status_filter = filter_columns[2].selectbox(
        "Status",
        ["open", "dismissed", "resolved", "All"],
        key=f"{kind}_status_filter",
    )
    search = st.text_input("Search findings", placeholder="Title, file path, or rule ID")
    severity = None if severity_filter == "All" else severity_filter
    source = None if source_filter == "All" else source_filter
    status = None if status_filter == "All" else status_filter

    with st.spinner("Loading repository findings and scanner status..."):
        try:
            findings = client.all_repository_findings(
                repository["id"],
                kind,
                severity=severity,
                source=source,
                status=status,
            )
            analysis = client.analysis_status(repository["id"])
        except ApiError as exc:
            st.error(str(exc))
            st.stop()

    scanner_status = analysis.get("scanner_status") or []
    if kind == "security":
        st.subheader("Latest scanner run")
        if scanner_status:
            st.dataframe(scanner_status, use_container_width=True, hide_index=True)
        else:
            st.info("No static-analysis job has completed for this repository.")

    searched = search.casefold().strip()
    visible = [
        finding
        for finding in findings
        if not searched
        or searched
        in " ".join(
            str(finding.get(key) or "") for key in ("title", "file_path", "rule_id", "description")
        ).casefold()
    ]
    counts = Counter(item["severity"] for item in visible)
    metric_columns = st.columns(5)
    for column, level in zip(metric_columns, SEVERITIES, strict=True):
        column.metric(level.title(), counts[level])
    st.caption(f"{len(visible)} finding(s) match the current filters.")

    if visible:
        severity_counts = Counter(item["severity"] for item in visible)
        st.bar_chart(
            {
                "Severity": [level.title() for level in SEVERITIES],
                "Findings": [severity_counts[level] for level in SEVERITIES],
            },
            x="Severity",
        )
        file_counts = Counter(item["file_path"] or "Unknown file" for item in visible).most_common(
            10
        )
        if file_counts:
            with st.expander("Findings by file"):
                st.dataframe(
                    [{"File": path, "Findings": count} for path, count in file_counts],
                    use_container_width=True,
                    hide_index=True,
                )
    else:
        if analysis["status"] == "not_started":
            st.info("Run static analysis for this repository to populate findings.")
        elif search:
            st.info("No findings match this search.")
        else:
            st.success("No findings match the selected filters.")
        return

    page_size = 25
    page_count = (len(visible) + page_size - 1) // page_size
    current_page = st.number_input(
        "Findings page",
        min_value=1,
        max_value=page_count,
        value=1,
        step=1,
        key=f"{kind}_findings_page",
    )
    start = (int(current_page) - 1) * page_size
    for finding in visible[start : start + page_size]:
        level = finding["severity"]
        color = SEVERITY_COLORS[level]
        with st.container(border=True):
            st.markdown(f":{color}[**{level.upper()}**] · **{finding['title']}**")
            st.caption(
                f"{finding['file_path'] or 'File not reported'}:"
                f"{finding['line_number'] or 'line not reported'} · "
                f"{finding['source'].upper()} · {finding['status'].title()} · "
                f"confidence {finding['confidence']:.0%}"
            )
            if finding.get("rule_id"):
                st.caption(f"Rule ID: {finding['rule_id']}")
            st.write(finding["description"])
            if finding.get("evidence"):
                st.code(finding["evidence"], language=None)
            if finding.get("remediation"):
                st.markdown(f"**Suggested remediation:** {finding['remediation']}")
            if finding["source"] == "ai":
                st.caption("AI-generated suggestion; not a scanner-confirmed issue.")

import streamlit as st
from frontend.components.workflow_ui import (
    authenticated_client,
    repository_file_selector,
    repository_selector,
)
from frontend.services.api_client import ApiError

st.title("Python test generation")
st.caption(
    "Generate a previewable pytest draft from an actual function or class. "
    "Drafts are never run by RepoSage."
)
st.warning(
    "Generated tests are unverified. Execution is disabled until a verified "
    "isolated sandbox is configured."
)

client = authenticated_client()
repository = repository_selector(client, key="tests_repository")
if repository is None:
    st.stop()
if st.session_state.get("test_result_repository_id") != repository["id"]:
    st.session_state["current_generated_test"] = None
    st.session_state["test_result_repository_id"] = repository["id"]
source_file = repository_file_selector(
    client,
    repository,
    key="tests_file",
    python_only=True,
)
if source_file is None:
    st.stop()

try:
    source = client.repository_source(repository["id"], source_file["path"])
    symbols = client.python_symbols(repository["id"], source_file["path"])
except ApiError as exc:
    st.error(str(exc))
    st.stop()

if not symbols:
    st.info("No top-level Python function or class was found in this file.")
    st.stop()

st.subheader(source["file_path"])
st.caption(f"Python · SHA-256 {source['content_hash']}")
st.code(source["content"], language="python")

symbol_by_name = {item["name"]: item for item in symbols}
symbol_name = st.selectbox(
    "Function or class",
    options=list(symbol_by_name),
    format_func=lambda name: (
        f"{symbol_by_name[name]['kind'].title()} {name} · line {symbol_by_name[name]['line']}"
    ),
)
if st.button("Generate pytest draft", type="primary"):
    with st.spinner("Reading the selected Python symbol and generating a test draft..."):
        try:
            st.session_state["current_generated_test"] = client.generate_tests(
                repository["id"],
                source_file["path"],
                symbol_name,
            )
        except ApiError as exc:
            st.error(str(exc))

try:
    history = client.generated_tests(repository["id"])
except ApiError as exc:
    st.error(str(exc))
    history = []

history_by_id = {item["id"]: item for item in history}
history_options = ["Current draft", *history_by_id]
selected_test = st.selectbox(
    "Generated test history",
    options=history_options,
    format_func=lambda value: (
        "Current result"
        if value == "Current draft"
        else f"{history_by_id[value]['target_file']} · {history_by_id[value]['target_symbol']}"
    ),
)
test_result = st.session_state.get("current_generated_test")
if selected_test != "Current draft":
    try:
        test_result = client.generated_test(selected_test)
    except ApiError as exc:
        st.error(str(exc))
        test_result = None

if test_result:
    st.subheader(f"pytest draft for `{test_result['target_symbol']}`")
    st.write(test_result["explanation"])
    st.caption(
        f"Status: {test_result['status']} · Model: {test_result.get('model') or 'not recorded'} · "
        "Not executed"
    )
    st.code(test_result["test_code"], language="python")
    target_name = test_result["target_file"].rsplit("/", 1)[-1].removesuffix(".py")
    download_name = f"test_{target_name or 'generated'}.py"
    try:
        test_bytes = client.download_generated_test(test_result["id"])
        st.download_button(
            "Download test file",
            data=test_bytes,
            file_name=download_name,
            mime="text/x-python",
        )
    except ApiError as exc:
        st.error(str(exc))
    st.markdown("**Generated test cases**")
    for case in test_result["test_cases"]:
        st.markdown(f"- `{case['name']}` — {case['purpose']}")
    if test_result["uncovered_cases"]:
        st.markdown("**Not covered by this draft**")
        for case in test_result["uncovered_cases"]:
            st.markdown(f"- {case}")

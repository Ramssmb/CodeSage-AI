import streamlit as st


def apply_theme() -> None:
    if st.session_state.get("theme_preference", "Dark") != "Light":
        return
    st.markdown(
        """
        <style>
        :root { color-scheme: light; }
        [data-testid="stAppViewContainer"] { background: #f6f8fa; color: #1f2328; }
        [data-testid="stSidebar"] { background: #eef1f4; }
        [data-testid="stMarkdownContainer"], [data-testid="stWidgetLabel"] {
            color: #1f2328;
        }
        [data-baseweb="input"] > div, [data-baseweb="select"] > div {
            background: #ffffff;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

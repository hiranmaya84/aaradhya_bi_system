"""9-section main navigation and optional role-based authentication gate."""

from __future__ import annotations

import streamlit as st

from core.auth import (
    NAV_SECTIONS,
    authenticate_user,
    get_allowed_sections,
    is_rbac_enabled,
)


def resolve_user_and_navigation(con) -> tuple[dict | None, str]:
    """
    Enforce optional RBAC login when enabled and render sidebar 9-section navigation.
    Returns (current_user_dict_or_None, selected_section_name).
    """
    rbac_on = is_rbac_enabled(con)
    current_user = st.session_state.get("current_user")

    if rbac_on and current_user is None:
        st.subheader("Sign in required")
        st.caption("Role-based access is enabled for this Aaradhya BI installation.")
        with st.form("rbac_login_form"):
            uname = st.text_input("Username")
            pw = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in", type="primary"):
                user = authenticate_user(con, uname, pw)
                if user is None:
                    st.error("Invalid username or password, or account inactive.")
                else:
                    st.session_state["current_user"] = user
                    st.rerun()
        st.stop()

    role = current_user["role"] if current_user else None
    allowed = list(get_allowed_sections(role))

    with st.sidebar:
        if rbac_on and current_user is not None:
            st.info(f"Signed in: **{current_user['display_name']}** ({current_user['role']})")
            if st.button("Sign out"):
                st.session_state.pop("current_user", None)
                st.rerun()
        st.header("Navigation")
        selected_section = st.radio(
            "Go to module",
            allowed,
            index=0,
            key="main_nav_section",
        )
    return current_user, selected_section

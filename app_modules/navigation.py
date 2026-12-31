"""Role-filtered main navigation and mandatory authentication gate."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from core.auth import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    authenticate_user,
    count_active_admins,
    count_users,
    create_first_admin,
    get_allowed_sections,
    get_user_by_id,
    impersonate_user,
    list_users,
    login_lockout_remaining,
    redeem_password_reset_code,
    request_login_otp,
    request_password_reset,
    stop_impersonation,
    validate_session_user,
    verify_login_otp,
)


_SECTION_ICONS: dict[str, str] = {
    "Management Dashboard": ":material/dashboard:  ",
    "Sales Intelligence": ":material/trending_up:  ",
    "Customer Intelligence": ":material/group:  ",
    "Product Intelligence": ":material/inventory_2:  ",
    "Inventory Intelligence": ":material/warehouse:  ",
    "Expiry & Batch Control": ":material/event_busy:  ",
    "MR Portal": ":material/medical_services:  ",
    "Sales Team & Territory": ":material/route:  ",
    "Action Centre": ":material/checklist:  ",
    "Messaging & Campaigns": ":material/campaign:  ",
    "Mobile Field App": ":material/smartphone:  ",
    "Reports & Alerts": ":material/assessment:  ",
    "Yearbook 2026": ":material/auto_stories:  ",
    "Data & Audit Centre": ":material/fact_check:  ",
    "Settings & Administration": ":material/settings:  ",
    "Help & Report Guide": ":material/help:  ",
}

def render_first_admin_setup(con, *, db_path: object | None = None) -> None:
    """Render first-run initial Administrator account creation screen and halt."""
    _, mid, _ = st.columns([1, 1.5, 1])
    with mid:
        with st.container(border=True):
            st.markdown(
                "<div class='aaradhya-auth-badge'>Aaradhya BI</div>",
                unsafe_allow_html=True,
            )
            st.subheader(":material/group_add: Initial Administrator Setup Required")
            st.caption(
                "Authentication is required for every Aaradhya BI session. "
                "Create the primary Administrator account to unlock setup and Marg ZIP imports."
            )
            with st.form("first_admin_setup_form"):
                username = st.text_input("Administrator username")
                display_name = st.text_input("Display name")
                password = st.text_input(
                    f"Password ({MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters)",
                    type="password",
                )
                password_confirmation = st.text_input("Confirm password", type="password")
                if st.form_submit_button("Create Administrator account", type="primary", width="stretch"):
                    try:
                        user_id = create_first_admin(
                            con,
                            username=username,
                            display_name=display_name,
                            password=password,
                            password_confirmation=password_confirmation,
                        )
                        st.session_state.pop("current_user", None)
                        st.session_state["first_admin_created_msg"] = (
                            f"Administrator '{username.strip().lower()}' (#{user_id}) created. Sign in below to continue."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
        if db_path is not None:
            st.caption(f"Active database: `{Path(str(db_path)).name}`")
        st.caption("© 2026 Aaradhya Pharmaceuticals · Pharma Command Centre")
    st.stop()


def render_login_screen(con, *, db_path: object | None = None) -> None:
    """Render mandatory login form (and local-machine admin recovery guidance if locked out)."""
    _, mid, _ = st.columns([1, 1.35, 1])
    with mid:
        with st.container(border=True):
            st.markdown(
                "<div class='aaradhya-auth-badge'>Aaradhya BI</div>",
                unsafe_allow_html=True,
            )
            st.subheader(":material/lock: Sign in required")
            st.caption("Aaradhya Pharmaceuticals · Sales, Inventory & Field Operations Suite")
            if "first_admin_created_msg" in st.session_state:
                st.success(st.session_state.pop("first_admin_created_msg"))
            if count_active_admins(con) == 0:
                st.warning(
                    "No active Administrator account is currently enabled. "
                    "Run `python scripts/recover_admin.py --username <your-username>` on the host machine to recover access."
                )
            with st.form("rbac_login_form"):
                uname = st.text_input("Username")
                pw = st.text_input("Password", type="password")
                if st.form_submit_button("Sign in", type="primary", width="stretch"):
                    lock_remaining = login_lockout_remaining(uname)
                    if lock_remaining:
                        st.error(
                            f"Too many failed sign-in attempts. Try again in {lock_remaining} seconds."
                        )
                    else:
                        user = authenticate_user(con, uname, pw)
                        if user is None:
                            st.error("Invalid username or password, or account inactive.")
                        else:
                            st.session_state["current_user"] = user
                            st.rerun()
            if db_path is not None:
                st.caption(f"Active database: `{Path(str(db_path)).name}`")
            with st.expander("OTP Login (Super Admin)"):
                otp_c1, otp_c2 = st.columns([2, 1])
                otp_uname = otp_c1.text_input("Super Admin Username", value="superadmin", key="otp_login_uname")
                if otp_c2.button("Send 6-Digit OTP", key="otp_send_btn"):
                    try:
                        otp_res = request_login_otp(con, username=otp_uname)
                        m_phone = otp_res.get("masked_phone") or "the configured Super Admin mobile"
                        if otp_res.get("dispatched_via") == "Webhook Gateway":
                            st.success(
                                f"6-digit OTP sent to **{m_phone}** via WhatsApp/SMS gateway "
                                f"(valid until {otp_res['expires_at']})."
                            )
                        elif os.environ.get("AARADHYA_SHOW_LOCAL_OTP", "").strip().lower() in (
                            "1",
                            "true",
                            "yes",
                        ):
                            st.info(
                                f"Target mobile: **{m_phone}** (WhatsApp/SMS gateway not configured — "
                                f"local OTP: `{otp_res['otp']}`, valid until {otp_res['expires_at']}). "
                                "Local OTP display is enabled by AARADHYA_SHOW_LOCAL_OTP; use only on trusted hosts."
                            )
                        else:
                            st.warning(
                                "OTP generated, but no WhatsApp/SMS gateway is configured so it cannot be "
                                "delivered. Ask an Administrator to sign in with a password account, or set "
                                "`AARADHYA_SHOW_LOCAL_OTP=1` on the host for local-only use."
                            )
                    except Exception as exc:
                        st.error(str(exc))
                with st.form("otp_verify_form"):
                    otp_code = st.text_input("Enter 6-Digit OTP", key="otp_verify_code")
                    if st.form_submit_button("Verify OTP & Sign in", type="primary", width="stretch"):
                        otp_user = verify_login_otp(con, username=otp_uname, otp=otp_code)
                        if otp_user is None:
                            st.error("Invalid or expired OTP.")
                        else:
                            st.session_state["current_user"] = otp_user
                            st.rerun()
            with st.expander("Forgot password?"):
                fp_tab1, fp_tab2 = st.tabs(["Request Reset", "Redeem Reset Code"])
                with fp_tab1:
                    with st.form("forgot_pw_req_form", clear_on_submit=True):
                        fp_uname = st.text_input("Username", key="fp_req_uname")
                        fp_note = st.text_input("Note for Administrator (optional)", key="fp_req_note")
                        if st.form_submit_button("Submit Reset Request"):
                            try:
                                rid = request_password_reset(con, username=fp_uname, note=fp_note)
                                st.success(
                                    f"Reset request #{rid} submitted for '{fp_uname.strip().lower()}'. "
                                    "Ask your Administrator for your one-time reset code."
                                )
                            except Exception as exc:
                                st.error(str(exc))
                with fp_tab2:
                    with st.form("forgot_pw_redeem_form", clear_on_submit=True):
                        rc_uname = st.text_input("Username", key="fp_red_uname")
                        rc_code = st.text_input("8-character One-Time Reset Code", key="fp_red_code")
                        rc_pw = st.text_input(
                            f"New Password ({MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} chars)",
                            type="password",
                            key="fp_red_pw",
                        )
                        rc_pw2 = st.text_input("Confirm New Password", type="password", key="fp_red_pw2")
                        if st.form_submit_button("Reset Password & Continue", type="primary"):
                            try:
                                redeem_password_reset_code(
                                    con,
                                    username=rc_uname,
                                    reset_code=rc_code,
                                    new_password=rc_pw,
                                    password_confirmation=rc_pw2,
                                )
                                st.success("Password updated! Sign in above with your new password.")
                            except Exception as exc:
                                st.error(str(exc))
            with st.expander("Trouble signing in or upgrading?"):
                st.markdown(
                    "- Sign in with your **Username** (case-insensitive), not your Display Name.\n"
                    "- Each release folder stores its own `data/aaradhya_intelligence.sqlite` and `snapshots/` folder.\n"
                    "- On the host machine, reset or restore an Administrator anytime via:\n"
                    "  `python scripts/recover_admin.py --username <your-username>`"
                )
    st.stop()


def render_first_admin_setup_or_login(con, *, db_path: object | None = None) -> None:
    """Render initial Administrator setup when zero users exist, otherwise login screen."""
    if count_users(con) == 0:
        render_first_admin_setup(con, db_path=db_path)
    else:
        render_login_screen(con, db_path=db_path)


def resolve_user_and_navigation(con, *, db_path: object | None = None) -> tuple[dict, str]:
    """
    Revalidate current session user against SQLite, enforce mandatory login/setup,
    and render sidebar 9-section navigation filtered by role.
    Returns (authenticated_user_dict, selected_section_name).
    """
    valid_user = validate_session_user(con, st.session_state.get("current_user"))
    if valid_user is None:
        st.session_state.pop("current_user", None)
        render_first_admin_setup_or_login(con, db_path=db_path)
        raise RuntimeError("Authentication gate halted unexpectedly.")

    st.session_state["current_user"] = valid_user
    allowed = list(get_allowed_sections(valid_user["role"]))

    with st.sidebar:
        if valid_user.get("impersonated_by_username"):
            st.warning(
                f"Impersonating: **{valid_user['display_name']}** "
                f"(`{valid_user['username']}` · {valid_user['role']})\n\n"
                f"Administrator: `{valid_user['impersonated_by_username']}`"
            )
            if st.button(f"Exit impersonation ({valid_user['impersonated_by_username']})", type="primary"):
                restored = stop_impersonation(con, session_user=valid_user)
                st.session_state["current_user"] = restored
                st.session_state.pop("main_nav_section", None)
                st.rerun()
        else:
            st.info(
                f"Signed in: **{valid_user['display_name']}** "
                f"(`{valid_user['username']}` · {valid_user['role']})"
            )

        if st.button("Sign out"):
            st.session_state.pop("current_user", None)
            st.session_state.pop("main_nav_section", None)
            st.session_state.pop("sb_workspace_jump", None)
            st.session_state.pop("_last_ws_pick", None)
            st.rerun()

        if valid_user["role"] in ("Administrator", "Super Admin") and not valid_user.get("impersonated_by_username"):
            udf = list_users(con)
            others = udf[(udf["is_active"] == 1) & (udf["username"] != valid_user["username"])]
            if not others.empty:
                with st.expander("Impersonate user"):
                    opts = {
                        f"{r['display_name']} ({r['username']} · {r['role']})": str(r["username"])
                        for _, r in others.iterrows()
                    }
                    chosen_lbl = st.selectbox("View app as", list(opts.keys()), key="sb_imp_select")
                    if st.button("Switch to user", key="sb_imp_btn"):
                        st.session_state["current_user"] = impersonate_user(
                            con,
                            acting_user_id=int(valid_user["user_id"]),
                            target_username=opts[chosen_lbl],
                        )
                        st.session_state.pop("main_nav_section", None)
                        st.rerun()

        st.markdown(
            "<div style='display:flex; align-items:center; gap:10px; padding:6px 0 10px 0; "
            "border-bottom:1px solid rgba(255,255,255,0.12); margin-bottom:10px;'>"
            "<div style='width:32px; height:32px; border-radius:8px; background:#2563EB; "
            "display:flex; align-items:center; justify-content:center; color:#FFFFFF; "
            "font-weight:800; font-size:0.95rem; flex-shrink:0;'>A</div>"
            "<div>"
            "<div style='font-size:1.08rem; font-weight:700; color:#F8FAFC; letter-spacing:0.2px; line-height:1.15;'>Aaradhya BI</div>"
            "<div style='font-size:0.74rem; color:#93C5FD; line-height:1.2;'>Pharma Command Centre</div>"
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )
        _WORKSPACES = {
            "Command Centre": "Management Dashboard",
            "Sales & Customers": "Customer Intelligence",
            "Inventory & Clearance": "Expiry & Batch Control",
            "Field Ops & Beats": "Sales Team & Territory",
            "WhatsApp & Campaigns": "Messaging & Campaigns",
            "System & Admin": "Settings & Administration",
        }
        ws_opts = [w for w, target in _WORKSPACES.items() if target in allowed]
        if ws_opts:
            ws_pick = st.selectbox(
                "Workspace quick-jump",
                ["All Modules"] + ws_opts,
                key="sb_workspace_jump",
            )
            prev_ws = st.session_state.get("_last_ws_pick", "All Modules")
            st.session_state["_last_ws_pick"] = ws_pick
            if ws_pick != "All Modules" and ws_pick != prev_ws:
                target_sec = _WORKSPACES[ws_pick]
                if st.session_state.get("main_nav_section") != target_sec:
                    st.session_state["main_nav_section"] = target_sec
        web_allowed = [s for s in allowed if s != "Mobile Field App"] or list(allowed)
        selected_section = st.radio(
            "Go to module",
            web_allowed,
            index=0,
            format_func=lambda s: f"{_SECTION_ICONS.get(s, '')}{s}",
            key="main_nav_section",
            label_visibility="collapsed",
        )
    return valid_user, selected_section

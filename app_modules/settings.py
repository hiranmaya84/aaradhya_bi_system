"""Settings & Administration UI: thresholds, optional RBAC user management, and audit logs."""

from __future__ import annotations

from pathlib import Path

import streamlit as st
import yaml

from core.audit_engine import save_app_setting
from core.auth import (
    ROLES,
    create_user,
    is_rbac_enabled,
    list_users,
    set_rbac_enabled,
    update_user_role,
)
from core.database import load_audit_log


def render_settings_admin_section(
    con,
    cfg: dict,
    *,
    config_path: Path,
    log_dir: Path,
    actor: str = "operator",
) -> None:
    """Render threshold configuration, optional RBAC management, and system audit logs."""
    st.subheader("Settings & administration")
    st.caption(
        "Configure analysis thresholds, optional role-based user access, and review administrative audit logs."
    )

    if "settings_msg" in st.session_state:
        st.success(st.session_state.pop("settings_msg"))

    st.markdown("**Business threshold configuration (`config.yaml`)**")
    thresholds = cfg.get("thresholds", {})
    with st.form("thresholds_config_form"):
        t1, t2, t3, t4 = st.columns(4)
        attn_days = int(
            t1.number_input("Attention days", min_value=7, max_value=180, value=int(thresholds.get("attention_days", 30)))
        )
        dorm_days = int(
            t2.number_input("Dormant days", min_value=15, max_value=365, value=int(thresholds.get("dormant_days", 60)))
        )
        crit_days = int(
            t3.number_input("Critical inactive days", min_value=30, max_value=365, value=int(thresholds.get("critical_inactive_days", 90)))
        )
        narrow_br = int(
            t4.number_input("Narrow breadth threshold", min_value=1, max_value=50, value=int(thresholds.get("narrow_breadth_threshold", 8)))
        )

        t5, t6, t7 = st.columns(3)
        dec_pct = float(
            t5.number_input("Decline threshold (%)", min_value=5.0, max_value=90.0, value=float(thresholds.get("decline_threshold_pct", 20.0)))
        )
        growth_pct = float(
            t6.number_input("Growth threshold (%)", min_value=5.0, max_value=200.0, value=float(thresholds.get("growth_threshold_pct", 20.0)))
        )
        cooldown = int(
            t7.number_input("Action dedup cooldown (days)", min_value=1, max_value=90, value=int(thresholds.get("dedup_cooldown_days", 14)))
        )

        if st.form_submit_button("Save threshold settings", type="primary"):
            new_cfg = dict(cfg)
            new_cfg.setdefault("thresholds", {})
            new_cfg["thresholds"].update(
                {
                    "attention_days": attn_days,
                    "dormant_days": dorm_days,
                    "critical_inactive_days": crit_days,
                    "narrow_breadth_threshold": narrow_br,
                    "decline_threshold_pct": dec_pct,
                    "growth_threshold_pct": growth_pct,
                    "dedup_cooldown_days": cooldown,
                }
            )
            config_path.write_text(yaml.safe_dump(new_cfg, sort_keys=False), encoding="utf-8")
            save_app_setting(con, "thresholds_updated", f"dormant={dorm_days},decline={dec_pct}", actor=actor)
            st.session_state["settings_msg"] = "Threshold configuration saved to config.yaml."
            st.rerun()

    st.divider()
    st.markdown("**Optional role-based access control (RBAC)**")
    rbac_on = is_rbac_enabled(con)
    st.write(f"Current RBAC status: **{'Enabled' if rbac_on else 'Disabled (single-user local mode)'}**")

    users_df = list_users(con)
    if not users_df.empty:
        st.dataframe(users_df, width="stretch", alt="Registered user accounts")

    u1, u2 = st.columns(2)
    with u1:
        with st.form("create_user_form", clear_on_submit=True):
            st.markdown("**Create user account**")
            uname = st.text_input("Username")
            dname = st.text_input("Display name")
            role = st.selectbox("Role", list(ROLES))
            pw = st.text_input("Password (min 6 characters)", type="password")
            if st.form_submit_button("Create user"):
                try:
                    create_user(con, username=uname, display_name=dname, role=role, password=pw, actor=actor)
                    st.session_state["settings_msg"] = f"User '{uname.strip().lower()}' created with role {role}."
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    with u2:
        st.markdown("**Access mode & user status**")
        toggle_label = "Disable RBAC login (return to local mode)" if rbac_on else "Enable RBAC login"
        if st.button(toggle_label):
            try:
                set_rbac_enabled(con, not rbac_on, actor=actor)
                st.session_state["settings_msg"] = f"RBAC {'disabled' if rbac_on else 'enabled'}."
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

        if not users_df.empty:
            with st.form("update_user_form"):
                sel_u = st.selectbox("Edit user", users_df["username"].tolist(), key="edit_user_sel")
                cur_u = users_df[users_df["username"] == sel_u].iloc[0]
                new_role = st.selectbox(
                    "Role",
                    list(ROLES),
                    index=list(ROLES).index(cur_u["role"]) if cur_u["role"] in ROLES else 0,
                    key="edit_user_role",
                )
                is_act = st.checkbox("Active account", value=bool(cur_u["is_active"]))
                if st.form_submit_button("Update user access"):
                    update_user_role(con, username=sel_u, role=new_role, is_active=is_act, actor=actor)
                    st.session_state["settings_msg"] = f"Updated user '{sel_u}'."
                    st.rerun()

    st.divider()
    st.markdown("**Application audit log**")
    alog = load_audit_log(con, limit=150)
    if alog.empty:
        st.info("No audit log entries recorded yet.")
    else:
        st.dataframe(alog, width="stretch", height=300, alt="Application audit log")

    log_file = log_dir / "aaradhya_bi.log"
    with st.expander("System file log (logs/aaradhya_bi.log)"):
        if log_file.exists():
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
            st.code("\n".join(lines) if lines else "(empty)", language="text")
        else:
            st.info("No log entries written yet.")

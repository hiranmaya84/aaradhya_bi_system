"""Settings & Administration UI: thresholds, mandatory user/access control, and audit logs."""

from __future__ import annotations

from pathlib import Path

import streamlit as st
import yaml

from core.audit_engine import save_app_setting
from core.auth import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    ROLES,
    change_user_password,
    create_user,
    generate_password_reset_code,
    get_mr_assignments,
    get_mr_assigned_companies,
    has_permission,
    impersonate_user,
    list_users,
    load_password_reset_requests,
    set_mr_assignments,
    set_mr_assigned_companies,
    update_user_role,
)
from core.data_quality import (
    load_module_config,
    load_unit_conversions,
    upsert_product_unit_conversion,
)
from core.database import load_audit_log


def render_settings_admin_section(
    con,
    cfg: dict,
    *,
    config_path: Path,
    log_dir: Path,
    current_user: dict,
) -> None:
    """Render threshold configuration, user account administration, and audit logs."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    role = current_user.get("role")
    can_thresholds = has_permission(role, "change_thresholds")
    can_manage_users = has_permission(role, "manage_users")
    can_view_audit = has_permission(role, "view_audit_history")

    st.caption(
        "Configure analysis thresholds, manage user accounts & role permissions, and review administrative audit logs."
    )

    if "settings_msg" in st.session_state:
        st.success(st.session_state.pop("settings_msg"))

    st.markdown("**Business threshold configuration (`config.yaml`)**")
    thresholds = cfg.get("thresholds", {})
    if not can_thresholds:
        st.info(f"Role **{role}** does not have permission to edit thresholds.")
    else:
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

            t5, t6, t7, t8, t9 = st.columns(5)
            dec_pct = float(
                t5.number_input("Decline threshold (%)", min_value=5.0, max_value=90.0, value=float(thresholds.get("decline_threshold_pct", 20.0)))
            )
            growth_pct = float(
                t6.number_input("Growth threshold (%)", min_value=5.0, max_value=200.0, value=float(thresholds.get("growth_threshold_pct", 20.0)))
            )
            cooldown = int(
                t7.number_input("Action dedup cooldown (days)", min_value=1, max_value=90, value=int(thresholds.get("dedup_cooldown_days", 14)))
            )
            reorder_factor = float(
                t8.number_input("Reorder overdue factor", min_value=1.1, max_value=5.0, step=0.1, value=float(thresholds.get("reorder_overdue_factor", 1.5)))
            )
            reorder_min = int(
                t9.number_input("Reorder min invoices", min_value=2, max_value=20, value=int(thresholds.get("reorder_min_invoices", 3)))
            )

            if st.form_submit_button("Save threshold settings", type="primary"):
                try:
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
                            "reorder_overdue_factor": reorder_factor,
                            "reorder_min_invoices": reorder_min,
                        }
                    )
                    save_app_setting(
                        con,
                        "thresholds_updated",
                        f"dormant={dorm_days},decline={dec_pct}",
                        actor=actor,
                        acting_user_id=user_id,
                    )
                    config_path.write_text(yaml.safe_dump(new_cfg, sort_keys=False), encoding="utf-8")
                    st.session_state["settings_msg"] = "Threshold configuration saved to config.yaml."
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    st.divider()
    st.markdown("**User Accounts & Access Control**")
    st.caption("Authentication is mandatory for every user session and cannot be disabled.")

    if not can_manage_users:
        st.info(f"Role **{role}** cannot manage user accounts. Contact an Administrator.")
    else:
        users_df = list_users(con)
        if not users_df.empty:
            users_view = users_df.copy()
            users_view["is_active"] = users_view["is_active"].map({1: True, 0: False})
            for _ts_col in ("created_at", "updated_at"):
                users_view[_ts_col] = (
                    users_view[_ts_col].astype(str).str.slice(0, 16).str.replace("T", " ", regex=False)
                )
            st.dataframe(
                users_view,
                column_config={
                    "user_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "username": st.column_config.TextColumn("Username"),
                    "display_name": st.column_config.TextColumn("Display name"),
                    "role": st.column_config.TextColumn("Role"),
                    "is_active": st.column_config.CheckboxColumn("Active"),
                    "created_at": st.column_config.TextColumn("Created"),
                    "updated_at": st.column_config.TextColumn("Updated"),
                },
                width="stretch",
                hide_index=True,
                alt="Registered user accounts",
            )

            with st.expander("Password Reset Requests & One-Time Reset Codes"):
                pwr_df = load_password_reset_requests(con)
                if not pwr_df.empty:
                    pwr_view = pwr_df.copy()
                    for _ts_col in ("requested_at", "expires_at", "resolved_at"):
                        pwr_view[_ts_col] = (
                            pwr_view[_ts_col].astype(str).str.slice(0, 16).str.replace("T", " ", regex=False)
                        )
                    st.dataframe(
                        pwr_view,
                        column_config={
                            "request_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                            "username": st.column_config.TextColumn("Username"),
                            "note": st.column_config.TextColumn("Request note"),
                            "status": st.column_config.TextColumn("Status", width="small"),
                            "requested_at": st.column_config.TextColumn("Requested"),
                            "expires_at": st.column_config.TextColumn("Expires"),
                            "resolved_by": st.column_config.TextColumn("Resolved by", width="small"),
                            "resolved_at": st.column_config.TextColumn("Resolved"),
                        },
                        width="stretch",
                        hide_index=True,
                        height=200,
                        alt="Password reset requests",
                    )
                active_unames = users_df[users_df["is_active"] == 1]["username"].tolist()
                if active_unames:
                    rc1, rc2 = st.columns([2, 1])
                    gen_u = rc1.selectbox("Issue one-time reset code for user", active_unames, key="adm_gen_rc_user")
                    if rc2.button("Generate Reset Code", key="adm_gen_rc_btn"):
                        try:
                            res_c = generate_password_reset_code(con, username=gen_u, acting_user_id=user_id)
                            st.success(
                                f"One-time reset code for **{res_c['username']}**: `{res_c['reset_code']}` "
                                f"(expires {res_c['expires_at']}). Share this code with the user."
                            )
                        except Exception as exc:
                            st.error(str(exc))

        u1, u2 = st.columns(2)
        with u1:
            with st.form("create_user_form", clear_on_submit=True):
                st.markdown("**Create user account**")
                uname = st.text_input("Username")
                dname = st.text_input("Display name")
                new_u_role = st.selectbox("Role", list(ROLES))
                pw = st.text_input(
                    f"Password ({MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters)",
                    type="password",
                )
                pw_confirm = st.text_input("Confirm password", type="password")
                if st.form_submit_button("Create user", type="primary"):
                    try:
                        create_user(
                            con,
                            username=uname,
                            display_name=dname,
                            role=new_u_role,
                            password=pw,
                            password_confirmation=pw_confirm,
                            acting_user_id=user_id,
                            actor=actor,
                        )
                        st.session_state["settings_msg"] = (
                            f"User '{uname.strip().lower()}' created with role {new_u_role}."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        with u2:
            if not users_df.empty:
                st.markdown("**Update user role / status**")
                with st.form("update_user_form"):
                    sel_u = st.selectbox("Select user", users_df["username"].tolist(), key="edit_user_sel")
                    cur_u = users_df[users_df["username"] == sel_u].iloc[0]
                    new_role = st.selectbox(
                        "Role",
                        list(ROLES),
                        index=list(ROLES).index(cur_u["role"]) if cur_u["role"] in ROLES else 0,
                        key="edit_user_role",
                    )
                    is_act = st.checkbox("Active account", value=bool(cur_u["is_active"]))
                    confirm_admin = st.checkbox(
                        "Confirm Administrator privilege change (required when modifying an Administrator)",
                        value=False,
                        key="confirm_admin_change_chk",
                    )
                    if st.form_submit_button("Update user access"):
                        try:
                            update_user_role(
                                con,
                                username=sel_u,
                                role=new_role,
                                is_active=is_act,
                                acting_user_id=user_id,
                                confirm_admin_change=confirm_admin,
                                actor=actor,
                            )
                            st.session_state["settings_msg"] = f"Updated user '{sel_u}'."
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

                mr_df = users_df[users_df["role"] == "MR"]
                if not mr_df.empty:
                    st.markdown("**MR Traits (Company & Supplier Scope)**")
                    from core.database import get_app_paths, load_snapshots
                    from core.inventory_intelligence import load_company_purchase_sale_movements

                    snaps_df = load_snapshots(con)
                    avail_companies: list[str] = []
                    comp_to_suppliers: dict[str, list[str]] = {}
                    if not snaps_df.empty:
                        latest_sk = str(snaps_df.iloc[0]["snapshot_key"])
                        arch_dir = get_app_paths()["archive_dir"]
                        cps_df = load_company_purchase_sale_movements(con, latest_sk, archive_dir=arch_dir)
                        if not cps_df.empty:
                            avail_companies = sorted(cps_df["company"].dropna().astype(str).unique().tolist())
                            if "supplier_name" in cps_df.columns:
                                for c_val, grp in cps_df.groupby("company"):
                                    sups = sorted(
                                        {
                                            str(s).strip()
                                            for s in grp["supplier_name"].dropna().astype(str)
                                            if str(s).strip() and str(s).strip().upper() != "UNASSIGNED"
                                        }
                                    )
                                    comp_to_suppliers[str(c_val)] = sups

                    sel_mr = st.selectbox("Select MR account", mr_df["username"].tolist(), key="mr_assign_user_sel")
                    mr_uid = int(mr_df[mr_df["username"] == sel_mr].iloc[0]["user_id"])
                    cur_traits = get_mr_assignments(con, mr_uid)
                    if cur_traits:
                        st.caption(
                            "Current MR Traits: "
                            + ", ".join(
                                f"{t['company_name']} ({t['supplier_name'] or 'All Suppliers'})"
                                for t in cur_traits
                            )
                        )
                    else:
                        st.caption("Current MR Traits: None assigned yet.")

                    trait_opts_map: dict[str, tuple[str, str]] = {}
                    all_comps_union = sorted(set(avail_companies) | {t["company_name"] for t in cur_traits})
                    for comp in all_comps_union:
                        lbl_all = f"{comp} — All Suppliers (Multiple)"
                        trait_opts_map[lbl_all] = (comp, "")
                        for sup in comp_to_suppliers.get(comp, []):
                            lbl_sup = f"{comp} — Supplier: {sup}"
                            trait_opts_map[lbl_sup] = (comp, sup)
                    for t in cur_traits:
                        c_name, s_name = t["company_name"], t["supplier_name"]
                        lbl = f"{c_name} — Supplier: {s_name}" if s_name else f"{c_name} — All Suppliers (Multiple)"
                        trait_opts_map[lbl] = (c_name, s_name)

                    default_trait_labels = [
                        (f"{t['company_name']} — Supplier: {t['supplier_name']}" if t["supplier_name"] else f"{t['company_name']} — All Suppliers (Multiple)")
                        for t in cur_traits
                    ]

                    with st.form("mr_company_assign_form"):
                        chosen_trait_labels = st.multiselect(
                            "Assigned Company & Supplier Traits",
                            list(trait_opts_map.keys()),
                            default=[x for x in default_trait_labels if x in trait_opts_map],
                            key="mr_assign_traits_ms",
                        )
                        extra_comp = st.text_input(
                            "Or add Company (All Suppliers) comma-separated (optional)",
                            key="mr_assign_extra",
                        ).strip()
                        if st.form_submit_button("Save MR traits"):
                            new_traits = [trait_opts_map[lbl] for lbl in chosen_trait_labels if lbl in trait_opts_map]
                            if extra_comp:
                                new_traits.extend([(x.strip(), "") for x in extra_comp.split(",") if x.strip()])
                            saved = set_mr_assignments(
                                con,
                                user_id=mr_uid,
                                assignments=new_traits,
                                acting_user_id=user_id,
                                actor=actor,
                            )
                            st.session_state["settings_msg"] = (
                                f"Saved {len(saved)} trait(s) for MR '{sel_mr}'."
                            )
                            st.rerun()

                st.markdown("**Offer & Scheme Eligibility (Companies & Products)**")
                from core.database import get_app_paths as _get_app_paths, load_snapshots as _load_snaps
                from core.inventory_intelligence import load_company_product_catalog as _load_cat
                from core.mr_intelligence import (
                    get_scheme_eligibility_config,
                    save_scheme_eligibility_config,
                )

                sch_cfg = get_scheme_eligibility_config(con)
                _sn = _load_snaps(con)
                _cat_comps: list[str] = []
                _cat_prod_opts: dict[str, str] = {}
                if not _sn.empty:
                    _sk = str(_sn.iloc[0]["snapshot_key"])
                    _cat_df = _load_cat(con, _sk, archive_dir=_get_app_paths()["archive_dir"])
                    if not _cat_df.empty:
                        _cat_comps = sorted(_cat_df["company"].dropna().astype(str).unique().tolist())
                        for _, _pr in _cat_df[["product_code", "product_name"]].drop_duplicates("product_code").iterrows():
                            _pc = str(_pr["product_code"]).strip().upper()
                            _pn = str(_pr["product_name"]).strip()
                            _cat_prod_opts[f"{_pn} ({_pc})"] = _pc

                with st.form("scheme_eligibility_form"):
                    ex_brands_txt = st.text_input(
                        "Excluded brand keywords (comma-separated — no offers/schemes)",
                        value=", ".join(sch_cfg.get("excluded_brands", [])),
                        key="sch_ex_brands",
                    )
                    all_c_opts = sorted(set(_cat_comps) | set(sch_cfg.get("allowed_companies", [])) | set(sch_cfg.get("excluded_companies", [])))
                    allow_comps = st.multiselect(
                        "Allowed companies only (optional — leave empty to allow all non-excluded)",
                        all_c_opts,
                        default=[c for c in sch_cfg.get("allowed_companies", []) if c in all_c_opts],
                        key="sch_allow_comps",
                    )
                    ex_comps = st.multiselect(
                        "Additional excluded companies",
                        all_c_opts,
                        default=[c for c in sch_cfg.get("excluded_companies", []) if c in all_c_opts],
                        key="sch_ex_comps",
                    )
                    _lbl_by_code = {v: k for k, v in _cat_prod_opts.items()}
                    allow_prod_lbls = st.multiselect(
                        "Allowed products only (optional — leave empty to allow all non-excluded)",
                        list(_cat_prod_opts.keys()),
                        default=[_lbl_by_code[c] for c in sch_cfg.get("allowed_products", []) if c in _lbl_by_code],
                        key="sch_allow_prods",
                    )
                    ex_prod_lbls = st.multiselect(
                        "Excluded products (no offers/schemes)",
                        list(_cat_prod_opts.keys()),
                        default=[_lbl_by_code[c] for c in sch_cfg.get("excluded_products", []) if c in _lbl_by_code],
                        key="sch_ex_prods",
                    )
                    if st.form_submit_button("Save offer/scheme eligibility"):
                        ex_brands_list = [x.strip().upper() for x in ex_brands_txt.split(",") if x.strip()]
                        save_scheme_eligibility_config(
                            con,
                            excluded_brands=ex_brands_list,
                            excluded_companies=ex_comps,
                            allowed_companies=allow_comps,
                            excluded_products=[_cat_prod_opts[l] for l in ex_prod_lbls if l in _cat_prod_opts],
                            allowed_products=[_cat_prod_opts[l] for l in allow_prod_lbls if l in _cat_prod_opts],
                            updated_by=actor,
                        )
                        st.session_state["settings_msg"] = "Saved offer & scheme eligibility rules."
                        st.rerun()

                st.markdown("**Reset / change user password**")
                with st.form("change_password_form", clear_on_submit=True):
                    pw_user = st.selectbox(
                        "Account", users_df["username"].tolist(), key="pw_user_sel"
                    )
                    new_pw = st.text_input(
                        f"New password ({MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters)",
                        type="password",
                        key="chg_new_pw",
                    )
                    new_pw_confirm = st.text_input(
                        "Confirm new password", type="password", key="chg_new_pw_confirm"
                    )
                    if st.form_submit_button("Update password"):
                        try:
                            change_user_password(
                                con,
                                username=pw_user,
                                new_password=new_pw,
                                password_confirmation=new_pw_confirm,
                                acting_user_id=user_id,
                            )
                            st.session_state["settings_msg"] = f"Password updated for '{pw_user}'."
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

                others = users_df[(users_df["is_active"] == 1) & (users_df["username"] != actor)]
                if current_user.get("role") == "Administrator" and not others.empty:
                    st.markdown("**Impersonate user account**")
                    with st.form("impersonate_user_form"):
                        imp_opts = {
                            f"{r['display_name']} ({r['username']} · {r['role']})": str(r["username"])
                            for _, r in others.iterrows()
                        }
                        imp_sel = st.selectbox("Target account", list(imp_opts.keys()), key="settings_imp_sel")
                        if st.form_submit_button("Impersonate selected user"):
                            try:
                                st.session_state["current_user"] = impersonate_user(
                                    con,
                                    acting_user_id=user_id,
                                    target_username=imp_opts[imp_sel],
                                )
                                st.session_state.pop("main_nav_section", None)
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))

    st.divider()
    st.markdown("**Approved Product Unit Conversions & Module Config**")
    st.caption(
        "Define approved multi-unit conversion multipliers (e.g., BOX -> PCS) before aggregating mixed inventory units."
    )
    conv_df = load_unit_conversions(con)
    if not conv_df.empty:
        st.dataframe(conv_df, width="stretch", hide_index=True, alt="Approved product unit conversions")
    if can_thresholds:
        with st.form("unit_conversion_form", clear_on_submit=True):
            uc1, uc2, uc3, uc4 = st.columns(4)
            uc_code = uc1.text_input("Product code", key="uc_prod_code")
            uc_src = uc2.text_input("Source unit (e.g. BOX)", key="uc_src_unit")
            uc_tgt = uc3.text_input("Target unit (e.g. PCS)", value="PCS", key="uc_tgt_unit")
            uc_mult = float(uc4.number_input("Multiplier", min_value=0.0001, value=10.0, step=1.0, key="uc_mult"))
            uc5, uc6 = st.columns(2)
            uc_from = uc5.text_input("Valid from (YYYY-MM-DD)", value="2026-04-01", key="uc_from")
            uc_stat = uc6.selectbox("Status", ["Active", "Inactive"], key="uc_stat")
            if st.form_submit_button("Save unit conversion"):
                try:
                    upsert_product_unit_conversion(
                        con,
                        product_code=uc_code,
                        source_unit=uc_src,
                        target_unit=uc_tgt,
                        multiplier=uc_mult,
                        valid_from=uc_from,
                        status=uc_stat,
                        acting_user_id=user_id,
                        actor=actor,
                    )
                    st.session_state["settings_msg"] = f"Saved unit conversion for '{uc_code.strip().upper()}'."
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        mod_cfg_df = load_module_config(con)
        if not mod_cfg_df.empty:
            with st.expander("Central module configuration registry"):
                st.dataframe(mod_cfg_df, width="stretch", hide_index=True, alt="Module configuration registry")
    else:
        st.info(f"Role **{role}** cannot modify unit conversions or module configuration.")

    st.divider()
    st.markdown("**Application audit log**")
    if not can_view_audit:
        st.info(f"Role **{role}** cannot view administrative audit logs.")
    else:
        alog = load_audit_log(con, limit=150)
        if alog.empty:
            st.info("No audit log entries recorded yet.")
        else:
            alog_view = alog.copy()
            alog_view["event_at"] = (
                alog_view["event_at"].astype(str).str.slice(0, 19).str.replace("T", " ", regex=False)
            )
            st.dataframe(
                alog_view,
                column_config={
                    "id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "event_at": st.column_config.TextColumn("Time"),
                    "actor": st.column_config.TextColumn("Actor"),
                    "action": st.column_config.TextColumn("Action"),
                    "entity_type": st.column_config.TextColumn("Entity type", width="small"),
                    "entity_id": st.column_config.TextColumn("Entity", width="small"),
                    "details_json": st.column_config.TextColumn("Details"),
                },
                width="stretch",
                height=300,
                hide_index=True,
                alt="Application audit log",
            )

        log_file = log_dir / "aaradhya_bi.log"
        with st.expander("System file log (logs/aaradhya_bi.log)"):
            if log_file.exists():
                lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
                st.code("\n".join(lines) if lines else "(empty)", language="text")
            else:
                st.info("No log entries written yet.")

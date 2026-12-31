"""Field visits, route/territory assignment, follow-up closure, conversion, and coverage tabs."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission, list_users
from core.database import (
    PARTY_ASSIGNMENT_STATUSES,
    compute_recurring_visit_dates,
    ensure_invoice_detail,
    insert_field_visit,
    load_customer_assignments,
    load_field_visits,
    load_invoices,
    load_visit_followups,
    load_visit_tickets,
    save_customer_assignment,
    update_customer_assignment_status,
    update_field_visit,
    update_visit_followup,
    update_visit_ticket_outcome,
)
from core.config import load_config
from core.field_ops_engine import save_store_geocoords
from core.formatting import format_inr
from core.order_engine import (
    build_marg_order_export_df,
    load_mobile_orders,
    mark_mobile_orders_exported,
)
from core.financial_reconciliation import (
    load_financial_customer_metrics,
    load_financial_reconciliation_runs,
)
from core.rep_intelligence import (
    compute_rep_scorecard,
    filter_dataframe_for_rep_role,
    save_rep_performance_metrics,
)
from core.sales_calculations import (
    STANDARD_VISIT_OUTCOMES,
    VISIT_PRIORITIES,
    compute_rep_activity_dashboard,
    compute_territory_coverage,
    compute_visit_conversion,
)
from core.target_engine import (
    TARGET_PERIOD_TYPES,
    TARGET_SCOPES,
    compute_business_targets_and_collection_kpis,
    compute_target_attainment,
    delete_sales_target,
    load_sales_targets,
    upsert_sales_target,
)


def render_field_visits_tab(
    con, key: str, cust: pd.DataFrame, selected=None, *, current_user: dict
) -> None:
    """Render route/territory assignment, visit planner, follow-up closure, and rep activity."""
    user_id = int(current_user["user_id"])
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")

    h1, h2 = st.columns([3, 1], vertical_alignment="center")
    h1.subheader("Sales team visit planner, follow-ups & activity")
    h2.link_button("Download Android APK", "/mobile/download/apk", width="stretch")
    st.caption(
        "Plan territory visits, record standardised outcomes, manage follow-up closures, and view representative activity. "
        "Entries are operational records, not inferred from Marg transactions."
    )
    if "visit_saved_msg" in st.session_state:
        st.success(st.session_state.pop("visit_saved_msg"))

    assignments = load_customer_assignments(con)
    asgn_map = (
        assignments.set_index("customer_code").to_dict("index")
        if not assignments.empty
        else {}
    )
    loc_map = cust.set_index("code")["location"].to_dict()

    if not can_manage:
        st.info(f"Role **{current_user.get('role')}** has read-only access to field visits and assignments.")
    elif str(current_user.get("role", "")) != "Sales Representative":
        with st.expander("Assign customers to sales representatives & territories"):
            rep_display_by_val: dict[str, str] = {"": "— Unassigned —"}
            rep_choices: list[str] = [""]
            has_sales_rep_users = False
            try:
                udf = list_users(con)
                non_mr = udf[udf["role"].astype(str).str.strip().str.upper() != "MR"] if not udf.empty else udf
                if not non_mr.empty:
                    sales_reps = non_mr[non_mr["role"] == "Sales Representative"]
                    has_sales_rep_users = not sales_reps.empty
                    other_users = non_mr[non_mr["role"] != "Sales Representative"]
                    for df_part in (sales_reps, other_users):
                        for _, rr in df_part.iterrows():
                            dname = str(rr.get("display_name") or rr.get("username") or "").strip()
                            uname = str(rr.get("username") or "").strip()
                            urole = str(rr.get("role") or "").strip()
                            inactive_tag = "" if int(rr.get("is_active") or 0) == 1 else " · Inactive"
                            if dname and dname not in rep_display_by_val:
                                rep_choices.append(dname)
                                rep_display_by_val[dname] = (
                                    f"{dname} ({urole} · {uname}{inactive_tag})"
                                    if uname
                                    else f"{dname} ({urole}{inactive_tag})"
                                )
                    if has_sales_rep_users:
                        st.caption("Active Sales Representatives: " + ", ".join(
                            str(rr.get("display_name") or rr.get("username")) for _, rr in sales_reps.iterrows()
                        ))
            except Exception as exc:
                st.caption(f"Could not load user roster: {exc}")

            if not assignments.empty and "assigned_rep" in assignments.columns:
                for prev_rep in sorted(
                    {str(v or "").strip() for v in assignments["assigned_rep"].tolist() if str(v or "").strip()}
                ):
                    if prev_rep not in rep_display_by_val:
                        rep_choices.append(prev_rep)
                        rep_display_by_val[prev_rep] = prev_rep

            acust = st.selectbox(
                "Customer",
                cust.sort_values("customer_name").code.tolist(),
                format_func=lambda x: f"{x} · {cust.loc[cust.code.eq(x), 'customer_name'].iloc[0]}",
                key="asgn_cust_code",
            )
            cur_a = asgn_map.get(acust, {})
            cur_rep_val = str(cur_a.get("assigned_rep", "") or "").strip()
            if cur_rep_val and cur_rep_val not in rep_display_by_val:
                rep_choices.append(cur_rep_val)
                rep_display_by_val[cur_rep_val] = cur_rep_val

            CUSTOM_REP_SENTINEL = "__CUSTOM_REP__"
            rep_choices_with_custom = rep_choices + [CUSTOM_REP_SENTINEL]
            rep_display_by_val[CUSTOM_REP_SENTINEL] = "➕ Enter custom representative name..."

            with st.form("customer_assignment_form"):
                a1, a2, a3 = st.columns(3)
                arep_sel = a1.selectbox(
                    "Assigned sales representative",
                    rep_choices_with_custom,
                    index=rep_choices_with_custom.index(cur_rep_val) if cur_rep_val in rep_choices_with_custom else 0,
                    format_func=lambda v: rep_display_by_val.get(v, v),
                )
                arep_custom = a1.text_input(
                    "Custom rep name (if selected above)",
                    value="",
                    placeholder="Type name if not in list",
                )
                arep = arep_custom.strip() if arep_sel == CUSTOM_REP_SENTINEL else arep_sel
                aterr = a2.text_input(
                    "Territory / route",
                    value=str(cur_a.get("territory", "") or loc_map.get(acust, "")),
                )
                awa = a3.text_input(
                    "WhatsApp / mobile number",
                    value=str(cur_a.get("whatsapp_number", "") or ""),
                    placeholder="e.g. 9876543210",
                )

                s1, s2, s3 = st.columns(3)
                cur_first = pd.to_datetime(cur_a.get("first_visit_date"), errors="coerce")
                default_first = cur_first.date() if pd.notna(cur_first) else date.today()
                afirst = s1.date_input(
                    "1st visit date (recurring beat start)",
                    value=default_first,
                )
                cur_gap = int(cur_a.get("visit_gap_days") or 0)
                agap = s2.number_input(
                    "Gap in days for next visit (0 = no auto-beat)",
                    min_value=0,
                    max_value=180,
                    value=cur_gap if cur_gap > 0 else 7,
                    step=1,
                )
                apreview = compute_recurring_visit_dates(afirst.isoformat(), int(agap), count=5)
                s3.text_input(
                    "Auto-calculated upcoming beat dates",
                    value=", ".join(apreview) if apreview else "Manual schedule (gap = 0)",
                    disabled=True,
                )

                a4, a5 = st.columns([1, 2])
                cur_ast = str(cur_a.get("assignment_status") or "Pending")
                astatus = a4.selectbox(
                    "Initial status",
                    list(PARTY_ASSIGNMENT_STATUSES),
                    index=list(PARTY_ASSIGNMENT_STATUSES).index(cur_ast)
                    if cur_ast in PARTY_ASSIGNMENT_STATUSES
                    else 0,
                )
                anotes = a5.text_input(
                    "Assignment note / instruction (optional)",
                    value=str(cur_a.get("assignment_notes") or ""),
                )
                if st.form_submit_button("Save customer assignment & auto-schedule"):
                    try:
                        cust_name = str(cust.loc[cust.code.eq(acust), "customer_name"].iloc[0])
                        created_dates = save_customer_assignment(
                            con,
                            customer_code=acust,
                            assigned_rep=arep,
                            territory=aterr,
                            assignment_status=astatus,
                            assignment_notes=anotes,
                            first_visit_date=afirst.isoformat() if int(agap) > 0 else None,
                            visit_gap_days=int(agap),
                            whatsapp_number=awa,
                            customer_name=cust_name,
                            snapshot_key=key,
                            acting_user_id=user_id,
                        )
                        extra = f" Auto-scheduled {len(created_dates)} beat visit(s): {', '.join(created_dates[:3])}." if created_dates else ""
                        st.session_state["visit_saved_msg"] = f"Saved territory/rep assignment for {acust}.{extra}"
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    # Executive Assigned Parties & Status Update (shown before visit check so assignments are always actionable)
    if not assignments.empty:
        assigned_only = assignments[
            assignments["assigned_rep"].fillna("").astype(str).str.strip() != ""
        ].copy()
        if str(current_user.get("role", "")) == "Sales Representative":
            identities = {
                str(current_user.get("username", "")).strip().lower(),
                str(current_user.get("display_name", "")).strip().lower(),
            } - {""}
            assigned_only = assigned_only[
                assigned_only["assigned_rep"].fillna("").astype(str).str.strip().str.lower().isin(identities)
            ].copy()

        name_map = cust.set_index("code")["customer_name"].to_dict()
        if not assigned_only.empty:
            assigned_only["customer_name"] = assigned_only["customer_code"].map(name_map).fillna(
                assigned_only["customer_code"]
            )
            if "assignment_status" not in assigned_only.columns:
                assigned_only["assignment_status"] = "Pending"
            if "assignment_notes" not in assigned_only.columns:
                assigned_only["assignment_notes"] = ""
            st.markdown("**Assigned parties & executive status**")
            show_a_cols = [
                c
                for c in [
                    "customer_code",
                    "customer_name",
                    "assigned_rep",
                    "territory",
                    "first_visit_date",
                    "visit_gap_days",
                    "next_visit_date",
                    "whatsapp_number",
                    "assignment_status",
                    "assignment_notes",
                    "status_updated_at",
                    "status_updated_by",
                ]
                if c in assigned_only.columns
            ]
            st.dataframe(assigned_only[show_a_cols], width="stretch", hide_index=True, alt="Assigned Only table (Visit Territory)")

            if can_manage:
                amap_rows = assigned_only.set_index("customer_code").to_dict("index")
                with st.form("exec_party_status_form"):
                    ps1, ps2 = st.columns([2, 1])
                    sel_pcode = ps1.selectbox(
                        "Select assigned party to update status",
                        assigned_only["customer_code"].tolist(),
                        format_func=lambda c: (
                            f"{amap_rows[c]['customer_name']} ({c}) · [{amap_rows[c].get('assignment_status') or 'Pending'}]"
                        ),
                        key="vt_party_status_code",
                    )
                    cur_ps = str(amap_rows[sel_pcode].get("assignment_status") or "Pending")
                    new_ps = ps2.selectbox(
                        "Status",
                        list(PARTY_ASSIGNMENT_STATUSES),
                        index=list(PARTY_ASSIGNMENT_STATUSES).index(cur_ps)
                        if cur_ps in PARTY_ASSIGNMENT_STATUSES
                        else 0,
                        key="vt_party_status_val",
                    )
                    ps_notes = st.text_input(
                        "Executive remark / outcome",
                        value=str(amap_rows[sel_pcode].get("assignment_notes") or ""),
                        key="vt_party_status_notes",
                    )
                    if st.form_submit_button("Update party status", type="primary"):
                        try:
                            update_customer_assignment_status(
                                con,
                                customer_code=sel_pcode,
                                status=new_ps,
                                notes=ps_notes,
                                acting_user_id=user_id,
                                actor=str(current_user.get("username") or ""),
                            )
                            st.session_state["visit_saved_msg"] = (
                                f"Updated {amap_rows[sel_pcode]['customer_name']} ({sel_pcode}) status to {new_ps}."
                            )
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
        elif str(current_user.get("role", "")) == "Sales Representative":
            st.info("No parties are currently assigned to your executive account.")

    # Recurring Visit Tickets Queue (assigned store visits + auto-generated next beat ticket)
    rep_ident_set = None
    if str(current_user.get("role", "")) == "Sales Representative":
        rep_ident_set = {
            str(current_user.get("username", "")).strip(),
            str(current_user.get("display_name", "")).strip(),
        } - {""}
    tickets_df = load_visit_tickets(con, associate_filter=rep_ident_set)
    if not tickets_df.empty:
        with st.container(border=True):
            st.markdown("**:material/confirmation_number: Store Visit Tickets (Auto-Recurring Beat Queue)**")
            t_cols = [
                c
                for c in [
                    "ticket_id",
                    "customer_code",
                    "customer_name",
                    "associate_name",
                    "scheduled_date",
                    "gap_days",
                    "status",
                    "visit_outcome",
                    "order_value",
                    "gps_status",
                    "distance_from_store_m",
                    "next_ticket_id",
                    "notes",
                    "updated_at",
                ]
                if c in tickets_df.columns
            ]
            tk_evt = st.dataframe(
                tickets_df[t_cols],
                column_config={
                    "ticket_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "gap_days": st.column_config.NumberColumn("Gap", format="%dd", width="small"),
                    "order_value": st.column_config.NumberColumn("Order Value", format="₹%.0f"),
                    "distance_from_store_m": st.column_config.NumberColumn("GPS Dist (m)", format="%.0f m"),
                },
                on_select="rerun",
                selection_mode="single-row",
                width="stretch",
                hide_index=True,
                alt="Recurring store visit tickets",
            )

            open_tickets = tickets_df[tickets_df["status"].isin(["Open", "In Progress", "Rescheduled"])]
            if can_manage and not open_tickets.empty:
                tmap = open_tickets.set_index("ticket_id").to_dict("index")
                sel_tk_rows = getattr(getattr(tk_evt, "selection", None), "rows", []) or []
                clicked_tid = int(tickets_df.iloc[sel_tk_rows[0]]["ticket_id"]) if sel_tk_rows else None
                open_tids = open_tickets["ticket_id"].tolist()
                default_t_idx = open_tids.index(clicked_tid) if clicked_tid in open_tids else 0
                with st.form("visit_ticket_outcome_form"):
                    st.markdown("**Update Visit Ticket Outcome** *(auto-creates next beat ticket by Gap days)*")
                    tk1, tk2, tk3 = st.columns(3)
                    sel_tid = tk1.selectbox(
                        "Select open visit ticket (or click row above)",
                        open_tids,
                        index=default_t_idx,
                        format_func=lambda tid: (
                            f"Ticket #{tid} · {tmap[tid]['customer_name']} · Due {tmap[tid]['scheduled_date']} (Gap {tmap[tid]['gap_days']}d)"
                        ),
                        key="vt_ticket_id",
                    )
                    tk_st = tk2.selectbox(
                        "Ticket status",
                        ["Completed", "Missed", "Rescheduled", "In Progress"],
                        key="vt_ticket_status",
                    )
                    tk_out = tk3.selectbox(
                        "Visit outcome",
                        [o for o in STANDARD_VISIT_OUTCOMES if o != "Pending"] + ["Pending"],
                        key="vt_ticket_outcome",
                    )
                    tk4, tk5 = st.columns([1, 2])
                    tk_val = tk4.number_input("Order value (₹)", min_value=0.0, value=0.0, step=500.0, key="vt_ticket_val")
                    tk_notes = tk5.text_input("Visit outcome remarks", value="", key="vt_ticket_notes")
                    if st.form_submit_button("Update Ticket & Spawn Next Beat", type="primary"):
                        try:
                            res_t = update_visit_ticket_outcome(
                                con,
                                ticket_id=int(sel_tid),
                                status=tk_st,
                                visit_outcome=tk_out,
                                order_value=float(tk_val),
                                notes=tk_notes,
                                snapshot_key=key,
                                acting_user_id=user_id,
                                actor=str(current_user.get("username") or ""),
                            )
                            nxt_msg = (
                                f" Next Ticket #{res_t['next_ticket_id']} auto-created for {res_t['next_ticket_date']}."
                                if res_t.get("next_ticket_id")
                                else ""
                            )
                            st.session_state["visit_saved_msg"] = f"Ticket #{sel_tid} updated ({tk_st} · {tk_out}).{nxt_msg}"
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    if can_manage:

        with st.form("field_visit_form", clear_on_submit=True):
            st.markdown("**Schedule a visit or record a completed visit**")
            a, b, c, d = st.columns(4)
            visit_date = a.date_input("Visit date", value=date.today())
            representative = b.text_input("Sales representative", placeholder="Enter team member name")
            status = c.selectbox("Visit status", ["Planned", "Completed", "Cancelled", "No-show"])
            priority = d.selectbox("Visit priority", list(VISIT_PRIORITIES), index=2)

            d1, d2, d3 = st.columns(3)
            customer_code = d1.selectbox(
                "Customer",
                cust.sort_values("customer_name").code.tolist(),
                format_func=lambda x: f"{x} · {cust.loc[cust.code.eq(x), 'customer_name'].iloc[0]}",
            )
            territory = d2.text_input(
                "Territory / route (optional)",
                placeholder="Defaults to customer/assigned territory",
            )
            purpose = d3.selectbox(
                "Visit purpose",
                [
                    "Routine relationship visit",
                    "Reactivation / dormant customer",
                    "Replenishment discussion",
                    "New product/category discussion",
                    "Order follow-up",
                    "Service issue follow-up",
                    "Payment/document follow-up",
                    "Other",
                ],
            )

            o1, o2, o3 = st.columns(3)
            outcome = o1.selectbox("Visit outcome", list(STANDARD_VISIT_OUTCOMES))
            order_value = o2.number_input(
                "Manual reported order value (₹)", min_value=0.0, value=0.0, step=500.0
            )
            next_followup = o3.date_input("Next follow-up date (optional)", value=None)
            notes = st.text_area(
                "Visit notes / requirements / commitments",
                placeholder="Record only what was actually discussed or observed.",
            )
            submitted = st.form_submit_button("Save visit record", type="primary")
            if submitted:
                rep = representative.strip()
                if not rep:
                    st.error("Enter the sales representative name before saving.")
                elif status == "Completed" and outcome == "Pending":
                    st.error("Select an actual outcome for a completed visit.")
                elif next_followup and next_followup < visit_date:
                    st.error("Next follow-up date cannot be earlier than the visit date.")
                else:
                    try:
                        customer_name = cust.loc[cust.code.eq(customer_code), "customer_name"].iloc[0]
                        eff_terr = (
                            territory.strip()
                            or str(asgn_map.get(customer_code, {}).get("territory", "") or "")
                            or str(loc_map.get(customer_code, "") or "")
                        )
                        insert_field_visit(
                            con,
                            visit_date=visit_date.isoformat(),
                            representative=rep,
                            customer_code=customer_code,
                            customer_name=customer_name,
                            purpose=purpose,
                            status=status,
                            outcome=outcome,
                            order_value=float(order_value),
                            next_followup=next_followup.isoformat() if next_followup else None,
                            notes=notes.strip(),
                            snapshot_key=key,
                            territory=eff_terr,
                            priority=priority,
                            acting_user_id=user_id,
                        )
                        st.session_state["visit_saved_msg"] = "Visit record saved."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    visits = load_field_visits(con)
    followups = load_visit_followups(con)
    if visits.empty:
        st.info(
            "No field visits have been recorded yet. Start by adding a planned visit or a completed visit above."
        )
        return

    visits["visit_date"] = pd.to_datetime(visits["visit_date"], errors="coerce")
    visits["next_followup"] = pd.to_datetime(visits["next_followup"], errors="coerce")
    today = pd.Timestamp(date.today())
    overdue_visits = visits[
        (visits.status == "Planned") & visits.visit_date.notna() & (visits.visit_date < today)
    ]
    completed = visits[visits.status.eq("Completed")]
    pending_fups = (
        followups[followups["status"].isin(["Pending", "In Progress"])]
        if not followups.empty
        else pd.DataFrame()
    )
    due_fups = (
        pending_fups[pd.to_datetime(pending_fups["followup_date"], errors="coerce") <= today]
        if not pending_fups.empty
        else pd.DataFrame()
    )

    v1, v2, v3, v4, v5 = st.columns(5)
    v1.metric("Visit records", len(visits))
    v2.metric("Completed visits", len(completed))
    v3.metric("Planned visits", int(visits.status.eq("Planned").sum()))
    v4.metric("Overdue planned visits", len(overdue_visits))
    v5.metric("Follow-ups due / pending", f"{len(due_fups)} / {len(pending_fups)}")

    st.markdown("**Follow-up management & closure**")
    if followups.empty:
        st.info("No follow-ups scheduled yet.")
    else:
        st.dataframe(followups, width="stretch", alt="Visit follow-ups register", hide_index=True)
        if can_manage:
            fup_map = followups.set_index("followup_id").to_dict("index")
            sel_fid = st.selectbox(
                "Select follow-up to update / close",
                followups["followup_id"].tolist(),
                format_func=lambda fid: f"#{fid} · {fup_map[fid]['customer_name']} · due {fup_map[fid]['followup_date']} ({fup_map[fid]['status']})",
                key="edit_followup_id",
            )
            cur_f = fup_map[sel_fid]
            with st.form("update_followup_form"):
                fu1, fu2, fu3, fu4 = st.columns(4)
                f_opts = ["Pending", "In Progress", "Completed", "Cancelled"]
                f_status = fu1.selectbox(
                    "Follow-up status",
                    f_opts,
                    index=f_opts.index(cur_f["status"]) if cur_f["status"] in f_opts else 0,
                )
                f_prio = fu2.selectbox(
                    "Priority",
                    list(VISIT_PRIORITIES),
                    index=list(VISIT_PRIORITIES).index(cur_f["priority"])
                    if cur_f["priority"] in VISIT_PRIORITIES
                    else 2,
                )
                f_rep = fu3.text_input("Assigned person", value=str(cur_f.get("assigned_to", "") or ""))
                f_dt = fu4.date_input(
                    "Follow-up date",
                    value=pd.to_datetime(cur_f["followup_date"], errors="coerce").date(),
                )
                f_notes = st.text_area("Follow-up notes", value=str(cur_f.get("notes", "") or ""))
                if st.form_submit_button("Update follow-up"):
                    try:
                        update_visit_followup(
                            con,
                            followup_id=int(sel_fid),
                            status=f_status,
                            assigned_to=f_rep,
                            followup_date=f_dt.isoformat(),
                            priority=f_prio,
                            notes=f_notes,
                            acting_user_id=user_id,
                        )
                        st.session_state["visit_saved_msg"] = f"Follow-up #{sel_fid} updated to {f_status}."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    st.markdown("**Visit register**")
    f1, f2, f3 = st.columns(3)
    rep_filter = f1.multiselect(
        "Filter by representative", sorted(visits.representative.dropna().unique().tolist())
    )
    status_filter = f2.multiselect(
        "Filter by status",
        sorted(visits.status.dropna().unique().tolist()),
        default=sorted(visits.status.dropna().unique().tolist()),
    )
    terr_opts = sorted([t for t in visits.get("territory", pd.Series(dtype=str)).dropna().unique().tolist() if str(t).strip()])
    terr_filter = f3.multiselect("Filter by territory", terr_opts)

    filtered = visits[visits.status.isin(status_filter)]
    if rep_filter:
        filtered = filtered[filtered.representative.isin(rep_filter)]
    if terr_filter and "territory" in filtered.columns:
        filtered = filtered[filtered.territory.isin(terr_filter)]

    display = filtered.copy()
    display["visit_date"] = display.visit_date.dt.strftime("%Y-%m-%d")
    display["next_followup"] = display.next_followup.dt.strftime("%Y-%m-%d")
    fields = [
        c
        for c in [
            "visit_id",
            "visit_date",
            "representative",
            "customer_code",
            "customer_name",
            "territory",
            "priority",
            "purpose",
            "schedule_source",
            "status",
            "outcome",
            "order_value",
            "next_followup",
            "followup_status",
            "notes",
        ]
        if c in display.columns
    ]
    st.dataframe(display[fields], width="stretch", height=360, alt="Field visit register", hide_index=True)
    csv_download(
        display[fields], "aaradhya_field_visit_register.csv", "Download filtered field visit register"
    )
    csv_download(
        visits.assign(
            visit_date=visits.visit_date.dt.strftime("%Y-%m-%d"),
            next_followup=visits.next_followup.dt.strftime("%Y-%m-%d"),
        )[fields],
        "aaradhya_all_field_visits.csv",
        "Download all field visits",
    )

    if can_manage:
        with st.expander("Update an existing visit's completion status / outcome"):
            v_map = visits.set_index("visit_id").to_dict("index")
            sel_vid = st.selectbox(
                "Select visit ID",
                visits["visit_id"].tolist(),
                format_func=lambda vid: f"#{vid} · {v_map[vid]['customer_name']} ({v_map[vid]['status']})",
                key="edit_visit_id",
            )
            cur_v = v_map[sel_vid]
            with st.form("update_visit_form"):
                uv1, uv2, uv3 = st.columns(3)
                st_opts = ["Planned", "Completed", "Cancelled", "No-show"]
                uv_status = uv1.selectbox(
                    "Visit status",
                    st_opts,
                    index=st_opts.index(cur_v["status"]) if cur_v["status"] in st_opts else 0,
                )
                out_opts = list(STANDARD_VISIT_OUTCOMES)
                if cur_v["outcome"] not in out_opts:
                    out_opts.append(cur_v["outcome"])
                uv_outcome = uv2.selectbox(
                    "Visit outcome", out_opts, index=out_opts.index(cur_v["outcome"])
                )
                uv_val = uv3.number_input(
                    "Manual reported order value (₹)",
                    min_value=0.0,
                    value=float(cur_v.get("order_value") or 0.0),
                    step=500.0,
                )
                cur_nf = pd.to_datetime(cur_v.get("next_followup"), errors="coerce")
                uv_fup = st.date_input(
                    "Next follow-up date (optional)",
                    value=cur_nf.date() if pd.notna(cur_nf) else None,
                    key="uv_next_followup",
                )
                uv_notes = st.text_area("Notes", value=str(cur_v.get("notes", "") or ""))
                if st.form_submit_button("Update visit"):
                    if uv_status == "Completed" and uv_outcome == "Pending":
                        st.error("Select an actual outcome for a completed visit.")
                    else:
                        try:
                            update_field_visit(
                                con,
                                visit_id=int(sel_vid),
                                status=uv_status,
                                outcome=uv_outcome,
                                order_value=float(uv_val),
                                notes=uv_notes,
                                next_followup=uv_fup.isoformat() if uv_fup else None,
                                acting_user_id=user_id,
                            )
                            st.session_state["visit_saved_msg"] = f"Visit #{sel_vid} updated."
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    st.markdown("**Sales representative activity dashboard**")
    conv_res = None
    if selected is not None:
        invdf = load_invoices(con, key)
        comp_v = visits[visits["status"] == "Completed"]
        if not invdf.empty and not comp_v.empty:
            conv_res = compute_visit_conversion(
                invdf, comp_v, selected.cutoff_date, lookahead_days=30, cust_df=cust
            )
    rep_dash = compute_rep_activity_dashboard(visits, followups, conv_res)
    if not rep_dash.empty:
        st.dataframe(
            rep_dash.style.format(
                {
                    "recorded_sales_following_visits": lambda v: format_inr(v),
                    "reported_order_value_manual": lambda v: format_inr(v),
                }
            ),
            width="stretch",
            alt="Representative activity dashboard",
            hide_index=True,
        )
        csv_download(
            rep_dash,
            "aaradhya_rep_activity_dashboard.csv",
            "Download representative activity CSV",
        )
    st.caption(
        "Order values reported during visits are manual entries, not reconciled Marg invoices. "
        "Do not use visit counts or post-visit sales as a standalone employee-performance score; "
        "territory mix, customer size, and observation windows matter."
    )

    st.divider()
    with st.container(border=True):
        st.markdown("**:material/location_on: Store GPS Geofencing & Check-in Verification**")
        st.caption("Used to verify that field visits are logged physically at the chemist shop (On-Site vs Remote) and to give field reps one-tap Google Maps navigation. First field check-in auto-pins unset stores, or reps/admins can pin GPS below.")
        geo_assign = load_customer_assignments(con)
        pinned_geo = pd.DataFrame()
        if not geo_assign.empty and "store_lat" in geo_assign.columns and "store_lng" in geo_assign.columns:
            pinned_geo = geo_assign[
                geo_assign["store_lat"].notna() & geo_assign["store_lng"].notna()
            ].copy()
        onsite_cnt = 0
        remote_cnt = 0
        if not tickets_df.empty and "gps_status" in tickets_df.columns:
            onsite_cnt += int((tickets_df["gps_status"] == "On-Site").sum())
            remote_cnt += int((tickets_df["gps_status"] == "Remote").sum())
        if not visits.empty and "gps_status" in visits.columns:
            onsite_cnt += int((visits["gps_status"] == "On-Site").sum())
            remote_cnt += int((visits["gps_status"] == "Remote").sum())
        with st.grid(3, gap="small"):
            st.metric("Stores GPS Pinned", f"{len(pinned_geo)} / {len(cust)}", border=True, height="stretch")
            st.metric("On-Site Check-ins", f"{onsite_cnt:,}", border=True, height="stretch")
            st.metric("Remote / Flagged", f"{remote_cnt:,}", border=True, height="stretch")
        if not pinned_geo.empty:
            cn_all = cust.set_index("code")["customer_name"].to_dict() if not cust.empty else {}
            pinned_geo["Store"] = pinned_geo["customer_code"].map(lambda c: cn_all.get(c, c))
            pinned_geo["Maps"] = pinned_geo.apply(
                lambda r: f"https://www.google.com/maps?q={float(r['store_lat']):.6f},{float(r['store_lng']):.6f}",
                axis=1,
            )
            st.dataframe(
                pinned_geo[["customer_code", "Store", "assigned_rep", "store_lat", "store_lng", "geofence_radius_m", "Maps"]],
                column_config={
                    "store_lat": st.column_config.NumberColumn("Latitude", format="%.5f"),
                    "store_lng": st.column_config.NumberColumn("Longitude", format="%.5f"),
                    "geofence_radius_m": st.column_config.NumberColumn("Radius", format="%d m"),
                    "Maps": st.column_config.LinkColumn("Google Maps", display_text="Open Map"),
                },
                width="stretch",
                hide_index=True,
                height=220,
                alt="Pinned Geo table (Visit Territory)",
            )
        if can_manage and not cust.empty:
            with st.expander("Set / update chemist store GPS coordinates & geofence radius"):
                c_opts = cust["code"].astype(str).tolist()
                cn_map = cust.set_index("code")["customer_name"].to_dict()
                geo_map = (
                    pinned_geo.set_index("customer_code")[["store_lat", "store_lng", "geofence_radius_m"]].to_dict("index")
                    if not pinned_geo.empty
                    else {}
                )
                with st.form("store_geocoord_form"):
                    gc1, gc2, gc3, gc4 = st.columns([2, 1, 1, 1])
                    geo_code = gc1.selectbox(
                        "Store",
                        c_opts,
                        format_func=lambda c: f"{cn_map.get(c, c)} ({c})",
                        key="vt_geo_code",
                    )
                    cur_g = geo_map.get(geo_code, {})
                    geo_lat = gc2.number_input("Store Latitude", value=float(cur_g.get("store_lat") or 0.0), format="%.6f", key="vt_geo_lat")
                    geo_lng = gc3.number_input("Store Longitude", value=float(cur_g.get("store_lng") or 0.0), format="%.6f", key="vt_geo_lng")
                    geo_rad = gc4.number_input("Radius (m)", min_value=25, max_value=5000, value=int(cur_g.get("geofence_radius_m") or 150), step=25, key="vt_geo_rad")
                    if st.form_submit_button("Save Store GPS Coordinates"):
                        if geo_lat == 0.0 and geo_lng == 0.0:
                            st.error("Enter valid non-zero store latitude & longitude.")
                        else:
                            save_store_geocoords(
                                con,
                                customer_code=geo_code,
                                store_lat=float(geo_lat),
                                store_lng=float(geo_lng),
                                geofence_radius_m=int(geo_rad),
                                acting_user_id=user_id,
                            )
                            st.success(f"Saved geofence ({geo_lat:.5f}, {geo_lng:.5f} @ {int(geo_rad)}m) for {cn_map.get(geo_code, geo_code)}.")
                            st.rerun()

    st.divider()
    with st.container(border=True):
        st.markdown("**:material/shopping_cart: Mobile SKU Orders & Marg Sales Order Export**")
        orders_df = load_mobile_orders(con, limit=300)
        if rep_ident_set and not orders_df.empty:
            orders_df = orders_df[
                orders_df["associate_name"].fillna("").astype(str).str.strip().isin(rep_ident_set)
            ].copy()
        if orders_df.empty:
            st.info("No field SKU orders captured yet. Sales reps can build SKU carts offline in Mobile Companion / Android APK.")
        else:
            pend_ord = orders_df[orders_df["status"] == "Submitted"]
            with st.grid(3, gap="small"):
                st.metric("Captured SKU Orders", f"{len(orders_df):,}", border=True, height="stretch")
                st.metric("Net Order Value", format_inr(float(orders_df["estimated_net"].sum())), border=True, height="stretch")
                st.metric("Pending Marg Export", f"{len(pend_ord):,}", border=True, height="stretch")
            st.dataframe(
                orders_df,
                column_config={
                    "order_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "gross_amount": st.column_config.NumberColumn("Gross", format="₹%.0f"),
                    "estimated_net": st.column_config.NumberColumn("Est. Net", format="₹%.0f"),
                    "total_free_qty": st.column_config.NumberColumn("Free Qty", format="%.1f"),
                },
                width="stretch",
                hide_index=True,
                alt="Mobile SKU Orders",
            )
            marg_so_df = build_marg_order_export_df(con)
            if not marg_so_df.empty:
                with st.container(horizontal=True):
                    csv_download(
                        marg_so_df,
                        f"marg_sales_order_import_{date.today().isoformat()}.csv",
                        "Download Marg-Importable SO CSV",
                    )
                    if can_manage and not pend_ord.empty:
                        if st.button("Mark Submitted Orders as Exported to Marg", type="primary", key="vt_mark_exported_btn"):
                            n_exp = mark_mobile_orders_exported(
                                con,
                                pend_ord["order_id"].tolist(),
                                acting_user_id=user_id,
                            )
                            st.success(f"Marked {n_exp} mobile order(s) as Exported to Marg.")
                            st.rerun()


def render_visit_conversion_tab(
    con, archive_dir: Path, selected, key: str, cust: pd.DataFrame | None = None
) -> None:
    """Render visit-to-sales conversion tab with purpose, territory, rep, and time-to-purchase."""
    st.subheader("Visit-to-sales conversion intelligence")
    st.caption(
        "Measures subsequent invoiced purchases after completed visits. This is an observed time association, not proof that a visit caused the sale."
    )
    invoice_count = ensure_invoice_detail(con, archive_dir, selected)
    if invoice_count == 0:
        st.warning(
            "Invoice-level detail is not available for this snapshot. Confirm that its original ZIP remains in the snapshots folder."
        )
        return

    lookahead = st.selectbox("Post-visit observation window (days)", [7, 14, 30, 60, 90], index=2)
    invdf = load_invoices(con, key)
    vdf = load_field_visits(con, completed_only=True)
    if vdf.empty:
        st.info(
            "No completed visits recorded yet. Record completed visits in the Field visits tab to begin measuring subsequent purchases."
        )
        return

    conv = compute_visit_conversion(invdf, vdf, selected.cutoff_date, lookahead, cust_df=cust)
    x1, x2, x3, x4, x5 = st.columns(5)
    x1.metric("Completed visits", f"{conv['total_visits']:,}")
    x2.metric("Visits followed by purchase", f"{conv['converted']:,}")
    x3.metric("Observed conversion rate", f"{conv['rate']:.1f}%")
    x4.metric("Subsequent invoiced sales", format_inr(conv["subsequent_sales"]))
    x5.metric(
        "Avg days to purchase",
        f"{conv['avg_days_to_purchase']:.1f} d" if conv["avg_days_to_purchase"] is not None else "N/A",
    )

    visit_out = conv["visit_out"]
    st.markdown("**Visit-level observed purchase outcomes**")
    st.dataframe(
        visit_out, width="stretch", height=360, alt="Visit-level observed purchase outcomes",
        hide_index=True,
    )
    csv_download(
        visit_out,
        "aaradhya_visit_to_sales_conversion.csv",
        "Download visit conversion report CSV",
    )

    if not visit_out.empty:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Conversion by representative**")
            st.dataframe(
                conv["rep_summary"],
                width="stretch",
                alt="Representative-wise observed conversion outcomes",
                hide_index=True,
            )
            csv_download(
                conv["rep_summary"],
                "aaradhya_representative_conversion_summary.csv",
                "Download representative conversion summary CSV",
            )
        with c2:
            st.markdown("**Conversion by visit purpose**")
            st.dataframe(
                conv["purpose_summary"],
                width="stretch",
                alt="Purpose-wise observed conversion outcomes",
                hide_index=True,
            )
        st.markdown("**Conversion by territory**")
        st.dataframe(
            conv["territory_summary"],
            width="stretch",
            alt="Territory-wise observed conversion outcomes",
            hide_index=True,
        )

    st.caption(
        f"{conv['immature']} completed visits are excluded from the conversion-rate denominator because the selected snapshot does not yet cover the full {lookahead}-day observation window after those visits. Each invoice is assigned at most once to the most recent preceding completed visit for that customer. This is an observed association, not causal attribution."
    )


def render_customer_coverage_tab(con, cust: pd.DataFrame) -> None:
    """Render customer and territory visit coverage tab."""
    st.subheader("Customer coverage and territory planning")
    st.caption(
        "Shows customer records with no recorded completed visit or an elapsed period since the latest completed visit. It does not establish market share, competitor coverage or unmet demand."
    )
    all_visits = load_field_visits(con, completed_only=True)
    assignments = load_customer_assignments(con)
    coverage, area_summary = compute_territory_coverage(
        cust, all_visits, assignments=assignments
    )

    a, b, c, d = st.columns(4)
    a.metric("Customers in selected snapshot", len(coverage))
    b.metric("No completed visit recorded", int(coverage.last_completed_visit.isna().sum()))
    c.metric("Last visit over 60 days", int((coverage.days_since_completed_visit > 60).sum()))
    d.metric("Visited within 30 days", int((coverage.days_since_completed_visit <= 30).sum()))

    st.markdown("**Territory / area summary**")
    st.dataframe(
        area_summary.sort_values(["no_completed_visit", "over_60_days"], ascending=False).style.format(
            {"recorded_sales": lambda v: format_inr(v), "no_visit_pct": "{:.1f}%"}
        ),
        width="stretch",
        alt="Territory coverage summary",
        hide_index=True,
    )
    csv_download(
        area_summary,
        "aaradhya_territory_coverage_summary.csv",
        "Download territory coverage summary CSV",
    )

    st.markdown("**Customer-level visit coverage**")
    statuses = sorted(coverage.visit_coverage_status.unique().tolist())
    selected_status = st.multiselect("Coverage status", statuses, default=statuses)
    areas = sorted(coverage.territory.unique().tolist())
    selected_areas = st.multiselect("Territory / area", areas, default=areas)
    covered = coverage[
        coverage.visit_coverage_status.isin(selected_status) & coverage.territory.isin(selected_areas)
    ].copy()
    covered["last_completed_visit"] = covered.last_completed_visit.dt.strftime("%Y-%m-%d")
    fields = [
        "code",
        "customer_name",
        "territory",
        "assigned_rep",
        "visit_coverage_status",
        "planning_priority",
        "last_completed_visit",
        "days_since_completed_visit",
        "last_visit_representative",
        "segment",
        "growth_score",
        "total_sales",
        "invoice_count",
    ]
    st.dataframe(
        covered[fields].sort_values(["planning_priority", "growth_score"], ascending=[True, False]),
        width="stretch",
        height=440,
        alt="Customer-level visit coverage",
        hide_index=True,
    )
    csv_download(
        covered[fields],
        "aaradhya_customer_visit_coverage.csv",
        "Download customer visit coverage CSV",
    )
    st.caption(
        "Coverage is based only on visit records entered in this application. A missing visit record means “not recorded here”, not proof that the customer was never visited. Location summaries depend on CITY and AREA fields in order.csv and optional territory assignments."
    )


def render_targets_attainment_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    *,
    current_user: dict,
) -> None:
    """Render monthly/quarterly target management and mdis.FINAL quota attainment."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    can_manage_targets = has_permission(current_user.get("role"), "manage_targets")

    st.subheader("Sales representative & territory target attainment")
    st.caption(
        "Evaluates sales targets strictly against validated mdis.FINAL invoices attributed via customer assignments "
        "(or customer CITY/AREA location for territories)."
    )
    if "target_msg" in st.session_state:
        st.success(st.session_state.pop("target_msg"))

    ensure_invoice_detail(con, archive_dir, selected)
    invdf = load_invoices(con, key)
    assignments = load_customer_assignments(con)
    visits = load_field_visits(con)
    targets = load_sales_targets(con)
    att = compute_target_attainment(targets, invdf, assignments, visits, cust)

    fin_runs = load_financial_reconciliation_runs(con)
    fin_m_tgt = load_financial_customer_metrics(con, int(fin_runs.iloc[0]["run_id"])) if not fin_runs.empty else pd.DataFrame()
    bkpi = compute_business_targets_and_collection_kpis(
        invdf,
        fin_m_tgt,
        cutoff_date=str(selected.cutoff_date) if selected is not None else "",
        cfg=load_config(),
    )
    with st.container(border=True):
        st.markdown(f"**:material/flag: Monthly Target Sale, {bkpi['fy_label']} Target & Collection Targets**")
        with st.grid(4, gap="small"):
            st.metric(
                f"Target Sale ({bkpi['current_month_label']})",
                format_inr(bkpi["current_month_sales"]),
                delta=f"{bkpi['monthly_attainment_pct']}% of {format_inr(bkpi['monthly_sales_target'])}",
                border=True,
                height="stretch",
            )
            st.metric(
                f"{bkpi['fy_label']} Target (12 × ₹9L)",
                format_inr(bkpi["fy_sales_target"]),
                delta=f"Achieved {format_inr(bkpi['fy_achieved_sales'])} ({bkpi['fy_attainment_pct']}%)",
                border=True,
                height="stretch",
            )
            st.metric(
                "Collection Target (> 30d)",
                format_inr(bkpi["collection_target_gt_30d"]) if bkpi["reconciled_available"] else "Run Recon",
                delta=f"Must Collect >90d: {format_inr(bkpi['must_collect_gt_90d'])}" if bkpi["reconciled_available"] else None,
                border=True,
                height="stretch",
            )
            st.metric(
                "Smooth-Run Dues (> 60d)",
                format_inr(bkpi["smooth_run_gt_60d"]) if bkpi["reconciled_available"] else "Run Recon",
                delta="Target: ₹0 (>60d cleared)" if bkpi["reconciled_available"] else None,
                delta_color="inverse",
                border=True,
                height="stretch",
            )

    if att.empty:
        st.info("No sales targets defined yet.")
    else:
        t1, t2, t3, t4 = st.columns(4)
        tot_target = float(att["target_sales"].sum())
        tot_actual = float(att["actual_sales_final"].sum())
        t1.metric("Active targets", f"{len(att):,}")
        t2.metric("Total target (₹)", format_inr(tot_target))
        t3.metric("Attributed actual (mdis.FINAL)", format_inr(tot_actual))
        t4.metric("Targets achieved", f"{int((att['status_band'] == 'Achieved').sum()):,} / {len(att):,}")

        chart_df = att.copy()
        chart_df["label"] = (
            chart_df["target_scope"] + ": " + chart_df["scope_value"] + " (" + chart_df["period_label"] + ")"
        )
        melted = chart_df.melt(
            id_vars=["label"],
            value_vars=["target_sales", "actual_sales_final"],
            var_name="Metric",
            value_name="Amount",
        )
        fig = px.bar(
            melted,
            x="label",
            y="Amount",
            color="Metric",
            barmode="group",
            title="Target vs attributed actual sales (mdis.FINAL)",
            labels={"label": "Target", "Amount": "Sales (₹)"},
        )
        fig.update_layout(height=300, margin=dict(l=20, r=20, t=40, b=20))
        st.plotly_chart(fig, width="stretch")

        st.dataframe(att, width="stretch", height=320, alt="Target quota attainment", hide_index=True)
        csv_download(att, "aaradhya_target_attainment.csv", "Download target attainment CSV")

    if not can_manage_targets:
        st.info(
            f"Role **{current_user.get('role')}** has read-only access to quota targets."
        )
        return

    st.divider()
    with st.form("upsert_target_form"):
        st.markdown("**Create or update representative / territory target**")
        c1, c2, c3, c4 = st.columns(4)
        t_scope = c1.selectbox("Scope", list(TARGET_SCOPES), key="tgt_scope")
        s_val = c2.text_input(
            "Rep or territory name", placeholder="e.g. Ramesh or Padampur · Main Road"
        )
        p_type = c3.selectbox("Period type", list(TARGET_PERIOD_TYPES), key="tgt_ptype")
        p_label = c4.text_input("Period label", placeholder="YYYY-MM (e.g. 2026-10) or YYYY-Q3")

        c5, c6, c7 = st.columns(3)
        t_sales = float(c5.number_input("Target sales (₹)", min_value=1000.0, value=100000.0, step=5000.0))
        t_visits = int(c6.number_input("Target completed visits", min_value=0, value=10, step=1))
        t_notes = c7.text_input("Notes (optional)")

        if st.form_submit_button("Save target", type="primary"):
            try:
                tid = upsert_sales_target(
                    con,
                    target_scope=t_scope,
                    scope_value=s_val,
                    period_type=p_type,
                    period_label=p_label,
                    target_sales=t_sales,
                    target_visits=t_visits,
                    notes=t_notes,
                    actor=actor,
                    acting_user_id=user_id,
                )
                st.session_state["target_msg"] = f"Saved target #{tid} ({t_scope}: {s_val.strip()})."
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    if not targets.empty:
        with st.expander("Remove a target"):
            t_map = targets.set_index("target_id").to_dict("index")
            del_tid = st.selectbox(
                "Select target to delete",
                targets["target_id"].tolist(),
                format_func=lambda tid: f"#{tid} · {t_map[tid]['target_scope']} {t_map[tid]['scope_value']} ({t_map[tid]['period_label']})",
                key="del_target_sel",
            )
            if st.button("Delete selected target"):
                try:
                    delete_sales_target(con, int(del_tid), actor=actor, acting_user_id=user_id)
                    st.session_state["target_msg"] = f"Deleted target #{del_tid}."
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))


def render_rep_scorecard_tab(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    cfg: dict,
    *,
    current_user: dict,
) -> None:
    """Render Phase 4 Sales Representative Intelligence & Normalized Weighted Scorecard."""
    st.subheader("Sales representative scorecard & attribution")
    st.caption(
        "Attributed strictly via BI customer_assignments (unmapped customers stay in Unassigned). "
        "Missing targets or financial data are excluded from weight denominator rather than penalized."
    )

    conv_win = int(
        st.segmented_control(
            "Productive visit conversion window (days)",
            [7, 14, 30],
            default=int(cfg.get("rep_scorecard", {}).get("visit_productivity_window_days", 14)),
            key="rep_sc_win_seg",
        )
        or 14
    )

    ensure_invoice_detail(con, archive_dir, selected)
    invdf = load_invoices(con, key)
    visits = load_field_visits(con)
    followups = load_visit_followups(con)
    assignments = load_customer_assignments(con)
    targets = load_sales_targets(con)
    fin_runs = load_financial_reconciliation_runs(con)
    fin_metrics = (
        load_financial_customer_metrics(con, int(fin_runs.iloc[0]["run_id"]))
        if not fin_runs.empty
        else pd.DataFrame()
    )

    rep_df = compute_rep_scorecard(
        cust_df=cust,
        invdf=invdf,
        visits_df=visits,
        followups_df=followups,
        assignments_df=assignments,
        targets_df=targets,
        fin_metrics_df=fin_metrics,
        cutoff_date=str(selected.cutoff_date),
        window_days=conv_win,
        cfg=cfg,
    )
    save_rep_performance_metrics(
        con,
        snapshot_key=key,
        rep_df=rep_df,
        period_start=str(selected.period_start),
        period_end=str(selected.period_end),
        run_by=str(current_user.get("username", "system")),
    )

    scoped = filter_dataframe_for_rep_role(rep_df, current_user=current_user, rep_col="salesman_code")
    if str(current_user.get("role", "")) == "Sales Representative":
        st.info("Sales Representative scope active: showing only your assigned representative record.", icon=":material/lock:")

    if scoped.empty:
        st.info("No representative scorecard rows match your current scope/assignments.")
        return

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Representatives tracked", f"{len(scoped[scoped['salesman_code'] != 'Unassigned']):,}")
    k2.metric("Validated sales (attributed)", format_inr(float(scoped[scoped["salesman_code"] != "Unassigned"]["validated_sales"].sum())))
    k3.metric("Productive visits", f"{int(scoped['productive_visit_count'].sum()):,}")
    k4.metric("Unassigned sales", format_inr(float(rep_df.loc[rep_df["salesman_code"] == "Unassigned", "validated_sales"].sum())))

    st.dataframe(scoped, width="stretch", height=360, hide_index=True, alt="Representative performance scorecard")
    csv_download(scoped, "aaradhya_rep_scorecard.csv", "Download representative scorecard CSV")


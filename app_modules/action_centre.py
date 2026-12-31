"""Central Action Centre and Customer Opportunity Register UI."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.action_engine import (
    ACTION_PRIORITIES,
    ACTION_STATUSES,
    ACTIVE_ACTION_STATUSES,
    OPPORTUNITY_STATUSES,
    OPPORTUNITY_TYPES,
    TASK_CLOSURE_OUTCOMES,
    compute_action_metrics,
    create_manual_task,
    create_opportunity,
    load_action_history,
    load_actions,
    load_opportunities,
    sync_actions_for_snapshot,
    update_action,
    update_opportunity,
)
from core.database import load_field_visits


def render_action_centre_tab(
    con, key: str, cust: pd.DataFrame, cfg: dict, *, current_user: dict
) -> None:
    """Render prioritised Action Centre, tracking workflow, Opportunity Register, and v1.5 plan."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")

    st.subheader("Central action centre & opportunity register")
    st.caption(
        "Converts customer intelligence and overdue follow-ups into deduplicated, assignable, trackable actions."
    )

    if "action_msg" in st.session_state:
        st.success(st.session_state.pop("action_msg"))

    visits = load_field_visits(con)

    # Seed initial open actions once if actions table is completely empty (never duplicates on refresh).
    existing_actions = load_actions(con)
    if existing_actions.empty and not cust.empty and can_manage:
        sync_actions_for_snapshot(
            con, key, cust, visits, cfg, include_normal=False, acting_user_id=user_id
        )
        existing_actions = load_actions(con)

    metrics = compute_action_metrics(existing_actions)
    m1, m2, m3, m4, m5, m6, m7 = st.columns(7)
    m1.metric("Open actions", f"{metrics['total_open']:,}")
    m2.metric("High/Critical open", f"{metrics['high_priority_open']:,}")
    m3.metric("Overdue", f"{metrics['overdue_actions']:,}")
    m4.metric("Completed (7d)", f"{metrics['completed_this_week']:,}")
    m5.metric("Dismissed", f"{metrics['dismissed_count']:,}")
    m6.metric("Completion %", f"{metrics['completion_pct']:.1f}%")
    m7.metric(
        "Avg days to close",
        f"{metrics['avg_days_to_close']:.1f}" if metrics["avg_days_to_close"] is not None else "N/A",
    )

    if can_manage:
        s1, s2 = st.columns([1.2, 2.8])
        include_norm = s1.checkbox("Include Normal maintenance", value=False, key="sync_include_normal")
        if s2.button("Sync / generate actions from snapshot (deduplicated)", type="primary"):
            res = sync_actions_for_snapshot(
                con, key, cust, visits, cfg, include_normal=include_norm, acting_user_id=user_id
            )
            st.session_state["action_msg"] = (
                f"Action sync complete: {res['created']} new actions created, "
                f"{res['skipped_duplicates']} active/cooldown duplicates skipped."
            )
            st.rerun()
    else:
        st.info(f"Role **{current_user.get('role')}** has read-only access to the Action Centre.")

    st.markdown("**Prioritised action queue**")
    if existing_actions.empty:
        st.info("No actions currently recorded.")
    else:
        f1, f2, f3 = st.columns(3)
        status_opts = [s for s in ACTION_STATUSES if s in set(existing_actions["status"])]
        default_status = [s for s in ACTIVE_ACTION_STATUSES if s in status_opts] or status_opts
        sel_status = f1.multiselect("Status", ACTION_STATUSES, default=default_status, key="act_status_f")
        sel_prio = f2.multiselect("Priority", ACTION_PRIORITIES, default=list(ACTION_PRIORITIES), key="act_prio_f")
        reps = sorted([r for r in existing_actions["assigned_to"].unique().tolist() if str(r).strip()])
        default_reps = []
        if str(current_user.get("role", "")) == "Sales Representative":
            identities = {
                str(current_user.get("username", "")).strip().lower(),
                str(current_user.get("display_name", "")).strip().lower(),
            } - {""}
            default_reps = [r for r in reps if r.strip().lower() in identities]
            st.info(
                "Executive scope: use the **Update / assign / close an action** form below to update status for your assigned parties."
            )
        sel_rep = f3.multiselect("Assigned representative", reps, default=default_reps, key="act_rep_f")

        view = existing_actions[
            existing_actions["status"].isin(sel_status)
            & existing_actions["priority"].isin(sel_prio)
        ].copy()
        if sel_rep:
            view = view[view["assigned_to"].isin(sel_rep)]

        display_cols = [
            "action_id",
            "priority",
            "status",
            "customer_code",
            "customer_name",
            "action_category",
            "suggested_action",
            "reason",
            "assigned_to",
            "due_date",
            "outcome",
            "dismiss_reason",
            "completed_at",
        ]
        st.dataframe(view[display_cols], width="stretch", height=360, alt="Prioritised action queue", hide_index=True)
        csv_download(view[display_cols], "aaradhya_action_centre.csv", "Download action queue CSV")

        if can_manage:
            st.markdown("**Update / assign / close an action**")
            action_ids = existing_actions["action_id"].tolist()
            act_map = existing_actions.set_index("action_id").to_dict("index")
            sel_aid = st.selectbox(
                "Select action ID",
                action_ids,
                format_func=lambda aid: f"#{aid} · [{act_map[aid]['priority']}] {act_map[aid]['customer_name']} — {act_map[aid]['action_category']} ({act_map[aid]['status']})",
                key="edit_action_id",
            )
            cur_act = act_map[sel_aid]
            with st.form("update_action_form"):
                u1, u2, u3 = st.columns(3)
                new_status = u1.selectbox(
                    "New status",
                    list(ACTION_STATUSES),
                    index=list(ACTION_STATUSES).index(cur_act["status"]),
                )
                assigned_to = u2.text_input(
                    "Assigned representative", value=str(cur_act.get("assigned_to", "") or "")
                )
                cur_due = pd.to_datetime(cur_act.get("due_date"), errors="coerce")
                due_val = cur_due.date() if pd.notna(cur_due) else None
                due_date = u3.date_input("Due date", value=due_val)

                u4, u5, u6 = st.columns(3)
                cur_out = str(cur_act.get("outcome", "") or "")
                out_opts = ["", *TASK_CLOSURE_OUTCOMES]
                if cur_out and cur_out not in out_opts:
                    out_opts.append(cur_out)
                outcome = u4.selectbox(
                    "Closure outcome (when Completed)",
                    out_opts,
                    index=out_opts.index(cur_out) if cur_out in out_opts else 0,
                )
                next_due_date = u5.date_input(
                    "Promise / Next Due Date (for Payment Promise / Missed visit)",
                    value=None,
                    key="edit_action_next_due",
                )
                dismiss_reason = u6.text_input(
                    "Dismissal reason (mandatory when Dismissed)",
                    value=str(cur_act.get("dismiss_reason", "") or ""),
                )
                notes = st.text_area("Notes", value=str(cur_act.get("notes", "") or ""))
                if st.form_submit_button("Save action update", type="primary"):
                    try:
                        res_u = update_action(
                            con,
                            action_id=int(sel_aid),
                            new_status=new_status,
                            assigned_to=assigned_to,
                            due_date=due_date.isoformat() if due_date else None,
                            outcome=outcome,
                            next_due_date=next_due_date.isoformat() if next_due_date else None,
                            dismiss_reason=dismiss_reason,
                            notes=notes,
                            actor=actor,
                            acting_user_id=user_id,
                        )
                        re_id = res_u.get("reassigned_action_id") if isinstance(res_u, dict) else None
                        if re_id:
                            st.session_state["action_msg"] = f"Updated task #{sel_aid} to {new_status} and auto-reassigned Pending task #{re_id}."
                        else:
                            st.session_state["action_msg"] = f"Updated action #{sel_aid} to {new_status}."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

            with st.expander("Create New Task (Starts Pending — Client, Context, Assignee, Due Date required)"):
                with st.form("create_manual_task_form", clear_on_submit=True):
                    tc1, tc2 = st.columns(2)
                    c_opts = cust["code"].astype(str).tolist() if not cust.empty else []
                    cn_map = cust.set_index("code")["customer_name"].to_dict() if not cust.empty else {}
                    t_client = tc1.selectbox(
                        "Client",
                        c_opts,
                        format_func=lambda c: f"{cn_map.get(c, c)} ({c})",
                        key="new_task_client",
                    )
                    t_assignee = tc2.text_input("Assignee", value=actor, key="new_task_assignee")
                    tc3, tc4 = st.columns([2, 1])
                    t_context = tc3.text_input("Task Context", placeholder="e.g. Follow up on pending bill / pitch new SKU", key="new_task_context")
                    t_due = tc4.date_input("Due Date", value=date.today(), key="new_task_due")
                    if st.form_submit_button("Create Pending Task", type="primary"):
                        try:
                            new_aid = create_manual_task(
                                con,
                                customer_code=t_client,
                                customer_name=cn_map.get(t_client, t_client),
                                context=t_context,
                                assigned_to=t_assignee,
                                due_date=t_due.isoformat(),
                                actor=actor,
                                acting_user_id=user_id,
                            )
                            st.session_state["action_msg"] = f"Created Pending task #{new_aid} for {cn_map.get(t_client, t_client)}."
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

            with st.expander("Action change history"):
                hist_df = load_action_history(con, int(sel_aid))
                if hist_df.empty:
                    st.info("No history recorded for this action.")
                else:
                    st.dataframe(hist_df, width="stretch", alt="Action status history", hide_index=True)

    st.divider()
    st.subheader("Customer opportunity register")
    if can_manage:
        with st.form("create_opportunity_form", clear_on_submit=True):
            st.markdown("**Log a new customer growth opportunity**")
            o1, o2, o3 = st.columns(3)
            opp_cust = o1.selectbox(
                "Customer",
                cust.sort_values("customer_name").code.tolist(),
                format_func=lambda x: f"{x} · {cust.loc[cust.code.eq(x), 'customer_name'].iloc[0]}",
            )
            opp_type = o2.selectbox("Opportunity type", list(OPPORTUNITY_TYPES))
            opp_prio = o3.selectbox("Priority", list(ACTION_PRIORITIES), index=2)
            o4, o5, o6 = st.columns(3)
            opp_rep = o4.text_input("Assigned sales representative", placeholder="Enter representative name")
            opp_status = o5.selectbox("Initial status", list(OPPORTUNITY_STATUSES))
            opp_fup = o6.date_input("Follow-up date (optional)", value=None)
            opp_action = st.text_input(
                "Proposed action", placeholder="Describe the concrete commercial follow-up"
            )
            opp_notes = st.text_area("Notes", placeholder="Context from customer history or visit")
            if st.form_submit_button("Add opportunity", type="primary"):
                try:
                    cname = cust.loc[cust.code.eq(opp_cust), "customer_name"].iloc[0]
                    oid = create_opportunity(
                        con,
                        snapshot_key=key,
                        customer_code=opp_cust,
                        customer_name=cname,
                        opportunity_type=opp_type,
                        priority=opp_prio,
                        assigned_rep=opp_rep,
                        proposed_action=opp_action,
                        followup_date=opp_fup.isoformat() if opp_fup else None,
                        status=opp_status,
                        notes=opp_notes,
                        acting_user_id=user_id,
                    )
                    st.session_state["action_msg"] = f"Opportunity #{oid} created."
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    opps = load_opportunities(con)
    if opps.empty:
        st.info("No customer opportunities logged yet.")
    else:
        st.dataframe(opps, width="stretch", height=280, alt="Customer opportunity register", hide_index=True)
        csv_download(opps, "aaradhya_opportunity_register.csv", "Download opportunity register CSV")

        if can_manage:
            opp_map = opps.set_index("opportunity_id").to_dict("index")
            sel_oid = st.selectbox(
                "Update opportunity",
                opps["opportunity_id"].tolist(),
                format_func=lambda oid: f"#{oid} · {opp_map[oid]['customer_name']} — {opp_map[oid]['opportunity_type']} ({opp_map[oid]['status']})",
                key="edit_opp_id",
            )
            cur_opp = opp_map[sel_oid]
            with st.form("update_opportunity_form"):
                e1, e2, e3 = st.columns(3)
                e_status = e1.selectbox(
                    "Status",
                    list(OPPORTUNITY_STATUSES),
                    index=list(OPPORTUNITY_STATUSES).index(cur_opp["status"]),
                )
                e_rep = e2.text_input("Assigned representative", value=str(cur_opp.get("assigned_rep", "") or ""))
                cur_ofup = pd.to_datetime(cur_opp.get("followup_date"), errors="coerce")
                e_fup = e3.date_input("Follow-up date", value=cur_ofup.date() if pd.notna(cur_ofup) else None)
                e_out = st.text_input("Outcome", value=str(cur_opp.get("outcome", "") or ""))
                e_notes = st.text_area("Notes", value=str(cur_opp.get("notes", "") or ""))
                if st.form_submit_button("Update opportunity"):
                    try:
                        update_opportunity(
                            con,
                            opportunity_id=int(sel_oid),
                            status=e_status,
                            assigned_rep=e_rep,
                            followup_date=e_fup.isoformat() if e_fup else None,
                            outcome=e_out,
                            notes=e_notes,
                            acting_user_id=user_id,
                        )
                        st.session_state["action_msg"] = f"Opportunity #{sel_oid} updated."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    with st.expander("Customer-wise field action plan (v1.5 snapshot rules)"):
        actions_df = cust[
            [
                "code",
                "customer_name",
                "city",
                "area",
                "segment",
                "behaviour_score",
                "growth_score",
                "growth_rank",
                "total_sales",
                "invoice_count",
                "avg_bill",
                "last_purchase",
                "days_since",
                "recommended_actions",
            ]
        ].sort_values(["days_since", "growth_score"], ascending=[False, False])
        st.dataframe(actions_df, width="stretch", height=400, alt="Customer field action plan", hide_index=True)
        csv_download(
            actions_df, "aaradhya_customer_action_plan.csv", "Download customer action-plan CSV"
        )

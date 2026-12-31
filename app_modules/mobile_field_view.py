"""Mobile-first Field Companion module inside the Streamlit application (v2.1.0)."""

from __future__ import annotations

import socket
import uuid
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from core.auth import has_permission
from core.config import APK_FILENAME, APP_VERSION
from core.mobile_sync import build_mobile_bootstrap_payload, process_mobile_sync_batch


def _mdns_host() -> str:
    """Return lowercase `<hostname>.local` mDNS host so mobile URLs stay fixed across DHCP runs."""
    try:
        raw = socket.gethostname().strip().lower()
        if raw:
            return raw if raw.endswith(".local") else f"{raw}.local"
    except Exception:
        pass
    return ""


def _detect_host_ips() -> list[str]:
    """Return local non-loopback IPv4 addresses (LAN / Tailscale) for mobile device links."""
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def render_mobile_field_section(
    con,
    snapshot_key: str,
    current_user: dict,
    cfg: dict,
) -> None:
    """Render mobile-first Field Sales Companion aligned with the offline PWA (/mobile/)."""
    st.subheader(":material/smartphone: Mobile Field Companion")
    st.caption(
        "Streamlined chemist beat view, quick visit logging, follow-up updates, collection promises, "
        "near-expiry pitch batches, and Rep Scorecard."
    )

    payload = build_mobile_bootstrap_payload(
        con,
        user=current_user,
        snapshot_key=snapshot_key,
        cfg=cfg,
    )
    customers = payload.get("customers", [])
    followups = payload.get("open_followups", [])
    assigned_actions = payload.get("assigned_actions", [])
    commitments = payload.get("open_commitments", [])
    status_options = payload.get("party_status_options", ["Pending", "In Progress", "Contacted", "Order Received", "Payment Promised", "Completed", "Deferred"])
    visit_tickets = payload.get("visit_tickets", [])
    scheduled_visits = payload.get("scheduled_visits", [])
    recent_visits = payload.get("recent_visits", [])
    scorecard = payload.get("rep_scorecard", [])
    near_expiry = payload.get("priority_expiry_batches", [])
    party_ledgers = payload.get("party_ledgers", [])
    can_write = has_permission(current_user.get("role"), "manage_field_visits")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Assigned Chemists", len(customers))
    c2.metric("Party Ledgers", len(party_ledgers))
    c3.metric("Open Follow-ups", len(followups))
    c4.metric("0-90d Expiry SKUs", len(near_expiry))

    tabs = st.tabs(
        [
            ":material/calendar_month: Beat Plan & Dues",
            ":material/receipt_long: Party Ledgers",
            ":material/medication: Log Visit",
            ":material/checklist: Follow-ups & Commitments",
            ":material/badge: Scorecard, Stock & APK",
        ]
    )

    with tabs[0]:
        if not customers:
            st.info("No chemists found in your assigned scope for this snapshot.")
        else:
            q = st.text_input("Search chemist, code, city, or area", key="mob_search_cust")
            cdf = pd.DataFrame(customers)
            if q.strip():
                ql = q.strip().lower()
                mask = (
                    cdf["customer_name"].str.lower().str.contains(ql, na=False)
                    | cdf["code"].str.lower().str.contains(ql, na=False)
                    | cdf["city"].str.lower().str.contains(ql, na=False)
                    | cdf["area"].str.lower().str.contains(ql, na=False)
                )
                cdf = cdf[mask]
            show_cols = [
                c
                for c in [
                    "code",
                    "customer_name",
                    "city",
                    "area",
                    "assigned_rep",
                    "first_visit_date",
                    "visit_gap_days",
                    "next_visit_date",
                    "whatsapp_number",
                    "assignment_status",
                    "assignment_notes",
                    "days_since",
                    "segment",
                    "reconciliation_status",
                    "verified_overdue",
                    "financial_risk_band",
                ]
                if c in cdf.columns
            ]
            st.dataframe(cdf[show_cols], width="stretch", hide_index=True, alt="Cdf table (Mobile Field)")

            assigned_custs = [
                c for c in customers if str(c.get("assigned_rep") or "").strip() not in ("", "Unassigned")
            ]
            if can_write and assigned_custs:
                st.markdown("##### Update Assigned Party Status")
                p_opts = {
                    f"{c['customer_name']} ({c['code']}) · [{c.get('assignment_status') or 'Pending'}]": c
                    for c in assigned_custs
                }
                with st.form("mob_party_status_form"):
                    sel_p = st.selectbox("Assigned party", list(p_opts.keys()), key="mob_ps_sel")
                    chosen_p = p_opts[sel_p]
                    cur_pst = str(chosen_p.get("assignment_status") or "Pending")
                    new_pst = st.selectbox(
                        "Status",
                        status_options,
                        index=status_options.index(cur_pst) if cur_pst in status_options else 0,
                        key="mob_ps_status",
                    )
                    pst_note = st.text_input(
                        "Remark / update note",
                        value=str(chosen_p.get("assignment_notes") or ""),
                        key="mob_ps_note",
                    )
                    if st.form_submit_button("Update Party Status", width="stretch"):
                        res = process_mobile_sync_batch(
                            con,
                            user=current_user,
                            snapshot_key=snapshot_key,
                            items=[
                                {
                                    "client_uuid": f"st-{uuid.uuid4()}",
                                    "entity_type": "party_status",
                                    "payload": {
                                        "customer_code": chosen_p["code"],
                                        "status": new_pst,
                                        "notes": pst_note.strip(),
                                    },
                                }
                            ],
                        )
                        if res["applied"] == 1:
                            st.success(f"Updated {chosen_p['customer_name']} status to {new_pst}.")
                            st.rerun()
                        else:
                            st.warning(res["results"][0].get("error", "Could not update status."))

        with st.expander(f"Priority near-expiry liquidation stock (0-90 days · {len(near_expiry)} batches)"):
            if near_expiry:
                st.dataframe(pd.DataFrame(near_expiry), width="stretch", hide_index=True, alt="Mobile Field data table")
            else:
                st.info("No 0-90 day near-expiry batches available in this snapshot.")

        with tabs[1]:
                st.markdown(":material/receipt_long: Party Ledgers & Open Bills")
        if not party_ledgers:
            st.info("No party ledger records available in your assigned scope.")
        else:
            lq = st.text_input("Search party name, code, or rep", key="mob_search_ledger")
            filtered_l = [
                l
                for l in party_ledgers
                if not lq.strip()
                or lq.strip().lower() in l["account_name"].lower()
                or lq.strip().lower() in l["account_code"].lower()
                or lq.strip().lower() in l["assigned_rep"].lower()
            ]
            if not filtered_l:
                st.info("No party ledgers match your search.")
            else:
                sum_df = pd.DataFrame(
                    [
                        {
                            "Code": l["account_code"],
                            "Party Name": l["account_name"],
                            "Status": l["reconciliation_status"],
                            "Opening": l["ledger_opening"],
                            "Debits": l["ledger_debits"],
                            "Credits": l["ledger_credits"],
                            "Closing": l["ledger_closing"],
                            "90+d": l["buckets"]["d90_plus"],
                            "Last Pay Date": (l.get("last_payment") or {}).get("date", "-"),
                            "Last Pay INR": (l.get("last_payment") or {}).get("amount"),
                            "Last Pay Bill": (l.get("last_payment") or {}).get("bill_no", "-"),
                            "Pay Days": (l.get("last_payment") or {}).get("days"),
                            "Last Ord Date": (l.get("last_order") or {}).get("date", "-"),
                            "Last Ord INR": (l.get("last_order") or {}).get("amount"),
                            "Last Ord Bill": (l.get("last_order") or {}).get("bill_no", "-"),
                            "Ord Days": (l.get("last_order") or {}).get("days"),
                            "Open Bills": len(l["open_bills"]),
                        }
                        for l in filtered_l
                    ]
                )
                st.dataframe(sum_df, width="stretch", hide_index=True, alt="Sum table (Mobile Field)")
                l_opts = {f"{l['account_name']} ({l['account_code']})": l for l in filtered_l}
                sel_l = st.selectbox("Inspect full party ledger & pending bills", list(l_opts.keys()), key="mob_sel_ledger")
                chosen_l = l_opts[sel_l]
                lc1, lc2, lc3, lc4 = st.columns(4)
                lc1.metric("Opening", f"INR {chosen_l['ledger_opening']:,.2f}")
                lc2.metric("Debits / Credits", f"{chosen_l['ledger_debits']:,.0f} / {chosen_l['ledger_credits']:,.0f}")
                lc3.metric("Closing Balance", f"INR {chosen_l['ledger_closing']:,.2f}")
                lc4.metric("90+ Days Due", f"INR {chosen_l['buckets']['d90_plus']:,.2f}")

                lp = chosen_l.get("last_payment")
                lo = chosen_l.get("last_order")
                tc1, tc2 = st.columns(2)
                if lp:
                    tc1.metric(
                        f"Last Payment ({lp['date']} · {lp.get('days', '-')}d ago)",
                        f"INR {lp['amount']:,.2f}",
                        f"Bill: {lp.get('bill_no') or '-'}",
                    )
                else:
                    tc1.info("Last Payment: No receipt recorded")
                if lo:
                    tc2.metric(
                        f"Last Order ({lo['date']} · {lo.get('days', '-')}d ago)",
                        f"INR {lo['amount']:,.2f}",
                        f"Bill: {lo.get('bill_no') or '-'}",
                    )
                else:
                    tc2.info("Last Order: No order recorded")
                if chosen_l["open_bills"]:
                    st.markdown("##### Open Bills / Vouchers")
                    st.dataframe(pd.DataFrame(chosen_l["open_bills"]), width="stretch", hide_index=True, alt="Mobile Field data table")
                else:
                    st.info("No pending open bills for this party.")
                if chosen_l["adjustments"]:
                    st.markdown("##### Unallocated Receipts & Adjustments")
                    st.dataframe(pd.DataFrame(chosen_l["adjustments"]), width="stretch", hide_index=True, alt="Mobile Field data table")

    with tabs[2]:
        if not can_write:
            st.info("Read-only access: logging field visits is disabled for this role.")
        elif not customers:
            st.info("No assigned chemists available to log a visit.")
        else:
            cust_opts = {f"{c['customer_name']} ({c['code']})": c for c in customers}
            with st.form("mob_log_visit_form", clear_on_submit=True):
                sel_label = st.selectbox("Chemist", list(cust_opts.keys()))
                v_date = st.date_input("Visit date", value=date.today())
                purpose = st.selectbox(
                    "Purpose",
                    [
                        "Order collection",
                        "Payment recovery",
                        "Dormancy reactivation",
                        "Near-expiry pitch",
                        "Relationship check-in",
                    ],
                )
                status = st.selectbox("Status", ["Completed", "Scheduled", "Attempted"])
                outcome = st.selectbox(
                    "Outcome",
                    [
                        "Order received",
                        "Payment promised",
                        "Follow-up required",
                        "Owner unavailable",
                        "No order",
                    ],
                )
                order_val = st.number_input("Order value (INR)", min_value=0.0, step=100.0, value=0.0)
                add_fup = st.checkbox("Schedule next follow-up", value=False)
                next_fup = st.date_input("Next follow-up date", value=date.today())
                prio = st.selectbox("Priority", ["High", "Medium", "Low"], index=1)
                notes = st.text_area("Visit notes", placeholder="Order feedback or payment remark")
                submitted = st.form_submit_button("Save Field Visit", width="stretch")

                if submitted:
                    chosen = cust_opts[sel_label]
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "visit",
                                "payload": {
                                    "visit_date": v_date.isoformat(),
                                    "customer_code": chosen["code"],
                                    "customer_name": chosen["customer_name"],
                                    "purpose": purpose,
                                    "status": status,
                                    "outcome": outcome,
                                    "order_value": float(order_val),
                                    "next_followup": next_fup.isoformat() if add_fup else None,
                                    "priority": prio,
                                    "notes": notes.strip(),
                                    "territory": chosen.get("territory", ""),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success("Field visit saved and synced.")
                        st.rerun()
                    else:
                        err = res["results"][0].get("error", "Could not save visit.")
                        st.warning(err)

        if visit_tickets and can_write:
            st.markdown(":material/assignment: Open Store Visit Tickets (Auto-Recurring)")
            vt_opts = {
                f"Ticket #{t['ticket_id']} · {t['customer_name']} ({t['scheduled_date']} · Gap {t['gap_days']}d)": t
                for t in visit_tickets
            }
            with st.form("mob_update_visit_ticket_form"):
                sel_vt = st.selectbox("Assigned Visit Ticket", list(vt_opts.keys()), key="mob_vt_sel")
                vt_item = vt_opts[sel_vt]
                vt_st = st.selectbox("Ticket Status", ["Completed", "Missed", "Rescheduled", "In Progress"], key="mob_vt_st")
                vt_out = st.selectbox(
                    "Visit Outcome",
                    [
                        "Order received",
                        "Payment promised",
                        "Follow-up required",
                        "Owner unavailable",
                        "No order",
                    ],
                    key="mob_vt_out",
                )
                vt_val = st.number_input("Order value (INR)", min_value=0.0, step=100.0, value=0.0, key="mob_vt_val")
                vt_notes = st.text_input("Ticket outcome remarks", value=str(vt_item.get("notes") or ""), key="mob_vt_notes")
                if st.form_submit_button("Update Ticket & Generate Next Ticket", width="stretch"):
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "ticket_update",
                                "payload": {
                                    "ticket_id": vt_item["ticket_id"],
                                    "status": vt_st,
                                    "visit_outcome": vt_out,
                                    "order_value": float(vt_val),
                                    "notes": vt_notes.strip(),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success(f"Ticket #{vt_item['ticket_id']} updated; next recurring ticket queued automatically.")
                        st.rerun()
                    else:
                        st.warning(res["results"][0].get("error", "Could not update visit ticket."))

        if scheduled_visits and can_write:
            st.markdown("**:material/calendar_month: Scheduled Store Visits (Update Outcome)**")
            sv_opts = {
                f"#{v['visit_id']} · {v['customer_name']} ({v['visit_date']} · {v['status']})": v
                for v in scheduled_visits
            }
            with st.form("mob_update_sched_visit_form"):
                sel_sv = st.selectbox("Scheduled beat visit", list(sv_opts.keys()), key="mob_sv_sel")
                sv_item = sv_opts[sel_sv]
                sv_st = st.selectbox("Status", ["Completed", "Attempted", "Cancelled", "No-show"], key="mob_sv_st")
                sv_out = st.selectbox(
                    "Visit outcome",
                    [
                        "Order received",
                        "Payment promised",
                        "Follow-up required",
                        "Owner unavailable",
                        "No order",
                    ],
                    key="mob_sv_out",
                )
                sv_val = st.number_input(
                    "Order value (INR)",
                    min_value=0.0,
                    step=100.0,
                    value=float(sv_item.get("order_value") or 0.0),
                    key="mob_sv_val",
                )
                sv_notes = st.text_input("Outcome notes", value=str(sv_item.get("notes") or ""), key="mob_sv_notes")
                if st.form_submit_button("Update Visit Status & Advance Beat", width="stretch"):
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "visit_update",
                                "payload": {
                                    "visit_id": sv_item["visit_id"],
                                    "status": sv_st,
                                    "outcome": sv_out,
                                    "order_value": float(sv_val),
                                    "notes": sv_notes.strip(),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success(f"Visit #{sv_item['visit_id']} updated cleanly.")
                        st.rerun()
                    else:
                        st.warning(res["results"][0].get("error", "Could not update scheduled visit."))

        if recent_visits:
            st.markdown(":material/history: Recent Visits")
            st.dataframe(pd.DataFrame(recent_visits).head(15), width="stretch", hide_index=True, alt="Mobile Field data table")

    with tabs[3]:
        st.markdown(":material/assignment_ind: Assigned Party Actions")
        if assigned_actions and can_write:
            act_opts = {
                f"#{a['action_id']} · {a['customer_name']} — {a['action_category']} [{a['status']}]": a
                for a in assigned_actions
            }
            with st.form("mob_action_update_form"):
                sel_act = st.selectbox("Select assigned action", list(act_opts.keys()))
                new_ast = st.selectbox("New status", ["In Progress", "Completed", "Dismissed"])
                act_note = st.text_input("Remark / outcome", value="Updated in Mobile Field App")
                if st.form_submit_button("Update Action Status", width="stretch"):
                    target_a = act_opts[sel_act]
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "action_update",
                                "payload": {
                                    "action_id": target_a["action_id"],
                                    "status": new_ast,
                                    "outcome": act_note.strip(),
                                    "dismiss_reason": act_note.strip() if new_ast == "Dismissed" else "",
                                    "notes": act_note.strip(),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success(f"Action #{target_a['action_id']} updated to {new_ast}.")
                        st.rerun()
                    else:
                        st.warning(res["results"][0].get("error", "Could not update action."))
        elif assigned_actions:
            st.dataframe(pd.DataFrame(assigned_actions), width="stretch", hide_index=True, alt="Mobile Field data table")
        else:
            st.info("No open actions assigned to you.")

        st.markdown(":material/autorenew: Open Follow-ups")
        if followups and can_write:
            fup_opts = {
                f"#{f['followup_id']} · {f['customer_name']} ({f['followup_date']})": f
                for f in followups
            }
            with st.form("mob_fup_update_form"):
                sel_fup = st.selectbox("Select follow-up to update", list(fup_opts.keys()))
                new_status = st.selectbox("New status", ["Completed", "Pending", "Skipped"])
                fup_notes = st.text_input("Update remark", value="Updated in Mobile Field App")
                if st.form_submit_button("Update Follow-up", width="stretch"):
                    target = fup_opts[sel_fup]
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "followup_update",
                                "payload": {
                                    "followup_id": target["followup_id"],
                                    "status": new_status,
                                    "notes": fup_notes.strip(),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success(f"Follow-up #{target['followup_id']} updated.")
                        st.rerun()
        elif followups:
            st.dataframe(pd.DataFrame(followups), width="stretch", hide_index=True, alt="Mobile Field data table")
        else:
            st.info("No pending follow-ups.")

        st.markdown(":material/payments: Collection Commitments")
        if can_write and customers:
            cust_opts = {f"{c['customer_name']} ({c['code']})": c for c in customers}
            with st.form("mob_commitment_form", clear_on_submit=True):
                c_sel = st.selectbox("Chemist account", list(cust_opts.keys()))
                p_date = st.date_input("Promised payment date", value=date.today())
                p_amt = st.number_input("Promised amount (INR)", min_value=0.0, step=500.0, value=0.0)
                c_notes = st.text_input("Commitment remark", placeholder="Cheque / UPI / NEFT promise")
                if st.form_submit_button("Log Collection Commitment", width="stretch"):
                    chosen = cust_opts[c_sel]
                    res = process_mobile_sync_batch(
                        con,
                        user=current_user,
                        snapshot_key=snapshot_key,
                        items=[
                            {
                                "client_uuid": f"st-{uuid.uuid4()}",
                                "entity_type": "commitment",
                                "payload": {
                                    "account_code": chosen["code"],
                                    "account_name": chosen["customer_name"],
                                    "promised_date": p_date.isoformat(),
                                    "promised_amount": float(p_amt),
                                    "notes": c_notes.strip(),
                                },
                            }
                        ],
                    )
                    if res["applied"] == 1:
                        st.success("Collection commitment logged.")
                        st.rerun()

        if commitments:
            st.dataframe(pd.DataFrame(commitments), width="stretch", hide_index=True, alt="Mobile Field data table")
        else:
            st.info("No open collection commitments.")

    with tabs[4]:
        st.markdown(":material/badge: My Rep Scorecard")
        if scorecard:
            st.dataframe(pd.DataFrame(scorecard), width="stretch", hide_index=True, alt="Mobile Field data table")
        else:
            st.info("No scorecard row assigned to this user in the selected snapshot.")

        st.markdown(":material/download: Offline-First Mobile PWA & Android APK")
        st.write(
            "Field representatives can install the native Android APK or open the offline-first PWA directly "
            "over office Wi-Fi or Tailscale on port `8501`:"
        )
        mdns_host = _mdns_host()
        ips = _detect_host_ips()
        hosts = ([mdns_host] if mdns_host else []) + ips + ["localhost"]
        urls = [f"http://{h}:8501/mobile/" for h in hosts]
        apk_urls = [f"http://{h}:8501/mobile/download/apk" for h in hosts if h != "localhost"]
        if mdns_host:
            st.caption(
                f"Fixed hostname URL (does not change on reboot/DHCP): `http://{mdns_host}:8501/mobile/`"
            )
        st.code("\n".join(urls + apk_urls), language="text")

        apk_file = Path(__file__).resolve().parent.parent / "dist" / APK_FILENAME
        if apk_file.exists():
            st.download_button(
                label=f"Download Android APK (v{APP_VERSION})",
                data=apk_file.read_bytes(),
                file_name=APK_FILENAME,
                mime="application/vnd.android.package-archive",
            )
        st.caption(
            "Mobile-focused Streamlit link: add `?mode=mobile` to the app URL. "
            "Only reconciled financial overdue amounts are shared with the mobile pack."
        )

        # Show user's active mobile device sessions & recent sync batches
        uid = int(current_user["user_id"])
        sess_rows = con.execute(
            """SELECT token_id, device_label, created_at, expires_at, last_seen_at
               FROM mobile_sessions
               WHERE user_id=? AND revoked = 0
               ORDER BY created_at DESC LIMIT 20""",
            (uid,),
        ).fetchall()
        if sess_rows:
            st.markdown(":material/phone_android: Active Mobile Device Sessions")
            st.dataframe(
                pd.DataFrame(
                    sess_rows,
                    columns=["token_id", "device_label", "created_at", "expires_at", "last_seen_at"],
                ),
                width="stretch",
                hide_index=True,
                alt="Mobile Field data table",
            )
            if st.button("Revoke all my mobile tokens"):
                con.execute(
                    "UPDATE mobile_sessions SET revoked=1 WHERE user_id=? AND revoked = 0",
                    (uid,),
                )
                con.commit()
                st.success("All active mobile tokens for your account have been revoked.")
                st.rerun()

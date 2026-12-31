"""Section 9 & Phase 6 Financial Reconciliation, Allocations, Commitments & Verified Risk Dashboard UI."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.database import get_app_paths, load_customer_assignments, load_snapshot_zip_bytes
from core.field_ops_engine import load_field_receipts, verify_field_receipt
from core.financial_reconciliation import (
    COLLECTION_EFFICIENCY_BASES,
    COMMITMENT_STATUSES,
    allocate_receipt_to_invoice,
    analyze_marg_accounting_zip,
    compute_collection_action_summary,
    create_collection_commitment,
    evaluate_overdue_commitments,
    load_collection_commitments,
    load_financial_account_controls,
    load_financial_allocations,
    load_financial_customer_metrics,
    load_financial_exceptions,
    load_financial_open_items,
    load_financial_reconciliation_runs,
    record_unallocated_advance,
    reverse_receipt_allocation,
    save_financial_reconciliation_run,
    update_collection_commitment,
)
from core.formatting import format_inr


def render_financial_reconciliation_dashboard(
    con,
    archive_dir: Path,
    selected,
    cust: pd.DataFrame,
    *,
    current_user: dict,
) -> None:
    """Render ledger control, bill-wise ageing, allocations, commitments, verified risk, and exceptions."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    can_run_recon = has_permission(current_user.get("role"), "upload_snapshot")
    can_manage_ops = has_permission(current_user.get("role"), "manage_field_visits")

    st.subheader("Accounting Reconciliation & Verified Receivables Dashboard")
    st.caption(
        "Two-stage control: Ledger closing balance (order.OPNING + gledger DEBIT - gledger CREDIT vs order.BALANCE) "
        "and Bill-wise ageing (pendings.csv using DUEDATE). Verified receipt vouchers (BOOK='R') are classified separately; "
        "negative balances are never aged as overdue invoices."
    )
    st.info(
        "Phase 6 Financial Risk Control: Credit/payment scores are computed strictly for **Reconciled** debtor accounts "
        "using ageing severity, payment punctuality, credit utilisation (`order.LIMIT`), and collection commitments — "
        "never customer sales volume. Accounts with Mismatch or Incomplete source remain excluded (`Scoring Disabled`)."
    )

    if "fin_recon_msg" in st.session_state:
        st.success(st.session_state.pop("fin_recon_msg"))

    if can_run_recon:
        with st.expander("Run new accounting reconciliation from Marg export ZIP"):
            c1, c2 = st.columns([2, 1])
            rep_dt = c2.date_input(
                "Reporting date",
                value=pd.to_datetime(selected.cutoff_date, errors="coerce").date()
                if selected is not None
                else date.today(),
                key="fin_rep_date",
            )
            up_zip = c1.file_uploader(
                "Upload full Marg ERP9 export ZIP (optional — defaults to selected snapshot ZIP if blank)",
                type=["zip"],
                key="fin_recon_zip_uploader",
            )
            btn_label = (
                "Reconcile uploaded Marg ZIP"
                if up_zip is not None
                else f"Reconcile selected snapshot ({selected.source_file})"
            )
            if st.button(btn_label, type="primary", key="run_fin_recon_btn"):
                try:
                    raw_zip = (
                        up_zip.getvalue()
                        if up_zip is not None
                        else load_snapshot_zip_bytes(archive_dir, selected.source_file, selected.sha256)
                    )
                    if raw_zip is None:
                        st.error("Original snapshot ZIP is missing from snapshots/. Upload a full Marg ZIP above.")
                    else:
                        fname = up_zip.name if up_zip is not None else str(selected.source_file)
                        snap_k = None if up_zip is not None else str(selected.snapshot_key)
                        res = analyze_marg_accounting_zip(
                            raw_zip,
                            fname,
                            reporting_date=rep_dt.isoformat(),
                            snapshot_key=snap_k,
                        )
                        rid = save_financial_reconciliation_run(
                            con, res, actor=actor, acting_user_id=user_id
                        )
                        st.session_state["fin_recon_msg"] = (
                            f"Reconciliation Run #{rid} completed ({res['status']}): "
                            f"{res['reconciled_accounts']}/{res['debtor_account_count']} debtor accounts reconciled."
                        )
                        st.rerun()
                except Exception as exc:
                    st.error(f"Reconciliation failed: {exc}")

    runs = load_financial_reconciliation_runs(con)
    if runs.empty:
        st.warning(
            "No accounting reconciliation run recorded yet. Run reconciliation on a full Marg export ZIP above "
            "(containing acgroup.csv, order.csv, gledger.csv, pendings.csv, and pend.csv)."
        )
        return

    rmap = runs.set_index("run_id").to_dict("index")
    sel_run_id = st.selectbox(
        "Select accounting reconciliation run",
        runs["run_id"].tolist(),
        format_func=lambda rid: (
            f"Run #{rid} · {rmap[rid]['reporting_date']} · {rmap[rid]['source_file']} "
            f"[{rmap[rid]['reconciled_accounts']}/{rmap[rid]['debtor_account_count']} reconciled · {rmap[rid]['status']}]"
        ),
        key="sel_fin_run_id",
    )
    meta = rmap[sel_run_id]
    metrics_df = load_financial_customer_metrics(con, int(sel_run_id))
    open_df = load_financial_open_items(con, int(sel_run_id))
    exc_df = load_financial_exceptions(con, int(sel_run_id))
    alloc_df = load_financial_allocations(con, int(sel_run_id))
    commitments_df = load_collection_commitments(con)

    if metrics_df.empty:
        st.info("No customer metrics stored for this reconciliation run.")
        return

    reconciled_only = metrics_df[metrics_df["reconciliation_status"] == "Reconciled"].copy()
    verified_overdue = float(
        (
            reconciled_only["bucket_1_30"]
            + reconciled_only["bucket_31_60"]
            + reconciled_only["bucket_61_90"]
            + reconciled_only["bucket_90_plus"]
        ).sum()
    )

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total debtor ledger balance", format_inr(float(meta["total_debtor_ledger"])))
    k2.metric("Verified overdue receivables", format_inr(verified_overdue))
    k3.metric(
        "Unallocated credits & advances",
        format_inr(float(meta["total_unallocated_credits"]) + float(meta["total_unallocated_advances"])),
    )
    k4.metric(
        "Reconciliation control status",
        f"{int(meta['reconciled_accounts'])}/{int(meta['debtor_account_count'])} · {meta['status']}",
    )

    coll_gt_30 = float((reconciled_only["bucket_31_60"] + reconciled_only["bucket_61_90"] + reconciled_only["bucket_90_plus"]).sum())
    smooth_gt_60 = float((reconciled_only["bucket_61_90"] + reconciled_only["bucket_90_plus"]).sum())
    must_collect_90 = float(reconciled_only["bucket_90_plus"].sum())
    with st.container(border=True):
        st.markdown("**:material/account_balance_wallet: Monthly Collection Target & Smooth-Run Control**")
        with st.grid(3, gap="small"):
            st.metric(
                "Monthly Collection Target (> 30d)",
                format_inr(coll_gt_30),
                delta="Debtors outstanding > 30 days",
                border=True,
                height="stretch",
            )
            st.metric(
                "Smooth-Run Clearance (> 60d)",
                format_inr(smooth_gt_60),
                delta="Should be ₹0 for smooth run",
                delta_color="inverse",
                border=True,
                height="stretch",
            )
            st.metric(
                "Must Collect Value (> 90d)",
                format_inr(must_collect_90),
                delta="Critical > 90 days overdue",
                delta_color="inverse",
                border=True,
                height="stretch",
            )

    age_chart_df = pd.DataFrame(
        [
            {"Bucket": "Not due", "Amount": float(reconciled_only["bucket_not_due"].sum())},
            {"Bucket": "Current", "Amount": float(reconciled_only["bucket_current"].sum())},
            {"Bucket": "1-30 days", "Amount": float(reconciled_only["bucket_1_30"].sum())},
            {"Bucket": "31-60 days", "Amount": float(reconciled_only["bucket_31_60"].sum())},
            {"Bucket": "61-90 days", "Amount": float(reconciled_only["bucket_61_90"].sum())},
            {"Bucket": "90+ days", "Amount": float(reconciled_only["bucket_90_plus"].sum())},
        ]
    )
    fig = px.bar(
        age_chart_df,
        x="Bucket",
        y="Amount",
        title=f"Verified Reconciled Debtor Ageing Distribution (As of {meta['reporting_date']})",
        labels={"Amount": "Outstanding (₹)"},
    )
    fig.update_layout(height=280, margin=dict(l=20, r=20, t=40, b=20))
    st.plotly_chart(fig, width="stretch")

    v_tabs = st.tabs(
        [
            "Customer outstanding",
            "Verified financial risk score",
            "Highest overdue exposure",
            "Collection commitments",
            "Credits & advances",
            "Territory & rep ageing",
            "Open bills & allocations",
            "Exception register",
            "Collection efficiency & priority",
            "Field receipts & proofs",
        ]
    )

    with v_tabs[0]:
        st_opts = sorted(metrics_df["reconciliation_status"].unique().tolist())
        sel_st = st.multiselect(
            "Reconciliation status", st_opts, default=st_opts, key="fin_cust_stat_f"
        )
        mview = metrics_df[metrics_df["reconciliation_status"].isin(sel_st)]
        st.dataframe(mview, width="stretch", height=380, alt="Reconciled customer accounts", hide_index=True)
        csv_download(mview, "aaradhya_financial_customer_controls.csv", "Download customer controls CSV")

    with v_tabs[1]:
        st.markdown("**Phase 6 Verified Financial Risk & Payment Behaviour (Reconciled Accounts Only)**")
        scored = reconciled_only[reconciled_only["financial_risk_eligible"] == 1].copy()
        disabled = metrics_df[metrics_df["financial_risk_eligible"] == 0].copy()

        r1, r2, r3, r4 = st.columns(4)
        r1.metric("Eligible reconciled accounts", f"{len(scored):,}")
        r2.metric(
            "High / Elevated risk",
            f"{int(scored['financial_risk_band'].isin(['High Risk (Restrict)', 'Elevated Risk (Control)']).sum()) if not scored.empty else 0:,}",
        )
        valid_meds = pd.to_numeric(scored["median_days_to_pay"], errors="coerce").dropna() if not scored.empty else pd.Series(dtype=float)
        r3.metric(
            "Median payment lag (days)",
            f"{valid_meds.median():.1f} d" if not valid_meds.empty else "N/A",
        )
        r4.metric("Scoring disabled (unreconciled)", f"{len(disabled):,}")

        if not scored.empty:
            band_opts = sorted(scored["financial_risk_band"].dropna().unique().tolist())
            sel_bands = st.multiselect("Risk band filter", band_opts, default=band_opts, key="fin_risk_band_f")
            sview = scored[scored["financial_risk_band"].isin(sel_bands)].sort_values(
                ["financial_risk_score", "ledger_closing"], ascending=[True, False]
            )
            st.dataframe(
                sview[
                    [
                        "account_code",
                        "account_name",
                        "account_group",
                        "financial_risk_score",
                        "financial_risk_band",
                        "ledger_closing",
                        "credit_limit",
                        "credit_utilization_pct",
                        "median_days_to_pay",
                        "payment_punctuality_pct",
                        "payment_events",
                        "broken_commitments_count",
                    ]
                ],
                width="stretch",
                height=360,
                alt="Verified customer financial risk scores",
                hide_index=True,
            )
            csv_download(sview, "aaradhya_verified_financial_risk.csv", "Download financial risk CSV")

        if not disabled.empty:
            with st.expander(f"Accounts excluded from financial scoring ({len(disabled)})"):
                st.dataframe(
                    disabled[
                        [
                            "account_code",
                            "account_name",
                            "account_group",
                            "reconciliation_status",
                            "reconciliation_diff",
                            "financial_risk_band",
                        ]
                    ],
                    width="stretch",
                    alt="Unreconciled scoring disabled accounts",
                    hide_index=True,
                )

    with v_tabs[2]:
        over = reconciled_only.assign(
            total_overdue=lambda d: d["bucket_1_30"] + d["bucket_31_60"] + d["bucket_61_90"] + d["bucket_90_plus"]
        )
        over = over[over["total_overdue"] > 0].sort_values("total_overdue", ascending=False)
        st.dataframe(
            over[
                [
                    "account_code",
                    "account_name",
                    "account_group",
                    "ledger_closing",
                    "total_overdue",
                    "bucket_1_30",
                    "bucket_31_60",
                    "bucket_61_90",
                    "bucket_90_plus",
                    "financial_risk_band",
                ]
            ],
            width="stretch",
            height=380,
            alt="Highest overdue debtor exposure",
            hide_index=True,
        )
        csv_download(over, "aaradhya_highest_overdue_exposure.csv", "Download overdue exposure CSV")

    with v_tabs[3]:
        st.markdown("**Customer collection commitments & promise-to-pay tracking**")
        if can_manage_ops:
            b1, _ = st.columns([1.4, 2.6])
            if b1.button("Evaluate overdue Open commitments -> Broken", key="eval_broken_commits_btn"):
                cnt_b = evaluate_overdue_commitments(
                    con, as_of_date=str(meta["reporting_date"]), actor=actor, acting_user_id=user_id
                )
                st.session_state["fin_recon_msg"] = f"Evaluated commitments: {cnt_b} marked Broken."
                st.rerun()

            with st.form("create_commitment_form", clear_on_submit=True):
                cc1, cc2, cc3, cc4 = st.columns(4)
                acc_opts = metrics_df.sort_values("account_name")["account_code"].tolist()
                acc_names = metrics_df.set_index("account_code")["account_name"].to_dict()
                c_acc = cc1.selectbox(
                    "Customer debtor account",
                    acc_opts,
                    format_func=lambda c: f"{c} · {acc_names.get(c, c)}",
                    key="comm_acc_sel",
                )
                c_date = cc2.date_input("Promised date", value=date.today(), key="comm_date_in")
                c_amt = float(cc3.number_input("Promised amount (₹)", min_value=100.0, value=5000.0, step=500.0))
                c_rep = cc4.text_input("Assigned representative", key="comm_rep_in")
                c_notes = st.text_input("Commitment notes", key="comm_notes_in")
                if st.form_submit_button("Log collection commitment", type="primary"):
                    try:
                        cid = create_collection_commitment(
                            con,
                            account_code=c_acc,
                            account_name=str(acc_names.get(c_acc, c_acc)),
                            promised_date=c_date.isoformat(),
                            promised_amount=c_amt,
                            assigned_rep=c_rep,
                            notes=c_notes,
                            run_id=int(sel_run_id),
                            actor=actor,
                            acting_user_id=user_id,
                        )
                        st.session_state["fin_recon_msg"] = f"Collection commitment #{cid} logged for {c_acc}."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        if commitments_df.empty:
            st.info("No collection commitments recorded yet.")
        else:
            st.dataframe(commitments_df, width="stretch", height=280, alt="Collection commitments register", hide_index=True)
            csv_download(commitments_df, "aaradhya_collection_commitments.csv", "Download commitments CSV")

            if can_manage_ops:
                cmap = commitments_df.set_index("commitment_id").to_dict("index")
                sel_cid = st.selectbox(
                    "Update commitment status / actual receipt",
                    commitments_df["commitment_id"].tolist(),
                    format_func=lambda cid: f"#{cid} · {cmap[cid]['account_name']} ({cmap[cid]['promised_date']} · {cmap[cid]['status']})",
                    key="upd_comm_id",
                )
                cur_c = cmap[sel_cid]
                with st.form("update_commitment_form"):
                    uc1, uc2, uc3 = st.columns(3)
                    uc_st = uc1.selectbox(
                        "Status",
                        list(COMMITMENT_STATUSES),
                        index=list(COMMITMENT_STATUSES).index(cur_c["status"])
                        if cur_c["status"] in COMMITMENT_STATUSES
                        else 0,
                    )
                    uc_amt = float(
                        uc2.number_input(
                            "Actual received amount (₹)",
                            min_value=0.0,
                            value=float(cur_c.get("actual_received_amount") or 0.0),
                            step=500.0,
                        )
                    )
                    uc_dt = uc3.date_input("Actual receipt date", value=date.today(), key="uc_dt_in")
                    uc_notes = st.text_input("Notes", value=str(cur_c.get("notes") or ""))
                    if st.form_submit_button("Update commitment"):
                        try:
                            update_collection_commitment(
                                con,
                                commitment_id=int(sel_cid),
                                status=uc_st,
                                actual_received_amount=uc_amt,
                                actual_received_date=uc_dt.isoformat() if uc_amt > 0 else None,
                                notes=uc_notes,
                                actor=actor,
                                acting_user_id=user_id,
                            )
                            st.session_state["fin_recon_msg"] = f"Commitment #{sel_cid} updated to {uc_st}."
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    with v_tabs[4]:
        cred = metrics_df[
            (metrics_df["unallocated_credits"] > 0)
            | (metrics_df["unallocated_advances"] > 0)
            | (metrics_df["ledger_closing"] < 0)
        ].sort_values("unallocated_credits", ascending=False)
        if cred.empty:
            st.info("No unallocated customer credits, advances, or net credit balances found.")
        else:
            st.dataframe(
                cred[
                    [
                        "account_code",
                        "account_name",
                        "ledger_closing",
                        "open_bill_outstanding",
                        "unallocated_credits",
                        "unallocated_advances",
                        "reconciliation_status",
                    ]
                ],
                width="stretch",
                height=320,
                alt="Customers with unapplied credits or advances",
                hide_index=True,
            )
            csv_download(cred, "aaradhya_unallocated_credits.csv", "Download credit balances CSV")

        if can_manage_ops:
            with st.form("record_advance_form", clear_on_submit=True):
                st.markdown("**Record unallocated customer advance (FIN-08)**")
                a1, a2, a3, a4 = st.columns(4)
                acc_opts = metrics_df.sort_values("account_name")["account_code"].tolist()
                acc_names = metrics_df.set_index("account_code")["account_name"].to_dict()
                adv_acc = a1.selectbox(
                    "Customer account",
                    acc_opts,
                    format_func=lambda c: f"{c} · {acc_names.get(c, c)}",
                    key="adv_acc_sel",
                )
                adv_vch = a2.text_input("Receipt / Advance voucher #", key="adv_vch_in")
                adv_amt = float(a3.number_input("Advance amount (₹)", min_value=1.0, value=1000.0, step=500.0))
                adv_dt = a4.date_input("Receipt date", value=date.today(), key="adv_dt_in")
                if st.form_submit_button("Record advance"):
                    try:
                        aid = record_unallocated_advance(
                            con,
                            run_id=int(sel_run_id),
                            account_code=adv_acc,
                            voucher=adv_vch or f"ADV-{date.today().strftime('%Y%m%d')}",
                            amount=adv_amt,
                            tx_date=adv_dt.isoformat(),
                            actor=actor,
                            acting_user_id=user_id,
                        )
                        st.session_state["fin_recon_msg"] = f"Unallocated advance #{aid} recorded for {adv_acc}."
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    with v_tabs[5]:
        asgn = load_customer_assignments(con)
        merged = reconciled_only.copy()
        if not asgn.empty:
            merged = merged.merge(
                asgn[["customer_code", "assigned_rep", "territory"]],
                left_on="account_code",
                right_on="customer_code",
                how="left",
            ).drop(columns=["customer_code"])
        else:
            merged["assigned_rep"] = ""
            merged["territory"] = ""
        if cust is not None and not cust.empty and "location" in cust.columns:
            loc_map = cust.set_index("code")["location"].to_dict()
            merged["territory"] = merged["territory"].fillna("").astype(str).where(
                merged["territory"].fillna("").astype(str).str.strip().ne(""),
                merged["account_code"].map(loc_map).fillna("Unassigned"),
            )
        merged["assigned_rep"] = merged["assigned_rep"].fillna("").astype(str).replace("", "Unassigned")
        terr_sum = (
            merged.groupby(["territory", "assigned_rep"], as_index=False)
            .agg(
                accounts=("account_code", "nunique"),
                ledger_closing=("ledger_closing", "sum"),
                current=("bucket_current", "sum"),
                days_1_30=("bucket_1_30", "sum"),
                days_31_60=("bucket_31_60", "sum"),
                days_61_90=("bucket_61_90", "sum"),
                days_90_plus=("bucket_90_plus", "sum"),
            )
            .sort_values("ledger_closing", ascending=False)
        )
        st.dataframe(terr_sum, width="stretch", height=340, alt="Territory & rep ageing summary", hide_index=True)
        csv_download(terr_sum, "aaradhya_territory_rep_ageing.csv", "Download territory ageing CSV")

    with v_tabs[6]:
        if not open_df.empty:
            cls_opts = sorted(open_df["item_classification"].unique().tolist())
            sel_cls = st.multiselect("Item classification", cls_opts, default=cls_opts, key="fin_open_cls")
            oview = open_df[open_df["item_classification"].isin(sel_cls)]
            st.dataframe(oview, width="stretch", height=320, alt="Bill-wise open items and quarantine", hide_index=True)
            csv_download(oview, "aaradhya_bill_wise_open_items.csv", "Download bill-wise open items CSV")

            if can_manage_ops:
                pos_bills = open_df[
                    (open_df["item_classification"] == "Open Bill")
                    & (open_df["outstanding_balance"] > 0)
                ]
                if not pos_bills.empty:
                    bmap = pos_bills.set_index("item_id").to_dict("index")
                    with st.form("allocate_bill_form", clear_on_submit=True):
                        st.markdown("**Allocate verified receipt / credit note to open invoice (FIN-07 / FIN-09)**")
                        al1, al2, al3, al4 = st.columns(4)
                        sel_item = al1.selectbox(
                            "Open invoice",
                            pos_bills["item_id"].tolist(),
                            format_func=lambda iid: (
                                f"#{iid} · {bmap[iid]['account_code']} · {bmap[iid]['vcn']} "
                                f"(₹{float(bmap[iid]['outstanding_balance']):,.2f})"
                            ),
                            key="alloc_item_sel",
                        )
                        al_type = al2.selectbox(
                            "Allocation type",
                            ["Receipt allocated to invoice", "Credit note applied to invoice"],
                            key="alloc_type_sel",
                        )
                        al_vch = al3.text_input("Receipt / Credit Note voucher", key="alloc_vch_in")
                        al_amt = float(
                            al4.number_input(
                                "Allocation amount (₹)",
                                min_value=0.01,
                                value=min(1000.0, float(bmap[sel_item]["outstanding_balance"])),
                                step=100.0,
                            )
                        )
                        al_dt = st.date_input("Allocation date", value=date.today(), key="alloc_dt_in")
                        if st.form_submit_button("Apply allocation"):
                            try:
                                aid = allocate_receipt_to_invoice(
                                    con,
                                    run_id=int(sel_run_id),
                                    item_id=int(sel_item),
                                    voucher=al_vch or f"AL-{date.today().strftime('%Y%m%d')}",
                                    amount=al_amt,
                                    tx_date=al_dt.isoformat(),
                                    allocation_type=al_type,
                                    actor=actor,
                                    acting_user_id=user_id,
                                )
                                st.session_state["fin_recon_msg"] = f"Allocation #{aid} applied to item #{sel_item}."
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
        else:
            st.info("No bill-wise records stored for this run.")

        st.markdown("**Receipt & adjustment allocation audit trail**")
        if alloc_df.empty:
            st.info("No invoice allocations parsed in this run.")
        else:
            st.dataframe(alloc_df.head(500), width="stretch", height=280, alt="Receipt & adjustment allocations", hide_index=True)
            csv_download(alloc_df, "aaradhya_receipt_allocations.csv", "Download allocations CSV")

            if can_manage_ops:
                rev_cands = alloc_df[
                    (alloc_df["is_reversed"] == 0) & (alloc_df["allocated_amount"] > 0)
                ]
                if not rev_cands.empty:
                    amap = rev_cands.set_index("alloc_id").to_dict("index")
                    with st.form("reverse_alloc_form", clear_on_submit=True):
                        st.markdown("**Reverse an allocation (preserves audit trail, FIN-10)**")
                        rc1, rc2 = st.columns(2)
                        sel_aid = rc1.selectbox(
                            "Select allocation",
                            rev_cands["alloc_id"].tolist()[:100],
                            format_func=lambda aid: (
                                f"#{aid} · {amap[aid]['account_code']} · Vch {amap[aid]['voucher']} "
                                f"-> {amap[aid]['adj_voucher']} (₹{float(amap[aid]['allocated_amount']):,.2f})"
                            ),
                            key="rev_alloc_sel",
                        )
                        rev_reason = rc2.text_input("Reversal reason", value="Receipt reversed", key="rev_reason_in")
                        if st.form_submit_button("Reverse selected allocation"):
                            try:
                                reverse_receipt_allocation(
                                    con,
                                    run_id=int(sel_run_id),
                                    alloc_id=int(sel_aid),
                                    reason=rev_reason,
                                    actor=actor,
                                    acting_user_id=user_id,
                                )
                                st.session_state["fin_recon_msg"] = f"Allocation #{sel_aid} reversed cleanly."
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))

    with v_tabs[7]:
        if exc_df.empty:
            st.success("Zero exceptions or quarantined records detected in this run.")
        else:
            st.dataframe(exc_df, width="stretch", height=360, alt="Reconciliation exception register", hide_index=True)
            csv_download(exc_df, "aaradhya_reconciliation_exceptions.csv", "Download exceptions CSV")

    with v_tabs[8]:
        st.markdown("**Phase 5 Collection Action Centre & Verified Efficiency**")
        base_choice = st.selectbox(
            "Collection efficiency base formula",
            list(COLLECTION_EFFICIENCY_BASES),
            index=1,
            key="coll_eff_base_sel",
        )
        ctrl_df = load_financial_account_controls(con, int(sel_run_id))
        assign_df = load_customer_assignments(con)
        period_sales_total = float(cust["total_sales"].sum()) if cust is not None and not cust.empty else 0.0
        coll_res = compute_collection_action_summary(
            metrics_df=metrics_df,
            account_controls_df=ctrl_df,
            commitments_df=commitments_df,
            assignments_df=assign_df,
            period_sales=period_sales_total,
            collection_base_mode=base_choice,
        )
        if not coll_res["validated_available"]:
            st.warning(coll_res["block_reason"])
        else:
            ce1, ce2, ce3, ce4 = st.columns(4)
            ce1.metric("Validated collections (ledger credits)", format_inr(coll_res["total_collections"]))
            ce2.metric(f"Base ({base_choice})", format_inr(coll_res["collection_base_amount"]))
            ce3.metric(
                "Collection efficiency",
                f"{coll_res['collection_efficiency_pct']:.1f}%"
                if coll_res["collection_efficiency_pct"] is not None
                else "N/A",
            )
            ce4.metric(
                "Collection-to-sales ratio (liquidity)",
                f"{coll_res['collection_to_sales_pct']:.1f}%"
                if coll_res["collection_to_sales_pct"] is not None
                else "N/A",
            )
            st.caption(
                "Collection-to-sales ratio is a liquidity indicator only and does not measure customer creditworthiness."
            )
            st.dataframe(
                coll_res["action_queue"],
                width="stretch",
                height=340,
                hide_index=True,
                alt="Customer collection priority queue",
            )
            csv_download(
                coll_res["action_queue"],
                "aaradhya_collection_priority_queue.csv",
                "Download collection priority CSV",
            )
            if not coll_res["rep_summary"].empty:
                st.markdown("**Representative collection & overdue rollup**")
                st.dataframe(
                    coll_res["rep_summary"],
                    width="stretch",
                    hide_index=True,
                    alt="Representative collection summary",
                )

    with v_tabs[9]:
        @st.fragment
        def _render_field_receipts_panel() -> None:
            with st.container(border=True):
                st.markdown("**:material/receipt_long: Field Collection Receipts & Proof Verification**")
                rcpts_df = load_field_receipts(con, limit=300)
                if rcpts_df.empty:
                    st.info("No offline field collection receipts recorded yet.")
                    return
                with st.grid(3, gap="small"):
                    st.metric("Field Receipts Logged", f"{len(rcpts_df):,}", border=True, height="stretch")
                    st.metric("Total Collected Value", format_inr(float(rcpts_df["amount"].sum())), border=True, height="stretch")
                    st.metric(
                        "Pending Verification",
                        f"{int((rcpts_df['verification_status'] == 'Pending').sum()):,}",
                        border=True,
                        height="stretch",
                    )
                rc_evt = st.dataframe(
                    rcpts_df,
                    column_config={
                        "receipt_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                        "amount": st.column_config.NumberColumn("Amount", format="₹%.0f"),
                        "attachment_rel_path": None,
                    },
                    on_select="rerun",
                    selection_mode="single-row",
                    width="stretch",
                    hide_index=True,
                    alt="Field collection receipts",
                )
                csv_download(rcpts_df, "aaradhya_field_collection_receipts.csv", "Download Field Receipts CSV")

                data_root = get_app_paths()["data_dir"]
                sel_rc_rows = getattr(getattr(rc_evt, "selection", None), "rows", []) or []
                clicked_rid = int(rcpts_df.iloc[sel_rc_rows[0]]["receipt_id"]) if sel_rc_rows else None
                with_att = rcpts_df[rcpts_df["attachment_rel_path"].fillna("").astype(str).str.strip() != ""]

                left_p, right_p = st.columns([1.2, 1], gap="medium")
                with left_p:
                    if can_run_recon:
                        pend_r = rcpts_df[rcpts_df["verification_status"] == "Pending"]
                        if not pend_r.empty:
                            pend_ids = pend_r["receipt_id"].tolist()
                            def_v_idx = pend_ids.index(clicked_rid) if clicked_rid in pend_ids else 0
                            with st.form("verify_field_receipt_form"):
                                sel_vr = st.selectbox(
                                    "Receipt to verify (or click row above)",
                                    pend_ids,
                                    index=def_v_idx,
                                    format_func=lambda rid: (
                                        f"Receipt #{rid} · {pend_r.set_index('receipt_id').loc[rid, 'customer_name']} · {pend_r.set_index('receipt_id').loc[rid, 'payment_mode']} {format_inr(float(pend_r.set_index('receipt_id').loc[rid, 'amount']))}"
                                    ),
                                    key="fin_vr_id",
                                )
                                vr_st = st.segmented_control("Decision", ["Verified", "Rejected"], default="Verified", key="fin_vr_st")
                                if st.form_submit_button("Update Receipt Verification", type="primary"):
                                    verify_field_receipt(
                                        con,
                                        receipt_id=int(sel_vr),
                                        verification_status=vr_st or "Verified",
                                        acting_user_id=user_id,
                                    )
                                    st.success(f"Receipt #{sel_vr} marked {vr_st or 'Verified'}.")
                                    st.rerun()
                with right_p:
                    if not with_att.empty:
                        att_ids = with_att["receipt_id"].tolist()
                        def_a_idx = att_ids.index(clicked_rid) if clicked_rid in att_ids else 0
                        sel_att_id = st.selectbox(
                            "Inspect proof photo",
                            att_ids,
                            index=def_a_idx,
                            format_func=lambda rid: (
                                f"Receipt #{rid} · {with_att.set_index('receipt_id').loc[rid, 'customer_name']} ({format_inr(float(with_att.set_index('receipt_id').loc[rid, 'amount']))})"
                            ),
                            key="fin_rcpt_img_sel",
                        )
                        att_rel = str(with_att.set_index("receipt_id").loc[sel_att_id, "attachment_rel_path"])
                        att_file = data_root / att_rel
                        if att_file.exists():
                            st.image(str(att_file), caption=f"Receipt #{sel_att_id} proof", width=340)

        _render_field_receipts_panel()

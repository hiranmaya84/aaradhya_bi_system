"""Section 9 Financial & Accounting Reconciliation Dashboard UI."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.database import load_customer_assignments, load_snapshot_zip_bytes
from core.financial_reconciliation import (
    analyze_marg_accounting_zip,
    load_financial_allocations,
    load_financial_customer_metrics,
    load_financial_exceptions,
    load_financial_open_items,
    load_financial_reconciliation_runs,
    save_financial_reconciliation_run,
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
    """Render ledger control, bill-wise ageing, allocations, exceptions, and risk-score gate."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    can_run_recon = has_permission(current_user.get("role"), "upload_snapshot")

    st.subheader("Accounting Reconciliation & Verified Receivables Dashboard")
    st.caption(
        "Two-stage control: Ledger closing balance (order.OPNING + gledger DEBIT - gledger CREDIT vs order.BALANCE) "
        "and Bill-wise ageing (pendings.csv using DUEDATE). Negative balances are never aged as overdue invoices."
    )
    st.info(
        "Section 10 Safeguard: Financial risk scoring remains **disabled** pending independent reconciliation sign-off. "
        "Accounts with Mismatch or Incomplete source status are automatically flagged as ineligible for financial scoring."
    )

    if "fin_recon_msg" in st.session_state:
        st.success(st.session_state.pop("fin_recon_msg"))

    if can_run_recon:
        with st.expander("Run new accounting reconciliation from Marg export ZIP"):
            c1, c2 = st.columns([2, 1])
            rep_dt = c2.date_input(
                "Reporting date (leave today or match export cutoff)",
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
    k1.metric(
        "Total debtor ledger balance",
        format_inr(float(meta["total_debtor_ledger"])),
    )
    k2.metric(
        "Verified overdue receivables",
        format_inr(verified_overdue),
    )
    k3.metric(
        "Unallocated credits & advances",
        format_inr(float(meta["total_unallocated_credits"]) + float(meta["total_unallocated_advances"])),
    )
    k4.metric(
        "Reconciliation control status",
        f"{int(meta['reconciled_accounts'])}/{int(meta['debtor_account_count'])} · {meta['status']}",
    )

    # Ageing distribution chart (Reconciled accounts only per Section 9 Verified-only rule)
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
            "Highest overdue exposure",
            "Credits & unapplied advances",
            "Territory & rep ageing",
            "Open bills & quarantine",
            "Allocations",
            "Exception register",
        ]
    )

    with v_tabs[0]:
        st_opts = sorted(metrics_df["reconciliation_status"].unique().tolist())
        sel_st = st.multiselect(
            "Reconciliation status", st_opts, default=st_opts, key="fin_cust_stat_f"
        )
        mview = metrics_df[metrics_df["reconciliation_status"].isin(sel_st)]
        st.dataframe(mview, width="stretch", height=380, alt="Reconciled customer accounts")
        csv_download(mview, "aaradhya_financial_customer_controls.csv", "Download customer controls CSV")

    with v_tabs[1]:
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
                ]
            ],
            width="stretch",
            height=380,
            alt="Highest overdue debtor exposure",
        )
        csv_download(over, "aaradhya_highest_overdue_exposure.csv", "Download overdue exposure CSV")

    with v_tabs[2]:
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
                height=340,
                alt="Customers with unapplied credits or advances",
            )
            csv_download(cred, "aaradhya_unallocated_credits.csv", "Download credit balances CSV")

    with v_tabs[3]:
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
        st.dataframe(terr_sum, width="stretch", height=340, alt="Territory & rep ageing summary")
        csv_download(terr_sum, "aaradhya_territory_rep_ageing.csv", "Download territory ageing CSV")

    with v_tabs[4]:
        cls_opts = sorted(open_df["item_classification"].unique().tolist()) if not open_df.empty else []
        if not open_df.empty:
            sel_cls = st.multiselect("Item classification", cls_opts, default=cls_opts, key="fin_open_cls")
            oview = open_df[open_df["item_classification"].isin(sel_cls)]
            st.dataframe(oview, width="stretch", height=380, alt="Bill-wise open items and quarantine")
            csv_download(oview, "aaradhya_bill_wise_open_items.csv", "Download bill-wise open items CSV")
        else:
            st.info("No bill-wise records stored for this run.")

    with v_tabs[5]:
        if alloc_df.empty:
            st.info("No invoice allocations parsed in this run.")
        else:
            st.dataframe(alloc_df.head(500), width="stretch", height=360, alt="Receipt & adjustment allocations")
            csv_download(alloc_df, "aaradhya_receipt_allocations.csv", "Download allocations CSV")

    with v_tabs[6]:
        if exc_df.empty:
            st.success("Zero exceptions or quarantined records detected in this run.")
        else:
            st.dataframe(exc_df, width="stretch", height=360, alt="Reconciliation exception register")
            csv_download(exc_df, "aaradhya_reconciliation_exceptions.csv", "Download exceptions CSV")

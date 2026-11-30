"""Phase 2 Inventory Intelligence & Expiry / Batch Control UI screens."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.data_quality import load_unit_conversions
from core.database import load_snapshot_zip_bytes, log_audit_event
from core.formatting import format_inr
from core.inventory_intelligence import (
    EXPIRY_BUCKETS_ORDER,
    analyze_marg_inventory_zip,
    compute_expiry_exposure_summary,
    load_inventory_batches,
    load_inventory_movements,
    load_inventory_products,
    save_inventory_for_snapshot,
)


def _ensure_inventory_loaded(
    con,
    archive_dir: Path,
    selected,
    cfg: dict,
    *,
    actor: str,
    force_refresh: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, str | None]:
    """Load persisted Phase 2 inventory & batch rows, or compute from archived snapshot ZIP."""
    key = str(selected.snapshot_key)
    prods = load_inventory_products(con, key)
    bats = load_inventory_batches(con, key)
    if not force_refresh and (not prods.empty or not bats.empty):
        return prods, bats, None

    raw = load_snapshot_zip_bytes(archive_dir, str(selected.source_file), str(selected.sha256))
    if raw is None:
        return prods, bats, "Archived Marg export ZIP is not available for inventory extraction."

    convs = load_unit_conversions(con, active_only=True)
    res = analyze_marg_inventory_zip(
        raw,
        reference_date=str(selected.cutoff_date),
        cfg=cfg,
        conversions_df=convs,
    )
    if not res.get("available"):
        return pd.DataFrame(), pd.DataFrame(), str(res.get("reason", "Inventory tables unavailable."))

    save_inventory_for_snapshot(con, snapshot_key=key, inv_result=res, run_by=actor)
    return load_inventory_products(con, key), load_inventory_batches(con, key), None


def _recommended_expiry_action(bucket: str, qty: float) -> str:
    if qty <= 0:
        return "Investigate negative/zero batch balance"
    if bucket == "Expired":
        return "Quarantine expired batch; follow return/disposal policy"
    if bucket == "0-30 days":
        return "Urgent sales priority / return-to-supplier check; halt replenishment"
    if bucket in ("31-60 days", "61-90 days"):
        return "Prioritize eligible distribution & monitor depletion rate"
    if bucket == "Unknown":
        return "Missing expiry date; verify physical label & Marg batch master"
    return "Standard monitoring"


def render_inventory_intelligence_tab(
    con,
    archive_dir: Path,
    selected,
    cfg: dict,
    *,
    current_user: dict,
) -> None:
    """Render Phase 2 Screen 4: Inventory Overview, Stock Reconciliation, Velocity, Coverage & Movements."""
    actor = str(current_user["username"])
    st.subheader("Inventory intelligence & stock reconciliation")
    st.caption(
        "Closing stock from pro.csv & probat.csv reconciled against Opening + Purchase + Sales Returns - Sales - Purchase Returns. "
        "Stock-out flags never automatically generate Marg transactions."
    )

    refresh = st.button("Recalculate inventory & movements from snapshot", key="refresh_inv_btn")
    prods, bats, msg = _ensure_inventory_loaded(
        con, archive_dir, selected, cfg, actor=actor, force_refresh=refresh
    )
    if msg and prods.empty:
        st.info(msg)
        return
    if prods.empty:
        st.info("No product inventory records available for this snapshot.")
        return

    convs = load_unit_conversions(con, active_only=True)
    exp_summary = compute_expiry_exposure_summary(
        bats,
        horizon_days=int(cfg.get("inventory", {}).get("expiry_medium_days", 90)),
        conversions_df=convs,
    )

    in_stock = prods[prods["closing_qty"] > 0]
    neg_prods = prods[prods["closing_qty"] < 0]
    mismatch_prods = prods[prods["quantity_confidence"] == "Mismatch"]
    stockout_crit = prods[prods["stock_alert_severity"] == "Critical"]
    slow_prods = prods[prods["movement_class"] == "Slow moving"]
    dead_prods = prods[prods["movement_class"] == "Non-moving"]

    # Check valuation availability cleanly (P2-15)
    pos_with_val = in_stock["stock_value"].notna().all() if not in_stock.empty else True
    total_val_str = format_inr(float(in_stock["stock_value"].sum())) if (pos_with_val and not in_stock.empty) else "Valuation unavailable"

    # Separate Expired vs 30/60/90-day near-expiry counts cleanly (Section 8.2)
    pos_bats = bats[bats["quantity"] > 0] if not bats.empty else pd.DataFrame()
    exp_0_30 = int((pos_bats["expiry_bucket"] == "0-30 days").sum()) if not pos_bats.empty else 0
    exp_31_60 = int((pos_bats["expiry_bucket"] == "31-60 days").sum()) if not pos_bats.empty else 0
    exp_61_90 = int((pos_bats["expiry_bucket"] == "61-90 days").sum()) if not pos_bats.empty else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total products", f"{len(prods):,}")
    k2.metric("Products in stock", f"{len(in_stock):,}")
    k3.metric("Validated stock value", total_val_str)
    k4.metric("Stock-out critical SKUs", f"{len(stockout_crit):,}")

    k5, k6, k7, k8 = st.columns(4)
    k5.metric("Expired batches (pos stock)", f"{exp_summary['expired_batches']:,}")
    k6.metric("Expiring 0–30 / 31–60 / 61–90d", f"{exp_0_30} / {exp_31_60} / {exp_61_90}")
    k7.metric("Slow / Non-moving SKUs", f"{len(slow_prods):,} / {len(dead_prods):,}")
    k8.metric("Negative / Mismatch exceptions", f"{len(neg_prods):,} / {len(mismatch_prods):,}")

    tabs = st.tabs(
        [
            "Stock overview & reconciliation",
            "Slow / non-moving & coverage",
            "Stock-outs & reorder suggestions",
            "Movement ledger",
        ]
    )

    with tabs[0]:
        f1, f2, f3 = st.columns(3)
        conf_opts = sorted(prods["quantity_confidence"].unique().tolist())
        sel_conf = f1.multiselect("Reconciliation status", conf_opts, default=conf_opts, key="inv_conf_f")
        unit_opts = sorted(prods["unit"].unique().tolist())
        sel_units = f2.multiselect("Unit", unit_opts, default=unit_opts, key="inv_unit_f")
        search_txt = f3.text_input("Search product code or name", key="inv_search_q").strip().lower()

        view = prods[prods["quantity_confidence"].isin(sel_conf) & prods["unit"].isin(sel_units)].copy()
        if search_txt:
            view = view[
                view["product_code"].str.lower().str.contains(search_txt, na=False)
                | view["product_name"].str.lower().str.contains(search_txt, na=False)
            ]
        st.dataframe(view, width="stretch", height=400, hide_index=True, alt="Product inventory stock reconciliation")
        csv_download(view, "aaradhya_inventory_stock_reconciliation.csv", "Download stock reconciliation CSV")

    with tabs[1]:
        m_opts = sorted(prods["movement_class"].unique().tolist())
        sel_m = st.multiselect("Movement speed class", m_opts, default=m_opts, key="inv_mov_f")
        mview = prods[prods["movement_class"].isin(sel_m)].copy()
        mview["coverage_display"] = mview["stock_coverage_days"].apply(
            lambda v: "No observed demand" if pd.isna(v) else f"{float(v):.1f} days"
        )
        cols = [
            "product_code",
            "product_name",
            "unit",
            "closing_qty",
            "movement_class",
            "sales_days_90d",
            "sales_qty_90d",
            "coverage_display",
            "suggested_reorder_qty",
        ]
        st.dataframe(mview[cols], width="stretch", height=380, hide_index=True, alt="Inventory movement velocity and stock coverage")
        csv_download(mview[cols], "aaradhya_inventory_velocity_coverage.csv", "Download movement & coverage CSV")

    with tabs[2]:
        alerts = prods[prods["stock_alert_severity"].isin(["Critical", "High", "Medium", "Exception"])].copy()
        if alerts.empty:
            st.success("No stock-out, low coverage, or negative stock exceptions detected.")
        else:
            st.dataframe(
                alerts[
                    [
                        "product_code",
                        "product_name",
                        "unit",
                        "closing_qty",
                        "sales_days_90d",
                        "sales_qty_90d",
                        "stock_coverage_days",
                        "suggested_reorder_qty",
                        "stock_alert_severity",
                        "quantity_confidence",
                    ]
                ],
                width="stretch",
                height=380,
                hide_index=True,
                alt="Stock-out alerts and suggested reorder quantities",
            )
            csv_download(alerts, "aaradhya_inventory_reorder_alerts.csv", "Download stock-out & reorder CSV")

    with tabs[3]:
        prod_q = st.text_input("Filter movements by exact product code (optional)", key="inv_mov_pcode").strip()
        mov_df = load_inventory_movements(con, str(selected.snapshot_key), product_code=prod_q or None)
        if mov_df.empty:
            st.info("No product movement rows match the current filter.")
        else:
            st.dataframe(mov_df, width="stretch", height=380, hide_index=True, alt="Product stock movements")
            csv_download(mov_df, "aaradhya_inventory_movements.csv", "Download movements CSV")


def render_expiry_control_tab(
    con,
    archive_dir: Path,
    selected,
    cfg: dict,
    *,
    current_user: dict,
) -> None:
    """Render Phase 2 Screen 5: Expiry & Batch Control with strict bucket separation and guarded valuation."""
    actor = str(current_user["username"])
    can_manage = has_permission(current_user.get("role"), "manage_field_visits")
    st.subheader("Expiry & batch control")
    st.caption(
        f"Reference snapshot date: **{selected.cutoff_date}**. Already-expired batches and near-expiry batches are tracked separately."
    )

    prods, bats, msg = _ensure_inventory_loaded(
        con, archive_dir, selected, cfg, actor=actor, force_refresh=False
    )
    if msg and bats.empty:
        st.info(msg)
        return
    if bats.empty:
        st.info("No batch expiry records available for this snapshot.")
        return

    horizon = int(
        st.segmented_control(
            "Near-expiry horizon (days)",
            [30, 60, 90, 180],
            default=90,
            key="expiry_horizon_seg",
        )
        or 90
    )
    convs = load_unit_conversions(con, active_only=True)
    summary = compute_expiry_exposure_summary(bats, horizon_days=horizon, conversions_df=convs)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Already expired batches", f"{summary['expired_batches']:,}")
    c2.metric(f"Near expiry (0–{horizon} days)", f"{summary['near_expiry_batches']:,}")
    c3.metric(
        "Expiry risk % (compatible units)",
        f"{summary['expiry_risk_pct']:.1f}%" if summary["expiry_risk_pct"] is not None else "Unit mismatch (suppressed)",
    )
    c4.metric(
        "Near-expiry risk value",
        format_inr(summary["expiry_risk_value"]) if summary["expiry_risk_value"] is not None else "Valuation unavailable",
    )
    st.caption(
        f"Valuation check: {summary['valuation_status']} · Negative stock batches: {summary['negative_batches']:,} · "
        f"Duplicate batches: {summary['duplicate_batches']:,} · Unknown expiry (pos stock): {summary['unknown_expiry_batches']:,}"
    )

    f1, f2 = st.columns(2)
    sel_buckets = f1.multiselect(
        "Expiry buckets",
        list(EXPIRY_BUCKETS_ORDER),
        default=["Expired", "0-30 days", "31-60 days", "61-90 days", "Unknown"],
        key="exp_bucket_filter",
    )
    only_pos = f2.checkbox("Show positive stock batches only", value=True, key="exp_pos_only_chk")

    bview = bats[bats["expiry_bucket"].isin(sel_buckets)].copy()
    if only_pos:
        bview = bview[bview["quantity"] > 0]
    bview["recommended_action"] = [
        _recommended_expiry_action(str(r["expiry_bucket"]), float(r["quantity"]))
        for _, r in bview.iterrows()
    ]
    st.dataframe(bview, width="stretch", height=400, hide_index=True, alt="Batch expiry register")
    csv_download(bview, "aaradhya_batch_expiry_control.csv", "Download batch expiry CSV")

    if can_manage and not bview.empty:
        with st.expander("Assign batch expiry follow-up audit note"):
            with st.form("expiry_action_form", clear_on_submit=True):
                sel_batch_idx = st.selectbox(
                    "Select batch row",
                    bview.index.tolist(),
                    format_func=lambda i: f"{bview.loc[i, 'product_name']} | Batch {bview.loc[i, 'batch_number']} ({bview.loc[i, 'expiry_bucket']})",
                    key="exp_action_sel",
                )
                note = st.text_input("Follow-up note / owner", placeholder="e.g., Return-to-supplier review assigned to Rep A")
                if st.form_submit_button("Log expiry action"):
                    row_b = bview.loc[sel_batch_idx]
                    log_audit_event(
                        con,
                        actor=actor,
                        action="expiry_action_logged",
                        entity_type="inventory_batch",
                        entity_id=f"{row_b['product_code']}|{row_b['batch_number']}",
                        details={
                            "product_name": str(row_b["product_name"]),
                            "expiry_bucket": str(row_b["expiry_bucket"]),
                            "quantity": float(row_b["quantity"]),
                            "note": note.strip(),
                        },
                    )
                    st.success(f"Logged expiry review action for {row_b['product_name']} (Batch {row_b['batch_number']}).")

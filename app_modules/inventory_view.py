"""Phase 2 Inventory Intelligence & Expiry / Batch Control UI screens."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.config import load_config
from core.data_quality import load_unit_conversions
from core.database import ensure_invoice_detail, get_app_paths, load_snapshot_zip_bytes, log_audit_event
from core.field_ops_engine import load_return_claims, update_return_claim_status
from core.formatting import format_inr
from core.inventory_intelligence import (
    EXPIRY_BUCKETS_ORDER,
    analyze_marg_inventory_zip,
    build_purchase_order_proposals,
    compute_batch_clearance_discounts,
    compute_expiry_exposure_summary,
    compute_item_profitability,
    delete_product_photo,
    export_product_catalog_excel_bytes,
    export_product_catalog_pdf_bytes,
    get_product_photo,
    list_product_photos,
    load_company_product_catalog,
    load_company_purchase_sale_movements,
    load_inventory_batches,
    load_inventory_movements,
    load_inventory_products,
    save_inventory_for_snapshot,
    save_product_photo,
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
    st.subheader(":material/warehouse: Inventory intelligence & stock reconciliation")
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
            "Company PO proposals",
            "Movement ledger",
            "Company purchase & sale",
            "Company product catalog",
            "Live Ops (>90d Dead Stock)",
            "Supplier rate comparison",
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
        with st.container(border=True):
            st.markdown("**:material/shopping_bag: Company Purchase Order (PO) Proposals**")
            po_df = build_purchase_order_proposals(con, str(selected.snapshot_key), cfg=cfg)
            if po_df.empty:
                st.success("All tracked SKUs have healthy stock coverage; no reorder PO needed right now.")
            else:
                gcodes = sorted(po_df["gcode"].astype(str).unique().tolist())
                sel_gcodes = st.multiselect("Filter by Company / GCODE", gcodes, default=gcodes, key="inv_po_gcode_f")
                po_view = po_df[po_df["gcode"].isin(sel_gcodes)].copy()
                with st.grid(3, gap="small"):
                    st.metric("SKUs to Reorder", f"{len(po_view):,}", border=True, height="stretch")
                    st.metric("Total Suggested Qty", f"{float(po_view['suggested_reorder_qty'].sum()):,.1f}", border=True, height="stretch")
                    st.metric("Estimated PO Value (PRATE)", format_inr(float(po_view["est_po_value"].sum())), border=True, height="stretch")
                show_po_cols = [
                    c
                    for c in [
                        "gcode",
                        "product_code",
                        "product_name",
                        "packing",
                        "unit",
                        "closing_qty",
                        "stock_coverage_days",
                        "suggested_reorder_qty",
                        "est_purchase_rate",
                        "est_po_value",
                        "stock_alert_severity",
                    ]
                    if c in po_view.columns
                ]
                st.dataframe(
                    po_view[show_po_cols],
                    column_config={
                        "stock_coverage_days": st.column_config.NumberColumn("Coverage (d)", format="%.1f d"),
                        "suggested_reorder_qty": st.column_config.NumberColumn("Reorder Qty", format="%.1f"),
                        "est_purchase_rate": st.column_config.NumberColumn("Est. PRATE", format="₹%.2f"),
                        "est_po_value": st.column_config.NumberColumn("Est. PO Value", format="₹%.0f"),
                    },
                    width="stretch",
                    height=380,
                    hide_index=True,
                    alt="Company PO proposals",
                )
                csv_download(po_view[show_po_cols], "aaradhya_company_po_proposals.csv", "Download Company PO CSV")

    with tabs[4]:
        prod_q = st.text_input("Filter movements by product name or code (optional)", key="inv_mov_pcode").strip()
        mov_df = load_inventory_movements(con, str(selected.snapshot_key), archive_dir=archive_dir)
        if prod_q and not mov_df.empty:
            lq = prod_q.lower()
            mov_df = mov_df[
                mov_df["product_name"].astype(str).str.lower().str.contains(lq, na=False)
                | mov_df["product_code"].astype(str).str.lower().str.contains(lq, na=False)
            ]
        if mov_df.empty:
            st.info("No product movement rows match the current filter.")
        else:
            disp_cols = [
                "movement_date", "product_name", "batch_number", "movement_type", "source_voucher",
                "quantity_in", "quantity_out", "signed_quantity", "unit",
                "customer_name", "supplier_name", "confidence",
            ]
            disp_mov = mov_df[[c for c in disp_cols if c in mov_df.columns]]
            st.dataframe(disp_mov, width="stretch", height=380, hide_index=True, alt="Product stock movements")
            csv_download(disp_mov, "aaradhya_inventory_movements.csv", "Download movements CSV")

    with tabs[5]:
        _render_company_purchase_sale_tab(con, selected, archive_dir=archive_dir)

    with tabs[6]:
        render_company_product_catalog_dashboard(
            con,
            selected,
            archive_dir=archive_dir,
            key_prefix="inv_cat",
        )
        with st.expander("Upload / manage product photos", expanded=False):
            _render_product_photos_tab(con, prods, actor=actor, role=str(current_user.get("role", "")))

    with tabs[7]:
        _render_live_ops_dead_stock_tab(con, selected, archive_dir=archive_dir, actor=actor, role=str(current_user.get("role", "")))

    with tabs[8]:
        _render_supplier_rate_comparison_tab(
            con,
            archive_dir=archive_dir,
            selected=selected,
            cfg=cfg,
            prods=prods,
        )


@st.cache_data(ttl=600, show_spinner=False)
def _cached_supplier_purchase_rate_history(
    db_path_str: str,
    archive_dir_str: str,
    snapshot_key: str,
    all_snapshots: bool,
) -> pd.DataFrame:
    from core.database import init_db
    from core.supplier_rate_comparison import load_supplier_purchase_rate_history

    c = init_db(Path(db_path_str))
    try:
        return load_supplier_purchase_rate_history(
            c,
            Path(archive_dir_str),
            snapshot_key,
            all_snapshots=all_snapshots,
        )
    finally:
        c.close()


def _render_supplier_rate_comparison_tab(
    con,
    *,
    archive_dir: Path,
    selected,
    cfg: dict,
    prods: pd.DataFrame,
) -> None:
    """Upload an item list document, compare rates across historical purchase invoices, and recommend suppliers."""
    from core.supplier_rate_comparison import (
        build_sample_upload_template_excel,
        compare_suppliers_for_items,
        export_supplier_comparison_excel,
        export_supplier_comparison_pdf,
        load_supplier_purchase_rate_history,
        parse_uploaded_item_document,
    )

    st.markdown("#### :material/compare_arrows: Purchase Advisor — Supplier Rate Comparison")
    st.caption(
        "Upload an Excel, CSV, or TXT document with items you want to purchase (or paste a list below). "
        "The system checks all historical purchase invoices (`dis.csv` + `mdis.csv`, net landed rate `LPRATE` after free qty & discounts) "
        "and recommends the best supplier for each item."
    )

    c_up, c_opts = st.columns([2, 1])
    with c_up:
        uploaded = st.file_uploader(
            "Upload Item List Document (.xlsx, .xls, .csv, .txt)",
            type=["xlsx", "xls", "csv", "txt"],
            key="sup_cmp_uploader",
        )
    with c_opts:
        all_snaps = st.checkbox(
            "Compare across all archived snapshots",
            value=True,
            key="sup_cmp_all_snaps",
        )
        st.download_button(
            "Download Sample Template (.xlsx)",
            data=build_sample_upload_template_excel(),
            file_name="purchase_items_template.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key="sup_cmp_sample_dl",
        )

    pasted = st.text_area(
        "Or paste item names (one per line, optional `Item Name, Qty, Quoted Rate`)",
        height=100,
        placeholder="LIVINAC P TAB, 100\nLIVINAC SP TAB, 50\nPAN-D CAP, 200",
        key="sup_cmp_paste",
    )

    req_df = parse_uploaded_item_document(
        uploaded.getvalue() if uploaded is not None else None,
        uploaded.name if uploaded is not None else "",
        pasted_text=pasted,
    )
    if req_df.empty:
        st.info("Upload an item list document or paste item names above to compare supplier purchase rates.")
        return

    with st.spinner("Scanning purchase invoices across snapshots and comparing supplier rates..."):
        db_file = ""
        try:
            db_file = str(con.execute("PRAGMA database_list").fetchone()[2] or "")
        except Exception:
            db_file = ""
        if db_file:
            pur_hist = _cached_supplier_purchase_rate_history(
                db_file,
                str(archive_dir),
                str(selected.snapshot_key),
                bool(all_snaps),
            )
        else:
            pur_hist = load_supplier_purchase_rate_history(
                con,
                archive_dir,
                str(selected.snapshot_key),
                cfg=cfg,
                all_snapshots=all_snaps,
            )
        result = compare_suppliers_for_items(req_df, pur_hist, prods_df=prods)

    k = result["kpis"]
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Items Uploaded", f"{k['items_uploaded']:,}")
    m2.metric("Matched in Purchases", f"{k['items_matched']:,}")
    m3.metric("Recommended Suppliers", f"{k['suppliers_recommended']:,}")
    m4.metric("Est. Order Value", format_inr(k["total_est_value"]))
    m5.metric("Savings vs 2nd Best", format_inr(k["total_savings_vs_2nd"]))

    source_lbl = uploaded.name if uploaded is not None else "Pasted List"
    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "Download Purchase Recommendation (PDF)",
        data=export_supplier_comparison_pdf(result, source_label=source_lbl),
        file_name="supplier_rate_comparison.pdf",
        mime="application/pdf",
        width="stretch",
        key="sup_cmp_dl_pdf",
    )
    dl2.download_button(
        "Download Purchase Recommendation (Excel)",
        data=export_supplier_comparison_excel(result, source_label=source_lbl),
        file_name="supplier_rate_comparison.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="sup_cmp_dl_xlsx",
    )

    st.markdown("##### Recommended Purchase Plan (Best Supplier per Item)")
    if not result["recommendations"].empty:
        st.dataframe(result["recommendations"], width="stretch", hide_index=True, alt="Result table (Inventory)")
    else:
        st.warning("None of the uploaded items matched any historical purchase invoices.")

    if not result["supplier_summary"].empty:
        st.markdown("##### Consolidated Order by Recommended Supplier (From Whom to Purchase)")
        st.dataframe(result["supplier_summary"], width="stretch", hide_index=True, alt="Result table (Inventory)")

    if not result["comparisons"].empty:
        st.markdown("##### Detailed Supplier Rate Comparison (All Purchase Invoices)")
        st.dataframe(result["comparisons"], width="stretch", hide_index=True, alt="Result table (Inventory)")

    if not result["unmatched"].empty:
        with st.expander(f"Unmatched Items ({len(result['unmatched'])})", expanded=False):
            st.dataframe(result["unmatched"], width="stretch", hide_index=True, alt="Result table (Inventory)")


def _render_live_ops_dead_stock_tab(con, selected, *, archive_dir: Path | None = None, actor: str = "", role: str = "") -> None:
    """Weekly Live Ops Dead-Stock Liquidation Showcase (>90d stuck inventory -> customer strategies -> rep auto-assign)."""
    from core.live_ops_engine import (
        approve_and_assign_live_ops_plan,
        generate_live_ops_dead_stock_plan,
        load_live_ops_plan_items,
        load_live_ops_plans,
    )

    st.caption(
        "Live Ops Loop: Runs automatically every Friday evening (>= 18:00) to prepare Saturday Showcase plans "
        "for stock stuck >90 days. Once approved, strategies auto-assign to Sales Reps for Monday execution."
    )
    if archive_dir is not None:
        ensure_invoice_detail(con, archive_dir, selected)

    c_btn, c_info = st.columns([1.2, 2.8])
    if c_btn.button("Run Live-Ops Analysis Now", type="primary", key="live_ops_run_now"):
        res = generate_live_ops_dead_stock_plan(
            con,
            snapshot_key=str(selected.snapshot_key),
            archive_dir=archive_dir,
            trigger_mode="Manual Run",
        )
        if res.get("ok"):
            st.success(
                f"Generated Plan {res['week_key']}: {res['stuck_sku_count']} stuck SKUs "
                f"({format_inr(res['total_stuck_value'])}) -> {res['mapped_items_count']} customer strategies."
            )
            st.rerun()
        else:
            st.warning(res.get("reason", "Could not generate plan."))

    plans = load_live_ops_plans(con)
    if plans.empty:
        st.info("No Live Ops Dead-Stock plans generated yet. Click 'Run Live-Ops Analysis Now' to preview.")
        return

    plan_labels = [
        f"{r['week_key']} · {r['status']} · {int(r['stuck_sku_count'])} SKUs ({format_inr(float(r['total_stuck_value']))})"
        for _, r in plans.iterrows()
    ]
    sel_idx = st.selectbox("Select Weekly Plan", range(len(plan_labels)), format_func=lambda i: plan_labels[i], key="live_ops_plan_sel")
    plan = plans.iloc[sel_idx]
    pid = int(plan["plan_id"])

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Week", str(plan["week_key"]))
    k2.metric("Stuck >90d SKUs", f"{int(plan['stuck_sku_count']):,}")
    k3.metric("Total Stuck Value", format_inr(float(plan["total_stuck_value"])))
    k4.metric("Saturday Showcase", str(plan["showcase_date"]))
    k5.metric("Monday Execution", str(plan["execution_start_date"]))

    can_approve = bool(role.strip()) and role.strip() not in {"MR", "Sales Representative", "Read-only"}
    if str(plan["status"]) != "Approved & Assigned":
        st.info(f"Status: **{plan['status']}** ({plan['trigger_mode']}). Review strategies below and approve to auto-assign to Sales Reps.")
        if can_approve and st.button("Approve & Auto-Assign to Sales Reps", type="primary", key=f"live_ops_approve_{pid}"):
            app_res = approve_and_assign_live_ops_plan(con, plan_id=pid, approved_by=actor)
            st.success(
                f"Plan approved! Auto-assigned {app_res['actions_created']} tasks to Sales Reps (Due: {app_res['due_date']})."
            )
            st.rerun()
    else:
        st.success(f"Approved by **{plan['approved_by']}** at {plan['approved_at']} — Auto-assigned to Sales Reps for Monday ({plan['execution_start_date']}).")

    items = load_live_ops_plan_items(con, pid)
    if items.empty:
        st.info("No stuck >90d SKUs found in this plan.")
        return

    f1, f2, f3 = st.columns(3)
    reps = sorted(items["assigned_rep"].dropna().astype(str).unique().tolist())
    sel_reps = f1.multiselect("Filter by Sales Rep", reps, default=[], key=f"lo_rep_{pid}")
    comps = sorted(items["company"].dropna().astype(str).unique().tolist())
    sel_comps = f2.multiselect("Filter by Company", comps, default=[], key=f"lo_comp_{pid}")
    q = f3.text_input("Search product, customer, or strategy", key=f"lo_q_{pid}").strip().lower()

    view = items.copy()
    if sel_reps:
        view = view[view["assigned_rep"].isin(sel_reps)]
    if sel_comps:
        view = view[view["company"].isin(sel_comps)]
    if q:
        view = view[
            view["product_name"].astype(str).str.lower().str.contains(q, na=False)
            | view["customer_name"].astype(str).str.lower().str.contains(q, na=False)
            | view["selling_strategy"].astype(str).str.lower().str.contains(q, na=False)
        ]

    rep_summary = (
        view.groupby("assigned_rep", as_index=False)
        .agg(strategies=("item_id", "count"), target_qty=("recommended_qty", "sum"), target_value=("target_value", "sum"))
        .sort_values("target_value", ascending=False)
    )
    st.markdown("**Rep-wise Liquidation Load**")
    st.dataframe(
        rep_summary,
        column_config={"target_value": st.column_config.NumberColumn("Target Value", format="₹%.2f")},
        width="stretch",
        height=200,
        hide_index=True,
        alt="Rep Summary table (Inventory)",
    )

    st.markdown("**Customer-Specific Selling Strategies**")
    disp_cols = [
        "product_name", "company", "days_stuck", "expiry_bucket", "closing_qty",
        "customer_name", "assigned_rep", "payment_cycle_profile", "purchase_affinity",
        "selling_strategy", "recommended_qty", "target_value", "assigned_action_id",
    ]
    disp = view[[c for c in disp_cols if c in view.columns]]
    st.dataframe(
        disp,
        column_config={"target_value": st.column_config.NumberColumn("Target Value", format="₹%.2f")},
        width="stretch",
        height=400,
        hide_index=True,
        alt="Disp table (Inventory)",
    )
    csv_download(disp, f"aaradhya_live_ops_{plan['week_key']}.csv", "Download Live Ops Plan CSV")


def render_company_product_catalog_dashboard(
    con,
    selected,
    *,
    archive_dir: Path | None = None,
    allowed_companies: list[str] | None = None,
    key_prefix: str = "cat",
) -> None:
    """Display all products for selected company with MRP, Pack Size, Rate (PTR/PRATE), and Photo."""
    from core.database import ensure_commercial_catalog

    if archive_dir is not None:
        ensure_commercial_catalog(con, archive_dir, selected)

    df = load_company_product_catalog(
        con,
        str(selected.snapshot_key),
        companies=allowed_companies,
        archive_dir=archive_dir,
    )
    if df.empty:
        st.info("No product catalog records available for this snapshot.")
        return

    companies = sorted(df["company"].dropna().astype(str).unique().tolist())
    c1, c2, c3 = st.columns([1.4, 1.4, 0.8])
    sel_comp = c1.selectbox(
        "Select Company",
        ["All Companies"] + companies,
        key=f"{key_prefix}_company_sel",
    )
    q = c2.text_input("Search product name, code, or pack", key=f"{key_prefix}_search").strip().lower()
    only_photos = c3.checkbox("Only with photo", key=f"{key_prefix}_only_photos")

    view = df.copy()
    if sel_comp != "All Companies":
        view = view[view["company"] == sel_comp]
    if q:
        view = view[
            view["product_name"].astype(str).str.lower().str.contains(q, na=False)
            | view["product_code"].astype(str).str.lower().str.contains(q, na=False)
            | view["packing"].astype(str).str.lower().str.contains(q, na=False)
        ]

    photo_map = {p["product_code"]: p for p in list_product_photos(con)}
    view["has_photo"] = view["product_code"].astype(str).str.strip().str.upper().isin(photo_map)
    if only_photos:
        view = view[view["has_photo"]]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Products", f"{len(view):,}")
    k2.metric("With Photo", f"{int(view['has_photo'].sum()):,}")
    k3.metric("Avg MRP", format_inr(float(view["mrp"].mean())) if not view.empty else "₹0")
    k4.metric("Avg Rate (PTR)", format_inr(float(view["rate_ptr"].mean())) if not view.empty else "₹0")

    if view.empty:
        st.info("No products match the selected filters.")
        return

    dl1, dl2, _ = st.columns([1.1, 1.1, 1.8])
    cat_title = f"Aaradhya Product Catalog - {sel_comp}"
    slug = "".join(ch.lower() if ch.isalnum() else "_" for ch in sel_comp).strip("_") or "all"
    dl1.download_button(
        "Download PDF Catalog (with Images)",
        data=export_product_catalog_pdf_bytes(view, photo_map, title=cat_title),
        file_name=f"aaradhya_catalog_{slug}.pdf",
        mime="application/pdf",
        key=f"{key_prefix}_dl_pdf",
    )
    dl2.download_button(
        "Download Excel Catalog (with Images)",
        data=export_product_catalog_excel_bytes(view, photo_map),
        file_name=f"aaradhya_catalog_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"{key_prefix}_dl_xlsx",
    )

    max_cards = 60
    if len(view) > max_cards:
        st.caption(f"Showing first {max_cards} of {len(view)} products. Use the Company selector or search box to narrow down.")

    card_rows = view.head(max_cards).to_dict("records")
    cols = st.columns(3)
    for idx, r in enumerate(card_rows):
        pcode = str(r.get("product_code") or "").strip().upper()
        pname = str(r.get("product_name") or pcode)
        pack = str(r.get("packing") or "").strip() or str(r.get("unit") or "—")
        mrp = float(r.get("mrp") or 0.0)
        ptr = float(r.get("rate_ptr") or 0.0)
        prate = float(r.get("prate") or 0.0)
        bal = float(r.get("balance_qty") or 0.0)
        comp = str(r.get("company") or "")
        ph = photo_map.get(pcode)

        with cols[idx % 3]:
            with st.container(border=True):
                if ph is not None:
                    st.image(ph["image_blob"], width="stretch")
                else:
                    st.markdown(
                        "<div style='height:120px;border-radius:8px;background:rgba(37,99,235,0.12);"
                        "border:1px dashed rgba(37,99,235,0.32);"
                        "display:flex;align-items:center;justify-content:center;"
                        "color:var(--text-color);font-weight:600;font-size:13px;opacity:0.85;'>No Photo</div>",
                        unsafe_allow_html=True,
                    )
                st.markdown(f"**{pname}**")
                st.caption(f"{comp} · Code: `{pcode}`")
                m1, m2 = st.columns(2)
                m1.markdown(f"**MRP:** ₹{mrp:,.2f}")
                m2.markdown(f"**Pack:** {pack}")
                m3, m4 = st.columns(2)
                m3.markdown(f"**Rate (PTR):** ₹{ptr:,.2f}")
                m4.markdown(f"**Stock:** {bal:,.0f}")
                if prate > 0:
                    st.caption(f"Purchase Rate (PRATE): ₹{prate:,.2f}")

    with st.expander("Tabular View & CSV Export"):
        disp = view[["company", "product_code", "product_name", "packing", "unit", "mrp", "rate_ptr", "prate", "balance_qty", "has_photo"]]
        st.dataframe(disp, width="stretch", height=320, hide_index=True, alt="Disp table (Inventory)")
        csv_download(disp, "aaradhya_company_product_catalog.csv", "Download Catalog CSV")


def _render_product_photos_tab(con, prods: pd.DataFrame, *, actor: str, role: str = "") -> None:
    """Allow uploading, previewing, and deleting photos for each product."""
    can_manage = bool(role.strip()) and role.strip() not in {"MR", "Sales Representative", "Read-only"}
    st.caption("Upload and manage product photos (stored in the database and synced across restarts).")
    if prods.empty:
        st.info("No products loaded in this snapshot.")
        return

    prod_list = (
        prods[["product_code", "product_name"]]
        .drop_duplicates("product_code")
        .sort_values("product_name")
    )
    q = st.text_input("Search product by name or code", key="prod_photo_search").strip().lower()
    if q:
        prod_list = prod_list[
            prod_list["product_code"].astype(str).str.lower().str.contains(q, na=False)
            | prod_list["product_name"].astype(str).str.lower().str.contains(q, na=False)
        ]

    if prod_list.empty:
        st.info("No products match your search.")
        return

    opts = [
        f"{str(r['product_name']).strip()} ({str(r['product_code']).strip()})"
        for _, r in prod_list.iterrows()
    ]
    code_by_label = {
        f"{str(r['product_name']).strip()} ({str(r['product_code']).strip()})": (
            str(r["product_code"]).strip(),
            str(r["product_name"]).strip(),
        )
        for _, r in prod_list.iterrows()
    }

    c1, c2 = st.columns([1.2, 1])
    sel_lbl = c1.selectbox("Select product", opts, key="prod_photo_sel")
    sel_code, sel_name = code_by_label[sel_lbl]

    existing = get_product_photo(con, sel_code)
    with c2:
        if existing:
            st.image(existing["image_blob"], caption=f"{sel_name} · Updated {existing['updated_at']}", width=220)
            if can_manage and st.button("Remove photo", key=f"del_photo_{sel_code}"):
                delete_product_photo(con, sel_code)
                st.success(f"Removed photo for {sel_name}.")
                st.rerun()
        else:
            st.info("No photo uploaded for this product yet.")

    if can_manage:
        uploaded = c1.file_uploader(
            "Upload product photo (PNG, JPG, WEBP)",
            type=["png", "jpg", "jpeg", "webp"],
            key=f"up_photo_{sel_code}",
        )
        if uploaded is not None:
            c1.image(uploaded.getvalue(), caption="Preview", width=180)
            if c1.button("Save product photo", type="primary", key=f"save_photo_{sel_code}"):
                res = save_product_photo(
                    con,
                    product_code=sel_code,
                    product_name=sel_name,
                    filename=uploaded.name,
                    mime_type=uploaded.type or "image/jpeg",
                    image_bytes=uploaded.getvalue(),
                    updated_by=actor,
                )
                log_audit_event(
                    con,
                    actor=actor,
                    action="product_photo_uploaded",
                    entity_type="product",
                    entity_id=sel_code,
                    details={"filename": res["filename"], "size_bytes": res["size_bytes"]},
                )
                st.success(f"Saved photo for {sel_name} ({res['size_bytes'] // 1024} KB).")
                st.rerun()
    else:
        c1.info("Photo upload/removal is restricted for MR, Sales Representative, and Read-only roles.")

    st.divider()
    all_photos = list_product_photos(con)
    st.markdown(f"**Uploaded Product Photos ({len(all_photos)})**")
    if not all_photos:
        st.caption("No product photos uploaded yet.")
    else:
        cols = st.columns(4)
        for idx, ph in enumerate(all_photos):
            with cols[idx % 4]:
                st.image(
                    ph["image_blob"],
                    caption=f"{ph['product_name'] or ph['product_code']} ({ph['product_code']})",
                    width="stretch",
                )


def _render_company_purchase_sale_tab(con, selected, *, archive_dir: Path | None = None) -> None:
    """Render Company-wise Purchase & Sale analytics across Item, Date, Month, and Year."""
    import plotly.express as px

    if archive_dir is not None:
        ensure_invoice_detail(con, archive_dir, selected)
    cps = load_company_purchase_sale_movements(con, str(selected.snapshot_key), archive_dir=archive_dir)
    if cps.empty:
        st.info("No movement records available for company-wise purchase & sale analytics.")
        return

    st.caption(
        "Company-wise Purchase (PRATE) & Actual Sale Value (invoice_lines / dis.AMMMOUNT) "
        "sliced by Item, Date, Month, and Year."
    )

    c1, c2, c3, c4 = st.columns([1.2, 1, 1.2, 1.2])
    companies = sorted(cps["company"].dropna().astype(str).unique().tolist())
    sel_companies = c1.multiselect("Company / Group", companies, default=[], key="cps_company_f")
    granularity = c2.segmented_control(
        "Time view",
        ["Date-wise", "Month-wise", "Year-wise"],
        default="Month-wise",
        key="cps_granularity",
    ) or "Month-wise"
    min_dt = str(cps["date"].min())
    max_dt = str(cps["date"].max())
    date_rng = c3.text_input("Date range (YYYY-MM-DD..YYYY-MM-DD)", value=f"{min_dt}..{max_dt}", key="cps_date_rng").strip()
    item_q = c4.text_input("Search item code or name", key="cps_item_q").strip().lower()

    view = cps.copy()
    if sel_companies:
        view = view[view["company"].isin(sel_companies)]
    if ".." in date_rng:
        parts = [p.strip() for p in date_rng.split("..", 1)]
        if len(parts[0]) == 10:
            view = view[view["date"] >= parts[0]]
        if len(parts[1]) == 10:
            view = view[view["date"] <= parts[1]]
    if item_q:
        view = view[
            view["product_code"].astype(str).str.lower().str.contains(item_q, na=False)
            | view["product_name"].astype(str).str.lower().str.contains(item_q, na=False)
        ]

    if view.empty:
        st.info("No purchase/sale movements match the current filters.")
        return

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Net Purchase Qty", f"{view['net_purchase_qty'].sum():,.0f}")
    k2.metric("Est. Purchase Value (PRATE)", format_inr(float(view["est_purchase_value"].sum())))
    k3.metric("Net Sale Qty", f"{view['net_sale_qty'].sum():,.0f}")
    k4.metric("Actual Sale Value", format_inr(float(view["actual_sale_value"].sum())))

    time_col = {"Date-wise": "date", "Month-wise": "month", "Year-wise": "year"}[granularity]

    # Trend chart by Date / Month / Year
    time_agg = (
        view.groupby(time_col, as_index=False)[
            ["purchase_qty", "purchase_return_qty", "net_purchase_qty", "est_purchase_value",
             "sale_qty", "sales_return_qty", "net_sale_qty", "actual_sale_value"]
        ]
        .sum()
        .sort_values(time_col)
    )
    chart_long = time_agg.melt(
        id_vars=[time_col],
        value_vars=["net_purchase_qty", "net_sale_qty"],
        var_name="Type",
        value_name="Quantity",
    )
    chart_long["Type"] = chart_long["Type"].map({"net_purchase_qty": "Net Purchase Qty", "net_sale_qty": "Net Sale Qty"})
    fig_time = px.bar(
        chart_long,
        x=time_col,
        y="Quantity",
        color="Type",
        barmode="group",
        title=f"Purchase vs Sale ({granularity})",
    )
    fig_time.update_layout(height=340, margin=dict(l=10, r=10, t=40, b=10))
    st.plotly_chart(fig_time, width="stretch")

    # Company-wise summary
    comp_agg = (
        view.groupby("company", as_index=False)[
            ["purchase_qty", "purchase_return_qty", "net_purchase_qty", "est_purchase_value",
             "sale_qty", "sales_return_qty", "net_sale_qty", "actual_sale_value"]
        ]
        .sum()
        .sort_values("actual_sale_value", ascending=False)
    )
    st.markdown("**Company-wise Purchase & Sale Summary**")
    st.dataframe(comp_agg, width="stretch", height=300, hide_index=True, alt="Comp Agg table (Inventory)")
    csv_download(comp_agg, "aaradhya_company_purchase_sale.csv", "Download Company-wise CSV")

    # Item-wise summary + profitability (COGS-matched to sold quantity)
    item_agg = (
        view.groupby(["company", "product_code", "product_name", "unit"], as_index=False)[
            ["purchase_qty", "purchase_return_qty", "net_purchase_qty", "est_purchase_value",
             "sale_qty", "sales_return_qty", "net_sale_qty", "cogs_value", "actual_sale_value"]
        ]
        .sum()
        .sort_values(["actual_sale_value", "est_purchase_value"], ascending=False)
    )
    item_agg = compute_item_profitability(item_agg)
    st.markdown("**Item-wise Purchase & Sale Summary**")
    st.dataframe(
        item_agg,
        column_config={
            "est_purchase_value": st.column_config.NumberColumn("Purchase Value", format="₹%.2f"),
            "cogs_value": st.column_config.NumberColumn("Sold Cost (COGS)", format="₹%.2f"),
            "actual_sale_value": st.column_config.NumberColumn("Actual Sale Value", format="₹%.2f"),
            "profit_value": st.column_config.NumberColumn("Gross Profit (₹)", format="₹%.2f"),
            "profit_pct": st.column_config.NumberColumn("Profit %", format="%.2f%%"),
        },
        width="stretch",
        height=340,
        hide_index=True,
        alt="Item Agg table (Inventory)",
    )
    csv_download(item_agg, "aaradhya_item_purchase_sale.csv", "Download Item-wise CSV")

    # Profitability Section (Gross Profit = Actual Sale Value - COGS of Sold Qty, when Sale > COGS)
    prof_items = item_agg[item_agg["profitability_status"] == "Profitable"].sort_values(
        by=["profit_pct", "profit_value"], ascending=[False, False], na_position="last"
    )
    st.markdown("**Item-wise Profitability (Actual Sale Value vs Cost of Sold Qty)**")
    p1, p2, p3 = st.columns(3)
    p1.metric("Profitable Items", f"{len(prof_items):,} / {len(item_agg):,}")
    tot_profit = float(prof_items["profit_value"].sum()) if not prof_items.empty else 0.0
    tot_prof_cogs = float(prof_items["cogs_value"].sum()) if not prof_items.empty else 0.0
    overall_prof_pct = round((tot_profit / tot_prof_cogs) * 100.0, 2) if tot_prof_cogs > 0 else 0.0
    p2.metric("Realized Gross Profit (₹)", format_inr(tot_profit))
    p3.metric("Gross Profit % (Profitable Items)", f"{overall_prof_pct:.2f}%")
    if prof_items.empty:
        st.info("No items have Actual Sale Value exceeding Cost of Sold Qty (COGS) in the current filter.")
    else:
        prof_cols = [
            "company", "product_code", "product_name", "net_sale_qty",
            "cogs_value", "actual_sale_value", "profit_value", "profit_pct",
        ]
        st.dataframe(
            prof_items[prof_cols],
            column_config={
                "cogs_value": st.column_config.NumberColumn("Sold Cost (COGS)", format="₹%.2f"),
                "actual_sale_value": st.column_config.NumberColumn("Actual Sale Value", format="₹%.2f"),
                "profit_value": st.column_config.NumberColumn("Gross Profit (₹)", format="₹%.2f"),
                "profit_pct": st.column_config.NumberColumn("Profit %", format="%.2f%%"),
            },
            width="stretch",
            height=300,
            hide_index=True,
            alt="Prof Items table (Inventory)",
        )
        csv_download(prof_items[prof_cols], "aaradhya_item_profitability.csv", "Download Profitability CSV")

    # Time-wise (Date / Month / Year) + Company & Item detail
    time_detail = (
        view.groupby([time_col, "company", "product_code", "product_name"], as_index=False)[
            ["net_purchase_qty", "est_purchase_value", "net_sale_qty", "actual_sale_value"]
        ]
        .sum()
        .sort_values([time_col, "actual_sale_value"], ascending=[False, False])
    )
    st.markdown(f"**{granularity} Company & Item Breakdown**")
    st.dataframe(time_detail, width="stretch", height=340, hide_index=True, alt="Time Detail table (Inventory)")
    csv_download(time_detail, f"aaradhya_{time_col}_purchase_sale.csv", f"Download {granularity} CSV")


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
    st.subheader(":material/event_busy: Expiry & batch control")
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
    disc_all = compute_batch_clearance_discounts(
        bats, reference_date=str(selected.cutoff_date), cfg=load_config()
    )
    if not disc_all.empty:
        with st.container(border=True):
            st.markdown(":material/percent: Stock Dilution (60d) & Clearance Discount Policy (5% / 8% / 10%)")
            cnt_60_90 = int((disc_all["age_discount_pct"] == 5.0).sum())
            cnt_90_plus = int((disc_all["age_discount_pct"] == 8.0).sum())
            cnt_exp_3m = int((disc_all["expiry_discount_pct"] == 10.0).sum())
            cnt_dilute = int(disc_all["stock_age_bucket"].isin(["60-90 days", "> 90 days"]).sum())
            with st.grid(4, gap="small"):
                st.metric("Stock > 60d (Dilute / Return)", f"{cnt_dilute:,} batches", border=True, height="stretch")
                st.metric("60–90d Old (5% Disc)", f"{cnt_60_90:,} batches", border=True, height="stretch")
                st.metric("> 90d Old (8% Disc)", f"{cnt_90_plus:,} batches", border=True, height="stretch")
                st.metric("Expiry ≤ 3 Months (10% Disc)", f"{cnt_exp_3m:,} batches", border=True, height="stretch")
        bview_disc = compute_batch_clearance_discounts(
            bview, reference_date=str(selected.cutoff_date), cfg=load_config()
        )
        if not bview_disc.empty:
            bview = bview_disc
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

    st.divider()

    @st.fragment
    def _render_return_claims_panel() -> None:
        with st.container(border=True):
            st.markdown(":material/payments: Field Chemist Return / Breakage / Expiry Claims")
            claims_df = load_return_claims(con, limit=250)
            if claims_df.empty:
                st.info("No chemist expiry/breakage return claims logged from the field yet.")
                return
            rc_evt = st.dataframe(
                claims_df,
                column_config={
                    "claim_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "qty": st.column_config.NumberColumn("Qty", format="%.1f"),
                    "attachment_rel_path": None,
                },
                on_select="rerun",
                selection_mode="single-row",
                width="stretch",
                hide_index=True,
                alt="Chemist return claims",
            )
            csv_download(claims_df, "aaradhya_chemist_return_claims.csv", "Download Return Claims CSV")
            data_root = get_app_paths()["data_dir"]
            sel_cl_rows = getattr(getattr(rc_evt, "selection", None), "rows", []) or []
            clicked_cid = int(claims_df.iloc[sel_cl_rows[0]]["claim_id"]) if sel_cl_rows else None
            c_att = claims_df[claims_df["attachment_rel_path"].fillna("").astype(str).str.strip() != ""]

            cl1, cl2 = st.columns([1.2, 1], gap="medium")
            with cl1:
                if can_manage:
                    cid_list = claims_df["claim_id"].tolist()
                    def_c_idx = cid_list.index(clicked_cid) if clicked_cid in cid_list else 0
                    with st.form("claim_status_update_form"):
                        sel_uc = st.selectbox(
                            "Select claim to update (or click row above)",
                            cid_list,
                            index=def_c_idx,
                            format_func=lambda cid: (
                                f"Claim #{cid} · {claims_df.set_index('claim_id').loc[cid, 'customer_name']} · Qty {claims_df.set_index('claim_id').loc[cid, 'qty']}"
                            ),
                            key="inv_claim_upd_id",
                        )
                        uc_st = st.segmented_control(
                            "Claim status",
                            ["Open", "Approved", "Settled", "Rejected"],
                            default="Approved",
                            key="inv_claim_upd_st",
                        )
                        if st.form_submit_button("Update Claim Status", type="primary"):
                            update_return_claim_status(
                                con,
                                claim_id=int(sel_uc),
                                status=uc_st or "Approved",
                                acting_user_id=user_id,
                            )
                            st.success(f"Claim #{sel_uc} updated to {uc_st or 'Approved'}.")
                            st.rerun()
            with cl2:
                if not c_att.empty:
                    att_cids = c_att["claim_id"].tolist()
                    def_a_idx = att_cids.index(clicked_cid) if clicked_cid in att_cids else 0
                    sel_cid = st.selectbox(
                        "Inspect claim photo",
                        att_cids,
                        index=def_a_idx,
                        format_func=lambda cid: (
                            f"Claim #{cid} · {c_att.set_index('claim_id').loc[cid, 'customer_name']} · {c_att.set_index('claim_id').loc[cid, 'product_name']}"
                        ),
                        key="inv_claim_img_sel",
                    )
                    c_rel = str(c_att.set_index("claim_id").loc[sel_cid, "attachment_rel_path"])
                    if (data_root / c_rel).exists():
                        st.image(str(data_root / c_rel), caption=f"Claim #{sel_cid} photo", width=340)

    _render_return_claims_panel()

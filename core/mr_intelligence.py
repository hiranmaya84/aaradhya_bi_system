"""MR (Medical Representative) company-scoped stock traceability, customer persona & worth forecast, and demand prediction."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from core.inventory_intelligence import (
    compute_item_profitability,
    load_company_purchase_sale_movements,
    load_inventory_movements,
    load_inventory_products,
)


def _normalize_mr_traits(
    assigned_scope: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Normalize MR traits into sorted unique (COMPANY_UPPER, SUPPLIER_UPPER_OR_EMPTY) tuples."""
    traits: set[tuple[str, str]] = set()
    for item in assigned_scope or []:
        if isinstance(item, dict):
            c = str(item.get("company_name") or item.get("company") or "").strip().upper()
            s = str(item.get("supplier_name") or item.get("supplier") or "").strip().upper()
        elif isinstance(item, (tuple, list)):
            c = str(item[0] or "").strip().upper() if len(item) > 0 else ""
            s = str(item[1] or "").strip().upper() if len(item) > 1 else ""
        else:
            c = str(item or "").strip().upper()
            s = ""
        if s in {"ALL", "ALL SUPPLIERS", "ALL SUPPLIERS (MULTIPLE)", "*"}:
            s = ""
        if c:
            traits.add((c, s))
    return sorted(traits)


def load_mr_scoped_purchase_sale(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Return company purchase/sale movement rows filtered to MR's Company (+ optional Supplier) traits."""
    traits = _normalize_mr_traits(assigned_companies)
    if not traits:
        return pd.DataFrame()
    df = load_company_purchase_sale_movements(con, snapshot_key, archive_dir=archive_dir)
    if df.empty:
        return df

    comp_col = df["company"].astype(str).str.strip().str.upper()
    ccode_col = (
        df["company_code"].astype(str).str.strip().str.upper()
        if "company_code" in df.columns
        else comp_col
    )
    sup_name_col = (
        df["supplier_name"].astype(str).str.strip().str.upper()
        if "supplier_name" in df.columns
        else pd.Series("", index=df.index)
    )
    sup_code_col = (
        df["supplier_code"].astype(str).str.strip().str.upper()
        if "supplier_code" in df.columns
        else pd.Series("", index=df.index)
    )

    mask = pd.Series(False, index=df.index)
    for comp, sup in traits:
        c_match = (comp_col == comp) | (ccode_col == comp)
        if not sup:
            mask = mask | c_match
        else:
            s_match = (sup_name_col == sup) | (sup_code_col == sup)
            mask = mask | (c_match & s_match)
    return df[mask].reset_index(drop=True)


def load_mr_stock_traceability(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Return movement ledger rows (Distributor/Supplier -> Product -> Customer) for MR's traits."""
    traits = _normalize_mr_traits(assigned_companies)
    scoped = load_mr_scoped_purchase_sale(
        con, snapshot_key, traits, archive_dir=archive_dir
    )
    if scoped.empty:
        return pd.DataFrame()
    pcodes = set(scoped["product_code"].astype(str).str.strip().unique().tolist())
    mov = load_inventory_movements(con, snapshot_key, archive_dir=archive_dir)
    if mov.empty:
        return mov
    mov = mov[mov["product_code"].astype(str).str.strip().isin(pcodes)].copy()
    p_comp = (
        scoped[["product_code", "company"]]
        .drop_duplicates("product_code")
        .set_index("product_code")["company"]
        .to_dict()
    )
    mov["company"] = mov["product_code"].astype(str).str.strip().map(p_comp).fillna("")

    # Apply specific-supplier restriction if any trait specifies a supplier for that company
    comp_sup_rules: dict[str, set[str]] = {}
    all_sup_comps: set[str] = set()
    for comp, sup in traits:
        if not sup:
            all_sup_comps.add(comp)
        else:
            comp_sup_rules.setdefault(comp, set()).add(sup)

    if comp_sup_rules:
        keep_mask = pd.Series(True, index=mov.index)
        m_comp = mov["company"].astype(str).str.strip().str.upper()
        m_sname = mov["supplier_name"].astype(str).str.strip().str.upper()
        m_scode = mov["supplier_code"].astype(str).str.strip().str.upper()
        for comp, sups in comp_sup_rules.items():
            if comp in all_sup_comps:
                continue
            c_rows = m_comp == comp
            s_ok = m_sname.isin(sups) | m_scode.isin(sups)
            keep_mask = keep_mask & (~c_rows | s_ok)
        mov = mov[keep_mask].copy()

    return mov.reset_index(drop=True)


def forecast_mr_customer_worth(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...],
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Forecast customer persona, monthly worth, and yearly worth for customers buying MR's company products."""
    scoped = load_mr_scoped_purchase_sale(
        con, snapshot_key, assigned_companies, archive_dir=archive_dir
    )
    if scoped.empty:
        return pd.DataFrame()

    pcodes = sorted(set(scoped["product_code"].astype(str).str.strip().unique().tolist()))
    if not pcodes:
        return pd.DataFrame()

    placeholders = ",".join("?" for _ in pcodes)
    lines = pd.read_sql_query(
        f"""SELECT il.customer_code,
                   COALESCE(NULLIF(TRIM(c.customer_name), ''), il.customer_code) AS customer_name,
                   COALESCE(c.city, '') AS city,
                   COALESCE(c.area, '') AS area,
                   SUBSTR(il.invoice_date, 1, 7) AS month,
                   MAX(il.invoice_date) AS last_invoice_date,
                   SUM(il.line_amount) AS actual_sales
            FROM invoice_lines il
            LEFT JOIN customers c
              ON c.snapshot_key = il.snapshot_key AND UPPER(c.code) = UPPER(il.customer_code)
            WHERE il.snapshot_key = ? AND TRIM(il.product_code) IN ({placeholders})
            GROUP BY il.customer_code, SUBSTR(il.invoice_date, 1, 7)""",
        con,
        params=[snapshot_key, *pcodes],
    )
    if lines.empty:
        return pd.DataFrame()

    snap_row = con.execute("SELECT cutoff_date FROM snapshots WHERE snapshot_key=?", (snapshot_key,)).fetchone()
    ref_dt = pd.to_datetime(snap_row[0] if snap_row else None, errors="coerce")
    if pd.isna(ref_dt):
        ref_dt = pd.to_datetime(lines["last_invoice_date"], errors="coerce").max()

    all_months = sorted(lines["month"].dropna().astype(str).unique().tolist())
    n_months = max(1, len(all_months))
    recent_months = set(all_months[-3:]) if len(all_months) >= 3 else set(all_months)
    prior_months = set(all_months[:-3]) if len(all_months) > 3 else set()

    rows: list[dict] = []
    for ccode, grp in lines.groupby("customer_code"):
        first = grp.iloc[0]
        tot_sales = float(pd.to_numeric(grp["actual_sales"], errors="coerce").fillna(0.0).sum())
        act_months = int(grp["month"].nunique())
        avg_monthly = tot_sales / n_months
        yearly_worth = avg_monthly * 12.0

        rec_sum = float(grp[grp["month"].isin(recent_months)]["actual_sales"].sum())
        rec_avg = rec_sum / max(1, len(recent_months))
        if prior_months:
            pri_sum = float(grp[grp["month"].isin(prior_months)]["actual_sales"].sum())
            pri_avg = pri_sum / len(prior_months)
        else:
            pri_avg = avg_monthly

        trend_pct = ((rec_avg - pri_avg) / pri_avg * 100.0) if pri_avg > 0 else (100.0 if rec_avg > 0 else 0.0)
        last_dt = pd.to_datetime(grp["last_invoice_date"], errors="coerce").max()
        days_since = int(max(0, (ref_dt - last_dt).days)) if pd.notna(ref_dt) and pd.notna(last_dt) else 0

        if days_since > 45 or trend_pct <= -20.0:
            persona = "At-Risk / Declining"
            invest = "Retention — Win Back"
        elif avg_monthly >= 15000.0 and trend_pct >= 10.0:
            persona = "High-Value Growth Partner"
            invest = "High — Priority Investment"
        elif act_months >= max(2, n_months // 2):
            persona = "Steady Core Chemist"
            invest = "Medium — Nurture & Schemes"
        else:
            persona = "Developing / Seasonal Buyer"
            invest = "Selective — Trial Pitch"

        rows.append(
            {
                "customer_code": str(ccode),
                "customer_name": str(first["customer_name"]),
                "city": str(first["city"]),
                "area": str(first["area"]),
                "days_since_last_order": days_since,
                "active_months": act_months,
                "total_actual_sales": round(tot_sales, 2),
                "avg_monthly_worth": round(avg_monthly, 2),
                "projected_yearly_worth": round(yearly_worth, 2),
                "recent_3m_avg": round(rec_avg, 2),
                "trend_pct": round(trend_pct, 1),
                "customer_persona": persona,
                "investment_priority": invest,
            }
        )

    out = pd.DataFrame(rows)
    return out.sort_values("projected_yearly_worth", ascending=False).reset_index(drop=True)


def predict_mr_monthly_product_demand(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...],
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Predict monthly product demand from purchase/sale/movement history for stockist replenishment."""
    scoped = load_mr_scoped_purchase_sale(
        con, snapshot_key, assigned_companies, archive_dir=archive_dir
    )
    if scoped.empty:
        return pd.DataFrame()

    inv_prods = load_inventory_products(con, snapshot_key)
    stock_map = (
        inv_prods.set_index("product_code")["closing_qty"].to_dict()
        if not inv_prods.empty and "product_code" in inv_prods.columns
        else {}
    )

    all_months = sorted(scoped["month"].dropna().astype(str).unique().tolist())
    n_months = max(1, len(all_months))
    m_last3 = all_months[-3:]

    monthly_prod = (
        scoped.groupby(["company", "product_code", "product_name", "unit", "month"], as_index=False)[
            ["net_purchase_qty", "net_sale_qty", "cogs_value", "actual_sale_value"]
        ]
        .sum()
    )

    rows: list[dict] = []
    for (comp, pcode, pname, unit), grp in monthly_prod.groupby(
        ["company", "product_code", "product_name", "unit"]
    ):
        m_sale = dict(zip(grp["month"], grp["net_sale_qty"]))
        tot_sale = float(grp["net_sale_qty"].sum())
        tot_purch = float(grp["net_purchase_qty"].sum())
        avg_monthly_sale = tot_sale / n_months
        avg_monthly_purch = tot_purch / n_months

        # Weighted moving average over last 3 months (0.5 * M-1 + 0.3 * M-2 + 0.2 * M-3)
        if len(m_last3) == 3:
            pred = (
                0.5 * float(m_sale.get(m_last3[2], 0.0))
                + 0.3 * float(m_sale.get(m_last3[1], 0.0))
                + 0.2 * float(m_sale.get(m_last3[0], 0.0))
            )
        elif len(m_last3) == 2:
            pred = 0.6 * float(m_sale.get(m_last3[1], 0.0)) + 0.4 * float(m_sale.get(m_last3[0], 0.0))
        elif len(m_last3) == 1:
            pred = float(m_sale.get(m_last3[0], 0.0))
        else:
            pred = avg_monthly_sale

        pred = max(0.0, round(pred, 1))
        closing = float(stock_map.get(pcode, 0.0) or 0.0)
        cov_months = round(closing / pred, 2) if pred > 0 else None
        # Target 1.5 months buffer at stockist
        rec_order = max(0.0, round(pred * 1.5 - closing, 0))

        if pred <= 0:
            action = "Low / No Recent Demand"
        elif cov_months is not None and cov_months < 0.5:
            action = "Urgent: Approach Stockist (<0.5m stock)"
        elif cov_months is not None and cov_months < 1.5:
            action = "Plan Restock (0.5–1.5m stock)"
        else:
            action = "Healthy Stock (>1.5m)"

        rows.append(
            {
                "company": comp,
                "product_code": pcode,
                "product_name": pname,
                "unit": unit,
                "avg_monthly_purchase_qty": round(avg_monthly_purch, 1),
                "avg_monthly_sale_qty": round(avg_monthly_sale, 1),
                "predicted_next_month_demand": pred,
                "current_closing_stock": round(closing, 1),
                "stock_coverage_months": cov_months,
                "recommended_stockist_order_qty": rec_order,
                "stockist_action": action,
            }
        )

    out = pd.DataFrame(rows)
    return out.sort_values(
        ["recommended_stockist_order_qty", "predicted_next_month_demand"],
        ascending=[False, False],
    ).reset_index(drop=True)

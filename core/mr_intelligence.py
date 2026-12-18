"""MR (Medical Representative) company-scoped stock traceability, customer persona & worth forecast, and demand prediction."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

DEFAULT_EXCLUDED_SCHEME_BRANDS: tuple[str, ...] = (
    "LIVIN",
    "AIMIL",
    "JUPITOR",
    "HIMALAYA",
    "SEAMARK",
    "DABUR",
)


def _ensure_scheme_eligibility_table(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS scheme_eligibility_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            config_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT ''
        )"""
    )


def get_scheme_eligibility_config(con: sqlite3.Connection) -> dict[str, list[str]]:
    """Return configured offer/scheme eligibility rules (with default excluded brands)."""
    _ensure_scheme_eligibility_table(con)
    default_cfg: dict[str, list[str]] = {
        "excluded_brands": list(DEFAULT_EXCLUDED_SCHEME_BRANDS),
        "excluded_companies": [],
        "allowed_companies": [],
        "excluded_products": [],
        "allowed_products": [],
    }
    row = con.execute("SELECT config_json FROM scheme_eligibility_config WHERE id = 1").fetchone()
    if not row or not row[0]:
        return default_cfg
    try:
        parsed = json.loads(str(row[0]))
        return {
            "excluded_brands": [str(x).strip().upper() for x in parsed.get("excluded_brands", default_cfg["excluded_brands"]) if str(x).strip()],
            "excluded_companies": [str(x).strip() for x in parsed.get("excluded_companies", []) if str(x).strip()],
            "allowed_companies": [str(x).strip() for x in parsed.get("allowed_companies", []) if str(x).strip()],
            "excluded_products": [str(x).strip().upper() for x in parsed.get("excluded_products", []) if str(x).strip()],
            "allowed_products": [str(x).strip().upper() for x in parsed.get("allowed_products", []) if str(x).strip()],
        }
    except Exception:
        return default_cfg


def save_scheme_eligibility_config(
    con: sqlite3.Connection,
    *,
    excluded_brands: list[str] | tuple[str, ...] | None = None,
    excluded_companies: list[str] | None = None,
    allowed_companies: list[str] | None = None,
    excluded_products: list[str] | None = None,
    allowed_products: list[str] | None = None,
    updated_by: str = "",
) -> dict[str, list[str]]:
    """Save offer/scheme eligibility rules and trigger cloud sync."""
    _ensure_scheme_eligibility_table(con)
    cfg = {
        "excluded_brands": sorted({str(x).strip().upper() for x in (excluded_brands if excluded_brands is not None else DEFAULT_EXCLUDED_SCHEME_BRANDS) if str(x).strip()}),
        "excluded_companies": sorted({str(x).strip() for x in (excluded_companies or []) if str(x).strip()}),
        "allowed_companies": sorted({str(x).strip() for x in (allowed_companies or []) if str(x).strip()}),
        "excluded_products": sorted({str(x).strip().upper() for x in (excluded_products or []) if str(x).strip()}),
        "allowed_products": sorted({str(x).strip().upper() for x in (allowed_products or []) if str(x).strip()}),
    }
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO scheme_eligibility_config(id, config_json, updated_at, updated_by)
           VALUES (1, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               config_json = excluded.config_json,
               updated_at = excluded.updated_at,
               updated_by = excluded.updated_by""",
        (json.dumps(cfg), now, str(updated_by or "")),
    )
    con.commit()
    try:
        from core.cloud_sync import trigger_cloud_sync_async

        row = con.execute("PRAGMA database_list").fetchone()
        db_file = str(row[2] or "").strip() if row and len(row) >= 3 else ""
        if db_file and db_file != ":memory:":
            trigger_cloud_sync_async(db_file)
    except Exception:
        pass
    return cfg


def is_product_scheme_eligible(
    company: str,
    product_code: str,
    product_name: str,
    cfg: dict[str, list[str]],
) -> bool:
    """Determine if a product is eligible for offers/schemes under server policy."""
    comp_u = str(company or "").strip().upper()
    pcode_u = str(product_code or "").strip().upper()
    pname_u = str(product_name or "").strip().upper()

    if pcode_u in set(cfg.get("excluded_products", [])):
        return False
    if comp_u in {c.upper() for c in cfg.get("excluded_companies", [])}:
        return False

    allowed_comps = {c.upper() for c in cfg.get("allowed_companies", [])}
    allowed_prods = set(cfg.get("allowed_products", []))
    if allowed_comps or allowed_prods:
        if pcode_u in allowed_prods or comp_u in allowed_comps:
            return True
        return False

    for kw in cfg.get("excluded_brands", []):
        k = str(kw or "").strip().upper()
        if k and (k in comp_u or k in pname_u):
            return False
    return True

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
    pcodes = sorted(set(scoped["product_code"].astype(str).str.strip().unique().tolist()))
    mov = load_inventory_movements(
        con, snapshot_key, product_codes=pcodes, archive_dir=archive_dir
    )
    if mov.empty:
        return mov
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

    # Attach actual value: invoice_lines for Sale/Sales Return, prate for Purchase/Purchase Return
    if not mov.empty:
        mov["_dt"] = mov["movement_date"].astype(str).str.slice(0, 10)
        mov["_pc"] = mov["product_code"].astype(str).str.strip()
        mov["_cc"] = mov["customer_code"].fillna("").astype(str).str.strip().str.upper()
        mov["_mt"] = mov["movement_type"].astype(str).str.strip()
        qin = pd.to_numeric(mov["quantity_in"], errors="coerce").fillna(0.0)
        qout = pd.to_numeric(mov["quantity_out"], errors="coerce").fillna(0.0)

        # Rate lookup from scoped_df / product_commercial_catalog
        rate_rows = con.execute(
            """SELECT product_code, COALESCE(prate, 0.0), COALESCE(rate_ptr, 0.0)
               FROM product_commercial_catalog WHERE snapshot_key=?""",
            (snapshot_key,),
        ).fetchall()
        prate_map = {str(r[0]).strip(): float(r[1] or 0.0) for r in rate_rows}
        ptr_map = {str(r[0]).strip(): float(r[2] or 0.0) for r in rate_rows}

        inv_map: dict[tuple[str, str, str], float] = {}
        try:
            for idate, pcode, ccode, amt in con.execute(
                """SELECT SUBSTR(invoice_date, 1, 10), TRIM(product_code), UPPER(TRIM(customer_code)),
                          SUM(line_amount)
                   FROM invoice_lines
                   WHERE snapshot_key=?
                   GROUP BY SUBSTR(invoice_date, 1, 10), TRIM(product_code), UPPER(TRIM(customer_code))""",
                (snapshot_key,),
            ).fetchall():
                inv_map[(str(idate), str(pcode), str(ccode))] = float(amt or 0.0)
        except sqlite3.Error:
            pass

        # Precompute total sale qty per (date, product, customer) to split multi-batch lines proportionally
        sale_qty_sums: dict[tuple[str, str, str], float] = {}
        for dt_s, pc_s, cc_s, mt_s, qo_s in zip(mov["_dt"], mov["_pc"], mov["_cc"], mov["_mt"], qout):
            if mt_s == "Sale":
                k_t = (dt_s, pc_s, cc_s)
                sale_qty_sums[k_t] = sale_qty_sums.get(k_t, 0.0) + float(qo_s)

        vals: list[float] = []
        for dt_s, pc_s, cc_s, mt_s, qi_s, qo_s in zip(
            mov["_dt"], mov["_pc"], mov["_cc"], mov["_mt"], qin, qout
        ):
            if mt_s == "Sale":
                k_t = (dt_s, pc_s, cc_s)
                inv_amt = inv_map.get(k_t)
                tot_q = sale_qty_sums.get(k_t, 0.0)
                if inv_amt is not None and tot_q > 0:
                    v = inv_amt * (float(qo_s) / tot_q)
                else:
                    v = float(qo_s) * ptr_map.get(pc_s, 0.0)
            elif mt_s == "Sales Return":
                v = float(qi_s) * ptr_map.get(pc_s, 0.0)
            elif mt_s == "Purchase":
                v = float(qi_s) * prate_map.get(pc_s, 0.0)
            elif mt_s == "Purchase Return":
                v = float(qo_s) * prate_map.get(pc_s, 0.0)
            else:
                v = 0.0
            vals.append(round(v, 2))
        mov["value"] = vals
        mov.drop(columns=["_dt", "_pc", "_cc", "_mt"], inplace=True)
    else:
        mov["value"] = pd.Series(dtype=float)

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

    scheme_cfg = get_scheme_eligibility_config(con)
    elig_prods = (
        scoped.groupby(["company", "product_code", "product_name"], as_index=False)["actual_sale_value"]
        .sum()
        .sort_values("actual_sale_value", ascending=False)
    )
    elig_mask = [
        is_product_scheme_eligible(r["company"], r["product_code"], r["product_name"], scheme_cfg)
        for _, r in elig_prods.iterrows()
    ]
    elig_df = elig_prods[elig_mask]
    top_elig_names = [str(x) for x in elig_df["product_name"].head(3).tolist() if str(x).strip()]
    elig_skus_label = ", ".join(top_elig_names)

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

        if not elig_skus_label:
            scheme_rec = "No Scheme — Excluded Brand/Company Policy"
        elif persona == "At-Risk / Declining":
            scheme_rec = "Win-Back 3–5% Voucher or Overdue-Linked 10+1 on eligible SKUs"
        elif persona == "High-Value Growth Partner":
            scheme_rec = "Quarterly 2–3% Turnover Rebate or 20+2 Free Goods on eligible SKUs"
        elif persona == "Steady Core Chemist":
            scheme_rec = "Basket Combo (+1.5% on 5+ SKUs) or Half-Scheme (5+0.5) on eligible SKUs"
        else:
            scheme_rec = "Starter Trial (5+1) or 1–2% Prompt-Pay UPI Discount on eligible SKUs"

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
                "suggested_scheme": scheme_rec,
                "eligible_scheme_skus": elig_skus_label,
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


def compute_mr_monthly_status(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
    *,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Return month-wise purchase, actual sale, COGS, gross profit, and active customers/SKUs for MR."""
    scoped = load_mr_scoped_purchase_sale(
        con, snapshot_key, assigned_companies, archive_dir=archive_dir
    )
    if scoped.empty:
        return pd.DataFrame()

    m_agg = (
        scoped.groupby("month", as_index=False)[
            ["net_purchase_qty", "est_purchase_value", "net_sale_qty", "cogs_value", "actual_sale_value"]
        ]
        .sum()
    )
    sku_cnt = (
        scoped[scoped["net_sale_qty"] > 0]
        .groupby("month")["product_code"]
        .nunique()
        .to_dict()
    )

    pcodes = sorted(set(scoped["product_code"].astype(str).str.strip().unique().tolist()))
    cust_cnt: dict[str, int] = {}
    if pcodes:
        placeholders = ",".join("?" for _ in pcodes)
        try:
            for m_str, cnt in con.execute(
                f"""SELECT SUBSTR(invoice_date, 1, 7) AS m, COUNT(DISTINCT customer_code)
                    FROM invoice_lines
                    WHERE snapshot_key=? AND TRIM(product_code) IN ({placeholders})
                    GROUP BY SUBSTR(invoice_date, 1, 7)""",
                [snapshot_key, *pcodes],
            ).fetchall():
                cust_cnt[str(m_str)] = int(cnt or 0)
        except sqlite3.Error:
            pass

    rows: list[dict] = []
    for _, r in m_agg.sort_values("month", ascending=False).iterrows():
        m = str(r["month"] or "")
        if not m or m == "NaT":
            continue
        sale_v = round(float(r["actual_sale_value"] or 0.0), 2)
        cogs_v = round(float(r["cogs_value"] or 0.0), 2)
        gp = round(sale_v - cogs_v, 2)
        gp_pct = round((gp / cogs_v * 100.0), 1) if cogs_v > 0 else 0.0
        rows.append(
            {
                "month": m,
                "purchase_qty": round(float(r["net_purchase_qty"] or 0.0), 2),
                "purchase_value": round(float(r["est_purchase_value"] or 0.0), 2),
                "sale_qty": round(float(r["net_sale_qty"] or 0.0), 2),
                "actual_sale_value": sale_v,
                "cogs_value": cogs_v,
                "gross_profit": gp,
                "profit_pct": gp_pct,
                "active_skus": int(sku_cnt.get(m, 0)),
                "active_customers": int(cust_cnt.get(m, 0)),
            }
        )
    return pd.DataFrame(rows)


def build_mr_stock_excel_df(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
    *,
    month: str | None = None,
    archive_dir: Path | None = None,
) -> pd.DataFrame:
    """Build MR stock statement DataFrame with columns:
    item, opening qty, opening value, receipt qty, receipt value, Closing qty, Closing value.
    """
    cols = [
        "item",
        "opening qty",
        "opening value",
        "receipt qty",
        "receipt value",
        "Closing qty",
        "Closing value",
    ]
    scoped = load_mr_scoped_purchase_sale(
        con, snapshot_key, assigned_companies, archive_dir=archive_dir
    )
    if scoped.empty:
        return pd.DataFrame(columns=cols)

    inv_prods = load_inventory_products(con, snapshot_key)
    open_map: dict[str, float] = {}
    close_map: dict[str, float] = {}
    if not inv_prods.empty and "product_code" in inv_prods.columns:
        for _, r in inv_prods.iterrows():
            pc = str(r.get("product_code") or "").strip()
            open_map[pc] = float(r.get("opening_qty") or 0.0)
            close_map[pc] = float(r.get("closing_qty") or 0.0)

    prate_map = (
        scoped.drop_duplicates("product_code")
        .set_index("product_code")["prate"]
        .to_dict()
    )
    pname_map = (
        scoped.drop_duplicates("product_code")
        .set_index("product_code")["product_name"]
        .to_dict()
    )

    eff_month = str(month or "").strip()
    if eff_month.upper() in {"", "ALL", "ALL MONTHS"}:
        eff_month = ""

    rows: list[dict] = []
    for pcode, grp in scoped.groupby("product_code"):
        pc = str(pcode).strip()
        item_name = str(pname_map.get(pc) or pc)
        prate = float(prate_map.get(pc) or 0.0)
        snap_open = float(open_map.get(pc, 0.0))
        snap_close = float(close_map.get(pc, 0.0))

        if not eff_month:
            op_q = snap_open
            rec_q = float(grp["net_purchase_qty"].sum())
            cl_q = snap_close
        else:
            before = grp[grp["month"].astype(str) < eff_month]
            in_m = grp[grp["month"].astype(str) == eff_month]
            op_q = snap_open + float(before["net_purchase_qty"].sum()) - float(before["net_sale_qty"].sum())
            rec_q = float(in_m["net_purchase_qty"].sum())
            sale_q = float(in_m["net_sale_qty"].sum())
            cl_q = op_q + rec_q - sale_q

        rows.append(
            {
                "item": item_name,
                "opening qty": round(op_q, 2),
                "opening value": round(op_q * prate, 2),
                "receipt qty": round(rec_q, 2),
                "receipt value": round(rec_q * prate, 2),
                "Closing qty": round(cl_q, 2),
                "Closing value": round(cl_q * prate, 2),
            }
        )

    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values("item").reset_index(drop=True)


def export_mr_stock_excel_bytes(
    con: sqlite3.Connection,
    snapshot_key: str,
    assigned_companies: list[str] | tuple[str, ...] | list[dict[str, str]] | list[tuple[str, str]],
    *,
    month: str | None = None,
    archive_dir: Path | None = None,
) -> bytes:
    """Render the MR stock statement as an .xlsx byte stream using openpyxl."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    df = build_mr_stock_excel_df(
        con, snapshot_key, assigned_companies, month=month, archive_dir=archive_dir
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "MR Stock Report"

    headers = list(df.columns)
    ws.append(headers)
    hdr_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    hdr_font = Font(bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = hdr_fill
        cell.font = hdr_font

    for _, r in df.iterrows():
        ws.append([r[c] for c in headers])

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 14), 42)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""Aaradhya Pharmaceuticals — Yearbook 2026 generator for Customers, Managers, Associates (Sales Reps), and MRs."""

from __future__ import annotations

import io
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from core.auth import list_users
from core.database import infer_financial_year, load_customer_assignments, load_field_visits
from core.formatting import format_inr
from exports.customer_profile_export import build_customer_profile_excel, build_customer_profile_pdf


YEARBOOK_YEAR = "2026"


def _load_dedup_sales_all_years(con: sqlite3.Connection) -> pd.DataFrame:
    """Load deduplicated invoice_sales across all snapshots with year extracted."""
    try:
        df = pd.read_sql_query(
            """SELECT invoice_key, customer_code, invoice_date, final_amount
               FROM invoice_sales""",
            con,
        )
    except Exception:
        return pd.DataFrame(columns=["invoice_key", "customer_code", "invoice_date", "final_amount", "year", "ym"])
    if df.empty:
        df["year"] = pd.Series(dtype=str)
        df["ym"] = pd.Series(dtype=str)
        return df
    df = df.drop_duplicates(subset=["invoice_key"], keep="first").copy()
    df["customer_code"] = df["customer_code"].fillna("").astype(str).str.strip()
    df["invoice_date"] = df["invoice_date"].fillna("").astype(str).str.strip()
    df["final_amount"] = pd.to_numeric(df["final_amount"], errors="coerce").fillna(0.0)
    df["year"] = df["invoice_date"].str[:4]
    df["ym"] = df["invoice_date"].str[:7]
    return df


def _load_dedup_lines_all_years(con: sqlite3.Connection) -> pd.DataFrame:
    """Load deduplicated invoice_lines across all snapshots with year extracted."""
    try:
        df = pd.read_sql_query(
            """SELECT invoice_key, customer_code, invoice_date, product_code, product_name, line_amount
               FROM invoice_lines""",
            con,
        )
    except Exception:
        return pd.DataFrame(
            columns=["invoice_key", "customer_code", "invoice_date", "product_code", "product_name", "line_amount", "year", "ym"]
        )
    if df.empty:
        df["year"] = pd.Series(dtype=str)
        df["ym"] = pd.Series(dtype=str)
        return df
    df = df.drop_duplicates(subset=["invoice_key", "product_code"], keep="first").copy()
    df["customer_code"] = df["customer_code"].fillna("").astype(str).str.strip()
    df["product_code"] = df["product_code"].fillna("").astype(str).str.strip().str.upper()
    df["product_name"] = df["product_name"].fillna("").astype(str).str.strip()
    df["invoice_date"] = df["invoice_date"].fillna("").astype(str).str.strip()
    df["line_amount"] = pd.to_numeric(df["line_amount"], errors="coerce").fillna(0.0)
    df["year"] = df["invoice_date"].str[:4]
    df["ym"] = df["invoice_date"].str[:7]
    return df


def _load_cash_bills_2026(
    con: sqlite3.Connection,
    archive_dir: Path | None,
    *,
    year: str = YEARBOOK_YEAR,
) -> tuple[dict[str, float], pd.DataFrame]:
    """Extract customer cash bill amounts (mdis.csv TYPE='S' with CASH > 0) for the target year."""
    empty_df = pd.DataFrame(columns=["customer_code", "invoice_date", "ym", "voucher", "cash_amount"])
    if archive_dir is None or not Path(archive_dir).exists():
        return {}, empty_df
    import hashlib
    import zipfile
    from core.database import load_snapshots
    from core.inventory_intelligence import norm, num, parse_dates

    snaps = load_snapshots(con)
    if snaps.empty or "sha256" not in snaps.columns:
        return {}, empty_df
    needed_shas = set(snaps["sha256"].dropna().astype(str).tolist())
    if not needed_shas:
        return {}, empty_df

    frames: list[pd.DataFrame] = []
    seen_shas: set[str] = set()
    for zpath in sorted(Path(archive_dir).glob("*.zip")):
        try:
            raw = zpath.read_bytes()
            h = hashlib.sha256(raw).hexdigest()
            if h not in needed_shas or h in seen_shas:
                continue
            seen_shas.add(h)
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                matches = [n for n in zf.namelist() if n.lower().endswith("/mdis.csv") or n.lower() == "mdis.csv"]
                if not matches:
                    continue
                mraw = zf.read(matches[0])
                mdis = None
                for enc in ("utf-8-sig", "cp1252", "latin1"):
                    try:
                        mdis = pd.read_csv(
                            io.BytesIO(mraw),
                            dtype=str,
                            encoding=enc,
                            usecols=lambda c: str(c).strip().upper() in {"TYPE", "CODEP", "VOUCHER", "DATE", "CASH"},
                        )
                        break
                    except Exception:
                        continue
                if mdis is None or mdis.empty or "TYPE" not in mdis.columns or "CASH" not in mdis.columns:
                    continue
                s = mdis[norm(mdis["TYPE"]) == "S"].copy()
                if s.empty:
                    continue
                s["CASH_N"] = num(s["CASH"])
                s = s[s["CASH_N"] > 0].copy()
                if s.empty:
                    continue
                s["DATE_N"] = parse_dates(s["DATE"]).dt.strftime("%Y-%m-%d").fillna("") if "DATE" in s.columns else ""
                s = s[s["DATE_N"].str.startswith(year)].copy()
                if s.empty:
                    continue
                s["CODEP_N"] = norm(s["CODEP"]) if "CODEP" in s.columns else ""
                s["VOUCHER_N"] = norm(s["VOUCHER"]) if "VOUCHER" in s.columns else ""
                s = s[s["CODEP_N"] != ""].copy()
                if not s.empty:
                    frames.append(s[["CODEP_N", "DATE_N", "VOUCHER_N", "CASH_N"]])
        except Exception:
            continue

    if not frames:
        return {}, empty_df
    all_cash = pd.concat(frames, ignore_index=True).drop_duplicates(
        subset=["CODEP_N", "DATE_N", "VOUCHER_N", "CASH_N"], keep="first"
    )
    all_cash = all_cash.rename(
        columns={"CODEP_N": "customer_code", "DATE_N": "invoice_date", "VOUCHER_N": "voucher", "CASH_N": "cash_amount"}
    )
    all_cash["ym"] = all_cash["invoice_date"].astype(str).str[:7]
    grouped = all_cash.groupby("customer_code")["cash_amount"].sum()
    by_cust = {str(k).strip().upper(): round(float(v), 2) for k, v in grouped.items()}
    return by_cust, all_cash[["customer_code", "invoice_date", "ym", "voucher", "cash_amount"]].reset_index(drop=True)


def compute_aaradhya_2026_milestones(
    con: sqlite3.Connection,
    cust_df: pd.DataFrame,
    *,
    archive_dir: Path | None = None,
    year: str = YEARBOOK_YEAR,
) -> dict[str, Any]:
    """Compute Aaradhya Pharmaceuticals' 2026 organization-wide achievements & milestones."""
    from core.sales_calculations import load_product_company_map

    inv_all = _load_dedup_sales_all_years(con)
    lines_all = _load_dedup_lines_all_years(con)
    comp_map = load_product_company_map(con, archive_dir=archive_dir)

    inv_2026 = inv_all[inv_all["year"] == year].copy()
    inv_pre = inv_all[(inv_all["year"] != "") & (inv_all["year"] < year)].copy()

    lines_2026 = lines_all[lines_all["year"] == year].copy()
    lines_pre = lines_all[(lines_all["year"] != "") & (lines_all["year"] < year)].copy()

    # Map customer -> (customer_name, area)
    c_name_map: dict[str, str] = {}
    c_area_map: dict[str, str] = {}
    if cust_df is not None and not cust_df.empty:
        for _, r in cust_df.iterrows():
            cc = str(r.get("code") or r.get("customer_code") or "").strip()
            if not cc:
                continue
            c_name_map[cc] = str(r.get("customer_name") or cc).strip()
            area = str(r.get("area") or r.get("city") or "").strip()
            if area:
                c_area_map[cc] = area

    # 1. Companies Added in 2026
    def _attach_company(df: pd.DataFrame) -> pd.Series:
        if df.empty:
            return pd.Series(dtype=str)
        return df["product_code"].map(lambda pc: comp_map.get(str(pc).upper(), ("", "Unassigned"))[1])

    if not lines_2026.empty:
        lines_2026["company_name"] = _attach_company(lines_2026)
    else:
        lines_2026["company_name"] = pd.Series(dtype=str)

    if not lines_pre.empty:
        lines_pre["company_name"] = _attach_company(lines_pre)
    else:
        lines_pre["company_name"] = pd.Series(dtype=str)

    comps_2026 = {c for c in lines_2026["company_name"].dropna().astype(str).tolist() if c and c != "Unassigned"}
    comps_pre = {c for c in lines_pre["company_name"].dropna().astype(str).tolist() if c and c != "Unassigned"}
    new_companies = sorted(comps_2026 - comps_pre) if comps_pre else sorted(comps_2026)

    new_comp_rows: list[dict[str, Any]] = []
    if new_companies and not lines_2026.empty:
        sub_nc = lines_2026[lines_2026["company_name"].isin(new_companies)]
        for comp_name, grp in sub_nc.groupby("company_name"):
            new_comp_rows.append(
                {
                    "Company Added": comp_name,
                    "First 2026 Activity": str(grp["invoice_date"].min()),
                    "Products Active": int(grp["product_code"].nunique()),
                    "Customers Reached": int(grp["customer_code"].nunique()),
                }
            )
    companies_added_df = (
        pd.DataFrame(new_comp_rows).sort_values(["Customers Reached", "Company Added"], ascending=[False, True])
        if new_comp_rows
        else pd.DataFrame(columns=["Company Added", "First 2026 Activity", "Products Active", "Customers Reached"])
    )

    # 2. New Areas Explored in 2026
    areas_2026 = {c_area_map[cc] for cc in inv_2026["customer_code"].unique() if cc in c_area_map}
    areas_pre = {c_area_map[cc] for cc in inv_pre["customer_code"].unique() if cc in c_area_map}
    new_areas = sorted(areas_2026 - areas_pre) if areas_pre else sorted(areas_2026)

    new_area_rows: list[dict[str, Any]] = []
    if new_areas and not inv_2026.empty:
        inv_2026_area = inv_2026.copy()
        inv_2026_area["area"] = inv_2026_area["customer_code"].map(c_area_map).fillna("")
        sub_na = inv_2026_area[inv_2026_area["area"].isin(new_areas)]
        for area_name, grp in sub_na.groupby("area"):
            new_area_rows.append(
                {
                    "New Area Explored": area_name,
                    "First 2026 Visit / Order": str(grp["invoice_date"].min()),
                    "Partners / Customers": int(grp["customer_code"].nunique()),
                    "Orders in 2026": int(grp["invoice_key"].nunique()),
                }
            )
    new_areas_df = (
        pd.DataFrame(new_area_rows).sort_values(["Partners / Customers", "New Area Explored"], ascending=[False, True])
        if new_area_rows
        else pd.DataFrame(columns=["New Area Explored", "First 2026 Visit / Order", "Partners / Customers", "Orders in 2026"])
    )

    # 3. New Associations in 2026 (new customers onboarded + new MR/supplier associations)
    custs_2026 = set(inv_2026["customer_code"].unique()) - {""}
    custs_pre = set(inv_pre["customer_code"].unique()) - {""}
    new_custs = sorted(custs_2026 - custs_pre) if custs_pre else sorted(custs_2026)

    assoc_rows: list[dict[str, Any]] = []
    if new_custs and not inv_2026.empty:
        sub_ncust = inv_2026[inv_2026["customer_code"].isin(new_custs)]
        for cc, grp in sub_ncust.groupby("customer_code"):
            assoc_rows.append(
                {
                    "Association Type": "Customer Partner",
                    "Partner / Entity Name": c_name_map.get(cc, cc),
                    "Area / Scope": c_area_map.get(cc, "—"),
                    "Since (2026)": str(grp["invoice_date"].min()),
                }
            )
    # Include MR-Company-Supplier associations created/active in 2026
    try:
        mr_rows = con.execute(
            """SELECT u.display_name, m.company_name, COALESCE(m.supplier_name, ''), COALESCE(m.assigned_at, '')
               FROM mr_company_assignments m
               JOIN users u ON u.user_id = m.user_id"""
        ).fetchall()
        for dname, comp_n, sup_n, assigned_at in mr_rows:
            if not assigned_at or str(assigned_at).startswith(year):
                assoc_rows.append(
                    {
                        "Association Type": "MR / Principal Tie-up",
                        "Partner / Entity Name": f"{comp_n}" + (f" ({sup_n})" if sup_n else ""),
                        "Area / Scope": f"MR: {dname}",
                        "Since (2026)": str(assigned_at)[:10] or f"{year}",
                    }
                )
    except Exception:
        pass

    new_associations_df = (
        pd.DataFrame(assoc_rows).sort_values(["Association Type", "Since (2026)"], ascending=[True, True]).head(100)
        if assoc_rows
        else pd.DataFrame(columns=["Association Type", "Partner / Entity Name", "Area / Scope", "Since (2026)"])
    )

    # 4. Internal Organization-wide 2026 Totals (for Managers, Associates, MRs — NEVER exposed in Customer Yearbook)
    total_sales_2026 = float(inv_2026["final_amount"].sum()) if not inv_2026.empty else 0.0
    total_orders_2026 = int(inv_2026["invoice_key"].nunique()) if not inv_2026.empty else 0
    active_custs_2026 = int(inv_2026["customer_code"].nunique()) if not inv_2026.empty else 0
    active_prods_2026 = int(lines_2026["product_code"].nunique()) if not lines_2026.empty else 0

    monthly_2026 = (
        inv_2026.groupby("ym", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), Customers=("customer_code", "nunique"), Revenue=("final_amount", "sum"))
        .sort_values("ym")
        if not inv_2026.empty
        else pd.DataFrame(columns=["ym", "Orders", "Customers", "Revenue"])
    )
    if not monthly_2026.empty:
        monthly_2026["Revenue (INR)"] = monthly_2026["Revenue"].round(2)
        monthly_2026 = monthly_2026.rename(columns={"ym": "Month"})[["Month", "Orders", "Customers", "Revenue (INR)"]]

    top_companies_2026 = (
        lines_2026[lines_2026["company_name"] != "Unassigned"]
        .groupby("company_name", as_index=False)
        .agg(Products=("product_code", "nunique"), Customers=("customer_code", "nunique"), Revenue=("line_amount", "sum"))
        .sort_values("Revenue", ascending=False)
        .head(15)
        if not lines_2026.empty
        else pd.DataFrame(columns=["company_name", "Products", "Customers", "Revenue"])
    )
    if not top_companies_2026.empty:
        top_companies_2026["Revenue (INR)"] = top_companies_2026["Revenue"].round(2)
        top_companies_2026 = top_companies_2026.rename(columns={"company_name": "Company"})[
            ["Company", "Products", "Customers", "Revenue (INR)"]
        ]

    # All distinct companies available at Aaradhya Pharmaceuticals (side-by-side 4-col grid)
    all_comp_set = {
        str(v[1]).strip()
        for v in comp_map.values()
        if v and str(v[1]).strip() and str(v[1]).strip() != "Unassigned"
    } | comps_2026
    all_companies_list = sorted(all_comp_set)
    n_cols = 4
    n_rows = (len(all_companies_list) + n_cols - 1) // n_cols if all_companies_list else 0
    grid_data: dict[str, list[str]] = {f"Company ({c + 1})": [] for c in range(n_cols)}
    for r_i in range(n_rows):
        for c_i in range(n_cols):
            idx_c = r_i + c_i * n_rows
            grid_data[f"Company ({c_i + 1})"].append(all_companies_list[idx_c] if idx_c < len(all_companies_list) else "")
    all_companies_grid_df = pd.DataFrame(grid_data)

    # Top 10 Items Most Sold by Aaradhya Pharmaceuticals (actual units sold across all parties in 2026)
    most_sold_df = pd.DataFrame(columns=["Rank", "Product Name", "Company", "Parties Served", "Count Sold"])
    try:
        mov_sale = pd.read_sql_query(
            """SELECT product_code, movement_date, source_voucher, customer_code, quantity_out
               FROM inventory_movements
               WHERE movement_type = 'Sale' AND substr(movement_date, 1, 4) = ?""",
            con,
            params=(year,),
        )
    except Exception:
        mov_sale = pd.DataFrame()

    if not mov_sale.empty:
        mov_sale = mov_sale.drop_duplicates(
            subset=["product_code", "movement_date", "source_voucher", "customer_code", "quantity_out"],
            keep="first",
        ).copy()
        mov_sale["product_code"] = mov_sale["product_code"].fillna("").astype(str).str.strip().str.upper()
        mov_sale["quantity_out"] = pd.to_numeric(mov_sale["quantity_out"], errors="coerce").fillna(0.0)
        mov_sale = mov_sale[mov_sale["quantity_out"] > 0].copy()

    if not mov_sale.empty:
        # Resolve human-readable product_name from inventory_products or lines_2026
        pname_map: dict[str, str] = {}
        try:
            for pc, pn in con.execute("SELECT product_code, product_name FROM inventory_products").fetchall():
                if str(pc or "").strip() and str(pn or "").strip():
                    pname_map[str(pc).strip().upper()] = str(pn).strip()
        except Exception:
            pass
        if not lines_2026.empty:
            for pc, pn in zip(lines_2026["product_code"], lines_2026["product_name"]):
                if pc and pn and pc not in pname_map:
                    pname_map[pc] = pn

        mov_sale["Product Name"] = mov_sale["product_code"].map(pname_map).fillna(mov_sale["product_code"])
        mov_sale["Company"] = mov_sale["product_code"].map(lambda pc: comp_map.get(str(pc).upper(), ("", "Unassigned"))[1])
        most_sold_df = (
            mov_sale.groupby(["Product Name", "Company"], as_index=False)
            .agg(
                **{
                    "Parties Served": ("customer_code", "nunique"),
                    "Count Sold": ("quantity_out", "sum"),
                }
            )
            .sort_values(["Count Sold", "Parties Served", "Product Name"], ascending=[False, False, True])
            .head(10)
            .reset_index(drop=True)
        )
        most_sold_df["Count Sold"] = most_sold_df["Count Sold"].round(0).astype(int)
        most_sold_df.insert(0, "Rank", range(1, len(most_sold_df) + 1))
        most_sold_df = most_sold_df[["Rank", "Product Name", "Company", "Parties Served", "Count Sold"]]
    elif not lines_2026.empty:
        most_sold_df = (
            lines_2026.groupby(["product_code", "product_name", "company_name"], as_index=False)
            .agg(
                **{
                    "Parties Served": ("customer_code", "nunique"),
                    "Count Sold": ("invoice_key", "count"),
                }
            )
            .sort_values(["Count Sold", "Parties Served", "product_name"], ascending=[False, False, True])
            .head(10)
            .reset_index(drop=True)
        )
        most_sold_df.insert(0, "Rank", range(1, len(most_sold_df) + 1))
        most_sold_df = most_sold_df[["Rank", "product_name", "company_name", "Parties Served", "Count Sold"]].rename(
            columns={"product_name": "Product Name", "company_name": "Company"}
        )

    cash_by_cust, cash_df = _load_cash_bills_2026(con, archive_dir, year=year)
    return {
        "year": year,
        "inv_all": inv_all,
        "lines_all": lines_all,
        "inv_2026": inv_2026,
        "lines_2026": lines_2026,
        "cash_bills_by_customer_2026": cash_by_cust,
        "cash_bills_df_2026": cash_df,
        "c_name_map": c_name_map,
        "c_area_map": c_area_map,
        "companies_added_df": companies_added_df,
        "new_areas_df": new_areas_df,
        "new_associations_df": new_associations_df,
        "all_companies_list": all_companies_list,
        "all_companies_grid_df": all_companies_grid_df,
        "most_sold_df": most_sold_df,
        "monthly_2026": monthly_2026,
        "top_companies_2026": top_companies_2026,
        "org_kpis": {
            "total_sales": round(total_sales_2026, 2),
            "total_orders": total_orders_2026,
            "active_customers": active_custs_2026,
            "active_products": active_prods_2026,
            "total_companies_count": len(all_companies_list),
            "companies_added_count": len(companies_added_df),
            "new_areas_count": len(new_areas_df),
            "new_associations_count": len(new_associations_df),
        },
    }


def build_company_yearbook_2026(milestones: dict[str, Any]) -> dict[str, Any]:
    """Whole-organization Yearbook 2026 for Aaradhya Pharmaceuticals."""
    k = milestones["org_kpis"]
    return {
        "header_title": "AARADHYA PHARMACEUTICALS - YEARBOOK 2026",
        "title": "Aaradhya Pharmaceuticals — 2026 Annual Yearbook & Milestones",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Organization": "Aaradhya Pharmaceuticals",
            "Yearbook Period": "January 2026 – December 2026",
            "2026 Total Revenue": format_inr(k["total_sales"]),
            "2026 Orders & Active Customers": f"{k['total_orders']:,} orders | {k['active_customers']:,} customers",
            "Active Products (SKUs)": f"{k['active_products']:,}",
            "Companies Added (2026)": str(k["companies_added_count"]),
            "New Areas Explored (2026)": str(k["new_areas_count"]),
            "New Associations (2026)": str(k["new_associations_count"]),
        },
        "tables": {
            "2026 Monthly Performance": milestones["monthly_2026"],
            "Companies Added in 2026": milestones["companies_added_df"],
            "New Areas Explored in 2026": milestones["new_areas_df"],
            "New Associations in 2026": milestones["new_associations_df"],
            "Top Performing Companies (2026)": milestones["top_companies_2026"],
        },
    }


def _compute_customer_payment_receipt_2026(
    con: sqlite3.Connection | None,
    customer_code: str,
    year: str = YEARBOOK_YEAR,
) -> float:
    """Compute total payment receipts for a customer in the target year (or latest ledger credits)."""
    if con is None or not customer_code:
        return 0.0
    cc = customer_code.strip().upper()
    total_paid = 0.0

    # 1. Field receipts recorded in 2026
    try:
        r_row = con.execute(
            """SELECT COALESCE(SUM(amount), 0.0)
               FROM field_receipts
               WHERE UPPER(TRIM(customer_code)) = ? AND substr(collected_date, 1, 4) = ?""",
            (cc, year),
        ).fetchone()
        if r_row:
            total_paid += float(r_row[0] or 0.0)
    except Exception:
        pass

    # 2. Financial reconciliation adjustments (receipts / credits) in 2026 from latest run
    adj_paid = 0.0
    try:
        run_row = con.execute(
            "SELECT run_id FROM financial_reconciliation_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        if run_row:
            rid = int(run_row[0])
            a_row = con.execute(
                """SELECT COALESCE(SUM(ABS(signed_amount)), 0.0)
                   FROM financial_adjustments
                   WHERE run_id = ? AND UPPER(TRIM(account_code)) = ?
                     AND substr(COALESCE(tx_date, ''), 1, 4) = ?
                     AND (signed_amount < 0 OR UPPER(COALESCE(classification, '')) LIKE '%RECEIPT%')""",
                (rid, cc, year),
            ).fetchone()
            if a_row:
                adj_paid = float(a_row[0] or 0.0)
            if adj_paid <= 0 and total_paid <= 0:
                m_row = con.execute(
                    """SELECT COALESCE(ledger_credits, 0.0)
                       FROM financial_customer_metrics
                       WHERE run_id = ? AND UPPER(TRIM(account_code)) = ?""",
                    (rid, cc),
                ).fetchone()
                if m_row:
                    adj_paid = float(m_row[0] or 0.0)
    except Exception:
        pass

    return round(max(total_paid, adj_paid) if (total_paid > 0 and adj_paid > 0) else (total_paid + adj_paid), 2)


def build_customer_yearbook_2026(
    milestones: dict[str, Any],
    *,
    customer_row: pd.Series | dict[str, Any],
    con: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Build Customer-specific Yearbook 2026.

    STRICT SCOPE: Information regarding Aaradhya Pharmaceuticals as a whole is
    limited ONLY to Companies Added, New Areas Explored, and New Associations.
    """
    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()
    carea = str(r.get("area") or r.get("city") or "—").strip()

    inv_all = milestones.get("inv_all", milestones["inv_2026"])
    inv_2026 = milestones["inv_2026"]
    lines_2026 = milestones["lines_2026"]

    c_inv_all = inv_all[inv_all["customer_code"] == ccode].copy() if not inv_all.empty else inv_all
    c_inv = inv_2026[inv_2026["customer_code"] == ccode].copy()
    c_lines = lines_2026[lines_2026["customer_code"] == ccode].copy()

    # Association start date
    first_dt = ""
    if not c_inv_all.empty:
        valid_dts = [d for d in c_inv_all["invoice_date"].astype(str).tolist() if d.strip()]
        if valid_dts:
            first_dt = min(valid_dts)
    if not first_dt:
        first_dt = str(r.get("first_purchase") or "—")[:10]

    cash_df_all = milestones.get("cash_bills_df_2026", pd.DataFrame())
    c_cash = (
        cash_df_all[cash_df_all["customer_code"].astype(str).str.upper() == ccode.upper()].copy()
        if cash_df_all is not None and not cash_df_all.empty
        else pd.DataFrame(columns=["customer_code", "invoice_date", "ym", "voucher", "cash_amount"])
    )

    # 2026 & All-Time Purchase Totals (including Cash Bills)
    cash_bills_2026 = float((milestones.get("cash_bills_by_customer_2026") or {}).get(ccode.upper(), 0.0))
    c_cash_orders = int(c_cash["voucher"].nunique()) if not c_cash.empty else 0
    c_spend = (float(c_inv["final_amount"].sum()) if not c_inv.empty else 0.0) + cash_bills_2026
    c_orders = (int(c_inv["invoice_key"].nunique()) if not c_inv.empty else 0) + c_cash_orders
    all_spend = (float(c_inv_all["final_amount"].sum()) if not c_inv_all.empty else 0.0) + cash_bills_2026
    all_orders = (int(c_inv_all["invoice_key"].nunique()) if not c_inv_all.empty else 0) + c_cash_orders

    # Payment Receipts (financial receipts/field receipts + cash bills mdis.CASH)
    receipts_paid_2026 = _compute_customer_payment_receipt_2026(con, ccode, year=milestones["year"])
    total_paid_2026 = round(receipts_paid_2026 + cash_bills_2026, 2)
    paid_display = (
        f"{format_inr(total_paid_2026)} (incl. {format_inr(cash_bills_2026)} Cash Bills)"
        if cash_bills_2026 > 0
        else format_inr(total_paid_2026)
    )

    c_prods = int(c_lines["product_code"].nunique()) if not c_lines.empty else 0
    c_comps = int(c_lines[c_lines["company_name"] != "Unassigned"]["company_name"].nunique()) if not c_lines.empty else 0

    m_credit = (
        c_inv.groupby("ym", as_index=False)
        .agg(credit_orders=("invoice_key", "nunique"), credit_val=("final_amount", "sum"))
        if not c_inv.empty
        else pd.DataFrame(columns=["ym", "credit_orders", "credit_val"])
    )
    m_cash = (
        c_cash.groupby("ym", as_index=False)
        .agg(cash_orders=("voucher", "nunique"), cash_val=("cash_amount", "sum"))
        if not c_cash.empty
        else pd.DataFrame(columns=["ym", "cash_orders", "cash_val"])
    )
    if not m_credit.empty or not m_cash.empty:
        c_monthly = m_credit.merge(m_cash, on="ym", how="outer").fillna(0)
        c_monthly["Orders"] = (c_monthly["credit_orders"] + c_monthly["cash_orders"]).astype(int)
        c_monthly["Cash Bills (INR)"] = pd.to_numeric(c_monthly["cash_val"], errors="coerce").fillna(0.0).round(2)
        c_monthly["Order Value (INR)"] = (
            pd.to_numeric(c_monthly["credit_val"], errors="coerce").fillna(0.0)
            + pd.to_numeric(c_monthly["cash_val"], errors="coerce").fillna(0.0)
        ).round(2)
        c_monthly = c_monthly.sort_values("ym").rename(columns={"ym": "Month"})[
            ["Month", "Orders", "Order Value (INR)", "Cash Bills (INR)"]
        ]
        c_months = int(len(c_monthly))
    else:
        c_monthly = pd.DataFrame(columns=["Month", "Orders", "Order Value (INR)", "Cash Bills (INR)"])
        c_months = 0

    # Top 10 Products Ordered in 2026
    c_prod_stats = (
        c_lines.groupby(["product_code", "product_name", "company_name"], as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Amount (INR)": ("line_amount", "sum")})
        if not c_lines.empty
        else pd.DataFrame(columns=["product_code", "product_name", "company_name", "Orders", "Amount (INR)"])
    )
    c_top_prods = (
        c_prod_stats.sort_values(["Amount (INR)", "Orders"], ascending=[False, False])
        .head(10)
        .rename(columns={"product_code": "Product Code", "product_name": "Product Name", "company_name": "Company"})
        if not c_prod_stats.empty
        else pd.DataFrame(columns=["Product Code", "Product Name", "Company", "Orders", "Amount (INR)"])
    )
    if not c_top_prods.empty:
        c_top_prods["Amount (INR)"] = c_top_prods["Amount (INR)"].round(2)

    # Product present in almost every order (highest order frequency)
    staple_str = "—"
    if not c_prod_stats.empty and c_orders > 0:
        by_freq = c_prod_stats.sort_values(["Orders", "Amount (INR)"], ascending=[False, False]).iloc[0]
        freq_cnt = int(by_freq["Orders"])
        freq_pct = min(100.0, (freq_cnt / c_orders) * 100.0)
        staple_str = f"{by_freq['product_name']} ({freq_cnt}/{c_orders} orders · {freq_pct:.0f}%)"

    # Gifts received (items with name containing 'gift' or rate/amount 0)
    gift_rows: list[dict[str, Any]] = []
    if not c_lines.empty:
        is_gift = (
            c_lines["product_name"].fillna("").astype(str).str.contains("gift", case=False, regex=False)
            | (pd.to_numeric(c_lines["line_amount"], errors="coerce").fillna(0.0) <= 0.0)
        )
        g_lines = c_lines[is_gift]
        if not g_lines.empty:
            for pname, grp in g_lines.groupby("product_name"):
                gift_rows.append(
                    {
                        "Gift / Free Item Name": str(pname or "Gift Item"),
                        "Times Received": int(grp["invoice_key"].nunique()),
                        "Billed Value (INR)": round(float(grp["line_amount"].sum()), 2),
                    }
                )
    if con is not None:
        try:
            rd_rows = con.execute(
                """SELECT gift_name, status, COALESCE(delivered_at, created_at)
                   FROM reward_deliveries
                   WHERE UPPER(TRIM(customer_code)) = ?
                     AND substr(COALESCE(delivered_at, created_at, ''), 1, 4) = ?""",
                (ccode.upper(), milestones["year"]),
            ).fetchall()
            for gname, gstat, gdt in rd_rows:
                if str(gname or "").strip():
                    gift_rows.append(
                        {
                            "Gift / Free Item Name": f"{str(gname).strip()} ({gstat})",
                            "Times Received": 1,
                            "Billed Value (INR)": 0.0,
                        }
                    )
        except Exception:
            pass

    gifts_df = (
        pd.DataFrame(gift_rows).sort_values(["Times Received", "Gift / Free Item Name"], ascending=[False, True])
        if gift_rows
        else pd.DataFrame(columns=["Gift / Free Item Name", "Times Received", "Billed Value (INR)"])
    )
    gift_count = int(gifts_df["Times Received"].sum()) if not gifts_df.empty else 0
    gift_names = gifts_df["Gift / Free Item Name"].tolist()[:5] if not gifts_df.empty else []
    gifts_summary = f"{gift_count} ({', '.join(gift_names)})" if gift_count > 0 else "0"

    total_comps_avail = len(milestones.get("all_companies_list") or [])
    comp_grid_df = milestones.get("all_companies_grid_df", pd.DataFrame())
    most_sold_df = milestones.get(
        "most_sold_df",
        pd.DataFrame(columns=["Rank", "Product Name", "Company", "Parties Served", "Count Sold"]),
    )

    tables_out: dict[str, pd.DataFrame] = {
        "Your 2026 Monthly Ordering Journey": c_monthly,
    }
    if not gifts_df.empty:
        tables_out["Gifts & Zero-Rate Items Received (2026)"] = gifts_df
    tables_out["Items Most Sold by Aaradhya Pharmaceuticals (All Parties)"] = most_sold_df
    tables_out[f"Total Companies Available at Aaradhya Pharmaceuticals ({total_comps_avail})"] = comp_grid_df

    return {
        "header_title": "AARADHYA PHARMACEUTICALS - CUSTOMER YEARBOOK 2026",
        "title": f"2026 Partner Yearbook — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Customer Name & Area": f"{cname} ({ccode}) · {carea}",
            "Association with Aaradhya Pharmaceuticals From": first_dt,
            "2026 Orders & Amount": f"{c_orders:,} orders | {format_inr(c_spend)}",
            "Total Purchased from Aaradhya Pharmaceuticals": f"{all_orders:,} orders | {format_inr(all_spend)}",
            "Product in Almost Every Order": staple_str,
            "Gifts Received (Count & Names)": gifts_summary,
            "2026 Active Months & Reach": f"{c_months}/12 months | {c_prods:,} products across {c_comps:,} companies",
            "Total Companies Available at Aaradhya": str(total_comps_avail),
        },
        "tables": tables_out,
    }


def build_associate_or_manager_yearbook_2026(
    con: sqlite3.Connection,
    milestones: dict[str, Any],
    *,
    user_row: dict[str, Any],
) -> dict[str, Any]:
    """Build Yearbook 2026 for a Manager or Sales Associate (Sales Representative)."""
    uname = str(user_row.get("username") or "").strip()
    dname = str(user_row.get("display_name") or uname).strip()
    role = str(user_row.get("role") or "Sales Representative").strip()
    is_manager = role in ("Super Admin", "Administrator", "Management", "Sales Manager")

    inv_2026 = milestones["inv_2026"]
    c_name_map = milestones["c_name_map"]
    c_area_map = milestones["c_area_map"]
    k = milestones["org_kpis"]

    assigns = load_customer_assignments(con)
    my_codes: set[str] = set()
    if not assigns.empty and "assigned_rep" in assigns.columns:
        match_names = {uname.lower(), dname.lower()}
        mask = assigns["assigned_rep"].fillna("").astype(str).str.strip().str.lower().isin(match_names)
        my_codes = set(assigns.loc[mask, "customer_code"].astype(str).str.strip().tolist())

    # Visits in 2026
    visits = load_field_visits(con)
    if not visits.empty and "visit_date" in visits.columns:
        visits_2026 = visits[visits["visit_date"].fillna("").astype(str).str.startswith(milestones["year"])].copy()
        rep_col = "representative" if "representative" in visits_2026.columns else ("rep_name" if "rep_name" in visits_2026.columns else None)
        if not is_manager and rep_col is not None:
            visits_2026 = visits_2026[
                visits_2026[rep_col].fillna("").astype(str).str.strip().str.lower().isin({uname.lower(), dname.lower()})
            ]
    else:
        visits_2026 = pd.DataFrame()

    total_visits = len(visits_2026)
    val_col = "collection_amount" if (not visits_2026.empty and "collection_amount" in visits_2026.columns) else ("order_value" if (not visits_2026.empty and "order_value" in visits_2026.columns) else None)
    total_collections = (
        float(pd.to_numeric(visits_2026[val_col], errors="coerce").fillna(0.0).sum())
        if val_col is not None
        else 0.0
    )

    if is_manager:
        scope_inv = inv_2026
        scope_label = "Organization & Team Portfolio"
    else:
        scope_inv = inv_2026[inv_2026["customer_code"].isin(my_codes)] if my_codes else inv_2026.iloc[0:0]
        scope_label = f"Assigned Territory ({len(my_codes)} customers)"

    my_sales = float(scope_inv["final_amount"].sum()) if not scope_inv.empty else 0.0
    my_orders = int(scope_inv["invoice_key"].nunique()) if not scope_inv.empty else 0
    my_active_custs = int(scope_inv["customer_code"].nunique()) if not scope_inv.empty else 0

    top_custs = (
        scope_inv.groupby("customer_code", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Sales (INR)": ("final_amount", "sum")})
        .sort_values("Sales (INR)", ascending=False)
        .head(15)
        if not scope_inv.empty
        else pd.DataFrame(columns=["customer_code", "Orders", "Sales (INR)"])
    )
    if not top_custs.empty:
        top_custs["Customer Name"] = top_custs["customer_code"].map(c_name_map).fillna(top_custs["customer_code"])
        top_custs["Area"] = top_custs["customer_code"].map(c_area_map).fillna("—")
        top_custs["Sales (INR)"] = top_custs["Sales (INR)"].round(2)
        top_custs = top_custs[["customer_code", "Customer Name", "Area", "Orders", "Sales (INR)"]].rename(
            columns={"customer_code": "Code"}
        )

    monthly_my = (
        scope_inv.groupby("ym", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Sales (INR)": ("final_amount", "sum")})
        .sort_values("ym")
        .rename(columns={"ym": "Month"})
        if not scope_inv.empty
        else pd.DataFrame(columns=["Month", "Orders", "Sales (INR)"])
    )
    if not monthly_my.empty:
        monthly_my["Sales (INR)"] = monthly_my["Sales (INR)"].round(2)

    role_title = "Manager Yearbook 2026" if is_manager else "Sales Associate Yearbook 2026"
    return {
        "header_title": f"AARADHYA PHARMACEUTICALS - {role_title.upper()}",
        "title": f"{role_title} — {dname} ({role})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Name & Role": f"{dname} ({role})",
            "Scope": scope_label,
            "2026 Sales Delivered": format_inr(my_sales),
            "2026 Orders & Customers": f"{my_orders:,} orders | {my_active_custs:,} active customers",
            "2026 Field Visits & Collections": f"{total_visits:,} visits | {format_inr(total_collections)} collected",
            "Aaradhya 2026 Total Revenue": format_inr(k["total_sales"]),
            "Aaradhya 2026 Milestones": f"{k['companies_added_count']} companies added | {k['new_areas_count']} new areas | {k['new_associations_count']} new associations",
        },
        "tables": {
            "Your 2026 Monthly Achievements": monthly_my,
            "Top Customers in Your Portfolio (2026)": top_custs,
            "Aaradhya 2026 — Monthly Organization Performance": milestones["monthly_2026"],
            "Aaradhya 2026 — Companies Added": milestones["companies_added_df"],
            "Aaradhya 2026 — New Areas Explored": milestones["new_areas_df"],
            "Aaradhya 2026 — New Associations": milestones["new_associations_df"],
        },
    }


def build_mr_yearbook_2026(
    con: sqlite3.Connection,
    milestones: dict[str, Any],
    *,
    user_row: dict[str, Any],
) -> dict[str, Any]:
    """Build Yearbook 2026 for a Medical Representative (MR) scoped to their assigned companies."""
    from core.auth import get_mr_assignments

    uid = int(user_row.get("user_id") or user_row.get("id") or 0)
    dname = str(user_row.get("display_name") or user_row.get("username") or "").strip()
    mr_assigns = get_mr_assignments(con, uid) if uid else []
    assigned_comps = sorted({str(a["company_name"]).strip() for a in mr_assigns if str(a.get("company_name") or "").strip()})

    lines_2026 = milestones["lines_2026"]
    c_name_map = milestones["c_name_map"]
    k = milestones["org_kpis"]

    if assigned_comps:
        comp_low = {c.lower() for c in assigned_comps}
        mr_lines = lines_2026[lines_2026["company_name"].fillna("").astype(str).str.strip().str.lower().isin(comp_low)].copy()
    else:
        mr_lines = lines_2026.iloc[0:0].copy()

    mr_sales = float(mr_lines["line_amount"].sum()) if not mr_lines.empty else 0.0
    mr_orders = int(mr_lines["invoice_key"].nunique()) if not mr_lines.empty else 0
    mr_custs = int(mr_lines["customer_code"].nunique()) if not mr_lines.empty else 0
    mr_skus = int(mr_lines["product_code"].nunique()) if not mr_lines.empty else 0

    mr_monthly = (
        mr_lines.groupby("ym", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), Customers=("customer_code", "nunique"), **{"Sale Value (INR)": ("line_amount", "sum")})
        .sort_values("ym")
        .rename(columns={"ym": "Month"})
        if not mr_lines.empty
        else pd.DataFrame(columns=["Month", "Orders", "Customers", "Sale Value (INR)"])
    )
    if not mr_monthly.empty:
        mr_monthly["Sale Value (INR)"] = mr_monthly["Sale Value (INR)"].round(2)

    mr_top_prods = (
        mr_lines.groupby(["product_code", "product_name", "company_name"], as_index=False)
        .agg(Orders=("invoice_key", "nunique"), Customers=("customer_code", "nunique"), **{"Sale Value (INR)": ("line_amount", "sum")})
        .sort_values("Sale Value (INR)", ascending=False)
        .head(15)
        .rename(columns={"product_code": "Code", "product_name": "Product Name", "company_name": "Company"})
        if not mr_lines.empty
        else pd.DataFrame(columns=["Code", "Product Name", "Company", "Orders", "Customers", "Sale Value (INR)"])
    )
    if not mr_top_prods.empty:
        mr_top_prods["Sale Value (INR)"] = mr_top_prods["Sale Value (INR)"].round(2)

    mr_top_custs = (
        mr_lines.groupby("customer_code", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Sale Value (INR)": ("line_amount", "sum")})
        .sort_values("Sale Value (INR)", ascending=False)
        .head(15)
        if not mr_lines.empty
        else pd.DataFrame(columns=["customer_code", "Orders", "Sale Value (INR)"])
    )
    if not mr_top_custs.empty:
        mr_top_custs["Customer Name"] = mr_top_custs["customer_code"].map(c_name_map).fillna(mr_top_custs["customer_code"])
        mr_top_custs["Sale Value (INR)"] = mr_top_custs["Sale Value (INR)"].round(2)
        mr_top_custs = mr_top_custs[["customer_code", "Customer Name", "Orders", "Sale Value (INR)"]].rename(
            columns={"customer_code": "Code"}
        )

    return {
        "header_title": "AARADHYA PHARMACEUTICALS - MR YEARBOOK 2026",
        "title": f"Medical Representative Yearbook 2026 — {dname}",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Medical Representative": dname,
            "Assigned Companies": ", ".join(assigned_comps) if assigned_comps else "None assigned",
            "2026 Company Sale Value": format_inr(mr_sales),
            "2026 Reach": f"{mr_orders:,} orders | {mr_custs:,} customers | {mr_skus:,} SKUs",
            "Aaradhya 2026 Total Revenue": format_inr(k["total_sales"]),
            "Aaradhya 2026 Milestones": f"{k['companies_added_count']} companies added | {k['new_areas_count']} new areas | {k['new_associations_count']} new associations",
        },
        "tables": {
            "Your 2026 Monthly Company Performance": mr_monthly,
            "Top Products in Your Portfolio (2026)": mr_top_prods,
            "Top Buying Customers for Your Companies (2026)": mr_top_custs,
            "Aaradhya 2026 — Companies Added": milestones["companies_added_df"],
            "Aaradhya 2026 — New Areas Explored": milestones["new_areas_df"],
            "Aaradhya 2026 — New Associations": milestones["new_associations_df"],
        },
    }


def _make_vertical_bar_drawing(labels: list[str], values: list[float], title: str, bar_color_hex: str = "#1D4ED8"):
    """Build a crisp ReportLab vector VerticalBarChart drawing."""
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors

    d = Drawing(520, 175)
    d.add(String(10, 160, title, fontName="Helvetica-Bold", fontSize=10, fillColor=colors.HexColor("#1E3A8A")))
    chart = VerticalBarChart()
    chart.x = 48
    chart.y = 26
    chart.height = 122
    chart.width = 455
    chart.data = [values]
    chart.bars[0].fillColor = colors.HexColor(bar_color_hex)
    chart.bars[0].strokeColor = colors.HexColor(bar_color_hex)
    chart.valueAxis.valueMin = 0
    max_v = max(values) if values else 1.0
    chart.valueAxis.valueMax = max_v * 1.15 if max_v > 0 else 10.0
    chart.valueAxis.labels.fontSize = 7
    chart.categoryAxis.categoryNames = [str(l)[-5:] if len(str(l)) > 7 else str(l) for l in labels]
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.angle = 0
    chart.barSpacing = 2
    d.add(chart)
    return d


def _make_horizontal_bar_drawing(labels: list[str], values: list[float], title: str, bar_color_hex: str = "#0F766E"):
    """Build a crisp ReportLab vector HorizontalBarChart drawing."""
    from reportlab.graphics.charts.barcharts import HorizontalBarChart
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors

    d = Drawing(520, 195)
    d.add(String(10, 180, title, fontName="Helvetica-Bold", fontSize=10, fillColor=colors.HexColor("#1E3A8A")))
    chart = HorizontalBarChart()
    chart.x = 165
    chart.y = 18
    chart.height = 152
    chart.width = 335
    # Reverse so #1 appears at the top
    rev_vals = list(reversed(values))
    rev_lbls = [str(l)[:26] for l in reversed(labels)]
    chart.data = [rev_vals]
    chart.bars[0].fillColor = colors.HexColor(bar_color_hex)
    chart.bars[0].strokeColor = colors.HexColor(bar_color_hex)
    chart.valueAxis.valueMin = 0
    max_v = max(rev_vals) if rev_vals else 1.0
    chart.valueAxis.valueMax = max_v * 1.15 if max_v > 0 else 10.0
    chart.valueAxis.labels.fontSize = 7
    chart.categoryAxis.categoryNames = rev_lbls
    chart.categoryAxis.labels.fontSize = 7
    d.add(chart)
    return d


def filter_yearbook_bundle_sections(
    bundle: dict[str, Any],
    *,
    include_tables: list[str] | None = None,
    include_charts: bool = True,
) -> dict[str, Any]:
    """Return a shallow copy of a Yearbook bundle filtered to selected tables while preserving chart data."""
    all_tables = dict(bundle.get("tables") or {})
    if include_tables is None:
        filtered_tables = all_tables
    else:
        wanted = set(include_tables)
        filtered_tables = {k: v for k, v in all_tables.items() if k in wanted}
    out = dict(bundle)
    out["tables"] = filtered_tables
    if include_charts:
        out["_chart_tables"] = all_tables
    return out


def export_yearbook_2026_pdf(bundle: dict[str, Any]) -> bytes:
    """Render a pictorial, visual-first Yearbook 2026 PDF with KPI cards, vector charts, and compact tables."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=26, bottomMargin=26)
    styles = getSampleStyleSheet()

    banner_title = ParagraphStyle("YBBanner", parent=styles["Heading1"], fontSize=15, leading=18, textColor=colors.white, alignment=1)
    banner_sub = ParagraphStyle("YBSub", parent=styles["Normal"], fontSize=9.5, leading=12, textColor=colors.HexColor("#DBEAFE"), alignment=1)
    sec_hdr = ParagraphStyle("YBSec", parent=styles["Heading2"], fontSize=10.5, leading=13, textColor=colors.HexColor("#1E3A8A"), spaceBefore=8, spaceAfter=4)
    kpi_lbl = ParagraphStyle("YBKpiL", parent=styles["Normal"], fontSize=7, leading=9, textColor=colors.HexColor("#475569"))
    kpi_val = ParagraphStyle("YBKpiV", parent=styles["Normal"], fontSize=9, leading=11, textColor=colors.HexColor("#0F172A"))
    cell_st = ParagraphStyle("YBCell", parent=styles["Normal"], fontSize=7.2, leading=9)
    hdr_st = ParagraphStyle("YBHdr", parent=styles["Normal"], fontSize=7.5, leading=9.5, textColor=colors.white)

    def _safe(txt: Any) -> str:
        return str(txt or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("₹", "Rs.")

    elements: list[Any] = []

    # 1. Visual Banner Header
    banner_tbl = Table(
        [
            [Paragraph(f"<b>{_safe(bundle.get('header_title', 'AARADHYA PHARMACEUTICALS - YEARBOOK 2026'))}</b>", banner_title)],
            [Paragraph(_safe(bundle.get("title", "Yearbook 2026")), banner_sub)],
        ],
        colWidths=[539],
    )
    banner_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1E3A8A")),
                ("TOPPADDING", (0, 0), (-1, 0), 10),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    elements.extend([banner_tbl, Spacer(1, 10)])

    # 2. Visual KPI Cards Grid (2 columns of compact cards)
    sm_items = list((bundle.get("summary_metrics") or {}).items())
    if sm_items:
        card_rows: list[list[Any]] = []
        for i in range(0, len(sm_items), 2):
            pair = sm_items[i : i + 2]
            row_cells = []
            for k, v in pair:
                row_cells.append(
                    Paragraph(f"<b>{_safe(k)}</b><br/><font size='9.5' color='#1E3A8A'><b>{_safe(v)}</b></font>", kpi_lbl)
                )
            while len(row_cells) < 2:
                row_cells.append(Paragraph("", kpi_lbl))
            card_rows.append(row_cells)
        kpi_tbl = Table(card_rows, colWidths=[265, 265])
        kpi_tbl.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        elements.extend([kpi_tbl, Spacer(1, 10)])

    # 3. Embedded Pictorial Charts from Tables (or preserved _chart_tables)
    tables_dict = bundle.get("tables") or {}
    chart_source = bundle.get("_chart_tables") or tables_dict
    for tname, df in chart_source.items():
        if df is None or df.empty:
            continue
        if "Monthly" in tname and "Month" in df.columns:
            val_c = next((c for c in df.columns if "Value" in c or "Revenue" in c or "Sales" in c), None)
            if val_c:
                lbls = df["Month"].astype(str).tolist()
                vals = pd.to_numeric(df[val_c], errors="coerce").fillna(0.0).tolist()
                if any(v > 0 for v in vals):
                    elements.extend([_make_vertical_bar_drawing(lbls, vals, f"{tname} ({val_c})"), Spacer(1, 8)])
        elif ("Top 10 Products" in tname or "Most Sold" in tname) and "Product Name" in df.columns:
            val_c = next((c for c in ("Amount (INR)", "Count Sold", "Sale Value (INR)") if c in df.columns), None)
            if val_c:
                sub = df.head(8)
                lbls = sub["Product Name"].astype(str).tolist()
                vals = pd.to_numeric(sub[val_c], errors="coerce").fillna(0.0).tolist()
                if any(v > 0 for v in vals):
                    elements.extend([_make_horizontal_bar_drawing(lbls, vals, f"{tname} ({val_c})"), Spacer(1, 8)])

    # 4. Compact Tables
    for tname, df in tables_dict.items():
        if df is None or df.empty:
            continue
        elements.append(Paragraph(_safe(tname), sec_hdr))
        cols = list(df.columns)
        t_rows = [[Paragraph(f"<b>{_safe(c)}</b>", hdr_st) for c in cols]]
        for _, r in df.head(60).iterrows():
            t_rows.append([Paragraph(_safe(r[c]), cell_st) for c in cols])
        col_w = 539.0 / max(len(cols), 1)
        tbl = Table(t_rows, colWidths=[col_w] * len(cols), repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        elements.extend([tbl, Spacer(1, 8)])

    doc.build(elements)
    return buf.getvalue()


def export_yearbook_2026_excel(bundle: dict[str, Any]) -> bytes:
    return build_customer_profile_excel(bundle)

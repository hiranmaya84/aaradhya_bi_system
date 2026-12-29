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

    return {
        "year": year,
        "inv_2026": inv_2026,
        "lines_2026": lines_2026,
        "c_name_map": c_name_map,
        "c_area_map": c_area_map,
        "companies_added_df": companies_added_df,
        "new_areas_df": new_areas_df,
        "new_associations_df": new_associations_df,
        "monthly_2026": monthly_2026,
        "top_companies_2026": top_companies_2026,
        "org_kpis": {
            "total_sales": round(total_sales_2026, 2),
            "total_orders": total_orders_2026,
            "active_customers": active_custs_2026,
            "active_products": active_prods_2026,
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


def build_customer_yearbook_2026(
    milestones: dict[str, Any],
    *,
    customer_row: pd.Series | dict[str, Any],
) -> dict[str, Any]:
    """Build Customer-specific Yearbook 2026.

    STRICT SCOPE: Information regarding Aaradhya Pharmaceuticals as a whole is
    limited ONLY to Companies Added, New Areas Explored, and New Associations.
    """
    r = customer_row.to_dict() if isinstance(customer_row, pd.Series) else dict(customer_row)
    ccode = str(r.get("code") or r.get("customer_code") or "").strip()
    cname = str(r.get("customer_name") or ccode).strip()
    carea = str(r.get("area") or r.get("city") or "—").strip()

    inv_2026 = milestones["inv_2026"]
    lines_2026 = milestones["lines_2026"]

    c_inv = inv_2026[inv_2026["customer_code"] == ccode].copy()
    c_lines = lines_2026[lines_2026["customer_code"] == ccode].copy()

    c_spend = float(c_inv["final_amount"].sum()) if not c_inv.empty else 0.0
    c_orders = int(c_inv["invoice_key"].nunique()) if not c_inv.empty else 0
    c_months = int(c_inv["ym"].nunique()) if not c_inv.empty else 0
    c_prods = int(c_lines["product_code"].nunique()) if not c_lines.empty else 0
    c_comps = int(c_lines[c_lines["company_name"] != "Unassigned"]["company_name"].nunique()) if not c_lines.empty else 0

    c_monthly = (
        c_inv.groupby("ym", as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Order Value (INR)": ("final_amount", "sum")})
        .sort_values("ym")
        .rename(columns={"ym": "Month"})
        if not c_inv.empty
        else pd.DataFrame(columns=["Month", "Orders", "Order Value (INR)"])
    )
    if not c_monthly.empty:
        c_monthly["Order Value (INR)"] = c_monthly["Order Value (INR)"].round(2)

    c_top_prods = (
        c_lines.groupby(["product_code", "product_name", "company_name"], as_index=False)
        .agg(Orders=("invoice_key", "nunique"), **{"Amount (INR)": ("line_amount", "sum")})
        .sort_values("Amount (INR)", ascending=False)
        .head(15)
        .rename(columns={"product_code": "Product Code", "product_name": "Product Name", "company_name": "Company"})
        if not c_lines.empty
        else pd.DataFrame(columns=["Product Code", "Product Name", "Company", "Orders", "Amount (INR)"])
    )
    if not c_top_prods.empty:
        c_top_prods["Amount (INR)"] = c_top_prods["Amount (INR)"].round(2)

    # Strictly limited Aaradhya Pharmaceuticals highlights for customers:
    # ONLY Companies Added, New Areas Explored, and New Associations (no internal revenue/profit/rep data).
    new_assoc_public = milestones["new_associations_df"][["Association Type", "Partner / Entity Name", "Area / Scope", "Since (2026)"]].copy()

    return {
        "header_title": "AARADHYA PHARMACEUTICALS - CUSTOMER YEARBOOK 2026",
        "title": f"2026 Partner Yearbook — {cname} ({ccode})",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary_metrics": {
            "Valued Partner": f"{cname} ({ccode})",
            "Area / City": carea,
            "Your 2026 Orders & Value": f"{c_orders:,} orders | {format_inr(c_spend)}",
            "Your 2026 Active Months": f"{c_months} / 12 months",
            "Your 2026 Product & Company Reach": f"{c_prods:,} products across {c_comps:,} companies",
            "Aaradhya 2026 — Companies Added": str(len(milestones["companies_added_df"])),
            "Aaradhya 2026 — New Areas Explored": str(len(milestones["new_areas_df"])),
            "Aaradhya 2026 — New Associations": str(len(new_assoc_public)),
        },
        "tables": {
            "Your 2026 Monthly Ordering Journey": c_monthly,
            "Your Top Ordered Products in 2026": c_top_prods,
            "Aaradhya Pharmaceuticals — Companies Added (2026)": milestones["companies_added_df"][["Company Added", "First 2026 Activity", "Products Active"]],
            "Aaradhya Pharmaceuticals — New Areas Explored (2026)": milestones["new_areas_df"][["New Area Explored", "First 2026 Visit / Order"]],
            "Aaradhya Pharmaceuticals — New Associations (2026)": new_assoc_public,
        },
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


def export_yearbook_2026_pdf(bundle: dict[str, Any]) -> bytes:
    return build_customer_profile_pdf(bundle)


def export_yearbook_2026_excel(bundle: dict[str, Any]) -> bytes:
    return build_customer_profile_excel(bundle)

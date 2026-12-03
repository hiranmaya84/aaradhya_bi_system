"""Marg ERP9 ZIP export validation, temp-dir extraction, and analytical snapshot builder."""

from __future__ import annotations

import pandas as pd

from core.customer_scoring import build_customer_and_preference_rows
from core.data_validation import (
    build_validation_report,
    extract_required_csvs_to_tempdir,
    validate_zip_bytes,
)
from core.marg_parser import EXCLUDED, norm, num, parse_dates


def analyze_zip(file_bytes: bytes, filename: str) -> dict:
    """Validate and analyse a Marg ERP9 ZIP export without mutating database state."""
    zip_valid, digest, _ = validate_zip_bytes(file_bytes)
    tables, present, missing_tables = extract_required_csvs_to_tempdir(file_bytes)
    m = tables["mdis.csv"]
    d = tables["dis.csv"]
    o = tables["order.csv"]
    p = tables["pro.csv"]

    required_m = ["TYPE", "VCN", "DATE", "CODEP", "FINAL"]
    required_d = ["CODE", "VCN", "DATE", "CODEP", "AMMMOUNT"]
    required_o = ["ORDNO", "PARNAM"]
    required_p = ["CODE", "PRODUCT"]
    for df, cols, label in [
        (m, required_m, "mdis"),
        (d, required_d, "dis"),
        (o, required_o, "order"),
        (p, required_p, "pro"),
    ]:
        miss = [c for c in cols if c not in df.columns]
        if miss:
            raise ValueError(f"{label}.csv missing fields: {miss}")

    audit = {
        "zip_csv_tables": len(present),
        "source_records": {"mdis": len(m), "dis": len(d), "order": len(o), "pro": len(p)},
        "excluded_customer_codes": sorted(EXCLUDED),
    }

    m["TYPE_N"] = norm(m["TYPE"]).str.upper()
    m = m[m.TYPE_N.eq("S")].copy()
    m["CODEP_N"] = norm(m["CODEP"])
    excluded_count = int(m.CODEP_N.isin(EXCLUDED).sum())
    m = m[~m.CODEP_N.isin(EXCLUDED)].copy()
    m["VCN_N"] = norm(m["VCN"])
    m["DATE_N"] = parse_dates(m["DATE"])
    m["FINAL_N"] = num(m["FINAL"])
    invalid_dates = int(m.DATE_N.isna().sum())
    m = m[m.DATE_N.notna()].copy()
    if m.empty:
        raise ValueError("No dated TYPE S sales headers found after exclusions.")

    m["INVKEY"] = (
        m["CODEP_N"].fillna("").astype(str)
        + "|"
        + m["DATE_N"].dt.strftime("%Y-%m-%d").fillna("")
        + "|"
        + m["VCN_N"].fillna("").astype(str)
    )
    dup_headers = int(m.duplicated("INVKEY").sum())
    m = m.drop_duplicates("INVKEY", keep="last")

    o["ORDNO_N"] = norm(o["ORDNO"])
    o["CUSTOMER"] = norm(o["PARNAM"])
    o = o.drop_duplicates("ORDNO_N", keep="last")
    custmap = o.set_index("ORDNO_N")["CUSTOMER"].to_dict()
    m["CUSTOMER"] = m.CODEP_N.map(custmap).fillna("UNMATCHED CUSTOMER")
    unmatched_cust = int((~m.CODEP_N.isin(set(custmap))).sum())
    missing_customer_names = int(
        (m.CODEP_N.isin(set(custmap)) & m.CUSTOMER.astype(str).str.strip().eq("")).sum()
    )
    m["MONTH"] = m.DATE_N.dt.to_period("M").astype(str)

    cutoff = m.DATE_N.max().normalize()
    period_start = m.DATE_N.min().normalize()
    complete_end = (
        (cutoff.to_period("M") - 1).to_timestamp()
        if cutoff.day < cutoff.days_in_month
        else cutoff.to_period("M").to_timestamp()
    )
    eligible_months = pd.period_range(
        period_start.to_period("M"), complete_end.to_period("M"), freq="M"
    )
    months = [str(x) for x in eligible_months]
    if len(months) == 0:
        months = [m.MONTH.min()]

    month_sales = (
        m.groupby("MONTH")
        .agg(sales=("FINAL_N", "sum"), invoices=("INVKEY", "nunique"), customers=("CODEP_N", "nunique"))
        .reset_index()
    )

    for col in ["CITY", "AREA"]:
        o[col] = norm(o[col]) if col in o.columns else ""
    loc = o.set_index("ORDNO_N")[["CITY", "AREA"]].to_dict("index")

    d["CODEP_N"] = norm(d["CODEP"])
    d["DATE_N"] = parse_dates(d["DATE"])
    d["VCN_N"] = norm(d["VCN"])
    d["INVKEY"] = (
        d["CODEP_N"].fillna("").astype(str)
        + "|"
        + d["DATE_N"].dt.strftime("%Y-%m-%d").fillna("")
        + "|"
        + d["VCN_N"].fillna("").astype(str)
    )
    d["PRODUCT_CODE"] = norm(d["CODE"])
    d["LINE_VALUE"] = num(d["AMMMOUNT"])

    p["PRODUCT_CODE"] = norm(p["CODE"])
    p["PRODUCT_NAME"] = norm(p["PRODUCT"])
    p = p.drop_duplicates("PRODUCT_CODE", keep="last")
    prodmap = p.set_index("PRODUCT_CODE")["PRODUCT_NAME"].to_dict()

    valid_keys = set(m.INVKEY)
    matched_lines = d[d.INVKEY.isin(valid_keys)].copy()
    matched_lines = matched_lines[~matched_lines.CODEP_N.isin(EXCLUDED)]
    unmatched_products = int((~matched_lines.PRODUCT_CODE.isin(set(prodmap))).sum())
    matched_lines["PRODUCT_NAME"] = (
        matched_lines.PRODUCT_CODE.map(prodmap).fillna("UNMATCHED PRODUCT")
    )
    missing_product_names = int(
        (
            matched_lines.PRODUCT_CODE.isin(set(prodmap))
            & matched_lines.PRODUCT_NAME.astype(str).str.strip().eq("")
        ).sum()
    )
    matched_lines["MONTH"] = matched_lines.DATE_N.dt.to_period("M").astype(str)

    customers, pref_rows, prior_months, recent_months = build_customer_and_preference_rows(
        m=m,
        matched_lines=matched_lines,
        custmap=custmap,
        loc=loc,
        months=months,
        cutoff=cutoff,
    )

    total_sales_amount = float(m["FINAL_N"].sum())
    validation_report = build_validation_report(
        zip_valid=zip_valid,
        present_tables=present,
        missing_tables=missing_tables,
        sales_invoice_count=int(m.INVKEY.nunique()),
        duplicate_invoice_keys=dup_headers,
        invalid_dates=invalid_dates,
        unmatched_customers=unmatched_cust,
        unmatched_products=unmatched_products,
        missing_customer_names=missing_customer_names,
        missing_product_names=missing_product_names,
        sales_amount=total_sales_amount,
        excluded_akyk_records=excluded_count,
    )

    audit.update(
        {
            "sales_header_rows_type_S": len(m),
            "dated_sales_headers": len(m),
            "invalid_sales_header_dates_excluded": invalid_dates,
            "duplicate_invoice_keys_removed": dup_headers,
            "unique_sales_invoices": int(m.INVKEY.nunique()),
            "matched_customer_invoices": int(
                m[m.CODEP_N.isin(set(custmap))].INVKEY.nunique()
            ),
            "unmatched_customer_invoice_headers": unmatched_cust,
            "missing_customer_names": missing_customer_names,
            "customer_cohort_size": int(customers.code.nunique()),
            "excluded_customer_records": excluded_count,
            "line_rows": len(d),
            "matched_line_rows": len(matched_lines),
            "unmatched_product_line_rows": unmatched_products,
            "missing_product_names": missing_product_names,
            "complete_months_used": months,
            "trend_prior_months": prior_months,
            "trend_recent_months": recent_months,
            "line_value_field": "dis.AMMMOUNT (historical preference only; accounting stage not fully validated)",
            "validation_report": validation_report,
        }
    )

    warnings = []
    if invalid_dates:
        warnings.append(
            f"{invalid_dates} sales header rows had invalid dates and were excluded from dated analysis."
        )
    if unmatched_cust:
        warnings.append(f"{unmatched_cust} dated sales headers did not map to order.ORDNO.")
    if missing_customer_names:
        warnings.append(f"{missing_customer_names} sales headers had blank customer names in order.PARNAM.")
    if unmatched_products:
        warnings.append(f"{unmatched_products} matched invoice lines did not map to pro.CODE.")
    if missing_product_names:
        warnings.append(f"{missing_product_names} matched invoice lines had blank product names in pro.PRODUCT.")
    if dup_headers:
        warnings.append(
            f"{dup_headers} duplicate invoice identity rows were removed for invoice counting."
        )
    warnings += [
        "Credit intelligence disabled: ledger and pending records require separate reconciliation.",
        "Product preference value uses dis.AMMMOUNT; not treated as invoice-accounting sales.",
        "Trend comparison uses the latest six complete months available in each snapshot.",
    ]

    invoice_rows = m[["INVKEY", "CODEP_N", "DATE_N", "FINAL_N"]].copy()
    invoice_rows.columns = ["invoice_key", "customer_code", "invoice_date", "final_amount"]
    invoice_rows["invoice_date"] = invoice_rows.invoice_date.dt.strftime("%Y-%m-%d")

    customer_master = customers[["code", "customer_name", "city", "area"]].copy()
    customer_master["is_unmatched"] = (~customer_master["code"].isin(set(custmap))).astype(int)

    product_master = p[p["PRODUCT_CODE"] != ""][["PRODUCT_CODE", "PRODUCT_NAME"]].copy()
    product_master.columns = ["code", "product_name"]

    p_valid = p[p["PRODUCT_CODE"] != ""].copy()
    product_catalog = pd.DataFrame(
        {
            "product_code": p_valid["PRODUCT_CODE"].astype(str),
            "product_name": p_valid["PRODUCT_NAME"].astype(str),
            "packing": norm(p_valid["PACKING"]) if "PACKING" in p_valid.columns else "",
            "unit": norm(p_valid["UNIT"]) if "UNIT" in p_valid.columns else "",
            "mrp": num(p_valid["MRP"]) if "MRP" in p_valid.columns else 0.0,
            "rate_ptr": num(p_valid["RATEA"]) if "RATEA" in p_valid.columns else 0.0,
            "prate": num(p_valid["PRATE"]) if "PRATE" in p_valid.columns else 0.0,
            "deal_qty": num(p_valid["DEAL"]) if "DEAL" in p_valid.columns else 0.0,
            "free_qty": num(p_valid["FREE"]) if "FREE" in p_valid.columns else 0.0,
            "half_scheme": (
                norm(p_valid["HALFSCHE"]).str.upper().isin(["T", "Y", "1", "TRUE"]).astype(int)
                if "HALFSCHE" in p_valid.columns
                else 0
            ),
            "gcode": norm(p_valid["GCODE"]) if "GCODE" in p_valid.columns else "",
            "balance_qty": num(p_valid["BALANCE"]) if "BALANCE" in p_valid.columns else 0.0,
            "free_balance_qty": num(p_valid["FREEBAL"]) if "FREEBAL" in p_valid.columns else 0.0,
        }
    )

    line_rows = matched_lines[
        ["INVKEY", "CODEP_N", "DATE_N", "PRODUCT_CODE", "PRODUCT_NAME", "LINE_VALUE"]
    ].copy()
    line_rows.columns = [
        "invoice_key",
        "customer_code",
        "invoice_date",
        "product_code",
        "product_name",
        "line_amount",
    ]
    line_rows["invoice_date"] = line_rows["invoice_date"].dt.strftime("%Y-%m-%d")
    line_rows["is_unmatched_product"] = (~line_rows["product_code"].isin(set(prodmap))).astype(int)

    return {
        "sha256": digest,
        "customers": customers,
        "monthly": month_sales,
        "preferences": pref_rows,
        "invoices": invoice_rows,
        "customer_master": customer_master,
        "product_master": product_master,
        "product_catalog": product_catalog,
        "invoice_lines": line_rows,
        "audit": audit,
        "warnings": warnings,
        "validation_report": validation_report,
        "cutoff": cutoff.strftime("%Y-%m-%d"),
        "start": period_start.strftime("%Y-%m-%d"),
        "end": m.DATE_N.max().strftime("%Y-%m-%d"),
        "months": months,
    }

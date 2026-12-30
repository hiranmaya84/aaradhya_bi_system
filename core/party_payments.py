"""Outgoing payments made by Aaradhya Pharmaceuticals to other parties (Marg ERP9 gledger BOOK='P')."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import pandas as pd

from core.database import load_snapshot_zip_bytes
from core.marg_parser import read_csv_from_zip

CENT = Decimal("0.01")

PAYMENT_COLUMNS = [
    "payment_date",
    "month",
    "voucher_no",
    "voucher_type",
    "party_code",
    "party_name",
    "account_group",
    "group_name",
    "city",
    "area",
    "paid_from_code",
    "paid_from_name",
    "amount",
    "payment_mode",
    "narration",
    "bill_reference",
    "voucher_balanced",
]

CREDITOR_COLUMNS = [
    "party_code",
    "party_name",
    "account_group",
    "group_name",
    "city",
    "area",
    "opening_balance",
    "period_debit",
    "period_credit",
    "closing_balance",
    "payable_amount",
]

CASH_PURCHASE_COLUMNS = [
    "payment_date",
    "voucher_no",
    "source_account_code",
    "source_account_name",
    "amount",
    "narration",
    "bill_reference",
]


def _dec(val: Any) -> Decimal:
    if val is None:
        return Decimal("0.00")
    s = str(val).strip().replace(",", "").replace("₹", "")
    if not s or s.lower() in ("nan", "none", "null"):
        return Decimal("0.00")
    try:
        return Decimal(s).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null") else s


def _parse_iso_date(val: Any) -> str:
    """Parse Marg dates (DD-MM-YYYY, DD/MM/YYYY, YYYY-MM-DD) into ISO YYYY-MM-DD."""
    s = _clean_str(val)
    if not s:
        return ""
    token = s.split()[0]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(token, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _classify_payment_mode(remark1: str) -> str:
    """Normalize Marg REMARK1 narration into a consistent payment mode category."""
    r = re.sub(r"\s+", " ", (remark1 or "").upper()).strip()
    if not r:
        return "Unspecified"
    if any(k in r for k in ("CHEQUE", "CHQ", "DD ")):
        return "Cheque"
    if any(k in r for k in ("UPI", "GPAY", "PHONEPE", "PAYTM", "ONLINE", "NEFT", "RTGS", "IMPS")):
        return "UPI / Online"
    if any(k in r for k in ("SBI", "PNB", "HDFC", "ICICI", "AXIS", "BANK", "AC TRANSFER", "ACCOUNT TRANSFER", "AC PAYMENT", "CC TRANSFER", "CA ")):
        return "Bank Transfer"
    if "CASH" in r:
        return "Cash"
    if any(k in r for k in ("SETTLE", "BILL")):
        return "Bill Settlement"
    return "Other / Remark"


def _empty_result(status: str, message: str) -> dict[str, Any]:
    return {
        "available": status in ("ok", "no_payments"),
        "status": status,
        "message": message,
        "payments_df": pd.DataFrame(columns=PAYMENT_COLUMNS),
        "party_summary_df": pd.DataFrame(),
        "monthly_df": pd.DataFrame(columns=["month", "payment_count", "parties_paid", "total_paid"]),
        "mode_summary_df": pd.DataFrame(columns=["payment_mode", "payment_count", "total_paid", "share_pct"]),
        "group_summary_df": pd.DataFrame(columns=["account_group", "group_name", "parties_paid", "payment_count", "total_paid"]),
        "creditors_df": pd.DataFrame(columns=CREDITOR_COLUMNS),
        "cash_purchases_df": pd.DataFrame(columns=CASH_PURCHASE_COLUMNS),
        "summary": {
            "total_paid": 0.0,
            "payment_count": 0,
            "unique_parties": 0,
            "avg_payment": 0.0,
            "largest_payment": 0.0,
            "largest_party_name": "",
            "latest_payment_date": "",
            "earliest_payment_date": "",
            "current_month_label": "",
            "current_month_paid": 0.0,
            "unbalanced_vouchers": 0,
            "cash_purchase_count": 0,
            "cash_purchase_total": 0.0,
            "total_creditors_payable": 0.0,
            "total_creditors_count": 0,
        },
    }


def _aggregate_views(
    payments_df: pd.DataFrame,
    creditors_df: pd.DataFrame,
    cash_purchases_df: pd.DataFrame,
    *,
    unbalanced_vouchers: int = 0,
) -> dict[str, Any]:
    """Compute party, monthly, mode, group rollups and KPI summary from payment rows."""
    if payments_df.empty:
        party_summary_df = pd.DataFrame(
            columns=[
                "party_code",
                "party_name",
                "account_group",
                "group_name",
                "city",
                "payment_count",
                "total_paid",
                "share_pct",
                "first_payment_date",
                "last_payment_date",
                "closing_balance",
                "payable_amount",
            ]
        )
        monthly_df = pd.DataFrame(columns=["month", "payment_count", "parties_paid", "total_paid"])
        mode_summary_df = pd.DataFrame(columns=["payment_mode", "payment_count", "total_paid", "share_pct"])
        group_summary_df = pd.DataFrame(
            columns=["account_group", "group_name", "parties_paid", "payment_count", "total_paid"]
        )
        total_paid_dec = Decimal("0.00")
        payment_count = 0
        unique_parties = 0
        avg_payment = 0.0
        largest_payment = 0.0
        largest_party_name = ""
        latest_date = ""
        earliest_date = ""
        current_month_label = ""
        current_month_paid = 0.0
    else:
        df = payments_df.copy()
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        total_paid_dec = sum((_dec(v) for v in df["amount"].tolist()), Decimal("0.00"))
        total_paid = float(total_paid_dec)
        payment_count = int(len(df))
        unique_parties = int(df["party_code"].nunique())
        avg_payment = round(total_paid / payment_count, 2) if payment_count else 0.0

        top_row = df.sort_values("amount", ascending=False).iloc[0]
        largest_payment = float(top_row["amount"])
        largest_party_name = str(top_row["party_name"] or top_row["party_code"])

        valid_dates = sorted([d for d in df["payment_date"].astype(str).tolist() if d])
        earliest_date = valid_dates[0] if valid_dates else ""
        latest_date = valid_dates[-1] if valid_dates else ""

        monthly_df = (
            df[df["month"].astype(str) != ""]
            .groupby("month", as_index=False)
            .agg(
                payment_count=("voucher_no", "count"),
                parties_paid=("party_code", "nunique"),
                total_paid=("amount", "sum"),
            )
            .sort_values("month")
        )
        if not monthly_df.empty:
            monthly_df["total_paid"] = monthly_df["total_paid"].round(2)
            current_month_label = str(monthly_df.iloc[-1]["month"])
            current_month_paid = float(monthly_df.iloc[-1]["total_paid"])
        else:
            current_month_label = ""
            current_month_paid = 0.0

        party_summary_df = (
            df.groupby(["party_code", "party_name", "account_group", "group_name", "city"], as_index=False)
            .agg(
                payment_count=("voucher_no", "count"),
                total_paid=("amount", "sum"),
                first_payment_date=("payment_date", "min"),
                last_payment_date=("payment_date", "max"),
            )
            .sort_values(["total_paid", "party_name"], ascending=[False, True])
        )
        party_summary_df["total_paid"] = party_summary_df["total_paid"].round(2)
        party_summary_df["share_pct"] = (
            (party_summary_df["total_paid"] / total_paid * 100.0).round(2) if total_paid > 0 else 0.0
        )

        if not creditors_df.empty:
            cred_join = creditors_df[["party_code", "closing_balance", "payable_amount"]].drop_duplicates("party_code")
            party_summary_df = party_summary_df.merge(cred_join, on="party_code", how="left")
            party_summary_df["closing_balance"] = pd.to_numeric(
                party_summary_df["closing_balance"], errors="coerce"
            ).fillna(0.0).round(2)
            party_summary_df["payable_amount"] = pd.to_numeric(
                party_summary_df["payable_amount"], errors="coerce"
            ).fillna(0.0).round(2)
        else:
            party_summary_df["closing_balance"] = 0.0
            party_summary_df["payable_amount"] = 0.0

        mode_summary_df = (
            df.groupby("payment_mode", as_index=False)
            .agg(payment_count=("voucher_no", "count"), total_paid=("amount", "sum"))
            .sort_values("total_paid", ascending=False)
        )
        mode_summary_df["total_paid"] = mode_summary_df["total_paid"].round(2)
        mode_summary_df["share_pct"] = (
            (mode_summary_df["total_paid"] / total_paid * 100.0).round(2) if total_paid > 0 else 0.0
        )

        group_summary_df = (
            df.groupby(["account_group", "group_name"], as_index=False)
            .agg(
                parties_paid=("party_code", "nunique"),
                payment_count=("voucher_no", "count"),
                total_paid=("amount", "sum"),
            )
            .sort_values("total_paid", ascending=False)
        )
        group_summary_df["total_paid"] = group_summary_df["total_paid"].round(2)

    cash_purchase_count = int(len(cash_purchases_df)) if not cash_purchases_df.empty else 0
    cash_purchase_total = (
        float(sum((_dec(v) for v in cash_purchases_df["amount"].tolist()), Decimal("0.00")))
        if not cash_purchases_df.empty
        else 0.0
    )

    if not creditors_df.empty:
        payable_series = pd.to_numeric(creditors_df["payable_amount"], errors="coerce").fillna(0.0)
        total_creditors_payable = float(sum((_dec(v) for v in payable_series.tolist()), Decimal("0.00")))
        total_creditors_count = int((payable_series > 0).sum())
    else:
        total_creditors_payable = 0.0
        total_creditors_count = 0

    return {
        "party_summary_df": party_summary_df,
        "monthly_df": monthly_df,
        "mode_summary_df": mode_summary_df,
        "group_summary_df": group_summary_df,
        "summary": {
            "total_paid": float(total_paid_dec),
            "payment_count": payment_count,
            "unique_parties": unique_parties,
            "avg_payment": avg_payment,
            "largest_payment": round(largest_payment, 2),
            "largest_party_name": largest_party_name,
            "latest_payment_date": latest_date,
            "earliest_payment_date": earliest_date,
            "current_month_label": current_month_label,
            "current_month_paid": round(current_month_paid, 2),
            "unbalanced_vouchers": int(unbalanced_vouchers),
            "cash_purchase_count": cash_purchase_count,
            "cash_purchase_total": cash_purchase_total,
            "total_creditors_payable": total_creditors_payable,
            "total_creditors_count": total_creditors_count,
        },
    }


def summarize_filtered_party_payments(
    payments_df: pd.DataFrame,
    creditors_df: pd.DataFrame | None = None,
    cash_purchases_df: pd.DataFrame | None = None,
    *,
    unbalanced_vouchers: int = 0,
) -> dict[str, Any]:
    """Recompute party, monthly, mode, and group summaries for a filtered slice of payments_df."""
    cred = creditors_df if creditors_df is not None else pd.DataFrame(columns=CREDITOR_COLUMNS)
    cp = cash_purchases_df if cash_purchases_df is not None else pd.DataFrame(columns=CASH_PURCHASE_COLUMNS)
    return _aggregate_views(payments_df, cred, cp, unbalanced_vouchers=unbalanced_vouchers)


def extract_party_payments_from_zip_bytes(zip_bytes: bytes) -> dict[str, Any]:
    """Extract outgoing party payments (gledger BOOK='P') and creditor payables from a Marg export ZIP."""
    if not zip_bytes or not zipfile.is_zipfile(io.BytesIO(zip_bytes)):
        return _empty_result("invalid_zip", "Snapshot archive is missing or not a valid Marg ERP9 ZIP.")

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        gledger_df = read_csv_from_zip(zf, "gledger.csv")
        order_df = read_csv_from_zip(zf, "order.csv")
        acgroup_df = read_csv_from_zip(zf, "acgroup.csv")

    if gledger_df is None or gledger_df.empty:
        return _empty_result("missing_gledger", "This snapshot ZIP does not include gledger.csv.")

    gledger_df.columns = [str(c).strip().upper() for c in gledger_df.columns]
    if "BOOK" not in gledger_df.columns or "CODE" not in gledger_df.columns:
        return _empty_result("missing_gledger", "gledger.csv is missing required BOOK or CODE columns.")

    # Account group names from acgroup.csv
    group_name_map: dict[str, str] = {}
    if acgroup_df is not None and not acgroup_df.empty:
        acgroup_df.columns = [str(c).strip().upper() for c in acgroup_df.columns]
        if "ORDNO" in acgroup_df.columns and "PARNAM" in acgroup_df.columns:
            for _, r in acgroup_df.iterrows():
                gc = _clean_str(r.get("ORDNO")).upper()
                gn = _clean_str(r.get("PARNAM"))
                if gc and gn:
                    group_name_map[gc] = gn

    # Party & Cash/Bank metadata from order.csv
    party_map: dict[str, dict[str, str]] = {}
    cash_bank_codes: set[str] = set()
    creditor_rows: list[dict[str, Any]] = []
    if order_df is not None and not order_df.empty:
        order_df.columns = [str(c).strip().upper() for c in order_df.columns]
        for _, r in order_df.iterrows():
            code = _clean_str(r.get("ORDNO")).upper()
            if not code:
                continue
            pname = _clean_str(r.get("PARNAM")) or code
            scode = _clean_str(r.get("SCODE"))
            scode_u = scode.upper()
            gname = group_name_map.get(scode_u, scode or "Unclassified")
            city = _clean_str(r.get("CITY"))
            area = _clean_str(r.get("AREA"))
            party_map[code] = {
                "name": pname,
                "group": scode,
                "group_name": gname,
                "city": city,
                "area": area,
            }
            if scode_u.startswith(("C1", "C2")):
                cash_bank_codes.add(code)
            if scode_u.startswith("D3"):
                op = _dec(r.get("OPNING"))
                dr = _dec(r.get("DEBIT"))
                cr = _dec(r.get("CREDIT"))
                bal = _dec(r.get("BALANCE"))
                # In Marg ERP9, Sundry Creditor balances payable by the firm are negative.
                payable = (-bal) if bal < 0 else Decimal("0.00")
                if op != 0 or dr != 0 or cr != 0 or bal != 0:
                    creditor_rows.append(
                        {
                            "party_code": code,
                            "party_name": pname,
                            "account_group": scode,
                            "group_name": gname,
                            "city": city,
                            "area": area,
                            "opening_balance": float(op),
                            "period_debit": float(dr),
                            "period_credit": float(cr),
                            "closing_balance": float(bal),
                            "payable_amount": float(payable),
                        }
                    )

    creditors_df = (
        pd.DataFrame(creditor_rows).sort_values(["payable_amount", "party_name"], ascending=[False, True])
        if creditor_rows
        else pd.DataFrame(columns=CREDITOR_COLUMNS)
    )

    # Normalize gledger BOOK values once
    book_series = gledger_df["BOOK"].map(lambda v: _clean_str(v).upper())
    p_df = gledger_df[book_series == "P"].copy()

    # Track cash purchases (BOOK='A' where Cash/Bank is credited) separately for transparency
    cash_purchase_rows: list[dict[str, Any]] = []
    if cash_bank_codes:
        a_df = gledger_df[book_series == "A"]
        for _, r in a_df.iterrows():
            code = _clean_str(r.get("CODE")).upper()
            cr = _dec(r.get("CREDIT"))
            if code in cash_bank_codes and cr > 0:
                pmeta = party_map.get(code, {})
                cash_purchase_rows.append(
                    {
                        "payment_date": _parse_iso_date(r.get("DATE")),
                        "voucher_no": _clean_str(r.get("VOUCHER")),
                        "source_account_code": code,
                        "source_account_name": pmeta.get("name", code),
                        "amount": float(cr),
                        "narration": _clean_str(r.get("REMARK1")),
                        "bill_reference": _clean_str(r.get("REMARK2")),
                    }
                )
    cash_purchases_df = (
        pd.DataFrame(cash_purchase_rows).sort_values(["payment_date", "voucher_no"], ascending=[False, False])
        if cash_purchase_rows
        else pd.DataFrame(columns=CASH_PURCHASE_COLUMNS)
    )

    if p_df.empty:
        res = _empty_result("no_payments", "No payment vouchers (BOOK='P') were found in gledger.csv.")
        res["creditors_df"] = creditors_df
        res["cash_purchases_df"] = cash_purchases_df
        agg = _aggregate_views(res["payments_df"], creditors_df, cash_purchases_df)
        res["summary"] = agg["summary"]
        return res

    # Group BOOK='P' entries by voucher to verify double-entry balance and handle compound vouchers cleanly
    vouchers: dict[str, list[dict[str, Any]]] = {}
    for _, r in p_df.iterrows():
        vno = _clean_str(r.get("VOUCHER")) or f"ROW_{len(vouchers)}"
        vouchers.setdefault(vno, []).append(
            {
                "code": _clean_str(r.get("CODE")).upper(),
                "code1": _clean_str(r.get("CODE1")).upper(),
                "gcode": _clean_str(r.get("GCODE")),
                "date": _parse_iso_date(r.get("DATE")),
                "type": _clean_str(r.get("TYPE")).upper(),
                "debit": _dec(r.get("DEBIT")),
                "credit": _dec(r.get("CREDIT")),
                "remark1": _clean_str(r.get("REMARK1")),
                "remark2": _clean_str(r.get("REMARK2")),
            }
        )

    payment_rows: list[dict[str, Any]] = []
    unbalanced_count = 0

    for vno, rows in vouchers.items():
        tot_dr = sum((x["debit"] for x in rows), Decimal("0.00"))
        tot_cr = sum((x["credit"] for x in rows), Decimal("0.00"))
        is_balanced = abs(tot_dr - tot_cr) <= CENT
        if not is_balanced:
            unbalanced_count += 1

        cr_rows = [x for x in rows if x["credit"] > 0]
        dr_rows = [x for x in rows if x["debit"] > 0]

        # Build source-account display from credit legs of the voucher
        if cr_rows:
            src_codes = list(dict.fromkeys(x["code"] for x in cr_rows if x["code"]))
            paid_from_code = ", ".join(src_codes)
            paid_from_name = ", ".join(party_map.get(c, {}).get("name", c) for c in src_codes)
        else:
            paid_from_code = ""
            paid_from_name = ""

        for dr in dr_rows:
            pcode = dr["code"]
            pmeta = party_map.get(pcode, {})
            acc_group = pmeta.get("group") or dr["gcode"]
            acc_group_name = pmeta.get("group_name") or group_name_map.get(acc_group.upper(), acc_group or "Unclassified")
            src_code = paid_from_code or dr["code1"]
            src_name = paid_from_name or party_map.get(dr["code1"], {}).get("name", dr["code1"])
            pdate = dr["date"]
            rem1 = dr["remark1"]
            payment_rows.append(
                {
                    "payment_date": pdate,
                    "month": pdate[:7] if pdate else "",
                    "voucher_no": vno,
                    "voucher_type": dr["type"],
                    "party_code": pcode,
                    "party_name": pmeta.get("name", pcode),
                    "account_group": acc_group,
                    "group_name": acc_group_name,
                    "city": pmeta.get("city", ""),
                    "area": pmeta.get("area", ""),
                    "paid_from_code": src_code,
                    "paid_from_name": src_name,
                    "amount": float(dr["debit"]),
                    "payment_mode": _classify_payment_mode(rem1),
                    "narration": rem1,
                    "bill_reference": dr["remark2"],
                    "voucher_balanced": is_balanced,
                }
            )

    payments_df = (
        pd.DataFrame(payment_rows, columns=PAYMENT_COLUMNS).sort_values(
            ["payment_date", "voucher_no", "amount"], ascending=[False, False, False]
        )
        if payment_rows
        else pd.DataFrame(columns=PAYMENT_COLUMNS)
    )

    agg = _aggregate_views(
        payments_df,
        creditors_df,
        cash_purchases_df,
        unbalanced_vouchers=unbalanced_count,
    )
    return {
        "available": True,
        "status": "ok" if not payments_df.empty else "no_payments",
        "message": "" if not payments_df.empty else "No debit party entries found in BOOK='P' payment vouchers.",
        "payments_df": payments_df,
        "party_summary_df": agg["party_summary_df"],
        "monthly_df": agg["monthly_df"],
        "mode_summary_df": agg["mode_summary_df"],
        "group_summary_df": agg["group_summary_df"],
        "creditors_df": creditors_df,
        "cash_purchases_df": cash_purchases_df,
        "summary": agg["summary"],
    }


def load_party_payments_from_snapshot(
    archive_dir: Path | str | None,
    source_file: str,
    sha256: str,
) -> dict[str, Any]:
    """Locate the archived snapshot ZIP matching sha256 and extract outgoing party payments."""
    if not archive_dir or not sha256:
        return _empty_result("missing_zip", "Snapshot archive location is not available.")
    raw = load_snapshot_zip_bytes(Path(archive_dir), str(source_file or ""), str(sha256))
    if not raw:
        return _empty_result(
            "missing_zip",
            "Archived Marg ZIP was not found for this snapshot — re-upload the ZIP to view party payments.",
        )
    return extract_party_payments_from_zip_bytes(raw)

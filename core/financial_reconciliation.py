"""Marg ERP9 Accounting Reconciliation Engine (Ledger Control, Bill-Wise Ageing, Receipt Allocation)."""

from __future__ import annotations

import hashlib
import io
import sqlite3
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pandas as pd

from core.auth import require_permission
from core.database import log_audit_event
from core.marg_parser import EXCLUDED, read_csv_from_zip

RECON_METHOD_VERSION = "1.7.0"
CENT = Decimal("0.01")
LEDGER_TOLERANCE = Decimal("0.02")
BILL_RECON_TOLERANCE = Decimal("0.01")

AGEING_BUCKETS = (
    "Not due",
    "Current",
    "1-30 days",
    "31-60 days",
    "61-90 days",
    "90+ days",
)


def _dec(val) -> Decimal:
    """Parse monetary value cleanly to fixed 2dp Decimal without float drift."""
    if val is None:
        return Decimal("0.00")
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in ("nan", "none", "null"):
        return Decimal("0.00")
    try:
        return Decimal(s).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def _clean_str(val) -> str:
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none") else s


def _parse_date_series(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series.astype(str).str.strip(), dayfirst=True, errors="coerce")


def _read_accounting_tables(zip_bytes: bytes) -> dict[str, pd.DataFrame]:
    """Read required accounting CSVs from a Marg ERP9 export ZIP cleanly."""
    required = ("acgroup.csv", "order.csv", "gledger.csv", "pendings.csv", "pend.csv")
    if not zipfile.is_zipfile(io.BytesIO(zip_bytes)):
        raise ValueError("Accounting reconciliation requires a valid Marg ERP9 export ZIP archive.")
    out: dict[str, pd.DataFrame] = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"Corrupt ZIP archive entry: {bad}")
        names = zf.namelist()
        for req in required:
            matches = [n for n in names if n.lower().endswith("/" + req) or n.lower() == req]
            if not matches:
                raise ValueError(f"Marg ZIP missing required accounting table: {req}")
            df = read_csv_from_zip(zf, matches[0])
            df.columns = [str(c).strip().upper() for c in df.columns]
            out[req] = df
    return out


def classify_debtor_groups(acgroup_df: pd.DataFrame) -> dict[str, tuple[str, str]]:
    """
    Drive customer receivable classification dynamically from acgroup.csv.
    Maps group code -> (description, control_category).
    Includes C6 (Sundry Debtors), C6z (E-commerce), and any child groups whose GROUP == 'C6'
    or starting with 'C6', excluding Creditors (D3*).
    """
    groups: dict[str, tuple[str, str]] = {}
    for _, r in acgroup_df.iterrows():
        ordno = _clean_str(r.get("ORDNO"))
        parnam = _clean_str(r.get("PARNAM"))
        parent = _clean_str(r.get("GROUP"))
        if not ordno:
            continue
        is_debtor_root = ordno == "C6" or parent == "C6" or ordno.startswith("C6")
        if not is_debtor_root:
            continue
        upper_desc = parnam.upper()
        if "FIELD STAFF" in upper_desc or "STAFF" in upper_desc:
            cat = "Staff Debtor"
        elif "E-COMMERCE" in upper_desc or ordno.lower() == "c6z":
            cat = "Debtor Subcategory"
        else:
            cat = "Customer Debtor"
        groups[ordno] = (parnam or ordno, cat)
    return groups


def classify_ageing_bucket(due_dt: pd.Timestamp | None, reporting_ts: pd.Timestamp) -> tuple[int, str]:
    """Compute overdue days strictly from DUEDATE and assign Section 5 bucket."""
    if due_dt is None or pd.isna(due_dt):
        return 0, "Unverified date"
    due_norm = due_dt.normalize()
    rep_norm = reporting_ts.normalize()
    if due_norm > rep_norm:
        return 0, "Not due"
    overdue = int((rep_norm - due_norm).days)
    if overdue == 0:
        return 0, "Current"
    if overdue <= 30:
        return overdue, "1-30 days"
    if overdue <= 60:
        return overdue, "31-60 days"
    if overdue <= 90:
        return overdue, "61-90 days"
    return overdue, "90+ days"


def compute_customer_financial_risk_score(
    *,
    reconciliation_status: str,
    ledger_closing: float,
    open_bill_outstanding: float,
    bucket_1_30: float,
    bucket_31_60: float,
    bucket_61_90: float,
    bucket_90_plus: float,
    payment_punctuality_pct: float | None = None,
    credit_utilization_pct: float | None = None,
    broken_commitments_count: int = 0,
) -> tuple[float | None, str]:
    """
    Phase 6 Verified Financial Health Score (0-100, higher = lower credit risk).
    Strictly gated: returns (None, 'Scoring Disabled (Unreconciled)') for any non-Reconciled account.
    Never uses customer sales volume.
    """
    if reconciliation_status != "Reconciled":
        return None, "Scoring Disabled (Unreconciled)"

    if ledger_closing <= 0 and open_bill_outstanding <= 0:
        return 100.0, "Low Risk (Prime)"

    # 1. Ageing Severity (35 pts)
    denom = max(float(open_bill_outstanding), float(ledger_closing), 1.0)
    weighted_overdue = (
        0.15 * float(bucket_1_30)
        + 0.45 * float(bucket_31_60)
        + 0.80 * float(bucket_61_90)
        + 1.00 * float(bucket_90_plus)
    )
    ageing_ratio = min(1.0, max(0.0, weighted_overdue / denom))
    ageing_pts = 35.0 * (1.0 - ageing_ratio)

    # 2. Payment Punctuality (30 pts)
    if payment_punctuality_pct is not None:
        punct_pts = 30.0 * max(0.0, min(1.0, float(payment_punctuality_pct) / 100.0))
    else:
        punct_pts = 20.0  # Neutral baseline when no settled payment lag history exists yet

    # 3. Overdue Exposure & Credit Utilisation (20 pts)
    total_overdue = float(bucket_1_30) + float(bucket_31_60) + float(bucket_61_90) + float(bucket_90_plus)
    overdue_share = min(1.0, max(0.0, total_overdue / denom))
    exposure_pts = 20.0 * (1.0 - overdue_share)
    if credit_utilization_pct is not None and float(credit_utilization_pct) > 100.0:
        over_lim_pen = min(10.0, (float(credit_utilization_pct) - 100.0) * 0.1)
        exposure_pts = max(0.0, exposure_pts - over_lim_pen)

    # 4. Collection Commitments Reliability (15 pts)
    commit_pts = max(0.0, 15.0 - 5.0 * max(0, int(broken_commitments_count)))

    score = round(min(100.0, max(0.0, ageing_pts + punct_pts + exposure_pts + commit_pts)), 1)
    if score >= 85.0:
        band = "Low Risk (Prime)"
    elif score >= 65.0:
        band = "Moderate Risk (Watch)"
    elif score >= 40.0:
        band = "Elevated Risk (Control)"
    else:
        band = "High Risk (Restrict)"
    return score, band


def analyze_marg_accounting_zip(
    zip_bytes: bytes,
    source_file: str,
    *,
    reporting_date: str | None = None,
    snapshot_key: str | None = None,
) -> dict:
    """
    Execute complete Marg ERP9 ledger control, bill-wise validation/ageing,
    adjustment/allocation parsing, and customer reconciliation using Decimal precision.
    Preserves original Marg balances; never applies silent balancing figures.
    """
    sha256 = hashlib.sha256(zip_bytes).hexdigest()
    tables = _read_accounting_tables(zip_bytes)
    acgroup_df = tables["acgroup.csv"]
    order_df = tables["order.csv"]
    gledger_df = tables["gledger.csv"]
    pendings_df = tables["pendings.csv"]
    pend_df = tables["pend.csv"]

    # Reporting date defaults to max gledger transaction date if omitted
    gl_dates = _parse_date_series(gledger_df["DATE"]) if "DATE" in gledger_df.columns else pd.Series(dtype="datetime64[ns]")
    if reporting_date:
        rep_ts = pd.Timestamp(reporting_date).normalize()
    elif gl_dates.notna().any():
        rep_ts = gl_dates.max().normalize()
    else:
        rep_ts = pd.Timestamp.today().normalize()
    rep_date_str = rep_ts.strftime("%Y-%m-%d")

    debtor_groups = classify_debtor_groups(acgroup_df)
    if not debtor_groups:
        raise ValueError("acgroup.csv contains no C6 Sundry Debtors group definitions.")

    # Aggregate gledger movements using Decimal per account code
    gl = gledger_df.copy()
    gl["CODE_N"] = gl["CODE"].map(_clean_str)
    gl["VOUCHER_N"] = gl["VOUCHER"].map(_clean_str) if "VOUCHER" in gl.columns else ""
    gl["BOOK_N"] = gl["BOOK"].map(_clean_str).str.upper() if "BOOK" in gl.columns else ""
    gl["TYPE_N"] = gl["TYPE"].map(_clean_str).str.upper() if "TYPE" in gl.columns else ""
    gl["DATE_DT"] = gl_dates
    gl["DEBIT_DEC"] = gl["DEBIT"].map(_dec) if "DEBIT" in gl.columns else Decimal("0.00")
    gl["CREDIT_DEC"] = gl["CREDIT"].map(_dec) if "CREDIT" in gl.columns else Decimal("0.00")

    gl_agg: dict[str, tuple[Decimal, Decimal]] = {}
    for code_n, grp in gl.groupby("CODE_N"):
        if not code_n:
            continue
        gl_agg[code_n] = (
            sum(grp["DEBIT_DEC"].tolist(), Decimal("0.00")),
            sum(grp["CREDIT_DEC"].tolist(), Decimal("0.00")),
        )

    receipt_vouchers: set[tuple[str, str]] = {
        (c, v)
        for c, v, bk in zip(gl["CODE_N"], gl["VOUCHER_N"], gl["BOOK_N"])
        if c and v and bk == "R"
    }

    exceptions: list[dict] = []
    account_controls: list[dict] = []
    debtor_accounts: dict[str, dict] = {}
    non_debtor_diffs: list[tuple[str, str, str, Decimal]] = []

    for _, r in order_df.iterrows():
        ordno = _clean_str(r.get("ORDNO"))
        scode = _clean_str(r.get("SCODE"))
        parnam = _clean_str(r.get("PARNAM")) or ordno
        if not ordno:
            continue

        op = _dec(r.get("OPNING"))
        marg_bal = _dec(r.get("BALANCE"))
        cred_limit = _dec(r.get("LIMIT"))
        mov_d, mov_c = gl_agg.get(ordno, (Decimal("0.00"), Decimal("0.00")))
        calc_closing = (op + mov_d - mov_c).quantize(CENT, rounding=ROUND_HALF_UP)
        diff = (calc_closing - marg_bal).quantize(CENT, rounding=ROUND_HALF_UP)
        passed = abs(diff) <= LEDGER_TOLERANCE

        if scode in debtor_groups:
            grp_desc, ctrl_cat = debtor_groups[scode]
            ctrl_row = {
                "account_code": ordno,
                "account_name": parnam,
                "account_group": scode,
                "account_group_desc": grp_desc,
                "control_category": ctrl_cat,
                "opening_balance": f"{op:.2f}",
                "ledger_debits": f"{mov_d:.2f}",
                "ledger_credits": f"{mov_c:.2f}",
                "calculated_closing": f"{calc_closing:.2f}",
                "marg_order_balance": f"{marg_bal:.2f}",
                "ledger_difference": f"{diff:.2f}",
                "ledger_control_passed": 1 if passed else 0,
            }
            account_controls.append(ctrl_row)
            debtor_accounts[ordno] = {
                "account_code": ordno,
                "account_name": parnam,
                "account_group": scode,
                "control_category": ctrl_cat,
                "opening": op,
                "debits": mov_d,
                "credits": mov_c,
                "closing": calc_closing if passed else marg_bal,
                "marg_balance": marg_bal,
                "credit_limit": cred_limit,
                "ledger_diff": diff,
                "ledger_passed": passed,
            }
            if not passed:
                exceptions.append(
                    {
                        "account_code": ordno,
                        "account_name": parnam,
                        "account_group": scode,
                        "exception_scope": "Ledger Control",
                        "exception_type": "Opening+Movements != order.BALANCE",
                        "difference_amount": float(diff),
                        "details": f"Calculated {calc_closing:.2f} vs Marg BALANCE {marg_bal:.2f} (diff {diff:.2f}).",
                    }
                )
        elif not passed:
            non_debtor_diffs.append((ordno, parnam, scode, diff))

    if non_debtor_diffs:
        # Detect offsetting tax vs supplier discrepancies (e.g. AKYH vs OGN+OGL+OGM)
        pos_sum = sum((d for _, _, _, d in non_debtor_diffs if d > Decimal("0.00")), Decimal("0.00"))
        neg_sum = sum((abs(d) for _, _, _, d in non_debtor_diffs if d < Decimal("0.00")), Decimal("0.00"))
        offset_note = (
            f" Note: Positive & negative non-debtor differences balance within ₹{abs(pos_sum - neg_sum):.2f} (likely an omitted purchase voucher + GST tax lines)."
            if len(non_debtor_diffs) > 1 and abs(pos_sum - neg_sum) <= Decimal("0.10")
            else ""
        )
        for ordno, parnam, scode, diff in non_debtor_diffs:
            exceptions.append(
                {
                    "account_code": ordno,
                    "account_name": parnam,
                    "account_group": scode,
                    "exception_scope": "Non-Debtor Master Control",
                    "exception_type": "Non-debtor opening+movements != order.BALANCE",
                    "difference_amount": float(diff),
                    "details": f"Account group '{scode}' variance {diff:.2f} (excluded from customer receivables).{offset_note}",
                }
            )

    # Phase 2: Bill-wise outstanding validation & quarantining
    ps = pendings_df.copy()
    ps["ORD_N"] = ps["ORD"].map(_clean_str) if "ORD" in ps.columns else ""
    ps["DDATE_N"] = ps["DDATE"].map(_clean_str) if "DDATE" in ps.columns else ""
    ps["VCN_N"] = ps["VCN"].map(_clean_str) if "VCN" in ps.columns else ""
    ps["INVTYPE_N"] = ps["INVTYPE"].map(_clean_str).str.upper() if "INVTYPE" in ps.columns else ""
    ps["VOUCHER_N"] = ps["VOUCHER"].map(_clean_str) if "VOUCHER" in ps.columns else ""
    ps["ACGROUP_N"] = ps["ACGROUP"].map(_clean_str) if "ACGROUP" in ps.columns else ""
    ps["INV_DT"] = _parse_date_series(ps["DDATE"]) if "DDATE" in ps.columns else pd.NaT
    ps["DUE_DT"] = _parse_date_series(ps["DUEDATE"]) if "DUEDATE" in ps.columns else pd.NaT
    ps["FINAL_DEC"] = ps["FINAL"].map(_dec) if "FINAL" in ps.columns else Decimal("0.00")
    ps["BAL_DEC"] = ps["BALANCE"].map(_dec) if "BALANCE" in ps.columns else Decimal("0.00")

    ps["BILL_IDENTITY"] = (
        ps["ORD_N"]
        + "|"
        + ps["DDATE_N"]
        + "|"
        + ps["VCN_N"]
        + "|"
        + ps["INVTYPE_N"]
        + "|"
        + ps["VOUCHER_N"]
    )
    dup_mask = ps.duplicated(subset=["BILL_IDENTITY"], keep=False)

    open_items: list[dict] = []
    quarantined_count = 0
    account_bill_pos: dict[str, Decimal] = {}
    account_bill_credits: dict[str, Decimal] = {}
    account_quarantined_bal: dict[str, Decimal] = {}
    account_has_quarantine: set[str] = set()
    account_buckets: dict[str, dict[str, Decimal]] = {}

    for idx, pr in ps.iterrows():
        ord_n = pr["ORD_N"]
        acg_n = pr["ACGROUP_N"]
        invtype_n = pr["INVTYPE_N"]
        vcn_n = pr["VCN_N"]
        voucher_n = pr["VOUCHER_N"]
        bal_dec: Decimal = pr["BAL_DEC"]
        orig_dec: Decimal = pr["FINAL_DEC"]
        bill_id = pr["BILL_IDENTITY"]

        # Skip non-debtor creditor records (e.g. D31/D34) when neither debtor acgroup nor debtor account
        is_debtor_row = (acg_n in debtor_groups) or (ord_n in debtor_accounts)
        if not is_debtor_row and invtype_n in ("I", "O") and ord_n and not dup_mask.loc[idx]:
            continue

        # Identify quarantine conditions
        q_reason = None
        if invtype_n == "X":
            q_reason = "Opening stock item (INVTYPE=X), not a customer receivable"
        elif not ord_n or not invtype_n:
            q_reason = "Missing customer ORD or INVTYPE"
        elif acg_n not in debtor_groups and ord_n not in debtor_accounts:
            q_reason = f"Non-debtor or unmapped ACGROUP '{acg_n}'"
        elif invtype_n not in ("I", "O"):
            q_reason = f"Unclassified INVTYPE '{invtype_n}'"
        elif dup_mask.loc[idx]:
            q_reason = "Duplicate bill identity (ORD|DDATE|VCN|INVTYPE|VOUCHER)"
        elif not vcn_n:
            is_verified_receipt = (
                voucher_n
                and (ord_n, voucher_n) in receipt_vouchers
                and bal_dec <= Decimal("0.00")
            )
            if not is_verified_receipt:
                q_reason = "Blank invoice reference VCN"
        elif bal_dec > Decimal("0.00") and pd.isna(pr["DUE_DT"]):
            q_reason = "Positive open bill missing DUEDATE"

        # If neither debtor row nor non-zero pending anomaly, only keep audit summary when non-trivial
        if q_reason is not None:
            quarantined_count += 1
            if ord_n in debtor_accounts:
                account_has_quarantine.add(ord_n)
                account_quarantined_bal[ord_n] = (
                    account_quarantined_bal.get(ord_n, Decimal("0.00")) + bal_dec
                )
            open_items.append(
                {
                    "account_code": ord_n or "(BLANK)",
                    "account_name": debtor_accounts.get(ord_n, {}).get("account_name", ""),
                    "account_group": acg_n or debtor_accounts.get(ord_n, {}).get("account_group", ""),
                    "bill_identity": bill_id,
                    "vcn": vcn_n,
                    "voucher": voucher_n,
                    "invtype": invtype_n,
                    "invoice_date": pr["INV_DT"].strftime("%Y-%m-%d") if pd.notna(pr["INV_DT"]) else None,
                    "due_date": pr["DUE_DT"].strftime("%Y-%m-%d") if pd.notna(pr["DUE_DT"]) else None,
                    "original_amount": float(orig_dec),
                    "outstanding_balance": float(bal_dec),
                    "overdue_days": 0,
                    "ageing_bucket": "Quarantined",
                    "item_classification": "Quarantined",
                    "quarantine_reason": q_reason,
                    "snapshot_key": snapshot_key,
                }
            )
            if ord_n in debtor_accounts or (dup_mask.loc[idx] and acg_n in debtor_groups):
                exceptions.append(
                    {
                        "account_code": ord_n or "(BLANK)",
                        "account_name": debtor_accounts.get(ord_n, {}).get("account_name", ""),
                        "account_group": acg_n,
                        "exception_scope": "Pending Bill Quarantine",
                        "exception_type": q_reason,
                        "difference_amount": float(bal_dec),
                        "details": f"Bill identity '{bill_id}' quarantined (balance {bal_dec:.2f}).",
                    }
                )
            continue

        # Valid debtor I/O row
        acc_name = debtor_accounts.get(ord_n, {}).get("account_name", ord_n)
        eff_group = acg_n or debtor_accounts.get(ord_n, {}).get("account_group", "")
        inv_str = pr["INV_DT"].strftime("%Y-%m-%d") if pd.notna(pr["INV_DT"]) else None
        due_str = pr["DUE_DT"].strftime("%Y-%m-%d") if pd.notna(pr["DUE_DT"]) else None

        if bal_dec < Decimal("0.00"):
            # Credit balance / unallocated receipt must NOT be aged as overdue invoice
            account_bill_credits[ord_n] = (
                account_bill_credits.get(ord_n, Decimal("0.00")) + abs(bal_dec)
            )
            open_items.append(
                {
                    "account_code": ord_n,
                    "account_name": acc_name,
                    "account_group": eff_group,
                    "bill_identity": bill_id,
                    "vcn": vcn_n,
                    "voucher": voucher_n,
                    "invtype": invtype_n,
                    "invoice_date": inv_str,
                    "due_date": due_str,
                    "original_amount": float(orig_dec),
                    "outstanding_balance": float(bal_dec),
                    "overdue_days": 0,
                    "ageing_bucket": "Credit / Unallocated",
                    "item_classification": "Unallocated Credit",
                    "quarantine_reason": None,
                    "snapshot_key": snapshot_key,
                }
            )
        else:
            overdue_days, bucket = classify_ageing_bucket(pr["DUE_DT"], rep_ts)
            if bal_dec > Decimal("0.00"):
                account_bill_pos[ord_n] = (
                    account_bill_pos.get(ord_n, Decimal("0.00")) + bal_dec
                )
                bmap = account_buckets.setdefault(
                    ord_n, {b: Decimal("0.00") for b in AGEING_BUCKETS}
                )
                if bucket in bmap:
                    bmap[bucket] += bal_dec
            open_items.append(
                {
                    "account_code": ord_n,
                    "account_name": acc_name,
                    "account_group": eff_group,
                    "bill_identity": bill_id,
                    "vcn": vcn_n,
                    "voucher": voucher_n,
                    "invtype": invtype_n,
                    "invoice_date": inv_str,
                    "due_date": due_str,
                    "original_amount": float(orig_dec),
                    "outstanding_balance": float(bal_dec),
                    "overdue_days": overdue_days,
                    "ageing_bucket": bucket,
                    "item_classification": "Open Bill",
                    "quarantine_reason": None,
                    "snapshot_key": snapshot_key,
                }
            )

    # Phase 3: Receipt / Adjustment allocation model from pend.csv joined to gledger BOOK
    voucher_book = {
        k: v
        for k, v in zip(gl["VOUCHER_N"], gl["BOOK_N"])
        if k
    }
    pnd = pend_df.copy()
    pnd["ORD_N"] = pnd["ORD"].map(_clean_str) if "ORD" in pnd.columns else ""
    pnd["VOUCHER_N"] = pnd["VOUCHER"].map(_clean_str) if "VOUCHER" in pnd.columns else ""
    pnd["ADJVOUCHER_N"] = pnd["ADJVOUCHER"].map(_clean_str) if "ADJVOUCHER" in pnd.columns else ""
    pnd["VCN_N"] = pnd["VCN"].map(_clean_str) if "VCN" in pnd.columns else ""
    pnd["TYPE_N"] = pnd["TYPE"].map(_clean_str).str.upper() if "TYPE" in pnd.columns else ""
    pnd["DT"] = _parse_date_series(pnd["DDATE"]) if "DDATE" in pnd.columns else pd.NaT
    pnd["FINAL_DEC"] = pnd["FINAL"].map(_dec) if "FINAL" in pnd.columns else Decimal("0.00")
    pnd["ADV_DEC"] = pnd["ADVANCE"].map(_dec) if "ADVANCE" in pnd.columns else Decimal("0.00")

    allocations: list[dict] = []
    adjustments: list[dict] = []
    unalloc_adv_by_acc: dict[str, Decimal] = {}

    orig_bill_dates: dict[str, pd.Timestamp] = {
        str(r["VOUCHER_N"]): r["DT"]
        for _, r in pnd.iterrows()
        if r["TYPE_N"] == "N" and r["VOUCHER_N"] and pd.notna(r["DT"])
    }
    payment_lags_by_acc: dict[str, list[int]] = {}

    for _, rr in pnd.iterrows():
        ord_n = rr["ORD_N"]
        if ord_n not in debtor_accounts:
            continue
        tx_type = rr["TYPE_N"]
        vouch = rr["VOUCHER_N"]
        adj_vouch = rr["ADJVOUCHER_N"]
        book = voucher_book.get(vouch, "")
        tx_dt = rr["DT"].strftime("%Y-%m-%d") if pd.notna(rr["DT"]) else None
        amt = rr["FINAL_DEC"]
        adv = rr["ADV_DEC"]

        if tx_type == "A" and adj_vouch and adj_vouch != vouch:
            alloc_cls = (
                "Receipt allocated to invoice"
                if book == "R"
                else ("Credit/Sales adjustment applied" if book == "S" else "Adjustment applied to invoice")
            )
            if book == "R" and pd.notna(rr["DT"]) and adj_vouch in orig_bill_dates:
                lag = int((rr["DT"].normalize() - orig_bill_dates[adj_vouch].normalize()).days)
                payment_lags_by_acc.setdefault(ord_n, []).append(lag)
            allocations.append(
                {
                    "account_code": ord_n,
                    "voucher": vouch,
                    "adj_voucher": adj_vouch,
                    "vcn": rr["VCN_N"],
                    "tx_date": tx_dt,
                    "allocation_type": alloc_cls,
                    "allocated_amount": float(abs(amt)),
                    "source_file": "pend.csv",
                    "is_reversed": 0,
                }
            )
        elif tx_type == "N" and book == "R":
            adjustments.append(
                {
                    "account_code": ord_n,
                    "voucher": vouch,
                    "vcn": rr["VCN_N"],
                    "tx_date": tx_dt,
                    "book_code": book,
                    "tx_type": tx_type,
                    "classification": "Receipt/Advance without invoice allocation",
                    "signed_amount": float(amt),
                    "allocated_amount": 0.0,
                    "unallocated_amount": float(abs(adv if adv != Decimal("0.00") else amt)),
                    "source_file": "pend.csv",
                    "reconciliation_status": "Pending adjustment",
                }
            )
        elif adv > Decimal("0.00"):
            unalloc_adv_by_acc[ord_n] = unalloc_adv_by_acc.get(ord_n, Decimal("0.00")) + adv
            adjustments.append(
                {
                    "account_code": ord_n,
                    "voucher": vouch,
                    "vcn": rr["VCN_N"],
                    "tx_date": tx_dt,
                    "book_code": book,
                    "tx_type": tx_type,
                    "classification": "Advance recorded",
                    "signed_amount": float(-adv),
                    "allocated_amount": 0.0,
                    "unallocated_amount": float(adv),
                    "source_file": "pend.csv",
                    "reconciliation_status": "Pending adjustment",
                }
            )

    # Phase 4: Customer-level central reconciliation equation Rc = Lc - Bc - Ac + Kc - Jc
    customer_metrics: list[dict] = []
    reconciled_accounts = 0
    exception_accounts = 0
    tot_debtor_ledger = Decimal("0.00")
    tot_bill_outstanding = Decimal("0.00")
    tot_unalloc_credits = Decimal("0.00")
    tot_unalloc_advances = Decimal("0.00")

    for code in sorted(debtor_accounts):
        info = debtor_accounts[code]
        lc: Decimal = info["marg_balance"]
        bc: Decimal = account_bill_pos.get(code, Decimal("0.00"))
        kc: Decimal = account_bill_credits.get(code, Decimal("0.00"))
        ac: Decimal = unalloc_adv_by_acc.get(code, Decimal("0.00"))
        jc: Decimal = Decimal("0.00")

        # Note: in debtor convention, credits Kc reduce closing balance Lc (Lc = Bc - Kc - Ac => Rc = Lc - Bc + Kc + Ac)
        rc = (lc - bc + kc + ac - jc).quantize(CENT, rounding=ROUND_HALF_UP)

        bmap = account_buckets.get(code, {})
        has_q = code in account_has_quarantine
        if not info["ledger_passed"] or has_q:
            r_status = "Incomplete source"
            risk_eligible = 0
        elif abs(rc) <= BILL_RECON_TOLERANCE:
            r_status = "Reconciled"
            risk_eligible = 1
        else:
            r_status = "Mismatch"
            risk_eligible = 0
            root_note = (
                "Debtor account posted in C6z e-commerce ledger without pendings.csv bill-by-bill records."
                if info["account_group"] == "C6z" and bc == Decimal("0.00")
                else f"Ledger {lc:.2f} vs Open Bills {bc:.2f} - Unallocated Credits {kc:.2f} = Diff {rc:.2f} (exceeds ₹{BILL_RECON_TOLERANCE:.2f} tolerance)."
            )
            exceptions.append(
                {
                    "account_code": code,
                    "account_name": info["account_name"],
                    "account_group": info["account_group"],
                    "exception_scope": "Customer Reconciliation",
                    "exception_type": "Ledger Closing vs Bill-wise Balance Mismatch",
                    "difference_amount": float(rc),
                    "details": root_note,
                }
            )

        if r_status == "Reconciled":
            reconciled_accounts += 1
        else:
            exception_accounts += 1

        tot_debtor_ledger += lc
        tot_bill_outstanding += bc
        tot_unalloc_credits += kc
        tot_unalloc_advances += ac

        c_limit = float(info["credit_limit"])
        util_pct = round(float(lc) / c_limit * 100.0, 1) if c_limit > 0 else None
        lags = payment_lags_by_acc.get(code, [])
        pay_events = len(lags)
        if pay_events > 0:
            lag_s = pd.Series(lags, dtype=float)
            avg_lag = round(float(lag_s.mean()), 1)
            med_lag = round(float(lag_s.median()), 1)
            punct_pct = round(float((lag_s <= 30).mean() * 100.0), 1)
        else:
            avg_lag = None
            med_lag = None
            punct_pct = None

        b_not_due = float(bmap.get("Not due", Decimal("0.00")))
        b_cur = float(bmap.get("Current", Decimal("0.00")))
        b_30 = float(bmap.get("1-30 days", Decimal("0.00")))
        b_60 = float(bmap.get("31-60 days", Decimal("0.00")))
        b_90 = float(bmap.get("61-90 days", Decimal("0.00")))
        b_90p = float(bmap.get("90+ days", Decimal("0.00")))

        score_val, score_band = compute_customer_financial_risk_score(
            reconciliation_status=r_status,
            ledger_closing=float(lc),
            open_bill_outstanding=float(bc),
            bucket_1_30=b_30,
            bucket_31_60=b_60,
            bucket_61_90=b_90,
            bucket_90_plus=b_90p,
            payment_punctuality_pct=punct_pct,
            credit_utilization_pct=util_pct,
            broken_commitments_count=0,
        )

        customer_metrics.append(
            {
                "account_code": code,
                "account_name": info["account_name"],
                "account_group": info["account_group"],
                "control_category": info["control_category"],
                "excluded_from_customer_ci": 1 if code in EXCLUDED else 0,
                "ledger_opening": float(info["opening"]),
                "ledger_debits": float(info["debits"]),
                "ledger_credits": float(info["credits"]),
                "ledger_closing": float(lc),
                "open_bill_outstanding": float(bc),
                "unallocated_advances": float(ac),
                "unallocated_credits": float(kc),
                "other_adjustments": float(jc),
                "reconciliation_diff": float(rc),
                "bucket_not_due": b_not_due,
                "bucket_current": b_cur,
                "bucket_1_30": b_30,
                "bucket_31_60": b_60,
                "bucket_61_90": b_90,
                "bucket_90_plus": b_90p,
                "reconciliation_status": r_status,
                "financial_risk_eligible": risk_eligible,
                "credit_limit": c_limit,
                "credit_utilization_pct": util_pct,
                "avg_days_to_pay": avg_lag,
                "median_days_to_pay": med_lag,
                "payment_events": pay_events,
                "payment_punctuality_pct": punct_pct,
                "broken_commitments_count": 0,
                "financial_risk_score": score_val,
                "financial_risk_band": score_band,
            }
        )

    run_status = (
        "Reconciled"
        if exception_accounts == 0
        else ("Reconciled with exceptions" if reconciled_accounts > 0 else "Failed")
    )

    return {
        "source_file": source_file,
        "source_sha256": sha256,
        "snapshot_key": snapshot_key,
        "reporting_date": rep_date_str,
        "method_version": RECON_METHOD_VERSION,
        "tolerance_rs": float(BILL_RECON_TOLERANCE),
        "debtor_account_count": len(debtor_accounts),
        "reconciled_accounts": reconciled_accounts,
        "exception_accounts": exception_accounts,
        "total_debtor_ledger": float(tot_debtor_ledger.quantize(CENT, rounding=ROUND_HALF_UP)),
        "total_bill_outstanding": float(tot_bill_outstanding.quantize(CENT, rounding=ROUND_HALF_UP)),
        "total_unallocated_credits": float(tot_unalloc_credits.quantize(CENT, rounding=ROUND_HALF_UP)),
        "total_unallocated_advances": float(tot_unalloc_advances.quantize(CENT, rounding=ROUND_HALF_UP)),
        "quarantined_pending_rows": quarantined_count,
        "status": run_status,
        "account_controls": account_controls,
        "open_items": open_items,
        "adjustments": adjustments,
        "allocations": allocations,
        "exceptions": exceptions,
        "customer_metrics": customer_metrics,
    }


def save_financial_reconciliation_run(
    con: sqlite3.Connection,
    recon: dict,
    *,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Persist an immutable accounting reconciliation run (rejecting exact duplicate source+date)."""
    acting_user = require_permission(con, acting_user_id, "upload_snapshot")
    eff_actor = (actor or acting_user["username"]).strip()

    dup = con.execute(
        "SELECT run_id FROM financial_reconciliation_runs WHERE source_sha256=? AND reporting_date=?",
        (recon["source_sha256"], recon["reporting_date"]),
    ).fetchone()
    if dup is not None:
        raise ValueError(
            f"Duplicate accounting reconciliation source already recorded for {recon['reporting_date']}."
        )

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO financial_reconciliation_runs
           (run_at, run_by, snapshot_key, source_file, source_sha256, reporting_date,
            method_version, tolerance_rs, debtor_account_count, reconciled_accounts,
            exception_accounts, total_debtor_ledger, total_bill_outstanding,
            total_unallocated_credits, total_unallocated_advances, quarantined_pending_rows,
            status, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            now,
            eff_actor,
            recon.get("snapshot_key"),
            recon["source_file"],
            recon["source_sha256"],
            recon["reporting_date"],
            recon["method_version"],
            recon["tolerance_rs"],
            recon["debtor_account_count"],
            recon["reconciled_accounts"],
            recon["exception_accounts"],
            recon["total_debtor_ledger"],
            recon["total_bill_outstanding"],
            recon["total_unallocated_credits"],
            recon["total_unallocated_advances"],
            recon["quarantined_pending_rows"],
            recon["status"],
            None,
        ),
    )
    run_id = int(cur.lastrowid)

    if recon["account_controls"]:
        con.executemany(
            """INSERT INTO financial_account_controls
               (run_id, account_code, account_name, account_group, account_group_desc,
                control_category, opening_balance, ledger_debits, ledger_credits,
                calculated_closing, marg_order_balance, ledger_difference, ledger_control_passed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["account_name"],
                    r["account_group"],
                    r["account_group_desc"],
                    r["control_category"],
                    r["opening_balance"],
                    r["ledger_debits"],
                    r["ledger_credits"],
                    r["calculated_closing"],
                    r["marg_order_balance"],
                    r["ledger_difference"],
                    r["ledger_control_passed"],
                )
                for r in recon["account_controls"]
            ],
        )

    if recon["open_items"]:
        con.executemany(
            """INSERT INTO financial_open_items
               (run_id, account_code, account_name, account_group, bill_identity, vcn,
                voucher, invtype, invoice_date, due_date, original_amount,
                outstanding_balance, overdue_days, ageing_bucket, item_classification,
                quarantine_reason, snapshot_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["account_name"],
                    r["account_group"],
                    r["bill_identity"],
                    r["vcn"],
                    r["voucher"],
                    r["invtype"],
                    r["invoice_date"],
                    r["due_date"],
                    r["original_amount"],
                    r["outstanding_balance"],
                    r["overdue_days"],
                    r["ageing_bucket"],
                    r["item_classification"],
                    r["quarantine_reason"],
                    r["snapshot_key"],
                )
                for r in recon["open_items"]
            ],
        )

    if recon["adjustments"]:
        con.executemany(
            """INSERT INTO financial_adjustments
               (run_id, account_code, voucher, vcn, tx_date, book_code, tx_type,
                classification, signed_amount, allocated_amount, unallocated_amount,
                source_file, reconciliation_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["voucher"],
                    r["vcn"],
                    r["tx_date"],
                    r["book_code"],
                    r["tx_type"],
                    r["classification"],
                    r["signed_amount"],
                    r["allocated_amount"],
                    r["unallocated_amount"],
                    r["source_file"],
                    r["reconciliation_status"],
                )
                for r in recon["adjustments"]
            ],
        )

    if recon["allocations"]:
        con.executemany(
            """INSERT INTO financial_allocations
               (run_id, account_code, voucher, adj_voucher, vcn, tx_date,
                allocation_type, allocated_amount, source_file, is_reversed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["voucher"],
                    r["adj_voucher"],
                    r["vcn"],
                    r["tx_date"],
                    r["allocation_type"],
                    r["allocated_amount"],
                    r["source_file"],
                    r["is_reversed"],
                )
                for r in recon["allocations"]
            ],
        )

    if recon["exceptions"]:
        con.executemany(
            """INSERT INTO financial_reconciliation_exceptions
               (run_id, account_code, account_name, account_group, exception_scope,
                exception_type, difference_amount, details)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["account_name"],
                    r["account_group"],
                    r["exception_scope"],
                    r["exception_type"],
                    r["difference_amount"],
                    r["details"],
                )
                for r in recon["exceptions"]
            ],
        )

    if recon["customer_metrics"]:
        con.executemany(
            """INSERT INTO financial_customer_metrics
               (run_id, account_code, account_name, account_group, control_category,
                excluded_from_customer_ci, ledger_opening, ledger_debits, ledger_credits,
                ledger_closing, open_bill_outstanding, unallocated_advances,
                unallocated_credits, other_adjustments, reconciliation_diff,
                bucket_not_due, bucket_current, bucket_1_30, bucket_31_60,
                bucket_61_90, bucket_90_plus, reconciliation_status, financial_risk_eligible,
                credit_limit, credit_utilization_pct, avg_days_to_pay, median_days_to_pay,
                payment_events, payment_punctuality_pct, broken_commitments_count,
                financial_risk_score, financial_risk_band)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    r["account_code"],
                    r["account_name"],
                    r["account_group"],
                    r["control_category"],
                    r["excluded_from_customer_ci"],
                    r["ledger_opening"],
                    r["ledger_debits"],
                    r["ledger_credits"],
                    r["ledger_closing"],
                    r["open_bill_outstanding"],
                    r["unallocated_advances"],
                    r["unallocated_credits"],
                    r["other_adjustments"],
                    r["reconciliation_diff"],
                    r["bucket_not_due"],
                    r["bucket_current"],
                    r["bucket_1_30"],
                    r["bucket_31_60"],
                    r["bucket_61_90"],
                    r["bucket_90_plus"],
                    r["reconciliation_status"],
                    r["financial_risk_eligible"],
                    r.get("credit_limit", 0.0),
                    r.get("credit_utilization_pct"),
                    r.get("avg_days_to_pay"),
                    r.get("median_days_to_pay"),
                    r.get("payment_events", 0),
                    r.get("payment_punctuality_pct"),
                    r.get("broken_commitments_count", 0),
                    r.get("financial_risk_score"),
                    r.get("financial_risk_band"),
                )
                for r in recon["customer_metrics"]
            ],
        )

    log_audit_event(
        con,
        actor=eff_actor,
        action="financial_reconciliation_run",
        entity_type="financial_reconciliation_runs",
        entity_id=str(run_id),
        details={
            "source_file": recon["source_file"],
            "reporting_date": recon["reporting_date"],
            "debtor_account_count": recon["debtor_account_count"],
            "reconciled_accounts": recon["reconciled_accounts"],
            "exception_accounts": recon["exception_accounts"],
            "status": recon["status"],
        },
    )
    con.commit()
    return run_id


def _recompute_customer_row(con: sqlite3.Connection, run_id: int, account_code: str) -> None:
    """Recompute customer reconciliation difference, status, and verified financial score."""
    row = con.execute(
        """SELECT ledger_closing, other_adjustments, credit_limit, payment_punctuality_pct
           FROM financial_customer_metrics
           WHERE run_id=? AND account_code=?""",
        (int(run_id), account_code),
    ).fetchone()
    if row is None:
        return
    lc = _dec(row[0])
    jc = _dec(row[1])
    c_limit = float(row[2] or 0.0)
    punct_pct = float(row[3]) if row[3] is not None else None

    bills = con.execute(
        """SELECT outstanding_balance, item_classification, ageing_bucket
           FROM financial_open_items
           WHERE run_id=? AND account_code=?""",
        (int(run_id), account_code),
    ).fetchall()
    bc = Decimal("0.00")
    kc = Decimal("0.00")
    bmap = {b: Decimal("0.00") for b in AGEING_BUCKETS}
    has_q = False
    for bal_v, cls_v, buck_v in bills:
        d_bal = _dec(bal_v)
        if cls_v == "Quarantined":
            has_q = True
        elif cls_v == "Open Bill" and d_bal > Decimal("0.00"):
            bc += d_bal
            if buck_v in bmap:
                bmap[buck_v] += d_bal
        elif cls_v == "Unallocated Credit":
            kc += abs(d_bal)

    adjs = con.execute(
        """SELECT unallocated_amount, classification
           FROM financial_adjustments
           WHERE run_id=? AND account_code=?""",
        (int(run_id), account_code),
    ).fetchall()
    ac = sum(
        (_dec(a[0]) for a in adjs if "Advance" in str(a[1])),
        Decimal("0.00"),
    )
    broken_cnt = int(
        con.execute(
            "SELECT COUNT(*) FROM collection_commitments WHERE account_code=? AND status='Broken'",
            (account_code,),
        ).fetchone()[0]
    )

    rc = (lc - bc + kc + ac - jc).quantize(CENT, rounding=ROUND_HALF_UP)
    if has_q:
        status, elig = "Incomplete source", 0
    elif abs(rc) <= BILL_RECON_TOLERANCE:
        status, elig = "Reconciled", 1
    else:
        status, elig = "Mismatch", 0

    util_pct = round(float(lc) / c_limit * 100.0, 1) if c_limit > 0 else None
    score_val, score_band = compute_customer_financial_risk_score(
        reconciliation_status=status,
        ledger_closing=float(lc),
        open_bill_outstanding=float(bc),
        bucket_1_30=float(bmap["1-30 days"]),
        bucket_31_60=float(bmap["31-60 days"]),
        bucket_61_90=float(bmap["61-90 days"]),
        bucket_90_plus=float(bmap["90+ days"]),
        payment_punctuality_pct=punct_pct,
        credit_utilization_pct=util_pct,
        broken_commitments_count=broken_cnt,
    )

    con.execute(
        """UPDATE financial_customer_metrics
           SET open_bill_outstanding=?, unallocated_advances=?, unallocated_credits=?,
               reconciliation_diff=?, bucket_not_due=?, bucket_current=?, bucket_1_30=?,
               bucket_31_60=?, bucket_61_90=?, bucket_90_plus=?,
               reconciliation_status=?, financial_risk_eligible=?,
               credit_utilization_pct=?, broken_commitments_count=?,
               financial_risk_score=?, financial_risk_band=?
           WHERE run_id=? AND account_code=?""",
        (
            float(bc),
            float(ac),
            float(kc),
            float(rc),
            float(bmap["Not due"]),
            float(bmap["Current"]),
            float(bmap["1-30 days"]),
            float(bmap["31-60 days"]),
            float(bmap["61-90 days"]),
            float(bmap["90+ days"]),
            status,
            elig,
            util_pct,
            broken_cnt,
            score_val,
            score_band,
            int(run_id),
            account_code,
        ),
    )


def allocate_receipt_to_invoice(
    con: sqlite3.Connection,
    *,
    run_id: int,
    item_id: int,
    voucher: str,
    amount: float,
    tx_date: str,
    allocation_type: str = "Receipt allocated to invoice",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Apply a verified receipt or credit note allocation to a specific open bill (FIN-07 / FIN-09)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    row = con.execute(
        "SELECT account_code, voucher, outstanding_balance FROM financial_open_items WHERE run_id=? AND item_id=?",
        (int(run_id), int(item_id)),
    ).fetchone()
    if row is None:
        raise ValueError("Target open bill not found in reconciliation run.")

    account_code, target_voucher, cur_bal_v = row
    cur_bal = _dec(cur_bal_v)
    alloc_dec = _dec(amount)
    if alloc_dec <= Decimal("0.00") or alloc_dec > cur_bal:
        raise ValueError(f"Allocation amount ({alloc_dec:.2f}) must be positive and <= {cur_bal:.2f}.")

    new_bal = (cur_bal - alloc_dec).quantize(CENT, rounding=ROUND_HALF_UP)
    con.execute(
        "UPDATE financial_open_items SET outstanding_balance=? WHERE item_id=?",
        (float(new_bal), int(item_id)),
    )
    if allocation_type.lower().startswith("credit"):
        # Credit note reduces both bill control and verified ledger control
        con.execute(
            """UPDATE financial_customer_metrics
               SET ledger_closing = ROUND(ledger_closing - ?, 2),
                   ledger_credits = ROUND(ledger_credits + ?, 2)
               WHERE run_id=? AND account_code=?""",
            (float(alloc_dec), float(alloc_dec), int(run_id), account_code),
        )
    else:
        # Customer receipt reduces verified ledger closing balance
        con.execute(
            """UPDATE financial_customer_metrics
               SET ledger_closing = ROUND(ledger_closing - ?, 2),
                   ledger_credits = ROUND(ledger_credits + ?, 2)
               WHERE run_id=? AND account_code=?""",
            (float(alloc_dec), float(alloc_dec), int(run_id), account_code),
        )

    cur = con.execute(
        """INSERT INTO financial_allocations
           (run_id, account_code, voucher, adj_voucher, vcn, tx_date,
            allocation_type, allocated_amount, source_file, is_reversed)
           VALUES (?, ?, ?, ?, '', ?, ?, ?, 'manual_reconciled', 0)""",
        (
            int(run_id),
            account_code,
            voucher.strip(),
            str(target_voucher or item_id),
            tx_date,
            allocation_type,
            float(alloc_dec),
        ),
    )
    alloc_id = int(cur.lastrowid)
    _recompute_customer_row(con, int(run_id), account_code)
    log_audit_event(
        con,
        actor=eff_actor,
        action="financial_allocation_applied",
        entity_type="financial_allocations",
        entity_id=str(alloc_id),
        details={"run_id": int(run_id), "account_code": account_code, "amount": float(alloc_dec), "type": allocation_type},
    )
    con.commit()
    return alloc_id


def record_unallocated_advance(
    con: sqlite3.Connection,
    *,
    run_id: int,
    account_code: str,
    voucher: str,
    amount: float,
    tx_date: str,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Record an unallocated customer advance updating customer credit control (FIN-08)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    adv_dec = _dec(amount)
    if adv_dec <= Decimal("0.00"):
        raise ValueError("Advance amount must be positive.")

    con.execute(
        """UPDATE financial_customer_metrics
           SET ledger_closing = ROUND(ledger_closing - ?, 2),
               ledger_credits = ROUND(ledger_credits + ?, 2)
           WHERE run_id=? AND account_code=?""",
        (float(adv_dec), float(adv_dec), int(run_id), account_code),
    )
    cur = con.execute(
        """INSERT INTO financial_adjustments
           (run_id, account_code, voucher, vcn, tx_date, book_code, tx_type,
            classification, signed_amount, allocated_amount, unallocated_amount,
            source_file, reconciliation_status)
           VALUES (?, ?, ?, '', ?, 'R', 'N', 'Advance recorded', ?, 0.0, ?, 'manual_reconciled', 'Pending adjustment')""",
        (int(run_id), account_code, voucher.strip(), tx_date, float(-adv_dec), float(adv_dec)),
    )
    adj_id = int(cur.lastrowid)
    _recompute_customer_row(con, int(run_id), account_code)
    log_audit_event(
        con,
        actor=eff_actor,
        action="financial_advance_recorded",
        entity_type="financial_adjustments",
        entity_id=str(adj_id),
        details={"run_id": int(run_id), "account_code": account_code, "advance": float(adv_dec)},
    )
    con.commit()
    return adj_id


def reverse_receipt_allocation(
    con: sqlite3.Connection,
    *,
    run_id: int,
    alloc_id: int,
    reason: str = "Receipt reversed",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Reverse an earlier receipt allocation while preserving immutable audit history (FIN-10)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    row = con.execute(
        """SELECT account_code, voucher, adj_voucher, allocated_amount, is_reversed
           FROM financial_allocations
           WHERE run_id=? AND alloc_id=?""",
        (int(run_id), int(alloc_id)),
    ).fetchone()
    if row is None:
        raise ValueError("Allocation record not found.")
    account_code, voucher, adj_voucher, amt_v, is_rev = row
    if int(is_rev) == 1:
        raise ValueError("Allocation is already reversed.")
    amt_dec = _dec(amt_v)

    con.execute("UPDATE financial_allocations SET is_reversed=1 WHERE alloc_id=?", (int(alloc_id),))
    con.execute(
        """UPDATE financial_open_items
           SET outstanding_balance = ROUND(outstanding_balance + ?, 2)
           WHERE run_id=? AND account_code=? AND voucher=?""",
        (float(amt_dec), int(run_id), account_code, str(adj_voucher)),
    )
    con.execute(
        """UPDATE financial_customer_metrics
           SET ledger_closing = ROUND(ledger_closing + ?, 2),
               ledger_debits = ROUND(ledger_debits + ?, 2)
           WHERE run_id=? AND account_code=?""",
        (float(amt_dec), float(amt_dec), int(run_id), account_code),
    )
    con.execute(
        """INSERT INTO financial_allocations
           (run_id, account_code, voucher, adj_voucher, vcn, tx_date,
            allocation_type, allocated_amount, source_file, is_reversed)
           VALUES (?, ?, ?, ?, '', ?, ?, ?, 'reversal_entry', 0)""",
        (
            int(run_id),
            account_code,
            f"REV-{voucher}",
            str(adj_voucher),
            datetime.now().strftime("%Y-%m-%d"),
            f"Reversal: {reason}",
            float(-amt_dec),
        ),
    )
    _recompute_customer_row(con, int(run_id), account_code)
    log_audit_event(
        con,
        actor=eff_actor,
        action="financial_allocation_reversed",
        entity_type="financial_allocations",
        entity_id=str(alloc_id),
        details={"run_id": int(run_id), "account_code": account_code, "amount": float(amt_dec), "reason": reason},
    )
    con.commit()


def load_financial_reconciliation_runs(con: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT run_id, run_at, run_by, reporting_date, source_file, snapshot_key,
                  method_version, debtor_account_count, reconciled_accounts,
                  exception_accounts, total_debtor_ledger, total_bill_outstanding,
                  total_unallocated_credits, total_unallocated_advances,
                  quarantined_pending_rows, status, source_sha256
           FROM financial_reconciliation_runs
           ORDER BY reporting_date DESC, run_id DESC""",
        con,
    )


def load_financial_customer_metrics(
    con: sqlite3.Connection, run_id: int | None = None
) -> pd.DataFrame:
    if run_id is None:
        row = con.execute(
            "SELECT run_id FROM financial_reconciliation_runs ORDER BY reporting_date DESC, run_id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return pd.DataFrame()
        run_id = int(row[0])
    return pd.read_sql_query(
        """SELECT account_code, account_name, account_group, control_category,
                  excluded_from_customer_ci, ledger_opening, ledger_debits, ledger_credits,
                  ledger_closing, open_bill_outstanding, unallocated_advances,
                  unallocated_credits, other_adjustments, reconciliation_diff,
                  bucket_not_due, bucket_current, bucket_1_30, bucket_31_60,
                  bucket_61_90, bucket_90_plus, reconciliation_status,
                  financial_risk_eligible, credit_limit, credit_utilization_pct,
                  avg_days_to_pay, median_days_to_pay, payment_events,
                  payment_punctuality_pct, broken_commitments_count,
                  financial_risk_score, financial_risk_band
           FROM financial_customer_metrics
           WHERE run_id = ?
           ORDER BY ledger_closing DESC""",
        con,
        params=(int(run_id),),
    )


def load_financial_open_items(con: sqlite3.Connection, run_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT item_id, account_code, account_name, account_group, bill_identity, vcn,
                  voucher, invtype, invoice_date, due_date, original_amount,
                  outstanding_balance, overdue_days, ageing_bucket, item_classification,
                  quarantine_reason
           FROM financial_open_items
           WHERE run_id = ?
           ORDER BY overdue_days DESC, outstanding_balance DESC""",
        con,
        params=(int(run_id),),
    )


def load_financial_exceptions(con: sqlite3.Connection, run_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT exc_id, account_code, account_name, account_group,
                  exception_scope, exception_type, difference_amount, details
           FROM financial_reconciliation_exceptions
           WHERE run_id = ?
           ORDER BY ABS(difference_amount) DESC, exc_id""",
        con,
        params=(int(run_id),),
    )


def load_financial_allocations(con: sqlite3.Connection, run_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT alloc_id, account_code, voucher, adj_voucher, vcn, tx_date,
                  allocation_type, allocated_amount, source_file, is_reversed
           FROM financial_allocations
           WHERE run_id = ?
           ORDER BY alloc_id DESC""",
        con,
        params=(int(run_id),),
    )


COMMITMENT_STATUSES = ("Open", "Fulfilled", "Broken", "Rescheduled", "Cancelled")


def refresh_financial_risk_scores_for_run(
    con: sqlite3.Connection, run_id: int
) -> None:
    """Recalculate verified financial risk scores across all accounts in a run."""
    rows = con.execute(
        "SELECT account_code FROM financial_customer_metrics WHERE run_id=?",
        (int(run_id),),
    ).fetchall()
    for (acc,) in rows:
        _recompute_customer_row(con, int(run_id), str(acc))
    con.commit()


def create_collection_commitment(
    con: sqlite3.Connection,
    *,
    account_code: str,
    account_name: str,
    promised_date: str,
    promised_amount: float,
    assigned_rep: str = "",
    notes: str = "",
    run_id: int | None = None,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Record a collection commitment (promise-to-pay) for a customer debtor account."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    if float(promised_amount) <= 0:
        raise ValueError("Promised collection amount (₹) must be positive.")

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO collection_commitments
           (run_id, account_code, account_name, promised_date, promised_amount,
            status, actual_received_amount, actual_received_date, assigned_rep,
            notes, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 'Open', 0.0, NULL, ?, ?, ?, ?, ?)""",
        (
            int(run_id) if run_id is not None else None,
            account_code.strip(),
            account_name.strip(),
            promised_date,
            float(promised_amount),
            assigned_rep.strip(),
            notes.strip(),
            eff_actor,
            now,
            now,
        ),
    )
    cid = int(cur.lastrowid)
    log_audit_event(
        con,
        actor=eff_actor,
        action="collection_commitment_created",
        entity_type="collection_commitments",
        entity_id=str(cid),
        details={"account_code": account_code.strip(), "promised_date": promised_date, "amount": float(promised_amount)},
    )
    con.commit()
    return cid


def update_collection_commitment(
    con: sqlite3.Connection,
    *,
    commitment_id: int,
    status: str,
    actual_received_amount: float = 0.0,
    actual_received_date: str | None = None,
    notes: str = "",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Update a collection commitment and refresh verified financial scores if linked."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    if status not in COMMITMENT_STATUSES:
        raise ValueError(f"Unsupported commitment status: {status}")

    row = con.execute(
        "SELECT account_code, run_id FROM collection_commitments WHERE commitment_id=?",
        (int(commitment_id),),
    ).fetchone()
    if row is None:
        raise ValueError("Collection commitment record not found.")
    account_code, linked_run_id = row

    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """UPDATE collection_commitments
           SET status=?, actual_received_amount=?, actual_received_date=?,
               notes=?, updated_at=?
           WHERE commitment_id=?""",
        (
            status,
            float(max(0.0, actual_received_amount)),
            actual_received_date,
            notes.strip(),
            now,
            int(commitment_id),
        ),
    )
    log_audit_event(
        con,
        actor=eff_actor,
        action="collection_commitment_updated",
        entity_type="collection_commitments",
        entity_id=str(commitment_id),
        details={"status": status, "actual_received_amount": float(actual_received_amount)},
    )
    if linked_run_id is not None:
        _recompute_customer_row(con, int(linked_run_id), str(account_code))
    con.commit()


def evaluate_overdue_commitments(
    con: sqlite3.Connection,
    *,
    as_of_date: str,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Mark overdue 'Open' commitments prior to as_of_date as 'Broken' and refresh scores."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = (actor or acting_user["username"]).strip()
    rows = con.execute(
        "SELECT commitment_id, account_code, run_id FROM collection_commitments WHERE status='Open' AND promised_date < ?",
        (as_of_date,),
    ).fetchall()
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    touched: set[tuple[int, str]] = set()
    for cid, acc, r_id in rows:
        con.execute(
            "UPDATE collection_commitments SET status='Broken', updated_at=? WHERE commitment_id=?",
            (now, int(cid)),
        )
        updated += 1
        if r_id is not None:
            touched.add((int(r_id), str(acc)))
    for r_id, acc in touched:
        _recompute_customer_row(con, r_id, acc)
    if updated:
        log_audit_event(
            con,
            actor=eff_actor,
            action="commitments_evaluated_broken",
            entity_type="collection_commitments",
            entity_id=as_of_date,
            details={"marked_broken": updated},
        )
    con.commit()
    return updated


def load_collection_commitments(con: sqlite3.Connection) -> pd.DataFrame:
    """Load persisted customer collection commitments ordered by due date."""
    return pd.read_sql_query(
        """SELECT commitment_id, run_id, account_code, account_name, promised_date,
                  promised_amount, status, actual_received_amount, actual_received_date,
                  assigned_rep, notes, created_by, updated_at
           FROM collection_commitments
           ORDER BY promised_date ASC, commitment_id DESC""",
        con,
    )


def load_financial_account_controls(con: sqlite3.Connection, run_id: int) -> pd.DataFrame:
    """Load opening, debit, credit, closing, and ledger-control validation rows for run_id."""
    df = pd.read_sql_query(
        """SELECT account_code, account_name, account_group, account_group_desc, control_category,
                  opening_balance, ledger_debits, ledger_credits, calculated_closing,
                  marg_order_balance, ledger_difference, ledger_control_passed
           FROM financial_account_controls WHERE run_id=? ORDER BY account_code""",
        con,
        params=(int(run_id),),
    )
    for col in ("opening_balance", "ledger_debits", "ledger_credits", "calculated_closing", "marg_order_balance", "ledger_difference"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    return df


COLLECTION_EFFICIENCY_BASES = (
    "Opening outstanding",
    "Opening + Period debits",
    "Period dues (overdue + current)",
)


def compute_collection_action_summary(
    *,
    metrics_df: pd.DataFrame,
    account_controls_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    assignments_df: pd.DataFrame | None = None,
    period_sales: float = 0.0,
    collection_base_mode: str = "Opening + Period debits",
    cfg: dict | None = None,
) -> dict[str, Any]:
    """
    Compute Phase 5 Collection Action Centre efficiency metrics, prioritization queue, and rep summary.
    Strictly gates validated collection efficiency when zero accounts reconcile (P5-01..P5-19).
    """
    if metrics_df is None or metrics_df.empty:
        return {
            "validated_available": False,
            "block_reason": "No reconciled customer metrics available.",
            "collection_efficiency_pct": None,
            "collection_to_sales_pct": None,
            "collection_base_mode": collection_base_mode,
            "collection_base_amount": 0.0,
            "total_collections": 0.0,
            "action_queue": pd.DataFrame(),
            "rep_summary": pd.DataFrame(),
        }

    reconciled = metrics_df[metrics_df["reconciliation_status"] == "Reconciled"].copy()
    if reconciled.empty:
        return {
            "validated_available": False,
            "block_reason": "Validation gate active: zero debtor accounts passed ledger & bill-wise reconciliation (P5-02).",
            "collection_efficiency_pct": None,
            "collection_to_sales_pct": None,
            "collection_base_mode": collection_base_mode,
            "collection_base_amount": 0.0,
            "total_collections": 0.0,
            "action_queue": pd.DataFrame(),
            "rep_summary": pd.DataFrame(),
        }

    coll_cfg = (cfg or {}).get("collections", {})
    crit_overdue = float(coll_cfg.get("critical_overdue_threshold", 75000.0))
    high_overdue = float(coll_cfg.get("high_overdue_threshold", 25000.0))

    rec_codes = set(reconciled["account_code"].astype(str).tolist())
    ctrl = (
        account_controls_df[account_controls_df["account_code"].astype(str).isin(rec_codes)].copy()
        if account_controls_df is not None and not account_controls_df.empty
        else pd.DataFrame()
    )

    total_collections = float(ctrl["ledger_credits"].sum()) if not ctrl.empty else 0.0
    opening_pos = float(ctrl[ctrl["opening_balance"] > 0]["opening_balance"].sum()) if not ctrl.empty else 0.0
    debits_sum = float(ctrl["ledger_debits"].sum()) if not ctrl.empty else 0.0
    period_dues = float(
        (
            reconciled["bucket_current"]
            + reconciled["bucket_1_30"]
            + reconciled["bucket_31_60"]
            + reconciled["bucket_61_90"]
            + reconciled["bucket_90_plus"]
        ).sum()
    )

    if collection_base_mode == "Opening outstanding":
        base_amt = opening_pos
    elif collection_base_mode == "Period dues (overdue + current)":
        base_amt = period_dues
    else:
        base_amt = opening_pos + debits_sum

    coll_eff = round(total_collections / base_amt * 100.0, 1) if base_amt > 0 else None
    coll_vs_sales = round(total_collections / float(period_sales) * 100.0, 1) if period_sales > 0 else None

    rep_map: dict[str, str] = {}
    if assignments_df is not None and not assignments_df.empty:
        for _, r in assignments_df.iterrows():
            cc = str(r.get("customer_code", "")).strip()
            rp = str(r.get("assigned_rep", "")).strip()
            if cc and rp:
                rep_map[cc] = rp

    next_comm_map: dict[str, tuple[str, float]] = {}
    if commitments_df is not None and not commitments_df.empty:
        open_c = commitments_df[commitments_df["status"] == "Open"].sort_values("promised_date")
        for _, cr in open_c.iterrows():
            ac = str(cr["account_code"])
            if ac not in next_comm_map:
                next_comm_map[ac] = (str(cr["promised_date"]), float(cr["promised_amount"]))

    ctrl_coll_map = (
        dict(zip(ctrl["account_code"].astype(str), ctrl["ledger_credits"].astype(float)))
        if not ctrl.empty
        else {}
    )

    q_rows: list[dict[str, Any]] = []
    for _, mr in metrics_df.iterrows():
        ac = str(mr["account_code"])
        st_rec = str(mr["reconciliation_status"])
        ov_amt = float(
            float(mr["bucket_1_30"])
            + float(mr["bucket_31_60"])
            + float(mr["bucket_61_90"])
            + float(mr["bucket_90_plus"])
        )
        broken_cnt = int(mr.get("broken_commitments_count") or 0)
        b90 = float(mr["bucket_90_plus"])

        if st_rec != "Reconciled":
            prio = "Review"
            next_act = f"Resolve {st_rec} exception before collection escalation"
        elif (b90 > 0 and ov_amt >= high_overdue) or ov_amt >= crit_overdue or broken_cnt > 0:
            prio = "Critical"
            next_act = "Priority payment follow-up & commitment review"
        elif ov_amt >= high_overdue:
            prio = "High"
            next_act = "Schedule overdue bill follow-up call"
        elif ov_amt > 0:
            prio = "Medium"
            next_act = "Confirm upcoming bill settlement schedule"
        else:
            prio = "Normal"
            next_act = "No overdue balance"

        nc = next_comm_map.get(ac)
        q_rows.append(
            {
                "account_code": ac,
                "account_name": str(mr["account_name"]),
                "reconciliation_status": st_rec,
                "ledger_closing": float(mr["ledger_closing"]),
                "not_due": float(mr["bucket_not_due"]),
                "overdue_total": round(ov_amt, 2),
                "bucket_1_30": float(mr["bucket_1_30"]),
                "bucket_31_60": float(mr["bucket_31_60"]),
                "bucket_61_90": float(mr["bucket_61_90"]),
                "bucket_90_plus": b90,
                "collections_in_period": round(ctrl_coll_map.get(ac, 0.0), 2),
                "next_commitment_date": nc[0] if nc else "",
                "next_commitment_amount": nc[1] if nc else 0.0,
                "broken_commitments": broken_cnt,
                "responsible_rep": rep_map.get(ac, "Unassigned"),
                "collection_priority": prio,
                "next_action": next_act,
            }
        )

    queue_df = pd.DataFrame(q_rows)
    prio_rank = {"Review": 0, "Critical": 1, "High": 2, "Medium": 3, "Normal": 4}
    if not queue_df.empty:
        queue_df["_p"] = queue_df["collection_priority"].map(prio_rank).fillna(5)
        queue_df = (
            queue_df.sort_values(["_p", "overdue_total"], ascending=[True, False])
            .drop(columns=["_p"])
            .reset_index(drop=True)
        )

    rep_summary = (
        queue_df[queue_df["reconciliation_status"] == "Reconciled"]
        .groupby("responsible_rep", as_index=False)
        .agg(
            accounts=("account_code", "count"),
            ledger_closing=("ledger_closing", "sum"),
            overdue_total=("overdue_total", "sum"),
            collections_in_period=("collections_in_period", "sum"),
            broken_commitments=("broken_commitments", "sum"),
        )
        .sort_values("overdue_total", ascending=False)
        if not queue_df.empty
        else pd.DataFrame()
    )

    return {
        "validated_available": True,
        "block_reason": None,
        "collection_efficiency_pct": coll_eff,
        "collection_to_sales_pct": coll_vs_sales,
        "collection_base_mode": collection_base_mode,
        "collection_base_amount": round(base_amt, 2),
        "total_collections": round(total_collections, 2),
        "action_queue": queue_df,
        "rep_summary": rep_summary,
    }

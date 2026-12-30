"""Tests for outgoing payments made by Aaradhya Pharmaceuticals to other parties."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from core.party_payments import (
    extract_party_payments_from_zip_bytes,
    summarize_filtered_party_payments,
)


def _build_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_extract_party_payments_synthetic_and_compound_voucher() -> None:
    acgroup_csv = (
        "ORDNO,PARNAM,GROUP\n"
        "C1,BANK ACCOUNTS,C\n"
        "C2,CASH-IN-HAND,C\n"
        "D31,SUNDRY CREDITORS (SUPPLIERS),D3\n"
        "D33,SUNDRY CREDITORS (EXPENSES PAYABLE),D3\n"
    )
    order_csv = (
        "ORDNO,PARNAM,SCODE,CITY,AREA,OPNING,DEBIT,CREDIT,BALANCE\n"
        "STACO3,CASH,C2,,,0,0,0,100000\n"
        "HO,PUNJAB NATIONAL BANK,C1,,,0,0,0,500000\n"
        "SUP1,ALPHA PHARMA,D31,Bargarh,Main,-50000,30000,10000,-30000\n"
        "SUP2,BETA AGENCIES,D31,Sambalpur,Town,-25000,25000,0,0\n"
        "EXP1,RENT PAYABLE,D33,Bargarh,Main,-10000,10000,5000,-5000\n"
        "SUP3,UNPAID CREDITOR,D31,Cuttack,East,-12000,0,0,-12000\n"
    )
    gledger_csv = (
        "VOUCHER,DATE,BOOK,TYPE,CD,CODE,CODE1,GCODE,DEBIT,CREDIT,REMARK1,REMARK2\n"
        # Voucher 1: Single payment to SUP1 via bank transfer
        "101,15-04-2026,P,G,D,SUP1,HO,D31,30000,0,SBI AC TRANSFER,Ag. *INV-1\n"
        "101,15-04-2026,P,G,C,HO,SUP1,C1,0,30000,SBI AC TRANSFER,Ag. *INV-1\n"
        # Voucher 2: Compound payment splitting cash across SUP2 and EXP1
        "102,02-05-2026,P,G,D,SUP2,STACO3,D31,25000,0,CHEQUE,Ag. *INV-2\n"
        "102,02-05-2026,P,G,D,EXP1,STACO3,D33,10000,0,CASH,April Rent\n"
        "102,02-05-2026,P,G,C,STACO3,SUP2,C2,0,35000,CHEQUE,\n"
        # Voucher 3: Cash purchase in BOOK='A' (must stay separate from BOOK='P')
        "103,10-05-2026,A,YE,C,STACO3,OGN,C2,0,4500,CASH PUR,Entry No.P10\n"
        "103,10-05-2026,A,YE,D,OGN,STACO3,J52,4500,0,CASH PUR,Entry No.P10\n"
    )
    raw = _build_zip(
        {
            "acgroup.csv": acgroup_csv,
            "order.csv": order_csv,
            "gledger.csv": gledger_csv,
        }
    )

    res = extract_party_payments_from_zip_bytes(raw)
    assert res["available"] is True
    assert res["status"] == "ok"

    s = res["summary"]
    assert s["total_paid"] == 65000.0
    assert s["payment_count"] == 3
    assert s["unique_parties"] == 3
    assert s["unbalanced_vouchers"] == 0
    assert s["cash_purchase_count"] == 1
    assert s["cash_purchase_total"] == 4500.0
    assert s["total_creditors_payable"] == 47000.0
    assert s["total_creditors_count"] == 3
    assert s["current_month_label"] == "2026-05"
    assert s["current_month_paid"] == 35000.0

    # Check mode classification
    modes = dict(zip(res["payments_df"]["party_code"], res["payments_df"]["payment_mode"]))
    assert modes["SUP1"] == "Bank Transfer"
    assert modes["SUP2"] == "Cheque"
    assert modes["EXP1"] == "Cash"

    # Filtered summary recomputation
    only_sup1 = res["payments_df"][res["payments_df"]["party_code"] == "SUP1"]
    f_agg = summarize_filtered_party_payments(only_sup1, res["creditors_df"], res["cash_purchases_df"])
    assert f_agg["summary"]["total_paid"] == 30000.0
    assert f_agg["summary"]["payment_count"] == 1
    assert f_agg["party_summary_df"].iloc[0]["payable_amount"] == 30000.0


def test_extract_party_payments_missing_gledger_and_invalid_zip() -> None:
    bad = extract_party_payments_from_zip_bytes(b"not a zip")
    assert bad["available"] is False
    assert bad["status"] == "invalid_zip"

    no_gl = extract_party_payments_from_zip_bytes(_build_zip({"order.csv": "ORDNO,PARNAM,SCODE\n"}))
    assert no_gl["available"] is False
    assert no_gl["status"] == "missing_gledger"


def test_extract_party_payments_seed_zip() -> None:
    seed_path = Path("seed/MARG-EXPORT021126.zip")
    if not seed_path.exists():
        return
    res = extract_party_payments_from_zip_bytes(seed_path.read_bytes())
    assert res["available"] is True
    assert res["status"] == "ok"
    s = res["summary"]
    assert s["payment_count"] == 79
    assert s["total_paid"] == 4556499.0
    assert s["unbalanced_vouchers"] == 0
    assert s["unique_parties"] == 12
    assert s["cash_purchase_count"] == 1
    assert s["cash_purchase_total"] == 23524.45
    assert s["total_creditors_payable"] > 0

"""Mandatory v1.7 Accounting Reconciliation Acceptance Test Suite (FIN-01 to FIN-15 + UI)."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin, create_user
from core.data_import import analyze_zip
from core.database import init_db, load_audit_log
from core.financial_reconciliation import (
    allocate_receipt_to_invoice,
    analyze_marg_accounting_zip,
    load_financial_allocations,
    load_financial_customer_metrics,
    load_financial_exceptions,
    load_financial_open_items,
    load_financial_reconciliation_runs,
    record_unallocated_advance,
    reverse_receipt_allocation,
    save_financial_reconciliation_run,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
PW = "StrongPass#2026"


def _make_accounting_zip(tables: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, csv_text in tables.items():
            zf.writestr(name, csv_text)
    return buf.getvalue()


def _base_synthetic_tables() -> dict[str, str]:
    return {
        "acgroup.csv": (
            "ORDNO,GCODE,PARNAM,GROUP,BALANCE\n"
            "C6,,SUNDRY DEBTORS,C,0\n"
            "C6z,,SUNDRY DEBTORS (E-COMMERCE),C6,0\n"
            "C6y,,SUNDRY DEBTORS (FIELD STAFF),C6,0\n"
            "D31,,SUNDRY CREDITORS (SUPPLIERS),D3,0\n"
        ),
        "order.csv": (
            "ORDNO,SCODE,PARNAM,OPNING,DEBIT,CREDIT,BALANCE\n"
            "C001,C6,Alpha Chemist,100.00,1500.00,400.00,1200.00\n"
            "C002,C6,Beta Chemist,0.00,500.00,600.00,-100.00\n"
            "C003,C6z,Ecom Shop,0.00,300.00,0.00,300.00\n"
            "AKYK,C6,Cash Debtor,0.00,200.00,0.00,200.00\n"
            "SUP1,D31,Supplier One,0.00,0.00,5000.00,-5000.00\n"
        ),
        "gledger.csv": (
            "CODE,VOUCHER,DATE,BOOK,TYPE,DEBIT,CREDIT,GCODE\n"
            "C001,1001,01-10-2026,S,YA,1500.00,0.00,C6\n"
            "C001,1002,15-10-2026,R,C,0.00,400.00,C6\n"
            "C002,1003,10-10-2026,S,YA,500.00,0.00,C6\n"
            "C002,1004,12-10-2026,R,C,0.00,600.00,C6\n"
            "C003,1005,20-10-2026,S,YA,300.00,0.00,C6z\n"
            "AKYK,1006,21-10-2026,S,YA,200.00,0.00,C6\n"
            "SUP1,1007,21-10-2026,P,G,0.00,5000.00,D31\n"
        ),
        "pendings.csv": (
            "ORD,DDATE,VCN,INVTYPE,VOUCHER,DUEDAYS,DUEDATE,FINAL,BALANCE,ACGROUP\n"
            "C001,01-10-2026,INV01,I,1001,999,01-10-2026,1200.00,1200.00,C6\n"
            "C002,10-10-2026,INV02,I,1003,0,10-10-2026,500.00,500.00,C6\n"
            "C002,12-10-2026,ADV01,I,1004,0,12-10-2026,-600.00,-600.00,C6\n"
            "AKYK,21-10-2026,INV03,I,1006,0,28-11-2026,200.00,200.00,C6\n"
            "SUP1,21-10-2026,PUR01,I,1007,0,21-10-2026,-5000.00,-5000.00,D31\n"
        ),
        "pend.csv": (
            "ORD,DDATE,VCN,FINAL,VOUCHER,ADJVOUCHER,TYPE,ADVANCE\n"
            "C001,01-10-2026,INV01,1500.00,1001,1001,N,0\n"
            "C001,15-10-2026,INV01,-300.00,1002,1001,A,0\n"
            "C002,12-10-2026,ADV01,-600.00,1004,1004,N,0\n"
        ),
    }


def test_fin_01_to_06_and_11_to_15_real_seed_and_synthetic(tmp_path: Path):
    """Verify FIN-01..FIN-06 and FIN-11..FIN-15 on synthetic edge cases and real Marg seed ZIP."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION >= 11
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Rep",
            role="Sales Representative",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )

        # Synthetic ZIP covering: duplicates (FIN-04), blank VCN/ORD (FIN-05), all 6 DUEDATE buckets (FIN-06),
        # mismatch C003 (FIN-11 & FIN-15), AKYK completeness (FIN-14), and creditor exclusion (FIN-02).
        t = _base_synthetic_tables()
        t["order.csv"] += (
            "C004,C6,Quarantine Shop,0,500,0,500\n"
            "C005,C6,Buckets Shop,0,600,0,600\n"
            "BADLED,C6,Bad Ledger,100,100,0,50\n"
        )
        t["gledger.csv"] += (
            "C004,2001,01-11-2026,S,YA,500,0,C6\n"
            "C005,2002,01-11-2026,S,YA,600,0,C6\n"
            "BADLED,2003,01-11-2026,S,YA,100,0,C6\n"
        )
        t["pendings.csv"] += (
            # FIN-04 duplicate pair
            "C004,01-11-2026,DUP1,I,2001,0,01-11-2026,250,250,C6\n"
            "C004,01-11-2026,DUP1,I,2001,0,01-11-2026,250,250,C6\n"
            # FIN-05 blank VCN and blank ORD / INVTYPE=X
            "C004,01-11-2026,,I,2004,0,01-11-2026,100,100,C6\n"
            ",01-11-2026,OP001,X,3001,0,01-11-2026,900,0,\n"
            # FIN-06 all 6 buckets relative to 2026-11-28 (ignoring bogus DUEDAYS=999)
            "C005,28-11-2026,B1,I,3101,999,05-12-2026,100,100,C6\n"   # Not due
            "C005,28-11-2026,B2,I,3102,999,28-11-2026,100,100,C6\n"   # Current
            "C005,10-11-2026,B3,I,3103,999,10-11-2026,100,100,C6\n"   # 18d -> 1-30 days
            "C005,15-10-2026,B4,I,3104,999,15-10-2026,100,100,C6\n"   # 44d -> 31-60 days
            "C005,10-09-2026,B5,I,3105,999,10-09-2026,100,100,C6\n"   # 79d -> 61-90 days
            "C005,01-08-2026,B6,I,3106,999,01-08-2026,100,100,C6\n"   # 119d -> 90+ days
            "BADLED,01-11-2026,BL1,I,2003,0,01-11-2026,50,50,C6\n"
        )
        syn_bytes = _make_accounting_zip(t)
        res = analyze_marg_accounting_zip(syn_bytes, "syn1.zip", reporting_date="2026-11-28")

        # Permission check on persistence
        with pytest.raises(PermissionError):
            save_financial_reconciliation_run(con, res, acting_user_id=rep_id)

        run_id = save_financial_reconciliation_run(con, res, acting_user_id=admin_id)
        assert run_id > 0

        # FIN-12: Duplicate source+date rejected
        with pytest.raises(ValueError, match="Duplicate"):
            save_financial_reconciliation_run(con, res, acting_user_id=admin_id)

        m = load_financial_customer_metrics(con, run_id).set_index("account_code")
        # FIN-02: SUP1 (D31 Creditor) excluded
        assert "SUP1" not in m.index
        # FIN-01 & FIN-03: C001, C002, C005 reconciled cleanly
        assert m.loc["C001", "reconciliation_status"] == "Reconciled"
        assert m.loc["C002", "reconciliation_status"] == "Reconciled"
        assert m.loc["C002", "unallocated_credits"] == 600.0
        assert m.loc["C005", "reconciliation_status"] == "Reconciled"
        # FIN-06: all 6 ageing buckets from DUEDATE
        assert float(m.loc["C005", "bucket_not_due"]) == 100.0
        assert float(m.loc["C005", "bucket_current"]) == 100.0
        assert float(m.loc["C005", "bucket_1_30"]) == 100.0
        assert float(m.loc["C005", "bucket_31_60"]) == 100.0
        assert float(m.loc["C005", "bucket_61_90"]) == 100.0
        assert float(m.loc["C005", "bucket_90_plus"]) == 100.0

        # FIN-11 & FIN-15: Mismatch C003 and Incomplete BADLED/C004 have financial_risk_eligible=0
        assert m.loc["C003", "reconciliation_status"] == "Mismatch"
        assert m.loc["C003", "reconciliation_diff"] == 300.0
        assert m.loc["C003", "financial_risk_eligible"] == 0
        assert m.loc["C004", "reconciliation_status"] == "Incomplete source"
        assert m.loc["C004", "financial_risk_eligible"] == 0
        assert m.loc["BADLED", "reconciliation_status"] == "Incomplete source"

        # FIN-04 & FIN-05: duplicates & blanks quarantined cleanly
        items = load_financial_open_items(con, run_id)
        q_items = items[items["item_classification"] == "Quarantined"]
        assert any("Duplicate" in r for r in q_items["quarantine_reason"])
        assert any("Blank invoice reference" in r for r in q_items["quarantine_reason"])
        assert any("INVTYPE=X" in r for r in q_items["quarantine_reason"])
        excs = load_financial_exceptions(con, run_id)
        assert not excs.empty

        # FIN-14: AKYK included in accounting control while excluded in customer BI
        assert m.loc["AKYK", "excluded_from_customer_ci"] == 1
        assert float(m.loc["AKYK", "ledger_closing"]) == 200.0

        # FIN-13: Later real seed export creates new immutable run while preserving Run #1
        seed_res = analyze_marg_accounting_zip(
            SEED_ZIP.read_bytes(), SEED_ZIP.name, reporting_date="2026-11-28"
        )
        run2 = save_financial_reconciliation_run(con, seed_res, acting_user_id=admin_id)
        assert run2 != run_id
        runs = load_financial_reconciliation_runs(con)
        assert len(runs) == 2
        assert runs.set_index("run_id").loc[run2, "debtor_account_count"] == 267
        # Confirm seed customer intelligence rule still excludes AKYK
        ci_res = analyze_zip(SEED_ZIP.read_bytes(), SEED_ZIP.name)
        assert "AKYK" not in set(ci_res["customers"]["code"])
    finally:
        con.close()


def test_fin_07_to_10_allocations_advances_credits_and_reversals(tmp_path: Path):
    """Verify FIN-07 (receipt allocation), FIN-08 (advance), FIN-09 (credit note), FIN-10 (reversal)."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    try:
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin", password=PW, password_confirmation=PW
        )
        ro_id = create_user(
            con,
            username="viewer1",
            display_name="Viewer",
            role="Read-only",
            password=PW,
            password_confirmation=PW,
            acting_user_id=admin_id,
        )
        t = _base_synthetic_tables()
        syn_bytes = _make_accounting_zip(t)
        res = analyze_marg_accounting_zip(syn_bytes, "alloc.zip", reporting_date="2026-11-28")
        run_id = save_financial_reconciliation_run(con, res, acting_user_id=admin_id)

        items = load_financial_open_items(con, run_id)
        c1_bill = items[(items["account_code"] == "C001") & (items["voucher"] == "1001")].iloc[0]
        item_id = int(c1_bill["item_id"])

        with pytest.raises(PermissionError):
            allocate_receipt_to_invoice(
                con,
                run_id=run_id,
                item_id=item_id,
                voucher="REC01",
                amount=500.0,
                tx_date="2026-11-28",
                acting_user_id=ro_id,
            )

        # FIN-07: Receipt allocated to C001 bill (1200 -> 700)
        alloc_id = allocate_receipt_to_invoice(
            con,
            run_id=run_id,
            item_id=item_id,
            voucher="REC01",
            amount=500.0,
            tx_date="2026-11-28",
            acting_user_id=admin_id,
        )
        m = load_financial_customer_metrics(con, run_id).set_index("account_code")
        assert float(m.loc["C001", "ledger_closing"]) == 700.0
        assert float(m.loc["C001", "open_bill_outstanding"]) == 700.0
        assert m.loc["C001", "reconciliation_status"] == "Reconciled"

        # FIN-09: Credit note applied to C001 bill (700 -> 500)
        allocate_receipt_to_invoice(
            con,
            run_id=run_id,
            item_id=item_id,
            voucher="CN01",
            amount=200.0,
            tx_date="2026-11-28",
            allocation_type="Credit note applied to invoice",
            acting_user_id=admin_id,
        )
        m = load_financial_customer_metrics(con, run_id).set_index("account_code")
        assert float(m.loc["C001", "ledger_closing"]) == 500.0
        assert float(m.loc["C001", "open_bill_outstanding"]) == 500.0
        assert m.loc["C001", "reconciliation_status"] == "Reconciled"

        # FIN-08: Unallocated advance on C001 updates credit control while keeping Rc reconciled
        record_unallocated_advance(
            con,
            run_id=run_id,
            account_code="C001",
            voucher="ADV99",
            amount=150.0,
            tx_date="2026-11-28",
            acting_user_id=admin_id,
        )
        m = load_financial_customer_metrics(con, run_id).set_index("account_code")
        assert float(m.loc["C001", "ledger_closing"]) == 350.0
        assert float(m.loc["C001", "unallocated_advances"]) == 150.0
        assert m.loc["C001", "reconciliation_status"] == "Reconciled"

        # FIN-10: Reverse receipt allocation preserves history and restores balances
        reverse_receipt_allocation(
            con, run_id=run_id, alloc_id=alloc_id, reason="Cheque bounce", acting_user_id=admin_id
        )
        m = load_financial_customer_metrics(con, run_id).set_index("account_code")
        assert float(m.loc["C001", "ledger_closing"]) == 850.0
        assert float(m.loc["C001", "open_bill_outstanding"]) == 1000.0
        allocs = load_financial_allocations(con, run_id)
        assert any(allocs["voucher"] == "REV-REC01")
        assert any(load_audit_log(con)["action"] == "financial_allocation_reversed")
    finally:
        con.close()


def test_apptest_accounting_reconciliation_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Run accounting reconciliation via Customer Intelligence UI button and verify clean dashboard."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value(PW)
        at.text_input[3].set_value(PW)
        at.form_submit_button[0].click().run()

        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(PW)
        at.form_submit_button[0].click().run()
        assert not at.exception

        at.radio(key="main_nav_section").set_value("Customer Intelligence").run()
        assert not at.exception
        recon_btn = [b for b in at.button if b.key == "run_fin_recon_btn"][0]
        recon_btn.click().run()
        assert not at.exception, f"Accounting reconciliation UI raised: {[e.value for e in at.exception]}"
        assert not at.error, f"Accounting reconciliation UI error: {[e.value for e in at.error]}"
        assert any("Reconciliation Run #1 completed" in s.value for s in at.success)
    finally:
        st.cache_resource.clear()

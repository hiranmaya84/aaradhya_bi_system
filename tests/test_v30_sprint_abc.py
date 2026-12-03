"""Comprehensive tests for Aaradhya BI v3.0.0 Sprints A, B, and C."""

from __future__ import annotations

import base64
import shutil
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin, create_user
from core.config import APP_VERSION, load_config
from core.data_import import analyze_zip
from core.database import (
    ensure_commercial_catalog,
    init_db,
    load_customers,
    load_snapshots,
    save_customer_assignment,
    save_snapshot,
)
from core.field_ops_engine import (
    evaluate_checkin_gps,
    load_field_receipts,
    load_return_claims,
    save_store_geocoords,
    update_return_claim_status,
    verify_field_receipt,
)
from core.inventory_intelligence import (
    analyze_marg_inventory_zip,
    build_purchase_order_proposals,
    save_inventory_for_snapshot,
)
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version
from core.mobile_sync import (
    build_mobile_bootstrap_payload,
    issue_mobile_session_token,
    process_mobile_sync_batch,
    search_mobile_catalog,
)
from core.order_engine import (
    build_marg_order_export_df,
    calculate_scheme_free_qty,
    load_commercial_catalog,
    load_mobile_orders,
    mark_mobile_orders_exported,
)
from core.server_scheduler import (
    load_watch_folder_settings,
    run_marg_watch_folder_scan,
    save_watch_folder_settings,
)
from core.visit_tickets import load_visit_tickets
from exports.pdf_export import build_report_pdf_bytes

SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"

# Valid 1x1 JPEG magic header + payload bytes for attachment validation test
_TINY_JPEG_B64 = "data:image/jpeg;base64," + base64.b64encode(
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
).decode("ascii")


def _setup_v30_env(tmp_path: Path):
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    db_path = data_dir / "aaradhya_intelligence.sqlite"
    con = init_db(db_path, data_dir=data_dir, archive_dir=archive_dir, backup_dir=backup_dir)
    admin_id = create_first_admin(
        con,
        username="admin_v30",
        display_name="Admin v30",
        password="AdminPass#2026",
        password_confirmation="AdminPass#2026",
    )
    rep_id = create_user(
        con,
        username="rep_tushar",
        display_name="Tushar Mohanty",
        role="Sales Representative",
        password="RepPassword#2026",
        password_confirmation="RepPassword#2026",
        acting_user_id=admin_id,
    )
    raw = SEED_ZIP.read_bytes()
    res = analyze_zip(raw, SEED_ZIP.name)
    ok, snap_key = save_snapshot(con, archive_dir, res, SEED_ZIP.name, raw, acting_user_id=admin_id)
    assert ok
    cust_df = load_customers(con, snap_key)
    first_code = str(cust_df.iloc[0]["code"])
    first_name = str(cust_df.iloc[0]["customer_name"])
    save_customer_assignment(
        con,
        customer_code=first_code,
        assigned_rep="Tushar Mohanty",
        territory="Padampur",
        first_visit_date="2026-12-09",
        visit_gap_days=7,
        customer_name=first_name,
        acting_user_id=admin_id,
    )
    return con, data_dir, archive_dir, admin_id, rep_id, snap_key, first_code, first_name


def test_sprint_a_catalog_schemes_and_offline_orders(tmp_path: Path):
    con, _, archive_dir, admin_id, rep_id, snap_key, cust_code, cust_name = _setup_v30_env(tmp_path)
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION == 18
        assert APP_VERSION == "3.0.0"

        # 1. Commercial catalog ingestion from pro.csv
        cat = load_commercial_catalog(con, snap_key, limit=200)
        assert not cat.empty
        assert {"rate_ptr", "mrp", "prate", "deal_qty", "free_qty", "gcode"}.issubset(cat.columns)
        assert len(search_mobile_catalog(con, query=str(cat.iloc[0]["product_code"]), archive_dir=archive_dir)) >= 1

        # Also test ensure_commercial_catalog backfill
        con.execute("DELETE FROM product_commercial_catalog WHERE snapshot_key=?", (snap_key,))
        con.commit()
        snap_row = load_snapshots(con).iloc[0]
        assert ensure_commercial_catalog(con, archive_dir, snap_row) > 0

        # 2. Deal/Free & Half-scheme calculation
        assert calculate_scheme_free_qty(10, 10, 3, half_scheme=False) == 3.0
        assert calculate_scheme_free_qty(25, 10, 3, half_scheme=False) == 6.0
        assert calculate_scheme_free_qty(25, 10, 3, half_scheme=True) == 7.5
        assert calculate_scheme_free_qty(4, 10, 3, half_scheme=True) == 0.0

        # 3. Mobile bootstrap & offline order_create batch sync + idempotency
        sess = issue_mobile_session_token(con, username="rep_tushar", password="RepPassword#2026")
        assert sess is not None
        pack = build_mobile_bootstrap_payload(con, user=sess["user"], snapshot_key=snap_key, archive_dir=archive_dir)
        assert len(pack["catalog"]) > 0
        assert pack["customers"][0]["credit_guard"]["warning_level"] == "none"

        scheme_rows = cat[(cat["deal_qty"] > 0) & (cat["free_qty"] > 0)]
        sku = scheme_rows.iloc[0] if not scheme_rows.empty else cat.iloc[0]
        ord_qty = float(sku["deal_qty"]) if float(sku["deal_qty"] or 0.0) > 0 else 10.0
        exp_free = (
            calculate_scheme_free_qty(
                ord_qty,
                float(sku["deal_qty"]),
                float(sku["free_qty"]),
                half_scheme=bool(sku["half_scheme"]),
            )
            if float(sku["deal_qty"] or 0.0) > 0 and float(sku["free_qty"] or 0.0) > 0
            else 0.0
        )
        sync_items = [
            {
                "client_uuid": "ord-uuid-1001",
                "entity_type": "order_create",
                "payload": {
                    "order_date": "2026-12-09",
                    "customer_code": cust_code,
                    "customer_name": cust_name,
                    "notes": "Deliver evening",
                    "lines": [
                        {
                            "product_code": str(sku["product_code"]),
                            "product_name": str(sku["product_name"]),
                            "qty": ord_qty,
                            "rate_ptr": float(sku["rate_ptr"] or 100.0),
                        }
                    ],
                },
            }
        ]
        res1 = process_mobile_sync_batch(con, user=sess["user"], items=sync_items, snapshot_key=snap_key)
        assert res1["applied"] == 1 and res1["rejected"] == 0
        # Replay idempotency check
        res2 = process_mobile_sync_batch(con, user=sess["user"], items=sync_items, snapshot_key=snap_key)
        assert res2["duplicates"] == 1 and res2["applied"] == 0

        orders = load_mobile_orders(con)
        assert len(orders) == 1
        assert orders.iloc[0]["status"] == "Submitted"
        so_df = build_marg_order_export_df(con)
        assert len(so_df) == 1 and float(so_df.iloc[0]["free_qty"]) == exp_free
        assert mark_mobile_orders_exported(con, [int(orders.iloc[0]["order_id"])], acting_user_id=admin_id) == 1
        assert load_mobile_orders(con).iloc[0]["status"] == "Exported to Marg"
    finally:
        con.close()


def test_sprint_b_gps_geofence_and_receipts(tmp_path: Path):
    con, data_dir, archive_dir, admin_id, _, snap_key, cust_code, cust_name = _setup_v30_env(tmp_path)
    try:
        sess = issue_mobile_session_token(con, username="rep_tushar", password="RepPassword#2026")
        assert sess is not None

        # 1. GPS Geofence check: first unconfigured -> Pin-Captured (0.0m); then configured -> On-Site / Remote; omitted -> Unavailable (never blocked)
        d0, st0 = evaluate_checkin_gps(con, customer_code=cust_code, checkin_lat=21.000, checkin_lng=83.000)
        assert d0 == 0.0 and st0 == "Pin-Captured"

        save_store_geocoords(
            con,
            customer_code=cust_code,
            store_lat=21.0000,
            store_lng=83.0000,
            geofence_radius_m=150,
            acting_user_id=admin_id,
        )
        d_ok, st_ok = evaluate_checkin_gps(con, customer_code=cust_code, checkin_lat=21.0008, checkin_lng=83.0000)
        assert d_ok is not None and d_ok < 150.0 and st_ok == "On-Site"
        d_far, st_far = evaluate_checkin_gps(con, customer_code=cust_code, checkin_lat=21.0100, checkin_lng=83.0000)
        assert d_far is not None and d_far > 500.0 and st_far == "Remote"
        d_none, st_none = evaluate_checkin_gps(con, customer_code=cust_code, checkin_lat=None, checkin_lng=None)
        assert d_none is None and st_none == "Unavailable"

        tks = load_visit_tickets(con)
        assert not tks.empty
        tid = int(tks.iloc[0]["ticket_id"])
        sync_res = process_mobile_sync_batch(
            con,
            user=sess["user"],
            items=[
                {
                    "client_uuid": "tk-gps-1",
                    "entity_type": "ticket_update",
                    "payload": {
                        "ticket_id": tid,
                        "status": "Completed",
                        "visit_outcome": "Order received",
                        "order_value": 4500,
                        "checkin_lat": 21.0005,
                        "checkin_lng": 83.0000,
                        "checkin_accuracy_m": 12.0,
                    },
                },
                {
                    "client_uuid": "rcpt-1",
                    "entity_type": "receipt_capture",
                    "payload": {
                        "customer_code": cust_code,
                        "customer_name": cust_name,
                        "collected_date": "2026-12-09",
                        "payment_mode": "UPI",
                        "amount": 2500.0,
                        "reference_no": "UTR998877",
                        "attachment_b64": _TINY_JPEG_B64,
                    },
                },
            ],
            snapshot_key=snap_key,
        )
        assert sync_res["applied"] == 2 and sync_res["rejected"] == 0

        tks_after = load_visit_tickets(con)
        done_tk = tks_after[tks_after["ticket_id"] == tid].iloc[0]
        assert done_tk["gps_status"] == "On-Site"

        rcpts = load_field_receipts(con)
        assert len(rcpts) == 1
        rel_att = str(rcpts.iloc[0]["attachment_rel_path"])
        assert rel_att.startswith("receipts/") and (data_dir / rel_att).exists()
        verify_field_receipt(
            con, receipt_id=int(rcpts.iloc[0]["receipt_id"]), verification_status="Verified", acting_user_id=admin_id
        )
        assert load_field_receipts(con).iloc[0]["verification_status"] == "Verified"
    finally:
        con.close()


def test_sprint_c_watch_folder_po_claims_and_landscape_pdf(tmp_path: Path):
    con, data_dir, archive_dir, admin_id, _, snap_key, cust_code, cust_name = _setup_v30_env(tmp_path)
    try:
        # 1. Company PO Proposals reusing inventory_products.suggested_reorder_qty
        inv_res = analyze_marg_inventory_zip(
            SEED_ZIP.read_bytes(), reference_date="2026-11-02", cfg=load_config()
        )
        if inv_res.get("available"):
            save_inventory_for_snapshot(con, snapshot_key=snap_key, inv_result=inv_res, run_by="test")
        po_df = build_purchase_order_proposals(con, snap_key)
        assert isinstance(po_df, pd.DataFrame)

        # 2. Chemist Expiry Return Claims via mobile sync + status update
        sess = issue_mobile_session_token(con, username="rep_tushar", password="RepPassword#2026")
        assert sess is not None
        cat = load_commercial_catalog(con, snap_key, limit=10)
        pcode = str(cat.iloc[0]["product_code"])
        sync_res = process_mobile_sync_batch(
            con,
            user=sess["user"],
            items=[
                {
                    "client_uuid": "claim-1",
                    "entity_type": "return_claim",
                    "payload": {
                        "customer_code": cust_code,
                        "customer_name": cust_name,
                        "claim_date": "2026-12-09",
                        "product_code": pcode,
                        "product_name": str(cat.iloc[0]["product_name"]),
                        "batch_number": "B2026",
                        "expiry_date": "2026-10-31",
                        "qty": 4,
                        "reason": "Expired",
                        "attachment_b64": _TINY_JPEG_B64,
                    },
                }
            ],
            snapshot_key=snap_key,
        )
        assert sync_res["applied"] == 1
        claims = load_return_claims(con)
        assert len(claims) == 1
        assert (data_dir / str(claims.iloc[0]["attachment_rel_path"])).exists()
        update_return_claim_status(
            con, claim_id=int(claims.iloc[0]["claim_id"]), status="Approved", acting_user_id=admin_id
        )
        assert load_return_claims(con).iloc[0]["status"] == "Approved"

        # 3. Watch-Folder Auto-Ingestion (detect duplicate ZIP in watch folder -> move cleanly to processed/)
        watch_dir = tmp_path / "watch_box"
        watch_dir.mkdir(parents=True, exist_ok=True)
        save_watch_folder_settings(
            con,
            enabled=True,
            watch_dir=str(watch_dir),
            run_financial=True,
            run_inventory=True,
        )
        shutil.copy2(SEED_ZIP, watch_dir / SEED_ZIP.name)
        scan_res = run_marg_watch_folder_scan(con, archive_dir=archive_dir, cfg=load_config(), force=False)
        assert scan_res["ran"] and scan_res["skipped"] == 1 and scan_res["failed"] == 0
        assert (watch_dir / "processed" / SEED_ZIP.name).exists()
        assert load_watch_folder_settings(con)["last_scan_at"] != ""

        # 4. Landscape A4 multi-column PDF (12 columns without truncation crash)
        wide_df = pd.DataFrame(
            [{f"Col_{i}": f"Val_{i}" for i in range(1, 13)}]
        )
        pdf_bytes = build_report_pdf_bytes(
            {
                "title": "Wide Table Audit Report",
                "generated_at": "2026-12-09 18:00",
                "summary_metrics": {"Columns": "12", "Mode": "Landscape"},
                "tables": {"Wide Matrix": wide_df},
                "disclaimers": ["All columns preserved via horizontal pagination."],
            }
        )
        assert pdf_bytes.startswith(b"%PDF")
    finally:
        con.close()

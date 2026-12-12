"""Tests for Monthly Target Sale, FY2627 Target, Collection >30/60/90d, and Stock Clearance Discounts."""

from __future__ import annotations

import pandas as pd

from core.config import load_config
from core.inventory_intelligence import compute_batch_clearance_discounts
from core.target_engine import compute_business_targets_and_collection_kpis


def test_business_targets_and_collection_kpis():
    cfg = load_config()
    invdf = pd.DataFrame(
        [
            {"invoice_date": "2026-04-15", "final_amount": 300000.0},
            {"invoice_date": "2026-11-10", "final_amount": 450000.0},
            {"invoice_date": "2026-12-02", "final_amount": 250000.0},
            {"invoice_date": "2026-12-05", "final_amount": 200000.0},
        ]
    )
    fin_m = pd.DataFrame(
        [
            {
                "reconciliation_status": "Reconciled",
                "bucket_1_30": 100000.0,
                "bucket_31_60": 150000.0,
                "bucket_61_90": 80000.0,
                "bucket_90_plus": 50000.0,
            },
            {
                "reconciliation_status": "Mismatch",
                "bucket_1_30": 999999.0,
                "bucket_31_60": 999999.0,
                "bucket_61_90": 999999.0,
                "bucket_90_plus": 999999.0,
            },
        ]
    )

    kpis = compute_business_targets_and_collection_kpis(
        invdf, fin_m, cutoff_date="2026-12-05", cfg=cfg
    )
    assert kpis["current_month_label"] == "2026-12"
    assert kpis["monthly_sales_target"] == 900000.0
    assert kpis["current_month_sales"] == 450000.0
    assert kpis["monthly_attainment_pct"] == 50.0
    assert kpis["fy_label"] == "FY2627"
    assert kpis["fy_sales_target"] == 10800000.0
    assert kpis["fy_achieved_sales"] == 1200000.0
    assert kpis["reconciled_available"] is True
    assert kpis["collection_target_gt_30d"] == 280000.0
    assert kpis["smooth_run_gt_60d"] == 130000.0
    assert kpis["must_collect_gt_90d"] == 50000.0


def test_stock_dilution_and_clearance_discount_rules():
    cfg = load_config()
    batches = pd.DataFrame(
        [
            {
                "product_code": "P_FRESH",
                "product_name": "Fresh Stock",
                "batch_number": "B1",
                "purchase_date": "2026-11-10",
                "days_to_expiry": 240,
                "expiry_bucket": "> 180 days",
                "quantity": 10.0,
            },
            {
                "product_code": "P_60_90",
                "product_name": "Aged 75d",
                "batch_number": "B2",
                "purchase_date": "2026-09-21",
                "days_to_expiry": 200,
                "expiry_bucket": "> 180 days",
                "quantity": 12.0,
            },
            {
                "product_code": "P_90_PLUS",
                "product_name": "Aged 110d",
                "batch_number": "B3",
                "purchase_date": "2026-08-17",
                "days_to_expiry": 180,
                "expiry_bucket": "91-180 days",
                "quantity": 8.0,
            },
            {
                "product_code": "P_EXP_3M",
                "product_name": "Near Expiry 45d",
                "batch_number": "B4",
                "purchase_date": "2026-08-17",
                "days_to_expiry": 45,
                "expiry_bucket": "31-60 days",
                "quantity": 5.0,
            },
        ]
    )

    out = compute_batch_clearance_discounts(batches, reference_date="2026-12-05", cfg=cfg)
    by_code = out.set_index("product_code").to_dict("index")

    assert by_code["P_FRESH"]["recommended_discount_pct"] == 0.0
    assert by_code["P_60_90"]["age_discount_pct"] == 5.0
    assert by_code["P_60_90"]["recommended_discount_pct"] == 5.0
    assert by_code["P_90_PLUS"]["age_discount_pct"] == 8.0
    assert by_code["P_90_PLUS"]["recommended_discount_pct"] == 8.0
    assert by_code["P_EXP_3M"]["expiry_discount_pct"] == 10.0
    assert by_code["P_EXP_3M"]["recommended_discount_pct"] == 10.0


def test_customer_purchase_rewards_1_to_20_lacs():
    from core.target_engine import compute_customer_reward_status

    r0 = compute_customer_reward_status(55000.0)
    assert r0["reward_tier_lacs"] == 0
    assert r0["unlocked_gifts_count"] == 0
    assert r0["next_reward_lacs"] == 1
    assert r0["amount_to_next_reward"] == 45000.0

    r1 = compute_customer_reward_status(100000.0)
    assert r1["reward_tier_lacs"] == 1
    assert r1["unlocked_gifts_count"] == 1
    assert r1["next_reward_lacs"] == 2
    assert r1["amount_to_next_reward"] == 100000.0

    r3 = compute_customer_reward_status(360000.0)
    assert r3["reward_tier_lacs"] == 3
    assert r3["unlocked_gifts_count"] == 3
    assert r3["next_reward_lacs"] == 4
    assert r3["amount_to_next_reward"] == 40000.0

    r25 = compute_customer_reward_status(2500000.0)
    assert r25["reward_tier_lacs"] == 20
    assert r25["unlocked_gifts_count"] == 20
    assert r25["next_reward_lacs"] is None
    assert r25["amount_to_next_reward"] == 0.0


def test_associate_vs_admin_milestones_monthly_quarterly_fy():
    from core.target_engine import compute_associate_milestone_summary

    cfg = load_config()
    invdf = pd.DataFrame(
        [
            {"customer_code": "C1", "invoice_date": "2026-05-10", "final_amount": 100000.0},
            {"customer_code": "C1", "invoice_date": "2026-10-12", "final_amount": 150000.0},
            {"customer_code": "C1", "invoice_date": "2026-12-03", "final_amount": 80000.0},
            {"customer_code": "C2", "invoice_date": "2026-12-04", "final_amount": 220000.0},
        ]
    )
    orders_df = pd.DataFrame(
        [
            {"customer_code": "C1", "order_date": "2026-12-05", "estimated_net": 20000.0},
        ]
    )
    targets_df = pd.DataFrame(
        [
            {
                "target_scope": "Representative",
                "scope_value": "Tushar Mohanty",
                "period_type": "Monthly",
                "period_label": "2026-12",
                "target_sales": 200000.0,
            }
        ]
    )

    rep_ms = compute_associate_milestone_summary(
        is_rep_only=True,
        rep_names={"tushar mohanty"},
        allowed_codes={"C1"},
        invdf=invdf,
        mobile_orders_df=orders_df,
        targets_df=targets_df,
        rep_records=[],
        today_date="2026-12-05",
        cfg=cfg,
    )
    assert rep_ms["scope_mode"] == "Associate"
    assert rep_ms["monthly_target"] == 200000.0
    assert rep_ms["monthly_achieved"] == 100000.0  # C1 only: 80k inv + 20k order
    assert rep_ms["monthly_pct"] == 50.0
    assert rep_ms["quarterly_target"] == 600000.0
    assert rep_ms["quarterly_achieved"] == 250000.0  # 150k Oct + 100k Dec
    assert rep_ms["fy_target"] == 2400000.0
    assert rep_ms["fy_achieved"] == 350000.0  # 100k May + 250k Q3

    adm_ms = compute_associate_milestone_summary(
        is_rep_only=False,
        rep_names={"admin1"},
        allowed_codes=None,
        invdf=invdf,
        mobile_orders_df=orders_df,
        targets_df=targets_df,
        rep_records=[],
        today_date="2026-12-05",
        cfg=cfg,
    )
    assert adm_ms["scope_mode"] == "Administrator (Company)"
    assert adm_ms["monthly_target"] == 900000.0
    assert adm_ms["monthly_achieved"] == 320000.0  # C1 + C2 in Dec
    assert adm_ms["quarterly_target"] == 2700000.0
    assert adm_ms["fy_target"] == 10800000.0


def test_reward_gift_delivery_tracking_and_sync(tmp_path: Path):
    from pathlib import Path
    from core.auth import create_first_admin
    from core.database import init_db, load_customers, save_snapshot
    from core.data_import import analyze_zip
    from core.field_ops_engine import load_reward_deliveries, record_reward_delivery
    from core.mobile_sync import process_mobile_sync_batch

    data_dir = tmp_path / "data"
    arch_dir = tmp_path / "snapshots"
    bkp_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, arch_dir, bkp_dir)
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        seed = Path(__file__).resolve().parent.parent / "seed" / "MARG-EXPORT021126.zip"
        raw_bytes = seed.read_bytes()
        res = analyze_zip(raw_bytes, seed.name)
        ok, snap_key = save_snapshot(con, arch_dir, res, seed.name, raw_bytes, acting_user_id=uid)
        assert ok
        cust_df = load_customers(con, snap_key)
        c1 = str(cust_df.iloc[0]["code"])
        c1_name = str(cust_df.iloc[0]["customer_name"])

        did = record_reward_delivery(
            con,
            customer_code=c1,
            customer_name=c1_name,
            tier_lacs=1,
            delivered_by="admin1",
            notes="Handed over",
            acting_user_id=uid,
        )
        assert did > 0

        user = {"user_id": uid, "username": "admin1", "display_name": "Admin One", "role": "Administrator"}
        sync_res = process_mobile_sync_batch(
            con,
            user=user,
            items=[
                {
                    "client_uuid": "rw-deliv-001",
                    "entity_type": "reward_deliver",
                    "payload": {
                        "customer_code": c1,
                        "customer_name": c1_name,
                        "tier_lacs": 2,
                        "notes": "Delivered via Mobile",
                    },
                }
            ],
            snapshot_key=snap_key,
        )
        assert sync_res["applied"] == 1
        df = load_reward_deliveries(con)
        assert set(df["tier_lacs"].tolist()) == {1, 2}
    finally:
        con.close()


def test_task_creation_and_closure_auto_reassignment(tmp_path: Path):
    import pytest
    from core.action_engine import create_manual_task, load_actions, update_action
    from core.auth import create_first_admin
    from core.database import init_db

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        # Missing mandatory fields should raise
        with pytest.raises(ValueError):
            create_manual_task(
                con,
                customer_code="C1",
                context="",
                assigned_to="Tushar Mohanty",
                due_date="2026-12-10",
                acting_user_id=uid,
            )

        aid = create_manual_task(
            con,
            customer_code="C1",
            customer_name="Maa Durga Medical",
            context="Collect overdue bill",
            assigned_to="Tushar Mohanty",
            due_date="2026-12-06",
            actor="admin1",
            acting_user_id=uid,
        )
        df = load_actions(con)
        row = df[df["action_id"] == aid].iloc[0]
        assert row["status"] == "Pending"
        assert row["assigned_to"] == "Tushar Mohanty"
        assert row["due_date"] == "2026-12-06"

        # Payment Promise without promise date should raise
        with pytest.raises(ValueError):
            update_action(
                con,
                action_id=aid,
                new_status="Completed",
                assigned_to="Tushar Mohanty",
                outcome="Payment Promise",
                acting_user_id=uid,
            )

        # Payment Promise with promise date -> marks Completed + auto-reassigns Pending task
        res = update_action(
            con,
            action_id=aid,
            new_status="Completed",
            assigned_to="Tushar Mohanty",
            due_date="2026-12-06",
            outcome="Payment Promise",
            next_due_date="2026-12-12",
            actor="Tushar Mohanty",
            acting_user_id=uid,
        )
        re_id = res["reassigned_action_id"]
        assert re_id is not None

        df2 = load_actions(con)
        orig = df2[df2["action_id"] == aid].iloc[0]
        reassigned = df2[df2["action_id"] == re_id].iloc[0]
        assert orig["status"] == "Completed"
        assert orig["outcome"] == "Payment Promise"
        assert reassigned["status"] == "Pending"
        assert reassigned["assigned_to"] == "Tushar Mohanty"
        assert reassigned["due_date"] == "2026-12-12"

        # Missed visit -> auto-reassigns Pending task
        res2 = update_action(
            con,
            action_id=re_id,
            new_status="Completed",
            assigned_to="Tushar Mohanty",
            due_date="2026-12-12",
            outcome="Missed visit",
            next_due_date="2026-12-15",
            actor="Tushar Mohanty",
            acting_user_id=uid,
        )
        assert res2["reassigned_action_id"] is not None
    finally:
        con.close()


def test_rep_morning_digest_and_migration20_indexes(seed_db_template, tmp_path: Path):
    import sqlite3
    from tests.conftest import clone_seed_db
    from core.action_engine import create_manual_task
    from core.messaging_engine import build_rep_morning_digest

    db_path = clone_seed_db(seed_db_template, tmp_path)
    con = sqlite3.connect(str(db_path))
    try:
        idx_names = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert {
            "idx_actions_st_rep_due",
            "idx_vt_st_dt_rep",
            "idx_inv_bat_snap_exp_pur",
        }.issubset(idx_names)

        create_manual_task(
            con,
            customer_code="C1",
            customer_name="Maa Durga Medical",
            context="Morning collection call",
            assigned_to="Tushar Mohanty",
            due_date="2026-12-06",
            acting_user_id=seed_db_template["admin_id"],
        )
        digest = build_rep_morning_digest(con, rep_name="Tushar Mohanty", today_date="2026-12-06")
        assert digest["tasks_due_count"] >= 1
        assert "Morning collection call" in digest["message_text"]
    finally:
        con.close()


def test_forgot_password_request_issue_and_redeem(seed_db_template, tmp_path: Path):
    import sqlite3
    import pytest
    from tests.conftest import clone_seed_db
    from core.auth import (
        authenticate_user,
        create_user,
        generate_password_reset_code,
        load_password_reset_requests,
        redeem_password_reset_code,
        request_password_reset,
    )

    db_path = clone_seed_db(seed_db_template, tmp_path)
    con = sqlite3.connect(str(db_path))
    try:
        admin_id = seed_db_template["admin_id"]
        create_user(
            con,
            username="rep_fp",
            display_name="Rep Forgot",
            role="Sales Representative",
            password="OldPassword#1",
            password_confirmation="OldPassword#1",
            acting_user_id=admin_id,
        )
        rid = request_password_reset(con, username="rep_fp", note="Forgot on field")
        assert rid > 0
        issued = generate_password_reset_code(con, username="rep_fp", acting_user_id=admin_id)
        code = issued["reset_code"]
        assert len(code) == 8

        with pytest.raises(ValueError):
            redeem_password_reset_code(
                con,
                username="rep_fp",
                reset_code="WRONGCODE",
                new_password="NewPassword#2",
                password_confirmation="NewPassword#2",
            )

        redeem_password_reset_code(
            con,
            username="rep_fp",
            reset_code=code,
            new_password="NewPassword#2",
            password_confirmation="NewPassword#2",
        )
        assert authenticate_user(con, "rep_fp", "OldPassword#1") is None
        assert authenticate_user(con, "rep_fp", "NewPassword#2") is not None
        df = load_password_reset_requests(con)
        assert (df["status"] == "Completed").any()
    finally:
        con.close()


def test_super_admin_otp_only_login_and_full_permissions(seed_db_template, tmp_path: Path):
    import sqlite3
    from tests.conftest import clone_seed_db
    from core.auth import (
        NAV_SECTIONS,
        authenticate_user,
        create_super_admin,
        get_allowed_sections,
        has_permission,
        request_login_otp,
        verify_login_otp,
    )

    db_path = clone_seed_db(seed_db_template, tmp_path)
    con = sqlite3.connect(str(db_path))
    try:
        uid = create_super_admin(con, username="superadmin", display_name="Super Administrator")
        assert uid > 0
        assert get_allowed_sections("Super Admin") == NAV_SECTIONS
        assert has_permission("Super Admin", "manage_users") is True
        assert has_permission("Super Admin", "delete_snapshot") is True

        # Password login must be strictly blocked
        assert authenticate_user(con, "superadmin", "") is None
        assert authenticate_user(con, "superadmin", "AdminPass#2026") is None

        # OTP login succeeds once & targets +919533762508
        otp_info = request_login_otp(con, username="superadmin")
        assert len(otp_info["otp"]) == 6
        assert otp_info["otp_phone"] == "+919533762508"
        assert otp_info["masked_phone"] == "+91******2508"
        assert verify_login_otp(con, username="superadmin", otp="000000") is None
        u = verify_login_otp(con, username="superadmin", otp=otp_info["otp"])
        assert u is not None
        assert u["role"] == "Super Admin"
        # Reuse of same OTP must fail
        assert verify_login_otp(con, username="superadmin", otp=otp_info["otp"]) is None
    finally:
        con.close()


def test_customer_invoice_gift_count_and_names(tmp_path: Path):
    from core.database import init_db
    from core.field_ops_engine import load_customer_invoice_gifts, match_invoice_gift_name

    assert match_invoice_gift_name("*(36)Non Stick Cookware 3PcSet") == "(36)Non Stick Cookware 3PcSet"
    assert match_invoice_gift_name("GIFT- LOCK   KEY( FREE )") == "GIFT- LOCK KEY"
    assert match_invoice_gift_name("OMEE CAP") is None

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        con.execute(
            """INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology)
               VALUES ('s1', 'seed.zip', 'abc', '2026-12-09', '2026-12-09', 'ready', 'v3')"""
        )
        rows = [
            ("s1", "inv1", "C001", "2026-12-01", "78", "*(36)Non Stick Cookware 3PcSet", 0.0),
            ("s1", "inv2", "C001", "2026-12-02", "1000603", "GIFT LIV", 0.0),
            ("s1", "inv3", "C001", "2026-12-03", "1000603", "GIFT LIV", 0.0),
            ("s1", "inv4", "C001", "2026-12-04", "1001768", "TATA TEA", 0.0),
            ("s1", "inv5", "C002", "2026-12-04", "1002642", "BEDSHEET", 0.0),
            ("s1", "inv6", "C002", "2026-12-05", "1090913", "GIFT- LOCK   KEY( FREE )", 0.0),
            ("s1", "inv7", "C002", "2026-12-05", "1005053", "GIFT-AARA", 1.0),
            ("s1", "inv8", "C002", "2026-12-05", "1004954", "GIFT-CALC", 3.0),
            ("s1", "inv9", "C002", "2026-12-05", "1003986", "GIFT-TORRENT", 0.0),
            ("s1", "inv10", "C002", "2026-12-05", "1002475", "GIFTA-TROLLEYBAG", 0.0),
            ("s1", "inv11", "C003", "2026-12-05", "1000180", "OMEE CAP", 500.0),
        ]
        con.executemany(
            """INSERT INTO invoice_lines
               (snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        con.commit()

        df = load_customer_invoice_gifts(con, snapshot_key="s1")
        assert set(df["customer_code"].tolist()) == {"C001", "C002"}
        r1 = df[df["customer_code"] == "C001"].iloc[0]
        assert int(r1["gift_count"]) == 4
        assert "GIFT LIV (x2)" in r1["gift_names"]
        assert "(36)Non Stick Cookware 3PcSet" in r1["gift_names"]
        assert "TATA TEA" in r1["gift_names"]

        r2 = df[df["customer_code"] == "C002"].iloc[0]
        assert int(r2["gift_count"]) == 6
        for g in ("BEDSHEET", "GIFT- LOCK KEY", "GIFT-AARA", "GIFT-CALC", "GIFT-TORRENT", "GIFTA-TROLLEYBAG"):
            assert g in r2["gift_names"]
    finally:
        con.close()


def test_compute_customer_profit_from_snapshot(tmp_path: Path):
    import pandas as pd
    from types import SimpleNamespace
    from core.database import init_db
    from core.sales_calculations import compute_customer_profit_from_snapshot

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        con.execute(
            """INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology)
               VALUES ('s1', 'missing.zip', 'abc', '2026-12-09', '2026-12-09', 'ready', 'v3')"""
        )
        con.execute(
            """INSERT INTO product_commercial_catalog
               (snapshot_key, product_code, product_name, rate_ptr, prate, mrp)
               VALUES ('s1', 'P1', 'DOLO 650', 25.0, 20.0, 30.0)"""
        )
        con.execute(
            """INSERT INTO invoice_lines
               (snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount)
               VALUES ('s1', 'C001|2026-12-01|INV1', 'C001', '2026-12-01', 'P1', 'DOLO 650', 250.0)"""
        )
        con.commit()
        cust_df = pd.DataFrame([{"code": "C001", "customer_name": "Test Medical", "city": "Padampur"}])
        snap = SimpleNamespace(snapshot_key="s1", source_file="missing.zip", cutoff_date="2026-12-09")
        prof = compute_customer_profit_from_snapshot(con, tmp_path / "snapshots", snap, cust_df)
        assert len(prof) == 1
        row = prof.iloc[0]
        assert float(row["sold_amount"]) == 250.0
        assert float(row["purchase_cost"]) == 200.0
        assert float(row["profit_amount"]) == 50.0
        assert float(row["margin_pct"]) == 20.0
    finally:
        con.close()


def test_aarawacrm_whatsapp_gateway_integration(tmp_path: Path, monkeypatch):
    import io
    import json
    import pandas as pd
    import urllib.request
    from core.database import init_db
    from core.messaging_engine import (
        dispatch_aarawacrm_batch,
        load_message_dispatch_log,
        load_messaging_webhook_settings,
        save_messaging_webhook_settings,
        sync_contacts_to_aarawacrm,
        test_aarawacrm_connection,
    )
    from core.auth import create_first_admin

    captured: list[tuple[str, str, dict | None, str]] = []

    class _FakeResp:
        def __init__(self, status: int, body: dict):
            self.status = status
            self._raw = json.dumps(body).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=10):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        captured.append((req.get_method(), req.full_url, body, req.get_header("Authorization") or ""))
        if req.full_url.endswith("/api/v1/me"):
            return _FakeResp(200, {"data": {"account_id": "acc_1", "scopes": ["messages:send", "contacts:write"]}})
        if req.full_url.endswith("/api/v1/contacts"):
            return _FakeResp(201, {"data": {"contact_id": "ct_1"}})
        return _FakeResp(201, {"data": {"message_id": "msg_1"}})

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        uid = create_first_admin(
            con,
            username="admin1",
            display_name="Admin One",
            password="AdminPass#2026",
            password_confirmation="AdminPass#2026",
        )
        save_messaging_webhook_settings(
            con,
            {
                "gateway_mode": "aarawacrm",
                "webhook_enabled": True,
                "aarawacrm_base_url": "https://crm.example.com/",
                "aarawacrm_api_key": "wacrm_live_testkey",
                "default_country_code": "91",
            },
            acting_user_id=uid,
        )
        cfg = load_messaging_webhook_settings(con)
        assert cfg["gateway_mode"] == "aarawacrm"

        me_res = test_aarawacrm_connection(cfg["aarawacrm_base_url"], cfg["aarawacrm_api_key"])
        assert me_res["ok"] is True

        cust_df = pd.DataFrame(
            [{"code": "C001", "customer_name": "Sri Krishna Medicals", "whatsapp_number": "9533762508", "segment": "Champion", "city": "Padampur"}]
        )
        sync_res = sync_contacts_to_aarawacrm(con, cust_df, base_url=cfg["aarawacrm_base_url"], api_key=cfg["aarawacrm_api_key"])
        assert sync_res == {"synced": 1, "failed": 0, "skipped_no_phone": 0}

        aud_df = pd.DataFrame(
            [
                {
                    "customer_code": "C001",
                    "customer_name": "Sri Krishna Medicals",
                    "whatsapp_number": "9533762508",
                    "segment": "Champion",
                    "campaign_type": "Payment Reminder",
                    "template_name": "Due Reminder",
                    "rendered_message": "Hello Sri Krishna Medicals, please clear overdue.",
                }
            ]
        )
        disp_res = dispatch_aarawacrm_batch(
            con,
            aud_df,
            base_url=cfg["aarawacrm_base_url"],
            api_key=cfg["aarawacrm_api_key"],
            actor="admin1",
        )
        assert disp_res == {"sent": 1, "failed": 0, "skipped_no_phone": 0}
        assert captured[-1][0] == "POST"
        assert captured[-1][1] == "https://crm.example.com/api/v1/messages"
        assert captured[-1][2]["to"] == "+919533762508"
        assert captured[-1][3] == "Bearer wacrm_live_testkey"

        log_df = load_message_dispatch_log(con, limit=10)
        assert not log_df.empty
        assert log_df.iloc[0]["channel"] == "AaraWACRM (/api/v1)"
        assert log_df.iloc[0]["status"] == "Sent"
    finally:
        con.close()


def test_multi_fy_snapshot_growth_and_prediction(tmp_path: Path):
    from core.database import infer_financial_year, init_db
    from core.sales_calculations import compute_multi_fy_growth_and_forecast

    assert infer_financial_year("2025-03-31") == "FY24-25"
    assert infer_financial_year("2025-04-01") == "FY25-26"
    assert infer_financial_year("2026-12-06") == "FY26-27"

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(snapshots)").fetchall()}
        assert "financial_year" in cols
        assert "is_historical_fy" in cols

        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('fy2425', 'fy2425.zip', 'h1', '2026-12-11', '2025-03-31', 'Validated', 'v3', 'FY24-25', 1)"""
        )
        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('fy2526', 'fy2526.zip', 'h2', '2026-12-11', '2026-03-31', 'Validated', 'v3', 'FY25-26', 1)"""
        )
        for m, val in [("2024-04", 500000), ("2024-05", 520000), ("2024-06", 540000)]:
            con.execute("INSERT INTO monthly_sales VALUES ('fy2425', ?, ?, 50, 20)", (m, val))
        for m, val in [("2025-04", 600000), ("2025-05", 624000), ("2025-06", 648000)]:
            con.execute("INSERT INTO monthly_sales VALUES ('fy2526', ?, ?, 60, 25)", (m, val))
        con.commit()

        res = compute_multi_fy_growth_and_forecast(con, forecast_months=6)
        fy_df = res["fy_summary"]
        assert list(fy_df["financial_year"]) == ["FY24-25", "FY25-26"]
        assert float(fy_df.iloc[1]["yoy_growth_pct"]) == 20.0
        assert len(res["forecast"]) == 6
        assert res["current_fy"] == "FY25-26"
        assert float(res["projected_current_fy_sales"]) > float(res["current_fy_ytd_sales"])
    finally:
        con.close()


def test_multi_fy_customer_and_product_growth_prediction(tmp_path: Path):
    from core.database import init_db
    from core.sales_calculations import (
        compute_multi_fy_customer_growth_and_forecast,
        compute_multi_fy_product_growth_and_forecast,
    )

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('fy2425', 'fy2425.zip', 'h1', '2026-12-11', '2025-03-31', 'Validated', 'v3', 'FY24-25', 1)"""
        )
        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('fy2526', 'fy2526.zip', 'h2', '2026-12-11', '2026-03-31', 'Validated', 'v3', 'FY25-26', 1)"""
        )
        # Invoices & invoice_lines across FY24-25 and FY25-26
        invs = [
            ("fy2425", "C001|2024-04-10|V1", "C001", "2024-04-10", 10000.0),
            ("fy2425", "C001|2024-05-10|V2", "C001", "2024-05-10", 10000.0),
            ("fy2526", "C001|2025-04-10|V3", "C001", "2025-04-10", 15000.0),
            ("fy2526", "C001|2025-05-10|V4", "C001", "2025-05-10", 15000.0),
        ]
        con.executemany(
            "INSERT INTO invoice_sales (snapshot_key, invoice_key, customer_code, invoice_date, final_amount) VALUES (?,?,?,?,?)",
            invs,
        )
        lines = [
            ("fy2425", "C001|2024-04-10|V1", "C001", "2024-04-10", "P1", "DOLO 650", 10000.0),
            ("fy2425", "C001|2024-05-10|V2", "C001", "2024-05-10", "P1", "DOLO 650", 10000.0),
            ("fy2526", "C001|2025-04-10|V3", "C001", "2025-04-10", "P1", "DOLO 650", 15000.0),
            ("fy2526", "C001|2025-05-10|V4", "C001", "2025-05-10", "P1", "DOLO 650", 15000.0),
        ]
        con.executemany(
            "INSERT INTO invoice_lines (snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount) VALUES (?,?,?,?,?,?,?)",
            lines,
        )
        con.commit()

        cres = compute_multi_fy_customer_growth_and_forecast(con, forecast_months=6)
        assert not cres["summary"].empty
        crow = cres["summary"].iloc[0]
        assert crow["customer_code"] == "C001"
        assert float(crow["yoy_run_rate_pct"]) == 50.0
        assert float(crow["predicted_next_sales"]) > 0.0

        pres = compute_multi_fy_product_growth_and_forecast(con, forecast_months=6)
        assert not pres["summary"].empty
        prow = pres["summary"].iloc[0]
        assert prow["product_code"] == "P1"
        assert prow["product_name"] == "DOLO 650"
        assert float(prow["yoy_run_rate_pct"]) == 50.0
        assert float(prow["predicted_next_sales"]) > 0.0
    finally:
        con.close()


def test_bi_kpi_justification_scorecard(tmp_path: Path):
    import pandas as pd
    from types import SimpleNamespace
    from core.database import init_db
    from core.sales_calculations import compute_bi_kpi_justification_scorecard

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('s1', 'missing.zip', 'h1', '2026-12-12', '2026-12-12', 'Validated', 'v3', 'FY26-27', 0)"""
        )
        for m, v in [("2026-04", 500000), ("2026-05", 520000), ("2026-06", 540000), ("2026-07", 560000), ("2026-08", 580000), ("2026-09", 600000), ("2026-10", 620000)]:
            con.execute("INSERT INTO monthly_sales VALUES ('s1', ?, ?, 50, 20)", (m, v))
        con.commit()
        cust_df = pd.DataFrame([{"code": "C001", "customer_name": "Med Store", "total_sales": 100000.0}])
        monthly_df = pd.DataFrame([{"month": "2026-10", "sales": 620000.0, "invoices": 50, "customers": 20}])
        snap = SimpleNamespace(snapshot_key="s1", source_file="missing.zip", cutoff_date="2026-12-12")
        res = compute_bi_kpi_justification_scorecard(con, tmp_path / "snapshots", snap, cust_df, monthly_df, {})
        assert res["mape_pct"] is not None
        assert len(res["backtest_df"]) == 3
        assert len(res["scorecard_df"]) == 15
    finally:
        con.close()


def test_company_wise_forecast_and_quarterly_demands(tmp_path: Path):
    from core.database import init_db
    from core.sales_calculations import (
        compute_multi_fy_company_growth_and_forecast,
        compute_quarterly_growth_and_product_demand,
    )

    data_dir = tmp_path / "data"
    con = init_db(data_dir / "test.sqlite", data_dir, tmp_path / "snapshots", tmp_path / "backups")
    try:
        con.execute(
            """INSERT INTO snapshots
               (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, methodology, financial_year, is_historical_fy)
               VALUES ('s1', 'missing.zip', 'h1', '2026-12-12', '2026-12-12', 'Validated', 'v3', 'FY26-27', 0)"""
        )
        con.execute(
            """INSERT INTO products
               (snapshot_key, code, product_name, manufacturer, brand)
               VALUES ('s1', 'P1', 'DOLO 650', 'Micro Labs', 'Micro')"""
        )
        con.executemany(
            "INSERT INTO invoice_lines (snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount) VALUES (?,?,?,?,?,?,?)",
            [
                ("s1", "C1|2026-04-10|V1", "C1", "2026-04-10", "P1", "DOLO 650", 10000.0),
                ("s1", "C1|2026-07-10|V2", "C1", "2026-07-10", "P1", "DOLO 650", 15000.0),
                ("s1", "C1|2026-10-10|V3", "C1", "2026-10-10", "P1", "DOLO 650", 21000.0),
            ],
        )
        con.commit()

        comp_res = compute_multi_fy_company_growth_and_forecast(con, archive_dir=tmp_path / "snapshots", forecast_months=3)
        assert not comp_res["summary"].empty
        assert comp_res["summary"].iloc[0]["company_name"] == "Micro Labs"
        assert float(comp_res["summary"].iloc[0]["predicted_next_sales"]) > 0.0

        qd = compute_quarterly_growth_and_product_demand(con, archive_dir=tmp_path / "snapshots")
        ov = qd["overall_quarterly"]
        assert list(ov["fy_quarter"]) == ["FY26-27 Q1", "FY26-27 Q2", "FY26-27 Q3"]
        assert float(ov.iloc[1]["qoq_growth_pct"]) == 50.0
        assert float(ov.iloc[2]["qoq_growth_pct"]) == 40.0
        pq = qd["product_quarterly_summary"]
        assert not pq.empty
        assert pq.iloc[0]["peak_quarter"] == "FY26-27 Q3"
    finally:
        con.close()

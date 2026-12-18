"""Unit tests for MR role, company assignments, traceability, customer worth forecast, and demand prediction."""

from __future__ import annotations

from pathlib import Path

from core.auth import (
    create_first_admin,
    create_user,
    get_allowed_sections,
    get_mr_assigned_companies,
    get_mr_assignments,
    set_mr_assigned_companies,
    set_mr_assignments,
)
from core.database import init_db
from core.mr_intelligence import (
    forecast_mr_customer_worth,
    load_mr_scoped_purchase_sale,
    load_mr_stock_traceability,
    predict_mr_monthly_product_demand,
)


def _seed_mr_db(tmp_path: Path):
    con = init_db(tmp_path / "test_mr.sqlite")
    admin_id = create_first_admin(
        con,
        username="admin1",
        display_name="Admin One",
        password="AdminPassword123!",
        password_confirmation="AdminPassword123!",
    )
    mr_id = create_user(
        con,
        username="mr_cipla",
        display_name="Cipla MR",
        role="MR",
        password="MrPassword123!",
        password_confirmation="MrPassword123!",
        acting_user_id=admin_id,
    )

    con.execute(
        """INSERT INTO snapshots(snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status)
           VALUES ('s1', 'seed.zip', 'abc', '2026-12-15T10:00:00', '2026-12-15', 'Active')"""
    )
    con.executemany(
        """INSERT INTO inventory_products(
               snapshot_key, product_code, product_name, category, unit,
               opening_qty, purchase_qty, sales_qty, sales_return_qty, purchase_return_qty,
               closing_qty, expected_closing_qty, stock_difference, quantity_confidence,
               sales_days_90d, sales_qty_90d, movement_class, stock_coverage_days,
               stock_alert_severity, suggested_reorder_qty, stock_value,
               calculation_version, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            ("s1", "P1", "Cipla Tab 10", "Gen", "TAB", 20, 100, 110, 0, 0, 10, 10, 0, "Exact", 20, 110, "Fast moving", 5, "Critical", 50, 100, "2.0", "2026-12-15"),
            ("s1", "P2", "Sun Cap 20", "Gen", "CAP", 10, 50, 20, 0, 0, 40, 40, 0, "Exact", 5, 20, "Moving", 30, "Normal", 0, 400, "2.0", "2026-12-15"),
        ],
    )
    con.executemany(
        """INSERT INTO product_commercial_catalog(
               snapshot_key, product_code, product_name, gcode, prate, rate_ptr, mrp
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            ("s1", "P1", "Cipla Tab 10", "CIPLA", 10.0, 15.0, 20.0),
            ("s1", "P2", "Sun Cap 20", "SUN", 20.0, 30.0, 40.0),
        ],
    )
    con.executemany(
        """INSERT INTO customers(snapshot_key, code, customer_name, city, area)
           VALUES (?, ?, ?, ?, ?)""",
        [
            ("s1", "SUP_CIPLA", "Multi-Brand Stockist", "Cuttack", "Link Rd"),
            ("s1", "SUP_CIPLA2", "Cipla Direct Depot", "Cuttack", "Choudhury Bazar"),
            ("s1", "C1", "Sri Sai Medical", "Padampur", "College Rd"),
            ("s1", "C2", "Maa Tara Pharma", "Bargarh", "Main Rd"),
        ],
    )
    con.executemany(
        """INSERT INTO inventory_movements(
               snapshot_key, movement_date, product_code, batch_number, movement_type,
               source_voucher, quantity_in, quantity_out, signed_quantity, unit,
               customer_code, supplier_code, confidence, source_key
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            ("s1", "2026-10-05", "P1", "B1", "Purchase", "PV1", 40.0, 0.0, 40.0, "TAB", None, "SUP_CIPLA", "Exact", "m1"),
            ("s1", "2026-11-05", "P1", "B1", "Purchase", "PV2", 60.0, 0.0, 60.0, "TAB", None, "SUP_CIPLA2", "Exact", "m2"),
            ("s1", "2026-10-12", "P1", "B1", "Sale", "SV1", 0.0, 20.0, -20.0, "TAB", "C1", None, "Exact", "m3"),
            ("s1", "2026-11-15", "P1", "B1", "Sale", "SV2", 0.0, 40.0, -40.0, "TAB", "C1", None, "Exact", "m4"),
            ("s1", "2026-12-10", "P1", "B1", "Sale", "SV3", 0.0, 50.0, -50.0, "TAB", "C1", None, "Exact", "m5"),
            ("s1", "2026-10-08", "P2", "B2", "Purchase", "PV3", 50.0, 0.0, 50.0, "CAP", None, "SUP_CIPLA", "Exact", "m6"),
            ("s1", "2026-10-20", "P2", "B2", "Sale", "SV4", 0.0, 20.0, -20.0, "CAP", "C2", None, "Exact", "m7"),
        ],
    )
    con.executemany(
        """INSERT INTO invoice_lines(
               snapshot_key, invoice_key, customer_code, invoice_date, product_code, product_name, line_amount
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            ("s1", "SV1", "C1", "2026-10-12", "P1", "Cipla Tab 10", 300.0),
            ("s1", "SV2", "C1", "2026-11-15", "P1", "Cipla Tab 10", 600.0),
            ("s1", "SV3", "C1", "2026-12-10", "P1", "Cipla Tab 10", 750.0),
            ("s1", "SV4", "C2", "2026-10-20", "P2", "Sun Cap 20", 600.0),
        ],
    )
    con.commit()
    return con, admin_id, mr_id


def test_mr_role_assignments_traceability_and_forecasts(tmp_path: Path):
    con, admin_id, mr_id = _seed_mr_db(tmp_path)
    try:
        assert "MR Portal" in get_allowed_sections("MR")
        assert "Mobile Field App" in get_allowed_sections("MR")

        assigned = set_mr_assigned_companies(
            con,
            user_id=mr_id,
            companies=["CIPLA"],
            acting_user_id=admin_id,
        )
        assert assigned == ["CIPLA"]
        assert get_mr_assigned_companies(con, mr_id) == ["CIPLA"]

        # Scoped purchase/sale includes CIPLA (multiple suppliers) and excludes SUN (P2) even though SUP_CIPLA supplies both
        scoped = load_mr_scoped_purchase_sale(con, "s1", assigned)
        assert set(scoped["product_code"].unique()) == {"P1"}
        assert set(scoped["company"].unique()) == {"CIPLA"}
        assert set(scoped["supplier_name"].unique()) == {"Multi-Brand Stockist", "Cipla Direct Depot"}

        # End-to-end traceability shows both supplier_name and customer_name on Sale rows
        trace = load_mr_stock_traceability(con, "s1", assigned)
        assert set(trace["product_code"].unique()) == {"P1"}
        sale_rows = trace[trace["movement_type"] == "Sale"]
        assert (sale_rows["supplier_name"] == "Cipla Direct Depot").all()
        assert (sale_rows["customer_name"] == "Sri Sai Medical").all()

        # Specific supplier trait: CIPLA + Multi-Brand Stockist excludes Cipla Direct Depot
        spec_traits = set_mr_assignments(
            con,
            user_id=mr_id,
            assignments=[("CIPLA", "Multi-Brand Stockist")],
            acting_user_id=admin_id,
        )
        assert get_mr_assignments(con, mr_id) == [{"company_name": "CIPLA", "supplier_name": "Multi-Brand Stockist"}]
        scoped_spec = load_mr_scoped_purchase_sale(con, "s1", spec_traits)
        assert set(scoped_spec["supplier_name"].unique()) == {"Multi-Brand Stockist"}
        assert set(scoped_spec["company"].unique()) == {"CIPLA"}

        # Customer persona & monthly/yearly worth forecast (C1 only, excludes C2)
        cust_fc = forecast_mr_customer_worth(con, "s1", assigned)
        assert list(cust_fc["customer_code"]) == ["C1"]
        assert cust_fc.iloc[0]["total_actual_sales"] == 1650.0
        assert cust_fc.iloc[0]["avg_monthly_worth"] == 550.0
        assert cust_fc.iloc[0]["projected_yearly_worth"] == 6600.0
        assert cust_fc.iloc[0]["customer_persona"] == "Steady Core Chemist"

        # Monthly product demand prediction (0.5*50 + 0.3*40 + 0.2*20 = 41.0)
        dem = predict_mr_monthly_product_demand(con, "s1", assigned)
        assert len(dem) == 1
        assert dem.iloc[0]["product_code"] == "P1"
        assert dem.iloc[0]["predicted_next_month_demand"] == 41.0
        assert dem.iloc[0]["current_closing_stock"] == 10.0
        assert dem.iloc[0]["recommended_stockist_order_qty"] == 52.0
        assert dem.iloc[0]["stockist_action"].startswith("Urgent")
    finally:
        con.close()


def test_mr_mobile_login_and_bootstrap_pack(tmp_path: Path):
    from core.mobile_sync import build_mobile_bootstrap_payload, issue_mobile_session_token

    con, admin_id, mr_id = _seed_mr_db(tmp_path)
    try:
        set_mr_assigned_companies(
            con,
            user_id=mr_id,
            companies=["CIPLA"],
            acting_user_id=admin_id,
        )
        sess = issue_mobile_session_token(
            con,
            username="mr_cipla",
            password="MrPassword123!",
            device_label="Test Phone",
        )
        assert sess is not None
        assert sess["token"]
        assert sess["user"]["role"] == "MR"

        from core.inventory_intelligence import save_product_photo

        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        save_product_photo(
            con,
            product_code="P1",
            product_name="Cipla Tab 10",
            filename="p1.png",
            mime_type="image/png",
            image_bytes=png_1x1,
            updated_by="admin1",
        )
        pack = build_mobile_bootstrap_payload(con, user=sess["user"], snapshot_key="s1")
        assert "P1" in pack.get("product_photos", {})
        mr_pack = pack.get("mr_pack")
        assert mr_pack is not None
        assert mr_pack["assigned_companies"] == ["CIPLA"]
        assert mr_pack["assigned_traits"] == ["CIPLA (All Suppliers)"]
        assert mr_pack["summary"]["sku_count"] == 1
        assert mr_pack["summary"]["customer_count"] == 1
        assert len(mr_pack["traceability"]) > 0
        assert all(t["company"] == "CIPLA" for t in mr_pack["traceability"])
        sale_traces = [t for t in mr_pack["traceability"] if t["movement_type"] == "Sale"]
        assert all(t["value"] > 0 for t in sale_traces)
        assert len(mr_pack["sales_ledger"]) == 3
        assert len(mr_pack["monthly_status"]) >= 3
        assert mr_pack["customer_forecasts"][0]["customer_code"] == "C1"
        assert mr_pack["demand_forecasts"][0]["product_code"] == "P1"
        assert mr_pack["item_profitability"][0]["product_code"] == "P1"

        from core.mr_intelligence import build_mr_stock_excel_df, export_mr_stock_excel_bytes

        xl_df = build_mr_stock_excel_df(con, "s1", ["CIPLA"])
        assert list(xl_df.columns) == [
            "item",
            "opening qty",
            "opening value",
            "receipt qty",
            "receipt value",
            "Closing qty",
            "Closing value",
        ]
        assert len(xl_df) == 1
        assert xl_df.iloc[0]["item"] == "Cipla Tab 10"
        assert xl_df.iloc[0]["opening qty"] == 20.0
        assert xl_df.iloc[0]["receipt qty"] == 100.0
        assert xl_df.iloc[0]["Closing qty"] == 10.0
        xl_bytes = export_mr_stock_excel_bytes(con, "s1", ["CIPLA"])
        assert len(xl_bytes) > 500

        # Scheme eligibility: default excludes Livin, Aimil, Jupitor, Himalaya, Seamark, Dabur
        from core.mr_intelligence import (
            get_scheme_eligibility_config,
            is_product_scheme_eligible,
            save_scheme_eligibility_config,
        )

        def_cfg = get_scheme_eligibility_config(con)
        assert is_product_scheme_eligible("LIVIN FORMULATIONS", "X1", "LIVINAC P", def_cfg) is False
        assert is_product_scheme_eligible("AIMIL PHARMA", "X2", "NEERI", def_cfg) is False
        assert is_product_scheme_eligible("JUPITOR", "X3", "JUP TAB", def_cfg) is False
        assert is_product_scheme_eligible("HIMALAYA", "X4", "LIV 52", def_cfg) is False
        assert is_product_scheme_eligible("SEAMARK", "X5", "SEA CAP", def_cfg) is False
        assert is_product_scheme_eligible("DABUR", "X6", "CHYAWAN", def_cfg) is False
        assert is_product_scheme_eligible("CIPLA", "P1", "Cipla Tab 10", def_cfg) is True
        assert "Basket Combo" in mr_pack["customer_forecasts"][0]["suggested_scheme"]

        # Server override: restrict allowed_companies to SUN only -> CIPLA excluded
        save_scheme_eligibility_config(con, allowed_companies=["SUN"], updated_by="admin1")
        cust_fc2 = forecast_mr_customer_worth(con, "s1", ["CIPLA"])
        assert cust_fc2.iloc[0]["suggested_scheme"].startswith("No Scheme")
    finally:
        con.close()

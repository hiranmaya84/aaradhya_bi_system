"""v1.9.0 Phase 1 Acceptance Tests: Data Discovery, Schema Mapping, Governance, Unit Conversions, and Data Quality Centre."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.auth import create_first_admin, create_user
from core.config import load_config
from core.data_import import analyze_zip
from core.data_quality import (
    check_unit_compatibility,
    classify_confidence_band,
    evaluate_snapshot_data_quality,
    load_calculation_audit,
    load_module_config,
    load_snapshot_data_quality,
    load_unit_conversions,
    normalize_unit_label,
    save_snapshot_data_quality,
    set_module_config,
    upsert_product_unit_conversion,
)
from core.database import init_db, load_snapshots, save_snapshot
from core.marg_schema_map import SCHEMA_MAPPING_VERSION, discover_marg_zip_schema
from core.migrations import CURRENT_SCHEMA_VERSION, get_schema_version

APP_PATH = PROJECT_ROOT / "app.py"
SEED_ZIP = PROJECT_ROOT / "seed" / "MARG-EXPORT021126.zip"
STRONG_PW = "StrongPass#2026"


def _make_zip(tables: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in tables.items():
            zf.writestr(f"MARG_EXPORT/{name}", content)
    return buf.getvalue()


def test_p1_01_to_14_schema_discovery_governance_unit_conversions_and_determinism(tmp_path: Path):
    """Verify P1-01..P1-14 Phase 1 foundation requirements on real Marg seed and synthetic edge-case ZIPs."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    con = init_db(data_dir / "test.sqlite", data_dir, archive_dir, backup_dir)
    cfg = load_config()
    try:
        assert get_schema_version(con) == CURRENT_SCHEMA_VERSION == 10
        admin_id = create_first_admin(
            con, username="admin1", display_name="Admin One", password=STRONG_PW, password_confirmation=STRONG_PW
        )
        rep_id = create_user(
            con,
            username="rep1",
            display_name="Rep One",
            role="Sales Representative",
            password=STRONG_PW,
            password_confirmation=STRONG_PW,
            acting_user_id=admin_id,
        )

        # P1-01 & Real Seed Discovery: valid ZIP with pro.csv, probat.csv, mdis.csv, dis.csv, order.csv
        seed_raw = SEED_ZIP.read_bytes()
        disc_seed = discover_marg_zip_schema(seed_raw, cfg=cfg)
        assert disc_seed["schema_mapping_version"] == SCHEMA_MAPPING_VERSION
        assert not disc_seed["missing_required"]
        assert disc_seed["module_readiness"]["Inventory & Batch Expiry"] is True
        assert disc_seed["module_readiness"]["Sales & Customer BI"] is True
        assert "S" in disc_seed["mdis_types"]

        dq_seed = evaluate_snapshot_data_quality(seed_raw, cfg=cfg, con=con)
        mods = dq_seed["modules"].set_index("module")
        assert mods.loc["Sales & Invoices", "quality_pct"] >= 95.0
        assert mods.loc["Sales & Invoices", "confidence_band"] == "High confidence"
        # Seed export pro.BALANCE == SUM(probat.BALANCE) matches, while negative stock / missing EXP are explicitly surfaced
        assert mods.loc["Inventory & Stock Control", "available"] == True
        assert mods.loc["Batch & Expiry", "available"] == True

        res_seed = analyze_zip(seed_raw, SEED_ZIP.name)
        ok, snap_key = save_snapshot(con, archive_dir, res_seed, SEED_ZIP.name, seed_raw, acting_user_id=admin_id)
        assert ok

        # P1-02: Identical ZIP duplicate rejected
        ok_dup, dup_msg = save_snapshot(con, archive_dir, res_seed, SEED_ZIP.name, seed_raw, acting_user_id=admin_id)
        assert not ok_dup and "duplicate" in dup_msg.lower()

        # P1-13: Deterministic Data Quality persistence & calculation_audit
        save_snapshot_data_quality(con, snapshot_key=snap_key, dq_result=dq_seed, run_by="admin1")
        dq_loaded_1 = load_snapshot_data_quality(con, snap_key)
        save_snapshot_data_quality(con, snapshot_key=snap_key, dq_result=evaluate_snapshot_data_quality(seed_raw, cfg=cfg, con=con), run_by="admin1")
        dq_loaded_2 = load_snapshot_data_quality(con, snap_key)
        assert list(dq_loaded_1["quality_pct"]) == list(dq_loaded_2["quality_pct"])
        calc_logs = load_calculation_audit(con, snapshot_key=snap_key)
        assert not calc_logs.empty
        assert set(calc_logs["run_status"]) == {"Success"}

        # P1-03: Corrupted ZIP rejected with ValueError
        with pytest.raises(ValueError, match="not a valid Marg export ZIP"):
            discover_marg_zip_schema(b"not-a-zip")

        # P1-04: Missing required CSV rejected cleanly
        missing_req_zip = _make_zip({"pro.csv": "CODE,PRODUCT\n1,ItemA\n"})
        with pytest.raises(ValueError, match="Missing required Marg CSV"):
            evaluate_snapshot_data_quality(missing_req_zip, cfg=cfg, con=con)

        # P1-05: Missing optional probat.csv marks Inventory & Batch Expiry unavailable cleanly without crashing
        no_probat_zip = _make_zip(
            {
                "pro.csv": "CODE,PRODUCT,UNIT,BALANCE\nP1,Prod 1,PCS,10\n",
                "order.csv": "ORDNO,PARNAM,CITY,AREA\nC001,Chemist One,Padampur,Main\n",
                "mdis.csv": "TYPE,CODEP,DATE,VCN,FINAL,MR\nS,C001,10-11-2026,S001,500.0,\n",
                "dis.csv": "CODEP,VCN,DATE,CODE,QTY,AMMMOUNT\nC001,S001,10-11-2026,P1,5,500.0\n",
            }
        )
        dq_no_bat = evaluate_snapshot_data_quality(no_probat_zip, cfg=cfg, con=con)
        no_bat_mods = dq_no_bat["modules"].set_index("module")
        assert no_bat_mods.loc["Inventory & Stock Control", "available"] == False
        assert no_bat_mods.loc["Batch & Expiry", "available"] == False
        # P1-10: Unmapped salesman routes to unassigned invoices cleanly
        assert no_bat_mods.loc["Salesman Attribution", "confidence_band"] == "Restricted"
        assert no_bat_mods.loc["Salesman Attribution", "numerator"] == 0

        # P1-06..P1-09 & P1-14: Invalid dates, invalid numeric values, missing/dup product codes, negative stock, missing expiry
        edge_zip = _make_zip(
            {
                "pro.csv": (
                    "CODE,PRODUCT,UNIT,BALANCE\n"
                    "P1,Prod 1,PCS,-5\n"
                    "P1,Prod 1 Dup,PCS,5\n"
                    ",Blank Prod,PCS,abc\n"
                ),
                "probat.csv": (
                    "CODE,PRODUCT,UNIT,BALANCE,BATCHNO,EXP\n"
                    "P1,Prod 1,PCS,-5,B1,\n"
                    "P1,Prod 1,PCS,5,B1,bad-date\n"
                ),
                "order.csv": "ORDNO,PARNAM,CITY,AREA\nC001,Chemist One,Padampur,Main\n",
                "mdis.csv": (
                    "TYPE,CODEP,DATE,VCN,FINAL,MR\n"
                    "S,C001,10-11-2026,S001,500.0,REP1\n"
                    "S,C001,10-11-2026,S001,500.0,REP1\n"
                    "S,C001,bad-date,,not-num,\n"
                ),
                "dis.csv": "CODEP,VCN,DATE,CODE,QTY,AMMMOUNT\nC001,S001,10-11-2026,P1,5,500.0\n",
            }
        )
        dq_edge = evaluate_snapshot_data_quality(edge_zip, cfg=cfg, con=con)
        edge_exc_rules = set(dq_edge["exceptions"]["rule"].tolist())
        assert "Missing or duplicate product code" in edge_exc_rules
        assert "Negative product stock balance" in edge_exc_rules
        assert "Missing or unparseable EXP date" in edge_exc_rules
        assert "Duplicate invoice identity" in edge_exc_rules

        # P1-11: Unit formatting equivalence vs mixed unapproved units suppression
        assert normalize_unit_label("Pcs") == "PCS"
        assert normalize_unit_label("1PC") == "PCS"
        unapproved = check_unit_compatibility(["PCS", "BOX"], product_code="P1")
        assert unapproved["compatible"] is False

        # Permission check on unit conversions & module_config
        with pytest.raises(PermissionError):
            upsert_product_unit_conversion(
                con,
                product_code="P1",
                source_unit="BOX",
                target_unit="PCS",
                multiplier=10,
                valid_from="2026-04-01",
                acting_user_id=rep_id,
            )
        upsert_product_unit_conversion(
            con,
            product_code="P1",
            source_unit="BOX",
            target_unit="PCS",
            multiplier=10,
            valid_from="2026-04-01",
            acting_user_id=admin_id,
        )
        convs = load_unit_conversions(con, active_only=True)
        approved = check_unit_compatibility(["PCS", "BOX"], product_code="P1", conversions_df=convs, target_unit="PCS")
        assert approved["compatible"] is True
        assert approved["multipliers"]["BOX"] == 10.0

        set_module_config(con, config_key="inventory.expiry_horizon_days", config_value=90, acting_user_id=admin_id)
        mcfg = load_module_config(con)
        assert "inventory.expiry_horizon_days" in set(mcfg["config_key"])
        assert classify_confidence_band(95.0, cfg) == "High confidence"
        assert classify_confidence_band(85.0, cfg) == "Review recommended"
        assert classify_confidence_band(79.9, cfg) == "Restricted"

        # P1-12 & P1-14: Second distinct ZIP creates separate snapshot without mutating Snapshot 1
        second_zip = _make_zip(
            {
                "pro.csv": "CODE,PRODUCT,UNIT,BALANCE\nP1,Prod 1,PCS,20\n",
                "order.csv": "ORDNO,PARNAM,CITY,AREA\nC001,Chemist One,Padampur,Main\n",
                "mdis.csv": "TYPE,CODEP,DATE,VCN,FINAL,MR\nS,C001,15-11-2026,S002,750.0,REP1\n",
                "dis.csv": "CODEP,VCN,DATE,CODE,QTY,AMMMOUNT\nC001,S002,15-11-2026,P1,7,750.0\n",
            }
        )
        res2 = analyze_zip(second_zip, "MARG-EXPORT151126.zip")
        ok2, snap2 = save_snapshot(con, archive_dir, res2, "MARG-EXPORT151126.zip", second_zip, acting_user_id=admin_id)
        assert ok2 and snap2 != snap_key
        assert len(load_snapshots(con)) == 2
    finally:
        con.close()


def test_apptest_data_quality_centre_and_unit_conversions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify Data Quality Centre renders inside Data & Audit Centre and unit conversions save cleanly in Settings."""
    data_dir = tmp_path / "data"
    archive_dir = tmp_path / "snapshots"
    backup_dir = tmp_path / "backups"
    log_dir = tmp_path / "logs"
    db_path = data_dir / "aaradhya_intelligence.sqlite"

    monkeypatch.setenv("AARADHYA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AARADHYA_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("AARADHYA_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("AARADHYA_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AARADHYA_DB_PATH", str(db_path))
    st.cache_resource.clear()

    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=45).run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value("Admin One")
        at.text_input[2].set_value(STRONG_PW)
        at.text_input[3].set_value(STRONG_PW)
        at.form_submit_button[0].click().run()
        at.text_input[0].set_value("admin1")
        at.text_input[1].set_value(STRONG_PW)
        at.form_submit_button[0].click().run()
        assert not at.exception

        at.radio(key="main_nav_section").set_value("Data & Audit Centre").run()
        assert not at.exception
        assert not at.error
        assert any("Data Quality Centre" in s.value for s in at.subheader)

        at.radio(key="main_nav_section").set_value("Settings & Administration").run()
        assert not at.exception
        at.text_input(key="uc_prod_code").set_value("1000001")
        at.text_input(key="uc_src_unit").set_value("BOX")
        at.text_input(key="uc_tgt_unit").set_value("PCS")
        save_conv_btn = [b for b in at.form_submit_button if "Save unit conversion" in b.label][0]
        save_conv_btn.click().run()
        assert not at.exception
        assert any("Saved unit conversion" in s.value for s in at.success)
    finally:
        st.cache_resource.clear()

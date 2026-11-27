"""Aaradhya Retail Chemist Intelligence — Streamlit entrypoint."""

from __future__ import annotations

import streamlit as st

from app_modules.action_centre import render_action_centre_tab
from app_modules.audit_view import render_audit_history_tab, render_sidebar_snapshot_upload
from app_modules.common import get_db_connection
from app_modules.customer_view import (
    render_customer_intelligence_tab,
    render_growth_ranking_tab,
    render_product_preferences_tab,
)
from app_modules.operations_reports_view import (
    render_daily_operations_tab,
    render_reports_alerts_tab,
)
from app_modules.overview_view import render_overview_kpis, render_overview_tab
from app_modules.product_intelligence import render_product_intelligence_tab
from app_modules.sales_intelligence import render_sales_intelligence_tab
from app_modules.visit_territory_view import (
    render_customer_coverage_tab,
    render_field_visits_tab,
    render_visit_conversion_tab,
)
from core.config import load_config
from core.data_import import analyze_zip
from core.database import get_app_paths, load_customers, load_monthly, load_snapshots, save_snapshot
from core.marg_parser import METHOD_VERSION

st.set_page_config(page_title="Aaradhya Retail Chemist Intelligence", page_icon="📊", layout="wide")

CFG = load_config()
PATHS = get_app_paths()
DATA_DIR = PATHS["data_dir"]
ARCHIVE_DIR = PATHS["archive_dir"]
BACKUP_DIR = PATHS["backup_dir"]
DB_PATH = PATHS["db_path"]
SEED_ZIP = PATHS["seed_zip"]

CON = get_db_connection(str(DB_PATH), str(DATA_DIR), str(ARCHIVE_DIR), str(BACKUP_DIR))

st.title("Aaradhya Retail Chemist Intelligence")
st.caption(
    "Standalone Marg ERP9 export intelligence + field visit management · Snapshot-preserving · SQLite-backed · App v1.6 (Phase 5) · Scoring methodology "
    + METHOD_VERSION
)

render_sidebar_snapshot_upload(CON, ARCHIVE_DIR)

snaps = load_snapshots(CON)
if snaps.empty and SEED_ZIP.exists():
    with st.spinner("First-run setup: importing the supplied initial Marg export…"):
        try:
            raw = SEED_ZIP.read_bytes()
            res = analyze_zip(raw, SEED_ZIP.name)
            save_snapshot(CON, ARCHIVE_DIR, res, SEED_ZIP.name, raw)
            snaps = load_snapshots(CON)
        except Exception as e:
            st.error(f"Initial seed import failed: {e}")

if snaps.empty:
    st.info("Upload your first Marg ERP9 export ZIP to create Snapshot 01.")
    st.stop()

choice_idx = st.selectbox(
    "Review snapshot",
    snaps.index.tolist(),
    format_func=lambda i: f"{snaps.loc[i, 'uploaded_at']} · {snaps.loc[i, 'source_file']} · cutoff {snaps.loc[i, 'cutoff_date']}",
)
selected = snaps.loc[choice_idx]
key = selected.snapshot_key
cust = load_customers(CON, key)
monthly = load_monthly(CON, key)
if cust.empty:
    st.error("Snapshot metadata exists but customer metrics are missing.")
    st.stop()

sales, invoices, n = render_overview_kpis(cust, selected)

tabs = st.tabs(
    [
        "Overview",
        "Sales intelligence",
        "Customer intelligence",
        "Growth ranking",
        "Product intelligence",
        "Product preferences",
        "Action centre",
        "Field visits",
        "Visit-to-sales conversion",
        "Customer coverage",
        "Daily operations control",
        "Reports & management alerts",
        "Snapshot audit & history",
    ]
)

with tabs[0]:
    render_overview_tab(cust, monthly, selected)
with tabs[1]:
    render_sales_intelligence_tab(CON, ARCHIVE_DIR, selected, key, cust, monthly, CFG)
with tabs[2]:
    render_customer_intelligence_tab(
        cust, con=CON, key=key, cutoff_date=selected.cutoff_date, cfg=CFG
    )
with tabs[3]:
    render_growth_ranking_tab(cust)
with tabs[4]:
    render_product_intelligence_tab(CON, ARCHIVE_DIR, selected, key, cust, CFG)
with tabs[5]:
    render_product_preferences_tab(CON, key, cust)
with tabs[6]:
    render_action_centre_tab(CON, key, cust, CFG)
with tabs[7]:
    render_field_visits_tab(CON, key, cust, selected=selected)
with tabs[8]:
    render_visit_conversion_tab(CON, ARCHIVE_DIR, selected, key, cust=cust)
with tabs[9]:
    render_customer_coverage_tab(CON, cust)
with tabs[10]:
    render_daily_operations_tab(CON, cust, sales)
with tabs[11]:
    render_reports_alerts_tab(CON, ARCHIVE_DIR, selected, key, cust, monthly, sales, invoices, n)
with tabs[12]:
    render_audit_history_tab(
        CON,
        selected,
        snaps,
        db_path=DB_PATH,
        archive_dir=ARCHIVE_DIR,
        backup_dir=BACKUP_DIR,
    )

st.divider()
st.caption(
    "Important: Behaviour and opportunity scores are provisional transaction-derived indicators. No credit score is produced. Customer motivations, satisfaction and competitor relationships are not inferred. Product line values use dis.AMMMOUNT and are not represented as reconciled accounting sales."
)

"""Aaradhya Retail Chemist Intelligence — Streamlit v1.6 entrypoint."""

from __future__ import annotations

import streamlit as st

from app_modules.action_centre import render_action_centre_tab
from app_modules.audit_view import render_audit_history_tab, render_sidebar_snapshot_upload
from app_modules.common import get_db_connection
from app_modules.customer_view import (
    render_customer_intelligence_tab,
    render_customer_rewards_tab,
    render_growth_ranking_tab,
    render_product_preferences_tab,
    render_receivables_ageing_tab,
    render_reorder_cadence_tab,
)
from app_modules.dashboard import render_management_dashboard
from app_modules.financial_reconciliation_view import (
    render_financial_reconciliation_dashboard,
)
from app_modules.help_view import render_help_guide_section
from app_modules.inventory_view import (
    render_expiry_control_tab,
    render_inventory_intelligence_tab,
)
from app_modules.messaging_view import render_messaging_campaigns_section
from app_modules.mobile_field_view import render_mobile_field_section
from app_modules.navigation import resolve_user_and_navigation
from app_modules.product_intelligence import (
    render_basket_cross_sell_tab,
    render_product_intelligence_tab,
)
from app_modules.reports import render_reports_and_alerts_section
from app_modules.sales_intelligence import render_sales_intelligence_tab
from app_modules.settings import render_settings_admin_section
from app_modules.visit_territory_view import (
    render_customer_coverage_tab,
    render_field_visits_tab,
    render_rep_scorecard_tab,
    render_targets_attainment_tab,
    render_visit_conversion_tab,
)
from core.audit_engine import configure_file_logger
from core.auth import has_permission
from core.config import APP_VERSION, load_config
from core.data_import import analyze_zip
from core.database import get_app_paths, load_customers, load_monthly, load_snapshots, save_snapshot
from core.marg_parser import METHOD_VERSION

st.set_page_config(page_title="Aaradhya Retail Chemist Intelligence", page_icon="📊", layout="wide")

CFG = load_config()
PATHS = get_app_paths()
APP_DIR = PATHS["app_dir"]
DATA_DIR = PATHS["data_dir"]
ARCHIVE_DIR = PATHS["archive_dir"]
BACKUP_DIR = PATHS["backup_dir"]
LOG_DIR = PATHS["log_dir"]
DB_PATH = PATHS["db_path"]
SEED_ZIP = PATHS["seed_zip"]

LOGGER = configure_file_logger(LOG_DIR)
CON = get_db_connection(str(DB_PATH), str(DATA_DIR), str(ARCHIVE_DIR), str(BACKUP_DIR))

current_user, selected_section = resolve_user_and_navigation(CON, db_path=DB_PATH)
user_id = int(current_user["user_id"])
actor = str(current_user["username"])

render_sidebar_snapshot_upload(CON, ARCHIVE_DIR, current_user)

snaps = load_snapshots(CON)
if snaps.empty and SEED_ZIP.exists():
    if has_permission(current_user.get("role"), "upload_snapshot"):
        with st.spinner("First-run setup: importing the supplied initial Marg export…"):
            try:
                raw = SEED_ZIP.read_bytes()
                res = analyze_zip(raw, SEED_ZIP.name)
                save_snapshot(CON, ARCHIVE_DIR, res, SEED_ZIP.name, raw, acting_user_id=user_id)
                snaps = load_snapshots(CON)
                LOGGER.info("Imported initial seed snapshot %s", SEED_ZIP.name)
            except Exception as e:
                LOGGER.exception("Initial seed import failed: %s", e)
                st.error(f"Initial seed import failed: {e}")
    else:
        st.info(
            "Initial Marg snapshot has not been imported yet. Sign in with snapshot import permissions to seed Snapshot 01."
        )

if selected_section in ("Settings & Administration", "Help & Report Guide"):
    st.markdown(f"## Aaradhya BI · `{selected_section}`")
    st.caption(f"Aaradhya Pharmaceuticals · App v{APP_VERSION} · Scoring {METHOD_VERSION}")
    if selected_section == "Settings & Administration":
        render_settings_admin_section(
            CON,
            CFG,
            config_path=APP_DIR / "config.yaml",
            log_dir=LOG_DIR,
            current_user=current_user,
        )
        st.stop()
    render_help_guide_section(
        help_md_path=APP_DIR / "docs" / "USER_REPORTS_HELP.md",
        cfg=CFG,
        user_role=current_user.get("role"),
    )
    st.stop()

if snaps.empty:
    st.markdown(f"## Aaradhya BI · `{selected_section}`")
    st.info("Upload your first Marg ERP9 export ZIP from the sidebar to create Snapshot 01.")
    st.stop()

hdr_left, hdr_right = st.columns([2.4, 1.1], vertical_alignment="bottom")
with hdr_left:
    st.markdown(f"## Aaradhya BI · `{selected_section}`")
    st.caption(f"Aaradhya Pharmaceuticals · App v{APP_VERSION} · Scoring {METHOD_VERSION}")
with hdr_right:
    choice_idx = st.selectbox(
        "Active Marg snapshot",
        snaps.index.tolist(),
        format_func=lambda i: f"Cutoff {snaps.loc[i, 'cutoff_date']} · {snaps.loc[i, 'source_file']}",
    )
selected = snaps.loc[choice_idx]
key = selected.snapshot_key
cust = load_customers(CON, key)
monthly = load_monthly(CON, key)
if cust.empty:
    st.error("Snapshot metadata exists but customer metrics are missing.")
    st.stop()

if selected_section == "Management Dashboard":
    render_management_dashboard(
        CON, selected, key, cust, monthly, CFG, current_user=current_user
    )

elif selected_section == "Sales Intelligence":
    render_sales_intelligence_tab(CON, ARCHIVE_DIR, selected, key, cust, monthly, CFG)

elif selected_section == "Customer Intelligence":
    sub = st.tabs(
        [
            "Customer intelligence & lifecycle",
            "Reorder cadence & churn risk",
            "Growth ranking",
            "Accounting & receivables reconciliation",
            "Credit & receivables ageing (ledger)",
            "Customer Rewards (₹1L–₹20L)",
        ]
    )
    with sub[0]:
        render_customer_intelligence_tab(
            cust, con=CON, key=key, cutoff_date=selected.cutoff_date, cfg=CFG
        )
    with sub[1]:
        render_reorder_cadence_tab(
            CON, key, cust, cutoff_date=selected.cutoff_date, cfg=CFG
        )
    with sub[2]:
        render_growth_ranking_tab(cust)
    with sub[3]:
        render_financial_reconciliation_dashboard(
            CON, ARCHIVE_DIR, selected, cust, current_user=current_user
        )
    with sub[4]:
        render_receivables_ageing_tab(CON)
    with sub[5]:
        render_customer_rewards_tab(CON, cust, current_user=current_user)

elif selected_section == "Product Intelligence":
    sub = st.tabs(
        [
            "Product analysis & matrix",
            "Basket affinity, stability & cross-sell",
            "Historical customer preferences",
        ]
    )
    with sub[0]:
        render_product_intelligence_tab(
            CON, ARCHIVE_DIR, selected, key, cust, CFG, current_user=current_user
        )
    with sub[1]:
        render_basket_cross_sell_tab(CON, ARCHIVE_DIR, selected, key, cust)
    with sub[2]:
        render_product_preferences_tab(CON, key, cust)

elif selected_section == "Inventory Intelligence":
    render_inventory_intelligence_tab(
        CON, ARCHIVE_DIR, selected, CFG, current_user=current_user
    )

elif selected_section == "Expiry & Batch Control":
    render_expiry_control_tab(
        CON, ARCHIVE_DIR, selected, CFG, current_user=current_user
    )

elif selected_section == "Sales Team & Territory":
    sub = st.tabs(
        [
            "Visit planner & activity",
            "Rep scorecard & attribution",
            "Targets & quota attainment",
            "Visit-to-sales conversion",
            "Customer & territory coverage",
        ]
    )
    with sub[0]:
        render_field_visits_tab(CON, key, cust, selected=selected, current_user=current_user)
    with sub[1]:
        render_rep_scorecard_tab(
            CON, ARCHIVE_DIR, selected, key, cust, CFG, current_user=current_user
        )
    with sub[2]:
        render_targets_attainment_tab(
            CON, ARCHIVE_DIR, selected, key, cust, current_user=current_user
        )
    with sub[3]:
        render_visit_conversion_tab(CON, ARCHIVE_DIR, selected, key, cust=cust)
    with sub[4]:
        render_customer_coverage_tab(CON, cust)

elif selected_section == "Action Centre":
    render_action_centre_tab(CON, key, cust, CFG, current_user=current_user)

elif selected_section == "Messaging & Campaigns":
    render_messaging_campaigns_section(CON, key, cust, CFG, current_user=current_user)

elif selected_section == "Mobile Field App":
    render_mobile_field_section(CON, key, current_user, CFG)

elif selected_section == "Reports & Alerts":
    render_reports_and_alerts_section(
        CON, ARCHIVE_DIR, selected, key, cust, monthly, CFG, actor=actor
    )

elif selected_section == "Data & Audit Centre":
    render_audit_history_tab(
        CON,
        selected,
        snaps,
        db_path=DB_PATH,
        archive_dir=ARCHIVE_DIR,
        backup_dir=BACKUP_DIR,
        current_user=current_user,
    )

st.divider()
with st.expander("Accounting & Scoring Disclosures", expanded=False):
    st.caption(
        "Behaviour and opportunity scores are provisional transaction-derived indicators. "
        "No credit score is produced. Customer motivations, satisfaction and competitor relationships are not inferred. "
        "Product line values use dis.AMMMOUNT and are not represented as reconciled accounting sales."
    )

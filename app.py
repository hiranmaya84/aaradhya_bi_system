"""Aaradhya Retail Chemist Intelligence — Streamlit v3.0 entrypoint."""

from __future__ import annotations

import streamlit as st

from app_modules.action_centre import render_action_centre_tab
from app_modules.audit_view import render_audit_history_tab, render_sidebar_snapshot_upload
from app_modules.broadcast_view import render_broadcast_section
from app_modules.common import get_db_connection
from app_modules.customer_view import (
    render_customer_intelligence_tab,
    render_customer_profit_tab,
    render_customer_rewards_tab,
    render_growth_ranking_tab,
    render_carnival_event_tab,
    render_product_preferences_tab,
    render_receivables_ageing_tab,
    render_reorder_cadence_tab,
)
from app_modules.dashboard import render_management_dashboard
from app_modules.marg_classic_dashboard import render_marg_classic_dashboard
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
from app_modules.mr_portal_view import render_mr_portal_tab
from app_modules.navigation import resolve_user_and_navigation
from app_modules.product_intelligence import (
    render_basket_cross_sell_tab,
    render_first_aid_kits_tab,
    render_product_composition_tab,
    render_product_intelligence_tab,
)
from app_modules.reports import render_reports_and_alerts_section
from app_modules.yearbook_view import render_yearbook_2026_section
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
from core.auth import get_allowed_sections, has_permission
from core.command_centre import BI_ACTIVE_STATUSES
from core.config import APP_VERSION, load_config
from core.data_import import analyze_zip
from core.database import get_app_paths, load_customers, load_monthly, load_snapshots, save_snapshot
from core.marg_parser import METHOD_VERSION

st.set_page_config(page_title="Aaradhya Retail Chemist Intelligence", page_icon="📊", layout="wide")

st.markdown(
    """
<style>
/* Dark-Navy Sidebar Nav Pills */
[data-testid="stSidebar"] [role="radiogroup"] {
    gap: 2px !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label {
    display: flex !important;
    align-items: center !important;
    width: 100% !important;
    padding: 8px 12px !important;
    border-radius: 8px !important;
    margin-bottom: 2px !important;
    cursor: pointer !important;
    transition: background-color 0.15s ease, color 0.15s ease;
}
[data-testid="stSidebar"] [role="radiogroup"] label p,
[data-testid="stSidebar"] [role="radiogroup"] label span {
    display: inline-flex !important;
    align-items: center !important;
    gap: 6px !important;
    font-size: 0.9rem !important;
    line-height: 1.25 !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label:hover {
    background-color: rgba(37, 99, 235, 0.22) !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
    background-color: #2563EB !important;
    color: #FFFFFF !important;
    font-weight: 600 !important;
    box-shadow: 0 1px 4px rgba(37, 99, 235, 0.35);
}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) p,
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) span {
    color: #FFFFFF !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label > div:first-child {
    display: none !important;
}
/* Theme-Aware Elevated Cards (Light & Dark Mode Safe) */
[data-testid="stMetric"] {
    background-color: var(--secondary-background-color);
    border-radius: 12px !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
}
[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: var(--secondary-background-color);
    border-radius: 12px !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
}
/* Crisp Horizontal Tab Strip Matching UI Mockups */
[data-baseweb="tab-list"] {
    gap: 6px !important;
    border-bottom: 1px solid rgba(148, 163, 184, 0.28) !important;
}
[data-baseweb="tab"] {
    padding: 8px 12px !important;
    font-weight: 500 !important;
    border-bottom: 2px solid transparent !important;
    transition: color 0.15s ease, border-color 0.15s ease;
}
[data-baseweb="tab"][aria-selected="true"] {
    color: #2563EB !important;
    font-weight: 600 !important;
    border-bottom-color: #2563EB !important;
}
.aaradhya-auth-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 999px;
    background: rgba(37, 99, 235, 0.12);
    border: 1px solid rgba(37, 99, 235, 0.28);
    color: #2563EB;
    font-size: 0.8rem;
    font-weight: 700;
    margin-bottom: 6px;
}
.aaradhya-header-user {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    border-radius: 999px;
    background: rgba(37, 99, 235, 0.12);
    border: 1px solid rgba(37, 99, 235, 0.28);
    color: var(--text-color);
    font-size: 0.82rem;
    font-weight: 600;
    white-space: nowrap;
}
.aaradhya-footer {
    margin-top: 8px;
    padding: 10px 14px;
    border-radius: 10px;
    background: rgba(37, 99, 235, 0.07);
    border: 1px solid rgba(148, 163, 184, 0.25);
    color: var(--text-color);
    opacity: 0.85;
    font-size: 0.82rem;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: space-between;
    align-items: center;
}
</style>
""",
    unsafe_allow_html=True,
)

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

def _render_top_header_bar(
    con,
    selected_section: str,
    current_user: dict,
    snaps_df=None,
):
    """Render unified top header bar matching the modern web dashboard layout."""
    try:
        status_placeholders = ",".join("?" for _ in BI_ACTIVE_STATUSES)
        alert_cnt = int(
            con.execute(
                f"SELECT COUNT(*) FROM bi_alerts WHERE status IN ({status_placeholders})",
                BI_ACTIVE_STATUSES,
            ).fetchone()[0]
        )
    except Exception:
        alert_cnt = 0

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            with st.container(width="content", gap=None):
                st.markdown(f"### {selected_section}")
                st.caption(f"Aaradhya Pharmaceuticals · Continuous BI v{APP_VERSION}")
            if selected_section == "Management Dashboard":
                st.text_input(
                    "Quick filter (Dashboard)",
                    placeholder="Filter fast-moving SKUs & party payments...",
                    help="Filters the Fast-Moving Items and recent Party Payments tables on the Management Dashboard.",
                    key="global_search_query",
                    label_visibility="collapsed",
                    width="stretch",
                )
            else:
                st.container(width="stretch")
            can_open_actions = "Action Centre" in get_allowed_sections(current_user.get("role"))
            if st.button(
                f"🔔 {alert_cnt}",
                key="top_bar_alerts_btn",
                help="Open Priority Action Centre" if can_open_actions else "Active priority alerts",
                disabled=not can_open_actions,
            ):
                st.session_state["main_nav_section"] = "Action Centre"
                st.rerun()
            st.markdown(
                f"<div class='aaradhya-header-user'>👤 {current_user.get('display_name', 'User')} · {current_user.get('role', '')}</div>",
                unsafe_allow_html=True,
            )

        if snaps_df is not None and not snaps_df.empty:
            choice_idx = st.selectbox(
                "Active Marg snapshot",
                snaps_df.index.tolist(),
                format_func=lambda i: (
                    f"[{snaps_df.loc[i, 'financial_year']}] "
                    if "financial_year" in snaps_df.columns and str(snaps_df.loc[i, "financial_year"] or "").strip()
                    else ""
                )
                + f"Cutoff {snaps_df.loc[i, 'cutoff_date']} · {snaps_df.loc[i, 'source_file']}",
                label_visibility="collapsed",
            )
            return choice_idx
    return None


if selected_section in ("Settings & Administration", "Help & Report Guide"):
    _render_top_header_bar(CON, selected_section, current_user)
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
    _render_top_header_bar(CON, selected_section, current_user)
    st.info("Upload your first Marg ERP9 export ZIP from the sidebar to create Snapshot 01.")
    st.stop()

choice_idx = _render_top_header_bar(CON, selected_section, current_user, snaps_df=snaps)
selected = snaps.loc[choice_idx]
key = selected.snapshot_key
cust = load_customers(CON, key)
monthly = load_monthly(CON, key)
if cust.empty:
    st.error("Snapshot metadata exists but customer metrics are missing.")
    st.stop()

if selected_section == "Management Dashboard":
    ui_mode = st.segmented_control(
        "Dashboard UI Switcher",
        ["Aaradhya Modern UI", "Marg ERP AI+ Classic UI"],
        default="Aaradhya Modern UI",
        key="dashboard_ui_switcher",
    ) or "Aaradhya Modern UI"
    if ui_mode == "Marg ERP AI+ Classic UI":
        render_marg_classic_dashboard(
            CON, selected, key, cust, monthly, CFG, current_user=current_user, archive_dir=ARCHIVE_DIR
        )
    else:
        render_management_dashboard(
            CON, selected, key, cust, monthly, CFG, current_user=current_user, archive_dir=ARCHIVE_DIR
        )

elif selected_section == "Sales Intelligence":
    render_sales_intelligence_tab(CON, ARCHIVE_DIR, selected, key, cust, monthly, CFG)

elif selected_section == "Customer Intelligence":
    is_admin = str(current_user.get("role") or "") in ("Administrator", "Super Admin")
    cust_tab_labels = [
        "Customer intelligence & lifecycle",
        "Carnival Event (Dec 25–31)",
        "Reorder cadence & churn risk",
        "Growth ranking",
        "Accounting & receivables reconciliation",
        "Historical customer preferences",
        "Customer Rewards (₹1L–₹20L)",
    ]
    if is_admin:
        cust_tab_labels.append("Customer Profit & Margin (Admin)")
    sub = st.tabs(cust_tab_labels)
    with sub[0]:
        render_customer_intelligence_tab(
            cust,
            con=CON,
            key=key,
            cutoff_date=selected.cutoff_date,
            cfg=CFG,
            archive_dir=ARCHIVE_DIR,
            current_user=current_user,
        )
    with sub[1]:
        render_carnival_event_tab(CON, key, cust, archive_dir=ARCHIVE_DIR, current_user=current_user)
    with sub[2]:
        render_reorder_cadence_tab(
            CON, key, cust, cutoff_date=selected.cutoff_date, cfg=CFG
        )
    with sub[3]:
        render_growth_ranking_tab(cust)
    with sub[4]:
        render_financial_reconciliation_dashboard(
            CON, ARCHIVE_DIR, selected, cust, current_user=current_user
        )
    with sub[5]:
        render_product_preferences_tab(CON, key, cust)
    with sub[6]:
        render_customer_rewards_tab(CON, cust, current_user=current_user, snapshot_key=key)
    if is_admin:
        with sub[7]:
            render_customer_profit_tab(
                CON, ARCHIVE_DIR, selected, cust, current_user=current_user
            )

elif selected_section == "Product Intelligence":
    sub = st.tabs(
        [
            "Product analysis & matrix",
            "Basket affinity, stability & cross-sell",
            "First Aid Kits & Bundles",
            "Product Compositions",
        ]
    )
    with sub[0]:
        render_product_intelligence_tab(
            CON, ARCHIVE_DIR, selected, key, cust, CFG, current_user=current_user
        )
    with sub[1]:
        render_basket_cross_sell_tab(CON, ARCHIVE_DIR, selected, key, cust)
    with sub[2]:
        render_first_aid_kits_tab(CON, ARCHIVE_DIR, selected, key, cust)
    with sub[3]:
        render_product_composition_tab(CON, ARCHIVE_DIR, selected, key, current_user=current_user)

elif selected_section == "Inventory Intelligence":
    render_inventory_intelligence_tab(
        CON, ARCHIVE_DIR, selected, CFG, current_user=current_user
    )

elif selected_section == "Expiry & Batch Control":
    render_expiry_control_tab(
        CON, ARCHIVE_DIR, selected, CFG, current_user=current_user
    )

elif selected_section == "MR Portal":
    render_mr_portal_tab(
        CON, ARCHIVE_DIR, selected, current_user=current_user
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

elif selected_section == "Broadcast":
    render_broadcast_section(CON, key, cust, CFG, current_user=current_user)

elif selected_section == "Reports & Alerts":
    render_reports_and_alerts_section(
        CON, ARCHIVE_DIR, selected, key, cust, monthly, CFG, actor=actor
    )

elif selected_section == "Yearbook 2026":
    render_yearbook_2026_section(
        CON, ARCHIVE_DIR, selected, key, cust, current_user=current_user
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

st.markdown(
    f"<div class='aaradhya-footer'>"
    f"<span>© 2026 Aaradhya Pharmaceuticals. All rights reserved.</span>"
    f"<span>Continuous BI v{APP_VERSION} · Scoring {METHOD_VERSION}</span>"
    f"</div>",
    unsafe_allow_html=True,
)
with st.expander("Accounting & Scoring Disclosures", expanded=False):
    st.caption(
        "Behaviour and opportunity scores are provisional transaction-derived indicators. "
        "No credit score is produced. Customer motivations, satisfaction and competitor relationships are not inferred. "
        "Product line values use dis.AMMMOUNT and are not represented as reconciled accounting sales."
    )

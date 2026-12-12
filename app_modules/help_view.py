"""Integrated Help & Report Guide UI backed by docs/USER_REPORTS_HELP.md."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

REPORT_HELP_GUIDE: list[dict[str, object]] = [
    {
        "name": "Quick management summary & alert register",
        "frequency": "Daily / Weekly / Monthly",
        "formats": "In-app KPIs, CSV, TXT",
        "audience": "Management, Sales Manager",
        "purpose": "Generate an instant daily, trailing 7-day weekly, or latest complete-month sales digest with an adjustable customer decline alert register.",
        "sheets_and_tables": [
            "Report period KPIs (Report sales, Report invoices, Customers with sales)",
            "Management alert register (CSV download)",
            "Plain-text digest (TXT download including visits & due follow-ups)",
        ],
        "key_rules": "Uses validated mdis.FINAL revenue. Weekly review uses the trailing 7 days ending at the snapshot cutoff; Monthly review uses the latest complete calendar month.",
        "how_to_use": [
            "Select Daily operations, Weekly review, or Monthly review in Reporting period.",
            "Set the decline threshold slider (default 20%) to flag customers whose recent 3-month sales dropped at or below that percentage vs the prior 3 months.",
            "Download the Alert register CSV for field follow-up lists or Management report (TXT) for quick sharing.",
        ],
    },
    {
        "name": "Daily business summary",
        "frequency": "Daily",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Sales Manager",
        "purpose": "Daily operational snapshot combining top revenue accounts, customer decline/recency alerts, and total logged field visits.",
        "sheets_and_tables": [
            "Summary KPIs (Period sales, invoices, alerts, visit records)",
            "Management Alerts (customers meeting decline/recency thresholds)",
            "Top Customers (top 25 accounts by snapshot total_sales with segment & days_since)",
        ],
        "key_rules": "Validates customer sales from mdis.FINAL with AKYK excluded from customer rankings.",
        "how_to_use": [
            "Review Summary KPIs first to compare daily run volume against snapshot totals.",
            "Check Management Alerts for any Top 25 customer showing an unexpected jump in days_since.",
            "Assign urgent follow-ups in Action Centre or Visit planner & activity.",
        ],
    },
    {
        "name": "Customer attention report",
        "frequency": "Daily",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Sales Manager, Sales Representative",
        "purpose": "Prioritised call and visit list of chemists inactive beyond recency thresholds or showing recent sales contraction.",
        "sheets_and_tables": [
            "Management Attention List (code, customer_name, city, area, total_sales, last_purchase, days_since, segment, management_reason)",
        ],
        "key_rules": "Sorted by days_since descending and growth_score descending so long-gap and high-potential accounts surface cleanly.",
        "how_to_use": [
            "Filter or sort exported Excel rows by area/city before planning daily field routes.",
            "Read management_reason to verify why each customer was flagged without assuming intent.",
            "Log outreach results under Sales Team & Territory -> Visit planner & activity.",
        ],
    },
    {
        "name": "Sales performance report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Sales Manager",
        "purpose": "Weekly and monthly revenue pacing plus customer concentration risk across the Top 10 and Top 20 accounts.",
        "sheets_and_tables": [
            "Summary KPIs (Top 10 concentration %, Top 20 concentration %)",
            "Weekly Sales Trend",
            "Monthly Sales Trend",
            "Top 20 Customers (total_sales, sales_share_pct, invoice_count)",
        ],
        "key_rules": "All figures come from mdis.FINAL (TYPE = 'S'); concentration percentages measure share of total validated snapshot sales.",
        "how_to_use": [
            "Track whether Top 10 / Top 20 concentration is rising (over-reliance on a few large buyers).",
            "Spot weekly drops early in Weekly Sales Trend and cross-check Top 20 accounts in Reorder cadence.",
            "Compare monthly progress against complete-month cutoffs before closing monthly reviews.",
        ],
    },
    {
        "name": "Customer growth report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Sales Manager",
        "purpose": "Rank all active customers by expansion potential combining 3-month sales trend, SKU breadth, recency, consistency, and frequency.",
        "sheets_and_tables": [
            "Summary KPI (Avg growth score / 100)",
            "Growth Opportunity Ranking (growth_rank, growth_score, behaviour_score, total_sales, trend_pct, product_breadth)",
        ],
        "key_rules": "Growth Score weights: 30% 3-month trend, 20% product breadth (log1p), 15% recency, 15% consistency, 20% order frequency.",
        "how_to_use": [
            "Shortlist top-ranked accounts with narrow product_breadth (< 8 SKUs) for cross-sell outreach.",
            "Pair with Product Intelligence -> Basket affinity, stability & cross-sell to choose evidence-backed discussion SKUs.",
            "Protect high-growth accounts whose trend_pct is positive (> +20%) with steady stock availability.",
        ],
    },
    {
        "name": "Product intelligence report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Purchase & Category Lead",
        "purpose": "Top 100 matched SKUs ranked by unreconciled line amount, customer penetration percentage, and invoice line frequency.",
        "sheets_and_tables": [
            "Summary KPIs (Products with matched lines, Unreconciled line sum dis.AMMMOUNT)",
            "Product Intelligence (Unreconciled dis.AMMMOUNT) (top 100 SKUs)",
        ],
        "key_rules": "Strictly uses dis.AMMMOUNT and applies approved product_catalog_overrides. Never represented as reconciled revenue.",
        "how_to_use": [
            "Review penetration % to distinguish broad-reach anchor SKUs from narrow high-value lines.",
            "Standardize messy ERP product categories via approved manual mapping in Product Intelligence.",
            "Compare SKU trends alongside Basket affinity & repeat stability before purchasing decisions.",
        ],
    },
    {
        "name": "Inventory stock & expiry report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Purchase Lead, Sales Manager",
        "purpose": "Reconciled closing stock vs movement equation, fast/slow/non-moving velocity, stock coverage, reorder quantities, and separated expired vs near-expiry batch exposure.",
        "sheets_and_tables": [
            "Inventory Stock Control (opening, purchase, sales, returns, actual vs expected closing, coverage days, reorder qty)",
            "Batch Expiry Exposure (Expired, 0-30, 31-60, 61-90 days, Unknown expiry, validated batch value when cost available)",
        ],
        "key_rules": "Already-expired batches are separated from near-expiry batches; mixed unapproved units and unvalidated valuations are suppressed automatically.",
        "how_to_use": [
            "Check Expired and 0-30 day batches separately before planning return-to-supplier or priority liquidation.",
            "Review Stock-out critical SKUs and Suggested Reorder Quantities before placing supplier purchase orders.",
            "Investigate Negative stock exceptions and Movement Mismatches in Marg ERP9 without forced adjustments.",
        ],
    },
    {
        "name": "Territory coverage report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Sales Manager, Sales Representative",
        "purpose": "Audit completed field visit coverage across territories and highlight unvisited or overdue accounts (>60 days).",
        "sheets_and_tables": [
            "Territory Coverage Summary (sorted by no_completed_visit and over_60_days)",
            "Customer Coverage Detail (territory, assigned_rep, visit_coverage_status, planning_priority, days_since_completed_visit)",
        ],
        "key_rules": "Counts only visits with status = 'Completed' combined with customer_assignments.",
        "how_to_use": [
            "Check Territory Coverage Summary every Monday to spot neglected areas.",
            "Assign unassigned customers to a representative under Visit planner & activity.",
            "Build weekly beat schedules directly from High/Medium planning_priority rows.",
        ],
    },
    {
        "name": "Accounting & receivables reconciliation report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Administrator, Management, Accounts",
        "purpose": "Verified Marg debtor ledger control, DUEDATE bill-wise ageing, Phase 6 Financial Risk Score, exception register, and collection commitments.",
        "sheets_and_tables": [
            "Verified Customer Receivables & Risk (strictly Reconciled debtor accounts with 6 ageing buckets & financial_risk_score)",
            "Reconciliation Exception Register (ledger-to-bill variances, quarantined items, STAPKZ / AKYH diagnostics)",
            "Collection Commitments (Open, Honoured, Partial, and Broken payment promises)",
        ],
        "key_rules": "Requires a full Marg accounting reconciliation run (acgroup, order, gledger, pendings, pend). Financial Risk Score (0-100) is sales-independent and strictly disabled for unreconciled/exception accounts.",
        "how_to_use": [
            "Confirm Reconciled debtor accounts count vs total debtors in Summary KPIs first.",
            "Prioritize collections on Reconciled accounts with high bucket_90_plus balances or Broken commitments.",
            "Resolve Exception accounts in Customer Intelligence -> Accounting & receivables reconciliation before sharing credit judgements.",
        ],
    },
    {
        "name": "Saturday evening management status report",
        "frequency": "Weekly",
        "formats": "Excel (.xlsx), PDF (.pdf), WhatsApp / SMTP Digest",
        "audience": "Management, Administrator",
        "purpose": "Weekly Saturday evening executive status rollup combining Business Health, Credit Health, and Product Expiry Status.",
        "sheets_and_tables": [
            "Business Health — Top Growth & Declining Accounts",
            "Credit Health — High-Risk Reconciled Receivables",
            "Product Expiry Status (Expired & 0-90d Batches)",
        ],
        "key_rules": "Scheduled automatically every Saturday evening via the server scheduler using reconciled ledger receivables and positive-stock batch expiry buckets.",
        "how_to_use": [
            "Configure Saturday evening schedule, management WhatsApp numbers, and optional SMTP emails inside Reports & Alerts.",
            "Click Generate & Share Saturday Management Report Now for on-demand digest preview or PDF download.",
            "Review active Management alerts each Monday morning for overdue 90+d credit exposure and 0-90d expiry stock.",
        ],
    },
    {
        "name": "Monthly management review",
        "frequency": "Monthly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Management, Administrator",
        "purpose": "Executive monthly and quarterly sales rollup paired with customer portfolio health across the 5 behavioural segments.",
        "sheets_and_tables": [
            "Monthly Sales Summary (validated monthly revenue, invoices, customers)",
            "Quarterly Summary (quarter-by-quarter totals)",
            "Customer Segmentation (account count & revenue per segment)",
        ],
        "key_rules": "Distinguishes complete calendar months from partial months using snapshot cutoff_date.",
        "how_to_use": [
            "Use Quarterly Summary and Monthly Sales Summary for monthly executive review packs.",
            "Monitor revenue share shifting between Core regular and At-risk / Reactivation priority segments.",
            "Archive exported PDFs in Report History for month-on-month comparison.",
        ],
    },
    {
        "name": "Sales team activity report",
        "frequency": "Monthly",
        "formats": "Excel (.xlsx), PDF (.pdf), Preview",
        "audience": "Sales Manager, Management",
        "purpose": "Evaluate representative field execution: visits logged, completed ratios, order values recorded, and pending/overdue follow-ups.",
        "sheets_and_tables": [
            "Representative Activity (per-rep visit counts, completions, outcomes, recorded order value)",
            "Follow-up Register (open, completed, and overdue follow-up tasks)",
        ],
        "key_rules": "Measured strictly from manually logged field_visits and visit_followups; does not claim causal proof for subsequent orders.",
        "how_to_use": [
            "Review completion rates and overdue follow-ups per representative during monthly coaching.",
            "Cross-check against Targets & quota attainment (mdis.FINAL) and Visit-to-sales conversion.",
            "Close stale or completed follow-ups inside Visit planner & activity.",
        ],
    },
]

MODULE_GUIDE: list[dict[str, str]] = [
    {
        "section": "Management Dashboard",
        "tabs": "Business overview · Daily operations control",
        "what_it_does": "Shows top-line snapshot KPIs (validated sales, invoices, customers, repeat purchasers), monthly trends, segment split, complete-month comparison, and daily operational controls.",
    },
    {
        "section": "Sales Intelligence",
        "tabs": "Single unified analytics screen",
        "what_it_does": "Inspects Daily/Weekly/Monthly/Quarterly/FY-YTD sales charts, Top 10/20 concentration & decline risk, monthly consistency score, New/Existing/Reactivated period mix, and 3-month growth decomposition.",
    },
    {
        "section": "Customer Intelligence",
        "tabs": "Lifecycle · Reorder cadence & churn risk · Growth ranking · Accounting & receivables reconciliation · Credit & receivables ageing (ledger)",
        "what_it_does": "Searches and compares customer profiles, flags overdue reorder cycles (default 1.5x median gap), ranks expansion candidates, runs two-stage Decimal Marg ledger & bill-wise reconciliation + Financial Risk Score, and supports legacy CSV receivables.",
    },
    {
        "section": "Product Intelligence",
        "tabs": "Product analysis & matrix · Basket affinity, stability & cross-sell · Historical customer preferences",
        "what_it_does": "Tracks unreconciled dis.AMMMOUNT SKU reach, builds Customer x Product matrices, lets authorized users save persistent product category overrides, ranks SKU repeat stability bands, computes basket lift/support, and suggests conservative cross-sell leads.",
    },
    {
        "section": "Sales Team & Territory",
        "tabs": "Visit planner & activity · Targets & quota attainment · Visit-to-sales conversion · Customer & territory coverage",
        "what_it_does": "Logs field visits & follow-ups, manages customer-to-rep/territory assignments, tracks monthly/quarterly mdis.FINAL quotas, measures post-visit purchasing associations, and highlights unvisited territory gaps.",
    },
    {
        "section": "Action Centre",
        "tabs": "Central action queue · Customer opportunity register",
        "what_it_does": "Generates deduplicated, cooldown-aware priority actions from snapshots and tracks Open -> Assigned -> In Progress -> Completed/Dismissed states (with required dismissal reasons) plus structured opportunities.",
    },
    {
        "section": "Reports & Alerts",
        "tabs": "Quick summary · 9 Excel/PDF packs · SMTP delivery · In-app alert centre · Report history",
        "what_it_does": "Builds downloadable TXT/CSV/XLSX/PDF reports, optionally emails packs via SMTP, syncs 12 deduplicated alert types across snapshots/visits/reconciliation/commitments, and records report audit history.",
    },
    {
        "section": "Data & Audit Centre",
        "tabs": "Source audit · Historical snapshots · Snapshot comparison · Backup & restore · Import history · Legacy ledger import",
        "what_it_does": "Validates uploaded Marg ZIPs with an 11-row report, compares any two snapshots cleanly (separating new post-cutoff bills from historical revisions), creates/verifies SHA-256 full backup ZIPs, and manages snapshot lifecycle.",
    },
    {
        "section": "Settings & Administration",
        "tabs": "Thresholds · User accounts & RBAC · Application audit log · System file log",
        "what_it_does": "Configures business thresholds (config.yaml), creates/deactivates users, resets passwords with Administrator safeguards, and audits system activity.",
    },
]


def render_inline_report_help(report_name: str) -> None:
    """Render compact how-to-use guidance for a selected structured report pack."""
    match = next((r for r in REPORT_HELP_GUIDE if r["name"] == report_name), None)
    if match is None:
        return
    with st.expander(f"How to use: {report_name}", icon=":material/help:"):
        st.markdown(
            f"**Cadence:** {match['frequency']} · **Audience:** {match['audience']} · "
            f"**Formats:** {match['formats']}"
        )
        st.markdown(f"**Purpose:** {match['purpose']}")
        st.markdown("**Included sheets / tables:**")
        for item in match["sheets_and_tables"]:
            st.markdown(f"- {item}")
        st.caption(f"Rule & caveat: {match['key_rules']}")
        st.markdown("**How to use it:**")
        for step in match["how_to_use"]:
            st.markdown(f"- {step}")


def _load_help_markdown(help_md_path: Path | None) -> str:
    if help_md_path is not None and help_md_path.exists():
        return help_md_path.read_text(encoding="utf-8")
    return "Help guide markdown file (`docs/USER_REPORTS_HELP.md`) was not found."


def render_help_guide_section(
    *,
    help_md_path: Path | None = None,
    cfg: dict | None = None,
    user_role: str | None = None,
) -> None:
    """Render the interactive in-app Help & Report Guide section."""
    st.subheader(":material/help: Help & report guide", anchor="help-report-guide")
    st.caption(
        "Detailed guide to every report pack, KPI, threshold, alert rule, and module workflow in Aaradhya Retail Chemist Intelligence."
    )

    if user_role:
        st.info(
            f"Signed in with role **{user_role}**. Some administrative tabs or export actions depend on your assigned role permissions.",
            title="Active session access",
            icon=":material/info:",
        )

    tabs = st.tabs(
        [
            "Reports & how to use them",
            "App modules & workflows",
            "Scores, thresholds & alerts",
            "Full help manual (.md)",
        ]
    )

    with tabs[0]:
        f_col, s_col = st.columns([2, 3], vertical_alignment="bottom")
        freq_filter = f_col.segmented_control(
            "Filter by cadence",
            ["All", "Daily", "Weekly", "Monthly"],
            default="All",
            key="help_report_freq_filter",
        ) or "All"
        search_q = s_col.text_input(
            "Search reports, tables, or keywords",
            placeholder="e.g., reconciliation, growth, coverage, alerts, AKYK…",
            key="help_report_search",
        ).strip().lower()

        filtered: list[dict[str, object]] = []
        for entry in REPORT_HELP_GUIDE:
            freq_text = str(entry["frequency"])
            if freq_filter != "All" and freq_filter.lower() not in freq_text.lower():
                continue
            blob = " ".join(
                [
                    str(entry["name"]),
                    str(entry["frequency"]),
                    str(entry["audience"]),
                    str(entry["purpose"]),
                    str(entry["key_rules"]),
                    " ".join(entry["sheets_and_tables"]),
                    " ".join(entry["how_to_use"]),
                ]
            ).lower()
            if search_q and search_q not in blob:
                continue
            filtered.append(entry)

        catalog_df = pd.DataFrame(
            [
                {
                    "Report": str(r["name"]),
                    "Cadence": str(r["frequency"]),
                    "Primary users": str(r["audience"]),
                    "Exports": str(r["formats"]),
                    "Purpose": str(r["purpose"]),
                }
                for r in filtered
            ]
        )
        if catalog_df.empty:
            st.warning("No reports match the current cadence filter and search query.")
        else:
            st.dataframe(
                catalog_df,
                width="stretch",
                hide_index=True,
                alt="Catalog of available reports and how they are used",
            )
            for idx, entry in enumerate(filtered):
                with st.expander(
                    f"{entry['name']} ({entry['frequency']})",
                    expanded=(idx == 0 and bool(search_q)),
                ):
                    st.markdown(f"**Primary users:** {entry['audience']} · **Exports:** {entry['formats']}")
                    st.markdown(f"**What it shows:** {entry['purpose']}")
                    c1, c2 = st.columns(2)
                    with c1:
                        st.markdown("**Included sheets & tables**")
                        for tbl in entry["sheets_and_tables"]:
                            st.markdown(f"- {tbl}")
                    with c2:
                        st.markdown("**How to use it step-by-step**")
                        for step in entry["how_to_use"]:
                            st.markdown(f"- {step}")
                    st.caption(f"Business & accounting rule: {entry['key_rules']}")

    with tabs[1]:
        mod_df = pd.DataFrame(
            [
                {
                    "Navigation section": m["section"],
                    "Tabs / sub-views": m["tabs"],
                    "Operational purpose": m["what_it_does"],
                }
                for m in MODULE_GUIDE
            ]
        )
        st.dataframe(
            mod_df,
            width="stretch",
            hide_index=True,
            alt="Overview of navigation sections and tabs",
        )
        for mod in MODULE_GUIDE:
            with st.container(border=True):
                st.markdown(f"**{mod['section']}**")
                st.caption(mod["tabs"])
                st.markdown(mod["what_it_does"])

    with tabs[2]:
        thresholds = (cfg or {}).get("thresholds", {})
        c1, c2 = st.columns(2)
        with c1:
            with st.container(border=True):
                st.markdown("**Behavioural & Growth Scores (0–100)**")
                st.markdown(
                    "- **Behavioural Score:** `30%` Recency + `25%` Frequency + `20%` Consistency + `25%` 3-Month Trend.\n"
                    "- **Growth Score:** `30%` 3-Month Trend + `20%` SKU Breadth (`log1p`) + `15%` Recency + `15%` Consistency + `20%` Frequency.\n"
                    "- **Segments:** `days_since > 60` -> *Reactivation priority*; `>=80` -> *Core regular*; `>=65` -> *Growth customer*; `>=45` -> *Developing customer*; `<45` -> *At-risk / nurture*."
                )
            with st.container(border=True):
                st.markdown("**Reorder Cadence & Financial Risk Score**")
                st.markdown(
                    f"- **Reorder cadence:** Active after `{thresholds.get('reorder_min_invoices', 3)}` invoices; "
                    f"flags overdue when gap exceeds `{thresholds.get('reorder_overdue_factor', 1.5)}x` median inter-order cycle.\n"
                    "- **Verified Financial Risk Score (`0–100`):** Computed **only** for ledger & bill-wise `Reconciled` accounts using DUEDATE ageing, `pend.csv` receipt lag punctuality, credit-limit utilisation, and broken commitments—never sales volume."
                )
        with c2:
            with st.container(border=True):
                st.markdown("**Configured Business Thresholds**")
                if thresholds:
                    th_df = pd.DataFrame(
                        [{"Threshold": k, "Current value": str(v)} for k, v in thresholds.items()]
                    )
                    st.dataframe(
                        th_df,
                        width="stretch",
                        hide_index=True,
                        alt="Active configured application thresholds",
                    )
                else:
                    st.caption("Default thresholds from config.yaml are active.")
            with st.container(border=True):
                st.markdown("**Data & Attribution Guardrails**")
                st.markdown(
                    "- **AKYK:** Excluded from customer/commercial rankings; retained inside accounting ledger control.\n"
                    "- **mdis.FINAL vs dis.AMMMOUNT:** Sales reports use validated `mdis.FINAL`; SKU product lines use unreconciled `dis.AMMMOUNT`.\n"
                    "- **No causal claims:** Scores, cross-sell suggestions, and visit conversion rates describe patterns for human review only."
                )

    with tabs[3]:
        help_text = _load_help_markdown(help_md_path)
        st.download_button(
            "Download complete help guide (.md)",
            data=help_text.encode("utf-8"),
            file_name="aaradhya_user_reports_help.md",
            mime="text/markdown",
            icon=":material/download:",
        )
        st.markdown(help_text)

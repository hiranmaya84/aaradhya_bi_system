"""Automated business report generation, history logging, and optional SMTP delivery."""

from __future__ import annotations

import json
import smtplib
import sqlite3
from datetime import date, datetime
from email.message import EmailMessage

import pandas as pd

from core.formatting import format_inr
from core.product_calculations import compute_product_analysis
from core.sales_calculations import (
    compute_alert_register,
    compute_management_attention,
    compute_rep_activity_dashboard,
    compute_report_period_metrics,
    compute_sales_concentration,
    compute_sales_trends,
    compute_territory_coverage,
)

REPORT_CATALOG: list[tuple[str, str]] = [
    ("Daily business summary", "Daily"),
    ("Customer attention report", "Daily"),
    ("Sales performance report", "Weekly"),
    ("Customer growth report", "Weekly"),
    ("Product intelligence report", "Weekly"),
    ("Inventory stock & expiry report", "Weekly"),
    ("Territory coverage report", "Weekly"),
    ("Accounting & receivables reconciliation report", "Weekly"),
    ("Monthly management review", "Monthly"),
    ("Sales team activity report", "Monthly"),
]


def generate_report_bundle(
    *,
    report_name: str,
    selected,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    invdf: pd.DataFrame,
    lines_df: pd.DataFrame,
    visits: pd.DataFrame,
    followups: pd.DataFrame,
    assignments: pd.DataFrame,
    products_df: pd.DataFrame | None = None,
    alert_drop: float = 20.0,
    cfg: dict | None = None,
    fin_run_meta: dict | None = None,
    fin_metrics_df: pd.DataFrame | None = None,
    fin_exceptions_df: pd.DataFrame | None = None,
    commitments_df: pd.DataFrame | None = None,
    inv_products_df: pd.DataFrame | None = None,
    inv_batches_df: pd.DataFrame | None = None,
) -> dict:
    """Generate structured summary metrics and DataFrame tables for any of the 8 Blueprint reports."""
    freq_map = dict(REPORT_CATALOG)
    frequency = freq_map.get(report_name, "Custom")
    thresholds = (cfg or {}).get("thresholds", {})

    total_sales = float(cust["total_sales"].sum()) if not cust.empty else 0.0
    total_invoices = int(cust["invoice_count"].sum()) if not cust.empty else 0
    total_customers = int(len(cust))

    # Determine core period metrics consistent with Daily / Weekly / Monthly definitions
    period_key = (
        "Daily operations"
        if frequency == "Daily"
        else "Weekly review"
        if frequency == "Weekly"
        else "Monthly review"
    )
    period_label, period_sales, period_invoices, period_customers = compute_report_period_metrics(
        report_type=period_key,
        cutoff_date=selected.cutoff_date,
        monthly=monthly,
        total_sales=total_sales,
        total_invoices=total_invoices,
        total_customers=total_customers,
        invdf=invdf,
    )

    summary: dict[str, str] = {
        "Report": report_name,
        "Frequency": frequency,
        "Period": period_label,
        "Snapshot": str(selected.source_file),
        "Snapshot cutoff": str(selected.cutoff_date),
        "Snapshot total sales (mdis.FINAL)": format_inr(total_sales),
        "Snapshot invoices": f"{total_invoices:,}",
        "Snapshot customers": f"{total_customers:,}",
        "Period sales": format_inr(period_sales),
        "Period invoices": f"{period_invoices:,}",
        "Period customers": f"{period_customers:,}",
    }

    tables: dict[str, pd.DataFrame] = {}

    if report_name == "Daily business summary":
        alerts_df = compute_alert_register(cust, alert_drop)
        summary["Customer alerts"] = f"{len(alerts_df):,}"
        summary["Visit records"] = f"{len(visits):,}"
        tables["Management Alerts"] = alerts_df
        tables["Top Customers"] = cust.sort_values("total_sales", ascending=False)[
            ["code", "customer_name", "segment", "total_sales", "invoice_count", "days_since"]
        ].head(25)

    elif report_name == "Customer attention report":
        attn = compute_management_attention(cust)
        summary["Customers needing attention"] = f"{len(attn):,}"
        tables["Management Attention List"] = attn[
            [
                c
                for c in [
                    "code",
                    "customer_name",
                    "city",
                    "area",
                    "total_sales",
                    "last_purchase",
                    "days_since",
                    "segment",
                    "management_reason",
                ]
                if c in attn.columns
            ]
        ]

    elif report_name == "Sales performance report":
        trends = compute_sales_trends(invdf, selected.cutoff_date)
        conc = compute_sales_concentration(cust)
        summary["Top 10 concentration"] = f"{conc['top_10_share_pct']:.1f}%"
        summary["Top 20 concentration"] = f"{conc['top_20_share_pct']:.1f}%"
        tables["Weekly Sales Trend"] = trends["weekly"]
        tables["Monthly Sales Trend"] = trends["monthly"]
        tables["Top 20 Customers"] = conc["top_customers"][
            ["code", "customer_name", "total_sales", "sales_share_pct", "invoice_count"]
        ]

    elif report_name == "Customer growth report":
        rank = cust.sort_values(["growth_score", "total_sales"], ascending=[False, False])[
            [
                "growth_rank",
                "code",
                "customer_name",
                "city",
                "segment",
                "growth_score",
                "behaviour_score",
                "total_sales",
                "trend_pct",
                "product_breadth",
            ]
        ]
        summary["Avg growth score"] = f"{cust['growth_score'].mean():.1f}/100"
        tables["Growth Opportunity Ranking"] = rank

    elif report_name == "Product intelligence report":
        prod_df = compute_product_analysis(
            lines_df, total_customers=total_customers, products_df=products_df
        )
        summary["Products with matched lines"] = f"{len(prod_df):,}"
        summary["Unreconciled line sum (dis.AMMMOUNT)"] = (
            format_inr(float(prod_df["unreconciled_line_amount"].sum())) if not prod_df.empty else "₹0"
        )
        tables["Product Intelligence (Unreconciled dis.AMMMOUNT)"] = prod_df.head(100)

    elif report_name == "Inventory stock & expiry report":
        inv_p = inv_products_df if inv_products_df is not None else pd.DataFrame()
        inv_b = inv_batches_df if inv_batches_df is not None else pd.DataFrame()
        pos_b = inv_b[inv_b["quantity"] > 0] if not inv_b.empty else pd.DataFrame()
        expired_b = pos_b[pos_b["expiry_bucket"] == "Expired"] if not pos_b.empty else pd.DataFrame()
        near_b = (
            pos_b[pos_b["expiry_bucket"].isin(["0-30 days", "31-60 days", "61-90 days"])]
            if not pos_b.empty
            else pd.DataFrame()
        )
        summary["Tracked inventory products"] = f"{len(inv_p):,}"
        summary["Already expired batches"] = f"{len(expired_b):,}"
        summary["Expiring 0-90d batches"] = f"{len(near_b):,}"
        if not inv_p.empty:
            tables["Inventory Stock Control"] = inv_p.head(200)
        if not pos_b.empty:
            exp_focus = pos_b[pos_b["expiry_bucket"].isin(["Expired", "0-30 days", "31-60 days", "61-90 days", "Unknown"])]
            tables["Batch Expiry Exposure"] = (exp_focus if not exp_focus.empty else pos_b).head(200)

    elif report_name == "Territory coverage report":
        comp_visits = (
            visits[visits["status"] == "Completed"]
            if visits is not None and not visits.empty
            else pd.DataFrame()
        )
        cov, area_sum = compute_territory_coverage(cust, comp_visits, assignments=assignments)
        summary["Territories"] = f"{len(area_sum):,}"
        summary["No completed visit"] = f"{int(cov['last_completed_visit'].isna().sum()):,}"
        tables["Territory Coverage Summary"] = area_sum.sort_values(
            ["no_completed_visit", "over_60_days"], ascending=False
        )
        tables["Customer Coverage Detail"] = cov[
            [
                "code",
                "customer_name",
                "territory",
                "assigned_rep",
                "visit_coverage_status",
                "planning_priority",
                "days_since_completed_visit",
            ]
        ]

    elif report_name == "Monthly management review":
        trends = compute_sales_trends(invdf, selected.cutoff_date)
        seg = (
            cust.groupby("segment", as_index=False)
            .agg(customers=("code", "count"), sales=("total_sales", "sum"))
            .sort_values("sales", ascending=False)
        )
        tables["Monthly Sales Summary"] = trends["monthly"]
        tables["Quarterly Summary"] = trends["quarterly"]
        tables["Customer Segmentation"] = seg

    elif report_name == "Sales team activity report":
        rep_dash = compute_rep_activity_dashboard(visits, followups)
        summary["Active representatives"] = f"{len(rep_dash):,}"
        tables["Representative Activity"] = rep_dash
        if not followups.empty:
            tables["Follow-up Register"] = followups

    elif report_name == "Accounting & receivables reconciliation report":
        if fin_run_meta:
            summary["Reconciliation reporting date"] = str(fin_run_meta.get("reporting_date", ""))
            summary["Reconciled debtor accounts"] = (
                f"{int(fin_run_meta.get('reconciled_accounts', 0))}/{int(fin_run_meta.get('debtor_account_count', 0))}"
            )
            summary["Total debtor ledger balance"] = format_inr(float(fin_run_meta.get("total_debtor_ledger", 0)))
        if fin_metrics_df is not None and not fin_metrics_df.empty:
            rec_only = fin_metrics_df[fin_metrics_df["reconciliation_status"] == "Reconciled"]
            tables["Verified Customer Receivables & Risk"] = rec_only[
                [
                    c
                    for c in [
                        "account_code",
                        "account_name",
                        "account_group",
                        "ledger_closing",
                        "open_bill_outstanding",
                        "bucket_current",
                        "bucket_1_30",
                        "bucket_31_60",
                        "bucket_61_90",
                        "bucket_90_plus",
                        "financial_risk_score",
                        "financial_risk_band",
                    ]
                    if c in rec_only.columns
                ]
            ].head(150)
        if fin_exceptions_df is not None and not fin_exceptions_df.empty:
            tables["Reconciliation Exception Register"] = fin_exceptions_df.head(100)
        if commitments_df is not None and not commitments_df.empty:
            tables["Collection Commitments"] = commitments_df.head(100)

    disclaimers = [
        "Validated sales use mdis.FINAL with customer code AKYK excluded from customer rankings.",
        "Product-line values use dis.AMMMOUNT and remain unreconciled; never represented as validated revenue.",
        "Financial risk scoring is strictly restricted to ledger & bill-wise Reconciled accounts.",
        "Observed post-visit purchases do not establish causation.",
    ]

    return {
        "title": report_name,
        "frequency": frequency,
        "period_label": period_label,
        "snapshot_key": str(selected.snapshot_key),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "summary_metrics": summary,
        "tables": tables,
        "disclaimers": disclaimers,
        "narrow_breadth_threshold": int(thresholds.get("narrow_breadth_threshold", 8)),
    }


def record_report_history(
    con: sqlite3.Connection,
    *,
    bundle: dict,
    export_format: str,
    generated_by: str = "operator",
) -> int:
    """Persist a generated report entry in report_history."""
    cur = con.execute(
        """INSERT INTO report_history
           (generated_at, generated_by, report_name, frequency, snapshot_key, period_label, export_format, summary_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            bundle["generated_at"],
            generated_by,
            bundle["title"],
            bundle["frequency"],
            bundle["snapshot_key"],
            bundle["period_label"],
            export_format,
            json.dumps(bundle["summary_metrics"], ensure_ascii=False),
        ),
    )
    con.commit()
    return int(cur.lastrowid)


def load_report_history(con: sqlite3.Connection, limit: int = 50) -> pd.DataFrame:
    """Load recent report generation history."""
    return pd.read_sql_query(
        "SELECT report_id, generated_at, generated_by, report_name, frequency, snapshot_key, period_label, export_format FROM report_history ORDER BY report_id DESC LIMIT ?",
        con,
        params=(int(limit),),
    )


def send_report_email(
    *,
    smtp_host: str,
    smtp_port: int,
    username: str,
    password: str,
    sender: str,
    recipient: str,
    subject: str,
    body_text: str,
    attachment_name: str | None = None,
    attachment_bytes: bytes | None = None,
    use_tls: bool = True,
) -> tuple[bool, str]:
    """
    Send a report via configured SMTP server. Never reports success unless SMTP accepts the message.
    """
    if not smtp_host.strip() or not recipient.strip() or not sender.strip():
        return False, "SMTP host, sender, and recipient addresses are required."

    msg = EmailMessage()
    msg["From"] = sender.strip()
    msg["To"] = recipient.strip()
    msg["Subject"] = subject.strip()
    msg.set_content(body_text)
    if attachment_name and attachment_bytes is not None:
        msg.add_attachment(
            attachment_bytes,
            maintype="application",
            subtype="octet-stream",
            filename=attachment_name,
        )

    try:
        with smtplib.SMTP(smtp_host.strip(), int(smtp_port), timeout=15) as server:
            if use_tls:
                server.starttls()
            if username.strip():
                server.login(username.strip(), password)
            server.send_message(msg)
        return True, f"Email confirmed sent to {recipient.strip()}."
    except Exception as exc:
        return False, f"Email delivery failed: {exc}"

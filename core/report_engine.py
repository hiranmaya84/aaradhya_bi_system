"""Automated business report generation, history logging, and optional SMTP delivery."""

from __future__ import annotations

import json
import logging
import smtplib
import sqlite3
from datetime import date, datetime
from email.message import EmailMessage

import pandas as pd

from core.alert_engine import record_alert_if_missing
from core.formatting import format_inr

_LOGGER = logging.getLogger("aaradhya_reports")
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
    ("Saturday evening management status report", "Weekly"),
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

    elif report_name == "Saturday evening management status report":
        dormant_60 = int((cust["days_since"] > 60).sum()) if not cust.empty and "days_since" in cust.columns else 0
        active_30 = int((cust["days_since"] <= 30).sum()) if not cust.empty and "days_since" in cust.columns else 0
        declining_20 = int((pd.to_numeric(cust.get("trend_pct"), errors="coerce") <= -20.0).sum()) if not cust.empty else 0
        completed_vis = int((visits["status"] == "Completed").sum()) if visits is not None and not visits.empty else 0
        planned_vis = int(visits["status"].isin(["Planned", "Scheduled"]).sum()) if visits is not None and not visits.empty else 0

        summary["Business · Active <=30d / Dormant >60d"] = f"{active_30} / {dormant_60}"
        summary["Business · Declining >=20% stores"] = f"{declining_20}"
        summary["Field Team · Completed / Planned visits"] = f"{completed_vis} / {planned_vis}"

        fin_m = fin_metrics_df if fin_metrics_df is not None else pd.DataFrame()
        rec_df = fin_m[fin_m["reconciliation_status"] == "Reconciled"].copy() if not fin_m.empty else pd.DataFrame()
        tot_ledger = float(rec_df["ledger_closing"].sum()) if not rec_df.empty else 0.0
        tot_ov = float(
            (
                rec_df["bucket_1_30"].fillna(0)
                + rec_df["bucket_31_60"].fillna(0)
                + rec_df["bucket_61_90"].fillna(0)
                + rec_df["bucket_90_plus"].fillna(0)
            ).sum()
        ) if not rec_df.empty else 0.0
        b90_sum = float(rec_df["bucket_90_plus"].sum()) if not rec_df.empty else 0.0
        high_risk_cnt = (
            int(rec_df["financial_risk_band"].isin(["Critical", "High"]).sum())
            if not rec_df.empty and "financial_risk_band" in rec_df.columns
            else 0
        )
        open_comm = (
            int((commitments_df["status"] == "Open").sum())
            if commitments_df is not None and not commitments_df.empty
            else 0
        )
        broken_comm = (
            int((commitments_df["status"] == "Broken").sum())
            if commitments_df is not None and not commitments_df.empty
            else 0
        )

        summary["Credit · Reconciled accounts"] = f"{len(rec_df)}"
        summary["Credit · Reconciled closing balance"] = format_inr(tot_ledger)
        summary["Credit · Total overdue (1-90+d)"] = format_inr(tot_ov)
        summary["Credit · 90+ days overdue"] = format_inr(b90_sum)
        summary["Credit · Critical/High risk parties"] = f"{high_risk_cnt}"
        summary["Credit · Commitments (Open / Broken)"] = f"{open_comm} / {broken_comm}"

        inv_b = inv_batches_df if inv_batches_df is not None else pd.DataFrame()
        pos_b = inv_b[inv_b["quantity"] > 0].copy() if not inv_b.empty else pd.DataFrame()
        exp_cnt = int((pos_b["expiry_bucket"] == "Expired").sum()) if not pos_b.empty else 0
        d30_cnt = int((pos_b["expiry_bucket"] == "0-30 days").sum()) if not pos_b.empty else 0
        d60_cnt = int((pos_b["expiry_bucket"] == "31-60 days").sum()) if not pos_b.empty else 0
        d90_cnt = int((pos_b["expiry_bucket"] == "61-90 days").sum()) if not pos_b.empty else 0
        near_mask = pos_b["expiry_bucket"].isin(["Expired", "0-30 days", "31-60 days", "61-90 days"]) if not pos_b.empty else pd.Series(dtype=bool)
        near_df = pos_b[near_mask].copy() if not pos_b.empty else pd.DataFrame()
        near_val = float(near_df["batch_value"].fillna(0).sum()) if not near_df.empty and "batch_value" in near_df.columns else 0.0

        summary["Expiry · Expired batches"] = f"{exp_cnt}"
        summary["Expiry · 0-30d / 31-60d / 61-90d batches"] = f"{d30_cnt} / {d60_cnt} / {d90_cnt}"
        summary["Expiry · Value at risk (<=90d + expired)"] = format_inr(near_val)

        if not cust.empty:
            tables["Business Health — Top Growth & Declining Accounts"] = cust.sort_values("total_sales", ascending=False)[
                [c for c in ["code", "customer_name", "area", "segment", "total_sales", "trend_pct", "days_since"] if c in cust.columns]
            ].head(30)
        if not rec_df.empty:
            tables["Credit Health — High-Risk Reconciled Receivables"] = rec_df.sort_values(
                ["bucket_90_plus", "ledger_closing"], ascending=False
            )[
                [
                    c
                    for c in [
                        "account_code",
                        "account_name",
                        "ledger_closing",
                        "bucket_1_30",
                        "bucket_31_60",
                        "bucket_61_90",
                        "bucket_90_plus",
                        "financial_risk_band",
                    ]
                    if c in rec_df.columns
                ]
            ].head(30)
        if not near_df.empty:
            tables["Product Expiry Status (Expired & 0-90d Batches)"] = near_df.sort_values(
                ["days_to_expiry", "batch_value"], ascending=[True, False]
            )[
                [
                    c
                    for c in [
                        "product_code",
                        "product_name",
                        "batch_number",
                        "expiry_date",
                        "days_to_expiry",
                        "expiry_bucket",
                        "quantity",
                        "unit",
                        "batch_value",
                    ]
                    if c in near_df.columns
                ]
            ].head(40)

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


def build_saturday_digest_text(bundle: dict) -> str:
    """Format a concise Saturday evening management status message across business, credit & expiry."""
    s = bundle.get("summary_metrics", {})
    lines = [
        "AARADHYA PHARMACEUTICALS — SATURDAY EVENING MANAGEMENT STATUS REPORT",
        f"Snapshot: {s.get('Snapshot', '')} (Cutoff {s.get('Snapshot cutoff', '')})",
        "",
        "1. BUSINESS HEALTH",
        f"- Total Snapshot Sales: {s.get('Snapshot total sales (mdis.FINAL)', '₹0')} ({s.get('Snapshot invoices', '0')} invoices)",
        f"- Active (<=30d) / Dormant (>60d) Chemists: {s.get('Business · Active <=30d / Dormant >60d', '0 / 0')}",
        f"- Stores Declining >=20%: {s.get('Business · Declining >=20% stores', '0')}",
        f"- Field Visits Completed / Planned: {s.get('Field Team · Completed / Planned visits', '0 / 0')}",
        "",
        "2. CREDIT HEALTH",
        f"- Reconciled Debtor Ledger Balance ({s.get('Credit · Reconciled accounts', '0')} accts): {s.get('Credit · Reconciled closing balance', '₹0')}",
        f"- Verified Overdue (1-90+d): {s.get('Credit · Total overdue (1-90+d)', '₹0')} | 90+d Overdue: {s.get('Credit · 90+ days overdue', '₹0')}",
        f"- Critical/High Risk Parties: {s.get('Credit · Critical/High risk parties', '0')}",
        f"- Payment Commitments Open / Broken: {s.get('Credit · Commitments (Open / Broken)', '0 / 0')}",
        "",
        "3. PRODUCT EXPIRY STATUS",
        f"- Expired Batches: {s.get('Expiry · Expired batches', '0')}",
        f"- Expiring Batches (0-30d / 31-60d / 61-90d): {s.get('Expiry · 0-30d / 31-60d / 61-90d batches', '0 / 0 / 0')}",
        f"- Stock Value at Risk (<=90d + Expired): {s.get('Expiry · Value at risk (<=90d + expired)', '₹0')}",
    ]
    return "\n".join(lines)


def load_saturday_digest_settings(con: sqlite3.Connection) -> dict:
    """Load persisted Saturday evening management status report schedule & recipients."""
    defaults = {
        "enabled": True,
        "run_time": "18:00",
        "whatsapp_recipients": "",
        "email_recipients": "",
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_user": "",
        "smtp_pass": "",
        "smtp_sender": "",
        "last_sent_week": "",
        "last_run_at": "",
        "last_status": "",
    }
    row = con.execute(
        "SELECT config_value FROM module_config WHERE config_key='saturday_management_digest'"
    ).fetchone()
    if row and row[0]:
        try:
            parsed = json.loads(row[0])
            if isinstance(parsed, dict):
                defaults.update(parsed)
        except Exception:
            pass
    return defaults


def save_saturday_digest_settings(
    con: sqlite3.Connection, settings: dict, *, actor: str = "operator"
) -> None:
    """Persist Saturday evening management report schedule & recipients in module_config."""
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO module_config(config_key, config_value, updated_by, updated_at, config_version)
           VALUES ('saturday_management_digest', ?, ?, ?, '2.5.0')
           ON CONFLICT(config_key) DO UPDATE SET
               config_value=excluded.config_value,
               updated_by=excluded.updated_by,
               updated_at=excluded.updated_at,
               config_version=excluded.config_version""",
        (json.dumps(settings, ensure_ascii=False), actor, now),
    )
    con.commit()


def run_saturday_management_digest(
    con: sqlite3.Connection,
    *,
    archive_dir,
    cfg: dict,
    now_dt: datetime | None = None,
    force: bool = False,
    actor: str = "server_scheduler",
) -> dict:
    """
    Execute the weekly Saturday evening management status report:
    builds business + credit + expiry digest, saves PDF/report history, raises in-app alert,
    and optionally emails/webhooks management recipients.
    """
    from core.database import (
        ensure_invoice_detail,
        load_customer_assignments,
        load_customers,
        load_field_visits,
        load_invoice_lines,
        load_invoices,
        load_monthly,
        load_product_master,
        load_snapshots,
        load_visit_followups,
    )
    from core.financial_reconciliation import (
        load_collection_commitments,
        load_financial_customer_metrics,
        load_financial_exceptions,
        load_financial_reconciliation_runs,
    )
    from core.inventory_intelligence import load_inventory_batches, load_inventory_products
    from core.messaging_engine import (
        build_whatsapp_link,
        load_messaging_webhook_settings,
        normalize_whatsapp_phone,
        record_message_dispatch,
    )
    from exports.pdf_export import build_report_pdf_bytes

    cur_dt = now_dt or datetime.now()
    iso_cal = cur_dt.isocalendar()
    week_key = f"{iso_cal.year}-W{iso_cal.week:02d}"
    settings = load_saturday_digest_settings(con)

    if not force:
        if not settings.get("enabled", True):
            return {"ran": False, "reason": "Disabled"}
        if cur_dt.weekday() != 5:  # Saturday == 5
            return {"ran": False, "reason": "Not Saturday"}
        if cur_dt.strftime("%H:%M") < str(settings.get("run_time") or "18:00"):
            return {"ran": False, "reason": "Before scheduled evening hour"}
        if settings.get("last_sent_week") == week_key:
            return {"ran": False, "reason": f"Already sent for {week_key}"}

    snaps = load_snapshots(con)
    if snaps.empty:
        return {"ran": False, "reason": "No snapshots available"}
    selected = snaps.iloc[0]
    key = str(selected["snapshot_key"])
    ensure_invoice_detail(con, archive_dir, selected)

    cust = load_customers(con, key)
    monthly = load_monthly(con, key)
    invdf = load_invoices(con, key)
    lines_df = load_invoice_lines(con, key)
    visits = load_field_visits(con)
    followups = load_visit_followups(con)
    assignments = load_customer_assignments(con)
    products_df = load_product_master(con, key)
    fin_runs = load_financial_reconciliation_runs(con)
    fin_meta = fin_runs.iloc[0].to_dict() if not fin_runs.empty else None
    fin_rid = int(fin_meta["run_id"]) if fin_meta is not None else None
    fin_metrics = load_financial_customer_metrics(con, fin_rid) if fin_rid is not None else pd.DataFrame()
    fin_exc = load_financial_exceptions(con, fin_rid) if fin_rid is not None else pd.DataFrame()
    commitments_df = load_collection_commitments(con)
    inv_products_df = load_inventory_products(con, key)
    inv_batches_df = load_inventory_batches(con, key)

    bundle = generate_report_bundle(
        report_name="Saturday evening management status report",
        selected=selected,
        cust=cust,
        monthly=monthly,
        invdf=invdf,
        lines_df=lines_df,
        visits=visits,
        followups=followups,
        assignments=assignments,
        products_df=products_df,
        cfg=cfg,
        fin_run_meta=fin_meta,
        fin_metrics_df=fin_metrics,
        fin_exceptions_df=fin_exc,
        commitments_df=commitments_df,
        inv_products_df=inv_products_df,
        inv_batches_df=inv_batches_df,
    )
    digest_text = build_saturday_digest_text(bundle)
    pdf_bytes = build_report_pdf_bytes(bundle)

    record_report_history(con, bundle=bundle, export_format="SAT_DIGEST", generated_by=actor)

    # Record management in-app alert via alert_engine canonical helper
    now_iso = cur_dt.isoformat(timespec="seconds")
    dedup = f"SaturdayDigest::{week_key}"
    record_alert_if_missing(
        con,
        dedup_key=dedup,
        snapshot_key=key,
        alert_type="Saturday Evening Management Status Report",
        severity="Info",
        customer_code=None,
        customer_name="Management",
        message=digest_text[:900],
    )

    # Optional email delivery
    email_status = "Skipped (no recipients/SMTP)"
    rec_emails = [e.strip() for e in str(settings.get("email_recipients") or "").split(",") if e.strip()]
    if rec_emails and str(settings.get("smtp_host") or "").strip():
        ok_cnt = 0
        for rec in rec_emails:
            ok_mail, _ = send_report_email(
                smtp_host=str(settings.get("smtp_host") or ""),
                smtp_port=int(settings.get("smtp_port") or 587),
                username=str(settings.get("smtp_user") or ""),
                password=str(settings.get("smtp_pass") or ""),
                sender=str(settings.get("smtp_sender") or ""),
                recipient=rec,
                subject=f"Aaradhya BI — Saturday Management Status Report ({selected.cutoff_date})",
                body_text=digest_text,
                attachment_name=f"aaradhya_saturday_status_{selected.cutoff_date}.pdf",
                attachment_bytes=pdf_bytes,
            )
            if ok_mail:
                ok_cnt += 1
        email_status = f"Sent {ok_cnt}/{len(rec_emails)}"

    # WhatsApp webhook / log for management numbers
    wa_phones = [
        normalize_whatsapp_phone(p.strip())
        for p in str(settings.get("whatsapp_recipients") or "").split(",")
        if p.strip()
    ]
    from core.messaging_engine import (
        dispatch_aarawacrm_batch,
        dispatch_waha_batch,
        dispatch_webhook_batch,
    )

    wcfg = load_messaging_webhook_settings(con)
    wa_links: list[str] = []
    wa_dispatched = 0
    valid_phones = [ph for ph in wa_phones if ph]
    if valid_phones:
        for ph in valid_phones:
            wa_links.append(build_whatsapp_link(ph, digest_text))
        mgmt_df = pd.DataFrame(
            [
                {
                    "customer_code": "MGMT",
                    "customer_name": "Management",
                    "whatsapp_number": ph,
                    "segment": "Management",
                    "campaign_type": "Saturday Status Report",
                    "template_name": "Saturday Evening Management Status Report",
                    "rendered_message": digest_text,
                }
                for ph in valid_phones
            ]
        )
        gw_mode = str(wcfg.get("gateway_mode") or "waha")
        if wcfg.get("webhook_enabled") and gw_mode == "waha" and str(wcfg.get("waha_base_url") or "").strip():
            dres = dispatch_waha_batch(
                con,
                mgmt_df,
                base_url=str(wcfg["waha_base_url"]),
                api_key=str(wcfg.get("waha_api_key") or ""),
                session=str(wcfg.get("waha_session") or "default"),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Saturday Scheduler WAHA",
                actor=actor,
                snapshot_key=key,
            )
            wa_dispatched = int(dres.get("sent", 0))
        elif wcfg.get("webhook_enabled") and gw_mode == "aarawacrm" and str(wcfg.get("aarawacrm_base_url") or "").strip():
            dres = dispatch_aarawacrm_batch(
                con,
                mgmt_df,
                base_url=str(wcfg["aarawacrm_base_url"]),
                api_key=str(wcfg.get("aarawacrm_api_key") or ""),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Saturday Scheduler AaraWACRM",
                actor=actor,
                snapshot_key=key,
            )
            wa_dispatched = int(dres.get("sent", 0))
        elif wcfg.get("webhook_enabled") and str(wcfg.get("webhook_url") or "").strip():
            dres = dispatch_webhook_batch(
                con,
                mgmt_df,
                webhook_url=str(wcfg["webhook_url"]),
                auth_token=str(wcfg.get("auth_token") or ""),
                channel="Saturday Scheduler Webhook",
                actor=actor,
                snapshot_key=key,
            )
            wa_dispatched = int(dres.get("sent", 0))
        else:
            for ph in valid_phones:
                record_message_dispatch(
                    con,
                    customer_code="MGMT",
                    customer_name="Management",
                    recipient_phone=ph,
                    segment="Management",
                    campaign_type="Saturday Status Report",
                    template_name="Saturday Evening Management Status Report",
                    message_text=digest_text,
                    channel="Saturday Scheduler",
                    status="Queued",
                    dispatched_by=actor,
                    snapshot_key=key,
                    client_uuid=f"sat-digest-{week_key}-{ph}",
                )
                wa_dispatched += 1
    else:
        wa_links.append(build_whatsapp_link("", digest_text))

    summary_status = f"{week_key} · Email: {email_status} · WhatsApp logged: {wa_dispatched}"
    settings["last_sent_week"] = week_key
    settings["last_run_at"] = now_iso
    settings["last_status"] = summary_status
    save_saturday_digest_settings(con, settings, actor=actor)
    con.commit()

    return {
        "ran": True,
        "week_key": week_key,
        "summary_status": summary_status,
        "digest_text": digest_text,
        "whatsapp_links": wa_links,
        "bundle": bundle,
    }

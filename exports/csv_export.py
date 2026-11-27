"""CSV and text report export builders."""

from __future__ import annotations

import pandas as pd

from core.formatting import format_inr


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialize a DataFrame to UTF-8 BOM CSV bytes for Excel compatibility."""
    return df.to_csv(index=False).encode("utf-8-sig")


def build_management_report_text(
    *,
    period_label: str,
    source_file: str,
    cutoff_date: str,
    total_sales: float,
    total_invoices: int,
    total_customers: int,
    period_sales: float,
    period_invoices: int,
    period_customers: int,
    alert_df: pd.DataFrame,
    visit_count: int,
    completed_count: int,
    due_count: int,
) -> str:
    """Generate the plain-text management summary report."""
    report_lines = [
        "AARADHYA PHARMACEUTICALS — MANAGEMENT REPORT",
        period_label,
        f"Snapshot: {source_file}",
        f"Snapshot cutoff: {cutoff_date}",
        f"Recorded sales (selected snapshot): {format_inr(total_sales, decimals=2)}",
        f"Sales invoices: {total_invoices}",
        f"Customers with sales: {total_customers}",
        f"Report-period sales: {format_inr(period_sales, decimals=2)}",
        f"Report-period invoices: {period_invoices}",
        f"Report-period customers: {period_customers}",
        f"Customer alerts: {len(alert_df)}",
        f"Visit records: {visit_count}",
        f"Completed visits: {completed_count}",
        f"Follow-ups due/overdue: {due_count}",
        "",
        "ALERTS",
    ]
    if alert_df.empty:
        report_lines.append("No customers meet current alert rules.")
    else:
        for _, r in (
            alert_df.sort_values("days_since_purchase", ascending=False).head(100).iterrows()
        ):
            report_lines.append(f"{r.customer_code} | {r.customer_name} | {r.alert_reason}")
    return "\n".join(map(str, report_lines))

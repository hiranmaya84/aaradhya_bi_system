"""Automated Reports (CSV/TXT/Excel/PDF + history + optional email) and In-App Alerts UI."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from app_modules.help_view import render_inline_report_help
from core.alert_engine import acknowledge_alert, load_alerts, sync_alerts
from core.database import (
    ensure_invoice_detail,
    load_customer_assignments,
    load_field_visits,
    load_import_audit,
    load_invoice_lines,
    load_invoices,
    load_product_master,
    load_visit_followups,
)
from core.financial_reconciliation import (
    load_collection_commitments,
    load_financial_customer_metrics,
    load_financial_exceptions,
    load_financial_reconciliation_runs,
)
from core.formatting import format_inr
from core.inventory_intelligence import load_inventory_batches, load_inventory_products
from core.report_engine import (
    REPORT_CATALOG,
    build_saturday_digest_text,
    generate_report_bundle,
    load_report_history,
    load_saturday_digest_settings,
    record_report_history,
    run_saturday_management_digest,
    save_saturday_digest_settings,
    send_report_email,
)
from core.sales_calculations import compute_alert_register, compute_report_period_metrics
from exports.csv_export import build_management_report_text
from exports.excel_export import build_report_excel_bytes
from exports.pdf_export import build_report_pdf_bytes


def render_reports_and_alerts_section(
    con,
    archive_dir: Path,
    selected,
    key: str,
    cust: pd.DataFrame,
    monthly: pd.DataFrame,
    cfg: dict,
    actor: str = "operator",
) -> None:
    """Render quick period reports, 8 scheduled report packs (XLSX/PDF), and in-app alert queue."""
    sales = float(cust.total_sales.sum())
    invoices = int(cust.invoice_count.sum())
    n = len(cust)

    if "report_alert_msg" in st.session_state:
        st.success(st.session_state.pop("report_alert_msg"))

    st.subheader("Quick management summary & alert register")
    st.caption(
        "Builds downloadable summaries from the selected snapshot and manually recorded visit register. "
        "Alerts are prompts for review, not diagnoses of customer intent."
    )
    report_type = (
        st.segmented_control(
            "Reporting period",
            ["Daily operations", "Weekly review", "Monthly review"],
            default="Daily operations",
            key="report_period_seg",
        )
        or "Daily operations"
    )
    alert_drop = st.slider(
        "Flag customer sales decline at or below (%)", min_value=10, max_value=60, value=20, step=5
    )

    ensure_invoice_detail(con, archive_dir, selected)
    invdf = load_invoices(con, key)
    lines_df = load_invoice_lines(con, key)
    visits = load_field_visits(con)
    followups = load_visit_followups(con)
    assignments = load_customer_assignments(con)
    products_df = load_product_master(con, key)

    period_label, period_sales, period_invoices, period_customers = compute_report_period_metrics(
        report_type=report_type,
        cutoff_date=selected.cutoff_date,
        monthly=monthly,
        total_sales=sales,
        total_invoices=invoices,
        total_customers=n,
        invdf=invdf if report_type == "Weekly review" else None,
    )

    a, b, c = st.columns(3)
    a.metric("Report sales", format_inr(period_sales))
    b.metric("Report invoices", f"{period_invoices:,}")
    c.metric("Customers with sales", f"{period_customers:,}")

    alert_df = compute_alert_register(cust, alert_drop)
    if alert_df.empty:
        st.success("No customers meet the selected decline/recency alert rules.")
    else:
        st.dataframe(
            alert_df.sort_values("days_since_purchase", ascending=False),
            width="stretch",
            height=260,
            alt="Management alert register",
            hide_index=True,
        )
    csv_download(
        alert_df, "aaradhya_management_alert_register.csv", "Download alert register CSV"
    )

    if not visits.empty:
        visits["next_followup_dt"] = pd.to_datetime(visits["next_followup"], errors="coerce")
        due_v = visits[
            visits["next_followup_dt"].notna()
            & (visits["next_followup_dt"] <= pd.Timestamp(date.today()))
            & (~visits["status"].eq("Cancelled"))
        ]
        completed_v = visits[visits["status"] == "Completed"]
    else:
        due_v = pd.DataFrame()
        completed_v = pd.DataFrame()

    report_text = build_management_report_text(
        period_label=period_label,
        source_file=selected.source_file,
        cutoff_date=selected.cutoff_date,
        total_sales=sales,
        total_invoices=invoices,
        total_customers=n,
        period_sales=period_sales,
        period_invoices=period_invoices,
        period_customers=period_customers,
        alert_df=alert_df,
        visit_count=len(visits),
        completed_count=len(completed_v),
        due_count=len(due_v),
    )
    st.download_button(
        "Download management report (TXT)",
        report_text.encode("utf-8"),
        file_name="aaradhya_management_report.txt",
        mime="text/plain",
    )

    st.divider()
    st.subheader("Structured business reports (Excel & PDF)")
    report_names = [name for name, _ in REPORT_CATALOG]
    freq_lookup = dict(REPORT_CATALOG)
    sel_report = st.selectbox(
        "Select report pack",
        report_names,
        format_func=lambda nm: f"{nm} ({freq_lookup[nm]})",
        key="structured_report_select",
    )
    render_inline_report_help(sel_report)

    fin_runs = load_financial_reconciliation_runs(con)
    fin_meta = fin_runs.iloc[0].to_dict() if not fin_runs.empty else None
    fin_rid = int(fin_meta["run_id"]) if fin_meta is not None else None
    fin_metrics = load_financial_customer_metrics(con, fin_rid) if fin_rid is not None else pd.DataFrame()
    fin_exc = load_financial_exceptions(con, fin_rid) if fin_rid is not None else pd.DataFrame()
    commitments_df = load_collection_commitments(con)
    inv_products_df = load_inventory_products(con, key)
    inv_batches_df = load_inventory_batches(con, key)

    bundle = generate_report_bundle(
        report_name=sel_report,
        selected=selected,
        cust=cust,
        monthly=monthly,
        invdf=invdf,
        lines_df=lines_df,
        visits=visits,
        followups=followups,
        assignments=assignments,
        products_df=products_df,
        alert_drop=alert_drop,
        cfg=cfg,
        fin_run_meta=fin_meta,
        fin_metrics_df=fin_metrics,
        fin_exceptions_df=fin_exc,
        commitments_df=commitments_df,
        inv_products_df=inv_products_df,
        inv_batches_df=inv_batches_df,
    )
    xlsx_bytes = build_report_excel_bytes(bundle)
    pdf_bytes = build_report_pdf_bytes(bundle)

    e1, e2, e3 = st.columns(3)
    slug = sel_report.lower().replace(" ", "_")
    if e1.download_button(
        "Download Excel (.xlsx)",
        xlsx_bytes,
        file_name=f"aaradhya_{slug}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="dl_report_xlsx",
    ):
        record_report_history(con, bundle=bundle, export_format="XLSX", generated_by=actor)

    if e2.download_button(
        "Download PDF (.pdf)",
        pdf_bytes,
        file_name=f"aaradhya_{slug}.pdf",
        mime="application/pdf",
        key="dl_report_pdf",
    ):
        record_report_history(con, bundle=bundle, export_format="PDF", generated_by=actor)

    if e3.button("Log report generation to history", key="log_report_btn"):
        record_report_history(con, bundle=bundle, export_format="IN_APP", generated_by=actor)
        st.session_state["report_alert_msg"] = f"Logged '{sel_report}' to report history."
        st.rerun()

    with st.expander("Preview report summary & tables"):
        st.json(bundle["summary_metrics"])
        for tname, tdf in bundle["tables"].items():
            st.markdown(f"**{tname}**")
            st.dataframe(tdf.head(50), width="stretch", alt=tname, hide_index=True)

    with st.expander("Saturday Evening Management Status Report (Business + Credit + Product Expiry)"):
        sat_cfg = load_saturday_digest_settings(con)
        st.caption(
            f"Automatically compiles Business Health, Credit Health & Product Expiry Status every Saturday at {sat_cfg.get('run_time', '18:00')}. "
            f"Last run: {sat_cfg.get('last_run_at') or 'Never'} ({sat_cfg.get('last_status') or 'Pending'})"
        )
        with st.form("saturday_digest_settings_form"):
            sc1, sc2, sc3 = st.columns(3)
            s_enabled = sc1.checkbox("Enable automatic Saturday evening report", value=bool(sat_cfg.get("enabled", True)))
            s_time = sc2.text_input("Saturday evening time (HH:MM)", value=str(sat_cfg.get("run_time") or "18:00"))
            s_wa = sc3.text_input(
                "Management WhatsApp numbers (comma-separated)",
                value=str(sat_cfg.get("whatsapp_recipients") or ""),
                placeholder="9876543210, 9988776655",
            )
            se1, se2 = st.columns(2)
            s_email = se1.text_input(
                "Management emails (comma-separated, optional)",
                value=str(sat_cfg.get("email_recipients") or ""),
            )
            s_smtp_host = se2.text_input(
                "SMTP host for Saturday email (optional)",
                value=str(sat_cfg.get("smtp_host") or ""),
            )
            ss1, ss2, ss3 = st.columns(3)
            s_smtp_port = int(ss1.number_input("SMTP port", min_value=1, max_value=65535, value=int(sat_cfg.get("smtp_port") or 587), key="sat_smtp_port"))
            s_smtp_user = ss2.text_input("SMTP username", value=str(sat_cfg.get("smtp_user") or ""), key="sat_smtp_user")
            s_smtp_pass = ss3.text_input("SMTP password", value=str(sat_cfg.get("smtp_pass") or ""), type="password", key="sat_smtp_pass")
            s_smtp_sender = st.text_input("Sender email", value=str(sat_cfg.get("smtp_sender") or ""), key="sat_smtp_sender")

            if st.form_submit_button("Save Saturday Schedule & Recipients"):
                sat_cfg.update(
                    {
                        "enabled": bool(s_enabled),
                        "run_time": s_time.strip() or "18:00",
                        "whatsapp_recipients": s_wa.strip(),
                        "email_recipients": s_email.strip(),
                        "smtp_host": s_smtp_host.strip(),
                        "smtp_port": s_smtp_port,
                        "smtp_user": s_smtp_user.strip(),
                        "smtp_pass": s_smtp_pass,
                        "smtp_sender": s_smtp_sender.strip(),
                    }
                )
                save_saturday_digest_settings(con, sat_cfg, actor=actor)
                st.session_state["report_alert_msg"] = "Saved Saturday Evening Management Report schedule."
                st.rerun()

        if st.button("Generate & Share Saturday Management Report Now", type="primary", key="btn_run_sat_now"):
            sat_res = run_saturday_management_digest(
                con, archive_dir=archive_dir, cfg=cfg, force=True, actor=actor
            )
            if sat_res.get("ran"):
                st.session_state["last_sat_digest_text"] = sat_res.get("digest_text", "")
                st.session_state["last_sat_wa_links"] = sat_res.get("whatsapp_links", [])
                st.success(f"Saturday Status Report generated: {sat_res.get('summary_status')}")
            else:
                st.warning(str(sat_res.get("reason") or "Could not run Saturday report."))

        if st.session_state.get("last_sat_digest_text"):
            st.text_area(
                "Latest Saturday Status Report Digest",
                value=str(st.session_state["last_sat_digest_text"]),
                height=240,
            )
            for idx, wl in enumerate(st.session_state.get("last_sat_wa_links", [])):
                st.link_button(f"Share Saturday Report on WhatsApp #{idx + 1}", wl)

    with st.expander("Optional SMTP email delivery"):
        st.caption(
            "Email delivery is strictly optional and only reports sent after SMTP server confirmation."
        )
        with st.form("smtp_email_form"):
            s1, s2 = st.columns(2)
            smtp_host = s1.text_input("SMTP host", placeholder="smtp.example.com")
            smtp_port = int(s2.number_input("SMTP port", min_value=1, max_value=65535, value=587))
            s3, s4 = st.columns(2)
            smtp_user = s3.text_input("SMTP username")
            smtp_pass = s4.text_input("SMTP password", type="password")
            s5, s6 = st.columns(2)
            sender = s5.text_input("Sender email")
            recipient = s6.text_input("Recipient email")
            attach_fmt = st.selectbox("Attachment format", ["PDF", "Excel (.xlsx)"])
            if st.form_submit_button("Send report via SMTP"):
                is_pdf = attach_fmt == "PDF"
                ok_mail, mail_msg = send_report_email(
                    smtp_host=smtp_host,
                    smtp_port=smtp_port,
                    username=smtp_user,
                    password=smtp_pass,
                    sender=sender,
                    recipient=recipient,
                    subject=f"Aaradhya BI — {sel_report} ({selected.cutoff_date})",
                    body_text=report_text,
                    attachment_name=f"aaradhya_{slug}.{'pdf' if is_pdf else 'xlsx'}",
                    attachment_bytes=pdf_bytes if is_pdf else xlsx_bytes,
                )
                if ok_mail:
                    record_report_history(con, bundle=bundle, export_format="EMAIL", generated_by=actor)
                    st.success(mail_msg)
                else:
                    st.error(mail_msg)

    st.divider()
    st.subheader("In-app business alert centre")
    import_audit_df = load_import_audit(con)
    sync_alerts(
        con,
        snapshot_row=selected,
        cust=cust,
        monthly=monthly,
        invdf=invdf,
        visits=visits,
        followups=followups,
        import_audit_df=import_audit_df,
        cfg=cfg,
    )
    all_alerts = load_alerts(con, active_only=False)
    if all_alerts.empty:
        st.info("No alerts recorded.")
    else:
        af1, af2 = st.columns(2)
        st_f = af1.multiselect(
            "Alert status", ["Active", "Acknowledged"], default=["Active"], key="inapp_alert_status"
        )
        sev_f = af2.multiselect(
            "Severity",
            ["Critical", "High", "Medium", "Info"],
            default=["Critical", "High", "Medium", "Info"],
            key="inapp_alert_sev",
        )
        aview = all_alerts[all_alerts["status"].isin(st_f) & all_alerts["severity"].isin(sev_f)]
        st.dataframe(
            aview,
            column_config={
                "alert_id": st.column_config.NumberColumn("Alert #", format="%d", width="small"),
                "severity": st.column_config.TextColumn("Severity", width="small"),
                "alert_type": st.column_config.TextColumn("Type"),
                "customer_code": st.column_config.TextColumn("Customer code", width="small"),
                "customer_name": st.column_config.TextColumn("Customer"),
                "message": st.column_config.TextColumn("Message"),
                "status": st.column_config.TextColumn("Status", width="small"),
                "created_at": st.column_config.TextColumn("Created"),
                "acknowledged_at": st.column_config.TextColumn("Acknowledged"),
                "acknowledged_by": st.column_config.TextColumn("Ack by", width="small"),
                "dedup_key": st.column_config.TextColumn("Dedup key", width="small"),
                "snapshot_key": st.column_config.TextColumn("Snapshot", width="small"),
            },
            width="stretch",
            height=300,
            hide_index=True,
            alt="In-app business alerts",
        )

        active_ids = all_alerts[all_alerts["status"] == "Active"]["alert_id"].tolist()
        if active_ids:
            amap = all_alerts.set_index("alert_id").to_dict("index")
            ack_id = st.selectbox(
                "Acknowledge active alert",
                active_ids,
                format_func=lambda aid: f"#{aid} · [{amap[aid]['severity']}] {amap[aid]['alert_type']} — {amap[aid]['message'][:70]}",
                key="ack_alert_select",
            )
            if st.button("Acknowledge selected alert"):
                acknowledge_alert(con, int(ack_id), actor=actor)
                st.session_state["report_alert_msg"] = f"Alert #{ack_id} acknowledged."
                st.rerun()

    with st.expander("Report generation history"):
        rhist = load_report_history(con)
        if rhist.empty:
            st.info("No reports logged yet.")
        else:
            st.dataframe(
                rhist,
                column_config={
                    "report_id": st.column_config.NumberColumn("#", format="%d", width="small"),
                    "generated_at": st.column_config.TextColumn("Generated"),
                    "generated_by": st.column_config.TextColumn("By", width="small"),
                    "report_name": st.column_config.TextColumn("Report"),
                    "frequency": st.column_config.TextColumn("Frequency", width="small"),
                    "snapshot_key": st.column_config.TextColumn("Snapshot", width="small"),
                    "period_label": st.column_config.TextColumn("Period", width="small"),
                    "export_format": st.column_config.TextColumn("Format", width="small"),
                },
                width="stretch",
                hide_index=True,
                alt="Report generation history",
            )

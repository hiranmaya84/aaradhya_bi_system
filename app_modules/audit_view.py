"""Sidebar snapshot upload, validation report, enhanced snapshot comparison, backup/restore, and audit log."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from app_modules.common import csv_download
from core.auth import has_permission
from core.backup_restore import (
    create_database_backup,
    create_full_backup_bundle,
    restore_from_backup_bytes,
)
from core.config import load_config
from core.server_scheduler import (
    load_watch_folder_settings,
    run_marg_watch_folder_scan,
    save_watch_folder_settings,
)
from core.data_import import analyze_zip
from core.data_quality import (
    evaluate_snapshot_data_quality,
    load_calculation_audit,
    load_snapshot_data_quality,
    save_snapshot_data_quality,
)
from core.database import (
    delete_snapshot,
    ensure_invoice_detail,
    load_audit_log,
    load_customers,
    load_import_audit,
    load_invoice_lines,
    load_invoices,
    load_monthly,
    load_snapshot_zip_bytes,
    log_audit_event,
    log_import_attempt,
    save_snapshot,
)
from core.formatting import format_inr
from core.ledger_reconciliation import (
    delete_ledger_import,
    load_ledger_imports,
    parse_and_reconcile_ledger,
    save_ledger_reconciliation,
)
from core.migrations import get_schema_version
from core.sales_calculations import compare_snapshots_detailed


_FY_OPTIONS = [
    "Auto-detect from cutoff",
    "FY26-27",
    "FY25-26",
    "FY24-25",
    "FY23-24",
    "FY22-23",
    "FY21-22",
]


def render_sidebar_snapshot_upload(con, archive_dir: Path, current_user: dict) -> None:
    """Render sidebar Marg ERP9 ZIP upload inside a compact popover."""
    user_id = int(current_user["user_id"])
    can_upload = has_permission(current_user.get("role"), "upload_snapshot")
    with st.sidebar:
        st.divider()
        if not can_upload:
            st.caption(f"Role `{current_user.get('role')}` · Read-only snapshots")
        else:
            with st.popover("Import Marg ZIP", icon=":material/upload_file:", width="stretch"):
                upload = st.file_uploader("Upload a new Marg ERP9 export ZIP", type=["zip"])
                sb_fy = st.selectbox("Financial Year", _FY_OPTIONS, index=0, key="sb_upload_fy")
                sb_hist = st.checkbox("Mark as historical FY baseline", value=False, key="sb_upload_hist")
                if upload is not None and st.button("Validate and import snapshot", type="primary", width="stretch"):
                    raw = upload.getvalue()
                    digest = hashlib.sha256(raw).hexdigest()
                    try:
                        with st.spinner(
                            "Extracting, validating tables, and updating intelligence…"
                        ):
                            result = analyze_zip(raw, upload.name)
                            ok, msg = save_snapshot(
                                con,
                                archive_dir,
                                result,
                                upload.name,
                                raw,
                                acting_user_id=user_id,
                                financial_year=None if sb_fy == "Auto-detect from cutoff" else sb_fy,
                                is_historical_fy=sb_hist,
                            )
                        st.session_state["last_validation_report"] = result.get("validation_report", [])
                        st.session_state["last_validation_file"] = upload.name
                        if ok:
                            st.success(f"Snapshot imported: {msg}")
                        else:
                            st.warning(msg)
                    except Exception as e:
                        log_import_attempt(
                            con,
                            source_file=upload.name,
                            sha256=digest,
                            snapshot_key=None,
                            status="Failed",
                            error_message=str(e),
                        )
                        st.error(f"Import failed; no snapshot was saved. {e}")
                st.caption("Snapshots are append-only; duplicate ZIP hashes are rejected.")


def render_audit_history_tab(
    con,
    selected,
    snaps: pd.DataFrame,
    *,
    db_path: Path,
    archive_dir: Path,
    backup_dir: Path,
    current_user: dict,
) -> None:
    """Render validation report, enhanced snapshot comparison, backup/restore, and audit history."""
    user_id = int(current_user["user_id"])
    actor = str(current_user["username"])
    can_backup_restore = has_permission(current_user.get("role"), "backup_restore")
    can_delete_snapshot = has_permission(current_user.get("role"), "delete_snapshot")
    can_upload = has_permission(current_user.get("role"), "upload_snapshot")

    with st.container(border=True):
        st.subheader(":material/history: Historical Financial Year Snapshots (Growth & Prediction)")
        st.caption(
            "Upload old Financial Year Marg ERP9 export ZIPs (e.g. FY23-24, FY24-25, FY25-26) to build multi-year "
            "YoY growth benchmarks and seasonal revenue predictions in Sales Intelligence."
        )
        if not snaps.empty:
            fy_cols = [
                c
                for c in ["financial_year", "cutoff_date", "period_start", "period_end", "source_file", "status"]
                if c in snaps.columns
            ]
            st.dataframe(snaps[fy_cols], width="stretch", height=200, hide_index=True)

        if can_upload:
            h1, h2 = st.columns([2.2, 1.2], vertical_alignment="bottom")
            hist_files = h1.file_uploader(
                "Upload old Financial Year Marg ZIP(s)",
                type=["zip"],
                accept_multiple_files=True,
                key="hist_fy_zip_uploader",
            )
            hist_fy_pick = h2.selectbox(
                "Tag Financial Year",
                _FY_OPTIONS,
                index=0,
                key="hist_fy_tag_select",
            )
            if hist_files and st.button("Import Historical FY Snapshot(s)", type="primary", key="hist_fy_import_btn"):
                imported_cnt = 0
                for uf in hist_files:
                    raw = uf.getvalue()
                    digest = hashlib.sha256(raw).hexdigest()
                    try:
                        res = analyze_zip(raw, uf.name)
                        ok, msg = save_snapshot(
                            con,
                            archive_dir,
                            res,
                            uf.name,
                            raw,
                            acting_user_id=user_id,
                            financial_year=None if hist_fy_pick == "Auto-detect from cutoff" else hist_fy_pick,
                            is_historical_fy=True,
                        )
                        if ok:
                            imported_cnt += 1
                            st.success(f"{uf.name}: {msg}")
                        else:
                            st.warning(f"{uf.name}: {msg}")
                    except Exception as exc:
                        log_import_attempt(
                            con,
                            source_file=uf.name,
                            sha256=digest,
                            snapshot_key=None,
                            status="Failed",
                            error_message=str(exc),
                        )
                        st.error(f"{uf.name} failed: {exc}")
                if imported_cnt > 0:
                    st.rerun()

    if "last_validation_report" in st.session_state and st.session_state["last_validation_report"]:
        st.subheader(
            f"Latest import validation report ({st.session_state.get('last_validation_file', '')})"
        )
        st.dataframe(
            pd.DataFrame(st.session_state["last_validation_report"]),
            width="stretch",
            alt="Latest import validation report",
        )

    st.subheader("Source audit and validation")
    schema_ver = get_schema_version(con)
    st.write(
        {
            "Source ZIP": selected.source_file,
            "SHA-256": selected.sha256,
            "Upload timestamp": selected.uploaded_at,
            "Data cutoff": selected.cutoff_date,
            "Sales period": f"{selected.period_start} to {selected.period_end}",
            "Scoring methodology": selected.methodology,
            "Database schema version": f"v{schema_ver}",
        }
    )

    audit_data = json.loads(selected.audit_json)
    if "validation_report" in audit_data:
        st.markdown("**Snapshot validation report**")
        st.dataframe(
            pd.DataFrame(audit_data["validation_report"]),
            width="stretch",
            alt="Selected snapshot validation report",
        )
    with st.expander("Raw audit metadata JSON"):
        st.json(audit_data)

    for w in json.loads(selected.warnings_json):
        st.warning(w)

    st.subheader("Historical snapshots")
    history = snaps[
        [
            "id",
            "source_file",
            "uploaded_at",
            "cutoff_date",
            "period_start",
            "period_end",
            "status",
            "methodology",
            "sha256",
        ]
    ]
    st.dataframe(history, width="stretch", alt="Historical snapshots")

    if len(snaps) > 1:
        st.subheader("Snapshot comparison")
        snap_indices = snaps.index.tolist()
        col_a, col_b = st.columns(2)
        idx_later = col_a.selectbox(
            "Target (later) snapshot",
            snap_indices,
            index=0,
            key="cmp_later",
            format_func=lambda i: f"{snaps.loc[i, 'source_file']} · cutoff {snaps.loc[i, 'cutoff_date']} ({snaps.loc[i, 'uploaded_at']})",
        )
        idx_prev = col_b.selectbox(
            "Baseline (previous) snapshot",
            snap_indices,
            index=1,
            key="cmp_prev",
            format_func=lambda i: f"{snaps.loc[i, 'source_file']} · cutoff {snaps.loc[i, 'cutoff_date']} ({snaps.loc[i, 'uploaded_at']})",
        )

        later_snap = snaps.loc[idx_later]
        prev_snap = snaps.loc[idx_prev]

        if later_snap.snapshot_key == prev_snap.snapshot_key:
            st.info("Select two different snapshots to view a comparison.")
        else:
            ensure_invoice_detail(con, archive_dir, later_snap)
            ensure_invoice_detail(con, archive_dir, prev_snap)

            later_cust = load_customers(con, later_snap.snapshot_key)
            prev_cust = load_customers(con, prev_snap.snapshot_key)
            later_inv = load_invoices(con, later_snap.snapshot_key)
            prev_inv = load_invoices(con, prev_snap.snapshot_key)
            later_lines = load_invoice_lines(con, later_snap.snapshot_key)
            prev_lines = load_invoice_lines(con, prev_snap.snapshot_key)
            later_monthly = load_monthly(con, later_snap.snapshot_key)

            cmp_res = compare_snapshots_detailed(
                latest_cust=later_cust,
                prev_cust=prev_cust,
                latest_cutoff=later_snap.cutoff_date,
                prev_cutoff=prev_snap.cutoff_date,
                latest_inv=later_inv,
                prev_inv=prev_inv,
                latest_lines=later_lines,
                prev_lines=prev_lines,
                latest_monthly=later_monthly,
            )

            sd = cmp_res["source_diff"]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Overlap cutoff", sd["overlap_cutoff"])
            m2.metric("New post-cutoff sales", format_inr(sd["new_period_sales"]))
            m3.metric("New post-cutoff invoices", f"{sd['new_period_invoices']:,}")
            m4.metric("Historical overlap delta", format_inr(sd["historical_sales_revision"]))

            if sd["has_historical_revision"]:
                st.warning(
                    f"Historical source data difference detected on or before {sd['overlap_cutoff']}: "
                    f"overlapping period sales shifted by {format_inr(sd['historical_sales_revision'])} "
                    f"({sd['overlap_invoices_previous']:,} vs {sd['overlap_invoices_latest']:,} invoices). "
                    "This reflects edited/corrected historical Marg source records rather than new post-cutoff transactions."
                )
            else:
                st.success(
                    f"No historical source-data drift detected on or before {sd['overlap_cutoff']}; "
                    "snapshot difference is from new transactions."
                )

            cust_diff = cmp_res["customer_diff"]
            st.markdown("**Customer-level sales comparison**")
            st.dataframe(
                cust_diff.sort_values("sales_change", ascending=False),
                width="stretch",
                alt="Customer-level snapshot comparison",
            )
            csv_download(
                cust_diff, "aaradhya_snapshot_comparison.csv", "Download customer comparison CSV"
            )

            q_col, p_col = st.columns(2)
            with q_col:
                st.markdown("**Quarterly sales summary (target snapshot)**")
                if not cmp_res["quarterly"].empty:
                    st.dataframe(
                        cmp_res["quarterly"].style.format({"sales": lambda v: format_inr(v)}),
                        width="stretch",
                        alt="Quarterly sales summary",
                    )
            with p_col:
                st.markdown("**Product-level comparison (unreconciled dis.AMMMOUNT)**")
                pdiff = cmp_res["product_diff"]
                if not pdiff.empty:
                    st.dataframe(
                        pdiff.sort_values("line_amount_change", ascending=False).head(200),
                        width="stretch",
                        alt="Product-level line amount comparison",
                    )
                    csv_download(
                        pdiff,
                        "aaradhya_product_snapshot_comparison.csv",
                        "Download product comparison CSV",
                    )
                else:
                    st.info("Line-level product comparison unavailable for one or both snapshots.")

    st.divider()
    st.subheader("Backup, restore & snapshot recovery")
    if not can_backup_restore:
        st.info(
            f"Role **{current_user.get('role')}** cannot create backups or restore databases. Contact an Administrator."
        )
    else:
        b1, b2 = st.columns(2)
        with b1:
            st.markdown("**Create verified backup**")
            if st.button("Generate full backup ZIP (DB + snapshots)", type="primary"):
                try:
                    bundle_path, bundle_bytes = create_full_backup_bundle(
                        db_path, archive_dir, backup_dir, con=con, acting_user_id=user_id
                    )
                    log_audit_event(
                        con,
                        actor=actor,
                        action="backup_created",
                        entity_type="backup",
                        entity_id=bundle_path.name,
                    )
                    st.session_state["latest_backup_bytes"] = bundle_bytes
                    st.session_state["latest_backup_name"] = bundle_path.name
                    st.success(f"Backup verified and saved to {bundle_path.name}")
                except Exception as e:
                    st.error(f"Backup failed: {e}")

            if "latest_backup_bytes" in st.session_state:
                st.download_button(
                    "Download full backup ZIP",
                    st.session_state["latest_backup_bytes"],
                    file_name=st.session_state["latest_backup_name"],
                    mime="application/zip",
                )

            if st.button("Create SQLite DB-only backup"):
                try:
                    db_bkp = create_database_backup(
                        db_path, backup_dir, label="manual", con=con, acting_user_id=user_id
                    )
                    log_audit_event(
                        con,
                        actor=actor,
                        action="db_backup_created",
                        entity_type="backup",
                        entity_id=db_bkp.name,
                    )
                    st.success(f"Database backup saved: {db_bkp.name}")
                except Exception as e:
                    st.error(f"Database backup failed: {e}")

        with b2:
            st.markdown("**Restore from backup**")
            restore_file = st.file_uploader(
                "Upload backup ZIP or .sqlite file", type=["zip", "sqlite"], key="restore_uploader"
            )
            confirm_restore = st.checkbox(
                "Confirm restore (automatically takes a pre-restore safety backup first)",
                key="confirm_restore_chk",
            )
            if restore_file is not None and st.button("Restore selected backup"):
                if not confirm_restore:
                    st.error("Check the restore confirmation box before proceeding.")
                else:
                    try:
                        info = restore_from_backup_bytes(
                            restore_file.getvalue(),
                            db_path=db_path,
                            archive_dir=archive_dir,
                            backup_dir=backup_dir,
                            con=con,
                            acting_user_id=user_id,
                            active_con=con,
                        )
                        st.cache_resource.clear()
                        st.success(
                            f"Restored {info['snapshots']} snapshots and {info['field_visits']} field visits."
                        )
                        st.rerun()
                    except Exception as e:
                        st.error(f"Restore failed; live database unchanged. {e}")

    if can_delete_snapshot:
        with st.expander("Snapshot deletion (with confirmation)"):
            st.caption(
                "Deletes a snapshot and its derived metrics/invoices while preserving manual field-visit records."
            )
            del_idx = st.selectbox(
                "Select snapshot to delete",
                snaps.index.tolist(),
                key="delete_snap_select",
                format_func=lambda i: f"{snaps.loc[i, 'snapshot_key']} · {snaps.loc[i, 'source_file']} · cutoff {snaps.loc[i, 'cutoff_date']}",
            )
            del_row = snaps.loc[del_idx]
            del_phrase = st.text_input(
                f"Type `DELETE {del_row.snapshot_key}` to confirm", key="delete_phrase_input"
            )
            del_zip_chk = st.checkbox("Also remove archived source ZIP file from snapshots/", value=False)
            if st.button("Delete selected snapshot"):
                if del_phrase.strip() != f"DELETE {del_row.snapshot_key}":
                    st.error(f"Confirmation text must match: DELETE {del_row.snapshot_key}")
                else:
                    ok_del, msg_del = delete_snapshot(
                        con,
                        archive_dir,
                        del_row.snapshot_key,
                        delete_archive_zip=del_zip_chk,
                        acting_user_id=user_id,
                    )
                    if ok_del:
                        st.success(msg_del)
                        st.rerun()
                    else:
                        st.error(msg_del)

    st.divider()
    st.subheader("Data Quality Centre & Marg Schema Discovery")
    st.caption(
        "Evaluates source completeness, inventory/batch integrity, unit consistency, and salesman attribution "
        "(95–100% High confidence · 80–94% Review recommended · <80% Restricted)."
    )
    dq_cfg = load_config()
    dq_persisted = load_snapshot_data_quality(con, selected.snapshot_key)
    zip_bytes = load_snapshot_zip_bytes(archive_dir, str(selected.source_file), str(selected.sha256))

    dq_run_requested = st.button(
        "Run / refresh Data Quality & Schema Discovery",
        key="run_dq_discovery_btn",
    )
    if (dq_persisted.empty or dq_run_requested) and zip_bytes is not None:
        try:
            dq_live = evaluate_snapshot_data_quality(zip_bytes, cfg=dq_cfg, con=con)
            save_snapshot_data_quality(
                con,
                snapshot_key=str(selected.snapshot_key),
                dq_result=dq_live,
                run_by=actor,
            )
            st.session_state["dq_live_discovery"] = dq_live
            dq_persisted = load_snapshot_data_quality(con, selected.snapshot_key)
            if dq_run_requested:
                st.success("Data quality & Marg schema audit updated for the selected snapshot.")
        except Exception as exc:
            st.error(f"Data quality evaluation failed: {exc}")

    if dq_persisted.empty:
        st.info("Archived source ZIP unavailable for automated schema discovery on this snapshot.")
    else:
        st.dataframe(
            dq_persisted[
                [
                    "module",
                    "quality_pct",
                    "confidence_band",
                    "numerator",
                    "denominator",
                    "computed_at",
                ]
            ],
            width="stretch",
            hide_index=True,
            alt="Module data quality confidence scores",
        )
        all_dq_excs: list[dict] = []
        for raw_exc in dq_persisted["exceptions_json"].tolist():
            try:
                all_dq_excs.extend(json.loads(raw_exc or "[]"))
            except Exception:
                continue
        if all_dq_excs:
            with st.expander("Data governance exceptions & quarantine summary"):
                st.dataframe(
                    pd.DataFrame(all_dq_excs),
                    width="stretch",
                    hide_index=True,
                    alt="Data governance exceptions and quarantine counts",
                )

        if zip_bytes is not None:
            dq_live = st.session_state.get("dq_live_discovery")
            if dq_live is None:
                try:
                    dq_live = evaluate_snapshot_data_quality(zip_bytes, cfg=dq_cfg, con=con)
                except Exception:
                    dq_live = None
            if dq_live is not None:
                disc = dq_live["discovery"]
                with st.expander("Marg ERP9 schema discovery & module readiness"):
                    st.write(
                        {
                            "Schema mapping version": disc["schema_mapping_version"],
                            "mdis TYPE counts": disc["mdis_types"],
                            "Top pro UNIT values": disc["pro_units"],
                            "Module readiness": disc["module_readiness"],
                        }
                    )
                    st.dataframe(
                        disc["inventory"],
                        width="stretch",
                        hide_index=True,
                        alt="Marg ZIP table inventory and mapped column coverage",
                    )

        calc_hist = load_calculation_audit(con, snapshot_key=str(selected.snapshot_key), limit=50)
        if not calc_hist.empty:
            with st.expander("Calculation audit trail"):
                st.dataframe(
                    calc_hist,
                    width="stretch",
                    hide_index=True,
                    alt="Deterministic calculation audit trail",
                )

    st.divider()
    st.subheader("Import history & error log")
    imp_df = load_import_audit(con)
    if imp_df.empty:
        st.info("No import attempts logged yet.")
    else:
        st.dataframe(imp_df, width="stretch", alt="Import history and error log")

    if has_permission(current_user.get("role"), "view_audit_history"):
        with st.expander("Application audit log"):
            alog = load_audit_log(con)
            if alog.empty:
                st.info("No audit events recorded yet.")
            else:
                st.dataframe(alog, width="stretch", alt="Application audit log")

    st.divider()
    st.subheader("Marg Outstanding / Ledger Reconciliation")
    st.caption(
        "Import an official Marg ERP9 Outstanding/Ledger CSV or ZIP to unlock verified receivables ageing under Customer Intelligence."
    )
    if has_permission(current_user.get("role"), "upload_snapshot"):
        l_col1, l_col2 = st.columns([2, 1])
        ledger_file = l_col1.file_uploader(
            "Upload Marg Outstanding/Ledger CSV or ZIP",
            type=["csv", "zip"],
            key="ledger_csv_uploader",
        )
        as_of_dt = l_col2.date_input(
            "Ageing as-of date", value=date.today(), key="ledger_as_of_date"
        )
        if ledger_file is not None and st.button("Validate & reconcile ledger", key="import_ledger_btn"):
            try:
                snap_cust = load_customers(con, selected.snapshot_key)
                rec_res = parse_and_reconcile_ledger(
                    ledger_file.getvalue(),
                    ledger_file.name,
                    as_of_date=as_of_dt.isoformat(),
                    snapshot_key=selected.snapshot_key,
                    cust_df=snap_cust,
                )
                lid = save_ledger_reconciliation(
                    con, rec_res, actor=actor, acting_user_id=user_id
                )
                st.success(
                    f"Reconciled ledger #{lid}: {rec_res['customer_count']} customers, "
                    f"{rec_res['reconciled_pct']}% matched to snapshot ({rec_res['ageing_mode']})."
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Ledger reconciliation failed: {exc}")

    ledgers = load_ledger_imports(con)
    if ledgers.empty:
        st.info("No ledger/outstanding reconciliation imports recorded yet.")
    else:
        st.dataframe(ledgers, width="stretch", alt="Ledger reconciliation history")
        if can_delete_snapshot:
            del_lid = st.selectbox(
                "Delete ledger import",
                ledgers["ledger_id"].tolist(),
                key="del_ledger_id_sel",
            )
            if st.button("Delete selected ledger batch", key="del_ledger_btn"):
                delete_ledger_import(con, int(del_lid), actor=actor, acting_user_id=user_id)
                st.success(f"Deleted ledger batch #{del_lid}.")
                st.rerun()

    st.divider()
    st.subheader("Automated Marg Watch-Folder Ingestion (Zero-Touch ERP Sync)")
    wcfg = load_watch_folder_settings(con, default_root=archive_dir.parent)
    if has_permission(current_user.get("role"), "upload_snapshot"):
        with st.form("marg_watch_folder_form"):
            wc1, wc2 = st.columns([1, 3])
            wf_en = wc1.checkbox("Enable Watch-Folder Auto-Import", value=bool(wcfg["enabled"]))
            wf_dir = wc2.text_input("Watch Directory Path (drop Marg .zip exports here)", value=wcfg["watch_dir"])
            wc3, wc4 = st.columns(2)
            wf_fin = wc3.checkbox("Auto-sync Financial Reconciliation on import", value=bool(wcfg["run_financial"]))
            wf_inv = wc4.checkbox("Auto-sync Inventory & Batch Expiry on import", value=bool(wcfg["run_inventory"]))
            if st.form_submit_button("Save Watch-Folder Settings"):
                save_watch_folder_settings(
                    con,
                    enabled=wf_en,
                    watch_dir=wf_dir,
                    run_financial=wf_fin,
                    run_inventory=wf_inv,
                )
                st.success("Watch-folder settings saved.")
                st.rerun()
        if wcfg["last_scan_at"] or wcfg["last_status"]:
            st.caption(f"Last watch-folder scan: {wcfg['last_scan_at']} — {wcfg['last_status']}")
        if st.button("Scan Watch Folder Now", key="scan_watch_folder_now_btn"):
            scan_res = run_marg_watch_folder_scan(
                con,
                archive_dir=archive_dir,
                cfg=cfg,
                force=True,
                actor=actor,
                acting_user_id=user_id,
            )
            st.success(f"Watch-folder scan complete: {scan_res.get('summary') or scan_res.get('reason')}")
            if scan_res.get("imported", 0) > 0:
                st.rerun()
    else:
        st.caption(f"Watch folder `{wcfg['watch_dir']}` — {'Enabled' if wcfg['enabled'] else 'Disabled'}")

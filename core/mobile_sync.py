"""Mobile Field Companion Backend: Token Auth, Scoped Bootstrap & Idempotent Offline Sync."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from core.action_engine import (
    TASK_CLOSURE_OUTCOMES,
    create_manual_task,
    load_actions,
    update_action,
)
from core.auth import (
    authenticate_user,
    get_user_by_id,
    impersonate_user,
    list_users,
    require_permission,
    stop_impersonation,
)
from core.data_quality import load_unit_conversions
from core.database import (
    PARTY_ASSIGNMENT_STATUSES,
    ensure_commercial_catalog,
    get_app_paths,
    insert_field_visit,
    load_customer_assignments,
    load_customers,
    load_field_visits,
    load_invoices,
    load_snapshot_zip_bytes,
    load_snapshots,
    load_visit_followups,
    load_visit_tickets,
    log_audit_event,
    update_customer_assignment_status,
    update_field_visit,
    update_visit_followup,
    update_visit_ticket_outcome,
)
from core.field_ops_engine import (
    load_field_receipts,
    load_return_claims,
    load_reward_deliveries,
    record_field_receipt,
    record_return_claim,
    record_reward_delivery,
    save_store_geocoords,
)
from core.messaging_engine import (
    load_message_templates,
    record_message_dispatch,
)
from core.order_engine import (
    evaluate_party_credit_guard,
    load_commercial_catalog,
    load_mobile_orders,
    save_mobile_order,
)
from core.financial_reconciliation import (
    COMMITMENT_STATUSES,
    create_collection_commitment,
    load_collection_commitments,
    load_financial_allocations,
    load_financial_customer_metrics,
    load_financial_open_items,
    load_financial_reconciliation_runs,
    update_collection_commitment,
)
from core.inventory_intelligence import (
    analyze_marg_inventory_zip,
    compute_batch_clearance_discounts,
    load_inventory_batches,
    load_inventory_products,
    save_inventory_for_snapshot,
)
from core.rep_intelligence import compute_rep_scorecard, filter_dataframe_for_rep_role
from core.target_engine import (
    compute_associate_milestone_summary,
    compute_business_targets_and_collection_kpis,
    compute_customer_reward_status,
    load_sales_targets,
)

_TOKEN_TTL_DAYS = 14


def _resolve_data_dir(con: sqlite3.Connection) -> Path:
    """Resolve active SQLite database parent data directory safely (respects isolated test DBs)."""
    try:
        rows = con.execute("PRAGMA database_list").fetchall()
        for _, name, file_path in rows:
            if name == "main" and file_path:
                p = Path(str(file_path)).resolve()
                if p.parent.exists():
                    return p.parent
    except Exception:
        pass
    return get_app_paths()["data_dir"]


def _get_or_init_token_secret(con: sqlite3.Connection) -> str:
    row = con.execute(
        "SELECT setting_value FROM app_settings WHERE setting_key='mobile_token_hmac_secret'"
    ).fetchone()
    if row and str(row[0]).strip():
        return str(row[0]).strip()
    secret = secrets.token_hex(32)
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT OR REPLACE INTO app_settings(setting_key, setting_value, updated_at)
           VALUES ('mobile_token_hmac_secret', ?, ?)""",
        (secret, now),
    )
    con.commit()
    return secret


def _hash_token(token: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def _create_mobile_token_row(
    con: sqlite3.Connection,
    *,
    user: dict[str, Any],
    device_label: str = "Mobile Browser",
    ttl_days: int = _TOKEN_TTL_DAYS,
    impersonated_by_user_id: int | None = None,
    audit_action: str = "mobile_login",
    audit_actor: str | None = None,
) -> dict[str, Any]:
    secret = _get_or_init_token_secret(con)
    token_id = secrets.token_hex(12)
    raw_secret = secrets.token_urlsafe(24)
    full_token = f"{token_id}.{raw_secret}"
    token_hash = _hash_token(full_token, secret)
    now_dt = datetime.now()
    exp_dt = now_dt + timedelta(days=max(1, int(ttl_days)))
    now_s = now_dt.isoformat(timespec="seconds")
    exp_s = exp_dt.isoformat(timespec="seconds")

    con.execute(
        """INSERT INTO mobile_sessions
           (token_id, user_id, username, device_label, token_hash, expires_at, revoked,
            created_at, last_seen_at, impersonated_by_user_id)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
        (
            token_id,
            int(user["user_id"]),
            user["username"],
            device_label.strip()[:80],
            token_hash,
            exp_s,
            now_s,
            now_s,
            int(impersonated_by_user_id) if impersonated_by_user_id is not None else None,
        ),
    )
    log_audit_event(
        con,
        actor=audit_actor or user["username"],
        action=audit_action,
        entity_type="mobile_session",
        entity_id=token_id,
        details={"device": device_label.strip()[:80], "target_user": user["username"]},
    )
    con.commit()
    return {
        "token": full_token,
        "token_id": token_id,
        "expires_at": exp_s,
        "user": user,
    }


def issue_mobile_session_token(
    con: sqlite3.Connection,
    *,
    username: str,
    password: str,
    device_label: str = "Mobile Browser",
    ttl_days: int = _TOKEN_TTL_DAYS,
) -> dict[str, Any] | None:
    """Authenticate an active user and issue a revocable signed session token."""
    from core.auth import ROLE_PERMISSIONS

    user = authenticate_user(con, username, password)
    if user is None:
        return None
    if "Mobile Field App" not in ROLE_PERMISSIONS.get(str(user.get("role", "")), ()):
        raise PermissionError("Your account role does not have Mobile Field App access.")
    return _create_mobile_token_row(
        con,
        user=user,
        device_label=device_label,
        ttl_days=ttl_days,
    )


def validate_mobile_token(con: sqlite3.Connection, bearer_token: str | None) -> dict[str, Any] | None:
    """Verify signed token against mobile_sessions AND live SQLite user/impersonator active state."""
    if not bearer_token or "." not in bearer_token:
        return None
    token_id = bearer_token.split(".", 1)[0].strip()
    if not token_id:
        return None
    row = con.execute(
        "SELECT user_id, token_hash, expires_at, revoked, impersonated_by_user_id FROM mobile_sessions WHERE token_id=?",
        (token_id,),
    ).fetchone()
    if not row or int(row[3]) != 0:
        return None
    secret = _get_or_init_token_secret(con)
    expected_hash = str(row[1])
    actual_hash = _hash_token(bearer_token.strip(), secret)
    if not hmac.compare_digest(actual_hash, expected_hash):
        return None
    try:
        if datetime.fromisoformat(str(row[2])) < datetime.now():
            return None
    except Exception:
        return None

    user = get_user_by_id(con, int(row[0]))
    if user is None:
        return None

    imp_uid = row[4]
    if imp_uid is not None:
        impersonator = get_user_by_id(con, int(imp_uid))
        if impersonator is None or impersonator["role"] != "Administrator":
            return None
        user = {
            **user,
            "impersonated_by_user_id": impersonator["user_id"],
            "impersonated_by_username": impersonator["username"],
            "impersonated_by_display_name": impersonator["display_name"],
        }

    con.execute(
        "UPDATE mobile_sessions SET last_seen_at=? WHERE token_id=?",
        (datetime.now().isoformat(timespec="seconds"), token_id),
    )
    con.commit()
    return user


def issue_mobile_impersonation_token(
    con: sqlite3.Connection,
    *,
    bearer_token: str | None,
    target_username: str,
    device_label: str = "Mobile Impersonation",
) -> dict[str, Any]:
    """Switch an authenticated Administrator mobile session into an impersonated target user token."""
    current = validate_mobile_token(con, bearer_token)
    if current is None:
        raise PermissionError("Unauthorized or expired mobile session.")
    admin_uid = current.get("impersonated_by_user_id") or current["user_id"]
    imp_user = impersonate_user(
        con, acting_user_id=int(admin_uid), target_username=target_username
    )
    # Revoke old token cleanly
    if bearer_token and "." in bearer_token:
        old_tid = bearer_token.split(".", 1)[0].strip()
        con.execute("UPDATE mobile_sessions SET revoked=1 WHERE token_id=?", (old_tid,))
    return _create_mobile_token_row(
        con,
        user=imp_user,
        device_label=device_label,
        ttl_days=2,
        impersonated_by_user_id=int(admin_uid),
        audit_action="mobile_impersonation_login",
        audit_actor=imp_user["impersonated_by_username"],
    )


def stop_mobile_impersonation_token(
    con: sqlite3.Connection,
    *,
    bearer_token: str | None,
    device_label: str = "Mobile Admin Restored",
) -> dict[str, Any]:
    """Exit mobile impersonation and restore a standard Administrator bearer token."""
    current = validate_mobile_token(con, bearer_token)
    if current is None:
        raise PermissionError("Unauthorized or expired mobile session.")
    admin_user = stop_impersonation(con, session_user=current)
    if bearer_token and "." in bearer_token:
        old_tid = bearer_token.split(".", 1)[0].strip()
        con.execute("UPDATE mobile_sessions SET revoked=1 WHERE token_id=?", (old_tid,))
    return _create_mobile_token_row(
        con,
        user=admin_user,
        device_label=device_label,
        ttl_days=_TOKEN_TTL_DAYS,
        impersonated_by_user_id=None,
        audit_action="mobile_impersonation_stopped",
        audit_actor=admin_user["username"],
    )


def revoke_mobile_token(con: sqlite3.Connection, bearer_token: str | None, *, actor: str = "mobile") -> bool:
    """Revoke a mobile session token."""
    if not bearer_token or "." not in bearer_token:
        return False
    token_id = bearer_token.split(".", 1)[0].strip()
    cur = con.execute("UPDATE mobile_sessions SET revoked=1 WHERE token_id=?", (token_id,))
    if cur.rowcount:
        log_audit_event(
            con,
            actor=actor,
            action="mobile_logout",
            entity_type="mobile_session",
            entity_id=token_id,
        )
        con.commit()
        return True
    return False


def get_rep_identity_names(user: dict) -> set[str]:
    """Return normalized matching rep names for a user (username and display_name)."""
    return {
        str(user.get("username", "")).strip().lower(),
        str(user.get("display_name", "")).strip().lower(),
    } - {""}


def get_rep_assigned_customer_codes(con: sqlite3.Connection, user: dict) -> set[str]:
    """Return customer codes assigned to the rep (None semantics handled by caller when non-rep)."""
    assign_df = load_customer_assignments(con)
    if assign_df.empty:
        return set()
    rep_names = get_rep_identity_names(user)
    mask = assign_df["assigned_rep"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
    return set(assign_df.loc[mask, "customer_code"].astype(str).str.strip().str.upper().tolist())


def _canonical_rep_label(con: sqlite3.Connection, user: dict) -> str:
    """Resolve canonical representative label matching customer_assignments when present."""
    assign_df = load_customer_assignments(con)
    rep_names = get_rep_identity_names(user)
    if not assign_df.empty:
        matches = assign_df[
            assign_df["assigned_rep"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
        ]["assigned_rep"].dropna().tolist()
        if matches:
            return str(matches[0]).strip()
    return str(user.get("display_name") or user.get("username") or "").strip()


def _load_product_photo_versions(con: sqlite3.Connection) -> dict[str, str]:
    """Return {PRODUCT_CODE: updated_at} for all uploaded product photos."""
    try:
        rows = con.execute(
            "SELECT UPPER(TRIM(product_code)), updated_at FROM product_photos"
        ).fetchall()
        return {str(r[0]): str(r[1] or "") for r in rows if str(r[0] or "").strip()}
    except sqlite3.Error:
        return {}


def _build_mr_pack(
    con: sqlite3.Connection,
    *,
    key: str,
    sel: Any,
    user: dict,
    archive_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Build company+supplier-scoped MR pack for mobile bootstrap."""
    try:
        from core.auth import get_mr_assignments
        from core.database import ensure_invoice_detail
        from core.inventory_intelligence import compute_item_profitability
        from core.mr_intelligence import (
            compute_mr_monthly_status,
            forecast_mr_customer_worth,
            load_mr_scoped_purchase_sale,
            load_mr_stock_traceability,
            predict_mr_monthly_product_demand,
        )

        if archive_dir is not None:
            try:
                ensure_invoice_detail(con, archive_dir, sel)
            except Exception:
                pass

        assigned_traits = get_mr_assignments(con, int(user["user_id"]))
        assigned_companies = sorted({t["company_name"] for t in assigned_traits})
        scoped_df = load_mr_scoped_purchase_sale(
            con, key, assigned_traits, archive_dir=archive_dir
        )
        trace_df = load_mr_stock_traceability(
            con, key, assigned_traits, archive_dir=archive_dir
        )
        cust_fc_df = forecast_mr_customer_worth(
            con, key, assigned_traits, archive_dir=archive_dir
        )
        demand_df = predict_mr_monthly_product_demand(
            con, key, assigned_traits, archive_dir=archive_dir
        )
        monthly_df = compute_mr_monthly_status(
            con, key, assigned_traits, archive_dir=archive_dir
        )
        if not scoped_df.empty:
            grouped_prof = (
                scoped_df.groupby(["company", "product_code", "product_name", "unit"], as_index=False)[
                    ["net_purchase_qty", "net_sale_qty", "est_purchase_value", "cogs_value", "actual_sale_value"]
                ]
                .sum()
            )
            prof_df = compute_item_profitability(grouped_prof)
        else:
            prof_df = pd.DataFrame()

        tot_purch = float(prof_df["est_purchase_value"].sum()) if not prof_df.empty and "est_purchase_value" in prof_df.columns else 0.0
        tot_sale = float(prof_df["actual_sale_value"].sum()) if not prof_df.empty and "actual_sale_value" in prof_df.columns else 0.0
        tot_cogs = float(prof_df["cogs_value"].sum()) if not prof_df.empty and "cogs_value" in prof_df.columns else 0.0
        tot_gp = float(prof_df["profit_value"].sum()) if not prof_df.empty and "profit_value" in prof_df.columns else 0.0
        profit_pct = round((tot_gp / tot_cogs * 100.0), 1) if tot_cogs > 0 else 0.0
        urgent_cnt = int(
            demand_df["stockist_action"].astype(str).str.contains("Urgent", na=False).sum()
        ) if not demand_df.empty and "stockist_action" in demand_df.columns else 0

        trace_records = []
        sales_ledger = []
        if not trace_df.empty:
            t_sorted = trace_df.sort_values("movement_date", ascending=False)
            for _, r in t_sorted.head(300).iterrows():
                trace_records.append(
                    {
                        "tx_date": str(r.get("movement_date") or ""),
                        "movement_type": str(r.get("movement_type") or ""),
                        "company": str(r.get("company") or ""),
                        "product_code": str(r.get("product_code") or ""),
                        "product_name": str(r.get("product_name") or ""),
                        "batch_number": str(r.get("batch_number") or ""),
                        "qty_in": round(float(r.get("quantity_in") or 0.0), 2),
                        "qty_out": round(float(r.get("quantity_out") or 0.0), 2),
                        "value": round(float(r.get("value") or 0.0), 2),
                        "supplier_name": str(r.get("supplier_name") or ""),
                        "customer_name": str(r.get("customer_name") or ""),
                    }
                )
            sale_only = t_sorted[t_sorted["movement_type"].astype(str).str.strip() == "Sale"].copy()
            if not sale_only.empty:
                sale_agg = (
                    sale_only.groupby(
                        ["movement_date", "company", "product_code", "product_name", "customer_code", "customer_name"],
                        as_index=False,
                    )[["quantity_out", "value"]]
                    .sum()
                    .sort_values("movement_date", ascending=False)
                    .head(2500)
                )
                for _, r in sale_agg.iterrows():
                    tx_d = str(r.get("movement_date") or "")
                    sales_ledger.append(
                        {
                            "tx_date": tx_d,
                            "month": tx_d[:7],
                            "company": str(r.get("company") or ""),
                            "product_code": str(r.get("product_code") or ""),
                            "product_name": str(r.get("product_name") or ""),
                            "customer_code": str(r.get("customer_code") or ""),
                            "customer_name": str(r.get("customer_name") or ""),
                            "qty": round(float(r.get("quantity_out") or 0.0), 2),
                            "value": round(float(r.get("value") or 0.0), 2),
                        }
                    )

        cust_fc_records = []
        if not cust_fc_df.empty:
            for _, r in cust_fc_df.head(100).iterrows():
                cust_fc_records.append(
                    {
                        "customer_code": str(r.get("customer_code") or ""),
                        "customer_name": str(r.get("customer_name") or ""),
                        "city": str(r.get("city") or ""),
                        "area": str(r.get("area") or ""),
                        "days_since_last_order": int(r.get("days_since_last_order") or 0),
                        "active_months": int(r.get("active_months") or 0),
                        "total_actual_sales": round(float(r.get("total_actual_sales") or 0.0), 2),
                        "avg_monthly_worth": round(float(r.get("avg_monthly_worth") or 0.0), 2),
                        "projected_yearly_worth": round(float(r.get("projected_yearly_worth") or 0.0), 2),
                        "recent_3m_avg": round(float(r.get("recent_3m_avg") or 0.0), 2),
                        "trend_pct": round(float(r.get("trend_pct") or 0.0), 1),
                        "customer_persona": str(r.get("customer_persona") or ""),
                        "investment_priority": str(r.get("investment_priority") or ""),
                        "suggested_scheme": str(r.get("suggested_scheme") or ""),
                        "eligible_scheme_skus": str(r.get("eligible_scheme_skus") or ""),
                    }
                )

        demand_records = []
        if not demand_df.empty:
            for _, r in demand_df.head(100).iterrows():
                cov = r.get("stock_coverage_months")
                demand_records.append(
                    {
                        "company": str(r.get("company") or ""),
                        "product_code": str(r.get("product_code") or ""),
                        "product_name": str(r.get("product_name") or ""),
                        "unit": str(r.get("unit") or ""),
                        "avg_monthly_purchase_qty": float(r.get("avg_monthly_purchase_qty") or 0.0),
                        "avg_monthly_sale_qty": float(r.get("avg_monthly_sale_qty") or 0.0),
                        "predicted_next_month_demand": float(r.get("predicted_next_month_demand") or 0.0),
                        "current_closing_stock": float(r.get("current_closing_stock") or 0.0),
                        "stock_coverage_months": None if pd.isna(cov) else float(cov),
                        "recommended_stockist_order_qty": float(r.get("recommended_stockist_order_qty") or 0.0),
                        "stockist_action": str(r.get("stockist_action") or ""),
                    }
                )

        prof_records = []
        if not prof_df.empty:
            p_sorted = prof_df.sort_values("actual_sale_value", ascending=False).head(100)
            for _, r in p_sorted.iterrows():
                prof_records.append(
                    {
                        "company": str(r.get("company") or ""),
                        "product_code": str(r.get("product_code") or ""),
                        "product_name": str(r.get("product_name") or ""),
                        "unit": str(r.get("unit") or ""),
                        "net_purchase_qty": round(float(r.get("net_purchase_qty") or 0.0), 2),
                        "net_sale_qty": round(float(r.get("net_sale_qty") or 0.0), 2),
                        "purchase_value": round(float(r.get("est_purchase_value") or 0.0), 2),
                        "cogs_value": round(float(r.get("cogs_value") or 0.0), 2),
                        "actual_sale_value": round(float(r.get("actual_sale_value") or 0.0), 2),
                        "gross_profit": round(float(r.get("profit_value") or 0.0), 2),
                        "profit_pct": None if pd.isna(r.get("profit_pct")) else round(float(r.get("profit_pct")), 1),
                    }
                )

        monthly_records = []
        if not monthly_df.empty:
            for _, r in monthly_df.iterrows():
                monthly_records.append(
                    {
                        "month": str(r.get("month") or ""),
                        "purchase_qty": float(r.get("purchase_qty") or 0.0),
                        "purchase_value": float(r.get("purchase_value") or 0.0),
                        "sale_qty": float(r.get("sale_qty") or 0.0),
                        "actual_sale_value": float(r.get("actual_sale_value") or 0.0),
                        "cogs_value": float(r.get("cogs_value") or 0.0),
                        "gross_profit": float(r.get("gross_profit") or 0.0),
                        "profit_pct": float(r.get("profit_pct") or 0.0),
                        "active_skus": int(r.get("active_skus") or 0),
                        "active_customers": int(r.get("active_customers") or 0),
                    }
                )

        return {
            "assigned_companies": assigned_companies,
            "assigned_traits": [
                f"{t['company_name']} ({t['supplier_name'] or 'All Suppliers'})"
                for t in assigned_traits
            ],
            "summary": {
                "total_purchase_value": round(tot_purch, 2),
                "total_actual_sale": round(tot_sale, 2),
                "total_cogs": round(tot_cogs, 2),
                "total_gross_profit": round(tot_gp, 2),
                "profit_pct": profit_pct,
                "sku_count": int(len(prof_df)),
                "customer_count": int(len(cust_fc_df)),
                "movement_count": int(len(trace_df)),
                "urgent_restock_count": urgent_cnt,
            },
            "traceability": trace_records,
            "sales_ledger": sales_ledger,
            "monthly_status": monthly_records,
            "customer_forecasts": cust_fc_records,
            "demand_forecasts": demand_records,
            "item_profitability": prof_records,
        }
    except Exception:
        return None


def build_mobile_bootstrap_payload(
    con: sqlite3.Connection,
    *,
    user: dict,
    snapshot_key: str | None = None,
    cfg: dict | None = None,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    """
    Build scoped offline Field Pack JSON payload for the signed-in mobile user.
    Enforces Sales Representative scoping & Reconciled-only financial disclosures.
    Automatically materializes Phase 2 inventory batches from the snapshot ZIP if missing.
    """
    snaps = load_snapshots(con)
    if snaps.empty:
        return {
            "synced_at": datetime.now().isoformat(timespec="seconds"),
            "snapshot": None,
            "user": user,
            "impersonatable_users": [],
            "customers": [],
            "open_followups": [],
            "assigned_actions": [],
            "recent_visits": [],
            "open_commitments": [],
            "rep_scorecard": [],
            "priority_expiry_batches": [],
            "party_ledgers": [],
            "party_status_options": list(PARTY_ASSIGNMENT_STATUSES),
            "commitment_status_options": list(COMMITMENT_STATUSES),
            "followup_status_options": ["Pending", "In Progress", "Completed", "Cancelled"],
        }

    if snapshot_key and snapshot_key in set(snaps["snapshot_key"]):
        sel = snaps[snaps["snapshot_key"] == snapshot_key].iloc[0]
    else:
        sel = snaps.iloc[0]
    key = str(sel["snapshot_key"])

    if str(user.get("role", "")) == "MR":
        mr_pack = _build_mr_pack(con, key=key, sel=sel, user=user, archive_dir=archive_dir)
        return {
            "synced_at": datetime.now().isoformat(timespec="seconds"),
            "snapshot": {
                "snapshot_key": key,
                "source_file": str(sel["source_file"]),
                "cutoff_date": str(sel["cutoff_date"]),
            },
            "user": user,
            "admin_forecast": None,
            "data_intelligence": None,
            "mr_pack": mr_pack,
            "product_photos": _load_product_photo_versions(con),
            "associate_summary": None,
            "impersonatable_users": [],
            "customers": [],
            "open_followups": [],
            "assigned_actions": [],
            "scheduled_visits": [],
            "visit_tickets": [],
            "recent_visits": [],
            "open_commitments": [],
            "rep_scorecard": [],
            "fast_moving_items": [],
            "priority_expiry_batches": [],
            "party_ledgers": [],
            "message_templates": [],
            "catalog": [],
            "recent_orders": [],
            "recent_receipts": [],
            "recent_claims": [],
            "field_ops_config": (cfg or {}).get("field_ops", {}),
            "party_status_options": list(PARTY_ASSIGNMENT_STATUSES),
            "commitment_status_options": list(COMMITMENT_STATUSES),
            "followup_status_options": ["Pending", "In Progress", "Completed", "Cancelled"],
            "task_closure_outcomes": list(TASK_CLOSURE_OUTCOMES),
        }

    cust_df = load_customers(con, key)
    assign_df = load_customer_assignments(con)
    visits_df = load_field_visits(con)
    fups_df = load_visit_followups(con)
    invdf = load_invoices(con, key)
    targets_df = load_sales_targets(con)
    comm_df = load_collection_commitments(con)
    inv_bats = load_inventory_batches(con, key)

    fin_runs = load_financial_reconciliation_runs(con)
    latest_fin_id = int(fin_runs.iloc[0]["run_id"]) if not fin_runs.empty else None
    latest_fin_date = str(fin_runs.iloc[0]["reporting_date"]) if not fin_runs.empty else ""
    fin_m = (
        load_financial_customer_metrics(con, latest_fin_id)
        if latest_fin_id is not None
        else pd.DataFrame()
    )
    fin_open = (
        load_financial_open_items(con, latest_fin_id)
        if latest_fin_id is not None
        else pd.DataFrame()
    )
    fin_adj = (
        pd.read_sql_query(
            """SELECT account_code, voucher, vcn, tx_date, book_code, classification,
                      signed_amount, unallocated_amount
               FROM financial_adjustments
               WHERE run_id=? AND unallocated_amount != 0
               ORDER BY tx_date DESC""",
            con,
            params=(latest_fin_id,),
        )
        if latest_fin_id is not None
        else pd.DataFrame()
    )
    fin_map: dict[str, dict] = {}
    if not fin_m.empty:
        for _, r in fin_m.iterrows():
            fin_map[str(r["account_code"]).strip().upper()] = r.to_dict()

    assign_map: dict[str, dict[str, Any]] = {}
    if not assign_df.empty:
        for _, r in assign_df.iterrows():
            assign_map[str(r["customer_code"]).strip().upper()] = {
                "assigned_rep": str(r.get("assigned_rep", "") or "").strip(),
                "territory": str(r.get("territory", "") or "").strip(),
                "assignment_status": str(r.get("assignment_status") or "Pending").strip() or "Pending",
                "assignment_notes": str(r.get("assignment_notes") or "").strip(),
                "status_updated_at": str(r.get("status_updated_at") or "").strip(),
                "status_updated_by": str(r.get("status_updated_by") or "").strip(),
                "first_visit_date": str(r.get("first_visit_date") or "").strip(),
                "visit_gap_days": int(r.get("visit_gap_days") or 0),
                "next_visit_date": str(r.get("next_visit_date") or "").strip(),
                "whatsapp_number": str(r.get("whatsapp_number") or "").strip(),
                "store_lat": None if pd.isna(r.get("store_lat")) else float(r["store_lat"]),
                "store_lng": None if pd.isna(r.get("store_lng")) else float(r["store_lng"]),
                "geofence_radius_m": int(r.get("geofence_radius_m") or 150) if pd.notna(r.get("geofence_radius_m")) else 150,
            }

    is_rep_only = str(user.get("role", "")) == "Sales Representative"
    allowed_codes = get_rep_assigned_customer_codes(con, user) if is_rep_only else None
    rep_names = get_rep_identity_names(user)

    prefs_by_code: dict[str, list[str]] = {}
    for pcode, ppayload in con.execute(
        "SELECT code, payload FROM product_preferences WHERE snapshot_key=?", (key,)
    ).fetchall():
        try:
            items = json.loads(ppayload)
            top_names: list[str] = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                nm = str(it.get("product_name") or it.get("product") or it.get("name") or "").strip()
                if nm and nm not in top_names:
                    top_names.append(nm)
                if len(top_names) >= 5:
                    break
            if top_names:
                prefs_by_code[str(pcode).strip().upper()] = top_names
        except Exception:
            continue

    reward_deliv_df = load_reward_deliveries(con)
    deliv_by_code: dict[str, list[int]] = {}
    if not reward_deliv_df.empty:
        for _, rdr in reward_deliv_df.iterrows():
            rc_u = str(rdr["customer_code"] or "").strip().upper()
            if rc_u:
                deliv_by_code.setdefault(rc_u, []).append(int(rdr["tier_lacs"]))

    cust_records: list[dict[str, Any]] = []
    if not cust_df.empty:
        for _, r in cust_df.sort_values("days_since", ascending=False).iterrows():
            code = str(r["code"]).strip()
            code_u = code.upper()
            if allowed_codes is not None and code_u not in allowed_codes:
                continue
            ainfo = assign_map.get(code_u, {})
            ass_rep = ainfo.get("assigned_rep", "")
            terr = ainfo.get("territory", "")
            ass_status = ainfo.get("assignment_status", "Pending") if ass_rep else "Unassigned"
            ass_notes = ainfo.get("assignment_notes", "")
            st_upd_at = ainfo.get("status_updated_at", "")
            st_upd_by = ainfo.get("status_updated_by", "")
            finfo = fin_map.get(code_u)
            if finfo and str(finfo.get("reconciliation_status")) == "Reconciled":
                ov_tot = float(
                    float(finfo.get("bucket_1_30", 0) or 0)
                    + float(finfo.get("bucket_31_60", 0) or 0)
                    + float(finfo.get("bucket_61_90", 0) or 0)
                    + float(finfo.get("bucket_90_plus", 0) or 0)
                )
                rec_status = "Reconciled"
                b90 = float(finfo.get("bucket_90_plus", 0) or 0)
                rband = str(finfo.get("financial_risk_band") or "")
            else:
                ov_tot = None
                rec_status = str(finfo.get("reconciliation_status")) if finfo else "Unavailable"
                b90 = None
                rband = "Scoring Disabled"

            cust_records.append(
                {
                    "code": code,
                    "customer_name": str(r.get("customer_name", "")),
                    "city": str(r.get("city", "") or ""),
                    "area": str(r.get("area", "") or ""),
                    "assigned_rep": ass_rep or "Unassigned",
                    "territory": terr,
                    "assignment_status": ass_status,
                    "assignment_notes": ass_notes,
                    "status_updated_at": st_upd_at,
                    "status_updated_by": st_upd_by,
                    "first_visit_date": ainfo.get("first_visit_date", ""),
                    "visit_gap_days": int(ainfo.get("visit_gap_days", 0) or 0),
                    "next_visit_date": ainfo.get("next_visit_date", ""),
                    "whatsapp_number": ainfo.get("whatsapp_number", ""),
                    "store_lat": ainfo.get("store_lat"),
                    "store_lng": ainfo.get("store_lng"),
                    "geofence_radius_m": int(ainfo.get("geofence_radius_m", 150) or 150),
                    "credit_guard": evaluate_party_credit_guard(con, code, cfg=cfg),
                    "days_since": int(r.get("days_since", 0) or 0),
                    "last_purchase": str(r.get("last_purchase", "") or ""),
                    "segment": str(r.get("segment", "") or ""),
                    "total_sales": round(float(r.get("total_sales", 0) or 0), 2),
                    "reward": {
                        **compute_customer_reward_status(float(r.get("total_sales", 0) or 0)),
                        "delivered_tiers": sorted(set(deliv_by_code.get(code_u, []))),
                        "delivered_count": len(set(deliv_by_code.get(code_u, []))),
                    },
                    "reconciliation_status": rec_status,
                    "verified_overdue": round(ov_tot, 2) if ov_tot is not None else None,
                    "bucket_90_plus": round(b90, 2) if b90 is not None else None,
                    "financial_risk_band": rband,
                    "top_skus": prefs_by_code.get(code_u, []),
                }
            )

    # Filter followups, visits, and commitments for rep scope
    open_fups: list[dict[str, Any]] = []
    if not fups_df.empty:
        pend = fups_df[fups_df["status"] == "Pending"].copy()
        if is_rep_only:
            pend = pend[
                pend["customer_code"].astype(str).str.upper().isin(allowed_codes or set())
                | pend["assigned_to"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
            ]
        for _, r in pend.head(100).iterrows():
            open_fups.append(
                {
                    "followup_id": int(r["followup_id"]),
                    "visit_id": int(r["visit_id"]),
                    "customer_code": str(r["customer_code"]),
                    "customer_name": str(r["customer_name"]),
                    "followup_date": str(r["followup_date"]),
                    "priority": str(r["priority"]),
                    "assigned_to": str(r["assigned_to"]),
                    "status": str(r["status"]),
                    "notes": str(r.get("notes") or ""),
                }
            )

    recent_visits: list[dict[str, Any]] = []
    scheduled_visits: list[dict[str, Any]] = []
    if not visits_df.empty:
        vsub = visits_df.copy()
        if is_rep_only:
            vsub = vsub[
                vsub["customer_code"].astype(str).str.upper().isin(allowed_codes or set())
                | vsub["representative"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
            ]
        sched_df = vsub[vsub["status"].isin(["Planned", "Scheduled", "Attempted"])].sort_values(
            ["visit_date", "visit_id"], ascending=[True, True]
        )
        for _, r in sched_df.head(150).iterrows():
            scheduled_visits.append(
                {
                    "visit_id": int(r["visit_id"]),
                    "visit_date": str(r["visit_date"]),
                    "representative": str(r["representative"]),
                    "customer_code": str(r["customer_code"]),
                    "customer_name": str(r["customer_name"]),
                    "territory": str(r.get("territory") or ""),
                    "priority": str(r.get("priority") or "Medium"),
                    "purpose": str(r["purpose"]),
                    "status": str(r["status"]),
                    "outcome": str(r["outcome"]),
                    "order_value": float(r["order_value"] or 0),
                    "next_followup": str(r.get("next_followup") or ""),
                    "notes": str(r.get("notes") or ""),
                    "schedule_source": str(r.get("schedule_source") or "Manual"),
                    "gps_status": str(r.get("gps_status") or "Unverified"),
                    "distance_from_store_m": None if pd.isna(r.get("distance_from_store_m")) else float(r["distance_from_store_m"]),
                }
            )
        for _, r in vsub.head(50).iterrows():
            recent_visits.append(
                {
                    "visit_id": int(r["visit_id"]),
                    "visit_date": str(r["visit_date"]),
                    "representative": str(r["representative"]),
                    "customer_code": str(r["customer_code"]),
                    "customer_name": str(r["customer_name"]),
                    "purpose": str(r["purpose"]),
                    "status": str(r["status"]),
                    "outcome": str(r["outcome"]),
                    "order_value": float(r["order_value"] or 0),
                    "next_followup": str(r.get("next_followup") or ""),
                    "notes": str(r.get("notes") or ""),
                    "schedule_source": str(r.get("schedule_source") or "Manual"),
                    "gps_status": str(r.get("gps_status") or "Unverified"),
                    "distance_from_store_m": None if pd.isna(r.get("distance_from_store_m")) else float(r["distance_from_store_m"]),
                }
            )

    open_comms: list[dict[str, Any]] = []
    if not comm_df.empty:
        csub = comm_df[comm_df["status"] == "Open"].copy()
        if is_rep_only:
            csub = csub[
                csub["account_code"].astype(str).str.upper().isin(allowed_codes or set())
                | csub["assigned_rep"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
            ]
        for _, r in csub.head(50).iterrows():
            open_comms.append(
                {
                    "commitment_id": int(r["commitment_id"]),
                    "account_code": str(r["account_code"]),
                    "account_name": str(r["account_name"]),
                    "promised_date": str(r["promised_date"]),
                    "promised_amount": float(r["promised_amount"] or 0),
                    "status": str(r["status"]),
                    "assigned_rep": str(r.get("assigned_rep") or ""),
                    "notes": str(r.get("notes") or ""),
                }
            )

    assigned_actions: list[dict[str, Any]] = []
    act_df = load_actions(con)
    if not act_df.empty:
        asub = act_df[act_df["status"].isin(["Pending", "Open", "Assigned", "In Progress"])].copy()
        if is_rep_only:
            asub = asub[
                asub["customer_code"].astype(str).str.upper().isin(allowed_codes or set())
                | asub["assigned_to"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
            ]
        else:
            asub = asub[
                asub["assigned_to"].fillna("").astype(str).str.strip() != ""
            ]
        for _, ar in asub.head(100).iterrows():
            assigned_actions.append(
                {
                    "action_id": int(ar["action_id"]),
                    "customer_code": str(ar["customer_code"]),
                    "customer_name": str(ar["customer_name"]),
                    "action_category": str(ar["action_category"]),
                    "suggested_action": str(ar["suggested_action"]),
                    "priority": str(ar["priority"]),
                    "status": str(ar["status"]),
                    "assigned_to": str(ar.get("assigned_to") or ""),
                    "due_date": str(ar.get("due_date") or ""),
                    "notes": str(ar.get("notes") or ""),
                }
            )

    rep_df = compute_rep_scorecard(
        cust_df=cust_df,
        invdf=invdf,
        visits_df=visits_df,
        followups_df=fups_df,
        assignments_df=assign_df,
        targets_df=targets_df,
        fin_metrics_df=fin_m,
        cutoff_date=str(sel["cutoff_date"]),
        cfg=cfg,
    )
    scoped_rep = filter_dataframe_for_rep_role(rep_df, current_user=user, rep_col="salesman_code")
    rep_records = json.loads(scoped_rep.to_json(orient="records")) if not scoped_rep.empty else []

    # Materialize inventory batches on demand for this snapshot when not yet persisted
    if inv_bats.empty:
        eff_arch = archive_dir or get_app_paths()["archive_dir"]
        raw_zip = load_snapshot_zip_bytes(eff_arch, str(sel["source_file"]), str(sel["sha256"]))
        if raw_zip is not None:
            try:
                convs = load_unit_conversions(con, active_only=True)
                inv_res = analyze_marg_inventory_zip(
                    raw_zip,
                    reference_date=str(sel["cutoff_date"]),
                    cfg=cfg,
                    conversions_df=convs,
                )
                if inv_res.get("available"):
                    save_inventory_for_snapshot(
                        con,
                        snapshot_key=key,
                        inv_result=inv_res,
                        run_by=str(user.get("username") or "mobile"),
                    )
                    inv_bats = load_inventory_batches(con, key)
            except Exception:
                pass
    if inv_bats.empty:
        row_prev = con.execute(
            """SELECT s.snapshot_key FROM inventory_batches b
               JOIN snapshots s ON s.snapshot_key = b.snapshot_key
               ORDER BY s.id DESC LIMIT 1"""
        ).fetchone()
        if row_prev:
            inv_bats = load_inventory_batches(con, str(row_prev[0]))

    fast_moving_items: list[dict[str, Any]] = []
    inv_prods = load_inventory_products(con, key)
    if inv_prods.empty:
        row_prev_p = con.execute(
            """SELECT s.snapshot_key FROM inventory_products p
               JOIN snapshots s ON s.snapshot_key = p.snapshot_key
               ORDER BY s.id DESC LIMIT 1"""
        ).fetchone()
        if row_prev_p:
            inv_prods = load_inventory_products(con, str(row_prev_p[0]))
    if not inv_prods.empty and "movement_class" in inv_prods.columns:
        fm_df = inv_prods[inv_prods["movement_class"] == "Fast moving"].copy()
        if fm_df.empty:
            fm_df = inv_prods[inv_prods["movement_class"].isin(["Fast moving", "Moving"])].copy()
        if not fm_df.empty:
            fm_df = fm_df.sort_values(
                ["sales_days_90d", "sales_qty_90d", "closing_qty"],
                ascending=[False, False, False],
                na_position="last",
            )
            for _, fr in fm_df.head(50).iterrows():
                fast_moving_items.append(
                    {
                        "product_code": str(fr["product_code"]),
                        "product_name": str(fr["product_name"]),
                        "category": str(fr.get("category") or ""),
                        "unit": str(fr.get("unit") or ""),
                        "sales_days_90d": int(fr.get("sales_days_90d") or 0),
                        "sales_qty_90d": round(float(fr.get("sales_qty_90d") or 0.0), 2),
                        "closing_qty": round(float(fr.get("closing_qty") or 0.0), 2),
                        "stock_coverage_days": None if pd.isna(fr.get("stock_coverage_days")) else round(float(fr["stock_coverage_days"]), 1),
                        "suggested_reorder_qty": round(float(fr.get("suggested_reorder_qty") or 0.0), 2),
                        "stock_alert_severity": str(fr.get("stock_alert_severity") or "Normal"),
                    }
                )

    near_exp: list[dict[str, Any]] = []
    if not inv_bats.empty:
        disc_bats = compute_batch_clearance_discounts(
            inv_bats, reference_date=str(sel["cutoff_date"]), cfg=cfg
        )
        pos_b = disc_bats[
            (disc_bats["quantity"] > 0)
            & (
                disc_bats["expiry_bucket"].isin(["0-30 days", "31-60 days", "61-90 days"])
                | (disc_bats["recommended_discount_pct"] > 0)
            )
        ].copy()
        if not pos_b.empty:
            pos_b = pos_b.sort_values(
                ["recommended_discount_pct", "days_to_expiry", "quantity"],
                ascending=[False, True, False],
                na_position="last",
            )
        for _, r in pos_b.head(250).iterrows():
            near_exp.append(
                {
                    "product_code": str(r["product_code"]),
                    "product_name": str(r["product_name"]),
                    "batch_number": str(r["batch_number"]),
                    "expiry_date": str(r.get("expiry_date") or ""),
                    "days_to_expiry": None if pd.isna(r.get("days_to_expiry")) else int(r["days_to_expiry"]),
                    "expiry_bucket": str(r["expiry_bucket"]),
                    "quantity": float(r["quantity"]),
                    "unit": str(r.get("unit") or ""),
                    "recommended_discount_pct": float(r.get("recommended_discount_pct") or 0.0),
                    "clearance_rule": str(r.get("clearance_rule") or ""),
                }
            )

    # Build party ledgers (reconciled ledger summary + open bills + unallocated credits/advances)
    bills_by_acc: dict[str, list[dict[str, Any]]] = {}
    bill_counts_by_acc: dict[str, int] = {}
    if not fin_open.empty:
        open_nz = fin_open[
            (fin_open["outstanding_balance"].fillna(0.0) != 0.0)
            & (fin_open["item_classification"] != "Quarantined")
        ]
        for _, br in open_nz.iterrows():
            ac = str(br["account_code"]).strip().upper()
            bill_counts_by_acc[ac] = bill_counts_by_acc.get(ac, 0) + 1
            lst = bills_by_acc.setdefault(ac, [])
            if len(lst) < 40:
                lst.append(
                    {
                        "vcn": str(br.get("vcn") or ""),
                        "voucher": str(br.get("voucher") or ""),
                        "invtype": str(br.get("invtype") or ""),
                        "invoice_date": str(br.get("invoice_date") or ""),
                        "due_date": str(br.get("due_date") or ""),
                        "original_amount": round(float(br.get("original_amount") or 0.0), 2),
                        "outstanding_balance": round(float(br.get("outstanding_balance") or 0.0), 2),
                        "overdue_days": int(br.get("overdue_days") or 0),
                        "ageing_bucket": str(br.get("ageing_bucket") or ""),
                    }
                )

    adj_by_acc: dict[str, list[dict[str, Any]]] = {}
    if not fin_adj.empty:
        for _, ar in fin_adj.iterrows():
            ac = str(ar["account_code"]).strip().upper()
            adj_by_acc.setdefault(ac, []).append(
                {
                    "voucher": str(ar.get("voucher") or ""),
                    "tx_date": str(ar.get("tx_date") or ""),
                    "book_code": str(ar.get("book_code") or ""),
                    "classification": str(ar.get("classification") or ""),
                    "signed_amount": round(float(ar.get("signed_amount") or 0.0), 2),
                    "unallocated_amount": round(float(ar.get("unallocated_amount") or 0.0), 2),
                }
            )

    ref_ts = pd.Timestamp(str(sel["cutoff_date"])).normalize()

    def _fmt_date_str(val: Any) -> str:
        s = str(val or "").strip()
        if not s:
            return ""
        try:
            dt = pd.Timestamp(s)
            if pd.isna(dt):
                return ""
            return dt.strftime("%Y-%m-%d")
        except Exception:
            return s[:10]

    def _days_since_str(date_str: str) -> int | None:
        if not date_str:
            return None
        try:
            dt = pd.Timestamp(date_str).normalize()
            if pd.isna(dt):
                return None
            return max(0, int((ref_ts - dt).days))
        except Exception:
            return None

    # Last order (date, amount, bill_no, days) from validated sales invoices (preferring >0 bills) + open item fallback
    last_order_by_acc: dict[str, dict[str, Any]] = {}
    if not invdf.empty:
        inv_work = invdf.copy()
        inv_work["_pos"] = (inv_work["final_amount"].fillna(0.0) > 0).astype(int)
        inv_sorted = inv_work.sort_values(
            ["_pos", "invoice_date", "invoice_key"], ascending=[False, False, False]
        )
        for _, ir in inv_sorted.iterrows():
            ac = str(ir.get("customer_code") or "").strip().upper()
            if not ac or ac in last_order_by_acc:
                continue
            idt = _fmt_date_str(ir.get("invoice_date"))
            ikey = str(ir.get("invoice_key") or "")
            bill_no = ikey.split("|")[-1] if "|" in ikey else ikey
            last_order_by_acc[ac] = {
                "date": idt,
                "amount": round(float(ir.get("final_amount") or 0.0), 2),
                "bill_no": bill_no,
                "days": _days_since_str(idt),
            }
    if not fin_open.empty:
        inv_open = fin_open[fin_open["invtype"].astype(str).str.upper() == "I"].sort_values(
            ["invoice_date", "vcn"], ascending=[False, False]
        )
        for _, br in inv_open.iterrows():
            ac = str(br.get("account_code") or "").strip().upper()
            if not ac or ac in last_order_by_acc:
                continue
            idt = _fmt_date_str(br.get("invoice_date"))
            if not idt:
                continue
            bill_no = str(br.get("vcn") or br.get("voucher") or "").strip()
            last_order_by_acc[ac] = {
                "date": idt,
                "amount": round(float(br.get("original_amount") or 0.0), 2),
                "bill_no": bill_no,
                "days": _days_since_str(idt),
            }

    # Last payment received (date, amount, bill_no, voucher_no, days) from receipt allocations & receipts
    last_payment_by_acc: dict[str, dict[str, Any]] = {}
    if latest_fin_id is not None:
        fin_allocs = load_financial_allocations(con, latest_fin_id)
        if not fin_allocs.empty:
            rec_allocs = fin_allocs[
                (fin_allocs["is_reversed"].fillna(0).astype(int) == 0)
                & (fin_allocs["allocation_type"] == "Receipt allocated to invoice")
            ]
            if not rec_allocs.empty:
                grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
                for _, al in rec_allocs.iterrows():
                    ac = str(al.get("account_code") or "").strip().upper()
                    tx_d = _fmt_date_str(al.get("tx_date"))
                    vch = str(al.get("voucher") or "").strip()
                    if not ac or not tx_d:
                        continue
                    gk = (ac, tx_d, vch)
                    rec = grouped.setdefault(gk, {"amount": 0.0, "bills": []})
                    rec["amount"] += float(al.get("allocated_amount") or 0.0)
                    vcn = str(al.get("vcn") or al.get("adj_voucher") or "").strip()
                    if vcn and vcn not in rec["bills"]:
                        rec["bills"].append(vcn)
                for (ac, tx_d, vch), info in grouped.items():
                    bills = info["bills"]
                    bill_label = (
                        f"{bills[0]} (+{len(bills) - 1})" if len(bills) > 1 else (bills[0] if bills else vch)
                    )
                    prev = last_payment_by_acc.get(ac)
                    if prev is None or (tx_d, vch) > (prev["date"], prev.get("voucher_no", "")):
                        last_payment_by_acc[ac] = {
                            "date": tx_d,
                            "amount": round(float(info["amount"]), 2),
                            "bill_no": bill_label,
                            "voucher_no": vch,
                            "days": _days_since_str(tx_d),
                        }
        if not fin_adj.empty:
            for _, ar in fin_adj.iterrows():
                if str(ar.get("book_code") or "").strip().upper() != "R":
                    continue
                amt_raw = float(ar.get("signed_amount") or 0.0)
                if amt_raw >= 0:
                    continue
                ac = str(ar.get("account_code") or "").strip().upper()
                tx_d = _fmt_date_str(ar.get("tx_date"))
                vch = str(ar.get("voucher") or "").strip()
                vcn = str(ar.get("vcn") or "").strip()
                if not ac or not tx_d:
                    continue
                prev = last_payment_by_acc.get(ac)
                if prev is None or (tx_d, vch) > (prev["date"], prev.get("voucher_no", "")):
                    last_payment_by_acc[ac] = {
                        "date": tx_d,
                        "amount": round(abs(amt_raw), 2),
                        "bill_no": vcn or (f"Vch {vch}" if vch else "Advance"),
                        "voucher_no": vch,
                        "days": _days_since_str(tx_d),
                    }

    party_ledgers: list[dict[str, Any]] = []
    if not fin_m.empty:
        for _, lr in fin_m.iterrows():
            ac_raw = str(lr["account_code"]).strip()
            ac = ac_raw.upper()
            if ac == "AKYK" or int(lr.get("excluded_from_customer_ci") or 0) == 1:
                continue
            if allowed_codes is not None and ac not in allowed_codes:
                continue
            rec_st = str(lr.get("reconciliation_status") or "Unavailable")
            is_rec = rec_st == "Reconciled"
            ainfo_l = assign_map.get(ac, {})
            ass_rep = ainfo_l.get("assigned_rep", "")
            terr = ainfo_l.get("territory", "")
            ov_tot = (
                round(
                    float(lr.get("bucket_1_30") or 0.0)
                    + float(lr.get("bucket_31_60") or 0.0)
                    + float(lr.get("bucket_61_90") or 0.0)
                    + float(lr.get("bucket_90_plus") or 0.0),
                    2,
                )
                if is_rec
                else None
            )
            party_ledgers.append(
                {
                    "account_code": ac_raw,
                    "account_name": str(lr.get("account_name") or ac_raw),
                    "account_group": str(lr.get("account_group") or ""),
                    "assigned_rep": ass_rep or "Unassigned",
                    "territory": terr,
                    "reporting_date": latest_fin_date,
                    "reconciliation_status": rec_st,
                    "ledger_opening": round(float(lr.get("ledger_opening") or 0.0), 2),
                    "ledger_debits": round(float(lr.get("ledger_debits") or 0.0), 2),
                    "ledger_credits": round(float(lr.get("ledger_credits") or 0.0), 2),
                    "ledger_closing": round(float(lr.get("ledger_closing") or 0.0), 2),
                    "open_bill_outstanding": round(float(lr.get("open_bill_outstanding") or 0.0), 2),
                    "unallocated_advances": round(float(lr.get("unallocated_advances") or 0.0), 2),
                    "unallocated_credits": round(float(lr.get("unallocated_credits") or 0.0), 2),
                    "reconciliation_diff": round(float(lr.get("reconciliation_diff") or 0.0), 2),
                    "verified_overdue": ov_tot,
                    "financial_risk_band": str(lr.get("financial_risk_band") or "Scoring Disabled") if is_rec else "Scoring Disabled",
                    "last_payment": last_payment_by_acc.get(ac),
                    "last_order": last_order_by_acc.get(ac),
                    "buckets": {
                        "not_due": round(float(lr.get("bucket_not_due") or 0.0), 2),
                        "current": round(float(lr.get("bucket_current") or 0.0), 2),
                        "d1_30": round(float(lr.get("bucket_1_30") or 0.0), 2),
                        "d31_60": round(float(lr.get("bucket_31_60") or 0.0), 2),
                        "d61_90": round(float(lr.get("bucket_61_90") or 0.0), 2),
                        "d90_plus": round(float(lr.get("bucket_90_plus") or 0.0), 2),
                    },
                    "open_bills": bills_by_acc.get(ac, []),
                    "total_open_bills": bill_counts_by_acc.get(ac, len(bills_by_acc.get(ac, []))),
                    "adjustments": adj_by_acc.get(ac, []),
                }
            )
    elif not invdf.empty:
        # Fallback when no financial accounting reconciliation run exists yet: show recent sales vouchers
        for c_row in cust_records:
            ac_raw = c_row["code"]
            ac_u = ac_raw.upper()
            sub_inv = invdf[invdf["customer_code"].astype(str).str.upper() == ac_u].sort_values(
                ["invoice_date", "invoice_key"], ascending=[False, False]
            )
            ainfo_u = assign_map.get(ac_u, {})
            ass_rep = ainfo_u.get("assigned_rep", "")
            terr = ainfo_u.get("territory", "")
            party_ledgers.append(
                {
                    "account_code": ac_raw,
                    "account_name": c_row["customer_name"],
                    "account_group": "Sales Vouchers",
                    "assigned_rep": ass_rep or "Unassigned",
                    "territory": terr,
                    "reporting_date": str(sel["cutoff_date"]),
                    "reconciliation_status": "Sales Invoices Only",
                    "ledger_opening": 0.0,
                    "ledger_debits": round(float(c_row["total_sales"]), 2),
                    "ledger_credits": 0.0,
                    "ledger_closing": round(float(c_row["total_sales"]), 2),
                    "open_bill_outstanding": 0.0,
                    "unallocated_advances": 0.0,
                    "unallocated_credits": 0.0,
                    "reconciliation_diff": 0.0,
                    "verified_overdue": None,
                    "financial_risk_band": "Scoring Disabled",
                    "last_payment": last_payment_by_acc.get(ac_u),
                    "last_order": last_order_by_acc.get(ac_u),
                    "buckets": {
                        "not_due": 0.0,
                        "current": 0.0,
                        "d1_30": 0.0,
                        "d31_60": 0.0,
                        "d61_90": 0.0,
                        "d90_plus": 0.0,
                    },
                    "open_bills": [
                        {
                            "vcn": str(ir.get("invoice_key") or "").split("|")[-1],
                            "voucher": str(ir.get("invoice_key") or "").split("|")[-1],
                            "invtype": "S",
                            "invoice_date": str(ir.get("invoice_date") or ""),
                            "due_date": "",
                            "original_amount": round(float(ir.get("final_amount") or 0.0), 2),
                            "outstanding_balance": round(float(ir.get("final_amount") or 0.0), 2),
                            "overdue_days": 0,
                            "ageing_bucket": "Sales Invoice",
                        }
                        for _, ir in sub_inv.head(20).iterrows()
                    ],
                    "total_open_bills": int(len(sub_inv)),
                    "adjustments": [],
                }
            )

    impersonatable_users: list[dict[str, Any]] = []
    if str(user.get("role", "")) == "Administrator" or user.get("impersonated_by_user_id") is not None:
        udf = list_users(con)
        if not udf.empty:
            act_u = udf[udf["is_active"] == 1]
            for _, ur in act_u.iterrows():
                impersonatable_users.append(
                    {
                        "username": str(ur["username"]),
                        "display_name": str(ur["display_name"]),
                        "role": str(ur["role"]),
                    }
                )

    tpl_df = load_message_templates(con, active_only=True)
    tpl_records: list[dict[str, Any]] = []
    if not tpl_df.empty:
        for _, tr in tpl_df.iterrows():
            tpl_records.append(
                {
                    "template_id": int(tr["template_id"]),
                    "name": str(tr["name"]),
                    "campaign_type": str(tr["campaign_type"]),
                    "target_segment": str(tr["target_segment"]),
                    "message_body": str(tr["message_body"]),
                }
            )

    eff_arch = archive_dir or get_app_paths()["archive_dir"]
    ensure_commercial_catalog(con, eff_arch, sel)
    cat_df = load_commercial_catalog(con, key, limit=50000)
    near_exp_by_code: dict[str, str] = {}
    disc_by_code: dict[str, tuple[float, str]] = {}
    for ne in near_exp:
        pc_u = str(ne.get("product_code") or "").strip().upper()
        if pc_u and pc_u not in near_exp_by_code:
            near_exp_by_code[pc_u] = f"{ne.get('batch_number', '')} ({ne.get('expiry_bucket', '')})"
        dpct = float(ne.get("recommended_discount_pct") or 0.0)
        if pc_u and dpct > disc_by_code.get(pc_u, (0.0, ""))[0]:
            disc_by_code[pc_u] = (dpct, str(ne.get("clearance_rule") or ""))
    catalog_records: list[dict[str, Any]] = []
    if not cat_df.empty:
        for _, cr in cat_df.iterrows():
            pc = str(cr["product_code"])
            pc_u = pc.strip().upper()
            d_info = disc_by_code.get(pc_u, (0.0, ""))
            catalog_records.append(
                {
                    "product_code": pc,
                    "product_name": str(cr["product_name"]),
                    "packing": str(cr.get("packing") or ""),
                    "unit": str(cr.get("unit") or ""),
                    "gcode": str(cr.get("gcode") or ""),
                    "rate_ptr": round(float(cr.get("rate_ptr") or 0.0), 2),
                    "mrp": round(float(cr.get("mrp") or 0.0), 2),
                    "deal_qty": float(cr.get("deal_qty") or 0.0),
                    "free_qty": float(cr.get("free_qty") or 0.0),
                    "half_scheme": int(cr.get("half_scheme") or 0),
                    "balance_qty": float(cr.get("balance_qty") or 0.0),
                    "near_expiry_flag": near_exp_by_code.get(pc_u, ""),
                    "recommended_discount_pct": d_info[0],
                    "clearance_rule": d_info[1],
                }
            )

    def _scope_df_for_rep(df_in: pd.DataFrame, *, rep_col: str, cust_col: str) -> pd.DataFrame:
        if df_in.empty or not is_rep_only:
            return df_in
        mask = df_in[rep_col].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
        if allowed_codes is not None:
            mask = mask | df_in[cust_col].fillna("").astype(str).str.strip().str.upper().isin(allowed_codes)
        return df_in[mask].copy()

    orders_df = _scope_df_for_rep(load_mobile_orders(con, limit=80), rep_col="associate_name", cust_col="customer_code")
    recent_orders: list[dict[str, Any]] = []
    if not orders_df.empty:
        for _, orow in orders_df.head(40).iterrows():
            oid = int(orow["order_id"])
            line_rows = pd.read_sql_query(
                """SELECT product_code, product_name, qty, free_qty, rate_ptr, mrp, line_total, is_near_expiry
                   FROM mobile_order_lines WHERE order_id=? ORDER BY line_id""",
                con,
                params=(oid,),
            )
            recent_orders.append(
                {
                    "order_id": oid,
                    "order_date": str(orow["order_date"]),
                    "customer_code": str(orow["customer_code"]),
                    "customer_name": str(orow["customer_name"]),
                    "associate_name": str(orow["associate_name"]),
                    "gross_amount": round(float(orow["gross_amount"] or 0.0), 2),
                    "estimated_net": round(float(orow["estimated_net"] or 0.0), 2),
                    "total_free_qty": float(orow["total_free_qty"] or 0.0),
                    "status": str(orow["status"]),
                    "notes": str(orow.get("notes") or ""),
                    "lines": json.loads(line_rows.to_json(orient="records")) if not line_rows.empty else [],
                }
            )

    receipts_df = _scope_df_for_rep(load_field_receipts(con, limit=80), rep_col="associate_name", cust_col="customer_code")
    recent_receipts = (
        json.loads(receipts_df.head(40).to_json(orient="records")) if not receipts_df.empty else []
    )
    claims_df = _scope_df_for_rep(load_return_claims(con, limit=80), rep_col="associate_name", cust_col="customer_code")
    recent_claims = (
        json.loads(claims_df.head(40).to_json(orient="records")) if not claims_df.empty else []
    )

    all_rep_tickets_df = load_visit_tickets(
        con,
        associate_filter=rep_names if is_rep_only else None,
        status_filter=("Open", "In Progress", "Rescheduled"),
    )
    visit_tickets_list = [
        {
            "ticket_id": int(tr["ticket_id"]),
            "customer_code": str(tr["customer_code"]),
            "customer_name": str(tr["customer_name"]),
            "associate_name": str(tr["associate_name"]),
            "territory": str(tr.get("territory") or ""),
            "scheduled_date": str(tr["scheduled_date"]),
            "gap_days": int(tr.get("gap_days") or 0),
            "status": str(tr["status"]),
            "visit_outcome": str(tr["visit_outcome"]),
            "order_value": float(tr.get("order_value") or 0),
            "notes": str(tr.get("notes") or ""),
            "visit_id": int(tr["visit_id"]) if pd.notna(tr.get("visit_id")) else None,
            "next_ticket_id": int(tr["next_ticket_id"]) if pd.notna(tr.get("next_ticket_id")) else None,
            "gps_status": str(tr.get("gps_status") or "Unverified"),
            "distance_from_store_m": None if pd.isna(tr.get("distance_from_store_m")) else float(tr["distance_from_store_m"]),
        }
        for _, tr in all_rep_tickets_df.head(150).iterrows()
    ]

    today_str = datetime.now().strftime("%Y-%m-%d")
    assoc_label = _canonical_rep_label(con, user)
    today_tickets_due = sum(1 for t in visit_tickets_list if t["scheduled_date"] == today_str)
    today_overdue_tickets = sum(1 for t in visit_tickets_list if t["scheduled_date"] < today_str)
    today_scheduled_due = sum(1 for s in scheduled_visits if s["visit_date"] == today_str)
    comp_today_df = load_visit_tickets(
        con,
        associate_filter=rep_names if is_rep_only else None,
        status_filter=("Completed",),
    )
    today_completed_tickets = 0
    if not comp_today_df.empty:
        today_completed_tickets = int(
            (
                (comp_today_df["scheduled_date"].astype(str) == today_str)
                | comp_today_df["completed_at"].fillna("").astype(str).str.startswith(today_str)
            ).sum()
        )
    today_completed_visits = sum(
        1 for v in recent_visits if v["visit_date"] == today_str and v["status"] == "Completed"
    )
    today_completed_total = max(today_completed_tickets, today_completed_visits)

    # Visit Status: Completed till today vs Due (Not completed), plus Success % (subsequent orders followed by visits)
    completed_tickets_till_today = int(len(comp_today_df)) if not comp_today_df.empty else 0
    completed_field_visits_till_today = 0
    if not visits_df.empty:
        v_scoped = visits_df.copy()
        if is_rep_only:
            v_scoped = v_scoped[
                v_scoped["customer_code"].astype(str).str.upper().isin(allowed_codes or set())
                | v_scoped["representative"].fillna("").astype(str).str.strip().str.lower().isin(rep_names)
            ]
        completed_field_visits_till_today = int(
            ((v_scoped["status"] == "Completed") & (v_scoped["visit_date"].astype(str) <= today_str)).sum()
        )
    visits_completed_till_today = max(completed_tickets_till_today, completed_field_visits_till_today)
    visits_due_not_completed = (
        sum(1 for t in visit_tickets_list if t["scheduled_date"] <= today_str)
        + sum(1 for s in scheduled_visits if s["visit_date"] <= today_str)
    )
    productive_visits_from_sc = sum(int(r.get("productive_visit_count") or 0) for r in rep_records)
    if productive_visits_from_sc == 0 and not visits_df.empty:
        v_ord_cnt = int(
            (
                (v_scoped["status"] == "Completed")
                & (pd.to_numeric(v_scoped.get("order_value", 0), errors="coerce").fillna(0.0) > 0)
            ).sum()
        )
        t_ord_cnt = int(
            (pd.to_numeric(comp_today_df.get("order_value", 0), errors="coerce").fillna(0.0) > 0).sum()
        ) if not comp_today_df.empty else 0
        productive_visits_count = max(v_ord_cnt, t_ord_cnt)
    else:
        productive_visits_count = productive_visits_from_sc
    visit_success_pct = (
        round(min(100.0, (productive_visits_count / visits_completed_till_today) * 100.0), 1)
        if visits_completed_till_today > 0
        else 0.0
    )

    milestones = compute_associate_milestone_summary(
        is_rep_only=is_rep_only,
        rep_names=rep_names,
        allowed_codes=allowed_codes,
        invdf=invdf,
        mobile_orders_df=orders_df,
        targets_df=targets_df,
        rep_records=rep_records,
        today_date=today_str,
        cfg=cfg,
    )

    today_visit_items: list[dict[str, Any]] = []
    for t in visit_tickets_list:
        if t["scheduled_date"] <= today_str:
            today_visit_items.append(
                {
                    "kind": "Ticket",
                    "id": t["ticket_id"],
                    "customer_code": t["customer_code"],
                    "customer_name": t["customer_name"],
                    "scheduled_date": t["scheduled_date"],
                    "status": t["status"],
                }
            )
    for s in scheduled_visits:
        if s["visit_date"] <= today_str:
            today_visit_items.append(
                {
                    "kind": "Scheduled",
                    "id": s["visit_id"],
                    "customer_code": s["customer_code"],
                    "customer_name": s["customer_name"],
                    "scheduled_date": s["visit_date"],
                    "status": s["status"],
                }
            )
    today_visit_items.sort(key=lambda x: x["scheduled_date"], reverse=True)

    tgt_assigned_vals = [float(r["sales_target"]) for r in rep_records if r.get("sales_target") is not None]
    sales_target_assigned = round(sum(tgt_assigned_vals), 2) if tgt_assigned_vals else None
    sales_target_achieved = round(sum(float(r.get("validated_sales") or 0.0) for r in rep_records), 2)
    target_ach_pct = (
        round(min(150.0, sales_target_achieved / sales_target_assigned * 100.0), 1)
        if sales_target_assigned and sales_target_assigned > 0
        else None
    )
    visit_tgt_vals = [float(r["visit_target"]) for r in rep_records if r.get("visit_target") is not None]
    visit_target_assigned = int(round(sum(visit_tgt_vals))) if visit_tgt_vals else None
    visits_achieved = int(sum(int(r.get("total_visits") or 0) for r in rep_records))

    biz_kpis = compute_business_targets_and_collection_kpis(
        invdf, fin_m, cutoff_date=str(sel["cutoff_date"]), cfg=cfg
    )
    associate_summary = {
        "associate_name": assoc_label,
        "today_date": today_str,
        "today_tickets_due": today_tickets_due,
        "today_overdue_tickets": today_overdue_tickets,
        "today_scheduled_due": today_scheduled_due,
        "today_assigned_total": today_tickets_due + today_scheduled_due,
        "today_completed": today_completed_total,
        "visits_completed_till_today": visits_completed_till_today,
        "visits_due_not_completed": visits_due_not_completed,
        "productive_visits_count": productive_visits_count,
        "visit_success_pct": visit_success_pct,
        "today_visit_items": today_visit_items[:20],
        "sales_target_assigned": milestones["monthly_target"] if milestones["monthly_target"] is not None else sales_target_assigned,
        "sales_target_achieved": milestones["monthly_achieved"],
        "target_achievement_pct": milestones["monthly_pct"] if milestones["monthly_pct"] is not None else target_ach_pct,
        "visit_target_assigned": visit_target_assigned,
        "visits_achieved": visits_achieved,
        "milestones": milestones,
        "business_targets": biz_kpis,
    }

    admin_forecast = None
    if str(user.get("role") or "") in ("Administrator", "Super Admin"):
        try:
            from core.sales_calculations import (
                compute_multi_fy_customer_growth_and_forecast,
                compute_multi_fy_growth_and_forecast,
                compute_multi_fy_product_growth_and_forecast,
            )

            mfy = compute_multi_fy_growth_and_forecast(con, forecast_months=6)
            cfy = compute_multi_fy_customer_growth_and_forecast(con, forecast_months=6, top_n=25)
            pfy = compute_multi_fy_product_growth_and_forecast(con, forecast_months=6, top_n=25)
            admin_forecast = {
                "current_fy": mfy.get("current_fy", ""),
                "current_fy_ytd_sales": float(mfy.get("current_fy_ytd_sales", 0.0)),
                "projected_current_fy_sales": float(mfy.get("projected_current_fy_sales", 0.0)),
                "fy_summary": mfy["fy_summary"].fillna(0).to_dict("records") if not mfy["fy_summary"].empty else [],
                "company_forecast": mfy["forecast"].fillna(0).to_dict("records") if not mfy["forecast"].empty else [],
                "top_customers": cfy["summary"].fillna(0).to_dict("records")[:25] if not cfy["summary"].empty else [],
                "top_products": pfy["summary"].fillna(0).to_dict("records")[:25] if not pfy["summary"].empty else [],
            }
        except Exception:
            admin_forecast = None

    data_intelligence = None
    try:
        from core.sales_calculations import (
            compute_multi_fy_company_growth_and_forecast,
            compute_multi_fy_growth_and_forecast,
            compute_quarterly_growth_and_product_demand,
        )

        m_rows = con.execute(
            "SELECT month, sales, invoices, customers FROM monthly_sales WHERE snapshot_key=? ORDER BY month",
            (key,),
        ).fetchall()
        monthly_trend = [
            {"month": str(r[0]), "sales": round(float(r[1] or 0), 2), "invoices": int(r[2] or 0), "customers": int(r[3] or 0)}
            for r in m_rows[-12:]
        ]

        seg_buckets: dict[str, dict[str, float]] = {}
        for cr in cust_records:
            seg = str(cr.get("segment") or cr.get("lifecycle_stage") or "Other").strip() or "Other"
            b = seg_buckets.setdefault(seg, {"segment": seg, "count": 0, "sales": 0.0})
            b["count"] += 1
            b["sales"] += float(cr.get("total_sales") or 0.0)
        segment_breakdown = sorted(
            [
                {"segment": k, "count": int(v["count"]), "sales": round(v["sales"], 2)}
                for k, v in seg_buckets.items()
            ],
            key=lambda x: -x["sales"],
        )

        exp_buckets: dict[str, dict[str, float]] = {}
        for eb in near_exp:
            bname = str(eb.get("expiry_bucket") or "0-90d")
            b = exp_buckets.setdefault(bname, {"bucket": bname, "batches": 0, "value": 0.0})
            b["batches"] += 1
            b["value"] += float(eb.get("batch_value") or 0.0)
        expiry_summary = [
            {"bucket": k, "batches": int(v["batches"]), "value": round(v["value"], 2)}
            for k, v in exp_buckets.items()
        ]

        qd = compute_quarterly_growth_and_product_demand(con, archive_dir=None, top_n=15)
        quarterly_trend = (
            qd["overall_quarterly"].fillna(0).to_dict("records")
            if not qd["overall_quarterly"].empty
            else []
        )
        top_products_demand = (
            qd["product_quarterly_summary"].fillna(0).to_dict("records")[:10]
            if not qd["product_quarterly_summary"].empty
            else []
        )

        comp_fc = compute_multi_fy_company_growth_and_forecast(con, archive_dir=None, forecast_months=6, top_n=10)
        company_sales = (
            comp_fc["summary"].fillna(0).to_dict("records")[:8]
            if not comp_fc["summary"].empty
            else []
        )

        mfy_all = compute_multi_fy_growth_and_forecast(con, forecast_months=6)
        fc_next_6m = (
            float(mfy_all["forecast"]["predicted_sales"].sum())
            if not mfy_all["forecast"].empty
            else 0.0
        )

        data_intelligence = {
            "kpi_summary": {
                "total_sales": round(sum(float(c.get("total_sales") or 0.0) for c in cust_records), 2),
                "total_customers": len(cust_records),
                "fast_moving_count": len(fast_moving_items),
                "near_expiry_value": round(sum(float(b.get("value") or 0.0) for b in expiry_summary), 2),
                "forecast_next_6m": round(fc_next_6m, 2),
                "projected_fy_sales": round(float(mfy_all.get("projected_current_fy_sales") or 0.0), 2),
            },
            "monthly_trend": monthly_trend,
            "quarterly_trend": quarterly_trend,
            "segment_breakdown": segment_breakdown,
            "company_sales": company_sales,
            "top_products_demand": top_products_demand,
            "expiry_summary": expiry_summary,
        }
    except Exception:
        data_intelligence = None

    return {
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "snapshot": {
            "snapshot_key": key,
            "source_file": str(sel["source_file"]),
            "cutoff_date": str(sel["cutoff_date"]),
        },
        "user": user,
        "admin_forecast": admin_forecast,
        "data_intelligence": data_intelligence,
        "mr_pack": None,
        "product_photos": _load_product_photo_versions(con),
        "associate_summary": associate_summary,
        "impersonatable_users": impersonatable_users,
        "customers": cust_records,
        "open_followups": open_fups,
        "assigned_actions": assigned_actions,
        "scheduled_visits": scheduled_visits,
        "visit_tickets": visit_tickets_list,
        "recent_visits": recent_visits,
        "open_commitments": open_comms,
        "rep_scorecard": rep_records,
        "fast_moving_items": fast_moving_items,
        "priority_expiry_batches": near_exp,
        "party_ledgers": party_ledgers,
        "message_templates": tpl_records,
        "catalog": catalog_records,
        "recent_orders": recent_orders,
        "recent_receipts": recent_receipts,
        "recent_claims": recent_claims,
        "field_ops_config": (cfg or {}).get("field_ops", {}),
        "party_status_options": list(PARTY_ASSIGNMENT_STATUSES),
        "commitment_status_options": list(COMMITMENT_STATUSES),
        "followup_status_options": ["Pending", "In Progress", "Completed", "Cancelled"],
        "task_closure_outcomes": list(TASK_CLOSURE_OUTCOMES),
    }


def process_mobile_sync_batch(
    con: sqlite3.Connection,
    *,
    user: dict,
    items: list[dict[str, Any]],
    snapshot_key: str | None = None,
) -> dict[str, Any]:
    """
    Idempotently flush offline-queued mobile operations (visit, followup_update, commitment)
    into the SQLite BI database using client_uuid deduplication and server-side RBAC.
    """
    uid = int(user["user_id"])
    uname = str(user["username"])
    require_permission(con, uid, "manage_field_visits")
    is_rep_only = str(user.get("role", "")) == "Sales Representative"
    allowed_codes = get_rep_assigned_customer_codes(con, user) if is_rep_only else None
    rep_label = _canonical_rep_label(con, user)

    eff_snap = snapshot_key
    if not eff_snap:
        snaps = load_snapshots(con)
        eff_snap = str(snaps.iloc[0]["snapshot_key"]) if not snaps.empty else ""

    results: list[dict[str, Any]] = []
    applied = 0
    duplicates = 0
    rejected = 0

    for item in items:
        cid = str(item.get("client_uuid", "")).strip()
        etype = str(item.get("entity_type", "")).strip().lower()
        payload = item.get("payload") or {}
        if not cid:
            rejected += 1
            results.append({"client_uuid": "", "status": "rejected", "error": "Missing client_uuid"})
            continue

        existing = con.execute(
            "SELECT entity_type, entity_id FROM mobile_sync_log WHERE client_uuid=?", (cid,)
        ).fetchone()
        if existing:
            duplicates += 1
            results.append(
                {
                    "client_uuid": cid,
                    "status": "already_synced",
                    "entity_type": str(existing[0]),
                    "entity_id": str(existing[1]),
                }
            )
            continue

        try:
            if etype == "visit":
                ccode = str(payload.get("customer_code", "")).strip()
                cname = str(payload.get("customer_name", "")).strip() or ccode
                if not ccode:
                    raise ValueError("customer_code is required.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                eff_rep = rep_label if is_rep_only else (str(payload.get("representative") or rep_label).strip())
                vid = insert_field_visit(
                    con,
                    visit_date=str(payload.get("visit_date") or datetime.now().strftime("%Y-%m-%d")),
                    representative=eff_rep,
                    customer_code=ccode,
                    customer_name=cname,
                    purpose=str(payload.get("purpose") or "Order collection"),
                    status=str(payload.get("status") or "Completed"),
                    outcome=str(payload.get("outcome") or "Order received"),
                    order_value=float(payload.get("order_value") or 0.0),
                    next_followup=str(payload["next_followup"]) if payload.get("next_followup") else None,
                    notes=str(payload.get("notes") or ""),
                    snapshot_key=str(payload.get("snapshot_key") or eff_snap),
                    territory=str(payload.get("territory") or ""),
                    priority=str(payload.get("priority") or "Medium"),
                    checkin_lat=float(payload["checkin_lat"]) if payload.get("checkin_lat") is not None else None,
                    checkin_lng=float(payload["checkin_lng"]) if payload.get("checkin_lng") is not None else None,
                    checkin_accuracy_m=float(payload["checkin_accuracy_m"]) if payload.get("checkin_accuracy_m") is not None else None,
                    acting_user_id=uid,
                )
                entity_id = str(vid)

            elif etype == "followup_update":
                fid = int(payload["followup_id"])
                f_row = con.execute(
                    "SELECT customer_code, assigned_to, followup_date, priority FROM visit_followups WHERE followup_id=?",
                    (fid,),
                ).fetchone()
                if not f_row:
                    raise ValueError(f"Follow-up #{fid} not found.")
                if allowed_codes is not None and str(f_row[0]).upper() not in allowed_codes and str(f_row[1]).strip().lower() not in get_rep_identity_names(user):
                    raise PermissionError("Follow-up belongs to another representative.")
                update_visit_followup(
                    con,
                    followup_id=fid,
                    status=str(payload.get("status") or "Completed"),
                    assigned_to=str(payload.get("assigned_to") or f_row[1]),
                    followup_date=str(payload.get("followup_date") or f_row[2]),
                    priority=str(payload.get("priority") or f_row[3]),
                    notes=str(payload.get("notes") or "Updated via mobile companion"),
                    acting_user_id=uid,
                )
                entity_id = str(fid)

            elif etype == "commitment":
                acode = str(payload.get("account_code", "")).strip()
                aname = str(payload.get("account_name", "")).strip() or acode
                if not acode:
                    raise ValueError("account_code is required.")
                if allowed_codes is not None and acode.upper() not in allowed_codes:
                    raise PermissionError(f"Account '{acode}' is outside your assigned territory scope.")
                eff_rep = rep_label if is_rep_only else (str(payload.get("assigned_rep") or rep_label).strip())
                cm_id = create_collection_commitment(
                    con,
                    account_code=acode,
                    account_name=aname,
                    promised_date=str(payload.get("promised_date") or datetime.now().strftime("%Y-%m-%d")),
                    promised_amount=float(payload.get("promised_amount") or 0.0),
                    assigned_rep=eff_rep,
                    notes=str(payload.get("notes") or "Logged from mobile companion"),
                    actor=uname,
                    acting_user_id=uid,
                )
                entity_id = str(cm_id)

            elif etype == "commitment_update":
                cm_id = int(payload["commitment_id"])
                c_row = con.execute(
                    "SELECT account_code, assigned_rep, notes FROM collection_commitments WHERE commitment_id=?",
                    (cm_id,),
                ).fetchone()
                if not c_row:
                    raise ValueError(f"Commitment #{cm_id} not found.")
                if (
                    allowed_codes is not None
                    and str(c_row[0]).upper() not in allowed_codes
                    and str(c_row[1] or "").strip().lower() not in get_rep_identity_names(user)
                ):
                    raise PermissionError("Collection commitment belongs to another representative.")
                c_status = str(payload.get("status") or "Fulfilled").strip()
                c_amt = float(payload.get("actual_received_amount") or 0.0)
                c_dt = str(payload.get("actual_received_date") or "").strip() or (
                    datetime.now().strftime("%Y-%m-%d") if c_status == "Fulfilled" else None
                )
                c_notes = str(payload.get("notes") or c_row[2] or "Updated via mobile companion")
                update_collection_commitment(
                    con,
                    commitment_id=cm_id,
                    status=c_status,
                    actual_received_amount=c_amt,
                    actual_received_date=c_dt,
                    notes=c_notes,
                    actor=uname,
                    acting_user_id=uid,
                )
                entity_id = str(cm_id)

            elif etype == "party_status":
                ccode = str(payload.get("customer_code", "")).strip()
                st_val = str(payload.get("status", "")).strip()
                p_notes = str(payload.get("notes") or "")
                if not ccode or not st_val:
                    raise ValueError("customer_code and status are required.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Party '{ccode}' is outside your assigned territory scope.")
                update_customer_assignment_status(
                    con,
                    customer_code=ccode,
                    status=st_val,
                    notes=p_notes,
                    acting_user_id=uid,
                    actor=uname,
                )
                entity_id = ccode

            elif etype == "action_update":
                aid = int(payload["action_id"])
                a_row = con.execute(
                    "SELECT customer_code, assigned_to, due_date, outcome FROM actions WHERE action_id=?",
                    (aid,),
                ).fetchone()
                if not a_row:
                    raise ValueError(f"Action #{aid} not found.")
                if (
                    allowed_codes is not None
                    and str(a_row[0]).upper() not in allowed_codes
                    and str(a_row[1]).strip().lower() not in get_rep_identity_names(user)
                ):
                    raise PermissionError("Action belongs to another representative.")
                new_st = str(payload.get("status") or "Completed").strip()
                update_action(
                    con,
                    action_id=aid,
                    new_status=new_st,
                    assigned_to=str(a_row[1] or rep_label or uname),
                    due_date=str(a_row[2]) if a_row[2] else None,
                    outcome=str(payload.get("outcome") or a_row[3] or new_st),
                    next_due_date=str(payload.get("next_due_date") or payload.get("promise_date") or "").strip() or None,
                    dismiss_reason=str(payload.get("dismiss_reason") or ""),
                    notes=str(payload.get("notes") or "Updated via mobile companion"),
                    actor=uname,
                    acting_user_id=uid,
                )
                entity_id = str(aid)

            elif etype == "task_create":
                ccode = str(payload.get("customer_code") or "").strip()
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                aid = create_manual_task(
                    con,
                    customer_code=ccode,
                    customer_name=str(payload.get("customer_name") or ccode),
                    context=str(payload.get("context") or payload.get("suggested_action") or ""),
                    assigned_to=str(payload.get("assigned_to") or rep_label or uname),
                    due_date=str(payload.get("due_date") or ""),
                    priority=str(payload.get("priority") or "Medium"),
                    notes=str(payload.get("notes") or ""),
                    actor=uname,
                    acting_user_id=uid,
                )
                entity_id = str(aid)

            elif etype == "visit_update":
                vid = int(payload["visit_id"])
                v_row = con.execute(
                    "SELECT customer_code, representative, status, outcome, order_value, notes FROM field_visits WHERE visit_id=?",
                    (vid,),
                ).fetchone()
                if not v_row:
                    raise ValueError(f"Visit #{vid} not found.")
                if (
                    allowed_codes is not None
                    and str(v_row[0]).upper() not in allowed_codes
                    and str(v_row[1] or "").strip().lower() not in get_rep_identity_names(user)
                ):
                    raise PermissionError("Scheduled visit belongs to another representative.")
                new_status = str(payload.get("status") or v_row[2] or "Completed").strip()
                new_outcome = str(payload.get("outcome") or v_row[3] or "Order received").strip()
                new_val = float(payload.get("order_value") if payload.get("order_value") is not None else (v_row[4] or 0.0))
                new_notes = str(payload.get("notes") or v_row[5] or "Updated offline from mobile companion").strip()
                nf_date = str(payload.get("next_followup") or "").strip() or None
                update_field_visit(
                    con,
                    visit_id=vid,
                    status=new_status,
                    outcome=new_outcome,
                    order_value=new_val,
                    notes=new_notes,
                    next_followup=nf_date,
                    checkin_lat=float(payload["checkin_lat"]) if payload.get("checkin_lat") is not None else None,
                    checkin_lng=float(payload["checkin_lng"]) if payload.get("checkin_lng") is not None else None,
                    checkin_accuracy_m=float(payload["checkin_accuracy_m"]) if payload.get("checkin_accuracy_m") is not None else None,
                    acting_user_id=uid,
                )
                entity_id = str(vid)

            elif etype == "ticket_update":
                tid = int(payload["ticket_id"])
                res_t = update_visit_ticket_outcome(
                    con,
                    ticket_id=tid,
                    status=str(payload.get("status") or "Completed"),
                    visit_outcome=str(payload.get("visit_outcome") or payload.get("outcome") or "Order received"),
                    order_value=float(payload.get("order_value") or 0.0),
                    notes=str(payload.get("notes") or "Updated offline from mobile companion"),
                    next_followup=str(payload.get("next_followup") or "").strip() or None,
                    reschedule_date=str(payload.get("reschedule_date") or "").strip() or None,
                    checkin_lat=float(payload["checkin_lat"]) if payload.get("checkin_lat") is not None else None,
                    checkin_lng=float(payload["checkin_lng"]) if payload.get("checkin_lng") is not None else None,
                    checkin_accuracy_m=float(payload["checkin_accuracy_m"]) if payload.get("checkin_accuracy_m") is not None else None,
                    snapshot_key=eff_snap,
                    acting_user_id=uid,
                    actor=uname,
                )
                entity_id = str(res_t["ticket_id"])

            elif etype == "order_create":
                ccode = str(payload.get("customer_code") or "").strip()
                cname = str(payload.get("customer_name") or "").strip() or ccode
                if not ccode:
                    raise ValueError("customer_code is required for order_create.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                eff_rep = rep_label if is_rep_only else (str(payload.get("associate_name") or rep_label).strip())
                lines_in = payload.get("lines") or []
                if not isinstance(lines_in, list) or not lines_in:
                    raise ValueError("Order must contain at least one SKU line.")
                res_ord = save_mobile_order(
                    con,
                    client_uuid=cid,
                    order_date=str(payload.get("order_date") or datetime.now().strftime("%Y-%m-%d")),
                    customer_code=ccode,
                    customer_name=cname,
                    associate_name=eff_rep,
                    ticket_id=int(payload["ticket_id"]) if payload.get("ticket_id") is not None else None,
                    visit_id=int(payload["visit_id"]) if payload.get("visit_id") is not None else None,
                    lines=lines_in,
                    notes=str(payload.get("notes") or ""),
                    snapshot_key=str(payload.get("snapshot_key") or eff_snap),
                    acting_user_id=uid,
                )
                entity_id = str(res_ord["order_id"])

            elif etype == "receipt_capture":
                ccode = str(payload.get("customer_code") or "").strip()
                cname = str(payload.get("customer_name") or "").strip() or ccode
                if not ccode:
                    raise ValueError("customer_code is required for receipt_capture.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                eff_rep = rep_label if is_rep_only else (str(payload.get("associate_name") or rep_label).strip())
                rid = record_field_receipt(
                    con,
                    data_dir=_resolve_data_dir(con),
                    client_uuid=cid,
                    customer_code=ccode,
                    customer_name=cname,
                    associate_name=eff_rep,
                    collected_date=str(payload.get("collected_date") or datetime.now().strftime("%Y-%m-%d")),
                    payment_mode=str(payload.get("payment_mode") or "UPI"),
                    amount=float(payload.get("amount") or 0.0),
                    reference_no=str(payload.get("reference_no") or ""),
                    commitment_id=int(payload["commitment_id"]) if payload.get("commitment_id") is not None else None,
                    attachment_b64=str(payload.get("attachment_b64") or ""),
                    notes=str(payload.get("notes") or ""),
                    snapshot_key=str(payload.get("snapshot_key") or eff_snap),
                    acting_user_id=uid,
                )
                entity_id = str(rid)

            elif etype == "return_claim":
                ccode = str(payload.get("customer_code") or "").strip()
                cname = str(payload.get("customer_name") or "").strip() or ccode
                pcode = str(payload.get("product_code") or "").strip()
                if not ccode or not pcode:
                    raise ValueError("customer_code and product_code are required for return_claim.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                eff_rep = rep_label if is_rep_only else (str(payload.get("associate_name") or rep_label).strip())
                clid = record_return_claim(
                    con,
                    data_dir=_resolve_data_dir(con),
                    client_uuid=cid,
                    customer_code=ccode,
                    customer_name=cname,
                    associate_name=eff_rep,
                    claim_date=str(payload.get("claim_date") or datetime.now().strftime("%Y-%m-%d")),
                    product_code=pcode,
                    product_name=str(payload.get("product_name") or ""),
                    batch_number=str(payload.get("batch_number") or ""),
                    expiry_date=str(payload.get("expiry_date") or ""),
                    qty=float(payload.get("qty") or 0.0),
                    reason=str(payload.get("reason") or "Expired"),
                    attachment_b64=str(payload.get("attachment_b64") or ""),
                    notes=str(payload.get("notes") or ""),
                    snapshot_key=str(payload.get("snapshot_key") or eff_snap),
                    acting_user_id=uid,
                )
                entity_id = str(clid)

            elif etype == "message_log":
                ccode = str(payload.get("customer_code") or "").strip()
                msg_text = str(payload.get("message_text") or "").strip()
                if not ccode or not msg_text:
                    raise ValueError("customer_code and message_text are required.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                mid = record_message_dispatch(
                    con,
                    customer_code=ccode,
                    customer_name=str(payload.get("customer_name") or ""),
                    recipient_phone=str(payload.get("recipient_phone") or ""),
                    segment=str(payload.get("segment") or ""),
                    campaign_type=str(payload.get("campaign_type") or "Offer Scheme"),
                    template_name=str(payload.get("template_name") or ""),
                    message_text=msg_text,
                    channel=str(payload.get("channel") or "WhatsApp Mobile"),
                    status=str(payload.get("status") or "Sent"),
                    dispatched_by=uname,
                    snapshot_key=eff_snap,
                    client_uuid=cid,
                )
                entity_id = str(mid)

            elif etype == "store_gps":
                ccode = str(payload.get("customer_code") or "").strip()
                if not ccode:
                    raise ValueError("customer_code is required for store_gps.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                lat = float(payload.get("store_lat") or 0.0)
                lng = float(payload.get("store_lng") or 0.0)
                if lat == 0.0 or lng == 0.0 or not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
                    raise ValueError("Valid non-zero store_lat and store_lng are required.")
                rad = int(payload.get("geofence_radius_m") or 150)
                save_store_geocoords(
                    con,
                    customer_code=ccode,
                    store_lat=lat,
                    store_lng=lng,
                    geofence_radius_m=rad,
                    acting_user_id=uid,
                )
                entity_id = ccode

            elif etype == "reward_deliver":
                ccode = str(payload.get("customer_code") or "").strip()
                tier_l = int(payload.get("tier_lacs") or 0)
                if not ccode or tier_l < 1 or tier_l > 20:
                    raise ValueError("Valid customer_code and tier_lacs (1-20) are required.")
                if allowed_codes is not None and ccode.upper() not in allowed_codes:
                    raise PermissionError(f"Customer '{ccode}' is outside your assigned territory scope.")
                did = record_reward_delivery(
                    con,
                    customer_code=ccode,
                    customer_name=str(payload.get("customer_name") or ccode),
                    tier_lacs=tier_l,
                    gift_label=str(payload.get("gift_label") or f"Tier {tier_l} (₹{tier_l}L) Gift"),
                    delivered_by=uname,
                    notes=str(payload.get("notes") or "Delivered via Mobile Companion"),
                    client_uuid=cid,
                    acting_user_id=uid,
                )
                entity_id = str(did)

            else:
                raise ValueError(f"Unsupported sync entity_type: {etype}")

            con.execute(
                """INSERT INTO mobile_sync_log
                   (client_uuid, user_id, username, entity_type, entity_id, payload_json, synced_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    cid,
                    uid,
                    uname,
                    etype,
                    entity_id,
                    json.dumps(payload, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            con.commit()
            applied += 1
            results.append(
                {
                    "client_uuid": cid,
                    "status": "synced",
                    "entity_type": etype,
                    "entity_id": entity_id,
                }
            )
        except Exception as exc:
            rejected += 1
            results.append({"client_uuid": cid, "status": "rejected", "error": str(exc)})

    return {
        "applied": applied,
        "duplicates": duplicates,
        "rejected": rejected,
        "results": results,
    }


def get_single_party_ledger(
    con: sqlite3.Connection,
    *,
    user: dict,
    account_code: str,
    snapshot_key: str | None = None,
    cfg: dict | None = None,
) -> dict[str, Any] | None:
    """Return full uncapped party ledger details (all open bills) with Sales Rep RBAC enforcement."""
    ac_u = str(account_code or "").strip().upper()
    if not ac_u:
        return None
    is_rep_only = str(user.get("role", "")) == "Sales Representative"
    if is_rep_only:
        allowed_codes = get_rep_assigned_customer_codes(con, user)
        if ac_u not in allowed_codes:
            raise PermissionError(f"Party '{account_code}' is outside your assigned territory scope.")

    fin_runs = load_financial_reconciliation_runs(con)
    latest_fin_id = int(fin_runs.iloc[0]["run_id"]) if not fin_runs.empty else None
    payload = build_mobile_bootstrap_payload(
        con, user=user, snapshot_key=snapshot_key, cfg=cfg
    )
    matched = next(
        (
            l
            for l in payload.get("party_ledgers", [])
            if str(l.get("account_code") or "").strip().upper() == ac_u
        ),
        None,
    )
    if matched is None:
        return None

    if latest_fin_id is not None:
        fin_open = load_financial_open_items(con, latest_fin_id)
        if not fin_open.empty:
            sub_bills = fin_open[
                (fin_open["account_code"].astype(str).str.strip().str.upper() == ac_u)
                & (fin_open["outstanding_balance"].fillna(0.0) != 0.0)
                & (fin_open["item_classification"] != "Quarantined")
            ]
            matched["open_bills"] = [
                {
                    "vcn": str(br.get("vcn") or ""),
                    "voucher": str(br.get("voucher") or ""),
                    "invtype": str(br.get("invtype") or ""),
                    "invoice_date": str(br.get("invoice_date") or ""),
                    "due_date": str(br.get("due_date") or ""),
                    "original_amount": round(float(br.get("original_amount") or 0.0), 2),
                    "outstanding_balance": round(float(br.get("outstanding_balance") or 0.0), 2),
                    "overdue_days": int(br.get("overdue_days") or 0),
                    "ageing_bucket": str(br.get("ageing_bucket") or ""),
                }
                for _, br in sub_bills.iterrows()
            ]
            matched["total_open_bills"] = len(matched["open_bills"])
    return matched


def search_mobile_catalog(
    con: sqlite3.Connection,
    *,
    query: str = "",
    limit: int = 100,
    snapshot_key: str | None = None,
    archive_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Search commercial SKU catalog for mobile on-demand lookup."""
    snaps = load_snapshots(con)
    if snaps.empty:
        return []
    if snapshot_key and snapshot_key in set(snaps["snapshot_key"]):
        sel = snaps[snaps["snapshot_key"] == snapshot_key].iloc[0]
    else:
        sel = snaps.iloc[0]
    key = str(sel["snapshot_key"])
    eff_arch = archive_dir or get_app_paths()["archive_dir"]
    ensure_commercial_catalog(con, eff_arch, sel)
    df = load_commercial_catalog(con, key, search=query, limit=limit)
    if df.empty:
        return []
    return json.loads(df.to_json(orient="records"))

"""Sales representative & territory quota targets and mdis.FINAL attainment tracking."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pandas as pd

from core.auth import require_permission
from core.database import log_audit_event

TARGET_SCOPES = ("Representative", "Territory")
TARGET_PERIOD_TYPES = ("Monthly", "Quarterly")


def _normalize_period_label(period_type: str, period_label: str) -> str:
    clean = str(period_label or "").strip().upper()
    if period_type == "Quarterly" and len(clean) == 6 and clean[:4].isdigit() and clean[4] == "Q" and clean[5] in "1234":
        return f"{clean[:4]}-Q{clean[5]}"
    return clean


def upsert_sales_target(
    con: sqlite3.Connection,
    *,
    target_scope: str,
    scope_value: str,
    period_type: str,
    period_label: str,
    target_sales: float,
    target_visits: int = 0,
    notes: str = "",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Create or update a sales & visit target for a representative or territory."""
    acting_user = require_permission(con, acting_user_id, "manage_targets")
    eff_actor = (actor or acting_user["username"]).strip()

    if target_scope not in TARGET_SCOPES:
        raise ValueError(f"target_scope must be one of {TARGET_SCOPES}.")
    if period_type not in TARGET_PERIOD_TYPES:
        raise ValueError(f"period_type must be one of {TARGET_PERIOD_TYPES}.")
    clean_val = str(scope_value or "").strip()
    clean_period = _normalize_period_label(period_type, period_label)
    if not clean_val:
        raise ValueError("Target scope value (representative or territory name) is required.")
    if not clean_period:
        raise ValueError("Period label (e.g. 2026-10 or 2026-Q3) is required.")
    if float(target_sales) <= 0:
        raise ValueError("Target sales (₹) must be positive.")

    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO sales_targets
           (target_scope, scope_value, period_type, period_label, target_sales,
            target_visits, notes, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(target_scope, scope_value, period_type, period_label) DO UPDATE SET
               target_sales = excluded.target_sales,
               target_visits = excluded.target_visits,
               notes = excluded.notes,
               updated_at = excluded.updated_at""",
        (
            target_scope,
            clean_val,
            period_type,
            clean_period,
            float(target_sales),
            max(0, int(target_visits)),
            notes.strip(),
            eff_actor,
            now,
            now,
        ),
    )
    row = con.execute(
        """SELECT target_id FROM sales_targets
           WHERE target_scope=? AND scope_value=? AND period_type=? AND period_label=?""",
        (target_scope, clean_val, period_type, clean_period),
    ).fetchone()
    tid = int(row[0])
    log_audit_event(
        con,
        actor=eff_actor,
        action="sales_target_saved",
        entity_type="sales_target",
        entity_id=str(tid),
        details={
            "scope": target_scope,
            "value": clean_val,
            "period": clean_period,
            "target_sales": float(target_sales),
        },
    )
    con.commit()
    return tid


def delete_sales_target(
    con: sqlite3.Connection,
    target_id: int,
    *,
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> None:
    """Delete an existing sales target record."""
    acting_user = require_permission(con, acting_user_id, "manage_targets")
    eff_actor = (actor or acting_user["username"]).strip()
    con.execute("DELETE FROM sales_targets WHERE target_id=?", (int(target_id),))
    log_audit_event(
        con,
        actor=eff_actor,
        action="sales_target_deleted",
        entity_type="sales_target",
        entity_id=str(target_id),
    )
    con.commit()


def load_sales_targets(con: sqlite3.Connection) -> pd.DataFrame:
    """Load all persisted sales targets ordered newest first."""
    return pd.read_sql_query(
        """SELECT target_id, target_scope, scope_value, period_type, period_label,
                  target_sales, target_visits, notes, created_by, updated_at
           FROM sales_targets
           ORDER BY period_label DESC, target_scope, scope_value""",
        con,
    )


def compute_target_attainment(
    targets_df: pd.DataFrame,
    invdf: pd.DataFrame,
    assignments_df: pd.DataFrame,
    visits_df: pd.DataFrame,
    cust_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Evaluate target attainment against validated mdis.FINAL invoices attributed strictly via
    customer_assignments (or customer location for Territory targets when unassigned) and field_visits.
    """
    cols = [
        "target_id",
        "target_scope",
        "scope_value",
        "period_type",
        "period_label",
        "assigned_customers",
        "target_sales",
        "actual_sales_final",
        "variance_sales",
        "attainment_pct",
        "target_visits",
        "completed_visits",
        "visit_attainment_pct",
        "status_band",
    ]
    if targets_df is None or targets_df.empty:
        return pd.DataFrame(columns=cols)

    rep_map: dict[str, str] = {}
    terr_map: dict[str, str] = {}
    if cust_df is not None and not cust_df.empty:
        for _, cr in cust_df.iterrows():
            loc = str(cr.get("location", "") or "").strip()
            if loc:
                terr_map[str(cr["code"])] = loc
    if assignments_df is not None and not assignments_df.empty:
        for _, ar in assignments_df.iterrows():
            cc = str(ar["customer_code"])
            rep = str(ar.get("assigned_rep", "") or "").strip()
            terr = str(ar.get("territory", "") or "").strip()
            if rep:
                rep_map[cc] = rep
            if terr:
                terr_map[cc] = terr

    inv = invdf.copy() if invdf is not None and not invdf.empty else pd.DataFrame()
    if not inv.empty:
        inv["inv_dt"] = pd.to_datetime(inv["invoice_date"], errors="coerce")
        inv = inv[inv["inv_dt"].notna()].copy()
        inv["month_label"] = inv["inv_dt"].dt.to_period("M").astype(str)
        inv["quarter_label"] = inv["inv_dt"].dt.year.astype(str) + "-Q" + inv["inv_dt"].dt.quarter.astype(str)
        inv["rep_owner"] = inv["customer_code"].map(rep_map).fillna("")
        inv["terr_owner"] = inv["customer_code"].map(terr_map).fillna("")

    vis = visits_df.copy() if visits_df is not None and not visits_df.empty else pd.DataFrame()
    if not vis.empty:
        vis["v_dt"] = pd.to_datetime(vis["visit_date"], errors="coerce")
        vis = vis[(vis["status"] == "Completed") & vis["v_dt"].notna()].copy()
        vis["month_label"] = vis["v_dt"].dt.to_period("M").astype(str)
        vis["quarter_label"] = vis["v_dt"].dt.year.astype(str) + "-Q" + vis["v_dt"].dt.quarter.astype(str)

    rows: list[dict] = []
    for _, tr in targets_df.iterrows():
        scope = str(tr["target_scope"])
        val = str(tr["scope_value"]).strip()
        ptype = str(tr["period_type"])
        plabel = _normalize_period_label(ptype, str(tr["period_label"]))
        t_sales = float(tr["target_sales"])
        t_visits = int(tr.get("target_visits") or 0)

        pcol = "month_label" if ptype == "Monthly" else "quarter_label"
        owner_col = "rep_owner" if scope == "Representative" else "terr_owner"
        val_norm = val.lower()

        owner_dict = rep_map if scope == "Representative" else terr_map
        assigned_cnt = sum(1 for v in owner_dict.values() if v.strip().lower() == val_norm)

        actual_sales = 0.0
        if not inv.empty:
            sub_i = inv[
                (inv[pcol].str.upper() == plabel)
                & (inv[owner_col].fillna("").astype(str).str.strip().str.lower() == val_norm)
            ]
            actual_sales = float(sub_i["final_amount"].sum())

        completed_vis = 0
        if not vis.empty:
            v_col = "representative" if scope == "Representative" else "territory"
            sub_v = vis[
                (vis[pcol].str.upper() == plabel)
                & (vis[v_col].fillna("").astype(str).str.strip().str.lower() == val_norm)
            ]
            completed_vis = int(len(sub_v))

        att_pct = round(actual_sales / t_sales * 100.0, 1) if t_sales > 0 else 0.0
        vis_att = round(completed_vis / t_visits * 100.0, 1) if t_visits > 0 else None
        if att_pct >= 100.0:
            band = "Achieved"
        elif att_pct >= 80.0:
            band = "On pace / Near target"
        else:
            band = "Behind target"

        rows.append(
            {
                "target_id": int(tr["target_id"]),
                "target_scope": scope,
                "scope_value": val,
                "period_type": ptype,
                "period_label": plabel,
                "assigned_customers": assigned_cnt,
                "target_sales": round(t_sales, 2),
                "actual_sales_final": round(actual_sales, 2),
                "variance_sales": round(actual_sales - t_sales, 2),
                "attainment_pct": att_pct,
                "target_visits": t_visits,
                "completed_visits": completed_vis,
                "visit_attainment_pct": vis_att,
                "status_band": band,
            }
        )

    return pd.DataFrame(rows, columns=cols)

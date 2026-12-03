"""Mobile SKU Order Cart, Marg pro.csv scheme/free-goods calculator, credit guard & SO export."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from core.auth import require_permission
from core.financial_reconciliation import (
    load_financial_customer_metrics,
    load_financial_reconciliation_runs,
)


def calculate_scheme_free_qty(
    qty: float,
    deal_qty: float,
    free_qty: float,
    *,
    half_scheme: bool = False,
) -> float:
    """Compute eligible scheme free goods from pro.csv DEAL/FREE rules (supports half scheme)."""
    q = float(qty or 0.0)
    d = float(deal_qty or 0.0)
    f = float(free_qty or 0.0)
    if q <= 0.0 or d <= 0.0 or f <= 0.0:
        return 0.0
    full_slabs = math.floor(q / d)
    earned = full_slabs * f
    rem = q - (full_slabs * d)
    if half_scheme and rem + 1e-9 >= (d / 2.0):
        earned += round(f / 2.0, 2)
    return round(float(earned), 2)


def load_commercial_catalog(
    con: sqlite3.Connection,
    snapshot_key: str,
    *,
    search: str = "",
    limit: int = 800,
) -> pd.DataFrame:
    """Load Marg pro.csv commercial SKU catalog enriched with near-expiry flags."""
    if not snapshot_key:
        return pd.DataFrame()
    near_codes: set[str] = set()
    try:
        for (pc,) in con.execute(
            """SELECT DISTINCT product_code
               FROM inventory_batches
               WHERE snapshot_key=? AND COALESCE(quantity, 0) > 0
                 AND expiry_bucket IN ('0-30 days', '31-60 days', '61-90 days')""",
            (snapshot_key,),
        ).fetchall():
            near_codes.add(str(pc or "").strip())
    except Exception:
        pass

    q = search.strip()
    if q:
        like = f"%{q}%"
        df = pd.read_sql_query(
            """SELECT product_code, product_name, packing, unit, mrp, rate_ptr, prate,
                      deal_qty, free_qty, half_scheme, gcode, balance_qty, free_balance_qty
               FROM product_commercial_catalog
               WHERE snapshot_key=?
                 AND (product_code LIKE ? OR product_name LIKE ? OR gcode LIKE ?)
               ORDER BY CASE WHEN balance_qty > 0 THEN 0 ELSE 1 END ASC,
                        CASE WHEN deal_qty > 0 AND free_qty > 0 THEN 0 ELSE 1 END ASC,
                        product_name ASC
               LIMIT ?""",
            con,
            params=(snapshot_key, like, like, like, int(limit)),
        )
    else:
        df = pd.read_sql_query(
            """SELECT product_code, product_name, packing, unit, mrp, rate_ptr, prate,
                      deal_qty, free_qty, half_scheme, gcode, balance_qty, free_balance_qty
               FROM product_commercial_catalog
               WHERE snapshot_key=?
               ORDER BY CASE WHEN balance_qty > 0 THEN 0 ELSE 1 END ASC,
                        CASE WHEN deal_qty > 0 AND free_qty > 0 THEN 0 ELSE 1 END ASC,
                        product_name ASC
               LIMIT ?""",
            con,
            params=(snapshot_key, int(limit)),
        )
    if not df.empty:
        df["is_near_expiry"] = df["product_code"].astype(str).isin(near_codes).astype(int)
        df["scheme_label"] = df.apply(
            lambda r: (
                f"{int(r['deal_qty']) if float(r['deal_qty']).is_integer() else r['deal_qty']}+"
                f"{int(r['free_qty']) if float(r['free_qty']).is_integer() else r['free_qty']}"
                + (" (½ OK)" if int(r["half_scheme"] or 0) == 1 else "")
            )
            if float(r["deal_qty"] or 0) > 0 and float(r["free_qty"] or 0) > 0
            else "",
            axis=1,
        )
    return df


def evaluate_party_credit_guard(
    con: sqlite3.Connection,
    customer_code: str,
    *,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Inspect latest verified accounting reconciliation metrics for order-time credit warnings."""
    ac_u = str(customer_code or "").strip().upper()
    default_res = {
        "warning_level": "none",
        "reason": "",
        "reconciliation_status": "Unavailable",
        "ledger_closing": 0.0,
        "credit_limit": 0.0,
        "utilization_pct": 0.0,
        "bucket_90_plus": 0.0,
        "financial_risk_band": "Scoring Disabled",
    }
    if not ac_u:
        return default_res

    runs = load_financial_reconciliation_runs(con)
    if runs.empty:
        return default_res
    rid = int(runs.iloc[0]["run_id"])
    fmetrics = load_financial_customer_metrics(con, rid)
    if fmetrics.empty:
        return default_res
    sub = fmetrics[fmetrics["account_code"].astype(str).str.strip().str.upper() == ac_u]
    if sub.empty:
        return default_res
    r = sub.iloc[0]
    rec_st = str(r.get("reconciliation_status") or "Unavailable")
    if rec_st != "Reconciled":
        default_res["reconciliation_status"] = rec_st
        return default_res

    fops = (cfg or {}).get("field_ops", {})
    warn_util = float(fops.get("warn_credit_utilization_pct", 85.0))
    closing = float(r.get("ledger_closing") or 0.0)
    climit = float(r.get("credit_limit") or 0.0)
    util = float(r.get("credit_utilization_pct") or 0.0) if climit > 0 else 0.0
    b90 = float(r.get("bucket_90_plus") or 0.0)
    rband = str(r.get("financial_risk_band") or "")

    reasons: list[str] = []
    level = "none"
    if b90 > 0:
        level = "critical" if b90 >= 25000.0 or rband in ("Critical", "High") else "warning"
        reasons.append(f"90+d overdue: INR {b90:,.0f}")
    if climit > 0 and util >= warn_util:
        if util >= 100.0 or rband == "Critical":
            level = "critical"
        elif level == "none":
            level = "warning"
        reasons.append(f"Credit limit {util:.0f}% used (INR {closing:,.0f} / {climit:,.0f})")

    return {
        "warning_level": level,
        "reason": " · ".join(reasons),
        "reconciliation_status": rec_st,
        "ledger_closing": round(closing, 2),
        "credit_limit": round(climit, 2),
        "utilization_pct": round(util, 1),
        "bucket_90_plus": round(b90, 2),
        "financial_risk_band": rband,
    }


def save_mobile_order(
    con: sqlite3.Connection,
    *,
    client_uuid: str | None = None,
    order_date: str,
    customer_code: str,
    customer_name: str = "",
    associate_name: str,
    ticket_id: int | None = None,
    visit_id: int | None = None,
    lines: list[dict[str, Any]],
    notes: str = "",
    snapshot_key: str = "",
    acting_user_id: int | None = None,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Persist an offline/online mobile SKU order with server-verified scheme free-qty calculations."""
    require_permission(con, acting_user_id, "manage_field_visits")
    clean_uuid = str(client_uuid or "").strip() or None
    if clean_uuid:
        existing = con.execute(
            "SELECT order_id, estimated_net, total_free_qty FROM mobile_orders WHERE client_uuid=?",
            (clean_uuid,),
        ).fetchone()
        if existing:
            return {
                "order_id": int(existing[0]),
                "estimated_net": float(existing[1]),
                "total_free_qty": float(existing[2]),
                "duplicate": True,
            }

    if not lines:
        raise ValueError("Order cart cannot be empty.")

    ccode = customer_code.strip()
    if not ccode:
        raise ValueError("customer_code is required.")
    cname = customer_name.strip() or ccode
    if cname == ccode:
        crow = con.execute(
            "SELECT customer_name FROM customers WHERE UPPER(code)=UPPER(?) ORDER BY rowid DESC LIMIT 1",
            (ccode,),
        ).fetchone()
        if crow:
            cname = str(crow[0])

    guard = evaluate_party_credit_guard(con, ccode, cfg=cfg)
    if (cfg or {}).get("field_ops", {}).get("block_orders_on_critical_credit", False) and guard["warning_level"] == "critical":
        raise PermissionError(f"Order blocked by Credit Guard for {cname}: {guard['reason']}")

    cat_map: dict[str, dict[str, Any]] = {}
    if snapshot_key:
        for r in con.execute(
            """SELECT product_code, product_name, mrp, rate_ptr, deal_qty, free_qty, half_scheme
               FROM product_commercial_catalog WHERE snapshot_key=?""",
            (snapshot_key,),
        ).fetchall():
            cat_map[str(r[0]).strip().upper()] = {
                "product_name": str(r[1]),
                "mrp": float(r[2] or 0.0),
                "rate_ptr": float(r[3] or 0.0),
                "deal_qty": float(r[4] or 0.0),
                "free_qty": float(r[5] or 0.0),
                "half_scheme": bool(int(r[6] or 0)),
            }

    normalized_lines: list[dict[str, Any]] = []
    gross_amt = 0.0
    net_amt = 0.0
    tot_free = 0.0
    for item in lines:
        pcode = str(item.get("product_code") or "").strip()
        qty = float(item.get("qty") or 0.0)
        if not pcode or qty <= 0.0:
            continue
        cat = cat_map.get(pcode.upper(), {})
        pname = str(cat.get("product_name") or item.get("product_name") or pcode)
        rate_ptr = float(cat.get("rate_ptr") if cat.get("rate_ptr") else (item.get("rate_ptr") or 0.0))
        mrp = float(cat.get("mrp") if cat.get("mrp") else (item.get("mrp") or rate_ptr))
        deal_qty = float(cat.get("deal_qty") if cat else (item.get("deal_qty") or 0.0))
        free_base = float(cat.get("free_qty") if cat else (item.get("free_qty") or 0.0))
        half_sch = bool(cat.get("half_scheme")) if cat else bool(item.get("half_scheme", False))
        free_qty = (
            calculate_scheme_free_qty(qty, deal_qty, free_base, half_scheme=half_sch)
            if deal_qty > 0 and free_base > 0
            else float(item.get("free_qty") or 0.0)
        )
        line_net = round(qty * rate_ptr, 2)
        line_gross = round((qty + free_qty) * rate_ptr, 2) if rate_ptr > 0 else line_net
        gross_amt += line_gross
        net_amt += line_net
        tot_free += free_qty
        normalized_lines.append(
            {
                "product_code": pcode,
                "product_name": pname,
                "qty": qty,
                "free_qty": free_qty,
                "rate_ptr": rate_ptr,
                "mrp": mrp,
                "line_total": line_net,
                "is_near_expiry": 1 if item.get("is_near_expiry") else 0,
            }
        )

    if not normalized_lines:
        raise ValueError("At least one positive-quantity SKU line is required.")

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO mobile_orders
           (client_uuid, order_date, customer_code, customer_name, associate_name, ticket_id, visit_id,
            gross_amount, estimated_net, total_free_qty, status, notes, snapshot_key, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Submitted', ?, ?, ?)""",
        (
            clean_uuid,
            str(order_date or now[:10])[:10],
            ccode,
            cname,
            associate_name.strip(),
            int(ticket_id) if ticket_id else None,
            int(visit_id) if visit_id else None,
            round(gross_amt, 2),
            round(net_amt, 2),
            round(tot_free, 2),
            notes.strip(),
            snapshot_key.strip(),
            now,
        ),
    )
    order_id = int(cur.lastrowid)
    con.executemany(
        """INSERT INTO mobile_order_lines
           (order_id, product_code, product_name, qty, free_qty, rate_ptr, mrp, line_total, is_near_expiry)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                order_id,
                ln["product_code"],
                ln["product_name"],
                ln["qty"],
                ln["free_qty"],
                ln["rate_ptr"],
                ln["mrp"],
                ln["line_total"],
                ln["is_near_expiry"],
            )
            for ln in normalized_lines
        ],
    )
    con.commit()
    return {
        "order_id": order_id,
        "estimated_net": round(net_amt, 2),
        "total_free_qty": round(tot_free, 2),
        "line_count": len(normalized_lines),
        "credit_guard": guard,
        "duplicate": False,
    }


def load_mobile_orders(
    con: sqlite3.Connection,
    *,
    associate_filter: set[str] | None = None,
    status_filter: tuple[str, ...] | None = None,
    limit: int = 200,
) -> pd.DataFrame:
    """Load captured mobile SKU orders ordered newest first."""
    df = pd.read_sql_query(
        """SELECT order_id, order_date, customer_code, customer_name, associate_name,
                  ticket_id, visit_id, gross_amount, estimated_net, total_free_qty,
                  status, notes, created_at, exported_at
           FROM mobile_orders
           ORDER BY order_id DESC
           LIMIT ?""",
        con,
        params=(int(limit),),
    )
    if df.empty:
        return df
    if associate_filter:
        low = {a.strip().lower() for a in associate_filter if a.strip()}
        df = df[df["associate_name"].fillna("").astype(str).str.strip().str.lower().isin(low)].copy()
    if status_filter:
        df = df[df["status"].isin(status_filter)].copy()
    return df


def build_marg_order_export_df(con: sqlite3.Connection, order_ids: list[int] | None = None) -> pd.DataFrame:
    """Build flat Marg ERP9-importable Sales Order export DataFrame across order lines."""
    if order_ids:
        placeholders = ",".join("?" for _ in order_ids)
        sql = f"""
            SELECT o.order_id, o.order_date, o.customer_code AS party_code, o.customer_name AS party_name,
                   o.associate_name, l.product_code, l.product_name, l.qty, l.free_qty,
                   l.rate_ptr, l.mrp, l.line_total, o.status, o.notes
            FROM mobile_orders o
            JOIN mobile_order_lines l ON l.order_id = o.order_id
            WHERE o.order_id IN ({placeholders})
            ORDER BY o.order_id DESC, l.line_id ASC
        """
        return pd.read_sql_query(sql, con, params=[int(x) for x in order_ids])
    return pd.read_sql_query(
        """SELECT o.order_id, o.order_date, o.customer_code AS party_code, o.customer_name AS party_name,
                  o.associate_name, l.product_code, l.product_name, l.qty, l.free_qty,
                  l.rate_ptr, l.mrp, l.line_total, o.status, o.notes
           FROM mobile_orders o
           JOIN mobile_order_lines l ON l.order_id = o.order_id
           ORDER BY o.order_id DESC, l.line_id ASC""",
        con,
    )


def mark_mobile_orders_exported(
    con: sqlite3.Connection,
    order_ids: list[int],
    *,
    status: str = "Exported to Marg",
    acting_user_id: int | None = None,
) -> int:
    """Update mobile order status cleanly after office billing export."""
    require_permission(con, acting_user_id, "manage_field_visits")
    if not order_ids:
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    placeholders = ",".join("?" for _ in order_ids)
    cur = con.execute(
        f"UPDATE mobile_orders SET status=?, exported_at=? WHERE order_id IN ({placeholders})",
        [status, now] + [int(x) for x in order_ids],
    )
    con.commit()
    return int(cur.rowcount or 0)

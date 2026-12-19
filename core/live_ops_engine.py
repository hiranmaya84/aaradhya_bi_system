"""Live Ops Dead-Stock Liquidation Engine (>90d stuck inventory -> customer-specific selling strategies -> rep auto-assignment)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from core.action_engine import record_action_if_missing
from core.database import load_customers
from core.inventory_intelligence import load_company_product_catalog, load_inventory_batches, load_inventory_products
from core.mr_intelligence import get_scheme_eligibility_config, is_product_scheme_eligible


def _ensure_live_ops_tables(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS live_ops_plans (
            plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_key TEXT UNIQUE NOT NULL,
            snapshot_key TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            trigger_mode TEXT NOT NULL DEFAULT 'Manual Run',
            showcase_date TEXT NOT NULL,
            execution_start_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Ready for Saturday Showcase',
            stuck_sku_count INTEGER NOT NULL DEFAULT 0,
            total_stuck_value REAL NOT NULL DEFAULT 0.0,
            mapped_items_count INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_at TEXT NOT NULL DEFAULT ''
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS live_ops_plan_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            product_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            company TEXT NOT NULL,
            closing_qty REAL NOT NULL,
            stock_value REAL NOT NULL,
            days_stuck INTEGER NOT NULL,
            expiry_bucket TEXT NOT NULL DEFAULT '',
            customer_code TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            assigned_rep TEXT NOT NULL DEFAULT '',
            customer_persona TEXT NOT NULL DEFAULT '',
            payment_cycle_profile TEXT NOT NULL DEFAULT '',
            purchase_affinity TEXT NOT NULL DEFAULT '',
            selling_strategy TEXT NOT NULL,
            scheme_eligible INTEGER NOT NULL DEFAULT 1,
            recommended_qty REAL NOT NULL DEFAULT 0.0,
            target_value REAL NOT NULL DEFAULT 0.0,
            assigned_action_id INTEGER,
            FOREIGN KEY(plan_id) REFERENCES live_ops_plans(plan_id) ON DELETE CASCADE
        )"""
    )


def _upcoming_saturday_and_monday(ref_dt: datetime) -> tuple[str, str]:
    wd = ref_dt.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
    days_to_sat = (5 - wd) % 7
    sat = (ref_dt + timedelta(days=days_to_sat)).strftime("%Y-%m-%d")
    days_to_mon = (7 - wd) % 7
    if days_to_mon == 0 and wd in (5, 6):
        days_to_mon = (7 - wd)
    elif days_to_mon == 0:
        days_to_mon = 7
    mon = (ref_dt + timedelta(days=days_to_mon)).strftime("%Y-%m-%d")
    return sat, mon


def _iso_week_key(ref_dt: datetime) -> str:
    iso = ref_dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def generate_live_ops_dead_stock_plan(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    archive_dir: Path | None = None,
    now_dt: datetime | None = None,
    trigger_mode: str = "Manual Run",
    min_days_stuck: int = 90,
    max_skus: int = 60,
    customers_per_sku: int = 2,
) -> dict[str, Any]:
    """Analyze inventory stuck >90 days, customer purchase patterns, and payment cycles to build a weekly Live Ops plan."""
    _ensure_live_ops_tables(con)
    ref_dt = now_dt or datetime.now()
    week_key = _iso_week_key(ref_dt)
    showcase_date, exec_monday = _upcoming_saturday_and_monday(ref_dt)

    prods = load_inventory_products(con, snapshot_key)
    if prods.empty:
        return {"ok": False, "reason": "No inventory products available in snapshot."}

    snap_row = con.execute("SELECT cutoff_date FROM snapshots WHERE snapshot_key=?", (snapshot_key,)).fetchone()
    cutoff_dt = pd.to_datetime(snap_row[0] if snap_row else ref_dt.strftime("%Y-%m-%d"), errors="coerce")
    if pd.isna(cutoff_dt):
        cutoff_dt = pd.Timestamp(ref_dt.date())

    # Last sale date per product_code from invoice_lines
    last_sale_map: dict[str, pd.Timestamp] = {}
    try:
        for pcode, max_dt in con.execute(
            """SELECT TRIM(product_code), MAX(invoice_date)
               FROM invoice_lines
               WHERE snapshot_key=?
               GROUP BY TRIM(product_code)""",
            (snapshot_key,),
        ).fetchall():
            dt = pd.to_datetime(max_dt, errors="coerce")
            if pcode and pd.notna(dt):
                last_sale_map[str(pcode).strip().upper()] = dt
    except sqlite3.Error:
        pass

    # Catalog & company resolution
    cat_df = load_company_product_catalog(con, snapshot_key, archive_dir=archive_dir)
    comp_by_code: dict[str, str] = {}
    ptr_by_code: dict[str, float] = {}
    if not cat_df.empty:
        for _, r in cat_df.iterrows():
            pc = str(r.get("product_code") or "").strip().upper()
            comp_by_code[pc] = str(r.get("company") or "UNASSIGNED")
            ptr_by_code[pc] = float(r.get("rate_ptr") or 0.0)

    # Expiry bucket map (worst/nearest bucket per product)
    exp_df = load_inventory_batches(con, snapshot_key)
    exp_by_code: dict[str, str] = {}
    if not exp_df.empty:
        priority_ord = {"Expired": 0, "0-30 days": 1, "31-60 days": 2, "61-90 days": 3}
        for _, r in exp_df.iterrows():
            if float(r.get("quantity") or 0.0) <= 0:
                continue
            pc = str(r.get("product_code") or "").strip().upper()
            b = str(r.get("expiry_bucket") or "")
            if b in priority_ord:
                prev = exp_by_code.get(pc)
                if prev is None or priority_ord[b] < priority_ord.get(prev, 99):
                    exp_by_code[pc] = b

    # Identify stuck > 90 days SKUs
    stuck_rows: list[dict[str, Any]] = []
    for _, r in prods.iterrows():
        closing = float(r.get("closing_qty") or 0.0)
        if closing <= 0:
            continue
        pc = str(r.get("product_code") or "").strip()
        pc_u = pc.upper()
        pname = str(r.get("product_name") or pc)
        cov_days = float(r.get("stock_coverage_days") or 0.0) if pd.notna(r.get("stock_coverage_days")) else 0.0
        sales_90d = float(r.get("sales_qty_90d") or 0.0)
        mclass = str(r.get("movement_class") or "")
        ls_dt = last_sale_map.get(pc_u)
        if ls_dt is not None:
            days_since_sale = int(max(0, (cutoff_dt - ls_dt).days))
        elif sales_90d > 0:
            days_since_sale = 0
        else:
            days_since_sale = 999
        days_stuck = max(days_since_sale, int(cov_days))
        if mclass in ("Dead / Non-moving", "Slow moving") or days_stuck > min_days_stuck:
            effective_stuck = max(days_stuck, min_days_stuck + 1)
            s_val = float(r.get("stock_value") or 0.0)
            if s_val <= 0:
                s_val = closing * ptr_by_code.get(pc_u, 0.0)
            stuck_rows.append(
                {
                    "product_code": pc,
                    "product_name": pname,
                    "company": comp_by_code.get(pc_u, str(r.get("category") or "UNASSIGNED")),
                    "closing_qty": round(closing, 2),
                    "stock_value": round(s_val, 2),
                    "days_stuck": effective_stuck,
                    "expiry_bucket": exp_by_code.get(pc_u, ""),
                }
            )

    stuck_rows.sort(key=lambda x: (-x["stock_value"], -x["days_stuck"]))
    stuck_rows = stuck_rows[:max_skus]

    # Customer profiles: sales, assigned_rep, payment cycle (financial_customer_metrics)
    cust_df = load_customers(con, snapshot_key)
    if cust_df.empty:
        cust_df = pd.read_sql_query(
            "SELECT code, customer_name, 0.0 AS total_sales, 0 AS days_since, 'Regular' AS segment FROM customers WHERE snapshot_key=?",
            con,
            params=(snapshot_key,),
        )
    rep_map: dict[str, str] = {}
    try:
        for cc, rep in con.execute(
            "SELECT UPPER(TRIM(customer_code)), COALESCE(assigned_rep, '') FROM customer_assignments"
        ).fetchall():
            if cc and str(rep or "").strip():
                rep_map[str(cc)] = str(rep).strip()
    except sqlite3.Error:
        pass

    fin_map: dict[str, dict[str, Any]] = {}
    try:
        run_row = con.execute(
            "SELECT run_id FROM financial_reconciliation_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        if run_row:
            for cc, ov, b90, rband, adays in con.execute(
                """SELECT UPPER(TRIM(account_code)), COALESCE(open_bill_outstanding, 0.0),
                          COALESCE(bucket_90_plus, 0.0), COALESCE(financial_risk_band, ''),
                          COALESCE(avg_days_to_pay, 0.0)
                   FROM financial_customer_metrics WHERE run_id=?""",
                (int(run_row[0]),),
            ).fetchall():
                fin_map[str(cc)] = {
                    "overdue": float(ov or 0.0),
                    "b90": float(b90 or 0.0),
                    "risk": str(rband or ""),
                    "avg_days": float(adays or 0.0),
                }
    except sqlite3.Error:
        pass

    # Product -> customer purchase affinity from invoice_lines
    prod_cust_sales: dict[str, dict[str, float]] = {}
    comp_cust_sales: dict[str, dict[str, float]] = {}
    try:
        for cc, pc, amt in con.execute(
            """SELECT UPPER(TRIM(customer_code)), UPPER(TRIM(product_code)), SUM(line_amount)
               FROM invoice_lines
               WHERE snapshot_key=?
               GROUP BY UPPER(TRIM(customer_code)), UPPER(TRIM(product_code))""",
            (snapshot_key,),
        ).fetchall():
            c_u, p_u = str(cc or ""), str(pc or "")
            val = float(amt or 0.0)
            if c_u and p_u and val > 0:
                prod_cust_sales.setdefault(p_u, {})[c_u] = val
                comp = comp_by_code.get(p_u, "UNASSIGNED").upper()
                comp_cust_sales.setdefault(comp, {})[c_u] = comp_cust_sales.get(comp, {}).get(c_u, 0.0) + val
    except sqlite3.Error:
        pass

    cust_info: dict[str, dict[str, Any]] = {}
    for _, cr in cust_df.iterrows():
        cc = str(cr["code"] or "").strip().upper()
        fin = fin_map.get(cc, {"overdue": 0.0, "b90": 0.0, "risk": "", "avg_days": 0.0})
        ov = fin["overdue"]
        b90 = fin["b90"]
        risk = fin["risk"]
        adays = fin.get("avg_days", 0.0)
        days_lbl = f", ~{int(round(adays))}d pay cycle" if adays > 0 else ""
        if b90 > 0 or risk in ("High", "Critical"):
            pay_prof = f"Slow / High Overdue (90+d: ₹{b90:,.0f}{days_lbl})"
        elif ov > 0:
            pay_prof = f"Moderate Cycle (Open: ₹{ov:,.0f}{days_lbl})"
        else:
            pay_prof = f"Fast Payer (Clean Ledger{days_lbl})"
        cust_info[cc] = {
            "customer_code": str(cr["code"] or "").strip(),
            "customer_name": str(cr["customer_name"] or cc),
            "total_sales": float(cr.get("total_sales") or 0.0),
            "days_since": int(cr.get("days_since") or 0),
            "segment": str(cr.get("segment") or "Regular"),
            "assigned_rep": rep_map.get(cc, "Unassigned"),
            "payment_profile": pay_prof,
            "is_high_risk": (b90 > 0 or risk in ("High", "Critical")),
        }

    scheme_cfg = get_scheme_eligibility_config(con)
    plan_items: list[dict[str, Any]] = []

    for sku in stuck_rows:
        pc_u = sku["product_code"].upper()
        comp_u = sku["company"].upper()
        eligible = is_product_scheme_eligible(sku["company"], sku["product_code"], sku["product_name"], scheme_cfg)

        sku_buyers = prod_cust_sales.get(pc_u, {})
        comp_buyers = comp_cust_sales.get(comp_u, {})

        scored: list[tuple[float, str, str]] = []
        for cc, cdata in cust_info.items():
            score = 0.0
            affinity = "Territory Growth Chemist"
            if cc in sku_buyers:
                score += 60.0 + min(30.0, sku_buyers[cc] / 1000.0)
                affinity = "Past Buyer of SKU"
            elif cc in comp_buyers:
                score += 35.0 + min(20.0, comp_buyers[cc] / 2000.0)
                affinity = f"Active Buyer of {sku['company']}"
            else:
                score += min(15.0, cdata["total_sales"] / 10000.0)

            if not cdata["is_high_risk"]:
                score += 20.0
            if cdata["days_since"] <= 45:
                score += 15.0
            if cdata["assigned_rep"] != "Unassigned":
                score += 5.0
            scored.append((score, cc, affinity))

        scored.sort(key=lambda x: -x[0])
        chosen = scored[:customers_per_sku] if scored else []
        if not chosen:
            continue

        share_qty = max(1.0, round(sku["closing_qty"] / len(chosen), 0))
        unit_val = (sku["stock_value"] / sku["closing_qty"]) if sku["closing_qty"] > 0 else 0.0

        for _, cc, affinity in chosen:
            cdata = cust_info[cc]
            if not eligible:
                strat = "Standard PTR Pitch / Stockist Return (No Scheme — Excluded Brand Policy)"
            elif cdata["is_high_risk"]:
                strat = "Cash/UPI Prompt-Pay Clearance: 5% Cash Discount or Overdue-Linked 10+1 (No Extra Credit)"
            elif sku["expiry_bucket"] in ("Expired", "0-30 days", "31-60 days", "61-90 days"):
                strat = f"Urgent Expiry Clearance ({sku['expiry_bucket']}): 10+3 Free Goods or 15% Off PTR"
            elif affinity == "Past Buyer of SKU":
                strat = "Loyalty Restock Offer: 10+2 Free Goods + Standard Payment Cycle"
            else:
                strat = "Cross-Sell Bundle / Half-Scheme Trial: 5+1 Starter Slab with Core Order"

            plan_items.append(
                {
                    "product_code": sku["product_code"],
                    "product_name": sku["product_name"],
                    "company": sku["company"],
                    "closing_qty": sku["closing_qty"],
                    "stock_value": sku["stock_value"],
                    "days_stuck": sku["days_stuck"],
                    "expiry_bucket": sku["expiry_bucket"],
                    "customer_code": cdata["customer_code"],
                    "customer_name": cdata["customer_name"],
                    "assigned_rep": cdata["assigned_rep"],
                    "customer_persona": cdata["segment"],
                    "payment_cycle_profile": cdata["payment_profile"],
                    "purchase_affinity": affinity,
                    "selling_strategy": strat,
                    "scheme_eligible": 1 if eligible else 0,
                    "recommended_qty": share_qty,
                    "target_value": round(share_qty * unit_val, 2),
                }
            )

    now_s = ref_dt.isoformat(timespec="seconds")
    tot_stuck_val = round(sum(s["stock_value"] for s in stuck_rows), 2)

    # Replace existing draft plan for same week_key (preserve if already Approved & Assigned unless forced)
    existing = con.execute("SELECT plan_id, status FROM live_ops_plans WHERE week_key=?", (week_key,)).fetchone()
    if existing:
        con.execute("DELETE FROM live_ops_plan_items WHERE plan_id=?", (int(existing[0]),))
        con.execute(
            """UPDATE live_ops_plans
               SET snapshot_key=?, generated_at=?, trigger_mode=?, showcase_date=?,
                   execution_start_date=?, status='Ready for Saturday Showcase',
                   stuck_sku_count=?, total_stuck_value=?, mapped_items_count=?,
                   approved_by='', approved_at=''
               WHERE plan_id=?""",
            (
                snapshot_key,
                now_s,
                trigger_mode,
                showcase_date,
                exec_monday,
                len(stuck_rows),
                tot_stuck_val,
                len(plan_items),
                int(existing[0]),
            ),
        )
        plan_id = int(existing[0])
    else:
        cur = con.execute(
            """INSERT INTO live_ops_plans(
                   week_key, snapshot_key, generated_at, trigger_mode, showcase_date,
                   execution_start_date, status, stuck_sku_count, total_stuck_value, mapped_items_count
               ) VALUES (?, ?, ?, ?, ?, ?, 'Ready for Saturday Showcase', ?, ?, ?)""",
            (
                week_key,
                snapshot_key,
                now_s,
                trigger_mode,
                showcase_date,
                exec_monday,
                len(stuck_rows),
                tot_stuck_val,
                len(plan_items),
            ),
        )
        plan_id = int(cur.lastrowid)

    for it in plan_items:
        con.execute(
            """INSERT INTO live_ops_plan_items(
                   plan_id, product_code, product_name, company, closing_qty, stock_value,
                   days_stuck, expiry_bucket, customer_code, customer_name, assigned_rep,
                   customer_persona, payment_cycle_profile, purchase_affinity, selling_strategy,
                   scheme_eligible, recommended_qty, target_value
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                plan_id,
                it["product_code"],
                it["product_name"],
                it["company"],
                it["closing_qty"],
                it["stock_value"],
                it["days_stuck"],
                it["expiry_bucket"],
                it["customer_code"],
                it["customer_name"],
                it["assigned_rep"],
                it["customer_persona"],
                it["payment_cycle_profile"],
                it["purchase_affinity"],
                it["selling_strategy"],
                it["scheme_eligible"],
                it["recommended_qty"],
                it["target_value"],
            ),
        )
    con.commit()
    return {
        "ok": True,
        "plan_id": plan_id,
        "week_key": week_key,
        "showcase_date": showcase_date,
        "execution_start_date": exec_monday,
        "stuck_sku_count": len(stuck_rows),
        "total_stuck_value": tot_stuck_val,
        "mapped_items_count": len(plan_items),
    }


def run_friday_live_ops_loop(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    archive_dir: Path | None = None,
    now_dt: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run Dead-Stock Live Ops loop every Friday >= 18:00 (or when forced) to prepare Saturday showcase."""
    _ensure_live_ops_tables(con)
    ref_dt = now_dt or datetime.now()
    week_key = _iso_week_key(ref_dt)
    if not force:
        if ref_dt.weekday() != 4 or ref_dt.hour < 18:
            return {"ran": False, "reason": "Scheduled for Friday evening (>= 18:00)."}
        if con.execute("SELECT 1 FROM live_ops_plans WHERE week_key=?", (week_key,)).fetchone():
            return {"ran": False, "reason": f"Plan {week_key} already generated."}

    res = generate_live_ops_dead_stock_plan(
        con,
        snapshot_key=snapshot_key,
        archive_dir=archive_dir,
        now_dt=ref_dt,
        trigger_mode="Manual Run" if force else "Friday Evening Auto",
    )
    return {"ran": bool(res.get("ok")), **res}


def load_live_ops_plans(con: sqlite3.Connection) -> pd.DataFrame:
    _ensure_live_ops_tables(con)
    return pd.read_sql_query("SELECT * FROM live_ops_plans ORDER BY plan_id DESC", con)


def load_live_ops_plan_items(con: sqlite3.Connection, plan_id: int) -> pd.DataFrame:
    _ensure_live_ops_tables(con)
    return pd.read_sql_query(
        "SELECT * FROM live_ops_plan_items WHERE plan_id=? ORDER BY target_value DESC, days_stuck DESC",
        con,
        params=(int(plan_id),),
    )


def approve_and_assign_live_ops_plan(
    con: sqlite3.Connection,
    *,
    plan_id: int,
    approved_by: str,
) -> dict[str, Any]:
    """Approve a Live Ops plan and auto-assign every customer strategy to its respective Rep in `actions`."""
    _ensure_live_ops_tables(con)
    plan = con.execute(
        "SELECT week_key, snapshot_key, execution_start_date, status FROM live_ops_plans WHERE plan_id=?",
        (int(plan_id),),
    ).fetchone()
    if not plan:
        raise ValueError("Live Ops plan not found.")
    week_key, snapshot_key, due_date, _ = plan

    items = con.execute(
        """SELECT item_id, product_code, product_name, company, days_stuck, expiry_bucket,
                  customer_code, customer_name, assigned_rep, payment_cycle_profile,
                  selling_strategy, recommended_qty, target_value
           FROM live_ops_plan_items WHERE plan_id=?""",
        (int(plan_id),),
    ).fetchall()

    created_count = 0
    for r in items:
        (
            item_id, pcode, pname, comp, days_stuck, exp_b,
            ccode, cname, rep, pay_prof, strat, rec_qty, t_val,
        ) = r
        dedup_key = f"liveops:{week_key}:{pcode}:{ccode}"
        prio = "Urgent" if (int(days_stuck) > 120 or exp_b in ("Expired", "0-30 days", "31-60 days")) else "High"
        reason = f"Dead-Stock Live Ops ({days_stuck}d stuck, {comp}) · {pay_prof}"
        sugg = f"Pitch {rec_qty:g} x {pname} (~₹{t_val:,.0f}) — {strat}"
        aid = record_action_if_missing(
            con,
            dedup_key=dedup_key,
            snapshot_key=str(snapshot_key),
            customer_code=str(ccode),
            customer_name=str(cname),
            action_category="Dead-Stock Live Ops",
            reason=reason,
            priority=prio,
            suggested_action=sugg,
            assigned_to=str(rep or ""),
            due_date=str(due_date),
            notes=f"Auto-assigned from Live Ops Plan {week_key} (approved by {approved_by})",
            actor=approved_by,
        )
        if aid is not None:
            created_count += 1
            con.execute(
                "UPDATE live_ops_plan_items SET assigned_action_id=? WHERE item_id=?",
                (aid, int(item_id)),
            )

    now_s = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """UPDATE live_ops_plans
           SET status='Approved & Assigned', approved_by=?, approved_at=?
           WHERE plan_id=?""",
        (approved_by, now_s, int(plan_id)),
    )
    con.commit()
    return {"ok": True, "plan_id": int(plan_id), "actions_created": created_count, "due_date": due_date}

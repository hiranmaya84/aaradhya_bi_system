"""Action generation, deduplication, status tracking, management metrics, and opportunity register."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

import pandas as pd

from core.auth import require_permission

ACTION_STATUSES = ("Pending", "Open", "Assigned", "In Progress", "Completed", "Dismissed")
ACTIVE_ACTION_STATUSES = ("Pending", "Open", "Assigned", "In Progress")
TASK_CLOSURE_OUTCOMES = (
    "Customer Not Available",
    "Order Promise",
    "Order Given",
    "Payment Promise",
    "No business discussion",
    "Missed visit",
)
REASSIGN_CLOSURE_OUTCOMES = ("Payment Promise", "Missed visit")
ACTION_PRIORITIES = ("Critical", "High", "Medium", "Normal")
PRIORITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Normal": 3}

OPPORTUNITY_TYPES = (
    "Increase product breadth",
    "Reactivation",
    "Improve purchase frequency",
    "Protect growth",
    "Category expansion",
    "Other",
)
OPPORTUNITY_STATUSES = (
    "Identified",
    "Contact pending",
    "In progress",
    "Completed",
    "Closed / Not pursued",
)


def generate_candidate_actions(
    cust: pd.DataFrame,
    visits: pd.DataFrame,
    cfg: dict,
    *,
    include_normal: bool = False,
    today: date | None = None,
) -> list[dict]:
    """Build prioritised candidate business actions from customer metrics and overdue follow-ups."""
    thresholds = cfg.get("thresholds", {})
    critical_days = int(thresholds.get("critical_inactive_days", 90))
    dormant_days = int(thresholds.get("dormant_days", 60))
    attention_days = int(thresholds.get("attention_days", 30))
    decline_pct = float(thresholds.get("decline_threshold_pct", 20.0))
    moderate_decline = float(thresholds.get("moderate_decline_pct", 5.0))
    narrow_breadth = int(thresholds.get("narrow_breadth_threshold", 8))
    default_due_days = int(thresholds.get("default_action_due_days", 7))

    ref_day = today or date.today()
    default_due = (ref_day + timedelta(days=default_due_days)).isoformat()
    urgent_due = (ref_day + timedelta(days=min(3, default_due_days))).isoformat()

    candidates: list[dict] = []

    if cust is not None and not cust.empty:
        for _, r in cust.iterrows():
            code = str(r["code"])
            name = str(r["customer_name"])
            days_since = int(r["days_since"])
            ipm = float(r["invoices_per_month"])
            breadth = int(r["product_breadth"])
            t_val = pd.to_numeric(r.get("trend_pct"), errors="coerce")
            has_high_issue = False

            if days_since > critical_days:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Inactive >{critical_days}d::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": f"Customer inactive over {critical_days} days",
                        "reason": f"No purchase recorded for {days_since} days (last purchase {r['last_purchase']}).",
                        "priority": "Critical",
                        "suggested_action": "Review and contact",
                        "due_date": urgent_due,
                    }
                )
            elif days_since > dormant_days:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Inactive {dormant_days+1}-{critical_days}d::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": f"Customer inactive {dormant_days + 1}–{critical_days} days",
                        "reason": f"No purchase recorded for {days_since} days (last purchase {r['last_purchase']}).",
                        "priority": "High",
                        "suggested_action": "Reactivation visit",
                        "due_date": urgent_due,
                    }
                )

            if pd.notna(t_val) and float(t_val) <= -decline_pct:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Sales decline >= {int(decline_pct)}%::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": f"Sales decline of {int(decline_pct)}% or more",
                        "reason": f"Recent 3-month sales changed by {float(t_val):+.1f}% vs prior 3 months.",
                        "priority": "High",
                        "suggested_action": "Investigate change",
                        "due_date": urgent_due,
                    }
                )
            elif pd.notna(t_val) and float(t_val) <= -moderate_decline and days_since <= dormant_days:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Sales declining::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": "Customer sales declining",
                        "reason": f"Recent 3-month sales down {abs(float(t_val)):.1f}% vs prior 3 months.",
                        "priority": "Medium",
                        "suggested_action": "Review purchase trend",
                        "due_date": default_due,
                    }
                )

            if ipm < 1.0 and days_since <= dormant_days:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Low frequency::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": "Low purchase frequency",
                        "reason": f"Averaging {ipm:.2f} invoices/month.",
                        "priority": "Medium",
                        "suggested_action": "Discuss replenishment",
                        "due_date": default_due,
                    }
                )

            if breadth < narrow_breadth and days_since <= dormant_days:
                has_high_issue = True
                candidates.append(
                    {
                        "dedup_key": f"Narrow breadth::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": "Narrow product breadth",
                        "reason": f"Purchased {breadth} distinct products (below {narrow_breadth} threshold).",
                        "priority": "Medium",
                        "suggested_action": "Explore relevant categories",
                        "due_date": default_due,
                    }
                )

            if include_normal and not has_high_issue and days_since <= attention_days:
                candidates.append(
                    {
                        "dedup_key": f"Maintain service::{code}",
                        "customer_code": code,
                        "customer_name": name,
                        "action_category": "Regular customer",
                        "reason": f"Active account ({days_since} days since last purchase).",
                        "priority": "Normal",
                        "suggested_action": "Maintain service",
                        "due_date": default_due,
                    }
                )

    if visits is not None and not visits.empty:
        v = visits.copy()
        v["next_followup_dt"] = pd.to_datetime(v["next_followup"], errors="coerce")
        today_ts = pd.Timestamp(ref_day)
        due_visits = v[
            v["next_followup_dt"].notna()
            & (v["next_followup_dt"] <= today_ts)
            & (~v["status"].eq("Cancelled"))
        ]
        for _, vr in due_visits.iterrows():
            v_id = int(vr["visit_id"])
            c_code = str(vr["customer_code"])
            c_name = str(vr["customer_name"])
            f_date = vr["next_followup_dt"].strftime("%Y-%m-%d")
            candidates.append(
                {
                    "dedup_key": f"Follow-up overdue::{c_code}::visit_{v_id}",
                    "customer_code": c_code,
                    "customer_name": c_name,
                    "action_category": "Important follow-up overdue",
                    "reason": f"Visit #{v_id} ({vr['representative']}) follow-up due {f_date}.",
                    "priority": "High",
                    "suggested_action": "Complete follow-up",
                    "due_date": f_date,
                }
            )

    candidates.sort(key=lambda item: (PRIORITY_ORDER.get(item["priority"], 9), item["customer_code"]))
    return candidates


def sync_actions_for_snapshot(
    con: sqlite3.Connection,
    snapshot_key: str,
    cust: pd.DataFrame,
    visits: pd.DataFrame,
    cfg: dict,
    *,
    include_normal: bool = False,
    today: date | None = None,
    acting_user_id: int | None = None,
) -> dict[str, int]:
    """
    Insert deduplicated business actions for snapshot_key.
    Requires manage_field_visits permission.
    Skips any dedup_key that currently has an Open/Assigned/In Progress row OR was
    Completed/Dismissed within the configured dedup_cooldown_days window.
    """
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    candidates = generate_candidate_actions(
        cust, visits, cfg, include_normal=include_normal, today=today
    )
    cooldown_days = int(cfg.get("thresholds", {}).get("dedup_cooldown_days", 14))
    ref_day = today or date.today()
    cooldown_cutoff = (ref_day - timedelta(days=cooldown_days)).isoformat()

    active_keys = {
        row[0]
        for row in con.execute(
            "SELECT dedup_key FROM actions WHERE status IN ('Open', 'Assigned', 'In Progress')"
        ).fetchall()
    }
    recent_closed_keys = {
        row[0]
        for row in con.execute(
            "SELECT dedup_key FROM actions WHERE status IN ('Completed', 'Dismissed') AND COALESCE(completed_at, updated_at) >= ?",
            (cooldown_cutoff,),
        ).fetchall()
    }
    blocked_keys = active_keys | recent_closed_keys

    now = datetime.now().isoformat(timespec="seconds")
    created = 0
    skipped = 0

    for item in candidates:
        dk = item["dedup_key"]
        if dk in blocked_keys:
            skipped += 1
            continue
        cur = con.execute(
            """INSERT INTO actions
               (dedup_key, snapshot_key, customer_code, customer_name, action_category,
                reason, priority, suggested_action, assigned_to, created_at, due_date,
                status, completed_at, outcome, dismiss_reason, notes, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 'Open', NULL, '', '', '', ?)""",
            (
                dk,
                snapshot_key,
                item["customer_code"],
                item["customer_name"],
                item["action_category"],
                item["reason"],
                item["priority"],
                item["suggested_action"],
                now,
                item["due_date"],
                now,
            ),
        )
        aid = cur.lastrowid
        con.execute(
            """INSERT INTO action_history(action_id, changed_at, changed_by, old_status, new_status, assigned_to, note)
               VALUES (?, ?, 'system', NULL, 'Open', '', ?)""",
            (aid, now, f"Generated from snapshot {snapshot_key}"),
        )
        blocked_keys.add(dk)
        created += 1

    if created:
        con.execute(
            """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
               VALUES (?, ?, 'actions_synced', 'snapshot', ?, ?)""",
            (now, acting_user["username"], snapshot_key, json.dumps({"created": created, "skipped": skipped})),
        )
    con.commit()
    return {"created": created, "skipped_duplicates": skipped}


def load_actions(con: sqlite3.Connection) -> pd.DataFrame:
    """Load all business actions sorted by priority and due date."""
    df = pd.read_sql_query("SELECT * FROM actions ORDER BY action_id DESC", con)
    if df.empty:
        return df
    df["_prio_ord"] = df["priority"].map(PRIORITY_ORDER).fillna(9)
    df = df.sort_values(["_prio_ord", "due_date", "action_id"], ascending=[True, True, False]).drop(
        columns=["_prio_ord"]
    )
    return df.reset_index(drop=True)


def load_action_history(con: sqlite3.Connection, action_id: int | None = None) -> pd.DataFrame:
    """Load action change history, optionally filtered to one action_id."""
    if action_id is not None:
        return pd.read_sql_query(
            "SELECT * FROM action_history WHERE action_id=? ORDER BY history_id DESC",
            con,
            params=(int(action_id),),
        )
    return pd.read_sql_query("SELECT * FROM action_history ORDER BY history_id DESC LIMIT 200", con)


def record_action_if_missing(
    con: sqlite3.Connection,
    *,
    dedup_key: str,
    snapshot_key: str,
    customer_code: str,
    customer_name: str,
    action_category: str,
    reason: str,
    priority: str = "High",
    suggested_action: str,
    assigned_to: str = "",
    due_date: str,
    notes: str = "",
    actor: str = "system",
) -> int | None:
    """Persist an idempotent action task via canonical schema rules; returns action_id if created."""
    if con.execute("SELECT 1 FROM actions WHERE dedup_key=?", (dedup_key,)).fetchone():
        return None
    now = datetime.now().isoformat(timespec="seconds")
    assignee = assigned_to.strip()
    status = "Assigned" if assignee else "Open"
    cur = con.execute(
        """INSERT INTO actions
           (dedup_key, snapshot_key, customer_code, customer_name, action_category,
            reason, priority, suggested_action, assigned_to, created_at, due_date,
            status, completed_at, outcome, dismiss_reason, notes, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '', '', ?, ?)""",
        (
            dedup_key,
            snapshot_key,
            customer_code.strip(),
            customer_name.strip(),
            action_category.strip(),
            reason.strip(),
            priority.strip() or "High",
            suggested_action.strip(),
            assignee,
            now,
            due_date,
            status,
            notes.strip(),
            now,
        ),
    )
    aid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO action_history(action_id, changed_at, changed_by, old_status, new_status, assigned_to, note)
           VALUES (?, ?, ?, NULL, ?, ?, ?)""",
        (aid, now, actor, status, assignee, reason.strip()[:250]),
    )
    return aid


def create_manual_task(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    customer_name: str = "",
    context: str,
    assigned_to: str,
    due_date: str,
    priority: str = "Medium",
    action_category: str = "Field Task",
    notes: str = "",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Create a manual task starting in Pending status with mandatory Client, Context, Assignee, and Due Date."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = actor or acting_user["username"]
    ccode = customer_code.strip()
    ctx = context.strip()
    assignee = assigned_to.strip()
    ddate = str(due_date or "").strip()
    if not ccode:
        raise ValueError("Client (customer_code) is required.")
    if not ctx:
        raise ValueError("Task Context is required.")
    if not assignee:
        raise ValueError("Assignee is required.")
    if not ddate:
        raise ValueError("Due date is required.")

    now = datetime.now().isoformat(timespec="seconds")
    dkey = f"MANUAL|{ccode}|{now}"
    cur = con.execute(
        """INSERT INTO actions
           (dedup_key, snapshot_key, customer_code, customer_name, action_category, reason, suggested_action,
            priority, status, assigned_to, due_date, outcome, dismiss_reason, notes,
            created_at, updated_at)
           VALUES (?, '', ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, '', '', ?, ?, ?)""",
        (
            dkey,
            ccode,
            customer_name.strip() or ccode,
            action_category.strip() or "Field Task",
            ctx,
            ctx,
            priority if priority in ACTION_PRIORITIES else "Medium",
            assignee,
            ddate,
            notes.strip(),
            now,
            now,
        ),
    )
    aid = int(cur.lastrowid)
    con.execute(
        """INSERT INTO action_history(action_id, changed_at, changed_by, old_status, new_status, assigned_to, note)
           VALUES (?, ?, ?, '', 'Pending', ?, ?)""",
        (aid, now, eff_actor, assignee, f"Task created (Due {ddate}): {ctx}"),
    )
    con.commit()
    return aid


def update_action(
    con: sqlite3.Connection,
    *,
    action_id: int,
    new_status: str,
    assigned_to: str = "",
    due_date: str | None = None,
    outcome: str = "",
    next_due_date: str | None = None,
    dismiss_reason: str = "",
    notes: str = "",
    actor: str | None = None,
    acting_user_id: int | None = None,
) -> dict:
    """Update an action's status, assignment, due date, and outcome (requires manage_field_visits)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    eff_actor = actor or acting_user["username"]
    if new_status not in ACTION_STATUSES:
        raise ValueError(f"Unsupported action status: {new_status}")

    assignee = assigned_to.strip()
    d_reason = dismiss_reason.strip()
    if new_status == "Dismissed" and not d_reason:
        raise ValueError("Dismissing an action requires a mandatory reason.")
    if new_status == "Assigned" and not assignee:
        raise ValueError("Assigning an action requires a sales representative name.")

    existing = con.execute(
        """SELECT status, completed_at, customer_code, customer_name, action_category, suggested_action, priority
           FROM actions WHERE action_id=?""",
        (int(action_id),),
    ).fetchone()
    if not existing:
        raise ValueError(f"Action #{action_id} not found.")
    old_status, existing_completed_at, ccode, cname, acat, s_act, prio = existing

    eff_outcome = outcome.strip()
    eff_next_due = str(next_due_date or "").strip() or None
    if new_status == "Completed" and eff_outcome in REASSIGN_CLOSURE_OUTCOMES and not eff_next_due:
        raise ValueError(f"Closure outcome '{eff_outcome}' requires a promise / next due date.")

    now = datetime.now().isoformat(timespec="seconds")
    completed_at = (
        existing_completed_at or now
        if new_status in ("Completed", "Dismissed")
        else None
    )

    con.execute(
        """UPDATE actions
           SET status=?, assigned_to=?, due_date=?, outcome=?, dismiss_reason=?, notes=?,
               completed_at=?, updated_at=?
           WHERE action_id=?""",
        (
            new_status,
            assignee,
            due_date,
            outcome.strip(),
            d_reason,
            notes.strip(),
            completed_at,
            now,
            int(action_id),
        ),
    )
    con.execute(
        """INSERT INTO action_history(action_id, changed_at, changed_by, old_status, new_status, assigned_to, note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            int(action_id),
            now,
            eff_actor,
            old_status,
            new_status,
            assignee,
            d_reason or outcome.strip() or notes.strip() or f"Status set to {new_status}",
        ),
    )
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'action_updated', 'action', ?, ?)""",
        (
            now,
            eff_actor,
            str(action_id),
            json.dumps({"old_status": old_status, "new_status": new_status, "assigned_to": assignee}),
        ),
    )

    reassigned_id: int | None = None
    if new_status == "Completed" and eff_outcome in REASSIGN_CLOSURE_OUTCOMES and eff_next_due:
        re_assignee = assignee or eff_actor
        re_dkey = f"REASSIGN|{action_id}|{eff_next_due}|{now}"
        re_cur = con.execute(
            """INSERT INTO actions
               (dedup_key, snapshot_key, customer_code, customer_name, action_category, reason, suggested_action,
                priority, status, assigned_to, due_date, outcome, dismiss_reason, notes,
                created_at, updated_at)
               VALUES (?, '', ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, '', '', ?, ?, ?)""",
            (
                re_dkey,
                str(ccode or ""),
                str(cname or ""),
                str(acat or "Field Task"),
                f"Auto-reassigned ({eff_outcome})",
                str(s_act or ""),
                str(prio or "Medium"),
                re_assignee,
                eff_next_due,
                f"Auto-reassigned from Task #{action_id} ({eff_outcome})",
                now,
                now,
            ),
        )
        reassigned_id = int(re_cur.lastrowid)
        con.execute(
            """INSERT INTO action_history(action_id, changed_at, changed_by, old_status, new_status, assigned_to, note)
               VALUES (?, ?, ?, '', 'Pending', ?, ?)""",
            (reassigned_id, now, eff_actor, re_assignee, f"Auto-reassigned ({eff_outcome}) due {eff_next_due}"),
        )

    con.commit()
    return {"action_id": int(action_id), "reassigned_action_id": reassigned_id}


def compute_action_metrics(actions_df: pd.DataFrame, today: date | None = None) -> dict:
    """Compute management action metrics from actions DataFrame."""
    if actions_df is None or actions_df.empty:
        return {
            "total_open": 0,
            "high_priority_open": 0,
            "overdue_actions": 0,
            "completed_this_week": 0,
            "dismissed_count": 0,
            "completion_pct": 0.0,
            "avg_days_to_close": None,
        }

    ref_day = today or date.today()
    week_start = pd.Timestamp(ref_day - timedelta(days=7))
    today_ts = pd.Timestamp(ref_day)

    df = actions_df.copy()
    is_active = df["status"].isin(ACTIVE_ACTION_STATUSES)
    active_df = df[is_active].copy()

    total_open = int(len(active_df))
    high_prio_open = int(active_df["priority"].isin(["Critical", "High"]).sum())

    active_due = pd.to_datetime(active_df["due_date"], errors="coerce")
    overdue = int((active_due.notna() & (active_due < today_ts)).sum())

    completed_df = df[df["status"] == "Completed"].copy()
    comp_dt = pd.to_datetime(completed_df["completed_at"], errors="coerce")
    completed_this_week = int((comp_dt.notna() & (comp_dt >= week_start)).sum())

    dismissed_count = int((df["status"] == "Dismissed").sum())
    non_dismissed = len(df) - dismissed_count
    completion_pct = round(len(completed_df) / non_dismissed * 100, 1) if non_dismissed > 0 else 0.0

    avg_days = None
    if not completed_df.empty:
        created_dt = pd.to_datetime(completed_df["created_at"], errors="coerce")
        valid = comp_dt.notna() & created_dt.notna()
        if valid.any():
            avg_days = round(float((comp_dt[valid] - created_dt[valid]).dt.total_seconds().mean() / 86400.0), 1)

    return {
        "total_open": total_open,
        "high_priority_open": high_prio_open,
        "overdue_actions": overdue,
        "completed_this_week": completed_this_week,
        "dismissed_count": dismissed_count,
        "completion_pct": completion_pct,
        "avg_days_to_close": avg_days,
    }


def create_opportunity(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    customer_code: str,
    customer_name: str,
    opportunity_type: str,
    priority: str,
    assigned_rep: str,
    proposed_action: str,
    followup_date: str | None,
    status: str = "Identified",
    notes: str = "",
    acting_user_id: int | None = None,
) -> int:
    """Create a customer opportunity register record (requires manage_field_visits)."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    if not proposed_action.strip():
        raise ValueError("Proposed action is required for an opportunity.")
    if status not in OPPORTUNITY_STATUSES:
        raise ValueError(f"Invalid opportunity status: {status}")

    now = datetime.now().isoformat(timespec="seconds")
    completed_at = now if status in ("Completed", "Closed / Not pursued") else None
    cur = con.execute(
        """INSERT INTO opportunities
           (created_at, snapshot_key, customer_code, customer_name, opportunity_type,
            priority, assigned_rep, proposed_action, followup_date, outcome, status,
            completed_at, notes, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)""",
        (
            now,
            snapshot_key,
            customer_code,
            customer_name,
            opportunity_type,
            priority,
            assigned_rep.strip(),
            proposed_action.strip(),
            followup_date,
            status,
            completed_at,
            notes.strip(),
            now,
        ),
    )
    opp_id = int(cur.lastrowid)
    con.execute(
        """INSERT INTO audit_log(event_at, actor, action, entity_type, entity_id, details_json)
           VALUES (?, ?, 'opportunity_created', 'opportunity', ?, ?)""",
        (now, acting_user["username"], str(opp_id), json.dumps({"customer_code": customer_code, "type": opportunity_type})),
    )
    con.commit()
    return opp_id


def update_opportunity(
    con: sqlite3.Connection,
    *,
    opportunity_id: int,
    status: str,
    assigned_rep: str,
    followup_date: str | None,
    outcome: str,
    notes: str,
    acting_user_id: int | None = None,
) -> None:
    """Update an opportunity's status, assignment, follow-up date, and outcome."""
    require_permission(con, acting_user_id, "manage_field_visits")
    if status not in OPPORTUNITY_STATUSES:
        raise ValueError(f"Invalid opportunity status: {status}")
    existing = con.execute(
        "SELECT completed_at FROM opportunities WHERE opportunity_id=?", (int(opportunity_id),)
    ).fetchone()
    if not existing:
        raise ValueError(f"Opportunity #{opportunity_id} not found.")
    now = datetime.now().isoformat(timespec="seconds")
    completed_at = (
        existing[0] or now if status in ("Completed", "Closed / Not pursued") else None
    )
    con.execute(
        """UPDATE opportunities
           SET status=?, assigned_rep=?, followup_date=?, outcome=?, notes=?, completed_at=?, updated_at=?
           WHERE opportunity_id=?""",
        (
            status,
            assigned_rep.strip(),
            followup_date,
            outcome.strip(),
            notes.strip(),
            completed_at,
            now,
            int(opportunity_id),
        ),
    )
    con.commit()


def load_opportunities(con: sqlite3.Connection) -> pd.DataFrame:
    """Load all customer opportunity register entries."""
    return pd.read_sql_query(
        "SELECT * FROM opportunities ORDER BY opportunity_id DESC", con
    )

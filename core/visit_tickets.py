"""Recurring store visit scheduling, auto-generated visit tickets, and offline sync helpers."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import pandas as pd

from core.auth import require_permission


def compute_recurring_visit_dates(
    first_visit_date: str,
    visit_gap_days: int,
    *,
    count: int = 6,
) -> list[str]:
    """Calculate recurring beat visit dates starting at first_visit_date with visit_gap_days interval."""
    raw = str(first_visit_date or "").strip()[:10]
    if not raw:
        return []
    start_dt = date.fromisoformat(raw)
    gap = int(visit_gap_days or 0)
    if gap <= 0:
        return [start_dt.isoformat()]
    n = max(1, min(int(count), 24))
    return [(start_dt + timedelta(days=gap * idx)).isoformat() for idx in range(n)]


def _ensure_open_visit_ticket(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    customer_name: str,
    associate_name: str,
    territory: str = "",
    scheduled_date: str,
    gap_days: int = 0,
    visit_id: int | None = None,
) -> int:
    """Create or return an existing open Visit Ticket for (customer_code, scheduled_date)."""
    ccode = customer_code.strip()
    assoc = associate_name.strip()
    sdate = str(scheduled_date).strip()[:10]
    existing = con.execute(
        """SELECT ticket_id FROM visit_tickets
           WHERE UPPER(TRIM(customer_code)) = UPPER(?) AND scheduled_date = ?
             AND status IN ('Open', 'In Progress', 'Rescheduled')""",
        (ccode, sdate),
    ).fetchone()
    if existing:
        return int(existing[0])

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO visit_tickets
           (customer_code, customer_name, associate_name, territory, scheduled_date, gap_days,
            status, visit_outcome, order_value, notes, visit_id, next_ticket_id,
            completed_at, updated_by, updated_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, 'Open', 'Pending', 0, '', ?, NULL, NULL, 'system', ?, ?)""",
        (
            ccode,
            (customer_name or ccode).strip(),
            assoc,
            territory.strip(),
            sdate,
            max(0, int(gap_days or 0)),
            visit_id,
            now,
            now,
        ),
    )
    return int(cur.lastrowid)


def _advance_recurring_schedule_on_visit(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    customer_name: str,
    completed_visit_date: str,
    representative: str,
    snapshot_key: str = "",
    territory: str = "",
    completed_ticket_id: int | None = None,
    gap_override: int | None = None,
) -> int | None:
    """Advance next_visit_date, schedule next Planned beat row, and auto-create next Visit Ticket."""
    row = con.execute(
        """SELECT assigned_rep, territory, visit_gap_days
           FROM customer_assignments
           WHERE UPPER(TRIM(customer_code)) = UPPER(?)""",
        (customer_code.strip(),),
    ).fetchone()
    if not row and not gap_override:
        return None
    rep_owner = str((row[0] if row else "") or representative or "").strip()
    terr_eff = str((row[1] if row else "") or territory or "").strip()
    gap = int(gap_override if gap_override and gap_override > 0 else ((row[2] if row else 0) or 0))
    if gap <= 0 or not rep_owner:
        return None
    try:
        base_dt = date.fromisoformat(str(completed_visit_date).strip()[:10])
    except ValueError:
        return None
    next_dt = (base_dt + timedelta(days=gap)).isoformat()
    con.execute(
        """UPDATE customer_assignments
           SET next_visit_date = CASE
               WHEN next_visit_date IS NULL OR TRIM(next_visit_date) = '' OR next_visit_date <= ? THEN ?
               ELSE next_visit_date
           END
           WHERE UPPER(TRIM(customer_code)) = UPPER(?)""",
        (str(completed_visit_date).strip()[:10], next_dt, customer_code.strip()),
    )
    vrow = con.execute(
        """SELECT visit_id FROM field_visits
           WHERE UPPER(TRIM(customer_code)) = UPPER(?) AND visit_date = ? AND status != 'Cancelled'""",
        (customer_code.strip(), next_dt),
    ).fetchone()
    if vrow:
        next_visit_id = int(vrow[0])
    else:
        now = datetime.now().isoformat(timespec="seconds")
        cur_v = con.execute(
            """INSERT INTO field_visits
               (created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,
                order_value,next_followup,notes,snapshot_key,territory,priority,followup_status,schedule_source)
               VALUES(?,?,?,?,?,?,?,?,0,NULL,?,?,?, 'Medium', 'None', 'AutoBeat')""",
            (
                now,
                next_dt,
                rep_owner,
                customer_code.strip(),
                customer_name or customer_code.strip(),
                "Routine relationship visit",
                "Planned",
                "Pending",
                f"Auto-scheduled recurring visit (every {gap}d)",
                snapshot_key or "",
                terr_eff,
            ),
        )
        next_visit_id = int(cur_v.lastrowid)

    if completed_ticket_id is None:
        now_iso = datetime.now().isoformat(timespec="seconds")
        con.execute(
            """UPDATE visit_tickets
               SET status='Completed', completed_at=COALESCE(completed_at, ?), updated_at=?
               WHERE UPPER(TRIM(customer_code)) = UPPER(?) AND scheduled_date = ? AND status IN ('Open', 'In Progress')""",
            (
                now_iso,
                now_iso,
                customer_code.strip(),
                str(completed_visit_date).strip()[:10],
            ),
        )

    next_ticket_id = _ensure_open_visit_ticket(
        con,
        customer_code=customer_code.strip(),
        customer_name=customer_name or customer_code.strip(),
        associate_name=rep_owner,
        territory=terr_eff,
        scheduled_date=next_dt,
        gap_days=gap,
        visit_id=next_visit_id,
    )
    if completed_ticket_id is not None:
        con.execute(
            "UPDATE visit_tickets SET next_ticket_id=? WHERE ticket_id=?",
            (next_ticket_id, int(completed_ticket_id)),
        )
    return next_ticket_id


def load_visit_tickets(
    con: sqlite3.Connection,
    *,
    associate_filter: set[str] | None = None,
    status_filter: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    """Load recurring store Visit Tickets ordered by scheduled_date ASC for open items."""
    df = pd.read_sql_query(
        """SELECT ticket_id, customer_code, customer_name, associate_name, territory,
                  scheduled_date, gap_days, status, visit_outcome, order_value,
                  notes, visit_id, next_ticket_id, completed_at, updated_by, updated_at, created_at,
                  checkin_lat, checkin_lng, checkin_accuracy_m, distance_from_store_m, gps_status
           FROM visit_tickets
           ORDER BY CASE WHEN status IN ('Open', 'In Progress', 'Rescheduled') THEN 0 ELSE 1 END ASC,
                    scheduled_date ASC, ticket_id DESC""",
        con,
    )
    if df.empty:
        return df
    if associate_filter:
        lower_set = {a.strip().lower() for a in associate_filter if a.strip()}
        df = df[df["associate_name"].fillna("").astype(str).str.strip().str.lower().isin(lower_set)].copy()
    if status_filter:
        df = df[df["status"].isin(status_filter)].copy()
    return df


def update_visit_ticket_outcome(
    con: sqlite3.Connection,
    *,
    ticket_id: int,
    status: str = "Completed",
    visit_outcome: str,
    order_value: float = 0.0,
    notes: str = "",
    next_followup: str | None = None,
    reschedule_date: str | None = None,
    checkin_lat: float | None = None,
    checkin_lng: float | None = None,
    checkin_accuracy_m: float | None = None,
    snapshot_key: str = "",
    acting_user_id: int | None = None,
    actor: str | None = None,
) -> dict[str, int | str | float | None]:
    """
    Update a Visit Ticket's status & visit outcome, sync the linked field visit,
    and automatically spawn the next recurring ticket after gap_days when Completed/Missed.
    """
    from core.database import log_audit_event

    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    row = con.execute(
        """SELECT customer_code, customer_name, associate_name, territory, scheduled_date, gap_days, visit_id
           FROM visit_tickets WHERE ticket_id=?""",
        (int(ticket_id),),
    ).fetchone()
    if not row:
        raise ValueError(f"Visit ticket #{ticket_id} not found.")

    ccode, cname, assoc, terr, sched_dt, gap_days, visit_id = row
    eff_actor = (actor or (acting_user["username"] if acting_user else "system")).strip()

    if acting_user and acting_user["role"] == "Sales Representative":
        identities = {
            str(acting_user.get("username", "")).strip().lower(),
            str(acting_user.get("display_name", "")).strip().lower(),
        } - {""}
        if str(assoc or "").strip().lower() not in identities:
            raise PermissionError(
                f"Ticket #{ticket_id} ({cname}) is assigned to '{assoc}', not your executive account."
            )

    eff_status = status.strip() or "Completed"
    eff_outcome = visit_outcome.strip() or "Order received"
    if eff_status == "Completed" and eff_outcome == "Pending":
        raise ValueError("Select a visit outcome when completing a ticket.")

    now = datetime.now().isoformat(timespec="seconds")
    completed_at = now if eff_status in ("Completed", "Missed", "Cancelled") else None
    notes_clean = notes.strip()

    from core.field_ops_engine import evaluate_checkin_gps

    eff_visit_id = int(visit_id) if visit_id is not None else None
    fv_status = "No-show" if eff_status == "Missed" else ("Planned" if eff_status in ("Open", "Rescheduled", "In Progress") else eff_status)
    eff_date = str(reschedule_date).strip()[:10] if (eff_status == "Rescheduled" and reschedule_date) else str(sched_dt)
    dist_m, gps_status = evaluate_checkin_gps(
        con,
        customer_code=str(ccode),
        checkin_lat=checkin_lat,
        checkin_lng=checkin_lng,
    )
    if eff_visit_id is not None:
        con.execute(
            """UPDATE field_visits
               SET visit_date=?, status=?, outcome=?, order_value=?, notes=?,
                   next_followup=COALESCE(?, next_followup),
                   checkin_lat=COALESCE(?, checkin_lat),
                   checkin_lng=COALESCE(?, checkin_lng),
                   checkin_accuracy_m=COALESCE(?, checkin_accuracy_m),
                   distance_from_store_m=CASE WHEN ? IS NOT NULL THEN ? ELSE distance_from_store_m END,
                   gps_status=CASE WHEN ? IS NOT NULL THEN ? ELSE gps_status END
               WHERE visit_id=?""",
            (
                eff_date, fv_status, eff_outcome, float(order_value), notes_clean, next_followup,
                checkin_lat, checkin_lng, checkin_accuracy_m,
                checkin_lat, dist_m, checkin_lat, gps_status,
                eff_visit_id,
            ),
        )
    else:
        cur_fv = con.execute(
            """INSERT INTO field_visits
               (created_at,visit_date,representative,customer_code,customer_name,purpose,status,outcome,
                order_value,next_followup,notes,snapshot_key,territory,priority,followup_status,schedule_source,
                checkin_lat,checkin_lng,checkin_accuracy_m,distance_from_store_m,gps_status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'Medium', ?, 'AutoBeat', ?, ?, ?, ?, ?)""",
            (
                now,
                eff_date,
                assoc,
                ccode,
                cname,
                "Scheduled Ticket Visit",
                fv_status,
                eff_outcome,
                float(order_value),
                next_followup,
                notes_clean,
                snapshot_key or "",
                terr,
                "Open" if next_followup else "None",
                checkin_lat,
                checkin_lng,
                checkin_accuracy_m,
                dist_m,
                gps_status,
            ),
        )
        eff_visit_id = int(cur_fv.lastrowid)

    if next_followup:
        has_fup = con.execute(
            "SELECT 1 FROM visit_followups WHERE visit_id=? AND followup_date=?",
            (eff_visit_id, next_followup),
        ).fetchone()
        if not has_fup:
            con.execute(
                """INSERT INTO visit_followups
                   (visit_id, customer_code, customer_name, followup_date, priority, assigned_to,
                    status, closure_date, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'Medium', ?, 'Pending', NULL, ?, ?, ?)""",
                (eff_visit_id, ccode, cname, next_followup, assoc, notes_clean, now, now),
            )

    con.execute(
        """UPDATE visit_tickets
           SET status=?, visit_outcome=?, order_value=?, notes=?, visit_id=?,
               scheduled_date=?, completed_at=?, updated_by=?, updated_at=?,
               checkin_lat=COALESCE(?, checkin_lat),
               checkin_lng=COALESCE(?, checkin_lng),
               checkin_accuracy_m=COALESCE(?, checkin_accuracy_m),
               distance_from_store_m=CASE WHEN ? IS NOT NULL THEN ? ELSE distance_from_store_m END,
               gps_status=CASE WHEN ? IS NOT NULL THEN ? ELSE gps_status END
           WHERE ticket_id=?""",
        (
            eff_status,
            eff_outcome,
            float(order_value),
            notes_clean,
            eff_visit_id,
            eff_date,
            completed_at,
            eff_actor,
            now,
            checkin_lat,
            checkin_lng,
            checkin_accuracy_m,
            checkin_lat,
            dist_m,
            checkin_lat,
            gps_status,
            int(ticket_id),
        ),
    )

    next_ticket_id: int | None = None
    next_ticket_date: str | None = None
    if eff_status in ("Completed", "Missed") and int(gap_days or 0) > 0:
        next_ticket_id = _advance_recurring_schedule_on_visit(
            con,
            customer_code=str(ccode),
            customer_name=str(cname),
            completed_visit_date=str(sched_dt),
            representative=str(assoc),
            snapshot_key=snapshot_key,
            territory=str(terr or ""),
            completed_ticket_id=int(ticket_id),
            gap_override=int(gap_days),
        )
        if next_ticket_id is not None:
            nd_row = con.execute(
                "SELECT scheduled_date FROM visit_tickets WHERE ticket_id=?",
                (int(next_ticket_id),),
            ).fetchone()
            next_ticket_date = str(nd_row[0]) if nd_row else None

    log_audit_event(
        con,
        actor=eff_actor,
        action="visit_ticket_updated",
        entity_type="visit_ticket",
        entity_id=str(ticket_id),
        details={
            "customer_code": ccode,
            "status": eff_status,
            "visit_outcome": eff_outcome,
            "order_value": float(order_value),
            "next_ticket_id": next_ticket_id,
            "next_ticket_date": next_ticket_date,
        },
    )
    con.commit()
    return {
        "ticket_id": int(ticket_id),
        "visit_id": eff_visit_id,
        "next_ticket_id": next_ticket_id,
        "next_ticket_date": next_ticket_date,
    }

"""Field Operations: GPS Geofencing, Payment Receipt Photo Proofs, and Expiry Return Claims."""

from __future__ import annotations

import base64
import math
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from core.auth import require_permission

_MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024  # 2 MB safety cap


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 lat/lng coordinates."""
    r_earth = 6371000.0
    phi1, phi2 = math.radians(float(lat1)), math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlambda = math.radians(float(lon2) - float(lon1))
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return round(2.0 * r_earth * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a))), 1)


def save_store_geocoords(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    store_lat: float,
    store_lng: float,
    geofence_radius_m: int = 150,
    acting_user_id: int | None = None,
) -> None:
    """Persist verified store coordinates on customer_assignments."""
    require_permission(con, acting_user_id, "manage_field_visits")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO customer_assignments(customer_code, assigned_rep, territory, store_lat, store_lng, geofence_radius_m, updated_at)
           VALUES (?, '', '', ?, ?, ?, ?)
           ON CONFLICT(customer_code) DO UPDATE SET
               store_lat=excluded.store_lat,
               store_lng=excluded.store_lng,
               geofence_radius_m=excluded.geofence_radius_m,
               updated_at=excluded.updated_at""",
        (customer_code.strip(), float(store_lat), float(store_lng), max(25, int(geofence_radius_m)), now),
    )
    con.commit()


def evaluate_checkin_gps(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    checkin_lat: float | None,
    checkin_lng: float | None,
    default_radius_m: int = 150,
) -> tuple[float | None, str]:
    """
    Validate GPS check-in against registered store coordinates.
    Auto-pins first verified GPS coordinates if store_lat/store_lng are unset.
    """
    if checkin_lat is None or checkin_lng is None:
        return None, "Unavailable"
    lat_f = float(checkin_lat)
    lng_f = float(checkin_lng)
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0):
        return None, "Unavailable"

    ccode = customer_code.strip()
    row = con.execute(
        "SELECT store_lat, store_lng, geofence_radius_m FROM customer_assignments WHERE UPPER(TRIM(customer_code)) = UPPER(?)",
        (ccode,),
    ).fetchone()
    if row and row[0] is not None and row[1] is not None:
        dist = haversine_meters(lat_f, lng_f, float(row[0]), float(row[1]))
        radius = int(row[2] or default_radius_m)
        return dist, ("On-Site" if dist <= radius else "Remote")

    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO customer_assignments(customer_code, assigned_rep, territory, store_lat, store_lng, geofence_radius_m, updated_at)
           VALUES (?, '', '', ?, ?, ?, ?)
           ON CONFLICT(customer_code) DO UPDATE SET
               store_lat=excluded.store_lat,
               store_lng=excluded.store_lng,
               geofence_radius_m=COALESCE(customer_assignments.geofence_radius_m, excluded.geofence_radius_m)""",
        (ccode, lat_f, lng_f, int(default_radius_m), now),
    )
    return 0.0, "Pin-Captured"


def save_attachment_image(
    data_dir: Path,
    raw_b64: str,
    *,
    prefix: str = "proof",
) -> str:
    """Validate base64 JPEG/PNG payload (<2MB magic-byte checked) and write under data/receipts/."""
    text = str(raw_b64 or "").strip()
    if not text:
        return ""
    if "," in text and text.lower().startswith("data:image/"):
        text = text.split(",", 1)[1]
    try:
        raw = base64.b64decode(text, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid base64 image attachment: {exc}") from exc
    if len(raw) > _MAX_ATTACHMENT_BYTES:
        raise ValueError("Attachment exceeds 2 MB limit.")

    if raw.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    else:
        raise ValueError("Only valid JPEG or PNG image attachments are permitted.")

    dest_dir = data_dir / "receipts"
    dest_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.{ext}"
    (dest_dir / fname).write_bytes(raw)
    return f"receipts/{fname}"


def record_field_receipt(
    con: sqlite3.Connection,
    *,
    data_dir: Path,
    client_uuid: str | None = None,
    customer_code: str,
    customer_name: str = "",
    associate_name: str,
    collected_date: str,
    payment_mode: str = "UPI",
    amount: float,
    reference_no: str = "",
    commitment_id: int | None = None,
    attachment_b64: str = "",
    notes: str = "",
    snapshot_key: str = "",
    acting_user_id: int | None = None,
) -> int:
    """Save an offline/online field collection receipt with optional Cheque/UPI proof image."""
    require_permission(con, acting_user_id, "manage_field_visits")
    clean_uuid = str(client_uuid or "").strip() or None
    if clean_uuid:
        existing = con.execute(
            "SELECT receipt_id FROM field_receipts WHERE client_uuid=?", (clean_uuid,)
        ).fetchone()
        if existing:
            return int(existing[0])

    amt = float(amount or 0.0)
    if amt <= 0.0:
        raise ValueError("Receipt amount must be greater than zero.")
    ccode = customer_code.strip()
    cname = customer_name.strip() or ccode
    if cname == ccode:
        crow = con.execute(
            "SELECT customer_name FROM customers WHERE UPPER(code)=UPPER(?) ORDER BY rowid DESC LIMIT 1",
            (ccode,),
        ).fetchone()
        if crow:
            cname = str(crow[0])

    rel_path = save_attachment_image(data_dir, attachment_b64, prefix="rcpt") if attachment_b64 else ""
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO field_receipts
           (client_uuid, customer_code, customer_name, associate_name, collected_date, payment_mode,
            amount, reference_no, commitment_id, attachment_rel_path, verification_status,
            notes, snapshot_key, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)""",
        (
            clean_uuid,
            ccode,
            cname,
            associate_name.strip(),
            str(collected_date or now[:10])[:10],
            payment_mode.strip() or "UPI",
            round(amt, 2),
            reference_no.strip(),
            int(commitment_id) if commitment_id else None,
            rel_path,
            notes.strip(),
            snapshot_key.strip(),
            now,
        ),
    )
    rid = int(cur.lastrowid)
    con.commit()
    return rid


def load_field_receipts(con: sqlite3.Connection, *, limit: int = 200) -> pd.DataFrame:
    """Load captured mobile collection receipts ordered newest first."""
    return pd.read_sql_query(
        """SELECT receipt_id, collected_date, customer_code, customer_name, associate_name,
                  payment_mode, amount, reference_no, attachment_rel_path, verification_status,
                  notes, created_at
           FROM field_receipts
           ORDER BY receipt_id DESC
           LIMIT ?""",
        con,
        params=(int(limit),),
    )


def verify_field_receipt(
    con: sqlite3.Connection,
    *,
    receipt_id: int,
    verification_status: str,
    acting_user_id: int | None = None,
) -> None:
    """Approve or reject a field receipt in Accounting/Collection view."""
    require_permission(con, acting_user_id, "manage_field_visits")
    if verification_status not in ("Verified", "Rejected", "Pending"):
        raise ValueError("Invalid verification status.")
    con.execute(
        "UPDATE field_receipts SET verification_status=? WHERE receipt_id=?",
        (verification_status, int(receipt_id)),
    )
    con.commit()


def record_return_claim(
    con: sqlite3.Connection,
    *,
    data_dir: Path,
    client_uuid: str | None = None,
    customer_code: str,
    customer_name: str = "",
    associate_name: str,
    claim_date: str,
    product_code: str,
    product_name: str = "",
    batch_number: str = "",
    expiry_date: str = "",
    qty: float,
    reason: str = "Expired",
    attachment_b64: str = "",
    notes: str = "",
    snapshot_key: str = "",
    acting_user_id: int | None = None,
) -> int:
    """Log an offline/online chemist expiry/breakage return claim."""
    require_permission(con, acting_user_id, "manage_field_visits")
    clean_uuid = str(client_uuid or "").strip() or None
    if clean_uuid:
        existing = con.execute(
            "SELECT claim_id FROM return_claims WHERE client_uuid=?", (clean_uuid,)
        ).fetchone()
        if existing:
            return int(existing[0])

    q_val = float(qty or 0.0)
    if q_val <= 0.0:
        raise ValueError("Return claim quantity must be greater than zero.")
    ccode = customer_code.strip()
    cname = customer_name.strip() or ccode
    rel_path = save_attachment_image(data_dir, attachment_b64, prefix="ret") if attachment_b64 else ""
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO return_claims
           (client_uuid, customer_code, customer_name, associate_name, claim_date, product_code,
            product_name, batch_number, expiry_date, qty, reason, attachment_rel_path,
            status, notes, snapshot_key, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?, ?, ?)""",
        (
            clean_uuid,
            ccode,
            cname,
            associate_name.strip(),
            str(claim_date or now[:10])[:10],
            product_code.strip(),
            product_name.strip() or product_code.strip(),
            batch_number.strip(),
            expiry_date.strip(),
            round(q_val, 2),
            reason.strip() or "Expired",
            rel_path,
            notes.strip(),
            snapshot_key.strip(),
            now,
        ),
    )
    cid = int(cur.lastrowid)
    con.commit()
    return cid


def load_return_claims(con: sqlite3.Connection, *, limit: int = 200) -> pd.DataFrame:
    """Load retail chemist expiry/breakage return claims ordered newest first."""
    return pd.read_sql_query(
        """SELECT claim_id, claim_date, customer_code, customer_name, associate_name,
                  product_code, product_name, batch_number, expiry_date, qty,
                  reason, attachment_rel_path, status, notes, created_at
           FROM return_claims
           ORDER BY claim_id DESC
           LIMIT ?""",
        con,
        params=(int(limit),),
    )


def update_return_claim_status(
    con: sqlite3.Connection,
    *,
    claim_id: int,
    status: str,
    acting_user_id: int | None = None,
) -> None:
    """Update workflow status on an expiry/breakage return claim."""
    require_permission(con, acting_user_id, "manage_field_visits")
    if status not in ("Open", "Approved", "Settled", "Rejected"):
        raise ValueError("Invalid claim status.")
    con.execute("UPDATE return_claims SET status=? WHERE claim_id=?", (status, int(claim_id)))
    con.commit()


def record_reward_delivery(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    customer_name: str = "",
    tier_lacs: int,
    gift_label: str = "",
    delivered_by: str = "",
    notes: str = "",
    client_uuid: str | None = None,
    acting_user_id: int | None = None,
) -> int:
    """Idempotently record delivery of an unlocked 1-20 Lac reward gift to a customer."""
    require_permission(con, acting_user_id, "manage_field_visits")
    ccode = customer_code.strip()
    if not ccode:
        raise ValueError("customer_code is required.")
    tier = int(tier_lacs)
    if tier < 1 or tier > 20:
        raise ValueError("tier_lacs must be between 1 and 20.")
    lbl = gift_label.strip() or f"Tier {tier} (₹{tier}L) Gift"
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO customer_reward_deliveries
           (customer_code, customer_name, tier_lacs, gift_label, delivered_by, delivered_at, notes, client_uuid)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(customer_code, tier_lacs) DO UPDATE SET
               customer_name=excluded.customer_name,
               gift_label=excluded.gift_label,
               delivered_by=excluded.delivered_by,
               delivered_at=excluded.delivered_at,
               notes=excluded.notes""",
        (ccode, customer_name.strip() or ccode, tier, lbl, delivered_by.strip(), now, notes.strip(), client_uuid),
    )
    con.commit()
    row = con.execute(
        "SELECT delivery_id FROM customer_reward_deliveries WHERE customer_code=? AND tier_lacs=?",
        (ccode, tier),
    ).fetchone()
    return int(row[0]) if row else 0


GIFT_INVOICE_ITEM_RULES: tuple[tuple[str, str], ...] = (
    ("NON STICK COOKWARE 3PCSET", "(36)Non Stick Cookware 3PcSet"),
    ("BEDSHEET", "BEDSHEET"),
    ("GIFT LIV", "GIFT LIV"),
    ("GIFT- LOCK KEY", "GIFT- LOCK KEY"),
    ("GIFT-AARA", "GIFT-AARA"),
    ("GIFT-CALC", "GIFT-CALC"),
    ("GIFT-TORRENT", "GIFT-TORRENT"),
    ("GIFTA-TROLLEYBAG", "GIFTA-TROLLEYBAG"),
    ("TATA TEA", "TATA TEA"),
)


def match_invoice_gift_name(product_name: str) -> str | None:
    """Return canonical gift name if invoice product_name matches a tracked promotional gift item."""
    norm = " ".join(str(product_name or "").upper().split())
    if not norm:
        return None
    for needle, canonical in GIFT_INVOICE_ITEM_RULES:
        if needle in norm:
            return canonical
    return None


def load_customer_invoice_gifts(
    con: sqlite3.Connection,
    snapshot_key: str | None = None,
) -> pd.DataFrame:
    """Aggregate tracked promotional gift item counts and names per customer from invoice_lines."""
    cols = ["customer_code", "gift_count", "gift_names"]
    try:
        skey = (snapshot_key or "").strip()
        if not skey:
            snap_row = con.execute(
                "SELECT snapshot_key FROM snapshots ORDER BY cutoff_date DESC, id DESC LIMIT 1"
            ).fetchone()
            skey = str(snap_row[0]) if snap_row else ""
        if skey:
            raw = pd.read_sql_query(
                """SELECT customer_code, product_name
                   FROM invoice_lines
                   WHERE snapshot_key = ?
                     AND product_name IS NOT NULL""",
                con,
                params=(skey,),
            )
        else:
            raw = pd.read_sql_query(
                """SELECT customer_code, product_name
                   FROM invoice_lines
                   WHERE product_name IS NOT NULL""",
                con,
            )
    except Exception:
        return pd.DataFrame(columns=cols)

    if raw.empty:
        return pd.DataFrame(columns=cols)

    per_cust: dict[str, dict[str, int]] = {}
    for _, r in raw.iterrows():
        gift = match_invoice_gift_name(str(r["product_name"] or ""))
        if not gift:
            continue
        cc = str(r["customer_code"] or "").strip().upper()
        if not cc:
            continue
        bucket = per_cust.setdefault(cc, {})
        bucket[gift] = bucket.get(gift, 0) + 1

    if not per_cust:
        return pd.DataFrame(columns=cols)

    out_rows = []
    for cc, counts in per_cust.items():
        total_cnt = sum(counts.values())
        parts = [
            f"{g} (x{cnt})" if cnt > 1 else g
            for g, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        out_rows.append(
            {
                "customer_code": cc,
                "gift_count": int(total_cnt),
                "gift_names": ", ".join(parts),
            }
        )
    return pd.DataFrame(out_rows, columns=cols)


def load_reward_deliveries(con: sqlite3.Connection) -> pd.DataFrame:
    """Load all recorded customer reward gift deliveries."""
    try:
        return pd.read_sql_query(
            """SELECT delivery_id, customer_code, customer_name, tier_lacs, gift_label,
                      delivered_by, delivered_at, notes
               FROM customer_reward_deliveries
               ORDER BY delivery_id DESC""",
            con,
        )
    except Exception:
        return pd.DataFrame()

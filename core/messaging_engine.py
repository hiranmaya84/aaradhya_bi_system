"""Segment-wise automated messaging, WhatsApp campaign links, and webhook dispatch engine."""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from core.action_engine import record_action_if_missing
from core.auth import require_permission
from core.database import load_customer_assignments, log_audit_event
from core.formatting import format_inr
from core.financial_reconciliation import (
    load_financial_customer_metrics,
    load_financial_reconciliation_runs,
)

_LOGGER = logging.getLogger("aaradhya_messaging")

CAMPAIGN_TYPES: tuple[str, ...] = (
    "Payment Recovery",
    "Offer Scheme",
    "Near-Expiry Scheme",
    "Dormant Reactivation",
    "Visit Reminder",
    "Custom Broadcast",
)

SEGMENT_OPTIONS: tuple[str, ...] = (
    "ALL",
    "Champions / Core",
    "Growing / Steady",
    "Regular",
    "At-Risk / Slowing",
    "Dormant / Inactive",
    "New",
)

DEFAULT_MESSAGE_TEMPLATES: list[dict[str, str]] = [
    {
        "name": "Payment Recovery · Standard",
        "campaign_type": "Payment Recovery",
        "target_segment": "ALL",
        "message_body": (
            "Namaste {customer_name},\n"
            "This is a gentle reminder from AAradhya Pharmaceuticals regarding your account balance "
            "of {closing_balance} (overdue: {overdue_amount}). Last recorded order: {last_order_date}.\n"
            "Kindly arrange payment via UPI/NEFT or share payment update with {rep_name}. Thank you!"
        ),
    },
    {
        "name": "Payment Recovery · Priority Partners",
        "campaign_type": "Payment Recovery",
        "target_segment": "Champions / Core",
        "message_body": (
            "Namaste {customer_name},\n"
            "Thank you for being a valued core partner of AAradhya Pharmaceuticals. "
            "A quick statement note: closing balance is {closing_balance} (due: {overdue_amount}). "
            "Your rep {rep_name} is scheduled on {next_visit_date} and can collect or reconcile any bill queries."
        ),
    },
    {
        "name": "Payment Recovery · Overdue Escalation",
        "campaign_type": "Payment Recovery",
        "target_segment": "At-Risk / Slowing",
        "message_body": (
            "Namaste {customer_name},\n"
            "Urgent ledger follow-up from AAradhya Pharmaceuticals: {overdue_amount} is overdue out of "
            "{closing_balance}. Please clear the due bills at the earliest to keep uninterrupted dispatch & credit limits active. "
            "Contact {rep_name} for assistance."
        ),
    },
    {
        "name": "Offer Scheme · General Trade",
        "campaign_type": "Offer Scheme",
        "target_segment": "ALL",
        "message_body": (
            "Namaste {customer_name}!\n"
            "Special Trade Offer from AAradhya Pharmaceuticals: {scheme_details}.\n"
            "Featured items: {offer_skus}.\n"
            "Reply here or inform {rep_name} (next visit: {next_visit_date}) to lock your scheme stock!"
        ),
    },
    {
        "name": "Offer Scheme · VIP Slab Bonus",
        "campaign_type": "Offer Scheme",
        "target_segment": "Champions / Core",
        "message_body": (
            "Namaste {customer_name},\n"
            "Exclusive Core Chemist Slab Benefit from AAradhya Pharmaceuticals!\n"
            "Scheme: {scheme_details}\n"
            "Recommended fast-movers for you: {top_skus}\n"
            "Offer packs: {offer_skus}. Book before your {next_visit_date} beat!"
        ),
    },
    {
        "name": "Near-Expiry Liquidation Scheme",
        "campaign_type": "Near-Expiry Scheme",
        "target_segment": "ALL",
        "message_body": (
            "Namaste {customer_name},\n"
            "Special Clearance Discount from AAradhya Pharmaceuticals on high-turn batches: {scheme_details}.\n"
            "Eligible items: {offer_skus}.\n"
            "Ideal for fast counter movement. Confirm quantity with {rep_name} today!"
        ),
    },
    {
        "name": "Dormant Chemist Win-Back",
        "campaign_type": "Dormant Reactivation",
        "target_segment": "Dormant / Inactive",
        "message_body": (
            "Namaste {customer_name},\n"
            "We missed servicing your counter at AAradhya Pharmaceuticals (last bill: {last_order_date}). "
            "Restart this week with special welcome benefit: {scheme_details} on {top_skus}.\n"
            "{rep_name} will visit on {next_visit_date} — let us know your requirement!"
        ),
    },
    {
        "name": "Scheduled Beat Visit Alert",
        "campaign_type": "Visit Reminder",
        "target_segment": "ALL",
        "message_body": (
            "Namaste {customer_name},\n"
            "Our representative {rep_name} is scheduled to visit your store on {next_visit_date} "
            "(AAradhya Pharmaceuticals). Please keep your indent / fast-moving list ({top_skus}) and "
            "payment update ({closing_balance}) ready."
        ),
    },
]

_SAFE_FORMAT_KEYS = (
    "customer_name",
    "party_name",
    "customer_code",
    "segment",
    "closing_balance",
    "total_outstanding",
    "overdue_amount",
    "bill_count",
    "oldest_bill_days",
    "invoice_no",
    "bill_amount",
    "due_date",
    "cd_deadline",
    "cd_percent",
    "last_payment_amount",
    "last_payment_date",
    "last_order_date",
    "next_visit_date",
    "visit_date",
    "rep_name",
    "top_skus",
    "offer_skus",
    "product_name",
    "pack_size",
    "company_name",
    "mrp",
    "scheme_details",
    "offer_details",
    "scheme_summary",
    "valid_till",
    "month_start_date",
    "area",
    "growth_pct",
    "days_since",
    "days_since_last_order",
    "total_sales",
)

BILINGUAL_SPREADSHEET_TEMPLATES: list[dict[str, str]] = [
    {
        "template_id": "TPL-01",
        "campaign_type": "Visit Reminder",
        "name": "Daily Scheduled Store Visit",
        "target_segment": "ALL",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Our representative {{rep_name}} will be visiting your store today ({{visit_date}}) from Aaradhya Pharmaceuticals.\n\n"
            "Please keep your regular requirement list ready. If you have any urgent stock requirement, reply here and we will prioritize it.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Aaj ({{visit_date}}) Aaradhya Pharmaceuticals se hamare representative {{rep_name}} aapke store par visit karenge.\n\n"
            "Kripya apni regular requirement list ready rakhein. Agar koi urgent stock chahiye toh yahin reply karein, hum priority par arrange kar denge.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
    },
    {
        "template_id": "TPL-02",
        "campaign_type": "Payment Recovery",
        "name": "Overdue Ledger Reminder",
        "target_segment": "ALL",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Gentle reminder regarding your account with Aaradhya Pharmaceuticals. As per our updated ledger:\n"
            "• Total Overdue: ₹{{overdue_amount}}\n"
            "• Pending Bills: {{bill_count}} (Oldest: {{oldest_bill_days}} days)\n\n"
            "Kindly arrange clearance at your earliest convenience or hand over the payment during our rep's next visit. Please ignore if already paid today.\n\n"
            "— Accounts Desk, Aaradhya Pharmaceuticals"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Aaradhya Pharmaceuticals ke saath aapke account ka ek gentle reminder hai. Updated ledger ke hisaab se:\n"
            "• Total Overdue: ₹{{overdue_amount}}\n"
            "• Pending Bills: {{bill_count}} (Sabse purana: {{oldest_bill_days}} din)\n\n"
            "Kripya jaldi clearance karwa dein ya hamare rep ke next visit par payment de dein. Agar aap aaj payment kar chuke hain toh kripya is message ko ignore karein.\n\n"
            "— Accounts Desk, Aaradhya Pharmaceuticals"
        ),
    },
    {
        "template_id": "TPL-03",
        "campaign_type": "Offer Scheme",
        "name": "Cash Discount / Pre-Due Nudge",
        "target_segment": "Low & Medium Risk",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Your invoice #{{invoice_no}} for ₹{{bill_amount}} is due on {{due_date}}.\n\n"
            "Clear this bill on or before {{cd_deadline}} to avail our {{cd_percent}}% Cash Discount / Prompt-Pay benefit. Reply \"CONFIRM\" if you would like our rep to collect today.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Aapka invoice #{{invoice_no}} (₹{{bill_amount}}) {{due_date}} ko due ho raha hai.\n\n"
            "Agar aap yeh bill {{cd_deadline}} tak clear karte hain, toh aapko {{cd_percent}}% Cash Discount / Prompt-Pay benefit milega. Aaj collection ke liye rep bhejne ke liye \"CONFIRM\" reply karein.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
    },
    {
        "template_id": "TPL-04",
        "campaign_type": "Offer Scheme",
        "name": "Weekly Partner Dead-Stock Offer",
        "target_segment": "Champions & Growth",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Exclusive Weekly Partner Scheme selected for your store (Valid till {{valid_till}}):\n"
            "• Product: {{product_name}} ({{pack_size}})\n"
            "• Special Offer: {{offer_details}}\n\n"
            "Limited stock allocated. Reply with your quantity or place the order with {{rep_name}} during this week's visit.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Aapke store ke liye special Weekly Partner Scheme select ki gayi hai (Valid till {{valid_till}}):\n"
            "• Product: {{product_name}} ({{pack_size}})\n"
            "• Special Offer: {{offer_details}}\n\n"
            "Limited stock available hai. Apni quantity yahin reply karein ya is hafte ke visit par {{rep_name}} ko order dein.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
    },
    {
        "template_id": "TPL-05",
        "campaign_type": "Near-Expiry Scheme",
        "name": "Company Promotion & Stock Push",
        "target_segment": "ALL",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Special wholesale push on {{company_name}} moving items this week:\n"
            "• Item: {{product_name}} | MRP: ₹{{mrp}}\n"
            "• Special Rate / Deal: {{scheme_summary}}\n\n"
            "Reply with your required boxes/strips to lock your stock before dispatch.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Is hafte {{company_name}} ke moving items par special wholesale deal chal rahi hai:\n"
            "• Item: {{product_name}} | MRP: ₹{{mrp}}\n"
            "• Special Rate / Deal: {{scheme_summary}}\n\n"
            "Dispatch se pehle apna stock book karne ke liye required boxes/strips reply karein.\n\n"
            "— Aaradhya Pharmaceuticals"
        ),
    },
    {
        "template_id": "TPL-06",
        "campaign_type": "Dormant Reactivation",
        "name": "Purchase / Reorder Reminder",
        "target_segment": "At-risk / nurture",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "We noticed it has been {{days_since_last_order}} days since your last order with Aaradhya Pharmaceuticals.\n\n"
            "Fresh stock of your regular items ({{top_skus}}) is available for immediate dispatch. Reply with your requirement or let us know if you need our updated company rate list.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Aaradhya Pharmaceuticals se aapke last order ko {{days_since_last_order}} din ho gaye hain.\n\n"
            "Aapke regular items ({{top_skus}}) ka fresh stock turant dispatch ke liye ready hai. Apna order yahin reply karein ya updated company rate list ke liye batayein.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
    },
    {
        "template_id": "TPL-09",
        "campaign_type": "Custom Broadcast",
        "name": "Monthly Statement & Rate List",
        "target_segment": "ALL",
        "en": (
            "Namaskar {{party_name}} Ji,\n\n"
            "Sharing your opening ledger summary as of {{month_start_date}} with Aaradhya Pharmaceuticals:\n"
            "• Open Bills: {{bill_count}} | Total Outstanding: ₹{{total_outstanding}}\n\n"
            "Our updated Company Product Catalog & seasonal rate list is now available. Reply \"CATALOG\" to receive the latest PDF.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
        "hinglish": (
            "Namaskar {{party_name}} Ji,\n\n"
            "{{month_start_date}} tak Aaradhya Pharmaceuticals ke saath aapke account ka ledger summary:\n"
            "• Open Bills: {{bill_count}} | Total Outstanding: ₹{{total_outstanding}}\n\n"
            "Hamara updated Company Product Catalog aur naya rate list ready hai. Latest PDF paane ke liye \"CATALOG\" reply karein.\n\n"
            "— Aaradhya Pharmaceuticals, Padampur"
        ),
    },
]

SPREADSHEET_AUTOMATION_CALENDAR: list[dict[str, Any]] = [
    {
        "name": "Beat Visit Reminder (RULE-02)",
        "campaign_type": "Visit Reminder",
        "schedule_type": "Daily",
        "run_day": "Mon-Sat",
        "run_time": "09:30",
        "template_name": "Daily Scheduled Store Visit",
        "segment_filter": "",
        "min_overdue": 0.0,
        "min_days_since": 0,
        "is_active": True,
    },
    {
        "name": "Live Ops Offer Scheme (RULE-03)",
        "campaign_type": "Offer Scheme",
        "schedule_type": "Weekly",
        "run_day": "Monday",
        "run_time": "10:00",
        "template_name": "Weekly Partner Dead-Stock Offer",
        "segment_filter": "Champions,Growth customer",
        "min_overdue": 0.0,
        "min_days_since": 0,
        "is_active": True,
    },
    {
        "name": "Payment Recovery Overdue (RULE-04)",
        "campaign_type": "Payment Recovery",
        "schedule_type": "Weekly",
        "run_day": "Tuesday",
        "run_time": "11:00",
        "template_name": "Overdue Ledger Reminder",
        "segment_filter": "",
        "min_overdue": 1000.0,
        "min_days_since": 0,
        "is_active": True,
    },
    {
        "name": "Near-Expiry / Company Stock Push (RULE-05)",
        "campaign_type": "Near-Expiry Scheme",
        "schedule_type": "Weekly",
        "run_day": "Wednesday",
        "run_time": "11:30",
        "template_name": "Company Promotion & Stock Push",
        "segment_filter": "Champions,Growth customer",
        "min_overdue": 0.0,
        "min_days_since": 0,
        "is_active": True,
    },
    {
        "name": "Cash Discount / Pre-Due Nudge (RULE-06)",
        "campaign_type": "Offer Scheme",
        "schedule_type": "Weekly",
        "run_day": "Thursday",
        "run_time": "10:30",
        "template_name": "Cash Discount / Pre-Due Nudge",
        "segment_filter": "",
        "min_overdue": 0.0,
        "min_days_since": 0,
        "is_active": True,
    },
    {
        "name": "Win-Back / Quiet Store (RULE-07)",
        "campaign_type": "Dormant Reactivation",
        "schedule_type": "Weekly",
        "run_day": "Friday",
        "run_time": "16:00",
        "template_name": "Purchase / Reorder Reminder",
        "segment_filter": "At-risk / nurture,Reactivation priority,Dormant / Inactive",
        "min_overdue": 0.0,
        "min_days_since": 21,
        "is_active": True,
    },
    {
        "name": "Monthly Statement & Rate List (RULE-11)",
        "campaign_type": "Custom Broadcast",
        "schedule_type": "Monthly",
        "run_day": "1st",
        "run_time": "10:00",
        "template_name": "Monthly Statement & Rate List",
        "segment_filter": "",
        "min_overdue": 0.0,
        "min_days_since": 0,
        "is_active": True,
    },
]


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def normalize_whatsapp_phone(phone: str, default_country: str = "91") -> str:
    """Normalize a phone string to WhatsApp international digits without leading '+'."""
    raw = str(phone or "").strip()
    if raw.lower() in ("", "nan", "none", "null"):
        return ""
    raw = re.sub(r"\.0+$", "", raw)
    digits = re.sub(r"\D+", "", raw)
    if not digits:
        return ""
    if len(digits) == 11 and digits.endswith("0") and digits[0] in ("6", "7", "8", "9"):
        digits = digits[:-1]
    if len(digits) == 10:
        return f"{default_country}{digits}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"{default_country}{digits[1:]}"
    return digits


def build_whatsapp_link(phone: str, text: str) -> str:
    """Return a pre-filled click-to-chat WhatsApp deep link."""
    norm = normalize_whatsapp_phone(phone)
    encoded = urllib.parse.quote(str(text or ""), safe="")
    if norm:
        return f"https://wa.me/{norm}?text={encoded}"
    return f"https://wa.me/?text={encoded}"


def seed_default_message_templates(con: sqlite3.Connection, actor: str = "system") -> int:
    """Seed built-in segment-aware templates if message_templates is empty."""
    cnt = int(con.execute("SELECT COUNT(*) FROM message_templates").fetchone()[0])
    if cnt > 0:
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    for tpl in DEFAULT_MESSAGE_TEMPLATES:
        con.execute(
            """INSERT OR IGNORE INTO message_templates
               (name, campaign_type, target_segment, message_body, is_active, created_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
            (
                tpl["name"],
                tpl["campaign_type"],
                tpl["target_segment"],
                tpl["message_body"],
                actor or "system",
                now,
                now,
            ),
        )
    con.commit()
    return len(DEFAULT_MESSAGE_TEMPLATES)


def seed_spreadsheet_templates(
    con: sqlite3.Connection,
    *,
    language: str = "en",
    replace_existing: bool = False,
    actor: str = "system",
) -> int:
    """Install or switch the 9 bilingual (English / Hinglish) WhatsApp templates."""
    lang_key = "hinglish" if str(language or "en").strip().lower().startswith("hi") else "en"
    now = datetime.now().isoformat(timespec="seconds")
    changed = 0
    for tpl in BILINGUAL_SPREADSHEET_TEMPLATES:
        body = tpl[lang_key]
        if replace_existing:
            con.execute(
                """INSERT INTO message_templates
                   (name, campaign_type, target_segment, message_body, is_active, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                       campaign_type=excluded.campaign_type,
                       target_segment=excluded.target_segment,
                       message_body=excluded.message_body,
                       is_active=1,
                       updated_at=excluded.updated_at""",
                (tpl["name"], tpl["campaign_type"], tpl["target_segment"], body, actor or "system", now, now),
            )
            changed += 1
        else:
            cur = con.execute(
                """INSERT OR IGNORE INTO message_templates
                   (name, campaign_type, target_segment, message_body, is_active, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
                (tpl["name"], tpl["campaign_type"], tpl["target_segment"], body, actor or "system", now, now),
            )
            if cur.rowcount and cur.rowcount > 0:
                changed += 1
    con.commit()
    return changed


def seed_automation_calendar_rules(con: sqlite3.Connection, *, actor: str = "system") -> int:
    """Seed the Mon-Sat / Monthly WhatsApp Automation Calendar rules if not already present."""
    now = datetime.now().isoformat(timespec="seconds")
    existing = {
        str(row[0] or "").strip().lower()
        for row in con.execute("SELECT name FROM campaign_automation_rules").fetchall()
    }
    inserted = 0
    for r in SPREADSHEET_AUTOMATION_CALENDAR:
        if r["name"].strip().lower() in existing:
            continue
        con.execute(
            """INSERT INTO campaign_automation_rules
               (name, campaign_type, area_filter, segment_filter, min_overdue, min_days_since,
                template_name, scheme_details, offer_skus, schedule_type, run_day, run_time,
                delivery_mode, create_followup_task, is_active, created_by, created_at, updated_at)
               VALUES (?, ?, '', ?, ?, ?, ?, '', '', ?, ?, ?, 'Queue & Webhook If Enabled', 1, ?, ?, ?, ?)""",
            (
                r["name"],
                r["campaign_type"],
                r["segment_filter"],
                float(r["min_overdue"]),
                int(r["min_days_since"]),
                r["template_name"],
                r["schedule_type"],
                r["run_day"],
                r["run_time"],
                1 if r["is_active"] else 0,
                actor or "system",
                now,
                now,
            ),
        )
        inserted += 1
    con.commit()
    return inserted


def load_message_templates(con: sqlite3.Connection, *, active_only: bool = False) -> pd.DataFrame:
    """Load configured message templates ordered by campaign_type and target_segment."""
    seed_default_message_templates(con)
    where = "WHERE is_active = 1" if active_only else ""
    return pd.read_sql_query(
        f"""SELECT template_id, name, campaign_type, target_segment, message_body,
                   is_active, created_by, created_at, updated_at
            FROM message_templates
            {where}
            ORDER BY campaign_type ASC,
                     CASE WHEN target_segment = 'ALL' THEN 1 ELSE 0 END ASC,
                     template_id ASC""",
        con,
    )


def upsert_message_template(
    con: sqlite3.Connection,
    *,
    name: str,
    campaign_type: str,
    target_segment: str,
    message_body: str,
    is_active: bool = True,
    acting_user_id: int | None = None,
    actor: str = "",
) -> int:
    """Create or update a segment-targeted message template."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    clean_name = name.strip()
    clean_body = message_body.strip()
    if not clean_name:
        raise ValueError("Template name is required.")
    if not clean_body:
        raise ValueError("Template message body cannot be empty.")
    eff_actor = actor.strip() or (acting_user["username"] if acting_user else "system")
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO message_templates
           (name, campaign_type, target_segment, message_body, is_active, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               campaign_type=excluded.campaign_type,
               target_segment=excluded.target_segment,
               message_body=excluded.message_body,
               is_active=excluded.is_active,
               updated_at=excluded.updated_at""",
        (
            clean_name,
            campaign_type.strip() or "Custom Broadcast",
            target_segment.strip() or "ALL",
            clean_body,
            1 if is_active else 0,
            eff_actor,
            now,
            now,
        ),
    )
    tid = int(
        con.execute("SELECT template_id FROM message_templates WHERE name=?", (clean_name,)).fetchone()[0]
    )
    log_audit_event(
        con,
        action="message_template_saved",
        actor=eff_actor,
        entity_type="message_templates",
        entity_id=str(tid),
        details={"name": clean_name, "campaign_type": campaign_type, "target_segment": target_segment},
    )
    con.commit()
    return tid


def delete_message_template(
    con: sqlite3.Connection,
    *,
    template_id: int,
    acting_user_id: int | None = None,
) -> None:
    """Delete a message template."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    con.execute("DELETE FROM message_templates WHERE template_id=?", (int(template_id),))
    log_audit_event(
        con,
        action="message_template_deleted",
        actor=acting_user["username"] if acting_user else "system",
        entity_type="message_templates",
        entity_id=str(template_id),
    )
    con.commit()


def load_messaging_webhook_settings(con: sqlite3.Connection) -> dict[str, Any]:
    """Load persisted WhatsApp / Webhook dispatch settings from module_config."""
    row = con.execute(
        "SELECT config_value FROM module_config WHERE config_key='messaging_automation'"
    ).fetchone()
    env_waha_url = str(os.environ.get("WAHA_BASE_URL") or "").strip().rstrip("/")
    env_waha_key = str(os.environ.get("WAHA_API_KEY") or "").strip()
    defaults: dict[str, Any] = {
        "gateway_mode": "waha" if env_waha_url else "aarawacrm",
        "webhook_enabled": False,
        "webhook_url": "",
        "auth_token": "",
        "aarawacrm_base_url": "",
        "aarawacrm_api_key": "",
        "waha_base_url": env_waha_url,
        "waha_api_key": env_waha_key,
        "waha_session": "default",
        "default_country_code": "91",
        "auto_include_near_expiry": True,
    }
    if not row or not row[0]:
        return defaults
    try:
        parsed = json.loads(row[0])
        if isinstance(parsed, dict):
            defaults.update(parsed)
    except Exception:
        pass
    if not str(defaults.get("waha_base_url") or "").strip() and env_waha_url:
        defaults["waha_base_url"] = env_waha_url
    if not str(defaults.get("waha_api_key") or "").strip() and env_waha_key:
        defaults["waha_api_key"] = env_waha_key
    if not str(defaults.get("waha_session") or "").strip():
        defaults["waha_session"] = "default"
    return defaults


def save_messaging_webhook_settings(
    con: sqlite3.Connection,
    settings: dict[str, Any],
    *,
    acting_user_id: int | None = None,
) -> None:
    """Persist WhatsApp / Webhook dispatch settings in module_config."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    actor = acting_user["username"] if acting_user else "system"
    now = datetime.now().isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO module_config(config_key, config_value, updated_by, updated_at, config_version)
           VALUES ('messaging_automation', ?, ?, ?, '2.4.0')
           ON CONFLICT(config_key) DO UPDATE SET
               config_value=excluded.config_value,
               updated_by=excluded.updated_by,
               updated_at=excluded.updated_at,
               config_version=excluded.config_version""",
        (json.dumps(settings, ensure_ascii=False), actor, now),
    )
    con.commit()


def import_customer_whatsapp_numbers(
    con: sqlite3.Connection,
    df: pd.DataFrame,
    *,
    acting_user_id: int | None = None,
) -> tuple[int, list[str]]:
    """Bulk update party WhatsApp numbers into customer_assignments without clobbering existing fields."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    if df is None or df.empty:
        return 0, ["Uploaded table is empty."]
    norm_cols = {str(c).strip().lower(): c for c in df.columns}
    code_col = next((norm_cols[k] for k in ("customer_code", "code", "party_code", "scode") if k in norm_cols), None)
    phone_col = next(
        (norm_cols[k] for k in ("whatsapp_number", "whatsapp", "phone", "mobile", "contact") if k in norm_cols),
        None,
    )
    if not code_col or not phone_col:
        return 0, ["CSV must include a customer code column (`customer_code` or `code`) and a phone column (`whatsapp_number` or `phone`)."]

    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    errors: list[str] = []
    for idx, row in df.iterrows():
        code = str(row.get(code_col) or "").strip()
        raw_phone = str(row.get(phone_col) or "").strip()
        norm_phone = normalize_whatsapp_phone(raw_phone)
        if not code:
            continue
        if raw_phone and len(norm_phone) < 10:
            errors.append(f"Row {idx + 1} ({code}): invalid phone '{raw_phone}'")
            continue
        con.execute(
            """INSERT INTO customer_assignments(customer_code, assigned_rep, territory, whatsapp_number, updated_at)
               VALUES (?, '', '', ?, ?)
               ON CONFLICT(customer_code) DO UPDATE SET
                   whatsapp_number=excluded.whatsapp_number,
                   updated_at=excluded.updated_at""",
            (code, norm_phone or raw_phone, now),
        )
        updated += 1
    log_audit_event(
        con,
        action="whatsapp_numbers_imported",
        actor=acting_user["username"] if acting_user else "system",
        entity_type="customer_assignments",
        details={"updated_count": updated, "error_count": len(errors)},
    )
    con.commit()
    return updated, errors


def _load_top_skus_by_customer(con: sqlite3.Connection, snapshot_key: str) -> dict[str, str]:
    """Return top 3 historical SKU names per customer code."""
    if not snapshot_key:
        return {}
    try:
        df = pd.read_sql_query(
            """SELECT customer_code, COALESCE(NULLIF(TRIM(product_name), ''), product_code) AS pname,
                      SUM(ABS(COALESCE(line_amount, 0))) AS amt
               FROM invoice_lines
               WHERE snapshot_key=?
               GROUP BY customer_code, pname
               ORDER BY customer_code ASC, amt DESC""",
            con,
            params=(snapshot_key,),
        )
    except Exception as exc:
        _LOGGER.warning("Failed loading top SKUs for snapshot %s: %s", snapshot_key, exc)
        return {}
    if df.empty:
        return {}
    out: dict[str, str] = {}
    for code, grp in df.groupby("customer_code"):
        out[str(code)] = ", ".join(grp["pname"].head(3).astype(str).tolist())
    return out


def build_rep_morning_digest(
    con: sqlite3.Connection,
    *,
    rep_name: str,
    today_date: str | None = None,
) -> dict[str, Any]:
    """Build a morning WhatsApp/SMS digest for a field representative (today's visits + due tasks)."""
    rep_clean = rep_name.strip()
    rep_l = rep_clean.lower()
    today_str = str(today_date or datetime.now().strftime("%Y-%m-%d")).strip()

    tickets = con.execute(
        """SELECT ticket_id, customer_code, customer_name, scheduled_date, status
           FROM visit_tickets
           WHERE LOWER(TRIM(associate_name)) = ?
             AND status IN ('Open', 'In Progress', 'Rescheduled')
             AND scheduled_date <= ?
           ORDER BY scheduled_date ASC LIMIT 15""",
        (rep_l, today_str),
    ).fetchall()

    tasks = con.execute(
        """SELECT action_id, customer_code, customer_name, suggested_action, due_date, status
           FROM actions
           WHERE LOWER(TRIM(assigned_to)) = ?
             AND status IN ('Pending', 'Open', 'Assigned', 'In Progress')
             AND (due_date IS NULL OR due_date = '' OR due_date <= ?)
           ORDER BY due_date ASC LIMIT 15""",
        (rep_l, today_str),
    ).fetchall()

    lines = [
        f"*Aaradhya Morning Digest — {rep_clean} ({today_str})*",
        f"• Today's / Due Store Visits: {len(tickets)}",
    ]
    for tid, ccode, cname, sdt, st in tickets[:6]:
        lines.append(f"  - #{tid} {cname} ({ccode}) • {sdt} [{st}]")
    lines.append(f"• Due / Pending Tasks: {len(tasks)}")
    for aid, ccode, cname, ctx, ddt, st in tasks[:6]:
        lines.append(f"  - Task #{aid} {cname} ({ccode}): {str(ctx or '')[:45]} • Due {ddt or '-'}")

    return {
        "rep_name": rep_clean,
        "today_date": today_str,
        "tickets_due_count": len(tickets),
        "tasks_due_count": len(tasks),
        "message_text": "\n".join(lines),
    }


def _load_near_expiry_offer_skus(con: sqlite3.Connection, snapshot_key: str, limit: int = 5) -> str:
    """Return comma-separated near-expiry SKUs from inventory_batches if available."""
    try:
        df = pd.read_sql_query(
            """SELECT DISTINCT COALESCE(NULLIF(TRIM(ip.product_name), ''), ib.product_code) AS pname,
                      ib.expiry_date
               FROM inventory_batches ib
               LEFT JOIN inventory_products ip ON ip.product_code = ib.product_code
               WHERE ib.snapshot_key=? AND COALESCE(ib.quantity, 0) > 0 AND ib.expiry_date IS NOT NULL
               ORDER BY ib.expiry_date ASC
               LIMIT ?""",
            con,
            params=(snapshot_key, int(limit)),
        )
        if not df.empty:
            return ", ".join(df["pname"].astype(str).tolist())
    except Exception as exc:
        _LOGGER.warning("Failed loading near-expiry SKUs for %s: %s", snapshot_key, exc)
    return ""


def _pick_template_for_segment(
    templates_df: pd.DataFrame, campaign_type: str, segment: str
) -> dict[str, str]:
    """Pick the most specific active template matching (campaign_type, segment), falling back to ALL."""
    sub = templates_df[templates_df["campaign_type"] == campaign_type]
    if sub.empty:
        sub = templates_df
    if sub.empty:
        return {
            "name": campaign_type,
            "message_body": (
                "Namaste {customer_name}, update from AAradhya Pharmaceuticals: {scheme_details} "
                "Balance: {closing_balance}."
            ),
        }
    seg_lower = str(segment or "").strip().lower()
    for _, r in sub.iterrows():
        tseg = str(r.get("target_segment") or "").strip().lower()
        if tseg and tseg != "all" and (tseg == seg_lower or tseg.split("/")[0].strip() in seg_lower or seg_lower in tseg):
            return {"name": str(r["name"]), "message_body": str(r["message_body"])}
    all_rows = sub[sub["target_segment"].astype(str).str.strip().str.upper() == "ALL"]
    pick = all_rows.iloc[0] if not all_rows.empty else sub.iloc[0]
    return {"name": str(pick["name"]), "message_body": str(pick["message_body"])}


def render_template_message(template_body: str, context: dict[str, Any]) -> str:
    """Render a message template safely supporting both {{double_brace}} and {single_brace} placeholders."""
    safe_ctx = _SafeDict({k: str(v or "") for k, v in context.items()})
    rendered = re.sub(
        r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}",
        lambda m: str(safe_ctx.get(m.group(1), "")),
        str(template_body or ""),
    )
    try:
        return rendered.format_map(safe_ctx).strip()
    except Exception:
        for k in _SAFE_FORMAT_KEYS:
            rendered = rendered.replace("{" + k + "}", str(safe_ctx.get(k, "")))
        return rendered.strip()


def _load_financial_lookup(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return closing_balance, verified_overdue, bill_count, oldest_bill_days, and risk_tier per customer_code."""
    try:
        runs = load_financial_reconciliation_runs(con)
        if runs.empty:
            return {}
        rid = int(runs.iloc[0]["run_id"])
        fdf = load_financial_customer_metrics(con, rid)
        if fdf.empty:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for _, fr in fdf.iterrows():
            ac = str(fr.get("account_code") or "").strip().upper()
            if not ac:
                continue
            ov = (
                float(fr.get("bucket_1_30") or 0)
                + float(fr.get("bucket_31_60") or 0)
                + float(fr.get("bucket_61_90") or 0)
                + float(fr.get("bucket_90_plus") or 0)
            )
            out[ac] = {
                "closing_balance": float(fr.get("ledger_closing") or 0),
                "overdue_amount": ov if str(fr.get("reconciliation_status") or "") == "Reconciled" else 0.0,
                "bill_count": int(fr.get("open_bill_count") or fr.get("bill_count") or 0),
                "oldest_bill_days": int(fr.get("max_overdue_days") or fr.get("oldest_overdue_days") or 0),
                "risk_tier": str(fr.get("risk_tier") or "Low"),
            }
        return out
    except Exception as exc:
        _LOGGER.warning("Failed loading financial metrics lookup: %s", exc)
        return {}


def _weekly_promo_counts(con: sqlite3.Connection, now_dt: datetime | None = None) -> dict[str, int]:
    """Count non-visit WhatsApp messages sent per customer_code in the last 7 days (Weekly Cap Guardrail)."""
    cutoff = ((now_dt or datetime.now()) - timedelta(days=7)).isoformat(timespec="seconds")
    counts: dict[str, int] = {}
    try:
        rows = con.execute(
            """SELECT customer_code, campaign_type
               FROM message_dispatch_log
               WHERE status = 'Sent' AND dispatched_at >= ?""",
            (cutoff,),
        ).fetchall()
        for ccode, ctype in rows:
            ct_low = str(ctype or "").lower()
            if "visit" in ct_low:
                continue
            key = str(ccode or "").strip().upper()
            if key:
                counts[key] = counts.get(key, 0) + 1
    except Exception:
        pass
    return counts


def _recent_commitment_customers(con: sqlite3.Connection, *, hours: int = 48, now_dt: datetime | None = None) -> set[str]:
    """Return customer_codes with an active payment commitment logged within the last `hours` hours."""
    cutoff = ((now_dt or datetime.now()) - timedelta(hours=hours)).isoformat(timespec="seconds")
    out: set[str] = set()
    try:
        rows = con.execute(
            """SELECT DISTINCT account_code
               FROM commitments
               WHERE status IN ('Open', 'Promised', 'Rescheduled')
                 AND COALESCE(updated_at, created_at, '') >= ?""",
            (cutoff,),
        ).fetchall()
        for (ac,) in rows:
            s = str(ac or "").strip().upper()
            if s:
                out.add(s)
    except Exception:
        pass
    return out


def build_campaign_audience(
    con: sqlite3.Connection,
    snapshot_key: str,
    cust_df: pd.DataFrame,
    *,
    campaign_type: str,
    segment_filter: list[str] | None = None,
    area_filter: list[str] | None = None,
    rep_filter: list[str] | None = None,
    min_growth_pct: float | None = None,
    max_growth_pct: float | None = None,
    min_days_since: int = 0,
    max_days_since: int | None = None,
    min_overdue: float = 0.0,
    min_closing_balance: float = 0.0,
    scheme_details: str = "",
    offer_skus: str = "",
    template_override: str | None = None,
    enforce_guardrails: bool = False,
) -> pd.DataFrame:
    """Build multi-segmented (behaviour, area, growth rate, recency, dues) campaign rows."""
    if cust_df is None or cust_df.empty:
        return pd.DataFrame()

    templates_df = load_message_templates(con, active_only=True)
    assigns = load_customer_assignments(con)
    asgn_map = assigns.set_index("customer_code").to_dict("index") if not assigns.empty else {}
    fin_map = _load_financial_lookup(con)
    top_skus_map = _load_top_skus_by_customer(con, snapshot_key)
    promo_counts = _weekly_promo_counts(con) if enforce_guardrails else {}
    recent_commitments = _recent_commitment_customers(con, hours=48) if enforce_guardrails else set()
    camp_low = campaign_type.lower()
    is_visit_camp = "visit" in camp_low
    is_payment_camp = "payment" in camp_low
    is_offer_camp = ("offer" in camp_low) or ("scheme" in camp_low)
    valid_till_str = (datetime.now() + timedelta(days=7)).strftime("%d-%b-%Y")
    month_start_str = datetime.now().strftime("01-%b-%Y")
    eff_offer_skus = offer_skus.strip() or (
        _load_near_expiry_offer_skus(con, snapshot_key) if campaign_type == "Near-Expiry Scheme" else "Top seasonal packs"
    )
    eff_scheme = scheme_details.strip() or (
        "Special trade slab + extra free goods on select packs"
        if "Scheme" in campaign_type or "Reactivation" in campaign_type
        else "Standard credit & priority dispatch"
    )

    area_set = {a.strip().lower() for a in (area_filter or []) if a.strip()}
    df = cust_df.copy()
    if segment_filter and "segment" in df.columns:
        df = df[df["segment"].isin(segment_filter)]

    rows: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        code = str(r.get("code") or "").strip()
        a = asgn_map.get(code, {})
        rep = str(a.get("assigned_rep") or "").strip()
        if rep_filter and rep not in rep_filter:
            continue

        area_val = str(r.get("area") or r.get("city") or r.get("location") or a.get("territory") or "").strip()
        if area_set:
            cands = {
                str(r.get("area") or "").strip().lower(),
                str(r.get("city") or "").strip().lower(),
                str(r.get("location") or "").strip().lower(),
                str(a.get("territory") or "").strip().lower(),
            }
            if not (cands & area_set):
                continue

        g_raw = pd.to_numeric(r.get("trend_pct"), errors="coerce")
        growth_pct = float(g_raw) if pd.notna(g_raw) else None
        if min_growth_pct is not None and (growth_pct is None or growth_pct < float(min_growth_pct)):
            continue
        if max_growth_pct is not None and (growth_pct is None or growth_pct > float(max_growth_pct)):
            continue

        _ds_raw = pd.to_numeric(r.get("days_since"), errors="coerce")
        days_since = int(_ds_raw) if pd.notna(_ds_raw) else 0
        if days_since < int(min_days_since):
            continue
        if max_days_since is not None and days_since > int(max_days_since):
            continue

        finfo = fin_map.get(code.upper(), {})
        closing = float(r.get("closing_balance") if r.get("closing_balance") is not None else finfo.get("closing_balance", 0.0))
        overdue = float(r.get("overdue_amount") if r.get("overdue_amount") is not None else finfo.get("overdue_amount", 0.0))
        risk_tier = str(r.get("risk_tier") or finfo.get("risk_tier") or "Low")
        if overdue < float(min_overdue) or closing < float(min_closing_balance):
            continue
        if enforce_guardrails:
            if not is_visit_camp and promo_counts.get(code.upper(), 0) >= 2:
                continue
            if is_payment_camp and code.upper() in recent_commitments:
                continue
            if is_offer_camp and risk_tier.strip().lower() == "critical":
                continue

        seg = str(r.get("segment") or "Regular").strip()
        picked = (
            {"name": "Custom Inline Template", "message_body": template_override}
            if template_override and template_override.strip()
            else _pick_template_for_segment(templates_df, campaign_type, seg)
        )
        phone = normalize_whatsapp_phone(str(a.get("whatsapp_number") or ""))
        next_v = str(a.get("next_visit_date") or "upcoming beat")
        total_sales = float(pd.to_numeric(r.get("total_sales"), errors="coerce") or 0.0)
        last_ord_dt = str(r.get("last_order_date") or r.get("last_purchase") or "N/A")
        cname_val = str(r.get("customer_name") or code)
        ctx = {
            "customer_name": cname_val,
            "party_name": cname_val,
            "customer_code": code,
            "segment": seg,
            "area": area_val or "General",
            "growth_pct": f"{growth_pct:+.1f}%" if growth_pct is not None else "N/A",
            "days_since": str(days_since),
            "days_since_last_order": str(days_since),
            "total_sales": format_inr(total_sales),
            "closing_balance": format_inr(closing),
            "total_outstanding": f"{closing:,.0f}",
            "overdue_amount": f"{overdue:,.0f}",
            "bill_count": str(int(finfo.get("bill_count") or 0)),
            "oldest_bill_days": str(int(finfo.get("oldest_bill_days") or 0)),
            "last_payment_amount": format_inr(float(r.get("last_payment_amount") or 0.0)),
            "last_payment_date": str(r.get("last_payment_date") or "N/A"),
            "last_order_date": last_ord_dt,
            "next_visit_date": next_v,
            "visit_date": next_v,
            "rep_name": rep or "our sales representative",
            "top_skus": top_skus_map.get(code, "your regular fast-moving SKUs"),
            "offer_skus": eff_offer_skus,
            "product_name": eff_offer_skus,
            "pack_size": "Standard Pack",
            "company_name": "Partner Pharma",
            "mrp": "-",
            "scheme_details": eff_scheme,
            "offer_details": eff_scheme,
            "scheme_summary": eff_scheme,
            "valid_till": valid_till_str,
            "month_start_date": month_start_str,
        }
        msg_text = render_template_message(picked["message_body"], ctx)
        rows.append(
            {
                "customer_code": code,
                "customer_name": ctx["customer_name"],
                "area": area_val,
                "segment": seg,
                "growth_pct": growth_pct,
                "days_since": days_since,
                "total_sales": total_sales,
                "assigned_rep": rep,
                "whatsapp_number": phone,
                "closing_balance": closing,
                "overdue_amount": overdue,
                "next_visit_date": next_v,
                "campaign_type": campaign_type,
                "template_name": picked["name"],
                "rendered_message": msg_text,
                "whatsapp_url": build_whatsapp_link(phone, msg_text),
            }
        )
    return pd.DataFrame(rows)


def record_message_dispatch(
    con: sqlite3.Connection,
    *,
    customer_code: str,
    customer_name: str = "",
    recipient_phone: str = "",
    segment: str = "",
    campaign_type: str,
    template_name: str = "",
    message_text: str,
    channel: str = "WhatsApp",
    status: str = "Queued",
    dispatched_by: str,
    snapshot_key: str = "",
    client_uuid: str | None = None,
    error_message: str = "",
) -> int:
    """Persist a message dispatch event idempotently (supports offline sync client_uuid)."""
    clean_uuid = str(client_uuid or "").strip() or None
    if clean_uuid:
        existing = con.execute(
            "SELECT msg_id FROM message_dispatch_log WHERE client_uuid=?", (clean_uuid,)
        ).fetchone()
        if existing:
            return int(existing[0])

    eff_name = customer_name.strip()
    if not eff_name:
        row = con.execute(
            "SELECT customer_name FROM customers WHERE code=? ORDER BY rowid DESC LIMIT 1",
            (customer_code,),
        ).fetchone()
        eff_name = str(row[0]) if row else customer_code

    norm_phone = normalize_whatsapp_phone(recipient_phone) or recipient_phone.strip()
    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute(
        """INSERT INTO message_dispatch_log
           (client_uuid, customer_code, customer_name, recipient_phone, segment, campaign_type,
            template_name, message_text, channel, status, dispatched_by, dispatched_at, snapshot_key, error_message)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            clean_uuid,
            customer_code.strip(),
            eff_name,
            norm_phone,
            segment.strip(),
            campaign_type.strip() or "Custom Broadcast",
            template_name.strip(),
            message_text.strip(),
            channel.strip() or "WhatsApp",
            status.strip() or "Queued",
            dispatched_by.strip() or "system",
            now,
            snapshot_key.strip(),
            error_message.strip(),
        ),
    )
    msg_id = int(cur.lastrowid)
    con.commit()
    return msg_id


def dispatch_webhook_batch(
    con: sqlite3.Connection,
    audience_df: pd.DataFrame,
    *,
    webhook_url: str,
    auth_token: str = "",
    channel: str = "WhatsApp Webhook API",
    actor: str = "system",
    snapshot_key: str = "",
    timeout: int = 8,
) -> dict[str, int]:
    """POST personalized campaign payloads to an external WhatsApp/SMS webhook and log results."""
    url = str(webhook_url or "").strip()
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("Webhook URL must start with https:// or http://")
    if audience_df is None or audience_df.empty:
        return {"sent": 0, "failed": 0, "skipped_no_phone": 0}

    sent = 0
    failed = 0
    skipped = 0
    for _, row in audience_df.iterrows():
        phone = normalize_whatsapp_phone(str(row.get("whatsapp_number") or ""))
        if not phone:
            skipped += 1
            continue
        payload = json.dumps(
            {
                "customer_code": str(row.get("customer_code") or ""),
                "customer_name": str(row.get("customer_name") or ""),
                "recipient_phone": phone,
                "segment": str(row.get("segment") or ""),
                "campaign_type": str(row.get("campaign_type") or ""),
                "template_name": str(row.get("template_name") or ""),
                "message_text": str(row.get("rendered_message") or ""),
                "channel": "WhatsApp",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if auth_token.strip():
            headers["Authorization"] = f"Bearer {auth_token.strip()}"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        status = "Sent"
        err = ""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if int(getattr(resp, "status", 200)) >= 400:
                    status = "Failed"
                    err = f"HTTP {resp.status}"
        except urllib.error.URLError as exc:
            status = "Failed"
            err = str(exc.reason or exc)
        except Exception as exc:
            status = "Failed"
            err = str(exc)

        if status == "Sent":
            sent += 1
        else:
            failed += 1

        record_message_dispatch(
            con,
            customer_code=str(row.get("customer_code") or ""),
            customer_name=str(row.get("customer_name") or ""),
            recipient_phone=phone,
            segment=str(row.get("segment") or ""),
            campaign_type=str(row.get("campaign_type") or ""),
            template_name=str(row.get("template_name") or ""),
            message_text=str(row.get("rendered_message") or ""),
            channel=channel,
            status=status,
            dispatched_by=actor,
            snapshot_key=snapshot_key,
            error_message=err,
        )
    return {"sent": sent, "failed": failed, "skipped_no_phone": skipped}


def _format_e164(phone: str, default_country_code: str = "91") -> str:
    """Format a phone number into E.164 (+<cc><number>) as required by AaraWACRM /api/v1."""
    norm = normalize_whatsapp_phone(phone, default_country=default_country_code)
    return f"+{norm}" if norm else ""


def test_aarawacrm_connection(
    base_url: str,
    api_key: str,
    *,
    timeout: int = 8,
) -> dict[str, Any]:
    """Verify AaraWACRM API key and connectivity via GET /api/v1/me."""
    base = str(base_url or "").strip().rstrip("/")
    key = str(api_key or "").strip()
    if not (base.startswith("https://") or base.startswith("http://")):
        return {"ok": False, "error": "AaraWACRM Base URL must start with https:// or http://"}
    if not key:
        return {"ok": False, "error": "AaraWACRM API key (Bearer token) is required."}
    req = urllib.request.Request(
        f"{base}/api/v1/me",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
            return {"ok": True, "status": int(getattr(resp, "status", 200)), "data": body.get("data", body)}
    except urllib.error.HTTPError as exc:
        err_txt = exc.read().decode("utf-8", "replace")
        return {"ok": False, "status": int(exc.code), "error": err_txt or str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def sync_contacts_to_aarawacrm(
    con: sqlite3.Connection,
    cust_df: pd.DataFrame,
    *,
    base_url: str,
    api_key: str,
    default_country_code: str = "91",
    timeout: int = 8,
) -> dict[str, int]:
    """Sync customers with WhatsApp numbers to AaraWACRM via POST /api/v1/contacts."""
    base = str(base_url or "").strip().rstrip("/")
    key = str(api_key or "").strip()
    if not (base.startswith("https://") or base.startswith("http://")):
        raise ValueError("AaraWACRM Base URL must start with https:// or http://")
    if not key:
        raise ValueError("AaraWACRM API key is required.")
    if cust_df is None or cust_df.empty:
        return {"synced": 0, "failed": 0, "skipped_no_phone": 0}

    assigns = load_customer_assignments(con)
    phone_map = (
        assigns.set_index("customer_code")["whatsapp_number"].to_dict()
        if not assigns.empty and "whatsapp_number" in assigns.columns
        else {}
    )
    synced = 0
    failed = 0
    skipped = 0
    for _, r in cust_df.iterrows():
        code = str(r.get("code") or r.get("customer_code") or "").strip()
        raw_phone = str(r.get("whatsapp_number") or phone_map.get(code, "") or "").strip()
        e164 = _format_e164(raw_phone, default_country_code=default_country_code)
        if not e164:
            skipped += 1
            continue
        payload = json.dumps(
            {
                "phone": e164,
                "name": str(r.get("customer_name") or code),
                "tags": [t for t in [str(r.get("segment") or "").strip(), str(r.get("city") or "").strip()] if t],
                "custom_fields": {"customer_code": code},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/v1/contacts",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if int(getattr(resp, "status", 200)) < 400:
                    synced += 1
                else:
                    failed += 1
        except Exception:
            failed += 1
    return {"synced": synced, "failed": failed, "skipped_no_phone": skipped}


def dispatch_aarawacrm_batch(
    con: sqlite3.Connection,
    audience_df: pd.DataFrame,
    *,
    base_url: str,
    api_key: str,
    default_country_code: str = "91",
    channel: str = "AaraWACRM (/api/v1)",
    actor: str = "system",
    snapshot_key: str = "",
    timeout: int = 10,
) -> dict[str, int]:
    """Send personalized WhatsApp messages via AaraWACRM POST /api/v1/messages and log results."""
    base = str(base_url or "").strip().rstrip("/")
    key = str(api_key or "").strip()
    if not (base.startswith("https://") or base.startswith("http://")):
        raise ValueError("AaraWACRM Base URL must start with https:// or http://")
    if not key:
        raise ValueError("AaraWACRM API key is required.")
    if audience_df is None or audience_df.empty:
        return {"sent": 0, "failed": 0, "skipped_no_phone": 0}

    endpoint = f"{base}/api/v1/messages"
    sent = 0
    failed = 0
    skipped = 0
    for _, row in audience_df.iterrows():
        e164 = _format_e164(str(row.get("whatsapp_number") or ""), default_country_code=default_country_code)
        if not e164:
            skipped += 1
            continue
        payload = json.dumps(
            {
                "to": e164,
                "type": "text",
                "text": str(row.get("rendered_message") or ""),
                "name": str(row.get("customer_name") or row.get("customer_code") or ""),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        status = "Sent"
        err = ""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if int(getattr(resp, "status", 200)) >= 400:
                    status = "Failed"
                    err = f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            status = "Failed"
            err = exc.read().decode("utf-8", "replace") or str(exc)
        except urllib.error.URLError as exc:
            status = "Failed"
            err = str(exc.reason or exc)
        except Exception as exc:
            status = "Failed"
            err = str(exc)

        if status == "Sent":
            sent += 1
        else:
            failed += 1

        record_message_dispatch(
            con,
            customer_code=str(row.get("customer_code") or ""),
            customer_name=str(row.get("customer_name") or ""),
            recipient_phone=e164.lstrip("+"),
            segment=str(row.get("segment") or ""),
            campaign_type=str(row.get("campaign_type") or ""),
            template_name=str(row.get("template_name") or ""),
            message_text=str(row.get("rendered_message") or ""),
            channel=channel,
            status=status,
            error_message=err,
            dispatched_by=actor,
            snapshot_key=snapshot_key,
        )
    return {"sent": sent, "failed": failed, "skipped_no_phone": skipped}


def _waha_headers(api_key: str = "", *, accept: str = "application/json") -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": accept}
    key = str(api_key or "").strip()
    if key:
        headers["X-Api-Key"] = key
    return headers


def waha_session_status(
    base_url: str,
    api_key: str = "",
    *,
    session: str = "default",
    timeout: int = 8,
) -> dict[str, Any]:
    """Check self-hosted WAHA session status via GET /api/sessions/{session}."""
    base = str(base_url or "").strip().rstrip("/")
    sess = str(session or "default").strip() or "default"
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "error": "WAHA Base URL must start with http:// or https://"}
    url = f"{base}/api/sessions/{urllib.parse.quote(sess)}"
    req = urllib.request.Request(url, headers=_waha_headers(api_key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw else {}
            return {
                "ok": True,
                "exists": True,
                "status": str(data.get("status") or "UNKNOWN"),
                "me": data.get("me"),
                "raw": data,
            }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"ok": True, "exists": False, "status": "STOPPED", "me": None}
        body = exc.read().decode("utf-8", "replace")
        return {"ok": False, "error": f"HTTP {exc.code}: {body or exc.reason}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def waha_start_and_get_qr(
    base_url: str,
    api_key: str = "",
    *,
    session: str = "default",
    timeout: int = 12,
) -> dict[str, Any]:
    """Ensure the WAHA WhatsApp session is started and return QR PNG bytes if pairing is needed."""
    base = str(base_url or "").strip().rstrip("/")
    sess = str(session or "default").strip() or "default"
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "error": "WAHA Base URL must start with http:// or https://"}

    st_info = waha_session_status(base, api_key, session=sess, timeout=timeout)
    if not st_info.get("ok"):
        return st_info

    cur_status = str(st_info.get("status") or "STOPPED")
    if cur_status == "WORKING":
        return {"ok": True, "status": "WORKING", "me": st_info.get("me"), "qr_png": None}

    if not st_info.get("exists"):
        start_url = f"{base}/api/sessions"
        payload = json.dumps({"name": sess, "start": True}).encode("utf-8")
        req = urllib.request.Request(start_url, data=payload, headers=_waha_headers(api_key), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout):
                pass
        except urllib.error.HTTPError as exc:
            if exc.code not in (409, 422):
                body = exc.read().decode("utf-8", "replace")
                return {"ok": False, "error": f"Failed to create session (HTTP {exc.code}): {body or exc.reason}"}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to create session: {exc}"}
    elif cur_status in ("STOPPED", "FAILED"):
        start_url = f"{base}/api/sessions/{urllib.parse.quote(sess)}/start"
        req = urllib.request.Request(start_url, data=b"{}", headers=_waha_headers(api_key), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout):
                pass
        except urllib.error.HTTPError as exc:
            if exc.code not in (409, 422):
                body = exc.read().decode("utf-8", "replace")
                return {"ok": False, "error": f"Failed to start session (HTTP {exc.code}): {body or exc.reason}"}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to start session: {exc}"}

    st_after = waha_session_status(base, api_key, session=sess, timeout=timeout)
    if st_after.get("ok") and str(st_after.get("status")) == "WORKING":
        return {"ok": True, "status": "WORKING", "me": st_after.get("me"), "qr_png": None}

    qr_url = f"{base}/api/{urllib.parse.quote(sess)}/auth/qr"
    qr_req = urllib.request.Request(qr_url, headers=_waha_headers(api_key, accept="image/png"), method="GET")
    try:
        with urllib.request.urlopen(qr_req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw = resp.read()
            if "json" in ctype:
                jdata = json.loads(raw.decode("utf-8", "replace"))
                b64 = str(jdata.get("data") or "")
                qr_bytes = base64.b64decode(b64) if b64 else None
            else:
                qr_bytes = raw
            return {
                "ok": True,
                "status": str(st_after.get("status") or "SCAN_QR_CODE"),
                "me": st_after.get("me"),
                "qr_png": qr_bytes,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return {
            "ok": False,
            "status": str(st_after.get("status") or cur_status),
            "error": f"QR not ready yet (HTTP {exc.code}): {body or exc.reason}. Click again in 2 seconds.",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def waha_logout_session(
    base_url: str,
    api_key: str = "",
    *,
    session: str = "default",
    timeout: int = 10,
) -> dict[str, Any]:
    """Logout / unlink the current WhatsApp device from the self-hosted WAHA session."""
    base = str(base_url or "").strip().rstrip("/")
    sess = str(session or "default").strip() or "default"
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "error": "WAHA Base URL must start with http:// or https://"}
    url = f"{base}/api/sessions/{urllib.parse.quote(sess)}/logout"
    req = urllib.request.Request(url, data=b"{}", headers=_waha_headers(api_key), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return {"ok": True}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return {"ok": False, "error": f"HTTP {exc.code}: {body or exc.reason}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def dispatch_waha_batch(
    con: sqlite3.Connection,
    audience_df: pd.DataFrame,
    *,
    base_url: str,
    api_key: str = "",
    session: str = "default",
    default_country_code: str = "91",
    channel: str = "WhatsApp (Self-Hosted WAHA)",
    actor: str = "admin",
    snapshot_key: str = "",
    timeout: int = 12,
    jitter_range: tuple[float, float] | None = None,
) -> dict[str, int]:
    """Send personalized WhatsApp messages via self-hosted WAHA POST /api/sendText and log results."""
    base = str(base_url or "").strip().rstrip("/")
    sess = str(session or "default").strip() or "default"
    if not base.startswith(("http://", "https://")):
        raise ValueError("WAHA Base URL must start with http:// or https://")

    send_url = f"{base}/api/sendText"
    headers = _waha_headers(api_key)
    sent = 0
    failed = 0
    skipped = 0
    dispatched_idx = 0

    for _, row in audience_df.iterrows():
        e164 = _format_e164(row.get("whatsapp_number"), default_country_code=default_country_code)
        if not e164:
            skipped += 1
            continue
        if dispatched_idx > 0 and jitter_range is not None:
            lo, hi = float(jitter_range[0]), float(jitter_range[1])
            if hi > 0:
                time.sleep(random.uniform(max(0.0, lo), max(lo, hi)))
        dispatched_idx += 1
        chat_id = f"{e164.lstrip('+')}@c.us"
        payload = json.dumps(
            {
                "chatId": chat_id,
                "text": str(row.get("rendered_message") or ""),
                "session": sess,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(send_url, data=payload, headers=headers, method="POST")
        status = "Sent"
        err = ""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if int(getattr(resp, "status", 200)) >= 400:
                    status = "Failed"
                    err = f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            status = "Failed"
            err = exc.read().decode("utf-8", "replace") or str(exc)
        except urllib.error.URLError as exc:
            status = "Failed"
            err = str(exc.reason or exc)
        except Exception as exc:
            status = "Failed"
            err = str(exc)

        if status == "Sent":
            sent += 1
        else:
            failed += 1

        record_message_dispatch(
            con,
            customer_code=str(row.get("customer_code") or ""),
            customer_name=str(row.get("customer_name") or ""),
            recipient_phone=e164.lstrip("+"),
            segment=str(row.get("segment") or ""),
            campaign_type=str(row.get("campaign_type") or ""),
            template_name=str(row.get("template_name") or ""),
            message_text=str(row.get("rendered_message") or ""),
            channel=channel,
            status=status,
            error_message=err,
            dispatched_by=actor,
            snapshot_key=snapshot_key,
        )
    return {"sent": sent, "failed": failed, "skipped_no_phone": skipped}


def load_message_dispatch_log(con: sqlite3.Connection, *, limit: int = 250) -> pd.DataFrame:
    """Load recent automated/manual message dispatches ordered newest first."""
    return pd.read_sql_query(
        """SELECT msg_id, customer_code, customer_name, recipient_phone, segment,
                  campaign_type, template_name, message_text, channel, status,
                  dispatched_by, dispatched_at, error_message
           FROM message_dispatch_log
           ORDER BY dispatched_at DESC, msg_id DESC
           LIMIT ?""",
        con,
        params=(int(limit),),
    )


def load_campaign_automation_rules(con: sqlite3.Connection, *, active_only: bool = False) -> pd.DataFrame:
    """Load configured server-side campaign automation rules."""
    where = "WHERE is_active = 1" if active_only else ""
    return pd.read_sql_query(
        f"""SELECT rule_id, name, campaign_type, area_filter, segment_filter,
                   min_growth_pct, max_growth_pct, min_overdue, min_days_since, max_days_since,
                   template_name, scheme_details, offer_skus, schedule_type, run_day, run_time,
                   delivery_mode, create_followup_task, is_active, last_run_at, last_run_status,
                   created_by, updated_at
            FROM campaign_automation_rules
            {where}
            ORDER BY rule_id DESC""",
        con,
    )


def upsert_campaign_automation_rule(
    con: sqlite3.Connection,
    *,
    rule_id: int | None = None,
    name: str,
    campaign_type: str,
    area_filter: list[str] | str = "",
    segment_filter: list[str] | str = "",
    min_growth_pct: float | None = None,
    max_growth_pct: float | None = None,
    min_overdue: float = 0.0,
    min_days_since: int = 0,
    max_days_since: int | None = None,
    template_name: str = "",
    scheme_details: str = "",
    offer_skus: str = "",
    schedule_type: str = "Daily",
    run_day: str = "ALL",
    run_time: str = "09:30",
    delivery_mode: str = "Queue & Webhook If Enabled",
    create_followup_task: bool = True,
    is_active: bool = True,
    acting_user_id: int | None = None,
    actor: str = "",
) -> int:
    """Create or update a server-side automated messaging & task execution rule."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Automation rule name is required.")
    area_str = ", ".join(area_filter) if isinstance(area_filter, list) else str(area_filter or "").strip()
    seg_str = ", ".join(segment_filter) if isinstance(segment_filter, list) else str(segment_filter or "").strip()
    eff_actor = actor.strip() or (acting_user["username"] if acting_user else "system")
    now = datetime.now().isoformat(timespec="seconds")

    if rule_id is not None:
        con.execute(
            """UPDATE campaign_automation_rules
               SET name=?, campaign_type=?, area_filter=?, segment_filter=?, min_growth_pct=?, max_growth_pct=?,
                   min_overdue=?, min_days_since=?, max_days_since=?, template_name=?, scheme_details=?, offer_skus=?,
                   schedule_type=?, run_day=?, run_time=?, delivery_mode=?, create_followup_task=?, is_active=?,
                   updated_at=?
               WHERE rule_id=?""",
            (
                clean_name,
                campaign_type,
                area_str,
                seg_str,
                min_growth_pct,
                max_growth_pct,
                float(min_overdue or 0.0),
                int(min_days_since or 0),
                int(max_days_since) if max_days_since is not None else None,
                str(template_name or "").strip(),
                str(scheme_details or "").strip(),
                str(offer_skus or "").strip(),
                schedule_type,
                run_day,
                run_time,
                delivery_mode,
                1 if create_followup_task else 0,
                1 if is_active else 0,
                now,
                int(rule_id),
            ),
        )
        con.commit()
        return int(rule_id)

    con.execute(
        """INSERT INTO campaign_automation_rules
           (name, campaign_type, area_filter, segment_filter, min_growth_pct, max_growth_pct,
            min_overdue, min_days_since, max_days_since, template_name, scheme_details, offer_skus,
            schedule_type, run_day, run_time, delivery_mode, create_followup_task, is_active,
            created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               campaign_type=excluded.campaign_type,
               area_filter=excluded.area_filter,
               segment_filter=excluded.segment_filter,
               min_growth_pct=excluded.min_growth_pct,
               max_growth_pct=excluded.max_growth_pct,
               min_overdue=excluded.min_overdue,
               min_days_since=excluded.min_days_since,
               max_days_since=excluded.max_days_since,
               template_name=excluded.template_name,
               scheme_details=excluded.scheme_details,
               offer_skus=excluded.offer_skus,
               schedule_type=excluded.schedule_type,
               run_day=excluded.run_day,
               run_time=excluded.run_time,
               delivery_mode=excluded.delivery_mode,
               create_followup_task=excluded.create_followup_task,
               is_active=excluded.is_active,
               updated_at=excluded.updated_at""",
        (
            clean_name,
            campaign_type.strip(),
            area_str,
            seg_str,
            float(min_growth_pct) if min_growth_pct is not None else None,
            float(max_growth_pct) if max_growth_pct is not None else None,
            float(min_overdue or 0.0),
            int(min_days_since or 0),
            int(max_days_since) if max_days_since is not None else None,
            template_name.strip(),
            scheme_details.strip(),
            offer_skus.strip(),
            schedule_type.strip() or "Daily",
            run_day.strip() or "ALL",
            run_time.strip() or "09:30",
            delivery_mode.strip() or "Queue & Webhook If Enabled",
            1 if create_followup_task else 0,
            1 if is_active else 0,
            eff_actor,
            now,
            now,
        ),
    )
    rid = int(
        con.execute("SELECT rule_id FROM campaign_automation_rules WHERE name=?", (clean_name,)).fetchone()[0]
    )
    log_audit_event(
        con,
        actor=eff_actor,
        action="campaign_automation_rule_saved",
        entity_type="campaign_automation_rules",
        entity_id=str(rid),
        details={"name": clean_name, "area_filter": area_str, "segment_filter": seg_str},
    )
    con.commit()
    return rid


def delete_campaign_automation_rule(
    con: sqlite3.Connection, *, rule_id: int, acting_user_id: int | None = None
) -> None:
    """Delete a server campaign automation rule."""
    acting_user = require_permission(con, acting_user_id, "manage_field_visits")
    con.execute("DELETE FROM campaign_automation_rules WHERE rule_id=?", (int(rule_id),))
    log_audit_event(
        con,
        actor=acting_user["username"] if acting_user else "system",
        action="campaign_automation_rule_deleted",
        entity_type="campaign_automation_rules",
        entity_id=str(rule_id),
    )
    con.commit()


def _parse_csv_filter(val: str) -> list[str]:
    return [x.strip() for x in str(val or "").split(",") if x.strip()]


def execute_campaign_automation_rule(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    cust_df: pd.DataFrame,
    rule: dict[str, Any],
    now_dt: datetime | None = None,
    actor: str = "server_scheduler",
) -> dict[str, Any]:
    """Execute one server-side campaign automation rule: send/queue messages & create rep action tasks."""
    rid = int(rule["rule_id"])
    rname = str(rule["name"])
    areas = _parse_csv_filter(rule.get("area_filter", ""))
    segs = _parse_csv_filter(rule.get("segment_filter", ""))
    tpl_override = None
    tpl_name = str(rule.get("template_name") or "").strip()
    if tpl_name:
        trow = con.execute(
            "SELECT message_body FROM message_templates WHERE name=? AND is_active=1",
            (tpl_name,),
        ).fetchone()
        if trow:
            tpl_override = str(trow[0])

    audience = build_campaign_audience(
        con,
        snapshot_key,
        cust_df,
        campaign_type=str(rule["campaign_type"]),
        segment_filter=segs or None,
        area_filter=areas or None,
        min_growth_pct=rule.get("min_growth_pct"),
        max_growth_pct=rule.get("max_growth_pct"),
        min_days_since=int(rule.get("min_days_since") or 0),
        max_days_since=rule.get("max_days_since"),
        min_overdue=float(rule.get("min_overdue") or 0.0),
        scheme_details=str(rule.get("scheme_details") or ""),
        offer_skus=str(rule.get("offer_skus") or ""),
        template_override=tpl_override,
        enforce_guardrails=True,
    )

    ref_dt = now_dt or datetime.now()
    today_str = ref_dt.strftime("%Y-%m-%d")
    now_iso = ref_dt.isoformat(timespec="seconds")
    wcfg = load_messaging_webhook_settings(con)
    gw_mode = str(wcfg.get("gateway_mode") or "aarawacrm")
    use_waha = bool(
        wcfg.get("webhook_enabled")
        and gw_mode == "waha"
        and str(wcfg.get("waha_base_url") or "").strip()
    )
    use_aarawacrm = bool(
        wcfg.get("webhook_enabled")
        and gw_mode == "aarawacrm"
        and str(wcfg.get("aarawacrm_base_url") or "").strip()
        and str(wcfg.get("aarawacrm_api_key") or "").strip()
    )
    use_webhook = bool(wcfg.get("webhook_enabled") and str(wcfg.get("webhook_url") or "").strip())

    sent_cnt = 0
    queued_cnt = 0
    failed_cnt = 0
    tasks_created = 0

    if not audience.empty:
        capped = audience.head(150)
        if use_waha and str(rule.get("delivery_mode") or "") != "Tasks & Queue Only":
            wres = dispatch_waha_batch(
                con,
                capped,
                base_url=str(wcfg["waha_base_url"]),
                api_key=str(wcfg.get("waha_api_key") or ""),
                session=str(wcfg.get("waha_session") or "default"),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Server Auto WAHA",
                actor=actor,
                snapshot_key=snapshot_key,
                jitter_range=None if os.environ.get("PYTEST_CURRENT_TEST") else (15.0, 30.0),
            )
            sent_cnt = wres["sent"]
            failed_cnt = wres["failed"]
        elif use_aarawacrm and str(rule.get("delivery_mode") or "") != "Tasks & Queue Only":
            wres = dispatch_aarawacrm_batch(
                con,
                capped,
                base_url=str(wcfg["aarawacrm_base_url"]),
                api_key=str(wcfg["aarawacrm_api_key"]),
                default_country_code=str(wcfg.get("default_country_code") or "91"),
                channel="Server Auto AaraWACRM",
                actor=actor,
                snapshot_key=snapshot_key,
            )
            sent_cnt = wres["sent"]
            failed_cnt = wres["failed"]
        elif use_webhook and str(rule.get("delivery_mode") or "") != "Tasks & Queue Only":
            wres = dispatch_webhook_batch(
                con,
                capped,
                webhook_url=str(wcfg["webhook_url"]),
                auth_token=str(wcfg.get("auth_token") or ""),
                channel="Server Auto Webhook",
                actor=actor,
                snapshot_key=snapshot_key,
            )
            sent_cnt = wres["sent"]
            failed_cnt = wres["failed"]
        else:
            for _, row in capped.iterrows():
                ccode = str(row["customer_code"])
                cuuid = f"autorule-{rid}-{today_str}-{ccode}"
                record_message_dispatch(
                    con,
                    customer_code=ccode,
                    customer_name=str(row["customer_name"]),
                    recipient_phone=str(row.get("whatsapp_number") or ""),
                    segment=str(row.get("segment") or ""),
                    campaign_type=str(rule["campaign_type"]),
                    template_name=str(row.get("template_name") or tpl_name),
                    message_text=str(row["rendered_message"]),
                    channel="Server Automation Queue",
                    status="Queued",
                    dispatched_by=actor,
                    snapshot_key=snapshot_key,
                    client_uuid=cuuid,
                )
                queued_cnt += 1

        if int(rule.get("create_followup_task") or 0) == 1:
            for _, row in capped.iterrows():
                ccode = str(row["customer_code"])
                dkey = f"AutoRule#{rid}::{today_str}::{ccode}"
                rep = str(row.get("assigned_rep") or "").strip()
                created_aid = record_action_if_missing(
                    con,
                    dedup_key=dkey,
                    snapshot_key=snapshot_key,
                    customer_code=ccode,
                    customer_name=str(row["customer_name"]),
                    action_category=f"Auto Campaign: {rule['campaign_type']}",
                    reason=f"Matched server rule '{rname}' (Area: {row.get('area') or '-'}, Segment: {row.get('segment')})",
                    priority="High",
                    suggested_action="Send WhatsApp offer/payment message & follow up",
                    assigned_to=rep,
                    due_date=today_str,
                    notes=str(row["rendered_message"])[:400],
                    actor=actor,
                )
                if created_aid is not None:
                    tasks_created += 1

    status_summary = f"Matched {len(audience)} | Sent {sent_cnt} | Queued {queued_cnt} | Failed {failed_cnt} | Tasks {tasks_created}"
    con.execute(
        """UPDATE campaign_automation_rules
           SET last_run_at=?, last_run_status=?
           WHERE rule_id=?""",
        (now_iso, status_summary, rid),
    )
    log_audit_event(
        con,
        actor=actor,
        action="campaign_automation_executed",
        entity_type="campaign_automation_rules",
        entity_id=str(rid),
        details={"rule_name": rname, "matched": int(len(audience)), "sent": sent_cnt, "queued": queued_cnt, "tasks": tasks_created},
    )
    con.commit()
    return {
        "rule_id": rid,
        "name": rname,
        "matched": int(len(audience)),
        "sent": sent_cnt,
        "queued": queued_cnt,
        "failed": failed_cnt,
        "tasks_created": tasks_created,
        "summary": status_summary,
    }


def _rule_is_due(rule: dict[str, Any], now_dt: datetime) -> bool:
    """Return True if an active automation rule has not yet executed on the matching day/time."""
    last_raw = str(rule.get("last_run_at") or "").strip()
    today_iso = now_dt.strftime("%Y-%m-%d")
    if last_raw.startswith(today_iso):
        return False

    run_day = str(rule.get("run_day") or "ALL").strip().lower()
    weekday_short = now_dt.strftime("%a").lower()
    weekday_full = now_dt.strftime("%A").lower()
    sched_type = str(rule.get("schedule_type") or "Daily").strip().lower()

    if run_day in ("mon-sat", "mon–sat"):
        if now_dt.weekday() >= 6:
            return False
    elif run_day in ("1st", "1st of month") or sched_type == "monthly":
        if now_dt.day != 1:
            return False
    elif run_day not in ("", "all", "daily") and run_day not in (weekday_short, weekday_full):
        return False

    if sched_type == "weekly" and run_day in ("", "all"):
        if weekday_full != "monday":
            return False

    hhmm = str(rule.get("run_time") or "09:30").strip()
    cur_hhmm = now_dt.strftime("%H:%M")
    return cur_hhmm >= hhmm


def run_due_server_campaign_automations(
    con: sqlite3.Connection,
    *,
    snapshot_key: str,
    cust_df: pd.DataFrame,
    now_dt: datetime | None = None,
    force: bool = False,
    actor: str = "server_scheduler",
) -> list[dict[str, Any]]:
    """Run all due active campaign automation rules (enforcing Sunday Quiet Day & 09:00-18:30 paced window)."""
    if cust_df is None or cust_df.empty or not snapshot_key:
        return []
    cur_dt = now_dt or datetime.now()
    if not force:
        if cur_dt.weekday() == 6:  # Sunday Quiet Day
            return []
        cur_hhmm = cur_dt.strftime("%H:%M")
        if cur_hhmm < "09:00" or cur_hhmm > "18:30":
            return []
    rules_df = load_campaign_automation_rules(con, active_only=True)
    if rules_df.empty:
        return []
    out: list[dict[str, Any]] = []
    for _, r in rules_df.iterrows():
        rule = r.to_dict()
        if force or _rule_is_due(rule, cur_dt):
            out.append(
                execute_campaign_automation_rule(
                    con,
                    snapshot_key=snapshot_key,
                    cust_df=cust_df,
                    rule=rule,
                    now_dt=cur_dt,
                    actor=actor,
                )
            )
    return out


def build_rep_morning_digest(
    con: sqlite3.Connection,
    *,
    rep_name: str,
    today_date: str | None = None,
) -> dict[str, Any]:
    """Build a morning WhatsApp/SMS digest for a field representative (today's visits + due tasks)."""
    rep_clean = rep_name.strip()
    rep_l = rep_clean.lower()
    today_str = str(today_date or datetime.now().strftime("%Y-%m-%d")).strip()

    tickets = con.execute(
        """SELECT ticket_id, customer_code, customer_name, scheduled_date, status
           FROM visit_tickets
           WHERE LOWER(TRIM(associate_name)) = ?
             AND status IN ('Open', 'In Progress', 'Rescheduled')
             AND scheduled_date <= ?
           ORDER BY scheduled_date ASC LIMIT 15""",
        (rep_l, today_str),
    ).fetchall()

    tasks = con.execute(
        """SELECT action_id, customer_code, customer_name, suggested_action, due_date, status
           FROM actions
           WHERE LOWER(TRIM(assigned_to)) = ?
             AND status IN ('Pending', 'Open', 'Assigned', 'In Progress')
             AND (due_date IS NULL OR due_date = '' OR due_date <= ?)
           ORDER BY due_date ASC LIMIT 15""",
        (rep_l, today_str),
    ).fetchall()

    lines = [
        f"*Aaradhya Morning Digest — {rep_clean} ({today_str})*",
        f"• Today's / Due Store Visits: {len(tickets)}",
    ]
    for tid, ccode, cname, sdt, st in tickets[:6]:
        lines.append(f"  - #{tid} {cname} ({ccode}) • {sdt} [{st}]")
    lines.append(f"• Due / Pending Tasks: {len(tasks)}")
    for aid, ccode, cname, ctx, ddt, st in tasks[:6]:
        lines.append(f"  - Task #{aid} {cname} ({ccode}): {str(ctx or '')[:45]} • Due {ddt or '-'}")

    return {
        "rep_name": rep_clean,
        "today_date": today_str,
        "tickets_due_count": len(tickets),
        "tasks_due_count": len(tasks),
        "message_text": "\n".join(lines),
    }

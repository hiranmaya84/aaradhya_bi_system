# Release Notes — Aaradhya Continuous BI System v2.5.0

## Highlights (`v2.4.0`–`v2.5.0`)
1. **Automatic Recurring Store Visit Tickets (`visit_tickets`, Schema v17)**
   - Store assignments now support `first_visit_date`, `visit_gap_days`, `assigned_rep` (Associate), and `whatsapp_number`.
   - Assigning a store creates an `Open` Visit Ticket (`#T1`) for the scheduled visit date; completing or logging the visit outcome (offline on Android/PWA or online in Web) automatically advances `next_visit_date` and creates the next ticket (`+gap_days`) for the Associate.
2. **Multi-Criteria Automated Messaging & Server Rules (`core/messaging_engine.py`)**
   - Segment stores by **Area / City / Territory**, **Growth Rate % (`trend_pct`)**, **Behaviour Segment**, **Inactivity Days**, and **Reconciled Overdue Balance**.
   - Configure server-side automation rules (`campaign_automation_rules`) executed automatically by the background scheduler (`core/server_scheduler.py`) with 1-click WhatsApp links, CSV number bulk import, optional Webhook API batches, and Action Centre tasks.
3. **Saturday Evening Management Status Report (`core/report_engine.py`)**
   - Automated weekly consolidated status digest covering **Business Health**, **Credit Health**, and **Product Expiry Status**, persisted to `report_history` and in-app `alerts` with optional SMTP PDF and Webhook WhatsApp delivery.
4. **Versioning & Dependency Hardening**
   - Unified `APP_VERSION = "2.5.0"`, `AaradhyaFieldCompanion-v2.5.0.apk` (`versionCode = 250`), `aaradhya_bi_system_v2.5.0.zip`, explicit `streamlit>=1.50` and `starlette>=0.40` pins, and `.kotlin/` git/package exclusions.

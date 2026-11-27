# Changelog

All notable changes to **Aaradhya Continuous BI System** are documented in this file.

## [1.6.0] - 2026-11-27

### Phase 1 — Stabilisation & Modular Architecture
- **Fixed Visit-to-Sales Conversion SQL bug:** Corrected `pd.read_sql_query` call to pass `CON` and `params=(key,)` instead of passing `(key,)` as the connection.
- **Fixed Weekly Management Report bug:** Handled `ensure_invoice_detail()` integer return value and loaded weekly invoices separately from `invoice_sales`.
- **Additional SQL/UI fixes:** Fixed snapshot comparison mixed-type `fillna(0)` and self-comparison bug, aligned complete-month cutoff checks for end-of-month snapshots, fixed optional follow-up date input inside `st.form`, coerced nullable `trend_pct`, formatted Indian Rupee grouping (`format_inr`), and replaced deprecated `use_container_width` / `pd.Timedelta` calls.
- **Modular architecture:** Separated application into `core/` (Streamlit-independent business logic and SQLite layer), `app_modules/` (Streamlit UI views), `exports/` (CSV, TXT, Excel, PDF), and `tests/`.

### Phase 2 — Database Migrations, Validation, Comparison & Recovery
- Added schema versioning (`schema_migrations`) and automatic online pre-migration backups (`core/migrations.py`, migrations v1–v2).
- Added temp-directory ZIP extraction, corrupt ZIP checks, blank customer/product name detection, standardized 11-row Import Validation Report (`core/data_validation.py`), and `import_audit` / `audit_log` persistence.
- Enhanced snapshot comparison (`compare_snapshots_detailed`) to distinguish new post-cutoff transactions from historical source-data revisions and show customer, quarterly, and product-level (`dis.AMMMOUNT`) changes.
- Added verified database backup, full DB+snapshots ZIP bundle backup with SHA-256 manifest, integrity-checked restore with pre-restore safety backup (`core/backup_restore.py`), and confirmed snapshot deletion preserving operational visits.

### Phase 3 — Advanced Sales, Customer & Product Intelligence
- Added `config.yaml` and `core/config.py` for configurable thresholds, plus Migration v3 (`product_metrics`, `product_catalog_overrides`).
- Added Daily/Weekly/Monthly/Quarterly/FY-YTD sales trends with Plotly charts, Top 10/20 concentration & decline risk, complete-month stability metrics, New/Existing/Reactivated period customer mix, and 3-month growth decomposition (`core/sales_calculations.py`).
- Added customer lifecycle classification (`New`, `Reactivated`, `Dormant`, `Declining`, `Growing`, `Active`) alongside preserved v1.5 behavioural segments, customer deep-dive view, and multi-customer comparison.
- Added aggregate Product & Category Intelligence (`core/product_calculations.py`), Customer-Product Purchase Matrix, product insights, and manual approved product master attribute mapping.

### Phase 4 — Action Centre & Opportunity Register
- Added Migration v4 (`actions`, `action_history`, `opportunities`) with partial unique index `idx_actions_active_dedup` preventing duplicate active actions.
- Implemented prioritised action generation, cooldown-aware deduplication, `Open → Assigned → In Progress → Completed / Dismissed` lifecycle tracking with mandatory dismissal reasons, management action metrics (`core/action_engine.py`), and Customer Opportunity Register CRUD.

### Phase 5 — Sales Team & Territory Improvements
- Added Migration v5 extending `field_visits` (`territory`, `priority`, `followup_status`, `followup_closed_at`) and adding `customer_assignments`, `visit_followups`, and `visit_sales_conversion`.
- Standardised visit outcome categories, customer-to-representative/territory assignments, visit completion updates, follow-up closure workflow, visit conversion breakdowns by representative/purpose/territory + average days to purchase, and representative activity dashboard.

### Phase 6 — Automated Reports, In-App Alerts, RBAC & 9-Section Navigation
- Added Migration v6 (`alerts`, `report_history`, `users`).
- Implemented deduplicated in-app alerts (`core/alert_engine.py`) across 8 alert categories with acknowledgement tracking.
- Implemented all 8 structured reports (`core/report_engine.py`) with multi-sheet OpenPyXL Excel (`.xlsx`) and ReportLab PDF (`.pdf`) exports, `report_history` persistence, and optional SMTP email delivery.
- Implemented optional role-based access control (`core/auth.py`) with 5 roles and salted PBKDF2-HMAC-SHA256 password hashing, file logging (`logs/aaradhya_bi.log`), `Settings & Administration`, and 9-section main navigation (`app_modules/navigation.py`).

### Phase 7 — Final Verification & Packaging
- Added complete installation, upgrade, backup/restore, and database schema documentation, release ZIP builder (`scripts/build_release_zip.py`), and end-to-end upgrade/fresh-install/distribution tests (`tests/test_phase7_packaging.py`).

---

## [1.5.0] - 2026-11-26
- Added Automated Business Reports & Management Alerts tab (daily/weekly/monthly views, decline slider, TXT/CSV export).

## [1.4.0] - 2026-11-26
- Added Daily Operations Control, Visit-to-Sales Conversion, and Customer Coverage tabs.

# Changelog

All notable changes to **Aaradhya Continuous BI System** are documented in this file.

## [3.0.0] - 2026-12-02

### Field Order Booking, GPS Verification, Receipts, Automated Watch-Folder & Landscape PDF
- **Migration v18 (`core/migrations.py`, `core/config.py`):** Added `product_commercial_catalog`, `mobile_orders`, `mobile_order_lines`, `field_receipts`, `return_claims`, and optional GPS check-in/geofence columns on `customer_assignments`, `field_visits`, and `visit_tickets`; bumped `APP_VERSION = "3.0.0"`.
- **Sprint A (`core/order_engine.py`, `core/data_import.py`, `core/database.py`):** Extracted `pro.csv` commercial catalog (`RATEA`/PTR, `MRP`, `PRATE`, `DEAL`, `FREE`, `HALFSCHE`, `GCODE`), added credit-guard warnings, offline `order_create` sync, Marg SO CSV export, and `/api/mobile/catalog`.
- **Sprint B (`core/field_ops_engine.py`, `core/visit_tickets.py`, `app_modules/financial_reconciliation_view.py`):** Added non-blocking Haversine GPS geofencing (`150m` default), offline payment receipts (`receipt_capture`) with JPEG/PNG magic-byte validated storage & `/api/mobile/attachment/{kind}/{id}`, and manager verification UI.
- **Sprint C (`core/server_scheduler.py`, `core/inventory_intelligence.py`, `exports/pdf_export.py`, `app_modules/inventory_view.py`, `app_modules/audit_view.py`):** Added automated Marg Watch-Folder ZIP ingestion, Company PO proposals reusing `suggested_reorder_qty`, chemist expiry/breakage `return_claim` tracking, and Landscape A4 multi-column PDF export.
- **Mobile PWA (`v3.0.0`) & Native Android (`versionCode = 300`, `versionName = "3.0.0"`):** Added SKU Order Cart with `deal+free` auto-calculation & WhatsApp slip sharing, Payment Receipt & Return Claim capture with resized photo attachments, and optional non-blocking GPS check-in.

## [2.1.0] - 2026-11-30

### Supporting Mobile Field Companion & Offline Sync Engine
- **Migration v13 (`core/migrations.py`):** Added `mobile_sessions` (`idx_mobile_sessions_user`, SHA-256 bearer tokens with expiry & revocation) and `mobile_sync_log` (`client_uuid UNIQUE`, `idx_mobile_sync_user_time`) cleanly over `v1–v12`.
- **Mobile Sync & Auth Core (`core/mobile_sync.py`):** Added bearer token issuance/validation/revocation (live `users.is_active` check), role- & territory-scoped Field Pack bootstrap (`build_mobile_bootstrap_payload`), `Reconciled`-only overdue receivables guardrails, near-expiry 0–60d liquidation batches, and idempotent offline batch processing (`process_mobile_sync_batch`) for `visit`, `followup_update`, and `commitment`.
- **Unified ASGI Server (`asgi_app.py`, `run_windows.bat`, `run_mac_linux.sh`):** Exposed `/mobile/` offline-first Field PWA and `/api/mobile/login`, `/api/mobile/logout`, `/api/mobile/bootstrap`, and `/api/mobile/sync` routes alongside the Streamlit UI on port `8501` via `st.App`.
- **Offline-First Field PWA (`mobile_pwa/`):** Built zero-dependency HTML5/JS/CSS mobile web app with Service Worker caching (`sw.js`), IndexedDB offline pack & outbox queue (`app.js`), debounced search & filter chips, chunked list rendering, bottom navigation tabs, and automatic reconnect sync over LAN/Tailscale.
- **Native Android Companion APK (`mobile_android/`, `scripts/build_apk.py`):** Built native Kotlin + Material 3 + SQLite Android app (`com.aaradhya.fieldcompanion`, minSdk 26 / targetSdk 35, R8 minified) with instant offline SQLite Field Pack cache, `ConnectivityManager` auto-sync, `RecyclerView` `DiffUtil` adapters, and direct APK serving at `/mobile/download/apk`.
- **In-App Mobile Field Companion (`app_modules/mobile_field_view.py`, `app_modules/navigation.py`, `core/auth.py`):** Added **Mobile Field App** section (and `?mode=mobile` direct deep-link) plus token management and phone connection URLs.

## [2.0.0] - 2026-11-30

### Balanced BI Blueprint Completion (Phases 2–8)
- **Migrations v11 & v12 (`core/migrations.py`):** Added `inventory_products`, `inventory_batches`, `inventory_movements`, `sales_metrics`, `customer_sales_cycles`, `rep_performance_metrics`, `bi_alerts` (`idx_bi_alerts_active_dedup`), `bi_action_log`, and `bi_targets` cleanly over `v1–v10`.
- **Phase 2 Inventory & Batch Expiry (`core/inventory_intelligence.py`, `app_modules/inventory_view.py`):** Reconciles `pro.BALANCE` + `FREEBAL` against Opening + Purchase + Sales Returns - Sales - Purchase Returns; enforces 8 reference-date expiry buckets separating Expired from near-expiry stock; classifies Fast/Moving/Slow/Non-moving/Insufficient by trailing 90-day distinct sales days; suppresses mixed-unit % and unvalidated cost valuations; adds **Inventory Intelligence**, **Expiry & Batch Control**, and the **Inventory stock & expiry report** (Excel/PDF).
- **Phase 3 Advanced Sales (`core/sales_calculations.py`, `app_modules/sales_intelligence.py`):** Persists `sales_metrics` and `customer_sales_cycles` with `High`/`Medium`/`Low`/`Insufficient` confidence labels and adds Top 5 customer concentration alongside Top 10 & Top 20.
- **Phase 4 Sales Representative Scorecard (`core/rep_intelligence.py`, `app_modules/visit_territory_view.py`):** Computes weighted `30/20/15/10/15/10` rep scorecards normalizing over available KPIs, routes unmapped customers cleanly to `Unassigned`, enforces `Sales Representative` row scoping, and adds configurable 7/14/30-day productive-visit attribution.
- **Phase 5 Collection Action Centre (`core/financial_reconciliation.py`, `app_modules/financial_reconciliation_view.py`):** Adds explicit-base **Collection Efficiency %**, liquidity **Collection-to-Sales ratio**, customer collection prioritization (`Review`/`Critical`/`High`/`Medium`/`Normal`), and rep-wise collection rollup strictly gated on `Reconciled` ledger controls.
- **Phases 6–8 Unified Command Centre & Daily Briefing (`core/command_centre.py`, `app_modules/dashboard.py`):** Consolidates sales, reconciled outstanding, expiry risk, rep coverage, deduplicated cross-module `bi_alerts`/`bi_action_log` ownership, and downloadable **Daily Management Briefing (TXT)**.

## [1.9.0] - 2026-11-29

### Phase 1 Data Foundation, Marg Schema Discovery & Data Quality Centre
- **Marg ERP9 Schema Discovery & Versioned Mapping (`core/marg_schema_map.py`, `config.yaml`):** Formalized table/column mappings (`SCHEMA_MAPPING_VERSION = "1.9.0"`) across commercial, accounting, batch inventory (`probat.csv`, `pro.csv`), voucher (`mdis.TYPE`), and salesman (`MR`/`ASM`/`RSM`/`DSM`) tables with graceful optional-table fallback.
- **Data Governance, Validation & Confidence Engine (`core/data_quality.py`):** Implemented Section 5 validation rules, `High confidence` (`95–100%`) / `Review recommended` (`80–94%`) / `Restricted` (`<80%`) module confidence scoring, `pro.BALANCE` vs `SUM(probat.BALANCE)` stock control check, negative-stock / missing-`EXP` / duplicate-batch / unmapped-rep detection, and strict unit compatibility enforcement (`product_unit_conversions`).
- **Migration v10 (`core/migrations.py`):** Added 4 additive tables (`product_unit_conversions`, `module_config`, `calculation_audit`, `snapshot_data_quality`) while preserving all v1–v9 snapshots and accounting runs.
- **UI & Release Deliverables (`app_modules/audit_view.py`, `app_modules/settings.py`, `RELEASE_NOTES_v1.9.0.md`):** Integrated the **Data Quality Centre & Marg Schema Discovery** panel, **Approved Product Unit Conversions** settings UI, and `P1-01`–`P1-14` acceptance tests (`tests/test_v19_phase1_foundation.py`).

## [1.8.1] - 2026-11-29

### Login Diagnostics, Recovery Guidance & Relaunch Persistence Coverage
- **Login & Setup Diagnostics (`app_modules/navigation.py`, `app.py`):** Display the active SQLite `db_path` on the initial setup and sign-in screens, show both `display_name` and `username` in the signed-in sidebar banner, clarify Username vs. Display Name and per-folder `data/` isolation in a sign-in help expander, and include the required `--username <your-username>` argument in the Administrator recovery command hint.
- **Relaunch Regression Test (`tests/test_v161_auth_security.py`):** Added `test_credentials_persist_across_app_relaunch_and_admin_recovery_flow` verifying initial Administrator creation, secondary user creation, cache clear, and relaunch login via `AppTest`.

## [1.8.0] - 2026-11-29

### Phase 6 Verified Financial Risk Scoring, Interactive Allocations, Commitments & EOD Exception Resolution
- **Migration v9 (`core/migrations.py`):** Added `collection_commitments` table and extended `financial_customer_metrics` with `credit_limit`, `credit_utilization_pct`, `avg_days_to_pay`, `median_days_to_pay`, `payment_events`, `payment_punctuality_pct`, `broken_commitments_count`, `financial_risk_score`, and `financial_risk_band`.
- **Empirical EOD Exception Diagnostics (`core/financial_reconciliation.py`):** Classified verified `gledger.BOOK='R'` blank-VCN receipt vouchers cleanly instead of mis-quarantining settled/unallocated receipts, added structured diagnostics for `STAPKZ` (`C6z` missing bill tracking) and offsetting non-debtor purchase/GST variances (`AKYH` vs `OGN+OGL+OGM`).
- **Phase 6 Financial Risk Score (`compute_customer_financial_risk_score`):** Computes verified `0–100` payment/credit health from ageing severity, `pend.csv` receipt lag punctuality, overdue exposure/`order.LIMIT` utilisation, and broken commitments—strictly gated to `Reconciled` accounts only and completely independent of customer sales volume.
- **Interactive Dashboard Workflows (`app_modules/financial_reconciliation_view.py`):** Added interactive UI forms for receipt/credit-note bill allocations (`FIN-07`/`FIN-09`), unallocated customer advances (`FIN-08`), audit-preserving reversals (`FIN-10`), collection commitments logging/evaluation, and the Verified Financial Risk Score tab.
- **Accounting Alerts & 9th Blueprint Report (`core/alert_engine.py`, `core/report_engine.py`):** Added `Verified receivables 90+ days overdue`, `Accounting reconciliation exception`, and `Collection commitment broken` alerts plus the **Accounting & receivables reconciliation report** Excel & PDF pack.

## [1.7.1] - 2026-11-28

### Accounting Reconciliation & Verified Receivables Controls (v1.7 Spec)
- **Migration v8 (`core/migrations.py`):** Added 7 additive immutable accounting tables (`financial_reconciliation_runs`, `financial_account_controls`, `financial_open_items`, `financial_adjustments`, `financial_allocations`, `financial_reconciliation_exceptions`, `financial_customer_metrics`).
- **Decimal Ledger Control & Account Classification (`core/financial_reconciliation.py`):** Driven dynamically by `acgroup.csv` (`C6` Sundry Debtors, `C6z` E-commerce Debtors, `C6ý` Field Staff Debtors, excluding Sundry Creditors `D3*`), verifying $O_c + D_c - C_c$ from `order.csv` + `gledger.csv` against `order.BALANCE` to paise precision (`Decimal`).
- **Bill-Wise Open Items, Classification & Quarantine:** Validates unique `ORD | DDATE | VCN | INVTYPE | VOUCHER` keys, distinguishes current-period `INVTYPE=I` vs opening `INVTYPE=O`, quarantines opening-stock `INVTYPE=X`, duplicate identities, blank `VCN`/`ORD`, and missing `DUEDATE` items, treats negative balances as unallocated credits rather than overdue bills, and computes `Not due / Current / 1–30 / 31–60 / 61–90 / 90+ days` ageing strictly from `DUEDATE`.
- **Central Reconciliation & Receipt/Credit Allocations:** Evaluates $R_c = L_c - B_c - A_c + K_c - J_c$ with `₹0.01` rounding tolerance, maps `pend.csv` (`A`/`N`) + `gledger.BOOK` (`R`/`S`/`A`/`D`/`E`), supports audited receipt/credit-note allocation, advance recording, and reversible audit entries, keeps `AKYK` included in accounting control completeness (`FIN-14`), and enforces financial risk score disablement on mismatched/incomplete accounts (`FIN-15`).
- **Verified Receivables Dashboard (`app_modules/financial_reconciliation_view.py`):** Added **Accounting & receivables reconciliation** tab under **Customer Intelligence** showing verified balances, 6-bucket ageing chart, overdue exposure, credit/advance accounts, territory/rep ageing, quarantine register, allocations, and exceptions.

## [1.7.0] - 2026-11-28

### Commercial, Ledger & Quota Features (v1.7)
- **Migration v7 (`core/migrations.py`):** Added `sales_targets`, `ledger_imports`, and `customer_receivables` (preserving all v1–v6 tables and rows with automatic pre-migration backups).
- **Reorder Cadence & Early Churn Risk (`core/sales_calculations.py`, `app_modules/customer_view.py`):** Added median inter-order purchase cycle tracking per repeat customer, configurable `reorder_overdue_factor` / `reorder_min_invoices` (`config.yaml` and Settings), `Due soon` / `Overdue reorder` / `Early churn risk` alerts (`core/alert_engine.py`), and CSV export.
- **Product Basket Affinity, Repeat Stability & Cross-Sell Gaps (`core/product_calculations.py`, `app_modules/product_intelligence.py`):** Added SKU replenishment stability bands (`Core anchor SKU`, `Steady repeat`, `Occasional / seasonal`, `One-off`), multi-SKU invoice co-occurrence analysis (support, confidence, lift), and conservative cross-sell discussion candidates while preserving `dis.AMMMOUNT` unreconciled labels.
- **Sales Rep & Territory Targets / Quota Attainment (`core/target_engine.py`, `app_modules/visit_territory_view.py`):** Added Monthly and Quarterly sales (`mdis.FINAL`) and visit targets attributed strictly via `customer_assignments` / `order.csv` locations, interactive Target vs Actual Plotly chart, permission-gated (`manage_targets`) CRUD, and audit logging.
- **Marg Outstanding / Ledger Reconciliation (`core/ledger_reconciliation.py`, `app_modules/audit_view.py`, `app_modules/customer_view.py`):** Kept credit scoring disabled by default until an official Marg Outstanding/Ledger CSV or ZIP is imported; added `AKYK` exclusion, `0-30 / 31-60 / 61-90 / 90+` day ageing buckets, snapshot exposure reconciliation, verified `credit_risk_band` reporting, and `Receivables 90+ days overdue` critical alerts.

## [1.6.1] - 2026-11-27

### Mandatory Authentication, Operation RBAC & Backup Hardening
- Replaced optional RBAC mode with **mandatory authentication** for all sessions (`core/auth.py`, `app_modules/navigation.py`, `app.py`); first-run setups require creating the initial Administrator (`BEGIN IMMEDIATE` atomic guard) and return cleanly to login (`AUTH-02`).
- Strengthened password policy to `12–128` characters with required confirmation, live session revalidation against SQLite on every rerun, password reset/change workflow, last-active-Administrator lock & privilege-change confirmation, and local-machine recovery CLI (`scripts/recover_admin.py`).
- Enforced server-side `require_permission(...)` across core mutating functions (`core/database.py`, `core/action_engine.py`, `core/audit_engine.py`, `core/backup_restore.py`, `core/auth.py`) and removed UI login-disable toggles (`app_modules/settings.py`).
- Hardened backup & restore (`core/backup_restore.py`) with mandatory `manifest.json` SHA-256 verification for SQLite DB and every snapshot ZIP, missing/extra ZIP rejection, `snapshots` table reconciliation, stale archive ZIP cleanup, and rollback of both DB and snapshot archives on failure.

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

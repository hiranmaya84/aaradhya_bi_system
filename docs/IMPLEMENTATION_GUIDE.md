# Aaradhya Continuous BI System — Complete Implementation Guide (v2.1.0)

**Current Version:** `2.1.0` (`METHOD_VERSION = "1.0.0"`, Schema `v13`)  
**Target Business:** Aaradhya Pharmaceuticals (College Road, Padampur, Bargarh, Odisha, India)  
**Stack:** Python `3.10+`, Streamlit (`st.App` ASGI), Starlette, SQLite (`PRAGMA foreign_keys = ON`), Pandas (`2.x` & `3.x`), NumPy, Plotly, PyYAML, OpenPyXL, ReportLab, Pytest, Offline PWA (`mobile_pwa/`)

---

## 1. System Purpose & Non-Negotiable Business Rules

The application analyses **Marg ERP9 ZIP exports** (and optional **Marg Outstanding / Ledger CSV/ZIP** exports) locally without connecting to, modifying, or interfering with Marg ERP9 or Aaradhya ERP.

- **Customer Exclusion:** Customer code `AKYK` (`EXCLUDED = {"AKYK"}`) is excluded before aggregation from customer cohorts, invoices, monthly totals, product preferences, ledger reconciliations, and reports.
- **Validated Revenue Measure:** Sales headers come from `mdis.csv` (`TYPE == 'S'`), and `mdis.FINAL` is the validated invoice final payable amount (also used for target attainment and reorder cadence).
- **Unreconciled Line Amounts:** `dis.AMMMOUNT` is used strictly for product preferences, penetration, repeat stability, basket co-occurrence, and line-level comparisons, and is always labelled as **unreconciled** (never presented as validated revenue).
- **Master Joins:** `mdis.CODEP → order.ORDNO` (`order.PARNAM`, `CITY`, `AREA`) and `dis.CODE → pro.CODE` (`pro.PRODUCT`). Invoices use strict `CODEP | YYYY-MM-DD | VCN` keys without fuzzy matching.
- **Credit & Causation Safeguards:** Receivables ageing remains disabled until an official Marg Outstanding / Ledger CSV or ZIP is imported and reconciled. Behaviour scores, reorder cadence prompts, cross-sell leads, and post-visit purchase associations never infer customer motivation, dissatisfaction, or competitor activity.
- **Immutable Snapshots:** Source ZIPs are hashed with SHA-256, archived untouched in `snapshots/`, and duplicate SHA-256 uploads are rejected.

---

## 2. Architecture & Module Inventory

```text
aaradhya_bi_system/
├── app.py                      # Streamlit v1.7 entrypoint, auth gate & 9-section router
├── config.yaml                 # Thresholds (incl. reorder_overdue_factor & min_invoices)
├── requirements.txt            # Runtime & test dependencies
├── run_windows.bat             # Windows venv launcher
├── run_mac_linux.sh            # macOS/Linux venv launcher
├── app_modules/                # Streamlit UI views (permission-gated, zero raw SQL calc)
├── core/                       # Streamlit-independent business logic, auth, targets & SQLite
├── exports/                    # CSV, TXT, Excel (.xlsx), and PDF (.pdf) builders
├── scripts/                    # Local admin recovery CLI & release ZIP packager
├── docs/                       # Schema reference & implementation guide
├── tests/                      # Automated unit, security & AppTest integration suites
└── seed/MARG-EXPORT021126.zip  # Baseline Marg export (3 Apr – 2 Nov 2026)
```

### 2.1 `core/` Layer (Verified Zero Streamlit Imports)

| Module | Key Functions | Responsibility |
| --- | --- | --- |
| `core/config.py` | `load_config` | Loads `config.yaml` merged over `DEFAULT_CONFIG`. |
| `core/formatting.py` | `format_inr` | Indian Rupee digit grouping (`₹56,84,841`). |
| `core/marg_parser.py` | `read_csv_from_zip`, `num`, `norm`, `parse_dates`, `complete_month_cutoff` | Encoding-safe CSV reading, pandas 2 & 3 null-safe normalization, day-first date parsing. |
| `core/data_validation.py` | `validate_zip_bytes`, `extract_required_csvs_to_tempdir`, `build_validation_report` | ZIP integrity (`testzip()`), temp-dir extraction, 11-row import validation report. |
| `core/customer_scoring.py` | `recency_score`, `trend_score`, `build_customer_and_preference_rows` | Preserves v1.5 behavioural (`30/25/20/25`) and growth (`30/20/15/15/20`) scoring weights. |
| `core/data_import.py` | `analyze_zip` | Full Marg ZIP validation, `AKYK` exclusion, invoice/line matching, master extraction. |
| `core/migrations.py` | `get_schema_version`, `run_migrations`, `_migration_1..7` | Schema migrations `v1`–`v7` with automatic online pre-migration backups. |
| `core/database.py` | `init_db`, `save_snapshot`, `delete_snapshot`, `insert_field_visit`, `update_visit_followup`, `save_customer_assignment`, `save_product_master_mapping` | SQLite persistence, permission-checked mutators, audit/import logging, master overrides. |
| `core/auth.py` | `create_first_admin`, `create_user`, `update_user_role`, `change_user_password`, `validate_session_user`, `require_permission`, `recover_administrator_local` | Mandatory auth, `12–128` char password policy, PBKDF2-HMAC-SHA256 (`200,000` iter), 5-role operation matrix, atomic setup, local recovery. |
| `core/backup_restore.py` | `create_database_backup`, `create_full_backup_bundle`, `restore_from_backup_bytes` | Permission-gated online backups, SHA-256 `manifest.json` verification, stale archive cleanup, rollback on failure. |
| `core/sales_calculations.py` | `compute_sales_trends`, `classify_customer_lifecycle`, `compute_customer_reorder_cadence`, `compute_visit_conversion`, `compare_snapshots_detailed` | Sales trends, concentration, stability, mix, lifecycle, reorder cadence, conversion, and snapshot diffing. |
| `core/product_calculations.py` | `compute_product_analysis`, `build_customer_product_matrix`, `identify_product_insights`, `compute_product_repeat_stability`, `compute_product_basket_affinity`, `compute_cross_sell_gaps` | Penetration, Customer × Product matrix, SKU stability bands, basket support/confidence/lift, and cross-sell leads. |
| `core/target_engine.py` | `upsert_sales_target`, `delete_sales_target`, `load_sales_targets`, `compute_target_attainment` | Permission-gated monthly/quarterly Rep & Territory quotas measured against attributed `mdis.FINAL` sales. |
| `core/ledger_reconciliation.py` | `parse_and_reconcile_ledger`, `save_ledger_reconciliation`, `load_ledger_imports`, `load_customer_receivables`, `delete_ledger_import` | Parses Marg Outstanding/Ledger CSV/ZIP exports, excludes `AKYK`, buckets `0–30 / 31–60 / 61–90 / 90+` ageing, and reconciles against snapshot sales. |
| `core/action_engine.py` | `sync_actions_for_snapshot`, `update_action`, `create_opportunity`, `update_opportunity` | Deduplicated action queue, cooldown transitions, management metrics, Opportunity Register CRUD. |
| `core/alert_engine.py` | `generate_candidate_alerts`, `sync_alerts`, `load_alerts`, `acknowledge_alert` | Deduplicated alerts across sales decline, customer lifecycle, follow-ups, import errors, overdue reorder cadence, and `90+` day receivables. |
| `core/report_engine.py` | `generate_report_bundle`, `record_report_history`, `send_report_email` | Builds 8 structured Excel/PDF reports and optional confirmed SMTP delivery. |
| `core/audit_engine.py` | `configure_file_logger`, `save_app_setting`, `load_app_settings_dict` | File logging (`logs/aaradhya_bi.log`) and permission-checked settings persistence. |

### 2.2 `scripts/` & `app_modules/` Highlights
- `scripts/recover_admin.py`: Host-local CLI to restore/create an active Administrator when locked out (`admin_local_recovery` audit event).
- `scripts/build_release_zip.py`: Packages clean source tree, docs, tests, scripts, and seed ZIP into `dist/aaradhya_bi_system_v1.7.zip`.
- `app_modules/navigation.py`: First-run Administrator setup (returning to login after setup), mandatory login gate with lockout recovery instructions, live DB session revalidation, and role-filtered 9-section sidebar.
- `app_modules/customer_view.py`: Customer lifecycle, **Reorder cadence & churn risk** tab, Growth ranking, and **Credit & receivables ageing (ledger)** tab.
- `app_modules/product_intelligence.py`: Product analysis & matrix, **Basket affinity, stability & cross-sell** tab, and manual approved product master mapping.
- `app_modules/visit_territory_view.py`: Visit planner & follow-up closure, **Targets & quota attainment** tab, Visit-to-sales conversion, and Customer & territory coverage.
- `app_modules/audit_view.py`: Permission-gated sidebar snapshot upload, validation report, snapshot comparison, manifest-verified backup/restore, snapshot deletion, and **Marg Outstanding / Ledger Reconciliation** import panel.
- `app_modules/settings.py`: **User Accounts & Access Control** (with password reset & Admin-change confirmation), configurable thresholds (including `reorder_overdue_factor` and `reorder_min_invoices`), and audit/log viewers.

---

## 3. Release Timeline Summary

1. **v1.6.0 (Phases 1–7):** Modularized codebase, SQLite migrations `v1`–`v6`, temp-dir ZIP validation, sales/product intelligence, Action Centre, visit conversion/follow-ups, 8 reports/alerts, Excel/PDF export, optional RBAC, Pandas 3 compatibility.
2. **v1.6.1 (Mandatory Authentication & Security Hardening):** Enforced mandatory login (`12–128` char passwords), server-side `require_permission` in core mutations, live DB session revalidation, last-Administrator lock + `scripts/recover_admin.py`, and manifest SHA-256 backup/restore verification + rollback.
3. **v1.7.0 (Cadence, Basket Affinity, Quotas & Ledger Reconciliation):** Schema `v7`, reorder cycle churn detection, SKU stability & market-basket cross-sell leads, Rep/Territory `mdis.FINAL` quota tracking, and Marg Outstanding/Ledger CSV reconciliation unlocking receivables ageing.
4. **v1.7.1 (Accounting Reconciliation Specification — Schema `v8`):** Added `core/financial_reconciliation.py` and `app_modules/financial_reconciliation_view.py` implementing two-stage Decimal ledger control (`acgroup.csv` + `order.csv` + `gledger.csv`) and bill-wise ageing/quarantine (`pendings.csv` + `pend.csv`), immutable reconciliation runs, receipt/credit allocations with reversible audit trail, and Section 10 financial risk scoring gate (`FIN-01..FIN-15`).
5. **v1.8.0 (Phase 6 Verified Risk Scoring, Interactive Allocations, Commitments & EOD Exception Resolution — Schema `v9`):** Classified `gledger.BOOK='R'` blank-VCN receipt vouchers, added `STAPKZ`/`AKYH-OGN` diagnostics, implemented `collection_commitments`, `compute_customer_financial_risk_score` (strictly gated on `Reconciled` accounts and sales-independent), interactive UI allocation/commitment controls, accounting/commitment alerts, and the 9th **Accounting & receivables reconciliation report** (Excel/PDF).
6. **v2.1.0–v2.5.0 (Mobile Companion, Visit Tickets, Server Campaigns & Saturday Management Digest — Schema `v17`):** Unified ASGI (`st.App`) serving `/mobile/` offline PWA and `/api/mobile/*` for native Android (`v2.5.0`), automatic recurring store `visit_tickets` + offline outcome sync (`core/visit_tickets.py`), multi-criteria Area/Growth/Segment campaign rules (`core/messaging_engine.py`), background scheduler (`core/server_scheduler.py`), and weekly Saturday evening Business/Credit/Expiry status digests (`core/report_engine.py`).

---

## 4. Production Security, APK Signing & HTTPS Termination

- **Release Keystore Signing (`scripts/build_apk.py`):** Local convenience builds fall back to `dist/keystore/aaradhya_field.jks` with a printed warning. For external distribution or CI, export `AARADHYA_KEYSTORE_PATH`, `AARADHYA_KEYSTORE_PASS`, `AARADHYA_KEY_ALIAS`, `AARADHYA_KEY_PASS`, and set `AARADHYA_REQUIRE_ENV_SIGNING=1`.
- **HTTPS Outside Office Wi-Fi:** Cleartext `http://` in `ApiClient.kt` is restricted at runtime to RFC1918 LAN IPs, Tailscale CGNAT (`100.64.0.0/10`), `.local`, and `localhost`. For field representatives accessing the server remotely over internet domains, terminate TLS in front of `localhost:8501` using either:
  - **Tailscale HTTPS:** `tailscale serve --bg https / http://127.0.0.1:8501`
  - **Caddy Reverse Proxy:** `bi.yourdomain.com { reverse_proxy 127.0.0.1:8501 }`
  and enter `https://<your-https-host>` as the BI Server URL in Android/PWA.
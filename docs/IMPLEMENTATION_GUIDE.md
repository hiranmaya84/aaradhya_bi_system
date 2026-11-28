# Aaradhya Continuous BI System v1.6 — Complete Implementation Document

**Version:** `1.6.0` (`METHOD_VERSION = "1.0.0"`)  
**Target Business:** Aaradhya Pharmaceuticals (College Road, Padampur, Bargarh, Odisha, India)  
**Stack:** Python, Streamlit (`>=1.35`), SQLite, Pandas (`>=2.0`, Pandas 2 & 3 compatible), NumPy (`>=1.24`), Plotly (`>=5.20`), PyYAML (`>=6.0`), OpenPyXL (`>=3.1`), ReportLab (`>=4.0`), Pytest (`>=8.0`)

---

## 1. System Purpose & Non-Negotiable Business Rules

The application analyses **Marg ERP9 ZIP exports** independently on a local machine without connecting to, modifying, or interfering with Marg ERP9 or Aaradhya ERP.

- **Customer Exclusion:** Customer code `AKYK` (`EXCLUDED = {"AKYK"}`) is excluded before aggregation from all customer cohorts, invoices, monthly totals, product preferences, and reports.
- **Validated Revenue Measure:** Sales headers are filtered to `mdis.csv` with `TYPE == 'S'`, and `mdis.FINAL` is the validated invoice final payable amount.
- **Unreconciled Line Amounts:** `dis.AMMMOUNT` is used strictly for product preferences, product penetration, and line-level comparison, and is always labelled as **unreconciled** (never presented as validated revenue).
- **Master Joins:** `mdis.CODEP → order.ORDNO` (`order.PARNAM`, `CITY`, `AREA`) and `dis.CODE → pro.CODE` (`pro.PRODUCT`). Invoices are keyed strictly by `CODEP | YYYY-MM-DD | VCN` without fuzzy matching.
- **Credit & Causation Safeguards:** Creditworthiness scoring remains disabled pending ledger/outstanding/ageing reconciliation. Transaction metrics never infer customer motivation, satisfaction, or competitor activity; post-visit purchases are reported strictly as observed time associations, never causal attribution.
- **Immutable Snapshots:** Source ZIPs are hashed with SHA-256, archived untouched under `snapshots/`, and duplicate ZIP uploads are rejected.

---

## 2. Architecture & Complete File Inventory

The v1.5 single-file monolith (`app.py`) was decomposed into four cleanly separated layers:

```text
aaradhya_bi_system/
├── app.py                      # Thin Streamlit entrypoint & 9-section router
├── config.yaml                 # Configurable operational & lifecycle thresholds
├── requirements.txt            # Runtime & test dependencies
├── run_windows.bat             # Windows venv bootstrap & launcher
├── run_mac_linux.sh            # macOS/Linux venv bootstrap & launcher
├── app_modules/                # Streamlit UI views (no business calculations embedded)
├── core/                       # Streamlit-independent business logic & SQLite layer
├── exports/                    # CSV, plain-text, Excel (.xlsx), and PDF (.pdf) builders
├── scripts/                    # Release packaging automation
├── docs/                       # Schema reference & implementation guide
├── tests/                      # 33 automated pytest unit & AppTest integration tests
└── seed/MARG-EXPORT021126.zip  # Baseline seed export (3 Apr – 2 Nov 2026)
```

### 2.1 `core/` Layer (Verified Zero Streamlit Imports)
Enforced automatically by `test_core_modules_have_no_streamlit_dependency`:

| Module | Lines | Key Functions | Responsibility |
| --- | --- | --- | --- |
| `core/config.py` | 48 | `load_config` | Loads `config.yaml` merged over `DEFAULT_CONFIG`. |
| `core/formatting.py` | 42 | `format_inr` | Indian Rupee digit grouping (`₹56,84,841`). |
| `core/marg_parser.py` | 69 | `read_csv_from_zip`, `num`, `norm`, `parse_dates`, `complete_month_cutoff` | Encoding-safe CSV reading, pandas 2 & 3 null-safe normalization, day-first date parsing, complete-month cutoff calculation. |
| `core/data_validation.py` | 117 | `validate_zip_bytes`, `extract_required_csvs_to_tempdir`, `build_validation_report` | ZIP integrity (`testzip()`), temp-directory CSV extraction, 11-row validation report. |
| `core/customer_scoring.py` | 232 | `recency_score`, `trend_score`, `build_customer_and_preference_rows` | Preserves v1.5 behavioural (`30/25/20/25`) and growth (`30/20/15/15/20`) scoring weights and product preferences. |
| `core/data_import.py` | 250 | `analyze_zip` | Full Marg ZIP validation, `AKYK` exclusion, invoice/line matching, master extraction (`customer_master`, `product_master`, `invoice_lines`). |
| `core/migrations.py` | 489 | `get_schema_version`, `run_migrations`, `_migration_1..6` | Versioned SQLite migrations `v1`–`v6` with automatic online pre-migration backups. |
| `core/database.py` | 707 | `get_app_paths`, `init_db`, `save_snapshot`, `delete_snapshot`, `ensure_invoice_detail`, `load_*`, `insert_field_visit`, `update_field_visit`, `update_visit_followup`, `save_customer_assignment`, `save_product_master_mapping` | Transactional persistence, path env overrides (`AARADHYA_*`), audit/import logging, visits/follow-ups/assignments, and product catalog overrides. |
| `core/backup_restore.py` | 203 | `verify_sqlite_file`, `create_database_backup`, `create_full_backup_bundle`, `restore_from_backup_bytes` | Online SQLite backup (`Connection.backup`), DB + `snapshots/` ZIP bundle with SHA-256 `manifest.json`, verified restore with pre-restore safety backup. |
| `core/sales_calculations.py` | 1040 | `compute_visit_conversion`, `compute_rep_activity_dashboard`, `compute_territory_coverage`, `compute_management_attention`, `compute_report_period_metrics`, `compute_alert_register`, `compare_snapshots`, `compare_snapshots_detailed`, `compute_sales_trends`, `compute_sales_concentration`, `compute_sales_stability`, `classify_period_customer_mix`, `compute_growth_decomposition`, `classify_customer_lifecycle`, `build_customer_comparison` | Pure analytics for sales trends, concentration, stability, lifecycle, comparisons, conversion breakdowns, rep activity, and alerts. |
| `core/product_calculations.py` | 235 | `compute_product_analysis`, `build_customer_product_matrix`, `identify_product_insights` | Product penetration, unreconciled line trends, Customer × Product matrix, narrow-breadth insights. |
| `core/action_engine.py` | 541 | `generate_candidate_actions`, `sync_actions_for_snapshot`, `load_actions`, `load_action_history`, `update_action`, `compute_action_metrics`, `create_opportunity`, `update_opportunity`, `load_opportunities` | Action generation, active + cooldown deduplication, lifecycle transitions, management closure metrics, Opportunity Register CRUD. |
| `core/alert_engine.py` | 286 | `generate_candidate_alerts`, `sync_alerts`, `load_alerts`, `acknowledge_alert` | Deduplicated in-app alerts across 8 business/data-quality categories with acknowledgement tracking. |
| `core/report_engine.py` | 304 | `generate_report_bundle`, `record_report_history`, `load_report_history`, `send_report_email` | Builds all 8 Blueprint report packs, logs `report_history`, and supports optional confirmed SMTP delivery. |
| `core/auth.py` | 197 | `hash_password`, `verify_password`, `is_rbac_enabled`, `set_rbac_enabled`, `create_user`, `authenticate_user`, `list_users`, `update_user_role`, `get_allowed_sections` | Salted PBKDF2-HMAC-SHA256 (`200,000` iterations) auth & 5-role permissions. |
| `core/audit_engine.py` | 44 | `configure_file_logger`, `save_app_setting`, `load_app_settings_dict` | File logging (`logs/aaradhya_bi.log`) and persisted `app_settings`. |

### 2.2 `app_modules/` & `exports/` Layers
- `app_modules/navigation.py` (54 lines): Optional RBAC sign-in gate and 9-section sidebar navigation (`main_nav_section`).
- `app_modules/dashboard.py` (61 lines) + `app_modules/overview_view.py` (66 lines): Consolidated Management Dashboard (overview KPIs, active alert/action pulse, monthly chart, segmentation, MoM comparison, and Daily Operations Control).
- `app_modules/sales_intelligence.py` (220 lines): Daily/Weekly/Monthly/Quarterly/FY-YTD Plotly trend views, Top 10/20 concentration, complete-month stability, New/Existing/Reactivated mix, and 3-month growth decomposition.
- `app_modules/customer_view.py` (275 lines): Searchable customer intelligence + lifecycle classification, single-customer purchase deep-dive, multi-customer side-by-side comparison, and growth ranking.
- `app_modules/product_intelligence.py` (192 lines): Aggregate product analysis (`dis.AMMMOUNT` unreconciled safeguard), Customer-Product matrix, product insights, and manual approved product master mapping.
- `app_modules/visit_territory_view.py` (514 lines): Customer-rep/territory assignment, visit planner & register, standardised outcomes, follow-up closure management, representative activity dashboard, 7/14/30/60/90-day visit-to-sales conversion (by rep, purpose, territory + avg days to purchase), and customer/territory coverage.
- `app_modules/action_centre.py` (267 lines): Prioritised deduplicated action queue, assignment/due-date/status workflow, action history viewer, Customer Opportunity Register, and preserved v1.5 snapshot action plan.
- `app_modules/reports.py` (288 lines) + `app_modules/operations_reports_view.py` (246 lines): Daily/Weekly/Monthly summaries, all 8 structured report packs with preview + `.xlsx`/`.pdf`/`.csv`/`.txt` exports, `report_history`, optional SMTP delivery, and In-App Alert Centre.
- `app_modules/audit_view.py` (359 lines): Sidebar ZIP upload, Import Validation Report, snapshot history, detailed two-snapshot comparison (post-cutoff new transactions vs overlapping historical data drift), backup/restore UI, confirmed snapshot deletion, and import/audit logs.
- `app_modules/settings.py` (152 lines): `config.yaml` threshold editor, RBAC user creation/role management/toggle, `audit_log` viewer, and `logs/aaradhya_bi.log` tail viewer.
- `app_modules/common.py` (25 lines): `@st.cache_resource` DB connector and CSV download wrapper.
- `exports/csv_export.py` (57 lines), `exports/excel_export.py` (87 lines), `exports/pdf_export.py` (86 lines): UTF-8-SIG CSV, plain-text TXT, multi-sheet OpenPyXL `.xlsx`, and A4 ReportLab `.pdf` exporters.

---

## 3. Phase-by-Phase Implementation History

1. **Phase 1 — Stabilisation & Modularization:**
   - Fixed Visit-to-Sales Conversion SQL bug (`pd.read_sql_query` missing `CON` and `params=(key,)`).
   - Fixed Weekly Review bug (`ensure_invoice_detail()` returns `int`, not a DataFrame).
   - Fixed snapshot comparison mixed-type `fillna(0)` and self-comparison bugs, end-of-month complete-month cutoff checks, `st.form` optional follow-up date input, nullable `trend_pct` handling, and deprecated Streamlit/NumPy calls.
   - Added Indian Rupee formatting (`format_inr`) and separated code into `core/`, `app_modules/`, `exports/`, and `tests/`.
2. **Phase 2 — Database Migrations, Validation, Comparison & Recovery:**
   - Introduced `schema_migrations` (`v1`–`v2`), automatic pre-migration backups, temp-dir ZIP extraction, 11-row validation report, `import_audit` / `audit_log`, enhanced snapshot comparison (new transactions vs historical revisions), verified DB/full-bundle backup & restore, and confirmed snapshot deletion.
3. **Phase 3 — Advanced Intelligence:**
   - Added `config.yaml` thresholds, Migration `v3` (`product_metrics`, `product_catalog_overrides`), Plotly sales trends/concentration/stability/customer mix/growth decomposition, customer lifecycle (`New`, `Reactivated`, `Dormant`, `Declining`, `Growing`, `Active`) & comparison, and aggregate product intelligence + Customer-Product matrix + manual master overrides.
4. **Phase 4 — Action Centre & Opportunity Register:**
   - Added Migration `v4` (`actions`, `action_history`, `opportunities`) with partial unique index `idx_actions_active_dedup`, cooldown-aware deduplication, `Open → Assigned → In Progress → Completed / Dismissed` lifecycle, management metrics, and Opportunity Register CRUD.
5. **Phase 5 — Sales Team & Territory Enhancements:**
   - Added Migration `v5` extending `field_visits` and adding `customer_assignments`, `visit_followups`, and `visit_sales_conversion`, standardised visit outcomes, follow-up closure workflow, conversion breakdowns (by rep, purpose, territory + avg days to purchase), and representative activity dashboard.
6. **Phase 6 — Reports, Alerts, Optional RBAC & 9-Section Navigation:**
   - Added Migration `v6` (`alerts` with partial unique index `idx_alerts_active_dedup`, `report_history`, `users`), 8 alert types, 8 structured reports with Excel/PDF exports, optional salted-PBKDF2 RBAC across 5 roles, file logging, and 9-section main navigation.
7. **Phase 7 — Final Packaging & Pandas 3 Compatibility Fix:**
   - Added `README.md`, `CHANGELOG.md`, `docs/DATABASE_SCHEMA.md`, `scripts/build_release_zip.py`, and built `dist/aaradhya_bi_system_v1.6.zip`.
   - Resolved fresh-install `TypeError: sequence item 0: expected str instance, float found` caused by pandas 3.0 `StringDtype` (`infer_string=True`) by normalizing `fillna("")` prior to string coercion and switching composite key/filter joins to vectorized concatenation.

---

## 4. Database Schema Summary (`v1`–`v6`)

- **Core & Snapshot Tables:** `snapshots`, `customers`, `products`, `invoice_sales`, `invoice_lines`, `customer_metrics`, `monthly_sales`, `product_preferences`, `product_metrics`, `product_catalog_overrides`
- **Operations & Field Sales:** `field_visits`, `customer_assignments`, `visit_followups`, `visit_sales_conversion`, `actions`, `action_history`, `opportunities`
- **Governance, Alerts & Security:** `alerts`, `report_history`, `import_audit`, `app_settings`, `users`, `audit_log`, `schema_migrations`

See [DATABASE_SCHEMA.md](file:///c:/aaradhya_continuous_bi_system_v1/aaradhya_bi_system/docs/DATABASE_SCHEMA.md) for the full migration and index reference.

---

## 5. Configurable Thresholds (`config.yaml`)

| Key | Default | Purpose |
| --- | --- | --- |
| `attention_days` | `30` | Days since purchase before routine attention / maintenance window |
| `dormant_days` | `60` | Days since purchase for Dormant lifecycle & High reactivation action |
| `critical_inactive_days` | `90` | Days since purchase for Critical inactivity action |
| `decline_threshold_pct` | `20.0` | 3-month sales decline % triggering High action & alert |
| `moderate_decline_pct` | `5.0` | 3-month sales decline % triggering Medium trend review action |
| `growth_threshold_pct` | `20.0` | 3-month sales growth % threshold for Growing lifecycle |
| `new_customer_window_days` | `30` | Days since first purchase for New customer classification |
| `reactivated_gap_days` | `60` | Prior purchase gap threshold for Reactivated classification |
| `narrow_breadth_threshold` | `8` | Distinct product threshold for narrow-breadth action & insight |
| `dedup_cooldown_days` | `14` | Cooldown before regenerating closed/dismissed actions |
| `default_action_due_days` | `7` | Default action due-date offset |
| `matrix_top_products` | `25` | Default top-product count in Customer-Product matrix |

---

## 6. Verification & Release Artifacts

- **Automated Test Suite (`pytest tests -v`):** **`33 passed in 283.85s`** across:
  - `tests/test_phase1_regression.py` (10 tests — incl. baseline `₹56,84,841`, `1,196` invoices, `143` customers, `111` repeat purchasers, `AKYK` exclusion, and pandas 3 `infer_string` check)
  - `tests/test_phase2_db_import.py` (5 tests — v1.5 migration, validation report, snapshot comparison, backup/restore, deletion)
  - `tests/test_phase3_intelligence.py` (5 tests — config, sales trends/concentration/stability/mix/decomposition, lifecycle/comparison, product matrix/master)
  - `tests/test_phase4_actions.py` (4 tests — action sync, partial unique index deduplication, status lifecycle/cooldown, opportunity CRUD)
  - `tests/test_phase5_visits.py` (3 tests — assignments, visit completion, follow-up closure, conversion breakdowns, rep activity)
  - `tests/test_phase6_reports_auth.py` (4 tests — all 8 reports in Excel/PDF + history, alert dedup/ack, PBKDF2 RBAC login, all 9 nav sections)
  - `tests/test_phase7_packaging.py` (2 tests — full v1.5→v6 upgrade & release ZIP fresh-install AppTest)
- **Distributable Package:** `dist/aaradhya_bi_system_v1.6.zip` (`3,285,197` bytes) built by `scripts/build_release_zip.py`.
- **GitHub Repository (`https://github.com/hiranmaya84/aaradhya_bi_system.git`, branch `main`):**
  - `bb5495d`: Phases 1–5
  - `8a8a373`: Phases 6–7 (docs, schema reference, packager, Phase 7 tests)
  - `9a8a4ca2`: Pandas 3 `StringDtype` fresh-install fix

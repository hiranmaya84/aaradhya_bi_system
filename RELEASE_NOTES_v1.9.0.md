# Release Notes — Aaradhya Continuous BI System v1.9.0

**Release Date:** 29 November 2026  
**Database Schema Version:** `v10` (additive upgrade from `v9` with automatic online pre-migration backup)  
**Milestone Scope:** Phase 1 of the Balanced BI Blueprint — Marg ERP9 Data Discovery, Schema Mapping, Governance Foundation & Data Quality Centre

---

## What's New in v1.9.0

### 1. Empirical Marg ERP9 Schema Mapping & ZIP Discovery (`core/marg_schema_map.py`)
- Formalized a version-controlled table/column mapping (`SCHEMA_MAPPING_VERSION = "1.9.0"`) across Marg's core commercial, accounting, batch inventory, and movement tables (`pro.csv`, `probat.csv`, `mdis.csv`, `dis.csv`, `order.csv`, `acgroup.csv`, `pendings.csv`, `pend.csv`, `gledger.csv`, `subdis.csv`).
- Confirmed real export characteristics against `MARG EXPORT 281126.zip` and `MARG-EXPORT021126.zip`:
  - `pro.csv` (`4,328` products) reconciles `100%` against `SUM(probat.BALANCE)` (`11,742` batch rows), while surfacing negative balances (`671` products / `2,815` batch rows), missing batch `EXP` dates (`552` rows), duplicate `(CODE, BATCHNO)` rows, and mixed unit labels (`PCS` vs `Pcs`, `1PC`, `STRP`, `BOX`, `BOTT`).
  - `mdis.csv` distinguishes `TYPE='S'` (Sales), `'P'` (Purchases), `'B'` (Debit/Purchase Return notes), `'R'` (Credit/Sales Return notes), and `'X'` (missing VCN).
  - Salesman fields (`MR`, `ASM`, `RSM`, `DSM`) are inspected directly without guessed attribution; unmapped invoices stay in the `Unassigned` bucket.
- Gracefully handles exports where optional batch/inventory files (`probat.csv`) are missing by marking Inventory & Batch modules unavailable without crashing existing views.

### 2. Data Governance, Validation & Confidence Scoring (`core/data_quality.py`)
- Added Section 5 validation rules and module-level confidence bands (`config.yaml` thresholds):
  - **95–100%:** High confidence
  - **80–94%:** Review recommended
  - **<80%:** Restricted
- Enforced strict quantity unit compatibility (`check_unit_compatibility`): mixed distinct units (`BOX` + `PCS`) suppress aggregation until an active approved multiplier exists in `product_unit_conversions`.
- Added deterministic persistence for `snapshot_data_quality`, `calculation_audit`, `module_config`, and `product_unit_conversions`.

### 3. Additive Database Migration v10 (`core/migrations.py`)
- Preserves all `v1–v9` tables, snapshots, users, visits, and financial reconciliation runs untouched (with automatic online backup before upgrading).
- Adds 4 additive tables: `product_unit_conversions`, `module_config`, `calculation_audit`, and `snapshot_data_quality`.

### 4. Data Quality Centre & Unit Conversion Administration UI
- **Data & Audit Centre ([app_modules/audit_view.py](app_modules/audit_view.py)):** Added **Data Quality Centre & Marg Schema Discovery** showing module confidence percentages/bands, exception & quarantine counts (negative stock, missing `EXP`, duplicate batch/invoice keys, unmapped salesman attribution), Marg ZIP table readiness, and `calculation_audit` history.
- **Settings & Administration ([app_modules/settings.py](app_modules/settings.py)):** Added permission-gated (`change_thresholds`) **Approved Product Unit Conversions** CRUD and central `module_config` visibility.

---

## Preserved Safeguards & Compatibility
- All existing features from `v1.6.1`, `v1.7.x`, `v1.8.0`, and `v1.8.1` (mandatory authentication, 5-role RBAC, `AKYK` commercial exclusion + accounting completeness, `mdis.FINAL` vs unreconciled `dis.AMMMOUNT`, `v1.7` two-stage accounting reconciliation + Phase 6 risk score, and integrated Help & Report Guide) remain intact.
- Marg ERP9 remains 100% read-only; no BI operation writes to Marg files or databases.

---

## Roadmap Next: `v2.0.0` (Phases 2–8)
Once you validate `v1.9.0` with your live exports and confirm approved unit conversions / stock valuation preferences, **`v2.0.0`** will build directly on this `v1.9.0` foundation to deliver Inventory & Batch Expiry Intelligence, Sales Rep Scorecard, Collection Action Centre enhancements, Unified Management Command Centre, and expanded Daily/Weekly/Monthly briefings.

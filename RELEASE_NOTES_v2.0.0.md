# Release Notes — Aaradhya Continuous BI System v2.0.0

**Release Date:** 30 November 2026  
**Database Schema Version:** `v12` (additive upgrades `v11` + `v12` over `v1–v10` with automatic online pre-migration backup)  
**Milestone Scope:** Complete Balanced Business Intelligence Blueprint (Phases 2–8 built on the `v1.9.0` Phase 1 Foundation)

---

## Summary of New Capabilities in v2.0.0

### 1. Phase 2 — Inventory & Batch Expiry Intelligence (`core/inventory_intelligence.py`, `app_modules/inventory_view.py`)
- **Stock Movement Reconciliation:** Reconciles `pro.BALANCE + pro.FREEBAL` against `(OPENING + FREEOPE) + Purchase ('P') + Sales Returns ('R') - Sales ('S') - Purchase Returns ('B')` (`QTY + FREE`) without silent adjustments.
- **Batch Expiry Control (`probat.csv`):** Separates **Already expired** stock from near-expiry buckets (`0–30`, `31–60`, `61–90`, `91–180`, `181–365`, `Beyond 365 days`, `Unknown`), flags duplicate `(CODE, BATCHNO)` and negative-stock rows, excludes zero-stock batches from risk, suppresses `Expiry Risk %` across unapproved mixed units, and suppresses valuation (`Valuation unavailable`) when purchase cost (`PRATE`/`LPRATE`) is missing/zero.
- **Movement Speed, Coverage & Stock-Outs:** Classifies `Fast moving`, `Moving`, `Slow moving`, `Non-moving`, and `New/insufficient history` using trailing 90-day distinct sales days (never invoice count), displays `"No observed demand"` when sales are zero, flags critical stock-outs, and calculates estimated reorder quantities.
- **Inventory Stock & Expiry Report:** Added 10th structured Excel/PDF pack in **Reports & Alerts** and **Help & Report Guide**.

### 2. Phase 3 — Advanced Sales Intelligence (`core/sales_calculations.py`, `app_modules/sales_intelligence.py`)
- Persists monthly `sales_metrics` (strictly keeping `validated_sales` from `mdis.FINAL` separate from `line_sales_unreconciled` from `dis.AMMMOUNT`) and `customer_sales_cycles` with `High` / `Medium` / `Low` / `Insufficient` purchase-cycle confidence labels.
- Adds **Top 5 customers share** alongside Top 10 and Top 20 concentration.

### 3. Phase 4 — Sales Representative Intelligence & Normalized Scorecard (`core/rep_intelligence.py`, `app_modules/visit_territory_view.py`)
- Attributes customer sales strictly from BI `customer_assignments` (unmapped accounts remain in `Unassigned`).
- Configurable **7 / 14 / 30-day productive-visit conversion windows**, deduplicating multiple visits cleanly and showing transparent non-causal sales per productive visit.
- Weighted **30 / 20 / 15 / 10 / 15 / 10** scorecard normalized strictly over available KPI weights (missing targets or unvalidated financial data never penalize scores), persisted in `rep_performance_metrics` with `Sales Representative` row-level access scoping.

### 4. Phase 5 — Collection Action Centre Upgrades (`core/financial_reconciliation.py`, `app_modules/financial_reconciliation_view.py`)
- Adds explicit-base **Collection Efficiency %** (`Opening outstanding`, `Opening + Period debits`, or `Period dues`), liquidity **Collection-to-Sales ratio**, prioritized customer action queue (`Review`, `Critical`, `High`, `Medium`, `Normal`), and rep-wise collection rollups — strictly blocked when zero debtor accounts reconcile.

### 5. Phases 6–8 — Unified Management Command Centre & Daily Briefing (`core/command_centre.py`, `app_modules/dashboard.py`)
- Consolidates Monthly Sales & MoM Growth, Reconciled Debtor Outstanding, Inventory & Expiry counts, and Rep Coverage inside **Management Dashboard → Unified command centre**.
- Deduplicates cross-module priority alerts (`bi_alerts` + `bi_action_log`), reopens resolved issues automatically if they recur in later snapshots, and generates the downloadable **Daily Management Briefing (`.txt`)** under **Daily briefing & action log**.

---

## Non-Negotiable Safeguards Preserved
- Marg ERP9 remains completely independent and read-only.
- Existing `v1.5` behavioural/growth weights, `AKYK` commercial exclusion + accounting completeness, `v1.7` `Decimal` two-stage reconciliation + Phase 6 Financial Risk Score, and `v1.6.1` mandatory authentication + SHA-256 backup/restore remain intact.

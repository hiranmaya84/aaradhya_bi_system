# Release Notes — Aaradhya Continuous BI System v3.0.0

## Field Order Booking, GPS Verification, Receipts, Automated Watch-Folder, PO Proposals & Full-Width PDF

This non-destructive upgrade preserves all existing snapshots, users, password hashes, assignments, recurring visit tickets, financial reconciliations, and audit history while upgrading SQLite automatically from **schema v17** to **schema v18**.

### Sprint A: Commercial SKU Catalog & Offline Field Order Booking
- **Marg `pro.csv` Commercial Extraction (`core/data_import.py`, `core/database.py`):** Extracts `RATEA` (PTR), `MRP`, `PRATE`, `DEAL`, `FREE`, `HALFSCHE`, `PACKING`, `UNIT`, `GCODE`, `BALANCE`, and `FREEBAL` into `product_commercial_catalog` on snapshot import and backfills archived snapshots cleanly via `ensure_commercial_catalog`.
- **Offline Order Cart & Scheme Engine (`core/order_engine.py`, PWA & Android APK):** Sales representatives browse active SKUs offline, build multi-line order carts with automatic Deal+Free computation (including half-scheme support), receive live credit-guard utilization warnings (`warn_credit_utilization_pct = 85%`), share instant WhatsApp order slips, and sync queued `order_create` batches idempotently.
- **Marg Sales Order Export (`app_modules/visit_territory_view.py`):** Managers review field orders and export Marg-importable CSV rows (`build_marg_order_export_df`) + mark submitted orders `"Exported to Marg"`.

### Sprint B: Store GPS Geofencing & Offline Collection Receipts
- **Non-Blocking GPS Check-In (`core/field_ops_engine.py`, `core/visit_tickets.py`, PWA & Android APK):** Optionally attaches browser/device coordinates (`checkin_lat`, `checkin_lng`, `checkin_accuracy_m`) to visits and recurring visit tickets, computing Haversine distance (`On-Site` vs `Remote`, default `150m` geofence) without ever blocking offline submissions if GPS permission is denied.
- **Offline Payment Receipts & Photo Proofs (`core/field_ops_engine.py`, `app_modules/financial_reconciliation_view.py`):** Field executives log `Cash` / `UPI` / `Cheque` / `NEFT` receipts offline with compressed JPEG/PNG proof uploads stored safely in `data/receipts/`, validated by magic bytes, and reviewed/verified under Financial Reconciliation.

### Sprint C: Automated Marg Watch-Folder, PO Proposals, Return Claims & Landscape PDF
- **Zero-Touch Watch-Folder Ingestion (`core/server_scheduler.py`, `app_modules/audit_view.py`):** Automatically polls a configured directory for new Marg `.zip` exports, runs core + financial + inventory syncs safely, logs audit events, and moves files to `processed/` or `failed/`.
- **Company Purchase Order (PO) Proposals (`core/inventory_intelligence.py`, `app_modules/inventory_view.py`):** Joins existing low-stock `suggested_reorder_qty` signals against `product_commercial_catalog.prate` grouped by Company (`gcode`).
- **Chemist Expiry / Breakage Return Claims (`core/field_ops_engine.py`, PWA, Android & Inventory UI):** Lets reps capture batch/expiry return claims offline with photo proofs for warehouse settlement.
- **Landscape Multi-Column PDF (`exports/pdf_export.py`):** Automatically switches wide management reports (`>7` columns) to Landscape A4 with horizontal column pagination so zero columns are truncated.

# Aaradhya Continuous BI System — v1.6

Standalone local business intelligence, operational action centre, and field-visit management system for **Aaradhya Pharmaceuticals** (College Road, Padampur, Bargarh, Odisha).

Analyses Marg ERP9 ZIP exports independently without connecting to, modifying, or interfering with Marg ERP9 or Aaradhya ERP.

---

## Core Business & Accounting Rules
- **Customer exclusion:** Customer code `AKYK` is excluded from all customer calculations, aggregations, and reports.
- **Validated sales measure:** Sales headers come from `mdis.csv` (`TYPE = 'S'`) and `mdis.FINAL` is the validated invoice final payable amount.
- **Unreconciled line amounts:** `dis.AMMMOUNT` is an invoice-line amount whose accounting stage (discounts, tax, adjustments, returns) is not yet reconciled; it is always labelled as unreconciled and never represented as validated revenue.
- **Master mappings:** `mdis.CODEP` maps to `order.ORDNO` (`order.PARNAM` for names); `dis.CODE` maps to `pro.CODE` (`pro.PRODUCT` for names). Records are matched strictly by customer, date, and voucher keys—never forced.
- **Safeguards:** Creditworthiness scoring is disabled pending ledger/outstanding/ageing reconciliation. Transaction patterns and post-visit purchases never claim causal proof or infer customer motivation/satisfaction.
- **Snapshot immutability:** Uploaded ZIPs are archived untouched in `snapshots/` and duplicate SHA-256 uploads are rejected.

---

## Fresh Installation

### Windows
1. Extract the v1.6 distribution ZIP to a local folder (e.g., `C:\aaradhya_bi_system`).
2. Install **Python 3.10 or newer** (ensure "Add Python to PATH" is checked).
3. Double-click `run_windows.bat` (creates `.venv`, installs `requirements.txt`, and launches Streamlit).
4. Open the local URL shown in the terminal (default `http://localhost:8501`).

### macOS / Linux
1. Extract the v1.6 distribution ZIP and `cd` into the folder.
2. Run:
   ```bash
   chmod +x run_mac_linux.sh
   ./run_mac_linux.sh
   ```
3. Open the local URL shown in the terminal (default `http://localhost:8501`).

On first launch with an empty database, the app automatically imports `seed/MARG-EXPORT021126.zip` if present.

---

## Upgrading Safely from v1.5 to v1.6

**Do not delete `data/` or `snapshots/`.**
1. Stop any running v1.5 Streamlit instance.
2. Create a manual copy of `data/aaradhya_intelligence.sqlite` and `snapshots/` in a safe backup folder.
3. Extract the v1.6 files into your installation folder, replacing application source files (`app.py`, `app_modules/`, `core/`, `exports/`, `config.yaml`, `requirements.txt`, `run_windows.bat`, `run_mac_linux.sh`) while keeping your existing `data/` and `snapshots/` folders intact.
4. Run `run_windows.bat` (or `./run_mac_linux.sh`) to install new v1.6 dependencies (`plotly`, `pyyaml`, `openpyxl`, `reportlab`, `pytest`).
5. On startup, `core/migrations.py` automatically:
   - Takes an online pre-migration SQLite backup in `backups/pre_migration_<timestamp>_aaradhya_intelligence.sqlite`.
   - Applies schema migrations **v1–v6** transactionally (`schema_migrations`).
   - Preserves all existing `snapshots`, `customer_metrics`, `monthly_sales`, `product_preferences`, `invoice_sales`, and `field_visits` rows.
   - Backfills `import_audit` and `visit_followups` from existing v1.5 records.

---

## Backup & Restore Guide

Open **Data & Audit Centre** in the sidebar navigation:
- **Full Backup ZIP (Recommended):** Click **Generate full backup ZIP (DB + snapshots)** to create a verified archive in `backups/` containing an online SQLite backup (`data/aaradhya_intelligence.sqlite`), all immutable source ZIPs from `snapshots/`, and a SHA-256 `manifest.json`. Download a copy to external/offline storage regularly.
- **SQLite-Only Backup:** Click **Create SQLite DB-only backup** for a quick database checkpoint.
- **Restore from Backup:** Upload a `.zip` backup bundle or `.sqlite` backup file, check the confirmation box, and click **Restore selected backup**. The system verifies SQLite `PRAGMA integrity_check` and manifest SHA-256 checksums, creates a pre-restore safety backup first, and restores atomically.

---

## Configuration & Optional Role-Based Access

- **Thresholds (`config.yaml`):** Edit directly or via **Settings & Administration** (`attention_days`, `dormant_days`, `critical_inactive_days`, `decline_threshold_pct`, `narrow_breadth_threshold`, `dedup_cooldown_days`, etc.).
- **Optional RBAC:** By default, the app runs in single-user local mode. In **Settings & Administration**, you can create user accounts (`Administrator`, `Management`, `Sales Manager`, `Sales Representative`, `Read-only`) with salted PBKDF2-HMAC-SHA256 password hashes and enable sign-in gating.

---

## Automated Testing

Run the full regression and functional test suite:
```bash
.venv\Scripts\python.exe -m pytest tests -v
```
All tests execute against isolated temporary directories and never modify production `data/` or `snapshots/`.

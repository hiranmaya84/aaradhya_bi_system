# Aaradhya Continuous BI System — v3.0.0

Standalone local business intelligence, operational action centre, recurring store visit ticket system, offline SKU order cart booking & Marg SO export, GPS geofenced field verification, offline payment receipts, PO procurement proposals, chemist expiry return claims, automated Marg watch-folder sync, WhatsApp/Saturday digest workflows, and offline-first Mobile Field Companion system for **Aaradhya Pharmaceuticals** (College Road, Padampur, Bargarh, Odisha).

- **Desktop BI App:** `http://localhost:8501/` (or `http://localhost:8501/?mode=mobile` for streamlined mobile Streamlit mode)
- **Offline-First Mobile Field PWA:** `http://<LAN-or-Tailscale-IP>:8501/mobile/` (launched automatically via `streamlit run asgi_app.py`)
- **Native Android APK (`mobile_android/`):** Signed, R8-minified Material 3 Kotlin APK built into `dist/AaradhyaFieldCompanion-v3.0.0.apk` via `python scripts/build_apk.py` and downloadable directly at `http://<LAN-or-Tailscale-IP>:8501/mobile/download/apk`.

Analyses Marg ERP9 ZIP exports independently without connecting to, modifying, or interfering with Marg ERP9 or Aaradhya ERP.

---

## Core Business & Accounting Rules
- **Customer exclusion:** Customer code `AKYK` is excluded from all customer calculations, aggregations, ledger imports, and reports.
- **Validated sales measure:** Sales headers come from `mdis.csv` (`TYPE = 'S'`) and `mdis.FINAL` is the validated invoice final payable amount (including target quota attainment and reorder cadence).
- **Unreconciled line amounts:** `dis.AMMMOUNT` is an invoice-line amount whose accounting stage (discounts, tax, adjustments, returns) is not yet reconciled; it is always labelled as unreconciled and never represented as validated revenue.
- **Master mappings:** `mdis.CODEP` maps to `order.ORDNO` (`order.PARNAM` for names); `dis.CODE` maps to `pro.CODE` (`pro.PRODUCT` for names). Records are matched strictly by customer, date, and voucher keys—never forced.
- **Credit & causation safeguards:** Credit/receivables ageing remains disabled until an official Marg Outstanding / Ledger CSV or ZIP is imported and reconciled. Transaction metrics, reorder cadence alerts, cross-sell leads, and post-visit purchases never claim causal proof or infer customer motivation/satisfaction.
- **Snapshot immutability:** Uploaded ZIPs are archived untouched in `snapshots/` and duplicate SHA-256 uploads are rejected.

---

## Fresh Installation

### Windows
1. Extract the release distribution ZIP (`aaradhya_bi_system_v3.0.0.zip`) to a local folder (e.g., `C:\aaradhya_bi_system`).
2. Install **Python 3.10 or newer** (ensure "Add Python to PATH" is checked).
3. Double-click `run_windows.bat` (creates `.venv`, installs `requirements.txt`, and launches `streamlit run asgi_app.py`).
4. Open `http://localhost:8501`, create the initial **Administrator** account (`12–128` character password), and sign in. On first Administrator sign-in with an empty snapshot database, the app automatically imports `seed/MARG-EXPORT021126.zip` if present.

### macOS / Linux
1. Extract the distribution ZIP and `cd` into the folder.
2. Run:
   ```bash
   chmod +x run_mac_linux.sh
   ./run_mac_linux.sh
   ```
3. Open `http://localhost:8501`, complete first-run Administrator setup, and sign in.

---

## Upgrading Safely from Previous Releases

**Do not delete `data/` or `snapshots/`.**
1. Stop any running Streamlit instance.
2. Take a verified backup of `data/aaradhya_intelligence.sqlite` and `snapshots/`.
3. Replace application source files (`app.py`, `asgi_app.py`, `app_modules/`, `core/`, `exports/`, `mobile_pwa/`, `mobile_android/`, `scripts/`, `docs/`, `config.yaml`, `requirements.txt`, `run_windows.bat`, `run_mac_linux.sh`) while keeping `data/` and `snapshots/` intact.
4. Run `run_windows.bat` (or `./run_mac_linux.sh`). On startup, `core/migrations.py` takes an automatic pre-migration SQLite backup in `backups/` and applies pending migrations up to **schema v18** while preserving all existing users, password hashes, snapshots, visits, actions, and alerts.

---

## Mandatory Authentication, Roles & Recovery

- **Mandatory Sign-In:** Authentication is required for every session across all 5 roles (`Administrator`, `Management`, `Sales Manager`, `Sales Representative`, `Read-only`), with server-side `require_permission(...)` enforcement inside protected core operations.
- **Password Policy:** Minimum `12` characters, maximum `128` characters, confirmation required, salted PBKDF2-HMAC-SHA256 (`200,000` iterations).
- **Local Administrator Recovery:** If all Administrator accounts become inactive or locked out, run the host-local CLI from the installation directory:
  ```bash
  python scripts/recover_admin.py --username <admin_username> --display-name "Administrator"
  ```

---

## New Intelligence & Reconciliation Capabilities (v1.7)

- **Reorder Cadence & Early Churn Risk:** Tracks per-customer median inter-order intervals (`mdis.FINAL` dates) and surfaces `Due soon`, `Overdue reorder`, and `Early churn risk` accounts.
- **Product Basket Affinity & Repeat Stability:** Computes multi-SKU invoice co-occurrence (support, confidence, lift), SKU repeat stability bands, and conservative cross-sell discussion prompts.
- **Sales Rep & Territory Targets:** Define Monthly/Quarterly revenue and visit targets (`manage_targets` permission) and track attainment against attributed `mdis.FINAL` sales.
- **Marg Accounting, Commitments & Verified Risk (v1.8.0):** Reconcile full Marg ERP9 ZIP exports (`acgroup.csv`, `order.csv`, `gledger.csv`, `pendings.csv`, `pend.csv`) using exact `Decimal` paise precision under **Customer Intelligence → Accounting & receivables reconciliation**, apply interactive receipt/credit allocations and reversals, track customer collection commitments, export the **Accounting & receivables reconciliation report** (Excel/PDF), and compute Phase 6 financial risk scores strictly for `Reconciled` accounts only.

---

## Backup & Restore Guide

Open **Data & Audit Centre** (backup/restore requires `Administrator` role):
- **Full Backup ZIP (Recommended):** Generates a verified archive in `backups/` with an online SQLite copy, all immutable snapshot ZIPs, and SHA-256 `manifest.json`.
- **Restore from Backup:** Validates `manifest.json`, every ZIP/DB SHA-256 checksum, and `snapshots` inventory, creates a pre-restore safety backup, cleans stale archive files, and rolls back DB + `snapshots/` if replacement fails.

---

## Automated Testing

Run the full verification suite in isolated temporary directories:
```bash
.venv\Scripts\python.exe -m pytest tests -v
```

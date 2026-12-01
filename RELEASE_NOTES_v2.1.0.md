# Release Notes — Aaradhya Continuous BI System v2.1.0

**Release Date:** 2026-11-30  
**Schema Version:** `v13` (`mobile_sessions`, `mobile_sync_log`)  
**Baseline Compatibility:** Seamless zero-data-loss upgrade from `v1.5`–`v2.0.0`

## What's New in v2.1.0

### 1. Native Android APK & Offline-First Mobile Field PWA (`/mobile/`)
- **Native Android App (`dist/AaradhyaFieldCompanion-v2.1.0.apk`):** Material 3 Kotlin app with R8 minification, native SQLite offline Field Pack & outbox persistence, automatic `ConnectivityManager` background sync on LAN/Tailscale reconnect, fast `DiffUtil` chemist lists with filter chips, bottom-sheet quick actions, and zero WebView startup delay.
- Accessible directly from any Android phone via `http://<host-ip>:8501/mobile/download/apk` or the offline-first PWA at `http://<host-ip>:8501/mobile/`.
- Downloads a compact, role-scoped offline **Field Pack** (assigned chemists, reconciled overdue status, open follow-ups, open commitments, Rep Scorecard, and 0–60d near-expiry stock).
- Stores queued visits, follow-up updates, and collection commitments locally when network drops and auto-syncs on reconnect.

### 2. Unified ASGI Companion API (`asgi_app.py`)
- Uses Streamlit's native ASGI support (`st.App`) to serve both the desktop/mobile Streamlit UI and fast mobile JSON routes on port `8501`:
  - `POST /api/mobile/login` & `POST /api/mobile/logout`
  - `GET /api/mobile/bootstrap`
  - `POST /api/mobile/sync`
- Launchers (`run_windows.bat`, `run_mac_linux.sh`) updated to launch `streamlit run asgi_app.py`.

### 3. In-App Streamlit Mobile Field Companion (`Mobile Field App` / `?mode=mobile`)
- Dedicated mobile-first Streamlit section inside `app.py` sharing the exact `core/mobile_sync.py` scoping and validation engine.
- Displays LAN/Tailscale `/mobile/` URLs and lets users inspect/revoke their active mobile device tokens.

### 4. Security & Integrity Guarantees Preserved
- **Live User & Role Enforcement:** Bearer tokens use SHA-256 hashing and revalidate `users.is_active` and role permissions on every `/api/mobile/*` call.
- **Territory Row Scoping:** `Sales Representative` users only download and sync data for customers assigned to them in `customer_assignments`.
- **Reconciled-Only Dues:** Mobile customers only show verified overdue INR totals when `reconciliation_status = 'Reconciled'`.
- **Idempotent Offline Retries:** `mobile_sync_log.client_uuid` prevents duplicate visits, follow-ups, or commitments when retries happen over flaky mobile connections.

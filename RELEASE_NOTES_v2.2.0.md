# Release Notes — Aaradhya Field Companion v2.2.0

## Mobile Field Execution & Revenue Pack (`v2.2.0`)

### What's New
1. **1-Tap Share Party Ledger Statement (Android & PWA)**
   - Share formatted party closing balance, 90+d overdue amount, last payment details, and top pending bills directly via WhatsApp, SMS, or system share sheet (`LedgerBottomSheetHelper` & PWA Ledger modal).
2. **Editable Collection Commitments & Follow-up Rescheduling**
   - New offline-first `commitment_update` sync operation supporting `Fulfilled`, `Rescheduled`, `Broken`, and `Cancelled` statuses with actual received INR tracking and remarks (`FollowupsFragment` & PWA Tasks tab).
   - Follow-ups now support `In Progress`, custom date rescheduling, and outcome remarks right from mobile.
3. **Guided Visit Pitch & Smart Beat Sorting**
   - `build_mobile_bootstrap_payload()` now includes each chemist's `top_skus` (from `product_preferences`) alongside `0–30d` urgent near-expiry batches, displayed directly inside `VisitFragment` & PWA Log Visit.
   - Added beat sorting (`Pending Status First`, `Highest Overdue`, `Most Dormant`, `By Area / Beat`) to both Android Chemists and PWA.
4. **Included from `v2.1.1` Reliability Baseline**
   - SQLite `WAL` mode + `busy_timeout`, lightweight ASGI connection handling, `total_open_bills` count indicators, stuck-outbox error visibility with Retry/Discard, search debounce, and Wi-Fi / mDNS / subnet auto-discovery.

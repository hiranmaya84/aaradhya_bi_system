# Release Notes — Aaradhya Field Companion v2.3.0

## Scale, Background Sync & Security Hardening (`v2.3.0`)

### What's New
1. **Normalized Indexed Android SQLite Cache (`MobileDbHelper` v3)**
   - Replaced the monolithic JSON cache blob with normalized tables (`pack_meta`, `cached_customers`, `cached_ledgers`, `cached_bills`, `cached_adjustments`, `cached_expiry`, `cached_followups`, `cached_commitments`, `cached_actions`) with automatic v1/v2 → v3 upgrade migration.
   - Offline status and follow-up updates mutate only the targeted SQLite row instead of rewriting the full pack JSON.
2. **ETag Conditional Bootstrap, GZip & Uncapped Bill Drill-Down**
   - `GET /api/mobile/bootstrap` returns `ETag` + `gzip` compression and responds with `304 Not Modified` when `If-None-Match` matches, avoiding redundant payloads and local writes.
   - Added `GET /api/mobile/ledger/{account_code}` with Sales Representative scoping so heavy accounts (>40 open bills) load full bill lists cleanly on demand in both Android and PWA.
3. **`WorkManager` Background Auto-Sync**
   - Offline queued visits, party statuses, follow-ups, actions, and commitments schedule a `MobileSyncWorker` (`NetworkType.CONNECTED`) so updates sync automatically when connectivity returns even if the app is closed.
4. **Encrypted Token Persistence & LAN/Tailscale Cleartext Guard**
   - Bearer tokens and active user session metadata are stored via Android Keystore-backed `EncryptedSharedPreferences` (with automatic migration from older installs).
   - `ApiClient` restricts cleartext `http://` strictly to RFC1918 LAN IPs, Tailscale CGNAT (`100.64.0.0/10`), `.local`, and `localhost`, requiring HTTPS on public hosts.

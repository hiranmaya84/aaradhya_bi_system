# Accessing Aaradhya BI System Online via Git

This repository (`https://github.com/hiranmaya84/aaradhya_bi_system.git`) includes `Dockerfile` and `render.yaml` so you can deploy and access both the **Web BI** and **Mobile PWA / Android API** online over HTTPS directly from Git.

---

## Option A: Deploy on Render.com (Recommended — Persistent SQLite Storage)

1. Sign in to [Render](https://render.com) with your GitHub account.
2. Click **New +** -> **Blueprint** (or **Web Service**).
3. Select repository `hiranmaya84/aaradhya_bi_system` (`main` branch).
4. Render automatically reads `render.yaml` + `Dockerfile`, attaches a persistent disk at `/var/data` (so your SQLite database, snapshots, and receipts survive redeploys), and builds the app.
5. Once live, you get an HTTPS URL such as `https://aaradhya-bi-system.onrender.com`:
   - **Web BI Dashboard**: `https://aaradhya-bi-system.onrender.com/`
   - **Mobile Field PWA**: `https://aaradhya-bi-system.onrender.com/mobile/`
   - **Android APK Server URL**: Enter `https://aaradhya-bi-system.onrender.com` on the Android app login screen.
6. Every future `git push origin main` automatically updates the live online app.

---

## Option B: Deploy on Railway / Fly.io / Any Docker Host

Any container host that supports `Dockerfile` can run the repo directly:
- Build from `Dockerfile`
- Mount a persistent volume and set:
  - `AARADHYA_DATA_DIR=/var/data/data`
  - `AARADHYA_ARCHIVE_DIR=/var/data/snapshots`
  - `AARADHYA_BACKUP_DIR=/var/data/backups`
  - `AARADHYA_LOG_DIR=/var/data/logs`
  - `AARADHYA_DB_PATH=/var/data/data/aaradhya_intelligence.sqlite`
- Expose port `8501` (or `$PORT`).

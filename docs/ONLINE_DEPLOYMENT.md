# Accessing Aaradhya BI System Online (100% Free — No Credit Card Required)

This repository (`https://github.com/hiranmaya84/aaradhya_bi_system.git`) can be accessed online over HTTPS **without any credit card or payment details** using any of the 3 options below.

---

## Option 1: Hugging Face Spaces (Recommended — Free Docker Hosting, No Credit Card)

Hugging Face Spaces gives you **free Docker hosting (2 vCPU, 16 GB RAM)** with zero credit card required and supports both the **Web BI (`/`)** and **Mobile PWA (`/mobile/`)**.

1. Create a free account at [huggingface.co](https://huggingface.co) (no credit card needed).
2. Click **New Space**:
   - **Space name**: `aaradhya-bi-system`
   - **SDK**: **Docker** -> **Blank**
   - **Hardware**: **CPU basic (Free)**
3. Connect or push your GitHub repo (`hiranmaya84/aaradhya_bi_system`, `main` branch) to the Space, or add a `README.md` header in the Space with:
   ```yaml
   sdk: docker
   app_port: 8501
   ```
4. Once built, your app is live at:
   - **Web BI**: `https://<your-username>-aaradhya-bi-system.hf.space/`
   - **Mobile PWA**: `https://<your-username>-aaradhya-bi-system.hf.space/mobile/`
   - **Android APK Server URL**: `https://<your-username>-aaradhya-bi-system.hf.space`

---

## Option 2: Streamlit Community Cloud (100% Free, No Credit Card — Web BI)

1. Go to [share.streamlit.io](https://share.streamlit.io) and sign in with GitHub (no credit card required).
2. Click **Create app** -> **Yup, I have an app**.
3. Select:
   - **Repository**: `hiranmaya84/aaradhya_bi_system`
   - **Branch**: `main`
   - **Main file path**: `app.py`
4. Click **Deploy!** — your Web BI dashboard will be live on a free `*.streamlit.app` HTTPS URL.

---

## Option 3: Cloudflare Quick Tunnel (100% Free, No Account, Keeps Data on Your PC)

If you want your **local SQLite database, Marg ZIPs, and receipts** to stay on your office Windows PC while giving field reps online HTTPS access:

1. Start the app locally (`run_windows.bat` or `streamlit run asgi_app.py --server.port 8501 --server.headless true`).
2. Run Cloudflare Tunnel (no credit card or account needed):
   ```powershell
   winget install Cloudflare.cloudflared
   cloudflared tunnel --url http://localhost:8501
   ```
3. Share the generated `https://....trycloudflare.com` URL for `/` (Web BI), `/mobile/` (Mobile PWA), and the Android APK.

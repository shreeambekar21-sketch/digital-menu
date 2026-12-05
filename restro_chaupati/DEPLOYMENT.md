# Restro Chaupati — Deployment & Operations Guide

## 1. Deploying on Railway (Recommended with Persistent Volume)
1. In Railway, click **New Project → Deploy from GitHub repo** and select `digital-menu`.
2. Open the service **Settings → Source → Root Directory** and set it to:
   `restro_chaupati`
3. Attach a **Volume** to keep SQLite (`restro_chaupati.db`) and uploaded food photos persistent across deploys:
   - Service → **Variables / Storage → Add Volume**
   - Mount Path: `/data`
   - Railway automatically sets `RAILWAY_VOLUME_MOUNT_PATH=/data`, which `config.py` uses for `/data/restro_chaupati.db`, `/data/uploads`, and `/data/.secret_key`.
4. Add these **Variables** in Railway:
   - `FLASK_ENV=production`
   - `FLASK_DEBUG=false`
   - `SESSION_COOKIE_SECURE=true`
   - `SECRET_KEY=<64-char random hex>`
   - `DEFAULT_ADMIN_USERNAME=admin`
   - `DEFAULT_ADMIN_PASSWORD=<strong private admin password>`
   - `DEFAULT_STAFF_PIN=<private 4-6 digit staff PIN>`
   - `PAYMENT_WEBHOOK_SECRET=<strong random secret>`
5. Under **Settings → Networking → Public Networking**, click **Generate Domain** (HTTPS).
   - `config.py` automatically detects `RAILWAY_PUBLIC_DOMAIN`, or you can explicitly set `APP_BASE_URL=https://<your-domain>.up.railway.app`.
6. Verify `/health`, `/menu?table=T05`, `/staff/login`, and `/admin/login` on the live `https://` URL before generating printable table QR codes in `/admin/qr`.

## 2. Pre-Launch Checklist (from Project Documentation)
- Confirm legal business name, address, GSTIN, and tax/GST settings in `/admin/settings` with the owner/accountant before enabling GST billing.
- Change initial admin password and staff PIN via `/admin/settings` if needed.

## 3. Running Locally
```powershell
.\.venv\Scripts\python.exe app.py
```

## 4. Backups & Recovery
Create a consistent hot backup of SQLite (`instance/restro_chaupati.db`) and `uploads/`:
```powershell
.\.venv\Scripts\python.exe scripts\backup_db.py
```
Restore from a backup folder:
```powershell
.\.venv\Scripts\python.exe scripts\backup_db.py --restore backups\backup_YYYYMMDD_HHMMSS
```

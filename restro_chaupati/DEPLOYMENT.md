# Restro Chaupati — Deployment & Operations Guide

## 1. Pre-Launch Checklist (from Project Documentation)
- Set `FLASK_ENV=production` and a strong random `SECRET_KEY` in `.env` (never commit `.env`).
- Change `DEFAULT_ADMIN_PASSWORD` and reset the Staff PIN in `/admin/settings`.
- Confirm legal business name, address, GSTIN, and tax/GST settings in `/admin/settings` with the owner/accountant before enabling GST billing.
- Serve behind HTTPS (e.g., Nginx/Caddy reverse proxy + Waitress/Gunicorn WSGI) with `SESSION_COOKIE_SECURE=true`.
- Set `APP_BASE_URL=https://<your-verified-domain>` before generating printable table QR codes in `/admin/qr`.

## 2. Running Locally
```powershell
.\.venv\Scripts\python.exe app.py
```

## 3. Backups & Recovery
Create a consistent hot backup of SQLite (`instance/restro_chaupati.db`) and `uploads/`:
```powershell
.\.venv\Scripts\python.exe scripts\backup_db.py
```
Restore from a backup folder:
```powershell
.\.venv\Scripts\python.exe scripts\backup_db.py --restore backups\backup_YYYYMMDD_HHMMSS
```

"""Safe SQLite + uploads backup and restore utility for Restro Chaupati."""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def backup_system(db_path: Path, uploads_dir: Path, backups_root: Path) -> Path:
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backups_root / f"backup_{stamp}"
    dest.mkdir(parents=True, exist_ok=True)

    # Consistent online backup via SQLite backup API
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest / "restro_chaupati.db"))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    if uploads_dir.exists():
        shutil.copytree(uploads_dir, dest / "uploads", dirs_exist_ok=True)
    return dest


def restore_system(backup_dir: Path, db_path: Path, uploads_dir: Path) -> None:
    backup_db = backup_dir / "restro_chaupati.db"
    if not backup_db.exists():
        raise FileNotFoundError(f"Backup database missing in {backup_dir}")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_db, db_path)

    backup_uploads = backup_dir / "uploads"
    if backup_uploads.exists():
        uploads_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(backup_uploads, uploads_dir, dirs_exist_ok=True)


if __name__ == "__main__":
    base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Backup or restore Restro Chaupati SQLite DB & uploads.")
    parser.add_argument("--restore", type=str, help="Path to backup directory to restore from.")
    args = parser.parse_args()

    db_file = base / "instance" / "restro_chaupati.db"
    uploads = base / "uploads"
    backups = base / "backups"

    if args.restore:
        restore_system(Path(args.restore), db_file, uploads)
        print(f"Restored from {args.restore}")
    else:
        created = backup_system(db_file, uploads, backups)
        print(f"Backup created at {created}")

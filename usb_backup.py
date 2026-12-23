"""Moves readings from the collector laptop to the main laptop by USB.

    python usb_backup.py export            on the collector: makes one file to copy
    python usb_backup.py import FILE.db    on the main laptop: adds its readings

This is the backup for the automatic copying in Receiver.py. A reading that is
already in PostgreSQL is skipped, so importing the same file twice is safe.
"""
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import Receiver

OUT_FOLDER = Receiver.FOLDER / "usb_backup"


def export_readings():
    """Copies wattwhy.db safely, even while Receiver.py is saving to it."""
    if not Receiver.DB_FILE.exists():
        raise SystemExit("wattwhy.db was not found, so there is nothing to copy yet.")
    OUT_FOLDER.mkdir(exist_ok=True)
    target = OUT_FOLDER / f"wattwhy-readings-{datetime.now():%Y-%m-%d-%H%M%S}.db"
    with closing(sqlite3.connect(Receiver.DB_FILE, timeout=30)) as source, \
            closing(sqlite3.connect(target)) as copy:
        source.backup(copy)
    return target


def import_readings(file, remote):
    """Adds the file's readings to PostgreSQL. Returns (in the file, newly added)."""
    file = Path(file)
    if not file.is_file():
        raise SystemExit(f"File not found: {file}")
    with tempfile.TemporaryDirectory() as folder:
        # Work on a copy, so the file on the USB stick is never changed.
        work = Path(folder) / "import.db"
        shutil.copyfile(file, work)
        with closing(sqlite3.connect(work)) as db:
            try:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}
                ready = set(Receiver.TABLES) <= tables and "uid" in {
                    row[1] for row in db.execute("PRAGMA table_info(readings)")}
            except sqlite3.DatabaseError:
                ready = False
            if not ready:
                raise SystemExit("This is not a WattWhy readings file. Nothing was added.")
            total = added = 0
            for table in Receiver.TABLES:
                # Send everything, including readings marked as sent: they may
                # have been lost from the main laptop since.
                db.execute(f"UPDATE {table} SET sent = 0")
                db.commit()
                before = count(remote, table)
                total += Receiver.send_unsent(db, remote, table)
                added += count(remote, table) - before
            return total, added


def count(remote, table):
    return remote.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def main():
    if sys.argv[1:] == ["export"]:
        target = export_readings()
        print("Copy this file to the USB stick:")
        print(target)
    elif len(sys.argv) == 3 and sys.argv[1] == "import":
        import psycopg
        url = Receiver.database_url()
        if not url:
            raise SystemExit("DATABASE_URL is not set in .env.")
        with psycopg.connect(url, connect_timeout=10) as remote:
            total, added = import_readings(sys.argv[2], remote)
        print(f"Readings in the file: {total}")
        print(f"New readings added: {added}")
        print(f"Already there, skipped: {total - added}")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

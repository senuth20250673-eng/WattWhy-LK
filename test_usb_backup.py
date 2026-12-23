"""Checks the USB backup against a real PostgreSQL. Set TEST_DATABASE_URL to an
empty test database, never the real one. Without it, those tests are skipped."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import Receiver
import usb_backup

URL = os.environ.get("TEST_DATABASE_URL")


class UsbBackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        for module, name, value in ((Receiver, "DB_FILE", folder / "wattwhy.db"),
                                    (usb_backup, "OUT_FOLDER", folder / "out")):
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, value)

    def fill(self):
        db = Receiver.open_local()
        self.addCleanup(db.close)
        for power in (100, 200, 300):
            Receiver.save_reading(db, "test", power)
        Receiver.save_fridge(db, "test", 4.5, True)
        return db

    def test_export_copies_every_reading(self):
        self.fill()
        with closing(sqlite3.connect(usb_backup.export_readings())) as copy:
            self.assertEqual(copy.execute("SELECT count(*) FROM readings").fetchone()[0], 3)
            self.assertEqual(copy.execute("SELECT count(*) FROM fridge_readings").fetchone()[0], 1)

    def test_import_refuses_other_files(self):
        for content in (b"hello", b""):
            other = Path(self.tmp.name) / "other.db"
            other.write_bytes(content)
            with self.assertRaises(SystemExit):
                usb_backup.import_readings(other, None)

    @unittest.skipUnless(URL, "TEST_DATABASE_URL is not set")
    def test_no_reading_is_added_twice(self):
        import psycopg
        db = self.fill()
        with psycopg.connect(URL) as remote:
            remote.execute("""CREATE TEMP TABLE readings (uid UUID PRIMARY KEY,
                ts TIMESTAMPTZ NOT NULL, topic TEXT NOT NULL, power_w DOUBLE PRECISION NOT NULL)""")
            remote.execute("""CREATE TEMP TABLE fridge_readings (uid UUID PRIMARY KEY,
                ts TIMESTAMPTZ NOT NULL, topic TEXT NOT NULL, temp_c DOUBLE PRECISION, door_open BOOLEAN)""")
            remote.commit()
            # These three already went over the network.
            self.assertEqual(Receiver.send_unsent(db, remote), 3)
            file = usb_backup.export_readings()
            original = file.read_bytes()
            self.assertEqual(usb_backup.import_readings(file, remote), (4, 1))
            self.assertEqual(usb_backup.import_readings(file, remote), (4, 0))
            self.assertEqual(file.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()

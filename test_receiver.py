"""Checks saving, catch-up after an outage, and no duplicates, using a stand-in
for PostgreSQL. It does not test the SQL against a real PostgreSQL server."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import Receiver


class FakePostgres:
    def __init__(self):
        self.rows = {}
        self.pending = {}
        self.fail_commit = False

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def executemany(self, sql, values):
        for v in values:
            self.pending.setdefault(v[0], v)

    def commit(self):
        for uid, v in self.pending.items():
            self.rows.setdefault(uid, v)
        self.pending = {}
        if self.fail_commit:  # saved, but the reply was lost
            raise ConnectionError


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        Receiver.DB_FILE = Path(self.tmp.name) / "test.db"

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_catches_up_without_duplicates(self):
        self.db = Receiver.open_local()
        for power in (100, 200, 300):
            Receiver.save_reading(self.db, "t", power)
        remote = FakePostgres()
        remote.fail_commit = True
        with self.assertRaises(ConnectionError):
            Receiver.send_unsent(self.db, remote)
        self.assertEqual(self.unsent(), 3)
        remote.fail_commit = False
        self.assertEqual(Receiver.send_unsent(self.db, remote), 3)
        self.assertEqual(sorted(v[3] for v in remote.rows.values()), [100, 200, 300])
        self.assertEqual(self.unsent(), 0)
        self.assertEqual(Receiver.send_unsent(self.db, remote), 0)
        self.assertIsNotNone(next(iter(remote.rows.values()))[1].tzinfo)

    def test_upgrades_old_database(self):
        old = sqlite3.connect(Receiver.DB_FILE)
        old.execute("CREATE TABLE readings (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "ts TEXT, topic TEXT, power_w REAL)")
        old.execute("INSERT INTO readings (ts, topic, power_w) "
                    "VALUES ('2026-12-22 16:00:00', 't', 50)")
        old.commit()
        old.close()
        self.db = Receiver.open_local()
        self.assertEqual(Receiver.send_unsent(self.db, FakePostgres()), 1)

    def test_fridge_message_is_saved_and_sent(self):
        self.db = Receiver.open_local()
        for payload in (b'{"temp_c": 4.25, "door_open": true}', b'{"temp_c": null, "door_open": false}',
                        b'{"temp_c": 5, "door_open": null}', b'{"temp_c": 4, "door_open": 1}',
                        b'{"temp_c": 4, "door_open": "no"}', b'{"temp_c": 4}', b'broken'):
            Receiver.on_message(None, self.db, SimpleNamespace(topic=Receiver.FRIDGE_TOPIC, payload=payload))
        remote = FakePostgres()
        self.assertEqual(Receiver.send_unsent(self.db, remote, "fridge_readings"), 5)
        self.assertEqual([v[3:] for v in remote.rows.values()], [(4.25, True), (None, False), (5, None), (4, True), (4, None)])
        self.assertEqual(Receiver.send_unsent(self.db, remote, "fridge_readings"), 0)
        self.assertEqual(self.unsent(), 0)

    def test_second_copy_does_not_start(self):
        self.db = Receiver.open_local()
        with Receiver.only_copy():
            with self.assertRaises(SystemExit):
                Receiver.only_copy()
        Receiver.only_copy().close()

    def unsent(self):
        return self.db.execute("SELECT count(*) FROM readings WHERE sent = 0").fetchone()[0]


if __name__ == "__main__":
    unittest.main()

"""Receives WattWhy meter and fridge readings over MQTT.

Every reading is saved in wattwhy.db first. If DATABASE_URL is set in .env,
it is then copied to PostgreSQL. Readings that could not be sent stay marked
as unsent and are sent, without duplicates, once PostgreSQL is back.
"""
import json
import os
import socket
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

import paho.mqtt.client as mqtt

FOLDER = Path(__file__).resolve().parent
DB_FILE = FOLDER / "wattwhy.db"
BROKER = "localhost"
TOPIC = "wattwhy/home1/meter"
FRIDGE_TOPIC = "wattwhy/home1/fridge"
RETRY_SECONDS = 10
LOCK_PORT = 18830  # held while running, so a second copy can't start
BATCH_SIZE = 500

# The values each table holds, besides uid, ts and topic
TABLES = {"readings": ("power_w",), "fridge_readings": ("temp_c", "door_open")}

new_reading = threading.Event()


def database_url():
    """DATABASE_URL from the environment, or else from the private .env file."""
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env_file = FOLDER / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "DATABASE_URL":
                return value.strip().strip("\"'")
    return ""


def open_local():
    db = sqlite3.connect(DB_FILE, timeout=30)
    db.execute("""CREATE TABLE IF NOT EXISTS readings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, topic TEXT, power_w REAL)""")
    columns = [row[1] for row in db.execute("PRAGMA table_info(readings)")]
    if "uid" not in columns:
        db.execute("ALTER TABLE readings ADD COLUMN uid TEXT")
    if "sent" not in columns:
        db.execute("ALTER TABLE readings ADD COLUMN sent INTEGER NOT NULL DEFAULT 0")
    for (row_id,) in db.execute("SELECT id FROM readings WHERE uid IS NULL").fetchall():
        db.execute("UPDATE readings SET uid = ? WHERE id = ?", (str(uuid.uuid4()), row_id))
    # temp_c is empty when the temperature sensor gave no reading, and
    # door_open is empty when no door sensor is connected.
    db.execute("""CREATE TABLE IF NOT EXISTS fridge_readings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL, topic TEXT NOT NULL, temp_c REAL, door_open INTEGER,
        uid TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0)""")
    db.commit()
    return db


def save_reading(db, topic, power):
    db.execute(
        "INSERT INTO readings (ts, topic, power_w, uid) "
        "VALUES (datetime('now','localtime'), ?, ?, ?)",
        (topic, power, str(uuid.uuid4())))
    db.commit()
    new_reading.set()


def save_fridge(db, topic, temp, door_open):
    db.execute(
        "INSERT INTO fridge_readings (ts, topic, temp_c, door_open, uid) "
        "VALUES (datetime('now','localtime'), ?, ?, ?, ?)",
        (topic, temp, door_open, str(uuid.uuid4())))
    db.commit()
    new_reading.set()


def send_unsent(local, remote, table="readings"):
    """Copy unsent readings to PostgreSQL, oldest first. Returns how many."""
    columns = TABLES[table]
    names = ", ".join(columns)
    marks = ", ".join(["%s"] * (3 + len(columns)))
    total = 0
    while True:
        rows = local.execute(
            f"SELECT id, uid, ts, topic, {names} FROM {table} "
            "WHERE sent = 0 ORDER BY id LIMIT ?", (BATCH_SIZE,)).fetchall()
        if not rows:
            return total
        # ts is this laptop's local time, so attach its time zone.
        values = [(uid, datetime.fromisoformat(ts).astimezone(), topic,
                   *(bool(v) if name == "door_open" and v is not None else v for name, v in zip(columns, rest)))
                  for _, uid, ts, topic, *rest in rows]
        with remote.cursor() as cur:
            cur.executemany(
                f"INSERT INTO {table} (uid, ts, topic, {names}) "
                f"VALUES ({marks}) ON CONFLICT (uid) DO NOTHING", values)
        remote.commit()
        # Marked only after PostgreSQL has confirmed the whole batch.
        local.executemany(f"UPDATE {table} SET sent = 1 WHERE id = ?",
                          [(row[0],) for row in rows])
        local.commit()
        total += len(rows)


def sync_forever(url):
    import psycopg
    local = open_local()
    while True:
        try:
            with psycopg.connect(url, connect_timeout=10) as remote:
                remote.execute("""CREATE TABLE IF NOT EXISTS readings (
                    uid UUID PRIMARY KEY,
                    ts TIMESTAMPTZ NOT NULL,
                    topic TEXT NOT NULL,
                    power_w DOUBLE PRECISION NOT NULL)""")
                remote.execute("""CREATE TABLE IF NOT EXISTS fridge_readings (
                    uid UUID PRIMARY KEY,
                    ts TIMESTAMPTZ NOT NULL,
                    topic TEXT NOT NULL,
                    temp_c DOUBLE PRECISION,
                    door_open BOOLEAN)""")
                remote.execute("CREATE INDEX IF NOT EXISTS fridge_readings_topic_ts "
                               "ON fridge_readings (topic, ts)")
                remote.commit()
                print("PostgreSQL connected")
                while True:
                    new_reading.clear()
                    count = sum(send_unsent(local, remote, table) for table in TABLES)
                    if count:
                        print("Sent to PostgreSQL:", count)
                    new_reading.wait(RETRY_SECONDS)
        except Exception as e:
            local.rollback()
            print(f"PostgreSQL unavailable ({type(e).__name__}). "
                  f"Readings are safe in wattwhy.db; retrying in {RETRY_SECONDS} s")
            threading.Event().wait(RETRY_SECONDS)


def on_connect(client, db, flags, reason_code, properties):
    print("Connected:", reason_code)
    client.subscribe([(TOPIC, 0), (FRIDGE_TOPIC, 0)])


def read_fridge(text):
    """Returns (temperature, door open) from a fridge message. None means unknown."""
    data = json.loads(text)
    temp, door_open = data["temp_c"], data.get("door_open")
    if door_open not in (0, 1, None):  # true and false count as 1 and 0
        raise ValueError("door_open must be true, false or null")
    return None if temp is None else float(temp), None if door_open is None else bool(door_open)


def on_message(client, db, msg):
    if msg.topic == FRIDGE_TOPIC:
        try:
            temp, door_open = read_fridge(msg.payload.decode())
        except Exception as e:
            print("Bad message:", msg.payload, e)
            return
        save_fridge(db, msg.topic, temp, door_open)
        print("Saved: fridge", "no temperature" if temp is None else f"{temp} °C,",
              "door unknown" if door_open is None else "door open" if door_open else "door closed")
        return
    try:
        text = msg.payload.decode()
        if text.strip().startswith("{"):
            power = float(json.loads(text)["power_w"])
        else:
            power = float(text)
    except Exception as e:
        print("Bad message:", msg.payload, e)
        return
    save_reading(db, msg.topic, power)
    print("Saved:", power, "W")


def only_copy():
    """Holds a local port until this program ends. Two copies would save every
    reading twice, so a second one stops here."""
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
        lock.listen()
    except OSError:
        raise SystemExit("Receiver.py is already running. You can close this window.")
    return lock


def main():
    lock = only_copy()  # keep this name: closing the port would release it
    db = open_local()
    url = database_url()
    if url:
        threading.Thread(target=sync_forever, args=(url,), daemon=True).start()
    else:
        print("DATABASE_URL is not set in .env, so readings are only saved in wattwhy.db")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, userdata=db)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER, 1883)
    client.loop_forever()


if __name__ == "__main__":
    main()

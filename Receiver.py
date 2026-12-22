"""Receives WattWhy meter readings over MQTT.

Every reading is saved in wattwhy.db first. If DATABASE_URL is set in .env,
it is then copied to PostgreSQL. Readings that could not be sent stay marked
as unsent and are sent, without duplicates, once PostgreSQL is back.
"""
import json
import os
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
RETRY_SECONDS = 10
BATCH_SIZE = 500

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
    db.commit()
    return db


def save_reading(db, topic, power):
    db.execute(
        "INSERT INTO readings (ts, topic, power_w, uid) "
        "VALUES (datetime('now','localtime'), ?, ?, ?)",
        (topic, power, str(uuid.uuid4())))
    db.commit()
    new_reading.set()


def send_unsent(local, remote):
    """Copy unsent readings to PostgreSQL, oldest first. Returns how many."""
    total = 0
    while True:
        rows = local.execute(
            "SELECT id, uid, ts, topic, power_w FROM readings "
            "WHERE sent = 0 ORDER BY id LIMIT ?", (BATCH_SIZE,)).fetchall()
        if not rows:
            return total
        # ts is this laptop's local time, so attach its time zone.
        values = [(uid, datetime.fromisoformat(ts).astimezone(), topic, power)
                  for _, uid, ts, topic, power in rows]
        with remote.cursor() as cur:
            cur.executemany(
                "INSERT INTO readings (uid, ts, topic, power_w) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (uid) DO NOTHING", values)
        remote.commit()
        # Marked only after PostgreSQL has confirmed the whole batch.
        local.executemany("UPDATE readings SET sent = 1 WHERE id = ?",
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
                remote.commit()
                print("PostgreSQL connected")
                while True:
                    new_reading.clear()
                    count = send_unsent(local, remote)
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
    client.subscribe(TOPIC)


def on_message(client, db, msg):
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


def main():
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

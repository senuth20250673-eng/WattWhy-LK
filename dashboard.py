"""WattWhy dashboard. Run it, then open http://localhost:8050 on this laptop."""
import json
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg

from appliances import APPLIANCES, UNKNOWN, find_runs
from Receiver import FRIDGE_TOPIC, TOPIC, database_url
from sample_data import SAMPLE_TOPIC

PAGE = Path(__file__).resolve().parent / "dashboard.html"
TIME_ZONE = "Asia/Colombo"
MAX_DAYS = 366
MAX_GAP = timedelta(seconds=60)  # longer than this means readings were missing

# Each reading is the power until the next one. After a gap of more than a
# minute the meter was not being read, so only the first minute is counted.
ENERGY = """
    WITH r AS (
        SELECT ts, power_w,
               LEAST(EXTRACT(EPOCH FROM lead(ts) OVER (ORDER BY ts) - ts), 60) AS secs
        FROM readings
        WHERE topic = %(topic)s
          AND ts >= %(start)s::date::timestamptz
          AND ts < (%(end)s::date + 1)::timestamptz)
"""


def connect():
    return psycopg.connect(database_url(), connect_timeout=5,
                           options=f"-c timezone={TIME_ZONE}")


def live(topic):
    with connect() as db:
        row = db.execute(
            "SELECT ts, power_w, EXTRACT(EPOCH FROM now() - ts) FROM readings "
            "WHERE topic = %s ORDER BY ts DESC LIMIT 1", (topic,)).fetchone()
        today = db.execute("SELECT current_date").fetchone()[0]
    return {"today": today.isoformat(), "sample": topic != TOPIC,
            "latest": row and {"ts": row[0].isoformat(), "watts": row[1], "age": float(row[2])}}


def appliance_summary(db, topic, start, end):
    """Running time and energy of each appliance within the chosen dates."""
    # Start early, so that something already on at midnight is recognised.
    rows = db.execute("""
        SELECT ts, power_w, now(), %(start)s::date::timestamptz, (%(end)s::date + 1)::timestamptz
        FROM readings WHERE topic = %(topic)s
          AND ts >= %(start)s::date::timestamptz - interval '3 hours'
          AND ts < (%(end)s::date + 1)::timestamptz
        ORDER BY ts""", {"topic": topic, "start": start, "end": end}).fetchall()
    summary = {name: {"name": name, "count": 0, "minutes": 0, "kwh": 0, "running": False, "runs": []}
               for name in [*APPLIANCES, UNKNOWN]}
    if not rows:
        return list(summary.values())
    now, first, last = rows[0][2:]
    for run in find_runs([row[:2] for row in rows], now):
        run.start, run.end = max(run.start, first), min(run.end, last)
        if run.end <= run.start:
            continue
        item = summary[run.name]
        length = (run.end - run.start).total_seconds() / 60
        item["count"] += 1
        item["minutes"] += length
        item["kwh"] += run.kwh
        item["running"] |= run.running
        item["runs"].append({"start": run.start.isoformat(), "end": run.end.isoformat(),
                             "minutes": length, "watts": run.watts, "kwh": run.kwh,
                             "running": run.running})
    return list(summary.values())


def history(topic, start, end):
    args = {"topic": topic, "start": start, "end": end}
    with connect() as db:
        kwh, peak = db.execute(ENERGY + """
            SELECT COALESCE(sum(power_w * secs), 0) / 3600000, max(power_w) FROM r""",
            args).fetchone()
        if start == end:
            rows = db.execute(ENERGY + """
                SELECT date_bin('10 minutes', ts, %(start)s::date::timestamptz) AS t,
                       avg(power_w) FROM r GROUP BY t ORDER BY t""", args).fetchall()
            points = [{"t": t.isoformat(), "minute": t.hour * 60 + t.minute, "value": v}
                      for t, v in rows]
        else:
            found = dict(db.execute(ENERGY + """
                SELECT ts::date AS d, COALESCE(sum(power_w * secs), 0) / 3600000
                FROM r GROUP BY d""", args).fetchall())
            days = [start + timedelta(n) for n in range((end - start).days + 1)]
            points = [{"t": d.isoformat(), "value": None if d not in found else float(found[d])}
                      for d in days]
        appliances = appliance_summary(db, topic, start, end)
    return {"kwh": float(kwh), "peak": peak, "kind": "day" if start == end else "range",
            "points": points, "appliances": appliances}


def find_openings(changes, last_ts):
    """Door openings as [(start, end), ...]. changes holds (ts, door_open,
    previous ts) for each row where the door moved or readings were missing."""
    openings, opened = [], None
    for ts, door_open, previous in changes:
        gap = previous is not None and ts - previous > MAX_GAP
        if opened and (gap or not door_open):
            # After a gap, only the time up to the last reading is known.
            openings.append((opened, previous if gap else ts))
            opened = None
        if door_open and not opened:
            opened = ts
    if opened:
        openings.append((opened, last_ts))
    return openings


def fridge(start, end):
    args = {"topic": FRIDGE_TOPIC, "start": start, "end": end, "gap": MAX_GAP}
    chosen = """topic = %(topic)s AND ts >= %(start)s::date::timestamptz
                AND ts < (%(end)s::date + 1)::timestamptz"""
    with connect() as db:
        latest = db.execute(
            "SELECT ts, temp_c, door_open, EXTRACT(EPOCH FROM now() - ts) FROM fridge_readings "
            "WHERE topic = %(topic)s ORDER BY ts DESC LIMIT 1", args).fetchone()
        low, high, last_ts = db.execute(
            f"SELECT min(temp_c), max(temp_c), max(ts) FROM fridge_readings WHERE {chosen}",
            args).fetchone()
        changes = db.execute(f"""
            SELECT ts, door_open, previous FROM (
                SELECT ts, door_open, lag(ts) OVER w AS previous, lag(door_open) OVER w AS was_open
                FROM fridge_readings WHERE {chosen} WINDOW w AS (ORDER BY ts)) r
            WHERE door_open IS DISTINCT FROM was_open OR ts - previous > %(gap)s
            ORDER BY ts""", args).fetchall()
    return {"latest": latest and {"ts": latest[0].isoformat(), "temp": latest[1],
                                  "door_open": latest[2], "age": float(latest[3])},
            "low": low, "high": high,
            "openings": [{"start": a.isoformat(), "seconds": (b - a).total_seconds()}
                         for a, b in find_openings(changes, last_ts)]}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        topic = SAMPLE_TOPIC if query.get("sample") == ["1"] else TOPIC
        try:
            if url.path == "/":
                return self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/live":
                return self.reply_json(200, live(topic))
            if url.path in ("/api/history", "/api/fridge"):
                start = date.fromisoformat(query["start"][0])
                end = date.fromisoformat(query["end"][0])
                if not 0 <= (end - start).days < MAX_DAYS:
                    raise ValueError
                if url.path == "/api/fridge":
                    return self.reply_json(200, fridge(start, end))
                return self.reply_json(200, history(topic, start, end))
            self.reply_json(404, {"error": "Not found"})
        except (KeyError, ValueError):
            self.reply_json(400, {"error": "Choose a valid date range of up to a year."})
        except psycopg.Error as e:
            print(datetime.now().strftime("%H:%M:%S"), "Database error:", type(e).__name__)
            self.reply_json(503, {"error": "The database is not running."})

    def reply_json(self, status, data):
        self.reply(status, json.dumps(data).encode(), "application/json")

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if not database_url():
        raise SystemExit("Run setup_database.py first.")
    # 127.0.0.1 keeps the dashboard private to this laptop.
    server = ThreadingHTTPServer(("127.0.0.1", 8050), Handler)
    print("Dashboard running at http://localhost:8050 (Ctrl+C to stop)")
    server.serve_forever()

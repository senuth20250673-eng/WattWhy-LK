"""WattWhy dashboard. Run it, then open http://localhost:8050 on this laptop."""
import json
import os
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg

from Receiver import TOPIC, database_url

PAGE = Path(__file__).resolve().parent / "dashboard.html"
TIME_ZONE = "Asia/Colombo"
SHOWN_TOPIC = os.environ.get("DASHBOARD_TOPIC", TOPIC)
MAX_DAYS = 366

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


def live():
    with connect() as db:
        row = db.execute(
            "SELECT ts, power_w, EXTRACT(EPOCH FROM now() - ts) FROM readings "
            "WHERE topic = %s ORDER BY ts DESC LIMIT 1", (SHOWN_TOPIC,)).fetchone()
        today = db.execute("SELECT current_date").fetchone()[0]
    return {"today": today.isoformat(), "sample": SHOWN_TOPIC != TOPIC,
            "latest": row and {"ts": row[0].isoformat(), "watts": row[1], "age": float(row[2])}}


def history(start, end):
    args = {"topic": SHOWN_TOPIC, "start": start, "end": end}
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
    return {"kwh": float(kwh), "peak": peak, "kind": "day" if start == end else "range",
            "points": points}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path == "/":
                return self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/live":
                return self.reply_json(200, live())
            if url.path == "/api/history":
                query = parse_qs(url.query)
                start = date.fromisoformat(query["start"][0])
                end = date.fromisoformat(query["end"][0])
                if not 0 <= (end - start).days < MAX_DAYS:
                    raise ValueError
                return self.reply_json(200, history(start, end))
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

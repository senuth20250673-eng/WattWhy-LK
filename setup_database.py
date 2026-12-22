"""One-time setup: creates the WattWhy PostgreSQL database on this computer.

Passwords are random and are written only to .env, which git ignores. The
programs use a limited "wattwhy" login, not the administrator login.
"""
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import psycopg
from psycopg import sql

PG_HOME = Path(os.environ.get("WATTWHY_PG_HOME", r"D:\PostgreSQL"))
PG_BIN = PG_HOME / "18" / "Library" / "bin"
PG_DATA = PG_HOME / "data"
ENV_FILE = Path(__file__).resolve().parent / ".env"
HOST, PORT = "127.0.0.1", 5432
NAME = "wattwhy"  # both the database and its login


def main():
    if ENV_FILE.exists() or PG_DATA.exists():
        raise SystemExit("Already set up (.env or the data folder exists). Nothing was changed.")

    admin_password = secrets.token_urlsafe(24)
    app_password = secrets.token_urlsafe(24)
    url = f"postgresql://{NAME}:{app_password}@{HOST}:{PORT}/{NAME}"
    ENV_FILE.write_text(f"DATABASE_URL={url}\nPOSTGRES_ADMIN_PASSWORD={admin_password}\n",
                        encoding="utf-8")

    handle, password_file = tempfile.mkstemp()
    try:
        with os.fdopen(handle, "w") as f:
            f.write(admin_password)
        subprocess.run([PG_BIN / "initdb.exe", "-D", PG_DATA, "-U", "postgres",
                        "--auth=scram-sha-256", f"--pwfile={password_file}",
                        "--encoding=UTF8", "--locale=C"],
                       check=True, stdout=subprocess.DEVNULL)
    finally:
        os.remove(password_file)

    with open(PG_DATA / "postgresql.conf", "a", encoding="utf-8") as f:
        f.write("\n# WattWhy: accept connections from this computer only\n"
                f"listen_addresses = '{HOST}'\nport = {PORT}\n")
    subprocess.run([PG_BIN / "pg_ctl.exe", "start", "-w", "-D", PG_DATA,
                    "-l", PG_HOME / "server.log"], check=True, stdout=subprocess.DEVNULL)

    with psycopg.connect(host=HOST, port=PORT, user="postgres", password=admin_password,
                         dbname="postgres", autocommit=True) as admin:
        name = sql.Identifier(NAME)
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            name, sql.Literal(app_password)))
        admin.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(name, name))
    with psycopg.connect(url) as db:
        db.execute("""CREATE TABLE readings (
            uid UUID PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL,
            topic TEXT NOT NULL,
            power_w DOUBLE PRECISION NOT NULL)""")
        db.execute("CREATE INDEX readings_topic_ts ON readings (topic, ts)")
    print("Done. The WattWhy database is ready.")


if __name__ == "__main__":
    main()

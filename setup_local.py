"""One-time setup for a new local database. Never modify an existing role or database."""

import os
import secrets
import sys
from getpass import getpass

import psycopg
from psycopg import sql

from config import ROOT
from dao.db import connect
from dao.user_dao import set_password
from init_db import migrate, seed


def setup():
    if (ROOT / ".env").exists() or os.getenv("DATABASE_URL") or os.getenv("RENDER"):
        sys.exit("An environment is already configured. Use python init_db.py to migrate it.")
    # The local operator uses libpq's configured authentication, or a hidden prompt.
    opts = dict(
        host="localhost",
        port=5432,
        user="postgres",
        dbname="postgres",
        connect_timeout=5,
        autocommit=True,
    )
    try:
        operator = psycopg.connect(**opts)
    except psycopg.OperationalError:
        if not sys.stdin.isatty():
            sys.exit(
                "Local PostgreSQL requires an operator login. Run setup_local.py in a terminal."
            )
        operator = psycopg.connect(**opts, password=getpass("Local PostgreSQL password: "))
    secret = secrets.token_urlsafe(36)
    with operator:
        if operator.execute("""SELECT 1 FROM pg_database WHERE datname='elibrary_app'
                            UNION ALL SELECT 1 FROM pg_roles WHERE rolname='elibrary_app'""").fetchone():
            sys.exit("elibrary_app already exists. No existing database or account was changed.")
        operator.execute(
            sql.SQL("CREATE ROLE elibrary_app LOGIN PASSWORD {}").format(sql.Literal(secret))
        )
        operator.execute("CREATE DATABASE elibrary_app OWNER elibrary_app")
    url = f"postgresql://elibrary_app:{secret}@localhost:5432/elibrary_app"
    with (ROOT / ".env").open("x", encoding="utf8") as f:
        f.write(f"DATABASE_URL={url}\nSECRET_KEY={secrets.token_urlsafe(48)}\n")
    with connect(url) as conn:
        migrate(conn)
        seed(conn)
        password = secrets.token_urlsafe(18)
        (ROOT / "instance").mkdir(exist_ok=True)
        with (ROOT / "instance" / "first-login.txt").open("x", encoding="utf8") as f:
            f.write(
                f"Local E-Library only\nUsername: admin\nTemporary password: {password}\n\nSign in at http://127.0.0.1:5055/login and change it under Account.\n"
            )
        set_password(conn, "admin", password, admin=True)
    print(
        "Created elibrary_app on localhost:5432. Private login saved in instance/first-login.txt."
    )


if __name__ == "__main__":
    try:
        setup()
    except psycopg.Error as exc:
        sys.exit(
            f"PostgreSQL error ({type(exc).__name__}). Check local service access and privileges."
        )

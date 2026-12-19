"""Apply SQL migrations, bootstrap an admin once, or reset an account interactively."""

import argparse
import getpass
import os
import re
import sys

import psycopg

from config import ROOT, settings
from dao.db import connect
from dao.user_dao import set_password, set_password_hash


def migrate(conn):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(281073)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS library_migrations (version text PRIMARY KEY, applied_at timestamptz DEFAULT now())"
        )
        for path in sorted((ROOT / "migrations").glob("*.sql")):
            if not conn.execute(
                "SELECT 1 FROM library_migrations WHERE version=%s", (path.name,)
            ).fetchone():
                conn.execute(path.read_text(encoding="utf8"))
                conn.execute("INSERT INTO library_migrations(version) VALUES (%s)", (path.name,))


def seed(conn):
    from examples import EXAMPLES

    with conn.transaction():
        for title, author, category, code, description in EXAMPLES:
            conn.execute(
                """INSERT INTO books(title,author,category,isbn,description,source_url)
                            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (isbn) DO NOTHING""",
                (
                    title,
                    author,
                    category,
                    f"PG-{code}",
                    description,
                    f"https://www.gutenberg.org/ebooks/{code}",
                ),
            )


def bootstrap(conn, username, password=None, *, verifier=None):
    # Never replace an existing bcrypt login when the service restarts.
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(281073)")
        existing = conn.execute(
            "SELECT password,user_type FROM users WHERE username=%s", (username,)
        ).fetchone()
        if (
            existing
            and existing["user_type"] == "Admin"
            and not re.fullmatch(r"[a-fA-F0-9]{64}", existing["password"])
        ):
            return
        if verifier:
            set_password_hash(conn, username, verifier, admin=True)
        else:
            set_password(conn, username, password, admin=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--admin", metavar="USERNAME", help="Create or reset a library administrator"
    )
    actions.add_argument("--reset", metavar="USERNAME", help="Reset an existing library account")
    parser.add_argument("--seed", action="store_true", help="Add sample catalog entries")
    options = parser.parse_args(argv)
    url = settings()["DATABASE_URL"]
    if not url:
        sys.exit("Set DATABASE_URL in .env or your service environment first.")
    try:
        with connect(url) as conn:
            migrate(conn)
            if options.admin or options.reset:
                password = getpass.getpass("New library password (10 or more characters): ")
                if getpass.getpass("Confirm new password: ") != password:
                    sys.exit("Passwords do not match. No password change was made.")
                set_password(
                    conn, options.admin or options.reset, password, admin=bool(options.admin)
                )
                print("Password saved. Previous sessions are invalid.")
            elif os.getenv("ADMIN_BCRYPT") or os.getenv("ADMIN_PASSWORD"):
                bootstrap(
                    conn,
                    os.getenv("ADMIN_USERNAME", "admin"),
                    os.getenv("ADMIN_PASSWORD"),
                    verifier=os.getenv("ADMIN_BCRYPT"),
                )
            if options.seed or os.getenv("SEED_BOOKS") == "1":
                seed(conn)
        print("Library schema is up to date.")
    except psycopg.errors.UniqueViolation:
        sys.exit(
            "Conflicting records. Check for multiple open loans on a book before migrating. No loans were discarded."
        )
    except psycopg.Error as exc:
        sys.exit(
            f"Database setup failed ({type(exc).__name__}). Check PostgreSQL, DATABASE_URL, and schema privileges."
        )
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()

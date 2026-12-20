import psycopg
from flask import current_app, g
from psycopg.rows import dict_row


def connect(url):
    return psycopg.connect(
        url, row_factory=dict_row, connect_timeout=6, autocommit=True, prepare_threshold=None
    )


def backend():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_URL"])
        role = g.db.execute("SELECT to_regrole('elibrary_web_v3') AS role").fetchone()["role"]
        if role:
            g.db.execute("SET ROLE elibrary_web_v3")
            if not g.db.execute(
                "SELECT row_security_active('users') AND row_security_active('saved_books') AND row_security_active('transactions') AS ok"
            ).fetchone()["ok"]:
                raise RuntimeError("Runtime identity not restricted")
        elif current_app.config["REQUIRE_WEB_ROLE"]:
            raise RuntimeError("Runtime role unavailable")
    return g.db


def set_identity(conn, username, staff=False):
    conn.execute(
        "SELECT set_config('library.reader',%s,true),set_config('library.staff',%s,true)",
        (username, "yes" if staff else "no"),
    )


def db():
    conn = backend()
    if not g.get("in_tx"):
        conn.execute("BEGIN")
        g.in_tx = True
        user = g.get("user")
        set_identity(
            conn, user["username"] if user else "", bool(user and user["user_type"] == "Admin")
        )
    return conn


def finish(response):
    if g.pop("in_tx", False):
        g.db.execute("COMMIT" if response.status_code < 400 else "ROLLBACK")
    return response


def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()

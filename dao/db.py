import psycopg
from flask import current_app, g
from psycopg.rows import dict_row


def connect(url):
    return psycopg.connect(
        url, row_factory=dict_row, connect_timeout=6, autocommit=True, prepare_threshold=None
    )


def db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_URL"])
    return g.db


def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()

import secrets

import psycopg
import pytest

from dao.db import connect
from init_db import migrate


def test_conflicting_loans_roll_back_safely(sandbox):
    with connect(sandbox) as db:
        db.execute("""
        CREATE TABLE transactions(id serial PRIMARY KEY, book_id int,student_username text,
          borrow_date date,return_date date,is_returned boolean);
        INSERT INTO transactions(book_id,student_username,is_returned)
          VALUES(1,'alice',false),(1,'bob',false);
        """)
        with pytest.raises(psycopg.errors.UniqueViolation):
            migrate(db)
        assert db.execute("SELECT count(*) AS count FROM transactions").fetchone()["count"] == 2
        assert (
            db.execute("SELECT to_regclass('library_migrations') AS name").fetchone()["name"]
            is None
        )


def test_throttle_recovers_without_blocking_other_users(app, accounts, conn):
    client = app.test_client()
    for _ in range(10):
        assert (
            client.post("/login", data={"username": "absent", "password": "unused"}).status_code
            == 200
        )
    assert (
        client.post("/login", data={"username": "absent", "password": "unused"}).status_code == 429
    )
    conn.execute("UPDATE login_attempts SET started_at=now()-interval '11 minutes'")
    assert (
        client.post("/login", data={"username": "absent", "password": "unused"}).status_code == 200
    )
    assert (
        client.post("/login", data={"username": "admin", "password": accounts[0]}).location
        == "/mfa"
    )


def test_owner_reset_for_existing_admin(login, app, conn):
    from dao.user_dao import set_password

    original = login("admin")
    new_secret = secrets.token_urlsafe(20)
    set_password(conn, "admin", new_secret, admin=True)
    assert original.get("/admin").location == "/login"
    assert (
        app.test_client()
        .post("/login", data={"username": "admin", "password": new_secret})
        .location
        == "/mfa"
    )

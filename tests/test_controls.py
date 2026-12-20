import json
import re
import secrets
from datetime import date
from unittest.mock import patch

import pyotp
import pytest
from psycopg.errors import InsufficientPrivilege

from admin import reminders
from config import ROOT
from dao.db import set_identity
from dao.user_dao import check_password, hash_password


def test_salted_passwords():
    password = secrets.token_urlsafe(20)
    a, b = hash_password(password), hash_password(password)
    assert a != b and a.startswith("$argon2id$") and check_password(password, b)


def test_rls_identity_lifetime(conn):
    if not conn.execute("SELECT to_regrole('elibrary_web_v3') AS r").fetchone()["r"]:
        pytest.skip("Use the temporary operator cluster or CI for the restricted role test.")
    conn.execute("SET ROLE elibrary_web_v3")
    for table in ("users", "saved_books", "transactions"):
        assert conn.execute("SELECT row_security_active(%s) AS ok", (table,)).fetchone()["ok"]
    with conn.transaction():
        set_identity(conn, "reader")
        assert conn.execute("SELECT username FROM users").fetchall() == [{"username": "reader"}]
        conn.execute("INSERT INTO saved_books(username,book_id) VALUES('reader',1)")
        conn.execute("""INSERT INTO transactions(student_username,book_id,borrow_date,return_date)
                 VALUES ('reader',2,current_date,current_date+14)""")
    assert not conn.execute("SELECT 1 FROM users").fetchone()
    with conn.transaction(force_rollback=True):
        set_identity(conn, "other")
        assert not conn.execute("SELECT 1 FROM saved_books").fetchone()
        assert not conn.execute("SELECT 1 FROM transactions").fetchone()
        assert conn.execute("UPDATE transactions SET renewed=true").rowcount == 0
        assert conn.execute("DELETE FROM saved_books").rowcount == 0
        with pytest.raises(InsufficientPrivilege), conn.transaction():
            conn.execute("INSERT INTO saved_books(username,book_id) VALUES ('reader',3)")
        conn.execute("INSERT INTO saved_books(username,book_id) VALUES ('other',3)")
    assert not conn.execute("SELECT 1 FROM users").fetchone()
    with conn.transaction():
        set_identity(conn, "reader")
        assert conn.execute("UPDATE transactions SET renewed=true").rowcount == 1
        assert conn.execute("DELETE FROM saved_books").rowcount == 1
    conn.execute("RESET ROLE")


def test_mfa_recovery_and_signin(app, accounts):
    client = app.test_client()
    login = dict(username="admin", password=accounts[0])
    assert client.post("/login", data=login).location == "/mfa"
    assert client.get("/admin").location == "/login"
    page = client.get("/mfa")
    key = re.search(r'class="manual-key">([A-Z2-7]+)<', page.text)[1]
    otp = pyotp.TOTP(key)
    codes = client.post("/mfa", data={"code": otp.now()})
    recovery = re.findall(r"<code>([0-9A-F]{20})</code>", codes.text)
    assert len(set(recovery)) == 8
    assert client.get("/admin").status_code == 200
    client.post("/logout")
    assert client.post("/login", data=login).location == "/mfa"
    assert "Verify your sign-in" in client.get("/mfa").text
    assert client.post("/mfa", data={"code": recovery[0]}).location == "/mfa"
    assert client.get("/admin").location == "/login"
    setup = client.get("/mfa")
    replacement = re.search(r'class="manual-key">([A-Z2-7]+)<', setup.text)[1]
    assert replacement != key
    response = client.post("/mfa", data={"code": pyotp.TOTP(replacement).now()})
    assert "Save your recovery codes" in response.text
    assert client.get("/admin").status_code == 200


def test_session_expiry_and_logout(app, accounts, conn):
    app.config["SESSION_COOKIE_SECURE"] = True
    c = app.test_client()

    def call(path, method="GET", **kwargs):
        return c.open(path, method=method, base_url="https://library.example", **kwargs)

    def login():
        r = call("/login", "POST", data={"username": "reader", "password": accounts[0]})
        cookie = r.headers["Set-Cookie"]
        assert all(k in cookie for k in ("Secure", "HttpOnly", "SameSite=Lax", "Max-Age=1800"))

    login()
    assert call("/account").status_code == 200
    conn.execute("UPDATE library_sessions SET expires_at=now()-interval '1 second'")
    assert call("/account").location == "/login"
    login()
    conn.execute("UPDATE library_sessions SET created_at=now()-interval '9 hours'")
    assert call("/account").location == "/login"
    login()
    call("/logout", "POST")
    assert call("/account").location == "/login"
    assert not conn.execute("""SELECT 1 FROM library_sessions WHERE expires_at>now()
              AND created_at>now()-interval '8 hours'""").fetchone()


def test_response_log_and_origin_policy(app, capsys):
    c = app.test_client()
    for origin in ("https://library.example", "https://external.invalid"):
        for method in ("GET", "OPTIONS"):
            r = c.open(
                "/api/v1/books",
                method=method,
                base_url="https://library.example",
                headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
            )
            assert r.status_code == 200
            assert not any(k.lower().startswith("access-control-") for k in r.headers.keys())
    capsys.readouterr()
    r = c.get("/api/v1/books?page=not-a-number")
    event = json.loads(capsys.readouterr().out)
    assert set(event) == {"route", "method", "request_id", "duration_ms", "status", "timestamp"}
    assert event["route"] == "/api/v1/books" and event["status"] == r.status_code == 400
    assert event["request_id"] == r.headers["X-Request-ID"] == r.json["request_id"]
    assert event["duration_ms"] >= 0


def test_shared_budget_reset_and_independence(conn, login):
    a, b = login("reader"), login("other")
    assert a.get("/saved").status_code == 200
    conn.execute("UPDATE request_budgets SET hits=180")
    r = a.get("/saved")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert b.get("/saved").status_code == 200
    conn.execute("UPDATE request_budgets SET resets_at=now()-interval '1 second'")
    assert a.get("/saved").status_code == 200


def test_mail_delivery_to_local_mock():
    config = dict(
        SMTP_SERVER="smtp.example",
        SMTP_PORT=587,
        EMAIL_ADDRESS="sender@example.org",
        EMAIL_PASSWORD=secrets.token_hex(),
    )
    row = dict(
        email="member@example.org",
        title="Example",
        return_date=date.today(),
        student_username="member",
    )
    with patch("admin.smtplib.SMTP") as mock:
        message, level = reminders(config, [row, {**row, "email": None}])
        smtp = mock.return_value.__enter__.return_value
        smtp.starttls.assert_called_once()
        smtp.send_message.assert_called_once()
    assert level == "success" and "1 of 2 reminders" in message


def test_artifact():
    files = [p for p in (ROOT / "assets").rglob("*") if p.is_file()]
    assert files
    for f in files + list((ROOT / "templates").glob("*.html")):
        assert f.suffix.lower() != ".map" and b"sourcemappingurl" not in f.read_bytes().lower()

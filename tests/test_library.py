import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pikepdf
import pyotp
import pytest
from PIL import Image

from dao.db import connect
from dao.transaction_dao import circulation
from dao.user_dao import check_password, set_password
from init_db import bootstrap, migrate, seed
from library import create_app
from second_factor import vault


def test_catalog_api(app, conn):
    seed(conn)
    client = app.test_client()
    for path in ["/", "/register", "/login", "/books/1", "/catalog?page=2", "/catalog?keyword=xyz"]:
        assert client.get(path).status_code == 200
    result = client.get("/api/v1/books?page=999").json
    assert result["total"] == 12 and result["pages"] == result["page"] == 2
    assert len(result["items"]) == 4
    assert client.get("/api/v1/books?category=Gothic&keyword=shelley").json["total"] == 1
    assert client.get("/api/v1/books?keyword=pg-35").json["items"][0]["title"] == "The Time Machine"
    assert "username" not in client.get("/api/v1/books").text
    assert client.get("/healthz").json == {"status": "ok"}


def test_real_csrf(app, accounts):
    app.config["WTF_CSRF_ENABLED"] = True
    client = app.test_client()
    data = {"username": "reader", "password": accounts[0]}
    assert client.post("/login", data=data).status_code == 400
    data["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/login").text)[
        1
    ]
    assert client.post("/login", data=data).location == "/catalog"
    assert client.get("/borrow/1").status_code == 405
    assert client.post("/borrow/1").status_code == 400
    assert client.get("/logout").status_code == 405


def test_signup_and_duplicate(app, accounts, conn):
    client = app.test_client()
    form = {
        "username": "new-reader",
        "password": accounts[0],
        "email": "A@example.com",
        "user_type": "Admin",
    }
    assert client.post("/register", data=form).status_code == 400
    form.pop("user_type")
    assert client.post("/register", data=form).location == "/login"
    assert "already registered" in client.post("/register", data=form).text
    assert (
        conn.execute("SELECT user_type FROM users WHERE username='new-reader'").fetchone()[
            "user_type"
        ]
        == "Student"
    )
    form.pop("email")
    assert client.post("/login", data=form).location == "/catalog"
    assert client.get("/admin").status_code == 403


def test_admin_views(login):
    client = login("admin")
    for path in [
        "/admin",
        "/admin/add",
        "/admin/edit/1",
        "/admin/users",
        "/admin/transactions",
        "/account",
    ]:
        assert client.get(path).status_code == 200
    assert client.post("/borrow/1").status_code == 403
    assert "not configured" in client.post("/admin/send_overdue", follow_redirects=True).text


def test_save_renew_return_and_reborrow(login, conn):
    client = login()
    assert client.post("/save/1", follow_redirects=True).status_code == 200
    assert "Pride and Prejudice" in client.get("/saved").text
    client.post("/save/1", data={"remove": "1"})
    assert "Pride and Prejudice" not in client.get("/saved").text
    assert "Borrowed for 14 days" in client.post("/borrow/1", follow_redirects=True).text
    assert client.get("/api/v1/books?only_available=1").json["total"] == 11
    assert "another 7 days" in client.post("/renew/1", follow_redirects=True).text
    assert "once" in client.post("/renew/1", follow_redirects=True).text
    assert (
        conn.execute("SELECT return_date-borrow_date AS days FROM transactions").fetchone()["days"]
        == 21
    )
    other = login("other")
    other.post("/return/1")
    assert "already on loan" in other.post("/borrow/1", follow_redirects=True).text
    assert "Reading history" in client.post("/return/1", follow_redirects=True).text
    client.post("/borrow/1")
    assert (
        conn.execute("SELECT count(*) AS n FROM transactions WHERE book_id=1").fetchone()["n"] == 2
    )


def test_two_readers_one_copy(conn, sandbox):
    gate = Barrier(2)

    def attempt(name):
        with connect(sandbox) as other:
            gate.wait(timeout=10)
            try:
                circulation(other, "borrow", 1, name)
                return True
            except ValueError:
                return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, ["reader", "other"])) == 1
    assert (
        conn.execute("SELECT COUNT(*) AS n FROM transactions WHERE NOT is_returned").fetchone()["n"]
        == 1
    )


def test_edit_files_download_then_return(login, conn):
    admin = login("admin")
    data = {"title": "Example", "author": "Staff", "isbn": "REF-1", "category": "Technology"}
    image = BytesIO()
    Image.new("RGB", (25, 25)).save(image, "PNG")
    image.seek(0)
    stream = BytesIO()
    with pikepdf.Pdf.new() as sample:
        sample.add_blank_page()
        sample.save(stream)
    pdf = stream.getvalue()
    response = admin.post(
        "/admin/add",
        data={**data, "cover_image": (image, "cover.png"), "pdf_file": (BytesIO(pdf), "read.pdf")},
    )
    assert response.location == "/admin"
    assert "already in use" in admin.post("/admin/add", data=data).text
    key = conn.execute("SELECT id FROM books WHERE isbn='REF-1'").fetchone()["id"]
    url = f"/download/pdf/{key}"
    assert admin.get(url).data == pdf
    assert admin.post(f"/admin/edit/{key}", data={**data, "title": "Updated"}).location == "/admin"
    client = login()
    assert client.get(f"/books/{key}/cover").mimetype == "image/jpeg"
    assert client.get(url).status_code == 403
    assert client.get("/static/uploads/pdfs/read.pdf").status_code == 404
    client.post(f"/borrow/{key}")
    assert client.get(url).data == pdf
    assert "Updated" in client.get("/mybooks").text
    client.post(f"/return/{key}")
    assert client.get(url).status_code == 403


def test_invalid_file(login):
    client = login("admin")
    form = {
        "title": "Example",
        "author": "Staff",
        "isbn": "REF-1",
        "pdf_file": (BytesIO(b"bad"), "fake.pdf"),
    }
    assert "Choose a PDF" in client.post("/admin/add", data=form).text


def test_history_preserved_and_sessions_revoked(login, conn):
    staff = login("admin")
    client = login()
    client.post("/borrow/1")
    assert "must be returned" in staff.post("/admin/archive/1", follow_redirects=True).text
    assert "still has books" in staff.post("/admin/users/reader/toggle", follow_redirects=True).text
    client.post("/return/1")
    staff.post("/admin/archive/1")
    assert client.get("/books/1").status_code == 404
    assert "Pride and Prejudice" in client.get("/mybooks").text
    staff.post("/admin/archive/1")
    assert client.get("/books/1").status_code == 200
    staff.post("/admin/users/reader/toggle")
    assert client.get("/mybooks").location == "/login"
    staff.post("/admin/users/reader/toggle")
    assert client.get("/mybooks").location == "/login"
    assert conn.execute("SELECT count(*) AS n FROM transactions").fetchone()["n"] == 1


def test_change_password_and_revoke_sessions(login, accounts, app, conn):
    first, other = login(), login()
    key = pyotp.random_base32()
    with app.app_context():
        conn.execute(
            "UPDATE users SET mfa_key=%s WHERE username='reader'", (vault().encrypt(key.encode()),)
        )
    new = accounts[0] + "X"
    assert (
        first.post(
            "/account",
            data=dict(current=accounts[0], password=new, confirm=new, code=pyotp.TOTP(key).now()),
        ).location
        == "/login"
    )
    assert other.get("/mybooks").location == "/login"
    assert other.post("/login", data={"username": "reader", "password": new}).location == "/mfa"


def test_reset_legacy_password(conn, accounts):
    conn.execute("UPDATE users SET password=%s WHERE username='admin'", ("a" * 64,))
    assert not check_password(accounts[0], "a" * 64)
    bootstrap(conn, "admin", accounts[0])
    bootstrap(conn, "admin", "not-the-same-password")
    assert check_password(
        accounts[0],
        conn.execute("SELECT password FROM users WHERE username='admin'").fetchone()["password"],
    )
    with pytest.raises(ValueError):
        set_password(conn, "reader", accounts[0], admin=True)


def test_overdue_and_export(conn, login):
    reader = login()
    reader.post("/borrow/2")
    conn.execute("UPDATE transactions SET return_date=CURRENT_DATE-1")
    conn.execute("UPDATE books SET title='=Title' WHERE id=2")
    assert "Overdue" in reader.get("/mybooks").text
    assert "once" in reader.post("/renew/2", follow_redirects=True).text
    assert reader.get("/admin/transactions?format=csv").status_code == 403
    response = login("admin").get("/admin/transactions?status=overdue&format=csv")
    assert (
        response.mimetype == "text/csv"
        and "'=Title" in response.text
        and "Overdue" in response.text
    )


def test_database_failure_is_not_bad_password(app):
    app.config["DATABASE_URL"] = "postgresql://localhost:1/unavailable"
    client = app.test_client()
    assert client.get("/livez").status_code == 200
    assert client.get("/healthz").status_code == 503
    response = client.post("/login", data={"username": "reader", "password": "unused"})
    assert response.status_code == 503 and "offline" in response.text


def test_original_schema_upgrade(sandbox):
    with connect(sandbox) as db:
        db.execute("""
          CREATE TABLE users(username varchar(50) PRIMARY KEY,password varchar(255) NOT NULL,
            user_type varchar(20), email varchar(100) UNIQUE);
          CREATE TABLE books(id serial PRIMARY KEY,title varchar(255),author varchar(255),
            isbn varchar(50) UNIQUE,is_available boolean DEFAULT true,created_at timestamp DEFAULT now());
          CREATE TABLE transactions(id serial PRIMARY KEY, book_id integer REFERENCES books(id),
            student_username varchar(50) REFERENCES users(username),borrow_date date,return_date date,
            is_returned boolean DEFAULT false, UNIQUE(book_id,student_username,borrow_date));
          INSERT INTO users(username,password,user_type) VALUES('reader','legacy','Student');
          INSERT INTO books(title,author,isbn) VALUES('Book','Author','One');
          INSERT INTO transactions(book_id,student_username,borrow_date,return_date)
            VALUES(1,'reader',CURRENT_DATE,CURRENT_DATE+14);
        """)
        migrate(db)
        migrate(db)
        assert not db.execute("SELECT is_available FROM books").fetchone()["is_available"]
        circulation(db, "return", 1, "reader")
        circulation(db, "borrow", 1, "reader")
        assert db.execute("SELECT count(*) AS n FROM transactions").fetchone()["n"] == 2


def test_missing_configuration():
    with pytest.raises(RuntimeError):
        create_app({"DATABASE_URL": None, "SECRET_KEY": None})

import os
import secrets
from uuid import uuid4

import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from dao.db import connect
from dao.user_dao import hash_password
from init_db import migrate, seed
from library import create_app


@pytest.fixture(scope="session")
def accounts():
    pw = secrets.token_urlsafe(20)
    return pw, hash_password(pw)


@pytest.fixture
def sandbox():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Provide TEST_DATABASE_URL. Tests only use a fresh isolated schema.")
    schema = "test_library_" + uuid4().hex
    with connect(url) as operator:
        operator.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(url, options=f"-c search_path={schema}")
        finally:
            operator.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def conn(sandbox, accounts):
    with connect(sandbox) as db:
        migrate(db)
        seed(db)
        for name, role in [("admin", "Admin"), ("reader", "Student"), ("other", "Student")]:
            db.execute(
                "INSERT INTO users(username,password,user_type) VALUES(%s,%s,%s)",
                (name, accounts[1], role),
            )
        yield db


@pytest.fixture
def app(conn, sandbox):
    return create_app(
        {
            "DATABASE_URL": sandbox,
            "SECRET_KEY": secrets.token_hex(32),
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SESSION_COOKIE_SECURE": False,
            "SMTP_SERVER": None,
        }
    )


@pytest.fixture
def login(app, accounts):
    def sign_in(name="reader"):
        client = app.test_client()
        response = client.post("/login", data={"username": name, "password": accounts[0]})
        assert response.location == ("/admin" if name == "admin" else "/catalog")
        return client

    return sign_in

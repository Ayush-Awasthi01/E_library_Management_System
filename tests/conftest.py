import os
import secrets
import time
from uuid import uuid4

import pyotp
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from dao.db import connect
from dao.user_dao import hash_password
from init_db import migrate, seed
from library import create_app
from second_factor import vault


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
        if response.location == "/mfa":
            with client.session_transaction() as state:
                setup = state.get("setup")
            if setup:
                with app.app_context():
                    secret = vault().decrypt(setup.encode()).decode()
                app.config.setdefault("TEST_FACTORS", {})[name] = secret
                code = pyotp.TOTP(secret).now()
            else:
                secret = app.config["TEST_FACTORS"][name]
                code = pyotp.TOTP(secret).at(time.time() + 30)
            step = client.post("/mfa", data={"code": code})
            assert b"Save your recovery codes" in step.data or step.location in (
                "/admin",
                "/catalog",
            )
        else:
            assert response.location == "/catalog" and name != "admin"
        return client

    return sign_in

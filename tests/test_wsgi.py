import runpy
import secrets

from config import ROOT
from dao.user_dao import hash_password


def test_existing_render_start_command(sandbox, monkeypatch):
    monkeypatch.setenv("LIBRARY_INIT_ON_START", "1")
    monkeypatch.setenv("DATABASE_URL", sandbox)
    monkeypatch.setenv("SECRET_KEY", secrets.token_urlsafe(48))
    monkeypatch.setenv("SEED_BOOKS", "1")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    password = secrets.token_urlsafe(24)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ADMIN_BCRYPT", hash_password(password))
    for _ in range(2):
        app = runpy.run_path(str(ROOT / "app.py"))["app"]
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        c = app.test_client()
        assert c.get("/healthz").status_code == 200
        assert c.get("/api/v1/books").json["total"] == 12
        login = c.post("/login", data={"username": "admin", "password": password})
        assert login.location == "/admin" and "Secure" in login.headers["Set-Cookie"]
        # Credentials used for the first deploy need not be available on a restart.
        monkeypatch.delenv("ADMIN_BCRYPT", raising=False)
        monkeypatch.delenv("SEED_BOOKS", raising=False)

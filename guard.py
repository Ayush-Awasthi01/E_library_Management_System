"""Request contracts, bounded budgets and allowlisted operational telemetry."""

import json
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from hashlib import sha256
from threading import Lock

from flask import abort, g, jsonify, make_response, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

from dao.db import backend

SEARCH = dict(
    keyword=150,
    category=100,
    page=r"[1-9]\d{0,7}",
    sort={"", "new", "title", "author"},
    only_available={"0", "1", "on", ""},
)
QUERIES = {
    "catalog": SEARCH,
    "saved": SEARCH,
    "api_books": SEARCH,
    "admin_dashboard": {"archive": {"0", "1"}, "keyword": 150},
    "admin_transactions": {"status": {"all", "returned", "overdue", "open"}, "format": {"csv"}},
}
FORMS = {
    "login": dict(username=50, password=72, enroll={"1"}),
    "register": dict(username=50, password=72, email=100),
    "account": dict(current=72, password=72, confirm=72, code=32),
    "mfa": dict(code=32),
    "save": dict(remove={"0", "1"}),
    "edit_book": dict(title=255, author=255, description=5000, isbn=50, category=100),
}
REQUIRED = {
    "login": {"username", "password"},
    "register": {"username", "password"},
    "mfa": {"code"},
    "account": {"current", "password", "confirm", "code"},
    "edit_book": {"title", "author", "isbn"},
}


def valid(value, rule):
    if "\0" in value:
        return False
    if isinstance(rule, set):
        return value in rule
    if isinstance(rule, int):
        return len(value) <= rule
    return bool(re.fullmatch(rule, value, re.ASCII))


def check_fields(fields, schema):
    for name, items in fields.lists():
        if name not in schema or len(items) != 1 or not valid(items[0], schema[name]):
            abort(400)


def contract():
    endpoint = request.endpoint
    args = request.view_args or {}
    if "book_id" in args and not 1 <= args["book_id"] <= 2147483647:
        abort(400)
    if "username" in args and not re.fullmatch(r"[a-zA-Z0-9_.-]{3,50}", args["username"]):
        abort(400)
    if request.method == "OPTIONS":
        return
    check_fields(request.args, QUERIES.get(endpoint, {}))
    if request.method != "POST":
        if request.content_length or request.headers.get("Transfer-Encoding"):
            abort(400)
        return
    if request.headers.get("Origin") and request.headers["Origin"] != request.host_url.rstrip("/"):
        abort(403)
    if request.mimetype not in ("application/x-www-form-urlencoded", "multipart/form-data", ""):
        abort(415)
    if not request.mimetype and request.content_length:
        abort(415)
    check_fields(request.form, dict(FORMS.get(endpoint, {}), csrf_token=512))
    if not REQUIRED.get(endpoint, set()).issubset(request.form):
        abort(400)
    for key, fields in request.files.lists():
        if endpoint != "edit_book" or key not in ("cover_image", "pdf_file") or len(fields) != 1:
            abort(400)


COUNT = """INSERT INTO request_budgets AS b(scope,hits,resets_at)
    VALUES (%s,1,now()+%s*interval '1 second')
    ON CONFLICT(scope) DO UPDATE SET
    hits=CASE WHEN b.resets_at<=now() THEN 1 ELSE b.hits+1 END,
    resets_at=CASE WHEN b.resets_at<=now() THEN excluded.resets_at ELSE b.resets_at END
    RETURNING hits,ceil(extract(epoch FROM resets_at-now()))::integer AS wait"""


def quota(group, identity, n, seconds):
    key = sha256(f"{group}|{identity}".encode()).hexdigest()
    row = backend().execute(COUNT, (key, seconds)).fetchone()
    if row["hits"] > n:
        g.wait = max(row["wait"], 1)
        abort(429)


def shared_limit():
    ip = request.remote_addr or "unknown"
    who = "u:" + g.user["username"] if g.user else "ip:" + ip
    endpoint = request.endpoint
    change = request.method == "POST"
    quota("all", who, 180, 60)
    quota("burst", who, 40, 5)
    if change:
        quota("write", who, 45, 60)
    if change and endpoint == "login":
        quota("login-ip", ip, 45, 600)
        quota("login-user", request.form.get("username", "").strip(), 15, 600)
    if change and endpoint == "register":
        quota("join", ip, 8, 600)
    if change and endpoint in {"mfa", "account"}:
        quota("proof-ip", ip, 25, 600)
        quota("proof-user", session.get("pending", {}).get("name") or who, 8, 300)
    if change and endpoint in {"edit_book", "admin_send_overdue"}:
        quota(endpoint, who, 3 if endpoint == "admin_send_overdue" else 20, 600)
    if endpoint == "admin_transactions" and request.args.get("format") == "csv":
        quota("exports", who, 10, 60)
    if endpoint == "download_pdf":
        quota("document", who, 20, 60)
    if secrets.randbelow(100) == 0:
        for table, column in (("request_budgets", "resets_at"), ("library_sessions", "expires_at")):
            backend().execute(f"DELETE FROM {table} WHERE {column}<now()")


def install(app):
    if app.config["TRUST_RENDER"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    # Liveness and static assets must remain available when PostgreSQL is sleeping.
    windows = {}
    lock = Lock()
    logging.getLogger("flask_wtf.csrf").setLevel(logging.WARNING)
    app.log_exception = lambda exc: None

    @app.before_request
    def guard():
        if g.get("storage_error"):
            abort(503)
        if request.endpoint in {"live", "static", "health", None}:
            now = int(time.monotonic() // 60)
            key = (now, request.remote_addr, request.endpoint)
            with lock:
                if len(windows) > 4096:
                    for old in list(windows):
                        if old[0] != now:
                            windows.pop(old)
                    if key not in windows and len(windows) > 4096:
                        abort(429)
                windows[key] = windows.get(key, 0) + 1
                if windows[key] > (240 if request.endpoint == "static" else 120):
                    g.wait = 60 - int(time.monotonic() % 60)
                    abort(429)
        else:
            shared_limit()
        if request.endpoint:
            contract()

    @app.after_request
    def log_event(response):
        rid = g.request_id
        response.headers["X-Request-ID"] = rid
        if response.status_code == 429:
            response.headers["Retry-After"] = str(g.get("wait", 600))
        if response.status_code >= 400:
            response.headers["Cache-Control"] = "private, no-store"
        print(
            json.dumps(
                dict(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    request_id=rid,
                    method=request.method
                    if request.method in {"GET", "POST", "HEAD", "OPTIONS"}
                    else "OTHER",
                    route=request.url_rule.rule if request.url_rule else "unmatched",
                    status=response.status_code,
                    duration_ms=round((time.monotonic() - g.started) * 1000, 1),
                ),
                separators=(",", ":"),
            ),
            flush=True,
        )
        return response

    def issue(error):
        labels = {
            400: "Check your form fields",
            405: "Method not allowed",
            415: "Unsupported form type",
            429: "Please wait before trying again",
            500: "Something went wrong",
            503: "Library temporarily offline",
        }
        if request.path.startswith("/api/") or request.endpoint in ("health", "live"):
            return jsonify(status="error", request_id=g.request_id), error.code
        return make_response(
            render_template(
                "message.html",
                title=labels[error.code],
                description="Please try again later or contact the library.",
            ),
            error.code,
        )

    for status in (400, 405, 415, 429, 500, 503):
        app.register_error_handler(status, issue)

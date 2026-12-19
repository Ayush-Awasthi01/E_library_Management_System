from functools import wraps
from hashlib import sha256

from flask import abort, flash, g, redirect, render_template, request, session, url_for
from psycopg.errors import UniqueViolation

from dao import user_dao as users
from dao.db import db


def role(required=None):
    def decorate(view):
        @wraps(view)
        def guarded(*args, **kwargs):
            if not g.user:
                return redirect(url_for("login"))
            if required and g.user["user_type"] != required:
                abort(403)
            return view(*args, **kwargs)

        return guarded

    return decorate


def init_app(app):
    @app.before_request
    def load_user():
        g.user = None
        if "username" not in session or request.endpoint in (
            "static",
            "health",
            "api_books",
            "cover",
        ):
            return
        g.user = (
            db()
            .execute(
                """SELECT username,email,user_type,session_version FROM users
                    WHERE username=%s AND active AND session_version=%s""",
                (session["username"], session.get("version")),
            )
            .fetchone()
        )
        if not g.user:
            session.clear()
        else:
            session["user_type"] = g.user["user_type"]

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            try:
                users.register(
                    db(),
                    request.form.get("username", "").strip(),
                    request.form.get("password", ""),
                    request.form.get("email", "").strip().lower(),
                )
            except UniqueViolation:
                flash("That username or email is already registered.", "danger")
            except ValueError as exc:
                flash(str(exc), "danger")
            else:
                flash("Account created. Sign in to borrow a book.", "success")
                return redirect(url_for("login"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip()[:50]
            key = sha256(f"{request.remote_addr}|{username}".encode()).hexdigest()
            try:
                user = users.authenticate(db(), username, request.form.get("password", ""), key)
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("login.html"), 429
            if user:
                session.clear()
                session.permanent = True
                session.update(
                    username=user["username"],
                    user_type=user["user_type"],
                    version=user["session_version"],
                )
                return redirect(
                    url_for("admin_dashboard" if user["user_type"] == "Admin" else "catalog")
                )
            flash(
                "Sign-in failed. Check your details or ask the library administrator for a reset.",
                "danger",
            )
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("catalog"))

    @app.route("/account", methods=["GET", "POST"])
    @role()
    def account():
        if request.method == "POST":
            current = (
                db()
                .execute("SELECT password FROM users WHERE username=%s", (g.user["username"],))
                .fetchone()
            )
            try:
                if not users.check_password(request.form.get("current", ""), current["password"]):
                    raise ValueError("Current password is incorrect.")
                new = request.form.get("password", "")
                if new != request.form.get("confirm") or new == request.form.get("current"):
                    raise ValueError("Choose a different password and enter it twice.")
                users.set_password(db(), g.user["username"], new)
            except ValueError as exc:
                flash(str(exc), "danger")
            else:
                session.clear()
                flash("Password changed. Sign in again.", "success")
                return redirect(url_for("login"))
        return render_template("account.html")

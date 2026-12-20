from functools import wraps
from hashlib import sha256

from flask import abort, flash, g, redirect, render_template, request, session, url_for
from psycopg.errors import UniqueViolation

from dao import user_dao as users
from dao.db import backend, db
from second_factor import begin, challenge, signed_in, step_up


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
    app.add_url_rule("/mfa", "mfa", challenge, methods=["GET", "POST"])

    @app.before_request
    def load_user():
        g.user = None
        if (
            g.get("storage_error")
            or "username" not in session
            or request.endpoint
            in (
                "static",
                "health",
                "live",
                "cover",
            )
        ):
            return
        g.user = (
            backend()
            .execute(
                """SELECT username,email,user_type,session_version,mfa_key IS NOT NULL AS enrolled
                   FROM library_login(%s) WHERE session_version=%s""",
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
                user = users.authenticate(
                    backend(), username, request.form.get("password", ""), key
                )
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("login.html"), 429
            if user:
                if user["user_type"] == "Admin" or user["mfa_key"] or request.form.get("enroll"):
                    return begin(user)
                return signed_in(user)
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
                .execute(
                    "SELECT username,password,mfa_key,mfa_step,session_version FROM users WHERE username=%s FOR UPDATE",
                    (g.user["username"],),
                )
                .fetchone()
            )
            try:
                if not users.check_password(request.form.get("current", ""), current["password"]):
                    raise ValueError("Current password is incorrect.")
                new = request.form.get("password", "")
                if new != request.form.get("confirm") or new == request.form.get("current"):
                    raise ValueError("Choose a different password and enter it twice.")
                if not step_up(db(), current, request.form["code"].strip()):
                    raise ValueError("Enter a new code from your authenticator.")
                users.set_password(db(), g.user["username"], new)
            except ValueError as exc:
                flash(str(exc), "danger")
            else:
                session.clear()
                flash("Password changed. Sign in again.", "success")
                return redirect(url_for("login"))
        return render_template("account.html")

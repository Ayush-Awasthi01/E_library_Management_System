"""Application factory and reader-facing routes."""

from io import BytesIO

import psycopg
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect

import admin
import auth
import guard
from config import settings
from dao import book_dao as books
from dao.db import close_db, db, finish
from dao.transaction_dao import circulation, transactions
from sessions import ServerSessions


def create_app(overrides=None):
    app = Flask(__name__, static_folder="assets", static_url_path="/static")
    app.config.from_mapping(settings())
    app.config.update(overrides or {})
    if not app.config.get("DATABASE_URL") or len(app.config.get("SECRET_KEY") or "") < 32:
        raise RuntimeError(
            "Configure DATABASE_URL and a random SECRET_KEY of at least 32 characters."
        )
    app.teardown_appcontext(close_db)
    app.session_interface = ServerSessions()
    auth.init_app(app)
    admin.init_app(app)
    guard.install(app)
    CSRFProtect(app)
    app.after_request(finish)

    @app.after_request
    def response_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.endpoint not in ("static", "cover"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.errorhandler(psycopg.Error)
    def unavailable(exc):
        g.storage_error = True
        if request.path.startswith("/api/") or request.path == "/healthz":
            return jsonify(status="unavailable", request_id=g.request_id), 503
        return render_template(
            "message.html",
            title="Library temporarily offline",
            description="We couldn’t reach the library database. Please try again later.",
        ), 503

    @app.errorhandler(CSRFError)
    def csrf_failed(_):
        return render_template(
            "message.html",
            title="Refresh this page",
            description="The form expired. Open the page again before submitting.",
        ), 400

    @app.errorhandler(413)
    def too_large(_):
        return render_template(
            "message.html",
            title="Upload too large",
            description="Choose a cover up to 2 MB and a PDF up to 10 MB.",
        ), 413

    @app.errorhandler(403)
    @app.errorhandler(404)
    def missing(exc):
        return render_template(
            "message.html",
            title="Access denied" if exc.code == 403 else "Page not found",
            description="Check your account or return to the catalog.",
        ), exc.code

    @app.get("/livez")
    def live():
        # Keep routine host checks from waking a suspended database.
        return jsonify(status="ok")

    @app.get("/healthz")
    def health():
        db().execute("SELECT id,archived,source_url FROM books LIMIT 0")
        db().execute("SELECT session_version FROM users LIMIT 0")
        db().execute("SELECT renewed FROM transactions LIMIT 0")
        return jsonify(status="ok")

    @app.get("/")
    @app.get("/catalog")
    def catalog():
        result = books.search(db(), request.args, session.get("username"))
        return render_template(
            "view_books.html", **result, categories=books.categories(db()), saved=False
        )

    @app.get("/saved")
    @auth.role("Student")
    def saved():
        result = books.search(db(), request.args, g.user["username"], saved=True)
        return render_template(
            "view_books.html", **result, categories=books.categories(db()), saved=True
        )

    @app.get("/api/v1/books")
    def api_books():
        result = books.search(db(), request.args)
        public = (
            "id",
            "title",
            "author",
            "category",
            "isbn",
            "description",
            "is_available",
            "has_pdf",
            "source_url",
        )
        result["items"] = [{k: row[k] for k in public} for row in result["items"]]
        return jsonify(result)

    @app.get("/books/<int:book_id>")
    def detail(book_id):
        book = books.get_book(db(), book_id, session.get("username"))
        if not book or (book["archived"] and session.get("user_type") != "Admin"):
            abort(404)
        return render_template("detail.html", b=book)

    @app.get("/books/<int:book_id>/cover")
    def cover(book_id):
        row = (
            db()
            .execute("SELECT cover_data FROM books WHERE id=%s AND NOT archived", (book_id,))
            .fetchone()
        )
        if not row or not row["cover_data"]:
            abort(404)
        return send_file(BytesIO(row["cover_data"]), mimetype="image/jpeg", max_age=0)

    @app.get("/download/pdf/<int:book_id>")
    def download_pdf(book_id):
        if not g.user:
            return redirect(url_for("login"))
        row = (
            db()
            .execute(
                """SELECT b.pdf_data FROM books b WHERE b.id=%s AND (%s OR EXISTS
            (SELECT 1 FROM transactions t WHERE t.book_id=b.id AND t.student_username=%s
             AND NOT t.is_returned))""",
                (book_id, g.user["user_type"] == "Admin", g.user["username"]),
            )
            .fetchone()
        )
        if not row:
            abort(403)
        if not row["pdf_data"]:
            abort(404)
        return send_file(
            BytesIO(row["pdf_data"]),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"book-{book_id}.pdf",
        )

    @app.post("/save/<int:book_id>")
    @auth.role("Student")
    def save(book_id):
        remove = request.form.get("remove") == "1"
        flash(books.bookmark(db(), book_id, g.user["username"], remove), "success")
        return redirect(url_for("saved") if remove else url_for("detail", book_id=book_id))

    @app.get("/mybooks")
    @auth.role("Student")
    def mybooks():
        loans = transactions(db(), g.user["username"])
        return render_template("my_books.html", loans=loans)

    @app.post("/borrow/<int:book_id>", defaults={"action": "borrow"})
    @app.post("/return/<int:book_id>", defaults={"action": "return"})
    @app.post("/renew/<int:book_id>", defaults={"action": "renew"})
    @auth.role("Student")
    def loan(book_id, action):
        try:
            flash(circulation(db(), action, book_id, g.user["username"]), "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("mybooks"))

    return app

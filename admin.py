import csv
import io
import smtplib
import ssl
from email.message import EmailMessage

from flask import Response, abort, flash, redirect, render_template, request, url_for
from psycopg.errors import UniqueViolation

from auth import role
from dao import book_dao as books
from dao.db import db
from dao.transaction_dao import toggle_member, transactions


def export_csv(rows):
    columns = (
        "id",
        "title",
        "student_username",
        "borrow_date",
        "return_date",
        "returned_at",
        "status",
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Loan", "Book", "Student", "Borrowed", "Due", "Returned at", "Status"])
    for row in rows:
        values = []
        for key in columns:
            text = str(row[key] if row[key] is not None else "")
            if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(
                ("\t", "\r", "\n")
            ):
                text = "'" + text
            values.append(text)
        writer.writerow(values)
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=library-loans.csv"},
    )


def reminders(config, rows):
    if not all(config.get(k) for k in ("SMTP_SERVER", "EMAIL_ADDRESS", "EMAIL_PASSWORD")):
        return (
            "Email is not configured. No reminders sent. You can export the overdue list.",
            "danger",
        )
    sent = 0
    try:
        with smtplib.SMTP(config["SMTP_SERVER"], int(config["SMTP_PORT"]), timeout=6) as mail:
            mail.starttls(context=ssl.create_default_context())
            mail.login(config["EMAIL_ADDRESS"], config["EMAIL_PASSWORD"])
            for row in rows:
                if not row["email"]:
                    continue
                msg = EmailMessage()
                msg["From"] = config["EMAIL_ADDRESS"]
                msg["To"] = row["email"]
                msg["Subject"] = "Your library loan is overdue"
                msg.set_content(
                    f"Hello {row['student_username']},\n\nPlease return {row['title']}. It was due on {row['return_date']}.\n\nE-Library"
                )
                mail.send_message(msg)
                sent += 1
    except (OSError, smtplib.SMTPException, ValueError):
        return f"Mail delivery stopped. Sent {sent} of {len(rows)} reminders.", "danger"
    return f"Sent {sent} of {len(rows)} reminders. Members without email are skipped.", "success"


def init_app(app):
    @app.get("/admin")
    @role("Admin")
    def admin_dashboard():
        stats = (
            db()
            .execute("""SELECT (SELECT count(*) FROM books WHERE NOT archived) AS titles,
             (SELECT count(*) FROM users WHERE active AND user_type='Student') AS members,
             count(*) FILTER (WHERE NOT is_returned) AS loans,
             count(*) FILTER (WHERE NOT is_returned AND return_date<CURRENT_DATE) AS overdue
             FROM transactions""")
            .fetchone()
        )
        archive = request.args.get("archive") == "1"
        q = request.args.get("keyword", "").strip()[:150]
        items = (
            db()
            .execute(
                """SELECT id,title,author,category,isbn,is_available,archived
                FROM books WHERE archived=%s AND strpos(lower(concat_ws(' ',title,author,isbn)),lower(%s))>0
                ORDER BY id DESC""",
                (archive, q),
            )
            .fetchall()
        )
        return render_template(
            "dashboard_admin.html", stats=stats, items=items, archive=archive, keyword=q
        )

    @app.route("/admin/add", methods=["GET", "POST"])
    @app.route("/admin/edit/<int:book_id>", methods=["GET", "POST"])
    @role("Admin")
    def edit_book(book_id=None):
        book = books.get_book(db(), book_id) if book_id else {}
        if book is None:
            abort(404)
        if request.method == "POST":
            try:
                books.write_book(db(), request.form, request.files, book_id)
            except UniqueViolation:
                flash("That ISBN or catalog code is already in use.", "danger")
            except ValueError as exc:
                flash(str(exc), "danger")
            else:
                flash("Book updated." if book_id else "Book added.", "success")
                return redirect(url_for("admin_dashboard"))
        return render_template("edit_book.html", b=book, categories=books.categories(db()))

    @app.post("/admin/archive/<int:book_id>")
    @role("Admin")
    def archive_book(book_id):
        try:
            flash(books.toggle_archive(db(), book_id), "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("admin_dashboard"))

    @app.get("/admin/users")
    @role("Admin")
    def members():
        rows = (
            db()
            .execute("""SELECT u.username,u.email,u.active,count(t.id) AS loans FROM users u
                LEFT JOIN transactions t ON u.username=t.student_username AND NOT t.is_returned
                WHERE u.user_type='Student' GROUP BY u.username ORDER BY u.username""")
            .fetchall()
        )
        return render_template("manage_users.html", members=rows)

    @app.post("/admin/users/<username>/toggle")
    @role("Admin")
    def change_member(username):
        try:
            flash(toggle_member(db(), username), "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("members"))

    @app.get("/admin/transactions")
    @role("Admin")
    def admin_transactions():
        status = request.args.get("status", "all")
        rows = transactions(db(), status=status)
        if request.args.get("format") == "csv":
            return export_csv(rows)
        return render_template("transactions.html", rows=rows, status=status)

    @app.post("/admin/send_overdue")
    @role("Admin")
    def admin_send_overdue():
        flash(*reminders(app.config, transactions(db(), status="overdue")))
        return redirect(url_for("admin_transactions", status="overdue"))

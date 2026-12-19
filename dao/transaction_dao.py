"""All lending operations lock the book first, then any related user."""

from psycopg.errors import UniqueViolation


def circulation(conn, action, book_id, username):
    with conn.transaction():
        book = conn.execute(
            "SELECT id FROM books WHERE id=%s AND NOT archived FOR UPDATE", (book_id,)
        ).fetchone()
        if not book:
            raise ValueError("This title is no longer in the catalog.")
        user = conn.execute(
            "SELECT active FROM users WHERE username=%s FOR UPDATE", (username,)
        ).fetchone()
        if not user or not user["active"]:
            raise ValueError("This account is inactive.")
        if action == "borrow":
            try:
                conn.execute(
                    """INSERT INTO transactions(book_id,student_username,borrow_date,return_date)
                                VALUES (%s,%s,CURRENT_DATE,CURRENT_DATE+14)""",
                    (book_id, username),
                )
            except UniqueViolation as exc:
                raise ValueError("This book is already on loan.") from exc
            conn.execute("UPDATE books SET is_available=false WHERE id=%s", (book_id,))
            return "Borrowed for 14 days. Find it in My books."
        if action == "renew":
            renewed = conn.execute(
                """UPDATE transactions SET renewed=true,return_date=return_date+7
                         WHERE book_id=%s AND student_username=%s AND NOT is_returned
                         AND NOT renewed AND return_date>=CURRENT_DATE""",
                (book_id, username),
            )
            if not renewed.rowcount:
                raise ValueError("You can renew an active loan once, on or before its due date.")
            return "Renewed for another 7 days."
        if action == "return":
            returned = conn.execute(
                """UPDATE transactions SET is_returned=true,returned_at=now()
                          WHERE book_id=%s AND student_username=%s AND NOT is_returned""",
                (book_id, username),
            )
            if not returned.rowcount:
                raise ValueError("You don’t have this book on loan.")
            conn.execute("UPDATE books SET is_available=true WHERE id=%s", (book_id,))
            return "Book returned."
        raise ValueError("Unknown loan action.")


def transactions(conn, username=None, status="all"):
    query = """SELECT t.*, b.title,b.author,b.pdf_data IS NOT NULL AS has_pdf,b.source_url,u.email,
               CASE WHEN t.is_returned THEN 'Returned' WHEN t.return_date<CURRENT_DATE THEN 'Overdue'
                    WHEN t.return_date<=CURRENT_DATE+2 THEN 'Due soon' ELSE 'On loan' END AS status
               FROM transactions t JOIN books b ON b.id=t.book_id
               JOIN users u ON u.username=t.student_username WHERE true"""
    params = []
    if username:
        query += " AND t.student_username=%s"
        params.append(username)
    query += {
        "overdue": " AND NOT t.is_returned AND t.return_date<CURRENT_DATE",
        "open": " AND NOT t.is_returned",
        "returned": " AND t.is_returned",
    }.get(status, "")
    return conn.execute(
        query
        + " ORDER BY t.is_returned, CASE WHEN NOT t.is_returned THEN t.return_date END, t.id DESC",
        params,
    ).fetchall()


def toggle_member(conn, username):
    with conn.transaction():
        row = conn.execute(
            """SELECT active FROM users WHERE username=%s AND user_type='Student' FOR UPDATE""",
            (username,),
        ).fetchone()
        if not row:
            raise ValueError("Student not found.")
        if (
            row["active"]
            and conn.execute(
                "SELECT 1 FROM transactions WHERE student_username=%s AND NOT is_returned",
                (username,),
            ).fetchone()
        ):
            raise ValueError("This member still has books on loan.")
        conn.execute(
            "UPDATE users SET active=NOT active,session_version=session_version+1 WHERE username=%s",
            (username,),
        )
        return "Membership paused." if row["active"] else "Membership restored."

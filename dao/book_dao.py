from io import BytesIO
from pathlib import Path

import pikepdf
from PIL import Image, UnidentifiedImageError

BOOK_FIELDS = """b.id,b.title,b.author,b.isbn,b.category,b.description,b.source_url,b.archived,
                 b.is_available,b.pdf_data IS NOT NULL AS has_pdf,b.cover_data IS NOT NULL AS has_cover"""


def categories(conn):
    return [
        row["category"]
        for row in conn.execute("""SELECT DISTINCT category FROM books
                  WHERE NOT archived AND category IS NOT NULL AND category<>'' ORDER BY category""")
    ]


def search(conn, args, username=None, saved=False, size=8):
    keyword = args.get("keyword", "").strip()[:150]
    category = args.get("category", "")[:100]
    order = {
        "title": "b.title,b.id",
        "author": "b.author,b.title,b.id",
        "new": "b.created_at DESC,b.id DESC",
    }.get(args.get("sort"), "b.id")
    params = [username, username]
    query = """ FROM books b
        LEFT JOIN saved_books s ON s.book_id=b.id AND s.username=%s
        LEFT JOIN transactions t ON t.book_id=b.id AND t.student_username=%s AND NOT t.is_returned
        WHERE NOT b.archived"""
    if saved:
        query += " AND s.username IS NOT NULL"
    if keyword:
        query += " AND strpos(lower(concat_ws(' ',b.title,b.author,b.isbn)),lower(%s))>0"
        params.append(keyword)
    if category:
        query += " AND b.category=%s"
        params.append(category)
    if args.get("only_available") in ("1", "on"):
        query += " AND b.is_available"
    total = conn.execute("SELECT count(*) AS total" + query, params).fetchone()["total"]
    pages = max(1, (total + size - 1) // size)
    try:
        page = min(pages, max(1, int(args.get("page", "1"))))
    except ValueError:
        page = 1
    fields = BOOK_FIELDS + ",s.username IS NOT NULL AS saved,t.id IS NOT NULL AS mine"
    items = conn.execute(
        f"SELECT {fields} {query} ORDER BY {order} LIMIT %s OFFSET %s",
        [*params, size, (page - 1) * size],
    ).fetchall()
    return {"items": items, "page": page, "pages": pages, "total": total}


def get_book(conn, book_id, username=None):
    return conn.execute(
        f"""SELECT {BOOK_FIELDS},s.username IS NOT NULL AS saved,t.id IS NOT NULL AS mine
                FROM books b LEFT JOIN saved_books s ON s.book_id=b.id AND s.username=%s
                LEFT JOIN transactions t ON t.book_id=b.id AND NOT t.is_returned AND t.student_username=%s
                WHERE b.id=%s""",
        (username, username, book_id),
    ).fetchone()


def bookmark(conn, book_id, username, remove):
    if remove:
        conn.execute(
            "DELETE FROM saved_books WHERE username=%s AND book_id=%s", (username, book_id)
        )
        return "Removed from your reading list."
    conn.execute(
        """INSERT INTO saved_books(username,book_id)
                    SELECT %s,id FROM books WHERE id=%s AND NOT archived ON CONFLICT DO NOTHING""",
        (username, book_id),
    )
    return "Saved to your reading list."


def toggle_archive(conn, book_id):
    with conn.transaction():
        book = conn.execute(
            "SELECT archived FROM books WHERE id=%s FOR UPDATE", (book_id,)
        ).fetchone()
        if not book:
            raise ValueError("Book not found.")
        if conn.execute(
            "SELECT 1 FROM transactions WHERE book_id=%s AND NOT is_returned", (book_id,)
        ).fetchone():
            raise ValueError("This book must be returned before you can archive it.")
        conn.execute("UPDATE books SET archived=NOT archived WHERE id=%s", (book_id,))
        return "Book restored." if book["archived"] else "Book archived. Loan history is preserved."


def load_cover(upload):
    if not upload or not upload.filename:
        return None
    data = upload.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise ValueError("Cover must be 2 MB or smaller.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF"]) as img:
            expected = {
                "PNG": (".png",),
                "JPEG": (".jpg", ".jpeg"),
                "GIF": (".gif",),
                "WEBP": (".webp",),
            }
            if Path(upload.filename).suffix.lower() not in expected[
                img.format
            ] or upload.mimetype != Image.MIME.get(img.format):
                raise ValueError("The cover name and image type must match.")
            if img.width * img.height > 12_000_000:
                raise ValueError("Cover resolution is too high.")
            img.thumbnail((900, 1350))
            result = BytesIO()
            img.convert("RGB").save(result, "JPEG", quality=88)
            return result.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Choose a readable JPG, PNG, GIF or WebP cover.") from exc


def load_pdf(upload):
    if not upload or not upload.filename:
        return None
    data = upload.read(10 * 1024 * 1024 + 1)
    if (
        len(data) > 10 * 1024 * 1024
        or not upload.filename.lower().endswith(".pdf")
        or upload.mimetype != "application/pdf"
        or not data.startswith(b"%PDF-")
        or b"%%EOF" not in data[-1024:]
    ):
        raise ValueError("Choose a PDF up to 10 MB with a valid header and end marker.")
    try:
        with pikepdf.open(
            BytesIO(data), attempt_recovery=False, suppress_warnings=True
        ) as document:
            if (
                document.is_encrypted
                or not 1 <= len(document.pages) <= 2000
                or len(document.objects) > 60000
            ):
                raise ValueError
            forbidden = {
                "/AA",
                "/OpenAction",
                "/JS",
                "/JavaScript",
                "/EmbeddedFiles",
                "/EF",
                "/XFA",
                "/RichMediaContent",
                "/AcroForm",
            }
            for obj in document.objects:
                if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
                    if forbidden.intersection(obj.keys()) or str(obj.get("/S", "")) in {
                        "/Launch",
                        "/JavaScript",
                        "/SubmitForm",
                        "/ImportData",
                        "/GoToR",
                        "/Rendition",
                    }:
                        raise ValueError
            if document.get_warnings():
                raise ValueError
    except (
        pikepdf.PdfError,
        pikepdf.PasswordError,
        ValueError,
        RuntimeError,
        TypeError,
        OverflowError,
    ) as exc:
        raise ValueError(
            "Choose a valid, unencrypted reading PDF without active content or attachments."
        ) from exc
    return data


def write_book(conn, form, files, book_id=None):
    fields = ["title", "author", "category", "isbn", "description"]
    values = [form.get(key, "").strip() for key in fields]
    if not all((values[0], values[1], values[3])):
        raise ValueError("Title, author and a unique ISBN or catalog code are required.")
    if any(len(v) > limit for v, limit in zip(values, (255, 255, 100, 50, 5000))):
        raise ValueError("One of the fields is too long. Check the length limits.")
    cover = load_cover(files.get("cover_image"))
    pdf = load_pdf(files.get("pdf_file"))
    if book_id:
        result = conn.execute(
            """UPDATE books SET title=%s,author=%s,category=%s,isbn=%s,description=%s,
          cover_data=COALESCE(%s,cover_data), pdf_data=COALESCE(%s,pdf_data),
          source_url=CASE WHEN isbn<>%s OR title<>%s OR author<>%s THEN NULL ELSE source_url END
          WHERE id=%s RETURNING id""",
            (*values, cover, pdf, values[3], values[0], values[1], book_id),
        ).fetchone()
    else:
        result = conn.execute(
            """INSERT INTO books(title,author,category,isbn,description,cover_data,pdf_data)
                          VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (*values, cover, pdf),
        ).fetchone()
    if not result:
        raise ValueError("Book not found.")
    return result["id"]

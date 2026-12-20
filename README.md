# E-Library

Administrators sign in with their existing password, then scan the setup QR in an authenticator app and save eight recovery codes. Each code is shown once. Enter a recovery code at the sign-in challenge to enroll a replacement device. Students select authenticator setup at sign-in before changing passwords. [Deployment and recovery notes](OPERATIONS.md) describe the required environment and release checks.

A Flask and PostgreSQL library for discovering books, managing loans and controlling access to digital copies.

[Hosting and recovery guide](DEPLOY.md) · [PostgreSQL integration tests](tests/test_library.py) · [CI workflow](.github/workflows/ci.yml)

## Try the library

1. Browse the public catalog and search by author, title or accession code. The optional starter collection includes 12 links to [Project Gutenberg](https://www.gutenberg.org/). No third-party books are bundled in this version.
2. Join as a student. Save a title, borrow it for 14 days, renew once for seven days, then return it. My books shows due dates, overdue loans and reading history.
3. Sign in as an administrator. Add a book, attach a cover and a PDF you have permission to distribute, view active loans, export overdue records or pause a membership.

The app keeps public reading links separate from private PDFs. A student can download an attached PDF during an active loan. Returning it ends server access. Previously downloaded copies remain on the reader's device.

## Run on Windows

Use Python 3.13 and a running PostgreSQL service. The project was tested with PostgreSQL 18.

**First setup on a new machine.** Open `Start Library.cmd`. It creates a Python environment, installs dependencies and uses the local PostgreSQL operator account to create a dedicated database and login called `elibrary_app` on `localhost:5432`. If libpq has no saved access, the script asks for the **PostgreSQL** password in the terminal. It refuses to replace an existing role or database.

**Already configured.** Open `Start Library.cmd` and visit [the local library](http://127.0.0.1:5055/). If the site is running, open the link directly. The launcher binds only to this computer.

- The initial library administrator is `admin`. The locally generated password is in `instance/first-login.txt`. Change it under Account, save it in your password manager and discard the temporary file. It does not update after a password change.
- `Reset Admin.cmd` sets a new password for the local library admin. Type it twice in the terminal. Input stays hidden.
- `Back Up Library.cmd` creates an archive under `instance/backups/`. Keep a separate private copy off the computer.
- `.env` holds the private database connection and session key. Keep the working directory private. Never upload the whole folder as a ZIP, email it, or commit these files.

The first-run script creates a fresh library. It cannot recover a deleted cloud database.

## Existing database or another operating system

Create a virtual environment with `python -m venv .venv` and activate it. On Windows PowerShell use `.\.venv\Scripts\Activate.ps1`. On macOS or Linux use `source .venv/bin/activate`.

Copy `.env.example` to `.env`. Set `DATABASE_URL` for a database you own and generate a private `SECRET_KEY` using `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Back up existing data before migration.

```sh
python -m pip install -r requirements.txt
python init_db.py
python init_db.py --admin admin
python app.py
```

Use `python init_db.py --seed` only if you want starter titles. Use `python init_db.py --reset USERNAME` after verifying the account owner. Existing bcrypt accounts keep their passwords. Old SHA-256 seed accounts require a reset because the original example passwords were public.

## How lending works

```mermaid
flowchart LR
  Reader[Browser] --> Routes[Flask routes]
  Reports[Catalog API clients] --> Routes
  Routes --> Auth[Session and role checks]
  Auth --> DAO[Book and loan queries]
  DAO --> PG[(PostgreSQL)]
  Admin[Migration and backup tools] --> PG
```

- A unique partial index allows one open loan per book. Each checkout, return or renewal uses a PostgreSQL transaction and locks the book row. A second request for the same copy receives a clear message.
- Archived books and paused student accounts retain their history. Outstanding loans block these actions. Password changes and membership pauses invalidate existing sessions.
- The original `transactions.return_date` stores the due date. `returned_at` records when the return actually happened. Old returns without a timestamp show as unknown.
- Versioned SQL migrations run once under an advisory lock. Conflicting historical loans stop the migration for manual review.
- Covers are re-encoded to JPEG. File size limits are 2 MB for covers and 10 MB for PDFs. Uploads live in PostgreSQL so an app restart does not erase them. The PDF check verifies header and end markers only. For a larger collection use private object storage and file scanning.
- Sign-in uses bcrypt. State changes use POST with CSRF tokens. The sign-in throttle counts attempts per username and client address over ten minutes. Review proxy configuration and add edge limits for higher traffic.

## Public endpoints

| Request | Result |
| --- | --- |
| `GET /api/v1/books?keyword=Wells&sort=title` | Eight records per page with `items`, `page`, `pages` and `total` |
| `GET /livez` | Process liveness without a database query |
| `GET /healthz` | Database and schema readiness, HTTP 503 if unavailable |

The catalog also accepts `category`, `only_available=1`, `page` and `sort=author` or `sort=new`. Example response fields include title, author, availability and whether a digital file exists. Member data and file contents stay private.

## Run the checks

Install `requirements-dev.txt`. Set `TEST_DATABASE_URL` to a dedicated PostgreSQL test database whose user can create schemas. Each test creates and removes its own randomly named schema. GitHub Actions uses a temporary PostgreSQL 18 service.

```sh
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

Tests exercise migration from the original schema, concurrent borrowing, duplicate registration, file access, session invalidation, offline behavior and CSV reports.

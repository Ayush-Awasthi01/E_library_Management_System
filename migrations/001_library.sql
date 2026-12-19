-- Upgrade the original schema in place. Preserve usernames, IDs and loan history.
CREATE TABLE IF NOT EXISTS users (
    username varchar(50) PRIMARY KEY,
    password varchar(255) NOT NULL,
    user_type varchar(20) NOT NULL CHECK (user_type IN ('Admin','Student')),
    email varchar(100) UNIQUE
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true;
ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS books (
    id serial PRIMARY KEY,
    title varchar(255) NOT NULL,
    author varchar(255) NOT NULL,
    isbn varchar(50) UNIQUE NOT NULL,
    is_available boolean DEFAULT true,
    created_at timestamp DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE books ADD COLUMN IF NOT EXISTS category varchar(100);
ALTER TABLE books ADD COLUMN IF NOT EXISTS description text;
ALTER TABLE books ADD COLUMN IF NOT EXISTS cover_image varchar(255);
ALTER TABLE books ADD COLUMN IF NOT EXISTS pdf_file varchar(255);
ALTER TABLE books ADD COLUMN IF NOT EXISTS archived boolean NOT NULL DEFAULT false;
ALTER TABLE books ADD COLUMN IF NOT EXISTS cover_type text;
ALTER TABLE books ADD COLUMN IF NOT EXISTS cover_data bytea;
ALTER TABLE books ADD COLUMN IF NOT EXISTS pdf_data bytea;

CREATE TABLE IF NOT EXISTS transactions (
    id serial PRIMARY KEY,
    book_id integer NOT NULL REFERENCES books(id),
    student_username varchar(50) NOT NULL REFERENCES users(username),
    borrow_date date NOT NULL,
    return_date date NOT NULL,
    is_returned boolean NOT NULL DEFAULT false
);
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS returned_at timestamptz;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS renewed boolean NOT NULL DEFAULT false;
-- return_date is the scheduled due date. A new loan the same day is valid.
ALTER TABLE transactions DROP CONSTRAINT IF EXISTS transactions_book_id_student_username_borrow_date_key;
UPDATE transactions SET is_returned=false WHERE is_returned IS NULL;
ALTER TABLE transactions ALTER COLUMN is_returned SET NOT NULL;
-- Fail and roll back on conflicting old loans. Never guess which borrower to discard.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_loan ON transactions(book_id) WHERE NOT is_returned;
CREATE INDEX IF NOT EXISTS reader_history ON transactions(student_username,id DESC);
CREATE INDEX IF NOT EXISTS due_loans ON transactions(return_date) WHERE NOT is_returned;
UPDATE books b SET is_available = NOT EXISTS (
    SELECT 1 FROM transactions t WHERE t.book_id=b.id AND NOT t.is_returned
);

CREATE TABLE IF NOT EXISTS saved_books (
    username varchar(50) REFERENCES users(username),
    book_id integer REFERENCES books(id),
    saved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(username,book_id)
);

CREATE TABLE IF NOT EXISTS login_attempts (
    client_key text PRIMARY KEY,
    attempts integer NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now()
);

-- All changes run under the migration lock, in one transaction.
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_key bytea;
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_step bigint;
ALTER TABLE users ADD COLUMN IF NOT EXISTS recovery text[] NOT NULL DEFAULT '{}';

CREATE TABLE library_sessions (
 digest text PRIMARY KEY,
 payload jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL
);
CREATE INDEX session_expiry ON library_sessions(expires_at);
CREATE TABLE request_budgets (
 scope text PRIMARY KEY,
 hits integer NOT NULL,
 resets_at timestamptz NOT NULL
);
CREATE INDEX request_expiry ON request_budgets(resets_at);

-- Only the login and identity checks need to read an account before its identity is set.
CREATE FUNCTION library_login(account_name text) RETURNS SETOF users
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path FROM CURRENT
 AS $$ SELECT * FROM users WHERE username=account_name AND active $$;
REVOKE ALL ON FUNCTION library_login(text) FROM PUBLIC;

-- A fresh backend or a transaction with no verified identity sees no private rows.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE saved_books ENABLE ROW LEVEL SECURITY;
ALTER TABLE transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
ALTER TABLE saved_books FORCE ROW LEVEL SECURITY;
ALTER TABLE transactions FORCE ROW LEVEL SECURITY;
CREATE POLICY maintain_accounts ON users TO CURRENT_USER USING (true) WITH CHECK (true);
CREATE POLICY maintain_reading ON saved_books TO CURRENT_USER USING (true) WITH CHECK (true);
CREATE POLICY maintain_loans ON transactions TO CURRENT_USER USING (true) WITH CHECK (true);
CREATE POLICY read_profile ON users FOR SELECT USING
 (username=nullif(current_setting('library.reader',true),'') OR current_setting('library.staff',true)='yes');
CREATE POLICY register_reader ON users FOR INSERT WITH CHECK (user_type='Student');
CREATE POLICY edit_profile ON users FOR UPDATE USING
 (username=nullif(current_setting('library.reader',true),'') OR current_setting('library.staff',true)='yes')
 WITH CHECK (username=nullif(current_setting('library.reader',true),'') OR current_setting('library.staff',true)='yes');
CREATE POLICY saved_owner ON saved_books USING
 (username=nullif(current_setting('library.reader',true),''))
 WITH CHECK (username=nullif(current_setting('library.reader',true),''));
CREATE POLICY loan_owner ON transactions USING
 (student_username=nullif(current_setting('library.reader',true),'') OR current_setting('library.staff',true)='yes')
 WITH CHECK (student_username=nullif(current_setting('library.reader',true),'') OR current_setting('library.staff',true)='yes');

DO $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='elibrary_web_v3') AND
    EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user AND (rolsuper OR rolcreaterole)) THEN
    CREATE ROLE elibrary_web_v3 NOLOGIN;
    GRANT elibrary_web_v3 TO CURRENT_USER;
 END IF;
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='elibrary_web_v3') THEN
    IF NOT pg_has_role(current_user,'elibrary_web_v3','SET') OR
        EXISTS (SELECT 1 FROM pg_roles WHERE rolname='elibrary_web_v3' AND
        (rolbypassrls OR rolsuper OR rolcanlogin OR rolcreaterole)) THEN
        RAISE EXCEPTION 'Unexpected runtime role permissions';
    END IF;
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO elibrary_web_v3',current_schema());
    GRANT EXECUTE ON FUNCTION library_login(text) TO elibrary_web_v3;
    GRANT SELECT, INSERT, UPDATE ON books,transactions TO elibrary_web_v3;
    GRANT SELECT, INSERT, UPDATE, DELETE ON saved_books,login_attempts,library_sessions,request_budgets TO elibrary_web_v3;
    GRANT SELECT, INSERT (username,password,user_type,email),
        UPDATE (password,active,session_version,mfa_key,mfa_step,recovery) ON users TO elibrary_web_v3;
    GRANT USAGE ON SEQUENCE books_id_seq,transactions_id_seq TO elibrary_web_v3;
 END IF;
END $$;

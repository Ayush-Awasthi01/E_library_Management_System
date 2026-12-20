import re

import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)

USERNAME = re.compile(r"[a-zA-Z0-9_.-]{3,50}")


def hash_password(password):
    if len(password) < 10 or len(password.encode()) > 72 or not password.strip():
        raise ValueError("Use at least 10 characters and no more than 72 bytes for your password.")
    return hasher.hash(password)


def check_password(password, hashed):
    # Original SHA-256 seeds included published passwords. Require an owner reset.
    if not password or len(password.encode()) > 72 or not hashed:
        return False
    try:
        if hashed.startswith("$argon2id$"):
            return hasher.verify(hashed, password)
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except (ValueError, InvalidHashError, VerificationError):
        return False


def register(conn, username, password, email):
    if not USERNAME.fullmatch(username):
        raise ValueError(
            "Use 3–50 letters, digits, dots, hyphens or underscores for your username."
        )
    if username.casefold() == "admin":
        raise ValueError("Choose another username.")
    if email and (len(email) > 100 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        raise ValueError("Enter a valid email address.")
    conn.execute(
        """INSERT INTO users (username,password,user_type,email)
                    VALUES (%s,%s,'Student',%s)""",
        (username, hash_password(password), email or None),
    )


def set_password(conn, username, password, *, admin=False):
    set_password_hash(conn, username, hash_password(password), admin=admin)


def set_password_hash(conn, username, hashed, *, admin=False):
    """Install a bcrypt verifier created locally by the library owner."""
    if not (
        re.fullmatch(r"\$2b\$12\$[./A-Za-z0-9]{53}", hashed)
        or re.fullmatch(
            r"\$argon2id\$v=19\$m=32768,t=3,p=1\$[a-zA-Z0-9+/]{22}\$[a-zA-Z0-9+/]{43}", hashed
        )
    ):
        raise ValueError("Expected a supported password verifier.")
    with conn.transaction():
        row = conn.execute(
            "SELECT user_type FROM users WHERE username=%s FOR UPDATE", (username,)
        ).fetchone()
        if row:
            if admin and row["user_type"] != "Admin":
                raise ValueError(
                    "That username belongs to a student. Choose a different admin username."
                )
            conn.execute(
                """UPDATE users SET password=%s,session_version=session_version+1
                            WHERE username=%s""",
                (hashed, username),
            )
        elif admin and USERNAME.fullmatch(username):
            conn.execute(
                "INSERT INTO users(username,password,user_type) VALUES (%s,%s,'Admin')",
                (username, hashed),
            )
        else:
            raise ValueError("Account not found or invalid username.")


def authenticate(conn, username, password, key):
    counter = conn.execute(
        """
        INSERT INTO login_attempts AS a(client_key,attempts) VALUES (%s,1)
        ON CONFLICT (client_key) DO UPDATE SET
            attempts=CASE WHEN a.started_at < now()-interval '10 minutes' THEN 1 ELSE a.attempts+1 END,
            started_at=CASE WHEN a.started_at < now()-interval '10 minutes' THEN now() ELSE a.started_at END
        RETURNING attempts""",
        (key,),
    ).fetchone()
    if counter["attempts"] > 10:
        raise ValueError("Too many attempts. Try again in 10 minutes.")
    user = conn.execute("SELECT * FROM library_login(%s)", (username,)).fetchone()
    if user and check_password(password, user.pop("password")):
        conn.execute(
            "DELETE FROM login_attempts WHERE client_key=%s OR started_at < now()-interval '1 day'",
            (key,),
        )
        return user
    return None

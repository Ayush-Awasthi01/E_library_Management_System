"""Authenticator enrollment after password proof, with one-use recovery codes."""

import base64
import hmac
import secrets
import time
from hashlib import sha256
from io import BytesIO

import pyotp
import qrcode
from cryptography.fernet import Fernet
from flask import current_app, flash, redirect, render_template, request, session, url_for

from dao.db import db, set_identity


def vault():
    key = current_app.config.get("MFA_KEY")
    if not key:
        key = base64.urlsafe_b64encode(
            hmac.digest(current_app.secret_key.encode(), b"library-mfa-v1", "sha256")
        )
    return Fernet(key)


def signed_in(user):
    session.clear()
    session.permanent = True
    session.update(
        username=user["username"], user_type=user["user_type"], version=user["session_version"]
    )
    return redirect(url_for("admin_dashboard" if user["user_type"] == "Admin" else "catalog"))


def begin(user):
    session.clear()
    session["pending"] = {
        "name": user["username"],
        "version": user["session_version"],
        "until": time.time() + 600,
    }
    if not user["mfa_key"]:
        session["setup"] = vault().encrypt(pyotp.random_base32().encode()).decode()
    return redirect(url_for("mfa"))


def matched_step(key, code, previous):
    if not (code.isascii() and code.isdigit() and len(code) == 6):
        return None
    otp = pyotp.TOTP(vault().decrypt(bytes(key)).decode())
    counter = int(time.time() // 30)
    for step in (counter, counter - 1, counter + 1):
        if (previous is None or step > previous) and hmac.compare_digest(otp.at(step * 30), code):
            return step
    return None


def step_up(conn, user, code):
    if not user["mfa_key"]:
        return False
    step = matched_step(user["mfa_key"], code, user["mfa_step"])
    if step is None:
        return False
    return bool(
        conn.execute(
            """UPDATE users SET mfa_step=%s WHERE username=%s AND
          session_version=%s AND (mfa_step IS NULL OR mfa_step<%s)""",
            (step, user["username"], user["session_version"], step),
        ).rowcount
    )


def recovery_hash(code):
    return sha256(code.strip().upper().replace("-", "").encode()).hexdigest()


def challenge():
    pending = session.get("pending", {})
    if pending.get("until", 0) < time.time():
        session.clear()
        flash("Sign in again to verify your account.", "danger")
        return redirect(url_for("login"))
    conn = db()
    name = pending["name"]
    set_identity(conn, name)
    user = conn.execute(
        """SELECT username,user_type,session_version,mfa_key,mfa_step,recovery FROM users
        WHERE username=%s AND active AND session_version=%s FOR UPDATE""",
        (name, pending["version"]),
    ).fetchone()
    if not user:
        session.clear()
        return redirect(url_for("login"))
    setup = session.get("setup")
    if request.method == "POST":
        code = request.form["code"].strip()
        if setup:
            key = setup.encode()
            step = matched_step(key, code, None)
            if step is not None:
                codes = [secrets.token_hex(10).upper() for _ in range(8)]
                user["session_version"] = conn.execute(
                    """UPDATE users SET mfa_key=%s,mfa_step=%s,
                     recovery=%s,session_version=session_version+1 WHERE username=%s RETURNING session_version""",
                    (key, step, [recovery_hash(c) for c in codes], name),
                ).fetchone()["session_version"]
                signed_in(user)
                return render_template("recovery.html", codes=codes)
        elif step_up(conn, user, code):
            return signed_in(user)
        elif any(hmac.compare_digest(recovery_hash(code), h) for h in user["recovery"]):
            conn.execute(
                "UPDATE users SET recovery=array_remove(recovery,%s) WHERE username=%s",
                (recovery_hash(code), name),
            )
            session["setup"] = vault().encrypt(pyotp.random_base32().encode()).decode()
            return redirect(url_for("mfa"))
        flash("Check your code or wait for a new code in your authenticator.", "danger")
    if not setup:
        return render_template("mfa.html")
    key = vault().decrypt(setup.encode()).decode()
    uri = pyotp.TOTP(key).provisioning_uri(name=name, issuer_name="E-Library")
    buf = BytesIO()
    qrcode.make(uri, box_size=5, border=4).save(buf, format="PNG")
    return render_template("mfa.html", manual=key, qr=base64.b64encode(buf.getvalue()).decode())

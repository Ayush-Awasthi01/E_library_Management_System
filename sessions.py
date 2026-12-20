"""Opaque, rotating session identifiers. Only digests and server state are stored."""

import hashlib
import re
import secrets
import time

import psycopg
from flask import g
from flask.sessions import SecureCookieSession, SessionInterface
from psycopg.types.json import Jsonb

from dao.db import backend


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class State(SecureCookieSession):
    sid = None
    renew = False

    def clear(self):
        super().clear()
        self.renew = True


class ServerSessions(SessionInterface):
    def open_session(self, app, request):
        g.started = time.monotonic()
        g.request_id = secrets.token_hex(16)
        raw = request.cookies.get(self.get_cookie_name(app), "")
        if (
            not re.fullmatch(r"[a-zA-Z0-9_-]{43}", raw)
            or request.path in ("/livez", "/healthz")
            or request.path.startswith("/static/")
        ):
            return State()
        try:
            row = (
                backend()
                .execute(
                    """SELECT payload FROM library_sessions WHERE digest=%s AND expires_at>now()
                AND created_at>now()-interval '8 hours'""",
                    (digest(raw),),
                )
                .fetchone()
            )
        except (psycopg.Error, RuntimeError):
            g.storage_error = True
            return State()
        state = State(row["payload"] if row else {})
        if row:
            state.sid = raw
        else:
            state.renew = True
        return state

    def save_session(self, app, state, response):
        name = self.get_cookie_name(app)
        options = dict(path="/", secure=self.get_cookie_secure(app), httponly=True, samesite="Lax")
        if request_cookie_legacy():
            response.delete_cookie("session", **options)
        if g.get("storage_error") or response.status_code >= 500:
            return
        if state.sid and (state.renew or not state):
            backend().execute("DELETE FROM library_sessions WHERE digest=%s", (digest(state.sid),))
            state.sid = None
        if not state:
            if state.modified or state.renew:
                response.delete_cookie(name, **options)
            return
        if not state.modified and not state.permanent:
            return
        raw = state.sid or secrets.token_urlsafe(32)
        if state.sid:
            result = backend().execute(
                """UPDATE library_sessions SET payload=%s,
               expires_at=LEAST(created_at+interval '8 hours',now()+interval '30 minutes')
               WHERE digest=%s AND expires_at>now()""",
                (Jsonb(dict(state)), digest(raw)),
            )
            if not result.rowcount:
                return
        else:
            backend().execute(
                """INSERT INTO library_sessions (digest,payload,expires_at)
                    VALUES(%s,%s,now()+interval '30 minutes')""",
                (digest(raw), Jsonb(dict(state))),
            )
        response.set_cookie(name, raw, max_age=1800, **options)
        response.vary.add("Cookie")


def request_cookie_legacy():
    from flask import request

    return "session" in request.cookies

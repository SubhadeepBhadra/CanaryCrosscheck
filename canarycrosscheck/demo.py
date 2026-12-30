"""Bounded, temporary browser sessions for the single-worker public demo."""

import secrets
from collections import OrderedDict
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from time import monotonic

from fastapi import HTTPException, Request, Response

from .service import Service

COOKIE = "__Host-canarycrosscheck"
LIFETIME = 60 * 60
MAX_SESSIONS = 48
MAX_RUNS = 30


class Session:
    def __init__(self, now):
        self.storage = TemporaryDirectory(prefix="canary-")
        self.service = Service(self.storage.name)
        self.last_seen = now
        self.runs = 0


class DemoPool:
    """Tokens index server-created sessions. Client values never become paths."""

    def __init__(self):
        self.sessions = OrderedDict()
        self.lock = Lock()
        self.workers = BoundedSemaphore(2)

    def resolve(self, request: Request, response: Response):
        with self.lock:
            now = monotonic()
            while self.sessions:
                oldest = next(iter(self.sessions.values()))
                if now - oldest.last_seen < LIFETIME:
                    break
                self.sessions.popitem(last=False)

            token = request.cookies.get(COOKIE)
            session = self.sessions.get(token)
            if session is None:
                if request.method != "GET" or request.url.path != "/api/runs":
                    raise HTTPException(401, "Session expired. Reload the page to start again.")
                token = secrets.token_urlsafe(32)
                session = Session(now)
                self.sessions[token] = session
                if len(self.sessions) > MAX_SESSIONS:
                    self.sessions.popitem(last=False)
                response.set_cookie(
                    COOKIE, token, secure=True, httponly=True, samesite="lax", path="/"
                )
            self.sessions.move_to_end(token)
            session.last_seen = now
            return session

    def request_service(self, request: Request, response: Response):
        # Keep a strong reference during the request, even if the LRU evicts this session.
        session = self.resolve(request, response)
        heavy = request.method == "POST" or request.url.path.endswith("/events")
        if heavy and not self.workers.acquire(blocking=False):
            raise HTTPException(429, "Two investigations are busy. Try again in a few seconds.")
        try:
            if request.method == "POST" and request.url.path == "/api/runs":
                with self.lock:
                    if session.runs >= MAX_RUNS:
                        raise HTTPException(429, "Run limit reached. Start a new browser session.")
                    session.runs += 1
            yield session.service
        finally:
            if heavy:
                self.workers.release()

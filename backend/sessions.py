from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Literal

from cryptography.fernet import Fernet


LOGIN_TTL = 300
SESSION_TTL = 900


@dataclass(frozen=True)
class Login:
    state: str
    nonce: str
    verifier: str
    expires_at: float


ProfileConsent = Literal["pending", "accepted", "declined"]


@dataclass(frozen=True)
class Session:
    subject: str
    profile_consent: ProfileConsent | None
    access_token: str
    encrypted_refresh_token: bytes
    access_expires_at: float
    expires_at: float


class SessionStore:
    def __init__(self):
        self._cipher = Fernet(Fernet.generate_key())
        self._lock = Lock()
        self._logins: dict[str, Login] = {}
        self._sessions: dict[str, Session] = {}
        self._in_flight: dict[str, Session] = {}

    def _prune(self, now):
        for records in (self._logins, self._sessions, self._in_flight):
            for key, record in list(records.items()):
                if record.expires_at <= now:
                    del records[key]

    def start_login(self, previous_id):
        login = Login(token_urlsafe(32), token_urlsafe(32), token_urlsafe(64),
                      monotonic() + LOGIN_TTL)
        login_id = token_urlsafe(32)
        with self._lock:
            self._prune(monotonic())
            self._logins.pop(previous_id, None)
            self._logins[login_id] = login
        return login_id, login

    def take_login(self, login_id):
        with self._lock:
            self._prune(monotonic())
            return self._logins.pop(login_id, None)

    def save(self, session, *, taken_id=None):
        with self._lock:
            now = monotonic()
            self._prune(now)
            # Logout in another tab may have revoked this request during its round trip.
            if taken_id is not None and self._in_flight.pop(taken_id, None) is None:
                return None
            if session.expires_at <= now:
                return None
            session_id = token_urlsafe(32)
            self._sessions[session_id] = session
            return session_id

    def take(self, session_id):
        # A session ID can be used by only one protected request, even during refresh.
        with self._lock:
            self._prune(monotonic())
            session = self._sessions.pop(session_id, None)
            if session is not None:
                self._in_flight[session_id] = session
            return session

    def revoke(self, session_id):
        with self._lock:
            self._prune(monotonic())
            return self._sessions.pop(session_id, None) or self._in_flight.pop(session_id, None)

    def get(self, session_id):
        with self._lock:
            self._prune(monotonic())
            return self._sessions.get(session_id)

    def from_tokens(self, tokens, requested_at, expires_at, subject, profile_consent):
        access_token = tokens.get("access_token")
        refresh_token = tokens.get("refresh_token")
        lifetime = tokens.get("expires_in")
        if (not isinstance(access_token, str) or not access_token
                or not isinstance(refresh_token, str) or not refresh_token
                or type(lifetime) is not int or lifetime <= 0):
            raise ValueError("Invalid token response")
        return Session(subject, profile_consent, access_token, self._cipher.encrypt(refresh_token.encode()),
                       requested_at + min(lifetime, 120), expires_at)

    def decrypt_refresh(self, session):
        return self._cipher.decrypt(session.encrypted_refresh_token).decode()

import sqlite3
from contextlib import closing
from pathlib import Path

import requests

from oidc import IdentityUnavailable


def fetch_yandex_profile(token):
    try:
        response = requests.get(
            "https://login.yandex.ru/info", params={"format": "json"},
            headers={"Authorization": f"OAuth {token}"}, timeout=5, allow_redirects=False,
        )
        if response.status_code != 200:
            raise IdentityUnavailable
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise IdentityUnavailable from exc

    if not isinstance(data, dict):
        raise IdentityUnavailable
    for field in ("id", "default_email"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise IdentityUnavailable
    login = data.get("login")
    if login is not None and not isinstance(login, str):
        raise IdentityUnavailable
    return {"yandex_id": data["id"], "username": login, "email": data["default_email"]}


class ProfileStore:
    def __init__(self, database_path):
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database_path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS profiles (
                    subject TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    yandex_id TEXT NOT NULL,
                    username TEXT,
                    email TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # Upgrade the existing ID-token-only table without dropping user data.
            columns = connection.execute("PRAGMA table_info(profiles)")
            if "yandex_id" not in {row[1] for row in columns}:
                connection.execute("ALTER TABLE profiles ADD COLUMN yandex_id TEXT")

    def save(self, subject, profile):
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("""
                INSERT OR REPLACE INTO profiles (subject, provider, yandex_id, username, email)
                VALUES (?, 'yandex', ?, ?, ?)
            """, (subject, profile["yandex_id"], profile["username"], profile["email"]))

    def get(self, subject):
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute("""
                SELECT provider, yandex_id, username, email, updated_at
                FROM profiles WHERE subject = ? AND provider = 'yandex'
            """, (subject,)).fetchone()
            return dict(row) if row else None

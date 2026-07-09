"""SQLite storage for AskKartik.AI — users, sessions, conversations, messages.

Accounts are keyed by email. A user may sign in with a password OR with Google
(in which case password_hash is NULL and google_id is set). Uses only the Python
standard library, so there are no extra dependencies.
"""

import os
import sqlite3
import hashlib
import secrets
from datetime import datetime, timezone
from contextlib import contextmanager

DB_PATH = os.getenv("DB_PATH", "askkartik.db")
PBKDF2_ITERATIONS = 200_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT UNIQUE NOT NULL COLLATE NOCASE,
    name          TEXT,
    password_hash TEXT,              -- NULL for Google-only accounts
    salt          TEXT,
    google_id     TEXT UNIQUE,       -- NULL for password accounts
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS conversations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    title      TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id);
"""


def init_db() -> None:
    # Use a dedicated autocommit connection so PRAGMA/DDL migrations behave.
    conn = sqlite3.connect(DB_PATH)
    conn.isolation_level = None
    conn.row_factory = sqlite3.Row
    try:
        existing = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        legacy = bool(existing) and "username" in existing and "email" not in existing

        conn.executescript(SCHEMA)  # creates fresh tables (no-op if they exist)

        if legacy:
            # Old schema used `username` and a NOT NULL password. Rebuild the table
            # to email-based + nullable password, preserving existing accounts.
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.executescript(
                """
                CREATE TABLE users_new (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    email         TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    name          TEXT,
                    password_hash TEXT,
                    salt          TEXT,
                    google_id     TEXT UNIQUE,
                    created_at    TEXT NOT NULL
                );
                INSERT INTO users_new (id, email, password_hash, salt, created_at)
                    SELECT id, username, password_hash, salt, created_at FROM users;
                DROP TABLE users;
                ALTER TABLE users_new RENAME TO users;
                """
            )
            conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


# ---------- Password hashing ----------
def _hash_password(password: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return dk.hex()


def _user_public(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "email": row["email"], "name": row["name"]}


# ---------- Users ----------
def create_user(email: str, password: str) -> dict:
    """Create a password account. Raises ValueError if the email is taken."""
    salt = secrets.token_hex(16)
    pw_hash = _hash_password(password, salt)
    try:
        with get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO users (email, password_hash, salt, created_at) VALUES (?, ?, ?, ?)",
                (email, pw_hash, salt, _now()),
            )
            return {"id": cur.lastrowid, "email": email, "name": None}
    except sqlite3.IntegrityError:
        raise ValueError("That email is already registered.")


def verify_user(email: str, password: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not row or not row["password_hash"]:
        return None  # unknown email, or a Google-only account
    actual = _hash_password(password, row["salt"])
    if not secrets.compare_digest(row["password_hash"], actual):
        return None
    return _user_public(row)


def get_or_create_google_user(email: str, google_id: str, name: str | None) -> dict:
    """Find a user by google_id or email, linking/creating as needed."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE google_id = ? OR email = ?", (google_id, email)
        ).fetchone()
        if row:
            # Link the Google id (and fill name) on an existing email account
            conn.execute(
                "UPDATE users SET google_id = COALESCE(google_id, ?), name = COALESCE(name, ?) WHERE id = ?",
                (google_id, name, row["id"]),
            )
            return {"id": row["id"], "email": row["email"], "name": row["name"] or name}
        cur = conn.execute(
            "INSERT INTO users (email, name, google_id, created_at) VALUES (?, ?, ?, ?)",
            (email, name, google_id, _now()),
        )
        return {"id": cur.lastrowid, "email": email, "name": name}


# ---------- Sessions ----------
def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, _now()),
        )
    return token


def get_user_by_token(token: str | None) -> dict | None:
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT users.id AS id, users.email AS email, users.name AS name
            FROM sessions JOIN users ON users.id = sessions.user_id
            WHERE sessions.token = ?
            """,
            (token,),
        ).fetchone()
    return dict(row) if row else None


def delete_session(token: str | None) -> None:
    if not token:
        return
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


# ---------- Conversations ----------
def list_conversations(user_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, updated_at FROM conversations WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_conversation(user_id: int, title: str = "New chat") -> dict:
    now = _now()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO conversations (user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (user_id, title, now, now),
        )
        return {"id": cur.lastrowid, "title": title}


def get_conversation(user_id: int, conv_id: int) -> dict | None:
    with get_conn() as conn:
        conv = conn.execute(
            "SELECT id, title FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        ).fetchone()
        if not conv:
            return None
        msgs = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (conv_id,),
        ).fetchall()
    return {"id": conv["id"], "title": conv["title"], "messages": [dict(m) for m in msgs]}


def owns_conversation(user_id: int, conv_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        ).fetchone()
    return row is not None


def get_history(conv_id: int, limit: int = 20) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conv_id, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def add_message(conv_id: int, role: str, content: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (conv_id, role, content, _now()),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), conv_id))


def set_title(conv_id: int, title: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conv_id))


def delete_conversation(user_id: int, conv_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user_id)
        )
        return cur.rowcount > 0

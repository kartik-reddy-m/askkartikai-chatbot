"""Storage for AskKartik.AI — users, sessions, conversations, messages.

Works with two backends behind one interface:
  * SQLite  (default, local dev) — a single file, standard library only.
  * Postgres (production, e.g. Render) — used automatically when DATABASE_URL is set.

Accounts are keyed by email (lowercased). A user may sign in with a password OR
with Google (password_hash NULL, google_id set).
"""

import os
import sqlite3
import hashlib
import secrets
from datetime import datetime, timezone
from contextlib import contextmanager

DATABASE_URL = os.getenv("DATABASE_URL", "")
IS_PG = DATABASE_URL.startswith("postgres")
DB_PATH = os.getenv("DB_PATH", "askkartik.db")
PBKDF2_ITERATIONS = 200_000

if IS_PG:
    import psycopg
    from psycopg.rows import dict_row

    _DuplicateError = psycopg.errors.UniqueViolation
else:
    _DuplicateError = sqlite3.IntegrityError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn():
    if IS_PG:
        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _exec(conn, sql: str, params=()):
    """Run a query using ? placeholders; translate to %s for Postgres."""
    if IS_PG:
        sql = sql.replace("?", "%s")
    return conn.execute(sql, params)


# ---------- Schema ----------
SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
    name TEXT, password_hash TEXT, salt TEXT, google_id TEXT UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id);
"""

PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT, password_hash TEXT, salt TEXT, google_id TEXT UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id);
"""


def init_db() -> None:
    if IS_PG:
        with get_conn() as conn:
            for stmt in filter(lambda s: s.strip(), PG_SCHEMA.split(";")):
                conn.execute(stmt)
        return

    # SQLite: create tables, then migrate any legacy `username` schema to email.
    conn = sqlite3.connect(DB_PATH)
    conn.isolation_level = None
    conn.row_factory = sqlite3.Row
    try:
        existing = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        legacy = bool(existing) and "username" in existing and "email" not in existing
        conn.executescript(SQLITE_SCHEMA)
        if legacy:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.executescript(
                """
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    name TEXT, password_hash TEXT, salt TEXT, google_id TEXT UNIQUE,
                    created_at TEXT NOT NULL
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


def _user_public(row) -> dict:
    return {"id": row["id"], "email": row["email"], "name": row["name"]}


# ---------- Users ----------
def create_user(email: str, password: str) -> dict:
    email = email.strip().lower()
    salt = secrets.token_hex(16)
    pw_hash = _hash_password(password, salt)
    try:
        with get_conn() as conn:
            row = _exec(
                conn,
                "INSERT INTO users (email, password_hash, salt, created_at) "
                "VALUES (?, ?, ?, ?) RETURNING id",
                (email, pw_hash, salt, _now()),
            ).fetchone()
            return {"id": row["id"], "email": email, "name": None}
    except _DuplicateError:
        raise ValueError("That email is already registered.")


def verify_user(email: str, password: str) -> dict | None:
    email = email.strip().lower()
    with get_conn() as conn:
        row = _exec(conn, "SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not row or not row["password_hash"]:
        return None
    if not secrets.compare_digest(row["password_hash"], _hash_password(password, row["salt"])):
        return None
    return _user_public(row)


def get_or_create_google_user(email: str, google_id: str, name: str | None) -> dict:
    email = email.strip().lower()
    with get_conn() as conn:
        row = _exec(
            conn,
            "SELECT * FROM users WHERE google_id = ? OR email = ?",
            (google_id, email),
        ).fetchone()
        if row:
            _exec(
                conn,
                "UPDATE users SET google_id = COALESCE(google_id, ?), "
                "name = COALESCE(name, ?) WHERE id = ?",
                (google_id, name, row["id"]),
            )
            return {"id": row["id"], "email": row["email"], "name": row["name"] or name}
        row = _exec(
            conn,
            "INSERT INTO users (email, name, google_id, created_at) "
            "VALUES (?, ?, ?, ?) RETURNING id",
            (email, name, google_id, _now()),
        ).fetchone()
        return {"id": row["id"], "email": email, "name": name}


# ---------- Sessions ----------
def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with get_conn() as conn:
        _exec(
            conn,
            "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, _now()),
        )
    return token


def get_user_by_token(token: str | None) -> dict | None:
    if not token:
        return None
    with get_conn() as conn:
        row = _exec(
            conn,
            "SELECT users.id AS id, users.email AS email, users.name AS name "
            "FROM sessions JOIN users ON users.id = sessions.user_id "
            "WHERE sessions.token = ?",
            (token,),
        ).fetchone()
    return dict(row) if row else None


def delete_session(token: str | None) -> None:
    if not token:
        return
    with get_conn() as conn:
        _exec(conn, "DELETE FROM sessions WHERE token = ?", (token,))


# ---------- Conversations ----------
def list_conversations(user_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = _exec(
            conn,
            "SELECT id, title, updated_at FROM conversations "
            "WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_conversation(user_id: int, title: str = "New chat") -> dict:
    now = _now()
    with get_conn() as conn:
        row = _exec(
            conn,
            "INSERT INTO conversations (user_id, title, created_at, updated_at) "
            "VALUES (?, ?, ?, ?) RETURNING id",
            (user_id, title, now, now),
        ).fetchone()
        return {"id": row["id"], "title": title}


def get_conversation(user_id: int, conv_id: int) -> dict | None:
    with get_conn() as conn:
        conv = _exec(
            conn,
            "SELECT id, title FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        ).fetchone()
        if not conv:
            return None
        msgs = _exec(
            conn,
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id",
            (conv_id,),
        ).fetchall()
    return {"id": conv["id"], "title": conv["title"], "messages": [dict(m) for m in msgs]}


def owns_conversation(user_id: int, conv_id: int) -> bool:
    with get_conn() as conn:
        row = _exec(
            conn,
            "SELECT 1 AS ok FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        ).fetchone()
    return row is not None


def get_history(conv_id: int, limit: int = 20) -> list[dict]:
    with get_conn() as conn:
        rows = _exec(
            conn,
            "SELECT role, content FROM messages WHERE conversation_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (conv_id, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def add_message(conv_id: int, role: str, content: str) -> None:
    with get_conn() as conn:
        _exec(
            conn,
            "INSERT INTO messages (conversation_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (conv_id, role, content, _now()),
        )
        _exec(conn, "UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), conv_id))


def set_title(conv_id: int, title: str) -> None:
    with get_conn() as conn:
        _exec(conn, "UPDATE conversations SET title = ? WHERE id = ?", (title, conv_id))


def delete_conversation(user_id: int, conv_id: int) -> bool:
    with get_conn() as conn:
        cur = _exec(
            conn,
            "DELETE FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user_id),
        )
        return cur.rowcount > 0

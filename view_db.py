"""Quick viewer for the AskKartik.AI database.

Shows every user, their conversations, and the full message history
(what each user asked and how the AI replied).

Usage:
    python view_db.py                 # show everything
    python view_db.py <email>         # only that user's chats
"""

import os
import sqlite3
import sys
import textwrap

DB_PATH = os.getenv("DB_PATH", "askkartik.db")

# Windows consoles default to cp1252 and choke on Unicode (dashes, emoji in
# AI replies). Force UTF-8 output where the stream supports it.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass


def main():
    if not os.path.exists(DB_PATH):
        print(f"No database found at '{DB_PATH}'. Run the app and chat once first.")
        return

    only_user = sys.argv[1] if len(sys.argv) > 1 else None

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    users = conn.execute(
        "SELECT id, email, name, google_id, created_at FROM users ORDER BY id"
    ).fetchall()
    if not users:
        print("Database is empty — no users have signed up yet.")
        return

    for u in users:
        if only_user and u["email"].lower() != only_user.lower():
            continue

        provider = "Google" if u["google_id"] else "email/password"
        display = u["email"] + (f" ({u['name']})" if u["name"] else "")
        print("=" * 70)
        print(f"USER: {display}   [{provider}]   (joined {u['created_at'][:19]})")
        print("=" * 70)

        convs = conn.execute(
            "SELECT id, title FROM conversations WHERE user_id = ? ORDER BY id",
            (u["id"],),
        ).fetchall()

        if not convs:
            print("  (no conversations yet)\n")
            continue

        for c in convs:
            print(f"\n  ── Conversation #{c['id']}: {c['title']}")
            msgs = conn.execute(
                "SELECT role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id",
                (c["id"],),
            ).fetchall()
            for m in msgs:
                label = "You" if m["role"] == "user" else "AI "
                time = m["created_at"][11:19]
                body = textwrap.indent(m["content"].strip(), "         ").strip()
                print(f"     [{time}] {label}: {body}")
        print()

    conn.close()


if __name__ == "__main__":
    main()

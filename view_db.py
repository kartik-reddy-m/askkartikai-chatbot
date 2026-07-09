"""Quick viewer for the AskKartik.AI database (works with SQLite or Postgres).

Shows every user, their conversations, and the full message history
(what each user asked and how the AI replied).

Usage:
    # Local SQLite (your own machine's test data):
    python view_db.py
    python view_db.py <email>          # only that user's chats

    # Live Render Postgres (real users) — set DATABASE_URL to the
    # EXTERNAL connection string from the Render dashboard:
    DATABASE_URL="postgresql://...render.com/askkartik_db" python view_db.py
"""

import sys
import textwrap

# Windows consoles default to cp1252 and choke on Unicode (dashes, emoji).
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

import db  # noqa: E402  (import after stdout reconfig)


def main():
    only_user = sys.argv[1] if len(sys.argv) > 1 else None
    where = "Postgres (live)" if db.IS_PG else f"SQLite ({db.DB_PATH})"
    print(f"Reading from: {where}\n")

    with db.get_conn() as conn:
        users = db._exec(
            conn, "SELECT id, email, name, google_id, created_at FROM users ORDER BY id"
        ).fetchall()

        if not users:
            print("No users have signed up yet.")
            return

        for u in users:
            if only_user and u["email"].lower() != only_user.lower():
                continue

            provider = "Google" if u["google_id"] else "email/password"
            display = u["email"] + (f" ({u['name']})" if u["name"] else "")
            print("=" * 70)
            print(f"USER: {display}   [{provider}]   (joined {str(u['created_at'])[:19]})")
            print("=" * 70)

            convs = db._exec(
                conn,
                "SELECT id, title FROM conversations WHERE user_id = ? ORDER BY id",
                (u["id"],),
            ).fetchall()

            if not convs:
                print("  (no conversations yet)\n")
                continue

            for c in convs:
                print(f"\n  ── Conversation #{c['id']}: {c['title']}")
                msgs = db._exec(
                    conn,
                    "SELECT role, content, created_at FROM messages "
                    "WHERE conversation_id = ? ORDER BY id",
                    (c["id"],),
                ).fetchall()
                for m in msgs:
                    label = "You" if m["role"] == "user" else "AI "
                    tstamp = str(m["created_at"])[11:19]
                    body = textwrap.indent(m["content"].strip(), "         ").strip()
                    print(f"     [{tstamp}] {label}: {body}")
            print()


if __name__ == "__main__":
    main()

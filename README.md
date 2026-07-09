# 🤖 AskKartik.AI — AI Assistant

A full-featured, multi-user AI chatbot assistant built with **Python + FastAPI**,
powered by the free **Groq** API (Llama 3.3). Streams replies in real time like
ChatGPT, with accounts and saved history.

## ✨ Features

- 🌐 **Live web search** — answers about recent/current topics with cited sources (via Tavily; optional)
- 👤 **User accounts** — open sign-up; each person signs in and sees only their own chats
- 💾 **Saved history (server-side)** — conversations are stored in a database, so they
  persist across reloads and devices (not just one browser)
- 💬 **Streaming responses** — replies appear word-by-word
- 🧠 **Multi-turn memory** — the assistant remembers the conversation
- 📝 **Markdown & code** — formatted answers with copy-to-clipboard code blocks
- ⏹️ **Stop button** — cancel a response mid-generation
- 🌗 **Light / dark theme**
- 📱 **Responsive** — works on desktop and mobile

## 🧰 Tech Stack

- **Backend:** Python, FastAPI, httpx, Uvicorn
- **Storage:** SQLite (single file — no separate database server, no Docker)
- **Auth:** session cookies + PBKDF2-hashed passwords (Python standard library)
- **Frontend:** HTML, CSS, vanilla JavaScript
- **AI:** Groq API — `llama-3.3-70b-versatile` (free)

## 🚀 Setup

1. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

2. **Add your Groq API key**

   Get a free key at <https://console.groq.com/keys>, then create a `.env` file:
   ```bash
   cp .env.example .env
   ```
   and set:
   ```
   GROQ_API_KEY=your_groq_api_key_here
   ```

3. **Run the app**
   ```bash
   uvicorn main:app --reload --port 3000
   ```
   or simply:
   ```bash
   python main.py
   ```

4. Open <http://localhost:3000> in your browser.

## 📁 Project Structure

```
askkartikai-chatbot/
├── main.py             # FastAPI backend (auth, conversations, streaming chat)
├── db.py               # SQLite storage (users, sessions, conversations, messages)
├── askkartik.db        # created on first run (gitignored — holds user data)
├── requirements.txt
├── .env.example
└── public/
    ├── index.html      # Auth screen + chat UI
    ├── styles.css
    ├── app.js          # Accounts, server-backed history, streaming, markdown
    └── icon.jpeg
```

## ⚙️ Configuration

Optional environment variables (in `.env`):

| Variable       | Default                     | Description                |
|----------------|-----------------------------|----------------------------|
| `GROQ_API_KEY` | —                           | **Required.** Your Groq key |
| `TAVILY_API_KEY` | —                         | Optional. Enables live web search (free key at app.tavily.com) |
| `GOOGLE_CLIENT_ID` | —                       | Optional. Enables "Sign in with Google" |
| `SEARCH_MODE`  | `always`                    | `always` = search every message; `auto` = only when needed |
| `GROQ_MODEL`   | `llama-3.3-70b-versatile`   | Any Groq-supported model    |
| `PORT`         | `3000`                      | Port to run the server on   |
| `DB_PATH`      | `askkartik.db`              | SQLite database file path   |
| `COOKIE_SECURE`| `false`                     | Set `true` when served over HTTPS |

## 🔐 Enabling "Sign in with Google" (optional)

1. Go to <https://console.cloud.google.com/apis/credentials>.
2. **Create Credentials → OAuth client ID → Application type: Web application.**
3. Under **Authorized JavaScript origins**, add `http://localhost:3000`
   (add your real domain too when you deploy).
4. Copy the **Client ID** and put it in `.env`:
   ```
   GOOGLE_CLIENT_ID=xxxxxxxx.apps.googleusercontent.com
   ```
5. Restart the server. The "Continue with Google" button appears automatically.

Only the Client ID is needed — no client secret. Users can still sign up with
email + password; a Google login is matched to an email account automatically.

## ☁️ Deploying to Render

The app uses **SQLite locally** and **Postgres in production** automatically (it
switches based on the `DATABASE_URL` environment variable).

1. Push this repo to GitHub.
2. In Render: **New + → Blueprint**, select this repo. The included
   [`render.yaml`](render.yaml) provisions a free Postgres database and the web
   service, and links them.
3. When prompted, set the secret env vars: `GROQ_API_KEY`, `TAVILY_API_KEY`,
   `GOOGLE_CLIENT_ID`.
4. After it deploys, copy the live URL and add it to your Google OAuth
   **Authorized JavaScript origins** (for Google sign-in on the live site).

Because it uses Postgres, all accounts and chat history **persist** across
deploys and restarts.

## 🙌 Author

**Karthik Reddy M** — karthikreddymusilolla@gmail.com

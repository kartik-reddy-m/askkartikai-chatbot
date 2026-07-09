"""AskKartik.AI — a streaming AI assistant with user accounts and saved history.

- FastAPI backend, Groq (free) for the model, SQLite for storage.
- Each user signs up, logs in, and sees only their own conversations.

Run locally:
    pip install -r requirements.txt
    uvicorn main:app --reload --port 3000
    # or simply:  python main.py
"""

import os
import re
import json
import asyncio
from datetime import datetime

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, HTTPException, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import db

load_dotenv()

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
TAVILY_URL = "https://api.tavily.com/search"
MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")  # optional — enables live web search
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")  # optional — enables Google sign-in
GOOGLE_TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
# "always" = search the web on every question (freshest answers);
# "auto"   = let the model decide when current info is needed.
SEARCH_MODE = os.getenv("SEARCH_MODE", "always").lower()
MAX_HISTORY = 20  # recent turns sent to the model for context
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
SESSION_COOKIE = "session"

SYSTEM_PROMPT = (
    "You are AskKartik, a friendly and knowledgeable AI assistant created by "
    "Karthik Reddy M.\n"
    "- Be helpful, clear and concise.\n"
    "- Use Markdown when it improves readability (headings, **bold**, lists, tables).\n"
    "- For code, always use fenced code blocks with the correct language tag.\n"
    "- Break long answers into short paragraphs and bullet points.\n"
    "- If web search results are provided, use them for up-to-date facts and cite "
    "sources as Markdown links.\n"
    "- If you are unsure, say so honestly instead of inventing facts."
)

WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "Search the web for current or recent information — news, events, "
            "prices, releases, sports, or anything after your training cutoff."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "A concise, standalone web search query that captures what "
                        "the user is really asking (resolve pronouns using the "
                        "conversation so far)."
                    ),
                }
            },
            "required": ["query"],
        },
    },
}

# "auto" mode also offers this so the model can choose not to search.
ANSWER_DIRECTLY_TOOL = {
    "type": "function",
    "function": {
        "name": "answer_directly",
        "description": (
            "Answer from your own knowledge without searching — for general, "
            "timeless, or conversational questions, coding help, writing, math, etc."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}
DECISION_TOOLS = [WEB_SEARCH_TOOL, ANSWER_DIRECTLY_TOOL]


def build_system_prompt() -> str:
    today = datetime.now().strftime("%A, %B %d, %Y")
    return f"{SYSTEM_PROMPT}\n- Today's date is {today}. Treat web search results as the current, authoritative source."

app = FastAPI(title="AskKartik.AI")


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    """Prevent the browser from serving stale HTML/CSS/JS after an update."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".css", ".js")):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@app.on_event("startup")
def _startup():
    db.init_db()


# ---------- Auth helpers ----------
def current_user(request: Request) -> dict:
    """Return the logged-in user or raise 401."""
    user = db.get_user_by_token(request.cookies.get(SESSION_COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        max_age=60 * 60 * 24 * 30,  # 30 days
        path="/",
    )


def _valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email))


def _auth_response(user: dict) -> JSONResponse:
    token = db.create_session(user["id"])
    resp = JSONResponse(content={"email": user["email"], "name": user.get("name")})
    _set_session_cookie(resp, token)
    return resp


# ---------- Public config (for the frontend) ----------
@app.get("/api/config")
async def config():
    return {"googleClientId": GOOGLE_CLIENT_ID}


# ---------- Auth endpoints ----------
@app.post("/api/auth/register")
async def register(request: Request):
    body = await request.json()
    email = (body.get("email") or "").strip()
    password = body.get("password") or ""

    if not _valid_email(email):
        return JSONResponse(status_code=400, content={"error": "Please enter a valid email address."})
    if len(password) < 8:
        return JSONResponse(status_code=400, content={"error": "Password must be at least 8 characters."})

    try:
        user = db.create_user(email, password)
    except ValueError as e:
        return JSONResponse(status_code=409, content={"error": str(e)})

    return _auth_response(user)


@app.post("/api/auth/login")
async def login(request: Request):
    body = await request.json()
    email = (body.get("email") or "").strip()
    password = body.get("password") or ""

    user = db.verify_user(email, password)
    if not user:
        return JSONResponse(status_code=401, content={"error": "Invalid email or password."})

    return _auth_response(user)


@app.post("/api/auth/google")
async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID:
        return JSONResponse(status_code=400, content={"error": "Google sign-in is not configured."})

    body = await request.json()
    credential = body.get("credential")
    if not credential:
        return JSONResponse(status_code=400, content={"error": "Missing Google credential."})

    # Verify the ID token with Google (checks signature & expiry server-side).
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(GOOGLE_TOKENINFO_URL, params={"id_token": credential})
        info = resp.json() if resp.status_code == 200 else {}
    except httpx.HTTPError:
        info = {}

    if not info or info.get("aud") != GOOGLE_CLIENT_ID or not info.get("email"):
        return JSONResponse(status_code=401, content={"error": "Google sign-in failed. Please try again."})

    user = db.get_or_create_google_user(
        email=info["email"].strip(),
        google_id=info["sub"],
        name=info.get("name"),
    )
    return _auth_response(user)


@app.post("/api/auth/logout")
async def logout(request: Request):
    db.delete_session(request.cookies.get(SESSION_COOKIE))
    resp = JSONResponse(content={"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@app.get("/api/me")
async def me(user: dict = Depends(current_user)):
    return {"email": user["email"], "name": user.get("name")}


# ---------- Conversation endpoints ----------
@app.get("/api/conversations")
async def get_conversations(user: dict = Depends(current_user)):
    return db.list_conversations(user["id"])


@app.post("/api/conversations")
async def new_conversation(user: dict = Depends(current_user)):
    return db.create_conversation(user["id"])


@app.get("/api/conversations/{conv_id}")
async def read_conversation(conv_id: int, user: dict = Depends(current_user)):
    conv = db.get_conversation(user["id"], conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


@app.delete("/api/conversations/{conv_id}")
async def remove_conversation(conv_id: int, user: dict = Depends(current_user)):
    if not db.delete_conversation(user["id"], conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"ok": True}


# ---------- Chat (streaming + persistence) ----------
@app.post("/api/chat")
async def chat(request: Request):
    user = db.get_user_by_token(request.cookies.get(SESSION_COOKIE))
    if not user:
        return JSONResponse(status_code=401, content={"error": "Please sign in to chat."})

    body = await request.json()
    conv_id = body.get("conversation_id")
    message = (body.get("message") or "").strip()

    if not message:
        return JSONResponse(status_code=400, content={"error": "Message is required."})
    if not conv_id or not db.owns_conversation(user["id"], int(conv_id)):
        return JSONResponse(status_code=404, content={"error": "Conversation not found."})
    if not GROQ_API_KEY:
        return JSONResponse(status_code=500, content={"error": "Server is missing GROQ_API_KEY. Add it to your .env file."})

    conv_id = int(conv_id)

    # First message becomes the conversation title
    existing = db.get_history(conv_id, limit=1)
    if not existing:
        title = message[:40] + ("…" if len(message) > 40 else "")
        db.set_title(conv_id, title)

    # Persist the user's message, then build context from stored history
    db.add_message(conv_id, "user", message)
    history = db.get_history(conv_id, limit=MAX_HISTORY)

    base_messages = [{"role": "system", "content": build_system_prompt()}, *history]

    async def event_stream():
        reply_parts: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                messages = list(base_messages)

                # Web search: "always" searches on every question for the freshest
                # answer; "auto" lets the model decide when it needs current info.
                if TAVILY_API_KEY:
                    if SEARCH_MODE == "always":
                        query = await _make_query(client, messages) or message
                    else:
                        query = await _decide_search(client, messages)
                    if query:
                        yield _sse({"status": f"🔎 Searching the web for “{query}”…"})
                        results = await _tavily_search(client, query)
                        messages.append({
                            "role": "system",
                            "content": (
                                f'Web search results for "{query}":\n\n{results}\n\n'
                                "Answer the user's latest question using this "
                                "information and cite sources as Markdown links."
                            ),
                        })

                # Stream the final answer
                async for token in _groq_stream(client, messages):
                    reply_parts.append(token)
                    yield _sse({"token": token})
            yield "data: [DONE]\n\n"
        except _GroqError as exc:
            if exc.rate_limited:
                yield _sse({"error": "⏳ I'm getting a lot of requests right now. Please wait a few seconds and send your message again."})
            else:
                yield _sse({"error": "The AI service is temporarily unavailable. Please try again in a moment."})
        except httpx.HTTPError as exc:
            print("Server error:", exc)
            yield _sse({"error": "The connection was interrupted. Please try again."})
        finally:
            # Save whatever was generated (covers full replies and client-side stops)
            reply = "".join(reply_parts).strip()
            if reply:
                db.add_message(conv_id, "assistant", reply)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------- Groq / Tavily helpers ----------
RETRYABLE_STATUS = {429, 500, 502, 503, 504}  # rate limit / transient server errors
MAX_RETRIES = 2


class _GroqError(Exception):
    def __init__(self, status: int | None = None):
        super().__init__(f"Groq error (status={status})")
        self.status = status
        self.rate_limited = status == 429


def _groq_headers() -> dict:
    return {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}


async def _make_query(client: httpx.AsyncClient, messages: list) -> str | None:
    """Force the model to produce a standalone web search query for the latest question."""
    payload = {
        "model": MODEL,
        "messages": messages,
        "tools": [WEB_SEARCH_TOOL],
        "tool_choice": {"type": "function", "function": {"name": "web_search"}},
        "max_tokens": 200,
        "temperature": 0,
    }
    try:
        resp = await client.post(GROQ_URL, headers=_groq_headers(), json=payload)
        if resp.status_code != 200:
            return None  # caller falls back to the raw user message
        choice = resp.json()["choices"][0]["message"]
        for call in choice.get("tool_calls") or []:
            if call["function"]["name"] == "web_search":
                args = json.loads(call["function"].get("arguments") or "{}")
                query = (args.get("query") or "").strip()
                if query:
                    return query
    except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError):
        return None
    return None


async def _decide_search(client: httpx.AsyncClient, messages: list) -> str | None:
    """Ask the model to pick a tool. Returns a search query, or None to answer directly."""
    payload = {
        "model": MODEL,
        "messages": messages,
        "tools": DECISION_TOOLS,
        "tool_choice": "required",
        "max_tokens": 200,
        "temperature": 0,
    }
    try:
        resp = await client.post(GROQ_URL, headers=_groq_headers(), json=payload)
        if resp.status_code != 200:
            return None  # fall back to a direct answer
        choice = resp.json()["choices"][0]["message"]
        for call in choice.get("tool_calls") or []:
            if call["function"]["name"] == "web_search":
                args = json.loads(call["function"].get("arguments") or "{}")
                query = (args.get("query") or "").strip()
                if query:
                    return query
    except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError):
        return None
    return None


async def _tavily_search(client: httpx.AsyncClient, query: str) -> str:
    """Run a Tavily search and format results for the model."""
    payload = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "max_results": 5,
        "search_depth": "basic",
        "include_answer": True,
    }
    try:
        resp = await client.post(TAVILY_URL, json=payload, timeout=20)
        resp.raise_for_status()
        data = resp.json()
    except httpx.HTTPError as exc:
        print("Tavily error:", exc)
        return "No search results were available."

    lines = []
    if data.get("answer"):
        lines.append(f"Summary: {data['answer']}")
    for r in data.get("results", []):
        snippet = (r.get("content") or "")[:400]
        lines.append(f"- [{r.get('title', 'source')}]({r.get('url', '')}): {snippet}")
    return "\n".join(lines) or "No search results were available."


async def _groq_stream(client: httpx.AsyncClient, messages: list):
    """Stream a chat completion from Groq, yielding text tokens.

    Retries the initial request on rate-limit / transient errors with a short
    backoff. Retries only happen before any token is streamed.
    """
    payload = {
        "model": MODEL,
        "messages": messages,
        "max_tokens": 1024,
        "temperature": 0.7,
        "stream": True,
    }

    last_status = None
    for attempt in range(MAX_RETRIES + 1):
        async with client.stream("POST", GROQ_URL, headers=_groq_headers(), json=payload) as resp:
            if resp.status_code == 200:
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        token = json.loads(data)["choices"][0]["delta"].get("content")
                        if token:
                            yield token
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                return

            last_status = resp.status_code
            err = await resp.aread()
            print(f"Groq API error ({resp.status_code}):", err.decode(errors="ignore")[:300])

        if resp.status_code in RETRYABLE_STATUS and attempt < MAX_RETRIES:
            await asyncio.sleep(0.8 * (attempt + 1))  # 0.8s, then 1.6s
            continue
        break

    raise _GroqError(status=last_status)


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj)}\n\n"


# Serve the frontend from public/ (index.html at "/"). Mounted AFTER the API routes.
app.mount("/", StaticFiles(directory="public", html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "3000")))

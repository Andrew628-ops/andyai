# AndyAI

A local AI chat app built with FastAPI and a plain HTML/CSS/JavaScript frontend. One Python server serves both the interface and the API; no frontend build step is needed.

For hosting, use the included [Render + Neon deployment guide](DEPLOYMENT.md). The repository includes a Dockerfile and a free Render Blueprint; the hosted app stores accounts in PostgreSQL.

## Run locally

Python 3.11 or newer is required. Run these commands from the project root:

```sh
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cp -n backend/.env.example backend/.env
```

Edit `backend/.env` and set `GROQ_API_KEY` to your own [Groq API key](https://console.groq.com/keys). The default provider is Groq, using `openai/gpt-oss-20b` hosted by Groq. Groq offers a [free tier with request and token limits](https://console.groq.com/docs/rate-limits); no OpenAI API credits are needed when using Groq.

```env
AI_PROVIDER=groq
GROQ_API_KEY=your-groq-key-here
GROQ_MODEL=openai/gpt-oss-20b
```

You can change `GROQ_MODEL` and `SYSTEM_PROMPT`. Keep the real key only in `backend/.env`; `.env.example` must keep its key fields blank. If `.env` already exists, edit it instead of copying over it. Environment variables take precedence over `.env`.

To use OpenAI instead, set `AI_PROVIDER=openai`, `OPENAI_API_KEY`, and optionally `OPENAI_MODEL` (default: `gpt-5-mini`). Each provider reads only its own key and model settings.

Then start the app:

```sh
backend/.venv/bin/python -m uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** and choose **Create an account**. Enter your name, email, and a password of 12–128 characters. Registration logs you in automatically. Use the logout button beside your name in the sidebar to sign out. API documentation is at **http://127.0.0.1:8000/docs**.

The interface works without a key, but sending messages stays disabled until one is configured. Restart the server and refresh the page after changing `.env`. The “Ready to chat” label indicates that a key is configured; the provider validates it when you send a message.

## Included

- Email/password sign-up, login, logout, and persistent sessions without a paid authentication service.
- Streaming AI replies with stop, retry, and copy controls.
- Multiple conversations saved in this browser, with individual deletion.
- Search conversations by title or message text, rename them, and download them as Markdown.
- Light and dark themes, plus drafts and the selected conversation restored after a refresh.
- Multi-turn context, prompt suggestions, and a mobile conversation drawer.
- Basic Markdown rendering: headings, lists, bold, safe HTTP/HTTPS links, inline code, and fenced code blocks with copy buttons. HTML is rendered as text.
- Server-side credentials, request validation, timeouts, and readable connection/provider errors.

Enter sends a message; Shift+Enter adds a new line. Prompt cards fill the composer so you can edit before sending.

Use Ctrl/Cmd+K to search chats, or Ctrl/Cmd+Shift+O to start a new conversation. The moon/sun button changes the theme. The download button saves the active chat as a Markdown file. On phones, the menu opens your conversations; Escape or the close button dismisses it.

## API

| Route | Purpose |
| --- | --- |
| `GET /` | Chat interface |
| `GET /api` | App name, version, and status (formerly at `/`) |
| `GET /health` | Server health; does not call the AI provider |
| `GET /api/config` | Provider, configured model, and whether a key is present; never the key |
| `POST /api/auth/signup` | Create an account with `{name, email, password}` and set a session cookie |
| `POST /api/auth/login` | Log in with `{email, password}` and set a fresh session cookie |
| `GET /api/auth/me` | Current account; HTTP 401 when signed out |
| `POST /api/auth/logout` | Revoke the current session and clear its cookie |
| `POST /chat` | Stream a reply for a logged-in user's message history |

All POST requests require the header `X-AndyAI-Request: 1`. Browser requests must originate from this site; permissive CORS must not be enabled. Login/signup return an HttpOnly session cookie, which must accompany protected requests. The frontend also sends `X-AndyAI-User` with the current account ID to reject a chat submission if another tab changed the account.

Example chat request, using a cookie jar saved from a successful login:

```sh
curl -N http://127.0.0.1:8000/chat \
  -b /tmp/andyai-cookies.txt \
  -H 'X-AndyAI-Request: 1' \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hello, AndyAI!"}]}'
```

The response uses server-sent events, with JSON in each `data:` record:

```text
data: {"type": "delta", "text": "Hello!"}

data: {"type": "done"}
```

Signed-out requests return HTTP 401, rejected cross-site requests return HTTP 403, and an account changed in another tab returns HTTP 409. Missing configuration returns HTTP 503, and invalid input returns HTTP 422. Provider failures after streaming starts are `{"type":"error","message":"..."}` events within the HTTP 200 stream. Clients must read the terminal `done` or `error` event and treat premature disconnects as failures.

The backend uses [Groq's Responses API](https://console.groq.com/docs/responses-api) by default, translating its streaming events for the browser. Selecting OpenAI uses the [OpenAI Responses API](https://developers.openai.com/api/reference/python/resources/responses/methods/create) instead. The frontend keeps the same chat protocol for both providers. Model access and usage limits depend on your provider account.

If Groq reports a request or token limit, wait for it to reset or send a shorter conversation. Free access is limited; long conversation histories count toward those limits too. Switching provider settings requires a server restart and page refresh.

## Conversation storage and limits

Conversations and drafts are kept in `localStorage`, separately keyed by account ID on this browser and origin. Signing out clears the visible workspace; signing back in restores that account's chats. They do not sync between devices. Clearing browser data removes chats, but does not delete accounts. If browser storage is unavailable or full, the app shows a notice and the current chat can continue in memory. Local storage is accessible to someone with access to this browser profile, so this separation is not encryption or protection from another person using developer tools on the same computer.

Conversations saved before accounts were added remain untouched under their original anonymous storage keys. They are not automatically assigned to a newly created account.

Up to 50 conversations can be saved. Each message is limited to 16,000 characters. The interface sends up to 19 completed exchanges plus the current message, dropping oldest exchanges to stay within 60,000 characters. Failed or stopped replies are excluded from subsequent context. Full displayed history remains in browser storage, but the model may no longer see older messages. Replies are limited to 2,048 output tokens for Groq or 4,096 for OpenAI, including any reasoning tokens, and 120 seconds overall. Provider limits can be lower than these application limits.

The retained conversation context is sent to the configured provider for each reply. Switching an existing conversation to another provider sends that conversation's retained context to the new provider. Requests set `store: false`; browser history and the provider's data handling are separate. Stopping a reply closes the active connection; it is not a guarantee that all provider work or billing stops immediately.

## Account storage

Local accounts and sessions are stored in `backend/data/andyai.sqlite3`, created automatically with owner-only file permissions and excluded from Git. Back up this file to preserve accounts. Set `ANDYAI_DATABASE` to an absolute path to change its location. With `DATABASE_URL` configured, the app uses PostgreSQL instead. Accounts and active sessions survive server restarts. Production requires PostgreSQL to avoid losing accounts on hosts with temporary filesystems.

Passwords use salted scrypt hashes (`N=32768`, `r=8`, `p=3`), one of the [OWASP password storage configurations](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html#scrypt). Session tokens contain 32 random bytes; only their SHA-256 hashes are stored in the database. Cookies are HttpOnly and SameSite=Lax, expire after seven days, and are revoked on logout or replaced on login. Auth responses are not cached. A custom request header plus origin checks protects POST requests from cross-site submission, following [OWASP's guidance for AJAX APIs](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html#employing-custom-request-headers-for-ajaxapi).

Login and registration share persistent limits of 10 attempts per email and 30 per client IP in 15 minutes (including successful attempts); HTTP 429 includes `Retry-After`. Hashing concurrency is limited to two operations to keep memory use bounded.

Chat requests are limited to 5 per minute and 30 per UTC day per account, and 250 per UTC day across the app. Daily limits are configurable with `CHAT_DAILY_LIMIT` and `CHAT_GLOBAL_DAILY_LIMIT`. Accepted requests consume a slot even if the provider fails. Limits persist in the database and are checked before contacting the AI provider.

Email verification, password recovery, and Google sign-in are not implemented. Signup is public, and all users share the server's configured AI provider. The [deployment guide](DEPLOYMENT.md) covers HTTPS, Secure `__Host-` cookies, trusted host/origin checks, and persistent storage.

## Tests

From the project root:

```sh
PYTHONPATH=backend backend/.venv/bin/python -m unittest discover -s backend/tests -v
```

Tests use temporary account databases and mocked AI providers and make no live API calls. They cover registration, login, logout/revocation, expiry, password hashing, cookies, rate limits, cross-site rejection, stale account submissions, restart persistence, secret-free validation errors, provider-specific endpoints and credentials, environment configuration, streaming, context forwarding, upstream errors, malformed/interrupted streams, refusal text, and cancellation cleanup.

## Structure

```text
backend/
  .env.example       Server configuration template
  requirements.txt   Pinned Python dependencies
  app/
    main.py          FastAPI routes and HTTP client lifecycle
    config.py        Environment configuration
    auth.py          SQLite accounts, password hashing, and cookie sessions
    chat.py          Validation and provider streaming
    static/          Chat interface, styles, and JavaScript
  tests/
    test_chat.py     Backend integration tests
```

Virtual environments, Python caches, and secret `.env` files are excluded by `.gitignore`. Dependencies are installed from `requirements.txt`.

# Deploy AndyAI on Render with Neon

The included `render.yaml` creates a **free** Docker web service. Accounts and sessions use an external PostgreSQL database so they survive restarts and deployments. Local development continues to use SQLite when `DATABASE_URL` is unset.

## 1. Create the account database

1. Sign in to [Neon](https://console.neon.tech/) and create a project on its **Free** plan. A Frankfurt region keeps it near this Render service.
2. Open **Connect**, select the database, and copy the PostgreSQL connection string. Prefer the pooled connection. Keep its supplied TLS settings, including `sslmode=require`.
3. Keep the connection string private. It contains a database password and belongs in Render's secret environment settings, not GitHub or a chat message.

Neon's [Free plan](https://neon.com/pricing) has usage/storage limits. Render's [free web services](https://render.com/docs/free) sleep after inactivity and use an ephemeral filesystem. Render's free PostgreSQL databases expire after 30 days, which is why this setup uses Neon.

## 2. Deploy the GitHub repository

Push this version of `Andrew628-ops/andyai` to GitHub, then:

1. Sign in to [Render](https://dashboard.render.com/) with GitHub.
2. Choose **New → Blueprint**, select the `andyai` repository and the `main` branch, and use the root `render.yaml`.
3. Enter the two requested secrets: `GROQ_API_KEY` and `DATABASE_URL` (from Neon).
4. Review that the web service plan is **Free**, then create the deployment.
5. Wait for **Live** and open the service's HTTPS URL. Create an account and try a short chat.

All other required settings are in the Blueprint. Render automatically supplies `RENDER_EXTERNAL_URL`, which the app uses to validate the public host and request origin. The server listens on Render's `PORT`. One server serves both the frontend and backend; no separate frontend deployment is needed.

GitHub Actions runs the account/streaming tests against SQLite and PostgreSQL, builds the Docker image, and starts it with production settings. After setup, Render deploys new commits only after these checks pass.

## 3. Verify the deployment

- `GET /health` should return `{"status":"healthy"}`.
- Sign up, refresh, log out, and log back in.
- Redeploy once, then log in to the same account to verify the database persists.
- Try a chat. A successful deployment alone does not verify Groq model access or quota.

The app refuses to start in production without a PostgreSQL `DATABASE_URL`, secure cookies, and an HTTPS public origin. A database connection failure also prevents startup rather than falling back to an empty SQLite database.

## Accounts, chats, and limits

The hosted database starts with no accounts. This setup does not upload your local accounts, sessions, chats, or `.env` file. Local SQLite accounts are preserved on your computer. Create your hosted account on the new URL.

Chats remain in the browser, keyed by account and origin. Chats on `127.0.0.1` will not automatically appear on the hosted domain; export conversations you want to keep before switching. Accounts persist in PostgreSQL, but chats do not sync between devices.

Each account can attempt up to **5 chat requests per minute** and **30 per UTC day**. The entire app can attempt **250 per UTC day**. Adjust `CHAT_DAILY_LIMIT` and `CHAT_GLOBAL_DAILY_LIMIT` in Render as needed. These count accepted requests, including failed provider attempts, and do not represent exact token/cost limits. Groq's own limits still apply. Login/signup also have rate limits. Signup is public; email verification and password recovery are not included in this version.

## Custom domain or another Docker host

For a custom domain, configure it and HTTPS on the host, then set `PUBLIC_ORIGIN=https://your-domain.example` and redeploy. Only that host will be accepted. Render's default URL will no longer be the app's accepted public host.

Another Docker host needs the same secrets, `APP_ENV=production`, `AUTH_COOKIE_SECURE=true`, and an explicit HTTPS `PUBLIC_ORIGIN`. Set `FORWARDED_ALLOW_IPS` to the trusted reverse proxy addresses. The Blueprint's `*` assumes Render's managed ingress is the only way to reach the app; do not copy that trust setting onto a directly exposed server.

Build with `docker build -t andyai .` and run with the environment settings supplied by your host. The image runs as a non-root user and includes only application source and dependencies. `.env`, local databases, Git history, tests, and the virtual environment are excluded from the image.

To test a PostgreSQL connection locally, use a disposable database and set `ANDYAI_TEST_DATABASE_URL` before running the test suite. The PostgreSQL integration tests create and remove their own isolated schema; they do not modify the app's public tables.



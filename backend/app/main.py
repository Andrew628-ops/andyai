from contextlib import asynccontextmanager
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .chat import ChatRequest, stream_reply
from .config import Settings
from .auth import AuthStore, current_user, router as auth_router, same_origin

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.auth.initialize()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60, connect=10), transport=transport
        ) as client:
            app.state.ai_client = client
            yield

    app = FastAPI(
        title="AndyAI API",
        description="AndyAI conversational assistant",
        version="0.3.0",
        lifespan=lifespan,
    )
    app.state.auth = AuthStore(settings.database_path, settings.database_url)
    app.state.public_origin = settings.public_origin
    app.state.secure_cookies = settings.secure_cookies
    app.state.session_cookie = "__Host-andyai_session" if settings.secure_cookies else "andyai_session"
    app.include_router(auth_router)
    if settings.public_origin:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[urlsplit(settings.public_origin).hostname], www_redirect=False)

    async def database_unavailable(request: Request, exc):
        return JSONResponse(status_code=503, content={"detail": "The account database is temporarily unavailable. Please try again."})

    app.add_exception_handler(sqlite3.OperationalError, database_unavailable)
    app.add_exception_handler(psycopg.OperationalError, database_unavailable)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default error includes the submitted input (including passwords).
        errors = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/auth"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api")
    async def api_info():
        return {"name": "AndyAI", "version": "0.3.0", "status": "running"}

    @app.get("/health")
    async def health():
        return {"status": "healthy"}

    @app.get("/api/config")
    async def public_config():
        return {
            "configured": bool(settings.api_key),
            "provider": settings.provider,
            "model": settings.model,
        }

    @app.post("/chat", response_class=StreamingResponse, dependencies=[Depends(same_origin)])
    async def chat(request: ChatRequest, user=Depends(current_user)):
        if not settings.api_key:
            raise HTTPException(
                status_code=503,
                detail=f"Add {settings.api_key_env} to backend/.env and restart the server to enable replies.",
            )
        await run_in_threadpool(app.state.auth.reserve_chat, user["id"],
                                settings.chat_daily_limit, settings.chat_global_daily_limit)
        return StreamingResponse(
            stream_reply(app.state.ai_client, settings, request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()

"""A general-purpose assistant: a small local chat app over any OpenAI-compatible model."""
import logging
import os
from datetime import date
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .llm import LLMConfig, LLMError, build_system, complete

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("assistant")
CSP = "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
MAX_CONVERSATION_CHARS = 60000


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    history: List[Turn] = Field(default_factory=list, max_length=30)


def create_app(cfg: Optional[LLMConfig] = None, transport=None, allowed_hosts=None, today=date.today) -> FastAPI:
    cfg = cfg or LLMConfig.from_env()
    hosts = allowed_hosts or os.environ.get("ASSISTANT_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    app = FastAPI(title="Assistant")
    # Refuses requests whose Host is not this computer: stops DNS-rebinding pages from reaching a local app that holds a key.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[h.strip() for h in hosts if h.strip()])

    @app.middleware("http")
    async def security_headers(request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    def same_origin_only(request: Request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "cross-origin requests are not allowed")

    @app.get("/api/status")
    def status():
        problems = cfg.problems()
        return {"enabled": not problems, "problems": problems, "model": cfg.model, "provider": cfg.host}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, request: Request):
        same_origin_only(request)
        problems = cfg.problems()
        if problems:
            raise HTTPException(503, "The assistant is not configured: " + "; ".join(problems))
        if not req.message.strip():
            raise HTTPException(422, "message is empty")
        if len(req.message) + sum(len(t.content) for t in req.history) > MAX_CONVERSATION_CHARS:
            raise HTTPException(422, "This conversation is too long. Start a new chat.")
        messages = [{"role": t.role, "content": t.content} for t in req.history] + [{"role": "user", "content": req.message}]
        try:
            return {"reply": await complete(cfg, messages, system=build_system(cfg, today()), transport=transport)}
        except LLMError as exc:
            raise HTTPException(502, str(exc)) from None
        except Exception:                                  # never leak internals (or keys) to the page
            log.exception("chat failed")
            raise HTTPException(500, "Unexpected error in the assistant") from None

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
"""BulwarkMCP monitor: loads gateway events into SQLite and serves a dashboard."""
import logging
import os
import threading
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .ingest import Tailer

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("bulwark.monitor")

# Everything is served from this origin; no inline script or style is allowed.
CSP = "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


def create_app(log_path=None, db_path=None, poll: float = 0.5) -> FastAPI:
    log_path = log_path or os.environ.get("BULWARK_EVENT_LOG", "../events.jsonl")
    db_path = db_path or os.environ.get("MONITOR_DB", "monitor.db")
    tailer = Tailer(log_path, db_path, poll)

    @asynccontextmanager
    async def lifespan(_app):
        db.init(db_path)
        stop = threading.Event()
        thread = threading.Thread(target=tailer.run_forever, args=(stop,), daemon=True, name="tailer")
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=3)

    app = FastAPI(title="BulwarkMCP Monitor", lifespan=lifespan)

    @app.middleware("http")
    async def security_headers(request, call_next):
        resp = await call_next(request)
        # Events contain strings chosen by clients (tool names, ...). The pages render them as text
        # only, and this policy blocks inline/remote script as a second layer.
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    # ---------- monitoring API ----------

    @app.get("/api/health")
    def health():
        with closing(db.connect(db_path)) as conn:
            return {"log_path": tailer.log_path, "log_exists": os.path.exists(tailer.log_path),
                    **db.count_and_last(conn), "ingest": dict(tailer.stats)}

    @app.get("/api/summary")
    def summary(minutes: int = Query(60, ge=1, le=1440)):
        with closing(db.connect(db_path)) as conn:
            return {"window_minutes": minutes, **db.summary(conn, time.time() - minutes * 60)}

    @app.get("/api/events")
    def events(limit: int = Query(100, ge=1, le=500), decision: Optional[str] = None,
               client: Optional[str] = None, tool: Optional[str] = None, interventions: bool = False):
        with closing(db.connect(db_path)) as conn:
            return {"events": db.recent_events(conn, limit, decision, client, tool, interventions)}

    # ---------- pages ----------

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
"""FastAPI application entrypoint, error handlers, CORS, and static mounts."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import APP_NAME, APP_VERSION, FRONTEND_DIR, UPLOAD_DIR
from backend.db import Item, SessionLocal, init_db
from backend.routers import items, matches, system


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure upload directory exists, create tables, and auto-seed if database is empty."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    if os.getenv("AUTO_SEED", "1") == "1" and "PYTEST_CURRENT_TEST" not in os.environ:
        db = SessionLocal()
        try:
            is_empty = db.query(Item).count() == 0
        finally:
            db.close()
        if is_empty:
            from scripts.seed import seed_database
            seed_database(reset=False)
    yield


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="AI-powered campus Lost & Found multi-agent verification and recovery platform.",
    lifespan=lifespan,
)

# Restrict CORS to same origin (local server origins only, no wildcard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    """Normalize HTTP errors into consistent {error, detail} JSON."""
    error_names = {
        400: "bad_request",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        413: "payload_too_large",
        422: "validation_error",
        429: "rate_limit_exceeded",
    }
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": error_names.get(exc.status_code, "http_error"),
            "detail": str(exc.detail),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    """Normalize Pydantic/FastAPI validation errors into consistent {error, detail} JSON."""
    return JSONResponse(
        status_code=422,
        content={
            "error": "validation_error",
            "detail": "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', []))}: {err.get('msg', '')}"
                for err in exc.errors()
            ),
        },
    )


# Include API routers
app.include_router(items.router)
app.include_router(matches.router)
app.include_router(system.router)

# Ensure directories exist before mounting
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    """Serve the single-page frontend dashboard."""
    index_path = FRONTEND_DIR / "index.html"
    if index_path.is_file():
        return FileResponse(str(index_path))
    return JSONResponse({"status": "ok", "message": "Frontend not found; API available at /docs."})

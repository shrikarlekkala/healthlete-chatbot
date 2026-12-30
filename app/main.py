"""
main.py — FastAPI application entry point
===========================================
Migrated from the original fast.py
"""

import os
from contextlib import asynccontextmanager
import sys

import anyio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.logging_config import (
    RequestLogMiddleware,
    is_debug,
    key_fingerprint,
    setup_logging,
)

setup_logging()

import logging

from app.core.config import (
    ALLOWED_ORIGINS,
    ASSISTANT_API_KEY,
    CHAT_API_KEY,
    THREAD_POOL_LIMIT,
)
from app.core.database import init_db_pool, close_db_pool
from app.core.middleware import GzipDecompressionMiddleware
from app.api.v1.router import api_router

# UTF-8 stdout configuration for Windows terminals
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Scale default worker thread capacity for high-concurrency requests
    try:
        anyio.to_thread.current_default_thread_limiter().total_tokens = THREAD_POOL_LIMIT
    except Exception:
        pass

    logging.getLogger("healthlete.startup").info(
        "HealthLete IQ started: CHAT_API_KEY %s, ASSISTANT_API_KEY %s",
        key_fingerprint(CHAT_API_KEY),
        key_fingerprint(ASSISTANT_API_KEY),
    )
    # Initialize connection pool on startup
    init_db_pool()
    yield
    # Close connection pool gracefully on shutdown
    close_db_pool()


TAGS_METADATA = [
    {
        "name": "System",
        "description": "System health, service availability, and diagnostics.",
    },
    {
        "name": "Athlete Ingestion",
        "description": "Athlete profile ingestion, normalization, and vector embedding indexing.",
    },
    {
        "name": "Athlete Analytics",
        "description": "Conversational intelligence, audience evaluation, and commercial fit analysis.",
    },
    {
        "name": "Athlete Management",
        "description": "Lifecycle management and administrative operations for athlete profiles.",
    },
]

# API docs (/docs, /redoc, /openapi.json) are off unless ENABLE_API_DOCS=true,
# so the full API isn't browsable on public servers.
_DOCS_ENABLED = os.getenv("ENABLE_API_DOCS", "false").strip().lower() == "true"

app = FastAPI(
    title="HealthLete IQ API",
    description="Enterprise Sports Intelligence & Athlete Marketing Analytics API.",
    version="1.0.0",
    openapi_tags=TAGS_METADATA,
    lifespan=lifespan,
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    # Never allow credentials together with "any origin".
    allow_credentials="*" not in ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GzipDecompressionMiddleware)
# Only with DEBUG=true. Added last so it wraps everything and logs every
# request, rejected ones too.
if is_debug():
    app.add_middleware(RequestLogMiddleware)

# Include all API v1 endpoints
app.include_router(api_router)

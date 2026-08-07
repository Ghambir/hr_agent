from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import init_db
from app.routers import (
    approvals,
    auth,
    candidate_interview,
    candidates,
    console,
    interviews,
    jobs,
)

logging.basicConfig(
    level=logging.INFO,
    format='{"level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
)
logger = logging.getLogger("hireagent")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # In production, Alembic migrations run in the deploy pipeline instead.
    init_db()
    logger.info("startup complete")
    yield
    logger.info("shutdown complete")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="AI hiring agent with human-in-the-loop approval.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(jobs.router)
    app.include_router(candidates.router)
    app.include_router(approvals.router)
    app.include_router(interviews.router)
    app.include_router(candidate_interview.router)
    app.include_router(console.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "environment": settings.environment}

    return app


app = create_app()

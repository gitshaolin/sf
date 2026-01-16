"""FastAPI server for the market API."""

import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router
from src.persistence.database import init_db, get_db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator:
    """Manage application lifecycle."""
    # Startup
    db_url = os.getenv("DATABASE_URL", "postgresql://market:market@localhost:5432/market")
    db = init_db(url=db_url)
    db.create_tables()
    yield
    # Shutdown
    await db.close()


def create_app(
    title: str = "Agent Market Economy API",
    version: str = "1.0.0",
    cors_origins: list[str] | None = None,
) -> FastAPI:
    """Create the FastAPI application."""
    app = FastAPI(
        title=title,
        version=version,
        description="REST API for the Agent Market Economy",
        lifespan=lifespan,
    )

    # Add CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include routers
    app.include_router(router, prefix="/api/v1")

    @app.get("/health")
    async def health_check():
        return {"status": "healthy", "version": version}

    return app


# Default app instance
app = create_app()

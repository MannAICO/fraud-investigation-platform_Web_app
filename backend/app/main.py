"""FastAPI application: REST API plus the built React frontend."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import __version__
from .agents.graph import setup_checkpointer
from . import mcp_server
from .api.routers import accounts, casework, mcp_keys, portal, rules
from .api.routers.core import router
from .config import settings
from .db.session import engine

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_checkpointer()   # idempotent; must run before requests (see graph.setup_checkpointer)
    async with mcp_server.mcp.session_manager.run():   # the MCP endpoint at /mcp
        yield


app = FastAPI(title="Financial Dispute & Fraud Investigation Platform", version=__version__, lifespan=lifespan,
              description="AI-assisted dispute and fraud investigation with ML scoring, policy RAG, LangGraph agents, "
                          "cited reports, human approval and a tamper-evident audit trail. All data is synthetic.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)
app.include_router(accounts.router)
app.include_router(casework.router)
app.include_router(portal.router)
app.include_router(rules.router)
app.include_router(mcp_keys.router)
app.add_route("/mcp", mcp_server.endpoint, methods=["GET", "POST", "DELETE"], include_in_schema=False)


@app.get("/health")
def health() -> dict:
    with engine.connect() as c:
        c.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__, "llm_mode": settings.llm_mode, "demo_mode": settings.demo_mode}


if (STATIC / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        f = STATIC / path
        return FileResponse(f if path and f.is_file() else STATIC / "index.html")

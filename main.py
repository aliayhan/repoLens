import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.connection import close_pool, get_pool
from app.db.migrate import run_migrations
from app.api.routes import router
from app.mcp.server import mcp

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up — running migrations")
    await run_migrations()
    await get_pool()
    logger.info("Ready")
    yield
    logger.info("Shutting down")
    await close_pool()


app = FastAPI(
    title="repoLens — Semantic Context Server",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(router)

# Mount MCP server at /mcp (SSE transport)
# Clients connect to GET /mcp/sse and POST /mcp/messages/
app.mount("/mcp", mcp.sse_app())

import logging
from psycopg_pool import AsyncConnectionPool
from pgvector.psycopg import register_vector_async
from app.config import settings

logger = logging.getLogger(__name__)

_pool: AsyncConnectionPool | None = None


async def get_pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            settings.database_url,
            min_size=2,
            max_size=10,
            open=False,
        )
        await _pool.open()
        logger.info("DB pool initialised")
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
        logger.info("DB pool closed")

"""Run schema migrations. Safe to run multiple times (IF NOT EXISTS everywhere)."""
import asyncio
import logging
from pathlib import Path
import psycopg
from app.config import settings

logger = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


async def run_migrations() -> None:
    sql = SCHEMA_FILE.read_text()
    # Use a direct connection (no pool, no vector registration) so we can
    # create the extension before the pool's vector type registration happens.
    async with await psycopg.AsyncConnection.connect(settings.database_url, autocommit=True) as conn:
        await conn.execute(sql)
    logger.info("Migrations applied")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_migrations())

"""Standalone build runner — runs the full pipeline without starting the web server."""
import asyncio
import faulthandler
import logging
import sys
faulthandler.enable()  # dump traceback on SIGSEGV / SIGBUS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    stream=sys.stderr,
)

from app.db.migrate import run_migrations
from app.db.connection import get_pool, close_pool
from app.build.pipeline import run_build

async def main():
    await run_migrations()
    await get_pool()
    stats = await run_build(skip_building_document_chunks = True, skip_building_source_code = True)
    print("\n=== BUILD COMPLETE ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    await close_pool()

asyncio.run(main())

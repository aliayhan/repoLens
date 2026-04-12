"""
Shared fixtures for integration tests.

Integration tests connect directly to the Postgres database and verify the
build pipeline's output — without going through the API or MCP layer.

Prerequisites (same as e2e):
  1. Docker Compose running:  docker compose up -d
  2. Build completed:         bash .localdev/build_testbed.sh

No web server needed — these tests bypass it entirely.
"""
import os

import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv()

_DEFAULT_DB_URL = "postgresql://rcp:rcp@localhost:5432/rcp"
_MIN_ARTIFACT_COUNT = 10


# ---------------------------------------------------------------------------
# DB connection
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def db() -> psycopg.Connection:
    """Session-scoped synchronous Postgres connection. Fails hard if DB is unreachable."""
    url = os.getenv("DATABASE_URL", _DEFAULT_DB_URL)
    try:
        conn = psycopg.connect(url)
    except Exception as exc:
        pytest.fail(
            f"\n\nCannot connect to the database: {exc}\n"
            "Start it with:\n"
            "  docker compose up -d\n"
        )
    yield conn
    conn.close()


# ---------------------------------------------------------------------------
# Build verification
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def verify_build(db: psycopg.Connection) -> None:
    """Fails hard if the paperless-ngx testbed has not been ingested."""
    row = db.execute(
        "SELECT 1 FROM artifacts WHERE artifact_type = 'REPO_SUMMARY'"
    ).fetchone()
    if row is None:
        pytest.fail(
            "\n\nTestbed not ingested: no REPO_SUMMARY artifact found.\n"
            "Build the RAG first:\n"
            "  bash .localdev/build_testbed.sh\n"
        )
    count = db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
    if count < _MIN_ARTIFACT_COUNT:
        pytest.fail(
            f"\n\nIncomplete build: only {count} artifact(s) in DB "
            f"(expected at least {_MIN_ARTIFACT_COUNT}).\n"
            "Re-run the build:\n"
            "  bash .localdev/build_testbed.sh\n"
        )


# ---------------------------------------------------------------------------
# Convenience data fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def all_artifacts(db: psycopg.Connection, verify_build) -> list[dict]:
    """All artifacts as dicts, loaded once for the session."""
    rows = db.execute(
        """
        SELECT artifact_id, artifact_type, title, summary,
               provenance_class, confidence, evidence_links, tags, raw_json
        FROM artifacts
        ORDER BY artifact_id
        """
    ).fetchall()
    cols = ["artifact_id", "artifact_type", "title", "summary",
            "provenance_class", "confidence", "evidence_links", "tags", "raw_json"]
    return [dict(zip(cols, row)) for row in rows]

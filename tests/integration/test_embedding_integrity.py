"""
Integration tests — Embedding integrity

Verifies that the vector embeddings produced during the build are complete
and dimensionally correct.

Why this catches model swaps
-----------------------------
text-embedding-3-small  → 1536 dimensions  (current)
text-embedding-3-large  → 3072 dimensions
text-embedding-ada-002  → 1536 dimensions

If the embedding model is changed without updating the schema (which declares
vector(1536)), pgvector will reject inserts — but if the schema is also changed,
the dimension checks here will flag the mismatch against the expected value.

Similarly, if the build pipeline changes and forgets to embed some artifacts,
the coverage tests will catch it.
"""
import os

import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv()

# Expected embedding dimension — matches schema vector(1536) and
# OPENAI_EMBEDDING_DIMENSIONS in .env
EXPECTED_DIMS = int(os.getenv("OPENAI_EMBEDDING_DIMENSIONS", 1536))


# ---------------------------------------------------------------------------
# Artifact embedding coverage
# ---------------------------------------------------------------------------

def test_every_artifact_has_an_embedding(db: psycopg.Connection, verify_build):
    """Every artifact must have exactly one embedding vector."""
    rows = db.execute(
        """
        SELECT a.artifact_id
        FROM artifacts a
        LEFT JOIN artifact_embeddings ae ON a.artifact_id = ae.artifact_id
        WHERE ae.artifact_id IS NULL
        """
    ).fetchall()
    missing = [r[0] for r in rows]
    assert not missing, (
        f"Artifacts with no embedding: {missing}\n"
        "The build pipeline failed to embed these artifacts."
    )


def test_no_artifact_has_null_embedding_vector(db: psycopg.Connection, verify_build):
    """Embedding rows must not have a NULL vector (insert succeeded but vector missing)."""
    rows = db.execute(
        "SELECT artifact_id FROM artifact_embeddings WHERE embedding IS NULL"
    ).fetchall()
    bad = [r[0] for r in rows]
    assert not bad, f"Artifact embedding rows with NULL vector: {bad}"


def test_artifact_embedding_dimensions(db: psycopg.Connection, verify_build):
    """
    All embedding vectors must match the expected dimension.
    A mismatch means the embedding model was changed without updating the schema
    or config — a build correctness regression.
    """
    rows = db.execute(
        "SELECT artifact_id, vector_dims(embedding) AS dims FROM artifact_embeddings"
    ).fetchall()
    wrong = [
        (r[0], r[1]) for r in rows if r[1] != EXPECTED_DIMS
    ]
    assert not wrong, (
        f"Artifact embeddings with wrong dimension (expected {EXPECTED_DIMS}):\n"
        + "\n".join(f"  {aid}: {dims} dims" for aid, dims in wrong)
    )


def test_no_duplicate_artifact_embeddings(db: psycopg.Connection, verify_build):
    """Each artifact_id should appear at most once in artifact_embeddings."""
    rows = db.execute(
        """
        SELECT artifact_id, COUNT(*) as cnt
        FROM artifact_embeddings
        GROUP BY artifact_id
        HAVING COUNT(*) > 1
        """
    ).fetchall()
    dupes = [(r[0], r[1]) for r in rows]
    assert not dupes, (
        f"Artifact IDs with multiple embedding rows: {dupes}\n"
        "The build may have run multiple times without clearing the table."
    )


# ---------------------------------------------------------------------------
# Evidence chunk embedding coverage
# ---------------------------------------------------------------------------

def test_evidence_chunks_have_embeddings(db: psycopg.Connection, verify_build):
    """All evidence chunks ingested during the build must have embeddings."""
    rows = db.execute(
        "SELECT COUNT(*) FROM evidence_chunks WHERE embedding IS NULL"
    ).fetchone()
    null_count = rows[0]
    assert null_count == 0, (
        f"{null_count} evidence chunk(s) have NULL embeddings. "
        "The build pipeline may have failed partway through embedding."
    )


def test_evidence_chunk_embedding_dimensions(db: psycopg.Connection, verify_build):
    """Evidence chunk vectors must match the expected dimension."""
    rows = db.execute(
        """
        SELECT id, vector_dims(embedding) AS dims
        FROM evidence_chunks
        WHERE embedding IS NOT NULL
        LIMIT 100
        """
    ).fetchall()
    wrong = [(str(r[0]), r[1]) for r in rows if r[1] != EXPECTED_DIMS]
    assert not wrong, (
        f"Evidence chunks with wrong embedding dimension (expected {EXPECTED_DIMS}):\n"
        + "\n".join(f"  {cid}: {dims} dims" for cid, dims in wrong)
    )


def test_evidence_chunks_exist(db: psycopg.Connection, verify_build):
    """There must be evidence chunks — if none exist the ingestion step failed entirely."""
    count = db.execute("SELECT COUNT(*) FROM evidence_chunks").fetchone()[0]
    assert count >= 10, (
        f"Only {count} evidence chunk(s) in DB — expected at least 10. "
        "The ingestion step may not have run."
    )

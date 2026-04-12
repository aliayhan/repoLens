#!/usr/bin/env bash
# build_testbed.sh
# Builds the RAG knowledge base from the paperless-ngx testbed.
# Run this once before executing e2e tests.
#
# Usage:
#   bash .localdev/build_testbed.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# ── 1. Check .env ────────────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
  echo ""
  echo "ERROR: .env file not found at project root."
  echo "Create one with at minimum:"
  echo ""
  echo "  OPENAI_API_KEY=sk-..."
  echo ""
  exit 1
fi

# ── 2. Check Docker ──────────────────────────────────────────────────────────
if ! docker info > /dev/null 2>&1; then
  echo ""
  echo "ERROR: Docker is not running. Start Docker Desktop and retry."
  echo ""
  exit 1
fi

# ── 3. Start Postgres (idempotent) ───────────────────────────────────────────
echo ""
echo "==> Starting rcp-postgres (docker compose up -d)..."
docker compose up -d

# Wait for Postgres to be healthy (up to 30 s)
echo "==> Waiting for Postgres to be healthy..."
for i in $(seq 1 30); do
  if docker inspect --format='{{.State.Health.Status}}' rcp-postgres 2>/dev/null | grep -q "healthy"; then
    break
  fi
  if [ "$i" -eq 30 ]; then
    echo "ERROR: rcp-postgres did not become healthy within 30 seconds."
    exit 1
  fi
  sleep 1
done
echo "    Postgres is healthy."

# ── 4. Run the build pipeline ────────────────────────────────────────────────
echo ""
echo "==> Running build pipeline against tests/testbed/paperless-ngx/..."
echo "    (This calls OpenAI embeddings + chat completions — API costs apply)"
echo ""
uv run python run_build.py

# ── 5. Done ──────────────────────────────────────────────────────────────────
echo ""
echo "==> Build complete. You can now run the e2e tests:"
echo ""
echo "    uv run uvicorn main:app --host 0.0.0.0 --port 8000 &"
echo "    uv run pytest tests/e2e/ -m 'not llm_cost'    # fast, no API calls"
echo "    uv run pytest tests/e2e/                       # full suite"
echo ""
echo "    See tests/HOWTOTEST.md for details."
echo ""

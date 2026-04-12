# How to Run the E2E Tests

E2E tests validate the full pipeline from the outside: they hit the live REST API
and MCP SSE endpoint and verify that the RAG returns correct, high-quality answers.

Most tests query by human language and concept (no hardcoded artifact IDs) and run
against any build. **One file is an exception** — see the section below.

---

## Prerequisites

| What | Notes |
|---|---|
| Docker Desktop running | Needed for Postgres |
| `uv` package manager | https://docs.astral.sh/uv/ |
| OpenAI API key | Only required for `--full_e2e` (semantic eval tests) |

For the fast suite, no OpenAI API key is needed.

Create `.env` at the project root (only needed for `--full_e2e`):

```
OPENAI_API_KEY=sk-...
```

---

## Step 1 — Start Postgres

```bash
docker compose up -d
```

Wait for healthy:

```bash
docker inspect --format='{{.State.Health.Status}}' rcp-postgres
# → healthy
```

---

## Step 2 — Build or restore the testbed

**Option A — restore from frozen backup (no API key, fast)**

```bash
gunzip -c tests/testruns/2026-04-12_full-rebuild/db_backup.sql.gz \
  | docker exec -i rcp-postgres psql -U rcp -d rcp
```

**Option B — fresh build (requires OpenAI API key)**

```bash
bash .localdev/build_testbed.sh
```

This ingests `tests/testbed/paperless-ngx/` and produces ~15 artifacts.

---

## Step 3 — Start the server

```bash
uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

Leave it running in a separate terminal. Tests do not start or stop the server —
if it is not running when tests begin, they fail immediately with a clear message.

---

## Step 4 — Run the tests

```bash
# Fast — no LLM calls (~2 seconds)
bash .localdev/run_tests.sh

# Full — includes semantic evaluation with LLM (@llm_cost tests)
bash .localdev/run_tests.sh --full_e2e
```

Each run saves a log to `tests/testruns/<timestamp>/`.

---

## Run specific subsets directly with pytest

```bash
# Only list_repository_artifacts tests
uv run pytest tests/e2e/list_repository_artifacts/ -v

# Only MCP protocol tests
uv run pytest tests/e2e/ -k "test_mcp" -m "not llm_cost" -v

# Only the offline benchmark evaluation
uv run pytest tests/e2e/complex_flow_evaluation/ -v

# Single test file
uv run pytest tests/e2e/get_repository_artifact/test_mcp.py -v
```

---

## After a rebuild — updating hardcoded IDs

> **For Claude:** This section is the authoritative process to follow whenever a
> rebuild has been done and artifact IDs have changed. Only one file in the E2E
> suite needs manual edits — all others use dynamic lookup.

### Why most E2E tests are rebuild-safe

The majority of E2E tests resolve artifacts dynamically at runtime:
- `list_repository_artifacts/` tests filter by type (`FEATURE`, `ARCHITECTURE`, `FLOW`) — no IDs
- `get_repository_artifact/test_api.py` selects the best artifact by concept coverage — no IDs
- `query_repository_context/` tests use natural language — no IDs
- `complex_flow_evaluation/` uses natural language + semantic scoring — no IDs

### The one file with hardcoded IDs

#### `tests/e2e/get_repository_artifact/test_mcp.py`

Contains two module-level constants at the top of the file:

```python
_KNOWN_ARTIFACT_ID = "paperless-ngx_repo_summary"   # ← REPO_SUMMARY slug
_FEATURE_ARTIFACT_ID = "email-processing-document-import"  # ← any stable FEATURE slug
```

**`_KNOWN_ARTIFACT_ID`** must be the REPO_SUMMARY artifact ID. Get it from the DB:

```bash
docker exec rcp-postgres psql -U rcp -d rcp \
  -c "SELECT artifact_id FROM artifacts WHERE artifact_type = 'REPO_SUMMARY';"
```

The REPO_SUMMARY ID is typically stable across builds (derived from the repo name),
but verify after any rebuild.

**`_FEATURE_ARTIFACT_ID`** can be any FEATURE artifact that is reliably produced
by the planner. `email-processing-document-import` is a good anchor — email import
is a core paperless-ngx feature that the planner consistently plans for. If it
disappears from a build, pick another stable FEATURE ID:

```bash
docker exec rcp-postgres psql -U rcp -d rcp \
  -c "SELECT artifact_id FROM artifacts WHERE artifact_type = 'FEATURE' ORDER BY artifact_id;"
```

---

## Test structure

```
tests/e2e/
  conftest.py                    Shared fixtures: server lifecycle, HTTP client,
                                 build verification, BDD context dict
  expected/
    EXPECTED-ANSWER.md           Expert ground-truth for offline benchmark
  list_repository_artifacts/
    catalog.feature              BDD: catalog navigation, type filtering
    test_api.py                  REST: GET /artifacts             [no hardcoded IDs]
    test_mcp.py                  MCP: list_repository_artifacts   [no hardcoded IDs]
  get_repository_artifact/
    quality.feature              BDD: concept coverage, confidence, evidence links
    test_api.py                  REST: GET /artifacts/{id}        [no hardcoded IDs — dynamic lookup]
    test_mcp.py                  MCP: get_repository_artifact     [HARDCODED IDs — update after rebuild]
  query_repository_context/
    query.feature                BDD: natural language queries  (@llm_cost)
    test_api.py                  REST: POST /query               [no hardcoded IDs]
    test_mcp.py                  MCP: query_repository_context   [no hardcoded IDs]
  complex_flow_evaluation/
    complex_flow.feature         BDD: offline benchmark  (@llm_cost)
    test_offline_benchmark.py    Semantic similarity + LLM-as-judge evaluation
                                                                  [no hardcoded IDs]
```

---

## Fail-fast behaviour

If Postgres is unreachable or the testbed has not been ingested, tests fail
immediately with a clear message — no silent skips:

```
FAILED — Incomplete build: only 0 artifact(s) found (expected at least 10).
         Re-run: bash .localdev/build_testbed.sh
```

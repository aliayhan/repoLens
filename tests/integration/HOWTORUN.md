# How to Run the Integration Tests

Integration tests connect directly to Postgres and assert precise facts about a
specific build: artifact classifications, confidence values, evidence link counts,
embedding dimensions. They are **intentionally brittle** — that is the point.

**These tests require a frozen DB snapshot. They are not designed to run against
a freshly built database.**

---

## Why a frozen DB is required

Artifact IDs in repoLens are LLM-generated slugs derived from the artifact title.
Because the LLM decides both the title and content of each artifact, IDs change
between builds even for the same source repository. For example:

| Build A | Build B |
|---|---|
| `multi-user-permissions-feature` | `multi-user-permissions-system` |
| `task-processor-architecture` | `task-processor-celery` |

The integration tests pin against a specific snapshot where these IDs are known.
Running against a fresh build will fail on ID drift — not because the build is
wrong, but because the slugs changed. **This is expected behaviour.**

---

## Step 1 — Start Postgres clean

If Postgres is already running with a fresh build, wipe it first:

```bash
docker compose down -v
docker compose up -d
```

Wait for healthy:

```bash
docker inspect --format='{{.State.Health.Status}}' rcp-postgres
# → healthy
```

---

## Step 2 — Restore the frozen snapshot

The reference snapshot lives in `tests/testruns/2026-04-12_full-rebuild/`:

```bash
gunzip -c tests/testruns/2026-04-12_full-rebuild/db_backup.sql.gz \
  | docker exec -i rcp-postgres psql -U rcp -d rcp
```

This restores 15 artifacts, 695 evidence chunks (362 doc + 333 code), and
1536-dim embeddings. No OpenAI API key needed.

---

## Step 3 — Run the integration tests

```bash
bash .localdev/run_tests.sh --integration
```

The script prints a reminder about the frozen DB requirement before running.
Results are saved to `tests/testruns/<timestamp>/integration.log`.

---

## Run directly with pytest

```bash
# All integration tests
uv run pytest tests/integration/ -v

# Only metadata consistency checks
uv run pytest tests/integration/test_metadata_consistency.py -v

# Only classification checks
uv run pytest tests/integration/test_artifact_classification.py -v

# Only embedding integrity
uv run pytest tests/integration/test_embedding_integrity.py -v
```

---

## After a rebuild — updating the snapshot

> **For Claude:** This section is the authoritative process to follow whenever a
> rebuild has been done and the snapshot needs refreshing. The two files listed
> in "Files with hardcoded IDs" below are the only ones that need manual edits.

When a deliberate rebuild is done (new model, updated prompts, scanner fix, new
testbed version), artifact IDs will have drifted and the integration tests will
fail. The process to refresh:

### 1. Get the current artifact IDs from the live DB

```bash
docker exec rcp-postgres psql -U rcp -d rcp \
  -c "SELECT artifact_id, artifact_type, provenance_class, confidence, \
             jsonb_array_length(evidence_links) AS evidence_count \
      FROM artifacts \
      ORDER BY artifact_type, artifact_id;"
```

### 2. Files with hardcoded IDs — update these

There is exactly **one** file in the integration suite with hardcoded artifact IDs:

#### `tests/integration/test_artifact_classification.py`

Contains three `@pytest.mark.parametrize` blocks, each listing exact artifact IDs.
Replace every ID in each list with the IDs from the current build of the same type:

```python
# FEATURE block — replace with current FEATURE artifact IDs
@pytest.mark.parametrize("artifact_id", [
    "email-processing-document-import",      # ← update if slug changed
    "full-text-search-auto-completion",      # ← update if slug changed
    ...
])

# ARCHITECTURE block — replace with current ARCHITECTURE artifact IDs
@pytest.mark.parametrize("artifact_id", [
    "task-processor-celery",                 # ← update if slug changed
    "document-consumer-architecture",        # ← update if slug changed
    ...
])

# FLOW block — replace with current FLOW artifact IDs
@pytest.mark.parametrize("artifact_id,min_confidence", [
    ("document-consumption-processing-pipeline", 60),  # ← update if slug changed
    ...
])
```

**Rules when updating:**
- Keep one ID per artifact type for each semantic concept (email, search, permissions, etc.)
- If the new build has fewer artifacts of a type than the list length, remove entries rather than duplicating
- Do not lower confidence thresholds to make tests pass — if confidence dropped, that is signal
- The REPO_SUMMARY tests use `_get_by_type` (no hardcoded ID) — they never need updating

### 3. Take a new snapshot

```bash
docker exec rcp-postgres pg_dump -U rcp rcp | gzip \
  > tests/testruns/<new-run-folder>/db_backup.sql.gz
```

### 4. Update RESTORE.md and TESTRESULTS.md in the new run folder

In `RESTORE.md`, update the notes line:
- Artifact count
- Evidence chunk counts (doc + code breakdown)

In `TESTRESULTS.md`:
- Update the build output table (doc_chunks, code_chunks, artifacts_built)
- Replace the artifacts list with the output of the query above
- Update the DB snapshot file size and counts
- Mark the results summary as "pending" until the full suite is re-run

### 5. Verify

```bash
bash .localdev/run_tests.sh --integration
```

All tests must pass before committing the updated snapshot.

---

## Test structure

```
tests/integration/
  conftest.py                    DB connection, verify_build, all_artifacts fixture
  test_metadata_consistency.py   Required fields, enum validity, provenance ceilings,
                                 min artifact counts per type  [no hardcoded IDs]
  test_artifact_classification.py  Specific artifact IDs pinned to frozen snapshot
                                   [HARDCODED IDs — update after every rebuild]
  test_embedding_integrity.py    Every artifact has a 1536-dim embedding, no nulls,
                                 no duplicates, evidence chunk coverage  [no hardcoded IDs]
  HOWTORUN.md                    This file
```

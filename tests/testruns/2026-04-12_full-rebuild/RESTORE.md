# Restoring the Test Database

This folder contains a compressed pg_dump of the repoLens database after a
clean build against the `tests/testbed/paperless-ngx/` reference repository.

Using this backup skips the build pipeline entirely — no OpenAI API key or
API costs needed to run the integration and e2e test suites.

---

## Contents

| File | Description |
|---|---|
| `db_backup.sql.gz` | Compressed PostgreSQL dump (5.3 MB) |
| `TESTRESULTS.md` | Test results from the run this backup was taken from |
| `unit.log` | Unit test output (20/20 passed) |
| `integration.log` | Integration test output (53/53 passed) |
| `e2e_fast.log` | E2E fast suite output (31/31 passed, 18 deselected) |
| `e2e_full.log` | E2E full suite output (48/49 passed — 1 known failure) |

---

## Prerequisites

- Docker Desktop running
- `uv` package manager

No OpenAI API key needed to restore and run the fast test suite.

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

## Step 2 — Restore the backup

```bash
gunzip -c tests/testruns/2026-04-12_full-rebuild/db_backup.sql.gz \
  | docker exec -i rcp-postgres psql -U rcp -d rcp
```

---

## Step 3 — Run the tests

```bash
# Fast suite — no OpenAI calls needed
bash .localdev/run_tests.sh

# Full suite — requires OPENAI_API_KEY in .env
bash .localdev/run_tests.sh --full
```

---

## Notes

- The backup was taken after a fresh rebuild with the code evidence scanner bug fixed
- 15 artifacts (14 + REPO_SUMMARY), 695 evidence chunks (362 doc + 333 code), 1536-dim embeddings
- Restoring into a non-empty database will fail on duplicate key constraints —
  run `docker compose down -v && docker compose up -d` first to start clean

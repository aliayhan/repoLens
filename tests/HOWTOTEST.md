# How to Test repoLens

All test suites are run via a single script:

```bash
bash .localdev/run_tests.sh [mode]
```

Each run saves a timestamped log to `tests/testruns/<timestamp>/`.

---

## Modes

### Default — E2E fast (no LLM calls)

```bash
bash .localdev/run_tests.sh
```

Runs all E2E tests except those marked `@llm_cost`. Takes ~2 seconds.

**Prerequisites:** Postgres running + server running.

```bash
docker compose up -d
uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

---

### Unit tests

```bash
bash .localdev/run_tests.sh --unit
```

Pure mocking — no server, no database, no API key needed. Covers the scanner,
extractor, and other internal modules.

**Prerequisites:** none.

---

### Integration tests

```bash
bash .localdev/run_tests.sh --integration
```

Asserts exact artifact IDs, classifications, and confidence values against a
**frozen DB snapshot**. Will fail against a freshly built database due to
LLM-generated ID drift — this is expected.

**Prerequisites:** Postgres running + frozen snapshot restored.

```bash
docker compose up -d
gunzip -c tests/testruns/2026-04-12_full-rebuild/db_backup.sql.gz \
  | docker exec -i rcp-postgres psql -U rcp -d rcp
```

See `tests/integration/HOWTORUN.md` for full restore steps and ID update guidance.

---

### E2E full (includes LLM-cost tests)

```bash
bash .localdev/run_tests.sh --full_e2e
```

Runs the complete E2E suite including `@llm_cost` semantic evaluation tests.
Calls OpenAI — incurs API costs.

**Prerequisites:** Postgres running + server running + `OPENAI_API_KEY` in `.env`.

```bash
docker compose up -d
uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

---

### All suites

```bash
bash .localdev/run_tests.sh --all
```

Runs unit → integration → e2e_fast → e2e_full in sequence. Each suite writes
its own log file. Prints a pass/fail summary at the end.

**Prerequisites:** all of the above combined — frozen DB restored, server running,
`OPENAI_API_KEY` in `.env`.

**Output:**
```
tests/testruns/<timestamp>/unit.log
tests/testruns/<timestamp>/integration.log
tests/testruns/<timestamp>/e2e_fast.log
tests/testruns/<timestamp>/e2e_full.log
```

---

## Quick decision guide

| Situation | Command |
|---|---|
| I changed API or MCP code | `bash .localdev/run_tests.sh` |
| I changed internal logic (scanner, extractor) | `bash .localdev/run_tests.sh --unit` |
| I changed planner prompts or LLM config | `bash .localdev/run_tests.sh --full_e2e` |
| I restored the frozen DB | `bash .localdev/run_tests.sh --integration` |
| I want a full verification pass | `bash .localdev/run_tests.sh --all` |

---

## Deep-dive references

- [E2E tests — setup, structure, hardcoded IDs](e2e/HOWTORUN.md)
- [Integration tests — frozen DB, snapshot update process](integration/HOWTORUN.md)
- [Testing strategy and design rationale](TESTING.md)

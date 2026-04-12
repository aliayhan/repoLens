# Testing repoLens

repoLens has three distinct test tiers with different goals, different prerequisites,
and different expected lifetimes. Understanding the split is important before running
anything.

---

## Three-tier strategy

### Unit tests — fast regression net, no infrastructure

Located in `tests/unit/`.

These tests exercise internal modules in isolation using mocking — no Postgres,
no server, no API key. They run in under a second and are the first line of
defence against regressions in core logic.

**What is covered:**
- `code_evidence/scanner.py` — Python file discovery, skip-dir filtering, the
  `tests/`-in-path regression (the bug that caused all code evidence to be silently
  dropped when the repo root was nested under a `tests/` directory)
- `code_evidence/extractor.py` — chunk creation, embedding calls, DB insertion
  counts

**When to run:** after any change to internal modules, as a smoke-check before
running heavier suites.

**Prerequisites:** none.

```bash
bash .localdev/run_tests.sh --unit
```

---

### E2E tests — quality gates, always runnable

Located in `tests/e2e/`.

These tests exercise the full system from the outside — REST API and MCP protocol —
and verify that the RAG answers well. They query by human language and concept, not
by internal IDs. They are designed to run against any build, fresh or restored.

**When to run:** after any code change, after a rebuild, in CI.

**Prerequisites:** Postgres running (`docker compose up -d`) and the server running
(`uv run uvicorn main:app --host 0.0.0.0 --port 8000`). Tests do not manage
either — they fail fast with instructions if either is absent.

```bash
bash .localdev/run_tests.sh             # fast — no LLM calls
bash .localdev/run_tests.sh --full_e2e  # full — includes @llm_cost semantic eval
```

See `tests/e2e/HOWTORUN.md` for full setup instructions.

---

### Integration tests — regression snapshots, frozen DB required

Located in `tests/integration/`.

These tests connect directly to the Postgres database and assert precise facts about
a specific build: that a particular artifact was classified as FEATURE, that its
confidence was above 80, that it has at least one evidence link. They are
**intentionally brittle** — that brittleness is the point. If the LLM model or the
planner prompt changes, these tests detect the drift.

**Why these are not "normal" integration tests:**

Conventional integration tests own their data — they spin up an empty database, seed
it, assert, and tear it down. That is not possible here: the data under test *is* the
output of the LLM build pipeline. You cannot seed it artificially without re-running
the entire pipeline, which is expensive and non-deterministic. The snapshot is the
only practical anchor.

This makes them closer to **offline regression tests** than classic integration tests:
"did this specific build produce the expected outputs?" rather than "does this code
path behave correctly?" Neither mocking nor a fresh empty DB is meaningful for that
question.

Like the e2e suite, these tests do not own the lifecycle of the database. Postgres
must be running before the suite starts.

**Why they are hard to run across builds:**

Artifact IDs in repoLens are derived from LLM-generated titles. Because the LLM
decides both the title and the content of each artifact, IDs change between builds
even for the same source repository. The integration tests pin against a specific
frozen DB snapshot where those IDs are known and stable.

Running them against a freshly built DB will cause failures — not because the build
is wrong, but because the IDs have drifted. After a deliberate rebuild, the IDs in
the test file must be updated to match the new build before the snapshot is useful
again.

**When to run:** after restoring the frozen DB backup, or after a deliberate rebuild
where you intend to refresh the snapshot.

```bash
bash .localdev/run_tests.sh --integration
```

See `tests/integration/HOWTORUN.md` for restore steps and ID update guidance.

---

## Quick decision guide

| Situation | Command |
|---|---|
| I changed internal logic (scanner, extractor) | `bash .localdev/run_tests.sh --unit` |
| I changed API or MCP code | `bash .localdev/run_tests.sh` |
| I changed the planner/prompt | `bash .localdev/run_tests.sh --full_e2e` |
| I want to verify a fresh rebuild | `bash .localdev/run_tests.sh --full_e2e` |
| I restored the frozen DB | `bash .localdev/run_tests.sh --integration` |
| I rebuilt the DB and want new snapshot | restore → update IDs → `--integration` |
| I want a full verification pass | `bash .localdev/run_tests.sh --all` |

---

## Test output

Every run writes a timestamped log to `tests/testruns/`:

```
tests/testruns/2026-04-12_17-10-13/
  unit.log            ← --unit run
  e2e_fast.log        ← default run
  e2e_full.log        ← --full_e2e run
  integration.log     ← --integration run
```

`--all` produces all four files in a single timestamped folder.

Reference runs with frozen DB backups are committed under `tests/testruns/` and
serve as the authoritative source for the integration test IDs.

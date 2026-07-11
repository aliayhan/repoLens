# Features — repoLens v1

Technical reference for all implemented features as of 2026-04-12.

repoLens layers **typed, rated knowledge artifacts** on top of a raw codebase —
classified by type (FEATURE · ARCHITECTURE · FLOW · REPO_SUMMARY), grounded with
provenance and evidence links, and confidence-scored so consumers know how
well-evidenced each claim is. These artifacts are what the MCP tools and REST API
serve.

---

## MCP tools

Three tools exposed via Model Context Protocol (SSE transport at `/mcp/sse`).

### `list_repository_artifacts`

Browse the knowledge catalog. `REPO_SUMMARY` is excluded from default listing
and only accessible via `get_repository_artifact`.

**Parameters:**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `artifact_types` | list of strings | null | Filter to `FEATURE`, `ARCHITECTURE`, `FLOW` |
| `limit` | int | 20 | Maximum artifacts returned |

**Response:**

```json
{
  "status": "OK",
  "artifacts": [
    {
      "artifact_id": "email-processing-document-import",
      "artifact_type": "FEATURE",
      "title": "Email Processing and Document Import",
      "summary": "...",
      "provenance_class": "HUMAN_AUTHORED_DOC",
      "confidence": 90
    }
  ],
  "notes": []
}
```

---

### `get_repository_artifact`

Fetch one artifact in full by its ID. Returns `NOT_FOUND` (not an error) for
unknown IDs — callers can distinguish "doesn't exist" from "server error".

**Parameters:**

| Parameter | Type | Description |
|---|---|---|
| `artifact_id` | string (required) | Exact artifact ID |

**Response:**

```json
{
  "status": "OK",
  "artifact": {
    "artifact_id": "email-attachment-processing-flow",
    "artifact_type": "FLOW",
    "title": "Email Attachment Processing Flow",
    "summary": "...",
    "confidence": 85,
    "provenance_class": "HUMAN_AUTHORED_DOC",
    "evidence_links": [
      { "path": "usage.md::Incoming Email", "source_type": "file", "line_start": null }
    ],
    "key_terms": ["email", "attachment", "consumption", "celery"],
    "tags": ["email", "import", "async"]
  },
  "notes": []
}
```

---

### `query_repository_context`

Ask a natural language question about the repository. Returns a synthesised,
evidence-backed answer composed of discrete blocks — each with its own provenance
and confidence score.

**Parameters:**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `question` | string (required) | — | Natural language question |
| `depth` | string | `STANDARD` | `BRIEF` · `STANDARD` · `EXPANDED` |
| `artifact_types` | list of strings | null | Restrict retrieval to specific types |

**Depth behaviour:**

| Depth | Artifacts retrieved | Evidence chunks |
|---|---|---|
| `BRIEF` | 3 | 2 |
| `STANDARD` | 6 | 4 |
| `EXPANDED` | 10 | 8 |

**Response:**

```json
{
  "status": "OK",
  "answer_blocks": [
    {
      "text": "...",
      "provenance_class": "PRIMARY_EVIDENCE",
      "confidence": 100,
      "evidence_links": [
        { "artifact_id": "document-consumer-architecture", "path": "usage.md::" }
      ]
    }
  ],
  "used_artifacts": [
    { "artifact_id": "...", "artifact_type": "FEATURE", "title": "..." }
  ],
  "suggested_follow_ups": ["..."],
  "notes": []
}
```

Returns `NO_MATCH` when no relevant artifacts are found. `suggested_follow_ups`
are always generated when `status` is `OK`.

---

## REST API

REST endpoints mirror all MCP tools. Intended for development tooling, direct
testing, and clients that cannot speak MCP.

| Endpoint | Method | MCP equivalent |
|---|---|---|
| `/artifacts` | `GET` | `list_repository_artifacts` |
| `/artifacts?artifact_type=X` | `GET` | `list_repository_artifacts` with filter |
| `/artifacts/{id}` | `GET` | `get_repository_artifact` |
| `/query` | `POST` | `query_repository_context` |
| `/health` | `GET` | — |

Interactive docs: `http://localhost:8000/docs`

---

## Build pipeline

Runs once per repository (Mode 1 — injection). Triggered via:

```bash
bash .localdev/build_testbed.sh
```

Five sequential phases — see [ARCHITECTURE.md](ARCHITECTURE.md) for the full
per-phase breakdown.

```
Phase A1   →   Phase A3   →   Phase B1   →   Phase B2   →   Phase C (×N)
Doc ingest     Source code    Repo summary   Planner         Artifact builder
(LLM per       (LLM per       (LLM call)     (LLM call)      (LLM call per artifact)
 chunk)         file)
```

### Phases A1 + A3 — Evidence ingestion (LLM-classified)

| Source | Handling |
|---|---|
| Source files (any language in the collector's allowlist) | Indexed whole-file (no chunking), classified by LLM into `evidence_source_code` |
| Markdown / text docs | Chunked with overlapping sliding window (~1500 chars, 200-char overlap), each chunk LLM-classified into `evidence_document_chunks` |

Both phases apply a three-layer guardrail (schema validation → content validation
→ retry-with-correction); items that exhaust retries are written to `rejected_evidence`.

### Phases B1 + B2 — LLM synthesis

The repo summary (B1) gives the planner (B2) shared context about the project.
The planner returns a list of `{artifact_type, concept}` pairs that drive Phase C.

| Type | What it captures |
|---|---|
| `FEATURE` | A user-facing capability |
| `ARCHITECTURE` | A structural component or subsystem |
| `FLOW` | An end-to-end processing path through multiple components |
| `REPO_SUMMARY` | One high-level overview per build (excluded from default listing) |

### Phase C — Artifact builder

One LLM call per planned artifact. Each call vector-searches `evidence_document_chunks`
and `evidence_source_code` (scoped to the latest successfully-completed build of
each) for the most relevant doc chunks and full source files, then builds and
validates the artifact JSON.

Artifacts that exceed their provenance confidence ceiling are rejected and retried.
Artifacts that exhaust retries are written to `rejected_artifacts` for diagnostics.

### Provenance confidence ceilings

| Class | Ceiling | When assigned |
|---|---|---|
| `PRIMARY_EVIDENCE` | 100 | Direct code evidence |
| `HUMAN_AUTHORED_DOC` | 90 | Written by project maintainers |
| `DERIVED_FACT` | 85 | Inferred from multiple direct sources |
| `DERIVED_INTERPRETATION` | 75 | Synthesized across sources |
| `HYPOTHESIS` | 50 | Low evidence, educated guess |

### Embedding

All artifacts are embedded with `text-embedding-3-small` (OpenAI, 1536 dimensions)
and stored in `pgvector` for semantic similarity search at query time.

---

## Storage

Postgres tables (managed via `app/db/schema.sql`, applied idempotently on startup):

| Table | Purpose |
|---|---|
| `build_runs` | One row per build — overall status, timestamps, stats |
| `build_run_steps` | Business-logic state — current status of each phase (A1/A3/B1/B2/C) per build; upserted, queried to resolve which build's evidence to use |
| `build_audit` | Append-only human-readable log of every phase execution — never queried for control flow |
| `evidence_document_chunks` | Doc chunks with LLM-generated keywords/responsibilities and 1536-dim embeddings |
| `evidence_source_code` | Whole source files with LLM-generated type/summary/keywords and 1536-dim embeddings |
| `rejected_evidence` | Doc chunks / source files that exhausted classification retries — kept for diagnostics |
| `artifacts` | Knowledge artifacts with embeddings and full JSON payload |
| `artifact_embeddings` | Separate embedding vectors for efficient similarity search |
| `rejected_artifacts` | Artifacts that failed validation — kept for build diagnostics |

---

## Test suite

### Strategy

Three distinct tiers with different lifecycles — see [tests/TESTING.md](tests/TESTING.md)
for the full strategy and rationale.

**Unit tests** — pure mocking, no infrastructure required. Cover internal modules
(currently: repo structure scanner) including regression tests for known bugs.

**E2E tests** — quality gates, always runnable against any build. Query by human
language and concept, not by internal IDs. Server and DB must be running; tests
do not manage infrastructure lifecycle.

**Integration tests** — offline regression snapshots against a frozen DB. Assert
precise facts about a specific build. Intentionally brittle by design — any drift
in classification, confidence, or evidence links is caught immediately. Require
the frozen DB backup to be restored before running.

### Coverage

| Layer | Tests | What is verified |
|---|---|---|
| Unit — scanner (`app/build/scanner.py`) | 12 | File discovery, skip-dir filtering, regression for path-in-path bug |
| Integration — metadata | 14 | Required fields, enum validity, provenance ceilings, min artifact counts |
| Integration — classification | 32 | Specific artifact IDs, types, confidence, evidence links |
| Integration — embedding | 7 | Embedding presence, dimensions (1536), no nulls, no duplicates |
| E2E — catalog (API + MCP) | 13 | List, filter, metadata fields, REPO_SUMMARY exclusion |
| E2E — artifact quality (API + MCP) | 18 | Concept coverage scoring, evidence links, confidence |
| E2E — query pipeline (API + MCP) | 14 | NL answer quality, depth parameter, artifact_types filter |
| E2E — offline benchmark | 4 | Retrieval quality + LLM-as-judge (factual accuracy, completeness, hallucination) |

**Total: 122 tests** as of the 2026-04-12 full rebuild snapshot (`tests/testruns/2026-04-12_full-rebuild/`),
121/122 passing — predates this session's evidence-pipeline refactor (Phase A2 →
A3, extractor tests removed), so unit-test counts above have since changed. Not
re-run as part of this refactor; re-run the full suite before relying on these
numbers. The one historical failure is the documented document consumption
pipeline answer quality gap — see `tests/testruns/2026-04-12_full-rebuild/TESTRESULTS.md`.

### Offline benchmark evaluation

The complex flow evaluation at `tests/e2e/complex_flow_evaluation/` implements a
three-layer quality assessment:

1. **Retrieval quality** — correct artifact types retrieved, noise ratio below 50%
2. **Semantic similarity** — embedding cosine distance between expected and actual answer
3. **LLM-as-judge** — rubric-based scoring: factual accuracy (1–5), completeness (1–5),
   hallucination detected (yes/no). Uses a separate prompt framing from the answer
   generator to reduce sycophancy.

Ground-truth answers are authored in `tests/e2e/expected/EXPECTED-ANSWER.md` based
on direct inspection of the paperless-ngx source — the same basis as a developer
reading the code.

---

## Known limitations (v1.5 candidates)

| ID | Finding |
|---|---|
| C1 | Artifact IDs are LLM-generated (non-deterministic across builds) — integration tests require snapshot update after each rebuild |
| C2 | Document consumption pipeline synthesis too shallow — plugin chain internals not surfaced |
| C3 | Chunk granularity for Python source files may be too coarse for deeply modular architectures |
| C4 | REST API artifact type ambiguous — classified as ARCHITECTURE in one build, FEATURE in another |

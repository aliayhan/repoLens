# repoLens — Semantic Context Server

> Ask a natural language question about any software repository.  
> Get a structured, evidence-backed answer — sourced from the actual codebase.

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

repoLens ingests a repository at build time and produces **typed, rated knowledge
artifacts** — classified by type (FEATURE · ARCHITECTURE · FLOW), scored by
confidence, and grounded with provenance and evidence links back to the source.
These artifacts are served via the **Model Context Protocol (MCP)** and a REST API.

The goal is not to replace code scanning — an LLM will still read code. The goal
is to give it richer semantic context when it does: structured meaning, not just
raw text. Every artifact carries a provenance class (primary evidence, human
doc, derived fact, hypothesis) and a confidence ceiling, so the model knows not
just *what* the codebase does, but *how well-evidenced* each claim is.

---

## Live example

Ask repoLens about a complex cross-cutting flow — here, the email import pipeline
of [paperless-ngx](https://github.com/paperless-ngx/paperless-ngx):

```bash
curl -s -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "How does the email import pipeline work — from mailbox polling to document storage?",
    "depth": "EXPANDED"
  }' | python3 -m json.tool
```

```json
{
  "status": "OK",
  "answer_blocks": [
    {
      "text": "The email import pipeline begins with configuring email accounts and rules. These rules dictate how the system connects to the mail server, fetches emails, and identifies consumable attachments. The system checks emails periodically, typically every 10 minutes...",
      "provenance_class": "HUMAN_AUTHORED_DOC",
      "confidence": 90,
      "evidence_links": [
        { "artifact_id": "email-processing-document-import", "path": "usage.md::Incoming Email" },
        { "artifact_id": "email-import-processing-flow",     "path": "usage.md::Incoming Email" }
      ]
    },
    {
      "text": "Once emails are fetched, the Document Consumer notifies the task processor. The task processor uses Celery for parallel processing, scheduling the consumption task asynchronously...",
      "provenance_class": "PRIMARY_EVIDENCE",
      "confidence": 100,
      "evidence_links": [
        { "artifact_id": "document-consumer-architecture", "path": "usage.md::" },
        { "artifact_id": "task-processor-celery",          "path": "usage.md::" }
      ]
    }
  ],
  "used_artifacts": [
    { "artifact_id": "email-processing-document-import", "artifact_type": "FEATURE" },
    { "artifact_id": "document-consumer-architecture",   "artifact_type": "ARCHITECTURE" },
    { "artifact_id": "email-import-processing-flow",     "artifact_type": "FLOW" },
    { "artifact_id": "task-processor-celery",            "artifact_type": "ARCHITECTURE" }
  ],
  "suggested_follow_ups": [
    "What specific email server configurations are supported?",
    "How are security and privacy handled in the email import process?",
    "Can the system integrate with third-party email services?"
  ]
}
```

Each answer block carries its own `provenance_class` and `confidence`. Every claim
traces back to a source artifact and file path. Evidence-backed summaries with explicit provenance and monitored hallucination risk.

---

## How it works

```
BUILD TIME (once per repo)
  Docs           → chunked + LLM-classified   → evidence_document_chunks
  Source code    → indexed whole-file + LLM-classified → evidence_source_code
      → LLM repo summary (GPT-4o)
      → LLM planner (GPT-4o)
      → typed knowledge artifacts  (FEATURE · ARCHITECTURE · FLOW · REPO_SUMMARY)
      → Postgres + pgvector

SERVE TIME (on demand)
  Natural language question
      → embedding (text-embedding-3-small)
      → vector similarity search
      → artifact + evidence retrieval
      → LLM synthesis
      → answer with provenance
```

---

## Why repoLens

### Provenance model

Most RAG systems return answer text. repoLens returns answer text *plus* an epistemic label on every block.

Each artifact and answer block carries a `provenance_class` drawn from a strict five-level hierarchy:

| Class | Meaning | Confidence ceiling |
|---|---|---|
| `PRIMARY_EVIDENCE` | Directly in source code / config / schema | 100 |
| `HUMAN_AUTHORED_DOC` | Grounded in README / ADR / architecture PDF | 90 |
| `DERIVED_FACT` | Low-interpretation machine extraction ("class X writes to table Y") | 85 |
| `DERIVED_INTERPRETATION` | Synthesised from multiple sources ("two ingestion pipelines exist") | 75 |
| `HYPOTHESIS` | Weakly supported inference ("likely a bounded context boundary") | 50 |

The confidence ceiling is enforced at validation time — a builder that declares `HYPOTHESIS` with confidence 80 is rejected. This means the model cannot overstate certainty even if it tries. A downstream LLM reading an artifact can decide how hard to trust each claim without additional prompt engineering.

### Three-layer evaluation

The test suite verifies the system at three distinct levels:

1. **Structural / static** — deterministic schema and field checks, no LLM calls, zero cost
2. **Semantic similarity** — cosine similarity between generated answers and expert-written ground truth (threshold 0.60)
3. **LLM-as-judge rubric** — factual accuracy + completeness scored 1–5 by a separate model

Retrieval quality (which artifact types were pulled) and answer quality (what the synthesis said) are measured separately so failures are attributable.

### Honest hallucination handling

The v1 evaluation detects hallucination in the LLM-as-judge pass. Rather than treating it as a hard gate that would mask the real signal, it is logged as a monitored metric with an explicit root-cause note:

> The judge conflates incompleteness with hallucination for `DERIVED_INTERPRETATION` artifacts — cases where a claim is under-supported but not fabricated. This is a documented v1 limitation targeted in v1.5.

The one test failure in the full suite (plugin chain internals not surfaced) is committed to `tests/testruns/` alongside the passing runs. The evaluation layer working correctly *includes* it catching real gaps.

For a deeper explanation of how provenance classes and confidence scores work — including
their limitations and the v1.5 improvements planned — see [USERFLOWS.md](USERFLOWS.md#appendix--understanding-provenance-and-confidence).

---

## Known restrictions

- **Source code classification is LLM-driven, not regex-based.** Phase A3 indexes every source file (no depth cutoff, no language filter) and asks an LLM to classify its architectural role — this covers any language the model recognises, not just Python. See [ARCHITECTURE.md — 6a](ARCHITECTURE.md#6a-language-support) for current coverage notes.

- **Confidence scores are not calibrated probabilities.** The 0–100 confidence value is the LLM's self-assessment of how well-evidenced a claim is, not a statistical probability. It is not consistent across builds or comparable across artifacts. The one deterministic constraint is the provenance ceiling (e.g. `HYPOTHESIS` is capped at 50, `PRIMARY_EVIDENCE` at 100) — enforced at validation time and cannot be overstated. Read confidence relative to its class ceiling, not as an absolute number. See [ARCHITECTURE.md — 6b](ARCHITECTURE.md#6b-confidence-scores--not-calibrated-probabilities).

- **Evidence rows accumulate across builds — old rows are never purged.** Every rebuild inserts a new set of rows into `evidence_document_chunks` / `evidence_source_code` tagged with that build's `build_run_id`; previous builds' rows are never deleted. Retrieval is scoped to the single most recent build where that phase completed successfully (tracked in `build_run_steps`), so stale evidence does not leak into current queries — but the tables themselves still grow unboundedly with no automated cleanup. See [ARCHITECTURE.md — 6c](ARCHITECTURE.md#6c-evidence-accumulates-across-builds--no-cleanup).

- **Embedding model is coupled to the database schema.** The vector columns are fixed at `vector(1536)` — matching `text-embedding-3-small`. Changing the embedding model to one with different output dimensions requires dropping and recreating those columns and re-running a full build. It is not a freely swappable config value. See [ARCHITECTURE.md — 6d](ARCHITECTURE.md#6d-embedding-vector-dimension-is-hardcoded-in-the-database-schema).

- **Artifact types are hardcoded in four separate places.** `FEATURE`, `ARCHITECTURE`, `FLOW`, and `REPO_SUMMARY` are defined in the DB schema CHECK constraint, the `ArtifactType` enum, the validator's allowed-set, and both instruction prompts. Adding a new type requires coordinated changes across all four locations. See [ARCHITECTURE.md — 6e](ARCHITECTURE.md#6e-artifact-types-are-hardcoded-in-four-separate-places).

- **OpenAI is the only supported provider.** The `ChatModel` and `EmbeddingService` protocol interfaces exist, but only OpenAI implementations are wired up. Switching providers requires writing a new implementation class and updating `get_llm()` / `get_embedding_service()`. See [ARCHITECTURE.md — 6f](ARCHITECTURE.md#6f-openai-is-the-only-supported-provider).

- **Evidence citations are LLM self-reported, not mechanically verified.** At build time, the LLM writes its own `evidence_links` (path, source_type) based on what it was shown — the code never cross-checks these against the specific chunks/files actually retrieved for that artifact. `symbol`/`line_start`/`line_end` are consequently always null in practice, and `source_type` values are freeform rather than drawn from a controlled vocabulary. See [ARCHITECTURE.md — 6g](ARCHITECTURE.md#6g-evidence-citations-are-not-mechanically-verified).

- **Knowledge base reflects the repository at build time.** Queries are answered from pre-distilled artifacts, not live source code. Any change to the repository after the last build is invisible until the pipeline is re-run.

- **Narrow implementation detail is not covered.** No artifact is built for individual lines or small utility functions. Questions at that granularity will return `WEAK_EVIDENCE` or `NO_MATCH` — this is intentional, not a failure.

For the full technical breakdown of the pipeline and all restrictions, see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Quick start

### Prerequisites

- Docker Desktop
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) package manager
- Python 3.13+
- OpenAI API key

### Step 1 — Clone and install dependencies

```bash
git clone https://github.com/aliayhan/repoLens.git
cd repoLens
uv sync
```

`uv sync` creates a `.venv` and installs all dependencies from `uv.lock`. Run this
once after cloning, and again after any `git pull` that changes `pyproject.toml`.

> **If you moved or renamed the project folder** and get a `Failed to spawn: uvicorn` error,
> the old `.venv` has stale paths. Fix it with: `rm -rf .venv && uv sync`

Edit `.env` and set your OpenAI key:

```bash
# .env is already present — just fill in your key:
OPENAI_API_KEY=sk-...
```

### Step 2 — Start Postgres

```bash
docker compose up -d
```

### Step 3 — Build the knowledge base (Mode 1 — injection)

```bash
bash .localdev/build_testbed.sh
```

Ingests `tests/testbed/paperless-ngx/` — a real-world open source project used as
the reference testbed. Produces 15 knowledge artifacts in Postgres. Costs ~60 OpenAI
API calls (embeddings + completions). Run once; re-run only when the repository changes.

```
Build output:
  Doc chunks stored    : 359  (12 files)
  Source files indexed : 264
  Artifacts built      : 15   (14 + REPO_SUMMARY)
  Artifacts rejected   : 0
  Repo summary         : OK   (confidence=70)
```

### Step 4 — Start the server (Mode 2 — serve)

```bash
uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

### Step 5 — Query

**Via REST:**

```bash
curl -s -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"question": "How does full-text search work?", "depth": "STANDARD"}' \
  | python3 -m json.tool
```

**Via MCP (Python client):**

Save the snippet to a `.py` file in the project root and run it with `uv run` so it
picks up the project's virtual environment (plain `python` won't find the `mcp` module):

```bash
uv run python your_script.py
```

```python
import asyncio, json
from mcp.client.sse import sse_client
from mcp.client.session import ClientSession

async def call():
    async with sse_client("http://localhost:8000/mcp/sse") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(
                "query_repository_context",
                arguments={
                    "question": "How does the email import pipeline work?",
                    "depth": "EXPANDED"
                }
            )
            for content in result.content:
                if hasattr(content, "text"):
                    print(json.dumps(json.loads(content.text), indent=2))

asyncio.run(call())
```

The MCP response is structurally identical to the REST response — same contract,
different transport. Any MCP-compatible host (Claude Desktop, Cursor, custom agents)
can connect without knowing about the REST API.

**Interactive API docs:** `http://localhost:8000/docs`

---

## MCP tools

Three tools exposed at `http://localhost:8000/mcp/sse`:

| Tool | What it does |
|---|---|
| `list_repository_artifacts` | Browse the knowledge catalog — filter by type, cap by limit |
| `get_repository_artifact` | Fetch one artifact in full by ID |
| `query_repository_context` | Ask a natural language question, get a grounded answer |

## REST API

| Endpoint | Method | MCP equivalent |
|---|---|---|
| `/artifacts` | `GET` | `list_repository_artifacts` |
| `/artifacts/{id}` | `GET` | `get_repository_artifact` |
| `/query` | `POST` | `query_repository_context` |
| `/health` | `GET` | — |

---

## Running tests

Requires Docker + server running:

```bash
bash .localdev/run_tests.sh             # E2E fast — no LLM calls (~2s)
bash .localdev/run_tests.sh --unit      # Unit tests — no infrastructure required
bash .localdev/run_tests.sh --full_e2e  # E2E full — includes LLM-as-judge eval
bash .localdev/run_tests.sh --integration  # Integration snapshot tests (frozen DB)
bash .localdev/run_tests.sh --all       # All suites
```

**Latest results** (2026-04-12 full rebuild — `tests/testruns/2026-04-12_full-rebuild/`).
Predates this session's evidence-pipeline refactor (Phase A2 → A3); not re-run since —
re-run the full suite before relying on these numbers:

| Suite | Tests | Result |
|---|---|---|
| Unit | 20 | PASSED |
| Integration | 53 | PASSED |
| E2E fast | 31 passed, 18 deselected | PASSED |
| E2E full | 49 | 48 passed, 1 failed* |

*The one failure: LLM judge rated the document consumption pipeline answer at 2/5
factual accuracy — the plugin chain internals were not surfaced in synthesis. This
is a known gap (see `tests/testruns/2026-04-12_full-rebuild/TESTRESULTS.md`) and
demonstrates that the evaluation layer works.

See `tests/TESTING.md` for the full testing strategy.

---

## Testbed

The build pipeline is validated against a real-world open source project:
[**paperless-ngx**](https://github.com/paperless-ngx/paperless-ngx) — a document
management system that transforms physical documents into a searchable online archive.
~40k lines of Python, extensive documentation, and a rich domain that exercises all
four artifact types: `FEATURE`, `ARCHITECTURE`, `FLOW`, and `REPO_SUMMARY`.

The snapshot lives at `tests/testbed/paperless-ngx/` — included unmodified under its
original [GPL-3.0 license](tests/testbed/paperless-ngx/LICENSE). repoLens has no
runtime dependency on it; it exists solely as a reproducible build and test fixture.
See `NOTICE` and `tests/testbed/README.md` for full attribution.

---

## Project structure

```
app/
  api/              REST API routes
  build/            Build pipeline orchestrator (phases A1, A3, B1, B2, C)
    ingestion/        Doc ingestion + LLM chunk classifier (phase A1)
    source_evidence/  Source file collector + LLM classifier (phase A3)
    scanner.py        On-the-fly repo structure scan (used by B1)
  db/               Postgres/pgvector connection, schema, repositories
  llm/              OpenAI LLM + embedding clients
  mcp/              MCP server — 3 tools via FastMCP
main.py             FastAPI app entry point with MCP mount
run_build.py        Build pipeline entry point
tests/
  testbed/
    paperless-ngx/          Reference repository (ingested at build time)
  unit/                     Unit tests — mirrors app/ package structure
  e2e/                      E2E suite — BDD + REST + MCP protocol tests
  integration/              Regression snapshot tests (frozen DB)
  testruns/                 Committed test run logs and DB backups
  HOWTOTEST.md              Quick CLI reference for all test modes
  TESTING.md                Test strategy and rationale
.localdev/
  build_testbed.sh          Mode 1 — ingest the testbed repository
  run_tests.sh              Run the test suite (--unit / --integration / --full_e2e / --all)
ARCHITECTURE.md             Full technical architecture and restrictions
FEATURES.md                 API reference and build pipeline detail
ROADMAP.md                  v1 / v1.5 / v2 planned work
USERFLOWS.md                Conceptual guide — how queries and chunking work
```

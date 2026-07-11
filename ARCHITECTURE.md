# repoLens — Architecture

This document describes the full technical architecture of repoLens: how the build
pipeline works, how queries are answered, how evidence is processed and embedded,
and the concrete restrictions that govern what the system can and cannot do.

---

## Contents

1. [The two-phase model](#1-the-two-phase-model)
2. [Build pipeline — phase by phase](#2-build-pipeline--phase-by-phase)
3. [Query pipeline](#3-query-pipeline)
4. [Chunking and vectorising](#4-chunking-and-vectorising)
5. [Provenance and confidence model](#5-provenance-and-confidence-model)
6. [Restrictions](#6-restrictions)
   - [6a. Language support](#6a-language-support)
   - [6b. Confidence scores — not calibrated probabilities](#6b-confidence-scores--not-calibrated-probabilities)
   - [6c. Evidence accumulates across builds — no cleanup](#6c-evidence-accumulates-across-builds--no-cleanup)
   - [6d. Embedding vector dimension is hardcoded in the database schema](#6d-embedding-vector-dimension-is-hardcoded-in-the-database-schema)
   - [6e. Artifact types are hardcoded in four separate places](#6e-artifact-types-are-hardcoded-in-four-separate-places)
   - [6f. OpenAI is the only supported provider](#6f-openai-is-the-only-supported-provider)
   - [6g. Evidence citations are not mechanically verified](#6g-evidence-citations-are-not-mechanically-verified)

---

## 1. The two-phase model

repoLens has a hard separation between **build time** and **query time**.

### Phase 1 — Build time (once per repository)

The repository is ingested, analysed, and distilled into typed knowledge artifacts:

```
Docs           → chunked, LLM-classified          → evidence_document_chunks
Source code    → indexed whole-file, LLM-classified → evidence_source_code
    → LLM repo summary + planner (GPT-4o)
    → typed artifacts            FEATURE · ARCHITECTURE · FLOW · REPO_SUMMARY
    → Postgres + pgvector        (artifacts stored with embeddings)
```

This runs once. The artifacts are the durable product — not a cache, not an index
of raw files, but synthesised structured knowledge grounded in evidence.

### Phase 2 — Query time (on demand)

```
Your question
    → embed question             (text-embedding-3-small)
    → vector similarity search   (pgvector finds the most relevant artifacts)
    → artifact + evidence retrieval
    → LLM synthesis              (GPT-4o composes an answer from retrieved artifacts)
    → answer with provenance     (blocks, confidence scores, evidence links)
```

The query LLM never reads raw source files. It reads pre-distilled, typed,
provenance-labelled artifacts. This is the architectural decision that enables
per-block evidence links and bounded confidence scores — the structure was imposed
at build time, not inferred at query time.

---

## 2. Build pipeline — phase by phase

The build pipeline runs as five sequential passes. Each pass feeds into the next.

```
Phase A1   →   Phase A3   →   Phase B1   →   Phase B2   →   Phase C (×N)
Doc ingest     Source code    Repo summary   Planner         Artifact builder
(LLM per       (LLM per       (LLM call)     (LLM call)      (LLM call per artifact)
 chunk)         file)
```

Phase A2 (a depth-limited, filename-regex code scanner) was removed — see
[BUGFIX.md](BUGFIX.md) BUG-1. It silently produced zero representative files for
any repo with code nested more than 3 directories deep (e.g. `src/`-rooted repos),
and its output was never cited in answer evidence links. Phase A3 replaces it.

### Phase A1 — Doc ingestion

**Module:** `app/build/ingestion/doc_ingestion.py` (chunking, orchestration),
`app/build/ingestion/doc_classifier.py` (LLM classification)

For every `.md`, `.txt`, and `.pdf` file in the configured docs folder — and the
`README.md` at repo root:

1. Parse to plain text (`.md` strips noise, `.pdf` extracts text layer)
2. Split into chunks:
   - Markdown: split on headings first; each chunk is `"[Heading]\nbody"`
   - All other formats: character-count split with overlap (see [Chunking](#4-chunking-and-vectorising))
3. Classify each chunk with an LLM (`gpt-4o-mini`, structured output) to extract
   `model_main_responsibilities` and `model_keywords` — three-layer guardrail
   (Pydantic schema → content validation → retry with correction); chunks that
   exhaust retries are written to `rejected_evidence` and skipped
4. Build `embedding_text` from chunk text + responsibilities + keywords, embed via
   `text-embedding-3-small` (1536 dimensions)
5. Insert into `evidence_document_chunks` with file metadata (path, provenance,
   language, checksum), chunk position (`chunk_no`/`chunk_total`), and the
   LLM-generated fields

---

### Phase A3 — Source code evidence

**Modules:** `app/build/source_evidence/collector.py` (file discovery),
`app/build/source_evidence/classifier.py` (LLM classification),
`app/build/source_evidence/ingestion.py` (orchestration)

Walks every source file in the repo (no depth cutoff, no language filter — any
extension in a broad allowlist covering Python, JS/TS, Java, Go, Rust, C/C++, C#,
PHP, Ruby, Swift, and more) and, for each file:

1. Reads the whole file as a single unit — no chunking. Splitting a class or
   function mid-way loses the semantic context (imports, signatures) an LLM needs
   to reason about it correctly
2. Classifies it with an LLM (`gpt-4o-mini`, structured output): language,
   architectural type/subtype (framework-aware — e.g. Controller vs Service vs
   Repository, using the vocabulary of whatever language/framework is detected),
   imports, top-level symbols, a summary, responsibilities, and keywords —
   same three-layer guardrail as Phase A1
3. Builds `embedding_text` from the summary + keywords + type (not the raw
   source, to stay under the embedding model's token limit) and embeds it
4. Upserts into `evidence_source_code`, storing the full source code alongside
   the LLM-generated metadata

The repository folder structure previously stored as a synthetic
`__repo_structure__` chunk (see [BUGFIX.md](BUGFIX.md) BUG-2) is no longer
persisted at all — Phase B1 now calls `scan_repo()` directly and generates it
on-the-fly, guaranteeing it is always present rather than competing for a
retrieval slot.

---

### Phase B1 — Repo summary

**Module:** `app/build/repo_summary.py`  
**LLM call #1**

Produces one `REPO_SUMMARY` artifact. Every subsequent phase uses this as shared
context — it is the "what is this project" foundation that all per-concept artifacts
are built on top of.

1. Embed the generic query `"repository overview architecture capabilities features flows"`
2. Resolve the most recent build where Phase A1/A3 completed successfully (via
   `build_run_steps`, not necessarily the current build — see [6c](#6c-evidence-accumulates-across-builds--no-cleanup))
   and vector-search each: top 20 doc chunks (`evidence_document_chunks`) + top 20
   source code summaries (`evidence_source_code`, metadata only — no raw source)
3. Generate the repository structure section on-the-fly via `scan_repo()` — never
   read from the DB
4. Build the prompt:
   - `system` = `instructions/repo_summary.txt`
   - `user` = structure snapshot + doc chunks + source summaries, capped at **30,000 chars**
5. Call LLM at `temperature=0.1` (maximally deterministic)
6. Validate the JSON output — if valid, embed `title + summary` and insert as artifact
7. Return the artifact dict, which is passed as context to every Phase B2 and Phase C call

---

### Phase B2 — Planning

**Module:** `app/build/planner.py`  
**LLM call #2**

Asks the LLM: "given this repo summary, what specific artifacts should we build?"

1. `system` = `instructions/planner.txt`
2. `user` = the repo summary JSON from Phase B1
3. LLM returns a JSON array of `{artifact_type, concept}` pairs, e.g.:
   ```json
   [
     {"artifact_type": "FEATURE", "concept": "OCR Processing"},
     {"artifact_type": "FLOW",    "concept": "Document Ingestion Pipeline"},
     {"artifact_type": "ARCHITECTURE", "concept": "Celery Task Queue"}
   ]
   ```
4. Each item becomes an `ArtifactPlan(artifact_type, concept)` — a lightweight dataclass
5. If all retries fail, falls back to a hardcoded 3-item minimal plan

This is the only place in the pipeline that decides **what** gets built. All
downstream effort in Phase C is determined by this output.

---

### Phase C — Artifact builder

**Module:** `app/build/artifact_builder.py`  
**One LLM call per planned artifact, run sequentially**

For each `ArtifactPlan`:

1. Embed `"{artifact_type} {concept}"` — e.g. `"FEATURE OCR Processing"`
2. Vector-search, scoped to the same resolved evidence builds as B1: top 10 doc
   chunks (`evidence_document_chunks`) + top 10 **full source files**
   (`evidence_source_code`, including the raw `source_code` column this time,
   not just metadata)
3. Build the prompt:
   - `system` = `instructions/builder.txt`
   - `user` = target type + target concept + repo summary JSON + doc chunks + source files, capped at **28,000 chars**
4. Call LLM at `temperature=0.2`
5. Validate JSON → if valid, embed `title + summary` and insert artifact to DB
6. On failure: retry up to `builder_max_retries`; on exhaustion, write to `REJECTED/` folder and `rejected_artifacts` table in DB

The vector retrieval in step 1–2 is the core RAG step: the concept embedding acts
as a semantic query over the evidence, pulling the doc chunks and source files most
relevant to that specific artifact — even if they come from different locations.

---

## 3. Query pipeline

**Module:** `app/mcp/server.py`

One LLM call per question, triggered by `query_repository_context` (MCP) or
`POST /query` (REST).

1. Embed the question
2. Vector-search the **artifact table** (pre-built knowledge) — limit 6 at STANDARD depth
3. Resolve the most recent build where Phase A1 completed successfully, then
   vector-search **`evidence_document_chunks`** scoped to that build — limit 4 at STANDARD depth
4. If no artifacts found → return `NO_MATCH` immediately (no LLM call)
5. Build the synthesis prompt:
   - `system` = `instructions/query_synthesis.txt`
   - `user` = question + matched artifacts (type, title, summary, evidence links) + raw evidence chunks, capped at **24,000 chars**
6. Call LLM at `temperature=0.2`
7. Return `answer_blocks` — each block carries its own `provenance_class`, `confidence`, and `evidence_links`

Depth controls retrieval breadth:

| Depth | Artifact limit | Evidence limit |
|---|---|---|
| `BRIEF` | 3 | 2 |
| `STANDARD` | 6 | 4 |
| `EXPANDED` | 10 | 8 |

### What this means in practice

**Questions answered well:**
- Cross-cutting flows — "How does the email import pipeline work end to end?" → multiple `FLOW` + `ARCHITECTURE` artifacts likely cover this; synthesis spans components
- Capability questions — "What are the main features?" → `FEATURE` artifacts are built exactly for this
- Structural questions — "How is the persistence layer organised?" → `ARCHITECTURE` artifacts

**Questions answered weakly:**
- Very narrow implementation detail — "What does line 47 of `consumer.py` do?" — no artifact was built for that granularity; expect `WEAK_EVIDENCE` or `NO_MATCH`
- Code changed after the last build — the knowledge base reflects the repository at build time; stale knowledge requires a rebuild

---

## 4. Chunking and vectorising

Chunking applies to **documentation only** (Phase A1). Source code (Phase A3) is
never chunked — each file is indexed as a single whole-file row, since splitting a
class or function mid-way discards the semantic context (imports, signatures) an
LLM needs to classify it correctly.

### Chunk size (docs)

**Default: 1500 characters, 200-character overlap** (configurable via `.env`).

Roughly 1–2 substantial paragraphs of prose. The chunker cuts at the most
meaningful boundary it can find, in priority order:

1. Double newline (paragraph boundary) — preferred
2. Single newline (line boundary) — fallback
3. Sentence end (`. ` `? ` `! `) — last resort
4. Hard cut at 1500 chars — only if nothing better was found

**Overlap:** the last 200 characters of each chunk are repeated at the start of the
next. A sentence straddling a boundary is not orphaned — both neighbours have enough
context to be meaningful when retrieved independently.

**Markdown special case:** split on headings first (`##`, `###`); the heading is
prepended to every chunk's text as `[Section Name]\n...`, so the LLM classifying
or reading that chunk always sees which section it came from — the file path
itself (`file_full_path`) does not encode the heading.

### Embedding

Each chunk's text is sent to `text-embedding-3-small`, returning a 1536-dimensional
float vector. This is stored in Postgres in a `vector(1536)` column via the
`pgvector` extension.

### Retrieval

At query time the question is embedded the same way. pgvector runs cosine similarity:

```sql
ORDER BY embedding <=> %s::vector   -- <=> is the cosine distance operator
```

Semantically similar texts land geometrically close. Querying *"how does mail
processing work"* can retrieve a chunk about *"email attachment consumption"*
without those exact words appearing in either.

### Metadata

Doc chunks (`evidence_document_chunks`) and source files (`evidence_source_code`)
are separate tables with different schemas — not a single table split by a
`source_type` flag.

| Field | Set by | `evidence_document_chunks` | `evidence_source_code` |
|---|---|---|---|
| File identity | deterministic (filesystem) | `file_full_path`, `file_checksum`, `file_provenance` | `file_full_path`, `file_checksum` |
| Position | deterministic | `chunk_no` / `chunk_total` | n/a (whole file) |
| Architectural role | **LLM-classified** | n/a | `source_code_type` / `source_code_subtype` |
| Semantic summary | **LLM-classified** | n/a | `model_summary` |
| Keywords / responsibilities | **LLM-classified** | `model_main_responsibilities`, `model_keywords` | `model_main_responsibilities`, `model_keywords` |

Unlike the old single-table design, chunk/file metadata here is a mix of
deterministic (filesystem-derived) and LLM-classified fields — the classification
step is what Phase A1/A3 add on top of raw ingestion.

---

## 5. Provenance and confidence model

Every artifact and every answer block carries a `provenance_class` drawn from a
strict five-level hierarchy — from most to least directly evidenced:

| Class | Meaning |
|---|---|
| `PRIMARY_EVIDENCE` | Directly present in source code, config, or schema — minimal interpretation |
| `HUMAN_AUTHORED_DOC` | Grounded in README, architecture docs, ADRs — written by project maintainers |
| `DERIVED_FACT` | Machine-extracted with low interpretation ("class X writes to table Y") |
| `DERIVED_INTERPRETATION` | Synthesised across multiple sources ("two ingestion pipelines exist") |
| `HYPOTHESIS` | Weakly supported inference or educated guess |

The confidence score (0–100) is the LLM's self-assessment of how well-supported a
claim is. The **provenance ceiling** is enforced at validation time — any artifact
that exceeds it is rejected and retried:

| Provenance class | Confidence ceiling |
|---|---|
| `PRIMARY_EVIDENCE` | 100 |
| `HUMAN_AUTHORED_DOC` | 90 |
| `DERIVED_FACT` | 85 |
| `DERIVED_INTERPRETATION` | 75 |
| `HYPOTHESIS` | 50 |

Within those ceilings, the rough meaning:

| Range | Rough meaning |
|---|---|
| 90–100 | Strong support, low ambiguity |
| 75–89 | Good support, some interpretation involved |
| 50–74 | Plausible, meaningful uncertainty |
| 25–49 | Weak support, significant interpretation |
| 0–24 | Speculative |

> **Confidence restrictions — see [Section 6b](#6b-confidence-scores--not-calibrated-probabilities).**

---

## 6. Restrictions

These are hard boundaries of the v1 system — not planned features, but concrete
constraints that affect what repoLens can and cannot do today.

---

### 6a. Language support

**Phase A3 (`app/build/source_evidence/collector.py`) discovers files by extension,
then delegates architectural classification to an LLM** — it is no longer a
Python-specific regex scanner (that was the removed Phase A2; see
[BUGFIX.md](BUGFIX.md) BUG-1).

The collector's extension allowlist currently covers: `.py`, `.js`, `.ts`, `.jsx`,
`.tsx`, `.mjs`, `.java`, `.kt`, `.scala`, `.c`, `.cc`, `.cpp`, `.cs`, `.go`, `.rs`,
`.php`, `.rb`, `.swift`, `.sh`, `.bash`, `.r`, `.lua`, `.ex`, `.exs`, `.dart`, `.zig`.
The classifier prompt (`instructions/source_classifier.txt`) explicitly documents
type-vocabulary mappings across Java/Spring, Django/Python, Rails/Ruby, and Go, so
classification quality is not Python-specific either.

**Consequence:** a file with an extension outside the allowlist is skipped
entirely — this is a real (if much smaller) restriction than the old Python-only
scanner. Adding a new language is a one-line change to `_SOURCE_EXTENSIONS` in
`collector.py`; classification quality for that language then depends on how well
the LLM (and the type-vocabulary table in the instruction prompt) covers its
conventions.

---

### 6b. Confidence scores — not calibrated probabilities

**The confidence value (0–100) is not a calibrated probability.**

A 70 here does not mean the same as a 70 in a different project, or even necessarily
the same 70 in the next build of this same project. It is the LLM's self-assessment
of how well-supported a specific claim is, given the evidence it was shown at that
moment.

What the system **does** enforce:
- **Provenance ceiling** — hard maximum per class, enforced at validation time (see table above). A builder that declares `HYPOTHESIS` with confidence 80 is rejected and retried. The ceiling is deterministic and cannot be overridden by the LLM.

What the system **does not** enforce:
- **Inter-artifact consistency** — two artifacts about overlapping concepts may declare different confidence scores for similar claims. There is no reconciliation pass.
- **Calibration** — a score of 65 does not correspond to a 65% probability of correctness.
- **Cross-build stability** — rebuilding the same repository may produce different confidence scores for equivalent claims.

**How to read confidence correctly:**

Read it relative to the ceiling of its provenance class, not as an absolute number:

- `DERIVED_INTERPRETATION` at 75 → ceiling hit — "as confident as an interpreted claim can be declared"
- `DERIVED_INTERPRETATION` at 55 → mid-band — "genuine uncertainty, interpret with caution"
- `HYPOTHESIS` at 50 → ceiling hit — "as confident as a guess can be"
- `HYPOTHESIS` at 30 → weak guess even by hypothesis standards

Do not average confidence scores across blocks in the same answer. A `PRIMARY_EVIDENCE`
block at 95 and a `HYPOTHESIS` block at 40 in the same response are telling you
different things. Read each block on its own terms.

**Planned improvements in v1.5:**

The v1 score is anchored only by the provenance ceiling and the LLM's self-assessment.
v1.5 will add deterministic signals that further constrain the declared number:

- **Evidence count** — fewer supporting links → lower ceiling applied automatically
- **Evidence diversity** — all links from a single file → lower ceiling (one source is not strong corroboration)
- **Structural verification** — referenced file paths and symbols checked to exist in the repository tree; unverified references → confidence penalty
- **Conflict detection** — when documentation and code evidence appear to disagree, confidence is lowered and a `notes` warning is emitted rather than silently blending the two sources

---

### 6c. Evidence accumulates across builds — no cleanup

**Every rebuild inserts new rows. Old rows are never deleted.**

This part of the original finding still holds: `evidence_document_chunks` and
`evidence_source_code` both grow monotonically — each build's rows are tagged
with that build's `build_run_id` and nothing ever truncates a previous build's data.

**What is now fixed:** retrieval is no longer unscoped. `evidence_repo.search_by_embedding()`
and `source_repo.search_by_embedding()` both take a required `build_run_id` filter.
B1, Phase C, and the MCP query pipeline all resolve which `build_run_id` to use via
`build_run_steps` — a business-logic table (upserted, not append-only) tracking the
most recent build where each phase (`A1`, `A3`) completed with status `SUCCESS`.
This means:

- Stale evidence from an outdated or failed/killed build cannot be selected — only
  a build whose phase completed cleanly is eligible
- Skipping Phase A1 or A3 on a given run (`skip_building_document_chunks` /
  `skip_building_source_code`) does not starve B1/C — they transparently fall back
  to the last successful build's evidence
- `build_audit` (a separate, append-only log table) independently records which
  build's evidence was used for each phase, for human diagnostics — it is never
  queried for this resolution, only `build_run_steps` is

**What is still not fixed:** the tables themselves have no retention policy or
purge mechanism. Every build — including ones that reuse prior evidence via the
skip flags — still grows `build_runs`, `build_audit`, and `build_run_steps`
without bound. This is not automated in v1.

---

### 6d. Embedding vector dimension is hardcoded in the database schema

**All vector columns are fixed at 1536 dimensions in `app/db/schema.sql`:**

```sql
-- evidence_document_chunks, evidence_source_code, artifact_embeddings
embedding  vector(1536)
```

This matches `text-embedding-3-small` exactly. If `openai_embedding_model` is changed
in `.env` to a model with different output dimensions (e.g. `text-embedding-3-large`
produces 3072 by default), every insert will fail at the database level.

**Consequence:** the embedding model is not a freely swappable config value — it is
coupled to the schema. Changing it requires dropping and recreating both vector
columns and re-running a full build. There is no migration path for this in v1.

---

### 6e. Artifact types are hardcoded in four separate places

**Adding or renaming an artifact type requires coordinated changes in four locations:**

| Location | What needs changing |
|---|---|
| `app/db/schema.sql` | `CHECK (artifact_type IN ('FEATURE', 'ARCHITECTURE', 'FLOW', 'REPO_SUMMARY'))` |
| `app/models/artifact.py` | `ArtifactType` enum |
| `app/validation/validator.py` | `ALLOWED_ARTIFACT_TYPES` and `ALLOWED_ALL_TYPES` sets |
| `instructions/planner.txt` + `instructions/builder.txt` | Type listed explicitly in both instruction prompts |

Missing any one produces a different failure mode: the DB rejects the insert, the
validator rejects the JSON, the planner never plans for the new type, or the builder
never knows the type's definition. There is no single registration point.

---

### 6f. OpenAI is the only supported provider

**The abstraction layer exists but only one implementation is wired up.**

`app/llm/base.py` and `app/embeddings/base.py` define `ChatModel` and
`EmbeddingService` protocols — the interface boundary is cleanly designed. But in
practice:

- `app/llm/openai_client.py` — `OpenAIChatModel` wraps `AsyncOpenAI` directly
- `app/embeddings/openai_client.py` — `OpenAIEmbeddingService` wraps `AsyncOpenAI` directly
- `app/config.py` — the only credential setting is `openai_api_key`; there are no provider-agnostic fields
- `get_llm()` and `get_embedding_service()` are hardcoded to return the OpenAI implementations

Swapping to a different provider (Anthropic, Mistral, a local Ollama endpoint) requires:
1. A new class implementing the `ChatModel` / `EmbeddingService` protocol
2. Provider credential fields added to `Settings`
3. `get_llm()` / `get_embedding_service()` updated to instantiate the new class

The protocol layer keeps this contained — no changes to the pipeline or retrieval
code are needed — but it is not configurable today and not zero-effort.

---

### 6g. Evidence citations are not mechanically verified

**`evidence_links` on every artifact are written by the LLM itself, from what it
was shown in the prompt — the code never cross-checks these against the specific
evidence rows actually retrieved for that artifact.**

At build time (Phase C), the builder retrieves 10 doc chunks and 10 source files
for a given concept and includes them in the prompt. The LLM is instructed to
populate `evidence_links` (`path`, `source_type`, `symbol`, `line_start`, `line_end`)
to support its claims — but nothing in `artifact_builder.py` records which rows
were retrieved and compares that to what the LLM cited back.

In practice, inspecting real output: `symbol` / `line_start` / `line_end` are
consistently `null` (the LLM has no line-ranged excerpts to cite precisely — it
sees whole files), and `source_type` values are freeform strings the LLM invents
(e.g. `"file"`) rather than a validated enum matching `file_provenance` /
`source_code_type` in the evidence tables.

**Consequence:** `evidence_links.path` values are generally accurate (the LLM does
cite real file paths it was shown), but there is no queryable or joinable link back
to the exact `evidence_document_chunks` / `evidence_source_code` row(s) that grounded
a given claim, and no automatic detection of a fabricated citation.

**Fix direction (v1.5):** either validate `path` values against what was actually
retrieved for that artifact (reject/flag citations to paths not in the retrieved
set), or inject retrieved row identifiers directly into `evidence_links` post-hoc
rather than trusting the LLM's self-report.

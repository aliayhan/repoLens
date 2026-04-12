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
   - [6a. Language support — Python-only code scanner](#6a-language-support--python-only-code-scanner)
   - [6b. Confidence scores — not calibrated probabilities](#6b-confidence-scores--not-calibrated-probabilities)
   - [6c. Evidence accumulates across builds — no cleanup](#6c-evidence-accumulates-across-builds--no-cleanup)
   - [6d. Embedding vector dimension is hardcoded in the database schema](#6d-embedding-vector-dimension-is-hardcoded-in-the-database-schema)
   - [6e. Artifact types are hardcoded in four separate places](#6e-artifact-types-are-hardcoded-in-four-separate-places)
   - [6f. OpenAI is the only supported provider](#6f-openai-is-the-only-supported-provider)
   - [6g. Code evidence chunks are not cited in answer evidence links](#6g-code-evidence-chunks-are-not-cited-in-answer-evidence-links)

---

## 1. The two-phase model

repoLens has a hard separation between **build time** and **query time**.

### Phase 1 — Build time (once per repository)

The repository is ingested, analysed, and distilled into typed knowledge artifacts:

```
Source code + docs
    → evidence chunker          (splits files into overlapping chunks)
    → LLM planner (GPT-4o)      (synthesises chunks into typed artifacts)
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
Phase A1   →   Phase A2   →   Phase B1   →   Phase B2   →   Phase C (×N)
Doc ingest     Code scan      Repo summary   Planner         Artifact builder
(no LLM)       (no LLM)       (LLM call 1)   (LLM call 2)    (LLM call per artifact)
```

### Phase A1 — Doc ingestion

**Module:** `app/ingestion/doc_ingestion.py`

For every `.md`, `.txt`, and `.pdf` file in the configured docs folder — and the
`README.md` at repo root:

1. Parse to plain text (`.md` strips noise, `.pdf` extracts text layer)
2. Split into chunks:
   - Markdown: split on headings first; each chunk is `"[Heading]\nbody"`
   - All other formats: character-count split with overlap (see [Chunking](#4-chunking-and-vectorising))
3. Embed each chunk via `text-embedding-3-small` (1536 dimensions)
4. Insert into the `evidence` table with:
   - `source_type = "doc"`
   - `provenance_class = "HUMAN_AUTHORED_DOC"`
   - `path` = relative file path
   - `metadata.file` = filename

No LLM is involved in this phase. All metadata is assigned deterministically.

---

### Phase A2 — Code evidence extraction

**Modules:** `app/code_evidence/scanner.py`, `app/code_evidence/extractor.py`

No LLM. The scanner walks all `.py` files in the repo (excluding noise dirs like
`.venv`, `__pycache__`, `migrations`, `tests`) and classifies each file into one
of four architectural buckets by filename regex:

| Bucket | Pattern examples | Architectural meaning |
|---|---|---|
| `entry_point` | `views.py`, `urls.py`, `tasks.py`, `consumers.py`, `handlers.py`, `wsgi.py`, `celery.py` | Request handlers, background workers, entry surfaces |
| `persistence` | `models.py`, `repository.py`, `serializers.py`, `queryset.py` | Data layer — schemas, storage, data access |
| `integration` | `client.py`, `connector.py`, `signals.py`, `api_client.py` | External system interfaces |
| `representative` | Everything else at depth ≤ 3, non-private filename | General module logic |

The extractor then:
1. Reads each file (first 200 lines if > 40 KB)
2. Chunks the text (same chunker as Phase A1)
3. Embeds and inserts as `source_type="code"`, `provenance_class="PRIMARY_EVIDENCE"`,
   `metadata.label` = the bucket name

One synthetic chunk is also inserted at path `__repo_structure__`:
a plain-text listing of top-level folders, Python package names, and categorised
file counts. This gives the LLM a structural map of the project at a glance.

> **Language restriction — see [Section 6a](#6a-language-support--python-only-code-scanner).**

---

### Phase B1 — Repo summary

**Module:** `app/build/repo_summary.py`  
**LLM call #1**

Produces one `REPO_SUMMARY` artifact. Every subsequent phase uses this as shared
context — it is the "what is this project" foundation that all per-concept artifacts
are built on top of.

1. Embed the generic query `"repository overview architecture capabilities features flows"`
2. Vector-search the evidence table: top 15 doc chunks + top 20 code chunks (cosine similarity)
3. Extract the `__repo_structure__` chunk and render it as a dedicated section
4. Build the prompt:
   - `system` = `instructions/repo_summary.txt`
   - `user` = structure snapshot + doc chunks + code chunks, capped at **30,000 chars**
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
2. Vector-search the evidence table for the **top 20 most relevant chunks** across both doc and code
3. Filter out the `__repo_structure__` chunk (already covered by the repo summary in every prompt)
4. Build the prompt:
   - `system` = `instructions/builder.txt`
   - `user` = target type + target concept + repo summary JSON + evidence chunks, capped at **28,000 chars**
5. Call LLM at `temperature=0.2`
6. Validate JSON → if valid, embed `title + summary` and insert artifact to DB
7. On failure: retry up to `builder_max_retries`; on exhaustion, write to `REJECTED/` folder and rejected table in DB

The vector retrieval in step 1–2 is the core RAG step: the concept embedding acts
as a semantic query over the raw evidence, pulling the chunks most relevant to
that specific artifact — even if those chunks come from different files.

---

## 3. Query pipeline

**Module:** `app/mcp/server.py`

One LLM call per question, triggered by `query_repository_context` (MCP) or
`POST /query` (REST).

1. Embed the question
2. Vector-search the **artifact table** (pre-built knowledge) — limit 6 at STANDARD depth
3. Vector-search the **evidence table** (raw chunks) — limit 4 at STANDARD depth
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

### Chunk size

**Default: 1500 characters, 200-character overlap** (configurable via `.env`).

Roughly 1–2 substantial paragraphs of prose or 30–50 lines of code. The chunker
cuts at the most meaningful boundary it can find, in priority order:

1. Double newline (paragraph boundary) — preferred
2. Single newline (line boundary) — fallback
3. Sentence end (`. ` `? ` `! `) — last resort
4. Hard cut at 1500 chars — only if nothing better was found

**Overlap:** the last 200 characters of each chunk are repeated at the start of the
next. A sentence straddling a boundary is not orphaned — both neighbours have enough
context to be meaningful when retrieved independently.

**Markdown special case:** split on headings first (`##`, `###`); the heading is
prepended to every chunk as `[Section Name]\n...`. This is why evidence links look
like `usage.md::Incoming Email` — the section label is stamped at chunk time, not
inferred later.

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

### Metadata — set deterministically, not by LLM

| Field | Doc chunks | Code chunks |
|---|---|---|
| `source_type` | `"doc"` | `"code"` |
| `provenance_class` | `"HUMAN_AUTHORED_DOC"` | `"PRIMARY_EVIDENCE"` |
| `path` | relative file path | relative file path |
| `metadata.label` | `{"file": filename}` | `"entry_point"` / `"persistence"` / `"integration"` / `"representative"` |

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

### 6a. Language support — Python-only code scanner

**The code evidence scanner (`app/code_evidence/scanner.py`) is Python-specific.**

Everything else in the pipeline is language-agnostic:

| Component | Language-agnostic? |
|---|---|
| Doc ingestion (Phase A1) | Yes — `.md`, `.txt`, `.pdf` |
| LLM passes B1, B2, C | Yes — prompt-driven, no language assumptions |
| Query pipeline | Yes |
| Embedding model | Yes |
| **Code scanner (Phase A2)** | **No — Python only** |

Concretely, the scanner:
- Only globs `*.py` files — all other source file extensions are ignored
- Classifies files using Python/Django filename conventions (`views.py`, `models.py`,
  `serializers.py`, `wsgi.py`, `celery.py`, etc.)
- Skips Python-specific noise dirs: `.venv`, `__pycache__`, `migrations`, `.mypy_cache`,
  `.ruff_cache`, `.pytest_cache`
- Detects Python packages by presence of `__init__.py`

**Consequence for non-Python repositories:** Phases A1, B1, B2, and C will run
normally. Phase A2 will produce zero code evidence chunks. The LLM passes will have
no source code to reason about — only documentation. Artifact quality will degrade
significantly, and code-specific artifact types (`ARCHITECTURE`, `FLOW`) will be
poorly grounded.

**To support another language:** add file glob patterns for that language's source
extensions, replace or extend the classification regexes to match that ecosystem's
naming conventions, and update `_SKIP_DIRS` accordingly. The rest of the pipeline
picks up the new chunks automatically.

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

**Every rebuild appends new evidence chunks. Old chunks are never deleted.**

`evidence_repo.search_by_embedding()` has no `WHERE build_run_id = ?` filter — it
searches the entire `evidence_chunks` table regardless of when chunks were inserted.
The `build_run_id` column exists on every row but is never used to scope retrieval.

**Consequence:** each rebuild adds a full new set of chunks on top of the previous
ones. Both sets participate equally in all future similarity searches. Over time:

- Stale evidence from an outdated build competes with current evidence for retrieval slots
- If the repository changed between builds, the LLM may synthesise from a mix of
  old and new code with no signal about which version a chunk came from
- The `evidence_chunks` table grows unboundedly; retrieval quality silently degrades

**The fix:** before each build, truncate `evidence_chunks` (and the related
`artifact_embeddings` rows). This is not automated in v1. Running
`bash .localdev/build_testbed.sh` does not clean previous build data.

---

### 6d. Embedding vector dimension is hardcoded in the database schema

**Both vector columns are fixed at 1536 dimensions in `app/db/schema.sql`:**

```sql
-- evidence_chunks
embedding  vector(1536)

-- artifact_embeddings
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

### 6g. Code evidence chunks are not cited in answer evidence links

**Raw code chunks retrieved at query time influence the answer text but are never
formally attributed in `evidence_links`.**

At query time, the pipeline runs two parallel vector searches:

1. `artifact_repo.search_by_embedding` — finds the most relevant pre-built artifacts
2. `evidence_repo.search_by_embedding` — finds the most relevant raw evidence chunks
   (both doc and code)

Both results are assembled into the synthesis prompt under `# RELEVANT ARTIFACTS`
and `# SUPPORTING EVIDENCE CHUNKS`. The LLM reads all of it and the code chunks
do ground the synthesised answer — but the `evidence_links` output schema the LLM
is instructed to produce requires an `artifact_id`:

```json
{"artifact_id": "...", "path": "...", "symbol": null}
```

Raw evidence chunks have no `artifact_id` — only built artifacts do. The LLM
therefore anchors every citation to an artifact, and pulls the path from that
artifact's stored `evidence_links` (written at build time, mostly doc paths).

**Consequence:** a code chunk retrieved at query time can inform what the LLM says
in an answer block, but there is no citation trail back to that specific chunk. A
code path only appears in `evidence_links` if the cited artifact already has that
path in its own stored evidence links from build time.

**Fix direction (v1.5):** extend the output schema to allow chunk-level citations
without an `artifact_id` (e.g. `{"chunk_id": "...", "path": "...", "symbol": null}`),
or resolve retrieved chunks back to the artifact(s) that were built from them at
build time and cite via that artifact. Either requires a prompt change and a schema
extension in the validator.

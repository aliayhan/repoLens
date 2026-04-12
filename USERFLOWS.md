# repoLens — User Flows

---

## Contents

1. [How a query works](#1-how-a-query-works)
2. [How chunking and vectorising works](#2-how-chunking-and-vectorising-works)
- [Appendix — Understanding provenance and confidence](#appendix--understanding-provenance-and-confidence)

---

## 1. How a query works

When you POST a question to `/query` (or call `query_repository_context` via MCP),
you are **not** querying raw source code. You are querying a pre-distilled knowledge
base that was built from that code.

Understanding this distinction matters — it explains what the system answers well,
what it answers weakly, and why.

---

## The two-phase model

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

---

## What this means in practice

### What the system answers well

Questions that align with what was distilled at build time:

- **Cross-cutting flows** — "How does the email import pipeline work end to end?"
  → Several `FLOW` and `ARCHITECTURE` artifacts likely cover this. Retrieval is strong,
  synthesis spans multiple components, answer is well-evidenced.

- **Capability questions** — "What are the main features of this system?"
  → `FEATURE` artifacts were built exactly for this. High confidence, direct match.

- **Structural questions** — "How is the persistence layer organised?"
  → `ARCHITECTURE` artifacts cover structural views. Good retrieval, clear provenance.

### What the system answers weakly

Questions that fall outside the artifact coverage:

- **Very narrow implementation detail** — "What does line 47 of `consumer.py` do?"
  → No artifact was built for that level of granularity. The system may return
  `WEAK_EVIDENCE` or `NO_MATCH` rather than fabricate a confident answer.

- **Questions about code not covered by build-time heuristics** — edge utility files,
  rarely-referenced helpers, deep plugin internals.
  → Evidence may not have been included in the build context. Confidence will be low,
  and the answer will say so.

- **Questions about changes made after the last build** — the knowledge base reflects
  the repository at the time of the last `bash .localdev/build_testbed.sh` run.

---

## Reading the response

Every answer is composed of discrete blocks. Each block carries its own metadata:

```json
{
  "text": "The email import pipeline begins with configuring email accounts...",
  "provenance_class": "HUMAN_AUTHORED_DOC",
  "confidence": 90,
  "evidence_links": [
    { "artifact_id": "email-processing-document-import", "path": "usage.md::Incoming Email" }
  ]
}
```

| Field | What it tells you |
|---|---|
| `provenance_class` | Where this claim comes from — code, docs, inference, or hypothesis |
| `confidence` | How well-supported the claim is (0–100, capped by provenance type) |
| `evidence_links` | The specific artifact and source location behind the claim |

A high-confidence `PRIMARY_EVIDENCE` block and a low-confidence `HYPOTHESIS` block
in the same answer are telling you different things about how much to trust each part.
Do not average them.

### Status values

| Status | Meaning |
|---|---|
| `OK` | Relevant artifacts found, answer synthesised |
| `WEAK_EVIDENCE` | Artifacts retrieved but support is thin — treat answer with caution |
| `NO_MATCH` | No relevant artifacts found — the question is outside build-time coverage |
| `ERROR` | System-level failure |

---

## The key trade-off

| | Generic repo RAG | repoLens |
|---|---|---|
| **Input** | Raw file chunks | Pre-distilled typed artifacts |
| **Coverage** | Everything in the repo | What was distilled at build time |
| **Cross-cutting answers** | Requires lucky chunk retrieval | Built-in — artifacts span components |
| **Provenance** | None | Per-block, with evidence links |
| **Hallucination on narrow detail** | High risk | Low risk — gaps return `NO_MATCH` |
| **Stale knowledge** | Immediate on re-index | Requires a rebuild |

The system deliberately accepts bounded coverage in exchange for structured,
evidence-backed, provenance-labelled answers. A `NO_MATCH` is honest signal —
not a failure.

---

## 2. How chunking and vectorising works

Before you can query anything, the repository has to be ingested. This section
explains what happens to a file between "it exists on disk" and "it can be retrieved
by a natural language question."

### Step 1 — Chunk the text

**Chunk size: 1500 characters, overlap: 200 characters** (configurable in `.env`).

That is roughly 1–2 substantial paragraphs of prose, or 30–50 lines of code. Not
one sentence, not a whole file.

The chunker tries to cut at meaningful boundaries in this priority order:

1. Double newline (paragraph boundary) — preferred
2. Single newline (line boundary) — fallback
3. Sentence end (`. ` `? ` `! `) — last resort
4. Hard cut at 1500 chars — only if nothing better was found

The **200-character overlap** means the end of one chunk is repeated at the start of
the next. This ensures a sentence straddling a boundary is not orphaned — both
neighbouring chunks have enough context to be meaningful when retrieved independently.

**Markdown gets special treatment:** the file is first split on headings (`##`, `###`),
and the current heading is prepended to every chunk as `[Section Name]\n...`. This is
why evidence links look like `usage.md::Incoming Email` — that section label was
stamped at chunk time, not inferred later.

### Step 2 — Attach metadata

No LLM decides the metadata. It is set deterministically in code at ingestion time.

**For docs:**

| Field | Value | Set by |
|---|---|---|
| `source_type` | `"doc"` | hardcoded |
| `provenance_class` | `"HUMAN_AUTHORED_DOC"` | hardcoded |
| `path` | relative file path | filesystem |
| `metadata.file` | filename | filesystem |

**For code:**

| Field | Value | Set by |
|---|---|---|
| `source_type` | `"code"` | hardcoded |
| `provenance_class` | `"PRIMARY_EVIDENCE"` | hardcoded |
| `path` | relative file path | filesystem |
| `metadata.label` | `entry_point` / `persistence` / `integration` / `representative` | scanner heuristics |
| `metadata.chunk_index` | 0, 1, 2… | chunker |

The `label` on code chunks tells the LLM what architectural role that file plays —
stamped at ingestion time, not guessed at query time.

There is also one special chunk: a `__repo_structure__` entry — a text summary of the
top-level folder and file structure of the whole repo, stored as a single
`DERIVED_FACT` chunk so the LLM always has a map of the project layout.

### Step 3 — Vectorise (embed)

Each chunk's text is sent to OpenAI's `text-embedding-3-small` model, which returns
**1536 floating-point numbers** — the embedding vector. This vector is a point in
1536-dimensional space where semantically similar texts land geometrically close
to each other.

That vector is stored in Postgres alongside the chunk text, in a `vector(1536)` column
powered by the `pgvector` extension.

### Step 4 — Retrieval at query time

When you ask a question, the question itself is embedded the same way (same model,
same 1536 dimensions). pgvector then runs a cosine similarity search:

```sql
ORDER BY embedding <=> %s::vector   -- <=> is the cosine distance operator
```

The chunks closest in vector space to your question surface first. "Closest" means
*semantically similar* — not keyword matching. This is why asking
*"how does mail processing work"* can retrieve a chunk about
*"email attachment consumption"* without those exact words appearing in either.

### The full picture

```
File on disk
    → parse text          (markdown / PDF / plain text / Python source)
    → chunk               (1500 chars, paragraph-aware, 200-char overlap)
    → stamp metadata      (source_type, provenance_class, path, label)
    → embed               (text-embedding-3-small → 1536 floats)
    → store               (Postgres + pgvector)

Query time:
    Your question
    → embed               (same model)
    → cosine search       (pgvector <=> operator)
    → top-N chunks returned as evidence context
```

The LLM plays no role in chunking or metadata assignment. It only enters later —
when retrieved chunks are assembled as context for artifact generation (build time)
or query synthesis (serve time).

---

## Appendix — Understanding provenance and confidence

### What "provenance" means

**Provenance** means: *where does this claim
come from, and how directly was it observed?* The word is used in museums and archives
in exactly the same sense — the provenance of a painting is its chain of ownership and
origin. Here it means: was this claim read directly from source code, inferred from
documentation, synthesised across multiple sources, or guessed?

### The five provenance classes

From most to least directly evidenced:

| Class | Meaning |
|---|---|
| `PRIMARY_EVIDENCE` | Directly present in source code, config, or schema — minimal interpretation |
| `HUMAN_AUTHORED_DOC` | Grounded in README, architecture docs, ADRs — written by project maintainers |
| `DERIVED_FACT` | Machine-extracted with low interpretation ("class X writes to table Y") |
| `DERIVED_INTERPRETATION` | Synthesised across multiple sources ("two ingestion pipelines exist") |
| `HYPOTHESIS` | Weakly supported inference or educated guess |

A single answer may mix classes across blocks. A `PRIMARY_EVIDENCE` block and a
`HYPOTHESIS` block in the same response are telling you different things. Do not
average them — read each block on its own terms.

### The confidence score — what it is and what it is not

The confidence value (0–100) is **not** a calibrated probability. A 70 here does not
mean the same as a 70 in a different project, or even necessarily the same 70 in the
next build of this same project. It is the LLM's self-assessment of how well-supported
a specific claim is, given the evidence it was shown.

The one hard constraint applied deterministically is the **provenance ceiling** — the
system rejects any artifact that exceeds it at validation time:

| Provenance class | Confidence ceiling |
|---|---|
| `PRIMARY_EVIDENCE` | 100 |
| `HUMAN_AUTHORED_DOC` | 90 |
| `DERIVED_FACT` | 85 |
| `DERIVED_INTERPRETATION` | 75 |
| `HYPOTHESIS` | 50 |

Within those ceilings, the rough meaning of the number is:

| Range | Rough meaning |
|---|---|
| 90–100 | Strong support, low ambiguity |
| 75–89 | Good support, some interpretation involved |
| 50–74 | Plausible, meaningful uncertainty |
| 25–49 | Weak support, significant interpretation |
| 0–24 | Speculative |

**The most useful way to read confidence in v1** is relative to the ceiling of its
class, not as an absolute number:

- `DERIVED_INTERPRETATION` at 75 → ceiling hit — "as confident as an interpreted claim can be declared"
- `DERIVED_INTERPRETATION` at 55 → mid-band — "genuine uncertainty, interpret with caution"
- `HYPOTHESIS` at 50 → ceiling hit — "as confident as a guess can be"
- `HYPOTHESIS` at 30 → weak guess even by hypothesis standards

### v1.5 — planned confidence improvements

The v1 score is anchored only by the provenance ceiling and the LLM's self-assessment.
v1.5 will add deterministic signals that further constrain the declared number:

- **Evidence count** — fewer supporting links → lower ceiling applied automatically
- **Evidence diversity** — all links from a single file → lower ceiling (one source is not strong corroboration)
- **Structural verification** — referenced file paths and symbols checked to exist in the repository tree; unverified references → confidence penalty
- **Conflict detection** — when documentation and code evidence appear to disagree, confidence is lowered and a `notes` warning is emitted rather than silently blending the two sources

The goal is not perfect probabilistic calibration — it is bounded, deterministically
constrained confidence that is harder for the LLM to overstate.

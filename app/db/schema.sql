CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS build_runs (
    id          UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
    status      VARCHAR(20) NOT NULL DEFAULT 'running',
    repo_path   TEXT,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    error       TEXT,
    stats       JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS build_audit (
    id                  UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id        UUID        NOT NULL REFERENCES build_runs(id),
    step                TEXT        NOT NULL,
    status              TEXT        NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED', 'PARTIAL')),
    message             TEXT        NOT NULL DEFAULT '',
    items_processed     INTEGER     NOT NULL DEFAULT 0,
    items_failed        INTEGER     NOT NULL DEFAULT 0,
    source_build_run_id UUID        REFERENCES build_runs(id),
    duration_ms         INTEGER,
    error               TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    modified_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by          TEXT        NOT NULL,
    modified_by         TEXT        NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_build_audit_build_run ON build_audit (build_run_id);
CREATE INDEX IF NOT EXISTS idx_build_audit_step ON build_audit (step);

-- build_run_steps is business-logic state — authoritative "current status of
-- step X for build Y," upserted in place. build_audit above is a pure
-- append-only log for humans; nothing in the app queries it for control flow.
CREATE TABLE IF NOT EXISTS build_run_steps (
    id               UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id     UUID        NOT NULL REFERENCES build_runs(id) ON DELETE CASCADE,
    step             TEXT        NOT NULL,
    status           TEXT        NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED', 'SKIPPED', 'PARTIAL')),
    items_processed  INTEGER     NOT NULL DEFAULT 0,
    items_failed     INTEGER     NOT NULL DEFAULT 0,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (build_run_id, step)
);

CREATE INDEX IF NOT EXISTS idx_build_run_steps_lookup ON build_run_steps (step, status, updated_at DESC);

-- evidence_chunks was replaced by evidence_document_chunks (richer schema, docs only)
DROP TABLE IF EXISTS evidence_chunks CASCADE;

CREATE TABLE IF NOT EXISTS evidence_document_chunks (
    id                          UUID         PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id                UUID         NOT NULL REFERENCES build_runs(id) ON DELETE CASCADE,
    file_name                   TEXT         NOT NULL,
    file_suffix                 TEXT,
    file_full_path              TEXT         NOT NULL,
    file_size_bytes             INTEGER      NOT NULL,
    file_checksum               TEXT         NOT NULL,
    file_authors                TEXT,
    file_date                   TEXT,
    file_provenance             TEXT         NOT NULL,
    file_provenance_sub         TEXT,
    file_language               TEXT         NOT NULL DEFAULT 'en',
    chunk_no                    INTEGER      NOT NULL,
    chunk_total                 INTEGER      NOT NULL,
    chunk_words                 INTEGER      NOT NULL,
    chunk_text                  TEXT         NOT NULL,
    chunk_header_categories     TEXT[],
    chunk_origin_page           INTEGER,
    chunk_origin_line_start     INTEGER,
    chunk_origin_line_end       INTEGER,
    model                       TEXT         NOT NULL CHECK (model <> ''),
    model_main_responsibilities TEXT[]       NOT NULL CHECK (cardinality(model_main_responsibilities) > 0),
    model_keywords              TEXT[]       NOT NULL CHECK (cardinality(model_keywords) > 0),
    embedding_text              TEXT         NOT NULL,
    embedding                   vector(1536) NOT NULL,
    created_at                  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    modified_at                 TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by                  TEXT         NOT NULL,
    modified_by                 TEXT         NOT NULL,
    UNIQUE (build_run_id, file_full_path, chunk_no)
);

CREATE TABLE IF NOT EXISTS artifacts (
    id               UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
    artifact_id      TEXT        UNIQUE NOT NULL,
    artifact_type    VARCHAR(20) NOT NULL CHECK (artifact_type IN ('FEATURE', 'ARCHITECTURE', 'FLOW', 'REPO_SUMMARY')),
    title            TEXT        NOT NULL,
    summary          TEXT        NOT NULL,
    provenance_class VARCHAR(30) NOT NULL,
    confidence       INTEGER     NOT NULL CHECK (confidence >= 0 AND confidence <= 100),
    evidence_links   JSONB       NOT NULL DEFAULT '[]',
    tags             TEXT[]      NOT NULL DEFAULT '{}',
    raw_json         JSONB       NOT NULL,
    build_run_id     UUID        REFERENCES build_runs(id),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS artifact_embeddings (
    id           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    artifact_id  TEXT NOT NULL REFERENCES artifacts(artifact_id) ON DELETE CASCADE,
    embedding    vector(1536),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rejected_artifacts (
    id                   UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id         UUID        REFERENCES build_runs(id),
    target_artifact_type VARCHAR(20),
    target_concept       TEXT,
    attempted_output     TEXT,
    validation_error     TEXT        NOT NULL,
    retry_count          INTEGER     NOT NULL DEFAULT 0,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS evidence_source_code (
    id                          UUID         PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id                UUID         NOT NULL REFERENCES build_runs(id) ON DELETE CASCADE,
    file_name                   TEXT         NOT NULL,
    file_suffix                 TEXT,
    file_full_path              TEXT         NOT NULL,
    file_size_bytes             INTEGER      NOT NULL,
    file_checksum               TEXT         NOT NULL,
    source_code_lines           INTEGER      NOT NULL,
    source_code                 TEXT         NOT NULL,
    source_code_type            TEXT         NOT NULL DEFAULT '',
    source_code_subtype         TEXT         NOT NULL DEFAULT '',
    source_code_imports         TEXT[]       NOT NULL DEFAULT '{}',
    source_code_symbols         TEXT[]       NOT NULL DEFAULT '{}',
    source_code_language        TEXT,
    model                       TEXT         NOT NULL,
    model_summary               TEXT         NOT NULL,
    model_main_responsibilities TEXT[]       NOT NULL DEFAULT '{}',
    model_keywords              TEXT[]       NOT NULL DEFAULT '{}',
    embedding_text              TEXT         NOT NULL,
    embedding                   vector(1536) NOT NULL,
    created_at                  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    modified_at                 TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by                  TEXT         NOT NULL,
    modified_by                 TEXT         NOT NULL,
    UNIQUE (build_run_id, file_full_path)
);

-- HNSW indexes work well even with small datasets (unlike ivfflat)
CREATE INDEX IF NOT EXISTS idx_doc_chunks_embedding
    ON evidence_document_chunks USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_doc_chunks_build_run
    ON evidence_document_chunks (build_run_id);

CREATE INDEX IF NOT EXISTS idx_doc_chunks_provenance
    ON evidence_document_chunks (file_provenance);

CREATE INDEX IF NOT EXISTS idx_artifact_embedding
    ON artifact_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_artifacts_type
    ON artifacts (artifact_type);

CREATE TABLE IF NOT EXISTS rejected_evidence (
    id                         UUID         PRIMARY KEY DEFAULT uuid_generate_v4(),
    build_run_id               UUID         NOT NULL REFERENCES build_runs(id) ON DELETE CASCADE,
    source_type                TEXT         NOT NULL,
    rejected_model_output      TEXT         NOT NULL,
    rejected_reason            TEXT         NOT NULL,
    rejected_validation_errors TEXT[]       NOT NULL DEFAULT '{}',
    attempt_count              INTEGER      NOT NULL,
    file_full_path             TEXT         NOT NULL,
    file_suffix                TEXT         NOT NULL,
    file_lines                 INTEGER      NOT NULL,
    file_size                  INTEGER      NOT NULL,
    chunk_no                   INTEGER      NOT NULL DEFAULT 0,
    model                      TEXT         NOT NULL,
    rejected_model_input       TEXT         NOT NULL DEFAULT '',
    created_at                 TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    modified_at                TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by                 TEXT         NOT NULL,
    modified_by                TEXT         NOT NULL,
    UNIQUE (build_run_id, file_full_path, chunk_no)
);

CREATE INDEX IF NOT EXISTS idx_source_code_embedding
    ON evidence_source_code USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_source_code_build_run
    ON evidence_source_code (build_run_id);

CREATE INDEX IF NOT EXISTS idx_source_code_language
    ON evidence_source_code (source_code_language);

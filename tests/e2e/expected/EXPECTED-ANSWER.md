# Expected Answers — Curated Benchmark for Complex Flow Evaluation

These answers were produced by direct inspection of the paperless-ngx source code.
They are the ground truth against which RAG-produced answers are evaluated.

**Important for interview framing:**
> "These are expert-authored expected answers derived from manual source inspection,
> forming a small offline benchmark. They are used as reference for both semantic
> similarity scoring and LLM-as-judge evaluation."

---

## Flow 1: Document Consumption Pipeline

**Query asked of the RAG:**
> "Walk me through the full document consumption pipeline in paperless-ngx, from when a file enters the system to when it is stored and indexed."

**Source files inspected:**
- `src/documents/tasks.py` — `consume_file` Celery task (lines 146–230)
- `src/documents/consumer.py` — `ConsumerPlugin`, `WorkflowTriggerPlugin`, `ConsumerPreflightPlugin`
- `src/documents/barcodes.py` — `BarcodePlugin`

### Expert answer

The document consumption pipeline is orchestrated by the `consume_file` Celery task in `tasks.py`. It runs a **sequential plugin chain**, where each plugin receives and may modify a `DocumentMetadataOverrides` object passed along to the next.

**Plugin execution order (for a new top-level document):**

1. **`ConsumerPreflightPlugin`** — validates the file exists, checks file type support, detects duplicates via checksum and ASN (archive serial number).
2. **`AsnCheckPlugin`** (first pass) — verifies the ASN is unique before barcode processing alters it.
3. **`CollatePlugin`** — handles double-sided scanning: pairs odd and even pages from split scans.
4. **`BarcodePlugin`** — detects barcodes in the document. If a separator barcode is found, the document is split into sub-documents. Each sub-document is queued as a new `consume_file` task with `root_document_id` set. The plugin raises `StopConsumeTaskError` to stop the parent pipeline, since child tasks take over.
5. **`AsnCheckPlugin`** (second pass) — re-runs after barcode processing may have extracted a new ASN from a barcode.
6. **`WorkflowTriggerPlugin`** — runs pre-consumption workflow triggers (`WorkflowTrigger.WorkflowTriggerType.CONSUMPTION`). Matching workflow rules assign metadata overrides (tags, document type, correspondent, owner, permissions) before the document is saved.
7. **`ConsumerPlugin`** — the main persistence plugin:
   - Runs **pre-consume script** (if `PRE_CONSUME_SCRIPT` is configured) as a subprocess, passing file paths via environment variables.
   - Selects a parser via `get_parser_registry()` based on MIME type.
   - Decides whether to produce a PDF/A archive via `should_produce_archive()`: always yes if `requires_pdf_rendition`; configurable via `ARCHIVE_FILE_GENERATION` (always/never/auto); for `auto`, scanned PDFs and images get archives, born-digital PDFs (tagged or text-rich) do not.
   - Runs the parser (OCR via Gotenberg/Tesseract for images/scanned PDFs; text extraction for born-digital).
   - Saves the document record to the database inside a transaction.
   - Moves files to their final storage paths using a `FileLock` for concurrency safety.
   - Runs **post-consume script** if configured.
   - Fires `document_consumption_finished` signal → triggers post-consumption workflows.
   - Updates the **Tantivy search index** via `get_backend().add_or_update(document)`.
   - Optionally updates the **LLM index** if `AI_LLM_INDEX_ENABLED` is set.

**Plugin short-circuit:** Any plugin can raise `StopConsumeTaskError` with a message to exit the pipeline cleanly without error (used by `BarcodePlugin` when splitting).

**Entry points that trigger `consume_file`:**
- Consumption directory file-system watcher (managed via `paperless.consumers` and the `document_consumer` management command)
- REST API document upload (`documents/views.py`)
- Email import (`paperless_mail/mail.py` — see Flow 2)
- Direct Celery dispatch

**Expected artifact IDs in RAG that should be retrieved:**
- `document-upload-consumption-flow` (FLOW)
- `consumer-architecture` (ARCHITECTURE)
- `task-processor-architecture` (ARCHITECTURE)
- `customizable-workflows-and-triggers` (FEATURE) — for workflow plugin step

**Key concepts that must appear in a correct RAG answer:**
`consume_file`, `plugin`, `celery`, `task`, `barcode`, `workflow`, `pre-consume`, `post-consume`, `ocr`, `archive`, `tantivy`, `index`, `parser`

---

## Flow 2: Email Import and Document Consumption

**Query asked of the RAG:**
> "How does paperless-ngx import documents from email accounts? Describe the full flow from scheduled polling to document storage."

**Source files inspected:**
- `src/paperless_mail/tasks.py` — `process_mail_accounts` Celery task
- `src/paperless_mail/mail.py` — `MailAccountHandler`, `queue_consumption_tasks`, `apply_mail_action`
- `src/documents/tasks.py` — `consume_file` (called as sub-task)

### Expert answer

Email document import is initiated by the `process_mail_accounts` Celery task in `paperless_mail/tasks.py`. It is typically scheduled to run periodically.

**Full flow:**

1. **`process_mail_accounts` task** iterates over all configured `MailAccount` objects (or a filtered subset by IDs). For each account, it calls `MailAccountHandler().handle_mail_account(account)`.

2. **`MailAccountHandler.handle_mail_account()`:**
   - Opens an IMAP connection using `get_mailbox()`, which selects the correct transport (plain `MailBoxUnencrypted`, `MailBoxStartTls`, or `MailBox` with SSL) based on `account.imap_security`.
   - If the account uses OAuth2 (`account.is_token`) and the token has expired, it attempts a token refresh via `PaperlessMailOAuth2Manager` before proceeding. If refresh fails, the account is skipped.
   - Authenticates: for OAuth2 accounts, uses `XOAUTH2`; for password accounts, uses standard login or falls back to `AUTH=PLAIN` for non-ASCII passwords.
   - Iterates enabled rules in order (`rule.order`). If a rule's `stop_processing` flag is set and documents were found, processing stops at that rule.

3. **`_handle_mail_rule()`** for each rule:
   - Selects the IMAP folder specified by the rule (also pre-selects the move destination for MOVE actions, ensuring it exists).
   - Builds IMAP search criteria from rule filters: `filter_from`, `filter_to`, `filter_subject`, `filter_body`, `maximum_age`. Action-specific criteria are added (e.g., `seen: False` for MarkRead to avoid re-processing).
   - Fetches matching messages via `imap_tools` in bulk.
   - For each message: runs configured message **preprocessors** (currently: `MailMessageDecryptor` for S/MIME or PGP).
   - Skips messages already in `consumed_messages` (deduplication within a session) or `ProcessedMail` records (DB deduplication across runs).
   - For each valid attachment (MIME type supported, not already consumed): creates a `ConsumableDocument` with metadata overrides derived from the rule (title from subject or filename, correspondent from sender name/email, tags, document type, owner).
   - Collects `consume_file.s(...)` Celery task signatures for all attachments in the message.

4. **Celery `chord` orchestration** (`queue_consumption_tasks()`):
   - All `consume_file` task signatures for a message run **in parallel** as the chord header.
   - `apply_mail_action` runs as the chord **body** — it executes only after ALL attachment consumption tasks have completed successfully.
   - An `error_callback` is attached: if any consumption task fails, it creates a `ProcessedMail` record with `status="FAILED"` and the traceback.

5. **`apply_mail_action()`:**
   - Reconnects to the mailbox and applies the rule's configured action on the message UID: `DELETE`, `MARK_READ`, `MOVE`, `FLAG`, or `TAG` (including Apple Mail color tags and Gmail labels).
   - On success, creates a `ProcessedMail` record with `status="SUCCESS"` — this prevents future runs from processing the same message.

6. Each `consume_file` task then proceeds through the full document consumption pipeline (see Flow 1).

**Architectural highlights:**
- The `chord` pattern guarantees the mail action (e.g., mark as read) only happens after **all** attachments are successfully consumed — atomicity at the mail level.
- `ProcessedMail` is the deduplication gate: without it, a periodic task would reprocess the same emails every run.
- Security: `get_mailbox()` checks that IMAP server hostnames do not resolve to private/internal IPs (SSRF protection) unless `EMAIL_ALLOW_INTERNAL_HOSTS` is set.

**Expected artifact IDs in RAG that should be retrieved:**
- `email-import-processing-flow` (FLOW)
- `email-processing-document-import` (FEATURE)
- `task-processor-architecture` (ARCHITECTURE) — for Celery chord pattern

**Key concepts that must appear in a correct RAG answer:**
`celery`, `imap`, `account`, `rule`, `attachment`, `consume_file`, `chord`, `action`, `mark read`, `processed mail`, `oauth`, `schedule`, `filter`

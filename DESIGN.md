# System Design & Architecture (`DESIGN.md`)

## 1. Business Problem & Plug-and-Play Vision
Small and mid-sized software agencies face severe margin compression: custom websites and SaaS configurations that previously billed at $2,000 now face $200 price expectations. Writing code is no longer the bottleneck—human operational overhead is:
1. **Product Knowledge Lookup:** Support staff spend 10–20 minutes searching hundreds of help articles and UI screenshots for exact menu settings, while documentation updates daily.
2. **Customer Inbox Triage:** Consultants manually classify emails, verify product capabilities, draft responses in the company voice, and track follow-ups.
3. **Meeting-to-Scope Translation:** Sales and engineering leads spend days turning vague client calls ("make search faster and more engaging") into structured requirements, feasibility checks, hour estimates, and change orders.

Rather than hardcoding a single-tenant bot, this platform is built as a **plug-and-play multi-tenant agency system** partitioned by `workspace_id` (`brilliant-directories` by default). Any software or service business can onboard by pointing Task 1 at its own sitemap URL, loading its email templates into Task 2, and uploading client transcripts to Task 3.

---

## 2. System Architecture & Cross-Service Contracts

    +-----------------------------------------------------------------------------------+
    |                     UNIFIED WEB DASHBOARD (frontend/index.html :3000)             |
    |        [Hannah: Knowledge Chat]   [Mailo: Inbox Review]   [EstimMate: Scope]      |
    +-----------------+------------------------+------------------------+---------------+
                      | HTTP/JSON              | HTTP/JSON              | HTTP/JSON
                      v                        v                        v
    +---------------------------------+  +-----------------------+  +-----------------------+
    | TASK 1: KNOWLEDGE BRAIN (:8001) |  | TASK 2: INBOX (:8002) |  | TASK 3: SCOPE (:8003) |
    | Python 3.10 · FastAPI · Async   |  | Strict TypeScript     |  | Python 3.10 · FastAPI |
    | - Polite Sitemap Crawler        |  | - Express + Zod       |  | - 5-Agent Pipeline    |
    | - Claude Vision Screenshot OCR  |  | - 50-Email Dataset    |  | - 3 Client Transcripts|
    | - Hybrid RAG (0.7 Vec + 0.3 BM25|  | - Prompt-Inj Guard    |  | - Config-Before-Code  |
    | - Daily Incremental Diff Sync   |  | - Style Rules + Rollbk|  | - Baseline Diff Engine|
    | - Human Escalation Loop         |  | - 20-Approval Gate    |  | - Human Approval Gate |
    +----------------+----------------+  +-----------+-----------+  +-----------+-----------+
                     ^                               |                          |
                     |         POST /query           |        POST /query        |
                     +-------------------------------+--------------------------+
                                   (Strict HTTP Decoupling — Zero Shared Imports)

### Why Task 1 Is an Independent HTTP Service
- **Strict Decoupling:** Task 2 (TypeScript) and Task 3 (Python) never import Task 1's SQLite or ChromaDB modules. All cross-service queries flow through `POST [http://127.0.0.1:8001/query](http://127.0.0.1:8001/query)`.
- **Single Source of Truth:** When a daily sitemap sync updates an article or a human expert resolves an escalation in Task 1, both the Inbox Agent and Meeting-to-Scope Feasibility Agent immediately inherit the updated knowledge with zero re-indexing.
- **Graceful Degradation:** If Task 1 times out or returns `insufficient_evidence`, Task 2 flags the draft for human review and Task 3 marks the requirement `needs_clarification` rather than hallucinating product capabilities.

---

## 3. Component Design Decisions

### Task 1 — Knowledge Brain (`task1-knowledge-brain/`)
- **Storage (`SQLite + ChromaDB`):** SQLite (`knowledge_brain.sqlite`) stores the ingestion manifest (`url`, `content_hash`, `last_modified`, `status`), parsed article sections, cached Vision descriptions (`llm_cache`), and human escalations. ChromaDB stores dense vector embeddings (`all-MiniLM-L6-v2`) paired with an in-memory BM25 lexical index (`rank_bm25`).
- **Why Hybrid Retrieval (`0.7` Dense + `0.3` Lexical):** Pure vector search handles paraphrased user questions ("how do I charge members yearly?"), while BM25 preserves exact matches for Brilliant Directories admin menu paths (`Settings >> General Settings >> Social Media`).
- **Multimodal Screenshot Pipeline:** Images under `4KB` (spacer GIFs, social icons) are skipped. Tutorial screenshots are analyzed via `claude-haiku-5-5` Vision with a strict anti-hallucination prompt instructing the model to record uncertainty if labels are illegible, then indexed alongside their parent heading.
- **Human Escalation & Versioned Memory:** Queries scoring below `0.32` confidence return `status: "insufficient_evidence"`, set `needs_human: true`, and create an open escalation ticket. When an expert submits a verified answer via `POST /escalations/{id}/resolve`, it is stored as a versioned knowledge record (`global_policy` or customer-scoped) and indexed into ChromaDB.

### Task 2 — Inbox Agent (`task2-inbox-agent/`)
- **Strict TypeScript & Schema Validation:** Compiled with `"strict": true` (`tsc --noEmit`). Every incoming email, classification output, draft response, and feedback submission is validated at runtime with Zod schemas.
- **7-Category Intent & Risk Router:** Classifies emails into `how_to`, `troubleshooting`, `project_request`, `refund_cancellation`, `complaint`, `quote_request`, and `follow_up`. Routine `how_to` queries route to `claude-haiku-5-5`; high-risk complaints, refunds, and project scopes escalate to `claude-sonnet-5-5`.
- **Earned Autonomy (20-Consecutive-Approval Rule) & Circuit Breaker:**
  - "Without changing" is defined by normalized whitespace comparison between `draftBody` and `finalBody`.
  - Reaching **20 consecutive unedited approvals** unlocks `autoSendEligible = true` for low-risk categories (`how_to`, `follow_up`).
  - **Hard Policy Blocks:** `refund_cancellation`, `complaint`, `quote_request`, and `project_request` are permanently blocked from auto-send regardless of streak count.
  - **Revocation:** Any human edit or post-send incident (`POST /incidents`) immediately resets the category streak to `0` and revokes autonomy.
- **Versioned Style Rules & Rollback:** Human corrections can be codified into versioned style rules (`POST /style-rules`) with one-click rollback (`POST /style-rules/rollback`) if evaluation metrics regress.

### Task 3 — Meeting to Scope (`task3-meeting-to-scope/`)
- **5-Stage Multi-Agent Orchestration:**
  1. **Transcript Analyst (`claude-haiku-5-5`):** Splits long transcripts into overlapping chunks, preserving speaker turns and timestamps while separating confirmed facts from vague wishes ("make search faster and more engaging").
  2. **Product Feasibility Agent (`Task 1 HTTP API + claude-haiku-5-5`):** Queries Task 1 for every requirement to classify it as `existing_configuration`, `existing_feature_with_limitation`, `potential_custom_development`, or `needs_clarification`, computing `config_before_code_hours_saved`.
  3. **Scope Agent (`claude-sonnet-5-5`):** Generates a structured 10-section Scope of Work (objective, problem, requirements, solution, deliverables, explicit exclusions, assumptions, acceptance criteria, client responsibilities, risks).
  4. **Estimation Agent (`claude-sonnet-5-5`):** Decomposes deliverables into granular engineering tasks with `low_hours`, `likely_hours`, and `high_hours` ranges and configurable hourly rates.
  5. **Proposal & Review Agent (`claude-sonnet-5-5`):** Synthesizes the client-ready markdown proposal and cross-checks that no unverified feasibility item is promised as a fixed commitment.
- **Approved-Baseline Scope Diff Engine:** When Meeting C arrives (`meeting_c_followup.txt`), `POST /projects/{id}/diff` compares the new requirements strictly against the **human-approved baseline** (never against unapproved drafts), surfacing added features (ZIP-code radius + 3-specialty multi-select), removed features (Verified badge sorting), timeline shifts (Jan 22 -> Jan 8), and net hour deltas (`61.0h -> 54.0h`, `-7.0h`).

---

## 4. Features Deliberately Dropped & Why
1. **Live SMTP / Gmail OAuth Sending:** Dropped in favor of a deterministic simulated inbox and delivery log so reviewers can test auto-send and rollback safely without sending real emails.
2. **Automatic LLM Fine-Tuning on Edits:** Dropped because fine-tuning on small edit counts causes catastrophic forgetting and cannot be rolled back instantly; versioned prompt rules with regression testing provide auditable, reversible self-improvement.
3. **Full 800-Article Ingestion on First Boot:** Pre-seeded 22 representative Brilliant Directories articles + screenshots so `start.bat` boots in under 5 seconds and stays well within the $5 API credit allocation, while retaining the full resumable sitemap crawler via `POST /ingestion/run`.

---

## 5. Known Limitations & Next Steps
- **Limitations:** BM25 index rebuilds in memory on startup (fast for <5,000 chunks, but should move to SQLite FTS5 or Postgres `pgvector` + `tsvector` at >50,000 chunks); PDF/DOCX export currently outputs structured Markdown/JSON.
- **Next Steps:** Add SQLite FTS5 persistence for lexical search, webhook listeners for live Gmail/HelpScout threads, and branded PDF SOW generation after human approval.

# Evaluation report | local development run

## What the numbers measure

On December 13, 2026 the local HTTP workflows passed **56 of 60 known checks** after the import finished. The three fixtures contain 20 checks each. The runner copied the knowledge database into a temporary directory and cleared drafts, feedback counts, questions and scopes in the copy. See [case results](evals/offline.jsonl) and [runner](evals/run.py).

| Workflow | Checks passed | Median | 95th percentile | Model calls | Estimated API cost |
|---|---:|---:|---:|---:|---:|
| Knowledge | 18/20 | 31.75 ms | 62.15 ms | 0 | $0 |
| Inbox | 20/20 | 63.46 ms | 83.10 ms | 0 | $0 |
| Scope | 18/20 | 68.99 ms | 256.00 ms | 0 | $0 |

The totals measure a narrow set of behaviors. They cannot establish live model accuracy, API latency or production cost. Timings include the in-process request, SQLite work and nested knowledge calls. They exclude browser rendering, initial import, setup and external mail delivery. The 95th percentile uses the nineteenth sorted observation of twenty.

The sitemap listed 1,560 article URLs. The first pass saved 1,558 records. The second pass visited two outstanding URLs, recorded a video-only page without using it for answers, and excluded a 404. The final index contained 1,559 records and 6,237 image links. A clean copy with just six starter notes passed 12, 20 and 11 checks. An [intermediate run](evals/development.jsonl) with a partial index passed 19, 20 and 18. As the index grew, one general-settings query no longer cleared the excerpt threshold.

### Scoring rules

- Knowledge sends a question to the real query endpoint and checks whether the response contains any sources when the expected answer is available. It also checks abstention on unsupported questions. A misleading excerpt can earn a pass.
- Inbox calls the draft endpoint and compares the category to the expected label. A flagged risk must require review. Correct routing alone says little about usefulness or tone. The test does not award points for fluency.
- Scope calls the meeting pipeline with brief requests. It checks a configuration, clarification or custom-work label. For a change case it first creates and approves a baseline, then checks for a difference. A limited existing feature is mapped to clarification. For the export test, the expected HTTP status is 403. These checks do not establish that an entire proposal is correct.

### Failures and changes

An early run passed 19, 18 and 11 cases. The system classified a custom-domain SSL warning as new project work. Another troubleshooting request contained the word development. Giving failure signals priority and narrowing project phrases corrected these errors. The local scope extractor gained domain, review, maps and export topics. The revised 57/60 is a development result on cases used to make changes. It is optimistic as an estimate of performance on unseen cases.

A browser check exposed an additional failure. A hosting question returned the right article but opened with an alternate deployment option. Selecting introductory yes or no statements when the title closely matches gave a direct answer. The source-presence check alone missed this.

| Remaining miss | Observed behavior | Improvement to test |
|---|---|---|
| Knowledge 6, website branding | No supported excerpt | Evaluate synonyms for branding and logos on fresh articles |
| Knowledge 7, general configuration | No supported excerpt | Compare title and paragraph matches on broad requests |
| Scope 14, member chatbot | Clarification instead of custom | Ask what profile fields can be used and estimate discovery separately |
| Scope 18, companion app | Clarification instead of custom | Ask about platforms and push provider before pricing |

## Reliability and human control

Run `python -m unittest discover -s tests -v`. Ten tests passed in isolated databases. They cover article removal, recovering an unknown answer after teaching, image URL association, caption retrieval, rejection of invalid model citations, high-risk mail, feedback withdrawal, the approval threshold, baseline restrictions and scope revisions. The review test submits 20 distinct drafts, checks that the threshold opens only on the twentieth, edits the next and retries the same approval. The scope test verifies blocked export, approval, preserved mobile work, removed badges, arithmetic and a new draft. These checks do not validate a vision model or external delivery.

An additional Windows OCR pilot processed 36 screenshot candidates. The index stored 34 captions. A social media image query returned three associated screenshots with text. This measures ingestion coverage on a small sample. It does not establish transcription accuracy.

## Required live comparison remains open

The proposed tiers are the configured Claude Haiku and Sonnet models. Neither was measured in this run. The two model identifiers and per-token rates are configurable assumptions from the original project. Verify access and current billing before using them. Do not use the retired report's costs for this version.

1. Finish or freeze the index. Prepare a new evaluation folder or archive prior private results. Set local live configuration and a budget that covers the intended run.
2. Run `python -m evals.run --live`. Both tiers receive the same questions and the same database snapshot. A tier override applies to nested calls too. The runner saves each completed case in `evals/live.jsonl`. An interrupted comparison is incomplete. Check the number of cases per tier before comparing.
3. For each workflow and tier count correct cases, compute median and 95th percentile time, and divide total usage cost by completed cases. Per-call USD equals input tokens times input rate plus output tokens times output rate, divided by one million. The runner's temporary ledger is separate from the app after the snapshot. Check the provider balance before repeating.
4. Review replies for unsupported claims and accidental commitments. For knowledge, verify the quoted lines support each answer. For meetings, compare extracted work with a human list, absolute hour errors with a developer estimate and changes with the agreed baseline. Retain failures. Require 20–30 paired cases per routing decision, including separate screenshot and long-transcript checks before claiming those choices are justified.

No live winner has been selected. The next decision depends on quality first, then cost and speed among options with acceptable safety and evidence quality.

# Consult Desk | Design decisions

## 1. What the customer pays for

A directory owner asks whether the team can change member search. The expensive mistake is promising a delivery date before anyone checks what the existing product can do. A second mistake is charging for a custom feature that is already a setting. A third is losing the original agreement after a follow-up call.

The product puts evidence next to the decision. A support person can open the article behind a suggestion. A reviewer can change a reply and withdraw the example later. A consultant can keep the first agreed scope, price a revision and explain which items changed. The interface uses the names of those everyday tasks. Model and import settings stay out of the main workflow.

### Architecture

```
                 Shared browser interface
                 /           |           \
       Knowledge           Inbox        Projects
       /brain/*          /inbox/*       /scope/*
           ^                 |              |
           |                 +------+-------+
           |                        |
           +---- POST /query <--- brain_client.lookup
           |
    SQLite FTS5 + reviewed answers <--- sitemap and images

    Each workflow -> core.ask -> Claude Messages (live only)
    SQLite also stores reviews, scope versions and usage.
```

The single FastAPI process runs on localhost. Both clients use HTTPX to issue a JSON request against the Knowledge Brain ASGI app. This exercises the HTTP contract without two extra ports. Setting BRAIN_URL to a separately hosted brain root uses network HTTP. A remote deployment must account separately for provider charges on that server.

All three tasks use Python under the assignment's Python option. A shared language reduces setup and makes a live change easier to trace. The old TypeScript inbox, Node dependencies, generated logs and prior benchmark claims were left out of this branch. The browser handles display and interactions. Review policies and money calculations run on the server.

## 2. Finding and correcting a fact

The source is the [Brilliant Directories sitemap](https://support.brilliantdirectories.com/support/sitemap.xml). The importer accepts article links from this host. It compares modification stamps against each durable record. A successful page and its search entry commit together. Failures remain eligible on the next pass. The first import waits at least one second between pages, retries transient errors and stops after ten page failures. A daily check runs while the application is open. A stopped laptop cannot refresh itself.

A missing URL leaves both storage and search. A sudden disappearance of more than 40% of a substantial index stops reconciliation for review. This trades short-term freshness for protection against a partial sitemap. Articles without timestamps are checked again. A publisher that silently replaces an image without changing the page timestamp can leave a caption stale.

The parser keeps the article title, category, folder, body and image links. When vision is enabled, the model describes visible controls. Unreadable images receive no searchable caption. Image analysis is opt-in because a single article can have many screenshots. The index separates image links, checks and searchable captions. A resumable Windows job groups identical attachment URLs, processes public Freshdesk images with bounded concurrency and saves batches of 24. The same URL can appear on several pages. Refreshed articles retain captions for unchanged attachment URLs. Unsupported files and images with no useful text stay out of search. A separate paid pass can describe low-text images. OCR reads labels but cannot verify which options are selected.

SQLite full-text search ranks article titles and bodies. A second pass selects an excerpt using word overlap. Direct yes or no answers near the beginning deserve priority when the title closely matches the question. The system can miss paraphrases or overvalue common words. Semantic retrieval is a future experiment against a fixed set of paraphrases.

In live mode Claude receives numbered excerpts and returns an answer and citation numbers. The server rejects references outside the supplied set. A valid reference can still support the wrong claim. Human inspection remains important. A missing answer opens a deduplicated question. A specialist can add a reusable answer or close the case through the API without indexing it. Downstream lookups suppress duplicate ticket creation.

### API example

POST JSON to `/brain/query` with `{"question":"How do I open webmail?","create_ticket":true}`. Check status for `answered` or `human_required`. Each source contains a title, URL, excerpt, origin and any captioned image references. Expert sources use internal identifiers. Read open tickets at `GET /brain/tickets`. Resolve one with `POST /brain/tickets/1/resolve` and `{"answer":"Reviewed guidance here","reusable":true}`. Invalid input returns 422. A closed ticket returns 404.

## 3. What a human approval means

The inbox accepts a sample or a new body. It classifies intent, asks the knowledge service and uses up to two active prior responses from the category for tone. In live mode examples influence wording. In local mode the demonstration adapts a greeting. There is no model retraining. Human edits supply future examples. A reviewer can remove an example or flag an incident in the outbox.

A qualifying streak requires distinct messages in the same category with unchanged drafts. The server compares trimmed text, preserves case and interior whitespace, and checks the review state in a transaction. A normalized body fingerprint blocks duplicate approval even after regenerating a draft. This conservative shortcut can also block two legitimate customers who happen to write the same message. A real mail adapter should use provider message IDs.

Only routine, supported how-to messages can qualify. On the twentieth qualifying review the category becomes eligible. Human edits, escalation, withdrawal, incidents or unsafe replies reset that category. The product deliberately keeps deliveries in a local outbox. Connecting a live mailbox would require identity checks, clear permission and a delivery audit trail. A draft is never proof of a delivered email.

### From discussion to change order

The analyst reads overlapping blocks of long transcripts and returns requirements with source quotations. For blocks of 500 characters or more, the model selects numbered passages and the server copies their text. Live quotes must appear in the original block. A reviewer still has to check relevance. Keys connect follow-up changes to baseline items. The estimator checks the knowledge API and distinguishes configuration, custom work and questions. Unclear work has zero priced hours. Zero means excluded pending clarification, never a promise to deliver for free.

The proposal builder multiplies each item's hours by the rate, sums costs, retains unmentioned baseline items and lists removals. Added and changed work receives a separate review label. A version starts as a draft. Download requires its own approval. The earlier approval cannot authorize a new export. A person can still copy preview text, so this is a workflow control for a trusted local user.

## 4. Trade-offs and next steps

The live default is Haiku across all workflows. On the paired development set it matched or exceeded Sonnet's pass count in each group with lower cost and median latency. See [the results](EVALS.md) for the limits of that comparison. Both choices share the same validation and human review gates. The evaluation runner overrides routing for each comparison. The shared prompt version is stored with token usage. Git retains prompt changes.

I chose a local database, editable text and Markdown export to keep the demo inspectable. Multi-user accounts, an SMTP connector, calendar integration, branded PDF templates and vector infrastructure would add setup before testing the central decisions. The immediate next work is to assess evidence quality, estimate error and repeated edits on fresh client examples.

The current product assumes one trusted user, one help center and one currency. Provider timeouts, missing sources, bad estimates and ambiguous change descriptions require human review. Current safeguards cannot guarantee correctness or perfectly detect malicious input. Before wider deployment I would add organization isolation, data retention controls, per-user approval records, cross-project tests and a second review for expensive changes.

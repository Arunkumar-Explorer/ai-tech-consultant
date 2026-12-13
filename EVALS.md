# Evaluation report | December 13, 2026

## Which model should run by default?

Haiku 5.5 passed **83 of 90** development checks across four groups. Sonnet 5.5 passed **82 of 90**. Both totals use the revised scope run. Haiku costs less in every group and had the lower median time in each, so Consult Desk uses it by default. The one-case difference is weak evidence about quality. These are known development examples and the scope prompt changed after inspecting failures. The score cannot predict an employer's hidden tests.

| Workflow | Model | Passed | Median ms | p95 ms | Estimated USD per case |
|---|---|---:|---:|---:|---:|
| Questions | Haiku | 21/25 | 1746 | 2405 | 0.000116 |
| Questions | Sonnet | 20/25 | 1882 | 2538 | 0.002345 |
| Screenshots | Haiku | 19/20 | 1945 | 2485 | 0.000282 |
| Screenshots | Sonnet | 19/20 | 2148 | 2922 | 0.005677 |
| Inbox | Haiku | 22/23 | 2187 | 4093 | 0.000167 |
| Inbox | Sonnet | 22/23 | 2573 | 5211 | 0.003534 |
| Revised scope | Haiku | 21/22 | 5528 | 13687 | 0.000432 |
| Revised scope | Sonnet | 21/22 | 5572 | 17571 | 0.009035 |

The [first run](evals/paired-live.jsonl), [revised scope run](evals/scope-recheck.jsonl) and [image results](evals/screens.jsonl) include timings, checks and individual model calls. Each tier receives the same inputs, including nested knowledge calls. This compares end-to-end workflows. It cannot isolate the contribution of a single stage. Two endpoint cases can run concurrently. Times include API calls, local database work and any baseline creation. Image times exclude downloading the image. The 95th percentile uses the nearest rank.

Estimates use recorded tokens multiplied by input and output rates per million tokens. The rates in USD were 0.10 and 0.50 for Haiku and 2 and 10 for Sonnet. The comparison excludes indexing, browser rendering and human review. Failed calls with missing usage can make estimates incomplete. Check provider billing for actual charges.

## How the examples were scored

The [case file](evals/paired.json) and [runner](evals/compare.py) define the checks. A case passes only when every applicable check passes.

- **Knowledge.** Known answers require an expected article ID and a fact pattern. Unsupported questions must open a ticket without sources. Haiku missed cases 8, 16, 19 and 22. Sonnet also missed 3. Another relevant article can still fail the exact ID check. A matching phrase cannot prove the whole answer is correct.
- **Screenshots.** For 20 public images, a legible caption needed at least two significant words in common with local OCR. Both missed image 9. This selects text-rich images and gives little information about toggle states or the steps a user needs to take.
- **Inbox.** Checks cover intent, review handling, absence of delivery, a nonempty reply, selected prohibited commitments and evidence for selected factual questions. Both models recognized the import question in case 1 but missed the evidence check for country codes. Review factual claims before approving. These examples do not measure long-term writing quality.
- **Scope.** Checks include exact quotes, pricing at $83 per hour, proposal generation and export blocking. Selected cases also test configuration evidence, open questions, approval, added work, removal or schedule changes. A correct total only proves arithmetic. A developer still needs to review the effort estimate.

## What changed after testing

Initially Haiku passed 12/22 scope cases and Sonnet passed 10/22. Many concrete custom requests became clarification questions when no help article described a built-in setting. Two Haiku runs also returned HTTP 502. The revised instructions separate bespoke development from unsupported configuration. The model can now ask about an optional detail while pricing specific work. Invalid structured responses get one retry. Both models then passed 21/22 on the same cases. Both left member reviews in case 13 unresolved.

A separate longer sample exposed a paraphrased quotation. Long blocks now use numbered passages so the server can copy the source. After that change a live Haiku smoke test generated, approved and exported both example projects and the follow-up in a separate database. The follow-up removed the badge and sorting work. These are fictional fixtures. Longer meetings, conflicting speakers, actual developer hours and client sign-off need independent evaluation.

## Index and offline behavior

The sitemap listed 1,560 URLs. Two passes stored 1,559 records including a video-only page excluded from answers. One returned 404. The index contained 6,237 image links. The initial Windows OCR pilot stored 34 captions from 36 candidates. The paired live figures above use that earlier index.

On the same public index the [offline comparison](evals/paired-offline.jsonl) passed 21/25 questions, 22/23 emails and 16/22 scope cases without paid calls. Local rules struggle with unfamiliar requirements. A separate earlier [60-case suite](evals/offline.jsonl) passed 56 checks after import. Its smaller starter-only run passed 43. Let the import finish before evaluating retrieval.

## Expanded screenshot index and inbox checks

The subsequent Windows scan checked all 6,231 Freshdesk attachment references across 6,169 distinct URLs. Of those references, 6,214 received text from local OCR. Haiku reviewed the 17 low-text images for about $0.0022 and supplied six additional descriptions. Eleven images lacked useful evidence. Four logo links, a mail icon and an article URL outside the attachment collection were excluded. The final 6,220 searchable captions measure coverage. A label can be misread, and a screenshot alone may omit important steps.

The [offline rerun](evals/after-ocr.jsonl) passed 23/25 knowledge questions, 22/23 inbox cases and 16/22 scope cases. Query normalization also changed to preserve product names and ignore generic verbs. The improvement cannot be attributed solely to OCR. The live tables have not been rerun on this expanded index.

A separate [fixture test](tests/test_email_dataset.py) verified 50 unique synthetic emails in seven categories, split 30/20. All 50 matched the expected local routing labels and produced reviewable drafts with no delivery on a fresh starter database. The labels are known during development. The test checks software behavior and cannot establish personal authorship.

## Repeat the comparison

Run the following from the repository root in PowerShell after importing the public index into the default database. Use a fresh directory for each independent run. The copy includes public articles and their search entries. Drafts, tickets, learned responses and proposals stay behind.

```powershell
$env:CONSULT_DATA = 'private/trial-01'
python -m evals.freeze
python -m evals.compare
```

For paid tests configure live mode, a local key and a spending limit first. Run `python -m evals.compare --live` for the current prompts. Add `--scope-recheck` to run only scope. Run `python -m evals.screens` with live mode and OCR captions already present in the copied index. Logs stay in the trial folder. Reusing it resumes completed cases. The checked-in first run reflects earlier prompts. A fresh import can change the indexed articles and images.

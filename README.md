# Consult Desk

[Try the public browser demo](https://arunkumar-explorer.github.io/ai-tech-consultant/) · [Python source](https://github.com/Arunkumar-Explorer/ai-tech-consultant/tree/codex/python)

The public demo runs the three Python workflows with Pyodide, SQLite and 14 sample articles in a browser tab. Reloading clears session data. It downloads its runtime on first use. Claude, the full importer and OCR are available when running locally. To build the static demo, run `python pages/build.py` and serve `private/public-site` over HTTP.

A support team can check a product fact, review a customer reply and price a change from meeting notes in one local workspace. All three services use Python. The shared browser interface uses HTML, CSS and plain JavaScript. No Node installation is required.

## Start on Windows

Install Python 3.10+ with pip. From the project folder run **`.\start.bat`** and open [Consult Desk](http://127.0.0.1:8765). The launcher checks dependencies and installs missing packages into a local virtual environment. On other platforms install `requirements.txt` and run `python main.py`. Stop with Ctrl+C.

The default uses local excerpts and rule-based previews. Six starter notes work immediately. The public sitemap imports one article at a time in the background and checks daily while running. Set `DAILY_SYNC=no` to disable background network access. An interrupted job expires after four hours. Run `python -m task1.sync` for a manual pass. Use the index button to inspect progress.

## Try the three workflows

1. Ask whether WordPress hosting is supported. Open the evidence. Ask an unsupported question, teach a reviewed answer and repeat the question.
2. Select one of 50 AI-generated sample emails or paste a new one. Edit the draft and approve it to the local outbox. No email leaves the app.
3. Generate the LocalCare sample. Review its proposal, approve it, then select the follow-up and compare costs. The three transcripts are AI-generated examples of two projects and a follow-up. No meetings were recorded for these examples.

## Live mode and verification

Copy `.env.example` to `.env`. Set your Anthropic key locally, verify model IDs and rates, choose a budget, set `MODE=live` and restart. Content sent for live inference can include meeting notes, email text and examples. Use consented test data. To enable screenshot descriptions, set a small positive `VISION_LIMIT` per sync. Costs are estimates. Confirm actual usage in the provider console.

## Screenshot indexing on Windows

After the article import finishes, run these commands in the same Python environment as the app. The Windows language pack must support OCR.

```powershell
python -m pip install -r requirements-ocr.txt
python -m task1.screenshots
python -m task1.screenshots --limit 0
```

The first scan fetches public Freshdesk attachments, reads labels locally and saves progress in batches. Rerun to resume. Use `--limit 100` for a smaller batch. Set `LOCAL_OCR=yes` and a positive `VISION_LIMIT` for future scheduled scans. To check low-text images separately with Claude, use `python -m task1.screenshots --describe-limit 20` in live mode. This last command incurs API charges. The searchable index stays local and is rebuilt on each new installation.

Run `python -m unittest discover -s tests -v` and `python -m evals.run`. Paid comparisons require explicit `--live` and live configuration. See [design](DESIGN.md), [results](EVALS.md) and [AI usage](AI_LOG.md). Local API documentation covers [knowledge](http://127.0.0.1:8765/brain/docs) and [other workflows](http://127.0.0.1:8765/docs).

For the paired Claude benchmark, finish the public import and follow [the isolated evaluation steps](EVALS.md#repeat-the-comparison). The default live model is Haiku 5.5. The benchmark also runs Sonnet 5.5. The live comparison and the screenshot benchmark incur API charges. Keep the local database and chat history private.

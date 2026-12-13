# Consult Desk

A support team can check a product fact, review a customer reply and price a change from meeting notes in one local workspace. All three services use Python. The shared browser interface uses HTML, CSS and plain JavaScript. No Node installation is required.

## Start on Windows

Install Python 3.10+ with pip. From the project folder run **`.\start.bat`** and open [Consult Desk](http://127.0.0.1:8765). The launcher checks dependencies and installs missing packages into a local virtual environment. On other platforms install `requirements.txt` and run `python main.py`. Stop with Ctrl+C.

The default uses local excerpts and rule-based previews. Six starter notes work immediately. The public sitemap imports one article at a time in the background and checks daily while running. Set `DAILY_SYNC=no` to disable background network access. An interrupted job expires after four hours. Run `python -m task1.sync` for a manual pass. Use the index button to inspect progress.

## Try the three workflows

1. Ask whether WordPress hosting is supported. Open the evidence. Ask an unsupported question, teach a reviewed answer and repeat the question.
2. Select one of 50 sample emails or paste a new one. Edit the draft and approve it to the local outbox. No email leaves the app.
3. Generate the LocalCare sample. Review its proposal, approve it, then select the follow-up and compare costs. The three sample transcripts are development fixtures.

## Live mode and verification

Copy `.env.example` to `.env`. Set your Anthropic key locally, verify model IDs and rates, choose a budget, set `MODE=live` and restart. Content sent for live inference can include meeting notes, email text and examples. Use consented test data. To enable screenshot descriptions, set a small positive `VISION_LIMIT` per sync. Costs are estimates. Confirm actual usage in the provider console.

For local screenshot text recognition on Windows, install `python -m pip install -r requirements-ocr.txt` in the interpreter that runs the app, set `LOCAL_OCR=yes` and choose a positive `VISION_LIMIT`. This processes a limited number of images per pass. It can read labels but cannot reliably identify visual states.

Run `python -m unittest discover -s tests -v` and `python -m evals.run`. Paid comparisons require explicit `--live` and live configuration. See [design](DESIGN.md), [results](EVALS.md) and [AI usage](AI_LOG.md). Local API documentation covers [knowledge](http://127.0.0.1:8765/brain/docs) and [other workflows](http://127.0.0.1:8765/docs).

For the paired Claude benchmark, finish the public import and follow [the isolated evaluation steps](EVALS.md#repeat-the-comparison). The default live model is Haiku 5.5. The benchmark also runs Sonnet 5.5. The live comparison and the screenshot benchmark incur API charges. Keep the local database and chat history private.

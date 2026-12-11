from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_repo_structure_and_deliverables():
    required = [
        "task1-knowledge-brain",
        "task2-inbox-agent",
        "task3-meeting-to-scope",
        "frontend/index.html",
        "start.bat",
        "README.md",
        "DESIGN.md",
        "EVALS.md",
        "AI_LOG.md",
    ]
    for rel in required:
        assert (ROOT / rel).exists(), f"Missing required deliverable: {rel}"


def test_task2_has_50_emails_and_strict_tsconfig():
    tsconfig = (ROOT / "task2-inbox-agent/tsconfig.json").read_text(encoding="utf-8")
    assert '"strict": true' in tsconfig
    emails_file = (ROOT / "task2-inbox-agent/src/data/emails.ts").read_text(encoding="utf-8")
    assert emails_file.count("id:") >= 50


def test_task3_has_three_transcripts_and_approval_gate():
    t_dir = ROOT / "task3-meeting-to-scope/transcripts"
    txt_files = list(t_dir.glob("*.txt"))
    assert len(txt_files) >= 3
    main_py = (ROOT / "task3-meeting-to-scope/app/main.py").read_text(encoding="utf-8")
    assert "status_code=403" in main_py

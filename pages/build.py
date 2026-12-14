"""Assemble the public build using an explicit file list. Never copy local state."""

import json
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "private" / "public-site"
HERE = ROOT / "pages"
FILES = [
    "core.py",
    "brain_client.py",
    "task1/__init__.py",
    "task1/api.py",
    "task1/sync.py",
    "task2/__init__.py",
    "task2/inbox.py",
    "task2/emails.json",
    "task3/__init__.py",
    "task3/scope.py",
    "task3/meeting_a_website.txt",
    "task3/meeting_b_ecommerce.txt",
    "task3/meeting_c_followup.txt",
]


def build():
    DEST.mkdir(parents=True, exist_ok=True)
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/style.css"', 'href="./style.css"').replace(
        '<script src="/app.js"></script>',
        '<script src="./browser.js"></script>\n    <script src="./app.js"></script>',
    )
    html = html.replace(
        '<section id="screen"></section>',
        '<section id="screen"><article><h2>Opening Consult Desk…</h2><progress aria-label="Loading Python"></progress><p>Starting Python in this tab. The first visit downloads the runtime.</p></article></section>',
    )
    (DEST / "index.html").write_text(html, encoding="utf-8")
    for name in ("style.css", "app.js"):
        copyfile(web / name, DEST / name)
    for name in ("browser.js", "worker.js"):
        copyfile(HERE / name, DEST / name)
    (DEST / ".nojekyll").touch()
    with ZipFile(DEST / "consult.zip", "w", compression=ZIP_DEFLATED) as z:
        for fname in FILES:
            z.write(ROOT / fname, fname)
        z.write(HERE / "bridge.py", "bridge.py")
        articles = json.loads((ROOT / "task1/starter.json").read_text(encoding="utf8"))
        articles += json.loads((HERE / "notes.json").read_text(encoding="utf-8-sig"))
        z.writestr("task1/starter.json", json.dumps(articles))


if __name__ == "__main__":
    build()

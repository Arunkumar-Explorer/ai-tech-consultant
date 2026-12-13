"""Copy only public help articles into a new evaluation directory."""

import sqlite3
import core


def freeze():
    original = core.ROOT / "data" / "consult.sqlite"
    if not original.is_file() or (core.DATA / "consult.sqlite").exists():
        raise SystemExit("Import the main index and choose a new CONSULT_DATA folder.")
    with sqlite3.connect(original) as source:
        if not source.execute(
            "select count(*) from docs where origin='web'"
        ).fetchone()[0]:
            raise SystemExit("Run the public import first.")
    core.init()
    with core.db() as c:
        c.execute("attach database ? as original", (str(original),))
        c.execute(
            "insert into main.docs select * from original.docs where origin='web'"
        )
        c.execute(
            "insert into main.search select s.url,s.title,s.body from original.search s join main.docs d on d.url=s.url"
        )
        print(
            "Public articles copied",
            c.execute("select count(*) from main.docs").fetchone()[0],
        )


if __name__ == "__main__":
    freeze()

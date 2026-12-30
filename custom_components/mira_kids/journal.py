"""Local transcript storage. All filesystem work runs in HA's executor."""

import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path


def _check(info, directory=False):
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or (not directory and info.st_nlink != 1)
    ):
        raise OSError("Private storage required")


@contextmanager
def _open(folder: Path):
    folder.mkdir(mode=0o700, exist_ok=True)
    _check(folder.lstat(), True)
    database = folder / "sessions.sqlite"
    fd = os.open(
        database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
    )
    try:
        _check(os.fstat(fd))
    finally:
        os.close(fd)
    with closing(sqlite3.connect(database, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, event TEXT NOT NULL)"
        )
        yield db


def record(folder: Path, session: str, source: str, request: str, turn):
    # The session label is unrelated to the HA conversation id and the screen token.
    event = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "session": session,
        "source": source,
        "input": request[:1024],
        "truncated": len(request) > 1024,
        "activity": turn.state.mode if turn.state else "exit",
        "reason": turn.reason,
        "screen": turn.page() if turn.state else None,
        "reply": turn.speech
        if turn.state or source in ("voice", "admin check")
        else "",
    }
    with _open(folder) as db:
        db.execute(
            "INSERT INTO turns(event) VALUES (?)",
            (json.dumps(event, ensure_ascii=True),),
        )
        return db.execute("SELECT last_insert_rowid()").fetchone()[0]


def set_result(folder: Path, row: int, status: str):
    with _open(folder) as db:
        db.execute(
            "UPDATE turns SET event=json_set(event,'$.delivery',?) WHERE id=?",
            (status, row),
        )


def review(folder: Path, before: int = 0, limit: int = 30):
    with _open(folder) as db:
        rows = db.execute(
            "SELECT id,event FROM turns WHERE (?=0 OR id<?) ORDER BY id DESC LIMIT ?",
            (before, before, limit),
        ).fetchall()
    return {
        "turns": [{"id": key, **json.loads(payload)} for key, payload in reversed(rows)]
    }


def display_claim(
    folder: Path, selector: str, pending: str | bool | None = None
) -> str | None:
    """Retain the old claim table for rollback. Legacy claims always used Orb."""
    if pending is None and not (folder / "sessions.sqlite").exists():
        return None
    with _open(folder) as db:
        db.execute("CREATE TABLE IF NOT EXISTS display (selector TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS rainbow (selector TEXT PRIMARY KEY)")
        if pending is False:
            db.execute("DELETE FROM display WHERE selector=?", (selector,))
            db.execute("DELETE FROM rainbow WHERE selector=?", (selector,))
        elif pending:
            added = db.execute("INSERT OR IGNORE INTO display VALUES (?)", (selector,))
            if added.rowcount:
                db.execute("DELETE FROM rainbow WHERE selector=?", (selector,))
                if pending == "Rainbow":
                    db.execute("INSERT INTO rainbow VALUES (?)", (selector,))
        row = db.execute(
            "SELECT rainbow.selector FROM display LEFT JOIN rainbow USING(selector) WHERE display.selector=?",
            (selector,),
        ).fetchone()
        if row:
            return "Rainbow" if row[0] else "Orb"
        return None

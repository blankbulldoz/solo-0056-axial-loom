import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .schema import DDL


def _column(db, table, name, declaration):
    """Add a column to an existing database created before it existed."""
    known = {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if name not in known:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


class Storage:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript(DDL)
            _column(db, "releases", "evidence", "TEXT")

    @contextmanager
    def transaction(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10, autocommit=True)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

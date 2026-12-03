import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

from .schema import DDL


def _connect(path):
    # Python 3.12 takes autocommit=True; on 3.11 isolation_level=None gives the
    # same autocommit mode so explicit BEGIN statements stay in full control.
    if sys.version_info >= (3, 12):
        return sqlite3.connect(path, timeout=10, autocommit=True)
    return sqlite3.connect(path, timeout=10, isolation_level=None)


def _migrate(db):
    # Databases created before arrival-correction previews lack the ingestion
    # sequence. Backfill it in insertion order so correction previews can
    # distinguish observations that existed when a batch was sealed.
    columns = {row["name"] for row in db.execute("PRAGMA table_info(signals)")}
    if columns and "seq" not in columns:
        db.execute("ALTER TABLE signals ADD COLUMN seq INTEGER")
        db.execute("UPDATE signals SET seq=rowid WHERE seq IS NULL")


class Storage:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.transaction(write=True) as db:
            db.executescript(DDL)
            _migrate(db)

    @contextmanager
    def transaction(self, *, write=False):
        db = _connect(self.path)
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

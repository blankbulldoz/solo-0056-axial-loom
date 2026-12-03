import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .schema import DDL


class Storage:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript(DDL)

    @contextmanager
    def transaction(self, *, write=False):
        # Python 3.12 accepts autocommit; on 3.11 use isolation_level=None
        # to get the same explicit-BEGIN behavior the context relies on.
        try:
            db = sqlite3.connect(self.path, timeout=10, autocommit=True)
        except TypeError:
            db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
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

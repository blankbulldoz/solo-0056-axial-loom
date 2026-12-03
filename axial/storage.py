import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

from .schema import DDL


def connect(path):
    if sys.version_info >= (3, 12):
        return sqlite3.connect(path, timeout=10, autocommit=True)
    db = sqlite3.connect(path, timeout=10)
    db.isolation_level = None  # 显式事务，等同 3.12 的 autocommit=True
    return db


class Storage:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript(DDL)

    @contextmanager
    def transaction(self, *, write=False):
        db = connect(self.path)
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

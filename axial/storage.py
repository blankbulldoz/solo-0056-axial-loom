import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

from .schema import DDL

# Python 3.12 exposes the PEP 249 autocommit attribute directly; older releases
# emulate the same connection mode through isolation_level=None.
CONNECT_KW = {"autocommit": True} if sys.version_info >= (3, 12) else {"isolation_level": None}


class Storage:
    def __init__(self, path):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript(DDL)

    @contextmanager
    def transaction(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10, **CONNECT_KW)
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

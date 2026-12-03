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
        # isolation_level=None 即 autocommit 模式；事务由下面显式 BEGIN/COMMIT 管理。
        # 该写法同时兼容 Python 3.11（autocommit 关键字要到 3.12 才提供）。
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

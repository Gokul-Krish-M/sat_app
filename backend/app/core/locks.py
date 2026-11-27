"""Named mutual-exclusion locks that also work across uvicorn worker processes.

Used to make "check, then insert" sequences atomic: clocking in (cooldown + IN/OUT
alternation) and enrolling a face (duplicate-face check).

* Within one process: a threading.Lock per name (FastAPI runs sync endpoints in threads).
* Across processes on MySQL: GET_LOCK()/RELEASE_LOCK() on a dedicated connection.
  A dedicated connection matters: GET_LOCK is per connection, and the request's
  Session hands its connection back to the pool on commit.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

_guard = threading.Lock()
_local: dict[str, threading.Lock] = {}


def _local_lock(name: str) -> threading.Lock:
    with _guard:
        return _local.setdefault(name, threading.Lock())


@contextmanager
def named_lock(db: Session, name: str, timeout: int = 15) -> Iterator[None]:
    busy = HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Server busy, please try again")
    lock = _local_lock(name)
    if not lock.acquire(timeout=timeout):
        raise busy
    try:
        bind = db.get_bind()
        if bind.dialect.name != "mysql":
            yield
            return
        with bind.connect() as conn:
            key = f"attendance:{name}"[:64]
            got = conn.execute(text("SELECT GET_LOCK(:k, :t)"), {"k": key, "t": timeout}).scalar()
            if got != 1:
                raise busy
            try:
                yield
            finally:
                conn.execute(text("SELECT RELEASE_LOCK(:k)"), {"k": key})
    finally:
        lock.release()

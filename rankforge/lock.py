"""Global single-batch production lock.

Only ONE active production batch may exist at a time. A cross-platform file
lock (``fcntl`` on POSIX, ``msvcrt`` on Windows) guards ``data/production.lock``
so even multiple processes cannot produce concurrently.

The lock is held for the whole lifecycle of a batch (create -> process ->
comments -> render -> finalize) and re-acquired by ``/retry``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


class ProductionLockError(Exception):
    """Raised when another batch is already being produced."""


class ProductionLock:
    def __init__(self, lock_path: str | Path):
        self.lock_path = Path(lock_path)
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = None

    def acquire(self) -> None:
        if self._fh is not None:
            return  # already held
        fh = open(self.lock_path, "a+", encoding="utf-8")  # noqa: SIM115
        try:
            # Windows msvcrt.locking locks bytes from the CURRENT file
            # position. On a fresh/empty file there is nothing to lock, so the
            # lock silently succeeds and concurrent batches are NOT prevented.
            # Ensure at least one byte exists BEFORE locking.
            if fh.tell() == 0:
                fh.write("0\n")
                fh.flush()
            fh.seek(0)
            if sys.platform.startswith("win"):
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            raise ProductionLockError(
                "Another production batch is already in progress "
                f"(lock {self.lock_path}). Wait for it to finish or retry."
            ) from exc
        fh.seek(0)
        fh.write(f"pid={os.getpid()}\n")
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if sys.platform.startswith("win"):
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "ProductionLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()

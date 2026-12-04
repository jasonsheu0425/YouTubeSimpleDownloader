from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path
from time import monotonic, sleep
from typing import Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl


@contextmanager
def exclusive_file_lock(path: Path, *, timeout: float = 0.5) -> Iterator[None]:
    # Keep the lock file in place: unlinking it can let a second process lock
    # a different file while the first process still holds the old handle.
    with path.open("a+b") as handle:
        deadline = monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if monotonic() >= deadline:
                    raise TimeoutError(f"Could not acquire file lock: {path}") from exc
                sleep(0.025)
        yield  # Closing the handle releases the lock on both platforms.

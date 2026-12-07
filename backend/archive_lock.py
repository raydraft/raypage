"""Coordinate offline maintenance with the whole application, not just its worker."""
from contextlib import contextmanager
import fcntl


@contextmanager
def archive_lock(root, exclusive=False):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "service.lock").open("a") as handle:
        try:
            fcntl.flock(handle, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Raypage or offline maintenance is running. Stop it before continuing.") from None
        yield

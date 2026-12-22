"""POSIX controller lock and process-group lifecycle."""
import fcntl
import os
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELD_LOCKS = set()


@contextmanager
def exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"Another microbenchmarks process owns {path}") from exc
        HELD_LOCKS.add(stream.fileno())
        try:
            yield
        finally:
            HELD_LOCKS.remove(stream.fileno())
        # Close rather than LOCK_UN: a surviving worker retains the inherited
        # lock if the controller is killed, preventing overlapping recovery.


def terminate_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    # Kill descendants even if the immediate parent exited after TERM.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()

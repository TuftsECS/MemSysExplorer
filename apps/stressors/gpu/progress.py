"""Dependency-free step progress with an elapsed-time heartbeat."""

import sys
import threading
import time
from contextlib import contextmanager


class Progress:
    def __init__(self, title, total, stream=None):
        self.title, self.total, self.completed = title, total, 0
        self.stream = stream if stream is not None else sys.stderr
        self.tty = self.stream.isatty()

    def render(self, label, started, status):
        width = 20
        filled = width * self.completed // self.total
        bar = "#" * filled + "-" * (width - filled)
        elapsed = int(time.monotonic() - started)
        line = f"{self.title} [{bar}] {self.completed}/{self.total} steps | {label} | {status} ({elapsed}s)"
        if self.tty:
            self.stream.write("\r\033[2K" + line + ("\n" if status != "running" else ""))
        else:
            self.stream.write(line + "\n")
        self.stream.flush()

    @contextmanager
    def step(self, label):
        started = time.monotonic()
        stop = threading.Event()
        self.render(label, started, "running")
        def heartbeat():
            while not stop.wait(0.5 if self.tty else 10):
                self.render(label, started, "running")
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        status = "failed"
        try:
            yield
            self.completed += 1
            status = "done"
        finally:
            stop.set()
            thread.join()
            self.render(label, started, status)

    def call(self, label, function, *args, **kwargs):
        with self.step(label):
            return function(*args, **kwargs)

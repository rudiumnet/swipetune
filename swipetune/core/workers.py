"""Background worker infrastructure.

Long-running jobs (scanning, hashing, deleting) run in a ``QThread`` so the
UI thread never blocks. A job is any callable with the signature
``fn(progress, cancel_event, *args) -> result``.
"""

from __future__ import annotations

import logging
import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot

log = logging.getLogger(__name__)


class Worker(QObject):
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[..., Any], *args, on_exit: Callable[[], None] | None = None):
        super().__init__()
        self._fn = fn
        self._args = args
        self._on_exit = on_exit
        self.cancel_event = threading.Event()

    @Slot()
    def run(self) -> None:
        try:
            result = self._fn(self.progress.emit, self.cancel_event, *self._args)
        except Exception as exc:  # report, never crash the app
            log.error("Background task failed:\n%s", traceback.format_exc())
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.finished.emit(result)
        finally:
            if self._on_exit:
                try:
                    self._on_exit()
                except Exception:  # pragma: no cover
                    log.exception("Worker cleanup failed")

    def cancel(self) -> None:
        self.cancel_event.set()


class _Relay(QObject):
    """Lives in the calling (UI) thread so callbacks run there, not in the worker."""

    def __init__(self, on_progress, on_finished, on_failed):
        super().__init__()
        self._on_progress = on_progress
        self._on_finished = on_finished
        self._on_failed = on_failed

    @Slot(object)
    def progress(self, value):
        if self._on_progress:
            self._on_progress(value)

    @Slot(object)
    def finished(self, value):
        if self._on_finished:
            self._on_finished(value)

    @Slot(str)
    def failed(self, message):
        if self._on_failed:
            self._on_failed(message)


class TaskHandle:
    """Keeps a worker and its thread alive until the job ends."""

    _active: set["TaskHandle"] = set()

    def __init__(self, worker: Worker, thread: QThread, relay: _Relay | None = None):
        self.worker = worker
        self.thread = thread
        self.relay = relay

    def cancel(self) -> None:
        self.worker.cancel()

    def is_running(self) -> bool:
        try:
            return self.thread.isRunning()
        except RuntimeError:
            return False

    def wait(self, ms: int = 5000) -> bool:
        try:
            return self.thread.wait(ms)
        except RuntimeError:
            return True

    @classmethod
    def cancel_all(cls, wait_ms: int = 5000) -> None:
        for h in list(cls._active):
            h.cancel()
        for h in list(cls._active):
            h.wait(wait_ms)


def run_in_background(fn: Callable[..., Any], *args,
                      on_progress: Callable[[Any], None] | None = None,
                      on_finished: Callable[[Any], None] | None = None,
                      on_failed: Callable[[str], None] | None = None,
                      on_exit: Callable[[], None] | None = None) -> TaskHandle:
    thread = QThread()
    worker = Worker(fn, *args, on_exit=on_exit)
    worker.moveToThread(thread)
    relay = _Relay(on_progress, on_finished, on_failed)
    handle = TaskHandle(worker, thread, relay)
    TaskHandle._active.add(handle)

    worker.progress.connect(relay.progress)
    worker.finished.connect(relay.finished)
    worker.failed.connect(relay.failed)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)

    def cleanup():
        TaskHandle._active.discard(handle)
        worker.deleteLater()
        thread.deleteLater()

    thread.finished.connect(cleanup)
    thread.started.connect(worker.run)
    thread.start()
    return handle

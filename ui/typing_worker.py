"""PySide6 background typing worker and lifecycle manager for KeyStroke.

Executes TypingEngine operations on a QThread without accessing GUI widgets
or modifying engine behavior.
"""

from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, Qt, Signal, Slot

from engine.keyboard_controller import KeyboardControllerError
from engine.typing_engine import (
    FocusProtectionError,
    TypingCancelledError,
    TypingEngine,
)


class WorkerAlreadyRunningError(RuntimeError):
    """Raised when attempting to start a typing worker while another is active."""


class TypingWorker(QObject):
    """Qt worker object that executes TypingEngine.type_text() on a QThread."""

    finished = Signal()
    cancelled = Signal()
    error = Signal(str)
    status_changed = Signal(str)
    worker_terminated = Signal()
    _completed_internal = Signal()

    def __init__(
        self,
        text: str,
        *,
        interval: float = 0.04,
        reset_auto_indent: bool = False,
        auto_indent_delay: float = 0.05,
        protect_focus: bool = False,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        engine: TypingEngine | None = None,
        engine_factory: Callable[[], TypingEngine] = TypingEngine,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._interval = interval
        self._reset_auto_indent = reset_auto_indent
        self._auto_indent_delay = auto_indent_delay
        self._protect_focus = protect_focus
        self._cancel_event = (
            cancel_event if cancel_event is not None else threading.Event()
        )
        self._pause_event = (
            pause_event if pause_event is not None else threading.Event()
        )
        self._engine = engine
        self._engine_factory = engine_factory
        self._state_lock = threading.Lock()
        self._done_event = threading.Event()

    @property
    def cancel_event(self) -> threading.Event:
        """Cancellation event passed to TypingEngine."""
        return self._cancel_event

    @property
    def pause_event(self) -> threading.Event:
        """Pause event passed to TypingEngine."""
        return self._pause_event

    def is_finished(self) -> bool:
        """Return True after run() has completed."""
        return self._done_event.is_set()

    def pause(self) -> None:
        """Request pause via pause_event in a thread-safe manner."""
        with self._state_lock:
            if self._done_event.is_set() or self._cancel_event.is_set():
                return
            if not self._pause_event.is_set():
                self._pause_event.set()
                self.status_changed.emit("Paused")

    def resume(self) -> None:
        """Resume typing via pause_event in a thread-safe manner."""
        with self._state_lock:
            if self._done_event.is_set() or self._cancel_event.is_set():
                return
            if self._pause_event.is_set():
                self._pause_event.clear()
                self.status_changed.emit("Typing")

    def cancel(self) -> None:
        """Request cancellation via cancel_event in a thread-safe manner."""
        with self._state_lock:
            if self._done_event.is_set():
                return
            if not self._cancel_event.is_set():
                self._cancel_event.set()
                self.status_changed.emit("Cancelling")

    @Slot()
    def run(self) -> None:
        """Execute TypingEngine.type_text() inside the worker QThread."""
        try:
            if self._cancel_event.is_set():
                raise TypingCancelledError("Typing operation was cancelled.")

            engine = self._engine if self._engine is not None else self._engine_factory()
            self.status_changed.emit(
                "Paused" if self._pause_event.is_set() else "Typing"
            )
            engine.type_text(
                self._text,
                interval=self._interval,
                reset_auto_indent=self._reset_auto_indent,
                auto_indent_delay=self._auto_indent_delay,
                cancel_event=self._cancel_event,
                pause_event=self._pause_event,
                protect_focus=self._protect_focus,
            )
        except TypingCancelledError:
            self._done_event.set()
            self.status_changed.emit("Cancelled")
            self.cancelled.emit()
        except (FocusProtectionError, KeyboardControllerError, ValueError, TypeError) as exc:
            self._done_event.set()
            self.status_changed.emit("Error")
            self.error.emit(str(exc))
        except Exception as exc:
            self._done_event.set()
            self.status_changed.emit("Error")
            self.error.emit(f"Unexpected typing failure: {exc}")
        else:
            self._done_event.set()
            self.status_changed.emit("Completed")
            self.finished.emit()
        finally:
            self._completed_internal.emit()


class TypingWorkerManager(QObject):
    """Coordinates QThread lifecycle for TypingWorker and prevents concurrent runs."""

    finished = Signal()
    cancelled = Signal()
    error = Signal(str)
    status_changed = Signal(str)
    worker_terminated = Signal()

    def __init__(
        self,
        *,
        engine_factory: Callable[[], TypingEngine] = TypingEngine,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._engine_factory = engine_factory
        self._lock = threading.Lock()
        self._thread: QThread | None = None
        self._worker: TypingWorker | None = None

        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_about_to_quit)

    def is_running(self) -> bool:
        """Return True if a typing worker thread is currently active."""
        with self._lock:
            return self._thread is not None

    @property
    def current_worker(self) -> TypingWorker | None:
        """Return the currently active TypingWorker, if any."""
        with self._lock:
            return self._worker

    def start_typing(
        self,
        text: str,
        *,
        interval: float = 0.04,
        reset_auto_indent: bool = False,
        auto_indent_delay: float = 0.05,
        protect_focus: bool = False,
        engine: TypingEngine | None = None,
    ) -> TypingWorker:
        """Create and start a TypingWorker on a dedicated QThread.

        Raises:
            WorkerAlreadyRunningError: If another typing worker is still active.
        """
        with self._lock:
            if self._thread is not None:
                raise WorkerAlreadyRunningError(
                    "Cannot start typing while another typing operation is active."
                )

            thread = QThread(self)
            worker = TypingWorker(
                text,
                interval=interval,
                reset_auto_indent=reset_auto_indent,
                auto_indent_delay=auto_indent_delay,
                protect_focus=protect_focus,
                engine=engine,
                engine_factory=self._engine_factory,
            )
            worker.moveToThread(thread)

            thread.started.connect(worker.run)
            worker._completed_internal.connect(
                thread.quit, Qt.ConnectionType.DirectConnection
            )
            worker.finished.connect(
                self._on_worker_finished, Qt.ConnectionType.QueuedConnection
            )
            worker.cancelled.connect(
                self._on_worker_cancelled, Qt.ConnectionType.QueuedConnection
            )
            worker.error.connect(
                self._on_worker_error, Qt.ConnectionType.QueuedConnection
            )
            worker.status_changed.connect(
                self._on_worker_status_changed, Qt.ConnectionType.QueuedConnection
            )
            thread.finished.connect(self._on_thread_finished)

            self._thread = thread
            self._worker = worker
            thread.start()
            return worker

    def pause(self) -> None:
        """Pause the active typing worker, if one is running."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.pause()

    def resume(self) -> None:
        """Resume the active typing worker, if one is running."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.resume()

    def cancel(self) -> None:
        """Cancel the active typing worker, if one is running."""
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.cancel()

    def wait(self, timeout_ms: int | None = None) -> bool:
        """Wait cleanly for the active worker QThread to exit without force-terminating."""
        with self._lock:
            thread = self._thread
        if thread is None:
            return True
        if timeout_ms is None:
            return thread.wait()
        return thread.wait(timeout_ms)

    def shutdown(self, timeout_ms: int = 5000) -> bool:
        """Cooperatively cancel any active worker and wait cleanly for its QThread to exit."""
        with self._lock:
            worker = self._worker
            thread = self._thread

        if worker is not None:
            worker.cancel()
        if thread is None:
            return True

        thread.quit()
        exited = thread.wait(timeout_ms)
        if exited:
            app = QCoreApplication.instance()
            if app is not None:
                app.processEvents()
            with self._lock:
                if self._thread is thread:
                    self._thread = None
                if self._worker is worker:
                    self._worker = None
            if worker is not None:
                worker.deleteLater()
            thread.deleteLater()
        return exited

    @Slot()
    def _on_worker_finished(self) -> None:
        self.finished.emit()

    @Slot()
    def _on_worker_cancelled(self) -> None:
        self.cancelled.emit()

    @Slot(str)
    def _on_worker_error(self, message: str) -> None:
        self.error.emit(message)

    @Slot(str)
    def _on_worker_status_changed(self, status: str) -> None:
        self.status_changed.emit(status)

    @Slot()
    def _on_about_to_quit(self) -> None:
        self.shutdown()

    @Slot()
    def _on_thread_finished(self) -> None:
        """Clear active references and schedule Qt object deletion once QThread exits."""
        with self._lock:
            worker = self._worker
            thread = self._thread
            self._worker = None
            self._thread = None
        if worker is not None:
            worker.deleteLater()
        if thread is not None:
            thread.deleteLater()
        self.worker_terminated.emit()

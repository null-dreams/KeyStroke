"""Mocked unit tests for PySide6 TypingWorker and TypingWorkerManager."""

from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer
from PySide6.QtTest import QSignalSpy

from engine.keyboard_controller import ActiveWindowQueryError, X11KeyboardController
from engine.typing_engine import TypingEngine
from tests.test_typing_engine_mocked import SimulatedEditor, _CompletedProc
from ui.typing_worker import TypingWorker, TypingWorkerManager, WorkerAlreadyRunningError


def _get_or_create_qt_app() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def _wait_until(predicate, timeout_ms: int = 3000) -> bool:
    """Pump the Qt event loop until ``predicate()`` returns True or timeout expires."""
    app = _get_or_create_qt_app()
    loop = QEventLoop()
    done = False

    def check() -> None:
        nonlocal done
        if predicate():
            done = True
            loop.quit()

    poll_timer = QTimer()
    poll_timer.setInterval(10)
    poll_timer.timeout.connect(check)

    deadline_timer = QTimer()
    deadline_timer.setSingleShot(True)
    deadline_timer.timeout.connect(loop.quit)

    poll_timer.start()
    deadline_timer.start(timeout_ms)
    check()
    if not done:
        loop.exec()
    poll_timer.stop()
    deadline_timer.stop()
    app.processEvents()
    return done


def _spy_values(spy: QSignalSpy) -> list:
    """Extract emitted argument lists (or single first-arg values) from a QSignalSpy."""
    values = []
    for index in range(spy.count()):
        args = spy.at(index)
        values.append(args[0] if len(args) == 1 else args)
    return values


class TestTypingWorker(unittest.TestCase):
    """Test TypingWorker and TypingWorkerManager with mocked X11 subprocesses."""

    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = _get_or_create_qt_app()

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def _make_engine(self) -> TypingEngine:
        return TypingEngine(controller=X11KeyboardController())

    def test_successful_typing_and_thread_cleanup(self) -> None:
        editor = SimulatedEditor(indent_on_return="    ")
        worker_threads: list[QThread] = []

        def fake_run(args, **_kwargs):
            worker_threads.append(QThread.currentThread())
            if args[1] == "getactivewindow":
                return _CompletedProc(0, "1001\n", "")
            editor.apply_xdotool_command(args)
            return _CompletedProc(0, "", "")

        manager = TypingWorkerManager(engine_factory=self._make_engine)
        finished_spy = QSignalSpy(manager.finished)
        cancelled_spy = QSignalSpy(manager.cancelled)
        error_spy = QSignalSpy(manager.error)
        status_spy = QSignalSpy(manager.status_changed)

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            worker = manager.start_typing(
                "def fn():\n    return 1",
                interval=0.0,
                reset_auto_indent=True,
                auto_indent_delay=0.0,
                protect_focus=True,
            )
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

        self.assertEqual(editor.get_text(), "def fn():\n    return 1")
        self.assertEqual(finished_spy.count(), 1)
        self.assertEqual(cancelled_spy.count(), 0)
        self.assertEqual(error_spy.count(), 0)
        self.assertEqual(_spy_values(status_spy), ["Typing", "Completed"])
        self.assertTrue(worker.is_finished())
        self.assertFalse(manager.is_running())
        self.assertIsNone(manager.current_worker)
        self.assertTrue(worker_threads)
        self.assertTrue(all(t is not self.app.thread() for t in worker_threads))

    def test_typing_cancellation_including_while_paused(self) -> None:
        paused_reached = threading.Event()
        editor = SimulatedEditor()
        manager = TypingWorkerManager(engine_factory=self._make_engine)
        finished_spy = QSignalSpy(manager.finished)
        cancelled_spy = QSignalSpy(manager.cancelled)
        error_spy = QSignalSpy(manager.error)
        status_spy = QSignalSpy(manager.status_changed)

        def fake_run(args, **_kwargs):
            editor.apply_xdotool_command(args)
            if args[-1] == "line1":
                manager.pause()
                paused_reached.set()
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            manager.start_typing("line1\nline2", interval=0.0)
            self.assertTrue(paused_reached.wait(timeout=2.0))
            self.assertTrue(manager.is_running())
            manager.cancel()
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

        self.assertEqual(editor.get_text(), "line1")
        self.assertEqual(finished_spy.count(), 0)
        self.assertEqual(cancelled_spy.count(), 1)
        self.assertEqual(error_spy.count(), 0)
        statuses = _spy_values(status_spy)
        self.assertIn("Paused", statuses)
        self.assertIn("Cancelling", statuses)
        self.assertEqual(statuses[-1], "Cancelled")

    def test_typing_error_emits_clean_message_without_traceback(self) -> None:
        manager = TypingWorkerManager(engine_factory=self._make_engine)
        finished_spy = QSignalSpy(manager.finished)
        cancelled_spy = QSignalSpy(manager.cancelled)
        error_spy = QSignalSpy(manager.error)
        status_spy = QSignalSpy(manager.status_changed)

        with patch(
            "engine.keyboard_controller.subprocess.run",
            return_value=_CompletedProc(1, "", "X11 query unavailable"),
        ):
            manager.start_typing("hello", protect_focus=True)
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

        self.assertEqual(finished_spy.count(), 0)
        self.assertEqual(cancelled_spy.count(), 0)
        self.assertEqual(error_spy.count(), 1)
        errors = _spy_values(error_spy)
        self.assertIn("getactivewindow failed", errors[0])
        self.assertNotIn("Traceback", errors[0])
        self.assertEqual(_spy_values(status_spy), ["Typing", "Error"])

    def test_pause_and_resume_event_handling(self) -> None:
        paused_after_first = threading.Event()
        editor = SimulatedEditor()
        manager = TypingWorkerManager(engine_factory=self._make_engine)
        finished_spy = QSignalSpy(manager.finished)
        status_spy = QSignalSpy(manager.status_changed)

        def fake_run(args, **_kwargs):
            editor.apply_xdotool_command(args)
            if args[-1] == "first":
                manager.pause()
                paused_after_first.set()
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            worker = manager.start_typing("first\nsecond", interval=0.0)
            self.assertTrue(paused_after_first.wait(timeout=2.0))
            self.assertTrue(worker.pause_event.is_set())
            self.assertEqual(editor.get_text(), "first")

            manager.resume()
            self.assertFalse(worker.pause_event.is_set())
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

        self.assertEqual(editor.get_text(), "first\nsecond")
        self.assertEqual(finished_spy.count(), 1)
        self.assertEqual(_spy_values(status_spy), ["Typing", "Paused", "Typing", "Completed"])

    def test_prevents_simultaneous_workers_and_allows_restart_after_cleanup(self) -> None:
        gate = threading.Event()
        started_running = threading.Event()
        manager = TypingWorkerManager(engine_factory=self._make_engine)

        def fake_run(args, **_kwargs):
            started_running.set()
            gate.wait(timeout=2.0)
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            manager.start_typing("first", interval=0.0)
            self.assertTrue(started_running.wait(timeout=2.0))

            with self.assertRaises(WorkerAlreadyRunningError):
                manager.start_typing("second", interval=0.0)

            gate.set()
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

        with patch(
            "engine.keyboard_controller.subprocess.run",
            return_value=_CompletedProc(0, "", ""),
        ):
            manager.start_typing("second", interval=0.0)
            self.assertTrue(_wait_until(lambda: not manager.is_running()))

    def test_engine_factory_error_in_worker_thread_is_caught(self) -> None:
        def failing_factory() -> TypingEngine:
            raise ActiveWindowQueryError("DISPLAY unavailable")

        manager = TypingWorkerManager(engine_factory=failing_factory)
        error_spy = QSignalSpy(manager.error)

        manager.start_typing("hello")
        self.assertTrue(_wait_until(lambda: not manager.is_running()))

        self.assertEqual(_spy_values(error_spy), ["DISPLAY unavailable"])

    def test_shutdown_while_worker_paused_cancels_and_joins_cleanly(self) -> None:
        paused_reached = threading.Event()
        manager = TypingWorkerManager(engine_factory=self._make_engine)
        cancelled_spy = QSignalSpy(manager.cancelled)

        def fake_run(args, **_kwargs):
            if args[-1] == "line1":
                manager.pause()
                paused_reached.set()
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            worker = manager.start_typing("line1\nline2", interval=0.0)
            self.assertTrue(paused_reached.wait(timeout=2.0))
            exited = manager.shutdown(timeout_ms=2000)

        self.assertTrue(exited)
        self.assertTrue(worker.is_finished())
        self.assertFalse(manager.is_running())
        self.assertEqual(cancelled_spy.count(), 1)

    def test_no_widget_imports_in_typing_worker(self) -> None:
        import ui.typing_worker as mod

        source = Path(mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("QtWidgets", source)


if __name__ == "__main__":
    unittest.main()

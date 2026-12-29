"""Native PySide6 GUI integration tests for MainWindow and TypingWorkerManager."""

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

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from engine.keyboard_controller import X11KeyboardController
from engine.typing_engine import TypingEngine
from tests.test_typing_engine_mocked import SimulatedEditor, _CompletedProc
from ui.main_window import MainWindow
from ui.typing_worker import TypingWorkerManager


def _get_or_create_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until(predicate, timeout_ms: int = 3000) -> bool:
    """Pump the Qt event loop until ``predicate()`` returns True or timeout expires."""
    app = _get_or_create_app()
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


class TestMainWindowIntegration(unittest.TestCase):
    """GUI integration tests running under native PySide6 offscreen platform."""

    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = _get_or_create_app()

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def _make_engine(self) -> TypingEngine:
        return TypingEngine(controller=X11KeyboardController())

    def _make_window(self) -> tuple[MainWindow, TypingWorkerManager]:
        manager = TypingWorkerManager(engine_factory=self._make_engine)
        window = MainWindow(worker_manager=manager)
        self.addCleanup(window.close)
        return window, manager

    def test_1_empty_editor_validation_rejects_start(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("   \n\t  ")
        window.start_button.click()

        self.assertFalse(manager.is_running())
        self.assertFalse(window._is_counting_down)
        self.assertTrue(window.start_button.isEnabled())
        self.assertFalse(window.cancel_button.isEnabled())
        self.assertEqual(window.status_indicator.text(), "Ready")
        self.assertFalse(window.feedback_label.isHidden())
        self.assertIn("source code", window.feedback_label.text().lower())

    def test_2_countdown_initiation_does_not_create_worker_yet(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("print('hi')")
        window.countdown_spinbox.setValue(3)

        window.start_button.click()

        self.assertTrue(window._is_counting_down)
        self.assertFalse(manager.is_running())
        self.assertIsNone(manager.current_worker)
        self.assertEqual(window.status_indicator.text(), "Countdown (3 s)")
        self.assertIn("switch to your target editor", window.feedback_label.text().lower())
        self.assertFalse(window.start_button.isEnabled())
        self.assertFalse(window.pause_button.isEnabled())
        self.assertFalse(window.resume_button.isEnabled())
        self.assertTrue(window.cancel_button.isEnabled())
        self.assertTrue(window.code_editor.isReadOnly())
        window.cancel_button.click()

    def test_3_countdown_cancellation_resets_to_idle(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("print('hi')")
        window.countdown_spinbox.setValue(5)

        window.start_button.click()
        self.assertTrue(window._is_counting_down)

        window.cancel_button.click()

        self.assertFalse(window._is_counting_down)
        self.assertFalse(window._countdown_timer.isActive())
        self.assertFalse(manager.is_running())
        self.assertEqual(window.status_indicator.text(), "Cancelled")
        self.assertTrue(window.start_button.isEnabled())
        self.assertFalse(window.cancel_button.isEnabled())
        self.assertFalse(window.code_editor.isReadOnly())

    def test_4_and_5_worker_launch_after_countdown_passes_exact_config(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("def fn():\n    return 1")
        window.speed_combo.setCurrentIndex(0)  # Fast (20 ms -> 0.02)
        window.auto_indent_checkbox.setChecked(True)
        window.focus_protection_checkbox.setChecked(True)
        window.countdown_spinbox.setValue(1)
        window._countdown_timer.setInterval(20)

        captured_kwargs: dict[str, object] = {}
        editor = SimulatedEditor(indent_on_return="    ")
        finished_spy = QSignalSpy(manager.finished)

        def fake_start(text, **kwargs):
            captured_kwargs["text"] = text
            captured_kwargs.update(kwargs)
            return TypingWorkerManager.start_typing(manager, text, **kwargs)

        def fake_run(args, **_kwargs):
            if args[1] == "getactivewindow":
                return _CompletedProc(0, "1001\n", "")
            editor.apply_xdotool_command(args)
            return _CompletedProc(0, "", "")

        with patch.object(manager, "start_typing", side_effect=fake_start), patch(
            "engine.keyboard_controller.subprocess.run", side_effect=fake_run
        ):
            window.start_button.click()
            self.assertTrue(window._is_counting_down)
            # Worker must NOT exist yet during countdown
            self.assertEqual(captured_kwargs, {})

            self.assertTrue(
                _wait_until(
                    lambda: finished_spy.count() == 1
                    and not manager.is_running()
                    and window.start_button.isEnabled()
                )
            )

        self.assertEqual(captured_kwargs["text"], "def fn():\n    return 1")
        self.assertEqual(captured_kwargs["interval"], 0.02)
        self.assertIs(captured_kwargs["reset_auto_indent"], True)
        self.assertEqual(captured_kwargs["auto_indent_delay"], 0.05)
        self.assertIs(captured_kwargs["protect_focus"], True)
        self.assertEqual(editor.get_text(), "def fn():\n    return 1")
        self.assertEqual(window.status_indicator.text(), "Completed")

    def test_6_pause_and_resume_button_behaviour(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("line1\nline2")
        window.speed_combo.setCurrentIndex(0)
        window.focus_protection_checkbox.setChecked(False)
        window.countdown_spinbox.setValue(0)

        paused_ready = threading.Event()
        editor = SimulatedEditor()

        def fake_run(args, **_kwargs):
            editor.apply_xdotool_command(args)
            if args[-1] == "line1":
                paused_ready.set()
            return _CompletedProc(0, "", "")

        # Gate line1 before newline using a deterministic pause from main thread
        line1_gate = threading.Event()

        def gated_run(args, **_kwargs):
            editor.apply_xdotool_command(args)
            if args[-1] == "line1":
                paused_ready.set()
                line1_gate.wait(timeout=2.0)
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=gated_run):
            window.start_button.click()
            self.assertTrue(paused_ready.wait(timeout=2.0))
            self.app.processEvents()

            self.assertFalse(window.start_button.isEnabled())
            self.assertTrue(window.pause_button.isEnabled())
            self.assertFalse(window.resume_button.isEnabled())
            self.assertTrue(window.cancel_button.isEnabled())

            window.pause_button.click()
            line1_gate.set()
            self.app.processEvents()

            self.assertEqual(window.status_indicator.text(), "Paused")
            self.assertFalse(window.pause_button.isEnabled())
            self.assertTrue(window.resume_button.isEnabled())
            self.assertTrue(window.cancel_button.isEnabled())
            self.assertEqual(editor.get_text(), "line1")

            window.resume_button.click()
            self.assertTrue(
                _wait_until(
                    lambda: not manager.is_running() and window.start_button.isEnabled()
                )
            )

        self.assertEqual(editor.get_text(), "line1\nline2")
        self.assertEqual(window.status_indicator.text(), "Completed")

    def test_7_and_8_worker_cancellation_and_status_updates(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("first\nsecond\nthird")
        window.focus_protection_checkbox.setChecked(False)
        window.countdown_spinbox.setValue(0)

        first_done = threading.Event()
        release_first = threading.Event()
        statuses: list[str] = []
        manager.status_changed.connect(statuses.append)

        def fake_run(args, **_kwargs):
            if args[-1] == "first":
                first_done.set()
                release_first.wait(timeout=2.0)
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            window.start_button.click()
            self.assertTrue(first_done.wait(timeout=2.0))

            window.cancel_button.click()
            self.assertEqual(window.status_indicator.text(), "Cancelling")
            self.assertFalse(window.cancel_button.isEnabled())
            self.assertFalse(window.start_button.isEnabled())

            release_first.set()
            self.assertTrue(
                _wait_until(
                    lambda: not manager.is_running() and window.start_button.isEnabled()
                )
            )

        self.assertIn("Typing", statuses)
        self.assertIn("Cancelling", statuses)
        self.assertEqual(statuses[-1], "Cancelled")
        self.assertEqual(window.status_indicator.text(), "Cancelled")

    def test_8b_error_status_displays_clean_message_without_traceback(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("hello")
        window.focus_protection_checkbox.setChecked(True)
        window.countdown_spinbox.setValue(0)

        with patch(
            "engine.keyboard_controller.subprocess.run",
            return_value=_CompletedProc(1, "", "X11 display error"),
        ):
            window.start_button.click()
            self.assertTrue(
                _wait_until(
                    lambda: not manager.is_running() and window.start_button.isEnabled()
                )
            )

        self.assertEqual(window.status_indicator.text(), "Error")
        self.assertFalse(window.feedback_label.isHidden())
        self.assertIn("getactivewindow failed", window.feedback_label.text())
        self.assertNotIn("Traceback", window.feedback_label.text())

    def test_9_prevention_of_duplicate_starts(self) -> None:
        window, manager = self._make_window()
        window.code_editor.setPlainText("abc")
        window.focus_protection_checkbox.setChecked(False)
        window.countdown_spinbox.setValue(0)

        started = threading.Event()
        gate = threading.Event()
        start_calls = 0
        orig_start = manager.start_typing

        def spy_start(*args, **kwargs):
            nonlocal start_calls
            start_calls += 1
            return orig_start(*args, **kwargs)

        def fake_run(args, **_kwargs):
            started.set()
            gate.wait(timeout=2.0)
            return _CompletedProc(0, "", "")

        with patch.object(manager, "start_typing", side_effect=spy_start), patch(
            "engine.keyboard_controller.subprocess.run", side_effect=fake_run
        ):
            window.start_requested.emit()
            self.assertTrue(started.wait(timeout=2.0))
            # Even if signal is emitted directly while active, duplicate start is blocked
            window.start_requested.emit()
            self.assertEqual(start_calls, 1)

            gate.set()
            self.assertTrue(
                _wait_until(
                    lambda: not manager.is_running() and window.start_button.isEnabled()
                )
            )

    def test_10_safe_application_shutdown_cancels_worker_and_countdown(self) -> None:
        # Subcase A: close during active countdown
        w1, m1 = self._make_window()
        w1.code_editor.setPlainText("hello")
        w1.countdown_spinbox.setValue(5)
        w1.start_button.click()
        self.assertTrue(w1._is_counting_down)
        ev1 = QCloseEvent()
        w1.closeEvent(ev1)
        self.assertTrue(ev1.isAccepted())
        self.assertFalse(w1._is_counting_down)
        self.assertFalse(w1._countdown_timer.isActive())
        self.assertFalse(m1.is_running())

        # Subcase B: close while worker is paused
        w2, m2 = self._make_window()
        w2.code_editor.setPlainText("line1\nline2")
        w2.focus_protection_checkbox.setChecked(False)
        w2.countdown_spinbox.setValue(0)
        paused_ready = threading.Event()
        gate = threading.Event()

        def fake_run(args, **_kwargs):
            if args[-1] == "line1":
                paused_ready.set()
                gate.wait(timeout=2.0)
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            w2.start_button.click()
            self.assertTrue(paused_ready.wait(timeout=2.0))
            w2.pause_button.click()
            gate.set()
            self.app.processEvents()

            ev2 = QCloseEvent()
            w2.closeEvent(ev2)
            self.assertTrue(ev2.isAccepted())
            self.assertFalse(m2.is_running())

        # Subcase C: if shutdown times out, close event is ignored and thread is NOT destroyed
        w3, m3 = self._make_window()
        with patch.object(m3, "is_running", return_value=True), patch.object(
            m3, "shutdown", return_value=False
        ):
            ev3 = QCloseEvent()
            w3.closeEvent(ev3)
            self.assertFalse(ev3.isAccepted())
            self.assertFalse(w3.feedback_label.isHidden())


if __name__ == "__main__":
    unittest.main()

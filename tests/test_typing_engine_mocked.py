"""Mocked unit tests for TypingEngine Sentinel-Space Auto-Indent Reset."""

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

from engine.keyboard_controller import (
    ActiveWindowQueryError,
    KeyboardControllerError,
    X11KeyboardController,
)
from engine.typing_engine import (
    TargetWindowUnavailableError,
    TypingCancelledError,
    TypingEngine,
)


class SimulatedEditor:
    """Minimal editor buffer simulator modeling Return auto-indent, Shift+Home, and BackSpace."""

    def __init__(self, indent_on_return: str | callable = "") -> None:
        self.lines: list[str] = [""]
        self.row = 0
        self.col = 0
        self.selection_anchor: int | None = None
        self._indent_on_return = indent_on_return

    def get_text(self) -> str:
        """Return full buffer contents."""
        return "\n".join(self.lines)

    def apply_xdotool_command(self, args: list[str]) -> None:
        """Apply an xdotool argument list to the simulated editor buffer."""
        subcommand = args[1]
        payload = args[-1]

        if subcommand == "type":
            self._insert_text(payload)
            return

        if subcommand == "key":
            if payload == "Return":
                self._press_return()
            elif payload == "Shift+Home":
                self._press_shift_home()
            elif payload == "BackSpace":
                self._press_backspace()
            elif payload.startswith("U") and len(payload) >= 5:
                self._insert_text(chr(int(payload[1:], 16)))
            else:
                raise AssertionError(f"Unexpected xdotool key payload: {payload!r}")
            return

        raise AssertionError(f"Unexpected xdotool subcommand: {subcommand!r}")

    def _insert_text(self, text: str) -> None:
        self._delete_selection_if_any()
        current = self.lines[self.row]
        self.lines[self.row] = current[: self.col] + text + current[self.col :]
        self.col += len(text)

    def _press_return(self) -> None:
        self._delete_selection_if_any()
        current = self.lines[self.row]
        before, after = current[: self.col], current[self.col :]
        self.lines[self.row] = before
        if callable(self._indent_on_return):
            auto_indent = self._indent_on_return(before)
        else:
            auto_indent = self._indent_on_return
        self.row += 1
        self.lines.insert(self.row, auto_indent + after)
        self.col = len(auto_indent)

    def _press_shift_home(self) -> None:
        self.selection_anchor = self.col
        self.col = 0

    def _press_backspace(self) -> None:
        if self._delete_selection_if_any():
            return
        if self.col > 0:
            current = self.lines[self.row]
            self.lines[self.row] = current[: self.col - 1] + current[self.col :]
            self.col -= 1
        elif self.row > 0:
            prev_len = len(self.lines[self.row - 1])
            self.lines[self.row - 1] += self.lines.pop(self.row)
            self.row -= 1
            self.col = prev_len

    def _delete_selection_if_any(self) -> bool:
        if self.selection_anchor is None:
            return False
        lo = min(self.col, self.selection_anchor)
        hi = max(self.col, self.selection_anchor)
        self.selection_anchor = None
        if lo == hi:
            return False
        current = self.lines[self.row]
        self.lines[self.row] = current[:lo] + current[hi:]
        self.col = lo
        return True


class _OkCompleted:
    returncode = 0
    stdout = ""
    stderr = ""


class TestTypingEngineSentinelSpace(unittest.TestCase):
    """Verify Sentinel-Space Auto-Indent Reset behavior and exact command order."""

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.controller = X11KeyboardController()
        self.engine = TypingEngine(controller=self.controller)

    def _run_with_simulator(
        self,
        text: str,
        indent_on_return: str | callable,
        *,
        interval: float = 0.04,
        auto_indent_delay: float = 0.05,
        reset_auto_indent: bool = True,
    ) -> tuple[str, list[tuple[str, object]]]:
        editor = SimulatedEditor(indent_on_return=indent_on_return)
        events: list[tuple[str, object]] = []

        def fake_run(args, **_kwargs):
            self.assertIs(_kwargs.get("shell"), False)
            events.append(("cmd", list(args)))
            editor.apply_xdotool_command(args)
            return _OkCompleted()

        def fake_sleep(seconds: float) -> None:
            events.append(("sleep", seconds))

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch(
            "engine.typing_engine.time.sleep", side_effect=fake_sleep
        ):
            self.engine.type_text(
                text,
                interval=interval,
                reset_auto_indent=reset_auto_indent,
                auto_indent_delay=auto_indent_delay,
            )

        return editor.get_text(), events

    def test_exact_operation_order_before_next_line(self) -> None:
        text = "first\n    second"
        result, events = self._run_with_simulator(
            text, indent_on_return="    ", interval=0.04, auto_indent_delay=0.05
        )
        self.assertEqual(result, text)
        self.assertEqual(
            events,
            [
                ("cmd", ["/usr/bin/xdotool", "type", "--delay", "40", "--", "first"]),
                ("cmd", ["/usr/bin/xdotool", "key", "--", "Return"]),
                ("sleep", 0.05),
                ("cmd", ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "]),
                ("cmd", ["/usr/bin/xdotool", "key", "--", "Shift+Home"]),
                ("cmd", ["/usr/bin/xdotool", "key", "--", "BackSpace"]),
                ("sleep", 0.04),
                ("cmd", ["/usr/bin/xdotool", "type", "--delay", "40", "--", "    second"]),
            ],
        )

    def test_default_disabled_preserves_existing_behavior(self) -> None:
        result, events = self._run_with_simulator(
            "A\nB", indent_on_return="", interval=0.0, reset_auto_indent=False
        )
        self.assertEqual(result, "A\nB")
        self.assertEqual(
            events,
            [
                ("cmd", ["/usr/bin/xdotool", "type", "--delay", "0", "--", "A"]),
                ("cmd", ["/usr/bin/xdotool", "key", "--", "Return"]),
                ("cmd", ["/usr/bin/xdotool", "type", "--delay", "0", "--", "B"]),
            ],
        )

    def test_case_a_editor_inserts_8_spaces(self) -> None:
        text = "for x in items:\n        process(x)\n        done(x)"
        result, _ = self._run_with_simulator(text, indent_on_return="        ")
        self.assertEqual(result, text)

    def test_case_b_editor_inserts_4_spaces(self) -> None:
        text = "def fn():\n    return 1"
        result, _ = self._run_with_simulator(text, indent_on_return="    ")
        self.assertEqual(result, text)

    def test_case_c_editor_inserts_no_indentation(self) -> None:
        text = "line1\n\nline3\n    indented"
        result, _ = self._run_with_simulator(text, indent_on_return="")
        self.assertEqual(result, text)

    def test_case_d_transition_8_spaces_to_4_spaces(self) -> None:
        text = "        inner_line\n    outer_line"
        result, _ = self._run_with_simulator(text, indent_on_return="        ")
        self.assertEqual(result, text)

    def test_case_e_transition_4_spaces_to_zero_indentation(self) -> None:
        text = "    indented_line\ntop_level_line"
        result, _ = self._run_with_simulator(text, indent_on_return="    ")
        self.assertEqual(result, text)

    def test_case_f_consecutive_blank_lines(self) -> None:
        text = "FirstLine\n\n\nAfterTwoBlankLines"
        for editor_indent in ("", "    ", "        "):
            with self.subTest(editor_indent=editor_indent):
                result, _ = self._run_with_simulator(text, indent_on_return=editor_indent)
                self.assertEqual(result, text)

    def test_case_g_tab_indentation(self) -> None:
        text = "func():\n\tstep1()\n\t\tstep2()\n\tstep3()"
        result, _ = self._run_with_simulator(text, indent_on_return="\t\t")
        self.assertEqual(result, text)

    def test_case_h_mixed_spaces_and_tabs(self) -> None:
        text = "    \tfour_spaces_then_tab\n\t    tab_then_four_spaces"
        result, _ = self._run_with_simulator(text, indent_on_return="    \t")
        self.assertEqual(result, text)

    def test_case_i_unicode_and_python_snippet(self) -> None:
        text = (
            "def calculate_total(items, tax_rate=0.18):\n"
            "    total = 0\n"
            "    for item in items:\n"
            '        total += item["price"] * (1 + tax_rate)\n'
            "\n"
            "    if total >= 1000 and total != 0:\n"
            '        print(f"Total: \u20b9{total:.2f}")\n'
            "    else:\n"
            '        print("Total is below \u20b91000")\n'
            "\n"
            "    return total"
        )

        def python_editor_indent(prev_line: str) -> str:
            leading = len(prev_line) - len(prev_line.lstrip(" "))
            extra = 4 if prev_line.rstrip().endswith(":") else 0
            return " " * (leading + extra)

        result, _ = self._run_with_simulator(text, indent_on_return=python_editor_indent)
        self.assertEqual(result, text)

    def test_crlf_and_cr_normalization(self) -> None:
        text_crlf = "line1\r\n    line2\r\n\r\nline4\rline5"
        expected = "line1\n    line2\n\nline4\nline5"
        result, _ = self._run_with_simulator(text_crlf, indent_on_return="    ")
        self.assertEqual(result, expected)

    def test_no_pyside6_dependency(self) -> None:
        self.assertNotIn("PySide6", sys.modules)


class TestTypingEngineCancellation(unittest.TestCase):
    """Deterministic unit tests for cooperative cancellation in TypingEngine."""

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.controller = X11KeyboardController()
        self.engine = TypingEngine(controller=self.controller)

    def test_exception_distinct_from_keyboard_controller_error(self) -> None:
        self.assertFalse(issubclass(TypingCancelledError, KeyboardControllerError))

    def test_cancellation_before_typing_begins(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\nline2",
                    reset_auto_indent=True,
                    cancel_event=cancel_event,
                )

        self.assertEqual(commands, [])

    def test_cancellation_after_first_line(self) -> None:
        cancel_event = threading.Event()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            if args[1] == "type" and args[-1] == "line1":
                cancel_event.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\nline2\nline3",
                    interval=0.04,
                    reset_auto_indent=False,
                    cancel_event=cancel_event,
                )

        self.assertEqual(
            commands,
            [["/usr/bin/xdotool", "type", "--delay", "40", "--", "line1"]],
        )

    def test_cancellation_during_typing_delay(self) -> None:
        cancel_event = threading.Event()
        commands: list[list[str]] = []
        wait_calls: list[float] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            return _OkCompleted()

        def fake_wait(timeout: float | None = None) -> bool:
            wait_calls.append(timeout)
            cancel_event.set()
            return True

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", side_effect=fake_wait
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "abcdefghij",
                    interval=0.04,
                    cancel_event=cancel_event,
                )

        self.assertEqual(wait_calls, [0.04])
        self.assertEqual(
            commands,
            [["/usr/bin/xdotool", "type", "--delay", "40", "--", "abcde"]],
        )

    def test_cancellation_between_text_chunks(self) -> None:
        cancel_event = threading.Event()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            # Cancel right after the second 5-char chunk is sent
            if len(commands) == 2:
                cancel_event.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", return_value=False
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "1234567890ABCDEFGHIJ",
                    interval=0.04,
                    cancel_event=cancel_event,
                )

        self.assertEqual(
            commands,
            [
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "12345"],
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "67890"],
            ],
        )

    def test_cancellation_during_auto_indent_delay_and_sentinel_steps(self) -> None:
        # Subcase 1: cancel during auto_indent_delay (after Return, before sentinel space)
        cancel_delay = threading.Event()
        cmds_delay: list[list[str]] = []

        def fake_run_delay(args, **_kwargs):
            cmds_delay.append(list(args))
            return _OkCompleted()

        def fake_wait_delay(timeout: float | None = None) -> bool:
            if timeout == 0.05:
                cancel_delay.set()
                return True
            return False

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run_delay), patch.object(
            cancel_delay, "wait", side_effect=fake_wait_delay
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\n    line2",
                    interval=0.04,
                    reset_auto_indent=True,
                    auto_indent_delay=0.05,
                    cancel_event=cancel_delay,
                )

        self.assertEqual(
            cmds_delay,
            [
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "line1"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
            ],
        )

        # Subcase 2: cancel right after sentinel space, before Shift+Home
        cancel_space = threading.Event()
        cmds_space: list[list[str]] = []

        def fake_run_space(args, **_kwargs):
            cmds_space.append(list(args))
            if args == ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "]:
                cancel_space.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run_space), patch.object(
            cancel_space, "wait", return_value=False
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\n    line2",
                    interval=0.04,
                    reset_auto_indent=True,
                    auto_indent_delay=0.05,
                    cancel_event=cancel_space,
                )

        self.assertEqual(
            cmds_space,
            [
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "line1"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "],
            ],
        )

        # Subcase 3: cancel right after Shift+Home, before BackSpace
        cancel_home = threading.Event()
        cmds_home: list[list[str]] = []

        def fake_run_home(args, **_kwargs):
            cmds_home.append(list(args))
            if args == ["/usr/bin/xdotool", "key", "--", "Shift+Home"]:
                cancel_home.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run_home), patch.object(
            cancel_home, "wait", return_value=False
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\n    line2",
                    interval=0.04,
                    reset_auto_indent=True,
                    auto_indent_delay=0.05,
                    cancel_event=cancel_home,
                )

        self.assertEqual(
            cmds_home,
            [
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "line1"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "],
                ["/usr/bin/xdotool", "key", "--", "Shift+Home"],
            ],
        )

        # Subcase 4: cancel right after BackSpace (before next line indentation/content)
        cancel_bs = threading.Event()
        cmds_bs: list[list[str]] = []

        def fake_run_bs(args, **_kwargs):
            cmds_bs.append(list(args))
            if args == ["/usr/bin/xdotool", "key", "--", "BackSpace"]:
                cancel_bs.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run_bs), patch.object(
            cancel_bs, "wait", return_value=False
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "line1\n    line2",
                    interval=0.04,
                    reset_auto_indent=True,
                    auto_indent_delay=0.05,
                    cancel_event=cancel_bs,
                )

        self.assertEqual(
            cmds_bs,
            [
                ["/usr/bin/xdotool", "type", "--delay", "40", "--", "line1"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "],
                ["/usr/bin/xdotool", "key", "--", "Shift+Home"],
                ["/usr/bin/xdotool", "key", "--", "BackSpace"],
            ],
        )

    def test_cancellation_before_line_content_after_indentation(self) -> None:
        cancel_event = threading.Event()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            if args == ["/usr/bin/xdotool", "type", "--delay", "40", "--", "    "]:
                cancel_event.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", return_value=False
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "    secret_content",
                    interval=0.04,
                    cancel_event=cancel_event,
                )

        self.assertEqual(
            commands,
            [["/usr/bin/xdotool", "type", "--delay", "40", "--", "    "]],
        )

    def test_unset_cancel_event_preserves_unicode_multiline_and_sentinel_space(self) -> None:
        text = (
            "def calculate_total(items, tax_rate=0.18):\n"
            "    total = 0\n"
            "    for item in items:\n"
            '        total += item["price"] * (1 + tax_rate)\n'
            "\n"
            "    if total >= 1000 and total != 0:\n"
            '        print(f"Total: \u20b9{total:.2f}")\n'
            "    else:\n"
            '        print("Total is below \u20b91000")\n'
            "\n"
            "    return total"
        )

        def python_editor_indent(prev_line: str) -> str:
            leading = len(prev_line) - len(prev_line.lstrip(" "))
            extra = 4 if prev_line.rstrip().endswith(":") else 0
            return " " * (leading + extra)

        editor = SimulatedEditor(indent_on_return=python_editor_indent)
        cancel_event = threading.Event()

        def fake_run(args, **_kwargs):
            self.assertIs(_kwargs.get("shell"), False)
            editor.apply_xdotool_command(args)
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", return_value=False
        ):
            self.engine.type_text(
                text,
                interval=0.04,
                reset_auto_indent=True,
                auto_indent_delay=0.05,
                cancel_event=cancel_event,
            )

        self.assertEqual(editor.get_text(), text)

    def test_invalid_cancel_event_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            self.engine.type_text("hello", cancel_event="not-an-event")  # type: ignore[arg-type]


class TestTypingEnginePauseResume(unittest.TestCase):
    """Deterministic unit tests for pause/resume and cancellation priority."""

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.controller = X11KeyboardController()
        self.engine = TypingEngine(controller=self.controller)

    def test_pause_before_typing_starts_then_resume(self) -> None:
        pause_event = threading.Event()
        pause_event.set()
        pause_loop_entered = threading.Event()
        commands: list[list[str]] = []
        outcome: dict[str, object] = {}

        orig_wait_if_paused = TypingEngine._wait_if_paused

        def spy_wait_if_paused(cancel_ev, pause_ev):
            if pause_ev is not None and pause_ev.is_set():
                pause_loop_entered.set()
            return orig_wait_if_paused(cancel_ev, pause_ev)

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            return _OkCompleted()

        def worker():
            try:
                self.engine.type_text("hello", interval=0.0, pause_event=pause_event)
                outcome["status"] = "completed"
            except Exception as exc:  # pragma: no cover - diagnostic
                outcome["error"] = exc

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            TypingEngine, "_wait_if_paused", side_effect=spy_wait_if_paused
        ):
            thread = threading.Thread(target=worker)
            thread.start()
            self.assertTrue(pause_loop_entered.wait(timeout=2.0))
            self.assertEqual(commands, [])

            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome, {"status": "completed"})
        self.assertEqual(commands, [["/usr/bin/xdotool", "type", "--delay", "0", "--", "hello"]])

    def test_pause_between_lines_and_resume(self) -> None:
        pause_event = threading.Event()
        paused_between_lines = threading.Event()
        resumed_event = threading.Event()
        editor = SimulatedEditor()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            editor.apply_xdotool_command(args)
            if args[-1] == "line1":
                pause_event.set()
                paused_between_lines.set()
            return _OkCompleted()

        def worker():
            self.engine.type_text("line1\nline2", interval=0.0, pause_event=pause_event)
            resumed_event.set()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            thread = threading.Thread(target=worker)
            thread.start()
            self.assertTrue(paused_between_lines.wait(timeout=2.0))
            self.assertFalse(resumed_event.wait(timeout=0.05))
            self.assertEqual(
                commands,
                [["/usr/bin/xdotool", "type", "--delay", "0", "--", "line1"]],
            )

            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertTrue(resumed_event.is_set())
        self.assertEqual(editor.get_text(), "line1\nline2")

    def test_pause_between_ascii_chunks_and_resume(self) -> None:
        pause_event = threading.Event()
        paused_after_chunk1 = threading.Event()
        editor = SimulatedEditor()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            editor.apply_xdotool_command(args)
            if len(commands) == 1:
                pause_event.set()
                paused_after_chunk1.set()
            return _OkCompleted()

        def worker():
            self.engine.type_text(
                "1234567890ABCDEFGHIJ",
                interval=0.04,
                pause_event=pause_event,
            )

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            thread = threading.Thread(target=worker)
            thread.start()
            self.assertTrue(paused_after_chunk1.wait(timeout=2.0))
            # Verify no second chunk runs while paused
            threading.Event().wait(0.05)
            self.assertEqual(len(commands), 1)
            self.assertEqual(editor.get_text(), "12345")

            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(editor.get_text(), "1234567890ABCDEFGHIJ")

    def test_pause_during_typing_delay_preserves_remaining_delay(self) -> None:
        pause_event = threading.Event()
        cancel_event = threading.Event()
        paused_in_delay = threading.Event()
        release_pause_gate = threading.Event()
        editor = SimulatedEditor()
        commands: list[list[str]] = []
        delay_slices_before_chunk2: list[float] = []
        in_pause_count = 0

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            editor.apply_xdotool_command(args)
            return _OkCompleted()

        def fake_wait(timeout: float | None = None) -> bool:
            nonlocal in_pause_count
            if pause_event.is_set():
                in_pause_count += 1
                paused_in_delay.set()
                release_pause_gate.wait(timeout=2.0)
                pause_event.clear()
                return False

            if len(commands) == 1:
                delay_slices_before_chunk2.append(round(timeout or 0.0, 4))
                if len(delay_slices_before_chunk2) == 1:
                    pause_event.set()
            return False

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", side_effect=fake_wait
        ):
            thread = threading.Thread(
                target=self.engine.type_text,
                kwargs={
                    "text": "abcdefghij",
                    "interval": 0.03,
                    "cancel_event": cancel_event,
                    "pause_event": pause_event,
                },
            )
            thread.start()
            self.assertTrue(paused_in_delay.wait(timeout=2.0))
            self.assertEqual(len(commands), 1)
            release_pause_gate.set()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(in_pause_count, 1)
        # 0.03s total delay = 3 slices of 0.01s; pausing after slice 1 did not consume remaining 0.02s
        self.assertEqual(delay_slices_before_chunk2, [0.01, 0.01, 0.01])
        self.assertEqual(editor.get_text(), "abcdefghij")

    def test_pause_during_sentinel_space_cleanup_resumes_exact_step(self) -> None:
        pause_event = threading.Event()
        paused_after_return = threading.Event()
        editor = SimulatedEditor(indent_on_return="    ")
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            editor.apply_xdotool_command(args)
            if args == ["/usr/bin/xdotool", "key", "--", "Return"]:
                pause_event.set()
                paused_after_return.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            thread = threading.Thread(
                target=self.engine.type_text,
                kwargs={
                    "text": "first\n    second",
                    "interval": 0.0,
                    "reset_auto_indent": True,
                    "auto_indent_delay": 0.0,
                    "pause_event": pause_event,
                },
            )
            thread.start()
            self.assertTrue(paused_after_return.wait(timeout=2.0))
            threading.Event().wait(0.05)
            self.assertEqual(
                commands,
                [
                    ["/usr/bin/xdotool", "type", "--delay", "0", "--", "first"],
                    ["/usr/bin/xdotool", "key", "--", "Return"],
                ],
            )

            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(editor.get_text(), "first\n    second")
        self.assertEqual(
            commands,
            [
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "first"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "],
                ["/usr/bin/xdotool", "key", "--", "Shift+Home"],
                ["/usr/bin/xdotool", "key", "--", "BackSpace"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "    "],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "second"],
            ],
        )

    def test_resume_continues_from_exact_position_with_unicode_and_multiline(self) -> None:
        text = "def fn():\n    print(\"₹\")\n    return 1"
        pause_event = threading.Event()
        paused_on_rupee = threading.Event()
        editor = SimulatedEditor(indent_on_return="    ")

        def fake_run(args, **_kwargs):
            editor.apply_xdotool_command(args)
            if args == ["/usr/bin/xdotool", "key", "--", "U20B9"]:
                pause_event.set()
                paused_on_rupee.set()
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            thread = threading.Thread(
                target=self.engine.type_text,
                kwargs={
                    "text": text,
                    "interval": 0.0,
                    "reset_auto_indent": True,
                    "auto_indent_delay": 0.0,
                    "pause_event": pause_event,
                },
            )
            thread.start()
            self.assertTrue(paused_on_rupee.wait(timeout=2.0))
            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(editor.get_text(), text)

    def test_cancellation_while_paused_raises_without_resuming(self) -> None:
        pause_event = threading.Event()
        cancel_event = threading.Event()
        paused_after_line1 = threading.Event()
        commands: list[list[str]] = []
        outcome: dict[str, object] = {}

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            if args[-1] == "line1":
                pause_event.set()
                paused_after_line1.set()
            return _OkCompleted()

        def worker():
            try:
                self.engine.type_text(
                    "line1\nline2",
                    interval=0.0,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                )
                outcome["status"] = "completed"
            except TypingCancelledError as exc:
                outcome["status"] = "cancelled"
                outcome["error"] = exc

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            thread = threading.Thread(target=worker)
            thread.start()
            self.assertTrue(paused_after_line1.wait(timeout=2.0))
            # Cancel while still paused
            cancel_event.set()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome.get("status"), "cancelled")
        self.assertTrue(pause_event.is_set())
        self.assertEqual(
            commands,
            [["/usr/bin/xdotool", "type", "--delay", "0", "--", "line1"]],
        )

    def test_cancellation_priority_when_both_events_set(self) -> None:
        pause_event = threading.Event()
        cancel_event = threading.Event()
        pause_event.set()
        cancel_event.set()
        commands: list[list[str]] = []

        def fake_run(args, **_kwargs):
            commands.append(list(args))
            return _OkCompleted()

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "hello\nworld",
                    reset_auto_indent=True,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                )

        self.assertEqual(commands, [])

    def test_invalid_pause_event_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            self.engine.type_text("hello", pause_event="not-an-event")  # type: ignore[arg-type]


class _CompletedProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestTypingEngineFocusProtection(unittest.TestCase):
    """Deterministic tests for automatic X11 window focus-loss protection."""

    def setUp(self) -> None:
        self.env_patch = patch.dict(
            os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, clear=False
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.controller = X11KeyboardController()
        self.engine = TypingEngine(controller=self.controller)

    def test_target_window_captured_and_unchanged_types_cleanly(self) -> None:
        editor = SimulatedEditor()
        query_calls: list[list[str]] = []
        poll_sleeps: list[float] = []

        def fake_run(args, **_kwargs):
            self.assertIs(_kwargs.get("shell"), False)
            if args[1] == "getactivewindow":
                query_calls.append(list(args))
                return _CompletedProc(0, "1001\n", "")
            if args[1] == "getwindowgeometry":
                raise AssertionError("window_exists should not be called when focus is unchanged")
            editor.apply_xdotool_command(args)
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch(
            "engine.typing_engine.time.sleep", side_effect=lambda d: poll_sleeps.append(d)
        ):
            self.engine.type_text("hello\nworld", interval=0.0, protect_focus=True)

        self.assertEqual(editor.get_text(), "hello\nworld")
        self.assertEqual(query_calls[0], ["/usr/bin/xdotool", "getactivewindow"])
        self.assertGreaterEqual(len(query_calls), 2)
        self.assertEqual(poll_sleeps, [])

    def test_focus_lost_then_restored_resumes_without_typing_elsewhere(self) -> None:
        active_window = "1001"
        editor_target = SimulatedEditor()
        editor_other = SimulatedEditor()
        poll_count = 0
        poll_intervals: list[float] = []
        typed_while_unfocused: list[list[str]] = []

        def fake_run(args, **_kwargs):
            nonlocal active_window, poll_count
            subcmd = args[1]
            if subcmd == "getactivewindow":
                return _CompletedProc(0, f"{active_window}\n", "")
            if subcmd == "getwindowgeometry":
                self.assertEqual(args[2], "1001")
                return _CompletedProc(0, "Window 1001\n", "")

            if active_window != "1001":
                typed_while_unfocused.append(list(args))
                editor_other.apply_xdotool_command(args)
            else:
                editor_target.apply_xdotool_command(args)
                if args[-1] == "12345":
                    active_window = "2002"
            return _CompletedProc(0, "", "")

        def fake_sleep(seconds: float) -> None:
            nonlocal active_window, poll_count
            poll_intervals.append(seconds)
            poll_count += 1
            if poll_count == 2:
                active_window = "1001"

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch(
            "engine.typing_engine.time.sleep", side_effect=fake_sleep
        ):
            self.engine.type_text("1234567890", interval=0.04, protect_focus=True)

        self.assertEqual(typed_while_unfocused, [])
        self.assertEqual(editor_other.get_text(), "")
        self.assertEqual(editor_target.get_text(), "1234567890")
        self.assertIn(0.10, poll_intervals)

    def test_cancellation_while_waiting_for_focus_restoration(self) -> None:
        active_window = "1001"
        cancel_event = threading.Event()
        commands: list[list[str]] = []
        poll_waits: list[float] = []

        def fake_run(args, **_kwargs):
            nonlocal active_window
            if args[1] == "getactivewindow":
                return _CompletedProc(0, f"{active_window}\n", "")
            if args[1] == "getwindowgeometry":
                return _CompletedProc(0, "Window 1001\n", "")
            commands.append(list(args))
            if args[-1] == "abcde":
                active_window = "2002"
            return _CompletedProc(0, "", "")

        def fake_wait(timeout: float | None = None) -> bool:
            poll_waits.append(timeout or 0.0)
            if timeout == 0.10:
                cancel_event.set()
                return True
            return False

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            cancel_event, "wait", side_effect=fake_wait
        ):
            with self.assertRaises(TypingCancelledError):
                self.engine.type_text(
                    "abcdefghij",
                    interval=0.04,
                    cancel_event=cancel_event,
                    protect_focus=True,
                )

        self.assertIn(0.10, poll_waits)
        self.assertEqual(
            commands,
            [["/usr/bin/xdotool", "type", "--delay", "40", "--", "abcde"]],
        )

    def test_manual_pause_and_focus_loss_restoration_does_not_override_pause(self) -> None:
        active_window = "1001"
        pause_event = threading.Event()
        cancel_event = threading.Event()
        entered_pause = threading.Event()
        focus_restored_while_paused = threading.Event()
        editor = SimulatedEditor()

        def fake_run(args, **_kwargs):
            nonlocal active_window
            if args[1] == "getactivewindow":
                return _CompletedProc(0, f"{active_window}\n", "")
            if args[1] == "getwindowgeometry":
                return _CompletedProc(0, "Window 1001\n", "")
            editor.apply_xdotool_command(args)
            if args[-1] == "first":
                active_window = "2002"
            return _CompletedProc(0, "", "")

        orig_wait_if_paused = TypingEngine._wait_if_paused

        def spy_wait_if_paused(cancel_ev, pause_ev):
            if pause_ev is not None and pause_ev.is_set():
                entered_pause.set()
            return orig_wait_if_paused(cancel_ev, pause_ev)

        orig_wait_slice = TypingEngine._wait_slice

        def spy_wait_slice(duration, cancel_ev):
            if duration == 0.10 and active_window == "2002":
                # Manual pause engages while focus is lost
                pause_event.set()
            return orig_wait_slice(duration, cancel_ev)

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch.object(
            TypingEngine, "_wait_if_paused", side_effect=spy_wait_if_paused
        ), patch.object(TypingEngine, "_wait_slice", side_effect=spy_wait_slice):
            thread = threading.Thread(
                target=self.engine.type_text,
                kwargs={
                    "text": "first\nsecond",
                    "interval": 0.0,
                    "cancel_event": cancel_event,
                    "pause_event": pause_event,
                    "protect_focus": True,
                },
            )
            thread.start()
            self.assertTrue(entered_pause.wait(timeout=2.0))
            # Restore focus while still manually paused
            active_window = "1001"
            focus_restored_while_paused.set()
            threading.Event().wait(0.05)
            # Manual pause must NOT be overridden by focus restoration
            self.assertTrue(thread.is_alive())
            self.assertEqual(editor.get_text(), "first")

            pause_event.clear()
            thread.join(timeout=2.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(editor.get_text(), "first\nsecond")

    def test_focus_loss_during_sentinel_cleanup_resumes_exact_step(self) -> None:
        active_window = "1001"
        editor = SimulatedEditor(indent_on_return="    ")
        commands: list[list[str]] = []
        poll_calls = 0

        def fake_run(args, **_kwargs):
            nonlocal active_window
            if args[1] == "getactivewindow":
                return _CompletedProc(0, f"{active_window}\n", "")
            if args[1] == "getwindowgeometry":
                return _CompletedProc(0, "Window 1001\n", "")
            commands.append(list(args))
            editor.apply_xdotool_command(args)
            if args == ["/usr/bin/xdotool", "key", "--", "Return"]:
                active_window = "2002"
            return _CompletedProc(0, "", "")

        def fake_sleep(seconds: float) -> None:
            nonlocal active_window, poll_calls
            if seconds == 0.10:
                poll_calls += 1
                if poll_calls == 2:
                    active_window = "1001"

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run), patch(
            "engine.typing_engine.time.sleep", side_effect=fake_sleep
        ):
            self.engine.type_text(
                "first\n    second",
                interval=0.0,
                reset_auto_indent=True,
                auto_indent_delay=0.0,
                protect_focus=True,
            )

        self.assertEqual(poll_calls, 2)
        self.assertEqual(editor.get_text(), "first\n    second")
        self.assertEqual(
            commands,
            [
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "first"],
                ["/usr/bin/xdotool", "key", "--", "Return"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", " "],
                ["/usr/bin/xdotool", "key", "--", "Shift+Home"],
                ["/usr/bin/xdotool", "key", "--", "BackSpace"],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "    "],
                ["/usr/bin/xdotool", "type", "--delay", "0", "--", "second"],
            ],
        )

    def test_target_window_destroyed_raises_unavailable_error(self) -> None:
        active_window = "1001"
        editor = SimulatedEditor()

        def fake_run(args, **_kwargs):
            nonlocal active_window
            if args[1] == "getactivewindow":
                return _CompletedProc(0, f"{active_window}\n", "")
            if args[1] == "getwindowgeometry":
                return _CompletedProc(1, "", "window id # 0x3e9 does not exists!")
            editor.apply_xdotool_command(args)
            if args[-1] == "first":
                active_window = "2002"
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            with self.assertRaises(TargetWindowUnavailableError):
                self.engine.type_text("first\nsecond", interval=0.0, protect_focus=True)

        self.assertEqual(editor.get_text(), "first")

    def test_active_window_query_failure_raises_never_falls_back(self) -> None:
        typed: list[list[str]] = []

        def fake_run(args, **_kwargs):
            if args[1] == "getactivewindow":
                return _CompletedProc(1, "", "Your windowmanager claims not to support _NET_ACTIVE_WINDOW")
            typed.append(list(args))
            return _CompletedProc(0, "", "")

        with patch("engine.keyboard_controller.subprocess.run", side_effect=fake_run):
            with self.assertRaises(ActiveWindowQueryError):
                self.engine.type_text("should not type", protect_focus=True)

        self.assertEqual(typed, [])

    def test_invalid_active_window_id_raises_query_error(self) -> None:
        with patch(
            "engine.keyboard_controller.subprocess.run",
            return_value=_CompletedProc(0, "0\n", ""),
        ):
            with self.assertRaises(ActiveWindowQueryError):
                self.controller.get_active_window_id()

    def test_invalid_protect_focus_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            self.engine.type_text("hello", protect_focus="yes")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

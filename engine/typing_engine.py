"""High-level typing orchestration for KeyStroke.

Coordinates multiline typing, optional editor Auto-Indent Reset, cooperative
cancellation, pause/resume, and automatic focus-loss protection without
embedding GUI logic or direct subprocess calls.
"""

from __future__ import annotations

import math
import threading
import time

from engine.keyboard_controller import ActiveWindowQueryError, X11KeyboardController

_TARGET_CHUNK_SECONDS = 0.20
_MAX_CHUNK_CHARS = 20
_PAUSE_WAIT_SLICE = 0.01
_FOCUS_POLL_INTERVAL = 0.10


class TypingCancelledError(RuntimeError):
    """Raised when an active typing operation is cancelled via cancel_event."""


class FocusProtectionError(RuntimeError):
    """Base exception for focus-loss protection failures."""


class TargetWindowUnavailableError(FocusProtectionError):
    """Raised when the captured target X11 window is destroyed or unavailable."""


class TypingEngine:
    """Coordinates typing sessions using an X11KeyboardController."""

    def __init__(self, controller: X11KeyboardController | None = None) -> None:
        """Initialize the typing engine.

        Args:
            controller: Optional ``X11KeyboardController`` instance. When omitted,
                a default controller is instantiated.
        """
        self._controller = (
            controller if controller is not None else X11KeyboardController()
        )

    def type_text(
        self,
        text: str,
        interval: float = 0.04,
        reset_auto_indent: bool = False,
        auto_indent_delay: float = 0.05,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        protect_focus: bool = False,
    ) -> None:
        """Type text into the focused window with optional auto-indent reset, pause, cancel, and focus protection.

        Args:
            text: Source text to type. Empty strings are ignored.
            interval: Delay between keystrokes in seconds (default: 0.04).
            reset_auto_indent: Opt-in flag (default: ``False``). When enabled,
                each newline executes Sentinel-Space Cleanup:
                ``Return -> wait(auto_indent_delay) -> type_character(" ") ->
                Shift+Home -> BackSpace``.
            auto_indent_delay: Wait duration in seconds after ``Return`` before
                typing the sentinel space and sending ``Shift+Home`` and
                ``BackSpace`` (default: 0.05).
            cancel_event: Optional ``threading.Event`` used for cooperative
                cancellation. Always takes priority over pause and focus loss.
            pause_event: Optional ``threading.Event`` used for pause/resume.
                When ``pause_event.is_set()`` is ``True``, typing pauses at the
                next checkpoint until cleared.
            protect_focus: Opt-in flag (default: ``False``). When enabled,
                captures the active X11 window ID at startup and suspends typing
                if focus moves to another window until the original window
                regains focus.

        Raises:
            TypeError: If arguments have invalid types.
            ValueError: If delays are negative/non-finite or ``text`` has NUL bytes.
            TypingCancelledError: If ``cancel_event`` is set before or during typing.
            TargetWindowUnavailableError: If the captured target window closes while unfocused.
            ActiveWindowQueryError: If querying the active X11 window fails.
            KeyboardControllerError: If keyboard injection fails.
        """
        if not isinstance(text, str):
            raise TypeError("text must be a string.")
        if not isinstance(reset_auto_indent, bool):
            raise TypeError("reset_auto_indent must be a boolean.")
        if not isinstance(protect_focus, bool):
            raise TypeError("protect_focus must be a boolean.")
        self._validate_non_negative_finite(interval, "interval")
        self._validate_non_negative_finite(auto_indent_delay, "auto_indent_delay")
        self._validate_event_or_none(cancel_event, "cancel_event")
        self._validate_event_or_none(pause_event, "pause_event")
        if "\x00" in text:
            raise ValueError("text cannot contain NUL bytes ('\\x00').")

        self._wait_if_paused(cancel_event, pause_event)
        if text == "":
            return

        if cancel_event is None and pause_event is None and not protect_focus:
            if not reset_auto_indent:
                self._controller.type_text(text, interval=interval)
                return

            normalized = text.replace("\r\n", "\n").replace("\r", "\n")
            lines = normalized.split("\n")
            for index, line in enumerate(lines):
                if line:
                    self._controller.type_text(line, interval=interval)
                if index < len(lines) - 1:
                    self._reset_newline_with_auto_indent(auto_indent_delay)
                    if interval > 0:
                        time.sleep(interval)
            return

        target_window_id: str | None = None
        if protect_focus:
            target_window_id = self._controller.get_active_window_id()

        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        chunk_size = self._compute_chunk_size(interval)

        for index, line in enumerate(lines):
            self._wait_if_paused(cancel_event, pause_event)
            if line:
                self._type_line_controlled(
                    line,
                    interval=interval,
                    chunk_size=chunk_size,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    target_window_id=target_window_id,
                )

            if index < len(lines) - 1:
                if reset_auto_indent:
                    self._reset_newline_with_auto_indent(
                        auto_indent_delay,
                        cancel_event=cancel_event,
                        pause_event=pause_event,
                        target_window_id=target_window_id,
                    )
                else:
                    self._ensure_ready(cancel_event, pause_event, target_window_id)
                    self._controller.tap_key("Return")

                self._wait_interruptible(interval, cancel_event, pause_event)

    def _type_line_controlled(
        self,
        line: str,
        *,
        interval: float,
        chunk_size: int,
        cancel_event: threading.Event | None,
        pause_event: threading.Event | None,
        target_window_id: str | None,
    ) -> None:
        """Type a line's indentation and content in responsive, protected chunks."""
        indent_len = len(line) - len(line.lstrip(" \t"))
        indentation = line[:indent_len]
        content = line[indent_len:]

        if indentation:
            self._type_runs_controlled(
                indentation,
                interval=interval,
                chunk_size=chunk_size,
                cancel_event=cancel_event,
                pause_event=pause_event,
                target_window_id=target_window_id,
            )
            if content:
                self._wait_interruptible(interval, cancel_event, pause_event)

        if content:
            self._type_runs_controlled(
                content,
                interval=interval,
                chunk_size=chunk_size,
                cancel_event=cancel_event,
                pause_event=pause_event,
                target_window_id=target_window_id,
            )

    def _type_runs_controlled(
        self,
        text: str,
        *,
        interval: float,
        chunk_size: int,
        cancel_event: threading.Event | None,
        pause_event: threading.Event | None,
        target_window_id: str | None,
    ) -> None:
        """Dispatch ASCII chunks via type_text and non-ASCII characters individually."""
        units: list[tuple[bool, str]] = []
        ascii_buf: list[str] = []

        for char in text:
            code = ord(char)
            if char == "\t" or 0x20 <= code <= 0x7E:
                ascii_buf.append(char)
                if len(ascii_buf) >= chunk_size:
                    units.append((True, "".join(ascii_buf)))
                    ascii_buf.clear()
            else:
                if ascii_buf:
                    units.append((True, "".join(ascii_buf)))
                    ascii_buf.clear()
                units.append((False, char))

        if ascii_buf:
            units.append((True, "".join(ascii_buf)))

        for idx, (is_ascii, unit) in enumerate(units):
            self._ensure_ready(cancel_event, pause_event, target_window_id)
            if is_ascii:
                self._controller.type_text(unit, interval=interval)
            else:
                self._controller.type_character(unit)

            if idx < len(units) - 1:
                self._wait_interruptible(interval, cancel_event, pause_event)

    def _reset_newline_with_auto_indent(
        self,
        auto_indent_delay: float,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        target_window_id: str | None = None,
    ) -> None:
        """Send Return, wait, type a sentinel space, then clear via Shift+Home and BackSpace."""
        self._ensure_ready(cancel_event, pause_event, target_window_id)
        self._controller.tap_key("Return")
        self._wait_interruptible(auto_indent_delay, cancel_event, pause_event)

        self._ensure_ready(cancel_event, pause_event, target_window_id)
        self._controller.type_character(" ")

        self._ensure_ready(cancel_event, pause_event, target_window_id)
        self._controller.tap_key("Shift+Home")

        self._ensure_ready(cancel_event, pause_event, target_window_id)
        self._controller.tap_key("BackSpace")

        self._wait_if_paused(cancel_event, pause_event)

    def _ensure_ready(
        self,
        cancel_event: threading.Event | None,
        pause_event: threading.Event | None,
        target_window_id: str | None,
    ) -> None:
        """Enforce cancellation priority, manual pause, and target window focus."""
        self._wait_if_paused(cancel_event, pause_event)
        if target_window_id is None:
            return

        while True:
            self._wait_if_paused(cancel_event, pause_event)
            current_window_id = self._controller.get_active_window_id()
            if current_window_id == target_window_id:
                self._check_cancelled(cancel_event)
                if pause_event is not None and pause_event.is_set():
                    continue
                return

            if not self._controller.window_exists(target_window_id):
                raise TargetWindowUnavailableError(
                    f"Target X11 window {target_window_id} is no longer available."
                )

            self._wait_slice(_FOCUS_POLL_INTERVAL, cancel_event)

    @staticmethod
    def _compute_chunk_size(interval: float) -> int:
        """Choose ASCII chunk size targeting ~100-250ms per xdotool invocation."""
        if interval <= 0:
            return _MAX_CHUNK_CHARS
        return max(1, min(_MAX_CHUNK_CHARS, int(_TARGET_CHUNK_SECONDS / interval)))

    @staticmethod
    def _check_cancelled(cancel_event: threading.Event | None) -> None:
        """Raise TypingCancelledError if the cancellation event is set."""
        if cancel_event is not None and cancel_event.is_set():
            raise TypingCancelledError("Typing operation was cancelled.")

    @classmethod
    def _wait_slice(
        cls,
        duration: float,
        cancel_event: threading.Event | None,
    ) -> None:
        """Sleep for a short slice, waking immediately on cancel_event."""
        cls._check_cancelled(cancel_event)
        if duration <= 0:
            return
        if cancel_event is not None:
            if cancel_event.wait(duration):
                raise TypingCancelledError("Typing operation was cancelled.")
        else:
            time.sleep(duration)

    @classmethod
    def _wait_if_paused(
        cls,
        cancel_event: threading.Event | None,
        pause_event: threading.Event | None,
    ) -> None:
        """Check cancellation and block without busy-waiting while pause_event is set."""
        cls._check_cancelled(cancel_event)
        if pause_event is None:
            return

        while pause_event.is_set():
            cls._wait_slice(_PAUSE_WAIT_SLICE, cancel_event)

        cls._check_cancelled(cancel_event)

    @classmethod
    def _wait_interruptible(
        cls,
        duration: float,
        cancel_event: threading.Event | None,
        pause_event: threading.Event | None = None,
    ) -> None:
        """Sleep for ``duration`` seconds without consuming delay while paused."""
        cls._wait_if_paused(cancel_event, pause_event)
        if duration <= 0:
            return

        if pause_event is None:
            cls._wait_slice(duration, cancel_event)
            return

        remaining = duration
        while remaining > 0:
            cls._wait_if_paused(cancel_event, pause_event)
            step = min(remaining, _PAUSE_WAIT_SLICE)
            cls._wait_slice(step, cancel_event)
            remaining -= step

        cls._wait_if_paused(cancel_event, pause_event)

    @staticmethod
    def _validate_event_or_none(event: object, name: str) -> None:
        """Validate that an optional synchronization argument exposes Event methods."""
        if event is not None and not (
            callable(getattr(event, "is_set", None))
            and callable(getattr(event, "wait", None))
        ):
            raise TypeError(f"{name} must be a threading.Event or None.")

    @staticmethod
    def _validate_non_negative_finite(value: float, name: str) -> None:
        """Ensure a timing parameter is a finite non-negative number."""
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{name} must be a non-negative finite number.")

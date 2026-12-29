"""X11 keyboard injection backend powered by xdotool.

This module is intentionally independent of any GUI framework (such as PySide6)
and performs all keyboard input through subprocess argument lists without
shell interpolation or clipboard manipulation.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import time

_XDOTOOL_STDERR_ERROR_MARKERS = (
    "I don't what key produces",
    "Failure converting key sequence",
    "Error: Invalid key sequence",
    "(symbol) No such key name",
)


class KeyboardControllerError(RuntimeError):
    """Base exception for X11 keyboard controller failures."""


class MissingDependencyError(KeyboardControllerError):
    """Raised when a required external dependency (such as xdotool) is missing."""


class X11EnvironmentError(KeyboardControllerError):
    """Raised when an active X11 graphical environment is not available."""


class CommandExecutionError(KeyboardControllerError):
    """Raised when an xdotool subprocess fails or times out."""

    def __init__(
        self,
        message: str,
        command: list[str],
        returncode: int | None = None,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        super().__init__(message)
        self.command = command
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class ActiveWindowQueryError(KeyboardControllerError):
    """Raised when querying the active X11 window or its availability fails."""


class X11KeyboardController:
    """Dispatches simulated X11 keyboard events to the focused window via xdotool."""

    def __init__(
        self,
        clear_modifiers: bool = False,
        xdotool_path: str = "xdotool",
        command_timeout: float = 30.0,
    ) -> None:
        """Initialize the controller and validate the X11/xdotool environment.

        Args:
            clear_modifiers: Whether to pass ``--clearmodifiers`` to ``xdotool``
                when typing or pressing keys.
            xdotool_path: Executable name or path for ``xdotool``.
            command_timeout: Minimum subprocess timeout in seconds.
        """
        if not xdotool_path or not xdotool_path.strip():
            raise ValueError("xdotool_path must be a non-empty string.")
        if (
            isinstance(command_timeout, bool)
            or not isinstance(command_timeout, (int, float))
            or not math.isfinite(command_timeout)
            or command_timeout <= 0
        ):
            raise ValueError("command_timeout must be a positive finite number.")

        self._clear_modifiers = clear_modifiers
        self._xdotool_path = xdotool_path
        self._command_timeout = float(command_timeout)
        self._xdotool_executable = self.validate_environment()

    def validate_environment(self) -> str:
        """Validate that the session runs under X11, DISPLAY is set, and xdotool exists.

        Returns:
            Resolved path to the ``xdotool`` executable.

        Raises:
            X11EnvironmentError: If the session is not X11 or ``DISPLAY`` is unset.
            MissingDependencyError: If ``xdotool`` cannot be found.
        """
        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
        if session_type and session_type.lower() != "x11":
            raise X11EnvironmentError(
                f"X11 session is required, but XDG_SESSION_TYPE='{session_type}'."
            )

        display = os.environ.get("DISPLAY", "").strip()
        if not display:
            raise X11EnvironmentError(
                "DISPLAY environment variable is not set or is empty; "
                "an active X11 display is required."
            )

        resolved_xdotool = shutil.which(self._xdotool_path)
        if not resolved_xdotool:
            raise MissingDependencyError(
                f"Required dependency '{self._xdotool_path}' was not found in PATH."
            )

        return resolved_xdotool

    def type_character(self, character: str) -> None:
        """Type a single character into the currently focused X11 window.

        Args:
            character: A single character string. Empty strings are ignored.

        Raises:
            TypeError: If ``character`` is not a string.
            ValueError: If ``character`` has length greater than 1 or is a NUL byte.
            KeyboardControllerError: If the environment or subprocess fails.
        """
        if not isinstance(character, str):
            raise TypeError("character must be a string.")
        if character == "":
            return
        if len(character) != 1:
            raise ValueError("character must be a single character.")
        if character == "\x00":
            raise ValueError("NUL byte ('\\x00') cannot be typed.")

        normalized = "\n" if character == "\r" else character
        if normalized == "\n":
            self.tap_key("Return")
        elif self._is_ascii_typeable(normalized):
            cmd = self._build_command("type", ["--delay", "0"], include_clearmodifiers=True)
            cmd.append(normalized)
            self._run_xdotool(cmd)
        else:
            self._type_unicode_keysym(normalized)

    def type_text(self, text: str, interval: float = 0.04) -> None:
        """Type a string into the currently focused X11 window.

        Printable ASCII segments (including spaces and ``\\t``) are sent via
        ``xdotool type``. Each ``\\n`` is sent explicitly via ``xdotool key Return``
        so line breaks work reliably across X11 applications, and non-ASCII
        characters (such as ``₹``) are sent via X11 Unicode keysyms (``UXXXX``).

        Args:
            text: Text to type. Empty strings are ignored.
            interval: Delay between keystrokes in seconds (default: 0.04).

        Raises:
            TypeError: If ``text`` is not a string.
            ValueError: If ``interval`` is negative/non-finite or ``text`` contains NUL.
            KeyboardControllerError: If the environment or subprocess fails.
        """
        if not isinstance(text, str):
            raise TypeError("text must be a string.")
        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or not math.isfinite(interval)
            or interval < 0
        ):
            raise ValueError("interval must be a non-negative finite number.")
        if "\x00" in text:
            raise ValueError("text cannot contain NUL bytes ('\\x00').")
        if text == "":
            return

        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        delay_ms = round(interval * 1000)
        segments = self._split_typing_segments(normalized)

        for index, (segment_kind, segment_value) in enumerate(segments):
            if segment_kind == "text":
                cmd = self._build_command(
                    "type",
                    ["--delay", str(delay_ms)],
                    include_clearmodifiers=True,
                )
                cmd.append(segment_value)
                estimated_duration = len(segment_value) * (delay_ms / 1000.0)
                timeout = max(self._command_timeout, estimated_duration + 10.0)
                self._run_xdotool(cmd, timeout=timeout)
            elif segment_kind == "newline":
                self.tap_key("Return")
            else:
                self._type_unicode_keysym(segment_value)

            if interval > 0 and index < len(segments) - 1:
                time.sleep(interval)

    def press_key(self, key: str) -> None:
        """Send a keydown (press) event for an X11 key or key combination.

        Args:
            key: X11 keysym name (for example, ``"Return"`` or ``"Shift_L"``).
                Empty/whitespace-only inputs are ignored.

        Raises:
            TypeError: If ``key`` is not a string.
            KeyboardControllerError: If the environment or subprocess fails.
        """
        if not isinstance(key, str):
            raise TypeError("key must be a string.")
        if not key.strip():
            return

        cmd = self._build_command("keydown", include_clearmodifiers=True)
        cmd.append(key)
        self._run_xdotool(cmd)

    def release_key(self, key: str) -> None:
        """Send a keyup (release) event for an X11 key or key combination.

        Args:
            key: X11 keysym name (for example, ``"Return"`` or ``"Shift_L"``).
                Empty/whitespace-only inputs are ignored.

        Raises:
            TypeError: If ``key`` is not a string.
            KeyboardControllerError: If the environment or subprocess fails.
        """
        if not isinstance(key, str):
            raise TypeError("key must be a string.")
        if not key.strip():
            return

        cmd = self._build_command("keyup", include_clearmodifiers=False)
        cmd.append(key)
        self._run_xdotool(cmd)

    def get_active_window_id(self) -> str:
        """Return the active top-level X11 window ID via ``xdotool getactivewindow``.

        Returns:
            Positive integer window ID as a string.

        Raises:
            MissingDependencyError: If ``xdotool`` cannot be found.
            ActiveWindowQueryError: If the X11 query fails or returns an invalid ID.
        """
        cmd = [self._xdotool_executable, "getactivewindow"]
        try:
            result = self._execute_subprocess(cmd, timeout=self._command_timeout)
        except MissingDependencyError:
            raise
        except CommandExecutionError as exc:
            raise ActiveWindowQueryError(
                f"Failed to query active X11 window: {exc}"
            ) from exc

        stderr = result.stderr.strip()
        stdout = result.stdout.strip()
        if result.returncode != 0:
            detail = stderr or stdout or "no error output"
            raise ActiveWindowQueryError(
                f"xdotool getactivewindow failed with exit code {result.returncode}: {detail}"
            )

        window_id = stdout.splitlines()[0].strip() if stdout else ""
        if not window_id.isdigit() or int(window_id) <= 0:
            raise ActiveWindowQueryError(
                f"Invalid active X11 window ID returned by xdotool: {stdout!r}"
            )
        return window_id

    def window_exists(self, window_id: str) -> bool:
        """Check whether an X11 window ID still exists via ``xdotool getwindowgeometry``.

        Args:
            window_id: X11 window ID string.

        Returns:
            ``True`` if the window exists, ``False`` if X11 reports the window
            no longer exists.

        Raises:
            ValueError: If ``window_id`` is not a positive integer string.
            MissingDependencyError: If ``xdotool`` cannot be found.
            ActiveWindowQueryError: If the X11 query fails due to display/subprocess error.
        """
        if not isinstance(window_id, str) or not window_id.isdigit() or int(window_id) <= 0:
            raise ValueError(f"window_id must be a positive integer string, got {window_id!r}.")

        cmd = [self._xdotool_executable, "getwindowgeometry", window_id]
        try:
            result = self._execute_subprocess(cmd, timeout=self._command_timeout)
        except MissingDependencyError:
            raise
        except CommandExecutionError as exc:
            raise ActiveWindowQueryError(
                f"Failed to verify target window {window_id}: {exc}"
            ) from exc

        if result.returncode == 0:
            return True

        stderr_lower = result.stderr.strip().lower()
        missing_markers = (
            "does not exist",
            "badwindow",
            "xgetwindowattributes",
            "xgetgeometry",
            "no such window",
        )
        if any(marker in stderr_lower for marker in missing_markers):
            return False

        detail = result.stderr.strip() or result.stdout.strip() or "no error output"
        raise ActiveWindowQueryError(
            f"xdotool getwindowgeometry failed with exit code {result.returncode}: {detail}"
        )

    @staticmethod
    def _is_ascii_typeable(character: str) -> bool:
        """Return True for ASCII text characters sent directly via xdotool type."""
        code = ord(character)
        return character == "\t" or 0x20 <= code <= 0x7E

    @classmethod
    def _split_typing_segments(cls, text: str) -> list[tuple[str, str]]:
        """Split text into ``text``, ``newline``, and ``unicode`` dispatch units."""
        segments: list[tuple[str, str]] = []
        text_buffer: list[str] = []

        for char in text:
            if cls._is_ascii_typeable(char):
                text_buffer.append(char)
                continue

            if text_buffer:
                segments.append(("text", "".join(text_buffer)))
                text_buffer.clear()

            if char == "\n":
                segments.append(("newline", "\n"))
            else:
                segments.append(("unicode", char))

        if text_buffer:
            segments.append(("text", "".join(text_buffer)))

        return segments

    def tap_key(self, key: str) -> None:
        """Send a complete X11 key press-and-release event for a key or key combination.

        Args:
            key: X11 keysym or combination (for example, ``"Return"``,
                ``"Shift+Home"``, or ``"BackSpace"``). Empty/whitespace-only
                inputs are ignored.

        Raises:
            TypeError: If ``key`` is not a string.
            KeyboardControllerError: If the environment or subprocess fails.
        """
        if not isinstance(key, str):
            raise TypeError("key must be a string.")
        if not key.strip():
            return

        cmd = self._build_command("key", include_clearmodifiers=True)
        cmd.append(key)
        self._run_xdotool(cmd)

    def _type_unicode_keysym(self, character: str) -> None:
        """Dispatch a single character via X11 Unicode keysym (UXXXX)."""
        self.tap_key(f"U{ord(character):04X}")

    def _build_command(
        self,
        subcommand: str,
        options: list[str] | None = None,
        *,
        include_clearmodifiers: bool,
    ) -> list[str]:
        """Build an argument list for xdotool terminated with ``--``."""
        cmd = [self._xdotool_executable, subcommand]
        if options:
            cmd.extend(options)
        if include_clearmodifiers and self._clear_modifiers:
            cmd.append("--clearmodifiers")
        cmd.append("--")
        return cmd

    def _execute_subprocess(
        self, args: list[str], timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run an xdotool subprocess without shell=True and wrap OS/timeout errors."""
        effective_timeout = self._command_timeout if timeout is None else timeout
        try:
            return subprocess.run(
                args,
                shell=False,
                capture_output=True,
                text=True,
                check=False,
                timeout=effective_timeout,
            )
        except FileNotFoundError as exc:
            raise MissingDependencyError(
                f"xdotool executable not found at '{args[0]}'."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise CommandExecutionError(
                f"xdotool command timed out after {effective_timeout:.1f}s: {args[0]} {args[1]}",
                command=args,
            ) from exc
        except OSError as exc:
            raise CommandExecutionError(
                f"Failed to execute xdotool command: {exc}",
                command=args,
            ) from exc

    def _run_xdotool(self, args: list[str], timeout: float | None = None) -> None:
        """Execute an xdotool command via subprocess without shell=True."""
        result = self._execute_subprocess(args, timeout=timeout)

        stderr = result.stderr.strip()
        stdout = result.stdout.strip()
        has_stderr_error = any(
            marker in stderr for marker in _XDOTOOL_STDERR_ERROR_MARKERS
        )

        if result.returncode != 0 or has_stderr_error:
            detail = stderr or stdout or "no error output"
            raise CommandExecutionError(
                f"xdotool command failed with exit code {result.returncode}: {detail}",
                command=args,
                returncode=result.returncode,
                stdout=stdout,
                stderr=stderr,
            )

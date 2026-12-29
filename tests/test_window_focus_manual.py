"""Standalone manual diagnostic script for tracking X11 window focus changes.

Compares ``xdotool getwindowfocus`` (XGetInputFocus + WM_CLASS parent lookup),
``getwindowname``, ``getwindowpid``, and ``getactivewindow`` (_NET_ACTIVE_WINDOW)
across Google Chrome and other desktop applications.

Usage (from an active graphical X11 terminal):
    python3 tests/test_window_focus_manual.py
    python3 tests/test_window_focus_manual.py --delay 5 --interval 0.5
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowSnapshot:
    """Snapshot of the currently focused X11 window."""

    focus_id: str
    title: str
    pid: str | None
    active_id: str | None


def _run_xdotool(xdotool_bin: str, args: list[str], timeout: float = 2.0) -> tuple[bool, str]:
    """Run an xdotool command with shell=False and return (success, stdout_or_err)."""
    try:
        proc = subprocess.run(
            [xdotool_bin, *args],
            shell=False,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)

    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        return False, detail
    return True, proc.stdout.strip()


def query_focused_window(xdotool_bin: str) -> tuple[WindowSnapshot | None, str | None]:
    """Query the currently focused X11 window ID, title, PID, and active window ID."""
    ok, focus_out = _run_xdotool(xdotool_bin, ["getwindowfocus"])
    if not ok or not focus_out:
        return None, f"getwindowfocus failed: {focus_out}"

    focus_id = focus_out.splitlines()[0].strip()

    ok_name, name_out = _run_xdotool(xdotool_bin, ["getwindowname", focus_id])
    title = name_out if ok_name else f"<unavailable: {name_out}>"

    ok_pid, pid_out = _run_xdotool(xdotool_bin, ["getwindowpid", focus_id])
    pid = pid_out.splitlines()[0].strip() if ok_pid and pid_out else None

    ok_active, active_out = _run_xdotool(xdotool_bin, ["getactivewindow"])
    active_id = active_out.splitlines()[0].strip() if ok_active and active_out else None

    return WindowSnapshot(focus_id=focus_id, title=title, pid=pid, active_id=active_id), None


def format_snapshot(snap: WindowSnapshot, tag: str) -> str:
    """Format a window snapshot for console output."""
    pid_display = snap.pid if snap.pid is not None else "<none>"
    active_display = snap.active_id if snap.active_id is not None else "<none>"
    return (
        f"[{tag}] focus_id={snap.focus_id} | active_id={active_display} | "
        f"pid={pid_display} | title={snap.title!r}"
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Diagnostic monitor for X11 focused window ID, title, and PID."
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Optional countdown in seconds before capturing the original window (e.g. --delay 5).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.5,
        help="Polling interval in seconds (default: 0.5).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Capture original focused window and report focus changes until Ctrl+C."""
    args = parse_args(argv)
    if args.delay < 0 or args.interval <= 0:
        print("Error: --delay must be >= 0 and --interval must be > 0.", file=sys.stderr)
        return 2

    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
    if session_type and session_type.lower() != "x11":
        print(f"Error: X11 session required, found XDG_SESSION_TYPE={session_type!r}.", file=sys.stderr)
        return 1

    if not os.environ.get("DISPLAY", "").strip():
        print("Error: DISPLAY is unset; run from an active X11 terminal.", file=sys.stderr)
        return 1

    xdotool_bin = shutil.which("xdotool")
    if not xdotool_bin:
        print("Error: xdotool is not installed or not in PATH.", file=sys.stderr)
        return 1

    if args.delay > 0:
        seconds = int(args.delay)
        print(f"Focus your initial target window (e.g., Chrome) within {args.delay:.1f}s...")
        for remaining in range(seconds, 0, -1):
            print(f"  {remaining}...", flush=True)
            time.sleep(1)
        remainder = args.delay - seconds
        if remainder > 0:
            time.sleep(remainder)

    original: WindowSnapshot | None = None
    last: WindowSnapshot | None = None
    lost_original = False

    print("Monitoring X11 window focus (press Ctrl+C to exit)...")
    try:
        while True:
            snap, err = query_focused_window(xdotool_bin)
            if snap is None:
                print(f"[WARN] {err}", flush=True)
            elif original is None:
                original = snap
                last = snap
                print(format_snapshot(snap, "ORIGINAL"), flush=True)
            else:
                assert last is not None
                if snap.focus_id != last.focus_id:
                    if snap.focus_id == original.focus_id and lost_original:
                        lost_original = False
                        print(format_snapshot(snap, "REGAINED"), flush=True)
                    else:
                        if snap.focus_id != original.focus_id:
                            lost_original = True
                        print(format_snapshot(snap, "CHANGED "), flush=True)
                elif snap.title != last.title:
                    print(format_snapshot(snap, "TITLE   "), flush=True)
                elif snap.active_id != last.active_id:
                    print(format_snapshot(snap, "ACTIVE  "), flush=True)
                last = snap

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped window focus monitor cleanly.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Read-only diagnostic script to inspect the focused element's selection via AT-SPI.

Checks whether the currently focused desktop element (e.g., a Chrome textarea
or browser-based code editor) exposes the AT-SPI/ATK Text interface, selection
offsets, and selected text without modifying selection or editor contents.

Usage (from an active graphical X11 session):
    python3 tests/test_accessibility_selection.py --delay 5
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any

try:
    import gi

    gi.require_version("Atspi", "2.0")
    gi.require_version("Gio", "2.0")
    from gi.repository import Atspi, Gio, GLib
except Exception as exc:  # pragma: no cover - environment dependent
    print(
        f"AT-SPI Python bindings (PyGObject / gir1.2-atspi-2.0) unavailable: {exc}",
        file=sys.stderr,
    )
    raise SystemExit(1)


def check_accessibility_bus() -> str:
    """Verify the AT-SPI D-Bus bus is reachable before calling Atspi.get_desktop().

    Calling ``Atspi.get_desktop(0)`` when no AT-SPI bus is reachable causes
    ``libdbind`` to abort via ``g_error`` (SIGTRAP). Checking the bus with
    ``Gio`` first keeps error reporting clean and catchable.
    """
    bus_address = os.environ.get("AT_SPI_BUS_ADDRESS", "").strip()
    if not bus_address:
        try:
            session_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            result = session_bus.call_sync(
                "org.a11y.Bus",
                "/org/a11y/bus",
                "org.a11y.Bus",
                "GetAddress",
                None,
                GLib.VariantType("(s)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            bus_address = result.unpack()[0].strip()
        except GLib.Error as exc:
            raise RuntimeError(
                f"Cannot reach session D-Bus / org.a11y.Bus: {exc.message}"
            ) from exc

    if not bus_address:
        raise RuntimeError("AT-SPI accessibility bus returned an empty address.")

    try:
        conn = Gio.DBusConnection.new_for_address_sync(
            bus_address,
            (
                Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            ),
            None,
            None,
        )
        conn.close_sync(None)
    except GLib.Error as exc:
        raise RuntimeError(
            f"Cannot connect to AT-SPI accessibility bus ({bus_address}): {exc.message}"
        ) from exc

    return bus_address


def _safe_call(func: Any, default: Any = None) -> Any:
    """Call an AT-SPI getter safely, returning ``default`` on GLib errors."""
    try:
        return func()
    except GLib.Error:
        return default


def _has_state(node: Any, state_type: Any) -> bool:
    """Return True if ``node`` currently holds ``state_type``."""
    state_set = _safe_call(node.get_state_set)
    if state_set is None:
        return False
    try:
        return bool(state_set.contains(state_type))
    except GLib.Error:
        return False


def find_focused_accessible(
    desktop: Any,
    max_nodes: int = 8000,
    max_depth: int = 40,
) -> tuple[Any | None, int]:
    """Find the deepest accessible node with ``Atspi.StateType.FOCUSED``.

    Searches active application frames first so large Chrome tabs in inactive
    windows do not slow down traversal.
    """
    visited_count = 0
    deepest_match: tuple[int, Any] | None = None

    def walk(node: Any, depth: int) -> None:
        nonlocal visited_count, deepest_match
        if node is None or depth > max_depth or visited_count >= max_nodes:
            return
        visited_count += 1

        if _has_state(node, Atspi.StateType.FOCUSED):
            if deepest_match is None or depth >= deepest_match[0]:
                deepest_match = (depth, node)

        child_count = _safe_call(node.get_child_count, 0) or 0
        for idx in range(child_count):
            if visited_count >= max_nodes:
                break
            child = _safe_call(lambda i=idx: node.get_child_at_index(i))
            walk(child, depth + 1)

    app_count = _safe_call(desktop.get_child_count, 0) or 0
    active_frames: list[Any] = []
    fallback_frames: list[Any] = []

    for app_idx in range(app_count):
        app = _safe_call(lambda i=app_idx: desktop.get_child_at_index(i))
        if app is None:
            continue
        win_count = _safe_call(app.get_child_count, 0) or 0
        for win_idx in range(win_count):
            win = _safe_call(lambda a=app, j=win_idx: a.get_child_at_index(j))
            if win is None:
                continue
            if _has_state(win, Atspi.StateType.ACTIVE):
                active_frames.append(win)
            else:
                fallback_frames.append(win)

    for frame in active_frames or fallback_frames:
        walk(frame, 1)
        if deepest_match is not None:
            break

    return (deepest_match[1] if deepest_match is not None else None), visited_count


def describe_node(node: Any) -> dict[str, Any]:
    """Collect read-only accessibility metadata and Text selection details."""
    app = _safe_call(node.get_application)
    app_name = _safe_call(app.get_name, "<unknown>") if app is not None else "<unknown>"
    toolkit = _safe_call(node.get_toolkit_name, "<unknown>") or "<unknown>"
    role = _safe_call(node.get_role_name, "<unknown>") or "<unknown>"
    name = _safe_call(node.get_name, "") or ""
    interfaces = list(_safe_call(node.get_interfaces, []) or [])

    state_flags: list[str] = []
    for flag_name in ("FOCUSED", "EDITABLE", "MULTI_LINE", "SINGLE_LINE", "ACTIVE", "SHOWING"):
        state_val = getattr(Atspi.StateType, flag_name, None)
        if state_val is not None and _has_state(node, state_val):
            state_flags.append(flag_name)

    info: dict[str, Any] = {
        "application": app_name,
        "toolkit": toolkit,
        "role": role,
        "name": name,
        "states": state_flags,
        "interfaces": interfaces,
        "supports_text": False,
    }

    text_iface = _safe_call(node.get_text_iface)
    if text_iface is None:
        return info

    info["supports_text"] = True
    char_count = _safe_call(text_iface.get_character_count)
    caret_offset = _safe_call(text_iface.get_caret_offset)
    n_selections = _safe_call(text_iface.get_n_selections)

    selections: list[dict[str, Any]] = []
    if isinstance(n_selections, int) and n_selections > 0:
        for idx in range(n_selections):
            sel_range = _safe_call(lambda s=idx: text_iface.get_selection(s))
            if sel_range is None:
                selections.append({"index": idx, "error": "get_selection returned None"})
                continue

            start = getattr(sel_range, "start_offset", None)
            end = getattr(sel_range, "end_offset", None)
            entry: dict[str, Any] = {
                "index": idx,
                "raw_start_offset": start,
                "raw_end_offset": end,
            }

            if isinstance(start, int) and isinstance(end, int) and start >= 0 and end >= 0:
                lo, hi = min(start, end), max(start, end)
                selected_text = _safe_call(lambda a=lo, b=hi: text_iface.get_text(a, b))
                if selected_text is not None:
                    entry["selected_text"] = selected_text
                    entry["length"] = len(selected_text)
                    entry["is_whitespace_only"] = (
                        len(selected_text) > 0 and selected_text.strip() == ""
                    )
                else:
                    entry["error"] = f"get_text({lo}, {hi}) failed"
            else:
                entry["error"] = "Invalid or negative selection offsets"

            selections.append(entry)

    info["character_count"] = char_count
    info["caret_offset"] = caret_offset
    info["n_selections"] = n_selections
    info["selections"] = selections
    return info


def print_report(info: dict[str, Any], visited_count: int) -> None:
    """Print a structured read-only report for the focused accessible node."""
    print(f"Nodes inspected: {visited_count}")
    print(f"Application    : {info['application']} (toolkit: {info['toolkit']})")
    print(f"Role           : {info['role']}")
    print(f"Name           : {info['name']!r}")
    print(f"States         : {', '.join(info['states']) or '<none>'}")
    print(f"Interfaces     : {', '.join(info['interfaces']) or '<none>'}")

    if not info["supports_text"]:
        print("ATK/AT-SPI Text: NOT supported on this focused element.")
        return

    print("ATK/AT-SPI Text: supported")
    print(f"Character count: {info['character_count']}")
    print(f"Caret offset   : {info['caret_offset']}")
    print(f"Selection count: {info['n_selections']}")

    selections = info.get("selections", [])
    if not selections:
        print("Selections     : <none>")
        return

    for sel in selections:
        if "error" in sel:
            print(f"  Selection[{sel['index']}]: error={sel['error']}")
            continue
        print(
            f"  Selection[{sel['index']}]: offsets=({sel['raw_start_offset']}, "
            f"{sel['raw_end_offset']}), length={sel['length']}, "
            f"whitespace_only={sel['is_whitespace_only']}, "
            f"text={sel['selected_text']!r}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Read-only AT-SPI focused-element selection diagnostic."
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Optional countdown in seconds before inspecting focus (e.g. --delay 5).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Connect to AT-SPI, inspect the currently focused element, and exit."""
    args = parse_args(argv)
    if args.delay < 0:
        print("Error: --delay must be non-negative.", file=sys.stderr)
        return 2

    if args.delay > 0:
        seconds = int(args.delay)
        print(f"Switch focus to Chrome editor within {args.delay:.1f}s...")
        for remaining in range(seconds, 0, -1):
            print(f"  {remaining}...", flush=True)
            time.sleep(1)
        remainder = args.delay - seconds
        if remainder > 0:
            time.sleep(remainder)

    try:
        bus_addr = check_accessibility_bus()
    except RuntimeError as exc:
        print(f"Accessibility bus check failed: {exc}", file=sys.stderr)
        return 1

    print(f"Connected to AT-SPI bus: {bus_addr}")
    init_status = Atspi.init()
    if init_status not in (0, 2):
        print(f"Atspi.init() returned unexpected status {init_status}.", file=sys.stderr)
        return 1

    desktop = Atspi.get_desktop(0)
    if desktop is None:
        print("Atspi.get_desktop(0) returned None.", file=sys.stderr)
        return 1

    focused, visited_count = find_focused_accessible(desktop)
    if focused is None:
        print(f"No FOCUSED accessible element found (inspected {visited_count} nodes).")
        return 1

    info = describe_node(focused)
    print_report(info, visited_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

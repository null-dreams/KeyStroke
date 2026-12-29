"""Standalone manual test for TypingEngine with Sentinel-Space Auto-Indent Reset.

Safe to test in both auto-indenting editors (e.g., VS Code, Monaco, CodeMirror,
gedit) and plain editors that insert no indentation after Return.

Run from an active graphical X11 terminal:
    python3 tests/test_typing_engine_manual.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.keyboard_controller import KeyboardControllerError
from engine.typing_engine import TypingEngine

PYTHON_SNIPPET = (
    "def calculate_total(items, tax_rate=0.18):\n"
    "    total = 0\n"
    "    for item in items:\n"
    "        total += item[\"price\"] * (1 + tax_rate)\n"
    "\n"
    "    if total >= 1000 and total != 0:\n"
    "        print(f\"Total: \u20b9{total:.2f}\")\n"
    "    else:\n"
    "        print(\"Total is below \u20b91000\")\n"
    "\n"
    "    return total"
)

CONSECUTIVE_BLANK_LINES_SNIPPET = "FirstLine\n\n\nAfterTwoBlankLines"

TRANSITIONS_AND_MIXED_INDENT_SNIPPET = (
    "zero_indent_start\n"
    "    four_spaces\n"
    "        eight_spaces\n"
    "    back_to_four_spaces\n"
    "back_to_zero_indent\n"
    "\tone_tab\n"
    "\t\ttwo_tabs\n"
    "    \tfour_spaces_then_tab\n"
    "\t    tab_then_four_spaces\n"
    "unicode_check: \u20b9 \u20ac \u03bb"
)


def main() -> int:
    """Run countdown and test TypingEngine with Sentinel-Space Cleanup enabled."""
    typing_interval = 0.04
    auto_indent_delay = 0.05
    countdown_seconds = 5

    try:
        engine = TypingEngine()
    except KeyboardControllerError as exc:
        print(f"Environment check failed: {exc}", file=sys.stderr)
        return 1

    print("TypingEngine initialized successfully.")
    print("Please focus a target text or code editor window now.")
    print(f"Typing with reset_auto_indent=True in {countdown_seconds} seconds...")

    for remaining in range(countdown_seconds, 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)

    steps = [
        ("Python snippet (8->4->0 transitions, blank lines, ₹)", f"{PYTHON_SNIPPET}\n\n"),
        ("Consecutive blank lines", f"{CONSECUTIVE_BLANK_LINES_SNIPPET}\n\n"),
        ("Indentation transitions, tabs, mixed indent, and Unicode", f"{TRANSITIONS_AND_MIXED_INDENT_SNIPPET}\n"),
    ]

    for label, payload in steps:
        try:
            engine.type_text(
                payload,
                interval=typing_interval,
                reset_auto_indent=True,
                auto_indent_delay=auto_indent_delay,
            )
        except KeyboardControllerError as exc:
            print(f"{label} failed: {exc}", file=sys.stderr)
            return 1
        print(f"[OK] Completed: {label}")

    print("\nAll Sentinel-Space Auto-Indent Reset operations completed.")
    print("Verify in your editor that:")
    print("  1. Indentation transitions (0 -> 4 -> 8 -> 4 -> 0) match verbatim.")
    print("  2. Consecutive blank lines are preserved without line merging.")
    print("  3. Tab and mixed space/tab indentation match verbatim.")
    print("  4. Unicode characters (₹, €, λ) appear accurately.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

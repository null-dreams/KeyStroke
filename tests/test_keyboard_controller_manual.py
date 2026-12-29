"""Standalone manual test for X11KeyboardController newline, indentation, and special-char typing.

Run from an active graphical X11 terminal:
    python3 tests/test_keyboard_controller_manual.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.keyboard_controller import KeyboardControllerError, X11KeyboardController

TEST_A = "Hello\nWorld"

TEST_B = "Hello\n\nWorld"

TEST_C = "Line1\n    Line2\n        Line3"

TEST_D = (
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

SPECIAL_CHAR_SEQUENCE = "{} [] () == != <= >= + - * / % ' \" ` ; : , . _ #"
TAB_TEST_SNIPPET = "\tindented_with_one_tab\n\t\tindented_with_two_tabs"


def main() -> int:
    """Run countdown and type multiline, indentation, Unicode, and symbol tests."""
    typing_interval = 0.04
    countdown_seconds = 5

    try:
        controller = X11KeyboardController()
    except KeyboardControllerError as exc:
        print(f"Environment check failed: {exc}", file=sys.stderr)
        return 1

    print("X11KeyboardController initialized successfully.")
    print("Please focus a plain text editor window now.")
    print(f"Typing test sequences in {countdown_seconds} seconds...")

    for remaining in range(countdown_seconds, 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)

    steps = [
        ("Test A (single newline)", f"{TEST_A}\n\n"),
        ("Test B (consecutive newlines)", f"{TEST_B}\n\n"),
        ("Test C (multiline indentation)", f"{TEST_C}\n\n"),
        ("Test D (Python snippet with ₹)", f"{TEST_D}\n\n"),
        ("Special character sequence", f"{SPECIAL_CHAR_SEQUENCE}\n\n"),
        ("Tab indentation sample", f"{TAB_TEST_SNIPPET}\n"),
    ]

    for label, payload in steps:
        try:
            controller.type_text(payload, interval=typing_interval)
        except KeyboardControllerError as exc:
            print(f"{label} failed: {exc}", file=sys.stderr)
            return 1
        print(f"[OK] Completed: {label}")

    print("\nAll typing operations completed.")
    print("Verify in your plain text editor that:")
    print("  1. Test A has 'Hello' and 'World' on separate lines.")
    print("  2. Test B has one blank line between 'Hello' and 'World'.")
    print("  3. Test C preserves 0, 4, and 8 leading spaces across lines.")
    print("  4. Test D preserves line breaks, blank lines, indentation, and '₹'.")
    print(f"  5. Special characters match: {SPECIAL_CHAR_SEQUENCE}")
    print("  6. Tab lines preserve 1-tab and 2-tab indentation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

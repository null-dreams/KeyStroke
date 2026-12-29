"""Standalone manual test for cooperative cancellation in TypingEngine.

Manual testing procedure (active graphical X11 desktop):
    1. Open a plain text editor or code editor (e.g., gedit, VS Code, or Chrome).
    2. Run from an X11 terminal:
           python3 tests/test_typing_engine_cancellation_manual.py
    3. Follow the 5-second countdown before each test to focus the editor window.
    4. Observe:
       - Test 1 types part of a long multiline Python snippet, cancels after ~2s,
         leaves the partially typed text intact, and exits the worker thread cleanly.
       - Test 2 runs with reset_auto_indent=True and auto_indent_delay=1.5s,
         cancelling during the post-Return auto-indent delay (~0.9s after start)
         before typing the second line.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.keyboard_controller import KeyboardControllerError
from engine.typing_engine import TypingCancelledError, TypingEngine

LONG_PYTHON_SNIPPET = """def process_orders(orders, tax_rate=0.18, discount=0.05):
    subtotal = 0.0
    processed_ids = []

    for order in orders:
        if not order.get("active", True):
            continue
        line_total = order["price"] * order["quantity"]
        subtotal += line_total
        processed_ids.append(order["id"])

    discounted = subtotal * (1.0 - discount)
    grand_total = discounted * (1.0 + tax_rate)

    if grand_total >= 1000.0:
        print(f"Processed {len(processed_ids)} orders: \u20b9{grand_total:.2f}")
    else:
        print(f"Small batch total: \u20b9{grand_total:.2f}")

    return grand_total
"""

AUTO_INDENT_DELAY_SNIPPET = (
    "def cancelled_during_auto_indent():\n"
    "    return \"This line should not be typed\"\n"
)


@dataclass
class _RunResult:
    status: str = "pending"
    elapsed_seconds: float = 0.0
    error_message: str = ""


def _countdown(seconds: int, prompt: str) -> None:
    print(prompt)
    for remaining in range(seconds, 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)


def _run_cancellable_case(
    engine: TypingEngine,
    *,
    title: str,
    text: str,
    interval: float,
    reset_auto_indent: bool,
    auto_indent_delay: float,
    cancel_after_seconds: float,
    countdown_seconds: int = 5,
) -> int:
    """Run one cancellable typing scenario in a background thread."""
    print(f"\n=== {title} ===")
    _countdown(
        countdown_seconds,
        f"Please focus your target editor window within {countdown_seconds} seconds...",
    )

    cancel_event = threading.Event()
    done_event = threading.Event()
    result = _RunResult()

    def worker_target() -> None:
        started_at = time.monotonic()
        try:
            engine.type_text(
                text,
                interval=interval,
                reset_auto_indent=reset_auto_indent,
                auto_indent_delay=auto_indent_delay,
                cancel_event=cancel_event,
            )
            result.status = "completed"
        except TypingCancelledError as exc:
            result.status = "cancelled"
            result.error_message = str(exc)
        except KeyboardControllerError as exc:
            result.status = "error"
            result.error_message = str(exc)
        finally:
            result.elapsed_seconds = time.monotonic() - started_at
            done_event.set()

    worker = threading.Thread(target=worker_target, name="typing-worker")
    print(
        f"Starting typing in background thread "
        f"(cancellation scheduled at {cancel_after_seconds:.1f}s)..."
    )
    worker.start()

    if not done_event.wait(timeout=cancel_after_seconds):
        print(f"Triggering cancel_event at {cancel_after_seconds:.1f}s...")
        cancel_event.set()

    worker.join(timeout=5.0)
    if worker.is_alive():
        print("Error: background typing thread did not terminate cleanly.", file=sys.stderr)
        return 1

    print("Background thread terminated cleanly.")
    if result.status == "cancelled":
        print(
            f"[OK] Typing cancelled as expected after {result.elapsed_seconds:.2f}s: "
            f"{result.error_message}"
        )
        print("Partially typed content was left intact (no automatic undo).")
        return 0
    if result.status == "completed":
        print(
            f"[INFO] Typing completed normally in {result.elapsed_seconds:.2f}s "
            "before cancellation was triggered."
        )
        return 0

    print(
        f"[FAIL] Typing failed after {result.elapsed_seconds:.2f}s: {result.error_message}",
        file=sys.stderr,
    )
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI options."""
    parser = argparse.ArgumentParser(
        description="Manual cooperative cancellation test for TypingEngine."
    )
    parser.add_argument(
        "--case",
        choices=("all", "snippet", "auto-indent"),
        default="all",
        help="Select which manual cancellation test case to run (default: all).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Execute manual cooperative cancellation tests without PySide6."""
    args = parse_args(argv)

    try:
        engine = TypingEngine()
    except KeyboardControllerError as exc:
        print(f"Environment check failed: {exc}", file=sys.stderr)
        return 1

    print("TypingEngine initialized successfully.")

    if args.case in ("all", "snippet"):
        rc = _run_cancellable_case(
            engine,
            title="Test 1: Cancel long multiline Python snippet after ~2s",
            text=LONG_PYTHON_SNIPPET,
            interval=0.04,
            reset_auto_indent=True,
            auto_indent_delay=0.05,
            cancel_after_seconds=2.0,
        )
        if rc != 0:
            return rc

    if args.case in ("all", "auto-indent"):
        rc = _run_cancellable_case(
            engine,
            title="Test 2: Cancel during auto_indent_delay (reset_auto_indent=True)",
            text=AUTO_INDENT_DELAY_SNIPPET,
            interval=0.04,
            reset_auto_indent=True,
            auto_indent_delay=1.5,
            # "def cancelled_during_auto_indent():" is 35 chars (~1.4s at 0.04s/char);
            # cancelling at ~1.9s lands inside the 1.5s auto_indent_delay after Return.
            cancel_after_seconds=1.9,
        )
        if rc != 0:
            return rc

    print("\nManual cancellation test suite finished.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

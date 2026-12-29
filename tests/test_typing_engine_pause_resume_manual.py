"""Standalone manual X11 integration test for TypingEngine pause/resume and cancel.

Manual testing procedure (active graphical X11 desktop):
    1. Open a plain text editor or code editor (e.g., gedit, VS Code, or Chrome).
    2. Run from an X11 terminal:
           python3 tests/test_typing_engine_pause_resume_manual.py --case all
       Or run an individual case:
           python3 tests/test_typing_engine_pause_resume_manual.py --case basic
           python3 tests/test_typing_engine_pause_resume_manual.py --case auto-indent
           python3 tests/test_typing_engine_pause_resume_manual.py --case cancel-while-paused
    3. Follow each 5-second countdown to focus the target editor window before typing starts.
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

AUTO_INDENT_PAUSE_SNIPPET = """def demo_pause():
    items = [1, 2, 3]

    for item in items:
        if item > 1:
            print(item)

    return len(items)
"""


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


def _start_and_pause_worker(
    engine: TypingEngine,
    *,
    label: str,
    countdown_prompt: str,
    countdown_seconds: int,
    text: str,
    interval: float,
    reset_auto_indent: bool,
    auto_indent_delay: float,
    pause_after_seconds: float,
    pause_hold_seconds: float,
) -> tuple[
    threading.Thread | None,
    threading.Event,
    threading.Event,
    _RunResult,
]:
    """Focus countdown, start typing worker, pause after delay, and verify it stays alive."""
    _countdown(countdown_seconds, countdown_prompt)

    cancel_event = threading.Event()
    pause_event = threading.Event()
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
                pause_event=pause_event,
            )
            result.status = "completed"
        except TypingCancelledError as exc:
            result.status = "cancelled"
            result.error_message = str(exc)
        except KeyboardControllerError as exc:
            result.status = "error"
            result.error_message = str(exc)
        except Exception as exc:  # pragma: no cover - defensive guard
            result.status = "error"
            result.error_message = f"Unexpected error: {exc}"
        finally:
            result.elapsed_seconds = time.monotonic() - started_at
            done_event.set()

    worker = threading.Thread(target=worker_target, name="typing-pause-resume-worker")
    print(f"Starting typing; pausing after ~{pause_after_seconds:.1f}s...")
    worker.start()

    if done_event.wait(timeout=pause_after_seconds):
        worker.join(timeout=2.0)
        print(
            f"[FAIL] {label}: worker finished before pause "
            f"(status={result.status}, error={result.error_message!r}).",
            file=sys.stderr,
        )
        return None, cancel_event, pause_event, result

    print(f"Setting pause_event and holding for ~{pause_hold_seconds:.1f}s...")
    pause_event.set()

    if done_event.wait(timeout=pause_hold_seconds) or not worker.is_alive():
        worker.join(timeout=2.0)
        print(
            f"[FAIL] {label}: worker did not remain alive while paused "
            f"(status={result.status}, error={result.error_message!r}).",
            file=sys.stderr,
        )
        return None, cancel_event, pause_event, result

    print("[OK] Confirmed worker is alive while paused.")
    return worker, cancel_event, pause_event, result


def _finish_resumed_case(
    label: str,
    worker: threading.Thread,
    cancel_event: threading.Event,
    pause_event: threading.Event,
    result: _RunResult,
    *,
    success_note: str = "",
) -> bool:
    """Clear pause_event, join worker cleanly, and verify completion."""
    print("Clearing pause_event to resume typing...")
    pause_event.clear()

    worker.join(timeout=60.0)
    if worker.is_alive():
        cancel_event.set()
        worker.join(timeout=2.0)
        print(f"[FAIL] {label}: worker did not terminate within timeout.", file=sys.stderr)
        return False

    if result.status != "completed":
        print(
            f"[FAIL] {label}: expected completion, got status={result.status} "
            f"({result.error_message}).",
            file=sys.stderr,
        )
        return False

    suffix = f" {success_note}" if success_note else ""
    print(f"[PASS] {label}: completed in {result.elapsed_seconds:.2f}s.{suffix}")
    return True


def run_basic_pause_resume(
    engine: TypingEngine,
    *,
    countdown_seconds: int = 5,
    pause_after_seconds: float = 2.0,
    pause_duration_seconds: float = 3.0,
    interval: float = 0.04,
) -> bool:
    """Test A: Pause mid-typing for ~3s, confirm alive, resume, and verify completion."""
    print("\n=== Test A: Basic Pause / Resume ===")
    worker, cancel_event, pause_event, result = _start_and_pause_worker(
        engine,
        label="Test A",
        countdown_prompt=f"Focus your target editor window within {countdown_seconds} seconds...",
        countdown_seconds=countdown_seconds,
        text=LONG_PYTHON_SNIPPET,
        interval=interval,
        reset_auto_indent=True,
        auto_indent_delay=0.05,
        pause_after_seconds=pause_after_seconds,
        pause_hold_seconds=pause_duration_seconds,
    )
    if worker is None:
        return False
    return _finish_resumed_case("Test A", worker, cancel_event, pause_event, result)


def run_auto_indent_pause_resume(
    engine: TypingEngine,
    *,
    countdown_seconds: int = 5,
    pause_after_seconds: float = 1.3,
    pause_duration_seconds: float = 3.0,
    interval: float = 0.04,
    auto_indent_delay: float = 1.5,
) -> bool:
    """Test B: Pause during auto_indent_delay after newline, resume, verify completion."""
    print("\n=== Test B: Pause During Auto-Indent Delay ===")
    worker, cancel_event, pause_event, result = _start_and_pause_worker(
        engine,
        label="Test B",
        countdown_prompt=(
            f"Focus your target editor window (with auto-indent) within {countdown_seconds} seconds..."
        ),
        countdown_seconds=countdown_seconds,
        text=AUTO_INDENT_PAUSE_SNIPPET,
        interval=interval,
        reset_auto_indent=True,
        auto_indent_delay=auto_indent_delay,
        pause_after_seconds=pause_after_seconds,
        pause_hold_seconds=pause_duration_seconds,
    )
    if worker is None:
        return False
    return _finish_resumed_case(
        "Test B",
        worker,
        cancel_event,
        pause_event,
        result,
        success_note="Verify blank lines and 4/8/12-space indentation match verbatim.",
    )


def run_cancel_while_paused(
    engine: TypingEngine,
    *,
    countdown_seconds: int = 5,
    pause_after_seconds: float = 2.0,
    pause_verify_seconds: float = 1.0,
    interval: float = 0.04,
) -> bool:
    """Test C: Pause mid-typing, confirm alive, then cancel without clearing pause_event."""
    print("\n=== Test C: Cancellation While Paused ===")
    worker, cancel_event, _pause_event, result = _start_and_pause_worker(
        engine,
        label="Test C",
        countdown_prompt=f"Focus your target editor window within {countdown_seconds} seconds...",
        countdown_seconds=countdown_seconds,
        text=LONG_PYTHON_SNIPPET,
        interval=interval,
        reset_auto_indent=True,
        auto_indent_delay=0.05,
        pause_after_seconds=pause_after_seconds,
        pause_hold_seconds=pause_verify_seconds,
    )
    if worker is None:
        return False

    print("Setting cancel_event WITHOUT clearing pause_event...")
    cancel_started = time.monotonic()
    cancel_event.set()

    worker.join(timeout=2.0)
    cancel_latency = time.monotonic() - cancel_started

    if worker.is_alive():
        print("[FAIL] Test C: worker did not terminate promptly after cancel.", file=sys.stderr)
        return False

    if result.status != "cancelled":
        print(
            f"[FAIL] Test C: expected TypingCancelledError, got status={result.status} "
            f"({result.error_message}).",
            file=sys.stderr,
        )
        return False

    print(
        f"[PASS] Test C: cancelled via TypingCancelledError in {cancel_latency:.3f}s "
        f"(total elapsed {result.elapsed_seconds:.2f}s); partial editor text left intact."
    )
    return True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI options."""
    parser = argparse.ArgumentParser(
        description="Manual X11 integration tests for TypingEngine pause/resume."
    )
    parser.add_argument(
        "--case",
        choices=("all", "basic", "auto-indent", "cancel-while-paused"),
        default="all",
        help="Test case to run (default: all).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run selected manual pause/resume X11 integration tests without PySide6."""
    args = parse_args(argv)

    try:
        engine = TypingEngine()
    except KeyboardControllerError as exc:
        print(f"Environment check failed: {exc}", file=sys.stderr)
        return 1

    print("TypingEngine initialized successfully.")

    cases: list[tuple[str, bool]] = []
    if args.case in ("all", "basic"):
        cases.append(("Test A (basic)", run_basic_pause_resume(engine)))
    if args.case in ("all", "auto-indent"):
        cases.append(("Test B (auto-indent)", run_auto_indent_pause_resume(engine)))
    if args.case in ("all", "cancel-while-paused"):
        cases.append(("Test C (cancel-while-paused)", run_cancel_while_paused(engine)))

    print("\n=== Summary ===")
    all_passed = True
    for label, passed in cases:
        print(f"  {label}: {'PASS' if passed else 'FAIL'}")
        if not passed:
            all_passed = False

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

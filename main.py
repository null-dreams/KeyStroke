"""KeyStroke application entry point."""

from __future__ import annotations

import sys


def main() -> int:
    """Initialize QApplication, display the main window, and run the Qt event loop."""
    try:
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow
    except ImportError as exc:
        print(
            f"Startup error: PySide6 GUI dependencies are unavailable ({exc}). "
            "Run ./setup.sh or install requirements.txt in a Python virtual environment.",
            file=sys.stderr,
        )
        return 1

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("KeyStroke")
        app.setApplicationDisplayName("KeyStroke")

        window = MainWindow()
        window.show()
        return app.exec()
    except Exception as exc:
        print(f"Fatal GUI startup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

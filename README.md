# KeyStroke

A Linux desktop application built with **PySide6** and **`xdotool`** that simulates real X11 keyboard input to type source code into an externally focused window.

Designed for workflows where pasting is blocked or inconvenient (such as browser-based code editors and assessment platforms in Google Chrome), KeyStroke types directly via X11 key events without touching the system clipboard.

---

## Features

- **Dark-Themed Code Editor** — Monospaced `QPlainTextEdit` editor (`CodeEditor`) with a line-number gutter, active-line highlighting, non-wrapping lines, and 4-space tab stops.
- **Configurable Typing Speeds** — Choose between `Fast (20 ms)`, `Normal (40 ms)` (default), `Moderate (70 ms)`, and `Slow (120 ms)` keystroke intervals.
- **Pre-Typing Countdown** — Configurable `0`–`30 s` countdown (default `5 s`) giving you time to switch focus to your target window before typing begins.
- **Focus Protection** — Enabled by default. Captures the target X11 window ID (`xdotool getactivewindow`) when typing starts and automatically suspends typing if focus moves elsewhere, resuming once the original window regains focus (or failing cleanly if the target window is closed).
- **Auto-Indent Cleanup** — Optional *Sentinel-Space Cleanup* on newlines (`Return` → wait `50 ms` → `Space` → `Shift+Home` → `BackSpace`) to clear auto-inserted editor indentation before typing the line's exact leading whitespace.
- **Responsive Pause / Resume / Cancel** — Runs typing in a background `QThread` (`TypingWorkerManager` / `TypingWorker`) with cooperative pause, resume, and cancellation so the UI never freezes.
- **Unicode & Multiline Support** — Dispatches printable ASCII segments via `xdotool type`, newlines via `Return`, and non-ASCII characters via X11 Unicode keysyms (`UXXXX`) without `shell=True`.

---

## Requirements

- **OS:** Linux (tested on Ubuntu 24.04 LTS)
- **Display Server:** **X11** (`XDG_SESSION_TYPE=x11` with an active `DISPLAY`)
  > **Note:** Wayland sessions are not supported because `xdotool` relies on X11 event injection.
- **Python:** 3.10 or higher (`python3`, `python3-venv`, `pip`)
- **System Tool:** `xdotool`
- **Python Packages:** `PySide6>=6.6.0` (listed in [`requirements.txt`](requirements.txt))

---

## Installation

1. **Install `xdotool`** (Debian/Ubuntu):

   ```bash
   sudo apt update && sudo apt install -y xdotool
   ```

2. **Clone the repository and run the setup script**:

   ```bash
   git clone https://github.com/null-dreams/KeyStroke.git
   cd KeyStroke
   chmod +x setup.sh
   ./setup.sh
   ```

   `setup.sh` verifies Python 3.10+, checks for an active X11 session and `xdotool`, creates a `.venv` virtual environment, and installs dependencies from `requirements.txt`.

<details>
<summary>Manual virtual environment setup (alternative)</summary>

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

</details>

---

## Usage

Activate the virtual environment (or invoke its Python binary directly) and launch `main.py`:

```bash
source .venv/bin/activate
python main.py
```

### Workflow

1. Paste or write the source code you want typed into the **KeyStroke** editor.
2. Adjust **Typing speed**, **Countdown**, **Auto-indent cleanup**, and **Focus protection** as needed.
3. Click **Start** and switch focus to the target application (e.g., a browser editor) before the countdown reaches zero.
4. Use **Pause**, **Resume**, or **Cancel** at any time to control an active session.

---

## Architecture

KeyStroke enforces a clean separation between UI orchestration and X11 keyboard simulation:

```text
KeyStroke/
├── main.py                                  # Application entry point
├── requirements.txt                         # Python dependencies (PySide6)
├── setup.sh                                 # Environment validation & .venv setup
├── README.md                                # Project documentation
├── engine/                                  # Core typing & X11 logic (no PySide6 imports)
│   ├── __init__.py
│   ├── keyboard_controller.py               # xdotool subprocess wrapper & X11 window queries
│   ├── settings.py                          # Typing configuration dataclass
│   └── typing_engine.py                     # Pacing, auto-indent cleanup, pause/cancel, focus guard
├── ui/                                      # PySide6 desktop interface (no xdotool calls)
│   ├── __init__.py
│   ├── code_editor.py                       # Dark monospaced editor with line-number gutter
│   ├── main_window.py                       # Main window, controls, countdown, state machine
│   └── typing_worker.py                     # QThread worker & lifecycle manager
└── tests/                                   # Automated unit/integration tests & manual X11 checks
    ├── __init__.py
    ├── test_typing_engine_mocked.py         # Unit tests for TypingEngine (mocked controller)
    ├── test_typing_worker_mocked.py         # Unit tests for TypingWorker & TypingWorkerManager
    ├── test_main_window_integration.py      # PySide6 MainWindow & worker integration tests
    ├── test_keyboard_controller_manual.py   # Manual X11 controller verification script
    ├── test_typing_engine_manual.py         # Manual X11 auto-indent verification script
    ├── test_typing_engine_pause_resume_manual.py
    ├── test_typing_engine_cancellation_manual.py
    ├── test_window_focus_manual.py          # Manual X11 active-window focus diagnostic
    └── test_accessibility_selection.py      # Read-only AT-SPI selection diagnostic
```

- **`engine/`** owns typing orchestration (`TypingEngine`), configuration (`TypingSettings`), and `xdotool` event emission (`X11KeyboardController`). It has zero dependency on `PySide6`.
- **`ui/`** owns the PySide6 desktop window (`MainWindow`), editor widget (`CodeEditor`), and `QThread` lifecycle (`TypingWorkerManager`), delegating all typing operations to `TypingEngine`.

---

## Testing

### Automated Tests (Mocked & GUI Integration)

Run each automated test suite inside the virtual environment:

```bash
.venv/bin/python -m unittest tests/test_typing_engine_mocked.py
.venv/bin/python -m unittest tests/test_typing_worker_mocked.py
.venv/bin/python -m unittest tests/test_main_window_integration.py
```

> **Tip:** Run `test_typing_engine_mocked.py` in its own process (as shown above), as it verifies that importing `engine` does not load `PySide6` into `sys.modules`.

### Manual X11 Verification Scripts

The `tests/*_manual.py` scripts and `tests/test_accessibility_selection.py` require an active graphical X11 desktop session and are intended to be run interactively against a target editor window.

#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${SCRIPT_DIR}/.venv"
REQ_FILE="${SCRIPT_DIR}/requirements.txt"

echo "=== KeyStroke Environment Setup ==="

# 1. Check Python 3.10+ availability
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed or not in PATH." >&2
    exit 1
fi

PYTHON_VERSION="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    echo "Error: Python 3.10+ is required, found Python ${PYTHON_VERSION}." >&2
    exit 1
fi
echo "[OK] Python ${PYTHON_VERSION} detected."

# 2. Check whether the session is X11
SESSION_TYPE="${XDG_SESSION_TYPE:-}"
if [[ "${SESSION_TYPE}" == "x11" ]]; then
    echo "[OK] X11 session detected (XDG_SESSION_TYPE=x11)."
    if [[ -z "${DISPLAY:-}" ]]; then
        echo "[WARN] DISPLAY is currently unset; an active X11 DISPLAY will be needed at runtime."
    fi
elif [[ -n "${SESSION_TYPE}" ]]; then
    echo "Error: X11 session is required, but XDG_SESSION_TYPE='${SESSION_TYPE}'." >&2
    exit 1
elif [[ -n "${DISPLAY:-}" ]]; then
    echo "[OK] X11 DISPLAY detected (${DISPLAY})."
else
    echo "Error: Could not verify an X11 session (XDG_SESSION_TYPE and DISPLAY are unset)." >&2
    exit 1
fi

# 3. Check whether xdotool is installed
if ! command -v xdotool >/dev/null 2>&1; then
    echo "Error: xdotool is not installed. Please install it with your system package manager (e.g., apt install xdotool)." >&2
    exit 1
fi
echo "[OK] xdotool detected at $(command -v xdotool)."

# 4. Create Python virtual environment
if ! python3 -m venv --help >/dev/null 2>&1; then
    echo "Error: python3-venv is unavailable. Please install the python3-venv package for your Python version." >&2
    exit 1
fi

if [[ ! -d "${VENV_DIR}" ]]; then
    echo "Creating virtual environment at ${VENV_DIR}..."
    python3 -m venv "${VENV_DIR}"
else
    echo "[OK] Virtual environment already exists at ${VENV_DIR}."
fi

# 5. Install requirements.txt
if [[ ! -f "${REQ_FILE}" ]]; then
    echo "Error: requirements.txt not found at ${REQ_FILE}." >&2
    exit 1
fi

echo "Installing Python dependencies from requirements.txt..."
"${VENV_DIR}/bin/python" -m pip install -r "${REQ_FILE}"

echo "=== Setup complete ==="
echo "Activate the environment with: source ${VENV_DIR}/bin/activate"

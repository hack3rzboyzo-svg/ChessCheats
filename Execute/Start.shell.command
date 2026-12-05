#!/bin/bash
# macOS/Linux: run with  bash "Start Chess Assistant.sh"   (or make it executable and double-click)
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && \
       "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        PY="$c"
        break
    fi
done

if [ -z "$PY" ]; then
    echo "Python 3.10 or newer was not found."
    echo "Install it from https://python.org, then run this again."
    read -r
    exit 1
fi
echo "Python found: $("$PY" -V 2>&1)"

if ! "$PY" -m pip --version >/dev/null 2>&1; then
    echo "pip is missing. Run:  $PY -m ensurepip --upgrade"
    read -r
    exit 1
fi

if ! "$PY" -c 'import mss, cv2, numpy, chess, PySide6' 2>/dev/null; then
    echo "Installing dependencies into your user site (no virtual environment)..."
    "$PY" -m pip install --user -r requirements.txt \
        || "$PY" -m pip install --user --break-system-packages -r requirements.txt \
        || { echo "Install failed. Check your connection and run this again."; read -r; exit 1; }
fi

if ! command -v stockfish >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/stockfish ]; then
    echo
    echo "NOTE: Stockfish not found. Install it with:  brew install stockfish"
    echo "      (or use the Stockfish... button in the window)"
    echo
fi

exec "$PY" main.py "$@"
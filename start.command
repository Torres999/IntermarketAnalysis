#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

export PLAYWRIGHT_BROWSERS_PATH="${ROOT}/.browsers"
export PYTHONPATH="${ROOT}"

if [[ -z "${INTERMARKET_REAL_CHROME:-}" ]] && [[ -d "/Applications/Google Chrome.app" ]]; then
  export INTERMARKET_REAL_CHROME=1
fi

if [[ -f "${ROOT}/.venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source "${ROOT}/.venv/bin/activate"
fi

if command -v python >/dev/null 2>&1; then
  PY=python
elif command -v python3 >/dev/null 2>&1; then
  PY=python3
else
  echo "Python not found. Install Python 3.10+ and run setup (see README)." >&2
  read -r -p "Press Enter to close..."
  exit 1
fi

echo "Updating data and starting dashboard at http://127.0.0.1:8765/ ..."
"$PY" main.py start "$@"

read -r -p "Press Enter to close..."
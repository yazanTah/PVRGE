#!/usr/bin/env bash
# P V R G E v3 — local launcher (macOS / Linux)
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"
export PORT

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[PVRGE] ffmpeg is not in PATH."
  echo "        macOS:  brew install ffmpeg"
  echo "        Debian: sudo apt-get install -y ffmpeg"
  echo "        The engine can still start, but cleaning will fail until ffmpeg is available."
fi

if [ ! -d ".venv" ]; then
  echo "[PVRGE] creating .venv ..."
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt

echo "[PVRGE] engine v3 starting on http://localhost:${PORT}"
exec python -m uvicorn main:app --host 0.0.0.0 --port "${PORT}"

#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FILES_DIR="$ROOT_DIR/files"
SYNC_PY="$FILES_DIR/iflytek_recorder_sync.py"
CONFIG_JSON="$FILES_DIR/iflytek_config.json"
VENV_DIR="$FILES_DIR/.venv"
PYTHON_BIN="python3"

if [[ ! -f "$SYNC_PY" ]]; then
  echo "Cannot find sync script: $SYNC_PY" >&2
  exit 1
fi

if [[ -x "$VENV_DIR/bin/python" ]]; then
  PYTHON_BIN="$VENV_DIR/bin/python"
fi

if ! "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1
import requests
PY
then
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "Creating local Python environment..."
    python3 -m venv "$VENV_DIR"
    PYTHON_BIN="$VENV_DIR/bin/python"
  fi
  echo "Installing Python dependency: requests"
  "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null
  "$PYTHON_BIN" -m pip install requests
fi

needs_setup=0
if [[ ! -f "$CONFIG_JSON" ]]; then
  needs_setup=1
else
  if ! "$PYTHON_BIN" - "$CONFIG_JSON" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
try:
    cfg = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)

if not cfg.get("x_session") or not cfg.get("x_user_id"):
    sys.exit(1)
PY
  then
    needs_setup=1
  fi
fi

cd "$FILES_DIR"

if [[ "$needs_setup" == "1" ]]; then
  echo "First run: configure X-Session and X-User-Id from cloud.iflytekrecord.com."
  "$PYTHON_BIN" "$SYNC_PY" --setup
fi

"$PYTHON_BIN" "$SYNC_PY" "$@"

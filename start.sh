#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then echo "Python 3 not found. Install python3 and python3-venv first."; exit 1; fi
if [ ! -d .venv ]; then
  "$PYTHON_BIN" -m venv .venv || { echo "Could not create venv. On Kali run: sudo apt install python3-venv python3-full -y"; exit 1; }
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; echo "Created .env. Add API/SMTP keys there if needed."; fi
PORT="$(python - <<'PY'
import socket
for p in range(8000,8020):
    s=socket.socket()
    try: s.bind(('127.0.0.1',p)); print(p); break
    except OSError: pass
    finally: s.close()
else: raise SystemExit('No free port found between 8000 and 8019')
PY
)"
echo "BARLYX CLIENT TOOL: http://127.0.0.1:${PORT}"
exec python -m uvicorn main:app --host 127.0.0.1 --port "$PORT"

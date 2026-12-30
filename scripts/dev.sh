#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -x .venv/bin/uvicorn ]]; then
  echo "Environnement Python absent. Lancez : make install" >&2
  exit 1
fi

cleanup() {
  trap - INT TERM EXIT
  kill 0 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo "Backend  : http://127.0.0.1:8000"
echo "Frontend : http://127.0.0.1:5173"
echo "Arrêt    : Ctrl+C"

PYTHONPATH=backend .venv/bin/python -m uvicorn app.main:app --reload --port 8000 &
npm run dev --prefix frontend &
wait

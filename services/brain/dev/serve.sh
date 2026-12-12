#!/usr/bin/env bash
# The Brain panel on localhost with a seeded brain: fake auth on :8000, the API on :8404, Vite on :5173.
#   python dev/seed.py <data-dir> --repos ~/workspace   (once)
#   dev/serve.sh <data-dir> [python]
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
data="$(realpath "$1")"
py="${2:-python3}"
trap 'kill 0' EXIT
"$py" "$here/dev/fake_auth.py" &
(cd "$here" && DATA_DIR="$data" AUTH_SERVICE_URL=http://127.0.0.1:8000 TPCLOUD_URL=http://localhost:5173 \
  "$py" -m uvicorn app.main:app --port 8404 --log-level warning --reload --reload-dir app) &
(cd "$here/../../web/brain" && npx vite --port 5173 --strictPort) &
wait

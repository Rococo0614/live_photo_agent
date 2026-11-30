#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/scripts/activate_web_cuda.sh"
cd "$ROOT"
exec python -m uvicorn live_photo_agent.api:app --host 127.0.0.1 --port "${LPA_WEB_PORT:-8000}" "$@"

#!/usr/bin/env bash
set -euo pipefail
# Start the Atlas web server from project root so relative config.yaml is found
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD"
exec ".venv/bin/uvicorn" atlas.web.app:app --host 0.0.0.0 --port 8765 --log-level info

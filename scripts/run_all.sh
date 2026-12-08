#!/usr/bin/env bash
# Sobe o Atlas (web) e o túnel Cloudflare juntos. Ctrl+C encerra os dois.
# Pra deixar isso rodando sempre (sobrevivendo a reboot), use
# install_services.sh em vez deste script.
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate 2>/dev/null || true
set -a; source .env; set +a

cleanup() {
  echo "Encerrando..."
  kill "${WEB_PID:-}" "${TUNNEL_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

uvicorn atlas.web.app:app --host "${ATLAS_WEB_HOST:-0.0.0.0}" --port "${ATLAS_WEB_PORT:-8765}" &
WEB_PID=$!

if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
  cloudflared tunnel run --token "$CLOUDFLARE_TUNNEL_TOKEN" &
  TUNNEL_PID=$!
else
  echo "(CLOUDFLARE_TUNNEL_TOKEN não definido — rodando só localmente, sem túnel)"
fi

wait

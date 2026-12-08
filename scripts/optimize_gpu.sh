#!/usr/bin/env bash
# Ajusta o serviço do Ollama para a GPU. Uso:
#   sudo ./scripts/optimize_gpu.sh          aplica
#   sudo ./scripts/optimize_gpu.sh --undo   desfaz
set -euo pipefail

DIR=/etc/systemd/system/ollama.service.d
FILE="$DIR/atlas-gpu.conf"

if [ "$(id -u)" -ne 0 ]; then
  echo "Execute com sudo: sudo $0 $*" >&2
  exit 1
fi

if [ "${1:-}" = "--undo" ]; then
  rm -f "$FILE"
else
  mkdir -p "$DIR"
  cat > "$FILE" <<'CONF'
[Service]
# Atenção com menos memória na GPU, e cache de contexto (KV) em 8 bits.
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KV_CACHE_TYPE=q8_0"
# Uma conversa por vez: não reserva contexto para pedidos paralelos.
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
CONF
fi

systemctl daemon-reload
systemctl restart ollama
echo "Ollama reiniciado."
[ "${1:-}" = "--undo" ] || echo "Agora você pode usar context_tokens: 65536 no config.yaml."

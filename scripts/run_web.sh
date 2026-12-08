#!/usr/bin/env bash
# Sobe a interface web do Atlas.
# Verifica o modelo e inicia Ollama local quando necessário.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ -f ".venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  . .venv/bin/activate
fi

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

PORT="${ATLAS_WEB_PORT:-8765}"
if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Porta $PORT já está em uso. Feche o processo anterior ou ajuste ATLAS_WEB_PORT."
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN || true
  exit 1
fi

python -m atlas.model_server

# Voz (microfone e modo de voz): sobe junto, se o ambiente existir e ainda não estiver no ar.
if [ -x .venv-voz/bin/python ] && ! curl -sf -m 2 -o /dev/null http://127.0.0.1:8766/saude; then
  mkdir -p logs/voz
  ./scripts/voz/run_voz.sh > logs/voz/servico.log 2>&1 &
  VOZ_PID=$!
  trap 'kill "$VOZ_PID" 2>/dev/null || true' EXIT
  echo "Serviço de voz carregando (log em logs/voz/servico.log)."
fi

echo "Abra http://localhost:$PORT (o microfone não funciona por 0.0.0.0 nem pelo IP)."
uvicorn atlas.web.app:app --host "${ATLAS_WEB_HOST:-0.0.0.0}" --port "$PORT"

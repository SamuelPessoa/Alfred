#!/usr/bin/env bash
# ============================================================
# Bootstrap do Atlas.
#
# Objetivo: trocar de máquina/hardware nunca deveria exigir refazer
# configuração manual. Este script é IDEMPOTENTE — rodar de novo em
# hardware novo (ou na mesma máquina depois de uma reinstalação) faz
# exatamente o que falta e pula o que já está pronto.
#
# Uso:
#   cp .env.example .env   # preencha os valores uma vez
#   ./scripts/bootstrap.sh
# ============================================================
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== 1/6: ambiente Python =="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
  echo "   venv criado."
else
  echo "   venv já existe, pulando."
fi
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt
echo "   dependências instaladas."

echo "== 2/6: arquivo .env =="
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "   .env criado a partir do .env.example — PREENCHA OS VALORES e rode de novo."
  exit 0
else
  echo "   .env já existe, pulando."
fi
set -a; source .env; set +a

echo "== 3/6: banco de dados (Postgres + pgvector) =="
if command -v docker >/dev/null 2>&1; then
  if [ "$(docker ps -aq -f name=^atlas-db$)" ]; then
    if [ -z "$(docker ps -q -f name=^atlas-db$)" ]; then
      docker start atlas-db >/dev/null
      echo "   container atlas-db existia parado, iniciado."
    else
      echo "   container atlas-db já rodando, pulando."
    fi
  else
    docker run -d --name atlas-db \
      -e POSTGRES_USER=atlas -e POSTGRES_PASSWORD=atlas -e POSTGRES_DB=atlas_memory \
      -p 5434:5432 -v atlas-db-data:/var/lib/postgresql/data \
      pgvector/pgvector:pg16 >/dev/null
    echo "   container atlas-db criado (volume atlas-db-data persiste os dados entre trocas de hardware, se você mover o volume junto)."
    sleep 3
  fi
else
  echo "   docker não encontrado — garanta um Postgres com pgvector acessível na DATABASE_URL do .env."
fi
python scripts/setup_db.py

echo "== 4/6: cloudflared (cliente do túnel) =="
if command -v cloudflared >/dev/null 2>&1; then
  echo "   cloudflared já instalado, pulando."
else
  echo "   instalando cloudflared..."
  arch="$(uname -m)"
  case "$arch" in
    x86_64) cf_arch="amd64" ;;
    aarch64|arm64) cf_arch="arm64" ;;
    *) echo "   arquitetura $arch não mapeada — instale cloudflared manualmente."; cf_arch="" ;;
  esac
  if [ -n "$cf_arch" ]; then
    tmp_deb="$(mktemp --suffix=.deb)"
    curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${cf_arch}.deb" -o "$tmp_deb"
    sudo dpkg -i "$tmp_deb" || sudo apt-get install -f -y
    rm -f "$tmp_deb"
  fi
fi

echo "== 5/6: túnel Cloudflare (domínio) =="
if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -n "${ATLAS_HOSTNAME:-}" ]; then
  python scripts/setup_cloudflare_tunnel.py
else
  echo "   CLOUDFLARE_API_TOKEN / ATLAS_HOSTNAME não definidos no .env — pulando setup do túnel."
  echo "   preencha essas variáveis e rode de novo quando quiser expor via domínio."
fi

echo "== 6/6: pronto =="
echo "Pra rodar tudo agora:"
echo "    ./scripts/run_all.sh"
echo "Pra deixar rodando permanentemente (sobrevive a reboot):"
echo "    ./scripts/install_services.sh"

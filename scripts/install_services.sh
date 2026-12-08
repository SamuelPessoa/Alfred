#!/usr/bin/env bash
# Instala atlas-web e cloudflared como serviços systemd, ativos e
# sobrevivendo a reboot. Rodar de novo em hardware novo (com o mesmo
# repositório + .env copiados) refaz a instalação corretamente — os
# caminhos são resolvidos a partir de onde este script está, nunca
# fixos a uma máquina específica.
set -euo pipefail
cd "$(dirname "$0")/.."
ATLAS_DIR="$(pwd)"
ATLAS_USER="${SUDO_USER:-$USER}"

echo "Instalando serviços para usuário '$ATLAS_USER' em $ATLAS_DIR"

for svc in atlas-web cloudflared; do
  sed -e "s#__ATLAS_DIR__#${ATLAS_DIR}#g" -e "s#__ATLAS_USER__#${ATLAS_USER}#g" \
    "systemd/${svc}.service.template" | sudo tee "/etc/systemd/system/${svc}.service" >/dev/null
done

sudo systemctl daemon-reload
sudo systemctl enable --now atlas-web.service

if grep -q "^CLOUDFLARE_TUNNEL_TOKEN=" .env 2>/dev/null && [ -n "$(grep '^CLOUDFLARE_TUNNEL_TOKEN=' .env | cut -d= -f2-)" ]; then
  sudo systemctl enable --now cloudflared.service
  echo "Serviços atlas-web e cloudflared instalados e rodando."
else
  echo "Serviço atlas-web instalado e rodando."
  echo "cloudflared não foi ativado (CLOUDFLARE_TUNNEL_TOKEN vazio no .env) —"
  echo "rode scripts/setup_cloudflare_tunnel.py, depois: sudo systemctl enable --now cloudflared"
fi

echo ""
echo "Status:   systemctl status atlas-web cloudflared"
echo "Logs:     journalctl -u atlas-web -f"

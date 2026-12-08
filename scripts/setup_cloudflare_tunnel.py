"""
Provisiona (ou reaproveita) um Cloudflare Tunnel "remotely-managed" via API,
sem nunca precisar do `cloudflared tunnel login` (que gera um certificado
local preso àquela máquina — exatamente o passo que te obrigaria a
reconfigurar toda vez que o hardware mudasse).

Com um tunnel remotely-managed, toda a config (nome, ingress, rota DNS)
fica guardada na conta Cloudflare, não na máquina. Rodar o túnel em
qualquer hardware novo vira sempre o mesmo comando:

    cloudflared tunnel run --token $CLOUDFLARE_TUNNEL_TOKEN

Este script é idempotente: pode rodar de novo a qualquer momento (troca de
hardware, token expirado, etc.) que ele so cria o que ainda não existe e
atualiza o que mudou — nunca duplica túnel nem registro DNS.

Uso:
    python scripts/setup_cloudflare_tunnel.py

Variáveis necessárias no .env:
    CLOUDFLARE_API_TOKEN   token de API com permissão Zone:DNS:Edit e
                           Account:Cloudflare Tunnel:Edit
    CLOUDFLARE_ACCOUNT_ID
    CLOUDFLARE_ZONE_ID
    ATLAS_TUNNEL_NAME      nome do túnel na Cloudflare (default: atlas)
    ATLAS_HOSTNAME         ex.: atlas.seudominio.com
    ATLAS_LOCAL_SERVICE    ex.: http://localhost:8765 (default)
"""
from __future__ import annotations

import os
import sys

import requests
from dotenv import find_dotenv, load_dotenv, set_key

API_BASE = "https://api.cloudflare.com/client/v4"


def env(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.environ.get(name, default)
    if required and not val:
        sys.exit(f"Faltando variável obrigatória no .env: {name}")
    return val or ""


def headers(api_token: str) -> dict:
    return {"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"}


def api_call(method: str, path: str, api_token: str, **kwargs) -> dict:
    resp = requests.request(method, f"{API_BASE}{path}", headers=headers(api_token), timeout=30, **kwargs)
    data = resp.json()
    if not data.get("success", False):
        raise RuntimeError(f"Cloudflare API falhou em {method} {path}: {data.get('errors')}")
    return data["result"]


def get_or_create_tunnel(api_token: str, account_id: str, name: str) -> str:
    existing = api_call("GET", f"/accounts/{account_id}/cfd_tunnel?name={name}&is_deleted=false", api_token)
    if existing:
        print(f"[tunnel] já existe: {name} ({existing[0]['id']}) — reaproveitando")
        return existing[0]["id"]

    print(f"[tunnel] não existe ainda, criando: {name}")
    created = api_call(
        "POST",
        f"/accounts/{account_id}/cfd_tunnel",
        api_token,
        json={"name": name, "config_src": "cloudflare"},
    )
    return created["id"]


def get_tunnel_token(api_token: str, account_id: str, tunnel_id: str) -> str:
    # este endpoint devolve o token direto como string, não como dict
    resp = requests.get(
        f"{API_BASE}/accounts/{account_id}/cfd_tunnel/{tunnel_id}/token",
        headers=headers(api_token),
        timeout=30,
    )
    data = resp.json()
    if not data.get("success", False):
        raise RuntimeError(f"falha ao obter token do túnel: {data.get('errors')}")
    return data["result"]


def set_ingress(api_token: str, account_id: str, tunnel_id: str, hostname: str, local_service: str) -> None:
    print(f"[ingress] apontando {hostname} -> {local_service}")
    api_call(
        "PUT",
        f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations",
        api_token,
        json={
            "config": {
                "ingress": [
                    {"hostname": hostname, "service": local_service},
                    {"service": "http_status:404"},
                ]
            }
        },
    )


def upsert_dns_record(api_token: str, zone_id: str, tunnel_id: str, hostname: str) -> None:
    target = f"{tunnel_id}.cfargotunnel.com"
    existing = api_call(
        "GET", f"/zones/{zone_id}/dns_records?type=CNAME&name={hostname}", api_token
    )
    body = {"type": "CNAME", "name": hostname, "content": target, "proxied": True, "ttl": 1}

    if existing:
        record_id = existing[0]["id"]
        print(f"[dns] registro já existe pra {hostname} — atualizando")
        api_call("PUT", f"/zones/{zone_id}/dns_records/{record_id}", api_token, json=body)
    else:
        print(f"[dns] criando CNAME {hostname} -> {target}")
        api_call("POST", f"/zones/{zone_id}/dns_records", api_token, json=body)


def main():
    dotenv_path = find_dotenv(usecwd=True) or ".env"
    load_dotenv(dotenv_path)

    api_token = env("CLOUDFLARE_API_TOKEN", required=True)
    account_id = env("CLOUDFLARE_ACCOUNT_ID", required=True)
    zone_id = env("CLOUDFLARE_ZONE_ID", required=True)
    tunnel_name = env("ATLAS_TUNNEL_NAME", "atlas")
    hostname = env("ATLAS_HOSTNAME", required=True)
    local_service = env("ATLAS_LOCAL_SERVICE", "http://localhost:8765")

    tunnel_id = get_or_create_tunnel(api_token, account_id, tunnel_name)
    set_ingress(api_token, account_id, tunnel_id, hostname, local_service)
    upsert_dns_record(api_token, zone_id, tunnel_id, hostname)
    token = get_tunnel_token(api_token, account_id, tunnel_id)

    set_key(dotenv_path, "CLOUDFLARE_TUNNEL_ID", tunnel_id)
    set_key(dotenv_path, "CLOUDFLARE_TUNNEL_TOKEN", token)

    print("\nPronto. Túnel configurado e salvo em .env.")
    print(f"Domínio: https://{hostname}")
    print("Pra subir o túnel em qualquer máquina, a partir de agora é sempre:")
    print("    cloudflared tunnel run --token $CLOUDFLARE_TUNNEL_TOKEN")


if __name__ == "__main__":
    main()

#!/usr/bin/env bash
# Sobe o serviço de voz (127.0.0.1:8766). Os modelos já estão em cache;
# para trocar para uma voz ainda não baixada, rode com HF_HUB_OFFLINE=0.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
exec .venv-voz/bin/python -W ignore -m atlas.voz.servidor

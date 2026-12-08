#!/usr/bin/env bash
# Sobe o Atlas. Assume que o servidor de inferência (Ollama/vLLM/llama.cpp)
# já está rodando e servindo o modelo apontado em config.yaml.
set -e
cd "$(dirname "$0")/.."
source .venv/bin/activate 2>/dev/null || true
python main.py "$@"

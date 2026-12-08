"""Check the configured model and start a local Ollama when needed."""
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlparse
import httpx
from atlas.config import load_config


def ensure_model():
    cfg = load_config()
    model = cfg['model']
    base = model['api_base'].rstrip('/')
    headers = {'Authorization': 'Bearer ' + model.get('api_key', 'not-needed-local')}
    def available():
        try:
            response = httpx.get(base + '/models', headers=headers, timeout=3)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            return None
    data = available()
    if data is None:
        address = urlparse(base)
        if address.hostname not in {'localhost', '127.0.0.1', '::1'} or address.port != 11434:
            raise RuntimeError(f'Servidor do modelo indisponível em {base}. Inicie o servidor configurado.')
        executable = shutil.which('ollama')
        if not executable:
            raise RuntimeError('Ollama não encontrado. Instale-o e disponibilize o modelo configurado.')
        logs = Path(cfg['data_dir']) / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / 'ollama-server.log').open('ab') as stream:
            subprocess.Popen([executable, 'serve'], stdout=stream, stderr=stream, start_new_session=True,
                             env={**os.environ, 'OLLAMA_HOST': '127.0.0.1:11434'})
        print('Iniciando Ollama local...', flush=True)
        for _ in range(60):
            data = available()
            if data is not None:
                break
            time.sleep(1)
    if data is None:
        raise RuntimeError('O servidor do modelo não iniciou. Confira logs/ollama-server.log.')
    ids = {item['id'] for item in data.get('data', [])}
    if model['served_name'] not in ids:
        raise RuntimeError(f"Modelo {model['served_name']} não encontrado. Modelos disponíveis: {', '.join(sorted(ids))}")
    print(f"Modelo disponível: {model['served_name']}. Será carregado na primeira mensagem.", flush=True)


if __name__ == '__main__':
    try:
        ensure_model()
    except Exception as exc:
        raise SystemExit(str(exc))

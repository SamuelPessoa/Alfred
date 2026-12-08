"""Modo de voz do Atlas: áudio -> faster-whisper -> Ollama -> Kokoro.

Serviço separado porque o Kokoro exige Python < 3.13. Escuta só em loopback
e é chamado pela interface web (/api/voz). O modelo NÃO recebe ferramentas:
a voz conversa, mas não executa nada no computador.

    scripts/voz/run_voz.sh
"""

import base64
import datetime as dt
import io
import json
import logging
import re
import tempfile
import threading
import time
from pathlib import Path

import httpx

from atlas.config import load_config

log = logging.getLogger("atlas.voz")

REPO = "hexgrad/Kokoro-82M"
PADRAO = {"porta": 8766, "voz": "pm_alex", "velocidade": 0.9, "dispositivo": "auto", "max_tokens": 300}
# Exemplos ensinam o modelo pequeno melhor do que só a instrução.
EXEMPLOS = [
    {"role": "user", "content": "Pode me trazer um café?"},
    {"role": "assistant", "content": "Quem me dera, senhor. Sou apenas uma voz e não tenho como servir café."},
    {"role": "user", "content": "Liga o ventilador."},
    {"role": "assistant", "content": "Lamento, senhor, ainda não controlo os aparelhos. Por ora, o interruptor é a sua melhor opção."},
]
INDISPONIVEL = "Perdão, senhor. A conversa livre está indisponível no momento."
PERSONA = (
    "Você é Alfred, o mordomo da casa. Fale português do Brasil, com cortesia, calma e um "
    "humor seco e discreto, tratando a pessoa por senhor. Sua resposta será lida em voz alta: "
    "use de uma a três frases curtas, sem listas, markdown, emojis ou símbolos. "
    "Você é só uma voz, sem corpo: não traz, serve nem prepara nada, e não controla luzes, "
    "aparelhos ou o computador. Nunca diga que fez ou está fazendo algo físico."
)


def configuracao(cfg: dict) -> dict:
    return {**PADRAO, **(cfg.get("voz") or {})}


def limpar_para_fala(texto: str) -> str:
    """Tira o que soaria estranho se lido em voz alta."""
    texto = re.sub(r"<think>.*?</think>", " ", texto, flags=re.S)
    texto = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", texto)
    texto = re.sub(r"[*`#>]+", "", texto)
    texto = re.sub(r"[_|]+", " ", texto)
    texto = re.sub("[\U0001F000-\U0001FAFF☀-➿️‍]", "", texto)
    return " ".join(texto.split())


def preparar_historico(bruto: str, limite: int = 12) -> list[dict]:
    """Histórico vindo do navegador: só falas de usuário e assistente, recentes."""
    try:
        itens = json.loads(bruto or "[]")
    except ValueError:
        return []
    if not isinstance(itens, list):
        return []
    validos = [{"role": i["role"], "content": i["content"][:2000]} for i in itens
               if isinstance(i, dict) and i.get("role") in ("user", "assistant")
               and isinstance(i.get("content"), str)]
    return validos[-limite:]


def perguntar(modelo: dict, opcoes: dict, mensagens: list[dict]) -> str:
    base = modelo["api_base"].rstrip("/").removesuffix("/v1")
    resposta = httpx.post(base + "/api/chat", timeout=modelo.get("request_timeout_seconds", 120), json={
        "model": modelo["served_name"], "messages": mensagens, "stream": False, "think": False,
        "keep_alive": modelo.get("keep_alive", "30m"),
        # Mesmo num_ctx do chat do Atlas, para o Ollama não recarregar o modelo.
        "options": {"num_ctx": modelo.get("context_tokens", 32768), "num_predict": opcoes["max_tokens"],
                    "temperature": 0.4},
    })
    resposta.raise_for_status()
    return resposta.json()["message"]["content"]


class Fala:
    """Kokoro na GPU quando possível; cai para a CPU se faltar VRAM."""

    def __init__(self, opcoes: dict):
        import torch
        self.opcoes = opcoes
        dispositivo = opcoes["dispositivo"]
        if dispositivo == "auto":
            dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
        try:
            self._carregar(dispositivo)
        except RuntimeError as erro:
            if dispositivo == "cpu":
                raise
            log.warning("Kokoro na GPU falhou, usando CPU: %s", erro)
            self._carregar("cpu")

    def _carregar(self, dispositivo: str):
        from kokoro import KModel, KPipeline
        self.dispositivo = dispositivo
        modelo = KModel(repo_id=REPO).to(dispositivo).eval()
        self.pipeline = KPipeline(lang_code="p", repo_id=REPO, model=modelo)
        self._gerar("Pronto.")  # aquece: a primeira geração é bem mais lenta

    def _gerar(self, texto: str) -> bytes:
        import numpy as np
        import soundfile as sf
        partes = [r.audio.cpu().numpy() for r in self.pipeline(
            texto, voice=self.opcoes["voz"], speed=self.opcoes["velocidade"])]
        saida = io.BytesIO()
        sf.write(saida, np.concatenate(partes), 24000, format="WAV")
        return saida.getvalue()

    def sintetizar(self, texto: str) -> bytes:
        try:
            return self._gerar(texto)
        except RuntimeError as erro:
            if self.dispositivo == "cpu":
                raise
            log.warning("Kokoro na GPU falhou, usando CPU: %s", erro)
            self._carregar("cpu")
            return self._gerar(texto)


def criar_app():
    from fastapi import FastAPI, File, Form, UploadFile

    from atlas.audio.whisper_stt import _get_model, transcribe

    cfg = load_config()
    opcoes, audio, modelo = configuracao(cfg), cfg.get("audio", {}), cfg["model"]
    whisper = (audio.get("whisper_model", "small"), audio.get("device", "cpu"), audio.get("compute_type", "int8"))
    _get_model(*whisper)
    fala = Fala(opcoes)
    trava = threading.Lock()  # uma conversa por vez
    app = FastAPI(title="Atlas voz")

    @app.get("/saude")
    def saude():
        return {"ok": True, "dispositivo": fala.dispositivo, "voz": opcoes["voz"]}

    @app.post("/transcrever")
    def transcrever(arquivo: UploadFile = File(..., alias="audio")):
        with trava, tempfile.NamedTemporaryFile(suffix=Path(arquivo.filename or "a.webm").suffix) as temporario:
            temporario.write(arquivo.file.read())
            temporario.flush()
            try:
                return {"ok": True, "text": transcribe(temporario.name, *whisper, audio.get("language", "pt"))}
            except Exception as erro:
                log.warning("Falha na transcrição: %s", erro)
                return {"ok": False, "error": "Não consegui ler o áudio."}

    @app.post("/responder")
    def responder(texto: str = Form(...), historico: str = Form("[]")):
        with trava:
            inicio = time.perf_counter()
            agora = dt.datetime.now().strftime("%d/%m/%Y %H:%M")
            mensagens = [{"role": "system", "content": f"{PERSONA} Data e hora atuais: {agora}."},
                         *EXEMPLOS, *preparar_historico(historico), {"role": "user", "content": texto[:2000]}]
            disponivel = True
            try:
                resposta = limpar_para_fala(perguntar(modelo, opcoes, mensagens)) or INDISPONIVEL
            except (httpx.HTTPError, KeyError, ValueError) as erro:
                log.warning("LLM indisponível: %s", erro)
                resposta, disponivel = INDISPONIVEL, False
            respondido = time.perf_counter()
            wav = fala.sintetizar(resposta)
            tempos = {"modelo": round(respondido - inicio, 2), "voz": round(time.perf_counter() - respondido, 2)}
        return {"ok": True, "resposta": resposta, "ia_disponivel": disponivel,
                "audio": base64.b64encode(wav).decode(), "tempos": tempos}

    return app


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(criar_app(), host="127.0.0.1", port=configuracao(load_config())["porta"], access_log=False)


if __name__ == "__main__":
    main()

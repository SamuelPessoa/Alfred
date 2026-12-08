"""
Interface web do Atlas.

Roda com:
    uvicorn atlas.web.app:app --host 0.0.0.0 --port 8765

Expõe:
- GET    /                                -> interface
- GET    /api/conversations               -> lista conversas (mais recente primeiro)
- POST   /api/conversations               -> cria conversa nova, devolve {id}
- DELETE /api/conversations/{id}          -> apaga conversa
- GET    /api/conversations/{id}/messages -> transcript salvo (pra reabrir uma conversa)
- POST   /api/task                        -> manda uma mensagem numa conversa (multipart:
                                              conversation_id, task, files[])
- GET    /api/status                      -> se o agente está ocupado ou livre
- GET    /api/screenshot                  -> tira UM screenshot agora, sob demanda
- GET    /api/screenshot-file/{name}      -> serve um screenshot já tirado
- GET    /api/preview/{path:path}         -> serve um arquivo do workspace pra pré-visualização
- POST   /api/transcribe                  -> transcreve um áudio (botão de microfone) via Whisper local
- GET    /api/skills, /api/info, /api/metrics -> como antes
- WS     /ws/events                       -> stream de eventos do agente

Tudo protegido por token (config.yaml -> web.token / .env ATLAS_WEB_TOKEN).

Arquitetura de conversa: o histórico completo fica em memória e recebe
checkpoints atômicos em logs/histories/<conversation_id>.json. Após reiniciar,
o próximo turno recupera esse histórico; conversas antigas usam o transcript
do ChatStore como fallback. O Postgres continua responsável pela lista e pelo
transcript visível. Cancelamento é cooperativo entre chamadas de modelo/tools.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import mimetypes
import os
import socket
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

import httpx
import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect, Body, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from atlas.core.agent import Agent
from atlas.core.gpu import gpu_status, model_placement
from atlas.core.llm_client import LLMClient
from atlas.core.metrics import metrics
from atlas.memory.chat_store import ChatStore
from atlas.memory.db import Database
from atlas.skills.registry import SkillRegistry
from atlas.tools.code_tools import register_code_tools
from atlas.tools.file_tools import register_file_tools
from atlas.tools.shell import register_shell_tool
from atlas.vision.screen_capture import capture_screen
from atlas.vision.screen_parser import register_vision_tool
from atlas.web.auth import TokenAuth
from atlas.web.events import agent_events
from atlas.web.history import checkpoint_path, load_checkpoint

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


from atlas.config import load_config
from atlas.security.approvals import ApprovalManager


cfg = load_config()
web_cfg = cfg.get("web", {})
audio_cfg = cfg.get("audio", {})
token = os.environ.get("ATLAS_WEB_TOKEN", web_cfg.get("token", ""))
auth = TokenAuth(token)

WORKSPACE_DIR = os.path.abspath(cfg["agent"]["workspace_dir"])
SCREENSHOT_DIR = os.path.abspath(cfg["vision"]["screenshot_dir"])
UPLOADS_DIR = os.path.abspath(os.path.join(cfg["agent"]["workspace_dir"], "..", "logs", "uploads"))
os.makedirs(UPLOADS_DIR, exist_ok=True)

app = FastAPI(title="Atlas")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_runtime = None
_approvals = ApprovalManager()
_agent: Agent | None = None
_chat_store: ChatStore | None = None
_busy_lock = threading.Lock()
_busy = False
_cancel_event = threading.Event()
_active_conversation_id: int | None = None
_active_task_id: str | None = None
HISTORY_DIR = Path(cfg["learning"]["trajectories_path"]).resolve().parent / "histories"

# Histórico bruto (formato do LLM) por conversa, mantido em memória
# enquanto o servidor está de pé — é o que dá continuidade real.
_raw_histories: dict[int, list[dict]] = {}
_raw_histories_lock = threading.Lock()

# Event order lets a client that reloads mid-task discard what it already has.
_event_seq = itertools.count(1)
_live = {"conversation_id": None, "text": "", "thinking": "", "seq": 0}
_live_lock = threading.Lock()
_usage: dict[int, dict] = {}
STREAM_EVENTS = {"delta", "thinking_delta", "stream_start", "usage"}


def bootstrap_agent() -> tuple[Agent, ChatStore | None]:
    global _runtime
    from atlas.bootstrap import bootstrap
    def authorize(name, arguments, emit, cancel, timeout=None):
        scope = (f"{_active_conversation_id}:{_active_task_id}:{_runtime.access.root}"
                 if _active_conversation_id is not None and _active_task_id and _runtime else None)
        return _approvals.request(name, arguments, emit, cancel, timeout, scope=scope)
    _runtime = bootstrap(cfg, authorize)
    return _runtime.agent, _runtime.chat


@app.on_event("startup")
async def on_startup():
    global _agent, _chat_store
    loop = asyncio.get_running_loop()
    agent_events.bind_loop(loop)
    _agent, _chat_store = await asyncio.to_thread(bootstrap_agent)


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


# ---------------------------------------------------------------- conversas

@app.get("/api/conversations", dependencies=[Depends(auth.http_dependency)])
async def list_conversations():
    if not _chat_store:
        return {"ok": False, "error": "banco de conversas indisponível", "conversations": []}
    return {"ok": True, "conversations": _chat_store.list_conversations()}


@app.post("/api/conversations", dependencies=[Depends(auth.http_dependency)])
async def create_conversation():
    if not _chat_store:
        raise HTTPException(status_code=503, detail="banco de conversas indisponível")
    conv_id = _chat_store.create_conversation()
    return {"ok": True, "id": conv_id}


@app.patch("/api/conversations/{conversation_id}", dependencies=[Depends(auth.http_dependency)])
async def rename_conversation(conversation_id: int, payload: dict = Body(...)):
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(400, "Informe um título.")
    if not _chat_store:
        raise HTTPException(503, "banco de conversas indisponível")
    try:
        _chat_store.rename_conversation(conversation_id, title)
    except KeyError:
        raise HTTPException(404, "Conversa inexistente.")
    return {"ok": True}


@app.delete("/api/conversations/{conversation_id}", dependencies=[Depends(auth.http_dependency)])
async def delete_conversation(conversation_id: int):
    if not _chat_store:
        raise HTTPException(status_code=503, detail="banco de conversas indisponível")
    with _busy_lock:
        if _busy and _active_conversation_id == conversation_id:
            raise HTTPException(status_code=409, detail="Interrompa a tarefa antes de excluir a conversa.")
    try:
        identity, _ = _chat_store.checkpoint_identity(conversation_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Conversa inexistente.")
    _chat_store.delete_conversation(conversation_id)
    checkpoint_path(HISTORY_DIR, identity).unlink(missing_ok=True)
    with _raw_histories_lock:
        _raw_histories.pop(identity, None)
    return {"ok": True}


@app.get("/api/conversations/{conversation_id}/messages", dependencies=[Depends(auth.http_dependency)])
async def get_conversation_messages(conversation_id: int):
    if not _chat_store:
        return {"ok": False, "error": "banco de conversas indisponível", "messages": []}
    return {"ok": True, "messages": _chat_store.get_messages(conversation_id)}


# ---------------------------------------------------------------- tarefas / chat

def _extract_video_frame(video_path: str, out_dir: str) -> str | None:
    """Extrai um frame (por padrão em 1s) do vídeo via ffmpeg, pra mandar
    como imagem pro modelo — a maioria dos LLMs locais de visão processa
    imagem, não vídeo, então isso é um fallback razoável: o modelo vê um
    quadro representativo em vez de nada."""
    out_path = os.path.join(out_dir, Path(video_path).stem + "_frame.jpg")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-ss", "00:00:01", "-i", video_path, "-frames:v", "1", out_path],
            capture_output=True,
            timeout=30,
            check=True,
        )
        return out_path if os.path.exists(out_path) else None
    except Exception:
        return None


@app.post("/api/task", dependencies=[Depends(auth.http_dependency)])
async def post_task(
    task: str = Form(default=""),
    conversation_id: int = Form(...),
    files: list[UploadFile] = File(default_factory=list),
):
    global _busy, _active_conversation_id, _active_task_id
    task_text = (task or "").strip()

    if not task_text and not files:
        return {"ok": False, "error": "mensagem vazia"}

    if _chat_store is None:
        raise HTTPException(status_code=503, detail="Banco de conversas indisponível.")
    try:
        history_identity, created_at = _chat_store.checkpoint_identity(conversation_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Conversa inexistente.")

    image_paths: list[str] = []
    video_notes: list[str] = []
    try:
        for uploaded in files:
            content = await uploaded.read()
            suffix = Path(uploaded.filename or "upload.bin").suffix.lower() or ".bin"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=UPLOADS_DIR) as tmp:
                tmp.write(content)
                saved_path = tmp.name

            if suffix in IMAGE_EXTS:
                image_paths.append(saved_path)
            elif suffix in VIDEO_EXTS:
                frame = _extract_video_frame(saved_path, UPLOADS_DIR)
                if frame:
                    image_paths.append(frame)
                    video_notes.append(
                        f"[o usuário também enviou um vídeo ({uploaded.filename}); "
                        "a imagem anexada é um quadro extraído dele, não o vídeo completo]"
                    )
                else:
                    video_notes.append(f"[vídeo enviado ({uploaded.filename}) — não consegui extrair um frame]")
    except Exception as exc:
        return {"ok": False, "error": f"falha ao receber arquivo: {exc}"}

    prompt = task_text
    if video_notes:
        prompt = f"{prompt}\n\n" + "\n".join(video_notes) if prompt else "\n".join(video_notes)

    with _busy_lock:
        if _busy:
            return {"ok": False, "error": "o agente já está executando uma tarefa"}
        _busy = True
        _active_conversation_id = conversation_id
        _active_task_id = uuid.uuid4().hex
        _cancel_event.clear()
    with _live_lock:
        _live.update(conversation_id=conversation_id, text="", thinking="", seq=0)

    def on_event(event: dict):
        kind = event.get("type")
        event = {**event, "conversation_id": conversation_id, "seq": next(_event_seq)}
        if kind == "task_started" and _runtime:
            event["workspace"] = str(_runtime.access.root)
        with _live_lock:
            if kind in {"stream_start", "tool_call", "final"}:
                _live.update(text="", thinking="", seq=event["seq"])
            elif kind in {"delta", "thinking_delta"}:
                _live["text" if kind == "delta" else "thinking"] += event["text"]
                _live["seq"] = event["seq"]
            elif kind == "usage":
                _usage[conversation_id] = {k: event[k] for k in ("prompt_tokens", "completion_tokens", "context_tokens")}
        if kind not in STREAM_EVENTS and _chat_store and hasattr(_chat_store, "add_event"):
            try: _chat_store.add_event(conversation_id, event)
            except Exception: pass
        agent_events.publish(event)

    # Save the message and title before replying so the sidebar updates at once.
    try:
        prior_messages = _chat_store.get_messages(conversation_id)
        _chat_store.add_message(conversation_id, "user", task_text or "[mídia enviada]")
        _chat_store.maybe_set_title(conversation_id, task_text or "Nova conversa")
    except Exception as exc:
        with _busy_lock:
            _busy, _active_conversation_id, _active_task_id = False, None, None
        return {"ok": False, "error": f"falha ao salvar a mensagem: {exc}"}

    def worker():
        global _busy, _active_conversation_id, _active_task_id
        try:
            assert _agent is not None
            with _raw_histories_lock:
                history = _raw_histories.get(history_identity)
            if history is None:
                history = load_checkpoint(HISTORY_DIR, history_identity, conversation_id,
                                          created_at, prior_messages)
                if history is None:
                    history = [{"role": m["role"], "content": m["content"]}
                               for m in prior_messages]

            def save_checkpoint(messages):
                with _raw_histories_lock:
                    _raw_histories[history_identity] = messages
                HISTORY_DIR.mkdir(parents=True, exist_ok=True)
                path = checkpoint_path(HISTORY_DIR, history_identity)
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)

            try:
                final_answer, updated_history = _agent.run_turn(
                    prompt,
                    history=history,
                    on_event=on_event,
                    attachment_paths=image_paths or None,
                    cancel_event=_cancel_event,
                    on_checkpoint=save_checkpoint,
                )
                with _raw_histories_lock:
                    _raw_histories[history_identity] = updated_history
                if _chat_store:
                    _chat_store.add_message(conversation_id, "assistant", final_answer)
            except Exception as exc:
                agent_events.publish({"type": "error", "message": str(exc), "conversation_id": conversation_id})
        except Exception as exc:
            on_event({"type": "error", "message": str(exc)})
        finally:
            with _busy_lock:
                scope = (f"{conversation_id}:{_active_task_id}:{_runtime.access.root}"
                         if _active_task_id and _runtime else None)
                _approvals.revoke_scope(scope)
                _busy = False
                _active_conversation_id = None
                _active_task_id = None
            agent_events.publish({"type": "worker_idle", "conversation_id": conversation_id})

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.get("/api/status", dependencies=[Depends(auth.http_dependency)])
async def status_endpoint():
    with _busy_lock:
        return {"busy": _busy, "conversation_id": _active_conversation_id}


@app.post("/api/task/cancel", dependencies=[Depends(auth.http_dependency)])
async def cancel_task():
    with _busy_lock:
        if not _busy:
            return {"ok": False, "error": "Nenhuma tarefa em execução."}
        _cancel_event.set()
    return {"ok": True, "message": "Interrupção solicitada; aguardando a ação atual terminar."}


# ---------------------------------------------------------------- tela / preview

@app.get("/api/screenshot", dependencies=[Depends(auth.http_dependency)])
async def screenshot_now():
    """Tira UM screenshot agora, sob demanda ('ver tela agora'). Não inicia
    nenhum loop contínuo — é uma foto, não um streaming."""
    path = await asyncio.to_thread(
        capture_screen, SCREENSHOT_DIR, cfg["vision"].get("downscale_max_width", 1600)
    )
    name = os.path.basename(path)
    return {"image_name": name, "url": f"/api/screenshot-file/{name}"}


@app.get("/api/screenshot-file/{name}", dependencies=[Depends(auth.http_dependency)])
async def screenshot_file(name: str):
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(status_code=400, detail="nome inválido")
    full = os.path.join(SCREENSHOT_DIR, name)
    if not os.path.exists(full):
        raise HTTPException(status_code=404, detail="não encontrado")
    return FileResponse(full)


@app.get("/api/preview/{path:path}", dependencies=[Depends(auth.http_dependency)])
async def preview_file(path: str):
    """Serve um arquivo dentro do workspace pra pré-visualização (html
    renderiza em iframe, imagens aparecem, texto/código é lido como texto)."""
    active_root = _runtime.access.root if _runtime else Path(WORKSPACE_DIR)
    full = str((active_root / path).resolve())
    if not Path(full).is_relative_to(active_root.resolve()):
        raise HTTPException(status_code=400, detail="caminho inválido")
    if not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="arquivo não encontrado")

    mime, _ = mimetypes.guess_type(full)
    if mime and (mime.startswith("text/") or mime in ("application/json", "application/javascript")) and mime != "text/html":
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return JSONResponse({"kind": "text", "mime": mime, "content": f.read()})
    if mime and mime.startswith("image/"):
        return FileResponse(full, media_type=mime)
    if mime == "text/html":
        return FileResponse(full, media_type="text/html", headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:", "Referrer-Policy": "no-referrer"})
    return FileResponse(full)


# ---------------------------------------------------------------- voz
# Whisper e Kokoro rodam no serviço separado (atlas.voz.servidor), em loopback.

async def _voice_service(path: str, **request):
    port = (cfg.get("voz") or {}).get("porta", 8766)
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.post(f"http://127.0.0.1:{port}{path}", **request)
        response.raise_for_status()
        return response.json()
    except httpx.ConnectError:
        return {"ok": False, "error": "Serviço de voz desligado ou ainda carregando. Veja logs/voz/servico.log."}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": f"Falha no serviço de voz: {exc}"}


@app.post("/api/transcribe", dependencies=[Depends(auth.http_dependency)])
async def transcribe_audio(audio: UploadFile = File(...)):
    content = await audio.read(10_000_001)
    if len(content) > 10_000_000:
        return {"ok": False, "error": "Gravação longa demais."}
    return await _voice_service("/transcrever", files={"audio": (audio.filename or "gravacao.webm", content)})


@app.post("/api/voz", dependencies=[Depends(auth.http_dependency)])
async def voice_turn(task: str = Form(...), conversation_id: int = Form(...)):
    """Um turno do modo de voz, guardado na conversa como mensagem comum."""
    text = task.strip()
    if not text:
        return {"ok": False, "error": "mensagem vazia"}
    if _chat_store is None:
        raise HTTPException(status_code=503, detail="Banco de conversas indisponível.")
    try:
        _chat_store.checkpoint_identity(conversation_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Conversa inexistente.")
    if _busy and _active_conversation_id == conversation_id:
        return {"ok": False, "error": "O agente ainda está trabalhando nesta conversa."}
    history = _chat_store.get_messages(conversation_id)[-12:]
    result = await _voice_service("/responder", data={"texto": text, "historico": json.dumps(history)})
    if result.get("ok") and result.get("ia_disponivel"):
        _chat_store.add_message(conversation_id, "user", text)
        _chat_store.maybe_set_title(conversation_id, text)
        # Os eventos marcam o turno, para as ações de tarefas anteriores não
        # serem reatribuídas a ele ao reabrir a conversa.
        _chat_store.add_event(conversation_id, {"type": "task_started", "voz": True})
        _chat_store.add_message(conversation_id, "assistant", result["resposta"])
        _chat_store.add_event(conversation_id, {"type": "task_finished", "outcome": "completed"})
    return result


# ---------------------------------------------------------------- eventos

@app.websocket("/ws/events")
async def ws_events(websocket: WebSocket):
    if not await auth.ws_check(websocket):
        return
    await websocket.accept()
    queue = agent_events.subscribe()

    async def send_events():
        while True:
            await websocket.send_text(await queue.get())

    async def receive_disconnect():
        while True:
            if (await websocket.receive())["type"] == "websocket.disconnect":
                return

    tasks = [asyncio.create_task(send_events()), asyncio.create_task(receive_disconnect())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        agent_events.unsubscribe(queue)
        for task in tasks:
            task.cancel()
        # wait(), not gather(): gather drops the message of a cancellation that
        # arrives here, so anyio no longer recognizes it as its own.
        await asyncio.wait(tasks)


# ---------------------------------------------------------------- skills / diagnóstico (como antes)

@app.get("/api/skills", dependencies=[Depends(auth.http_dependency)])
async def list_skills():
    try:
        db = _runtime.database if _runtime else Database(cfg["database"]["url"])
        sr = SkillRegistry(db)
        skills = sr.list_skills()
        return {"ok": True, "skills": skills}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.get("/api/info", dependencies=[Depends(auth.http_dependency)])
async def api_info():
    try:
        return {
            "ok": True,
            "workspace": WORKSPACE_DIR,
            "screenshot_dir": SCREENSHOT_DIR,
            "model_served_name": cfg.get("model", {}).get("served_name"),
            "context_tokens": cfg.get("model", {}).get("context_tokens", 16384),
            "vision": bool(cfg.get("model", {}).get("vision_capable")),
            "web_host": cfg.get("web", {}).get("host"),
            "web_port": cfg.get("web", {}).get("port"),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.get("/api/metrics", dependencies=[Depends(auth.http_dependency)])
async def api_metrics():
    """Métricas básicas de sistema e modelo: RAM, VRAM (se disponível),
    tokens/s médio e acesso à internet."""
    try:
        ram = {}
        try:
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        ram["total_mb"] = int(line.split()[1]) // 1024
                    if line.startswith("MemAvailable:"):
                        ram["available_mb"] = int(line.split()[1]) // 1024
        except Exception:
            ram = {"total_mb": None, "available_mb": None}

        def online():
            try:
                socket.create_connection(("8.8.8.8", 53), timeout=2).close()
                return True
            except OSError:
                return False

        # These block; keep them off the event loop that also streams tokens.
        vram, placement, internet = await asyncio.gather(
            asyncio.to_thread(gpu_status), asyncio.to_thread(model_placement, cfg["model"]),
            asyncio.to_thread(online))
        return {"ok": True, "ram": ram, "vram": vram, "model": placement,
                "avg_tps": round(metrics.average_tps(), 1), "internet": internet}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.get("/api/conversations/{conversation_id}/state", dependencies=[Depends(auth.http_dependency)])
async def conversation_state(conversation_id: int):
    state = _chat_store.get_state(conversation_id) if _chat_store and hasattr(_chat_store, "get_state") else {"events": [], "plan": [], "outcome": None}
    if state["outcome"] == "running" and not (_busy and _active_conversation_id == conversation_id):
        state["outcome"] = "interrupted"
    with _live_lock:
        live = dict(_live) if _busy and _live["conversation_id"] == conversation_id else None
    return {"ok": True, **state, "live": live, "usage": _usage.get(conversation_id)}


@app.get("/api/ui-state", dependencies=[Depends(auth.http_dependency)])
async def get_ui_state():
    return _chat_store.get_preferences() if _chat_store and hasattr(_chat_store, "get_preferences") else {}


@app.post("/api/ui-state", dependencies=[Depends(auth.http_dependency)])
async def save_ui_state(payload: dict = Body(...)):
    value = payload.get("conversation_id")
    if type(value) is not int: raise HTTPException(400, "Conversa inválida.")
    if _chat_store and hasattr(_chat_store, "set_preferences"):
        _chat_store.set_preferences({"conversation_id": value})
    return {"ok": True}


@app.get("/api/approvals", dependencies=[Depends(auth.http_dependency)])
async def pending_approvals():
    return {"requests": _approvals.pending()}


@app.post("/api/approvals/{request_id}", dependencies=[Depends(auth.http_dependency)])
async def decide_approval(request_id: str, payload: dict = Body(...)):
    if type(payload.get("approved")) is not bool: raise HTTPException(400, "Decisão inválida.")
    if type(payload.get("remember", False)) is not bool: raise HTTPException(400, "Escopo inválido.")
    if not _approvals.resolve(request_id, payload["approved"], payload.get("remember", False)): raise HTTPException(409, "Solicitação expirada ou já respondida.")
    return {"ok": True}


@app.post("/api/permissions/reset", dependencies=[Depends(auth.http_dependency)])
async def reset_permissions():
    _approvals.revoke()
    return {"ok": True}


def require_runtime():
    if not _runtime: raise HTTPException(503, "Atlas inicializando.")
    return _runtime


@app.get("/api/folders", dependencies=[Depends(auth.http_dependency)])
async def folders():
    return require_runtime().access.describe()


@app.post("/api/folders/select", dependencies=[Depends(auth.http_dependency)])
async def select_folder(request: Request, payload: dict = Body(...)):
    import secrets
    native_secret = os.environ.get("ATLAS_DESKTOP_SECRET")
    if native_secret and not secrets.compare_digest(request.headers.get("x-atlas-desktop-secret", ""), native_secret):
        raise HTTPException(403, "Use o seletor nativo de pastas.")
    if payload.get("confirmed") is not True: raise HTTPException(400, "Confirme o acesso à pasta.")
    with _busy_lock:
        if _busy: raise HTTPException(409, "Interrompa a tarefa antes de trocar a pasta.")
        _approvals.revoke()
        try: return require_runtime().access.select(payload["path"])
        except (ValueError, OSError, KeyError) as exc: raise HTTPException(400, str(exc))


@app.post("/api/folders/revoke", dependencies=[Depends(auth.http_dependency)])
async def revoke_folder(payload: dict = Body(...)):
    with _busy_lock:
        if _busy: raise HTTPException(409, "Interrompa a tarefa antes de revogar a pasta.")
        _approvals.revoke()
        try: return require_runtime().access.revoke(payload["path"])
        except (ValueError, KeyError) as exc: raise HTTPException(400, str(exc))


@app.get("/api/folders/files", dependencies=[Depends(auth.http_dependency)])
async def folder_files(path: str = "."):
    access = require_runtime().access
    try:
        directory = access.resolve(path)
        if not directory.is_dir(): raise ValueError("Não é uma pasta.")
        entries = []
        for entry in sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))[:500]:
            try: resolved = access.resolve(str(entry))
            except PermissionError: continue
            if entry.name.startswith('.'): continue
            entries.append({"name":entry.name,"path":str(resolved.relative_to(access.root)),"directory":entry.is_dir()})
        return {"entries":entries,"path":str(directory.relative_to(access.root))}
    except (ValueError, OSError) as exc: raise HTTPException(400, str(exc))


@app.post("/api/documents/index", dependencies=[Depends(auth.http_dependency)])
async def index_documents(payload: dict = Body(...)):
    if payload.get("confirmed") is not True: raise HTTPException(400, "Confirme a indexação local dos documentos.")
    global _busy
    with _busy_lock:
        if _busy: raise HTTPException(409, "Aguarde a tarefa terminar.")
        _busy = True
    try:
        return await asyncio.to_thread(require_runtime().documents.index)
    finally:
        with _busy_lock: _busy = False


# ---------------------------------------------------------------- settings

def _rebuild_runtime():
    """Re-run bootstrap so the new provider/teammate/ARTEX config takes effect.
    Refused while a task is running (it re-registers the tool set and swaps the
    LLM client)."""
    global _agent, _chat_store
    with _busy_lock:
        if _busy:
            raise HTTPException(409, "Aguarde a tarefa terminar para aplicar as configurações.")
    _agent, _chat_store = bootstrap_agent()


def _settings_payload() -> dict:
    from atlas.core.providers import PROVIDER_KINDS
    rt = require_runtime()
    data = rt.providers.public_snapshot()
    data["ok"] = True
    data["kinds"] = {k: {"label": v["label"], "base_url": v["base_url"], "keyless": v["keyless"]}
                     for k, v in PROVIDER_KINDS.items()}
    data["artex_health"] = rt.artex.health() if rt.artex else {"configured": False}
    return data


@app.get("/api/settings", dependencies=[Depends(auth.http_dependency)])
async def get_settings():
    try:
        return _settings_payload()
    except HTTPException:
        raise
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/settings/providers", dependencies=[Depends(auth.http_dependency)])
async def upsert_provider(provider: dict = Body(...)):
    rt = require_runtime()
    saved = rt.providers.upsert_provider(provider)
    if provider.get("activate"):
        rt.providers.set_roles(primary_id=saved["id"])
    await asyncio.to_thread(_rebuild_runtime)
    return {"ok": True, "provider": {**saved, "api_key": "", "has_key": bool(saved.get("api_key"))}}


@app.delete("/api/settings/providers/{provider_id}", dependencies=[Depends(auth.http_dependency)])
async def delete_provider(provider_id: str):
    rt = require_runtime()
    if not rt.providers.delete_provider(provider_id):
        raise HTTPException(404, "Provedor não encontrado.")
    await asyncio.to_thread(_rebuild_runtime)
    return {"ok": True}


@app.post("/api/settings/roles", dependencies=[Depends(auth.http_dependency)])
async def set_roles(body: dict = Body(...)):
    rt = require_runtime()
    rt.providers.set_roles(
        primary_id=body.get("primary_id", ...),
        teammate_id=body.get("teammate_id", ...),
        team_mode=body.get("team_mode"),
    )
    await asyncio.to_thread(_rebuild_runtime)
    return {"ok": True, **_settings_payload()}


@app.post("/api/settings/artex", dependencies=[Depends(auth.http_dependency)])
async def set_artex(body: dict = Body(...)):
    rt = require_runtime()
    rt.providers.set_artex(body)
    await asyncio.to_thread(_rebuild_runtime)
    return {"ok": True, **_settings_payload()}


@app.post("/api/settings/provider-test", dependencies=[Depends(auth.http_dependency)])
async def test_provider(provider: dict = Body(...)):
    """Try to reach a provider: list models, else a 1-token chat. Uses the
    stored key when the posted one is blank (masked field)."""
    rt = require_runtime()
    merged = dict(provider)
    if not merged.get("api_key") and merged.get("id"):
        stored = rt.providers.get(merged["id"])
        if stored:
            merged["api_key"] = stored.get("api_key", "")

    def run():
        try:
            client = LLMClient.from_provider(cfg, merged)
            try:
                models = client._client.models.list()
                ids = [m.id for m in getattr(models, "data", [])][:20]
                return {"ok": True, "models": ids}
            except Exception:
                resp = client._client.chat.completions.create(
                    model=merged.get("model") or "", messages=[{"role": "user", "content": "ping"}],
                    max_tokens=1)
                return {"ok": True, "models": [], "reply": bool(resp)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    return await asyncio.to_thread(run)


@app.post("/api/settings/artex-test", dependencies=[Depends(auth.http_dependency)])
async def test_artex(body: dict = Body(...)):
    rt = require_runtime()
    # Persist first (so health/login use fresh values), then probe.
    rt.providers.set_artex({**body, "enabled": rt.providers.artex().get("enabled", False)})

    def run():
        from atlas.tools.artex_tools import ArtexClient
        client = ArtexClient(rt.providers)
        health = client.health()
        login = None
        c = rt.providers.artex()
        if health.get("configured") and c.get("password"):
            # Force a login attempt to validate the password.
            tok = client._login(c["base_url"].rstrip("/"), c["password"])
            login = bool(tok)
        return {"ok": bool(health.get("ok")), "health": health, "login": login}

    return await asyncio.to_thread(run)


@app.get("/api/integrations", dependencies=[Depends(auth.http_dependency)])
async def integrations():
    import importlib.util
    import shutil
    from atlas.tools.rea_tools import rea_command
    runtime = require_runtime()
    dependencies = {name:importlib.util.find_spec(module) is not None for name,module in
                    [("embeddings","sentence_transformers"),("voice","faster_whisper"),("screen","mss"),("mouse_keyboard","pyautogui"),("training","peft")]}
    return {"ok":True,"database":runtime.database.engine.dialect.name,"rag":runtime.memory.status(),
            "documents":runtime.documents.stats(),"tools":[s['function']['name'] for s in runtime.agent.tools.schemas],
            "dependencies":dependencies,"ocr":bool(shutil.which('tesseract')),"video":bool(shutil.which('ffmpeg')),
            "permissions":runtime.access.describe(),"warnings":runtime.warnings,"model":cfg['model']['served_name'],
            "rea":bool(rea_command())}

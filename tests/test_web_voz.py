"""/api/voz grava o turno na conversa sem baralhar as ações de tarefas anteriores."""
import asyncio

from atlas.memory.chat_store import ChatStore
from atlas.memory.db import Database
from atlas.web import app as web


def preparar(tmp_path, monkeypatch, resposta):
    db = Database(f"sqlite:///{tmp_path / 'v.db'}")
    db.init()
    store = ChatStore(db)
    recebido = {}

    async def servico(path, **request):
        recebido.update(path=path, **request["data"])
        return resposta

    monkeypatch.setattr(web, "_chat_store", store)
    monkeypatch.setattr(web, "_voice_service", servico)
    return store, store.create_conversation(), recebido


def test_turno_de_voz_fica_na_conversa(tmp_path, monkeypatch):
    store, cid, recebido = preparar(tmp_path, monkeypatch, {"ok": True, "ia_disponivel": True, "resposta": "Boa noite."})
    store.add_message(cid, "user", "antes")
    asyncio.run(web.voice_turn(task=" oi ", conversation_id=cid))
    assert [m["content"] for m in store.get_messages(cid)] == ["antes", "oi", "Boa noite."]
    assert [e["type"] for e in store.get_state(cid)["events"]] == ["task_started", "task_finished"]
    assert store.get_state(cid)["outcome"] == "completed"
    assert recebido["path"] == "/responder" and "antes" in recebido["historico"]


def test_aviso_de_indisponivel_nao_e_salvo(tmp_path, monkeypatch):
    store, cid, _ = preparar(tmp_path, monkeypatch, {"ok": True, "ia_disponivel": False, "resposta": "Indisponível."})
    asyncio.run(web.voice_turn(task="oi", conversation_id=cid))
    assert store.get_messages(cid) == []

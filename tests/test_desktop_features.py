import asyncio
import json
from copy import deepcopy
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from atlas.memory.db import Database
from atlas.memory.rag import RAGMemory
from atlas.memory.documents import DocumentIndex
from atlas.memory.chat_store import ChatStore
from atlas.memory.models import MemoryFact
from atlas.security.access import WorkspaceAccess
from atlas.security.approvals import ApprovalManager
from atlas.skills.registry import SkillRegistry
from atlas.tools.execution import execute, cancel_event


def database(tmp_path):
    db=Database('sqlite:///'+str(tmp_path/'memory.db')); db.init(); return db


def test_rag_relevance_lazy_cache_and_dimensions(tmp_path):
    db=database(tmp_path)
    calls=[]
    def encode(text, **kwargs):
        calls.append(text)
        return [1.0,0.0]+[0.0]*382 if 'python' in text else [0.0,1.0]+[0.0]*382
    rag=RAGMemory(db,encoder=SimpleNamespace(encode=encode),min_similarity=.8)
    rag.add_fact('python testes'); rag.add_fact('jardim plantas')
    assert rag.retrieve_facts('python')==['python testes']
    rag.retrieve_facts('python')
    assert calls.count('python')==1
    assert rag.add_fact('python testes')==1
    bad=RAGMemory(db,encoder=SimpleNamespace(encode=lambda *a,**k:[1,2]))
    with pytest.raises(ValueError): bad._embed('wrong dimension')


def test_documents_incremental_sources_and_permission_scope(tmp_path):
    workspace=tmp_path/'project';workspace.mkdir()
    access=WorkspaceAccess(str(workspace))
    rag=RAGMemory(database(tmp_path),backend='lexical',min_similarity=.4)
    docs=DocumentIndex(rag,access)
    (workspace/'README.md').write_text('Primeira linha\nAutenticação usa token local.\n')
    (workspace/'.env').write_text('SECRET=private')
    assert docs.index()['indexed']==1
    assert docs.index()['unchanged']==1
    matches=docs.search('token')
    assert matches[0]['source']=='README.md' and matches[0]['line']==1
    (workspace/'README.md').write_text('Outro conteúdo')
    assert docs.search('token')==[]  # stale content is never presented as current
    assert docs.index()['indexed']==1
    another=tmp_path/'another';another.mkdir();access.select(str(another))
    assert docs.search('conteúdo')==[]
    access.revoke(str(another))
    assert access.root==workspace
    with pytest.raises(PermissionError): access.resolve('../outside')


def test_sqlite_reopens_conversations_activity_and_skills(tmp_path):
    db=database(tmp_path);store=ChatStore(db)
    cid=store.create_conversation()
    store.add_message(cid,'user','Guarde este contexto')
    store.add_message(cid,'assistant','Contexto preservado')
    store.add_event(cid,{'type':'plan_updated','steps':[{'description':'Conferir','status':'completed'}]})
    store.set_preferences({'conversation_id':cid})
    skills=SkillRegistry(db)
    first=skills.add_skill('test',metadata={'a':1})
    assert skills.add_skill('test',metadata={'a':2})==first
    db.engine.dispose()
    reopened=ChatStore(database(tmp_path))
    assert len(reopened.get_messages(cid))==2
    assert reopened.get_state(cid)['plan'][0]['status']=='completed'
    assert reopened.get_preferences()['conversation_id']==cid
    assert SkillRegistry(reopened.db).find_by_name('test')['metadata']=={'a':2}


def test_approval_only_once_and_cancellation():
    manager=ApprovalManager(timeout=2);cancel=Event();requested=Event();events=[];result=[]
    def emit(event):
        events.append(event)
        if event['type']=='approval_requested': requested.set()
    thread=Thread(target=lambda:result.append(manager.request('run_shell',{'command':'echo test'},emit,cancel)))
    thread.start();assert requested.wait(1)
    request=manager.pending()[0]
    assert manager.resolve(request['id'],True)
    assert not manager.resolve(request['id'],True)
    thread.join(2);assert result==[True] and manager.pending()==[]
    cancel.set()
    assert not manager.request('write_file',{},emit,cancel)
    assert manager.request('read_file',{},emit,Event())


def test_cancelled_process_returns_without_waiting_for_timeout(tmp_path):
    import sys
    stop=Event();stop.set();token=cancel_event.set(stop)
    try: result=execute([sys.executable,'-c','import time; time.sleep(20)'],str(tmp_path),timeout=20)
    finally: cancel_event.reset(token)
    assert result['reason']=='cancelled'


def test_agent_denial_never_executes_tool(tmp_path):
    from atlas.core.agent import Agent
    from atlas.tools.registry import ToolRegistry
    from test_agent import ScriptedLLM,Call,response,verdict,register
    tools=ToolRegistry();calls=[];register(tools,lambda:calls.append(1))
    cfg={'agent':{},'security':{'require_approval':True},'learning':{'trajectories_path':str(tmp_path/'runs.jsonl')}}
    agent=Agent(cfg,ScriptedLLM([response(calls=[Call('work',{})]),response('A ação foi recusada.'),verdict('needs_input')]),tool_registry=tools,authorizer=lambda *args:False)
    agent.run('Faça');assert calls==[]


def test_web_restart_restores_full_history_activity_and_selection(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from atlas.web import app as web
    import atlas.bootstrap as bootstrap
    from test_agent import ScriptedLLM,response,verdict
    cfg=deepcopy(web.cfg)
    cfg['database']['url']='sqlite:///'+str(tmp_path/'web.db')
    cfg['agent']['workspace_dir']=str(tmp_path/'workspace')
    cfg['learning']['trajectories_path']=str(tmp_path/'logs/runs.jsonl')
    cfg['rag']['backend']='lexical'
    cfg['agent']['review']='always'  # the script below includes a verdict per turn
    cfg['data_dir']=str(tmp_path)
    monkeypatch.setattr(web,'cfg',cfg)
    monkeypatch.setattr(web,'HISTORY_DIR',tmp_path/'histories')
    monkeypatch.setattr(web,'_raw_histories',{})
    monkeypatch.setattr(web,'_runtime',None)
    llm=ScriptedLLM([response('Lembro deste contexto.'),verdict(),response('O contexto anterior está aqui.'),verdict()])
    monkeypatch.setattr(bootstrap,'LLMClient',lambda cfg:llm)
    auth={'Authorization':'Bearer '+web.token}
    from test_web_agent import receive_until_idle
    with TestClient(web.app) as client:
        cid=client.post('/api/conversations',headers=auth).json()['id']
        client.post('/api/ui-state',headers=auth,json={'conversation_id':cid})
        with client.websocket_connect('/ws/events?token='+web.token) as ws:
            client.post('/api/task',headers=auth,data={'task':'Lembre desta conversa','conversation_id':cid})
            receive_until_idle(ws)
        assert client.get(f'/api/conversations/{cid}/state',headers=auth).json()['events']
    web._raw_histories.clear()
    with TestClient(web.app) as client:
        assert client.get('/api/ui-state',headers=auth).json()['conversation_id']==cid
        assert len(client.get(f'/api/conversations/{cid}/messages',headers=auth).json()['messages'])==2
        with client.websocket_connect('/ws/events?token='+web.token) as ws:
            client.post('/api/task',headers=auth,data={'task':'O que conversamos?','conversation_id':cid})
            receive_until_idle(ws)
        assert any(m.get('content')=='Lembro deste contexto.' for m in llm.requests[2]['messages'])
        assert client.get('/api/integrations',headers=auth).json()['database']=='sqlite'

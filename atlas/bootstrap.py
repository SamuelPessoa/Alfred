"""One capability bootstrap shared by terminal, web and desktop."""
from __future__ import annotations
from pathlib import Path
from dataclasses import dataclass

from atlas.core.agent import Agent
from atlas.core.llm_client import LLMClient
from atlas.memory.db import Database
from atlas.memory.chat_store import ChatStore
from atlas.memory.rag import RAGMemory
from atlas.memory.documents import DocumentIndex
from atlas.security.access import WorkspaceAccess
from atlas.tools.registry import registry


@dataclass
class Runtime:
    agent: Agent
    chat: ChatStore
    access: WorkspaceAccess
    memory: RAGMemory
    documents: DocumentIndex
    database: Database
    warnings: list[str]
    providers: object = None      # ProviderStore
    artex: object = None          # ArtexClient
    teammate: object = None       # Teammate


def bootstrap(cfg, authorizer=None):
    from atlas.tools.file_tools import register_file_tools
    from atlas.tools.shell import register_shell_tool
    from atlas.tools.code_tools import register_code_tools
    from atlas.vision.screen_parser import register_vision_tool
    from atlas.tools.skills_tools import register_skill_tools
    from atlas.tools.memory_tools import register_memory_tools
    from atlas.tools.rea_tools import register_rea_tools
    from atlas.tools.web_tools import register_web_tools
    from atlas.skills.registry import SkillRegistry

    registry.clear()
    access = WorkspaceAccess(cfg['agent']['workspace_dir'])
    register_file_tools(access)
    if cfg['agent'].get('allow_shell',True):
        register_shell_tool(access,cfg['agent']['shell_timeout_seconds'])
        register_code_tools(access,cfg['agent']['shell_timeout_seconds'])
    register_vision_tool(cfg['vision'])
    warnings=[]
    if cfg['agent'].get('allow_screen_control'):
        try:
            from atlas.tools.screen_control import register_screen_control_tools
            register_screen_control_tools()
        except Exception as exc: warnings.append('Controle de tela indisponível: '+str(exc))
    db = Database(cfg['database']['url'])
    try: db.init()
    except Exception as exc:
        if cfg['database']['url'].startswith('sqlite'): raise
        db.engine.dispose()
        fallback=Path(cfg['data_dir'])/'atlas-local.db'
        db=Database('sqlite:///'+str(fallback)); db.init()
        warnings.append('Postgres indisponível. Usando banco local separado; os dados do Postgres não foram apagados ou migrados. '+str(exc))
    rag_cfg=cfg.get('rag',{})
    memory=RAGMemory(db, **{k:v for k,v in rag_cfg.items() if k in {'embedding_model','top_k','min_similarity','backend','allow_download'}})
    documents=DocumentIndex(memory,access)
    chat=ChatStore(db)
    register_skill_tools(SkillRegistry(db))
    register_memory_tools(memory,documents)
    register_rea_tools(access)
    register_web_tools()

    # Multi-provider: the active provider drives the agent; the teammate (team
    # mode) and ARTEX tools are registered only when configured, so the model
    # is not handed tools it cannot use.
    from atlas.core.providers import ProviderStore
    from atlas.tools.artex_tools import ArtexClient, register_artex_tools
    from atlas.tools.teammate_tools import Teammate, register_teammate_tool

    providers = ProviderStore(cfg['data_dir'], cfg)
    primary = providers.primary()
    try:
        llm = LLMClient.from_provider(cfg, primary) if primary else LLMClient(cfg)
    except Exception as exc:
        warnings.append('Provedor ativo inválido; usando o modelo do config.yaml. '+str(exc))
        llm = LLMClient(cfg)

    teammate = Teammate(cfg, providers)
    if providers.teammate():
        register_teammate_tool(teammate)

    artex = ArtexClient(providers)
    if artex.enabled():
        register_artex_tools(artex)

    agent=Agent(cfg,llm,memory,authorizer=authorizer)
    return Runtime(agent,chat,access,memory,documents,db,warnings,
                   providers=providers,artex=artex,teammate=teammate)
